"""LLMRouter: the single entry point for every AI call (TECHNICAL_DESIGN.md §6.2).

For each call it:
1. resolves task -> provider/model for the profile (LLM-2);
2. enforces offline mode and the per-paper local-only lock (LLM-6);
3. checks the provider is enabled and has a key;
4. checks the monthly cloud budget (LLM-8);
5. calls the model, retrying once on transient errors;
6. falls back to the local model if allowed (LLM-7);
7. records tokens, cost and latency, never prompt text or keys.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from readit.config import Settings
from readit.db.models import Budget, LLMUsage, TaskModel
from readit.llm.backends import (
    Backend,
    FakeBackend,
    LiteLLMBackend,
    StreamDelta,
    StreamDone,
    StreamEvent,
    Target,
)
from readit.llm.providers import get_spec
from readit.llm.types import (
    CallContext,
    Completion,
    LLMError,
    LLMErrorCode,
    Message,
    ModelChoice,
    Task,
)
from readit.services.provider_store import ProviderStore

TRANSIENT = {
    LLMErrorCode.PROVIDER_RATE_LIMIT,
    LLMErrorCode.TIMEOUT,
    LLMErrorCode.PROVIDER_UNREACHABLE,
}
# Errors where trying the local model makes sense.
FALLBACK_ON = TRANSIENT | {
    LLMErrorCode.PROVIDER_NO_CREDIT,
    LLMErrorCode.PROVIDER_AUTH,
    LLMErrorCode.TLS_UNTRUSTED,
    LLMErrorCode.BUDGET_EXCEEDED,
    LLMErrorCode.PROVIDER_DISABLED,
    LLMErrorCode.LOCAL_ONLY_BLOCKED,
}

_shared_litellm: LiteLLMBackend | None = None


def _litellm() -> LiteLLMBackend:
    global _shared_litellm
    if _shared_litellm is None:
        _shared_litellm = LiteLLMBackend()
    return _shared_litellm


class LLMRouter:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        backend: Backend | None = None,
        fake_backend: FakeBackend | None = None,
        allow_fake: bool = False,
    ):
        self.session = session
        self.settings = settings
        self.store = ProviderStore(session, settings)
        self._backend = backend
        self._fake = fake_backend or FakeBackend()
        self.allow_fake = allow_fake

    # ------------------------------------------------------------------ resolution

    def default_choice(self, task: Task) -> ModelChoice:
        value = getattr(self.settings, f"default_model_{task.value}")
        return ModelChoice.parse(value)

    def local_choice(self, task: Task) -> ModelChoice | None:
        """The local model to fall back to, if the default for this task is local."""
        choice = self.default_choice(task)
        spec = get_spec(choice.provider, allow_fake=self.allow_fake)
        return choice if spec.is_local else None

    async def resolve(self, task: Task, ctx: CallContext) -> ModelChoice:
        if ctx.profile_id is not None:
            row = await self.session.get(TaskModel, (ctx.profile_id, task.value))
            if row is not None:
                return ModelChoice(row.provider, row.model, row.fallback_to_local)
        return self.default_choice(task)

    async def _target(self, task: Task, choice: ModelChoice, ctx: CallContext) -> Target:
        spec = get_spec(choice.provider, allow_fake=self.allow_fake)

        if not spec.is_local and self.settings.offline_mode:
            raise LLMError(
                LLMErrorCode.LOCAL_ONLY_BLOCKED,
                "Offline mode is on, so cloud providers are blocked.",
            )
        if not spec.is_local and ctx.local_only:
            raise LLMError(
                LLMErrorCode.LOCAL_ONLY_BLOCKED,
                "This paper is locked to local models only.",
            )

        if spec.name == "fake":
            return Target("fake", choice.model, choice.model, None, None, 5)

        cfg = await self.store.get(spec.name)
        if not cfg.enabled:
            raise LLMError(
                LLMErrorCode.PROVIDER_DISABLED,
                f"{spec.label} is not enabled. Turn it on in Settings.",
            )
        if not spec.is_local:
            await self._check_budget(ctx)

        prefix = spec.litellm_embed_prefix if task is Task.EMBED else spec.litellm_chat_prefix
        if prefix is None:
            raise LLMError(
                LLMErrorCode.UNSUPPORTED,
                f"{spec.label} has no embeddings API. Use Ollama or OpenAI for embeddings.",
            )
        api_base = cfg.base_url if (spec.is_local or cfg.custom_base_url) else None
        timeout = getattr(self.settings, f"timeout_{task.value}", 60.0)
        return Target(
            spec.name, choice.model, prefix + choice.model, cfg.api_key, api_base, timeout
        )

    async def _check_budget(self, ctx: CallContext) -> None:
        limit: Decimal | None = None
        if ctx.profile_id is not None:
            row = await self.session.get(Budget, ctx.profile_id)
            if row is not None:
                limit = row.monthly_limit_usd
        if limit is None and self.settings.monthly_budget_usd is not None:
            limit = Decimal(str(self.settings.monthly_budget_usd))
        if limit is None:
            return
        spent = await self.month_spend(ctx)
        if spent >= limit:
            raise LLMError(
                LLMErrorCode.BUDGET_EXCEEDED,
                f"Monthly cloud budget of ${limit} reached (spent ${spent:.2f}).",
            )

    async def month_spend(self, ctx: CallContext) -> Decimal:
        start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        stmt = select(func.coalesce(func.sum(LLMUsage.cost_usd), 0)).where(
            LLMUsage.created_at >= start
        )
        if ctx.profile_id is not None:
            stmt = stmt.where(LLMUsage.profile_id == ctx.profile_id)
        value = (await self.session.execute(stmt)).scalar_one()
        return Decimal(str(value))

    def _backend_for(self, target: Target) -> Backend:
        if target.provider == "fake":
            return self._fake
        return self._backend or _litellm()

    # ------------------------------------------------------------------ recording

    async def _record(
        self,
        task: Task,
        ctx: CallContext,
        target: Target,
        started: float,
        completion: Completion | None,
        error: LLMError | None,
    ) -> None:
        usage = completion.usage if completion else None
        self.session.add(
            LLMUsage(
                profile_id=ctx.profile_id,
                paper_id=ctx.paper_id,
                task=task.value,
                provider=target.provider,
                model=target.model,
                input_tokens=usage.input_tokens if usage else 0,
                output_tokens=usage.output_tokens if usage else 0,
                cost_usd=Decimal(str(usage.cost_usd)) if usage and usage.cost_usd else None,
                latency_ms=int((time.monotonic() - started) * 1000),
                ok=error is None,
                error_code=error.code.value if error else None,
            )
        )
        await self.session.commit()

    # ------------------------------------------------------------------ public API

    async def _candidates(self, task: Task, ctx: CallContext) -> list[ModelChoice]:
        primary = await self.resolve(task, ctx)
        out = [primary]
        local = self.local_choice(task)
        primary_is_local = get_spec(primary.provider, allow_fake=self.allow_fake).is_local
        if primary.fallback_to_local and local and not primary_is_local and local != primary:
            out.append(local)
        return out

    async def complete(
        self, task: Task, messages: list[Message], ctx: CallContext | None = None
    ) -> Completion:
        ctx = ctx or CallContext()
        candidates = await self._candidates(task, ctx)
        last_error: LLMError | None = None

        for index, choice in enumerate(candidates):
            try:
                target = await self._target(task, choice, ctx)
            except LLMError as exc:
                last_error = exc
                if exc.code in FALLBACK_ON:
                    continue
                raise

            for attempt in range(2):
                started = time.monotonic()
                try:
                    result = await self._backend_for(target).complete(target, messages)
                except LLMError as exc:
                    await self._record(task, ctx, target, started, None, exc)
                    last_error = exc
                    if exc.code in TRANSIENT and attempt == 0:
                        continue
                    break
                result.used_fallback = index > 0
                await self._record(task, ctx, target, started, result, None)
                return result

            if last_error and last_error.code not in FALLBACK_ON:
                raise last_error

        assert last_error is not None
        last_error.fallback_available = False
        raise last_error

    async def stream(
        self, task: Task, messages: list[Message], ctx: CallContext | None = None
    ) -> AsyncIterator[StreamEvent]:
        """Stream tokens. Falls back only if the error happens before the first token."""
        ctx = ctx or CallContext()
        candidates = await self._candidates(task, ctx)
        last_error: LLMError | None = None

        for index, choice in enumerate(candidates):
            try:
                target = await self._target(task, choice, ctx)
            except LLMError as exc:
                last_error = exc
                if exc.code in FALLBACK_ON:
                    continue
                raise

            started = time.monotonic()
            emitted = False
            try:
                async for event in self._backend_for(target).stream(target, messages):
                    if isinstance(event, StreamDelta):
                        emitted = True
                        yield event
                    elif isinstance(event, StreamDone):
                        event.completion.used_fallback = index > 0
                        await self._record(task, ctx, target, started, event.completion, None)
                        yield event
                return
            except LLMError as exc:
                await self._record(task, ctx, target, started, None, exc)
                last_error = exc
                if emitted or exc.code not in FALLBACK_ON:
                    raise

        assert last_error is not None
        raise last_error

    async def embed(self, texts: list[str], ctx: CallContext | None = None) -> list[list[float]]:
        ctx = ctx or CallContext()
        choice = await self.resolve(Task.EMBED, ctx)
        target = await self._target(Task.EMBED, choice, ctx)
        started = time.monotonic()
        try:
            vectors = await self._backend_for(target).embed(target, texts)
        except LLMError as exc:
            await self._record(Task.EMBED, ctx, target, started, None, exc)
            raise
        await self._record(Task.EMBED, ctx, target, started, None, None)
        return vectors
