"""Configuration loaded from environment variables / .env."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Ezer backend (dev or demo)
    ezer_api_base_url: str = (
        "https://ezer-api-dev-334750274257.northamerica-northeast1.run.app"
    )
    ezer_request_timeout_seconds: float = 15.0

    # Local OpenAI-compatible LLM (Ollama or vLLM — zero paid third-party tokens)
    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "ollama"
    llm_model: str = "qwen2.5:3b"

    # FastMCP server (Streamable HTTP)
    mcp_host: str = "0.0.0.0"
    mcp_port: int = 8001
    mcp_server_url: str = "http://localhost:8001/mcp"

    # Agent FastAPI gateway
    agent_api_host: str = "0.0.0.0"
    agent_api_port: int = 8002
    agent_max_steps: int = 6
    agent_enable_write_tools: bool = False
    cors_allow_origins: str = (
        "https://dev.app.ezerplatform.com,"
        "https://demo.app.ezerplatform.com,"
        "http://localhost:5173,"
        "http://127.0.0.1:5173"
    )

    # Audit & confirmation
    audit_log_path: str = "./data/audit.jsonl"
    write_confirm_ttl_seconds: int = 300


@lru_cache
def get_settings() -> Settings:
    return Settings()
