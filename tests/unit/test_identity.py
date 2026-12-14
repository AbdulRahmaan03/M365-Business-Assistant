"""Sign-in and identity linking (04 §3), with an in-memory store and no Microsoft.

The refusals are the sign-in tests in 05 §13: state mismatch, replayed link code, oid mismatch, expired code and
wrong tenant. The token cache tests use real DPAPI encryption.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import msal
import pytest

from m365_assistant.config import REPO_ROOT, Settings
from m365_assistant.identity import GRAPH_SCOPES, LINK_CODE_TTL, MsalAuth, SignIn, SignInRefused, TokenStore
from tests.conftest import make_settings
from tests.fakes import FakeAuth, FakeIdentityStore

TENANT = "aaaaaaaa-1111-4222-8333-444444444444"
CLIENT = "bbbbbbbb-1111-4222-8333-444444444444"
PLAYGROUND_USER = "playground-user-1"


def real_settings(**overrides: Any) -> Settings:
    return make_settings(
        data_mode="real",
        tenant_id=TENANT,
        client_id=CLIENT,
        client_secret="test-secret-value",
        client_secret_expires="2099-01-01",
        **overrides,
    )


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2027, 1, 21, 5, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def env(tmp_path: Path) -> SimpleNamespace:
    clock = Clock()
    store = FakeIdentityStore(clock)
    auth = FakeAuth(TENANT)
    tokens = TokenStore(tmp_path / "token-cache")
    sign_in = SignIn(real_settings(), store, auth, tokens, now=clock)
    return SimpleNamespace(clock=clock, store=store, auth=auth, tokens=tokens, sign_in=sign_in)


def code_of(url: str) -> str:
    return parse_qs(urlsplit(url).query)["link"][0]


async def start(env: SimpleNamespace, teams_id: str = PLAYGROUND_USER) -> tuple[str, str, str]:
    """Issue a link, open it: returns the link code, the state and the browser key."""
    code = code_of(await env.sign_in.link_url(teams_id))
    auth_uri, browser_key = await env.sign_in.begin(code)
    state = parse_qs(urlsplit(auth_uri).query)["state"][0]
    return code, state, browser_key


async def refused(coroutine: Any) -> str:
    with pytest.raises(SignInRefused) as caught:
        await coroutine
    return caught.value.reason


# -- the permissions requested --------------------------------------------------------------------------------


def test_scopes_are_the_part_a_permissions_in_04() -> None:
    """The code asks for exactly the delegated permissions 04 §5 lists for Part A (AGENTS.md rule 2)."""
    doc = (REPO_ROOT / "docs" / "blueprint" / "04-microsoft-365-integration.md").read_text(encoding="utf-8")
    section = doc.split("## 5. Consent plan by phase", 1)[1].split("\n## ", 1)[0]
    documented: set[str] = set()
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 5 and cells[0] == "1–3" and cells[4] == "Part A":
            documented |= set(re.findall(r"`([^`]+)`", cells[1]))
    documented -= {"openid", "profile", "offline_access"}  # MSAL adds these itself
    assert documented and set(GRAPH_SCOPES) == documented
    assert len(GRAPH_SCOPES) == len(set(GRAPH_SCOPES))


async def test_link_urls_point_at_the_local_sign_in_page(env: SimpleNamespace) -> None:
    url = await env.sign_in.link_url(PLAYGROUND_USER)
    parts = urlsplit(url)
    assert (parts.scheme, parts.hostname, parts.port, parts.path) == ("http", "localhost", 8000, "/auth/login")
    assert len(code_of(url)) >= 22  # 128 bits, URL-safe base64


# -- the happy path -------------------------------------------------------------------------------------------


async def test_sign_in_links_the_user_and_saves_tokens(env: SimpleNamespace) -> None:
    _, state, key = await start(env)
    user = await env.sign_in.complete({"code": "auth-code", "state": state}, key)
    assert (user.entra_oid, user.tenant_id, user.teams_id, user.display_name) == (
        env.auth.claims["oid"], TENANT, PLAYGROUND_USER, "Pilot User",
    )  # fmt: skip
    assert env.tokens.has_tokens(user.id)
    assert await env.sign_in.status(PLAYGROUND_USER) == user
    assert env.store.audits[-1] == {
        "event": "signin", "user_id": user.id, "outcome": "linked", "detail": {"strict": False},
    }  # fmt: skip
    # The flow MSAL started is the one it finishes, with the callback's parameters.
    ((flow, response),) = env.auth.finished
    assert flow["state"] == state and response == {"code": "auth-code", "state": state}


async def test_link_codes_are_stored_hashed(env: SimpleNamespace) -> None:
    code = code_of(await env.sign_in.link_url(PLAYGROUND_USER))
    assert code not in json.dumps(list(env.store.codes))
    (stored,) = env.store.codes
    assert re.fullmatch(r"[0-9a-f]{64}", stored)


async def test_signing_in_again_with_the_same_account_is_fine(env: SimpleNamespace) -> None:
    _, state, key = await start(env)
    first = await env.sign_in.complete({"code": "c", "state": state}, key)
    _, state, key = await start(env)
    again = await env.sign_in.complete({"code": "c", "state": state}, key)
    assert again.id == first.id


# -- refusals (05 §13 sign-in tests) --------------------------------------------------------------------------


async def test_a_replayed_link_code_is_refused(env: SimpleNamespace) -> None:
    code, state, key = await start(env)
    await env.sign_in.complete({"code": "c", "state": state}, key)
    assert await refused(env.sign_in.begin(code)) == "link_code"


async def test_an_expired_link_code_is_refused(env: SimpleNamespace) -> None:
    code = code_of(await env.sign_in.link_url(PLAYGROUND_USER))
    env.clock.now += LINK_CODE_TTL + timedelta(seconds=1)
    assert await refused(env.sign_in.begin(code)) == "link_code"
    assert env.store.audits[-1]["detail"] == {"reason": "link_code"}


@pytest.mark.parametrize("code", ["", "not-a-code", "x" * 500])
async def test_unknown_link_codes_are_refused(env: SimpleNamespace, code: str) -> None:
    assert await refused(env.sign_in.begin(code)) == "link_code"
    assert env.auth.started == 0  # Microsoft is never contacted


async def test_a_code_that_expires_while_at_microsoft_is_refused(env: SimpleNamespace) -> None:
    _, state, key = await start(env)
    env.clock.now += LINK_CODE_TTL + timedelta(seconds=1)
    assert await refused(env.sign_in.complete({"code": "c", "state": state}, key)) == "state"


@pytest.mark.parametrize("state", ["", "state-999", "forged"])
async def test_a_state_mismatch_is_refused(env: SimpleNamespace, state: str) -> None:
    _, _, key = await start(env)
    assert await refused(env.sign_in.complete({"code": "c", "state": state}, key)) == "state"
    assert env.auth.finished == []  # the code is never redeemed


async def test_a_state_works_once(env: SimpleNamespace) -> None:
    _, state, key = await start(env)
    await env.sign_in.complete({"code": "c", "state": state}, key)
    assert await refused(env.sign_in.complete({"code": "c", "state": state}, key)) == "state"


@pytest.mark.parametrize("key", [None, "", "another-browser"])
async def test_the_callback_must_come_to_the_same_browser(env: SimpleNamespace, key: str | None) -> None:
    """Login CSRF: someone else's callback URL opened in this browser doesn't link anything."""
    _, state, _ = await start(env)
    assert await refused(env.sign_in.complete({"code": "c", "state": state}, key)) == "browser"
    assert env.auth.finished == []


async def test_a_wrong_tenant_is_refused(env: SimpleNamespace) -> None:
    env.auth.claims["tid"] = "cccccccc-1111-4222-8333-444444444444"
    _, state, key = await start(env)
    assert await refused(env.sign_in.complete({"code": "c", "state": state}, key)) == "tenant"
    assert env.store.users == {}
    assert not env.tokens.folder.exists() or not any(env.tokens.folder.glob("*.bin"))


async def test_a_missing_oid_is_refused(env: SimpleNamespace) -> None:
    del env.auth.claims["oid"]
    _, state, key = await start(env)
    assert await refused(env.sign_in.complete({"code": "c", "state": state}, key)) == "tenant"


async def test_errors_from_microsoft_are_refused(env: SimpleNamespace) -> None:
    _, state, key = await start(env)
    response = {"error": "access_denied", "error_description": "AADSTS50105: not assigned", "state": state}
    assert await refused(env.sign_in.complete(response, key)) == "entra"
    assert env.store.audits[-1]["detail"] == {"reason": "entra", "error": "access_denied"}

    env.auth.error = "invalid_grant"
    _, state, key = await start(env)
    assert await refused(env.sign_in.complete({"code": "c", "state": state}, key)) == "entra"


async def test_a_different_account_is_refused_in_local_mode(env: SimpleNamespace) -> None:
    _, state, key = await start(env)
    first = await env.sign_in.complete({"code": "c", "state": state}, key)
    env.auth.claims["oid"] = "22222222-aaaa-4bbb-8ccc-000000000002"
    _, state, key = await start(env)
    assert await refused(env.sign_in.complete({"code": "c", "state": state}, key)) == "account"
    assert await env.sign_in.status(PLAYGROUND_USER) == first
    assert env.store.audits[-1]["user_id"] == first.id


async def test_with_real_teams_the_oid_must_match_the_teams_user(tmp_path: Path) -> None:
    clock = Clock()
    store, auth, tokens = FakeIdentityStore(clock), FakeAuth(TENANT), TokenStore(tmp_path)
    settings = real_settings().model_copy(update={"app_env": "pilot"})
    sign_in = SignIn(settings, store, auth, tokens, now=clock)
    assert sign_in.strict
    env = SimpleNamespace(sign_in=sign_in)

    _, state, key = await start(env, teams_id="99999999-aaaa-4bbb-8ccc-000000000009")
    assert await refused(sign_in.complete({"code": "c", "state": state}, key)) == "account"

    _, state, key = await start(env, teams_id=auth.claims["oid"].upper())  # GUIDs compare without case
    user = await sign_in.complete({"code": "c", "state": state}, key)
    assert user.entra_oid == auth.claims["oid"]


# -- sign-out, status and leaks -------------------------------------------------------------------------------


async def test_sign_out_removes_the_tokens(env: SimpleNamespace) -> None:
    _, state, key = await start(env)
    user = await env.sign_in.complete({"code": "c", "state": state}, key)
    assert await env.sign_in.sign_out(PLAYGROUND_USER) is True
    assert not env.tokens.has_tokens(user.id)
    assert await env.sign_in.status(PLAYGROUND_USER) is None
    assert env.store.audits[-1] == {"event": "signout", "user_id": user.id, "outcome": "ok", "detail": {}}
    assert await env.sign_in.sign_out(PLAYGROUND_USER) is False


async def test_status_is_none_for_strangers(env: SimpleNamespace) -> None:
    assert await env.sign_in.status("someone-else") is None


async def test_nothing_secret_reaches_the_audit_log(env: SimpleNamespace) -> None:
    code, state, key = await start(env)
    await env.sign_in.complete({"code": "AUTH-CODE-MARKER", "state": state}, key)
    await refused(env.sign_in.begin(code))
    await refused(env.sign_in.complete({"code": "AUTH-CODE-MARKER", "state": state}, key))
    logged = json.dumps(env.store.audits, default=str)
    for secret in (code, key, state, "AUTH-CODE-MARKER", "ACCESS-MARKER-123", "REFRESH-MARKER-456"):
        assert secret not in logged


async def test_unfinished_sign_ins_are_capped(env: SimpleNamespace) -> None:
    for _ in range(50):
        await start(env)
    assert len(env.sign_in._pending) <= 20


# -- the encrypted token cache --------------------------------------------------------------------------------


def test_the_token_cache_is_encrypted_on_disk(env: SimpleNamespace) -> None:
    _, cache = FakeAuth(TENANT).finish({}, {})
    user_id = uuid4()
    env.tokens.save(user_id, cache)
    raw = env.tokens.path(user_id).read_bytes()
    assert b"REFRESH-MARKER-456" not in raw and b"ACCESS-MARKER-123" not in raw
    assert "REFRESH-MARKER-456" in json.dumps(
        list(env.tokens.cache(user_id).search(msal.TokenCache.CredentialType.REFRESH_TOKEN))
    )
    env.tokens.remove(user_id)
    assert not env.tokens.has_tokens(user_id)


def test_token_cache_files_are_named_by_user_id_only(env: SimpleNamespace) -> None:
    with pytest.raises(ValueError):
        env.tokens.path("../../outside")  # type: ignore[arg-type]


def test_the_token_cache_is_git_ignored() -> None:
    ignored = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "runtime/" in ignored


# -- MsalAuth with a fake MSAL app ----------------------------------------------------------------------------


class FakeMsalApp:
    made: ClassVar[list[dict[str, Any]]] = []

    def __init__(self, client_id: str, **kwargs: Any) -> None:
        FakeMsalApp.made.append({"client_id": client_id, **kwargs})
        self.cache = kwargs["token_cache"]

    def initiate_auth_code_flow(self, scopes: list[str], **kwargs: Any) -> dict[str, Any]:
        return {"scopes": scopes, **kwargs, "state": "s", "auth_uri": "https://login.microsoftonline.com/"}

    def acquire_token_by_auth_code_flow(self, flow: dict[str, Any], response: dict[str, str]) -> dict[str, Any]:
        return {"flow": flow, "response": response}

    def get_accounts(self) -> list[dict[str, str]]:
        return [{"home_account_id": "a"}]

    def acquire_token_silent(self, scopes: list[str], account: dict[str, str]) -> dict[str, str]:
        return {"access_token": "fresh-token"}


def test_msal_is_set_up_for_our_tenant_and_redirect(tmp_path: Path) -> None:
    FakeMsalApp.made.clear()
    auth = MsalAuth(real_settings(), TokenStore(tmp_path), factory=FakeMsalApp)
    flow = auth.start()
    (made,) = FakeMsalApp.made
    assert made["client_id"] == CLIENT and made["client_credential"] == "test-secret-value"
    assert made["authority"] == f"https://login.microsoftonline.com/{TENANT}"
    assert flow["scopes"] == list(GRAPH_SCOPES)
    assert (flow["redirect_uri"], flow["prompt"]) == ("http://localhost:8000/auth/callback", "select_account")

    result, cache = auth.finish(flow, {"code": "c", "state": "s"})
    assert result["response"] == {"code": "c", "state": "s"}
    assert FakeMsalApp.made[-1]["token_cache"] is cache  # a fresh cache per sign-in


def test_msal_access_tokens_need_a_saved_sign_in(tmp_path: Path) -> None:
    tokens = TokenStore(tmp_path)
    auth = MsalAuth(real_settings(), tokens, factory=FakeMsalApp)
    user_id = uuid4()
    assert auth.access_token(user_id) is None
    tokens.save(user_id, msal.SerializableTokenCache())
    assert auth.access_token(user_id) == "fresh-token"
    auth.forget(user_id)


def test_msal_needs_the_app_registration() -> None:
    with pytest.raises(ValueError, match="TENANT_ID"):
        MsalAuth(make_settings(), TokenStore())
