#!/usr/bin/env bash
set -euo pipefail

export OLLAMA_HOST="${OLLAMA_HOST:-127.0.0.1:11434}"
export MCP_HOST="${MCP_HOST:-127.0.0.1}"
export MCP_PORT="${MCP_PORT:-8001}"
export MCP_SERVER_URL="${MCP_SERVER_URL:-http://127.0.0.1:${MCP_PORT}/mcp}"
export LLM_BASE_URL="${LLM_BASE_URL:-http://127.0.0.1:11434/v1}"
export LLM_API_KEY="${LLM_API_KEY:-ollama}"
export LLM_MODEL="${LLM_MODEL:-qwen2.5:3b}"
export AUDIT_LOG_PATH="${AUDIT_LOG_PATH:-/tmp/audit.jsonl}"

# 1. Start local Ollama daemon on loopback only
ollama serve >/tmp/ollama.log 2>&1 &
OLLAMA_PID=$!

for _ in $(seq 1 30); do
  if curl -sf "http://127.0.0.1:11434/api/tags" >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

# Preload model into RAM in the background so the first chat turn is warm
curl -sf "http://127.0.0.1:11434/api/generate" \
  -H "Content-Type: application/json" \
  -d "{\"model\":\"${LLM_MODEL}\",\"prompt\":\"\",\"keep_alive\":\"15m\"}" \
  >/dev/null 2>&1 &

# 2. Start Ezer FastMCP server on loopback only
python -m ezer_mcp_agent.mcp_server >/tmp/mcp.log 2>&1 &
MCP_PID=$!

for _ in $(seq 1 30); do
  if python -c "import socket; s=socket.create_connection(('127.0.0.1', int('${MCP_PORT}')), 1); s.close()" 2>/dev/null; then
    break
  fi
  sleep 0.5
done

cleanup() {
  kill "$MCP_PID" "$OLLAMA_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# 3. Serve FastAPI gateway on Cloud Run $PORT
exec uvicorn ezer_mcp_agent.api:app --host 0.0.0.0 --port "${PORT:-8080}"
