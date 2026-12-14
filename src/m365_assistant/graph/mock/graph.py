"""MockGraph: DemoCo behind the GraphApi seam, for synthetic mode, tests and evals.

Each route serves rows of 04 §6 (Phases 1–3). An endpoint without a row isn't served, and
tests/unit/test_mock_graph_coverage.py checks both directions against the doc. Writes need the approved action's
UUID, run once, and are recorded in `writes`. Mail, invitations and chat messages that leave the user are
recorded in `outbox`.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from ..routes import Route, match_route
from ..types import GraphError, Json, UserContext
from .base import Call, only_fields
from .data import DEFAULT_PATH, Person, load_democo, stable_uuid
from .people import PeopleMixin
from .search import SearchMixin
from .state import WriteRecord
from .tasks import TasksMixin

UNSERVED = "Mock Graph doesn't serve this endpoint. Add a row to 04 first."
_USE = {
    "read": "Mock: this endpoint only reads. Use get().",
    "read_post": "Mock: this POST only reads. Use read_post().",
    "write": "Mock: this call changes data. Use write() with the approved action's ID.",
    "download": "Mock: this returns file content. Use download().",
}


class MockGraph(SearchMixin, PeopleMixin, TasksMixin):
    """DemoCo as Microsoft Graph. Not thread-safe: one instance per test, eval run or local session."""

    @classmethod
    def load(cls, path: Path = DEFAULT_PATH, *, shift: timedelta = timedelta(0)) -> MockGraph:
        return cls(load_democo(path, shift=shift))

    def user_context(self, key: str) -> UserContext:
        """The context a signed-in DemoCo employee's calls carry (tests and synthetic mode)."""
        person = self.person(key)
        if not person.internal:
            raise ValueError(f"{key} isn't DemoCo staff, so they can't sign in")
        return UserContext(UUID(stable_uuid("app-user", key)), person.id, self.democo.tenant_id, person.email)

    # -- the GraphApi seam ----------------------------------------------------------------------------------------

    async def get(
        self,
        user: UserContext,
        path: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Json:
        return self._run(self._caller(user), "GET", path, params, headers, None, "read")

    async def read_post(self, user: UserContext, path: str, body: Json) -> Json:
        return self._run(self._caller(user), "POST", path, None, None, body, "read_post")

    async def download(self, user: UserContext, path: str, *, params: dict[str, str] | None = None) -> bytes:
        return self._run(self._caller(user), "GET", path, params, None, None, "download")

    async def write(self, user: UserContext, method: str, path: str, body: Json | None, *, action_id: UUID) -> Json:
        if not isinstance(action_id, UUID):
            raise GraphError(400, "Mock_ActionIdRequired", "Mock: every write needs the approved action's UUID.")
        verb = method.upper()
        if verb not in {"POST", "PATCH"}:
            raise GraphError(
                405, "Mock_MethodNotAllowed", "Mock: writes are POST or PATCH. Deleting isn't in the pilot."
            )
        me = self._caller(user)
        if str(action_id) in self._action_ids:
            raise GraphError(409, "Mock_ActionReused", "Mock: this action already ran. Each approved action runs once.")
        self._action_ids.add(str(action_id))  # spent even if the write fails: writes are never retried
        result = self._run(me, verb, path, None, None, body, "write")
        self.writes.append(WriteRecord(str(action_id), me.key, verb, self.split_path(path)[0], body))
        return result

    # -- dispatch -------------------------------------------------------------------------------------------------

    def _caller(self, user: UserContext) -> Person:
        if not isinstance(user, UserContext):
            raise TypeError("Mock Graph calls need the signed-in user's UserContext")
        if user.tenant_id != self.democo.tenant_id:
            raise GraphError(401, "InvalidAuthenticationToken", "Mock: the token is for another tenant.")
        person = self._by_oid.get(user.oid)
        if person is None or not person.internal:
            raise GraphError(401, "InvalidAuthenticationToken", "Mock: no DemoCo user has this object ID.")
        return person

    @staticmethod
    def route(method: str, path: str) -> tuple[Route, dict[str, str]]:
        found = match_route(method, path)
        if found is None:
            raise GraphError(400, "BadRequest", UNSERVED)
        return found

    def _run(
        self,
        me: Person,
        method: str,
        path: str,
        params: dict[str, str] | None,
        headers: dict[str, str] | None,
        body: Json | None,
        kind: str,
    ) -> Any:
        normalized, query = self.split_path(path)
        self._maybe_fail(normalized)
        route, ids = self.route(method, normalized)
        if route.kind != kind:
            raise GraphError(400, "BadRequest", _USE[route.kind])
        lowered = {k.lower(): v for k, v in (headers or {}).items()}
        call = Call(me, normalized, {**query, **(params or {})}, lowered, body, ids)
        return getattr(self, route.handler)(call, **route.extra)

    # G51
    def batch(self, call: Call) -> Json:
        body = only_fields(call.body, {"requests"}, "$batch")
        requests = body.get("requests")
        if not isinstance(requests, list) or not 1 <= len(requests) <= 20:
            raise GraphError(400, "BadRequest", "A batch holds 1 to 20 requests.")
        ids = [r.get("id") if isinstance(r, dict) else None for r in requests]
        if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
            raise GraphError(400, "BadRequest", "Each batch request needs a unique id.")
        for request in requests:
            only_fields(request, {"id", "method", "url", "headers"}, "a batch request")
            if str(request.get("method", "")).upper() != "GET":
                raise GraphError(
                    400, "BadRequest", "Mock: $batch carries GET requests only (04 G51). Writes go through write()."
                )  # fmt: skip
            url = request.get("url")
            if not isinstance(url, str) or not url.startswith("/") or url.lower().startswith("/$batch"):
                raise GraphError(400, "BadRequest", "Mock: batch URLs are relative, such as /me/messages/{id}.")
        responses = []
        for request in requests:
            headers = {"Content-Type": "application/json"}
            try:
                result = self._run(call.me, "GET", request["url"], None, request.get("headers") or {}, None, "read")
                responses.append({"id": request["id"], "status": 200, "headers": headers, "body": result})
            except GraphError as error:
                if error.retry_after is not None:
                    headers["Retry-After"] = str(int(error.retry_after))
                responses.append(
                    {"id": request["id"], "status": error.status, "headers": headers, "body": error.to_json()}
                )
        responses.reverse()  # Graph doesn't promise an order; reversing catches callers that assume one
        return {"responses": responses}
