"""Shared Graph types: who a call is for, the GraphApi seam (02 §8.2) and Graph's error shape."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

Json = dict[str, Any]


@dataclass(frozen=True, slots=True)
class UserContext:
    """The signed-in user a Graph call is made for. Tools take it from the session, never from the model."""

    user_id: UUID  # our database ID (users.id)
    oid: str  # Entra object ID
    tenant_id: str
    upn: str = ""


class GraphError(Exception):
    """A Graph error response: the HTTP status plus Graph's error code and message."""

    def __init__(self, status: int, code: str, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after

    def to_json(self) -> Json:
        return {"error": {"code": self.code, "message": self.message}}


class GraphApi(Protocol):
    """Real Graph or the mock, chosen by DATA_MODE. Every endpoint used must have a row in 04 §6."""

    async def get(
        self,
        user: UserContext,
        path: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Json: ...

    async def read_post(self, user: UserContext, path: str, body: Json) -> Json:
        """POSTs that only read: search, getSchedule, findMeetingTimes and $batch of GETs."""
        ...

    async def download(self, user: UserContext, path: str, *, params: dict[str, str] | None = None) -> bytes:
        """File content (G33, G34). The real client follows the 302 without the Authorization header."""
        ...

    async def write(self, user: UserContext, method: str, path: str, body: Json | None, *, action_id: UUID) -> Json:
        """Creates, sends, updates, cancels or responds. Only the executor and the draft tools may call this."""
        ...
