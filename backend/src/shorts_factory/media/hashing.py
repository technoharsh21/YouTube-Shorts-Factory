"""Content hashing utilities.

Identity of a source is its FULL-file SHA-256 — never the filename. Partial
hashing is deliberately not offered: duplicate detection must be exact.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

_CHUNK = 1024 * 1024  # 1 MiB


def sha256_file(path: Path) -> str:
    """Streaming SHA-256 of an entire file (constant memory)."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def stable_fingerprint(config: dict[str, Any]) -> str:
    """Deterministic fingerprint of a stage's relevant configuration.

    Canonical JSON (sorted keys) → sha256. Used for artifact reuse: same
    fingerprint means the artifact can be reused without recomputation.
    """
    canonical = json.dumps(config, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
