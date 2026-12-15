"""Step 5: FastAPI gateway exposing the self-hosted Ezer MCP agent."""

from __future__ import annotations

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from ezer_mcp_agent.agent import run_ezer_agent
from ezer_mcp_agent.config import Settings, get_settings
from ezer_mcp_agent.mcp_server import READ_ONLY_TOOLS, WRITE_TOOLS

app = FastAPI(
    title="Ezer Self-Hosted MCP Agent Gateway",
    version="0.1.0",
)

_cors_origins = [
    origin.strip()
    for origin in get_settings().cors_allow_origins.split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)


class ChatResponse(BaseModel):
    answer: str
    model: str
    tool_calls_used: int
    requests_used: int


def _require_bearer_token(
    authorization: str | None = Header(default=None),
) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=401,
            detail="Missing Authorization: Bearer <supabase-jwt> header.",
        )
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Empty Bearer token.")
    return token


@app.get("/health")
def health(settings: Settings = Depends(get_settings)) -> dict[str, object]:
    return {
        "status": "ok",
        "llm_base_url": settings.llm_base_url,
        "llm_model": settings.llm_model,
        "mcp_server_url": settings.mcp_server_url,
        "write_tools_enabled": settings.agent_enable_write_tools,
    }


@app.get("/api/agent/tools")
def list_configured_tools(
    settings: Settings = Depends(get_settings),
) -> dict[str, list[str]]:
    return {
        "read_tools": sorted(READ_ONLY_TOOLS),
        "write_tools": sorted(WRITE_TOOLS) if settings.agent_enable_write_tools else [],
    }


@app.post("/api/agent/chat", response_model=ChatResponse)
async def chat(
    body: ChatRequest,
    jwt_token: str = Depends(_require_bearer_token),
    settings: Settings = Depends(get_settings),
) -> ChatResponse:
    try:
        res = await run_ezer_agent(
            body.message,
            jwt_token=jwt_token,
            settings=settings,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Agent execution failed: {exc}") from exc

    return ChatResponse(
        answer=res.answer,
        model=res.model,
        tool_calls_used=res.tool_calls_used,
        requests_used=res.requests_used,
    )
