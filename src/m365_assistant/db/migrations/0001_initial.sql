-- Migration 0001: every table in docs/blueprint/02-architecture.md section 11.
-- Runs as the database owner. The roles app_rw and app_maint already exist (the runner creates them).
-- Every table that holds user data has user_id (AGENTS.md rule 7).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE users (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  entra_oid           text UNIQUE NOT NULL,
  teams_aad_object_id text UNIQUE,
  tenant_id           text NOT NULL,
  display_name        text NOT NULL,
  time_zone           text NOT NULL DEFAULT 'Asia/Dubai',
  locale              text NOT NULL DEFAULT 'en',
  conversation_ref    jsonb,
  created_at          timestamptz NOT NULL DEFAULT now(),
  last_seen_at        timestamptz
);

-- One-time codes that link a Teams user to their Entra sign-in. Only the hash is stored.
CREATE TABLE link_codes (
  code_hash           text PRIMARY KEY,
  user_id             uuid REFERENCES users(id) ON DELETE CASCADE,
  teams_aad_object_id text NOT NULL,
  expires_at          timestamptz NOT NULL,
  used_at             timestamptz
);
CREATE INDEX link_codes_expiry_idx ON link_codes (expires_at);

-- Cached documents and passages from recent searches. Everything expires (14 days at most).
CREATE TABLE documents (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  source       text NOT NULL CHECK (source IN ('mail', 'file', 'chat', 'event', 'transcript', 'channel')),
  graph_id     text NOT NULL,
  version_tag  text,
  title        text,
  author       text,
  web_url      text NOT NULL,
  modified_at  timestamptz,
  fetched_at   timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz NOT NULL,
  UNIQUE (user_id, source, graph_id)
);
CREATE INDEX documents_expiry_idx ON documents (expires_at);

CREATE TABLE chunks (
  id           bigserial PRIMARY KEY,
  document_id  uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  ordinal      int NOT NULL,
  content      text NOT NULL,
  ts_config    regconfig NOT NULL DEFAULT 'simple',  -- 'english' for English, 'simple' for Arabic
  tsv          tsvector GENERATED ALWAYS AS (to_tsvector(ts_config, content)) STORED,
  embedding    vector(1024),
  expires_at   timestamptz NOT NULL,
  UNIQUE (document_id, ordinal)
);
CREATE INDEX chunks_user_idx      ON chunks (user_id, document_id);
CREATE INDEX chunks_tsv_idx       ON chunks USING gin (tsv);
CREATE INDEX chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX chunks_expiry_idx    ON chunks (expires_at);

-- Proposed writes waiting for approval. The executor runs only the stored payload.
CREATE TABLE pending_actions (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id          uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  thread_id        text NOT NULL,
  kind             text NOT NULL CHECK (kind IN ('send_mail', 'create_event', 'update_event', 'cancel_event',
                                                 'respond_invite', 'send_chat', 'create_task')),
  payload          jsonb NOT NULL,
  draft_change_key text,
  status           text NOT NULL DEFAULT 'proposed'
                   CHECK (status IN ('proposed', 'confirmed', 'executing', 'executed', 'failed',
                                     'unknown', 'rejected', 'expired')),
  created_at       timestamptz NOT NULL DEFAULT now(),
  expires_at       timestamptz NOT NULL,
  decided_at       timestamptz,
  result_ref       text,
  error_code       text
);
CREATE INDEX pending_actions_user_idx   ON pending_actions (user_id, status);
CREATE INDEX pending_actions_expiry_idx ON pending_actions (expires_at);
-- Claiming is one atomic statement: it works once, only for the owner, only before expiry.
--   UPDATE pending_actions SET status = 'confirmed', decided_at = now()
--    WHERE id = $1 AND user_id = $2 AND status = 'proposed' AND expires_at > now()
--    RETURNING *;

-- What happened and who approved it. Never content.
CREATE TABLE audit_log (
  id                       bigserial PRIMARY KEY,
  at                       timestamptz NOT NULL DEFAULT now(),
  user_id                  uuid REFERENCES users(id) ON DELETE SET NULL,
  event                    text NOT NULL,
  action_id                uuid,
  target_kind              text,
  recipient_count          int,
  external_recipient_count int,
  outcome                  text,
  detail                   jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX audit_log_user_idx ON audit_log (user_id, at);
CREATE INDEX audit_log_at_idx   ON audit_log (at);

-- Follow-ups: what the user promised, and what they're waiting for.
CREATE TABLE commitments (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  direction       text NOT NULL CHECK (direction IN ('i_owe', 'owed_to_me')),
  summary         text NOT NULL,
  counterparty    text,
  source_kind     text NOT NULL CHECK (source_kind IN ('mail', 'chat', 'transcript', 'channel')),
  source_graph_id text NOT NULL,
  source_web_url  text,
  due_at          timestamptz,
  status          text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'snoozed', 'dismissed')),
  snoozed_until   timestamptz,
  confidence      real CHECK (confidence BETWEEN 0 AND 1),
  created_at      timestamptz NOT NULL DEFAULT now(),
  closed_at       timestamptz
);
CREATE INDEX commitments_user_idx ON commitments (user_id, status);

-- Preferences and aliases, written only from the user's own words or choices.
CREATE TABLE memories (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind        text NOT NULL CHECK (kind IN ('preference', 'alias')),
  key         text NOT NULL,
  value       jsonb NOT NULL,
  source      text NOT NULL CHECK (source IN ('user_said', 'user_chose')),
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, kind, key)
);

CREATE TABLE briefings (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind          text NOT NULL CHECK (kind IN ('daily', 'meeting_prep')),
  for_date      date NOT NULL,
  event_id      text,
  card          jsonb NOT NULL,
  generated_at  timestamptz NOT NULL DEFAULT now(),
  expires_at    timestamptz NOT NULL,
  CHECK ((kind = 'meeting_prep') = (event_id IS NOT NULL))
);
CREATE UNIQUE INDEX briefings_daily_uq ON briefings (user_id, for_date) WHERE kind = 'daily';
CREATE UNIQUE INDEX briefings_prep_uq  ON briefings (user_id, event_id) WHERE kind = 'meeting_prep';
CREATE INDEX briefings_expiry_idx ON briefings (expires_at);

-- Inbox triage labels: no content, just labels and reason codes.
CREATE TABLE mail_triage (
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  message_id   text NOT NULL,
  needs_action boolean NOT NULL,
  priority     smallint NOT NULL CHECK (priority BETWEEN 0 AND 3),
  reason_code  text NOT NULL,
  received_at  timestamptz NOT NULL,
  expires_at   timestamptz NOT NULL,
  PRIMARY KEY (user_id, message_id)
);
CREATE INDEX mail_triage_expiry_idx ON mail_triage (expires_at);

-- Graph delta links per user and resource.
CREATE TABLE sync_state (
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  resource    text NOT NULL,
  delta_link  text,
  updated_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, resource)
);

-- Thumbs up or down, with a reason code. Never content.
CREATE TABLE feedback (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  target_kind  text NOT NULL,
  target_ref   text NOT NULL,
  rating       smallint NOT NULL CHECK (rating IN (-1, 1)),
  reason_code  text CHECK (reason_code IN ('wrong_source', 'missed_something', 'wrong_language', 'too_slow', 'other')),
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX feedback_created_idx ON feedback (created_at);

-- Privileges. Only the owner can change the schema.
DO $$
BEGIN
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO app_rw, app_maint', current_database());
END
$$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO app_rw, app_maint;

-- The app reads and writes user data, but can only add and read audit rows.
GRANT SELECT, INSERT, UPDATE, DELETE
  ON users, link_codes, documents, chunks, pending_actions, commitments, memories, briefings,
     mail_triage, sync_state, feedback
  TO app_rw;
GRANT SELECT, INSERT ON audit_log TO app_rw;
REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM app_rw;
GRANT USAGE, SELECT ON SEQUENCE chunks_id_seq, audit_log_id_seq TO app_rw;

-- The maintenance role only purges expired rows (the nightly retention job).
GRANT SELECT, DELETE
  ON link_codes, documents, chunks, pending_actions, commitments, briefings, mail_triage, feedback, audit_log
  TO app_maint;
