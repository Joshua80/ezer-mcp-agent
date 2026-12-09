"""Async HTTP client forwarding caller Supabase JWTs to Ezer's FastAPI backend."""

from __future__ import annotations

from typing import Any
import httpx


class EzerApiError(RuntimeError):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(f"Ezer API error ({status_code}): {detail}")
        self.status_code = status_code
        self.detail = detail


class EzerApiClient:
    """Thin client that preserves Ezer's multi-tenant isolation by forwarding the user's JWT."""

    def __init__(self, base_url: str, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def request(
        self,
        method: str,
        path: str,
        *,
        jwt_token: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        if not jwt_token or not jwt_token.strip():
            raise PermissionError(
                "Missing caller Supabase JWT. Pass Authorization: Bearer <token>."
            )

        clean_params = (
            {k: v for k, v in params.items() if v is not None} if params else None
        )
        headers = {
            "Authorization": f"Bearer {jwt_token.strip()}",
            "Accept": "application/json",
        }
        url = f"{self.base_url}{path}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.request(
                method.upper(),
                url,
                headers=headers,
                params=clean_params,
                json=json_body,
            )

        if resp.status_code >= 400:
            try:
                detail = resp.json()
            except Exception:
                detail = resp.text[:500]
            raise EzerApiError(resp.status_code, str(detail))

        if not resp.content:
            return {"ok": True}
        return resp.json()
