# Ezer Self-Hosted MCP Agent

Self-hosted **FastMCP** server (Streamable HTTP) and **PydanticAI** agent gateway for the **Ezer** platform, powered by local open-weights LLMs via **Ollama** or **vLLM** — with **zero paid third-party API tokens**.

## Architecture

```
Caller (Ezer Frontend / Open WebUI / curl)
   │  Authorization: Bearer <Supabase JWT>
   ▼
FastAPI Gateway (:8002)  ──►  Local LLM (Ollama :11434 / vLLM :8000)
   │  MCPToolset (Streamable HTTP)
   ▼
FastMCP Server (:8001/mcp)  ──►  Audit Log (data/audit.jsonl)
   │  Forwards caller's Supabase JWT
   ▼
Ezer Backend API (dev / demo)
```

### Security & Multi-Tenant Isolation
- **Caller JWT pass-through**: Every MCP tool forwards the caller's `Authorization: Bearer <supabase-jwt>` header directly to Ezer's FastAPI backend, preserving existing RLS, tenant isolation, RBAC, and MFA enforcement. No global service/secret key is used.
- **Read-only by default**: Write tools are disabled unless `AGENT_ENABLE_WRITE_TOOLS=true`.
- **Two-phase write confirmation**: Enabled write tools stage a pending action (`propose_*`) bound to the proposing user's `sub` with a TTL (`WRITE_CONFIRM_TTL_SECONDS`) and only execute after explicit `confirm_pending_action(confirmation_id)`.
- **Tenant-scoped audit logging**: Every tool call logs structured JSONL entries to `AUDIT_LOG_PATH` with secrets/tokens redacted.
- **Law 25 data residency**: All inference runs on your own VM; no candidate or recruiter PII is sent to external LLM APIs.

---

## Quick Start (Self-Hosted VM)

### 1. Configure environment
```bash
git clone https://github.com/Joshua80/ezer-mcp-agent.git
cd ezer-mcp-agent
cp .env.example .env
```

Edit `.env` to point `EZER_API_BASE_URL` at your Ezer **dev** or **demo** backend.

### 2. Start with CPU-only Ollama (default, $0 extra token cost)
```bash
docker compose up -d --build
docker exec ezer-ollama ollama pull qwen3:4b
```

### Optional Docker Compose Profiles
| Hardware / Option | Command | Recommended Model |
| --- | --- | --- |
| **CPU-only VM (16–32 GB RAM)** | `docker compose up -d --build` | `qwen3:4b` or `qwen3.5:9b` |
| **Single GPU + Ollama** | `docker compose --profile gpu-ollama up -d --build` | `qwen3.5:9b` or `qwen3.8:27b` |
| **Production GPU + vLLM** | `docker compose --profile vllm up -d --build` | `Qwen/Qwen3-8B` (set `LLM_BASE_URL=http://vllm:8000/v1`) |
| **Self-hosted Chat UI** | `docker compose --profile open-webui up -d` | Opens Open WebUI on port `3000` |

### 3. Verify native tool calling
```bash
python scripts/verify_llm_tools.py
```

### 4. Call the Agent API
```bash
curl -sS http://localhost:8002/health

curl -sS -X POST http://localhost:8002/api/agent/chat \
  -H "Authorization: Bearer <SUPABASE_JWT>" \
  -H "Content-Type: application/json" \
  -d '{"message": "List my active jobs"}'
```

---

## Available MCP Tools (`/mcp`)

### Read-Only Tools (Always Enabled)
- `get_my_profile` (`GET /api/auth/me`)
- `get_my_company` (`GET /api/company/my-company`)
- `list_my_jobs` (`GET /api/jobs/my-jobs`)
- `list_active_jobs` (`GET /api/jobs/active`)
- `get_job_applicants` (`GET /api/jobs/{job_id}/applicants`)
- `get_application_decisions` (`GET /api/applications/{application_id}/decisions`)
- `get_resume_parse_status` (`GET /api/resume/status/{resume_id}`)
- `list_agent_tasks` (`GET /api/integrations/agent-tasks`)
- `search_audit_logs` (`GET /api/audit-logs`)
- `get_compliance_policy` (`GET /api/compliance/policy`)

### Write Tools (Disabled by Default; Requires `AGENT_ENABLE_WRITE_TOOLS=true`)
- `propose_application_decision` -> `POST /api/applications/{application_id}/decision`
- `propose_reject_application` -> `POST /api/applications/{application_id}/reject`
- `propose_job_status_change` -> `PATCH /api/jobs/{job_id}/status`
- `propose_recruiter_invite` -> `POST /api/recruiters/invite`
- `confirm_pending_action` -> Executes a staged `confirmation_id` for the same authenticated user

---

## Deploy to GCP Cloud Run (Scale-to-Zero)

Deploys `ezer-mcp-agent-dev` and `ezer-mcp-agent-demo` in **`northamerica-northeast1` (Montreal)** on CPU (`4 vCPU / 8 GiB RAM`, `--min-instances=0`, Quebec/Law 25 residency, zero GPU quota required), pre-baking `qwen3:4b` into the container image:

```bash
bash scripts/deploy_cloudrun.sh
# Reuse the already-built Artifact Registry image without rebuilding:
SKIP_BUILD=true bash scripts/deploy_cloudrun.sh
# Optional: deploy with an NVIDIA L4 GPU in us-east4 once GPU quota is approved:
USE_GPU=true bash scripts/deploy_cloudrun.sh
```

---

## Local Development & Testing

```bash
uv venv -p 3.12 .venv
uv pip install --python .venv/bin/python -e ".[dev]"

# Fast unit + integration tests
.venv/bin/pytest -v -k "not live_ollama"

# Full end-to-end test (requires local Ollama with qwen3:4b on localhost:11434)
.venv/bin/pytest -v
```
