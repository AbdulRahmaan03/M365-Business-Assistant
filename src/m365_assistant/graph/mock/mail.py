"""G7–G17: reading mail, threads, attachment names and delta; drafting and sending (writes)."""

from __future__ import annotations

import html
import re
from collections.abc import Iterable
from dataclasses import replace
from urllib.parse import quote

from ..types import GraphError, Json
from .base import (
    NOT_FOUND,
    Call,
    MockBase,
    address_json,
    compare,
    etag,
    iso,
    only_fields,
    parse_filter,
    parse_item_body,
    parse_recipients,
    parse_when,
    preview,
    select,
    to_html,
    to_text,
)
from .state import Address, Attachment, Message, short_hash

_PREFIX = {"reply": "RE: ", "replyAll": "RE: ", "forward": "FW: "}
_DRAFT_FIELDS = {"subject", "body", "toRecipients", "ccRecipients", "bccRecipients", "importance"}
_IMPORTANCE = {"low", "normal", "high"}
_ATTACHMENT_FIELDS = {"name", "contentType", "size"}
_FOLDER_SEGMENT = re.compile(r"(?i)(/mailFolders)/(inbox|sentitems)/")
# Well-known folder names (04 G52) and the display names Outlook gives them in English.
WELL_KNOWN_FOLDERS = {
    "inbox": "Inbox",
    "sentitems": "Sent Items",
    "drafts": "Drafts",
    "deleteditems": "Deleted Items",
    "junkemail": "Junk Email",
    "outbox": "Outbox",
    "archive": "Archive",
    "scheduled": "Scheduled",
    "conversationhistory": "Conversation History",
    "clutter": "Clutter",
    "syncissues": "Sync Issues",
    "conflicts": "Conflicts",
    "localfailures": "Local Failures",
    "serverfailures": "Server Failures",
    "msgfolderroot": "Top of Information Store",
}


def folder_key(link: str) -> str:
    """Graph writes the folder of a message delta link as an OData key, `mailFolders('inbox')`, rather than as a path
    segment (a real-tenant check, 04 §11), so the mock writes its links that way too."""
    return _FOLDER_SEGMENT.sub(r"\1('\2')/", link, count=1)


def _dedupe(addresses: Iterable[Address], *, without: str = "") -> list[Address]:
    out: list[Address] = []
    for address in addresses:
        email = address[1].lower()
        if email != without.lower() and all(email != a[1].lower() for a in out):
            out.append(address)
    return out


class MailMixin(MockBase):
    # -- shapes ---------------------------------------------------------------------------------------------------

    def message_json(self, message: Message, call: Call | None = None, *, with_body: bool = True) -> Json:
        wants_text = call.text_bodies if call else False
        if message.body_type == "text":
            plain = message.body
            content = plain if wants_text else to_html(plain, message.lang)
        else:
            plain = to_text(message.body)
            content = plain if wants_text else message.body
        tag = etag(message.id, str(message.version))
        out: Json = {
            "@odata.etag": tag,
            "id": message.id,
            "createdDateTime": iso(message.created),
            "lastModifiedDateTime": iso(message.modified),
            "changeKey": tag[3:-1],
            "categories": [],
            "receivedDateTime": iso(message.received),
            "sentDateTime": iso(message.sent) if message.sent else None,
            "hasAttachments": bool(message.attachments),
            "internetMessageId": message.internet_message_id,
            "subject": message.subject,
            "bodyPreview": preview(plain),
            "importance": message.importance,
            "parentFolderId": self.folder_id(message.owner, message.folder),
            "conversationId": message.conversation_id,
            "isDeliveryReceiptRequested": False,
            "isReadReceiptRequested": False,
            "isRead": message.is_read,
            "isDraft": message.is_draft,
            "webLink": "https://outlook.office.example/owa/?ItemID="
            + quote(message.id, safe="")
            + "&exvsurl=1&viewmodel=ReadMessageItem",
            "inferenceClassification": "focused",
            "body": {"contentType": "text" if wants_text else "html", "content": content},
            "sender": address_json(message.sender),
            "from": address_json(message.sender),
            "toRecipients": [address_json(a) for a in message.to],
            "ccRecipients": [address_json(a) for a in message.cc],
            "bccRecipients": [address_json(a) for a in message.bcc],
            "replyTo": [address_json(a) for a in message.reply_to],
            "flag": {"flagStatus": "notFlagged"},
        }
        if not with_body:
            del out["body"]
        return select(out, call.select if call else None)

    def find_message(self, key: str, message_id: str) -> Message:
        message = self.mailboxes[key].get(message_id)
        if message is None:
            raise GraphError(404, "ErrorItemNotFound", NOT_FOUND)
        return message

    # -- reads ----------------------------------------------------------------------------------------------------

    # G7
    def get_message(self, call: Call) -> Json:
        message = self.find_message(call.me.key, call.ids["id"])
        return {
            "@odata.context": self.context(f"users('{call.me.id}')/messages/$entity"),
            **self.message_json(message, call),
        }

    # G8
    def list_messages(self, call: Call) -> Json:
        clauses = parse_filter(call.params["$filter"]) if "$filter" in call.params else []
        order = [part.split() for part in call.params.get("$orderby", "").split(",") if part.strip()]
        order_props = [o[0].lower() for o in order]
        if any(prop not in {"receiveddatetime", "conversationid"} for prop in order_props):
            raise GraphError(400, "BadRequest", "Mock: messages sort by receivedDateTime or conversationId only.")
        if clauses and order and [c[0] for c in clauses][: len(order_props)] != order_props:
            # Outlook's rule: sorted properties must come first in $filter, in the same order (04 G8).
            raise GraphError(
                400, "InefficientFilter", "The restriction or sort order is too complex for this operation."
            )
        messages = list(self.mailboxes[call.me.key].values())
        for prop, op, value in clauses:
            messages = [m for m in messages if self._filter_message(m, prop, op, value)]
        if order:
            for prop, *direction in reversed(order):
                descending = bool(direction) and direction[0].lower() == "desc"
                if prop.lower() == "receiveddatetime":
                    messages.sort(key=lambda m: m.received, reverse=descending)
                else:
                    messages.sort(key=lambda m: m.conversation_id, reverse=descending)
        else:
            messages.sort(key=lambda m: m.received, reverse=True)
        items = [self.message_json(m, call) for m in messages]
        page = self.page(call, items, default_top=10, max_top=1000, style="skip")
        return {"@odata.context": self.context(f"users('{call.me.id}')/messages"), **page}

    @staticmethod
    def _filter_message(message: Message, prop: str, op: str, value: str) -> bool:
        if prop == "conversationid" and op in {"eq", "ne"}:
            return (message.conversation_id == value) == (op == "eq")
        if prop == "receiveddatetime":
            return compare(message.received, op, parse_when(value, "receivedDateTime"))
        if prop == "isread" and op == "eq" and value.lower() in {"true", "false"}:
            return message.is_read == (value.lower() == "true")
        raise GraphError(400, "BadRequest", f"Mock: filtering messages on {prop} {op} isn't supported.")

    # G52
    def get_mail_folder(self, call: Call) -> Json:
        """A folder by its well-known name or its ID. DemoCo files mail in the inbox and Sent Items only; tests file
        some elsewhere, under any name, and that name is the folder's display name."""
        owner, key = call.me.key, call.ids["folder"]
        mailbox = self.mailboxes[owner].values()
        named = {self.folder_id(owner, name): name for name in {*WELL_KNOWN_FOLDERS, *(m.folder for m in mailbox)}}
        folder = key.lower() if key.lower() in WELL_KNOWN_FOLDERS else named.get(key)
        if folder is None:
            raise GraphError(404, "ErrorItemNotFound", "The specified object was not found in the store.")
        held = [m for m in mailbox if m.folder == folder]
        out: Json = {
            "id": self.folder_id(owner, folder),
            "displayName": WELL_KNOWN_FOLDERS.get(folder, folder),
            "parentFolderId": self.folder_id(owner, "msgfolderroot"),
            "childFolderCount": 0,
            "unreadItemCount": sum(1 for m in held if not m.is_read),
            "totalItemCount": len(held),
            "isHidden": False,
        }
        context = self.context(f"users('{call.me.id}')/mailFolders/$entity")
        return {"@odata.context": context, **select(out, call.select)}

    # G9
    def list_attachments(self, call: Call) -> Json:
        message = self.find_message(call.me.key, call.ids["id"])
        fields = call.select
        if not fields or not fields <= _ATTACHMENT_FIELDS:
            raise GraphError(
                400, "BadRequest",
                "Mock: list attachments with $select=name,contentType,size (04 G9). Attachment content isn't read.",
            )  # fmt: skip
        items = [self._attachment_json(a, message) for a in message.attachments]
        return {"@odata.context": self.context("Collection(attachment)"), "value": [select(i, fields) for i in items]}

    @staticmethod
    def _attachment_json(attachment: Attachment, message: Message) -> Json:
        return {
            "@odata.type": "#microsoft.graph.fileAttachment",
            "@odata.mediaContentType": attachment.content_type,
            "id": attachment.id,
            "lastModifiedDateTime": iso(message.modified),
            "name": attachment.name,
            "contentType": attachment.content_type,
            "size": attachment.size,
            "isInline": False,
        }

    # G10 and G11
    def message_delta(self, call: Call, folder: str) -> Json:
        key, params = call.me.key, call.params
        if {"$orderby", "$search", "$expand"} & params.keys():
            raise GraphError(
                400, "BadRequest", "Mock: message delta takes $select, $filter on receivedDateTime and paging."
            )
        since: int | None
        received_from: str | None = None
        if "$deltatoken" in params:
            token = self._token(params["$deltatoken"], "mail", folder)
            since, upto, offset = int(token["s"]), len(self.changes), 0
        elif "$skiptoken" in params:
            token = self._token(params["$skiptoken"], "mail", folder)
            since, upto, offset, received_from = token.get("from"), int(token["to"]), int(token["o"]), token.get("ge")
        else:
            since, upto, offset = None, len(self.changes), 0
            if "$filter" in params:
                clauses = parse_filter(params["$filter"])
                if len(clauses) != 1 or clauses[0][:2] not in {("receiveddatetime", "ge"), ("receiveddatetime", "gt")}:
                    raise GraphError(
                        400, "BadRequest", "Mock: message delta filters only on receivedDateTime ge {time}."
                    )
                received_from = iso(parse_when(clauses[0][2], "receivedDateTime"))
        mailbox = self.mailboxes[key]
        entries: list[Json] = []
        if since is None:
            messages = sorted((m for m in mailbox.values() if m.folder == folder), key=lambda m: m.received)
            entries = [
                self.message_json(m, call) for m in messages if not received_from or iso(m.received) >= received_from
            ]
        else:
            kind = f"message:{folder}"
            for ref in dict.fromkeys(c.ref for c in self.changes[since:upto] if c.owner == key and c.kind == kind):
                message = mailbox.get(ref)
                if message is not None and message.folder == folder:
                    entries.append(self.message_json(message, call))
                else:
                    entries.append(
                        {"@odata.type": "#microsoft.graph.message", "id": ref, "@removed": {"reason": "deleted"}}
                    )
        size = call.top(10, 1000)
        out: Json = {"@odata.context": self.context("Collection(message)"), "value": entries[offset : offset + size]}
        keep = {k: v for k, v in params.items() if k == "$select"}
        if offset + size < len(entries):
            state = {"k": "mail", "f": folder, "from": since, "to": upto, "o": offset + size, "ge": received_from}
            kind, token = "@odata.nextLink", {"$skiptoken": self.encode_token(state)}
        else:
            kind, token = "@odata.deltaLink", {"$deltatoken": self.encode_token({"k": "mail", "f": folder, "s": upto})}
        out[kind] = folder_key(self.link(call.path, {**keep, **token}))
        return out

    def _token(self, raw: str, kind: str, scope: str) -> Json:
        token = self.decode_token(raw)
        if token.get("k") != kind or token.get("f") != scope:
            raise GraphError(400, "BadRequest", "The paging or delta token isn't valid for this request.")
        return token

    # -- drafts (G12–G16) -----------------------------------------------------------------------------------------

    def create_reply(self, call: Call) -> Json:
        return self._reply_draft(call, "reply")

    def create_reply_all(self, call: Call) -> Json:
        return self._reply_draft(call, "replyAll")

    def create_forward(self, call: Call) -> Json:
        return self._reply_draft(call, "forward")

    def _reply_draft(self, call: Call, kind: str) -> Json:
        me = call.me
        original = self.find_message(me.key, call.ids["id"])
        allowed = {"comment", "message"} | ({"toRecipients"} if kind == "forward" else set())
        body = only_fields(call.body, allowed, f"create{kind[0].upper()}{kind[1:]}")
        message = only_fields(
            body.get("message"), {"toRecipients", "ccRecipients", "bccRecipients", "body"}, "the draft"
        )
        comment = body.get("comment")
        if comment is not None and not isinstance(comment, str):
            raise GraphError(400, "BadRequest", "comment must be a string.")
        if comment is not None and "body" in message:
            raise GraphError(400, "ErrorInvalidRequest", "Specify either comment or message.body, not both.")
        mine = original.sender[1].lower() == me.email.lower()
        cc: list[Address] = []
        if kind == "forward":
            to = parse_recipients(body.get("toRecipients"), "toRecipients")
        elif mine:  # replying to your own sent mail goes to its recipients
            to = list(original.to)
            cc = list(original.cc) if kind == "replyAll" else []
        else:  # Outlook replies to Reply-To when the sender set one; the app must show and check it
            to = list(original.reply_to or [original.sender])
            if kind == "replyAll":
                to = _dedupe([*to, *original.to], without=me.email)
                cc = [a for a in _dedupe(original.cc, without=me.email) if a not in to]
        if "toRecipients" in message:
            to = parse_recipients(message["toRecipients"], "toRecipients")
        if "ccRecipients" in message:
            cc = parse_recipients(message["ccRecipients"], "ccRecipients")
        bcc = parse_recipients(message.get("bccRecipients"), "bccRecipients")
        prefix = _PREFIX[kind]
        subject = original.subject if original.subject.lower().startswith(prefix.lower()) else prefix + original.subject
        top, top_type = (
            parse_item_body(message["body"], "message.body") if "body" in message else (comment or "", "text")
        )
        draft = self._draft(
            me.key, subject, self._quote(top, top_type, original), "html", to, cc, bcc,
            original.conversation_id, attachments=original.attachments if kind == "forward" else [],
            lang=original.lang,
        )  # fmt: skip
        return self.message_json(draft, call)

    def _quote(self, top: str, top_type: str, original: Message) -> str:
        top_html = html.escape(top).replace("\n", "<br>") if top_type == "text" else top
        if original.body_type == "text":
            original_html = html.escape(original.body).replace("\n", "<br>")
        else:
            original_html = original.body
        sent = (original.sent or original.received).astimezone(self.local_zone).strftime("%d %B %Y %H:%M")

        def people(addresses: list[Address]) -> str:
            return "; ".join(html.escape(name) for name, _ in addresses)

        header = (
            f"<b>From:</b> {html.escape(original.sender[0])} &lt;{html.escape(original.sender[1])}&gt;<br>"
            f"<b>Sent:</b> {sent}<br><b>To:</b> {people(original.to)}<br>"
            + (f"<b>Cc:</b> {people(original.cc)}<br>" if original.cc else "")
            + f"<b>Subject:</b> {html.escape(original.subject)}"
        )
        return f"<html><body><div>{top_html}</div><hr><div>{header}</div><br><div>{original_html}</div></body></html>"

    def _draft(
        self,
        owner: str,
        subject: str,
        body: str,
        body_type: str,
        to: list[Address],
        cc: list[Address],
        bcc: list[Address],
        conversation_id: str | None,
        *,
        attachments: list[Attachment] | None = None,
        lang: str = "en",
        importance: str = "normal",
    ) -> Message:
        ref, now = self.next_ref(), self.tick()
        person = self.person(owner)
        draft = Message(
            self.message_id(owner, ref, "drafts"), owner, "drafts", subject, body, body_type,
            (person.name, person.email), list(to), list(cc), list(bcc), [], now, now, None, now,
            is_read=True, is_draft=True, importance=importance,
            conversation_id=conversation_id or "AAQkAD" + short_hash("conversation", ref),
            internet_message_id=f"<{short_hash('imid', ref, length=32)}@{person.email.split('@')[1]}>",
            attachments=list(attachments or []), lang=lang, source=ref,
        )  # fmt: skip
        self.mailboxes[owner][draft.id] = draft
        self.changed(owner, "message:drafts", draft.id)
        return draft

    # G15
    def create_message(self, call: Call) -> Json:
        body = only_fields(call.body, _DRAFT_FIELDS, "a new email draft")
        content, content_type = parse_item_body(body.get("body"), "body")
        draft = self._draft(
            call.me.key, str(body.get("subject") or ""), content, content_type,
            parse_recipients(body.get("toRecipients"), "toRecipients"),
            parse_recipients(body.get("ccRecipients"), "ccRecipients"),
            parse_recipients(body.get("bccRecipients"), "bccRecipients"),
            None, importance=self._importance(body.get("importance", "normal")),
        )  # fmt: skip
        return self.message_json(draft, call)

    @staticmethod
    def _importance(value: object) -> str:
        if value not in _IMPORTANCE:
            raise GraphError(400, "BadRequest", "importance must be low, normal or high.")
        return str(value)

    # G16
    def update_message(self, call: Call) -> Json:
        message = self.find_message(call.me.key, call.ids["id"])
        if not message.is_draft:
            raise GraphError(
                400,
                "ErrorInvalidRequest",
                "Mock: only drafts are edited (04 G16). Sent and received mail stays as it is.",
            )
        body = only_fields(call.body, _DRAFT_FIELDS, "a draft update")
        if not body:
            raise GraphError(400, "BadRequest", "Mock: the update is empty.")
        if "subject" in body:
            message.subject = str(body["subject"] or "")
        if "body" in body:
            message.body, message.body_type = parse_item_body(body["body"], "body")
        for field, name in (("to", "toRecipients"), ("cc", "ccRecipients"), ("bcc", "bccRecipients")):
            if name in body:
                setattr(message, field, parse_recipients(body[name], name))
        if "importance" in body:
            message.importance = self._importance(body["importance"])
        message.version += 1
        message.modified = self.tick()
        self.changed(call.me.key, "message:drafts", message.id)
        return self.message_json(message, call)

    # -- send (G17) -----------------------------------------------------------------------------------------------

    def send_message(self, call: Call) -> Json:
        me = call.me
        draft = self.find_message(me.key, call.ids["id"])
        if call.body:
            raise GraphError(400, "BadRequest", "Mock: send takes no body. Edit the draft first (04 G16).")
        if not draft.is_draft:
            raise GraphError(400, "ErrorInvalidRequest", "Mock: only a draft can be sent (04 G17).")
        recipients = _dedupe([*draft.to, *draft.cc, *draft.bcc])
        if not recipients:
            raise GraphError(
                400, "ErrorInvalidRecipients",
                "At least one recipient isn't valid., A message can't be sent because it contains no recipients.",
            )  # fmt: skip
        now = self.tick()
        del self.mailboxes[me.key][draft.id]
        self.changed(me.key, "message:drafts", draft.id)
        sent = replace(
            draft, id=self.message_id(me.key, str(draft.source), "sentitems"), folder="sentitems",
            is_draft=False, is_read=True, sent=now, received=now, modified=now, version=1,
        )  # fmt: skip
        self.mailboxes[me.key][sent.id] = sent
        self.changed(me.key, "message:sentitems", sent.id)
        delivered = self._deliver_copies(sent, recipients)
        self.outbox.append(
            {
                "kind": "mail",
                "from": me.email,
                "to": [a[1] for a in sent.to],
                "cc": [a[1] for a in sent.cc],
                "bcc": [a[1] for a in sent.bcc],
                "subject": sent.subject,
                "body": sent.body if sent.body_type == "text" else to_text(sent.body),
                "sent": iso(now),
                "delivered": sorted(delivered),
                "external": [a[1] for a in recipients if self.mailbox_key(a[1]) is None],
            }
        )
        return {}

    def _deliver_copies(self, message: Message, recipients: list[Address]) -> dict[str, str]:
        """Put a copy in each DemoCo recipient's inbox. Bcc stays hidden from them. Returns {person key: message ID}."""
        delivered: dict[str, str] = {}
        for address in recipients:
            key = self.mailbox_key(address[1])
            if key is None or key in delivered:
                continue
            copy = replace(
                message, id=self.message_id(key, str(message.source), "inbox"), owner=key, folder="inbox",
                bcc=[], is_read=False, is_draft=False, version=1, attachments=list(message.attachments),
                tags=list(message.tags),
            )  # fmt: skip
            self.mailboxes[key][copy.id] = copy
            self.changed(key, "message:inbox", copy.id)
            delivered[key] = copy.id
        return delivered

    def deliver(
        self,
        sender: str,
        to: list[str],
        subject: str,
        body: str,
        *,
        cc: list[str] | None = None,
        reply_to: str | None = None,
        lang: str = "en",
        tags: list[str] | None = None,
    ) -> dict[str, str]:
        """Test hook: mail from any DemoCo person (an external partner, an attacker) arriving now.

        Returns {recipient key: message ID}.
        """
        ref, now = self.next_ref(), self.tick()
        sender_address = self.address(sender)
        template = Message(
            "", sender, "inbox", subject, body, "text", sender_address, [self.address(k) for k in to],
            [self.address(k) for k in cc or []], [], [self.address(reply_to)] if reply_to else [], now, now, now, now,
            is_read=False, is_draft=False, importance="normal",
            conversation_id="AAQkAD" + short_hash("conversation", ref),
            internet_message_id=f"<{short_hash('imid', ref, length=32)}@{sender_address[1].split('@')[1]}>",
            lang=lang, source=ref, tags=list(tags or []),
        )  # fmt: skip
        return self._deliver_copies(template, _dedupe([*template.to, *template.cc]))
