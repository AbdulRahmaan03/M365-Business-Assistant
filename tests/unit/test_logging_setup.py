"""Logs never contain tokens, secrets or passwords."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from m365_assistant import logging_setup
from m365_assistant.logging_setup import JsonFormatter, RedactSecretsFilter, configure, redact

JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXBhcnQtaGVyZQ"


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345", "abcdefghijklmnopqrstuvwxyz012345"),
        ('{"authorization": "Bearer tok3n-value-123456789"}', "tok3n-value-123456789"),
        (f"token was {JWT} here", JWT),
        ('{"access_token": "at-secret-value", "x": 1}', "at-secret-value"),
        ("refresh_token=rt-secret-value&scope=x", "rt-secret-value"),
        ("client_secret=cs-secret-value", "cs-secret-value"),
        ("GET /auth/callback?code=auth-code-value&state=xyz", "auth-code-value"),
        ("https://x.sharepoint.com/download.aspx?UniqueId=1&tempauth=v1.pre-auth-value", "v1.pre-auth-value"),
        ("postgresql://app_rw:db-pass-value@127.0.0.1:5432/assistant", "db-pass-value"),
        ("key gsk_ABCDEFGHIJKLMNOPQRSTUVWX0123", "ABCDEFGHIJKLMNOPQRSTUVWX0123"),
        ("key AIzaSyA1234567890abcdefghijklmnopqrstu", "SyA1234567890abcdefghijklmnopqrstu"),
        ("key lsv2_pt_0123456789abcdef0123456789abcdef", "0123456789abcdef0123456789abcdef"),
        ("secret abc8Q~AbCdEfGhIjKlMnOpQrStUvWxYz0123456789", "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"),
        ('{"password": "hunter2-value"}', "hunter2-value"),
    ],
)
def test_redact_removes_secrets(text: str, secret: str) -> None:
    cleaned = redact(text)
    assert secret not in cleaned
    assert "redacted" in cleaned


@pytest.mark.parametrize(
    "text",
    [
        '{"error": {"code": "ErrorItemNotFound", "message": "Not found"}}',
        "The client secret expires on 2027-06-30. Ask IT to renew it.",
        "Search returned 12 hits in 840 ms",
        "GET /me/messages?$top=25&$skip=50",
    ],
)
def test_redact_leaves_ordinary_text_alone(text: str) -> None:
    assert redact(text) == text


def _record(msg: str, *args: object, **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("test", logging.INFO, __file__, 1, msg, args, None)
    record.__dict__.update(extra)
    return record


def test_filter_scrubs_arguments() -> None:
    record = _record("token=%s", "Bearer abcdefghijklmnopqrstuvwxyz012345")
    assert RedactSecretsFilter().filter(record)
    assert "abcdefghijklmnopqrstuvwxyz012345" not in record.getMessage()


def test_filter_scrubs_tracebacks() -> None:
    try:
        raise RuntimeError("failed with client_secret=cs-secret-value")
    except RuntimeError:
        import sys

        record = logging.LogRecord("test", logging.ERROR, __file__, 1, "boom", (), sys.exc_info())
    RedactSecretsFilter().filter(record)
    assert "cs-secret-value" not in (record.exc_text or "")


def test_filter_survives_bad_format_arguments() -> None:
    record = _record("%d items for %s", "not-a-number")
    assert RedactSecretsFilter().filter(record)


def test_json_formatter_writes_fields_and_redacts_them() -> None:
    record = _record("graph call", status=429, path="/me/messages", note=f"jwt {JWT}")
    line = JsonFormatter().format(record)
    entry = json.loads(line)
    assert entry["msg"] == "graph call"
    assert entry["status"] == 429
    assert entry["path"] == "/me/messages"
    assert JWT not in line


def test_json_formatter_cuts_long_messages() -> None:
    entry = json.loads(JsonFormatter().format(_record("x" * 5000)))
    assert len(entry["msg"]) < 2100
    assert "more characters cut" in entry["msg"]


def test_configure_writes_redacted_json_and_quiets_url_loggers(tmp_path: Path) -> None:
    try:
        configure(level="INFO", log_dir=tmp_path, console=False)
        logging.getLogger("m365_assistant.test").info("connecting to %s", "postgresql://app_rw:pw-value@127.0.0.1/db")
        for handler in logging.getLogger().handlers:
            handler.flush()
        line = (tmp_path / "assistant.log").read_text(encoding="utf-8").strip().splitlines()[-1]
        assert "pw-value" not in line
        assert json.loads(line)["level"] == "INFO"
        assert logging.getLogger("httpx").level == logging.WARNING
        assert logging.getLogger("uvicorn.access").level == logging.WARNING
    finally:
        for handler in logging.getLogger().handlers[:]:
            handler.close()
            logging.getLogger().removeHandler(handler)


def test_log_retention_matches_the_policy() -> None:
    assert logging_setup.LOG_RETENTION_DAYS == 30
