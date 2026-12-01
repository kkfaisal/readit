"""Encryption of stored API keys (LLM-4).

Keys are encrypted with Fernet. The Fernet key is derived from READIT_SECRET_KEY.
If that is empty, a random secret is generated once and kept in <data_dir>/secret.key.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from readit.config import get_settings


class SecretError(RuntimeError):
    pass


def _load_or_create_secret(data_dir: Path) -> str:
    path = data_dir / "secret.key"
    if path.exists():
        return path.read_text().strip()
    data_dir.mkdir(parents=True, exist_ok=True)
    secret = secrets.token_urlsafe(48)
    # Create with owner-only permissions.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(secret)
    return secret


def _fernet() -> Fernet:
    settings = get_settings()
    secret = settings.readit_secret_key or _load_or_create_secret(settings.data_dir)
    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())
    return Fernet(key)


def encrypt(plaintext: str) -> bytes:
    return _fernet().encrypt(plaintext.encode())


def decrypt(token: bytes) -> str:
    try:
        return _fernet().decrypt(token).decode()
    except InvalidToken as exc:  # secret changed or data corrupted
        raise SecretError(
            "A saved API key could not be decrypted. READIT_SECRET_KEY may have changed; "
            "enter the key again in Settings."
        ) from exc


def mask(key: str | None) -> str | None:
    """Show only the start and the last 4 characters, e.g. 'sk-…abcd'."""
    if not key:
        return None
    if len(key) <= 8:
        return "…" + key[-2:]
    prefix = key[:3] if key[:3].isascii() else ""
    return f"{prefix}…{key[-4:]}"
