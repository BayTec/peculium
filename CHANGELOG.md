# Changelog

All notable changes to Peculium are documented in this file.

## [1.0.1] - 2026-12-30

### Fixed
- Fixed SQLite IEEE-754 floating-point drift in SQL `Sum("amount")` balance and total aggregations (which could yield tiny negative decimals such as `-6.39E-14` for exact-zero buckets, triggering false negative-balance warnings/styling and `"-0.00"` exports) by summing Django's quantized `Decimal` column values in Python across `ledger/selectors.py`, `ledger/insights.py`, and `ledger/exports.py`.
- Added defensive zero-sign normalization in `ledger/exports.py`'s `_format_decimal()`.
- Added regression tests covering float-cancelling zero balances across `ledger/tests/test_balances.py`, `ledger/tests/test_insights.py`, `ledger/tests/test_exports.py`, and `web/tests/test_accounts_and_buckets.py`.

### Changed
- Bumped package version to `1.0.1` in `pyproject.toml`, updated `_PWA_SW_REVISION` (`v1-0-1`) and version fallbacks in `web/views.py` and `ledger/exports.py`, and updated docs (`README.md`, `docs/SPEC.md`, `docs/ROADMAP.md`, `docs/DEPLOYMENT.md`, `AGENTS.md`).

## [1.0.0] - 2026-12-29

Milestone 6: Backups, Exports, CI & Public Repo Prep — **First stable v1 release**.

### Added
- Consistency-safe SQLite online backup and restore module (`ledger/backups.py`) using `sqlite3.Connection.backup()`, atomic `0600` temp-file replacement, `PRAGMA integrity_check` and core table checks, retention pruning (`--retain`), pre-restore safety backups, and stale `-wal`/`-shm` sidecar cleanup.
- Management commands `python manage.py backup_db` and `python manage.py restore_db` (with `--force` overwrite guard and automatic post-restore `audit_invariants`).
- Read-only portable exports module (`ledger/exports.py`) preserving exact 2-decimal EUR strings (zero floats), transfer links/counterparties, archived accounts/buckets, snapshots, templates (including variable-amount templates), recurring rules/occurrences, and ISO-8601 UTC (`Z`) timestamps while excluding password hashes, emails, sessions, and secret keys.
- Authenticated export routes (`GET /exports/json/`, `GET /exports/csv/?dataset=entries|snapshots|bundle` `.zip`) with `Cache-Control: no-store`, and admin-only CSRF-protected `POST /settings/backup/download/` streaming a verified SQLite backup with guaranteed temp-file cleanup.
- **Data export & backups** section in `web/templates/web/settings.html` (with minimal `.export-actions` and `.section-divider` styles in `web/static/css/peculium.css`).
- GitHub Actions CI workflow (`.github/workflows/ci.yml`) running `check`, `makemigrations --check --dry-run`, full test suite, `audit_invariants`, CLI backup/restore round-trip, and Docker Compose smoke + spoofed-header + fresh-volume restore tests.
- Public repository documentation: MIT `LICENSE` (`Copyright (c) 2026 Felix Bay`), `SECURITY.md`, and `docs/DEPLOYMENT.md` (reverse proxy examples for Caddy/Nginx/Traefik, scheduled backups, host-side encryption with `age`/`gpg`/`restic`, fresh-volume restore runbook, and upgrade steps).
- Tests in `ledger/tests/test_backups.py`, `ledger/tests/test_exports.py`, `web/tests/test_exports_and_backups.py`, and expanded `TrustedProxyMiddleware` tests (empty allowlist, IPv4/IPv6 CIDR, client-level spoofed-header tests) in `web/tests/test_security_and_health.py`.

### Changed
- Bumped package version to `1.0.0` in `pyproject.toml`, updated `_PWA_SW_REVISION` (`v1-0-0`) and `_pwa_version()` fallback in `web/views.py`.
- Updated `README.md`, `docs/SPEC.md`, `docs/ROADMAP.md`, and `AGENTS.md` to reflect `1.0.0`.
- Hardened `.gitignore` and `.dockerignore` to exclude `*.sqlite3`, `*.sqlite3-wal`, `*.sqlite3-shm`, and `backups/`.

## [0.5.0] - 2026-12-29

Milestone 5: Installable PWA & Mobile Polish.

### Added
- Local PWA icons under `web/static/icons/` (`icon.svg`, `icon-192.png`, `icon-512.png`, `icon-maskable-512.png`, `apple-touch-icon.png`) and standalone non-financial offline page `web/static/pwa/offline.html`.
- Public root-scope `GET /manifest.webmanifest` (`application/manifest+json; charset=utf-8`, `Cache-Control: no-cache`, same-origin `id`/`start_url`/`scope: "/"`, `standalone` display, local icons, and shortcuts for `/quick/`, `/quick/?tab=transfer`, and `/quick/?tab=templates`) resolving hashed WhiteNoise URLs via `static()`.
- Versioned `GET /sw.js` (`Service-Worker-Allowed: /`, `Cache-Control: no-cache`) precaching only `/static/` assets, cleaning stale caches on activate, ignoring non-`GET`/cross-origin requests, never caching navigation HTML responses, and falling back to static `pwa/offline.html` when offline.
- Deferred `web/static/js/pwa.js` registering `/sw.js`, handling `beforeinstallprompt` / `appinstalled` / standalone status on `/settings/` and mobile drawer, and toggling a live offline banner.
- Read-only `ledger.selectors.recent_external_labels` powering `<datalist id="recent-labels">` autocomplete on `/quick/` and external transaction forms.
- Fast `/quick/` routine booking flow (`web/templates/web/quick_entry.html`) with Expense/Income, Transfer (with 1-tap bucket swap), and Templates launch tabs, large decimal amount input first, collapsible Date/Note details, and `Save & add another`.
- Active-route navigation tracking (`active_nav`) in `web/context_processors.py`, sticky topbar with `+ Quick`, fixed `< 768px` mobile bottom navigation bar with safe-area insets, and PWA installation status card on `web/templates/web/settings.html`.
- Tests in `web/tests/test_pwa_and_mobile.py` (including PNG signature/IHDR dimension checks, `CompressedManifestStaticFilesStorage` verification, and trusted HTTPS proxy tests) and selector tests in `ledger/tests/test_selectors.py`.

### Changed
- Added `next` safe-redirect support to `template_run_view` and `web/templates/web/template_run.html`.
- Polished `web/static/css/peculium.css`: removed duplicate `.card-padded` rule, added safe-area inset handling and `overscroll-behavior-y: contain`, prevented iOS Safari input zoom with 16px form controls on `< 640px`, enforced `>= 44px` mobile touch targets, tightened `< 640px` table/card padding, and refined desktop topbar spacing.

## [0.4.0] - 2026-12-29

Milestone 4: Budget Insights, Trends & Search.

### Added
- `LedgerEntry` index on `date` (`ledger_entry_date_idx`) in `ledger/models.py` and migration `0004_ledgerentry_ledger_entry_date_idx.py`.
- Read-only `ledger/insights.py` with UTC calendar period resolution (`month`, `last_3m`, `last_6m`, `last_12m`, `ytd`, `custom`), `period_summary` (external income, external spending, net savings/shortfall, savings rate, period-over-period deltas, per-bucket breakdown including archived accounts/buckets and excluding internal transfers), `monthly_cashflow_trend`, `bucket_trend` (including transfers in closing balances), and transfer-deduplicated `search_ledger_entries` (composable text, account, bucket, type, date range, user, and archive-scope filters with full-match summary totals and directional `amount_mode`).
- `ledger.selectors.archive_read_model` returning archived bank accounts and archived buckets with balances, snapshot gaps, negative-balance warnings, activity counts, and `can_delete`.
- Pure-Python `Decimal` inline SVG chart builders (`web/charts.py`) and accessible template partials (`chart_cashflow.html`, `chart_bucket_spending.html`, `chart_bucket_balance.html`) styled with light/dark CSS custom properties and zero JS charting libraries.
- `InsightsFilterForm` and `TransactionSearchForm` in `web/forms.py`.
- Routes, views, and templates for `/insights/`, `/transactions/` (with HTMX partial swap via `web/templates/web/partials/transaction_search_results.html` and pagination preserving query parameters), `/archive/`, and spending/balance trend charts (6m/12m toggle) on `/buckets/<pk>/`.
- Navigation links (`Insights`, `History`, `Archive`) in `web/templates/web/base.html`, quick links in `dashboard.html` and `account_detail.html`, and responsive light/dark styles in `web/static/css/peculium.css`.
- Safe `next` redirect support on `account_unarchive_view`, `account_delete_view`, `bucket_unarchive_view`, and `bucket_delete_view` so `/archive/` actions return cleanly to `/archive/`.
- Tests: `ledger/tests/test_insights.py`, `ledger/tests/test_search.py`, `web/tests/test_charts.py`, and `web/tests/test_insights_and_search.py`.

## [0.3.0] - 2026-12-29

Milestone 3: Recurring Transactions & On-Demand Templates.

### Added
- `TransactionTemplate`, `RecurringRule`, and `RecurringOccurrence` models (with Django `CheckConstraint`s and `UniqueConstraint(rule, scheduled_date)` idempotency guard) in `ledger/models.py` and migrations `0002_recurringrule_recurringoccurrence_and_more.py` + `0003_remove_transactiontemplate_template_amount_nonzero_and_more.py` (with `direction` backfill for existing external templates).
- Optional default amounts on on-demand templates (`TransactionTemplate.amount` nullable + persisted `direction` for external templates), showing `Variable` in `/templates/` and requiring an amount when running the template.
- Pure UTC calendar recurrence module `ledger/recurrence.py` supporting daily, weekly, monthly day options (`anchor` month-end `Jan 31 -> Feb 28/29 -> Mar 31`, `first` day of month, `last` day of month), anchored leap-day (`Feb 29 -> Feb 28 -> Feb 29`), `end_date`, `iter_due_dates`, O(1) `is_scheduled_date`, and `first_occurrence_on_or_after`.
- Template and recurring rule validations, services (`create/update/delete/execute_template`, `create/update/pause/resume/delete_recurring_rule`, shared savepoint-guarded idempotent `post_recurring_occurrence` / `skip_recurring_occurrence`, and chronological catch-up `run_due_automatic_rules`), selectors (`list_templates`, `due_manual_occurrences`, `due_manual_count`, `list_recurring_rules`, `recurring_rule_detail`), and bucket/account delete guards protecting referenced buckets.
- Extended `ledger.invariants.find_invariant_violations` (`audit_invariants`) to validate `TransactionTemplate`, `RecurringRule`, and `RecurringOccurrence`.
- `python manage.py run_recurring_scheduler` management command (`--as-of YYYY-MM-DD`, `--quiet`) and optional POSIX background scheduler loop in `docker/entrypoint.sh` (`RECURRING_SCHEDULER_ENABLED=true`, `RECURRING_SCHEDULER_INTERVAL_SECONDS=300`) with `TERM`/`INT` cleanup, exposed in `docker-compose.yml` and `.env.example`.
- Presentation-only display timezone rendering (`web/templatetags/display_time.py`, `web/context_processors.py`, `/settings/` page with `DisplayTimezoneForm`) updating aware timestamps across dashboard, account, snapshot, and form views while keeping storage and scheduling strictly UTC.
- Web routes, forms, views, templates, and light/dark CSS helpers for `/templates/` (create/edit/delete/run with tweaks) and `/recurring/` (manual due list with Post/Skip, rule CRUD with future-only edits, pause/resume/delete, history), plus dashboard due-item banner and nav badge.
- Ledger and web test suites: `ledger/tests/test_recurrence.py`, `ledger/tests/test_templates.py`, `ledger/tests/test_recurring.py`, `web/tests/test_templates_and_recurring.py`, and `web/tests/test_settings_timezone.py`.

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
