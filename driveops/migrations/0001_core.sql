-- 0001_core.sql - initial schema for DriveOps M1.
--
-- Conventions:
-- * All money columns are INTEGER minor units (see README "precision strategy").
-- * Timestamps are UTC ISO-8601 text.
-- * Soft delete via deleted_at (NULL = alive). Partial unique indexes keep
--   uniqueness among live rows only, so a soft-deleted row can be re-created.
-- * This file is FROZEN once published; schema changes go into new migrations.

-- ---------------------------------------------------------------- users ----
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL,
    display_name  TEXT    NOT NULL DEFAULT '',
    password_hash TEXT    NOT NULL,
    is_admin      INTEGER NOT NULL DEFAULT 1 CHECK (is_admin IN (0, 1)),
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL,
    deleted_at    TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_users_username
    ON users(username) WHERE deleted_at IS NULL;

-- ------------------------------------------------------------- sessions ----
CREATE TABLE IF NOT EXISTS sessions (
    id_hash    TEXT PRIMARY KEY,          -- sha256 of the cookie value
    user_id    INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT    NOT NULL,
    expires_at TEXT    NOT NULL,
    ip         TEXT    NOT NULL DEFAULT '',
    user_agent TEXT    NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS ix_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS ix_sessions_expires ON sessions(expires_at);

-- ------------------------------------------------------------ platforms ----
CREATE TABLE IF NOT EXISTS platforms (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL,
    alias           TEXT    NOT NULL DEFAULT '',
    commission_rate TEXT    NOT NULL DEFAULT '0',  -- percent as text, e.g. '10.5'
    enabled         INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    sort_order      INTEGER NOT NULL DEFAULT 0,
    remark          TEXT    NOT NULL DEFAULT '',
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL,
    deleted_at      TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_platforms_name
    ON platforms(name) WHERE deleted_at IS NULL;

-- ---------------------------------------------------- card dictionaries ----
CREATE TABLE IF NOT EXISTS card_types (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    enabled    INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    sort_order INTEGER NOT NULL DEFAULT 0,
    remark     TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL,
    deleted_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_card_types_name
    ON card_types(name) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS discount_tiers (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    rate       TEXT    NOT NULL DEFAULT '1',     -- fraction as text, e.g. '0.90'
    enabled    INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    sort_order INTEGER NOT NULL DEFAULT 0,
    remark     TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL,
    deleted_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_discount_tiers_name
    ON discount_tiers(name) WHERE deleted_at IS NULL;

-- ---------------------------------------------------------------- cards ----
CREATE TABLE IF NOT EXISTS cards (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    platform_id      INTEGER NOT NULL REFERENCES platforms(id),
    card_type_id     INTEGER REFERENCES card_types(id),
    discount_tier_id INTEGER REFERENCES discount_tiers(id),
    purchased_date   TEXT    NOT NULL,
    expires_date     TEXT    NOT NULL,
    cost_minor       INTEGER NOT NULL DEFAULT 0 CHECK (cost_minor >= 0),
    usage_limit      INTEGER,
    note             TEXT    NOT NULL DEFAULT '',
    created_at       TEXT    NOT NULL,
    updated_at       TEXT    NOT NULL,
    deleted_at       TEXT,
    CHECK (expires_date >= purchased_date)
);

CREATE INDEX IF NOT EXISTS ix_cards_platform ON cards(platform_id);
CREATE INDEX IF NOT EXISTS ix_cards_expires ON cards(expires_date);

-- --------------------------------------------------------------- shifts ----
CREATE TABLE IF NOT EXISTS shifts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    work_date  TEXT NOT NULL,               -- departure date YYYY-MM-DD
    start_time TEXT NOT NULL,               -- HH:MM
    end_time   TEXT NOT NULL,               -- HH:MM; <= start means next day
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT,
    CHECK (work_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    CHECK (start_time GLOB '[0-9][0-9]:[0-9][0-9]'),
    CHECK (end_time   GLOB '[0-9][0-9]:[0-9][0-9]')
);

-- One shift per calendar date among live rows.
CREATE UNIQUE INDEX IF NOT EXISTS ux_shifts_work_date
    ON shifts(work_date) WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS ix_shifts_date_range ON shifts(work_date);

-- --------------------------------------------------------------- orders ----
CREATE TABLE IF NOT EXISTS orders (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_id       INTEGER NOT NULL REFERENCES shifts(id),
    platform_id    INTEGER NOT NULL REFERENCES platforms(id),
    card_id        INTEGER REFERENCES cards(id),
    accepted_time  TEXT NOT NULL,           -- HH:MM, inside the shift window
    completed_time TEXT,                    -- HH:MM, optional
    amount_minor   INTEGER NOT NULL CHECK (amount_minor >= 0),
    received_minor INTEGER CHECK (received_minor IS NULL OR received_minor >= 0),
    note           TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    deleted_at     TEXT,
    CHECK (accepted_time GLOB '[0-9][0-9]:[0-9][0-9]'),
    CHECK (completed_time IS NULL OR completed_time GLOB '[0-9][0-9]:[0-9][0-9]')
);

CREATE INDEX IF NOT EXISTS ix_orders_shift ON orders(shift_id);
CREATE INDEX IF NOT EXISTS ix_orders_platform ON orders(platform_id);
CREATE INDEX IF NOT EXISTS ix_orders_card ON orders(card_id);
CREATE INDEX IF NOT EXISTS ix_orders_received ON orders(received_minor);

-- ------------------------------------------------------------ audit log ----
CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL,
    user_id     INTEGER,
    username    TEXT NOT NULL DEFAULT '',
    action      TEXT NOT NULL,
    entity_type TEXT NOT NULL DEFAULT '',
    entity_id   TEXT NOT NULL DEFAULT '',
    before_json TEXT,
    after_json  TEXT,
    ip          TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS ix_audit_created ON audit_log(created_at);
CREATE INDEX IF NOT EXISTS ix_audit_action ON audit_log(action);

-- ------------------------------------------------------------ api tokens ----
CREATE TABLE IF NOT EXISTS api_tokens (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    token_hash   TEXT NOT NULL UNIQUE,      -- sha256; plaintext never stored
    prefix       TEXT NOT NULL DEFAULT '',  -- display hint only
    created_at   TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at   TEXT,
    deleted_at   TEXT
);

CREATE INDEX IF NOT EXISTS ix_tokens_hash ON api_tokens(token_hash);
