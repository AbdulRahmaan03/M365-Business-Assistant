"""G6, G7, G8, G10, G51 and G52: search mail, read messages as plain text (or just where replies go), new inbox
mail since last time, and unread mail in the inbox and the user's own folders.

Subjects, previews and bodies are untrusted content: the tools spotlight them before a model sees them (03 §5),
and nothing here logs them.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime

from .paging import batch_get, get_all, graph_datetime, segment, utc_param
from .records import Address, address, addresses, removed, text
from .types import GraphApi, GraphError, Json, UserContext

SUMMARY_FIELDS = (
    "id,subject,from,toRecipients,ccRecipients,receivedDateTime,hasAttachments,importance,isRead,"
    "conversationId,webLink,bodyPreview"
)
MESSAGE_FIELDS = f"{SUMMARY_FIELDS},body"
TEXT_BODY = {"Prefer": 'outlook.body-content-type="text"'}
INBOX_DELTA = "/me/mailFolders/inbox/messages/delta"
MAX_SEARCH = 25  # Graph's limit for message search (04 G6)
MAX_QUERY = 500
_HIGHLIGHT = re.compile(r"</?c0>|<ddd/>")
_QUOTES = re.compile(r'["\\]')


@dataclass(frozen=True, slots=True)
class MailSummary:
    id: str
    subject: str
    sender: Address | None
    to: tuple[Address, ...]
    cc: tuple[Address, ...]
    received: datetime | None
    has_attachments: bool
    importance: str
    is_read: bool
    conversation_id: str
    web_link: str
    preview: str
    folder_id: str = ""  # parentFolderId: only unread_mail asks for it


@dataclass(frozen=True, slots=True)
class MailMessage:
    summary: MailSummary
    body: str  # plain text, as Outlook converts it


@dataclass(frozen=True, slots=True)
class MailHit:
    summary: MailSummary
    snippet: str  # Microsoft Search's summary around the matched words, without its highlight tags


@dataclass(frozen=True, slots=True)
class InboxChanges:
    messages: list[MailSummary]  # new or changed, oldest first
    removed_ids: list[str]  # deleted or moved out of the inbox
    delta_link: str | None  # keep it for next time; None means start again next time


# Folders whose mail isn't the user's to deal with, by their well-known names (04 G52): sent, unsent, deleted,
# junk, archived, snoozed (scheduled), Skype history, the retired Clutter, and Outlook's sync logs.
SKIPPED_FOLDERS = (
    "sentitems", "drafts", "deleteditems", "junkemail", "outbox", "archive", "scheduled", "conversationhistory",
    "clutter", "syncissues", "conflicts", "localfailures", "serverfailures",
)  # fmt: skip
FOLDER_FIELDS = "id,displayName,unreadItemCount"
UNREAD_PAGE = 500  # folder IDs only, so a large page is cheap (Graph allows 1 to 1000 messages a page: 04 G8)
UNREAD_PAGES = 2  # the newest 1000 unread messages show which folders hold unread mail


@dataclass(frozen=True, slots=True)
class Folder:
    id: str
    name: str
    unread: int  # all its unread mail, however old: the number Outlook shows
    inbox: bool = False


@dataclass(frozen=True, slots=True)
class UnreadMail:
    messages: list[MailSummary]  # unread since the time asked, in the inbox and the user's own folders, oldest first
    folders: dict[str, Folder]  # by ID: the inbox, and each of the user's folders that holds unread mail


def summary(item: Json) -> MailSummary:
    return MailSummary(
        id=text(item, "id"),
        subject=text(item, "subject"),
        sender=address(item.get("from") or item.get("sender")),
        to=addresses(item.get("toRecipients")),
        cc=addresses(item.get("ccRecipients")),
        received=graph_datetime(item.get("receivedDateTime")),
        has_attachments=item.get("hasAttachments") is True,
        importance=text(item, "importance") or "normal",
        is_read=item.get("isRead") is True,
        conversation_id=text(item, "conversationId"),
        web_link=text(item, "webLink"),
        preview=text(item, "bodyPreview"),
    )


def message(item: Json) -> MailMessage:
    body = item.get("body") or {}
    if isinstance(body, dict) and str(body.get("contentType", "text")).lower() != "text":
        raise GraphError(502, "UnexpectedBody", "Graph returned an HTML body although plain text was asked for.")
    return MailMessage(summary(item), text(body, "content") if isinstance(body, dict) else "")


# G6
def mail_query(
    words: str | Sequence[str],
    *,
    sender: str | None = None,
    since: date | None = None,
    until: date | None = None,
) -> str:
    """The KQL for a mail search. The user's words pass through as KQL; the sender is quoted; dates are whole
    days (until is inclusive). Several groups of words are alternatives, such as the same request in Arabic and in
    English: any group may match, each with the same sender and dates."""
    groups = [words] if isinstance(words, str) else list(words)
    groups = [" ".join(group.split())[:MAX_QUERY] for group in groups if group.strip()]
    filters = []
    if sender and (who := " ".join(_QUOTES.sub(" ", sender).split())[:200]):
        filters.append(f'from:"{who}"')
    if since:
        filters.append(f"received>={since.isoformat()}")
    if until:
        filters.append(f"received<={until.isoformat()}")
    if not groups and not filters:
        raise GraphError(400, "BadRequest", "A mail search needs words, a sender or dates.")
    if len(groups) <= 1:
        return " ".join([*groups, *filters])
    return " OR ".join(f"({' '.join([group, *filters])})" for group in groups)


async def search_mail(
    graph: GraphApi,
    user: UserContext,
    words: str | Sequence[str],
    *,
    sender: str | None = None,
    since: date | None = None,
    until: date | None = None,
    size: int = 10,
) -> list[MailHit]:
    """Messages the user can open, newest first, with the three most relevant moved to the top."""
    request = {
        "entityTypes": ["message"],
        "query": {"queryString": mail_query(words, sender=sender, since=since, until=until)},
        "from": 0,
        "size": max(1, min(size, MAX_SEARCH)),
        "enableTopResults": True,
    }
    reply = await graph.read_post(user, "/search/query", {"requests": [request]})
    hits: list[MailHit] = []
    for result in reply.get("value", []):
        for container in result.get("hitsContainers", []):
            for hit in container.get("hits", []):
                resource = hit.get("resource") or {}
                if isinstance(resource, dict) and text(resource, "id"):
                    hits.append(MailHit(summary(resource), _HIGHLIGHT.sub("", text(hit, "summary"))))
    return hits


# G7
async def read_message(graph: GraphApi, user: UserContext, message_id: str) -> MailMessage:
    item = await graph.get(
        user, f"/me/messages/{segment(message_id)}", params={"$select": MESSAGE_FIELDS}, headers=TEXT_BODY
    )
    return message(item)


# G7 through G51
async def read_messages(graph: GraphApi, user: UserContext, message_ids: list[str]) -> list[MailMessage | GraphError]:
    """Several messages in as few calls as possible ($batch, 20 a call), in the order asked."""
    paths = [f"/me/messages/{segment(i)}?$select={MESSAGE_FIELDS}" for i in message_ids]
    results = await batch_get(graph, user, paths, headers=TEXT_BODY)
    return [r if isinstance(r, GraphError) else message(r) for r in results]


# G7 through G51
async def reply_addresses(graph: GraphApi, user: UserContext, message_ids: list[str]) -> dict[str, tuple[str, ...]]:
    """Where replies to each message would go, if not to its sender (its Reply-To addresses), in one $batch call
    for up to 20 messages. Kept out of SUMMARY_FIELDS so the inbox delta query (G10) stays as tested. A message
    Graph didn't return is left out."""
    paths = [f"/me/messages/{segment(i)}?$select=id,replyTo" for i in message_ids]
    results = await batch_get(graph, user, paths)
    return {
        message_id: tuple(a.email for a in addresses(result.get("replyTo")) if a.email)
        for message_id, result in zip(message_ids, results, strict=True)
        if not isinstance(result, GraphError)
    }


# G8, then G52 through G51
async def unread_mail(graph: GraphApi, user: UserContext, *, received_since: datetime) -> UnreadMail:
    """Unread mail received since a time, in the inbox and the folders the user made: every folder but those in
    SKIPPED_FOLDERS. (22 December 2026: the pilot user's rules file mail into folders of their own, which the inbox
    alone missed.) Also the name and unread count of the inbox and of each of the user's folders with unread mail of
    any age, as Outlook shows them.

    Two lists across folders (G8): unread mail since the time, and the folder IDs of the newest 1000 unread
    messages. Then one $batch (G51) of folder reads (G52): the inbox and the skipped folders by their well-known
    names, and each folder holding unread mail by its ID. A well-known folder the mailbox doesn't have (no archive,
    say) is simply not skipped."""
    params = {
        "$filter": f"isRead eq false and receivedDateTime ge {utc_param(received_since)}",
        "$select": f"{SUMMARY_FIELDS},parentFolderId",
        "$top": "50",
    }
    items, _ = await get_all(graph, user, "/me/messages", params=params)
    found = [replace(summary(item), folder_id=text(item, "parentFolderId")) for item in items if not removed(item)]
    anywhere = {"$filter": "isRead eq false", "$select": "parentFolderId", "$top": str(UNREAD_PAGE)}
    unread, _ = await get_all(graph, user, "/me/messages", params=anywhere, max_pages=UNREAD_PAGES)
    names = ("inbox", *SKIPPED_FOLDERS)
    holding = sorted({mail.folder_id for mail in found if mail.folder_id} | {text(i, "parentFolderId") for i in unread})
    holding = [key for key in holding if key]
    paths = [f"/me/mailFolders/{segment(key)}?$select={FOLDER_FIELDS}" for key in (*names, *holding)]
    results = await batch_get(graph, user, paths)
    well_known = dict(zip(names, results[: len(names)], strict=True))
    skipped = {text(r, "id") for name, r in well_known.items() if name != "inbox" and not isinstance(r, GraphError)}
    skipped.discard("")  # a folder read without an ID mustn't drop mail whose folder isn't known
    inbox = well_known["inbox"]
    inbox_id = "" if isinstance(inbox, GraphError) else text(inbox, "id")
    folders = {inbox_id: _folder(inbox, inbox=True)} if inbox_id and not isinstance(inbox, GraphError) else {}
    for key, result in zip(holding, results[len(names) :], strict=True):
        if key not in skipped and key not in folders and not isinstance(result, GraphError):
            folders[key] = _folder(result, inbox=False)
    kept = [mail for mail in found if mail.folder_id not in skipped]
    kept.sort(key=lambda m: (m.received is None, m.received or datetime.min))
    return UnreadMail(kept, folders)


def _folder(item: Json, *, inbox: bool) -> Folder:
    count = item.get("unreadItemCount")
    return Folder(text(item, "id"), text(item, "displayName"), count if isinstance(count, int) else 0, inbox)


# G10
async def inbox_changes(
    graph: GraphApi, user: UserContext, *, delta_link: str | None = None, received_since: datetime | None = None
) -> InboxChanges:
    """New, changed and removed inbox mail since `delta_link`. The first time, give `received_since` instead:
    mail received from then on is returned as new, with a delta link for next time. (Without a start time the
    first sync of a large mailbox could pass the page limit, end without a delta link and start over each time.)"""
    headers = {"Prefer": "odata.maxpagesize=50"}
    if delta_link:
        items, next_delta = await get_all(graph, user, delta_link, headers=headers)
    elif received_since is not None:
        params = {"$select": SUMMARY_FIELDS, "$filter": f"receivedDateTime ge {utc_param(received_since)}"}
        items, next_delta = await get_all(graph, user, INBOX_DELTA, params=params, headers=headers)
    else:
        raise GraphError(400, "BadRequest", "Inbox changes need a delta link, or a start time the first time.")
    gone = [text(i, "id") for i in items if removed(i)]
    changed = [summary(i) for i in items if not removed(i)]
    changed.sort(key=lambda m: (m.received is None, m.received or datetime.min))
    return InboxChanges(changed, gone, next_delta)
