"""FAT12 / FAT16 / FAT32 parser: directory entries, allocation table, deleted entries.

How FAT deletes a file (the "register" analogy)
-----------------------------------------------
- The directory entry stays where it was; only its first byte becomes ``0xE5``
  (so the first character of the 8.3 name is lost). Long-name (LFN) entries are
  marked the same way but keep their characters.
- The file's cluster chain in the FAT is set to 0 (free). The chain - i.e. the
  order of the file's clusters - is therefore gone.
- Windows also clears the high 16 bits of the first-cluster number on FAT32.
- The clusters themselves are *not* erased. Their content survives until the
  space is reused by another file.

So a deleted entry still gives name, size, timestamps and (usually) the first
cluster; the rest of the layout must be assumed (contiguous), and every assumed
cluster is checked against the FAT: if it is allocated now, another file has
taken it and that part of the content is overwritten.

Reference: Microsoft "FAT32 File System Specification" (FAT: General Overview of
On-Disk Format, v1.03).
"""

from __future__ import annotations

import struct
from array import array
from collections.abc import Iterator
from datetime import datetime

from recoverx.engines.allocation import (
    Region, RegionKind, Run, ceil_div, clip_to_source, regions_from_units, table_runs,
)
from recoverx.engines.filesystem.common import FsEntry, FsError, Volume, extents_from_units
from recoverx.sources.base import ByteSource

ATTR_READ_ONLY, ATTR_HIDDEN, ATTR_SYSTEM, ATTR_VOLUME_ID, ATTR_DIRECTORY, ATTR_ARCHIVE = 1, 2, 4, 8, 16, 32
ATTR_LONG_NAME = 0x0F
DELETED = 0xE5
MAX_DEPTH = 64
MAX_DIR_BYTES = 4 << 20  # a FAT folder holds at most 65,536 entries of 32 bytes (2 MiB)
_STATE_CHUNK = 1 << 18  # FAT entries turned into allocation states at a time
_LOW_NIBBLE = bytes(b & 0x0F for b in range(256))
SFN_CHARS = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!#$%&'()-@^_`{}~ ") | set(range(0x80, 0x100))


def lfn_checksum(sfn11: bytes) -> int:
    s = 0
    for c in sfn11:
        s = (((s & 1) << 7) + (s >> 1) + c) & 0xFF
    return s


def fat_datetime(date: int, time: int = 0) -> str | None:
    if date == 0:
        return None
    try:
        dt = datetime(1980 + (date >> 9), (date >> 5) & 0x0F, date & 0x1F, time >> 11, (time >> 5) & 0x3F,
                      min(59, (time & 0x1F) * 2))
    except ValueError:
        return None
    return dt.strftime("%Y-%m-%d %H:%M:%S") + " (local time)"


def _sfn_name(raw: bytes, ntres: int) -> str:
    base = raw[:8].rstrip(b" ").decode("cp437")
    ext = raw[8:11].rstrip(b" ").decode("cp437")
    if ntres & 0x08:
        base = base.lower()
    if ntres & 0x10:
        ext = ext.lower()
    return f"{base}.{ext}" if ext else base


def _entry_times(e: bytes) -> dict[str, str]:
    ctime, cdate, adate, _hi, mtime, mdate = struct.unpack_from("<HHHHHH", e, 14)
    times = {"created": fat_datetime(cdate, ctime), "modified": fat_datetime(mdate, mtime),
             "accessed": fat_datetime(adate)}
    return {k: v for k, v in times.items() if v}


class FatVolume(Volume):
    def __init__(self, source: ByteSource, offset: int = 0) -> None:
        super().__init__(source, offset)
        bs = source.read_at(offset, 512)
        if len(bs) < 512 or bs[510:512] != b"\x55\xaa":
            raise FsError("no FAT boot sector signature")
        bps, spc, reserved, nfats, root_ent, tot16, _media, fat16 = struct.unpack_from("<HBHBHHBH", bs, 11)
        tot32, fat32 = struct.unpack_from("<II", bs, 32)
        if bps not in (512, 1024, 2048, 4096) or spc == 0 or spc & (spc - 1) or spc > 128:
            raise FsError("implausible bytes per sector / sectors per cluster")
        if reserved == 0 or nfats == 0 or nfats > 4:
            raise FsError("implausible reserved sector or FAT count")
        fat_sectors = fat16 or fat32
        total = tot16 or tot32
        if fat_sectors == 0 or total == 0:
            raise FsError("FAT size or total sectors is zero")
        root_sectors = ceil_div(root_ent * 32, bps)
        self.bps, self.spc, self.nfats = bps, spc, nfats
        self.cluster_size = bps * spc
        self.fat_offset = offset + reserved * bps
        self.fat_bytes = fat_sectors * bps
        self.root_offset = self.fat_offset + nfats * self.fat_bytes
        self.root_bytes = root_sectors * bps
        self.data_offset = self.root_offset + self.root_bytes
        self.total_bytes = total * bps
        data_sectors = total - (reserved + nfats * fat_sectors + root_sectors)
        if data_sectors <= 0:
            raise FsError("no data area")
        self.cluster_count = data_sectors // spc
        if self.cluster_count < 4085:
            self.kind, self.bits = "FAT12", 12
        elif self.cluster_count < 65525:
            self.kind, self.bits = "FAT16", 16
        else:
            self.kind, self.bits = "FAT32", 32
        if self.bits == 32 and fat16 != 0:
            raise FsError("FAT32 cluster count but a FAT16-style FAT size")
        self.max_dir_clusters = max(1, MAX_DIR_BYTES // self.cluster_size)
        self.max_cluster = self.cluster_count + 1  # valid data clusters: 2..max_cluster
        active = 0
        if self.bits == 32:
            ext_flags, = struct.unpack_from("<H", bs, 40)
            self.root_cluster, = struct.unpack_from("<I", bs, 44)
            if ext_flags & 0x80:
                active = ext_flags & 0x0F
                self.notes.append(f"FAT mirroring disabled; FAT #{active} is active")
        else:
            self.root_cluster = 0
        self.label = (bs[71:82] if self.bits == 32 else bs[43:54]).rstrip(b" ").decode("cp437", "replace")
        self._fat = self._read_fat(active)

    # ----------------------------------------------------------------- FAT table
    def _read_fat(self, index: int) -> list[int] | array:
        raw = self.source.read_at(self.fat_offset + index * self.fat_bytes, self.fat_bytes)
        need = self.max_cluster + 1
        if self.bits == 32:
            n = min(need, len(raw) // 4)
            fat = array("I", raw[: n * 4])  # the top 4 bits are reserved; masked in fat_entry()
        elif self.bits == 16:
            n = min(need, len(raw) // 2)
            fat = array("H", raw[: n * 2])
        else:
            fat = array("H")
            for i in range(min(need, len(raw) * 2 // 3)):
                pair = raw[i * 3 // 2 : i * 3 // 2 + 2]
                if len(pair) < 2:
                    break
                v = int.from_bytes(pair, "little")
                fat.append(v >> 4 if i & 1 else v & 0x0FFF)
        if len(fat) < need:
            self.notes.append("FAT is shorter than the cluster count (image truncated?); missing entries treated as allocated")
        return fat

    def fat_entry(self, cluster: int) -> int:
        if cluster >= len(self._fat):
            return self._eoc_min
        return self._fat[cluster] & 0x0FFFFFFF if self.bits == 32 else self._fat[cluster]

    @property
    def _eoc_min(self) -> int:
        return {12: 0xFF8, 16: 0xFFF8, 32: 0x0FFFFFF8}[self.bits]

    def chain(self, first: int, limit: int = 1 << 24) -> tuple[list[int], str]:
        """Follow a cluster chain. Returns (clusters, problem) - problem is "" for a clean end-of-chain."""
        out: list[int] = []
        seen: set[int] = set()
        c = first
        bad = self._eoc_min - 1
        while True:
            if c < 2 or c > self.max_cluster:
                return out, f"chain points outside the data area (cluster {c})"
            if c in seen:
                return out, "chain loops"
            seen.add(c)
            out.append(c)
            if len(out) > limit:
                return out, "chain longer than expected"
            nxt = self.fat_entry(c)
            if nxt >= self._eoc_min:
                return out, ""
            if nxt == 0:
                return out, "chain reaches a free cluster"
            if nxt == bad:
                return out, "chain reaches a bad cluster"
            c = nxt

    # ------------------------------------------------------------ Volume API
    @property
    def size(self) -> int:
        return self.total_bytes

    @property
    def unit_size(self) -> int:
        return self.cluster_size

    def first_unit(self) -> int:
        return 2

    def unit_count(self) -> int:
        return self.max_cluster + 1

    def unit_offset(self, unit: int) -> int:
        return self.data_offset + (unit - 2) * self.cluster_size

    def unit_of(self, offset: int) -> int | None:
        if offset < self.data_offset:
            return None
        c = 2 + (offset - self.data_offset) // self.cluster_size
        return c if c <= self.max_cluster else None

    def is_allocated(self, unit: int) -> bool:
        return self.fat_entry(unit) != 0

    def allocation_runs(self) -> Iterator[Run]:
        covered = max(0, min(len(self._fat) - 2, self.cluster_count))

        def chunks() -> Iterator[bytes]:
            for i in range(2, 2 + covered, _STATE_CHUNK):
                yield self._states(self._fat[i : min(i + _STATE_CHUNK, 2 + covered)])

        return table_runs(chunks(), covered, self.cluster_count)

    def _states(self, entries: array) -> bytes:
        """One byte per FAT entry, zero exactly when the cluster is free (bulk operation, not a loop per cluster)."""
        raw = entries.tobytes()
        width = entries.itemsize
        merged = 0
        for k in range(width):
            column = raw[k::width]
            if self.bits == 32 and k == width - 1:
                column = column.translate(_LOW_NIBBLE)  # the top 4 bits of a FAT32 entry are reserved
            merged |= int.from_bytes(column, "little")
        return merged.to_bytes(len(entries), "little")

    def regions(self) -> list[Region]:
        regions = [Region(self.offset, self.data_offset - self.offset, RegionKind.METADATA,
                          f"{self.kind} boot sector, FATs" + (", root directory" if self.root_bytes else ""))]
        regions += regions_from_units(self.data_offset, self.cluster_size, self.allocation_runs())
        tail = self.data_offset + self.cluster_count * self.cluster_size
        vol_end = self.offset + self.total_bytes
        if vol_end > tail:  # sectors after the last whole cluster: never allocated, may hold old data
            regions.append(Region(tail, vol_end - tail, RegionKind.UNALLOCATED, "volume slack after the last cluster"))
        return clip_to_source(regions, self.source.size)

    def describe(self) -> dict[str, object]:
        return {**super().describe(), "clusters": self.cluster_count, "free_clusters": self.free_units(),
                "label": self.label}

    # ------------------------------------------------------------ directories
    def _read_clusters(self, clusters: list[int]) -> bytes:
        return b"".join(self.source.read_at(self.unit_offset(c), self.cluster_size) for c in clusters)

    def _deleted_dir_clusters(self, first: int) -> list[int]:
        """Clusters of a deleted folder: its chain is gone, so take contiguous free clusters while they look like
        directory entries. The first must start with the "." entry - otherwise the folder was overwritten."""
        if not 2 <= first <= self.max_cluster or self.is_allocated(first):
            return []
        head = self.source.read_at(self.unit_offset(first), 32)
        if head[:11] != b".          " or not head[11] & ATTR_DIRECTORY:
            return []
        out = [first]
        c = first + 1
        while c <= self.max_cluster and len(out) < 64 and not self.is_allocated(c):
            prev = self.source.read_at(self.unit_offset(out[-1]), self.cluster_size)
            if any(prev[i] == 0 for i in range(0, len(prev), 32)):
                break  # end-of-directory marker inside the previous cluster
            nxt = self.source.read_at(self.unit_offset(c), 32)
            if len(nxt) < 32 or not (nxt[0] in (DELETED,) or nxt[0] in SFN_CHARS or nxt[11] == ATTR_LONG_NAME):
                break
            out.append(c)
            c += 1
        return out

    def entries(self) -> Iterator[FsEntry]:
        if self.bits == 32:
            clusters, problem = self.chain(self.root_cluster, self.max_dir_clusters)
            if problem:
                self.notes.append(f"root directory: {problem}")
            yield from self._walk_dir(self._read_clusters(clusters), clusters, "/", False, 0, set())
        else:
            yield from self._walk_dir(self.source.read_at(self.root_offset, self.root_bytes), None, "/", False, 0, set())

    def _entry_offset(self, clusters: list[int] | None, index: int) -> int:
        pos = index * 32
        if clusters is None:
            return self.root_offset + pos
        return self.unit_offset(clusters[pos // self.cluster_size]) + pos % self.cluster_size

    def _walk_dir(self, raw: bytes, clusters: list[int] | None, path: str, in_deleted: bool, depth: int,
                  visited: set[int]) -> Iterator[FsEntry]:
        """Records of one folder and, below it, of every folder not walked yet (``visited`` is shared)."""
        if depth > MAX_DEPTH:
            self.notes.append(f"folder depth limit reached at {path}")
            return
        lfn: list[bytes] = []
        lfn_sums: set[int] = set()
        for i in range(len(raw) // 32):
            e = raw[i * 32 : (i + 1) * 32]
            first = e[0]
            if first == 0x00:
                break
            attr = e[11]
            if attr & 0x3F == ATTR_LONG_NAME:
                if first & 0x40 and first != DELETED:  # last (first stored) part of a live long name
                    lfn, lfn_sums = [], set()
                lfn.append(e)
                lfn_sums.add(e[13])
                continue
            parts, sums = lfn, lfn_sums
            lfn, lfn_sums = [], set()
            if attr & ATTR_VOLUME_ID or e[:2] in (b". ", b".."):
                continue
            deleted = first == DELETED
            sfn = (b"\xe5" if first == 0x05 else bytes([first])) + e[1:11]
            long_name = None
            if parts and len(sums) == 1:
                checksum = sums.pop()
                chars = b"".join(p[1:11] + p[14:26] + p[28:32] for p in reversed(parts))
                text = chars.decode("utf-16-le", "replace").split("\x00", 1)[0].rstrip("\uffff")
                if deleted:
                    # The first byte of the short name is lost; exactly one byte value gives the stored checksum.
                    match = [c for c in range(256) if lfn_checksum(bytes([c]) + sfn[1:]) == checksum]
                    if match and (match[0] in SFN_CHARS):
                        long_name = text
                elif lfn_checksum(sfn) == checksum:
                    long_name = text
            ntres = e[12]
            if long_name:
                name, reliable = long_name, True
            elif deleted:
                name, reliable = "?" + _sfn_name(b"_" + sfn[1:], ntres)[1:], False
            else:
                name, reliable = _sfn_name(sfn, ntres), True
            hi, = struct.unpack_from("<H", e, 20)
            lo, = struct.unpack_from("<H", e, 26)
            size, = struct.unpack_from("<I", e, 28)
            first_cluster = (hi << 16 | lo) if self.bits == 32 else lo
            is_dir = bool(attr & ATTR_DIRECTORY)
            entry = FsEntry(
                path=path, name_hint=name, name_reliable=reliable, is_dir=is_dir, size=0 if is_dir else size,
                deleted=deleted or in_deleted, record_offset=self._entry_offset(clusters, i),
                times=_entry_times(e),
                details={"first_cluster": first_cluster, "attributes": attr, "short_name_raw": sfn.hex(),
                         "cluster_high_word_zero": self.bits == 32 and hi == 0,
                         "inside_deleted_folder": in_deleted},
            )
            if in_deleted and not deleted:
                entry.details["note"] = "entry itself is intact, but its folder was deleted"
            if is_dir:
                if first_cluster in visited:
                    entry.layout_note = "folder already listed under another path"
                    yield entry
                    continue
                if not entry.deleted:
                    sub, problem = self.chain(first_cluster, self.max_dir_clusters)
                    if problem:
                        self.notes.append(f"folder {entry.full_path}: {problem}")
                    yield entry
                    visited.add(first_cluster)
                    yield from self._walk_dir(self._read_clusters(sub), sub, entry.full_path, False, depth + 1, visited)
                else:
                    sub = self._deleted_dir_clusters(first_cluster)
                    entry.layout_note = ("folder content found in free clusters" if sub
                                         else "folder content not found (first cluster reused or high word cleared)")
                    yield entry
                    if sub:
                        visited.add(first_cluster)
                        yield from self._walk_dir(self._read_clusters(sub), sub, entry.full_path, True, depth + 1,
                                                  visited)
                continue
            self._attach_layout(entry, first_cluster)
            yield entry

    def _attach_layout(self, entry: FsEntry, first: int) -> None:
        size = entry.size
        if size == 0:
            entry.layout, entry.layout_note = "none", "empty file (size 0)"
            return
        needed = ceil_div(size, self.cluster_size)
        if not 2 <= first <= self.max_cluster:
            entry.layout_note = f"first cluster {first} is outside the data area"
            if entry.deleted and entry.details.get("cluster_high_word_zero"):
                entry.layout_note += " (FAT32 high word cleared on deletion)"
            return
        if not entry.deleted:
            clusters, problem = self.chain(first, needed + 1)
            entry.layout = "fat_chain"
            if problem or len(clusters) != needed:
                entry.layout_note = problem or f"chain has {len(clusters)} clusters, size needs {needed}"
        else:
            last = first + needed - 1
            clusters = list(range(first, min(last, self.max_cluster) + 1))
            entry.layout = "single_unit" if needed == 1 else "contiguous_assumed"
            entry.layout_note = ("file fits in one cluster" if needed == 1 else
                                 "cluster chain cleared on deletion; consecutive clusters assumed")
            if last > self.max_cluster:
                entry.layout_note += "; assumed clusters run past the end of the volume"
        entry.extents = extents_from_units(self, clusters, size)
        entry.units_total = len(clusters)
        entry.units_allocated_now = sum(1 for c in clusters if self.is_allocated(c)) if entry.deleted else len(clusters)
        entry.details["clusters"] = f"{clusters[0]}-{clusters[-1]}" if clusters else ""
