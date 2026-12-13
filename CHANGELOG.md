# Changelog

All notable changes to DriveOps are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-14

First public milestone (M1). Scope: skeleton + auth + workbench + platform/shift/order CRUD + core API + tests.

### Added

- Project skeleton: FastAPI app factory, config system (TOML + env overrides), SQLite (WAL) access layer, idempotent versioned SQL migrations with fail-fast startup.
- Auth: first-run admin setup (no default password), login/logout, password change (revokes other sessions), persistent server-side sessions (hashed session ids, HttpOnly/SameSite/Secure cookies), CSRF protection for cookie-borne writes.
- Admin UI: responsive layout (sidebar / topbar / content), workbench with live-computed month figures, todos, recent shifts and quick entries; platform dictionary, shifts and orders pages with filters, sorting, pagination and drawer editing.
- Platform dictionary CRUD (name / alias / commission percent / enable / sort / remark).
- Shift CRUD: one shift per departure date, midnight-crossing duration handling, per-shift order aggregates.
- Order CRUD: duplicate detection with explicit human confirmation, settle (received-amount backfill), card reference, data-derived settled/unsettled status, soft-delete cascade with shift deletion.
- API `/api/v1`: system/health, system/version, auth (csrf/setup/login/logout/me/password), platforms, shifts, orders (+ settle); uniform envelope and error codes; upgrade endpoints present as stable 501 stubs.
- Data layer: soft delete everywhere, audit log with secrets redaction, full M1-relevant schema (users, sessions, platforms, card dictionaries, cards, shifts, orders, audit_log, api_tokens, app_settings).
- Neutral demo data seeder (`python -m driveops seed-demo`) that refuses non-empty databases.
- Docs: bilingual README (install / config / backup / upgrade architecture / metrics / API digest), AGENTS.md conventions, MIT license, optional Dockerfile, one-click `run.sh`.
- Tests (offline): migrations (idempotency, failure abort), config, money/time units, auth & CSRF, platform/shift/order CRUD, system endpoints, page rendering, workbench metric math.

### Design decisions

- Money is stored as integer minor units; Decimal at boundaries; floats never touch amounts.
- Statistics are computed live from base data (no summary tables); M1 metric definitions documented in README.
- Program directory and data directory are strictly separated; upgrade flow designed (backup → verify → swap → migrate → health check → rollback) and implemented in a later milestone.
