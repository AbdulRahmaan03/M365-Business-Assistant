"""G1, G2, G3 and G5: the signed-in user, colleagues by name, and mailbox settings."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .records import text
from .types import GraphApi, Json, UserContext

PROFILE_FIELDS = "id,displayName,mail,userPrincipalName,jobTitle,preferredLanguage"
DIRECTORY_FIELDS = "id,displayName,mail,userPrincipalName,jobTitle,department"
PEOPLE_FIELDS = "id,displayName,scoredEmailAddresses,jobTitle,department,companyName,userPrincipalName"
SETTINGS_FIELDS = "timeZone,language,workingHours,dateFormat,timeFormat"
MAX_NAME = 100
_UNSAFE = re.compile(r'["\\]')


@dataclass(frozen=True, slots=True)
class Profile:
    id: str
    display_name: str
    email: str
    job_title: str
    preferred_language: str


@dataclass(frozen=True, slots=True)
class Colleague:
    id: str
    display_name: str
    email: str
    job_title: str
    department: str
    company: str
    source: str  # "people" (ranked by how much the user works with them) or "directory"


@dataclass(frozen=True, slots=True)
class MailboxSettings:
    time_zone: str  # a Windows time zone name, such as "Arabian Standard Time"
    language: str  # a locale, such as "en-US" or "ar-AE"
    working_days: tuple[str, ...]
    work_start: str  # "08:00"
    work_end: str
    working_time_zone: str
    date_format: str
    time_format: str


# G1
async def get_profile(graph: GraphApi, user: UserContext) -> Profile:
    me = await graph.get(user, "/me", params={"$select": PROFILE_FIELDS})
    return Profile(
        id=text(me, "id"),
        display_name=text(me, "displayName"),
        email=text(me, "mail") or text(me, "userPrincipalName"),
        job_title=text(me, "jobTitle"),
        preferred_language=text(me, "preferredLanguage"),
    )


# G2 and G3
async def find_colleagues(graph: GraphApi, user: UserContext, name: str, *, limit: int = 10) -> list[Colleague]:
    """People matching `name`: first those the user works with (G3, ranked by Microsoft), then the rest of the
    directory (G2). One entry per email address. Quotes and backslashes are removed from the name."""
    wanted = " ".join(_UNSAFE.sub(" ", name).split())[:MAX_NAME]
    if not wanted:
        return []
    top = str(max(1, min(limit, 25)))
    ranked = await graph.get(
        user, "/me/people", params={"$search": f'"{wanted}"', "$select": PEOPLE_FIELDS, "$top": top}
    )
    directory = await graph.get(
        user,
        "/users",
        params={"$search": f'"displayName:{wanted}"', "$count": "true", "$select": DIRECTORY_FIELDS, "$top": top},
        headers={"ConsistencyLevel": "eventual"},
    )
    found: dict[str, Colleague] = {}
    for item in ranked.get("value", []):
        scored = item.get("scoredEmailAddresses") or []
        email = text(scored[0], "address") if scored and isinstance(scored[0], dict) else ""
        _add(found, item, email, "people")
    for item in directory.get("value", []):
        _add(found, item, text(item, "mail") or text(item, "userPrincipalName"), "directory")
    return list(found.values())[:limit]


def _add(found: dict[str, Colleague], item: Json, email: str, source: str) -> None:
    key = email.lower()
    if not email or key in found:
        return
    found[key] = Colleague(
        id=text(item, "id"),
        display_name=text(item, "displayName") or email,
        email=email,
        job_title=text(item, "jobTitle"),
        department=text(item, "department"),
        company=text(item, "companyName"),
        source=source,
    )


# G5
async def get_mailbox_settings(graph: GraphApi, user: UserContext) -> MailboxSettings:
    settings = await graph.get(user, "/me/mailboxSettings", params={"$select": SETTINGS_FIELDS})
    hours = settings.get("workingHours") or {}
    language = settings.get("language") or {}
    zone = hours.get("timeZone") or {}
    return MailboxSettings(
        time_zone=text(settings, "timeZone"),
        language=text(language, "locale") if isinstance(language, dict) else "",
        working_days=tuple(str(d) for d in hours.get("daysOfWeek") or []),
        work_start=_hh_mm(text(hours, "startTime")),
        work_end=_hh_mm(text(hours, "endTime")),
        working_time_zone=text(zone, "name") if isinstance(zone, dict) else "",
        date_format=text(settings, "dateFormat"),
        time_format=text(settings, "timeFormat"),
    )


def _hh_mm(value: str) -> str:
    """Graph's "08:00:00.0000000" as "08:00"."""
    return value[:5] if len(value) >= 5 and value[2] == ":" else ""
