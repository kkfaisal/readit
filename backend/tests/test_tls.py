"""Extra root certificates for networks with HTTPS inspection."""

import os
import ssl
from pathlib import Path

import httpx
import pytest
import respx

from readit.llm.providers import PROVIDERS
from readit.llm.types import LLMError, LLMErrorCode
from readit.security import tls

PEM = "-----BEGIN CERTIFICATE-----\nMIIBfake\n-----END CERTIFICATE-----\n"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in tls.ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    tls.ssl_context.cache_clear()


def test_no_certs_no_bundle(tmp_path: Path) -> None:
    assert tls.prepare_ca_bundle(tmp_path / "missing", tmp_path) is None
    assert "SSL_CERT_FILE" not in os.environ


def test_bundle_includes_public_roots_and_extra(tmp_path: Path) -> None:
    certs = tmp_path / "certs"
    certs.mkdir()
    (certs / "company-root.crt").write_text(PEM)
    (certs / "README.md").write_text("ignored")
    bundle = tls.prepare_ca_bundle(certs, tmp_path / "data")
    assert bundle is not None
    text = bundle.read_text()
    assert "# extra CA: company-root.crt" in text and "MIIBfake" in text
    assert text.count("BEGIN CERTIFICATE") > 100  # certifi public roots kept
    assert os.environ["SSL_CERT_FILE"] == str(bundle)


def test_non_pem_file_rejected(tmp_path: Path) -> None:
    (tmp_path / "bad.crt").write_bytes(b"\x30\x82binary-der")
    with pytest.raises(ValueError, match="not a PEM certificate"):
        tls.prepare_ca_bundle(tmp_path, tmp_path / "data")


def test_is_tls_error_walks_cause_chain() -> None:
    inner = ssl.SSLCertVerificationError("certificate verify failed: unable to get local issuer")
    try:
        try:
            raise inner
        except ssl.SSLError as e:
            raise httpx.ConnectError("[SSL] failed") from e
    except httpx.ConnectError as outer:
        assert tls.is_tls_error(outer)
    assert not tls.is_tls_error(httpx.ConnectError("Connection refused"))


@respx.mock
async def test_list_models_reports_tls_problem() -> None:
    respx.get("https://api.deepseek.com/models").mock(
        side_effect=httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
    )
    spec = PROVIDERS["deepseek"]
    with pytest.raises(LLMError) as err:
        await spec.list_models(spec.default_base_url, "sk-x")
    assert err.value.code is LLMErrorCode.TLS_UNTRUSTED
    assert "certs/ folder" in err.value.message
