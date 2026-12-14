"""JSON logs with a redaction filter.

Logs record what happened, never content (AGENTS.md rule 6): no tokens, secrets, email bodies or
document text. Callers log IDs, counts and codes. `redact()` is the safety net for secrets that slip
into a message, an argument or a traceback anyway. It is applied to every record, and again to every
finished JSON line.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from .config import REPO_ROOT

LOG_DIR = REPO_ROOT / "runtime" / "logs"
LOG_RETENTION_DAYS = 30  # docs/blueprint/05-security-governance.md section 11
MAX_MESSAGE_CHARS = 2000

_R = "<redacted>"
_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Authorization headers, in any quoting.
    (re.compile(r"(?i)(authorization[\"']?\s*[:=]\s*[\"']?(?:bearer|basic)\s+)[^\s\"',;]+"), rf"\1{_R}"),
    (re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/=-]{16,}"), rf"\1{_R}"),
    # JSON Web Tokens (access, ID and bot tokens).
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "<jwt-redacted>"),
    # Token and secret fields in JSON, forms and query strings.
    (
        re.compile(
            r"(?i)([\"']?\b(?:client_secret|access_token|refresh_token|id_token|code_verifier|client_assertion|"
            r"password|passwd|api[_-]?key|x-goog-api-key|secret)\b[\"']?\s*[:=]\s*[\"']?)[^\s\"'&,;}]+"
        ),
        rf"\1{_R}",
    ),
    # The auth code and pre-authenticated download links in URLs.
    (re.compile(r"(?i)([?&](?:code|tempauth|sig|token)=)[^&\s\"']+"), rf"\1{_R}"),
    # Passwords inside connection strings and other URLs (scheme://user:password@host).
    (re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.-]*://[^:/\s@]+:)[^@\s/]+@"), rf"\1{_R}@"),
    # Provider keys with a recognisable shape.
    (re.compile(r"\bgsk_[A-Za-z0-9]{20,}"), "gsk_" + _R),  # Groq
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"), "AIza" + _R),  # Google AI Studio
    (re.compile(r"\blsv2_(?:pt|sk)_[A-Za-z0-9_]{20,}"), "lsv2_" + _R),  # LangSmith
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"), "sk-" + _R),  # OpenAI-style keys
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"), "gh_" + _R),  # GitHub tokens
    # Entra client secrets contain "Q~" after a short prefix, for example "abc8Q~...".
    (re.compile(r"\b[A-Za-z0-9_.~-]{3}\dQ~[A-Za-z0-9_.~-]{30,40}"), "<client-secret-redacted>"),
]

# Standard LogRecord attributes. Anything else on a record came from `extra=` and is logged as a field.
_STANDARD_ATTRS = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}

# Loggers that write URLs or bodies at INFO. URLs can hold an auth code (the sign-in callback).
# The Teams SDK sets httpx2's level from its own client logger each time it makes a client, so that one is
# quietened too; otherwise every reply would log its URL.
_QUIET_LOGGERS = (
    "httpx",
    "httpcore",
    "httpx2",
    "httpcore2",
    "uvicorn.access",
    "urllib3",
    "msal",
    "microsoft_teams.common.http.client",
)


def redact(text: str) -> str:
    """Replace secrets in `text` with a marker. Safe to call on any string."""
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class RedactSecretsFilter(logging.Filter):
    """Scrubs the message, its arguments and any traceback before a handler writes the record."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # malformed %-arguments: scrub the parts and let the handler report it
            record.msg = redact(str(record.msg))
            if isinstance(record.args, tuple):
                record.args = tuple(redact(str(arg)) for arg in record.args)
            return True
        cleaned = redact(message)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line: time, level, logger, message and any `extra=` fields."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": _truncate(record.getMessage()),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                entry[key] = value
        if record.exc_info and not record.exc_text:
            record.exc_text = self.formatException(record.exc_info)
        if record.exc_text:
            entry["exc"] = record.exc_text
        return redact(json.dumps(entry, ensure_ascii=False, default=str))


def _truncate(text: str) -> str:
    if len(text) <= MAX_MESSAGE_CHARS:
        return text
    return text[:MAX_MESSAGE_CHARS] + f"... [{len(text) - MAX_MESSAGE_CHARS} more characters cut]"


def configure(level: str = "INFO", log_dir: Path | None = LOG_DIR, console: bool = True) -> None:
    """Send JSON logs to a daily file (kept 30 days) and the console, both redacted."""
    handlers: list[logging.Handler] = []
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(
            logging.handlers.TimedRotatingFileHandler(
                log_dir / "assistant.log", when="midnight", backupCount=LOG_RETENTION_DAYS, encoding="utf-8"
            )
        )
    # sys.stderr is None when started without a console (pythonw).
    if console and sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))

    formatter, redactor = JsonFormatter(), RedactSecretsFilter()
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(redactor)
    logging.basicConfig(level=level, handlers=handlers, force=True)

    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

    def _log_uncaught(exc_type, exc, tb):  # type: ignore[no-untyped-def]
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        logging.getLogger("crash").critical("Uncaught exception", exc_info=(exc_type, exc, tb))

    sys.excepthook = _log_uncaught
