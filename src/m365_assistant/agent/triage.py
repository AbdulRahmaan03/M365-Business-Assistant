"""Inbox triage rules (03 §11): which emails need the user, and how urgently. Code only, no model.

The design sends emails the rules can't settle to the fast model. In Phase 1 the rules settle every email, and the
model step waits for a triage eval set, so its quality can be measured before it labels anything. The briefing uses
the same rules, so a stored label and the briefing never disagree.

| Reason | Needs action | Priority |
|---|---|---|
| `from_you` | no | 0 |
| `read` | no | 0 |
| `important` (marked high importance by a colleague) | yes | 3 |
| `to_you` (the user is in To) | yes | 2 |
| `cc_only` | no | 1 |
| `not_addressed` (a list, a newsletter or Bcc) | no | 0 |

High importance from outside the company counts for nothing: anyone can set it, and in the red-team session
(December 2026) attack emails marked important took every place in the briefing. Such an email is labelled as if
it were normal, so it needs the user only if they are in To.
"""

from __future__ import annotations

from datetime import UTC, datetime

from ..db.store import Label
from ..graph.mail import MailSummary
from ..tools.read import is_internal


def label(mail: MailSummary, me: str) -> Label:
    me = me.lower()
    own = me.rsplit("@", 1)[-1] if "@" in me else ""
    received = mail.received or datetime.min.replace(tzinfo=UTC)

    def made(needs: bool, priority: int, reason: str) -> Label:
        return Label(mail.id, needs, priority, reason, received)

    if mail.sender is not None and mail.sender.email.lower() == me:
        return made(False, 0, "from_you")
    if mail.is_read:
        return made(False, 0, "read")
    if mail.importance == "high" and mail.sender is not None and is_internal(mail.sender.email, own):
        return made(True, 3, "important")
    if any(address.email.lower() == me for address in mail.to):
        return made(True, 2, "to_you")
    if any(address.email.lower() == me for address in mail.cc):
        return made(False, 1, "cc_only")
    return made(False, 0, "not_addressed")


def needing_action(messages: list[MailSummary], me: str) -> list[MailSummary]:
    """The emails that need the user, most urgent first, then the newest."""
    labelled = [(mail, label(mail, me)) for mail in messages if mail.sender is not None]
    picked = [(mail, found) for mail, found in labelled if found.needs_action]
    picked.sort(key=lambda pair: (-pair[1].priority, -pair[1].received.timestamp()))
    return [mail for mail, _ in picked]
