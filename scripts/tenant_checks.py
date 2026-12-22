"""The real-tenant checks in 04 §11, run with the signed-in pilot account: `python scripts/tenant_checks.py`.

It uses the app's own Graph client, so it can call only the endpoints documented in 04 §6, with the user's own
delegated token. It reads, and prints only each check's result, HTTP status codes, counts and link hosts: never a
subject, a name, a file or a token. Nothing is stored.

The one write, G25, creates a meeting with a Teams link and no attendees, tomorrow at 06:00 UTC. It runs only with
`--create-test-meeting`, after the user has agreed. Deleting isn't in the pilot, so the user deletes that meeting
in Outlook afterwards.

`--only CHECK` runs one read check and nothing else, so a new check can run without repeating the others: for
example `--only batch`, G51 and the briefing's Reply-To read, which makes three Graph requests, or `--only folders`,
the briefing's unread mail across folders (G8, G52 through G51), which makes four.

Needs DATA_MODE=real in `.env`, the database (`docker compose up -d db`), and a sign-in on this PC.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from m365_assistant.graph import GraphError, UserContext
from m365_assistant.graph import mail as graph_mail
from m365_assistant.graph.paging import batch_get, segment, utc_param
from m365_assistant.graph.types import GraphApi
from m365_assistant.security.links import is_allowed_link

PDF_LIMIT = 2 * 1024 * 1024  # G34 converts files up to 2 MB
CONVERTIBLE = (".docx", ".doc", ".pptx", ".xlsx", ".rtf")
READS = (
    "thread",
    "attachments",
    "instances",
    "files",
    "chat_search",
    "planner",
    "people",
    "batch",
    "folders",
    "inbox_delta",
    "calendar_delta",
    "links",
)  # the read checks, in the order they run


@dataclass(frozen=True)
class Check:
    row: str
    name: str
    outcome: str  # pass, fail, skip or info
    detail: str


def status(error: GraphError) -> str:
    return f"{error.status} {error.code}"


def explained(error: GraphError) -> str:
    """The status and Graph's own reason, for a refusal: permission and redirect errors name no content."""
    reason = re.sub(r"\s+", " ", error.message)[:200]
    return f"{status(error)}: {reason}" if error.status in {401, 403, 502} else status(error)


def host(url: str) -> str:
    try:
        return urlsplit(url).hostname or "?"
    except ValueError:
        return "?"


def path_shape(link: str) -> str:
    """A delta link's path with any ID left out: enough to see which form Graph uses."""
    path = urlsplit(link).path
    return re.sub(r"\('[^']*'\)", "('…')", re.sub(r"/[A-Za-z0-9_=-]{40,}", "/…", path))


def tampered(link: str) -> str:
    """The same delta link with a token Graph never issued."""
    parts = urlsplit(link)
    query = [(k, "AAAAnotarealtoken" if "token" in k.lower() else v) for k, v in parse_qsl(parts.query)]
    return urlunsplit(parts._replace(query=urlencode(query)))


class Checks:
    def __init__(self, graph: GraphApi, user: UserContext, now: datetime | None = None) -> None:
        self.graph, self.user = graph, user
        self.now = now or datetime.now(UTC)
        self.results: list[Check] = []

    def add(self, row: str, name: str, outcome: str, detail: str) -> None:
        self.results.append(Check(row, name, outcome, detail))

    async def get(self, path: str, **params: str) -> dict[str, Any]:
        return await self.graph.get(self.user, path, params=params or None)

    async def run(self, *, create_meeting: bool = False, only: str | None = None) -> list[Check]:
        if only is not None and only not in READS:
            raise ValueError(f"No read check called {only!r}.")
        for name in (only,) if only else READS:
            try:
                await getattr(self, name)()
            except GraphError as error:
                self.add("-", name, "fail", status(error))
        if only:
            return self.results  # one check and nothing else, so its requests are known before it runs
        self.add("G46, G47", "joined teams and channels", "skip", "Phase 4: needs Part B permissions, not granted yet")
        if create_meeting:
            try:
                await self.online_meeting()
            except GraphError as error:
                self.add("G25", "online meeting", "fail", status(error))
        else:
            self.add("G25", "online meeting", "skip", "a write: run with --create-test-meeting once agreed")
        return self.results

    # -- the checks -----------------------------------------------------------------------------------------------

    async def thread(self) -> None:
        found = (await self.get("/me/messages", **{"$top": "1", "$select": "id,conversationId"})).get("value", [])
        if not found:
            self.add("G8", "conversationId filter", "skip", "no messages")
            return
        query = {"$filter": f"conversationId eq '{found[0]['conversationId']}'", "$select": "id,receivedDateTime"}
        try:
            sorted_reply = await self.get("/me/messages", **query, **{"$orderby": "receivedDateTime desc"})
            times = [m.get("receivedDateTime", "") for m in sorted_reply.get("value", [])]
            self.add("G8", "conversationId filter with $orderby", "pass",
                     f"200, {len(times)} messages, newest first: {times == sorted(times, reverse=True)}")  # fmt: skip
        except GraphError as error:
            plain = await self.get("/me/messages", **query)
            times = [m.get("receivedDateTime", "") for m in plain.get("value", [])]
            order = "newest first" if times == sorted(times, reverse=True) else "oldest first" if times == sorted(
                times) else "unsorted"  # fmt: skip
            self.add("G8", "conversationId filter", "pass",
                     f"$orderby refused ({status(error)}); without it 200, {len(times)} messages, {order}")  # fmt: skip

    async def attachments(self) -> None:
        recent = (await self.get("/me/messages", **{"$top": "50", "$select": "id,hasAttachments"})).get("value", [])
        found = [m for m in recent if m.get("hasAttachments")]
        if not found:
            self.add("G9", "attachment names", "skip", "no recent message with attachments")
            return
        listed = await self.get(f"/me/messages/{segment(found[0]['id'])}/attachments",
                                **{"$select": "name,contentType,size"})  # fmt: skip
        self.add("G9", "attachment names", "pass", f"200, {len(listed.get('value', []))} attachments")

    async def instances(self) -> None:
        window = {"startDateTime": utc_param(self.now - timedelta(days=30)),
                  "endDateTime": utc_param(self.now + timedelta(days=30))}  # fmt: skip
        events = await self.get("/me/calendarView", **window, **{"$select": "seriesMasterId", "$top": "100"})
        masters = [e["seriesMasterId"] for e in events.get("value", []) if e.get("seriesMasterId")]
        if not masters:
            self.add("G22", "event instances", "skip", "no recurring meeting within 30 days")
            return
        found = await self.get(f"/me/events/{segment(masters[0])}/instances", **window, **{"$select": "id"})
        self.add("G22", "event instances", "pass", f"200, {len(found.get('value', []))} occurrences")

    async def files(self) -> None:
        request = {"requests": [{"entityTypes": ["driveItem"], "query": {"queryString": "filetype:docx OR "
                   "filetype:xlsx OR filetype:pptx OR filetype:pdf"}, "from": 0, "size": 25}]}  # fmt: skip
        reply = await self.graph.read_post(self.user, "/search/query", request)
        hits = [h.get("resource", {}) for c in reply.get("value", []) for h in _hits(c)]
        items = [r for r in hits if r.get("id") and (r.get("parentReference") or {}).get("driveId")]
        self.add("G31", "file search", "info", f"200, {len(items)} files")
        if not items:
            for row in ("G32", "G33", "G34"):
                self.add(row, "files", "skip", "no file found")
            return

        def path(item: dict[str, Any], tail: str = "") -> str:
            return f"/drives/{segment(item['parentReference']['driveId'])}/items/{segment(item['id'])}{tail}"

        meta = await self.get(path(items[0]), **{"$select": "id,size,webUrl,eTag,lastModifiedDateTime"})
        self.add("G32", "file metadata", "pass", f"200, webUrl host {host(meta.get('webUrl', ''))}")
        small = sorted((i for i in items if 0 < int(i.get("size") or 0) <= PDF_LIMIT), key=lambda i: i["size"])
        if not small:
            self.add("G33", "file content", "skip", "no file of 2 MB or less")
        else:
            try:
                data = await self.graph.download(self.user, path(small[0], "/content"))
                self.add("G33", "file content", "pass", f"redirect to *.sharepoint.com, {len(data)} bytes read")
            except GraphError as error:
                self.add("G33", "file content", "fail", status(error))
        office = [i for i in small if str(i.get("name", "")).lower().endswith(CONVERTIBLE)]
        if not office:
            self.add("G34", "convert to PDF", "skip", "no Office file of 2 MB or less")
            return
        try:
            pdf = await self.graph.download(self.user, path(office[0], "/content"), params={"format": "pdf"})
            self.add("G34", "convert to PDF", "pass" if pdf.startswith(b"%PDF") else "fail", f"{len(pdf)} bytes")
        except GraphError as error:
            self.add("G34", "convert to PDF", "fail", explained(error))

    async def chat_search(self) -> None:
        request = {"requests": [{"entityTypes": ["chatMessage"], "query": {"queryString": "meeting"}, "from": 0,
                                 "size": 5}]}  # fmt: skip
        try:
            reply = await self.graph.read_post(self.user, "/search/query", request)
        except GraphError as error:
            self.add("G37", "chat search with Chat.Read", "fail", explained(error))
            return
        hits = sum(len(_hits(c)) for c in reply.get("value", []))
        self.add("G37", "chat search with Chat.Read", "pass", f"200, {hits} hits")

    async def planner(self) -> None:
        plans = await self.get("/me/planner/plans", **{"$select": "id"})
        self.add("G41", "Planner plans with Tasks.ReadWrite", "pass", f"200, {len(plans.get('value', []))} plans")

    async def people(self) -> None:
        top = (await self.get("/me/people", **{"$top": "5", "$select": "givenName"})).get("value", [])
        names = [p["givenName"] for p in top if p.get("givenName")]
        if not names:
            self.add("G3", "quoted people search", "skip", "no people")
            return
        quoted = await self.get("/me/people", **{"$search": f'"{names[0]}"', "$top": "10", "$select": "id"})
        bare = await self.get("/me/people", **{"$search": names[0], "$top": "10", "$select": "id"})
        count, plain = len(quoted.get("value", [])), len(bare.get("value", []))
        self.add("G3", "quoted people search", "pass" if count else "fail",
                 f"200, {count} matches quoted, {plain} without quotes")  # fmt: skip

    async def batch(self) -> None:
        found = (await self.get("/me/messages", **{"$top": "20", "$select": "id"})).get("value", [])
        if not found:
            self.add("G51", "batch of 20 reads", "skip", "no messages")
            return
        paths = [f"/me/messages/{segment(m['id'])}?$select=id" for m in found]
        results = await batch_get(self.graph, self.user, paths)
        tally = Counter("200" if not isinstance(r, GraphError) else str(r.status) for r in results)
        ok = tally.get("200", 0) == len(paths)
        self.add("G51", f"batch of {len(paths)} reads", "pass" if ok else "fail",
                 ", ".join(f"{code}: {n}" for code, n in sorted(tally.items())))  # fmt: skip
        asked = [m["id"] for m in found[:5]]  # the briefing's Reply-To check: one batch for its five emails
        replies = await graph_mail.reply_addresses(self.graph, self.user, asked)
        others = sum(1 for addresses in replies.values() if addresses)
        self.add("G7, G51", "Reply-To of 5 messages", "pass" if len(replies) == len(asked) else "fail",
                 f"{len(replies)} of {len(asked)} returned, {others} with a Reply-To")  # fmt: skip

    async def folders(self) -> None:
        """The briefing's mail read: unread mail since a day ago across folders and the folders holding unread mail
        (G8), then folders by well-known name and ID in one batch (G52 through G51). Then the well-known names alone,
        to see which the mailbox has. Counts and status codes only: no folder names."""
        unread = await graph_mail.unread_mail(self.graph, self.user, received_since=self.now - timedelta(days=1))
        inbox = next((folder for folder in unread.folders.values() if folder.inbox), None)
        own = sorted((folder.unread for folder in unread.folders.values() if not folder.inbox), reverse=True)
        in_inbox = sum(1 for m in unread.messages if inbox is not None and m.folder_id == inbox.id)
        found = f"200, {len(unread.messages)} in the inbox and own folders, {in_inbox} of them in the inbox"
        self.add("G8", "unread mail since a day ago", "pass", found)
        counts = f"inbox {inbox.unread if inbox else '?'}; own folders: {', '.join(map(str, own)) or 'none'}"
        self.add("G8, G52, G51", "unread mail by folder", "pass" if inbox is not None else "fail", counts)
        names = ("inbox", *graph_mail.SKIPPED_FOLDERS)
        results = await batch_get(self.graph, self.user, [f"/me/mailFolders/{name}?$select=id" for name in names])
        tally = Counter("200" if not isinstance(r, GraphError) else str(r.status) for r in results)
        self.add("G52, G51", f"{len(names)} well-known folders", "pass" if tally.get("200") else "fail",
                 ", ".join(f"{code}: {n}" for code, n in sorted(tally.items())))  # fmt: skip

    async def inbox_delta(self) -> None:
        """The triage job's own path: a first sync, its delta link followed, then a delta link Graph never issued."""
        first = await graph_mail.inbox_changes(self.graph, self.user, received_since=self.now - timedelta(days=1))
        if not first.delta_link:
            self.add("G10", "inbox delta", "fail", "no delta link after the first sync")
            return
        self.add("G10", "inbox delta link", "info", f"path {path_shape(first.delta_link)}")
        try:
            again = await graph_mail.inbox_changes(self.graph, self.user, delta_link=first.delta_link)
            self.add("G10", "inbox delta followed", "pass", f"200, {len(again.messages)} changes")
        except GraphError as error:
            self.add("G10", "inbox delta followed", "fail", status(error))
        try:
            await graph_mail.inbox_changes(self.graph, self.user, delta_link=tampered(first.delta_link))
            self.add("§9", "inbox delta link rejected", "fail", "a made-up token was accepted")
        except GraphError as error:
            self.add("§9", "inbox delta link rejected", "info", status(error))

    async def calendar_delta(self) -> None:
        params = {"startDateTime": utc_param(self.now), "endDateTime": utc_param(self.now + timedelta(days=14))}
        reply = await self.get("/me/calendarView/delta", **params)
        pages = 1
        while reply.get("@odata.nextLink") and pages < 20:
            reply = await self.get(reply["@odata.nextLink"])
            pages += 1
        link = reply.get("@odata.deltaLink")
        if not link:
            self.add("G19", "calendar delta", "fail", "no delta link")
            return
        self.add("G19", "calendar delta link", "info", f"path {path_shape(link)}, {pages} pages")
        try:
            await self.get(tampered(link))
            self.add("§9", "calendar delta link rejected", "fail", "a made-up token was accepted")
        except GraphError as error:
            self.add("§9", "calendar delta link rejected", "info", status(error))

    async def links(self) -> None:
        """The hosts of the links cards open: they must all be on the allow-list (security/links.py)."""
        mails = await self.get("/me/messages", **{"$top": "10", "$select": "webLink"})
        window = {"startDateTime": utc_param(self.now - timedelta(days=7)),
                  "endDateTime": utc_param(self.now + timedelta(days=7))}  # fmt: skip
        events = await self.get("/me/calendarView", **window, **{"$top": "20", "$select": "webLink,onlineMeeting"})
        links = [m.get("webLink", "") for m in mails.get("value", [])]
        links += [e.get("webLink", "") for e in events.get("value", [])]
        links += [(e.get("onlineMeeting") or {}).get("joinUrl", "") for e in events.get("value", [])]
        links = [link for link in links if link]
        hosts = sorted({host(link) for link in links})
        refused = sorted({host(link) for link in links if not is_allowed_link(link)})
        detail = f"hosts {', '.join(hosts) or 'none'}"
        if refused:
            detail += f"; not allowed: {', '.join(refused)}"
        self.add("I5", "link hosts on the allow-list", "fail" if refused else "pass", detail)

    async def online_meeting(self) -> None:
        start = (self.now + timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0)
        body = {
            "subject": "Assistant test meeting (safe to delete)",
            "start": {"dateTime": start.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"},
            "end": {"dateTime": (start + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"},
            "isOnlineMeeting": True,
            "onlineMeetingProvider": "teamsForBusiness",
            "transactionId": str(uuid4()),
        }
        made = await self.graph.write(self.user, "POST", "/me/events", body, action_id=uuid4())
        join = (made.get("onlineMeeting") or {}).get("joinUrl", "")
        self.add("G25", "online meeting", "pass" if join else "fail",
                 f"201, join link host {host(join) if join else 'none'}, on the allow-list: {is_allowed_link(join)}. "
                 "Delete the test meeting in Outlook")  # fmt: skip


def _hits(container: dict[str, Any]) -> list[dict[str, Any]]:
    return [h for c in container.get("hitsContainers", []) for h in (c.get("hits") or [])]


def table(results: list[Check]) -> str:
    lines = ["| Row | Check | Result | Detail |", "|---|---|---|---|"]
    lines += [f"| {c.row} | {c.name} | {c.outcome} | {c.detail} |" for c in results]
    return "\n".join(lines)


async def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--create-test-meeting", action="store_true", help="run G25: creates one meeting (a write)")
    parser.add_argument("--only", choices=READS, help="run one read check and nothing else")
    args = parser.parse_args(argv)
    if args.only and args.create_test_meeting:
        parser.error("--only runs one read check: leave out --create-test-meeting")

    from m365_assistant.agent.assistant import postgres_pool
    from m365_assistant.config import DataClass, load_settings
    from m365_assistant.db.store import PostgresStore
    from m365_assistant.graph.client import GraphClient
    from m365_assistant.identity import MsalAuth, TokenStore

    settings = load_settings()
    if settings.data_mode is not DataClass.REAL:
        print("Set DATA_MODE=real: these checks are for the real tenant.", file=sys.stderr)
        return 2
    tokens = TokenStore()
    auth = MsalAuth(settings, tokens)

    async def token(user_id: Any) -> str | None:
        return await asyncio.to_thread(auth.access_token, user_id)

    async with postgres_pool(settings.database_url.get_secret_value()) as pool:
        users = [u for u in await PostgresStore(pool).users() if tokens.has_tokens(u.user_id)]
        if len(users) != 1:
            print(f"Expected one signed-in user on this PC, found {len(users)}. Sign in first.", file=sys.stderr)
            return 2
        graph = GraphClient(token)
        try:
            results = await Checks(graph, users[0]).run(create_meeting=args.create_test_meeting, only=args.only)
        finally:
            await graph.aclose()
    print(table(results))
    return 1 if any(c.outcome == "fail" for c in results) else 0


if __name__ == "__main__":
    loop: dict[str, Any] = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    raise SystemExit(asyncio.run(main(sys.argv[1:]), **loop))
