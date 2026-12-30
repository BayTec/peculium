# Peculium Specification

Status: **`1.0.1` (Milestone 6 complete)**. All v1 milestones are implemented and verified: the `ledger/` domain core (including insights, trends, transfer-deduplicated search, recent label suggestions, consistency-safe SQLite online backup/restore, and JSON/CSV/ZIP exports), `web/` UI, household auth, snapshots/reconciliation, templates, UTC recurring rules, display-timezone UI, archive view, installable PWA, mobile/desktop polish, Horreum-style Docker Compose deployment, GitHub Actions CI, and public repo documentation. See [ROADMAP.md](ROADMAP.md) for release history and unscheduled backlog.

## 1. Household, Accounts & Buckets

- **Household multi-user (v1):** One instance represents one shared household. First-run hosted setup creates the first admin user, who can add and manage household users. All household users share access to the household's accounts, buckets, and entries in v1. Per-user account/bucket permissions and rules are deferred to the unscheduled backlog.
- **Accounts and buckets:** Users manage multiple `BankAccount` records and user-created virtual budget `Bucket` records. Every bucket belongs to exactly one `BankAccount`. There is **no** forced/protected `Unallocated/Available` bucket.
- **Lifecycle:** Accounts and buckets can be renamed and archived at any time. Empty accounts and buckets (with no entries; and no snapshots for accounts) can be deleted; accounts and buckets with history are archived instead so historical entries and balances stay intact.

## 2. Money & Balances

- **Currency and precision:** v1 is **EUR only**, using `Decimal` end to end with exactly **two decimal places** (`decimal_places=2`, `max_digits=19`). Never use floats. Service and form boundaries validate/normalize EUR and reject unsupported currencies and amounts with more than two decimal places (display example: `54,44€`).
- **Derived balances:**
  - `bucket_balance(bucket)` = sum of signed entries in that bucket.
  - `calculated_balance(account)` = sum of all bucket balances in that account (including archived buckets).
  - `system_total(currency)` = currency-scoped sum of all entries (no raw cross-currency totals).
- **Negative balances:** Overspending and overdrafts are allowed for both external entries and transfers. Bucket and account read models/UI must show clear negative-balance warnings rather than rejecting solely for negative results.

## 3. Signed Entries & Transfers

- **Single signed model:** Every financial movement is a nonzero signed entry (`+` incoming, `-` outgoing).
- **External transactions:** Represent money entering or leaving the system (e.g., salary `+`, groceries `-`). Each carries a simple `label` (e.g., `"Income"`, `"Groceries"`), `date`, optional `note`, and `created_by` / `updated_by` / `updated_at` metadata. Only external transactions change `system_total`.
- **Internal transfers:** Atomic two-leg movements (`-X` from source bucket, `+X` to destination bucket) sharing a `transfer_group`, with blank `label`.
  - Works between distinct buckets in the same account (account `calculated_balance` is implicitly unchanged) or between buckets in two different same-currency accounts (`calculated_balance` moves between accounts).
  - Always preserves `system_total`.
  - Cross-account transfers appear as linked actual cash transactions in **both** account histories with clear source/destination account and bucket labels.
  - Cross-currency transfers are blocked in v1 (no FX conversion).

## 4. Editing & Deletion

- Practical household budgeting workflow: **no** heavy change-request or mandatory reversal workflow.
- Transactions and transfers can be **edited or deleted directly**.
- Editing or deleting an internal transfer always updates or removes **both legs atomically** so balances can never drift out of sync.
- Entries track `created_by`, `updated_by`, and `updated_at`.

## 5. Actual Bank Balance Snapshots & Gap Reconciliation

- Users record real bank balances as timestamped `ActualBankBalanceSnapshot` entries per account (with optional `note` and `created_by`).
- Dashboard and account views display **Actual vs. Calculated** side by side along with the **Gap** (`actual - calculated`).
- Saving a snapshot **never** mutates the ledger automatically.
- Users can inspect the full snapshot change history per account and **roll back / revert** mistaken snapshots.
- An optional one-click **"Book Adjustment"** helper lets the user explicitly post a signed external adjustment entry into a chosen bucket to close a gap.

## 6. Recurring Transactions & On-Demand Templates

- **On-demand templates:** Reusable templates for both external transactions (e.g., routine groceries) and internal bucket-to-bucket transfers. Default amount is **optional** (variable-amount templates leave `amount` blank while preserving external direction `expense`/`income`, and require an amount when run). Execute anytime with optional tweaks before booking; templates never post on their own.
- **Scheduled recurring rules:** Support **both** external transactions (e.g., monthly salary `+`, fixed bills `-`) and internal bucket-to-bucket transfers (e.g., monthly transfer into a cost-of-living bucket).
  - **Per-rule posting mode:**
    - **Manual:** appears on a due list with explicit **Post** or **Skip** actions.
    - **Automatic:** posted by a background UTC scheduler through the **same idempotent posting service**.
  - **Recurrence rules (UTC):**
    - Frequencies: **daily**, **weekly**, **monthly**, and **yearly**.
    - **Monthly day options:** **same day as start date** (`Jan 31 -> Feb 28 (or 29) -> Mar 31`, anchored to the original intended day, no drift), **first day of month** (always the `1st`), or **last day of month** (always the `28th/29th/30th/31st`).
    - **Yearly leap-day anchor:** `Feb 29 -> Feb 28` in non-leap years `-> Feb 29` in leap years.
    - **Skip:** posts nothing and does not stop future occurrences.
    - **Edits:** editing a rule affects future occurrences only; already-posted entries remain unchanged.
  - Both Manual and Automatic posting enforce uniqueness/idempotency via a database `UniqueConstraint(rule, scheduled_date)` inside `@transaction.atomic` + nested savepoint `IntegrityError` handling.
  - **Finalized scheduler policy (`0.3.0`):**
    - **Technology:** Management command `python manage.py run_recurring_scheduler` (single pass, supports `--as-of YYYY-MM-DD` and `--quiet`) invoked by a lightweight POSIX background shell loop in `docker/entrypoint.sh` with clean `TERM`/`INT` forwarding (no Celery, Redis, or cron daemon).
    - **Interval & toggle:** Default `300` seconds (5 minutes) via `RECURRING_SCHEDULER_INTERVAL_SECONDS`, toggleable via `RECURRING_SCHEDULER_ENABLED=true`.
    - **Time-of-day (UTC):** Occurrences become due at **`00:00 UTC`** on their `scheduled_date`.
    - **Missed-run policy:** **Full chronological catch-up** per missed occurrence through the same idempotent posting service (never dropped or lumped).

## 7. Budget Monitoring & Insights

- Buckets are used to monitor spending, spot changes in behavior and costs over time, and see whether the household budget matches income, runs short, or leaves room for savings.
- Period summaries compare total external income, total external spending, and net savings/shortfall, alongside per-bucket trends and searchable transaction history.

## 8. Timezones

- All storage, calculations, recurrence/due checks, scheduling, and execution use **UTC (`UTC+00:00`)** with timezone-aware datetimes.
- A settings preference selects a **display timezone** used strictly for UI presentation; it never alters stored instants, recurrence schedules, or financial values.

## 9. Architecture, Stack, Build & Deployment

- **Stack:** Python `>=3.15`, Django `6.1`, SQLite, Django Templates, HTMX 2, Alpine.js, single hand-written stylesheet (`peculium.css`) using CSS custom properties and `@media (prefers-color-scheme: dark)` (zero external build toolchains: no Tailwind, no PostCSS, no Node.js/npm, no bundler).
- **Modular monolith:**
  - `peculium/` — Django project settings, URLs, WSGI/ASGI.
  - `ledger/` — Financial models, validations, services, selectors, timezones, and `audit_invariants`.
  - `web/` — HTTP forms, views, templates, and locally served static assets. Financial rules and calculations stay in `ledger/`, never in views, templates, or Alpine.js.
- **Horreum-style build & Docker Compose:**
  - **Base image:** `python:3.15.3-slim`, non-root user `peculium` (UID/GID `1000`), `WORKDIR /app`, `PECULIUM_DATA_DIR=/data` on named volume `peculium_data:/data`.
  - **Packaging:** Standard `pyproject.toml` with `setuptools>=75` (`setuptools.build_meta`) and runtime dependencies `Django`, `gunicorn`, `whitenoise`, and `tzdata`; installed via `pip install --no-cache-dir .` (no lockfile required).
  - **Static assets (zero external build toolchains):**
    - Vendor pinned `static/vendor/htmx.min.js` and `static/vendor/alpine.min.js` locally.
    - Maintain a single hand-written stylesheet `static/css/peculium.css` using CSS custom properties (`:root`) and `@media (prefers-color-scheme: dark)` (no Tailwind, no PostCSS, no Node.js/npm, no bundler).
    - Run `collectstatic --noinput` during `docker build` using `SECRET_KEY=build-only-placeholder` and temporary `PECULIUM_DATA_DIR=/tmp/peculium-build`, then remove `/tmp/peculium-build`.
    - Serve static assets with **WhiteNoise** (`whitenoise.storage.CompressedManifestStaticFilesStorage` in production, `StaticFilesStorage` in `DEBUG`/`TESTING`).
  - **Charts & icons:** Server-rendered inline SVGs (no JS charting library) when insights and PWA arrive in Milestones 4–5.
  - **Persisted `SECRET_KEY`:** If `SECRET_KEY` env var is unset, auto-generate with `get_random_secret_key()` and persist to `/data/.secret_key` (`0600`).
  - **SQLite:** Stored at `/data/db.sqlite3` with WAL mode and `timeout: 20`; single SQLite writer/replica in deployment.
  - **Entrypoint (`docker/entrypoint.sh`):** Runs `python manage.py migrate --noinput`, an optional lightweight background shell loop for periodic tasks in Milestone 3+ (no Celery/Redis/cron daemon), and `exec gunicorn peculium.wsgi:application --bind "0.0.0.0:${PORT:-8000}" --workers "${GUNICORN_WORKERS:-1}" --threads "${GUNICORN_THREADS:-4}" --access-logfile - --error-logfile -`.
  - **Healthcheck:** Built-in Dockerfile `HEALTHCHECK` hitting `http://127.0.0.1:8000/health/` via `python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/', timeout=3)"` (no `curl` required).
  - **Compose & config files:** `docker-compose.yml`, `.env.example`, and `.dockerignore` exposing `PECULIUM_PORT`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `USE_X_FORWARDED_HOST` + trusted reverse-proxy allowlist, optional `SECRET_KEY`, `DEBUG`, and `TZ`.
- **Auth & security:**
  - Browser-based, single-use, race-safe first-run admin setup; login required for all financial pages and mutations.
  - Explicit `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, secure session/CSRF cookies, and optional HTTPS redirect/HSTS.
  - Configurable trusted reverse proxy allowlist and proxy-header settings; never blindly trust arbitrary `X-Forwarded-*` headers.
  - No secrets, real databases, backups, or financial payloads in git, images, or logs.
- **UI & PWA (`0.5.0`):** Desktop-first, usable down to `360 px` phone width, with a sticky topbar, active-route highlighting, mobile bottom navigation bar (`< 768px`), and fast `/quick/` routine booking flow (Expense/Income, Transfer with bucket swap, and Templates launch). Installable PWA served from root scope: `/manifest.webmanifest` (`id`/`start_url`/`scope: "/"`, `display: "standalone"`, local `192`/`512`/maskable PNGs + `apple-touch-icon.png` + `icon.svg`, shortcuts), versioned `/sw.js` (`Service-Worker-Allowed: /`, `Cache-Control: no-cache`, static `/static/` assets only — authenticated financial HTML is never cached and non-`GET` mutations are never queued offline), static `pwa/offline.html` fallback, and `web/static/js/pwa.js` install/offline UI hooks.

## 10. Backups & Data Exports (`1.0.0`)

- **Consistency-safe SQLite online backups (`ledger/backups.py`):**
  - Uses SQLite's Online Backup API (`sqlite3.Connection.backup()`) so live WAL-mode databases are backed up safely without stopping Gunicorn or tearing `-wal`/`-shm` sidecars.
  - Writes atomically via temp file + `os.replace()` with `0600` permissions, validates with `PRAGMA integrity_check` and required core table checks, and supports retention pruning (`--retain N`).
  - CLI commands: `python manage.py backup_db` and `python manage.py restore_db` (with `--force` overwrite guard, pre-restore safety backup, stale `-wal`/`-shm` cleanup, and automatic post-restore `audit_invariants`).
  - Web download: `POST /settings/backup/download/` (`@household_admin_required`, CSRF-protected, `Cache-Control: no-store`, temporary file cleaned up on stream completion). Restricted to admins because raw SQLite files include user password hashes and sessions.
  - Off-site encryption is handled on the host (`age`, `gpg`, or `restic`); see [DEPLOYMENT.md](DEPLOYMENT.md).
- **Portable authenticated exports (`ledger/exports.py`):**
  - `GET /exports/json/` (`schema_version: 1`, `Cache-Control: no-store`): full household snapshot covering accounts, buckets, entries (preserving `transfer_group` links), snapshots, templates (including variable-amount templates), recurring rules, recurring occurrences, and `system_total`.
  - `GET /exports/csv/?dataset=entries|snapshots|bundle` (`Cache-Control: no-store`): UTF-8 CSVs for entries (with transfer counterparty columns), snapshots, or a stdlib `.zip` bundle containing all seven CSV datasets (`accounts`, `buckets`, `entries`, `snapshots`, `templates`, `recurring_rules`, `recurring_occurrences`).
  - All monetary values are serialized as exact 2-decimal EUR strings (never floats); all timestamps are ISO-8601 UTC (`Z`) regardless of display timezone. Archived accounts and buckets are included. Password hashes, emails, sessions, and secret keys are excluded.

## 11. Known SQLite & ORM Boundaries

- **Transfer-group integrity:** Balanced two-leg completeness is enforced by services and detected by `audit_invariants`, not purely by SQLite constraints. Direct ORM writes can bypass group-level rules.
- **SQLite numeric rounding:** Direct ORM writes to SQLite can round values like `Decimal("1.001")` to `1.00`; service and form validation is authoritative.
- **SQLite `SUM()` floating-point drift:** SQLite executes SQL `SUM()` in IEEE-754 floating point, which can produce tiny nonzero residuals (such as `-6.39E-14`) for exact-zero balances; balance, total, and export selectors therefore sum Django's quantized `Decimal` column values in Python rather than using SQL `Sum("amount")`.
- **Single writer:** SQLite runs with one writer/replica in deployment. Do not rely on `select_for_update()` for row locking in SQLite.

## 12. Unscheduled Backlog & Open Questions

**Unscheduled / Post-v1:**
- Per-user account and bucket permissions / visibility rules (private vs. shared accounts, read-only members).
- Additional currencies beyond EUR and FX conversion.
- Bank integrations and statement imports (e.g., CSV, CAMT).
- Read-only offline PWA mode (if later approved: no cached authenticated financial HTML by default, no silent offline POST queue).
- Optional bucket target amounts / monthly budget caps.
- Quick adjustment transfer on a negative bucket to zero it out from another chosen bucket (e.g., covering a negative living-expenses bucket from a salary bucket for the exact deficit at month-end).
- One-step "clear / sweep bucket" transfer to move a bucket's entire remaining balance to another chosen bucket (e.g., sweeping leftover salary into savings at month-end, or emptying buckets to other accounts before closing/archiving an account).
- Create on-demand templates or scheduled recurring rules directly from past external transactions or internal transfers.

**Resolved in `1.0.0`:**
1. License: **MIT License** (`Copyright (c) 2026 Felix Bay`).
2. Backups & exports: SQLite online backup API (`backup_db`/`restore_db` + admin-only web download), host-side encryption documented (`age`/`gpg`/`restic`), and authenticated JSON/CSV/ZIP exports with exact 2-decimal EUR strings and UTC instants.

**Open questions:**
1. Post-v1 offline-caching policy (non-blocking).
