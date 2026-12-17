"""The app refuses to start on missing or unsafe settings (Phase 0 acceptance criterion)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from m365_assistant.config import ConfigError, DataClass, Settings, format_errors, load_settings

TENANT = "11111111-2222-3333-4444-555555555555"
CLIENT = "66666666-7777-8888-9999-000000000000"
SECRET = "fake-client-secret-value-for-tests"
DB_PASSWORD = "db-password-for-tests"

BASE = {
    "app_env": "local",
    "data_mode": "synthetic",
    "database_url": f"postgresql://app_rw:{DB_PASSWORD}@127.0.0.1:5432/assistant",
    "chat_model": "hermes3:8b",
    "fast_model": "qwen3:4b",
    "embed_model": "bge-m3",
}
REAL = {
    **BASE,
    "data_mode": "real",
    "tenant_id": TENANT,
    "client_id": CLIENT,
    "client_secret": SECRET,
    "client_secret_expires": date.today() + timedelta(days=200),
}


def make(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def problems(**overrides: object) -> str:
    """The error text for settings that must be refused."""
    with pytest.raises(ValidationError) as caught:
        make(**overrides)
    return format_errors(caught.value)


def test_valid_synthetic_settings_load() -> None:
    settings = make(**BASE)
    assert settings.data_mode is DataClass.SYNTHETIC
    assert settings.bind_host == "127.0.0.1"
    assert settings.write_actions_enabled is True


def test_valid_real_settings_load() -> None:
    settings = make(**REAL)
    assert settings.data_mode is DataClass.REAL
    assert settings.client_secret is not None
    assert SECRET not in repr(settings)


@pytest.mark.parametrize("missing", ["app_env", "data_mode", "database_url", "chat_model", "fast_model", "embed_model"])
def test_required_settings_must_be_present(missing: str) -> None:
    values = {k: v for k, v in BASE.items() if k != missing}
    assert f"{missing.upper()} is required." in problems(**values)


@pytest.mark.parametrize("host", ["0.0.0.0", "::"])
def test_listening_on_all_interfaces_is_refused(host: str) -> None:
    assert "must not be 0.0.0.0" in problems(**BASE, bind_host=host)


def test_non_loopback_bind_host_is_refused() -> None:
    assert "loopback" in problems(**BASE, bind_host="192.168.1.20")


def test_ports_must_differ() -> None:
    assert "must be different" in problems(**BASE, bot_port=8000, web_port=8000)


@pytest.mark.parametrize(
    "uri",
    [
        "https://localhost:8000/auth/callback",
        "http://example.com:8000/auth/callback",
        "http://localhost:9000/auth/callback",
        "http://localhost:8000/callback",
        "http://localhost:notaport/auth/callback",
    ],
)
def test_redirect_uri_must_match_the_registration(uri: str) -> None:
    assert "REDIRECT_URI must be http://localhost:8000/auth/callback" in problems(**BASE, redirect_uri=uri)


@pytest.mark.parametrize("key", ["groq_api_key", "gemini_api_key"])
def test_real_mode_refuses_cloud_keys(key: str) -> None:
    assert "allowed only when DATA_MODE=synthetic" in problems(**REAL, **{key: "some-cloud-key-value"})


def test_synthetic_mode_allows_cloud_keys() -> None:
    settings = make(**BASE, groq_api_key="some-cloud-key-value", gemini_api_key="another-cloud-key")
    assert settings.groq_api_key is not None


def test_real_mode_refuses_a_remote_ollama() -> None:
    assert "OLLAMA_BASE_URL must point to this PC" in problems(**REAL, ollama_base_url="http://10.0.0.5:11434")


def test_synthetic_mode_allows_a_remote_ollama() -> None:
    assert make(**BASE, ollama_base_url="http://10.0.0.5:11434").ollama_base_url.startswith("http://10.")


def test_real_mode_needs_the_app_registration() -> None:
    values = {
        k: v for k, v in REAL.items() if k not in {"tenant_id", "client_id", "client_secret", "client_secret_expires"}
    }
    text = problems(**values)
    for key in ("TENANT_ID", "CLIENT_ID", "CLIENT_SECRET", "CLIENT_SECRET_EXPIRES"):
        assert f"{key} is required" in text


def test_pilot_needs_the_app_registration_even_with_synthetic_data() -> None:
    assert "TENANT_ID is required" in problems(**{**BASE, "app_env": "pilot"})


def test_ids_must_be_guids() -> None:
    text = problems(**{**REAL, "tenant_id": "not-a-guid", "client_id": "also-not"})
    assert "TENANT_ID must be a GUID." in text
    assert "CLIENT_ID must be a GUID." in text


def test_expired_secret_is_refused() -> None:
    assert "has expired" in problems(**{**REAL, "client_secret_expires": date.today() - timedelta(days=1)})


@pytest.mark.parametrize("written", ["6/8/2027", "08-06-2027", "June 8 2027"])
def test_secret_expiry_must_be_an_iso_date(written: str) -> None:
    assert "CLIENT_SECRET_EXPIRES must be a date written YYYY-MM-DD" in problems(client_secret_expires=written)


def test_secret_expiry_warning_starts_30_days_before() -> None:
    settings = make(**{**REAL, "client_secret_expires": date(2027, 6, 30)})
    assert settings.secret_expiry_warning(today=date(2027, 5, 30)) is None
    assert "2027-06-30" in (settings.secret_expiry_warning(today=date(2027, 5, 31)) or "")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"postgresql://app_rw:{DB_PASSWORD}@db.example.com:5432/assistant", "must point to this PC"),
        (f"postgresql://postgres:{DB_PASSWORD}@127.0.0.1:5432/assistant", "must connect as the app_rw role"),
        ("postgresql://app_rw:CHANGE_ME@127.0.0.1:5432/assistant", "placeholder"),
        ("postgresql://app_rw@127.0.0.1:5432/assistant", "no password"),
        (f"mysql://app_rw:{DB_PASSWORD}@127.0.0.1:3306/assistant", "must start with postgresql://"),
    ],
)
def test_database_url_rules(url: str, expected: str) -> None:
    text = problems(**{**BASE, "database_url": url})
    assert expected in text
    assert DB_PASSWORD not in text


def test_maintenance_url_must_use_the_maintenance_role() -> None:
    url = f"postgresql://app_rw:{DB_PASSWORD}@127.0.0.1:5432/assistant"
    assert "app_maint role" in problems(**BASE, database_maint_url=url)


def test_real_mode_refuses_visible_langsmith_tracing() -> None:
    assert "LangSmith tracing is on" in problems(**REAL, langsmith_tracing=True, langsmith_hide_inputs=True)


def test_real_mode_allows_tracing_with_everything_hidden() -> None:
    settings = make(
        **REAL,
        langsmith_tracing=True,
        langsmith_hide_inputs=True,
        langsmith_hide_outputs=True,
        langsmith_hide_metadata=True,
    )
    assert settings.tracing_enabled


def test_legacy_tracing_variable_counts_as_tracing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    assert "LangSmith tracing is on" in problems(**REAL)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("cache_ttl_days", 15),
        ("conversation_ttl_days", 31),
        ("audit_ttl_days", 400),
        ("approval_ttl_min", 16),
        ("max_tool_steps", 5),
        ("max_turn_seconds", 121),
    ],
)
def test_upper_limits_are_enforced(key: str, value: int) -> None:
    assert key.upper() in problems(**BASE, **{key: value})


@pytest.mark.parametrize(
    ("key", "value"),
    [("chat_model", "bad model name"), ("ollama_keep_alive", "forever"), ("briefing_prepare_at", "7am")],
)
def test_format_rules(key: str, value: str) -> None:
    assert key.upper() in problems(**{**BASE, key: value})


def test_errors_never_include_secret_values() -> None:
    text = problems(**{**REAL, "groq_api_key": "gsk_live_key_that_must_not_leak", "bind_host": "0.0.0.0"})
    assert "gsk_live_key_that_must_not_leak" not in text
    assert SECRET not in text


def test_load_settings_reads_the_env_file_and_fails_closed(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("APP_ENV=local\nDATA_MODE=real\nGROQ_API_KEY=\n", encoding="utf-8")
    with pytest.raises(ConfigError) as caught:
        load_settings(env_file=env)
    message = str(caught.value)
    assert "DATABASE_URL is required." in message
    assert "GROQ_API_KEY is set" not in message  # an empty value counts as unset


def test_load_settings_accepts_a_complete_env_file(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    lines = [f"{key.upper()}={value}" for key, value in BASE.items()]
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert load_settings(env_file=env).chat_model == "hermes3:8b"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"ollama_base_url": "ftp://127.0.0.1:11434"}, "OLLAMA_BASE_URL must be an http(s) URL."),
        ({"postgres_password": "CHANGE_ME"}, "POSTGRES_PASSWORD still has the placeholder value."),
        ({"database_url": "postgresql://app_rw:pw@[::1/assistant"}, "DATABASE_URL is not a valid URL."),
        ({"bot_port": 80}, "BOT_PORT: Input should be greater than or equal to 1024."),
    ],
)
def test_other_rules(overrides: dict[str, object], expected: str) -> None:
    assert expected in problems(**{**BASE, **overrides})


def test_tracing_environment_passes_the_checked_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    """The LangSmith SDK reads only the process environment, so the app passes it what it checked (05 I2)."""
    for name in ("LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
        monkeypatch.delenv(name, raising=False)
    assert make(**BASE).tracing_environment() == {"LANGSMITH_TRACING": "false"}
    hidden = make(**BASE, langsmith_tracing=True, langsmith_hide_inputs=True, langsmith_hide_outputs=True,
                  langsmith_hide_metadata=True, langsmith_project="pilot")  # fmt: skip
    assert hidden.tracing_environment() == {
        "LANGSMITH_TRACING": "true",
        "LANGSMITH_HIDE_INPUTS": "true",
        "LANGSMITH_HIDE_OUTPUTS": "true",
        "LANGSMITH_HIDE_METADATA": "true",
        "LANGSMITH_PROJECT": "pilot",
    }
    assert make(**BASE, langsmith_tracing=True).tracing_environment()["LANGSMITH_HIDE_INPUTS"] == "false"
