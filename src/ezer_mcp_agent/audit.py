"""Tenant-scoped structured JSONL audit logging with secret redaction."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SENSITIVE_KEYS = {
    "authorization",
    "token",
    "jwt",
    "password",
    "secret",
    "api_key",
    "apikey",
}


def decode_jwt_claims_unverified(token: str) -> dict[str, Any]:
    """Decode JWT payload for audit attribution only.

    Signature verification is always enforced by Ezer's FastAPI backend (ES256 JWKS).
    """
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    payload = parts[1]
    padded = payload + "=" * (-len(payload) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def redact_sensitive(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: "[REDACTED]" if k.lower() in SENSITIVE_KEYS else redact_sensitive(v)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact_sensitive(v) for v in obj]
    return obj


class AuditLogger:
    """Append-only JSONL audit trail for every MCP tool invocation."""

    def __init__(self, log_path: str | Path) -> None:
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        *,
        jwt_token: str | None,
        tool: str,
        action_type: str,
        status: str,
        args: dict[str, Any] | None = None,
        summary: str = "",
    ) -> dict[str, Any]:
        claims = decode_jwt_claims_unverified(jwt_token) if jwt_token else {}
        app_meta = claims.get("app_metadata") or {}
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "actor_sub": claims.get("sub") or "anonymous",
            "actor_email": claims.get("email"),
            "tenant_id": app_meta.get("company_id") or claims.get("company_id"),
            "role": app_meta.get("role") or claims.get("role"),
            "tool": tool,
            "action_type": action_type,
            "status": status,
            "args": redact_sensitive(args or {}),
            "summary": summary,
        }
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, default=str) + "\n")
        return entry
