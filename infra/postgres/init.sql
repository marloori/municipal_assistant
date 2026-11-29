-- Latentia municipal assistant: PostgreSQL schema (Step 4, D-017).
--
-- PostgreSQL holds only users, roles and the audit log (CLAUDE.md section 3).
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
