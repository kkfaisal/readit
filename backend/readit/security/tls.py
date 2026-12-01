"""Trust for extra root certificates (company networks with HTTPS inspection).

Some networks (Zscaler, Netskope, Palo Alto, …) re-sign HTTPS traffic with a
company root certificate. The host trusts it, but containers do not, so calls to
cloud AI providers fail certificate checks. Put the company root certificate(s)
(*.crt / *.pem / *.cer, PEM format) in the `certs/` folder; at start-up readIT
builds a CA bundle of the public roots plus those files and uses it for every
outbound HTTPS call.
"""

from __future__ import annotations

import os
import ssl
from functools import lru_cache
from pathlib import Path

import certifi

CERT_SUFFIXES = {".crt", ".pem", ".cer"}
ENV_VARS = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE")


def extra_certs(ca_dir: Path) -> list[Path]:
    if not ca_dir.is_dir():
        return []
    return sorted(p for p in ca_dir.iterdir() if p.suffix.lower() in CERT_SUFFIXES and p.is_file())


def prepare_ca_bundle(ca_dir: Path, data_dir: Path) -> Path | None:
    """Build <data_dir>/ca-bundle.pem from certifi + extra certs and point env vars at it."""
    files = extra_certs(ca_dir)
    if not files:
        return None
    parts = [Path(certifi.where()).read_text()]
    for f in files:
        text = f.read_text(errors="replace")
        if "BEGIN CERTIFICATE" not in text:
            raise ValueError(f"{f.name} is not a PEM certificate (expected 'BEGIN CERTIFICATE').")
        parts.append(f"\n# extra CA: {f.name}\n{text.strip()}\n")
    data_dir.mkdir(parents=True, exist_ok=True)
    bundle = data_dir / "ca-bundle.pem"
    bundle.write_text("".join(parts))
    for var in ENV_VARS:
        os.environ[var] = str(bundle)
    ssl_context.cache_clear()
    return bundle


def ca_file() -> str:
    return os.environ.get("SSL_CERT_FILE") or certifi.where()


@lru_cache
def ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context(cafile=ca_file())


def is_tls_error(exc: BaseException) -> bool:
    """True if the exception (or anything it wraps) is a certificate verification failure."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLCertVerificationError):
            return True
        text = str(current).lower()
        if "certificate_verify_failed" in text or "certificate verify failed" in text:
            return True
        current = current.__cause__ or current.__context__
    return False


def tls_message(provider: str) -> str:
    return (
        f"The secure connection to {provider} was blocked by a certificate readIT does not trust. "
        "This usually means your network inspects HTTPS "
        "(for example Zscaler on a company network). "
        "Put your company's root certificate in the certs/ folder and restart readIT. See README: "
        "'Company networks'."
    )
