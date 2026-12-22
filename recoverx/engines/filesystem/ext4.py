"""ext2/3/4 parser: superblock, block-group bitmaps, inodes, extent trees, directory slack.

How ext4 deletes a file
-----------------------
- The directory entry is not erased: the previous entry's ``rec_len`` grows to
  cover it, so the old name and inode number usually stay readable in the
  directory block's slack space.
- The inode is freed in the inode bitmap and gets a deletion time (``dtime``).
  ext4 truncates the file first: ``i_size`` becomes 0 and the extent tree is
  emptied, so **the block addresses are normally gone**. (ext3 zeroes its block
  pointers the same way.) Mode, timestamps and dtime remain.
- The data blocks are marked free in the block bitmap but not erased.

So for ext4 the metadata usually says *that* a file existed (name, times) but
not *where* its content was. Content is then only reachable by carving the
free blocks (Deep Scan). When an inode still holds extents (crash, orphan
inode, older kernels), they are used and checked against the block bitmap.

On Android, /data uses ext4 or F2FS with file-based encryption: names and
contents of user files are encrypted (``EXT4_ENCRYPT_FL``); without the user's
keys they cannot be interpreted. This parser reports that, it never bypasses it.

Reference: kernel.org "ext4 Data Structures and Algorithms".
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from datetime import datetime, timezone

from recoverx.engines.allocation import Region, RegionKind, clip_to_source, regions_from_units
from recoverx.engines.filesystem.common import FsEntry, FsError, Volume, ceil_div
from recoverx.sources.base import ByteSource

MAGIC = 0xEF53
INCOMPAT_FILETYPE, INCOMPAT_META_BG, INCOMPAT_EXTENTS, INCOMPAT_64BIT = 0x2, 0x10, 0x40, 0x80
INCOMPAT_FLEX_BG, INCOMPAT_INLINE, INCOMPAT_ENCRYPT = 0x200, 0x8000, 0x10000
BG_INODE_UNINIT, BG_BLOCK_UNINIT = 0x1, 0x2
FL_ENCRYPT, FL_EXTENTS, FL_INLINE = 0x800, 0x80000, 0x10000000
EXT_MAGIC = 0xF30A
S_IFMT, S_IFREG, S_IFDIR = 0xF000, 0x8000, 0x4000
ROOT_INODE = 2
MAX_DEPTH = 64
MAX_EXTENT_DEPTH = 5


def _ts(sec: int) -> str | None:
    if sec == 0:
        return None
    try:
        return datetime.fromtimestamp(sec, tz=timezone.utc).isoformat(sep=" ")
    except (OverflowError, OSError, ValueError):
        return None


class Ext4Volume(Volume):
    def __init__(self, source: ByteSource, offset: int = 0) -> None:
        super().__init__(source, offset)
        sb = source.read_at(offset + 1024, 1024)
        if len(sb) < 1024 or struct.unpack_from("<H", sb, 56)[0] != MAGIC:
            raise FsError("no ext2/3/4 superblock")
        (self.inodes_count, blocks_lo, _r, _free_b, _free_i, self.first_data_block, log_bs, _lc,
         self.blocks_per_group, _cpg, self.inodes_per_group) = struct.unpack_from("<IIIIIIIIIII", sb, 0)
        rev, = struct.unpack_from("<I", sb, 76)
        self.inode_size = struct.unpack_from("<H", sb, 88)[0] if rev >= 1 else 128
        self.compat, self.incompat, self.ro_compat = struct.unpack_from("<III", sb, 92)
        if log_bs > 6 or self.blocks_per_group == 0 or self.inodes_per_group == 0 or self.inode_size < 128:
            raise FsError("implausible ext superblock values")
        self.block_size = 1024 << log_bs
        self.is64 = bool(self.incompat & INCOMPAT_64BIT)
        blocks_hi = struct.unpack_from("<I", sb, 0x150)[0] if self.is64 else 0
        self.blocks_count = blocks_lo | blocks_hi << 32
        self.desc_size = (struct.unpack_from("<H", sb, 0xFE)[0] or 32) if self.is64 else 32
        self.kind = "ext4" if self.incompat & (INCOMPAT_EXTENTS | INCOMPAT_64BIT | INCOMPAT_FLEX_BG) else (
            "ext3" if self.compat & 0x4 else "ext2")
        self.volume_name = sb[120:136].split(b"\x00", 1)[0].decode("utf-8", "replace")
        self.encrypted_fs = bool(self.incompat & INCOMPAT_ENCRYPT)
        if self.encrypted_fs:
            self.notes.append("filesystem uses file-based encryption (fscrypt): encrypted files' names and contents "
                              "cannot be interpreted without the owner's keys")
        if self.incompat & INCOMPAT_META_BG:
            raise FsError("ext4 meta_bg layout is not supported yet")
        self.groups = ceil_div(self.blocks_count - self.first_data_block, self.blocks_per_group)
        gdt = source.read_at(self._block_off(self.first_data_block + 1), self.groups * self.desc_size)
        if len(gdt) < self.groups * self.desc_size:
            raise FsError("group descriptor table cut off")
        self._groups: list[dict[str, int]] = []
        for g in range(self.groups):
            d = gdt[g * self.desc_size : (g + 1) * self.desc_size]
            bb, ib, it = struct.unpack_from("<III", d, 0)
            flags, = struct.unpack_from("<H", d, 0x12)
            unused, = struct.unpack_from("<H", d, 0x1C)
            if self.is64 and self.desc_size >= 64:
                bbh, ibh, ith = struct.unpack_from("<III", d, 0x20)
                bb, ib, it = bb | bbh << 32, ib | ibh << 32, it | ith << 32
                unused |= struct.unpack_from("<H", d, 0x32)[0] << 16
            self._groups.append({"block_bitmap": bb, "inode_bitmap": ib, "inode_table": it, "flags": flags,
                                 "itable_unused": unused})
        self._block_bitmap = self._load_block_bitmap()
        self._inode_cache: dict[int, bytes] = {}

    # ---------------------------------------------------------------- helpers
    def _block_off(self, block: int) -> int:
        return self.offset + block * self.block_size

    def _load_block_bitmap(self) -> bytearray:
        bpg = self.blocks_per_group
        out = bytearray(ceil_div(self.groups * bpg, 8))
        meta = self._metadata_blocks()
        for g, desc in enumerate(self._groups):
            if desc["flags"] & BG_BLOCK_UNINIT:
                chunk = bytes(bpg // 8)  # never initialised: free except metadata (marked below)
            else:
                chunk = self.source.read_at(self._block_off(desc["block_bitmap"]), bpg // 8)
                chunk = chunk.ljust(bpg // 8, b"\xff")
            out[g * bpg // 8 : (g + 1) * bpg // 8] = chunk
        for b in meta:
            i = b - self.first_data_block
            if 0 <= i < len(out) * 8:
                out[i // 8] |= 1 << (i % 8)
        return out

    def _metadata_blocks(self) -> set[int]:
        blocks: set[int] = set()
        itable_blocks = ceil_div(self.inodes_per_group * self.inode_size, self.block_size)
        for d in self._groups:
            blocks.add(d["block_bitmap"])
            blocks.add(d["inode_bitmap"])
            blocks.update(range(d["inode_table"], d["inode_table"] + itable_blocks))
        return blocks

    def _inode_bitmap(self, g: int) -> bytes:
        return self.source.read_at(self._block_off(self._groups[g]["inode_bitmap"]), ceil_div(self.inodes_per_group, 8))

    def read_inode(self, ino: int) -> bytes:
        g, idx = divmod(ino - 1, self.inodes_per_group)
        if not 0 <= g < self.groups:
            return b""
        return self.source.read_at(self._block_off(self._groups[g]["inode_table"]) + idx * self.inode_size,
                                   self.inode_size)

    def _inode_in_use(self, ino: int) -> bool:
        g, idx = divmod(ino - 1, self.inodes_per_group)
        if not 0 <= g < self.groups or self._groups[g]["flags"] & BG_INODE_UNINIT:
            return False
        bm = self._inode_bitmap(g)
        return bool(bm[idx // 8] >> (idx % 8) & 1) if idx // 8 < len(bm) else False

    # --------------------------------------------------------- block mapping
    def _extents(self, iblock: bytes, depth_left: int = MAX_EXTENT_DEPTH) -> tuple[list[tuple[int, int, int]], str]:
        """Leaf extents (logical block, physical block, count) of an extent tree node."""
        magic, entries, _max, depth = struct.unpack_from("<HHHH", iblock, 0)
        if magic != EXT_MAGIC:
            return [], "no extent header"
        if entries == 0:
            return [], "extent tree empty (cleared on deletion)"
        out: list[tuple[int, int, int]] = []
        for k in range(entries):
            e = iblock[12 + k * 12 : 24 + k * 12]
            if len(e) < 12:
                return out, "extent node cut off"
            if depth == 0:
                lblk, length, hi, lo = struct.unpack_from("<IHHI", e, 0)
                if length > 32768:
                    length -= 32768  # uninitialised (preallocated) extent: reads as zeros
                out.append((lblk, lo | hi << 32, length))
            else:
                if depth_left == 0:
                    return out, "extent tree too deep"
                _lblk, leaf_lo, leaf_hi = struct.unpack_from("<IIH", e, 0)
                child = self.source.read_at(self._block_off(leaf_lo | leaf_hi << 32), self.block_size)
                sub, problem = self._extents(child, depth_left - 1)
                out.extend(sub)
                if problem:
                    return out, problem
        return out, ""

    def _block_map(self, iblock: bytes, nblocks: int) -> tuple[list[tuple[int, int, int]], str]:
        ptrs = struct.unpack_from("<15I", iblock, 0)
        if not any(ptrs):
            return [], "block pointers cleared on deletion"
        per = self.block_size // 4
        blocks: list[int] = list(ptrs[:12])

        def indirect(b: int, level: int) -> None:
            if b == 0 or len(blocks) >= nblocks:
                return
            arr = struct.unpack_from(f"<{per}I", self.source.read_at(self._block_off(b), self.block_size).ljust(self.block_size, b"\0"))
            for p in arr:
                if len(blocks) >= nblocks:
                    return
                if level == 0:
                    blocks.append(p)
                else:
                    indirect(p, level - 1)

        indirect(ptrs[12], 0)
        indirect(ptrs[13], 1)
        indirect(ptrs[14], 2)
        return [(i, b, 1) for i, b in enumerate(blocks[:nblocks]) if b], ""

    def file_blocks(self, inode: bytes, size: int) -> tuple[list[int], str, str]:
        """Physical blocks of the file in logical order: (blocks, layout, problem)."""
        flags, = struct.unpack_from("<I", inode, 32)
        iblock = inode[40:100]
        nblocks = ceil_div(size, self.block_size)
        if flags & FL_INLINE:
            return [], "none", "data stored inline in the inode"
        if flags & FL_EXTENTS:
            ext, problem = self._extents(iblock)
            layout = "extent_tree"
        else:
            ext, problem = self._block_map(iblock, nblocks)
            layout = "block_map"
        blocks: list[int] = []
        for lblk, pblk, count in sorted(ext):
            if lblk > len(blocks):  # sparse hole: no physical blocks
                blocks.extend([0] * (lblk - len(blocks)))
            blocks.extend(range(pblk, pblk + count))
        return blocks[:nblocks], layout, problem

    def _extents_bytes(self, blocks: list[int], size: int) -> list[tuple[int, int]]:
        out: list[tuple[int, int]] = []
        remaining = size
        for b in blocks:
            if remaining <= 0:
                break
            n = min(self.block_size, remaining)
            if b == 0:  # hole: not representable as source bytes
                return out
            off = self._block_off(b)
            if out and out[-1][0] + out[-1][1] == off:
                out[-1] = (out[-1][0], out[-1][1] + n)
            else:
                out.append((off, n))
            remaining -= n
        return out

    # ------------------------------------------------------------ Volume API
    @property
    def size(self) -> int:
        return self.blocks_count * self.block_size

    @property
    def unit_size(self) -> int:
        return self.block_size

    def first_unit(self) -> int:
        return self.first_data_block

    def unit_count(self) -> int:
        return self.blocks_count

    def unit_offset(self, unit: int) -> int:
        return self._block_off(unit)

    def unit_of(self, offset: int) -> int | None:
        b = (offset - self.offset) // self.block_size
        return b if self.first_data_block <= b < self.blocks_count else None

    def is_allocated(self, unit: int) -> bool:
        i = unit - self.first_data_block
        if i < 0 or i // 8 >= len(self._block_bitmap):
            return True
        return bool(self._block_bitmap[i // 8] >> (i % 8) & 1)

    def regions(self) -> list[Region]:
        start = self._block_off(self.first_data_block)
        # With 1 KiB blocks, block 0 (boot block) lies before the first data block.
        regions = [Region(self.offset, start - self.offset, RegionKind.METADATA, "boot block")] if start > self.offset else []
        regions += regions_from_units(start, self.block_size,
                                      (self.is_allocated(b) for b in range(self.first_data_block, self.blocks_count)))
        return clip_to_source(regions, self.source.size)

    def describe(self) -> dict[str, object]:
        free = sum(1 for b in range(self.first_data_block, self.blocks_count) if not self.is_allocated(b))
        return {**super().describe(), "blocks": self.blocks_count, "free_blocks": free, "groups": self.groups,
                "inode_size": self.inode_size, "label": self.volume_name, "encryption_feature": self.encrypted_fs}

    # ---------------------------------------------------------------- entries
    def entries(self) -> Iterator[FsEntry]:
        named_deleted: dict[int, tuple[str, str]] = {}
        seen_inodes: set[int] = set()
        yield from self._walk_dir(ROOT_INODE, "/", 0, {ROOT_INODE}, named_deleted, seen_inodes)
        yield from self._deleted_inodes(named_deleted, seen_inodes)

    def _dir_data(self, ino: int) -> bytes:
        inode = self.read_inode(ino)
        if len(inode) < 128:
            return b""
        size = struct.unpack_from("<I", inode, 4)[0] | struct.unpack_from("<I", inode, 108)[0] << 32
        blocks, _layout, _problem = self.file_blocks(inode, size)
        return b"".join(self.source.read_at(self._block_off(b), self.block_size) for b in blocks if b)

    def _walk_dir(self, ino: int, path: str, depth: int, visited: set[int], named_deleted: dict[int, tuple[str, str]],
                  seen: set[int]) -> Iterator[FsEntry]:
        if depth > MAX_DEPTH:
            return
        data = self._dir_data(ino)
        bs = self.block_size
        for base in range(0, len(data), bs):
            block = data[base : base + bs]
            pos = 0
            while pos + 8 <= len(block):
                d_ino, rec_len, name_len, ftype = struct.unpack_from("<IHBB", block, pos)
                if rec_len < 8 or rec_len % 4 or pos + rec_len > len(block):
                    break
                if not self.incompat & INCOMPAT_FILETYPE:
                    name_len |= ftype << 8
                name = block[pos + 8 : pos + 8 + name_len]
                if d_ino and name not in (b".", b"..") and name_len:
                    text = name.decode("utf-8", "replace")
                    seen.add(d_ino)
                    entry = self._inode_entry(d_ino, path, text, deleted=False)
                    if entry is not None:
                        yield entry
                        if entry.is_dir and d_ino not in visited:
                            yield from self._walk_dir(d_ino, entry.full_path, depth + 1, visited | {d_ino},
                                                      named_deleted, seen)
                # Slack after this entry's real length may hold deleted entries.
                used = (8 + name_len + 3) & ~3
                self._scan_slack(block, pos + used, pos + rec_len, path, named_deleted)
                pos += rec_len

    def _scan_slack(self, block: bytes, start: int, end: int, path: str, out: dict[int, tuple[str, str]]) -> None:
        pos = start
        while pos + 8 <= end:
            d_ino, rec_len, name_len, _ftype = struct.unpack_from("<IHBB", block, pos)
            name = block[pos + 8 : pos + 8 + name_len]
            if (0 < d_ino <= self.inodes_count and name_len and pos + 8 + name_len <= end and rec_len >= 8 + name_len
                    and b"/" not in name and b"\x00" not in name):
                try:
                    out.setdefault(d_ino, (path, name.decode("utf-8")))
                except UnicodeDecodeError:
                    pass
                pos += (8 + name_len + 3) & ~3
            else:
                pos += 4

    def _inode_entry(self, ino: int, path: str, name: str | None, deleted: bool) -> FsEntry | None:
        inode = self.read_inode(ino)
        if len(inode) < 128:
            return None
        mode, _uid, size_lo, atime, ctime, mtime, dtime, _gid, links = struct.unpack_from("<HHIIIIIHH", inode, 0)
        flags, = struct.unpack_from("<I", inode, 32)
        size = size_lo | struct.unpack_from("<I", inode, 108)[0] << 32
        kind = mode & S_IFMT
        if kind not in (S_IFREG, S_IFDIR):
            return None
        is_dir = kind == S_IFDIR
        times = {k: v for k, v in (("modified", _ts(mtime)), ("changed", _ts(ctime)), ("accessed", _ts(atime)),
                                   ("deleted", _ts(dtime))) if v}
        if self.inode_size > 128 and len(inode) >= 0x94:
            extra, = struct.unpack_from("<H", inode, 128)
            if extra >= 0x18:
                crt = _ts(struct.unpack_from("<I", inode, 0x90)[0])
                if crt:
                    times["created"] = crt
        entry = FsEntry(path=path, name_hint=name or f"<inode {ino}>", name_reliable=name is not None,
                        is_dir=is_dir, size=0 if is_dir else size, deleted=deleted,
                        record_offset=self._block_off(self._groups[(ino - 1) // self.inodes_per_group]["inode_table"])
                        + ((ino - 1) % self.inodes_per_group) * self.inode_size,
                        times=times, details={"inode": ino, "mode": oct(mode), "links": links, "flags": hex(flags),
                                              "encrypted": bool(flags & FL_ENCRYPT)})
        if flags & FL_ENCRYPT:
            entry.details["note"] = "file content is encrypted (fscrypt); it cannot be interpreted without the key"
        if is_dir:
            return entry
        blocks, layout, problem = self.file_blocks(inode, size)
        if size and blocks and not problem:
            entry.extents = self._extents_bytes(blocks, size)
            entry.layout = layout
            entry.layout_note = "extent tree present" if layout == "extent_tree" else "block pointers present"
            entry.units_total = len(blocks)
            entry.units_allocated_now = sum(1 for b in blocks if b and self.is_allocated(b)) if deleted else len(blocks)
        else:
            entry.layout_note = problem or ("size cleared to 0 on deletion" if deleted and not size else "no blocks")
        return entry

    def _deleted_inodes(self, named: dict[int, tuple[str, str]], seen: set[int]) -> Iterator[FsEntry]:
        """Inodes freed in the bitmap that still carry a deletion time (dtime) and a file mode."""
        for g, desc in enumerate(self._groups):
            if desc["flags"] & BG_INODE_UNINIT:
                continue
            bm = self._inode_bitmap(g)
            # bg_itable_unused is only maintained with group-descriptor checksums (gdt_csum / metadata_csum).
            used = self.inodes_per_group - (desc["itable_unused"] if self.ro_compat & (0x10 | 0x400) else 0)
            table = self.source.read_at(self._block_off(desc["inode_table"]), max(0, used) * self.inode_size)
            for idx in range(len(table) // self.inode_size):
                ino = g * self.inodes_per_group + idx + 1
                if ino in seen or ino <= 10 or (idx // 8 < len(bm) and bm[idx // 8] >> (idx % 8) & 1):
                    continue
                raw = table[idx * self.inode_size : (idx + 1) * self.inode_size]
                mode, = struct.unpack_from("<H", raw, 0)
                dtime, = struct.unpack_from("<I", raw, 20)
                if mode == 0 or dtime == 0:
                    continue
                path, name = named.get(ino, ("/", None))  # type: ignore[assignment]
                entry = self._inode_entry(ino, path, name, deleted=True)
                if entry is not None:
                    if name is not None:
                        entry.details["name_source"] = "deleted directory entry found in directory slack"
                    yield entry
