"""Rebuild split photos during a scan: choose the free clusters to search, run the search, check its answer.

The search itself exists twice with the same rules: as the compiled program ``rx_rebuild`` (fast, and a process of its own,
so damaged data cannot take RecoverX down) and in Python (``jpeg_rebuild``). The program is used when it is there and
Windows lets it run; otherwise the Python version does the work with a smaller search area.
"""

from __future__ import annotations

import bisect
import logging
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from recoverx import native
from recoverx.engines.filesystem.common import Volume
from recoverx.engines.recovery.jpeg_rebuild import Extent, RebuildJob, RebuildResult, rebuild_jpeg
from recoverx.sources.base import ByteSource
from recoverx.sources.disk_image import DiskImageSource
from recoverx.utils.cancel import NEVER, CancelToken

log = logging.getLogger(__name__)

AHEAD, BEHIND = 64 << 20, 16 << 20  # free space searched after and before the photo's header
PYTHON_CLUSTERS = 2048  # the slower version looks at no more clusters than this after the header, a quarter before it
SCAN_SECONDS = 900.0  # all photos of one scan together
LAYOUT = "reassembled"

_blocked = ""  # why the program cannot be used in this session, found out at its first start


@dataclass
class RebuildStats:
    tried: int = 0
    rebuilt: int = 0
    skipped: int = 0  # not tried, because the time for this scan was used up

    def notes(self) -> list[str]:
        out = []
        if self.tried:
            out.append(f"Split photos: {self.rebuilt} of {self.tried} damaged-looking photo(s) were put together from "
                       "separate pieces.")
        if self.skipped:
            out.append(f"{self.skipped} damaged-looking photo(s) were not tried: the time for putting photos together was "
                       "used up.")
        return out


def layout_note(found: RebuildResult) -> str:
    note = f"put together from {len(found.pieces)} pieces found in free clusters"
    return f"{note}; {found.message}" if found.message else note


@dataclass
class PhotoRebuilder:
    source: ByteSource
    cancel: CancelToken = NEVER
    seconds: float = 20.0  # per photo
    scan_seconds: float = SCAN_SECONDS
    say: Callable[[], None] | None = None  # called before each photo
    stats: RebuildStats = field(default_factory=RebuildStats)
    _free: dict[int, list[Extent]] = field(default_factory=dict)
    _used: float = 0.0

    def rebuild(self, volume: Volume, header: int, expected_size: int = 0) -> RebuildResult | None:
        """The pieces of the photo that starts at ``header`` (absolute offset), or None."""
        free = self._free_ranges(volume)
        if window(free, volume.unit_size, header, volume.unit_size, 0) is None:
            return None  # not at the start of a free cluster
        if self._used >= self.scan_seconds:
            self.stats.skipped += 1
            return None
        self.stats.tried += 1
        if self.say:
            self.say()
        begin = time.monotonic()
        try:
            result = self._search(free, volume.unit_size, header, expected_size)
        finally:
            self._used += time.monotonic() - begin
        log.info("photo rebuild", extra={"fields": {"header": header, "outcome": result.outcome, "steps": result.steps,
                                                    "seconds": round(time.monotonic() - begin, 1)}})
        return result if result.outcome == "rebuilt" and len(result.pieces) > 1 else None

    def _search(self, free: list[Extent], unit: int, header: int, size: int) -> RebuildResult:
        if isinstance(self.source, DiskImageSource):
            near = window(free, unit, header, AHEAD, BEHIND)
            if near is not None:
                result = run_program(self.source, RebuildJob(unit, header, near, size, self.seconds), self.cancel)
                if result is not None:
                    return result
        near = window(free, unit, header, min(AHEAD, PYTHON_CLUSTERS * unit), min(BEHIND, PYTHON_CLUSTERS * unit // 4))
        return rebuild_jpeg(RebuildJob(unit, header, near or [], size, self.seconds), self.source.read_at, self.cancel)

    def _free_ranges(self, volume: Volume) -> list[Extent]:
        ranges = self._free.get(volume.offset)
        if ranges is None:
            unit, start = volume.unit_size, volume.unit_offset(volume.first_unit())
            ranges = []
            for first, count, allocated in volume.allocation_runs():
                at = start + first * unit
                count = min(count, max(0, self.source.size - at) // unit)
                if count and not allocated:
                    ranges.append((at, count * unit))
            self._free[volume.offset] = ranges
        return ranges


def window(free: list[Extent], unit: int, header: int, ahead: int, behind: int) -> list[Extent] | None:
    """The free clusters nearest to ``header``: ``ahead`` bytes from it on and ``behind`` bytes before it."""
    i = bisect.bisect_right(free, (header, sys.maxsize)) - 1
    if i < 0 or header >= sum(free[i]) or (header - free[i][0]) % unit:
        return None
    ahead, behind = ahead // unit * unit, behind // unit * unit
    out: list[Extent] = []
    at, k = header, i
    while ahead > 0 and k < len(free):
        at = max(at, free[k][0])
        n = min(ahead, sum(free[k]) - at)
        out.append((at, n))
        ahead -= n
        k += 1
    before: list[Extent] = []
    k = i
    while behind > 0 and k >= 0:
        end = min(header, sum(free[k]))
        n = min(behind, end - free[k][0])
        if n:
            before.append((end - n, n))
        behind -= n
        k -= 1
    before.reverse()
    if before and sum(before[-1]) == out[0][0]:
        start, n = before.pop()
        out[0] = (start, n + out[0][1])
    return before + out


# ------------------------------------------------------------------------------------------------ the program
def program_status() -> str:
    """One line for the About page and diagnostics."""
    if _blocked:
        return f"Python version ({_blocked})"
    return "compiled program" if native.program("rx_rebuild") else "Python version (program not built)"


def run_program(source: DiskImageSource, job: RebuildJob, cancel: CancelToken = NEVER) -> RebuildResult | None:
    """Let ``rx_rebuild`` do the search. None when it is not there, cannot run, or gives no usable answer."""
    global _blocked
    path = native.program("rx_rebuild")
    image = str(source.path.absolute())
    if path is None or _blocked or "\n" in image or "\r" in image:
        return None
    text = "\n".join([f"image {image}", f"cluster {job.cluster}", f"header {job.header}", f"size {job.expected_size}",
                      f"seconds {job.seconds}", *(f"free {o} {n}" for o, n in job.free), "end", ""])
    try:
        process = subprocess.Popen([str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:  # for example refused by Windows Smart App Control
        _blocked = f"the program could not be started: {exc.strerror or exc}"
        log.warning("rx_rebuild not usable: %s", exc)
        return None
    data: bytes | None = text.encode("utf-8", "surrogatepass")
    until = time.monotonic() + job.seconds + 15
    try:
        while True:
            try:
                out, _ = process.communicate(data, timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                data = None  # already handed over
                cancel.raise_if_cancelled()
                if time.monotonic() > until:
                    log.warning("rx_rebuild did not answer in time")
                    return None
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    result = parse_answer(out.decode("utf-8", "replace"), job) if process.returncode == 0 else None
    if result is None:
        log.warning("rx_rebuild gave no usable answer (exit %s)", process.returncode)
    return result


def parse_answer(text: str, job: RebuildJob) -> RebuildResult | None:
    """Read the answer. Pieces outside the clusters of the job make the whole answer invalid."""
    result = RebuildResult("")
    complete = False
    try:
        for line in text.splitlines():
            key, _, rest = line.partition(" ")
            if key == "status":
                result.outcome = rest
            elif key == "message":
                result.message = rest
            elif key == "length":
                result.length = int(rest)
            elif key == "piece":
                offset, length = map(int, rest.split())
                result.pieces.append((offset, length))
            elif key == "cost":
                result.cost = float(rest)
            elif key == "work":
                result.steps, result.probes = map(int, rest.split())
            elif key == "end":
                complete = True
    except ValueError:
        return None
    if not complete or result.outcome not in ("rebuilt", "not_found", "ambiguous", "unsupported", "limit"):
        return None
    if result.outcome == "rebuilt":
        if not result.pieces or sum(n for _o, n in result.pieces) != result.length or result.pieces[0][0] != job.header:
            return None
        for offset, length in result.pieces:
            i = bisect.bisect_right(job.free, (offset, sys.maxsize)) - 1
            if length <= 0 or i < 0 or (offset - job.free[i][0]) % job.cluster:
                return None
            while length > 0:  # neighbouring ranges of the job may be one piece
                if i >= len(job.free) or not job.free[i][0] <= offset < sum(job.free[i]):
                    return None
                n = min(length, sum(job.free[i]) - offset)
                offset, length, i = offset + n, length - n, i + 1
    return result
