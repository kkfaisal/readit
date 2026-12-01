"""Settings API: AI providers, per-task models, usage and budget (section 6.8)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select

from readit.api.deps import ProfileDep, RouterDep, SessionDep, SettingsDep
from readit.db.models import Budget, LLMUsage, Profile, TaskModel
from readit.llm.providers import PROVIDERS, get_spec
from readit.llm.types import CHAT_TASKS, CallContext, LLMError, Message, ModelChoice, Task
from readit.security.crypto import SecretError, mask
from readit.services.provider_store import ProviderConfig, ProviderStore

router = APIRouter(prefix="/settings", tags=["settings"])


# ---------------------------------------------------------------- providers


class ProviderOut(BaseModel):
    name: str
    label: str
    is_local: bool
    needs_key: bool
    supports_embeddings: bool
    enabled: bool
    has_key: bool
    key_masked: str | None
    key_source: str | None
    base_url: str
    docs_url: str


class ProviderUpdate(BaseModel):
    api_key: str | None = Field(default=None, max_length=500)
    clear_key: bool = False
    base_url: str | None = Field(default=None, max_length=500)
    enabled: bool | None = None


class TestResult(BaseModel):
    ok: bool
    message: str
    code: str | None = None
    models: list[str] = []


def _provider_out(cfg: ProviderConfig) -> ProviderOut:
    spec = cfg.spec
    return ProviderOut(
        name=spec.name,
        label=spec.label,
        is_local=spec.is_local,
        needs_key=spec.needs_key,
        supports_embeddings=spec.supports_embeddings,
        enabled=cfg.enabled,
        has_key=bool(cfg.api_key),
        key_masked=mask(cfg.api_key),
        key_source=cfg.key_source,
        base_url=cfg.base_url,
        docs_url=spec.docs_url,
    )


def _check_name(name: str) -> None:
    if name not in PROVIDERS:
        raise HTTPException(404, f"Unknown provider {name!r}.")


@router.get("/providers", response_model=list[ProviderOut])
async def list_providers(session: SessionDep, settings: SettingsDep) -> list[ProviderOut]:
    try:
        configs = await ProviderStore(session, settings).all()
    except SecretError as exc:
        raise HTTPException(500, str(exc)) from exc
    return [_provider_out(c) for c in configs]


@router.put("/providers/{name}", response_model=ProviderOut)
async def update_provider(
    name: str, body: ProviderUpdate, session: SessionDep, settings: SettingsDep
) -> ProviderOut:
    _check_name(name)
    cfg = await ProviderStore(session, settings).update(
        name,
        api_key=body.api_key,
        clear_key=body.clear_key,
        base_url=body.base_url,
        enabled=body.enabled,
    )
    return _provider_out(cfg)


async def _models(name: str, session: SessionDep, settings: SettingsDep) -> list[str]:
    cfg = await ProviderStore(session, settings).get(name)
    return await cfg.spec.list_models(cfg.base_url, cfg.api_key)


@router.post("/providers/{name}/test", response_model=TestResult)
async def test_provider(name: str, session: SessionDep, settings: SettingsDep) -> TestResult:
    """Check the key and connection by listing models; costs no tokens (LLM-5)."""
    _check_name(name)
    if settings.offline_mode and not get_spec(name).is_local:
        return TestResult(ok=False, code="local_only_blocked", message="Offline mode is on.")
    try:
        models = await _models(name, session, settings)
    except LLMError as exc:
        return TestResult(ok=False, code=exc.code.value, message=exc.message)
    if not models and name == "ollama":
        return TestResult(
            ok=True, message="Connected, but no models are installed. Run: ollama pull <model>"
        )
    return TestResult(ok=True, message=f"Connected. {len(models)} models available.", models=models)


@router.get("/providers/{name}/models", response_model=list[str])
async def provider_models(name: str, session: SessionDep, settings: SettingsDep) -> list[str]:
    _check_name(name)
    try:
        return await _models(name, session, settings)
    except LLMError as exc:
        raise HTTPException(502, exc.message) from exc


# ---------------------------------------------------------------- tasks


class TaskOut(BaseModel):
    task: Task
    provider: str
    model: str
    fallback_to_local: bool
    is_default: bool


class TaskUpdate(BaseModel):
    task: Task
    provider: str
    model: str = Field(min_length=1, max_length=200)
    fallback_to_local: bool = True


@router.get("/tasks", response_model=list[TaskOut])
async def list_tasks(profile: ProfileDep, router_: RouterDep) -> list[TaskOut]:
    out = []
    for task in Task:
        row = await router_.session.get(TaskModel, (profile.id, task.value))
        if row:
            out.append(
                TaskOut(
                    task=task,
                    provider=row.provider,
                    model=row.model,
                    fallback_to_local=row.fallback_to_local,
                    is_default=False,
                )
            )
        else:
            d = router_.default_choice(task)
            out.append(
                TaskOut(
                    task=task,
                    provider=d.provider,
                    model=d.model,
                    fallback_to_local=True,
                    is_default=True,
                )
            )
    return out


@router.put("/tasks", response_model=list[TaskOut])
async def update_tasks(
    body: list[TaskUpdate], profile: ProfileDep, session: SessionDep, router_: RouterDep
) -> list[TaskOut]:
    for item in body:
        _check_name(item.provider)
        if item.task is Task.EMBED and not get_spec(item.provider).supports_embeddings:
            raise HTTPException(
                422,
                f"{get_spec(item.provider).label} has no embeddings API (use Ollama or OpenAI).",
            )
        row = await session.get(TaskModel, (profile.id, item.task.value))
        if row is None:
            row = TaskModel(profile_id=profile.id, task=item.task.value)
            session.add(row)
        row.provider, row.model, row.fallback_to_local = (
            item.provider,
            item.model.strip(),
            item.fallback_to_local,
        )
    await session.commit()
    return await list_tasks(profile, router_)


@router.delete("/tasks/{task}", response_model=list[TaskOut])
async def reset_task(
    task: Task, profile: ProfileDep, session: SessionDep, router_: RouterDep
) -> list[TaskOut]:
    row = await session.get(TaskModel, (profile.id, task.value))
    if row:
        await session.delete(row)
        await session.commit()
    return await list_tasks(profile, router_)


class TryResult(BaseModel):
    ok: bool
    provider: str | None = None
    model: str | None = None
    used_fallback: bool = False
    reply: str | None = None
    code: str | None = None
    message: str | None = None


@router.post("/tasks/{task}/test", response_model=TryResult)
async def test_task(task: Task, profile: ProfileDep, router_: RouterDep) -> TryResult:
    """Send a tiny prompt to the model chosen for a task (costs a few tokens)."""
    ctx = CallContext(profile_id=profile.id)
    try:
        if task is Task.EMBED:
            vectors = await router_.embed(["hello"], ctx)
            choice: ModelChoice = await router_.resolve(task, ctx)
            return TryResult(
                ok=True,
                provider=choice.provider,
                model=choice.model,
                reply=f"Embedding with {len(vectors[0])} dimensions.",
            )
        result = await router_.complete(
            task,
            [
                Message("system", "You are a helpful assistant. Answer in one short sentence."),
                Message("user", "In one sentence: what is a neural network?"),
            ],
            ctx,
        )
    except LLMError as exc:
        return TryResult(ok=False, code=exc.code.value, message=exc.message)
    return TryResult(
        ok=True,
        provider=result.provider,
        model=result.model,
        used_fallback=result.used_fallback,
        reply=result.text.strip()[:500],
    )


# ---------------------------------------------------------------- usage & budget


class UsageRow(BaseModel):
    provider: str
    model: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


class UsageOut(BaseModel):
    period: Literal["month"]
    since: datetime
    total_cost_usd: float
    monthly_limit_usd: float | None
    rows: list[UsageRow]


class BudgetIn(BaseModel):
    monthly_limit_usd: Decimal | None = Field(default=None, ge=0)


@router.get("/usage", response_model=UsageOut)
async def usage(profile: ProfileDep, session: SessionDep, settings: SettingsDep) -> UsageOut:
    since = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    stmt = (
        select(
            LLMUsage.provider,
            LLMUsage.model,
            func.coalesce(func.sum(case((LLMUsage.ok, 1), else_=0)), 0),
            func.coalesce(func.sum(LLMUsage.input_tokens), 0),
            func.coalesce(func.sum(LLMUsage.output_tokens), 0),
            func.coalesce(func.sum(LLMUsage.cost_usd), 0),
        )
        .where(LLMUsage.created_at >= since, LLMUsage.profile_id == profile.id)
        .group_by(LLMUsage.provider, LLMUsage.model)
    )
    rows = [
        UsageRow(
            provider=p,
            model=m,
            calls=c,
            input_tokens=i,
            output_tokens=o,
            cost_usd=float(cost or 0),
        )
        for p, m, c, i, o, cost in (await session.execute(stmt)).all()
    ]
    budget = await session.get(Budget, profile.id)
    limit: float | None = settings.monthly_budget_usd
    if budget is not None and budget.monthly_limit_usd is not None:
        limit = float(budget.monthly_limit_usd)
    return UsageOut(
        period="month",
        since=since,
        total_cost_usd=sum(r.cost_usd for r in rows),
        monthly_limit_usd=limit,
        rows=rows,
    )


@router.put("/budget", response_model=BudgetIn)
async def set_budget(body: BudgetIn, profile: ProfileDep, session: SessionDep) -> BudgetIn:
    row = await session.get(Budget, profile.id)
    if row is None:
        row = Budget(profile_id=profile.id)
        session.add(row)
    row.monthly_limit_usd = body.monthly_limit_usd
    await session.commit()
    return body


# ---------------------------------------------------------------- profile


class ProfileOut(BaseModel):
    id: str
    name: str
    reading_level: Literal["new", "business", "technical"]
    interests: list[str]
    onboarded: bool


class ProfileUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    reading_level: Literal["new", "business", "technical"] | None = None
    interests: list[str] | None = None
    onboarded: bool | None = None


def _profile_out(p: Profile) -> ProfileOut:
    return ProfileOut(
        id=str(p.id),
        name=p.name,
        reading_level=p.reading_level,
        interests=p.interests,
        onboarded=p.onboarded,
    )


profile_router = APIRouter(prefix="/profile", tags=["profile"])


@profile_router.get("", response_model=ProfileOut)
async def get_profile(profile: ProfileDep) -> ProfileOut:
    return _profile_out(profile)


@profile_router.patch("", response_model=ProfileOut)
async def update_profile(
    body: ProfileUpdate, profile: ProfileDep, session: SessionDep
) -> ProfileOut:
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(profile, field, value)
    await session.commit()
    return _profile_out(profile)


__all__ = ["router", "profile_router", "CHAT_TASKS"]
