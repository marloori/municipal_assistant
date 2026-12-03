-- Latentia municipal assistant: PostgreSQL schema (Step 4, D-017).
--
-- PostgreSQL holds only users, roles, the audit log (docs/technical-documentation.md §3) and
-- the acknowledgements of the information notice (D-023).
-- Case records live in the case service; document content lives in Qdrant.
--
-- The file is idempotent and never names a schema, so it can be applied to the
-- current search_path more than once:
--   * by the postgres image on the first start with an empty volume (compose
--     mounts infra/postgres into /docker-entrypoint-initdb.d);
--   * by `python -m municipal_assistant.db.manage apply-schema` on an existing
--     volume;
--   * by the integration tests, inside a throw-away schema.

CREATE TABLE IF NOT EXISTS users (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- The API rule (docs/ui-api.md: 3-64 characters from [A-Za-z0-9._-]), stored in
    -- lower case so that "Admin" and "admin" can never be two different users.
    username      text NOT NULL UNIQUE CHECK (username ~ '^[a-z0-9._-]{3,64}$'),
    -- argon2id hash in PHC string format; the password itself is never stored.
    password_hash text NOT NULL CHECK (password_hash LIKE '$argon2%'),
    role          text NOT NULL CHECK (role IN ('citizen', 'helpdesk', 'admin')),
    active        boolean NOT NULL DEFAULT true,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS audit_log (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ts           timestamptz NOT NULL DEFAULT now(),
    request_id   text NOT NULL,
    -- The signed-in username, or 'api' for unauthenticated contract calls.
    actor        text NOT NULL,
    role         text,
    action       text NOT NULL,
    target       text,
    outcome      text NOT NULL,
    latency_ms   integer CHECK (latency_ms >= 0),
    -- Models and retrieval settings in effect, so an answer can be traced to them.
    model_config jsonb
);

CREATE INDEX IF NOT EXISTS audit_log_ts_idx ON audit_log (ts DESC, id DESC);

-- The audit log is append-only. Row triggers fire for every role, the table
-- owner included; TRUNCATE needs its own statement-level trigger.
CREATE OR REPLACE FUNCTION audit_log_is_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only: % is not allowed', TG_OP;
END;
$$;

CREATE OR REPLACE TRIGGER audit_log_no_update_or_delete
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_is_append_only();

CREATE OR REPLACE TRIGGER audit_log_no_truncate
    BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_is_append_only();

-- Acknowledgements of the AI and data-protection notice (D-023). One row per
-- user and notice version: it proves which text (its SHA-256) the user read,
-- and when. No IP address or user agent (data minimisation, GDPR Art. 5(1)(c));
-- the audit log links the event to its request id. Users are deactivated,
-- never deleted, so the foreign key has no ON DELETE action.
CREATE TABLE IF NOT EXISTS notice_acknowledgements (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id         bigint NOT NULL REFERENCES users (id),
    notice_version  text NOT NULL CHECK (notice_version ~ '^v[1-9][0-9]{0,3}$'),
    notice_sha256   text NOT NULL CHECK (notice_sha256 ~ '^[0-9a-f]{64}$'),
    acknowledged_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, notice_version)
);

-- Append-only, like the audit log. A separate function names the right table
-- in its message. Deleting rows after the retention period will need a
-- maintenance procedure run by the table owner (to define with the retention).
CREATE OR REPLACE FUNCTION notice_acknowledgements_is_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'notice_acknowledgements is append-only: % is not allowed', TG_OP;
END;
$$;

CREATE OR REPLACE TRIGGER notice_acknowledgements_no_update_or_delete
    BEFORE UPDATE OR DELETE ON notice_acknowledgements
    FOR EACH ROW EXECUTE FUNCTION notice_acknowledgements_is_append_only();

CREATE OR REPLACE TRIGGER notice_acknowledgements_no_truncate
    BEFORE TRUNCATE ON notice_acknowledgements
    FOR EACH STATEMENT EXECUTE FUNCTION notice_acknowledgements_is_append_only();
