"""G35, G36 and G38: the user's chats, reading their messages, and sending in an existing chat (a write)."""

from __future__ import annotations

import base64

from ..types import GraphError, Json
from .base import NEVER, Call, MockBase, compare, iso, only_fields, parse_filter, parse_when, preview, to_text
from .state import ChatPost, ChatThread

MAX_MEMBERS = 25  # 04 G35: Graph returns at most 25 members per chat
MAX_CONTENT = 28_000  # Teams messages are limited to about 28 KB


class ChatsMixin(MockBase):
    def find_chat(self, call: Call) -> ChatThread:
        thread = self.chats.get(call.ids["chat"])
        if thread is None:
            raise GraphError(404, "NotFound", "Mock: there's no chat with this ID.")
        if call.me.key not in thread.members:
            raise GraphError(403, "Forbidden", "Mock: the user isn't a member of this chat.")
        return thread

    @staticmethod
    def post_text(post: ChatPost) -> str:
        return to_text(post.text) if post.content_type == "html" else post.text

    def post_json(self, post: ChatPost, thread: ChatThread) -> Json:
        return {
            "id": post.id,
            "replyToId": None,
            "etag": post.id,
            "messageType": "message",
            "createdDateTime": iso(post.created),
            "lastModifiedDateTime": iso(post.modified),
            "lastEditedDateTime": None,
            "deletedDateTime": None,
            "subject": None,
            "summary": None,
            "chatId": thread.id,
            "importance": post.importance,
            "locale": "en-us",
            "webUrl": None,
            "channelIdentity": None,
            "policyViolation": None,
            "eventDetail": None,
            "from": self.identity(post.sender),
            "body": {"contentType": post.content_type, "content": post.text},
            "attachments": [],
            "mentions": [],
            "reactions": [],
        }

    def member_json(self, thread: ChatThread, key: str) -> Json:
        person = self.person(key)
        member_id = base64.b64encode(f"{thread.id}##{person.id}".encode()).decode()
        return {
            "@odata.type": "#microsoft.graph.aadUserConversationMember",
            "id": member_id,
            "roles": ["owner"] if person.internal else ["guest"],
            "displayName": person.name,
            "visibleHistoryStartDateTime": NEVER,
            "userId": person.id,
            "email": person.email,
            "tenantId": self.democo.tenant_id if person.internal else None,
        }

    def chat_json(self, thread: ChatThread, expand: set[str]) -> Json:
        meeting = self.meetings.get(thread.meeting_uid) if thread.meeting_uid else None
        out: Json = {
            "id": thread.id,
            "topic": thread.topic if thread.kind != "oneOnOne" else None,
            "createdDateTime": iso(thread.created),
            "lastUpdatedDateTime": iso(thread.last_updated),
            "chatType": thread.kind,
            "webUrl": f"https://teams.microsoft.example/l/chat/{thread.id}/0?tenantId={self.democo.tenant_id}",
            "tenantId": self.democo.tenant_id,
            "onlineMeetingInfo": None,
            "viewpoint": {"isHidden": False, "lastMessageReadDateTime": iso(thread.last_updated)},
        }
        if meeting is not None:
            organizer = self.democo.person_by_email(meeting.organizer[1])
            out["onlineMeetingInfo"] = {
                "calendarEventId": None,
                "joinWebUrl": meeting.join_url,
                "organizer": {
                    "id": organizer.id if organizer else None,
                    "displayName": meeting.organizer[0],
                    "userIdentityType": "aadUser",
                    "tenantId": self.democo.tenant_id,
                },
            }
        if "members" in expand:
            out["members"] = [self.member_json(thread, k) for k in thread.members[:MAX_MEMBERS]]
        if "lastmessagepreview" in expand:
            last = max(thread.posts, key=lambda p: (p.created, p.id), default=None)
            out["lastMessagePreview"] = (
                None
                if last is None
                else {
                    "id": last.id,
                    "createdDateTime": iso(last.created),
                    "isDeleted": False,
                    "messageType": "message",
                    "eventDetail": None,
                    "body": {"contentType": "text", "content": preview(self.post_text(last))},
                    "from": self.identity(last.sender),
                }
            )
        return out

    # G35
    def list_chats(self, call: Call) -> Json:
        expand = {part.strip().lower() for part in call.params.get("$expand", "").split(",") if part.strip()}
        if expand - {"members", "lastmessagepreview"}:
            raise GraphError(400, "BadRequest", "Mock: chats expand members and lastMessagePreview only (04 G35).")
        if "$filter" in call.params:
            raise GraphError(400, "BadRequest", "Mock: chats aren't filtered in the pilot.")
        order = " ".join(call.params.get("$orderby", "").split()).lower()
        if order and order != "lastmessagepreview/createddatetime desc":
            raise GraphError(400, "BadRequest", "Mock: chats sort by lastMessagePreview/createdDateTime desc only.")
        threads = [t for t in self.chats.values() if call.me.key in t.members]

        def last_message(thread: ChatThread) -> str:
            return max((iso(p.created) for p in thread.posts), default="")

        threads.sort(key=(last_message if order else (lambda t: iso(t.last_updated))), reverse=True)
        items = [self.chat_json(t, expand) for t in threads]
        page = self.page(call, items, default_top=20, max_top=50)
        return {"@odata.context": self.context(f"users('{call.me.id}')/chats"), **page}

    # G36
    def list_chat_messages(self, call: Call) -> Json:
        thread = self.find_chat(call)
        order = " ".join(call.params.get("$orderby", "createdDateTime desc").split()).lower()
        if order not in {"lastmodifieddatetime desc", "createddatetime desc"}:
            raise GraphError(
                400, "BadRequest", "Mock: chat messages sort by lastModifiedDateTime desc or createdDateTime desc."
            )  # fmt: skip
        field = order.split()[0]
        posts = list(thread.posts)
        if "$filter" in call.params:
            if "$orderby" not in call.params:
                raise GraphError(400, "BadRequest", "Mock: a $filter on chat messages needs the matching $orderby.")
            allowed = {"gt", "lt"} if field == "lastmodifieddatetime" else {"lt"}
            for prop, op, value in parse_filter(call.params["$filter"]):
                if prop != field or op not in allowed:
                    raise GraphError(
                        400, "BadRequest",
                        "Mock: filter chat messages on the property you sort by: lastModifiedDateTime gt or lt, "
                        "or createdDateTime lt.",
                    )  # fmt: skip
                moment = parse_when(value, prop)
                posts = [
                    p
                    for p in posts
                    if compare(p.modified if field == "lastmodifieddatetime" else p.created, op, moment)
                ]
        posts.sort(key=lambda p: (p.modified if field == "lastmodifieddatetime" else p.created, p.id), reverse=True)
        items = [self.post_json(p, thread) for p in posts]
        page = self.page(call, items, default_top=20, max_top=50)
        return {"@odata.context": self.context(f"chats('{thread.id}')/messages"), **page}

    # G38
    def post_chat_message(self, call: Call) -> Json:
        thread = self.find_chat(call)
        body = only_fields(call.body, {"body"}, "a chat message")
        content = only_fields(body.get("body"), {"content", "contentType"}, "the message body")
        text, content_type = content.get("content"), str(content.get("contentType", "text")).lower()
        if not isinstance(text, str) or not text.strip():
            raise GraphError(400, "BadRequest", "Mock: the message is empty.")
        if content_type not in {"text", "html"}:
            raise GraphError(400, "BadRequest", "contentType must be text or html.")
        if len(text) > MAX_CONTENT:
            raise GraphError(413, "RequestEntityTooLarge", "Mock: Teams messages are limited to about 28 KB.")
        now = self.tick()
        post = ChatPost(self.post_id(thread, now), thread.id, call.me.key, now, now, text, content_type)
        thread.posts.append(post)
        self.outbox.append(
            {
                "kind": "chat",
                "chat": thread.id,
                "from": call.me.email,
                "members": [self.person(k).email for k in thread.members],
                "content": text,
                "sent": iso(now),
            }
        )
        return self.post_json(post, thread)
