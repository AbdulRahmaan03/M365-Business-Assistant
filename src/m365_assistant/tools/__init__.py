"""The M365 tools (02 §10): read tools for now. The MCP server that exposes them comes next."""

from .read import calendar_view, mail_read, mail_search, mailbox_settings, people_resolve
from .session import Source, ToolError, ToolSession

READ_TOOLS = (people_resolve, mailbox_settings, mail_search, mail_read, calendar_view)

__all__ = [
    "READ_TOOLS",
    "Source",
    "ToolError",
    "ToolSession",
    "calendar_view",
    "mail_read",
    "mail_search",
    "mailbox_settings",
    "people_resolve",
]
