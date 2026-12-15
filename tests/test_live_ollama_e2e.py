"""End-to-end test: PydanticAI + local Ollama (qwen3:4b) + Streamable HTTP FastMCP + mock Ezer API."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Header, HTTPException

from ezer_mcp_agent.agent import run_ezer_agent
from ezer_mcp_agent.audit import AuditLogger
from ezer_mcp_agent.config import Settings
from ezer_mcp_agent.mcp_server import create_mcp_server


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _live_model() -> str:
    return os.getenv("LLM_MODEL", "qwen2.5:3b")


def _ollama_available() -> bool:
    try:
        r = httpx.get("http://localhost:11434/api/tags", timeout=2.0)
        return r.status_code == 200 and _live_model() in r.text
    except Exception:
        return False


def _fake_jwt() -> str:
    h = base64.urlsafe_b64encode(b'{"alg":"ES256"}').decode().rstrip("=")
    p = (
        base64.urlsafe_b64encode(
            json.dumps({"sub": "recruiter-42", "app_metadata": {"company_id": "co-ezer"}}).encode()
        )
        .decode()
        .rstrip("=")
    )
    return f"{h}.{p}.sig"


@pytest.mark.asyncio
@pytest.mark.skipif(
    not _ollama_available() and not os.getenv("RUN_LIVE_OLLAMA_TEST"),
    reason="Local Ollama with qwen3:4b not running on localhost:11434",
)
async def test_live_ollama_fastmcp_end_to_end(tmp_path: Path) -> None:
    expected_jwt = _fake_jwt()
    received_auth: list[str] = []

    # 1. Mock Ezer backend API verifying Bearer JWT pass-through
    mock_ezer = FastAPI()

    @mock_ezer.get("/api/jobs/my-jobs")
    def my_jobs(authorization: str | None = Header(default=None)):
        if authorization != f"Bearer {expected_jwt}":
            raise HTTPException(status_code=401, detail="Invalid token")
        received_auth.append(authorization)
        return [
            {"id": "job-101", "title": "Staff ML Platform Engineer", "status": "ACTIVE"},
            {"id": "job-102", "title": "QA Automation Lead", "status": "CLOSED"},
        ]

    ezer_port = _free_port()
    mcp_port = _free_port()
    audit_file = tmp_path / "audit.jsonl"

    settings = Settings(
        ezer_api_base_url=f"http://127.0.0.1:{ezer_port}",
        llm_base_url="http://localhost:11434/v1",
        llm_api_key="ollama",
        llm_model=_live_model(),
        mcp_server_url=f"http://127.0.0.1:{mcp_port}/mcp",
        audit_log_path=str(audit_file),
        agent_max_steps=6,
    )

    mcp = create_mcp_server(settings, audit_logger=AuditLogger(audit_file))
    mcp_app = mcp.http_app(path="/mcp", transport="streamable-http")

    ezer_srv = uvicorn.Server(
        uvicorn.Config(mock_ezer, host="127.0.0.1", port=ezer_port, log_level="warning")
    )
    mcp_srv = uvicorn.Server(
        uvicorn.Config(mcp_app, host="127.0.0.1", port=mcp_port, log_level="warning")
    )

    t1 = threading.Thread(target=ezer_srv.run, daemon=True)
    t2 = threading.Thread(target=mcp_srv.run, daemon=True)
    t1.start()
    t2.start()

    # Wait briefly for both local servers
    deadline = time.time() + 10
    while time.time() < deadline:
        if ezer_srv.started and mcp_srv.started:
            break
        await asyncio.sleep(0.1)

    try:
        result = await run_ezer_agent(
            "Call list_my_jobs and tell me the title of my active job.",
            jwt_token=expected_jwt,
            settings=settings,
        )
    finally:
        ezer_srv.should_exit = True
        mcp_srv.should_exit = True

    assert result.tool_calls_used >= 1
    assert "Staff ML Platform Engineer" in result.answer
    assert received_auth == [f"Bearer {expected_jwt}"]
    audit_lines = [json.loads(x) for x in audit_file.read_text().splitlines()]
    assert any(
        e["tool"] == "list_my_jobs" and e["actor_sub"] == "recruiter-42"
        for e in audit_lines
    )
