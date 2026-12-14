"""G1, G2, G3 and G5: the signed-in user, the directory, the people they work with, and mailbox settings."""

from __future__ import annotations

import re
from collections import defaultdict

from ..types import GraphError, Json
from .base import LOCALES, Call
from .calendar import CalendarMixin
from .chats import ChatsMixin
from .data import Person
from .mail import MailMixin

_SEARCH_CLAUSE = re.compile(r'"(\w+):([^"]*)"')
_USER_SEARCH_FIELDS = {"displayname", "mail", "userprincipalname", "givenname", "surname"}


def _words(text: str) -> list[str]:
    return [w for w in re.split(r"[^\w]+", text.casefold()) if w]


def _prefix_match(query: str, text: str) -> bool:
    """Directory-style matching: every word of the query starts a word of the text."""
    wanted, words = _words(query), _words(text)
    return bool(wanted) and all(any(word.startswith(w) for word in words) for w in wanted)


class PeopleMixin(MailMixin, CalendarMixin, ChatsMixin):
    def user_json(self, person: Person, fields: set[str] | None) -> Json:
        out: Json = {
            "businessPhones": [],
            "displayName": person.name,
            "givenName": person.first,
            "jobTitle": person.job_title,
            "mail": person.email,
            "mobilePhone": None,
            "officeLocation": person.office,
            "preferredLanguage": LOCALES[person.language][0],
            "surname": person.last,
            "userPrincipalName": person.email,
            "id": person.id,
        }
        if not fields:
            return out
        extra = {"department": person.department, "companyName": person.org, "usageLocation": "AE"}
        wanted = {f.lower() for f in fields} | {"id"}
        return {k: v for k, v in {**out, **extra}.items() if k.lower() in wanted}

    # G1
    def get_me(self, call: Call) -> Json:
        return {"@odata.context": self.context("users/$entity"), **self.user_json(call.me, call.select)}

    # G2
    def list_users(self, call: Call) -> Json:
        people = [p for p in self.democo.people.values() if p.internal]
        if "$filter" in call.params:
            raise GraphError(400, "BadRequest", "Mock: find colleagues with $search (04 G2), not $filter.")
        search = call.params.get("$search")
        if search is not None:
            if call.headers.get("consistencylevel", "").lower() != "eventual":
                raise GraphError(
                    400, "Request_UnsupportedQuery",
                    "Request with $search query parameter only works through MSGraph with a special request header: "
                    "'ConsistencyLevel: eventual'",
                )  # fmt: skip
            clauses = _SEARCH_CLAUSE.findall(search)
            if not clauses or any(prop.lower() not in _USER_SEARCH_FIELDS for prop, _ in clauses):
                raise GraphError(400, "Request_UnsupportedQuery", 'Mock: $search must look like "displayName:…".')
            combine = all if re.search(r'"\s+AND\s+"', search) else any

            def hit(person: Person) -> bool:
                values = {k.lower(): v for k, v in self.user_json(person, _USER_SEARCH_FIELDS).items()}
                values["userprincipalname"] = values["mail"] = person.email
                return combine(_prefix_match(value, str(values.get(prop.lower(), ""))) for prop, value in clauses)

            people = [p for p in people if hit(p)]
        people.sort(key=lambda p: p.name)
        out = self.page(call, [self.user_json(p, call.select) for p in people], default_top=100, max_top=999)
        if call.params.get("$count", "").lower() == "true":
            out = {"@odata.count": len(people), **out}
        return {"@odata.context": self.context("users"), **out}

    # G3
    def list_people(self, call: Call) -> Json:
        me = call.me
        scores = self.relevance(me.key)
        search = call.params.get("$search", "").strip().strip('"')
        if search.lower().startswith("topic:"):
            raise GraphError(400, "BadRequest", "Mock: topic search isn't used. Search people by name.")
        candidates = [p for p in self.democo.people.values() if p.key != me.key and (p.internal or scores[p.key] > 0)]
        if search:
            candidates = [p for p in candidates if _prefix_match(search, f"{p.name} {p.email.split('@')[0]}")]
        candidates.sort(key=lambda p: (-scores[p.key], p.name))
        items = [self.person_json(p, scores[p.key]) for p in candidates]
        out = self.page(call, [self._select(item, call) for item in items], default_top=10, max_top=1000, style="skip")
        return {"@odata.context": self.context(f"users('{me.id}')/people"), **out}

    def relevance(self, key: str) -> defaultdict[str, float]:
        """How much the user works with each person, from their own mail, meetings and chats only."""
        scores: defaultdict[str, float] = defaultdict(float)
        email_to_key = {p.email.lower(): p.key for p in self.democo.people.values()}

        def bump(email: str, amount: float) -> None:
            other = email_to_key.get(email.lower())
            if other and other != key:
                scores[other] += amount

        inbound: defaultdict[str, int] = defaultdict(int)
        for message in self.mailboxes[key].values():
            if message.folder == "inbox":
                inbound[message.sender[1].lower()] += 1
            else:
                for address in [*message.to, *message.cc]:
                    bump(address[1], 1.5)
        for email, count in inbound.items():  # mail one way only (newsletters, notices) counts for little
            other = email_to_key.get(email)
            bump(email, count * (1.0 if other and scores[other] > 0 else 0.1))
        for meeting in self.meetings.values():
            if self.role(meeting, key):
                for email in [meeting.organizer[1], *(a.email for a in meeting.attendees)]:
                    bump(email, 0.5)
        for thread in self.chats.values():
            if key in thread.members:
                for post in thread.posts:
                    bump(self.person(post.sender).email, 0.25)
        return scores

    def person_json(self, person: Person, score: float) -> Json:
        return {
            "id": person.id,
            "displayName": person.name,
            "givenName": person.first,
            "surname": person.last,
            "birthday": "",
            "personNotes": "",
            "isFavorite": False,
            "jobTitle": person.job_title,
            "companyName": person.org,
            "yomiCompany": "",
            "department": person.department,
            "officeLocation": person.office,
            "profession": "",
            "userPrincipalName": person.email if person.internal else "",
            "imAddress": f"sip:{person.email}" if person.internal else None,
            "scoredEmailAddresses": [
                {
                    "address": person.email,
                    "relevanceScore": round(float(score), 1),
                    "selectionLikelihood": "notSpecified",
                }
            ],
            "phones": [],
            "personType": {"class": "Person", "subclass": "OrganizationUser" if person.internal else "ImplicitContact"},
        }

    @staticmethod
    def _select(item: Json, call: Call) -> Json:
        fields = call.select
        return item if not fields else {k: v for k, v in item.items() if k in fields or k == "id"}

    # G5
    def get_mailbox_settings(self, call: Call) -> Json:
        locale, display = LOCALES[call.me.language]
        never = {"dateTime": "2027-01-01T00:00:00.0000000", "timeZone": "UTC"}
        out: Json = {
            "@odata.context": self.context(f"users('{call.me.id}')/mailboxSettings"),
            "archiveFolder": self.folder_id(call.me.key, "archive"),
            "timeZone": self.democo.windows_time_zone,
            "delegateMeetingMessageDeliveryOptions": "sendToDelegateOnly",
            "dateFormat": "dd/MM/yyyy",
            "timeFormat": "HH:mm",
            "userPurpose": "user",
            "automaticRepliesSetting": {
                "status": "disabled",
                "externalAudience": "all",
                "internalReplyMessage": "",
                "externalReplyMessage": "",
                "scheduledStartDateTime": never,
                "scheduledEndDateTime": never,
            },
            "language": {"locale": locale, "displayName": display},
            "workingHours": self.working_hours(),
        }
        fields = call.select
        if fields:
            wanted = {f.lower() for f in fields}
            out = {k: v for k, v in out.items() if k.lower() in wanted or k.startswith("@odata.")}
        return out
