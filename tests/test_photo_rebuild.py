"""Split photos: the search for their pieces, alone and inside Quick Scan and Deep Scan."""

from __future__ import annotations

import hashlib
import random
from functools import cache

import pytest

from recoverx import native
from recoverx.core.errors import OperationCancelled
from recoverx.engines.carving.carver import CarveSettings
from recoverx.engines.filesystem.volumes import open_layout
from recoverx.engines.recovery import jpeg_rebuild, photo_rebuild
from recoverx.engines.recovery.deep_engine import DeepScanEngine
from recoverx.engines.recovery.jpeg_rebuild import RebuildJob, RebuildResult, rebuild_jpeg
from recoverx.engines.recovery.metadata_engine import MetadataRecoveryEngine
from recoverx.engines.recovery.photo_rebuild import PhotoRebuilder, parse_answer, window
from recoverx.sources.base import BytesSource
from recoverx.sources.disk_image import DiskImageSource
from recoverx.utils.cancel import NEVER, CancelToken
from tools.measure_photo_rebuild import KINDS, photo
from tools.rx_images import ExfatImage, FatImage

CLUSTER = 4096


@cache
def picture(seed: int, kind: str = "baseline", size=(640, 480)) -> bytes:
    return photo(seed, KINDS[kind], size)


def clusters_of(data: bytes) -> list[bytes]:
    return [data[i : i + CLUSTER].ljust(CLUSTER, b"\0") for i in range(0, len(data), CLUSTER)]


def search(space: bytes, header: int, **options) -> RebuildResult:
    options.setdefault("seconds", 60)  # a slow build server must not change the result
    return rebuild_jpeg(RebuildJob(CLUSTER, header, [(0, len(space))], **options), lambda o, n: space[o : o + n])


def content(space: bytes, result: RebuildResult) -> bytes:
    return b"".join(space[o : o + n] for o, n in result.pieces)


# ------------------------------------------------------------------------------------------------ the search
@pytest.mark.parametrize("kind", KINDS)
def test_two_photos_written_in_turns_are_separated(kind):
    a, b = picture(1, kind), picture(2, kind)
    ca, cb = clusters_of(a), clusters_of(b)
    space = b"".join([*ca[:5], *cb[:4], bytes(CLUSTER), *ca[5:], *cb[4:]])
    for header, original in ((0, a), (5 * CLUSTER, b)):
        r = search(space, header)
        assert r.outcome == "rebuilt" and content(space, r) == original
        assert len(r.pieces) == 2 and r.length == len(original)


def test_pieces_in_the_wrong_order_are_found():
    c = clusters_of(picture(3))
    space = b"".join([*c[8:], random.Random(1).randbytes(2 * CLUSTER), *c[:4], b"text " * 1638 + b"xx", *c[4:8]])
    r = search(space, (len(c) - 8 + 2) * CLUSTER)
    assert r.outcome == "rebuilt" and content(space, r) == picture(3) and len(r.pieces) == 3


@pytest.mark.parametrize("fill", ["other photo", "random", "zeros"])
def test_photo_with_an_overwritten_piece_is_never_called_whole(fill):
    c, other = clusters_of(picture(4)), clusters_of(picture(5))
    c[6:9] = {"other photo": other[6:9], "random": [random.Random(k).randbytes(CLUSTER) for k in range(3)],
              "zeros": [bytes(CLUSTER)] * 3}[fill]
    r = search(b"".join([*c, *other[10:16]]), 0, seconds=6)
    assert r.outcome in ("not_found", "limit", "ambiguous") and not r.pieces


@pytest.mark.parametrize("seed", range(4))
def test_photos_of_a_burst_are_not_mixed_up(seed):
    a, b = (photo(seed * 10 + n, KINDS["restart markers"], (640, 480), scene=seed) for n in (1, 2))
    ca, cb = clusters_of(a), clusters_of(b)
    space = b"".join([*ca[:5], *cb[:4], *ca[5:], *cb[4:]])
    for header, original in ((0, a), (5 * CLUSTER, b)):
        r = search(space, header)
        assert (r.outcome == "rebuilt" and content(space, r) == original) or r.outcome == "ambiguous"


def test_a_second_copy_of_a_piece_is_no_contradiction():
    c = clusters_of(picture(6))
    space = b"".join([*c[:6], bytes(CLUSTER), *c[6:], bytes(CLUSTER), *c[6:]])
    r = search(space, 0)
    assert r.outcome == "rebuilt" and content(space, r) == picture(6)


def test_recorded_size_must_match():
    c = clusters_of(picture(7))
    space = b"".join([*c[:6], bytes(CLUSTER), *c[6:]])
    size = len(picture(7))
    assert search(space, 0, expected_size=size).outcome == "rebuilt"
    assert search(space, 0, expected_size=size + 2 * CLUSTER, seconds=3).outcome != "rebuilt"


def test_kinds_that_are_not_supported_are_named():
    progressive = photo(8, {"progressive": True}, (320, 240))
    space = b"".join(clusters_of(progressive))
    assert search(space, 0).outcome == "unsupported"
    assert search(b"\xff\xd8\xff" + bytes(CLUSTER - 3), 0).outcome == "not_found"
    assert search(space, 100).outcome == "bad_job"


def test_damaged_input_never_breaks_the_search():
    good = b"".join(clusters_of(photo(9, {"restart_marker_rows": 1}, (160, 120))))
    for seed in range(150):
        rnd, bad = random.Random(seed), bytearray(good)
        for _ in range(rnd.randrange(1, 12)):
            bad[rnd.randrange(len(bad) if seed % 2 else 700)] = rnd.choice((0, 0xFF, 0xD9, rnd.randrange(256)))
        r = search(bytes(bad), 0, seconds=1)
        assert r.outcome in ("rebuilt", "not_found", "ambiguous", "unsupported", "limit")


def test_search_can_be_cancelled():
    cancel = CancelToken()
    cancel.cancel()
    space = b"".join(clusters_of(picture(1)))
    with pytest.raises(OperationCancelled):
        rebuild_jpeg(RebuildJob(CLUSTER, 0, [(0, len(space))]), lambda o, n: space[o : o + n], cancel)


@pytest.mark.parametrize("kind", KINDS)
def test_a_cluster_may_end_anywhere(kind):
    data = picture(11, kind, (160, 96))
    p = jpeg_rebuild._parse_headers(data)
    decoder = jpeg_rebuild._Decoder(p)
    assert data.count(b"\xff\x00", p.data_start) > 5  # the difficult places
    for cut in range(p.data_start, len(data)):
        state = jpeg_rebuild._State(p.mcus_wide, len(p.components))
        assert decoder.run(state, data[p.data_start : cut], True)[0] == jpeg_rebuild._MORE, cut
        got = decoder.run(state, state.tail + data[cut:], True)[0]
        assert got == jpeg_rebuild._DONE and state.mcu == p.mcus, cut


def photo_with_a_gap() -> bytes:
    c = clusters_of(picture(1, "restart markers"))
    return b"".join([*c[:5], bytes(CLUSTER), *c[5:]])


def stopped_search(space: bytes, second: bool) -> RebuildResult:
    """Time runs out as soon as one whole photo (or a second, different one) is known, before its turn has come."""
    s = jpeg_rebuild._Search(RebuildJob(CLUSTER, 0, [(0, len(space))], 0, 60), lambda o, n: space[o : o + n], NEVER)
    follow = s.follow

    def watched(node):
        follow(node)
        if node.done:
            if second:
                s.whole.append(node.parent)  # a shorter one: different content at the same cost
                node.parent.cost = node.cost
            s.until = 0

    s.follow = watched
    return s.run()


def test_whole_photo_found_when_the_time_ends_is_returned_with_a_note():
    space = photo_with_a_gap()
    r = stopped_search(space, second=False)
    assert r.outcome == "rebuilt" and content(space, r) == picture(1, "restart markers")
    assert "before every other combination" in r.message and r.message in photo_rebuild.layout_note(r)
    r = stopped_search(space, second=True)
    assert r.outcome == "ambiguous" and not r.pieces
    assert search(space, 0, seconds=-1).outcome == "limit"


@pytest.mark.parametrize("mode", ["quick", "deep"])
def test_unfinished_comparison_means_low_confidence(mode, monkeypatch):
    raw, wanted = split_card("fat16")
    at = {raw.index(d[:CLUSTER]): d for d in wanted.values()}

    def answer(self, volume, header, expected_size=0):
        data = at[header]
        pieces, done = [], 0
        while done < len(data):
            offset = raw.index(data[done : done + CLUSTER])
            n = min(CLUSTER, len(data) - done)
            pieces.append((offset, n))
            done += n
        return RebuildResult("rebuilt", jpeg_rebuild.UNSETTLED, pieces, len(data))

    monkeypatch.setattr(PhotoRebuilder, "rebuild", answer)
    src, found = BytesSource(raw), []
    (MetadataRecoveryEngine() if mode == "quick" else DeepScanEngine()).scan(src, open_layout(src), found.append)
    photos = [c for c in found if c.metadata.get("layout") == "reassembled"]
    assert {c.original_name for c in photos} == set(wanted)
    assert all(c.confidence.value == "low" and "time was used up" in c.metadata["layout_note"] for c in photos)


# ------------------------------------------------------------------------------------------------ choice of clusters
def test_window_takes_the_nearest_free_clusters():
    free = [(0, 40), (100, 30), (200, 100)]
    assert window(free, 10, 110, 50, 20) == [(30, 10), (100, 30), (200, 30)]
    assert window(free, 10, 0, 1000, 1000) == free
    assert window(free, 10, 290, 1000, 0) == [(290, 10)]
    for not_free in (40, 90, 130, 300, 105):
        assert window(free, 10, not_free, 10, 10) is None


# ------------------------------------------------------------------------------------------------ the compiled program
JOB = RebuildJob(10, 100, [(100, 30), (130, 20), (200, 100)])


def test_answer_of_the_program_is_read():
    r = parse_answer("status rebuilt\nlength 55\npiece 100 40\npiece 210 15\ncost 1.5\nwork 7 8\nend\n", JOB)
    assert r == RebuildResult("rebuilt", "", [(100, 40), (210, 15)], 55, 1.5, 7, 8)
    assert parse_answer("status not_found\nmessage no way\nlength 0\nend\n", JOB).message == "no way"


@pytest.mark.parametrize("answer", [
    "", "status rebuilt\nlength 40\npiece 100 40\n", "status fine\nend\n", "status bad_job\nend\n",
    "status rebuilt\nlength 41\npiece 100 40\nend\n",  # length does not add up
    "status rebuilt\nlength 20\npiece 200 20\nend\n",  # does not start with the header
    "status rebuilt\nlength 60\npiece 100 60\nend\n",  # runs into a cluster that is not free
    "status rebuilt\nlength 20\npiece 100 10\npiece 205 10\nend\n", "status rebuilt\nlength x\nend\n",
])
def test_unusable_answers_are_refused(answer):
    assert parse_answer(answer, JOB) is None


def test_blocked_program_is_replaced_by_the_python_version(tmp_path, monkeypatch):
    c = clusters_of(picture(1))
    image = tmp_path / "card.img"
    image.write_bytes(b"".join([*c[:5], bytes(CLUSTER), *c[5:]]))
    calls = []

    def refused(*args, **kwargs):
        calls.append(args)
        raise OSError(22, "An Application Control policy has blocked this file")

    monkeypatch.setattr(photo_rebuild, "_blocked", "")
    monkeypatch.setattr(native, "program", lambda name: tmp_path / "rx_rebuild.exe")
    monkeypatch.setattr(photo_rebuild.subprocess, "Popen", refused)
    with DiskImageSource(image) as src:
        rebuilder = PhotoRebuilder(src)
        for _ in range(2):
            assert rebuilder._search([(0, src.size)], CLUSTER, 0, 0).outcome == "rebuilt"
    assert len(calls) == 1  # not started again and again
    assert "blocked" in photo_rebuild.program_status()


@pytest.mark.skipif(native.program("rx_rebuild") is None, reason="native program not built")
def test_program_and_python_version_agree(tmp_path):
    for kind in KINDS:
        for seed in range(1, 5):
            c, other = clusters_of(picture(seed, kind)), clusters_of(picture(seed + 20, kind))
            lost = [] if seed < 4 else [random.Random(seed).randbytes(CLUSTER)]
            space = b"".join([*c[:5], *other[:4], *lost, *c[5 + len(lost):], *other[4:]])
            image = tmp_path / f"Karte ä {seed}.img"
            image.write_bytes(space)
            job = RebuildJob(CLUSTER, 0, [(0, len(space))], 0, 30)
            with DiskImageSource(image) as src:
                fast = photo_rebuild.run_program(src, job)
                slow = rebuild_jpeg(job, src.read_at)
            if fast is None and photo_rebuild._blocked:
                pytest.skip(photo_rebuild._blocked)
            assert fast is not None and (fast.outcome == "rebuilt") == (slow.outcome == "rebuilt") == (not lost)
            assert fast.pieces == slow.pieces


@pytest.mark.skipif(native.program("rx_rebuild") is None, reason="native program not built")
@pytest.mark.parametrize("kind", KINDS)
def test_program_accepts_every_cluster_size(tmp_path, kind):
    data = picture(11, kind, (320, 240))
    image = tmp_path / "card.img"
    image.write_bytes(data + bytes(2000))
    with DiskImageSource(image) as src:
        for cluster in range(1000, 2000, 9):
            size = -(-len(data) // cluster) * cluster
            r = photo_rebuild.run_program(src, RebuildJob(cluster, 0, [(0, size)], 0, 30))
            if r is None and photo_rebuild._blocked:
                pytest.skip(photo_rebuild._blocked)
            assert r is not None and r.outcome == "rebuilt" and r.pieces == [(0, len(data))], cluster


# ------------------------------------------------------------------------------------------------ inside the scans
def split_card(image: str) -> tuple[bytes, dict[str, bytes]]:
    """Two deleted photos in pieces, one of them around a file that still exists."""
    a, b = picture(1), picture(2)
    na, nb = len(clusters_of(a)), len(clusters_of(b))
    img = ExfatImage() if image == "exfat" else FatImage(size=32 << 20, cluster_size=CLUSTER, fat_bits=16)
    first = img.free_run(1)[0] if image == "exfat" else img.free_clusters(1)[0]
    first += 4
    plan_a = [*range(first, first + 6), *range(first + 20, first + 20 + na - 6)]
    plan_b = [*range(first + 6, first + 14), *range(first + 20 + na, first + 20 + na + nb - 8)]
    img.add_file("/first photo.jpg", a, clusters=plan_a)
    img.add_file("/second photo.jpg", b, clusters=plan_b)
    img.add_file("/still here.bin", random.Random(3).randbytes(5 * CLUSTER), clusters=[*range(first + 14, first + 19)])
    options = {"clear_fat": True} if image == "exfat" else {}
    img.delete("/first photo.jpg", **options)
    img.delete("/second photo.jpg", **options)
    return img.raw(mbr=True), {"first photo.jpg": a, "second photo.jpg": b}


@pytest.mark.parametrize("mode", ["quick", "deep"])
@pytest.mark.parametrize("image", ["fat16", "exfat"])
def test_scans_put_split_photos_together(image, mode):
    raw, wanted = split_card(image)
    src = BytesSource(raw)
    engine = MetadataRecoveryEngine() if mode == "quick" else DeepScanEngine()
    found = []
    stats = engine.scan(src, open_layout(src), found.append)
    photos = {c.original_name: c for c in found if c.metadata.get("layout") == "reassembled"}
    assert set(photos) == set(wanted) and stats.photos_rebuilt == 2
    for name, original in wanted.items():
        c = photos[name]
        assert c.sha256 == hashlib.sha256(original).hexdigest() and c.estimated_size == len(original)
        assert b"".join(raw[o : o + n] for o, n in c.extents) == original
        assert (c.recovery_status.value, c.confidence.value, c.completeness.value) == ("recoverable", "medium", "unknown")
        assert "separate pieces" in c.failure_reason and c.allocation_status.value == "unallocated"
    assert any("2 of 2" in n for n in stats.notes)


def test_without_a_record_confidence_is_low_and_it_can_be_switched_off():
    raw, wanted = split_card("fat16")
    layout = open_layout(BytesSource(raw))
    raw = bytearray(raw)
    root = layout.volumes[0].root_offset
    raw[root : root + layout.volumes[0].root_bytes] = bytes(layout.volumes[0].root_bytes)  # no directory any more
    src = BytesSource(bytes(raw))
    found = []
    DeepScanEngine().scan(src, open_layout(src), found.append)
    photos = [c for c in found if c.metadata.get("layout") == "reassembled"]
    assert {c.sha256 for c in photos} == {hashlib.sha256(d).hexdigest() for d in wanted.values()}
    assert all(c.confidence.value == "low" and c.original_name is None for c in photos)
    found.clear()
    DeepScanEngine(CarveSettings(rebuild_photos=False)).scan(src, open_layout(src), found.append)
    assert found and not [c for c in found if c.recovery_status.value == "recoverable"]


def test_time_for_one_scan_is_limited():
    raw, _wanted = split_card("fat16")
    src = BytesSource(raw)
    volume = open_layout(src).volumes[0]
    header = raw.index(picture(1)[:200])
    rebuilder = PhotoRebuilder(src, scan_seconds=0.001)
    assert rebuilder.rebuild(volume, header) is not None
    assert rebuilder.rebuild(volume, header) is None
    assert (rebuilder.stats.tried, rebuilder.stats.skipped) == (1, 1) and "not tried" in rebuilder.stats.notes()[1]
