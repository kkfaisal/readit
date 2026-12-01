"""HTTP API: health, providers, tasks, usage, profile."""

import httpx
import respx


async def test_health_reports_each_service(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["redis"]["status"] == "down"  # nothing running in tests
    assert body["status"] == "degraded"


async def test_providers_listed_with_no_keys(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/settings/providers")
    providers = {p["name"]: p for p in resp.json()}
    assert set(providers) == {"ollama", "openai", "anthropic", "deepseek"}
    assert providers["ollama"]["enabled"] and providers["ollama"]["is_local"]
    assert not providers["openai"]["enabled"]
    assert providers["anthropic"]["supports_embeddings"] is False


async def test_save_key_is_masked_and_enables_provider(client: httpx.AsyncClient) -> None:
    resp = await client.put(
        "/api/settings/providers/openai", json={"api_key": "sk-proj-secret-9876"}
    )
    body = resp.json()
    assert body["enabled"] and body["has_key"]
    assert body["key_masked"] == "sk-…9876"
    assert "secret" not in resp.text

    cleared = (await client.put("/api/settings/providers/openai", json={"clear_key": True})).json()
    assert not cleared["has_key"] and not cleared["enabled"]


async def test_unknown_provider_404(client: httpx.AsyncClient) -> None:
    assert (await client.put("/api/settings/providers/nope", json={})).status_code == 404


@respx.mock
async def test_test_connection_success(client: httpx.AsyncClient) -> None:
    await client.put("/api/settings/providers/deepseek", json={"api_key": "sk-ds-123456789"})
    route = respx.get("https://api.deepseek.com/models").respond(
        200, json={"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}]}
    )
    body = (await client.post("/api/settings/providers/deepseek/test")).json()
    assert body["ok"] and body["models"] == ["deepseek-chat", "deepseek-reasoner"]
    assert route.calls.last.request.headers["authorization"] == "Bearer sk-ds-123456789"


@respx.mock
async def test_test_connection_bad_key(client: httpx.AsyncClient) -> None:
    await client.put("/api/settings/providers/anthropic", json={"api_key": "sk-ant-bad-0000"})
    respx.get("https://api.anthropic.com/v1/models?limit=100").respond(401)
    body = (await client.post("/api/settings/providers/anthropic/test")).json()
    assert body == {
        "ok": False,
        "code": "provider_auth",
        "models": [],
        "message": "Anthropic rejected the API key. Check it in Settings.",
    }


async def test_test_connection_ollama_unreachable(client: httpx.AsyncClient) -> None:
    body = (await client.post("/api/settings/providers/ollama/test")).json()
    assert not body["ok"] and body["code"] == "provider_unreachable"


async def test_tasks_defaults_update_and_reset(client: httpx.AsyncClient) -> None:
    tasks = {t["task"]: t for t in (await client.get("/api/settings/tasks")).json()}
    assert tasks["chat"]["is_default"] and tasks["chat"]["provider"] == "fake"

    resp = await client.put(
        "/api/settings/tasks",
        json=[{"task": "paper_card", "provider": "anthropic", "model": "claude-x"}],
    )
    tasks = {t["task"]: t for t in resp.json()}
    assert tasks["paper_card"]["provider"] == "anthropic" and not tasks["paper_card"]["is_default"]

    tasks = {t["task"]: t for t in (await client.delete("/api/settings/tasks/paper_card")).json()}
    assert tasks["paper_card"]["is_default"]


async def test_embed_task_rejects_chat_only_provider(client: httpx.AsyncClient) -> None:
    resp = await client.put(
        "/api/settings/tasks", json=[{"task": "embed", "provider": "deepseek", "model": "x"}]
    )
    assert resp.status_code == 422


async def test_try_task_model(client: httpx.AsyncClient) -> None:
    body = (await client.post("/api/settings/tasks/chat/test")).json()
    assert body["ok"] and body["reply"].startswith("echo:")


async def test_usage_and_budget(client: httpx.AsyncClient) -> None:
    await client.post("/api/settings/tasks/chat/test")
    await client.put("/api/settings/budget", json={"monthly_limit_usd": "5"})
    body = (await client.get("/api/settings/usage")).json()
    assert body["monthly_limit_usd"] == 5.0
    assert body["rows"][0]["calls"] == 1 and body["rows"][0]["provider"] == "fake"


async def test_usage_counts_only_successful_calls(client: httpx.AsyncClient) -> None:
    await client.put("/api/settings/providers/openai", json={"api_key": "sk-test-1234567"})
    await client.put(
        "/api/settings/tasks",
        json=[{"task": "chat", "provider": "openai", "model": "fail", "fallback_to_local": False}],
    )
    body = (await client.post("/api/settings/tasks/chat/test")).json()
    assert not body["ok"]  # fake "fail" model: unreachable, retried once, no fallback
    rows = (await client.get("/api/settings/usage")).json()["rows"]
    assert [(r["provider"], r["calls"]) for r in rows] == [("openai", 0)]


async def test_profile(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/profile")).json()["reading_level"] == "new"
    body = (
        await client.patch("/api/profile", json={"reading_level": "business", "onboarded": True})
    ).json()
    assert body["reading_level"] == "business" and body["onboarded"]
    assert (await client.patch("/api/profile", json={"reading_level": "x"})).status_code == 422
