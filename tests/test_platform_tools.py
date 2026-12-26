"""Set-up of adb: only Google's exact package is accepted, and a failure leaves nothing behind."""

from __future__ import annotations

import hashlib
import io
import urllib.error
import zipfile

import pytest

from recoverx.adb import platform_tools
from recoverx.adb.adb_client import locate_adb
from recoverx.core.errors import OperationCancelled
from recoverx.utils.cancel import CancelToken


@pytest.fixture
def package(monkeypatch) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name in (*platform_tools.FILES, "fastboot.exe"):
            z.writestr(f"platform-tools/{name}", name * 1000)
    data = out.getvalue()
    monkeypatch.setattr(platform_tools, "SHA256", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(platform_tools, "SIZE", len(data))
    return data


def serve(monkeypatch, data: bytes) -> list[str]:
    urls: list[str] = []

    def urlopen(url, timeout):
        urls.append(url)
        return io.BytesIO(data)

    monkeypatch.setattr(platform_tools.urllib.request, "urlopen", urlopen)
    return urls


def leftovers(folder):
    return [p for p in (folder / "platform-tools").rglob("*") if p.is_file()]


def test_download_installs_only_what_adb_needs(tmp_path, monkeypatch, package):
    urls, seen = serve(monkeypatch, package), []
    adb = platform_tools.install(tmp_path, progress=seen.append)
    assert urls == [platform_tools.URL] and urls[0].startswith("https://dl.google.com/")
    assert sorted(p.name for p in leftovers(tmp_path)) == sorted(platform_tools.FILES)
    assert adb.is_file() and "100 %" in seen[-1]
    assert platform_tools.install(tmp_path) == adb  # a second set-up repairs the first one


@pytest.mark.parametrize("change", ["other", "longer", "shorter"])
def test_any_other_file_is_refused(tmp_path, monkeypatch, package, change):
    data = {"other": bytes([package[0] ^ 1]) + package[1:], "longer": package + b"x", "shorter": package[:-1]}[change]
    serve(monkeypatch, data)
    with pytest.raises(platform_tools.AdbSetupError, match="not the expected file"):
        platform_tools.install(tmp_path)
    file = tmp_path / "mine.zip"
    file.write_bytes(data)
    with pytest.raises(platform_tools.AdbSetupError, match="not the expected file"):
        platform_tools.install(tmp_path, file)
    assert not leftovers(tmp_path) and file.read_bytes() == data


def test_zip_downloaded_by_hand(tmp_path, monkeypatch, package):
    monkeypatch.setattr(platform_tools.urllib.request, "urlopen", lambda *_a, **_k: pytest.fail("no network needed"))
    file = tmp_path / "mine.zip"
    file.write_bytes(package)
    assert platform_tools.install(tmp_path, file).is_file() and file.is_file()


def test_no_internet_explains_the_other_way(tmp_path, monkeypatch, package):
    def offline(*_a, **_k):
        raise urllib.error.URLError("getaddrinfo failed")

    monkeypatch.setattr(platform_tools.urllib.request, "urlopen", offline)
    with pytest.raises(platform_tools.AdbSetupError, match="in a browser") as e:
        platform_tools.install(tmp_path)
    assert platform_tools.URL in str(e.value) and not leftovers(tmp_path)


def test_cancelled_download_leaves_nothing(tmp_path, monkeypatch, package):
    serve(monkeypatch, package)
    token = CancelToken()
    token.cancel()
    with pytest.raises(OperationCancelled):
        platform_tools.install(tmp_path, cancel=token)
    assert not leftovers(tmp_path)


def test_adb_set_up_by_recoverx_is_found_last(tmp_path, monkeypatch, package):
    for name in ("ANDROID_SDK_ROOT", "ANDROID_HOME", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("recoverx.adb.adb_client.shutil.which", lambda _n: None)
    serve(monkeypatch, package)
    assert locate_adb("", tmp_path) is None
    adb = platform_tools.install(tmp_path)
    assert locate_adb("", tmp_path) == adb
    own = tmp_path / "own.exe"
    own.write_bytes(b"x")
    assert locate_adb(str(own), tmp_path) == own
