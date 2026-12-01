"""LLMRouter rules: task resolution, local-only lock, budget, retries, fallback, usage."""

from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from readit.config import Settings
from readit.db.models import Budget, LLMUsage, Profile, TaskModel
from readit.llm.backends import FakeBackend, StreamDelta, StreamDone
from readit.llm.router import LLMRouter
from readit.llm.types import CallContext, LLMError, LLMErrorCode, Message, ModelChoice, Task
from readit.services.provider_store import ProviderStore

MSGS = [Message("user", "hello")]


async def _use(
    session: AsyncSession,
    profile: Profile,
    task: Task,
    provider: str,
    model: str,
    fallback: bool = True,
) -> None:
    session.add(
        TaskModel(
            profile_id=profile.id,
            task=task.value,
            provider=provider,
            model=model,
            fallback_to_local=fallback,
        )
    )
    await session.commit()


async def _usage(session: AsyncSession) -> list[LLMUsage]:
    return list((await session.execute(select(LLMUsage).order_by(LLMUsage.id))).scalars())


def test_model_choice_parse() -> None:
    assert ModelChoice.parse("ollama/qwen2.5:7b") == ModelChoice("ollama", "qwen2.5:7b")
    assert ModelChoice.parse("openai/ft:gpt/x").model == "ft:gpt/x"
    with pytest.raises(ValueError):
        ModelChoice.parse("no-provider")


async def test_default_model_used(router: LLMRouter, profile: Profile) -> None:
    result = await router.complete(Task.EXPLAIN, MSGS, CallContext(profile_id=profile.id))
    assert result.text == "echo: hello"
    assert (result.provider, result.model) == ("fake", "echo")
    assert not result.used_fallback


async def test_usage_recorded_without_prompt_text(
    router: LLMRouter, session: AsyncSession, profile: Profile
) -> None:
    await router.complete(Task.CHAT, MSGS, CallContext(profile_id=profile.id))
    [row] = await _usage(session)
    assert (row.task, row.provider, row.ok) == ("chat", "fake", True)
    assert not hasattr(row, "prompt")


async def test_cloud_provider_disabled_without_key_falls_back(
    router: LLMRouter, session: AsyncSession, profile: Profile, fake: FakeBackend
) -> None:
    await _use(session, profile, Task.EXPLAIN, "anthropic", "claude-x")
    result = await router.complete(Task.EXPLAIN, MSGS, CallContext(profile_id=profile.id))
    assert result.used_fallback and result.provider == "fake"


async def test_disabled_provider_without_fallback_raises(
    router: LLMRouter, session: AsyncSession, profile: Profile
) -> None:
    await _use(session, profile, Task.EXPLAIN, "openai", "gpt-x", fallback=False)
    with pytest.raises(LLMError) as err:
        await router.complete(Task.EXPLAIN, MSGS, CallContext(profile_id=profile.id))
    assert err.value.code is LLMErrorCode.PROVIDER_DISABLED


async def test_cloud_provider_with_key_is_called(
    router: LLMRouter,
    session: AsyncSession,
    settings: Settings,
    profile: Profile,
    fake: FakeBackend,
) -> None:
    await ProviderStore(session, settings).update("deepseek", api_key="sk-test-key-123456")
    await _use(session, profile, Task.CHAT, "deepseek", "deepseek-chat")
    await router.complete(Task.CHAT, MSGS, CallContext(profile_id=profile.id))
    target = fake.calls[-1]
    assert target.litellm_model == "deepseek/deepseek-chat"
    assert target.api_key == "sk-test-key-123456"
    assert target.api_base is None  # provider default, not overridden


async def test_local_only_lock_blocks_cloud(
    router: LLMRouter, session: AsyncSession, settings: Settings, profile: Profile
) -> None:
    await ProviderStore(session, settings).update("openai", api_key="sk-test-key-123456")
    await _use(session, profile, Task.CHAT, "openai", "gpt-x", fallback=False)
    with pytest.raises(LLMError) as err:
        await router.complete(Task.CHAT, MSGS, CallContext(profile_id=profile.id, local_only=True))
    assert err.value.code is LLMErrorCode.LOCAL_ONLY_BLOCKED


async def test_offline_mode_uses_local(
    session: AsyncSession, settings: Settings, profile: Profile, fake: FakeBackend
) -> None:
    offline = settings.model_copy(update={"offline_mode": True})
    r = LLMRouter(session, offline, backend=fake, fake_backend=fake, allow_fake=True)
    await ProviderStore(session, offline).update("openai", api_key="sk-test-key-123456")
    await _use(session, profile, Task.CHAT, "openai", "gpt-x")
    result = await r.complete(Task.CHAT, MSGS, CallContext(profile_id=profile.id))
    assert result.used_fallback and result.provider == "fake"


async def test_budget_exceeded(
    router: LLMRouter, session: AsyncSession, settings: Settings, profile: Profile
) -> None:
    await ProviderStore(session, settings).update("openai", api_key="sk-test-key-123456")
    await _use(session, profile, Task.CHAT, "openai", "gpt-x", fallback=False)
    session.add(Budget(profile_id=profile.id, monthly_limit_usd=Decimal("1.00")))
    session.add(
        LLMUsage(
            profile_id=profile.id,
            task="chat",
            provider="openai",
            model="gpt-x",
            cost_usd=Decimal("1.50"),
        )
    )
    await session.commit()
    with pytest.raises(LLMError) as err:
        await router.complete(Task.CHAT, MSGS, CallContext(profile_id=profile.id))
    assert err.value.code is LLMErrorCode.BUDGET_EXCEEDED


async def test_transient_error_retried_then_falls_back(
    router: LLMRouter,
    session: AsyncSession,
    settings: Settings,
    profile: Profile,
    fake: FakeBackend,
) -> None:
    await ProviderStore(session, settings).update("openai", api_key="sk-test-key-123456")
    await _use(session, profile, Task.CHAT, "openai", "fail")  # fake "fail" model = unreachable
    result = await router.complete(Task.CHAT, MSGS, CallContext(profile_id=profile.id))
    assert result.used_fallback
    rows = await _usage(session)
    assert [(r.provider, r.ok) for r in rows] == [
        ("openai", False),
        ("openai", False),
        ("fake", True),
    ]


async def test_non_transient_error_not_retried(
    session: AsyncSession, settings: Settings, profile: Profile
) -> None:
    fake = FakeBackend(fail_code=LLMErrorCode.MODEL_NOT_FOUND)
    r = LLMRouter(session, settings, backend=fake, fake_backend=fake, allow_fake=True)
    await ProviderStore(session, settings).update("openai", api_key="sk-test-key-123456")
    await _use(session, profile, Task.CHAT, "openai", "fail")
    with pytest.raises(LLMError) as err:
        await r.complete(Task.CHAT, MSGS, CallContext(profile_id=profile.id))
    assert err.value.code is LLMErrorCode.MODEL_NOT_FOUND
    assert len(fake.calls) == 1


async def test_stream(router: LLMRouter, profile: Profile) -> None:
    events = [e async for e in router.stream(Task.EXPLAIN, MSGS, CallContext(profile.id))]
    text = "".join(e.text for e in events if isinstance(e, StreamDelta))
    done = events[-1]
    assert isinstance(done, StreamDone)
    assert text.strip() == done.completion.text == "echo: hello"


async def test_embeddings_rejected_for_chat_only_provider(
    router: LLMRouter, session: AsyncSession, settings: Settings, profile: Profile
) -> None:
    await ProviderStore(session, settings).update("anthropic", api_key="sk-ant-123456789")
    await _use(session, profile, Task.EMBED, "anthropic", "anything")
    with pytest.raises(LLMError) as err:
        await router.embed(["x"], CallContext(profile_id=profile.id))
    assert err.value.code is LLMErrorCode.UNSUPPORTED


async def test_embed(router: LLMRouter, profile: Profile) -> None:
    vectors = await router.embed(["a", "b"], CallContext(profile_id=profile.id))
    assert len(vectors) == 2 and len(vectors[0]) == 8
