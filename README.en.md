# DriveOps — Drive Operations Management System

DriveOps is a **self-hosted business management admin** for driving-service (designated driver) operators: query, create, edit, delete, and analyze business data from a single web UI. It is platform-agnostic by design — platforms, commission rules, card types, currency, timezone are all user-configurable dictionaries, never hard-coded.

- Stack: Python 3.11+ · FastAPI + Uvicorn (single process) · Jinja2 SSR + vanilla JS (no frontend framework, no CDN, no build chain) · SQLite (WAL)
- Current version: `0.1.0` (Milestone M1)
- License: MIT
- 完整中文文档：见 [README.md](README.md)

## Features (M1)

- **Auth**: first-run admin setup (no default password), login/logout, password change, persistent sessions.
- **Workbench**: current-month key figures (flow / received / orders / shifts / online hours / hourly rate), todos (unsettled orders), recent shifts, quick entries. No charts.
- **Platform dictionary**: full CRUD (name, alias, commission %, enable/disable, sort, remark).
- **Shifts**: CRUD with one shift per calendar date, midnight-crossing durations handled correctly.
- **Orders**: CRUD with duplicate detection + human confirmation, settle (received-amount backfill), card reference, status derived from data (unsettled = received amount missing).
- **API**: `/api/v1` — health, version, auth, platforms, shifts, orders (incl. settle). Upgrade endpoints exist as stable stubs returning 501 (architecture designed, execution ships in M2).
- **Safety**: soft delete everywhere (trash UI in M2), audit log with secrets redaction, CSRF protection, scrypt password hashing, fail-fast migrations.

Planned for M2: expenses, card management, batch shift entry, reports (monthly settlement / yearly breakdown / efficiency), trash UI, backup export/import UI, API token management, one-click online upgrade.

## Install & run

```bash
# Linux / macOS
./run.sh

# Any platform (manual)
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m driveops serve
```

Optional Docker: `docker build -t driveops . && docker run -d -p 8600:8600 -v driveops-data:/data driveops`

## Configuration

Precedence: defaults < `config.toml` < environment variables. Key variables:
`DRIVEOPS_HOST`, `DRIVEOPS_PORT`, `DRIVEOPS_DATA_DIR`, `DRIVEOPS_SECRET_KEY`, `DRIVEOPS_SESSION_HOURS`, `DRIVEOPS_COOKIE_SECURE`, `DRIVEOPS_TIMEZONE`, `DRIVEOPS_CURRENCY_*`, `DRIVEOPS_LOG_LEVEL`, `DRIVEOPS_DOCS_ENABLED`.

**Keep the data directory separate from the program directory** (e.g. `/var/lib/driveops`). Upgrades replace program files only and never touch data.

## Upgrade architecture (summary)

- Source deploys: external supervisor (systemd/supervisor) restarts after program files are swapped.
- Docker: image replacement.
- Built-in one-click upgrade (M2+): write lock → auto DB backup → fetch release → checksum verify → swap files → auto-migrate on boot → health check; automatic rollback to the previous version plus preserved backup on any failure. `GET /system/update-check`, `POST /system/upgrade`, `GET /system/upgrade/{id}` are stable endpoints already (501 until implemented).

## Backup

All state lives in `DRIVEOPS_DATA_DIR` (`driveops.db` + optional `secret.key`). Hot backup: `sqlite3 driveops.db ".backup 'backup.db'"`. Restore = stop server, replace the DB file, start again. Scheduled backups are the deployer's job (cron); the app intentionally ships no schedulers.

## Metric definitions

- Online hours = sum of shift durations (departure → arrival, midnight-aware).
- Hourly rate = month received total ÷ month online hours.
- Unsettled = orders with empty received amount.
- All statistics are computed live from base data; no summary tables, no invented metrics.

## API conventions

Envelope `{"ok": true, "data": ...}` / `{"ok": false, "error", "code"}`; auth via session cookie (with `X-CSRF-Token` header on writes) or `X-API-Token`; pagination `limit/offset` + `total`; amounts as two-decimal strings; deletions require `?confirm=true` and are always soft; dates `YYYY-MM-DD`, times `HH:MM`.

## Tests

```bash
pip install -r requirements-dev.txt
pytest   # offline-runnable: migrations, CRUD, auth/CSRF, metrics, pages
```

See [README.md](README.md) for the full Chinese documentation, and [AGENTS.md](AGENTS.md) for project conventions.
