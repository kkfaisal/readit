"""Backends that actually talk to models.

`LiteLLMBackend` handles Ollama, OpenAI, Anthropic and DeepSeek.
`FakeBackend` never touches the network; tests and CI use it (provider "fake").
"""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

from readit.llm.types import Completion, LLMError, LLMErrorCode, Message, Usage


@dataclass(frozen=True)
class Target:
    """A fully resolved model to call."""

    provider: str
    model: str
    litellm_model: str
    api_key: str | None
    api_base: str | None
    timeout: float


@dataclass
class StreamDelta:
    text: str


@dataclass
class StreamDone:
    completion: Completion


StreamEvent = StreamDelta | StreamDone


class Backend(Protocol):
    async def complete(self, target: Target, messages: list[Message]) -> Completion: ...

    def stream(self, target: Target, messages: list[Message]) -> AsyncIterator[StreamEvent]: ...

    async def embed(self, target: Target, texts: list[str]) -> list[list[float]]: ...


# --------------------------------------------------------------------------- LiteLLM


def _map_litellm_error(exc: Exception, provider: str) -> LLMError:
    import litellm

    from readit.llm.providers import PROVIDERS

    if provider in PROVIDERS:
        provider = PROVIDERS[provider].label
    from readit.security.tls import is_tls_error, tls_message

    if is_tls_error(exc):
        return LLMError(LLMErrorCode.TLS_UNTRUSTED, tls_message(provider))
    name = type(exc).__name__
    text = str(exc)
    if isinstance(exc, litellm.exceptions.AuthenticationError):
        return LLMError(LLMErrorCode.PROVIDER_AUTH, f"{provider} rejected the API key.")
    if isinstance(exc, litellm.exceptions.RateLimitError):
        return LLMError(LLMErrorCode.PROVIDER_RATE_LIMIT, f"{provider} is rate limiting requests.")
    if isinstance(exc, litellm.exceptions.NotFoundError):
        return LLMError(LLMErrorCode.MODEL_NOT_FOUND, f"{provider} does not have that model.")
    if isinstance(exc, litellm.exceptions.Timeout):
        return LLMError(LLMErrorCode.TIMEOUT, f"{provider} did not answer in time.")
    if isinstance(exc, litellm.exceptions.APIConnectionError):
        return LLMError(LLMErrorCode.PROVIDER_UNREACHABLE, f"Could not reach {provider}.")
    lowered = text.lower()
    if any(w in lowered for w in ("insufficient", "credit", "balance", "quota")):
        return LLMError(LLMErrorCode.PROVIDER_NO_CREDIT, f"{provider} reports no credit or quota.")
    return LLMError(LLMErrorCode.UNKNOWN, f"{provider} call failed ({name}).")


def _to_dicts(messages: list[Message]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.images:
            parts: list[dict[str, Any]] = [{"type": "text", "text": m.content}]
            parts += [{"type": "image_url", "image_url": {"url": url}} for url in m.images]
            out.append({"role": m.role, "content": parts})
        else:
            out.append({"role": m.role, "content": m.content})
    return out


def _call_kwargs(target: Target) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"model": target.litellm_model, "timeout": target.timeout}
    if target.api_key:
        kwargs["api_key"] = target.api_key
    if target.api_base:
        kwargs["api_base"] = target.api_base
    return kwargs


def _cost(resp: Any) -> float | None:
    import litellm

    try:
        value = litellm.completion_cost(completion_response=resp)
    except Exception:
        return None
    return float(value) if value else None


class LiteLLMBackend:
    def __init__(self) -> None:
        import litellm

        litellm.suppress_debug_info = True
        litellm.drop_params = True  # ignore params a provider does not support
        if hasattr(litellm, "telemetry"):
            litellm.telemetry = False  # no telemetry (OSS-6)
        from readit.security.tls import ca_file

        litellm.ssl_verify = ca_file()  # includes company root certs from certs/, if any

    async def complete(self, target: Target, messages: list[Message]) -> Completion:
        import litellm

        try:
            resp = await litellm.acompletion(messages=_to_dicts(messages), **_call_kwargs(target))
        except LLMError:
            raise
        except Exception as exc:
            raise _map_litellm_error(exc, target.provider) from exc

        usage = getattr(resp, "usage", None)
        local = target.provider == "ollama"
        return Completion(
            text=resp.choices[0].message.content or "",
            provider=target.provider,
            model=target.model,
            usage=Usage(
                input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                output_tokens=getattr(usage, "completion_tokens", 0) or 0,
                cost_usd=None if local else _cost(resp),
            ),
        )

    async def stream(self, target: Target, messages: list[Message]) -> AsyncIterator[StreamEvent]:
        import litellm

        parts: list[str] = []
        usage = Usage()
        try:
            resp = await litellm.acompletion(
                messages=_to_dicts(messages),
                stream=True,
                stream_options={"include_usage": True},
                **_call_kwargs(target),
            )
            async for chunk in resp:
                if chunk.choices:
                    delta = chunk.choices[0].delta.content
                    if delta:
                        parts.append(delta)
                        yield StreamDelta(delta)
                if u := getattr(chunk, "usage", None):
                    usage.input_tokens = getattr(u, "prompt_tokens", 0) or 0
                    usage.output_tokens = getattr(u, "completion_tokens", 0) or 0
        except LLMError:
            raise
        except Exception as exc:
            raise _map_litellm_error(exc, target.provider) from exc

        text = "".join(parts)
        if target.provider != "ollama" and (usage.input_tokens or usage.output_tokens):
            try:
                prompt_cost, completion_cost = litellm.cost_per_token(
                    model=target.litellm_model,
                    prompt_tokens=usage.input_tokens,
                    completion_tokens=usage.output_tokens,
                )
                usage.cost_usd = float(prompt_cost + completion_cost) or None
            except Exception:
                usage.cost_usd = None
        yield StreamDone(Completion(text, target.provider, target.model, usage))

    async def embed(self, target: Target, texts: list[str]) -> list[list[float]]:
        import litellm

        try:
            resp = await litellm.aembedding(input=texts, **_call_kwargs(target))
        except Exception as exc:
            raise _map_litellm_error(exc, target.provider) from exc
        return [list(item["embedding"]) for item in resp.data]


# --------------------------------------------------------------------------- Fake


class FakeBackend:
    """Deterministic offline backend.

    Model "echo" answers with the last user message; model "fail" raises a
    provider error. Embeddings are stable 8-dim vectors derived from a hash.
    """

    def __init__(self, fail_code: LLMErrorCode = LLMErrorCode.PROVIDER_UNREACHABLE):
        self.fail_code = fail_code
        self.calls: list[Target] = []

    def _answer(self, target: Target, messages: list[Message]) -> str:
        self.calls.append(target)
        if target.model == "fail":
            raise LLMError(self.fail_code, "Fake provider failure.")
        last_user = next((m.content for m in reversed(messages) if m.role == "user"), "")
        images = sum(len(m.images) for m in messages)
        return f"echo: {last_user}" + (f" [images: {images}]" if images else "")

    async def complete(self, target: Target, messages: list[Message]) -> Completion:
        text = self._answer(target, messages)
        return Completion(
            text, target.provider, target.model, Usage(len(messages), len(text.split()))
        )

    async def stream(self, target: Target, messages: list[Message]) -> AsyncIterator[StreamEvent]:
        text = self._answer(target, messages)
        for word in text.split(" "):
            yield StreamDelta(word + " ")
        yield StreamDone(
            Completion(text, target.provider, target.model, Usage(len(messages), len(text.split())))
        )

    async def embed(self, target: Target, texts: list[str]) -> list[list[float]]:
        self.calls.append(target)
        if target.model == "fail":
            raise LLMError(self.fail_code, "Fake provider failure.")
        out = []
        for t in texts:
            digest = hashlib.sha256(t.encode()).digest()
            out.append([b / 255 for b in digest[:8]])
        return out
