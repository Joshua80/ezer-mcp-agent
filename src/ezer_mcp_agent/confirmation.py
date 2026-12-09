"""Two-phase confirmation store for write/mutation MCP tools."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class PendingAction:
    confirmation_id: str
    actor_sub: str
    tool_name: str
    method: str
    path: str
    payload: dict[str, Any]
    preview: str
    expires_at: float
    created_at: float = field(default_factory=time.time)


class PendingActionStore:
    """In-memory TTL store binding proposed writes to the proposing actor."""

    def __init__(self, ttl_seconds: int = 300) -> None:
        self.ttl_seconds = ttl_seconds
        self._items: dict[str, PendingAction] = {}

    def _prune(self) -> None:
        now = time.time()
        expired = [k for k, v in self._items.items() if v.expires_at <= now]
        for k in expired:
            self._items.pop(k, None)

    def create(
        self,
        *,
        actor_sub: str,
        tool_name: str,
        method: str,
        path: str,
        payload: dict[str, Any],
        preview: str,
    ) -> PendingAction:
        self._prune()
        cid = f"cfm_{secrets.token_urlsafe(12)}"
        action = PendingAction(
            confirmation_id=cid,
            actor_sub=actor_sub,
            tool_name=tool_name,
            method=method.upper(),
            path=path,
            payload=payload,
            preview=preview,
            expires_at=time.time() + self.ttl_seconds,
        )
        self._items[cid] = action
        return action

    def consume(self, confirmation_id: str, actor_sub: str) -> PendingAction:
        self._prune()
        action = self._items.get(confirmation_id)
        if action is None:
            raise KeyError("Confirmation ID not found or expired.")
        if action.actor_sub != actor_sub:
            raise PermissionError(
                "Confirmation ID belongs to a different authenticated user."
            )
        del self._items[confirmation_id]
        return action
