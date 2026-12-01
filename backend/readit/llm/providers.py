"""Registry of supported AI providers (LLM-1, LLM-9, LLM-12).

To add a provider, add a ProviderSpec to PROVIDERS. Any provider supported by
LiteLLM works for chat; `list_models` only powers the model picker.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx

from readit.llm.types import LLMError, LLMErrorCode
from readit.security.tls import is_tls_error, ssl_context, tls_message

ListModels = Callable[[str, str | None], Awaitable[list[str]]]


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    label: str
    litellm_chat_prefix: str
    litellm_embed_prefix: str | None  # None = no embeddings API (LLM-3)
    needs_key: bool
    is_local: bool
    default_base_url: str
    list_models: ListModels
    supports_prompt_cache: bool = False
    docs_url: str = ""

    @property
    def supports_embeddings(self) -> bool:
        return self.litellm_embed_prefix is not None


def _raise_for_status(resp: httpx.Response, provider: str) -> None:
    if resp.status_code < 400:
        return
    code = {
        401: LLMErrorCode.PROVIDER_AUTH,
        403: LLMErrorCode.PROVIDER_AUTH,
        402: LLMErrorCode.PROVIDER_NO_CREDIT,
        404: LLMErrorCode.MODEL_NOT_FOUND,
        429: LLMErrorCode.PROVIDER_RATE_LIMIT,
    }.get(resp.status_code, LLMErrorCode.UNKNOWN)
    messages = {
        LLMErrorCode.PROVIDER_AUTH: f"{provider} rejected the API key. Check it in Settings.",
        LLMErrorCode.PROVIDER_NO_CREDIT: f"{provider} says the account has no credit left.",
        LLMErrorCode.PROVIDER_RATE_LIMIT: f"{provider} is rate limiting requests. Try again soon.",
        LLMErrorCode.MODEL_NOT_FOUND: f"{provider} could not find that resource.",
    }
    raise LLMError(code, messages.get(code, f"{provider} returned HTTP {resp.status_code}."))


async def _get(url: str, headers: dict[str, str], provider: str) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=10, verify=ssl_context()) as client:
            resp = await client.get(url, headers=headers)
    except httpx.TimeoutException as exc:
        raise LLMError(LLMErrorCode.TIMEOUT, f"{provider} did not answer in time.") from exc
    except httpx.HTTPError as exc:
        if is_tls_error(exc):
            raise LLMError(LLMErrorCode.TLS_UNTRUSTED, tls_message(provider)) from exc
        raise LLMError(
            LLMErrorCode.PROVIDER_UNREACHABLE, f"Could not reach {provider} at {url}."
        ) from exc
    _raise_for_status(resp, provider)
    return resp


def _require_key(key: str | None, provider: str) -> str:
    if not key:
        raise LLMError(LLMErrorCode.PROVIDER_AUTH, f"No API key saved for {provider}.")
    return key


async def _ollama_models(base_url: str, _key: str | None) -> list[str]:
    resp = await _get(f"{base_url.rstrip('/')}/api/tags", {}, "Ollama")
    return sorted(m["name"] for m in resp.json().get("models", []))


async def _openai_models(base_url: str, key: str | None) -> list[str]:
    headers = {"Authorization": f"Bearer {_require_key(key, 'OpenAI')}"}
    resp = await _get(f"{base_url.rstrip('/')}/models", headers, "OpenAI")
    return sorted(m["id"] for m in resp.json().get("data", []))


async def _anthropic_models(base_url: str, key: str | None) -> list[str]:
    headers = {
        "x-api-key": _require_key(key, "Anthropic"),
        "anthropic-version": "2023-06-01",
    }
    resp = await _get(f"{base_url.rstrip('/')}/v1/models?limit=100", headers, "Anthropic")
    return [m["id"] for m in resp.json().get("data", [])]


async def _deepseek_models(base_url: str, key: str | None) -> list[str]:
    headers = {"Authorization": f"Bearer {_require_key(key, 'DeepSeek')}"}
    resp = await _get(f"{base_url.rstrip('/')}/models", headers, "DeepSeek")
    return sorted(m["id"] for m in resp.json().get("data", []))


async def _fake_models(_base_url: str, _key: str | None) -> list[str]:
    return ["echo", "fail"]


PROVIDERS: dict[str, ProviderSpec] = {
    spec.name: spec
    for spec in [
        ProviderSpec(
            name="ollama",
            label="Ollama (local)",
            litellm_chat_prefix="ollama_chat/",
            litellm_embed_prefix="ollama/",
            needs_key=False,
            is_local=True,
            default_base_url="http://ollama:11434",
            list_models=_ollama_models,
            docs_url="https://ollama.com/library",
        ),
        ProviderSpec(
            name="openai",
            label="OpenAI",
            litellm_chat_prefix="openai/",
            litellm_embed_prefix="openai/",
            needs_key=True,
            is_local=False,
            default_base_url="https://api.openai.com/v1",
            list_models=_openai_models,
            docs_url="https://platform.openai.com/api-keys",
        ),
        ProviderSpec(
            name="anthropic",
            label="Anthropic",
            litellm_chat_prefix="anthropic/",
            litellm_embed_prefix=None,
            needs_key=True,
            is_local=False,
            default_base_url="https://api.anthropic.com",
            list_models=_anthropic_models,
            supports_prompt_cache=True,
            docs_url="https://console.anthropic.com/settings/keys",
        ),
        ProviderSpec(
            name="deepseek",
            label="DeepSeek",
            litellm_chat_prefix="deepseek/",
            litellm_embed_prefix=None,
            needs_key=True,
            is_local=False,
            default_base_url="https://api.deepseek.com",
            list_models=_deepseek_models,
            docs_url="https://platform.deepseek.com/api_keys",
        ),
    ]
}

# Offline test provider: never calls the network. Used by tests and CI (FakeLLM).
FAKE = ProviderSpec(
    name="fake",
    label="Fake (tests only)",
    litellm_chat_prefix="",
    litellm_embed_prefix="",
    needs_key=False,
    is_local=True,
    default_base_url="",
    list_models=_fake_models,
)


def get_spec(name: str, *, allow_fake: bool = False) -> ProviderSpec:
    if allow_fake and name == "fake":
        return FAKE
    try:
        return PROVIDERS[name]
    except KeyError as exc:
        raise LLMError(LLMErrorCode.UNSUPPORTED, f"Unknown provider {name!r}.") from exc
