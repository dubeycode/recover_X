"""Scan sessions: pause, cancel, crash, continue; source identity; error codes."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

import pytest

from conftest import make_jpeg, make_mp4, make_png
from recoverx.core import errors
from recoverx.core.config import AppConfig
from recoverx.database.repository import Repository
from recoverx.engines.recovery.deep_engine import DeepScanEngine
from recoverx.engines.filesystem.volumes import open_layout
from recoverx.services import recovery_service, session
from recoverx.services.case_service import CaseService
from recoverx.services.recovery_service import RecoveryService
from recoverx.services.scan_service import ScanService
from recoverx.sources.base import BytesSource
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.utils.process import is_running, own_identity
from tools.rx_images import FatImage

CHUNK = 256 * 1024


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(recovery_service, "CHECKPOINT_SECONDS", 0.0)
    cfg = AppConfig(data_dir=tmp_path / "data", allow_same_volume_export=True, chunk_size=CHUNK)
    cfg.ensure_dirs()
    repo = Repository(cfg.db_path)
    case = CaseService(repo, "tester").create_case(
        customer_reference="c", device_reference="", authorized_by="owner", authorization_scope="card",
        owner_authorization_confirmed=True)
    scans = ScanService(repo, cfg)
    recovery = RecoveryService(repo, cfg, scans)
    src = scans.register_image_source(case.id, card().save(tmp_path / "card.img"))
    return cfg, repo, case, scans, recovery, src


def card() -> FatImage:
    """Deleted files spread over the card, two of them identical, plus a file that still exists."""
    img = FatImage()
    files = {"/A.JPG": make_jpeg(200, 150, seed=1), "/B.PNG": make_png(), "/C.JPG": make_jpeg(300, 200, seed=2),
             "/D.JPG": make_jpeg(200, 150, seed=1), "/E.MP4": make_mp4(300_000), "/F.JPG": make_jpeg(100, 80, seed=5)}
    for i, (name, data) in enumerate(files.items()):
        img.add_file(name, data, start=200 + i * 1500)
    img.add_file("/KEEP.JPG", make_jpeg(100, 80, seed=9), start=200 + len(files) * 1500)
    for name in files:
        img.delete(name)
    return img


def rows(repo, scan_id):
    """Results without the scan's own number."""
    cols = ("recovery_id", "filename", "file_type", "source_offset", "file_size", "content_hash", "recovery_status",
            "completeness", "original_name", "duplicate_of")
    out = [dict(r) for r in repo.query("SELECT * FROM findings WHERE scan_id=? ORDER BY id", (scan_id,))]
    index = {r["id"]: i for i, r in enumerate(out)}
    return [{**{c: str(r[c]).replace(f"REC-{scan_id}-", "REC-") for c in cols},
             "duplicate_of": index.get(r["duplicate_of"])} for r in out]


# ------------------------------------------------------------------------------ continue
@pytest.mark.parametrize("stop_after", [1, 2, 3, 4, 5])
def test_a_continued_scan_gives_the_same_results_as_an_undisturbed_one(env, stop_after):
    _cfg, repo, case, _scans, recovery, src = env
    whole = recovery.deep_scan(case.id, src.id)
    assert whole.candidates == 6

    token, seen = CancelToken(), []
    first = recovery.deep_scan(case.id, src.id, cancel=token,
                               on_candidate=lambda c: (seen.append(c), len(seen) == stop_after and token.cancel()))
    assert (first.status, first.candidates) == ("cancelled", stop_after)
    scan = recovery.resumable_scan(case.id, src.id)
    assert scan and scan["id"] == first.scan_id

    second = recovery.resume_scan(case.id, scan["id"])
    assert (second.status, second.scan_id) == ("completed", first.scan_id)
    assert rows(repo, first.scan_id) == rows(repo, whole.scan_id)
    for key in ("bytes_scanned", "signature_hits", "rejected_signatures", "scanned_regions", "candidates",
                "by_status", "named_from_metadata", "embedded_skipped"):
        assert second.stats[key] == whole.stats[key], key
    assert recovery.resumable_scan(case.id, src.id) is None  # complete now
    assert repo.one("SELECT COUNT(*) n FROM scan_checkpoints")["n"] == 0


def test_engine_can_continue_from_every_checkpoint():
    raw = card().raw()
    src = BytesSource(raw)
    settings = recovery_service.CarveSettings(chunk_size=2 << 20)
    states, found = [], []
    DeepScanEngine(settings).scan(src, open_layout(src), found.append, on_checkpoint=states.append)
    want = [(c.recovery_id, c.byte_offset, c.sha256, c.duplicate_of) for c in found]
    assert len(states) > 5
    for state in states:
        done = state["carve"]["candidates"]
        known: dict[str, int] = {}
        for i, c in enumerate(found[:done]):
            known.setdefault(c.sha256, i)
        rest: list = []
        DeepScanEngine(settings).scan(src, open_layout(src), rest.append, resume=state, known_hashes=known)
        assert [(c.recovery_id, c.byte_offset, c.sha256, c.duplicate_of) for c in rest] == want[done:]


def test_a_scan_is_not_continued_on_changed_content_or_settings(env):
    cfg, _repo, case, _scans, recovery, src = env
    token = CancelToken()
    scan = recovery.deep_scan(case.id, src.id, cancel=token, on_candidate=lambda _c: token.cancel())
    cfg.jpeg_max_bytes //= 2
    assert recovery.resumable_scan(case.id, src.id) is None
    with pytest.raises(errors.SessionError, match="settings") as exc:
        recovery.resume_scan(case.id, scan.scan_id)
    assert exc.value.code == "SESSION_NOT_RESUMABLE" and exc.value.session_id == scan.scan_id
    cfg.jpeg_max_bytes *= 2

    path = cfg.data_dir.parent / "card.img"
    raw = bytearray(path.read_bytes())
    raw[-10] ^= 1
    path.write_bytes(raw)
    again = recovery.resume_scan(case.id, scan.scan_id)
    assert again.status == "failed" and "differs" in again.error
    with pytest.raises(errors.SessionError):
        recovery.resume_scan(case.id, 999)


def test_a_finished_scan_cannot_be_continued(env):
    _cfg, _repo, case, _scans, recovery, src = env
    done = recovery.deep_scan(case.id, src.id)
    with pytest.raises(errors.SessionError):
        recovery.resume_scan(case.id, done.scan_id)


# ------------------------------------------------------------------------------ pause
def test_pause_stops_the_work_and_resume_goes_on(env):
    _cfg, repo, case, _scans, recovery, src = env
    token, seen, first_found, result = CancelToken(), [], threading.Event(), []

    def found(c):
        seen.append(c)
        if len(seen) == 1:
            token.pause()
            first_found.set()

    worker = threading.Thread(target=lambda: result.append(
        recovery.deep_scan(case.id, src.id, on_candidate=found, cancel=token)))
    worker.start()
    assert first_found.wait(20)
    for _ in range(200):
        row = repo.one("SELECT status, session_state FROM scans")
        if row["session_state"] == "PAUSED":
            break
        worker.join(0.05)
    assert (row["status"], row["session_state"]) == ("running", "PAUSED")
    worker.join(0.3)
    assert worker.is_alive() and len(seen) == 1
    repo.audit(case.id, "other_work", "tester")  # the database is not locked by the paused scan
    token.resume()
    worker.join(30)
    assert result[0].status == "completed" and len(seen) == 6
    assert repo.one("SELECT session_state FROM scans")["session_state"] == "SCAN_COMPLETED"


def test_cancel_wakes_a_paused_worker():
    token, stopped = CancelToken(), threading.Event()

    def work():
        with pytest.raises(errors.OperationCancelled):
            token.raise_if_cancelled()
        stopped.set()

    token.pause()
    threading.Thread(target=work).start()
    assert not stopped.wait(0.1)
    token.cancel()
    assert stopped.wait(5)


def test_the_shared_default_token_cannot_be_cancelled():
    with pytest.raises(RuntimeError):
        NEVER.cancel()
    with pytest.raises(RuntimeError):
        NEVER.pause()


# ------------------------------------------------------------------------------ crash
def test_scan_of_a_killed_program_is_closed_and_can_be_continued(env):
    """Really kill a second program in the middle of a scan."""
    cfg, repo, case, _scans, recovery, src = env
    code = f"""
import os, time
from pathlib import Path
from recoverx.core.config import AppConfig
from recoverx.database.repository import Repository
from recoverx.services import recovery_service as rs
from recoverx.services.scan_service import ScanService
rs.CHECKPOINT_SECONDS = 0.0
cfg = AppConfig(data_dir=Path({str(cfg.data_dir)!r}), chunk_size={CHUNK})
repo = Repository(cfg.db_path)
seen = []
def found(c):
    seen.append(c)
    if len(seen) == 3:
        print(os.getpid(), flush=True)
        time.sleep(60)
rs.RecoveryService(repo, cfg, ScanService(repo, cfg)).deep_scan({case.id}, {src.id}, on_candidate=found)
"""
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert int(child.stdout.readline())
        owner = repo.one("SELECT owner FROM scans")["owner"]
        ScanService(repo, cfg)  # another RecoverX starts: the scan is alive and must be left alone
        assert repo.one("SELECT status FROM scans")["status"] == "running"
    finally:
        child.kill()
        child.wait()
    # python.exe of a virtual environment is only a launcher; the real program ends a moment after it.
    deadline = time.monotonic() + 20
    while is_running(owner) and time.monotonic() < deadline:
        time.sleep(0.05)
    ScanService(repo, cfg)
    row = repo.one("SELECT * FROM scans")
    assert (row["status"], row["session_state"], row["findings_count"]) == ("failed", "INTERRUPTED", 3)
    assert row["error_message"] == session.INTERRUPTED_MESSAGE
    resumed = recovery.resume_scan(case.id, row["id"])
    whole = recovery.deep_scan(case.id, src.id)
    assert resumed.status == "completed" and rows(repo, resumed.scan_id) == rows(repo, whole.scan_id)


def test_process_identity():
    assert is_running(own_identity())
    assert not is_running(f"{os.getpid()}:1") and not is_running(None) and not is_running("nonsense")


def test_only_allowed_state_changes(env):
    _cfg, repo, case, _scans, recovery, src = env
    done = recovery.quick_scan(case.id, src.id)
    s = session.ScanSession(repo, done.scan_id, session.SessionState.SCAN_COMPLETED)
    with pytest.raises(RuntimeError, match="not allowed"):
        s.move(session.SessionState.SCANNING)


# ------------------------------------------------------------------------------ source identity
def test_touched_but_unchanged_image_is_accepted_after_a_full_check(env):
    cfg, repo, case, _scans, recovery, src = env
    path = cfg.data_dir.parent / "card.img"
    os.utime(path, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    messages = []
    assert recovery.quick_scan(case.id, src.id, progress=messages.append).status == "completed"
    assert any("complete SHA-256" in m for m in messages)
    messages.clear()
    recovery.quick_scan(case.id, src.id, progress=messages.append)
    assert not any("complete SHA-256" in m for m in messages)  # remembered


def test_touched_and_changed_image_is_refused_even_when_no_sample_changed(env, monkeypatch):
    from recoverx.services import source_identity

    cfg, repo, case, _scans, recovery, src = env
    path = cfg.data_dir.parent / "card.img"
    with repo.transaction() as conn:  # a source registered by an older version
        conn.execute("UPDATE sources SET fingerprint_json=NULL")
    raw = bytearray(path.read_bytes())
    raw[source_identity.SAMPLE_BYTES + 100] ^= 0xFF
    path.write_bytes(raw)
    result = recovery.quick_scan(case.id, src.id)
    assert result.status == "failed" and "differs" in result.error


def test_every_error_class_has_its_own_code():
    classes, todo = [], [errors.RecoverXError]
    while todo:
        c = todo.pop()
        classes.append(c)
        todo += c.__subclasses__()
    codes = [c.code for c in classes]
    assert len(codes) == len(set(codes))
    e = errors.InsufficientStorageError("full", details="d")
    assert e.as_dict()["code"] == "INSUFFICIENT_STORAGE" and str(e) == "full" and e.retryable


# ------------------------------------------------------------------------------ user interface
def test_pause_and_continue_buttons(env):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication

    from recoverx.ui.context import AppContext
    from recoverx.ui.pages.sd_scan import SdScanPage

    cfg, _repo, case, _scans, _recovery, src = env
    app = QApplication.instance() or QApplication([])
    ctx = AppContext(cfg)
    ctx.set_active_case(case)
    page = SdScanPage(ctx)
    page.refresh()
    assert page.resume_btn.isHidden() and page.pause_btn.isHidden()
    token = CancelToken()
    ctx.recovery.deep_scan(case.id, src.id, cancel=token, on_candidate=lambda _c: token.cancel())
    page.refresh()
    assert not page.resume_btn.isHidden()
    page.resume_scan()
    page.toggle_pause()
    assert not page.pause_btn.isHidden() and page.pause_btn.text() == "Resume"
    page.toggle_pause()
    assert page.pause_btn.text() == "Pause"
    from test_ui_smoke import _wait

    _wait(app, page)
    assert "Deep scan finished: 6 file(s) found" in page.op_lbl.text()
    assert page.resume_btn.isHidden()
