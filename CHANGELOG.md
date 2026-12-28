# Changelog

All notable changes to Peculium are documented in this file.

## [0.2.0] - 2026-12-28

Milestone 2: Actual Bank Balance Snapshots & Gap Reconciliation.

### Added
- `ledger.services.book_balance_gap_adjustment` (with same-account bucket, snapshot-existence, nonzero-gap, and stale-`expected_gap` guards) and `ledger.services.revert_to_bank_balance_snapshot` (creates a new UTC snapshot without mutating the ledger).
- `ledger.selectors.account_snapshot_history` (newest-first with `is_latest`, `previous_actual_balance`, and `delta_from_previous`), `latest_snapshot` on `account_read_model`, and single-query `latest_snapshot` / `actual_balance` / `gap` fields on `dashboard_read_model` for active and archived accounts.
- `ActualBankBalanceSnapshot` validation (amount precision/finiteness allowing zero and negative, EUR currency, and account currency match) in `ledger.invariants.find_invariant_violations` (`audit_invariants`).
- `EuroAmountField` `allow_zero`/`allow_negative` flags, `BankBalanceSnapshotForm`, and `GapAdjustmentForm` in `web/forms.py`.
- Snapshot and reconciliation routes/views (`/accounts/<pk>/snapshots/`, `/accounts/<pk>/snapshots/new/`, `/accounts/<account_pk>/snapshots/<snapshot_pk>/delete/`, `/accounts/<account_pk>/snapshots/<snapshot_pk>/revert/`, `/accounts/<pk>/adjust-gap/`), scoped to the owning account and protected by login and POST-only mutations.
- Side-by-side **Calculated / Actual / Gap** displays on the dashboard and account detail pages, inline **Book Adjustment** panel when a nonzero gap exists, `snapshot_form.html`, `account_snapshots.html`, and matching light/dark CSS classes in `web/static/css/peculium.css`.
- Ledger unit tests and web integration tests covering snapshot creation, negative/zero balances, non-mutation of ledger totals, rollback/revert, cross-account isolation, stale/zero gap rejection, and invariant audits.

### Changed
- Removed Tailwind CSS (`web/static_src/input.css`) in favor of a single hand-written stylesheet (`web/static/css/peculium.css`) using CSS custom properties (`:root`) and `@media (prefers-color-scheme: dark)` with semantic classes across all `web/` templates (zero external build toolchains).
- Added `x-cloak` on the Alpine.js mobile navigation menu and icon toggle in `web/templates/web/base.html` to prevent initial flash.
- Aligned packaging and container setup with Horreum: `setuptools>=75`, `requires-python = ">=3.15"`, removed `uv.lock`, and pinned Dockerfile base image to `python:3.15.3-slim` (keeping `GUNICORN_WORKERS=1` for SQLite single-writer safety).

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
