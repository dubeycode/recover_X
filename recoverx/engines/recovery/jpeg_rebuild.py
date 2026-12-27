"""Put a photo together again whose pieces lie in different places of a memory card.

The free clusters are the nodes of a graph; an edge means "this cluster can follow that one". Its weight says how badly
the picture fits at the joint. The cheapest path from the photo's header to its last picture block is searched with
the A* algorithm (Dijkstra's, but paths that got further come first) and a binary heap (``heapq``). See docs/31-photo-rebuild.md.

This is the same search as ``native/cpp/src/jpeg_rebuild.cpp``, with the same constants. It is slower, but it works where
Windows refuses the compiled program. Only the bytes given to it are read; nothing is written.
"""

from __future__ import annotations

import heapq
import math
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from recoverx.utils.cancel import NEVER, CancelToken

PROBE_BYTES = 8192  # read at a possible joint before a cluster is accepted or refused
SAMPLE = 1024  # bytes looked at to recognise text and empty space
KEEP_PER_JOINT = 16  # best continuations of one joint that are followed
JOINT_COST = 1.0  # a photo in fewer pieces is more likely
TOLERANCE = 1.75  # how much rougher downwards than sideways a cluster may be at no cost (95 % of right ones are)
PROGRESS = 1.5  # expected cost of the whole way; what is still ahead counts when the next path is chosen
AMBIGUOUS = 1.5  # a second, different photo this close means: do not guess (photos of a burst fit each other well)
RIVAL_STEPS = 40  # after a photo was found, look at least this long for a second one (or as long as the search took)
MAX_TAIL = 1 << 16  # one picture block never needs more
MAX_HEADER = 4 << 20
MAX_NODES = 60_000
MAX_PHOTO = 64 << 20
UNSETTLED = "the time was used up before every other combination was compared"

Extent = tuple[int, int]


@dataclass
class RebuildJob:
    cluster: int  # bytes per cluster
    header: int  # offset of the photo's first byte; the start of a free cluster
    free: list[Extent]  # free clusters to search, ascending; whole clusters only
    expected_size: int = 0  # file size from the deleted record, 0 = not known
    seconds: float = 20.0


@dataclass
class RebuildResult:
    outcome: str  # rebuilt, not_found, ambiguous, unsupported, limit, bad_job
    message: str = ""  # for "rebuilt": empty, or why a better combination is not ruled out
    pieces: list[Extent] = field(default_factory=list)  # in file order; only for "rebuilt"
    length: int = 0
    cost: float = 0.0
    steps: int = 0
    probes: int = 0


# ------------------------------------------------------------------------------------------------ headers
class _Unusable(Exception):
    def __init__(self, outcome: str, message: str) -> None:
        super().__init__(message)
        self.outcome = outcome


@dataclass
class _Component:
    id: int
    h: int
    v: int
    quant: int
    dc_step: int = 1
    dc: list[int] = field(default_factory=list)
    ac: list[int] = field(default_factory=list)


@dataclass
class _Picture:
    components: list[_Component]
    mcus_wide: int
    mcus: int
    restart: int
    data_start: int


_BAD = 0


def _codes(lengths: bytes, symbols: bytes) -> list[tuple[int, int, int]] | None:
    """(code, length, symbol) of a Huffman table, or None when no such code can exist."""
    out, code, index = [], 0, 0
    for length in range(1, 17):
        n = lengths[length - 1]
        if code + n > 1 << length or index + n > len(symbols):
            return None
        out += [(code + k, length, symbols[index + k]) for k in range(n)]
        index += n
        code = (code + n) << 1
    return out


def _dc_table(codes: list[tuple[int, int, int]]) -> list[int]:
    """Next 16 bits -> code length | number of value bits << 5; 0 = no such code."""
    table = [_BAD] * 65536
    for code, length, symbol in codes:
        if symbol <= 11:
            first, span = code << (16 - length), 1 << (16 - length)
            table[first : first + span] = [length | symbol << 5] * span
    return table


def _ac_table(codes: list[tuple[int, int, int]]) -> list[int]:
    """Next 16 bits -> bits to skip (code and value) | places to advance << 5; 0 = not allowed. The end of a block
    advances by 64."""
    table = [_BAD] * 65536
    for code, length, symbol in codes:
        run, size = symbol >> 4, symbol & 15
        if size > 10 or (size == 0 and run not in (0, 15)):
            continue
        advance = 64 if symbol == 0 else run + 1
        first, span = code << (16 - length), 1 << (16 - length)
        table[first : first + span] = [length + size | advance << 5] * span
    return table


def _parse_headers(d: bytes) -> _Picture:
    def cut() -> _Unusable:
        return _Unusable("not_found", "the headers of the photo are not in one piece")

    if d[:2] != b"\xff\xd8":
        raise _Unusable("not_found", "no JPEG header")
    pos, restart, size = 2, 0, None
    tables: dict[int, list[tuple[int, int, int]]] = {}
    quant = [1] * 4
    parts: list[_Component] = []
    while True:
        if pos + 4 > len(d) or d[pos] != 0xFF:
            raise cut()
        marker = d[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        length = int.from_bytes(d[pos + 2 : pos + 4], "big")
        if marker in (0x00, 0x01) or 0xD0 <= marker <= 0xD9 or length < 2 or pos + 2 + length > len(d):
            raise cut()
        body = d[pos + 4 : pos + 2 + length]
        pos += 2 + length
        if marker == 0xC4:
            at = 0
            while at < len(body):
                info, lengths = body[at], body[at + 1 : at + 17]
                symbols = body[at + 17 : at + 17 + sum(lengths)]
                if len(lengths) < 16 or len(symbols) != sum(lengths) or info >> 4 > 1 or info & 15 > 3:
                    raise cut()
                codes = _codes(lengths, symbols)
                if codes is None:
                    raise cut()
                tables[info] = codes
                at += 17 + len(symbols)
        elif marker == 0xDB:
            at = 0
            while at < len(body):
                wide, slot = (2 if body[at] >> 4 else 1), body[at] & 15
                if slot > 3 or len(body) - at - 1 < 64 * wide:
                    raise cut()
                quant[slot] = int.from_bytes(body[at + 1 : at + 1 + wide], "big")
                if not quant[slot]:
                    raise cut()
                at += 1 + 64 * wide
        elif marker == 0xDD:
            if len(body) != 2:
                raise cut()
            restart = int.from_bytes(body, "big")
        elif marker in (0xC0, 0xC1):
            if size is not None or len(body) < 6:
                raise cut()
            if body[0] != 8:
                raise _Unusable("unsupported", "a photo with more than 8 bits per colour")
            height, width, n = int.from_bytes(body[1:3], "big"), int.from_bytes(body[3:5], "big"), body[5]
            size = (width, height)
            if not width or not height or not 1 <= n <= 4 or len(body) != 6 + 3 * n:
                raise cut()
            for i in range(n):
                c = _Component(body[6 + 3 * i], body[7 + 3 * i] >> 4, body[7 + 3 * i] & 15, body[8 + 3 * i])
                if not (1 <= c.h <= 4 and 1 <= c.v <= 4 and c.quant <= 3):
                    raise cut()
                parts.append(c)
        elif marker == 0xC2:
            raise _Unusable("unsupported", "a progressive photo")
        elif 0xC3 <= marker <= 0xCF and marker != 0xC8:
            raise _Unusable("unsupported", "a rare kind of JPEG")
        elif marker == 0xDA:
            if size is None or not body:
                raise cut()
            n = body[0]
            if n != len(parts):
                raise _Unusable("unsupported", "a photo with separately stored colours")
            if len(body) != 4 + 2 * n:
                raise cut()
            made: dict[int, list[int]] = {}
            for i, c in enumerate(parts):
                dc, ac = body[2 + 2 * i] >> 4, body[2 + 2 * i] & 15 | 16
                if body[1 + 2 * i] != c.id:
                    raise cut()
                if dc not in tables or ac not in tables:
                    raise _Unusable("unsupported", "a photo without its own code tables")
                c.dc = made.get(dc) or made.setdefault(dc, _dc_table(tables[dc]))
                c.ac = made.get(ac) or made.setdefault(ac, _ac_table(tables[ac]))
                c.dc_step = quant[c.quant]
            if n == 1:
                parts[0].h = parts[0].v = 1  # stored block by block
            elif sum(c.h * c.v for c in parts) > 10:
                raise cut()
            h, v = 8 * max(c.h for c in parts), 8 * max(c.v for c in parts)
            wide = -(-size[0] // h)
            return _Picture(parts, wide, wide * -(-size[1] // v), restart, pos)


# ------------------------------------------------------------------------------------------------ decoder
class _State:
    """Where decoding stands between two clusters."""

    __slots__ = ("mcu", "prediction", "tail", "bit", "above")

    def __init__(self, width: int, components: int) -> None:
        self.mcu = 0
        self.prediction = [0] * components
        self.tail = b""  # bytes from the start of the first incomplete picture block
        self.bit = 0  # bits of tail[0] already used
        self.above = [0] * (width * components)  # brightness of the lowest block row decoded last, per column and colour

    def copy(self) -> _State:
        s = _State.__new__(_State)
        s.mcu, s.prediction, s.tail, s.bit = self.mcu, self.prediction, self.tail, self.bit
        s.above = self.above[:]
        return s


_MARKER = re.compile(rb"\xff[^\x00]", re.DOTALL)
_MORE, _WRONG, _DONE = 0, 1, 2


class _Decoder:
    def __init__(self, picture: _Picture) -> None:
        self.p = picture
        self.plan = [(i, c.h, c.v, c.dc, c.ac, c.dc_step, 8192 + c.dc_step) for i, c in enumerate(picture.components)]

    def run(self, s: _State, data: bytes, keep: bool) -> tuple[int, int, float, float, int]:
        """Decode as many whole picture blocks as ``data`` (it begins with ``s.tail``) holds.

        Returns (state, position, steps down, steps sideways, blocks compared). ``position``: bytes up to the end of the
        file when done, else where decoding stopped. Steps: sums of the brightness differences between neighbours."""
        p, plan = self.p, self.plan
        wide, total, restart, n_comp = p.mcus_wide, p.mcus, p.restart, len(plan)
        above, prediction, mcu = s.above, s.prediction, s.mcu
        down, side, compared = 0.0, 0.0, 0
        begin, bit = 0, s.bit
        from_bytes = int.from_bytes
        saved = (begin, bit)  # position after the last whole block: start of its segment, bits used of the segment
        first = True
        due = restart > 0 and mcu > 0 and mcu % restart == 0
        while True:
            m = _MARKER.search(data, begin)
            end = m.start() if m else (len(data) - 1 if data.endswith(b"\xff") else len(data))
            end = max(end, begin)
            clean = data[begin:end].replace(b"\xff\x00", b"\xff")
            bits = len(clean) * 8
            padded = clean + bytes(16)
            pos, left, buffer = 0, 0, 0  # next byte, unread bits in `buffer`
            if first:
                first = False
                if bit:
                    if bits:
                        buffer, left, pos = from_bytes(padded[:6], "big"), 48 - bit, 6
                    else:
                        return self._stop(s, data, saved, mcu, prediction, _MORE, keep, down, side, compared)
            goal = min(total, (mcu // restart + 1) * restart) if restart else total
            if due:  # the data before ended after a section, but before the first block behind its restart marker
                goal, due = mcu, False
            problem = -1
            while mcu < goal:
                new = prediction[:]
                step = 0
                column = mcu % wide * n_comp
                lows = []
                for i, h, v, dc, ac, dc_step, limit in plan:
                    value = new[i]
                    top = low = 0
                    for block in range(h * v):
                        if left < 32:
                            buffer = (buffer & ((1 << left) - 1)) << 48 | from_bytes(padded[pos : pos + 6].ljust(6, b"\0"), "big")
                            left += 48
                            pos += 6
                        e = dc[buffer >> (left - 16) & 0xFFFF]
                        if not e:
                            problem = pos * 8 - left
                            break
                        left -= e & 31
                        size = e >> 5
                        if size:
                            left -= size
                            x = buffer >> left & ((1 << size) - 1)
                            value += x if x >> (size - 1) else x - (1 << size) + 1
                            if value * dc_step > limit or value * dc_step < -limit:
                                problem = pos * 8 - left - size
                                break
                        k = 1
                        while k < 64:
                            if left < 32:
                                buffer = (buffer & ((1 << left) - 1)) << 48 | from_bytes(padded[pos : pos + 6].ljust(6, b"\0"), "big")
                                left += 48
                                pos += 6
                            e = ac[buffer >> (left - 16) & 0xFFFF]
                            if not e:
                                problem = pos * 8 - left
                                break
                            left -= e & 31
                            k += e >> 5
                        if problem < 0 and 64 < k < 128 and e >> 5 != 64:
                            problem = pos * 8 - left - 16  # a value outside its block
                        if problem >= 0:
                            break
                        if block < h:
                            top += value
                        if block >= h * (v - 1):
                            low += value
                    if problem >= 0:
                        break
                    new[i] = value
                    lows.append(low * dc_step // h)
                    step += abs(top * dc_step // h - above[column + i])
                used = pos * 8 - left
                if problem >= 0 or used > bits:
                    # Out of data, or data that makes no sense? The bits behind the end are not real.
                    short = used > bits or problem + 16 > bits
                    state = _MORE if short and m is None else _WRONG
                    return self._stop(s, data, saved, mcu, prediction, state, keep, down, side, compared)
                if mcu >= wide and column and compared < wide:  # below the first row, wrong data fits itself
                    down += min(step / 8, 200.0)
                    left_step = 0
                    for i in range(n_comp):
                        left_step += abs(lows[i] - above[column - n_comp + i])
                    side += min(left_step / 8, 200.0)
                    compared += 1
                above[column : column + n_comp] = lows
                prediction = new
                mcu += 1
                saved = (begin, used)
                if pos * 8 - left >= bits and mcu < goal:
                    state = _MORE if m is None else _WRONG
                    return self._stop(s, data, saved, mcu, prediction, state, keep, down, side, compared)
            used = pos * 8 - left
            if bits - used >= 8:
                return self._stop(s, data, saved, mcu, prediction, _WRONG, keep, down, side, compared)
            if m is None:
                return self._stop(s, data, saved, mcu, prediction, _MORE, keep, down, side, compared)
            at = end
            while data[at : at + 2] == b"\xff\xff":
                at += 1
            if at + 2 > len(data):
                return self._stop(s, data, saved, mcu, prediction, _MORE, keep, down, side, compared)
            expected = 0xD9 if mcu == total else 0xD0 + (mcu // restart - 1) % 8
            if data[at + 1] != expected:
                return self._stop(s, data, saved, mcu, prediction, _WRONG, keep, down, side, compared)
            if mcu == total:
                s.mcu = mcu
                return _DONE, at + 2, down, side, compared
            begin = at + 2
            prediction = [0] * n_comp

    def _stop(self, s: _State, data: bytes, saved: tuple[int, int], mcu: int, prediction: list[int], state: int,
              keep: bool, down: float, side: float, compared: int) -> tuple[int, int, float, float, int]:
        begin, used = saved
        raw = begin + self._raw(data, begin, used // 8)
        if len(data) - raw > MAX_TAIL:
            state = _WRONG
        if keep and state == _MORE:
            s.mcu, s.prediction = mcu, prediction
            s.tail, s.bit = data[raw:], used % 8
        return state, raw, down, side, compared

    @staticmethod
    def _raw(data: bytes, begin: int, clean: int) -> int:
        """Position in the stored bytes of byte ``clean`` of the data without stuffing."""
        raw = clean
        while True:
            again = clean + data.count(b"\xff\x00", begin, begin + raw)
            if again == raw:  # not on the 00 of a pair, which was not counted then
                at = begin + raw
                return raw + 1 if raw and data[at - 1 : at + 1] == b"\xff\x00" else raw
            raw = again


# ------------------------------------------------------------------------------------------------ search
class _Node:
    __slots__ = ("state", "cluster", "run_start", "parent", "run_parent", "cost", "clusters", "end", "done", "queued")

    def __init__(self, state: _State, cluster: int, run_start: int, parent: _Node | None, run_parent: _Node | None,
                 cost: float, clusters: int) -> None:
        self.state, self.cluster, self.run_start = state, cluster, run_start
        self.parent, self.run_parent, self.cost, self.clusters = parent, run_parent, cost, clusters
        self.end = 0
        self.done = self.queued = False


_VISIT, _JOINTS, _FINISH = 0, 1, 2


def _usable(data: bytes, restart: bool) -> bool:
    """Can this cluster hold picture data? In coded data FF is followed by 00 (or, if the photo has them, a restart
    marker); text and empty space repeat a few byte values."""
    limit = len(data)
    for m in _MARKER.finditer(data):
        code = data[m.start() + 1]
        if code == 0xFF or (restart and 0xD0 <= code <= 0xD7):
            continue
        if code != 0xD9:
            return False
        limit = m.start()
        break
    sample = data[: min(limit, SAMPLE)]
    return len(sample) < 256 or Counter(sample).most_common(1)[0][1] < len(sample) // 4


class _Search:
    def __init__(self, job: RebuildJob, read: Callable[[int, int], bytes], cancel: CancelToken) -> None:
        self.job, self.cancel, self.size = job, cancel, job.cluster
        self.until = time.monotonic() + job.seconds
        self.steps = self.probes = 0
        self.nodes = 0
        self.heap: list[tuple[float, int, float, int, _Node, int]] = []
        self.order = 0
        self.whole: list[_Node] = []  # complete photos, also those whose turn in the heap has not come
        self.offsets: list[int] = []
        parts = []
        for offset, length in job.free:
            block = read(offset, length)
            if length % self.size or len(block) != length or (self.offsets and offset <= self.offsets[-1]):
                raise _Unusable("bad_job", "the list of free clusters is not usable")
            parts.append(block)
            self.offsets += range(offset, offset + length, self.size)
        self.bytes = b"".join(parts)
        try:
            self.header = self.offsets.index(job.header)
        except ValueError:
            raise _Unusable("bad_job", "the header is not at the start of a free cluster") from None
        start = self.header * self.size
        self.picture = _parse_headers(self.bytes[start : start + MAX_HEADER])
        self.decoder = _Decoder(self.picture)
        self.usable: list[int] | None = None
        self.max_clusters = -(-(job.expected_size or MAX_PHOTO) // self.size)

    def data(self, cluster: int) -> bytes:
        return self.bytes[cluster * self.size : (cluster + 1) * self.size]

    def push(self, cost: float, node: _Node, kind: int, cluster: int = -1) -> None:
        self.order += 1
        ahead = PROGRESS * (1 - node.state.mcu / self.picture.mcus)
        heapq.heappush(self.heap, (cost + ahead, self.order, cost, kind, node, cluster))

    def first_node(self) -> None:
        skip, start = divmod(self.picture.data_start, self.size)
        cluster = self.header + skip
        if cluster >= len(self.offsets):
            return
        state = _State(self.picture.mcus_wide, len(self.picture.components))
        node = _Node(state, cluster, self.header, None, None, 0.0, skip + 1)
        got, at, *_fit = self.decoder.run(state, self.data(cluster)[start:], True)
        if got == _WRONG:
            return
        node.done, node.end = got == _DONE, start + at
        self.follow(node)

    def follow(self, node: _Node) -> None:
        self.nodes += 1
        if node.done:
            if self.size_fits(node):
                self.whole.append(node)
                self.push(node.cost, node, _FINISH)
        elif node.cluster + 1 < len(self.offsets):  # files are written to the next free place, so this is the usual one
            self.push(node.cost, node, _VISIT, node.cluster + 1)
        else:
            self.queue_joints(node)

    def queue_joints(self, node: _Node) -> None:
        """The data stopped making sense after ``node``. Foreign data can go unnoticed for a while, so the joint is
        there or a few clusters earlier."""
        reach = max(12, (64 << 10) // self.size)
        at: _Node | None = node
        for k in range(reach):
            if at is None:
                return
            if not at.queued and not at.done:
                at.queued = True
                self.push(at.cost + JOINT_COST + 1.2 * k / reach, at, _JOINTS)
            at = at.parent

    @staticmethod
    def on_path(node: _Node | None, cluster: int) -> bool:
        while node is not None:
            if node.run_start <= cluster <= node.cluster:
                return True
            node = node.run_parent
        return False

    @staticmethod
    def misfit(down: float, side: float, compared: int) -> float:
        """0 when the blocks fit the row above about as well as they fit each other; +1 for each doubling after that.

        Data in the wrong place is a real picture too: smooth from left to right, but not where it meets the row above."""
        if not compared:
            return 0.0
        cost = max(0.0, math.log2((down / compared + 1) / (side / compared + 1) / TOLERANCE))
        return cost if compared >= 8 else cost * compared / 8

    @staticmethod
    def joint_cost(a: int, b: int) -> float:
        return JOINT_COST + 0.01 * math.log2(1 + abs(b - a)) + (0.25 if b < a else 0.0)

    def visit(self, node: _Node, cluster: int) -> None:
        joint = cluster != node.cluster + 1
        if node.clusters >= self.max_clusters or (not joint and self.on_path(node, cluster)):
            return
        state = node.state.copy()
        tail = state.tail
        got, at, *fit = self.decoder.run(state, tail + self.data(cluster), True)
        self.steps += 1
        if got == _WRONG:
            self.queue_joints(node)
            return
        extra = self.misfit(*fit)
        new = _Node(state, cluster, cluster if joint else node.run_start, node, node if joint else node.run_parent,
                    node.cost + extra + (self.joint_cost(node.cluster, cluster) if joint else 0.0), node.clusters + 1)
        if got == _DONE:
            new.done, new.end = True, max(0, at - len(tail))
        self.follow(new)
        if extra > 0:
            self.queue_joints(node)

    def try_joints(self, node: _Node) -> None:
        """Try every usable cluster as the continuation of ``node`` and keep the best ones."""
        if self.usable is None:
            self.usable = [c for c in range(len(self.offsets)) if _usable(self.data(c), self.picture.restart > 0)]
        before = node.state
        tail = before.tail
        options = []
        for c in self.usable:
            if c == node.cluster + 1 or self.on_path(node, c):
                continue
            self.probes += 1
            if not self.probes & 63:
                self.cancel.raise_if_cancelled()
                if time.monotonic() > self.until:
                    return
            start = c * self.size
            probe = self.bytes[start : start + PROBE_BYTES]
            got, at, *fit = self.decoder.run(before.copy(), tail + probe, False)
            cost = node.cost + self.joint_cost(node.cluster, c) + self.misfit(*fit)
            if got == _WRONG:
                if at < len(tail) + min(self.size, len(probe)):
                    continue
                cost += 0.3  # fine to the end of this cluster, which can be the whole piece
            if fit[2] < 8 and got != _DONE:
                cost += 0.5
            options.append((cost, c))
        for cost, c in heapq.nsmallest(KEEP_PER_JOINT, options):
            self.push(cost, node, _VISIT, c)

    def path(self, node: _Node) -> list[int]:
        out = []
        at: _Node | None = node
        while at is not None:
            out.append(at.cluster)
            at = at.parent
        out += range(out[-1] - 1, self.header - 1, -1)  # the clusters of the headers
        return out[::-1]

    def length(self, node: _Node) -> int:
        return (node.clusters - 1) * self.size + node.end

    def content(self, node: _Node) -> bytes:
        return b"".join(map(self.data, self.path(node)))[: self.length(node)]

    def size_fits(self, node: _Node) -> bool:
        size = self.job.expected_size
        return not size or (self.length(node) <= size and node.clusters == self.max_clusters)

    def out_of_time(self, why: str) -> RebuildResult:
        """The best whole photo so far, if there is one and no other comes close to it."""
        if not self.whole:
            return RebuildResult("limit", why)
        best = min(self.whole, key=lambda n: n.cost)
        content = self.content(best)
        if any(n.cost <= best.cost + AMBIGUOUS and self.content(n) != content for n in self.whole):
            return RebuildResult("ambiguous", "several combinations of pieces fit equally well")
        return self.answer(best, UNSETTLED)

    def run(self) -> RebuildResult:
        self.first_node()
        best: _Node | None = None
        last_step = 0
        while self.heap:
            _key, _order, cost, kind, node, cluster = heapq.heappop(self.heap)
            self.cancel.raise_if_cancelled()
            if best is not None:
                if cost > best.cost + AMBIGUOUS:
                    continue
                if self.steps > last_step:
                    break
            if time.monotonic() > self.until:
                return self.out_of_time("the time for this photo is used up")
            if self.nodes > MAX_NODES:
                return self.out_of_time("the search for this photo needs too much memory")
            if kind == _VISIT:
                self.visit(node, cluster)
            elif kind == _JOINTS:
                self.try_joints(node)
            elif best is None:
                best, last_step = node, self.steps + max(RIVAL_STEPS, self.steps)
            elif self.content(best) != self.content(node):  # two copies of one photo are no contradiction
                return RebuildResult("ambiguous", "several combinations of pieces fit equally well")
        if best is None:
            return RebuildResult("not_found", "no combination of pieces gives a whole photo")
        return self.answer(best, "")

    def answer(self, best: _Node, message: str) -> RebuildResult:
        pieces: list[Extent] = []
        clusters = self.path(best)
        for i, c in enumerate(clusters):
            n = self.size if i + 1 < len(clusters) else best.end
            at = self.offsets[c]
            if not n:
                continue
            if pieces and sum(pieces[-1]) == at:
                pieces[-1] = (pieces[-1][0], pieces[-1][1] + n)
            else:
                pieces.append((at, n))
        return RebuildResult("rebuilt", message, pieces, self.length(best), best.cost)


def rebuild_jpeg(job: RebuildJob, read: Callable[[int, int], bytes], cancel: CancelToken = NEVER) -> RebuildResult:
    """``read(offset, length)`` returns bytes of the image. Raises ``OperationCancelled``."""
    try:
        search = _Search(job, read, cancel)
    except _Unusable as exc:
        return RebuildResult(exc.outcome, str(exc))
    result = search.run()
    result.steps, result.probes = search.steps, search.probes
    return result
