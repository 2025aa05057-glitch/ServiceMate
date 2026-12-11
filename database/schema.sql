-- ServiceMate schema. SYNTHETIC data only (see database/seed.py).
PRAGMA foreign_keys = ON;

-- ---------- business data ----------
CREATE TABLE IF NOT EXISTS service_areas (
    area_name TEXT PRIMARY KEY,
    aliases   TEXT                         -- comma-separated spellings, incl. Hinglish
);

CREATE TABLE IF NOT EXISTS customers (
    customer_id   TEXT PRIMARY KEY,
    customer_name TEXT NOT NULL,
    phone         TEXT,
    service_area  TEXT NOT NULL REFERENCES service_areas(area_name),
    meter_id      TEXT NOT NULL UNIQUE,
    account_type  TEXT NOT NULL DEFAULT 'domestic'
);

CREATE TABLE IF NOT EXISTS bills (
    bill_id        TEXT PRIMARY KEY,
    customer_id    TEXT NOT NULL REFERENCES customers(customer_id),
    billing_month  TEXT NOT NULL,          -- YYYY-MM
    units_consumed REAL NOT NULL,
    amount         REAL NOT NULL,
    due_date       TEXT NOT NULL,          -- YYYY-MM-DD
    status         TEXT NOT NULL CHECK (status IN ('paid', 'unpaid')),
    UNIQUE (customer_id, billing_month)
);

CREATE TABLE IF NOT EXISTS outages (
    outage_id         TEXT PRIMARY KEY,
    service_area      TEXT NOT NULL REFERENCES service_areas(area_name),
    outage_type       TEXT NOT NULL CHECK (outage_type IN ('unplanned', 'planned')),
    start_time        TEXT NOT NULL,       -- YYYY-MM-DD HH:MM
    estimated_restore TEXT,
    reason            TEXT
);

CREATE TABLE IF NOT EXISTS meter_readings (
    reading_id      TEXT PRIMARY KEY,
    customer_id     TEXT NOT NULL REFERENCES customers(customer_id),
    meter_id        TEXT NOT NULL,
    reading_value   REAL NOT NULL,
    reading_date    TEXT NOT NULL,
    submitted_at    TEXT NOT NULL,
    source          TEXT NOT NULL DEFAULT 'seed',
    idempotency_key TEXT UNIQUE            -- blocks duplicate inserts of the same confirmed action
);

CREATE TABLE IF NOT EXISTS complaints (
    complaint_id    TEXT PRIMARY KEY,
    customer_id     TEXT NOT NULL REFERENCES customers(customer_id),
    service_area    TEXT NOT NULL,
    description     TEXT NOT NULL,
    created_on      TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'open',
    linked_outage   TEXT,
    idempotency_key TEXT UNIQUE
);

-- ---------- agent data ----------
-- A data-changing tool call never writes directly: it creates a pending action that
-- is executed only after the customer confirms.
CREATE TABLE IF NOT EXISTS pending_actions (
    action_id       TEXT PRIMARY KEY,
    customer_id     TEXT NOT NULL,
    session_id      TEXT NOT NULL,
    tool_name       TEXT NOT NULL,
    args_json       TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('awaiting_confirmation', 'executed', 'cancelled', 'failed')),
    created_at      TEXT NOT NULL,
    resolved_at     TEXT,
    result_json     TEXT
);
CREATE INDEX IF NOT EXISTS idx_pending_key ON pending_actions (customer_id, idempotency_key);

CREATE TABLE IF NOT EXISTS sessions (
    session_id   TEXT PRIMARY KEY,
    customer_id  TEXT NOT NULL,
    session_date TEXT NOT NULL,            -- simulated business date of the session
    started_at   TEXT NOT NULL,
    ended_at     TEXT
);

-- Conversation state lives outside the LLM so a restarted program can continue.
CREATE TABLE IF NOT EXISTS conversation_state (
    session_id  TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    state_json  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    message_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    role        TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content     TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages (session_id, message_id);

-- Long-term semantic memory: one row per fact; an update replaces the value.
CREATE TABLE IF NOT EXISTS customer_memory (
    memory_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id       TEXT NOT NULL,
    memory_key        TEXT NOT NULL,
    memory_value      TEXT NOT NULL,
    memory_type       TEXT NOT NULL DEFAULT 'preference',
    importance        REAL NOT NULL DEFAULT 0.6,
    consent_given     INTEGER NOT NULL DEFAULT 0 CHECK (consent_given = 1),
    superseded_values TEXT NOT NULL DEFAULT '[]', -- only so that "forget" can erase old copies too
    source_session    TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,              -- session date of the last change
    UNIQUE (customer_id, memory_key)
);

-- Long-term episodic memory: important past events (actions that were executed).
CREATE TABLE IF NOT EXISTS episodic_events (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id TEXT NOT NULL,
    session_id  TEXT,
    event_date  TEXT NOT NULL,
    event_type  TEXT NOT NULL,
    summary     TEXT NOT NULL,
    importance  REAL NOT NULL DEFAULT 0.7,
    created_at  TEXT NOT NULL
);
