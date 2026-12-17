"""Settings from `.env` and the environment, validated at start.

The app fails closed: `load_settings()` raises `ConfigError` on any missing or unsafe value, and
the error text names the setting but never echoes its value. The rules come from
docs/blueprint/02-architecture.md section 12.
"""

from __future__ import annotations

import os
import re
from datetime import date, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = REPO_ROOT / ".env"

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
SECRET_WARNING_DAYS = 30
PLACEHOLDER = "CHANGE_ME"

_GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_MODEL_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
_HHMM = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
_KEEP_ALIVE = re.compile(r"-1|0|\d{1,4}[smh]")
# LangSmith also reads these older names straight from the environment.
_LEGACY_TRACING_VARS = ("LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING")


class ConfigError(RuntimeError):
    """The configuration is missing a value or is unsafe, so the app refuses to start."""


class DataClass(StrEnum):
    """Where content comes from. Set once per process by DATA_MODE, so the two never mix."""

    REAL = "real"  # the user's Microsoft 365
    SYNTHETIC = "synthetic"  # the demo company


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        frozen=True,
        hide_input_in_errors=True,
    )

    app_env: Literal["local", "pilot"]
    data_mode: DataClass

    # Entra app registration (IT request Part A). Required when DATA_MODE=real or APP_ENV=pilot.
    tenant_id: str | None = None
    client_id: str | None = None
    client_secret: SecretStr | None = None
    client_secret_expires: date | None = None
    redirect_uri: str = "http://localhost:8000/auth/callback"

    bind_host: str = "127.0.0.1"
    bot_port: int = Field(3978, ge=1024, le=65535)
    web_port: int = Field(8000, ge=1024, le=65535)

    database_url: SecretStr
    database_maint_url: SecretStr | None = None
    postgres_password: SecretStr | None = None

    ollama_base_url: str = "http://127.0.0.1:11434"
    chat_model: str
    fast_model: str
    embed_model: str
    ollama_num_ctx: int = Field(8192, ge=2048, le=131072)
    ollama_keep_alive: str = "30m"

    gemini_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None

    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str | None = None
    langsmith_hide_inputs: bool = False
    langsmith_hide_outputs: bool = False
    langsmith_hide_metadata: bool = False

    write_actions_enabled: bool = True
    briefing_prepare_at: str = "07:00"
    meeting_prep_lead_min: int = Field(30, ge=5, le=120)

    # Upper limits are the retention periods in docs/blueprint/05-security-governance.md section 11.
    cache_ttl_days: int = Field(14, ge=1, le=14)
    conversation_ttl_days: int = Field(30, ge=1, le=30)
    audit_ttl_days: int = Field(365, ge=30, le=365)
    approval_ttl_min: int = Field(15, ge=1, le=15)
    max_tool_steps: int = Field(4, ge=1, le=4)
    max_turn_seconds: int = Field(120, ge=10, le=120)

    @model_validator(mode="after")
    def _check_rules(self) -> Settings:
        problems: list[str] = []
        self._check_network(problems)
        self._check_database(problems)
        self._check_models(problems)
        self._check_data_mode(problems)
        self._check_app_registration(problems)
        if not _HHMM.fullmatch(self.briefing_prepare_at):
            problems.append("BRIEFING_PREPARE_AT must be HH:MM in 24-hour time.")
        if problems:
            raise ValueError("\n".join(problems))
        return self

    def _check_network(self, problems: list[str]) -> None:
        if self.bind_host in {"0.0.0.0", "::", "[::]"}:  # noqa: S104 - this is the check that forbids it
            problems.append("BIND_HOST must not be 0.0.0.0 or ::. The assistant listens on this PC only (127.0.0.1).")
        elif self.bind_host not in LOOPBACK_HOSTS:
            problems.append("BIND_HOST must be a loopback address (127.0.0.1).")
        if self.bot_port == self.web_port:
            problems.append("BOT_PORT and WEB_PORT must be different.")
        try:
            parts = urlsplit(self.redirect_uri)
            actual = (parts.scheme, parts.hostname, parts.port, parts.path)
        except ValueError:  # for example a port that isn't a number
            actual = None
        if actual != ("http", "localhost", self.web_port, "/auth/callback"):
            problems.append(
                f"REDIRECT_URI must be http://localhost:{self.web_port}/auth/callback (as registered by IT)."
            )

    def _check_database(self, problems: list[str]) -> None:
        _check_db_url("DATABASE_URL", self.database_url, "app_rw", problems)
        if self.database_maint_url is not None:
            _check_db_url("DATABASE_MAINT_URL", self.database_maint_url, "app_maint", problems)
        if self.postgres_password is not None and self.postgres_password.get_secret_value() == PLACEHOLDER:
            problems.append("POSTGRES_PASSWORD still has the placeholder value.")

    def _check_models(self, problems: list[str]) -> None:
        for key in ("chat_model", "fast_model", "embed_model"):
            if not _MODEL_TAG.fullmatch(getattr(self, key)):
                problems.append(f"{key.upper()} is not a valid Ollama model name.")
        if not _KEEP_ALIVE.fullmatch(self.ollama_keep_alive):
            problems.append("OLLAMA_KEEP_ALIVE must look like 30m, 1h, 0 or -1.")
        parts = urlsplit(self.ollama_base_url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            problems.append("OLLAMA_BASE_URL must be an http(s) URL.")

    def _check_data_mode(self, problems: list[str]) -> None:
        if self.data_mode is not DataClass.REAL:
            return
        # Real company data goes to local models only (AGENTS.md rule 4).
        if urlsplit(self.ollama_base_url).hostname not in LOOPBACK_HOSTS:
            problems.append("OLLAMA_BASE_URL must point to this PC (127.0.0.1) when DATA_MODE=real.")
        for key in ("gemini_api_key", "groq_api_key"):
            if getattr(self, key) is not None:
                problems.append(f"{key.upper()} is set, but cloud AI keys are allowed only when DATA_MODE=synthetic.")
        hidden = self.langsmith_hide_inputs and self.langsmith_hide_outputs and self.langsmith_hide_metadata
        if self.tracing_enabled and not hidden:
            problems.append(
                "LangSmith tracing is on with DATA_MODE=real. Turn it off, or set LANGSMITH_HIDE_INPUTS, "
                "LANGSMITH_HIDE_OUTPUTS and LANGSMITH_HIDE_METADATA to true."
            )

    def _check_app_registration(self, problems: list[str]) -> None:
        if self.data_mode is not DataClass.REAL and self.app_env != "pilot":
            return
        for key in ("tenant_id", "client_id"):
            value = getattr(self, key)
            if value is None:
                problems.append(f"{key.upper()} is required (from IT, Part A).")
            elif not _GUID.fullmatch(value):
                problems.append(f"{key.upper()} must be a GUID.")
        if self.client_secret is None:
            problems.append("CLIENT_SECRET is required (from IT, Part A).")
        if self.client_secret_expires is None:
            problems.append("CLIENT_SECRET_EXPIRES is required, so the secret can be renewed in time.")
        elif self.client_secret_expires < date.today():
            problems.append("The client secret has expired (CLIENT_SECRET_EXPIRES). Ask IT for a new one.")

    @property
    def tracing_enabled(self) -> bool:
        return self.langsmith_tracing or any(_env_flag(name) for name in _LEGACY_TRACING_VARS)

    def tracing_environment(self) -> dict[str, str]:
        """The LangSmith settings the SDK must see. It reads only the process environment, not `.env`, so a hide
        flag set in `.env` would otherwise be ignored while tracing is on in Windows."""
        if not self.tracing_enabled:
            return {"LANGSMITH_TRACING": "false"}
        found = {
            "LANGSMITH_TRACING": "true",
            "LANGSMITH_HIDE_INPUTS": str(self.langsmith_hide_inputs).lower(),
            "LANGSMITH_HIDE_OUTPUTS": str(self.langsmith_hide_outputs).lower(),
            "LANGSMITH_HIDE_METADATA": str(self.langsmith_hide_metadata).lower(),
        }
        if self.langsmith_project:
            found["LANGSMITH_PROJECT"] = self.langsmith_project
        return found

    def secret_expiry_warning(self, today: date | None = None) -> str | None:
        """A warning from 30 days before the client secret expires, else None."""
        if self.client_secret_expires is None:
            return None
        today = today or date.today()
        if self.client_secret_expires - today <= timedelta(days=SECRET_WARNING_DAYS):
            return f"The client secret expires on {self.client_secret_expires.isoformat()}. Ask IT to renew it."
        return None


def _check_db_url(key: str, url: SecretStr, role: str, problems: list[str]) -> None:
    raw = url.get_secret_value()
    try:
        parts = urlsplit(raw)
        host, user, password = parts.hostname, parts.username, parts.password
    except ValueError:
        problems.append(f"{key} is not a valid URL.")
        return
    if parts.scheme not in {"postgresql", "postgres"}:
        problems.append(f"{key} must start with postgresql://.")
    if host not in LOOPBACK_HOSTS:
        problems.append(f"{key} must point to this PC (127.0.0.1) during the pilot.")
    if user != role:
        problems.append(f"{key} must connect as the {role} role.")
    if not password or password == PLACEHOLDER:
        problems.append(f"{key} has no password, or still has the placeholder.")


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def load_settings(env_file: Path | None = ENV_FILE) -> Settings:
    """Load and check the settings. Raises ConfigError with every problem found."""
    try:
        return Settings(_env_file=env_file)  # type: ignore[call-arg]
    except ValidationError as exc:
        raise ConfigError(format_errors(exc)) from None


def format_errors(exc: ValidationError) -> str:
    """Readable messages that name settings but never include their values."""
    lines: list[str] = []
    for error in exc.errors(include_input=False, include_url=False):
        key = ".".join(str(part) for part in error["loc"]).upper()
        if error["type"] == "missing":
            lines.append(f"{key} is required.")
        elif error["type"].startswith(("date_", "datetime_")):
            # "6/8/2027" could be June or August, so only ISO dates are accepted.
            lines.append(f"{key} must be a date written YYYY-MM-DD, for example 2027-06-30.")
        elif error["type"] == "value_error" and not key:
            message = error["msg"].removeprefix("Value error, ")
            lines.extend(message.splitlines())
        else:
            lines.append(f"{key}: {error['msg']}.")
    return "The configuration is not safe to start with:\n  - " + "\n  - ".join(lines)
