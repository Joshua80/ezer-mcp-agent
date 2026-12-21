"""Step 3: PydanticAI agent wired to the Ezer FastMCP server and local Ollama/vLLM."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic_ai import Agent, UsageLimits
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from ezer_mcp_agent.config import Settings, get_settings
from ezer_mcp_agent.mcp_server import READ_ONLY_TOOLS, WRITE_TOOLS

SYSTEM_PROMPT = (
    "You are the Ezer hiring assistant. "
    "Use the provided Ezer MCP tools to answer questions accurately from live tenant data. "
    "Never fabricate candidate, job, or audit data. "
    "If the message starts with [Active screen: ...], use that job_id or application_id directly without asking the user to repeat it. "
    "Keep replies concise and in plain language (one short bullet per item, at most 8 items unless the user asks for more). "
    "For any write or mutation request, call the matching propose_* tool first, summarize the proposed change clearly, "
    "and include `confirmation_id: <uuid>` on its own line so the UI can show a confirmation button; "
    "never execute a write without explicit user confirmation."
)


@dataclass
class AgentRunResult:
    answer: str
    model: str
    tool_calls_used: int
    requests_used: int


def build_local_model(settings: Settings) -> OpenAIChatModel:
    provider = OpenAIProvider(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
    )
    return OpenAIChatModel(
        model_name=settings.llm_model,
        provider=provider,
    )


def build_toolset(
    settings: Settings,
    *,
    jwt_token: str,
    allow_writes: bool | None = None,
) -> Any:
    writes_allowed = (
        settings.agent_enable_write_tools if allow_writes is None else allow_writes
    )
    allowed_names = (
        READ_ONLY_TOOLS | WRITE_TOOLS if writes_allowed else READ_ONLY_TOOLS
    )
    toolset = MCPToolset(
        settings.mcp_server_url,
        headers={"Authorization": f"Bearer {jwt_token}"},
        cache_tools=True,
    )
    return toolset.filtered(lambda _ctx, tool_def: tool_def.name in allowed_names)


async def run_ezer_agent(
    prompt: str,
    *,
    jwt_token: str,
    settings: Settings | None = None,
    allow_writes: bool | None = None,
) -> AgentRunResult:
    if not jwt_token or not jwt_token.strip():
        raise PermissionError("A caller Supabase JWT is required to run the agent.")

    cfg = settings or get_settings()
    model = build_local_model(cfg)
    toolset = build_toolset(cfg, jwt_token=jwt_token, allow_writes=allow_writes)

    agent = Agent(
        model=model,
        system_prompt=SYSTEM_PROMPT,
        toolsets=[toolset],
    )
    limits = UsageLimits(
        request_limit=cfg.agent_max_steps,
        tool_calls_limit=cfg.agent_max_steps,
    )

    async with agent:
        result = await agent.run(prompt, usage_limits=limits)

    usage = result.usage
    return AgentRunResult(
        answer=str(result.output),
        model=cfg.llm_model,
        tool_calls_used=getattr(usage, "tool_calls", 0) or 0,
        requests_used=getattr(usage, "requests", 0) or 0,
    )
