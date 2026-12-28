# Changelog

All notable changes to Peculium are documented in this file.

## [0.1.0] - 2026-12-28

Milestone 1: Web UI, Household Auth & Horreum-Style Docker Compose.

### Added
- `web/` Django application with responsive templates (desktop-first, usable at `360 px`), locally vendored HTMX 2 and Alpine.js 3, and compiled Tailwind CSS (zero Node.js runtime/build dependency).
- Single-use, race-safe first-run admin setup (`/setup/`), session login/logout (`/login/`, POST-only `/logout/`), and admin-only household user management (`/household/users/`) with last-active-admin protection.
- Dashboard (`/`), bank account CRUD (create, detail, rename, archive/unarchive, empty-delete), bucket CRUD, external transaction CRUD (Expense `−` / Income `+` toggle, `Decimal` EUR parsing with `.` or `,`), and atomic two-leg internal transfer CRUD (same-account and cross-account, visible in both account histories).
- Read-only `ledger.selectors` helpers (`can_delete_account`, `can_delete_bucket`, `dashboard_read_model`, `account_history_rows`, `bucket_history_rows`, `transfer_read_model`).
- Production packaging and configuration in `pyproject.toml`, env-driven `peculium/settings.py` (persisted `0600` `.secret_key`, WAL SQLite with `IMMEDIATE` transactions, WhiteNoise), `peculium/proxy.py` (`TrustedProxyMiddleware`), and unauthenticated `/health/` endpoint.
- Horreum-style non-root `Dockerfile`, `docker/entrypoint.sh`, `docker-compose.yml`, `.env.example`, and `.dockerignore`.
- Unit and integration tests for new selectors, setup/auth, household users, accounts/buckets, transactions/transfers, `/health/`, proxy headers, and `.secret_key` persistence.
