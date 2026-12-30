-- Atlas database schema. Safe to rerun: python scripts/init_db.py
-- Part 1 creates tables. Part 2 upgrades databases created by earlier versions.
-- The LangGraph checkpoint tables are created by the application itself.

-- ============================================================
-- 1. Tables
-- ============================================================

-- People and sign-in. Passwords are stored only as salted scrypt hashes.
CREATE TABLE IF NOT EXISTS users (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id text NOT NULL,
 email text NOT NULL UNIQUE,
 name text NOT NULL,
 password_hash text NOT NULL,
 department text NOT NULL CHECK(department IN ('HR','IT','Finance')),
 roles text[] NOT NULL,                      -- {admin} or {employee}
 active boolean NOT NULL DEFAULT true,
 pending boolean NOT NULL DEFAULT false,     -- signed up, waiting for the admin
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sessions (
 token_hash text PRIMARY KEY,
 user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 expires_at timestamptz NOT NULL
);

-- Documents: pending -> queued -> processing -> review -> published.
-- 'retired' means hidden while it is being deleted; 'ready' is from the first version.
CREATE TABLE IF NOT EXISTS documents (
 id uuid PRIMARY KEY,
 tenant_id text NOT NULL,
 title text NOT NULL,
 owner_sub text NOT NULL,
 allowed_groups text[] NOT NULL,             -- {hr}, {it}, {finance} or {all-staff}
 s3_key text NOT NULL UNIQUE,
 status text NOT NULL,
 current_version integer NOT NULL DEFAULT 1,
 replaces uuid,                              -- older version, deleted when this one is published
 attempts integer NOT NULL DEFAULT 0,
 processing_started_at timestamptz,
 reviewed_by text,
 warnings text NOT NULL DEFAULT '',
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS documents_acl_idx ON documents(tenant_id,status);

-- Chunk text: keyword search and the department permission re-check.
CREATE TABLE IF NOT EXISTS doc_chunks (
 id text PRIMARY KEY,
 document_id uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 tenant_id text NOT NULL,
 page integer NOT NULL,
 section text NOT NULL DEFAULT '',
 content text NOT NULL,
 tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', section || ' ' || content)) STORED
);
CREATE INDEX IF NOT EXISTS doc_chunks_tsv_idx ON doc_chunks USING gin(tsv);
CREATE INDEX IF NOT EXISTS doc_chunks_document_idx ON doc_chunks(document_id);

-- Private conversations.
CREATE TABLE IF NOT EXISTS conversations (
 id uuid PRIMARY KEY,
 tenant_id text NOT NULL,
 user_id text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS chat_messages (
 id bigserial PRIMARY KEY,
 tenant_id text NOT NULL,
 conversation_id uuid NOT NULL,
 role text NOT NULL CHECK(role IN ('user','assistant')),
 content text NOT NULL,
 source_ids text[] NOT NULL DEFAULT '{}',    -- documents used in an answer
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chat_messages_session_idx ON chat_messages(tenant_id,conversation_id,id DESC);

-- Actions waiting for confirmation, and duplicate-request protection.
CREATE TABLE IF NOT EXISTS pending_actions (
 id text PRIMARY KEY,
 tenant_id text NOT NULL,
 user_id text NOT NULL,
 conversation_id uuid NOT NULL,
 tool text NOT NULL,
 summary text NOT NULL,
 status text NOT NULL DEFAULT 'pending',
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS idempotency_keys (
 user_id text NOT NULL,
 key text NOT NULL,
 endpoint text NOT NULL,
 request_hash text NOT NULL,
 response jsonb,
 created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY (user_id, endpoint, key)
);

-- HR and helpdesk data used by the chat tools.
CREATE TABLE IF NOT EXISTS leave_balances (
 user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 year integer NOT NULL,
 leave_type text NOT NULL CHECK(leave_type IN ('annual','sick')),
 total_days integer NOT NULL,
 used_days integer NOT NULL DEFAULT 0,
 PRIMARY KEY (user_id, year, leave_type)
);
CREATE TABLE IF NOT EXISTS leave_requests (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id text NOT NULL,
 user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 leave_type text NOT NULL,
 start_date date NOT NULL,
 end_date date NOT NULL,
 days integer NOT NULL,
 status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
 decided_by uuid REFERENCES users(id) ON DELETE SET NULL,
 decided_at timestamptz,
 idempotency_key text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE (user_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS tickets (
 id bigserial PRIMARY KEY,
 tenant_id text NOT NULL,
 user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 title text NOT NULL,
 description text NOT NULL DEFAULT '',
 status text NOT NULL DEFAULT 'open',
 idempotency_key text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE (user_id, idempotency_key)
);

-- Records for the admin.
CREATE TABLE IF NOT EXISTS guardrail_events (
 id bigserial PRIMARY KEY,
 tenant_id text NOT NULL,
 user_id text NOT NULL,
 user_name text NOT NULL,
 department text NOT NULL,
 category text NOT NULL,
 message text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS guardrail_events_time ON guardrail_events(tenant_id,created_at DESC);
CREATE TABLE IF NOT EXISTS audit_events (
 id bigserial PRIMARY KEY,
 actor text NOT NULL,
 tenant_id text NOT NULL,
 action text NOT NULL,
 detail jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS audit_tenant_time ON audit_events(tenant_id,created_at DESC);
CREATE TABLE IF NOT EXISTS feedback (
 id bigserial PRIMARY KEY,
 tenant_id text NOT NULL,
 actor text NOT NULL,
 rating integer NOT NULL CHECK(rating BETWEEN -1 AND 1),
 note text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);

-- ============================================================
-- 2. Upgrades for existing databases
-- ============================================================
ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_status_check;
ALTER TABLE documents ADD CONSTRAINT documents_status_check
 CHECK(status IN ('pending','queued','processing','review','published','ready','failed','retired'));
ALTER TABLE documents ADD COLUMN IF NOT EXISTS replaces uuid;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS attempts integer NOT NULL DEFAULT 0;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS processing_started_at timestamptz;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS reviewed_by text;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS warnings text NOT NULL DEFAULT '';
ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS source_ids text[] NOT NULL DEFAULT '{}';
ALTER TABLE users ADD COLUMN IF NOT EXISTS pending boolean NOT NULL DEFAULT false;
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_manager_id_fkey;
ALTER TABLE leave_requests DROP CONSTRAINT IF EXISTS leave_requests_decided_by_fkey;
ALTER TABLE leave_requests ADD CONSTRAINT leave_requests_decided_by_fkey
 FOREIGN KEY (decided_by) REFERENCES users(id) ON DELETE SET NULL;
