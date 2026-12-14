"""Migration v1 against PostgreSQL in Docker: tables, roles and the audit-log guarantees.

Run with `pytest -m integration` while `docker compose up -d db` is running. Uses a throwaway
`assistant_test` database; the roles are shared with the main database, with the same passwords.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import psycopg
import pytest
from psycopg import errors

from m365_assistant.config import ConfigError, load_settings
from m365_assistant.db.migrate import apply, load_migrations, owner_conninfo, password_from, role_conninfo

pytestmark = pytest.mark.integration
TEST_DB = "assistant_test"
TABLES = {
    "users", "link_codes", "documents", "chunks", "pending_actions", "audit_log",
    "commitments", "memories", "briefings", "mail_triage", "sync_state", "feedback",
}  # fmt: skip


@dataclass(frozen=True)
class Databases:
    owner: str
    rw: str
    maint: str


@pytest.fixture(scope="module")
def dbs() -> Iterator[Databases]:
    try:
        settings = load_settings()
    except ConfigError as exc:
        pytest.skip(f"needs a valid .env: {exc}")
    assert settings.postgres_password is not None and settings.database_maint_url is not None
    url = settings.database_url.get_secret_value()
    maint_url = settings.database_maint_url.get_secret_value()
    admin = owner_conninfo(url, settings.postgres_password.get_secret_value())
    try:
        with psycopg.connect(admin, autocommit=True, connect_timeout=5) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
            conn.execute(f"CREATE DATABASE {TEST_DB}")
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL isn't running (docker compose up -d db)")
    owner = owner_conninfo(url, settings.postgres_password.get_secret_value(), dbname=TEST_DB)
    with psycopg.connect(owner, autocommit=True) as conn:
        applied = apply(conn, {"app_rw": password_from(url), "app_maint": password_from(maint_url)})
    assert applied == [m.version for m in load_migrations()]
    yield Databases(owner, role_conninfo(url, dbname=TEST_DB), role_conninfo(maint_url, dbname=TEST_DB))
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")


def _user(conn: psycopg.Connection) -> uuid.UUID:
    row = conn.execute(
        "INSERT INTO users (entra_oid, tenant_id, display_name) VALUES (%s, 'tenant', 'Test User') RETURNING id",
        (str(uuid.uuid4()),),
    ).fetchone()
    assert row is not None
    return row[0]


def test_migrations_are_applied_once(dbs: Databases) -> None:
    with psycopg.connect(dbs.owner, autocommit=True) as conn:
        assert apply(conn, {}) == []
        tables = {r[0] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
        assert tables >= TABLES | {"schema_migrations"}
        assert conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone() is not None


def test_app_role_reads_and_writes_user_data(dbs: Databases) -> None:
    with psycopg.connect(dbs.rw) as conn:
        user_id = _user(conn)
        doc = conn.execute(
            "INSERT INTO documents (user_id, source, graph_id, web_url, expires_at)"
            " VALUES (%s, 'mail', 'AAMk1', 'https://outlook.office.com/x', now() + interval '14 days') RETURNING id",
            (user_id,),
        ).fetchone()
        assert doc is not None
        vector = "[" + ",".join(["0.01"] * 1024) + "]"
        conn.execute(
            "INSERT INTO chunks (document_id, user_id, ordinal, content, ts_config, embedding, expires_at)"
            " VALUES (%s, %s, 0, 'The revised delivery date is 14 January', 'english', %s, now() + interval '1 day')",
            (doc[0], user_id, vector),
        )
        hit = conn.execute(
            "SELECT count(*) FROM chunks WHERE user_id = %s AND tsv @@ websearch_to_tsquery('english', 'deliveries')",
            (user_id,),
        ).fetchone()
        assert hit == (1,)


def test_embeddings_must_have_1024_dimensions(dbs: Databases) -> None:
    with psycopg.connect(dbs.rw) as conn:
        user_id = _user(conn)
        doc = conn.execute(
            "INSERT INTO documents (user_id, source, graph_id, web_url, expires_at)"
            " VALUES (%s, 'file', 'item1', 'https://x', now()) RETURNING id",
            (user_id,),
        ).fetchone()
        assert doc is not None
        with pytest.raises(errors.DataException):
            conn.execute(
                "INSERT INTO chunks (document_id, user_id, ordinal, content, embedding, expires_at)"
                " VALUES (%s, %s, 0, 'x', '[0.1,0.2]', now())",
                (doc[0], user_id),
            )


def test_app_role_can_only_add_and_read_audit_rows(dbs: Databases) -> None:
    with psycopg.connect(dbs.rw, autocommit=True) as conn:
        conn.execute("INSERT INTO audit_log (event, outcome, detail) VALUES ('test', 'ok', %s)", (json.dumps({}),))
        assert conn.execute("SELECT count(*) FROM audit_log").fetchone() is not None
        for statement in ("UPDATE audit_log SET outcome = 'changed'", "DELETE FROM audit_log", "TRUNCATE audit_log"):
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(statement)


def test_app_role_cannot_change_the_schema(dbs: Databases) -> None:
    with psycopg.connect(dbs.rw, autocommit=True) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("CREATE TABLE sneaky (id int)")


def test_maintenance_role_can_purge_but_not_write(dbs: Databases) -> None:
    with psycopg.connect(dbs.maint, autocommit=True) as conn:
        conn.execute("DELETE FROM audit_log WHERE at < now() - interval '365 days'")
        conn.execute("DELETE FROM chunks WHERE expires_at < now()")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("INSERT INTO users (entra_oid, tenant_id, display_name) VALUES ('x', 't', 'n')")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("UPDATE pending_actions SET status = 'confirmed'")


def test_a_proposal_can_be_claimed_once_by_its_owner_before_expiry(dbs: Databases) -> None:
    claim = (
        "UPDATE pending_actions SET status = 'confirmed', decided_at = now()"
        " WHERE id = %s AND user_id = %s AND status = 'proposed' AND expires_at > now() RETURNING id"
    )
    with psycopg.connect(dbs.rw, autocommit=True) as conn:
        owner, stranger = _user(conn), _user(conn)

        def propose(expires: str) -> uuid.UUID:
            row = conn.execute(
                "INSERT INTO pending_actions (user_id, thread_id, kind, payload, expires_at)"
                " VALUES (%s, 't', 'send_mail', '{}', now() + %s::interval) RETURNING id",
                (owner, expires),
            ).fetchone()
            assert row is not None
            return row[0]

        live = propose("15 minutes")
        assert conn.execute(claim, (live, stranger)).fetchone() is None  # not the owner
        assert conn.execute(claim, (live, owner)).fetchone() is not None  # first click works
        assert conn.execute(claim, (live, owner)).fetchone() is None  # second click doesn't
        stale = propose("-1 minute")
        assert conn.execute(claim, (stale, owner)).fetchone() is None  # expired


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO pending_actions (user_id, thread_id, kind, payload, expires_at)"
        " VALUES ({user}, 't', 'delete_mail', '{{}}', now())",
        "INSERT INTO feedback (user_id, target_kind, target_ref, rating) VALUES ({user}, 'answer', 'r', 5)",
        "INSERT INTO memories (user_id, kind, key, value, source) VALUES ({user}, 'alias', 'k', '1', 'email_said')",
    ],
)
def test_check_constraints_reject_unknown_values(dbs: Databases, statement: str) -> None:
    with psycopg.connect(dbs.rw, autocommit=True) as conn:
        user = _user(conn)
        with pytest.raises(errors.CheckViolation):
            conn.execute(statement.format(user=f"'{user}'"))  # type: ignore[arg-type]
