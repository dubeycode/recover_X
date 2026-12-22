"""Synthetic, unencrypted disk images for developing and proving the recovery engine.

Each builder writes a real on-disk layout from the published specifications
(Microsoft FAT32 / exFAT specifications, kernel.org ext4 disk layout), stores
developer-owned test files, and can delete them **the way the real drivers do**:

- ``FatImage.delete(style="windows")``: first byte of every entry -> 0xE5,
  FAT32 first-cluster high word cleared, cluster chain freed in both FATs.
- ``FatImage.delete(style="linux")``: like Windows but the high word is kept.
- ``FatImage.delete(style="wipe_entry")``: the directory entries are zeroed
  completely (no metadata left - like tools that compact the directory).
- ``ExfatImage.delete()``: InUse bit cleared in every entry of the set, clusters
  freed in the allocation bitmap; the FAT is left alone (``clear_fat=True`` to
  zero it as well).
- ``Ext4Image.delete()``: previous directory entry's rec_len swallows the
  entry, inode freed with dtime set, size and extent tree cleared, blocks freed
  in the block bitmap (``keep_extents=True`` models an inode whose extents
  survived, e.g. an orphan after a crash).

Content is never erased by a deletion - exactly like real filesystems. Nothing
here is used by the application at run time.
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

SECTOR = 512


def _ceil(a: int, b: int) -> int:
    return -(-a // b)


def with_mbr(fs: bytes, *, start: int = 1 << 20, ptype: int = 0x0C) -> bytes:
    """Wrap a filesystem image in an MBR disk with one partition at ``start``."""
    mbr = bytearray(SECTOR)
    entry = struct.pack("<B3sB3sII", 0, b"\x00\x02\x00", ptype, b"\xfe\xff\xff", start // SECTOR, len(fs) // SECTOR)
    mbr[446:462] = entry
    mbr[510:512] = b"\x55\xaa"
    return bytes(mbr) + bytes(start - SECTOR) + fs


# =============================================================================== FAT
def _lfn_checksum(sfn: bytes) -> int:
    s = 0
    for c in sfn:
        s = (((s & 1) << 7) + (s >> 1) + c) & 0xFF
    return s


def _fat_date_time(ts: float) -> tuple[int, int]:
    t = time.localtime(ts)
    return ((t.tm_year - 1980) << 9 | t.tm_mon << 5 | t.tm_mday,
            t.tm_hour << 11 | t.tm_min << 5 | t.tm_sec // 2)


@dataclass
class _FatDir:
    path: str
    cluster: int  # 0 = FAT12/16 fixed root
    entries: int = 0  # 32-byte slots used


@dataclass
class _FatFile:
    path: str
    slots: list[int]  # absolute offsets of its LFN + SFN directory entries
    clusters: list[int]
    size: int
    is_dir: bool = False


class FatImage:
    """FAT32 (default) or FAT16 image built in memory."""

    def __init__(self, size: int = 40 << 20, cluster_size: int = 512, fat_bits: int = 32, label: str = "RXTEST",
                 timestamp: float = 1_766_400_000.0) -> None:
        self.bits = fat_bits
        self.ts = timestamp
        self.cs = cluster_size
        spc = cluster_size // SECTOR
        total = size // SECTOR
        self.reserved = 32 if fat_bits == 32 else 4
        root_ent = 0 if fat_bits == 32 else 512
        self.root_sectors = _ceil(root_ent * 32, SECTOR)
        fat_sz = 1
        for _ in range(20):
            data = total - self.reserved - 2 * fat_sz - self.root_sectors
            clusters = data // spc
            need = _ceil((clusters + 2) * fat_bits // 8, SECTOR)
            if need == fat_sz:
                break
            fat_sz = need
        self.fat_sz = fat_sz
        self.clusters = (total - self.reserved - 2 * fat_sz - self.root_sectors) // spc
        if fat_bits == 32 and self.clusters < 65525 or fat_bits == 16 and not 4085 <= self.clusters < 65525:
            raise ValueError(f"{self.clusters} clusters do not make a FAT{fat_bits} volume; change size/cluster size")
        self.img = bytearray(total * SECTOR)
        self.fat_off = self.reserved * SECTOR
        self.root_off = self.fat_off + 2 * fat_sz * SECTOR
        self.data_off = self.root_off + self.root_sectors * SECTOR
        bs = bytearray(SECTOR)
        bs[0:3] = b"\xeb\x58\x90"
        bs[3:11] = b"RECOVERX"
        struct.pack_into("<HBHBHHBHHHII", bs, 11, SECTOR, spc, self.reserved, 2, root_ent,
                         total if total < 0x10000 and fat_bits == 16 else 0, 0xF8,
                         fat_sz if fat_bits == 16 else 0, 63, 255, 0, total if not (total < 0x10000 and fat_bits == 16) else 0)
        if fat_bits == 32:
            struct.pack_into("<IHHIHH", bs, 36, fat_sz, 0, 0, 2, 1, 6)
            struct.pack_into("<BBBI11s8s", bs, 64, 0x80, 0, 0x29, 0x12345678, label.ljust(11).encode(), b"FAT32   ")
        else:
            struct.pack_into("<BBBI11s8s", bs, 36, 0x80, 0, 0x29, 0x12345678, label.ljust(11).encode(), b"FAT16   ")
        bs[510:512] = b"\x55\xaa"
        self.img[0:SECTOR] = bs
        if fat_bits == 32:
            fsinfo = bytearray(SECTOR)
            struct.pack_into("<I", fsinfo, 0, 0x41615252)
            struct.pack_into("<III", fsinfo, 484, 0x61417272, 0xFFFFFFFF, 0xFFFFFFFF)
            fsinfo[510:512] = b"\x55\xaa"
            self.img[SECTOR : 2 * SECTOR] = fsinfo
            self.img[6 * SECTOR : 7 * SECTOR] = bs
        self._set_fat(0, 0x0FFFFFF8 if fat_bits == 32 else 0xFFF8)
        self._set_fat(1, 0x0FFFFFFF if fat_bits == 32 else 0xFFFF)
        self.eoc = 0x0FFFFFFF if fat_bits == 32 else 0xFFFF
        self.dirs: dict[str, _FatDir] = {}
        self.files: dict[str, _FatFile] = {}
        if fat_bits == 32:
            self._set_fat(2, self.eoc)
            self.dirs["/"] = _FatDir("/", 2)
        else:
            self.dirs["/"] = _FatDir("/", 0)
        self._sfn_counter = 0

    # ---------------------------------------------------------------- low level
    def _set_fat(self, c: int, v: int) -> None:
        width = self.bits // 8
        for k in range(2):
            off = self.fat_off + k * self.fat_sz * SECTOR + c * width
            self.img[off : off + width] = v.to_bytes(width, "little")

    def fat(self, c: int) -> int:
        width = self.bits // 8
        off = self.fat_off + c * width
        return int.from_bytes(self.img[off : off + width], "little") & (0x0FFFFFFF if self.bits == 32 else 0xFFFF)

    def cluster_off(self, c: int) -> int:
        return self.data_off + (c - 2) * self.cs

    def free_clusters(self, n: int, start: int = 3) -> list[int]:
        out, c = [], start
        while len(out) < n and c <= self.clusters + 1:
            if self.fat(c) == 0:
                out.append(c)
            c += 1
        if len(out) < n:
            raise ValueError("volume full")
        return out

    def _chain(self, clusters: list[int]) -> None:
        for a, b in zip(clusters, clusters[1:]):
            self._set_fat(a, b)
        self._set_fat(clusters[-1], self.eoc)

    def _write(self, clusters: list[int], data: bytes) -> None:
        for i, c in enumerate(clusters):
            part = data[i * self.cs : (i + 1) * self.cs]
            off = self.cluster_off(c)
            self.img[off : off + len(part)] = part

    def _dir_slot(self, d: _FatDir) -> int:
        """Absolute offset of the next free 32-byte slot of folder ``d`` (grows the folder's chain)."""
        per = self.cs // 32
        if d.cluster == 0:
            if d.entries >= self.root_sectors * SECTOR // 32:
                raise ValueError("root directory full")
            off = self.root_off + d.entries * 32
        else:
            chain = [d.cluster]
            while self.fat(chain[-1]) < 0x0FFFFFF8 and self.fat(chain[-1]) not in (0, self.eoc):
                chain.append(self.fat(chain[-1]))
            idx, within = divmod(d.entries, per)
            if idx >= len(chain):
                new = self.free_clusters(1)[0]
                self._set_fat(chain[-1], new)
                self._set_fat(new, self.eoc)
                self.img[self.cluster_off(new) : self.cluster_off(new) + self.cs] = bytes(self.cs)
                chain.append(new)
            off = self.cluster_off(chain[idx]) + within * 32
        d.entries += 1
        return off

    def _short_name(self, name: str) -> tuple[bytes, bool]:
        base, _, ext = name.rpartition(".") if "." in name.strip(".") else (name, "", "")
        ok = (base.upper() == base and ext.upper() == ext and 0 < len(base) <= 8 and len(ext) <= 3
              and all(ch.isalnum() or ch in "_-" for ch in base + ext))
        if ok:
            return base.encode().ljust(8) + ext.encode().ljust(3), False
        self._sfn_counter += 1
        clean = "".join(ch for ch in base.upper() if ch.isalnum())[:6] or "FILE"
        tail = f"~{self._sfn_counter}"
        stem = clean[: 8 - len(tail)] + tail
        e = "".join(ch for ch in ext.upper() if ch.isalnum())[:3]
        return stem.encode().ljust(8) + e.encode().ljust(3), True

    def _add_entry(self, parent: str, name: str, attr: int, first: int, size: int) -> list[int]:
        d = self.dirs[parent]
        sfn, need_lfn = self._short_name(name)
        slots: list[int] = []
        if need_lfn:
            chk = _lfn_checksum(sfn)
            units = name.encode("utf-16-le")
            chars = [units[i : i + 2] for i in range(0, len(units), 2)] + [b"\x00\x00"]
            parts = [chars[i : i + 13] for i in range(0, len(chars), 13)]
            for seq in range(len(parts), 0, -1):
                p = parts[seq - 1] + [b"\xff\xff"] * (13 - len(parts[seq - 1]))
                e = bytearray(32)
                e[0] = seq | (0x40 if seq == len(parts) else 0)
                e[1:11] = b"".join(p[0:5])
                e[11], e[12], e[13] = 0x0F, 0, chk
                e[14:26] = b"".join(p[5:11])
                e[28:32] = b"".join(p[11:13])
                off = self._dir_slot(d)
                self.img[off : off + 32] = e
                slots.append(off)
        date, tm = _fat_date_time(self.ts)
        e = bytearray(32)
        e[0:11] = sfn
        e[11] = attr
        struct.pack_into("<BHHHHHHHI", e, 13, 0, tm, date, date, first >> 16, tm, date, first & 0xFFFF, size)
        off = self._dir_slot(d)
        self.img[off : off + 32] = e
        slots.append(off)
        return slots

    # ------------------------------------------------------------------ public API
    def mkdir(self, path: str) -> None:
        parent, _, name = path.rstrip("/").rpartition("/")
        parent = parent or "/"
        c = self.free_clusters(1)[0]
        self._set_fat(c, self.eoc)
        self.img[self.cluster_off(c) : self.cluster_off(c) + self.cs] = bytes(self.cs)
        slots = self._add_entry(parent, name, 0x10, c, 0)
        self.dirs[path] = _FatDir(path, c)
        date, tm = _fat_date_time(self.ts)
        for i, (n, target) in enumerate(((b".          ", c), (b"..         ", self.dirs[parent].cluster))):
            e = bytearray(32)
            e[0:11], e[11] = n, 0x10
            struct.pack_into("<HHHHHH", e, 14, tm, date, date, target >> 16, tm, date)
            struct.pack_into("<H", e, 26, target & 0xFFFF)
            self.img[self.cluster_off(c) + i * 32 : self.cluster_off(c) + i * 32 + 32] = e
        self.dirs[path].entries = 2
        self.files[path] = _FatFile(path, slots, [c], 0, is_dir=True)

    def add_file(self, path: str, data: bytes, *, clusters: list[int] | None = None, start: int | None = None) -> list[int]:
        """Store ``data``; contiguous free clusters by default, or exactly ``clusters`` (fragmented layouts)."""
        parent, _, name = path.rpartition("/")
        parent = parent or "/"
        n = max(1, _ceil(len(data), self.cs))
        if clusters is None:
            c0 = start or 3
            while True:
                run = list(range(c0, c0 + n))
                if all(self.fat(c) == 0 for c in run):
                    break
                c0 += 1
            clusters = run
        if any(self.fat(c) != 0 for c in clusters):
            raise ValueError("cluster already allocated")
        self._chain(clusters)
        self._write(clusters, data + bytes(n * self.cs - len(data)))
        slots = self._add_entry(parent, name, 0x20, clusters[0] if data else 0, len(data))
        self.files[path] = _FatFile(path, slots, clusters, len(data))
        return clusters

    def overwrite_clusters(self, clusters: list[int], data_byte: int = 0x41, new_name: str | None = None) -> None:
        """Model space reuse: a *new* file takes these (free) clusters and writes its own data."""
        payload = bytes([data_byte]) * (len(clusters) * self.cs)
        if new_name:
            self.add_file(new_name, payload, clusters=clusters)
        else:
            self._chain(clusters)
            self._write(clusters, payload)

    def delete(self, path: str, style: str = "windows") -> None:
        f = self.files[path]
        if style == "wipe_entry":
            # Zeroed entries end the directory listing, so this is only faithful for the folder's last entries.
            parent = path.rpartition("/")[0] or "/"
            d = self.dirs[parent]
            if any(o > f.slots[-1] for other in self.files.values() if other is not f for o in other.slots
                   if (other.path.rpartition("/")[0] or "/") == parent):
                raise ValueError("wipe_entry only supports the last entry of a folder")
            d.entries -= len(f.slots)
        del self.files[path]
        for off in f.slots:
            if style == "wipe_entry":
                self.img[off : off + 32] = bytes(32)  # the entry is gone completely
            else:
                self.img[off] = 0xE5
                if style == "windows" and self.bits == 32 and off == f.slots[-1]:
                    self.img[off + 20 : off + 22] = b"\x00\x00"
        for c in f.clusters:
            self._set_fat(c, 0)

    def raw(self, mbr: bool = False) -> bytes:
        return with_mbr(bytes(self.img)) if mbr else bytes(self.img)

    def save(self, path: Path, mbr: bool = False) -> Path:
        path.write_bytes(self.raw(mbr))
        return path


# ============================================================================= exFAT
def _exfat_checksum(entries: bytes) -> int:
    c = 0
    for i, b in enumerate(entries):
        if i not in (2, 3):
            c = (((c >> 1) | ((c & 1) << 15)) + b) & 0xFFFF
    return c


def _exfat_ts(ts: float) -> int:
    t = time.localtime(ts)
    return ((t.tm_year - 1980) << 25 | t.tm_mon << 21 | t.tm_mday << 16 | t.tm_hour << 11 | t.tm_min << 5
            | t.tm_sec // 2)


class ExfatImage:
    def __init__(self, size: int = 32 << 20, cluster_size: int = 4096, timestamp: float = 1_766_400_000.0) -> None:
        self.cs = cluster_size
        self.ts = timestamp
        total = size // SECTOR
        self.fat_off_s = 128
        spc_shift = (cluster_size // SECTOR).bit_length() - 1
        clusters = (total - self.fat_off_s) // (cluster_size // SECTOR)
        self.fat_len_s = _ceil((clusters + 2) * 4, SECTOR)
        heap_s = _ceil(self.fat_off_s + self.fat_len_s, 64) * 64
        self.clusters = (total - heap_s) // (cluster_size // SECTOR)
        self.heap = heap_s * SECTOR
        self.fat_off = self.fat_off_s * SECTOR
        self.img = bytearray(total * SECTOR)
        bs = bytearray(SECTOR)
        bs[0:3] = b"\xeb\x76\x90"
        bs[3:11] = b"EXFAT   "
        struct.pack_into("<QQIIIIIIHHBBBB", bs, 64, 0, total, self.fat_off_s, self.fat_len_s, heap_s, self.clusters,
                         4, 0x1234ABCD, 0x0100, 0, 9, spc_shift, 1, 0x80)
        bs[510:512] = b"\x55\xaa"
        self.img[0:SECTOR] = bs
        for s in range(1, 9):  # extended boot sectors
            self.img[s * SECTOR + 508 : s * SECTOR + 512] = b"\x00\x00\x55\xaa"
        chk = 0
        for i, b in enumerate(self.img[: 11 * SECTOR]):
            if i in (106, 107, 112):
                continue
            chk = (((chk & 1) << 31) | (chk >> 1)) + b & 0xFFFFFFFF
        self.img[11 * SECTOR : 12 * SECTOR] = struct.pack("<I", chk) * (SECTOR // 4)
        self.img[12 * SECTOR : 24 * SECTOR] = self.img[0 : 12 * SECTOR]
        self._set_fat(0, 0xFFFFFFF8)
        self._set_fat(1, 0xFFFFFFFF)
        self.bitmap_len = _ceil(self.clusters, 8)
        self.files: dict[str, dict] = {}
        self.dirs: dict[str, dict] = {}
        bm_clusters = list(range(2, 2 + _ceil(self.bitmap_len, cluster_size)))
        for c in bm_clusters:
            self._alloc(c)
        self._chain(bm_clusters)
        up = 3 + len(bm_clusters) - 1
        upcase = b"".join(struct.pack("<H", ch) for ch in range(128))
        self._alloc(up)
        self._chain([up])
        self.img[self.coff(up) : self.coff(up) + len(upcase)] = upcase
        root = up + 1
        self._alloc(root)
        self._chain([root])
        self.dirs["/"] = {"clusters": [root], "used": 0}
        label = "RXTEST".encode("utf-16-le")
        self._put("/", bytes([0x83, 6]) + label.ljust(22, b"\0") + bytes(8))
        self._put("/", struct.pack("<BB18xIQ", 0x81, 0, 2, self.bitmap_len))
        up_sum = 0
        for b in upcase:
            up_sum = (((up_sum & 1) << 31) | (up_sum >> 1)) + b & 0xFFFFFFFF
        self._put("/", struct.pack("<B3xI12xIQ", 0x82, up_sum, up, len(upcase)))
        for base in (0, 12 * SECTOR):  # FirstClusterOfRootDirectory in the main and backup boot sector
            struct.pack_into("<I", self.img, base + 96, root)

    def coff(self, c: int) -> int:
        return self.heap + (c - 2) * self.cs

    def _set_fat(self, c: int, v: int) -> None:
        struct.pack_into("<I", self.img, self.fat_off + c * 4, v)

    def fat(self, c: int) -> int:
        return struct.unpack_from("<I", self.img, self.fat_off + c * 4)[0]

    def _bm(self, c: int) -> tuple[int, int]:
        bm = self.coff(2)
        return bm + (c - 2) // 8, 1 << ((c - 2) % 8)

    def _alloc(self, c: int) -> None:
        off, bit = self._bm(c)
        self.img[off] |= bit

    def _free(self, c: int) -> None:
        off, bit = self._bm(c)
        self.img[off] &= ~bit & 0xFF

    def allocated(self, c: int) -> bool:
        off, bit = self._bm(c)
        return bool(self.img[off] & bit)

    def _chain(self, clusters: list[int]) -> None:
        for a, b in zip(clusters, clusters[1:]):
            self._set_fat(a, b)
        self._set_fat(clusters[-1], 0xFFFFFFFF)

    def free_run(self, n: int, start: int = 2) -> list[int]:
        c = start
        while True:
            run = list(range(c, c + n))
            if run[-1] > self.clusters + 1:
                raise ValueError("volume full")
            if not any(self.allocated(x) for x in run):
                return run
            c += 1

    def _put(self, folder: str, entry: bytes) -> int:
        d = self.dirs[folder]
        per = self.cs // 32
        idx, within = divmod(d["used"], per)
        if idx >= len(d["clusters"]):
            raise ValueError("folder full (builder keeps folders to one cluster)")
        off = self.coff(d["clusters"][idx]) + within * 32
        self.img[off : off + 32] = entry
        d["used"] += 1
        return off

    def _entry_set(self, name: str, attrs: int, first: int, length: int, contiguous: bool) -> bytes:
        units = name.encode("utf-16-le")
        n_name = _ceil(len(name), 15)
        ts = _exfat_ts(self.ts)
        primary = bytearray(struct.pack("<BBHH2xIIIBBBBB7x", 0x85, 1 + n_name, 0, attrs, ts, ts, ts, 0, 0, 0, 0, 0))
        stream = struct.pack("<BBBBHHQ4xIQ", 0xC0, 0x01 | (0x02 if contiguous else 0), 0, len(name), 0, 0, length,
                             first, length)
        names = b"".join(struct.pack("<BB", 0xC1, 0) + units[i * 30 : (i + 1) * 30].ljust(30, b"\0")
                         for i in range(n_name))
        raw = bytearray(bytes(primary) + stream + names)
        struct.pack_into("<H", raw, 2, _exfat_checksum(bytes(raw)))
        return bytes(raw)

    def mkdir(self, path: str) -> None:
        parent, _, name = path.rstrip("/").rpartition("/")
        parent = parent or "/"
        c = self.free_run(1)[0]
        self._alloc(c)
        self.img[self.coff(c) : self.coff(c) + self.cs] = bytes(self.cs)
        raw = self._entry_set(name, 0x10, c, self.cs, True)
        offs = [self._put(parent, raw[i : i + 32]) for i in range(0, len(raw), 32)]
        self.dirs[path] = {"clusters": [c], "used": 0}
        self.files[path] = {"offs": offs, "clusters": [c]}

    def add_file(self, path: str, data: bytes, *, clusters: list[int] | None = None) -> list[int]:
        parent, _, name = path.rpartition("/")
        parent = parent or "/"
        n = max(1, _ceil(len(data), self.cs))
        contiguous = clusters is None
        if clusters is None:
            clusters = self.free_run(n)
        for c in clusters:
            self._alloc(c)
        if not contiguous:
            self._chain(clusters)
        padded = data + bytes(n * self.cs - len(data))
        for i, c in enumerate(clusters):
            self.img[self.coff(c) : self.coff(c) + self.cs] = padded[i * self.cs : (i + 1) * self.cs]
        raw = self._entry_set(name, 0x20, clusters[0], len(data), contiguous)
        offs = [self._put(parent, raw[i : i + 32]) for i in range(0, len(raw), 32)]
        self.files[path] = {"offs": offs, "clusters": clusters}
        return clusters

    def delete(self, path: str, *, clear_fat: bool = False) -> None:
        f = self.files.pop(path)
        for off in f["offs"]:
            self.img[off] &= 0x7F
        for c in f["clusters"]:
            self._free(c)
            if clear_fat:
                self._set_fat(c, 0)

    def overwrite_clusters(self, clusters: list[int], data_byte: int = 0x42) -> None:
        for c in clusters:
            self._alloc(c)
            self.img[self.coff(c) : self.coff(c) + self.cs] = bytes([data_byte]) * self.cs

    def raw(self, mbr: bool = False) -> bytes:
        return with_mbr(bytes(self.img), ptype=0x07) if mbr else bytes(self.img)

    def save(self, path: Path, mbr: bool = False) -> Path:
        path.write_bytes(self.raw(mbr))
        return path


# ============================================================================== ext4
@dataclass
class _ExtFile:
    inode: int
    parent: str
    blocks: list[int]
    size: int
    is_dir: bool = False
    dirent_block: int = 0
    dirent_pos: int = 0


class Ext4Image:
    """Single block group, 1 KiB blocks, extents, 256-byte inodes."""

    BS = 1024
    BLOCKS = 8193  # block 0 (boot) + one full group of 8192 blocks (1..8192)
    BPG = 8192
    IPG = 256
    ISZ = 256
    BB, IB, IT = 3, 4, 5

    def __init__(self, timestamp: int = 1_766_400_000, encrypt_feature: bool = False) -> None:
        self.ts = timestamp
        self.img = bytearray(self.BLOCKS * self.BS)
        self.itable_blocks = self.IPG * self.ISZ // self.BS
        self.first_free_block = self.IT + self.itable_blocks
        self.next_inode = 12
        self.files: dict[str, _ExtFile] = {}
        sb = bytearray(1024)
        struct.pack_into("<IIIIIIIIIII", sb, 0, self.IPG, self.BLOCKS, 0, 0, 0, 1, 0, 0, self.BPG, self.BPG, self.IPG)
        struct.pack_into("<IIHHHHHH", sb, 44, timestamp, timestamp, 0, 0xFFFF, 0xEF53, 1, 1, 0)
        struct.pack_into("<I", sb, 76, 1)
        struct.pack_into("<IH", sb, 84, 11, self.ISZ)
        struct.pack_into("<III", sb, 92, 0, 0x2 | 0x40 | (0x10000 if encrypt_feature else 0), 0)
        sb[120:128] = b"rxtest\0\0"
        self.img[1024:2048] = sb
        gd = struct.pack("<IIIHHHH", self.BB, self.IB, self.IT, 0, 0, 0, 0)
        self.img[2 * self.BS : 2 * self.BS + len(gd)] = gd
        for b in range(1, self.first_free_block):
            self._set_block(b, True)
        for i in range(1, 11):
            self._set_inode_bit(i, True)
        root_block = self._alloc_blocks(1)[0]
        self._write_inode(2, 0x41ED, self.BS, [root_block], links=2)
        self._set_inode_bit(2, True)
        self._init_dir_block(root_block, 2, 2)
        self.files["/"] = _ExtFile(2, "", [root_block], self.BS, True)

    # -------------------------------------------------------------- primitives
    def _set_block(self, b: int, used: bool) -> None:
        i = b - 1
        off = self.BB * self.BS + i // 8
        if used:
            self.img[off] |= 1 << (i % 8)
        else:
            self.img[off] &= ~(1 << (i % 8)) & 0xFF

    def block_used(self, b: int) -> bool:
        i = b - 1
        return bool(self.img[self.BB * self.BS + i // 8] >> (i % 8) & 1)

    def _set_inode_bit(self, ino: int, used: bool) -> None:
        i = ino - 1
        off = self.IB * self.BS + i // 8
        if used:
            self.img[off] |= 1 << (i % 8)
        else:
            self.img[off] &= ~(1 << (i % 8)) & 0xFF

    def _alloc_blocks(self, n: int) -> list[int]:
        b = self.first_free_block
        while True:
            run = list(range(b, b + n))
            if run[-1] >= self.BLOCKS:
                raise ValueError("volume full")
            if not any(self.block_used(x) for x in run):
                for x in run:
                    self._set_block(x, True)
                return run
            b += 1

    def _inode_off(self, ino: int) -> int:
        return self.IT * self.BS + (ino - 1) * self.ISZ

    def _write_inode(self, ino: int, mode: int, size: int, blocks: list[int], links: int = 1) -> None:
        raw = bytearray(self.ISZ)
        struct.pack_into("<HHIIIIIHHI", raw, 0, mode, 0, size & 0xFFFFFFFF, self.ts, self.ts, self.ts, 0, 0, links,
                         len(blocks) * 2)
        struct.pack_into("<I", raw, 32, 0x80000)
        extents: list[tuple[int, int, int]] = []
        for lb, pb in enumerate(blocks):
            if extents and extents[-1][1] + extents[-1][2] == pb:
                extents[-1] = (extents[-1][0], extents[-1][1], extents[-1][2] + 1)
            else:
                extents.append((lb, pb, 1))
        if len(extents) > 4:
            raise ValueError("builder supports at most 4 extents per file")
        struct.pack_into("<HHHHI", raw, 40, 0xF30A, len(extents), 4, 0, 0)
        for k, (lb, pb, n) in enumerate(extents):
            struct.pack_into("<IHHI", raw, 52 + k * 12, lb, n, pb >> 32, pb & 0xFFFFFFFF)
        struct.pack_into("<I", raw, 108, size >> 32)
        struct.pack_into("<H", raw, 128, 32)  # i_extra_isize
        struct.pack_into("<I", raw, 0x90, self.ts)  # crtime
        self.img[self._inode_off(ino) : self._inode_off(ino) + self.ISZ] = raw

    def _init_dir_block(self, block: int, ino: int, parent: int) -> None:
        off = block * self.BS
        self.img[off : off + self.BS] = bytes(self.BS)
        struct.pack_into("<IHBB4s", self.img, off, ino, 12, 1, 2, b".\0\0\0")
        struct.pack_into("<IHBB4s", self.img, off + 12, parent, self.BS - 12, 2, 2, b"..\0\0")

    def _add_dirent(self, parent: str, name: str, ino: int, ftype: int) -> tuple[int, int]:
        block = self.files[parent].blocks[0]
        base = block * self.BS
        pos = 0
        while True:
            _i, rec_len, nlen, _t = struct.unpack_from("<IHBB", self.img, base + pos)
            if pos + rec_len >= self.BS:
                break
            pos += rec_len
        need = (8 + len(name.encode()) + 3) & ~3
        used = (8 + nlen + 3) & ~3
        if rec_len - used < need:
            raise ValueError("folder block full (builder keeps folders to one block)")
        struct.pack_into("<H", self.img, base + pos + 4, used)
        new = pos + used
        enc = name.encode()
        struct.pack_into("<IHBB", self.img, base + new, ino, self.BS - new, len(enc), ftype)
        self.img[base + new + 8 : base + new + 8 + len(enc)] = enc
        return block, new

    # -------------------------------------------------------------- public API
    def mkdir(self, path: str) -> None:
        parent, _, name = path.rstrip("/").rpartition("/")
        parent = parent or "/"
        ino = self.next_inode
        self.next_inode += 1
        block = self._alloc_blocks(1)[0]
        self._write_inode(ino, 0x41ED, self.BS, [block], links=2)
        self._set_inode_bit(ino, True)
        self._init_dir_block(block, ino, self.files[parent].inode)
        db, dp = self._add_dirent(parent, name, ino, 2)
        self.files[path] = _ExtFile(ino, parent, [block], self.BS, True, db, dp)

    def add_file(self, path: str, data: bytes, *, blocks: list[int] | None = None) -> list[int]:
        parent, _, name = path.rpartition("/")
        parent = parent or "/"
        n = max(1, _ceil(len(data), self.BS))
        if blocks is None:
            blocks = self._alloc_blocks(n)
        else:
            for b in blocks:
                if self.block_used(b):
                    raise ValueError("block already allocated")
                self._set_block(b, True)
        padded = data + bytes(n * self.BS - len(data))
        for i, b in enumerate(blocks):
            self.img[b * self.BS : (b + 1) * self.BS] = padded[i * self.BS : (i + 1) * self.BS]
        ino = self.next_inode
        self.next_inode += 1
        self._write_inode(ino, 0x81A4, len(data), blocks)
        self._set_inode_bit(ino, True)
        db, dp = self._add_dirent(parent, name, ino, 1)
        self.files[path] = _ExtFile(ino, parent, blocks, len(data), False, db, dp)
        return blocks

    def delete(self, path: str, *, keep_extents: bool = False) -> None:
        f = self.files.pop(path)
        base = f.dirent_block * self.BS
        # Previous entry in the same block swallows this one (ext4_generic_delete_entry).
        pos, prev = 0, None
        while pos < f.dirent_pos:
            prev = pos
            pos += struct.unpack_from("<H", self.img, base + pos + 4)[0]
        my_len = struct.unpack_from("<H", self.img, base + f.dirent_pos + 4)[0]
        if prev is None:
            struct.pack_into("<I", self.img, base + f.dirent_pos, 0)
        else:
            old = struct.unpack_from("<H", self.img, base + prev + 4)[0]
            struct.pack_into("<H", self.img, base + prev + 4, old + my_len)
        off = self._inode_off(f.inode)
        struct.pack_into("<I", self.img, off + 20, self.ts + 3600)  # dtime
        struct.pack_into("<H", self.img, off + 26, 0)  # links
        if not keep_extents:
            struct.pack_into("<I", self.img, off + 4, 0)  # i_size_lo
            struct.pack_into("<I", self.img, off + 108, 0)
            struct.pack_into("<H", self.img, off + 42, 0)  # eh_entries = 0
        self._set_inode_bit(f.inode, False)
        for b in f.blocks:
            self._set_block(b, False)

    def overwrite_blocks(self, blocks: list[int], data_byte: int = 0x43) -> None:
        for b in blocks:
            self._set_block(b, True)
            self.img[b * self.BS : (b + 1) * self.BS] = bytes([data_byte]) * self.BS

    def raw(self, mbr: bool = False) -> bytes:
        return with_mbr(bytes(self.img), ptype=0x83) if mbr else bytes(self.img)

    def save(self, path: Path, mbr: bool = False) -> Path:
        path.write_bytes(self.raw(mbr))
        return path
