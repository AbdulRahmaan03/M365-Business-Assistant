"""The link allow-list (05 I5, 06 §5): cards open only https links to Microsoft 365 that came from Graph metadata.

Graph gives each email and event a `webLink` to Outlook on the web, and online meetings a Teams `joinUrl`. The
real-tenant checks (07 Phase 1 task 8) confirm which hosts the tenant's links use. Files on SharePoint and OneDrive
join in Phase 2. The demo company's links use the reserved `.example` domain (RFC 2606), which can never reach a
real site, so they're allowed too.
"""

from __future__ import annotations

from urllib.parse import urlsplit

MICROSOFT_365_HOSTS = frozenset(
    {
        "outlook.office.com",
        "outlook.office365.com",
        "outlook.cloud.microsoft",
        "teams.microsoft.com",
        "teams.cloud.microsoft",
    }
)
DEMO_HOSTS = frozenset({"outlook.office.example", "teams.microsoft.example"})
LINK_HOSTS = MICROSOFT_365_HOSTS | DEMO_HOSTS
MAX_LINK = 2048


def is_allowed_link(url: str) -> bool:
    """True for an https link to an allow-listed host, with no user name, password or unusual port."""
    if not url or len(url) > MAX_LINK or any(ord(c) < 33 for c in url):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and (parts.hostname or "") in LINK_HOSTS
        and port in {None, 443}
        and parts.username is None
        and parts.password is None
    )
