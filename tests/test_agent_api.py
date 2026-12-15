"""Tests for the FastAPI agent gateway."""

from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from ezer_mcp_agent.agent import AgentRunResult
from ezer_mcp_agent.api import app


def test_health_and_tools_endpoints() -> None:
    client = TestClient(app)
    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    r_tools = client.get("/api/agent/tools")
    assert r_tools.status_code == 200
    body = r_tools.json()
    assert "list_my_jobs" in body["read_tools"]
    assert body["write_tools"] == []


def test_chat_requires_bearer_token() -> None:
    client = TestClient(app)
    resp = client.post("/api/agent/chat", json={"message": "List my jobs"})
    assert resp.status_code == 401


def test_chat_forwards_jwt_to_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, str] = {}

    async def fake_run(prompt: str, *, jwt_token: str, settings=None, allow_writes=None):
        captured["prompt"] = prompt
        captured["jwt_token"] = jwt_token
        return AgentRunResult(
            answer="You have 1 active job: Senior Backend Engineer.",
            model="qwen3:4b",
            tool_calls_used=1,
            requests_used=2,
        )

    monkeypatch.setattr("ezer_mcp_agent.api.run_ezer_agent", fake_run)

    client = TestClient(app)
    resp = client.post(
        "/api/agent/chat",
        headers={"Authorization": "Bearer test-jwt-123"},
        json={"message": "Show my jobs"},
    )
    assert resp.status_code == 200
    assert resp.json()["tool_calls_used"] == 1
    assert captured == {"prompt": "Show my jobs", "jwt_token": "test-jwt-123"}


def test_cors_allows_ezer_frontend_origins() -> None:
    client = TestClient(app)
    resp = client.options(
        "/api/agent/chat",
        headers={
            "Origin": "https://dev.app.ezerplatform.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization,Content-Type",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "https://dev.app.ezerplatform.com"
