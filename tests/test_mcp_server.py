"""Unit and integration tests for the Ezer FastMCP server (JWT pass-through, writes, audit)."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.server.dependencies import get_http_headers

from ezer_mcp_agent.audit import AuditLogger
from ezer_mcp_agent.config import Settings
from ezer_mcp_agent.confirmation import PendingActionStore
from ezer_mcp_agent.mcp_server import create_mcp_server


def _fake_jwt(sub: str, company_id: str = "comp-a", role: str = "recruiter") -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"ES256","typ":"JWT"}').decode().rstrip("=")
    payload_bytes = json.dumps(
        {
            "sub": sub,
            "email": f"{sub}@example.com",
            "app_metadata": {"company_id": company_id, "role": role},
        }
    ).encode()
    payload = base64.urlsafe_b64encode(payload_bytes).decode().rstrip("=")
    return f"{header}.{payload}.sig"


class FakeEzerClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def request(
        self,
        method: str,
        path: str,
        *,
        jwt_token: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        self.calls.append(
            {
                "method": method,
                "path": path,
                "jwt_token": jwt_token,
                "params": params,
                "json_body": json_body,
            }
        )
        if path == "/api/jobs/my-jobs":
            return [{"id": "job-1", "title": "Senior Backend Engineer", "status": "ACTIVE"}]
        if path == "/api/jobs/job-1/status":
            return {"id": "job-1", "status": json_body["status"]}
        return {"ok": True, "path": path}


@pytest.mark.asyncio
async def test_read_tool_rejects_missing_jwt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_client = FakeEzerClient()
    audit = AuditLogger(tmp_path / "audit.jsonl")
    mcp = create_mcp_server(
        Settings(audit_log_path=str(tmp_path / "audit.jsonl")),
        ezer_client=fake_client,
        audit_logger=audit,
    )
    monkeypatch.setattr("ezer_mcp_agent.mcp_server.get_http_headers", lambda **_kw: {})

    async with Client(mcp) as client:
        with pytest.raises(Exception, match="Missing Authorization"):
            await client.call_tool("list_my_jobs", {})

    assert fake_client.calls == []


@pytest.mark.asyncio
async def test_read_tool_forwards_caller_jwt_and_logs_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jwt = _fake_jwt("user-1", company_id="tenant-alpha")
    fake_client = FakeEzerClient()
    audit_file = tmp_path / "audit.jsonl"
    mcp = create_mcp_server(
        Settings(audit_log_path=str(audit_file)),
        ezer_client=fake_client,
        audit_logger=AuditLogger(audit_file),
    )
    monkeypatch.setattr(
        "ezer_mcp_agent.mcp_server.get_http_headers",
        lambda **_kw: {"authorization": f"Bearer {jwt}"},
    )

    async with Client(mcp) as client:
        res = await client.call_tool("list_my_jobs", {})

    assert len(fake_client.calls) == 1
    assert fake_client.calls[0]["method"] == "GET"
    assert fake_client.calls[0]["path"] == "/api/jobs/my-jobs"
    assert fake_client.calls[0]["jwt_token"] == jwt
    assert "Senior Backend Engineer" in str(res)

    entries = [json.loads(line) for line in audit_file.read_text().splitlines()]
    assert len(entries) == 1
    assert entries[0]["actor_sub"] == "user-1"
    assert entries[0]["tenant_id"] == "tenant-alpha"
    assert entries[0]["action_type"] == "read"
    assert jwt not in audit_file.read_text()


@pytest.mark.asyncio
async def test_write_tool_blocked_when_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jwt = _fake_jwt("user-1")
    fake_client = FakeEzerClient()
    audit_file = tmp_path / "audit.jsonl"
    mcp = create_mcp_server(
        Settings(
            agent_enable_write_tools=False,
            audit_log_path=str(audit_file),
        ),
        ezer_client=fake_client,
        audit_logger=AuditLogger(audit_file),
    )
    monkeypatch.setattr(
        "ezer_mcp_agent.mcp_server.get_http_headers",
        lambda **_kw: {"authorization": f"Bearer {jwt}"},
    )

    async with Client(mcp) as client:
        with pytest.raises(Exception, match="Write tools are disabled"):
            await client.call_tool(
                "propose_job_status_change", {"job_id": "job-1", "status": "CLOSED"}
            )

    assert fake_client.calls == []


@pytest.mark.asyncio
async def test_two_phase_write_confirmation_and_actor_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jwt_a = _fake_jwt("user-a", company_id="tenant-a")
    jwt_b = _fake_jwt("user-b", company_id="tenant-b")
    current_jwt = {"val": jwt_a}

    fake_client = FakeEzerClient()
    audit_file = tmp_path / "audit.jsonl"
    mcp = create_mcp_server(
        Settings(
            agent_enable_write_tools=True,
            audit_log_path=str(audit_file),
        ),
        ezer_client=fake_client,
        audit_logger=AuditLogger(audit_file),
        pending_store=PendingActionStore(ttl_seconds=60),
    )
    monkeypatch.setattr(
        "ezer_mcp_agent.mcp_server.get_http_headers",
        lambda **_kw: {"authorization": f"Bearer {current_jwt['val']}"},
    )

    async with Client(mcp) as client:
        propose_res = await client.call_tool(
            "propose_job_status_change", {"job_id": "job-1", "status": "CLOSED"}
        )
        # No write executed yet
        assert fake_client.calls == []

        data = propose_res.data
        assert data["status"] == "PENDING_CONFIRMATION"
        cid = data["confirmation_id"]

        # Different user cannot confirm user-a's pending write
        current_jwt["val"] = jwt_b
        with pytest.raises(Exception, match="different authenticated user"):
            await client.call_tool("confirm_pending_action", {"confirmation_id": cid})
        assert fake_client.calls == []

        # Original user confirms -> PATCH executes
        current_jwt["val"] = jwt_a
        confirm_res = await client.call_tool(
            "confirm_pending_action", {"confirmation_id": cid}
        )
        assert confirm_res.data["status"] == "EXECUTED"

    assert len(fake_client.calls) == 1
    assert fake_client.calls[0]["method"] == "PATCH"
    assert fake_client.calls[0]["path"] == "/api/jobs/job-1/status"
    assert fake_client.calls[0]["json_body"] == {"status": "CLOSED"}

    entries = [json.loads(line) for line in audit_file.read_text().splitlines()]
    assert [e["action_type"] for e in entries] == ["write_proposed", "write_executed"]


@pytest.mark.asyncio
async def test_recruiter_agent_tab_read_and_write_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jwt = _fake_jwt("recruiter-1", company_id="tenant-ezer")
    fake_client = FakeEzerClient()
    audit_file = tmp_path / "audit.jsonl"
    mcp = create_mcp_server(
        Settings(
            agent_enable_write_tools=True,
            audit_log_path=str(audit_file),
        ),
        ezer_client=fake_client,
        audit_logger=AuditLogger(audit_file),
        pending_store=PendingActionStore(ttl_seconds=60),
    )
    monkeypatch.setattr(
        "ezer_mcp_agent.mcp_server.get_http_headers",
        lambda **_kw: {"authorization": f"Bearer {jwt}"},
    )

    async with Client(mcp) as client:
        # Read-only discovery tools
        await client.call_tool("find_silver_medalists", {"job_id": "job-1"})
        await client.call_tool("find_internal_mobility_matches", {"job_id": "job-1"})

        # Confirmation-gated Agents tab write tools
        approve_prop = await client.call_tool(
            "propose_approve_agent_task", {"task_id": "task-1"}
        )
        await client.call_tool(
            "confirm_pending_action",
            {"confirmation_id": approve_prop.data["confirmation_id"]},
        )

        dismiss_prop = await client.call_tool(
            "propose_dismiss_agent_task", {"task_id": "task-2"}
        )
        await client.call_tool(
            "confirm_pending_action",
            {"confirmation_id": dismiss_prop.data["confirmation_id"]},
        )

        brief_prop = await client.call_tool(
            "propose_hiring_manager_brief", {"job_id": "job-1"}
        )
        await client.call_tool(
            "confirm_pending_action",
            {"confirmation_id": brief_prop.data["confirmation_id"]},
        )

        audition_prop = await client.call_tool(
            "propose_micro_audition", {"assessment_id": "assess-1"}
        )
        await client.call_tool(
            "confirm_pending_action",
            {"confirmation_id": audition_prop.data["confirmation_id"]},
        )

    paths = [(c["method"], c["path"]) for c in fake_client.calls]
    assert paths == [
        ("GET", "/api/integrations/silver-medalists"),
        ("GET", "/api/integrations/internal-mobility/matches"),
        ("POST", "/api/integrations/agent-tasks/task-1/approve"),
        ("POST", "/api/integrations/agent-tasks/task-2/dismiss"),
        ("POST", "/api/integrations/agents/hiring_manager_brief"),
        ("POST", "/api/integrations/agents/audition"),
    ]

