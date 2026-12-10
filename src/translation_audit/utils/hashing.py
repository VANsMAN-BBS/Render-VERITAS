"""Deterministic hashing helpers.

The hashes in this module are part of the on-disk data contract. They are
used to detect changed inputs and to validate paragraph text after
re-reading the original EPUB. No random salt is used.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

_BLOCK_SIZE = 1024 * 1024


def sha256_bytes(data: bytes) -> str:
    """Return the lower-case hexadecimal SHA-256 digest of *data*."""

    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    """Return the SHA-256 digest of a file without loading it all at once."""

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(_BLOCK_SIZE), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    """Hash a string as UTF-8 using Unix newlines.

    Paragraph hashes deliberately use the extracted raw text, not the
    normalized text. Newline conversion is the only canonicalization; it is
    applied consistently by the extractor and locator.
    """

    canonical = text.replace("\r\n", "\n").replace("\r", "\n")
    return sha256_bytes(canonical.encode("utf-8"))


def canonical_json(data: Any) -> str:
    """Serialize JSON deterministically for fingerprints."""

    return json.dumps(
        data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def sha256_json(data: Any) -> str:
    """Hash a JSON-compatible object deterministically."""

    return sha256_text(canonical_json(data))
