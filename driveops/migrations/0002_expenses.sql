-- 0002_expenses.sql - M2 batch 1: vehicle expense module.
--
-- Adds the expense category dictionary (user-configurable data, never
-- hard-coded categories) and the expenses table. Conventions follow
-- 0001_core.sql: money is INTEGER minor units, timestamps are UTC ISO text,
-- soft delete via deleted_at with partial unique indexes for live rows.
-- This file is FROZEN once published; schema changes go into new migrations.

-- ------------------------------------------------- expense categories ----
CREATE TABLE IF NOT EXISTS expense_categories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    enabled    INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    sort_order INTEGER NOT NULL DEFAULT 0,
    remark     TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL,
    deleted_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_expense_categories_name
    ON expense_categories(name) WHERE deleted_at IS NULL;

-- -------------------------------------------------------------- expenses ----
CREATE TABLE IF NOT EXISTS expenses (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id   INTEGER NOT NULL REFERENCES expense_categories(id),
    shift_id      INTEGER REFERENCES shifts(id),  -- optional link to a work shift
    occurred_date TEXT    NOT NULL,               -- YYYY-MM-DD, business local date
    amount_minor  INTEGER NOT NULL CHECK (amount_minor >= 0),
    note          TEXT    NOT NULL DEFAULT '',
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL,
    deleted_at    TEXT,
    CHECK (occurred_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')
);

CREATE INDEX IF NOT EXISTS ix_expenses_date ON expenses(occurred_date);
CREATE INDEX IF NOT EXISTS ix_expenses_category ON expenses(category_id);
CREATE INDEX IF NOT EXISTS ix_expenses_shift ON expenses(shift_id);
