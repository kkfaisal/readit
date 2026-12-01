from pathlib import Path

import pytest

from readit.config import Settings
from readit.security import crypto


def test_roundtrip() -> None:
    token = crypto.encrypt("sk-secret-value-1234")
    assert b"sk-secret" not in token
    assert crypto.decrypt(token) == "sk-secret-value-1234"


def test_wrong_secret_gives_clear_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = crypto.encrypt("sk-abc")
    other = settings.model_copy(update={"readit_secret_key": "different"})
    monkeypatch.setattr("readit.security.crypto.get_settings", lambda: other)
    with pytest.raises(crypto.SecretError, match="enter the key again"):
        crypto.decrypt(token)


def test_secret_file_created_when_env_empty(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    no_env = settings.model_copy(update={"readit_secret_key": "", "data_dir": tmp_path / "d"})
    monkeypatch.setattr("readit.security.crypto.get_settings", lambda: no_env)
    token = crypto.encrypt("x")
    key_file = tmp_path / "d" / "secret.key"
    assert key_file.exists()
    assert oct(key_file.stat().st_mode & 0o777) == "0o600"
    assert crypto.decrypt(token) == "x"  # same secret is reused


@pytest.mark.parametrize(
    ("key", "masked"),
    [(None, None), ("", None), ("sk-proj-abcdefgh1234", "sk-…1234"), ("short", "…rt")],
)
def test_mask(key: str | None, masked: str | None) -> None:
    assert crypto.mask(key) == masked
