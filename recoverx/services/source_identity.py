"""Is a registered source still the same bytes?

Results only mean something together with the exact image they came from. Hashing a 128 GB image before every scan
would take minutes, so a source has a fingerprint: size, modification time and a hash of samples spread over the image
(always including its first and last block).

- samples or size differ: the source changed, the scan is refused;
- everything equal: go on;
- only the time differs (the file was copied or touched): the complete SHA-256 is computed again and decides.

A change that keeps the modification time and touches no sample is not noticed here. It is noticed later: every
exported file is compared with the hash taken during the scan.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable

from recoverx.core.errors import SourceChangedError
from recoverx.database.repository import Repository
from recoverx.sources.disk_image import DiskImageSource
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.utils.hashing import sha256_source

SAMPLES = 64
SAMPLE_BYTES = 64 * 1024


def fingerprint(src: DiskImageSource) -> dict[str, object]:
    digest = hashlib.sha256(str(src.size).encode())
    last = max(0, src.size - SAMPLE_BYTES)
    for offset in sorted({last * i // (SAMPLES - 1) for i in range(SAMPLES)}):
        digest.update(src.read_at(offset, SAMPLE_BYTES))
    return {"size": src.size, "mtime_ns": os.stat(src.path).st_mtime_ns, "sample_sha256": digest.hexdigest()}


def verify(repo: Repository, row, src: DiskImageSource, *, say: Callable[[str], None] | None = None,
           cancel: CancelToken = NEVER) -> None:
    """Raise ``SourceChangedError`` unless ``src`` is the source registered in ``row`` (a row of ``sources``)."""
    if src.size != row["source_size"]:
        raise SourceChangedError("The image size differs from the registered source; register it again.")
    now = fingerprint(src)
    known = json.loads(row["fingerprint_json"]) if row["fingerprint_json"] else None
    if known == now:
        return
    if known and known["sample_sha256"] != now["sample_sha256"]:
        raise SourceChangedError("The image content differs from the registered source; register it again.")
    if say:
        say("The image file was touched since it was added: comparing its complete SHA-256…")
    if sha256_source(src, cancel=cancel) != row["source_hash"]:
        raise SourceChangedError("The image content differs from the registered source; register it again.")
    with repo.transaction() as conn:
        conn.execute("UPDATE sources SET fingerprint_json=? WHERE id=?", (json.dumps(now), row["id"]))
