"""Shared types for the AI layer."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal


class Task(StrEnum):
    """What an AI call is for. Each task can use a different provider/model (LLM-2)."""

    POPOVER = "popover"
    EXPLAIN = "explain"
    CHAT = "chat"
    PAPER_CARD = "paper_card"
    VISION = "vision"
    EMBED = "embed"


CHAT_TASKS = (Task.POPOVER, Task.EXPLAIN, Task.CHAT, Task.PAPER_CARD, Task.VISION)

Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class Message:
    role: Role
    content: str
    images: tuple[str, ...] = ()  # data URLs (image/png or image/jpeg), for vision models


@dataclass(frozen=True)
class ModelChoice:
    provider: str
    model: str
    fallback_to_local: bool = True

    @classmethod
    def parse(cls, value: str, fallback_to_local: bool = True) -> ModelChoice:
        """Parse '<provider>/<model>'. Model IDs may themselves contain '/' or ':'."""
        provider, sep, model = value.partition("/")
        if not sep or not provider or not model:
            raise ValueError(f"Expected '<provider>/<model>', got {value!r}")
        return cls(provider=provider, model=model, fallback_to_local=fallback_to_local)

    def __str__(self) -> str:
        return f"{self.provider}/{self.model}"


@dataclass(frozen=True)
class CallContext:
    profile_id: uuid.UUID | None = None
    paper_id: uuid.UUID | None = None
    local_only: bool = False  # per-paper lock (LLM-6)


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None


@dataclass
class Completion:
    text: str
    provider: str
    model: str
    usage: Usage = field(default_factory=Usage)
    used_fallback: bool = False


class LLMErrorCode(StrEnum):
    PROVIDER_AUTH = "provider_auth"
    PROVIDER_RATE_LIMIT = "provider_rate_limit"
    PROVIDER_NO_CREDIT = "provider_no_credit"
    PROVIDER_UNREACHABLE = "provider_unreachable"
    TLS_UNTRUSTED = "tls_untrusted"
    MODEL_NOT_FOUND = "model_not_found"
    BUDGET_EXCEEDED = "budget_exceeded"
    LOCAL_ONLY_BLOCKED = "local_only_blocked"
    PROVIDER_DISABLED = "provider_disabled"
    UNSUPPORTED = "unsupported"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"


class LLMError(Exception):
    def __init__(self, code: LLMErrorCode, message: str, *, fallback_available: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fallback_available = fallback_available
