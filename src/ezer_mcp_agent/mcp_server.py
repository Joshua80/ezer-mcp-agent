"""Ezer FastMCP server (Streamable HTTP) with caller JWT pass-through and audit logging."""

from __future__ import annotations

from typing import Any, Literal

from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_headers

from ezer_mcp_agent.audit import AuditLogger, decode_jwt_claims_unverified
from ezer_mcp_agent.config import Settings, get_settings
from ezer_mcp_agent.confirmation import PendingActionStore
from ezer_mcp_agent.ezer_client import EzerApiClient

AdvanceDecision = Literal[
    "REVIEWED", "SHORTLISTED", "INTERVIEWED", "OFFERED", "HIRED"
]
RejectionReason = Literal[
    "Not enough relevant experience",
    "Salary expectations misaligned",
    "Position filled by another candidate",
    "Other",
]
JobStatus = Literal["ACTIVE", "CLOSED"]

READ_ONLY_TOOLS = frozenset(
    {
        "get_my_profile",
        "get_my_company",
        "list_my_jobs",
        "list_active_jobs",
        "get_job_applicants",
        "get_application_decisions",
        "get_resume_parse_status",
        "list_agent_tasks",
        "find_silver_medalists",
        "find_internal_mobility_matches",
        "search_audit_logs",
        "get_compliance_policy",
    }
)

WRITE_TOOLS = frozenset(
    {
        "propose_application_decision",
        "propose_reject_application",
        "propose_job_status_change",
        "propose_recruiter_invite",
        "propose_approve_agent_task",
        "propose_dismiss_agent_task",
        "propose_hiring_manager_brief",
        "propose_micro_audition",
        "confirm_pending_action",
    }
)


def _extract_bearer_token() -> str:
    headers = get_http_headers(include={"authorization"})
    auth = headers.get("authorization") or headers.get("Authorization") or ""
    if not auth.lower().startswith("bearer "):
        raise PermissionError(
            "Missing Authorization: Bearer <supabase-jwt> header."
        )
    token = auth[7:].strip()
    if not token:
        raise PermissionError("Empty Bearer token in Authorization header.")
    return token


def _actor_sub(jwt_token: str) -> str:
    claims = decode_jwt_claims_unverified(jwt_token)
    return str(claims.get("sub") or "unknown")


def create_mcp_server(
    settings: Settings | None = None,
    *,
    ezer_client: EzerApiClient | None = None,
    audit_logger: AuditLogger | None = None,
    pending_store: PendingActionStore | None = None,
) -> FastMCP:
    cfg = settings or get_settings()
    client = ezer_client or EzerApiClient(
        cfg.ezer_api_base_url, timeout=cfg.ezer_request_timeout_seconds
    )
    audit = audit_logger or AuditLogger(cfg.audit_log_path)
    store = pending_store or PendingActionStore(
        ttl_seconds=cfg.write_confirm_ttl_seconds
    )

    mcp = FastMCP(
        name="ezer-mcp-server",
        instructions=(
            "Tenant-isolated MCP server for the Ezer recruiting platform. "
            "Every tool forwards the caller's Supabase JWT to Ezer's API. "
            "Write actions require a two-step propose -> confirm flow."
        ),
    )

    async def _call_read(
        tool_name: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        args_for_audit: dict[str, Any] | None = None,
    ) -> Any:
        token = _extract_bearer_token()
        try:
            result = await client.request("GET", path, jwt_token=token, params=params)
            audit.record(
                jwt_token=token,
                tool=tool_name,
                action_type="read",
                status="ok",
                args=args_for_audit or params or {},
            )
            return result
        except Exception as exc:
            audit.record(
                jwt_token=token,
                tool=tool_name,
                action_type="read",
                status="error",
                args=args_for_audit or params or {},
                summary=str(exc),
            )
            raise

    # ------------------------------------------------------------------
    # Step 2: Read-only Ezer tools (always enabled, JWT pass-through)
    # ------------------------------------------------------------------

    @mcp.tool()
    async def get_my_profile() -> dict[str, Any]:
        """Return the authenticated Ezer user's profile, role, and company context."""
        return await _call_read("get_my_profile", "/api/auth/me")

    @mcp.tool()
    async def get_my_company() -> dict[str, Any]:
        """Return the authenticated user's company metadata in Ezer."""
        return await _call_read("get_my_company", "/api/company/my-company")

    def _compact_job(item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            return {"value": item}
        job = item.get("job") if isinstance(item.get("job"), dict) else item
        summary: dict[str, Any] = {
            "id": job.get("id"),
            "title": job.get("title"),
            "status": job.get("status"),
            "location": job.get("location"),
            "work_arrangement": job.get("work_arrangement"),
            "employment_type": job.get("employment_type"),
            "department": job.get("department"),
            "salary_range": job.get("salary_range"),
        }
        if "match_score" in item:
            summary["match_score"] = item.get("match_score")
        if "is_recommended" in item:
            summary["is_recommended"] = item.get("is_recommended")
        return {k: v for k, v in summary.items() if v is not None}

    @mcp.tool()
    async def list_my_jobs(limit: int = 8) -> Any:
        """List jobs owned by the currently authenticated Ezer recruiter (compact summary)."""
        raw = await _call_read("list_my_jobs", "/api/jobs/my-jobs")
        if isinstance(raw, list):
            capped = max(1, min(limit, 50))
            return {
                "total_count": len(raw),
                "returned_count": min(len(raw), capped),
                "jobs": [_compact_job(item) for item in raw[:capped]],
            }
        return raw

    @mcp.tool()
    async def list_active_jobs(limit: int = 8) -> Any:
        """List active jobs visible to the authenticated user (compact summary)."""
        raw = await _call_read("list_active_jobs", "/api/jobs/active")
        if isinstance(raw, list):
            capped = max(1, min(limit, 50))
            return {
                "total_count": len(raw),
                "returned_count": min(len(raw), capped),
                "jobs": [_compact_job(item) for item in raw[:capped]],
            }
        return raw

    @mcp.tool()
    async def get_job_applicants(job_id: str) -> Any:
        """List applicants for a specific Ezer job ID."""
        return await _call_read(
            "get_job_applicants",
            f"/api/jobs/{job_id}/applicants",
            args_for_audit={"job_id": job_id},
        )

    @mcp.tool()
    async def get_application_decisions(application_id: str) -> Any:
        """List decision history for a specific candidate application UUID."""
        return await _call_read(
            "get_application_decisions",
            f"/api/applications/{application_id}/decisions",
            args_for_audit={"application_id": application_id},
        )

    @mcp.tool()
    async def get_resume_parse_status(resume_id: str) -> Any:
        """Check resume parsing status (PROCESSING, COMPLETED, FAILED) for a resume ID."""
        return await _call_read(
            "get_resume_parse_status",
            f"/api/resume/status/{resume_id}",
            args_for_audit={"resume_id": resume_id},
        )

    @mcp.tool()
    async def list_agent_tasks(
        status: str | None = "PENDING_APPROVAL",
    ) -> Any:
        """List Ezer integration agent tasks, optionally filtered by status."""
        return await _call_read(
            "list_agent_tasks",
            "/api/integrations/agent-tasks",
            params={"status": status},
        )

    @mcp.tool()
    async def find_silver_medalists(
        job_id: str,
        min_score: int = 60,
        limit: int = 10,
    ) -> Any:
        """Find strong past applicants (Silver Medalists) from the tenant ATS who match an open job."""
        return await _call_read(
            "find_silver_medalists",
            "/api/integrations/silver-medalists",
            params={
                "job_id": job_id,
                "min_score": max(0, min(min_score, 100)),
                "limit": max(1, min(limit, 25)),
            },
        )

    @mcp.tool()
    async def find_internal_mobility_matches(
        job_id: str,
        min_score: int = 55,
        limit: int = 10,
    ) -> Any:
        """Find de-identified internal employees who match an open job."""
        return await _call_read(
            "find_internal_mobility_matches",
            "/api/integrations/internal-mobility/matches",
            params={
                "job_id": job_id,
                "min_score": max(0, min(min_score, 100)),
                "limit": max(1, min(limit, 25)),
            },
        )

    @mcp.tool()
    async def search_audit_logs(
        page: int = 1,
        page_size: int = 25,
        action: str | None = None,
        entity_type: str | None = None,
        search: str | None = None,
    ) -> Any:
        """Search tenant-scoped Ezer audit logs."""
        return await _call_read(
            "search_audit_logs",
            "/api/audit-logs",
            params={
                "page": page,
                "page_size": min(max(page_size, 1), 100),
                "action": action,
                "entity_type": entity_type,
                "search": search,
            },
        )

    @mcp.tool()
    async def get_compliance_policy() -> Any:
        """Return the tenant's compliance and AI disclosure policy."""
        return await _call_read("get_compliance_policy", "/api/compliance/policy")

    # ------------------------------------------------------------------
    # Step 4: Confirmation-gated write tools + audit logging
    # ------------------------------------------------------------------

    def _require_writes_enabled(token: str, tool_name: str) -> None:
        if not cfg.agent_enable_write_tools:
            audit.record(
                jwt_token=token,
                tool=tool_name,
                action_type="write_denied",
                status="denied",
                summary="AGENT_ENABLE_WRITE_TOOLS is false",
            )
            raise PermissionError(
                "Write tools are disabled. Set AGENT_ENABLE_WRITE_TOOLS=true to enable."
            )

    @mcp.tool()
    async def propose_application_decision(
        application_id: str,
        decision: AdvanceDecision,
        comment: str,
    ) -> dict[str, Any]:
        """Stage a candidate stage decision (does NOT execute until confirmed)."""
        token = _extract_bearer_token()
        _require_writes_enabled(token, "propose_application_decision")
        if len(comment.strip()) < 3:
            raise ValueError("Comment must be at least 3 characters.")

        payload = {"decision": decision, "comment": comment.strip()}
        action = store.create(
            actor_sub=_actor_sub(token),
            tool_name="propose_application_decision",
            method="POST",
            path=f"/api/applications/{application_id}/decision",
            payload=payload,
            preview=f"Advance application {application_id} to {decision}",
        )
        audit.record(
            jwt_token=token,
            tool="propose_application_decision",
            action_type="write_proposed",
            status="pending_confirmation",
            args={"application_id": application_id, **payload},
            summary=action.confirmation_id,
        )
        return {
            "status": "PENDING_CONFIRMATION",
            "confirmation_id": action.confirmation_id,
            "preview": action.preview,
            "expires_in_seconds": cfg.write_confirm_ttl_seconds,
            "instruction": (
                "Ask the user to explicitly confirm before calling "
                "confirm_pending_action with this confirmation_id."
            ),
        }

    @mcp.tool()
    async def propose_reject_application(
        application_id: str,
        reasons: list[RejectionReason],
        comment: str | None = None,
    ) -> dict[str, Any]:
        """Stage a candidate rejection (does NOT execute until confirmed)."""
        token = _extract_bearer_token()
        _require_writes_enabled(token, "propose_reject_application")
        if not reasons:
            raise ValueError("At least one rejection reason is required.")

        payload = {"reasons": reasons, "comment": comment}
        action = store.create(
            actor_sub=_actor_sub(token),
            tool_name="propose_reject_application",
            method="POST",
            path=f"/api/applications/{application_id}/reject",
            payload=payload,
            preview=f"Reject application {application_id} (reasons: {', '.join(reasons)})",
        )
        audit.record(
            jwt_token=token,
            tool="propose_reject_application",
            action_type="write_proposed",
            status="pending_confirmation",
            args={"application_id": application_id, **payload},
            summary=action.confirmation_id,
        )
        return {
            "status": "PENDING_CONFIRMATION",
            "confirmation_id": action.confirmation_id,
            "preview": action.preview,
            "expires_in_seconds": cfg.write_confirm_ttl_seconds,
        }

    @mcp.tool()
    async def propose_job_status_change(
        job_id: str,
        status: JobStatus,
    ) -> dict[str, Any]:
        """Stage opening (ACTIVE) or closing (CLOSED) a job (does NOT execute until confirmed)."""
        token = _extract_bearer_token()
        _require_writes_enabled(token, "propose_job_status_change")

        payload = {"status": status}
        action = store.create(
            actor_sub=_actor_sub(token),
            tool_name="propose_job_status_change",
            method="PATCH",
            path=f"/api/jobs/{job_id}/status",
            payload=payload,
            preview=f"Set job {job_id} status to {status}",
        )
        audit.record(
            jwt_token=token,
            tool="propose_job_status_change",
            action_type="write_proposed",
            status="pending_confirmation",
            args={"job_id": job_id, **payload},
            summary=action.confirmation_id,
        )
        return {
            "status": "PENDING_CONFIRMATION",
            "confirmation_id": action.confirmation_id,
            "preview": action.preview,
            "expires_in_seconds": cfg.write_confirm_ttl_seconds,
        }

    @mcp.tool()
    async def propose_recruiter_invite(email: str) -> dict[str, Any]:
        """Stage a recruiter invitation email (does NOT execute until confirmed)."""
        token = _extract_bearer_token()
        _require_writes_enabled(token, "propose_recruiter_invite")

        payload = {"email": email.strip()}
        action = store.create(
            actor_sub=_actor_sub(token),
            tool_name="propose_recruiter_invite",
            method="POST",
            path="/api/recruiters/invite",
            payload=payload,
            preview=f"Invite recruiter {payload['email']}",
        )
        audit.record(
            jwt_token=token,
            tool="propose_recruiter_invite",
            action_type="write_proposed",
            status="pending_confirmation",
            args=payload,
            summary=action.confirmation_id,
        )
        return {
            "status": "PENDING_CONFIRMATION",
            "confirmation_id": action.confirmation_id,
            "preview": action.preview,
            "expires_in_seconds": cfg.write_confirm_ttl_seconds,
        }

    @mcp.tool()
    async def propose_approve_agent_task(
        task_id: str,
        selected_tier: Literal["conservative", "target", "competitive"] | None = None,
    ) -> dict[str, Any]:
        """Stage approving a pending Ezer agent proposal (does NOT execute until confirmed)."""
        token = _extract_bearer_token()
        _require_writes_enabled(token, "propose_approve_agent_task")

        payload: dict[str, Any] | None = (
            {"selected_tier": selected_tier} if selected_tier else None
        )
        action = store.create(
            actor_sub=_actor_sub(token),
            tool_name="propose_approve_agent_task",
            method="POST",
            path=f"/api/integrations/agent-tasks/{task_id}/approve",
            payload=payload,
            preview=f"Approve pending agent proposal {task_id}",
        )
        audit.record(
            jwt_token=token,
            tool="propose_approve_agent_task",
            action_type="write_proposed",
            status="pending_confirmation",
            args={"task_id": task_id, **(payload or {})},
            summary=action.confirmation_id,
        )
        return {
            "status": "PENDING_CONFIRMATION",
            "confirmation_id": action.confirmation_id,
            "preview": action.preview,
            "expires_in_seconds": cfg.write_confirm_ttl_seconds,
        }

    @mcp.tool()
    async def propose_dismiss_agent_task(task_id: str) -> dict[str, Any]:
        """Stage dismissing a pending Ezer agent proposal (does NOT execute until confirmed)."""
        token = _extract_bearer_token()
        _require_writes_enabled(token, "propose_dismiss_agent_task")

        action = store.create(
            actor_sub=_actor_sub(token),
            tool_name="propose_dismiss_agent_task",
            method="POST",
            path=f"/api/integrations/agent-tasks/{task_id}/dismiss",
            payload=None,
            preview=f"Dismiss pending agent proposal {task_id}",
        )
        audit.record(
            jwt_token=token,
            tool="propose_dismiss_agent_task",
            action_type="write_proposed",
            status="pending_confirmation",
            args={"task_id": task_id},
            summary=action.confirmation_id,
        )
        return {
            "status": "PENDING_CONFIRMATION",
            "confirmation_id": action.confirmation_id,
            "preview": action.preview,
            "expires_in_seconds": cfg.write_confirm_ttl_seconds,
        }

    @mcp.tool()
    async def propose_hiring_manager_brief(job_id: str) -> dict[str, Any]:
        """Stage generating a hiring-manager brief proposal for an open job (does NOT execute until confirmed)."""
        token = _extract_bearer_token()
        _require_writes_enabled(token, "propose_hiring_manager_brief")

        payload = {"job_id": job_id}
        action = store.create(
            actor_sub=_actor_sub(token),
            tool_name="propose_hiring_manager_brief",
            method="POST",
            path="/api/integrations/agents/hiring_manager_brief",
            payload=payload,
            preview=f"Prepare hiring-manager brief for job {job_id}",
        )
        audit.record(
            jwt_token=token,
            tool="propose_hiring_manager_brief",
            action_type="write_proposed",
            status="pending_confirmation",
            args=payload,
            summary=action.confirmation_id,
        )
        return {
            "status": "PENDING_CONFIRMATION",
            "confirmation_id": action.confirmation_id,
            "preview": action.preview,
            "expires_in_seconds": cfg.write_confirm_ttl_seconds,
        }

    @mcp.tool()
    async def propose_micro_audition(assessment_id: str) -> dict[str, Any]:
        """Stage proposing a micro-audition invite for a scored ATS assessment (does NOT execute until confirmed)."""
        token = _extract_bearer_token()
        _require_writes_enabled(token, "propose_micro_audition")

        payload = {"assessment_id": assessment_id}
        action = store.create(
            actor_sub=_actor_sub(token),
            tool_name="propose_micro_audition",
            method="POST",
            path="/api/integrations/agents/audition",
            payload=payload,
            preview=f"Propose micro-audition invite for assessment {assessment_id}",
        )
        audit.record(
            jwt_token=token,
            tool="propose_micro_audition",
            action_type="write_proposed",
            status="pending_confirmation",
            args=payload,
            summary=action.confirmation_id,
        )
        return {
            "status": "PENDING_CONFIRMATION",
            "confirmation_id": action.confirmation_id,
            "preview": action.preview,
            "expires_in_seconds": cfg.write_confirm_ttl_seconds,
        }

    @mcp.tool()
    async def confirm_pending_action(confirmation_id: str) -> dict[str, Any]:
        """Execute a previously proposed write action after explicit user confirmation."""
        token = _extract_bearer_token()
        _require_writes_enabled(token, "confirm_pending_action")

        actor = _actor_sub(token)
        action = store.consume(confirmation_id, actor)
        try:
            result = await client.request(
                action.method,
                action.path,
                jwt_token=token,
                json_body=action.payload,
            )
            audit.record(
                jwt_token=token,
                tool=action.tool_name,
                action_type="write_executed",
                status="ok",
                args=action.payload,
                summary=f"{confirmation_id}: {action.preview}",
            )
            return {
                "status": "EXECUTED",
                "confirmation_id": confirmation_id,
                "preview": action.preview,
                "result": result,
            }
        except Exception as exc:
            audit.record(
                jwt_token=token,
                tool=action.tool_name,
                action_type="write_executed",
                status="error",
                args=action.payload,
                summary=f"{confirmation_id}: {exc}",
            )
            raise

    return mcp


def main() -> None:
    settings = get_settings()
    mcp = create_mcp_server(settings)
    mcp.run(
        transport="streamable-http",
        host=settings.mcp_host,
        port=settings.mcp_port,
        path="/mcp",
    )


if __name__ == "__main__":
    main()
