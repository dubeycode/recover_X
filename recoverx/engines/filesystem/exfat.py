"""exFAT parser: directory entry sets, allocation bitmap, FAT chains, deleted sets.

How exFAT deletes a file
------------------------
- Every entry of the file's entry set (File 0x85, Stream Extension 0xC0, File
  Name 0xC1...) gets its InUse bit cleared: 0x85 -> 0x05, 0xC0 -> 0x40,
  0xC1 -> 0x41. Name, size, timestamps and first cluster stay readable.
- The clusters are marked free in the **allocation bitmap**. Files written in
  one piece carry the NoFatChain flag and never had a FAT chain: their layout is
  fully known from first cluster + length. For fragmented files the FAT chain
  is used; drivers may or may not clear it, so it is checked before use.

The entry-set checksum is recomputed with the InUse bits restored: a match
proves the deleted record was not partly overwritten.

Reference: Microsoft "exFAT file system specification" (2019).
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

from recoverx.engines.allocation import (
    Region, RegionKind, Run, bitmap_runs, ceil_div, clip_to_source, regions_from_units,
)
from recoverx.engines.filesystem.common import RECORD_ERRORS, FsEntry, FsError, Volume, extents_from_units
from recoverx.sources.base import ByteSource

ENTRY = 32
MAX_DEPTH = 64
MAX_DIR_BYTES = 256 << 20  # the largest folder the exFAT specification allows
EOC = 0xFFFFFFFF
BAD = 0xFFFFFFF7


def set_checksum(entries: bytes) -> int:
    c = 0
    for i, b in enumerate(entries):
        if i in (2, 3):
            continue
        c = ((((c & 1) << 15) | (c >> 1)) + b) & 0xFFFF
    return c


def exfat_time(ts: int, ten_ms: int = 0, utc_off: int = 0) -> str | None:
    if ts == 0:
        return None
    try:
        dt = datetime(1980 + (ts >> 25), (ts >> 21) & 0xF, (ts >> 16) & 0x1F, (ts >> 11) & 0x1F, (ts >> 5) & 0x3F,
                      min(59, (ts & 0x1F) * 2 + ten_ms // 100))
    except ValueError:
        return None
    if utc_off & 0x80:
        minutes = ((utc_off & 0x7F) - (0x80 if utc_off & 0x40 else 0)) * 15
        return dt.replace(tzinfo=timezone(timedelta(minutes=minutes))).isoformat(sep=" ")
    return dt.strftime("%Y-%m-%d %H:%M:%S") + " (local time)"


class ExfatVolume(Volume):
    kind = "exFAT"

    def __init__(self, source: ByteSource, offset: int = 0) -> None:
        super().__init__(source, offset)
        bs = source.read_at(offset, 512)
        if len(bs) < 512 or bs[3:11] != b"EXFAT   " or bs[510:512] != b"\x55\xaa":
            raise FsError("no exFAT boot sector")
        (vol_len, fat_off, fat_len, heap_off, count, root, _serial, rev, flags, bps_shift, spc_shift,
         nfats) = struct.unpack_from("<QIIIIIIHHBBB", bs, 72)
        if not 9 <= bps_shift <= 12 or spc_shift > 25 - bps_shift or nfats not in (1, 2):
            raise FsError("implausible exFAT sector/cluster shift or FAT count")
        self.bps = 1 << bps_shift
        self.cluster_size = self.bps << spc_shift
        self.volume_bytes = vol_len * self.bps
        self.fat_offset = offset + (fat_off + (fat_len if nfats == 2 and flags & 1 else 0)) * self.bps
        self.fat_length = fat_len * self.bps
        self.heap_offset = offset + heap_off * self.bps
        self.cluster_count = count
        self.max_cluster = count + 1
        self.root_cluster = root
        self.max_dir_clusters = max(1, MAX_DIR_BYTES // self.cluster_size)
        self.revision = f"{rev >> 8}.{rev & 0xFF}"
        if not 2 <= root <= self.max_cluster:
            raise FsError("root directory cluster outside the cluster heap")
        self._fat = source.read_at(self.fat_offset, min(self.fat_length, (self.max_cluster + 1) * 4))
        self._bitmap = b""
        self.label = ""
        self._bitmap_loaded = False
        self._load_bitmap()

    # --------------------------------------------------------------- primitives
    def fat_entry(self, cluster: int) -> int:
        i = cluster * 4
        if i + 4 > len(self._fat):
            return EOC
        return struct.unpack_from("<I", self._fat, i)[0]

    def chain(self, first: int, limit: int) -> tuple[list[int], str]:
        out: list[int] = []
        seen: set[int] = set()
        c = first
        while True:
            if not 2 <= c <= self.max_cluster:
                return out, f"chain points outside the cluster heap ({c})"
            if c in seen:
                return out, "chain loops"
            seen.add(c)
            out.append(c)
            if len(out) >= limit:
                return out, ""
            nxt = self.fat_entry(c)
            if nxt == EOC:
                return out, ""
            if nxt == BAD:
                return out, "chain reaches a bad cluster"
            if nxt == 0:
                return out, "chain reaches a free FAT entry"
            c = nxt

    def _clusters(self, first: int, length: int, no_fat_chain: bool) -> tuple[list[int], str, str]:
        """Clusters holding ``length`` bytes from ``first``: (clusters, layout, problem).

        ``length`` comes from the disk and may be anything, so it is compared with the volume before a list is built.
        """
        n = max(1, ceil_div(length, self.cluster_size))
        if n > self.cluster_count:
            return [], "none", f"the recorded size ({length} bytes) is larger than the volume"
        if no_fat_chain:
            clusters = self._consecutive(first, n)
            problem = "" if len(clusters) == n else "the recorded clusters run past the end of the volume"
            return clusters, "no_fat_chain", problem
        clusters, problem = self.chain(first, n)
        if not problem and len(clusters) < n:
            problem = f"chain ends after {len(clusters)} of {n} clusters"
        return clusters, "fat_chain", problem

    def _consecutive(self, first: int, n: int) -> list[int]:
        """``n`` clusters from ``first`` on, cut at the end of the cluster heap."""
        return list(range(first, min(first + n, self.max_cluster + 1))) if first >= 2 else []

    def _read(self, clusters: list[int]) -> bytes:
        return b"".join(self.source.read_at(self.unit_offset(c), self.cluster_size) for c in clusters)

    def _load_bitmap(self) -> None:
        clusters, _problem = self.chain(self.root_cluster, self.max_dir_clusters)
        raw = self._read(clusters)
        for i in range(0, len(raw), ENTRY):
            t = raw[i]
            if t == 0x00:
                break
            if t == 0x81 and not raw[i + 1] & 1:  # first allocation bitmap
                first, length = struct.unpack_from("<IQ", raw, i + 20)
                length = min(length, ceil_div(self.cluster_count, 8))
                cl, _layout, prob = self._clusters(first, length, False)
                if prob:  # the bitmap file is written contiguously by every formatter seen so far
                    cl = self._consecutive(first, ceil_div(length, self.cluster_size))
                self._bitmap = self._read(cl)[:length]
                self._bitmap_loaded = True
            elif t == 0x83:
                n = raw[i + 1]
                self.label = raw[i + 2 : i + 2 + 2 * min(n, 11)].decode("utf-16-le", "replace")
        if not self._bitmap_loaded:
            raise FsError("allocation bitmap entry not found in the root directory")
        if len(self._bitmap) * 8 < self.cluster_count:
            self.notes.append("allocation bitmap shorter than the cluster count; missing clusters treated as allocated")

    # ---------------------------------------------------------------- Volume API
    @property
    def size(self) -> int:
        return self.volume_bytes

    @property
    def unit_size(self) -> int:
        return self.cluster_size

    def first_unit(self) -> int:
        return 2

    def unit_count(self) -> int:
        return self.max_cluster + 1

    def unit_offset(self, unit: int) -> int:
        return self.heap_offset + (unit - 2) * self.cluster_size

    def unit_of(self, offset: int) -> int | None:
        if offset < self.heap_offset:
            return None
        c = 2 + (offset - self.heap_offset) // self.cluster_size
        return c if c <= self.max_cluster else None

    def is_allocated(self, unit: int) -> bool:
        i = unit - 2
        if i < 0 or i // 8 >= len(self._bitmap):
            return True
        return bool(self._bitmap[i // 8] >> (i % 8) & 1)

    def allocation_runs(self) -> Iterator[Run]:
        return bitmap_runs(self._bitmap, self.cluster_count)

    def regions(self) -> list[Region]:
        regions = [Region(self.offset, self.heap_offset - self.offset, RegionKind.METADATA,
                          "exFAT boot region and FAT")]
        regions += regions_from_units(self.heap_offset, self.cluster_size, self.allocation_runs())
        tail = self.heap_offset + self.cluster_count * self.cluster_size
        end = self.offset + self.volume_bytes
        if end > tail:
            regions.append(Region(tail, end - tail, RegionKind.UNALLOCATED, "volume slack after the cluster heap"))
        return clip_to_source(regions, self.source.size)

    def describe(self) -> dict[str, object]:
        return {**super().describe(), "clusters": self.cluster_count, "free_clusters": self.free_units(), "label": self.label,
                "revision": self.revision}

    # --------------------------------------------------------------- directories
    def entries(self) -> Iterator[FsEntry]:
        clusters, problem = self.chain(self.root_cluster, self.max_dir_clusters)
        if problem:
            self.notes.append(f"root directory: {problem}")
        yield from self._walk(self._read(clusters), clusters, "/", False, 0, {self.root_cluster})

    def _entry_offset(self, clusters: list[int], index: int) -> int:
        pos = index * ENTRY
        return self.unit_offset(clusters[pos // self.cluster_size]) + pos % self.cluster_size

    def _walk(self, raw: bytes, clusters: list[int], path: str, in_deleted: bool, depth: int,
              visited: set[int]) -> Iterator[FsEntry]:
        """Records of one folder and, below it, of every folder not walked yet (``visited`` is shared, so damaged
        links between folders cannot make the walk repeat itself)."""
        if depth > MAX_DEPTH:
            self.notes.append(f"folder depth limit reached at {path}")
            return
        n = len(raw) // ENTRY
        i = 0
        while i < n:
            t = raw[i * ENTRY]
            if t == 0x00:
                break
            if t not in (0x85, 0x05):
                i += 1
                continue
            deleted = t == 0x05
            secondary = raw[i * ENTRY + 1]
            if not 2 <= secondary <= 18 or i + secondary >= n:
                i += 1
                continue
            set_raw = bytearray(raw[i * ENTRY : (i + 1 + secondary) * ENTRY])
            types = [set_raw[k * ENTRY] for k in range(secondary + 1)]
            want_stream, want_name = (0x40, 0x41) if deleted else (0xC0, 0xC1)
            if types[1] != want_stream or types[2] != want_name:
                i += 1  # set partly overwritten by newer entries
                continue
            if deleted:
                for k in range(secondary + 1):  # restore the InUse bits the deletion cleared
                    set_raw[k * ENTRY] |= 0x80
            stored_sum, = struct.unpack_from("<H", set_raw, 2)
            intact = set_checksum(bytes(set_raw)) == stored_sum
            record_offset = self._entry_offset(clusters, i)
            try:
                entry = self._entry(bytes(set_raw), secondary, path, deleted or in_deleted, intact, record_offset)
            except RECORD_ERRORS as exc:
                self.note_bad_record(f"directory entry at 0x{record_offset:X}", exc)
                i += 1 + secondary
                continue
            if in_deleted and not deleted:
                entry.details["note"] = "entry itself is intact, but its folder was deleted"
            i += 1 + secondary
            if entry.is_dir:
                first = int(entry.details["first_cluster"])
                if first in visited:
                    entry.layout_note = "folder already listed under another path"
                    yield entry
                    continue
                length = max(int(entry.details["data_length"]), 1)
                if length > MAX_DIR_BYTES:
                    sub, problem = [], f"the recorded folder size ({length} bytes) is not possible"
                else:
                    sub, _layout, problem = self._clusters(first, length, bool(entry.details["no_fat_chain"]))
                usable = bool(sub) and not problem
                if entry.deleted:
                    usable = usable and not any(self.is_allocated(c) for c in sub)
                    entry.layout_note = ("folder content found in free clusters" if usable else
                                         "folder content not usable (clusters reused or chain unusable)")
                elif problem:
                    self.notes.append(f"folder {entry.full_path}: {problem}")
                yield entry
                if usable or not entry.deleted:
                    visited.add(first)
                    yield from self._walk(self._read(sub), sub, entry.full_path, entry.deleted, depth + 1, visited)
                continue
            yield entry

    def _entry(self, s: bytes, secondary: int, path: str, deleted: bool, intact: bool, record_offset: int) -> FsEntry:
        attrs, = struct.unpack_from("<H", s, 4)
        created, modified, accessed = struct.unpack_from("<III", s, 8)
        c10, m10, cutc, mutc, autc = struct.unpack_from("<BBBBB", s, 20)
        flags = s[ENTRY + 1]
        name_len = s[ENTRY + 3]
        valid_len, = struct.unpack_from("<Q", s, ENTRY + 8)
        first, data_len = struct.unpack_from("<IQ", s, ENTRY + 20)
        chars = b"".join(s[k * ENTRY + 2 : k * ENTRY + 32] for k in range(2, secondary + 1))
        name = chars.decode("utf-16-le", "replace")[:name_len]
        complete_name = len(chars) // 2 >= name_len and name_len > 0
        is_dir = bool(attrs & 0x10)
        times = {k: v for k, v in (("created", exfat_time(created, c10, cutc)),
                                   ("modified", exfat_time(modified, m10, mutc)),
                                   ("accessed", exfat_time(accessed, 0, autc))) if v}
        entry = FsEntry(path=path, name_hint=name or "?", name_reliable=complete_name and (intact or not deleted),
                        is_dir=is_dir, size=0 if is_dir else data_len, deleted=deleted, record_offset=record_offset,
                        times=times,
                        details={"first_cluster": first, "data_length": data_len, "valid_data_length": valid_len,
                                 "no_fat_chain": bool(flags & 2), "attributes": attrs, "entry_set_checksum_ok": intact})
        if deleted and not intact:
            entry.details["note"] = "entry-set checksum does not match: record partly overwritten; name not trusted"
        if not is_dir:
            self._attach_layout(entry, first, data_len, bool(flags & 2), valid_len)
        return entry

    def _attach_layout(self, entry: FsEntry, first: int, length: int, no_fat_chain: bool, valid_len: int) -> None:
        if length == 0:
            entry.layout_note = "empty file (size 0)"
            return
        if not 2 <= first <= self.max_cluster:
            entry.layout_note = f"first cluster {first} is outside the cluster heap"
            return
        clusters, layout, problem = self._clusters(first, length, no_fat_chain)
        if layout == "none":
            entry.layout_note = problem
            return
        if problem:
            if entry.deleted and layout == "fat_chain":  # chain cleared or reused: fall back to the assumption
                needed = ceil_div(length, self.cluster_size)
                clusters = self._consecutive(first, needed)
                layout, problem = "contiguous_assumed", f"FAT chain unusable ({problem}); consecutive clusters assumed"
                if len(clusters) < needed:
                    problem += "; they run past the end of the volume"
            entry.layout_note = problem
        else:
            entry.layout_note = {"no_fat_chain": "contiguous (NoFatChain flag: layout known)",
                                 "fat_chain": "FAT chain intact"}[layout]
        entry.layout = layout
        entry.extents = extents_from_units(self, clusters, length)
        entry.units_total = len(clusters)
        entry.units_allocated_now = (sum(1 for c in clusters if self.is_allocated(c)) if entry.deleted
                                     else len(clusters))
        if valid_len < length:
            entry.details["note"] = f"only the first {valid_len} bytes were ever written (ValidDataLength)"
        entry.details["clusters"] = f"{clusters[0]}-{clusters[-1]}" if clusters else ""
