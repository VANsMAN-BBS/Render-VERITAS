"""Credential storage interfaces.

SQLite stores only a ``credential_ref``. On Windows the default store encrypts
with DPAPI. Tests may inject an in-memory store; plaintext is never written to
the application database, logs, reports, or API responses.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import hashlib
import os
from pathlib import Path
from typing import Protocol

from ..services.errors import StorageError


class CredentialStore(Protocol):
    def set_secret(self, ref: str, secret: str) -> None: ...
    def get_secret(self, ref: str) -> str | None: ...
    def delete_secret(self, ref: str) -> None: ...
    def has_secret(self, ref: str) -> bool: ...


class MemoryCredentialStore:
    """Ephemeral test/development store; never persisted."""

    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def set_secret(self, ref: str, secret: str) -> None:
        self._values[ref] = secret

    def get_secret(self, ref: str) -> str | None:
        return self._values.get(ref)

    def delete_secret(self, ref: str) -> None:
        self._values.pop(ref, None)

    def has_secret(self, ref: str) -> bool:
        return ref in self._values


class UnavailableCredentialStore:
    def set_secret(self, ref: str, secret: str) -> None:
        raise StorageError("a secure credential store is not available on this platform")

    def get_secret(self, ref: str) -> str | None:
        raise StorageError("a secure credential store is not available on this platform")

    def delete_secret(self, ref: str) -> None:
        raise StorageError("a secure credential store is not available on this platform")

    def has_secret(self, ref: str) -> bool:
        return False


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _blob(data: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(data, len(data))
    blob = _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    return blob, buffer


class WindowsDPAPICredentialStore:
    """DPAPI-backed credential files under the local user data directory."""

    _MAGIC = b"TAUDIT_DPAPI_V1\0"

    def __init__(self, data_dir: str | Path) -> None:
        if os.name != "nt":
            raise StorageError("Windows DPAPI is only available on Windows")
        self.directory = Path(data_dir) / "credentials"
        self.directory.mkdir(parents=True, exist_ok=True)

    def _path(self, ref: str) -> Path:
        digest = hashlib.sha256(ref.encode("utf-8")).hexdigest()
        return self.directory / f"{digest}.bin"

    def _protect(self, data: bytes) -> bytes:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        input_blob, input_buffer = _blob(data)
        output_blob = _DataBlob()
        ok = crypt32.CryptProtectData(
            ctypes.byref(input_blob),
            "TranslationAudit",
            None,
            None,
            None,
            0x1,
            ctypes.byref(output_blob),
        )
        if not ok:
            raise StorageError("DPAPI encryption failed")
        try:
            return ctypes.string_at(output_blob.pbData, output_blob.cbData)
        finally:
            kernel32.LocalFree(output_blob.pbData)

    def _unprotect(self, data: bytes) -> bytes:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        input_blob, input_buffer = _blob(data)
        output_blob = _DataBlob()
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(input_blob),
            None,
            None,
            None,
            None,
            0x1,
            ctypes.byref(output_blob),
        )
        if not ok:
            raise StorageError("DPAPI decryption failed")
        try:
            return ctypes.string_at(output_blob.pbData, output_blob.cbData)
        finally:
            kernel32.LocalFree(output_blob.pbData)

    def set_secret(self, ref: str, secret: str) -> None:
        encrypted = self._protect(secret.encode("utf-8"))
        target = self._path(ref)
        temp = target.with_suffix(".tmp")
        temp.write_bytes(self._MAGIC + base64.b64encode(encrypted))
        os.replace(temp, target)

    def get_secret(self, ref: str) -> str | None:
        path = self._path(ref)
        if not path.is_file():
            return None
        raw = path.read_bytes()
        if not raw.startswith(self._MAGIC):
            raise StorageError("unrecognized credential file format")
        encrypted = base64.b64decode(raw[len(self._MAGIC) :])
        return self._unprotect(encrypted).decode("utf-8")

    def delete_secret(self, ref: str) -> None:
        self._path(ref).unlink(missing_ok=True)

    def has_secret(self, ref: str) -> bool:
        return self._path(ref).is_file()


def default_credential_store(data_dir: str | Path) -> CredentialStore:
    if os.name == "nt":
        return WindowsDPAPICredentialStore(data_dir)
    return UnavailableCredentialStore()


__all__ = [
    "CredentialStore",
    "MemoryCredentialStore",
    "UnavailableCredentialStore",
    "WindowsDPAPICredentialStore",
    "default_credential_store",
]
