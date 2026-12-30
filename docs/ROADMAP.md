# Peculium Roadmap

## Versioning Convention

Milestones are numbered starting at **Milestone 1** and map directly to pre-1.0 versions: **Milestone 1 = `0.1.0`**, **Milestone 2 = `0.2.0`**, and so on. Major version bumps (`1.0.0`, …) are decided explicitly by the user via a dedicated *milestones-to-next-major* plan.

All requirements, invariants, and build details are defined in [SPEC.md](SPEC.md).

## Current Status (`1.0.1`)

**`1.0.1`** ships a patch fix on top of **Milestone 6 (`1.0.0`)** eliminating SQLite IEEE-754 floating-point drift in balance/total aggregations by summing quantized `Decimal` values in Python. All Milestones 1–6 (`ledger/` domain core, `web/` UI, household auth, snapshots/reconciliation, templates, UTC recurring rules, display-timezone UI, insights/trends/search, archive view, installable PWA, mobile/desktop polish, `/quick/` flow, and Horreum-style Docker Compose deployment) are complete:
- Consistency-safe SQLite online backup & restore (`ledger/backups.py`) with `0600` atomic writes, `PRAGMA integrity_check` + core table verification, retention pruning, stale `-wal`/`-shm` cleanup, `manage.py backup_db`, `manage.py restore_db` (with post-restore `audit_invariants`), and admin-only `POST /settings/backup/download/`.
- Authenticated portable exports (`ledger/exports.py`) at `GET /exports/json/` (`schema_version: 1`) and `GET /exports/csv/?dataset=entries|snapshots|bundle` (`.zip` with all 7 CSV datasets), preserving exact 2-decimal EUR strings, transfer links/counterparties, archived items, templates, recurring rules/occurrences, and UTC ISO-8601 (`Z`) timestamps while excluding secrets and password hashes.
- **Settings → Data export & backups** UI with export downloads for all household users and admin-only raw SQLite backup download.
- Expanded `TrustedProxyMiddleware` tests (empty allowlist, IPv4/IPv6 CIDR matching, client-level spoofed-header redirect/host tests) and GitHub Actions CI (`.github/workflows/ci.yml`) running checks, migrations check, full test suite, `audit_invariants`, Docker Compose smoke test, spoofed-header test, and fresh-volume backup/restore rehearsal.
- Public repository readiness: MIT `LICENSE` (`Copyright (c) 2026 Felix Bay`), `SECURITY.md`, `docs/DEPLOYMENT.md` (reverse proxy, cron backups, host-side encryption, restore runbook, upgrades), updated `README.md`, and backup/SQLite `.gitignore`/`.dockerignore` hardening.

| Milestone | Version | Status | Focus |
| --- | --- | --- | --- |
| **Milestone 1** | `0.1.0` | **Done** | Web UI, household setup/auth & Horreum-style Docker Compose |
| **Milestone 2** | `0.2.0` | **Done** | Actual bank balance snapshots, history/rollback & gap adjustment |
| **Milestone 3** | `0.3.0` | **Done** | Recurring transactions (external & transfers) & on-demand templates |
| **Milestone 4** | `0.4.0` | **Done** | Budget insights, spending trends & search/filtering |
| **Milestone 5** | `0.5.0` | **Done** | Installable PWA & mobile polish |
| **Milestone 6** | `1.0.0` | **Done** | Backups, exports, CI & public repo prep |

---

## Milestone 1 (`0.1.0`) — Web UI, Household Auth & Docker Compose

*Goal: Deploy via `docker compose up -d --build`, complete first-run setup, add household users, manage accounts & buckets, and book/edit/delete external transactions and bucket-to-bucket transfers.*

- **Build `web/`:**
  - Django Templates + locally vendored `htmx.min.js` & `alpine.min.js` + single hand-written stylesheet `web/static/css/peculium.css` using CSS custom properties and `@media (prefers-color-scheme: dark)` (zero external build toolchains), served with WhiteNoise (desktop-first, usable at `360 px`).
  - Single-use, race-safe browser first-run admin setup (`/setup/`).
  - Login/logout + household user management (admin adds/manages household users; all share household data in v1).
  - Dashboard (system total, bank accounts, buckets, negative-balance warnings) and CRUD for accounts, buckets, external transactions, and bucket-to-bucket transfers (same-account and cross-account, visible in both account histories).
- **Horreum-style Docker Compose & production security from day one:**
  - `pyproject.toml` (`setuptools` backend, `Django`, `gunicorn`, `whitenoise`, `tzdata`).
  - Single non-root `Dockerfile` (`python:3.15.3-slim`, user `peculium` UID/GID `1000`, build-time `collectstatic`, Python `HEALTHCHECK` on `/health/`).
  - `docker/entrypoint.sh` (startup migrations + Gunicorn), `docker-compose.yml` (`peculium_data:/data` volume, WAL SQLite, auto-persisted `/data/.secret_key`), `.env.example`, and `.dockerignore`.
  - Env-driven `SECRET_KEY`, `DEBUG=False`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, secure cookies, and configurable trusted reverse proxy allowlist (tested against spoofed `X-Forwarded-*` headers).
  - Create `CHANGELOG.md` and record `0.1.0`.

## Milestone 2 (`0.2.0`) — Actual Bank Balance Snapshots & Gap Reconciliation

*Goal: Compare real bank balances side by side with calculated balances, inspect history, roll back mistakes, and optionally close gaps.*

- Side-by-side **Actual vs. Calculated** balance + **Gap** (`actual - calculated`) per bank account on dashboard and account detail views.
- UI for creating timestamped `ActualBankBalanceSnapshot` records with optional `note`.
- Per-account snapshot change history with **rollback / revert** support.
- Optional one-click **"Book Adjustment"** helper to create a signed external adjustment entry into a chosen bucket.

## Milestone 3 (`0.3.0`) — Recurring Transactions & On-Demand Templates

*Goal: Automate fixed income, fixed spendings, and regular bucket-funding transfers, plus reusable templates for routine entries.*

- **On-demand templates** for both external transactions (e.g., routine groceries) and internal bucket-to-bucket transfers — execute anytime with optional tweaks.
- **Scheduled recurring rules** supporting **both** external transactions (e.g., monthly salary `+`, fixed bills `-`) and internal transfers (e.g., monthly transfer to cost-of-living bucket).
- UTC recurrence rules: daily, weekly, monthly (anchored month-end: `Jan 31 -> Feb 28/29 -> Mar 31`), yearly (`Feb 29 -> Feb 28 -> Feb 29`); skip leaves future runs intact; edits affect future runs only.
- Per-rule **Manual** (due list with Post/Skip) vs. **Automatic** (background UTC scheduler using the same idempotent posting service). Finalize scheduler technology, interval, missed-run policy, and time-of-day in this milestone.
- UI display-timezone setting (presentation-only; storage and scheduling stay UTC).

## Milestone 4 (`0.4.0`) — Budget Insights, Trends & Search

*Goal: Monitor spending behavior, cost changes, and whether the budget matches income, runs short, or leaves room for savings.*

- Monthly and custom-period summary: total external income vs. total external spending vs. net savings/shortfall.
- Per-bucket spending and balance trends over time to highlight behavior and cost changes.
- Transaction search and filtering (account, bucket, date range, type, label/note, user) plus archive views.

## Milestone 5 (`0.5.0`) — Installable PWA & Mobile Polish

*Goal: Installable on desktop and phone with a fast mobile flow for routine bookings.*

- Same-origin manifest, scoped `start_url`, local `192`/`512`/maskable icons, and versioned service worker (static asset caching only — no cached authenticated financial HTML and no silent offline POST queue).
- Desktop and phone (`360 px`) polish, quick mobile entry flow, and browser installability verification over HTTPS (and localhost in dev).

## Milestone 6 (`1.0.0`) — Backups, Exports, CI & Public Repo Prep

*Goal: Production-ready self-hosting, data portability, automated checks, and public GitHub readiness.*

- Consistency-safe SQLite online backup and rehearsed fresh-volume restore workflow.
- Authenticated CSV and JSON export preserving decimal EUR strings, transfer links, snapshots, templates, recurring rules, and UTC instants.
- Clean-checkout GitHub Actions CI running `check`, `makemigrations --check --dry-run`, full test suite, `audit_invariants`, Docker build/Compose smoke test, and trusted-reverse-proxy tests.
- Public repo prep: license, deployment and reverse-proxy docs, security policy, and secret/history scan.

---

## End-of-Milestone Checklist

Run this checklist at the close of every milestone conversation:

1. **Bump version** in `pyproject.toml` to the milestone version (`0.1.0`, `0.2.0`, …).
2. **Update docs:** mark the milestone `Done` in `docs/ROADMAP.md` and add a concise summary under that version in `CHANGELOG.md` (create `CHANGELOG.md` in Milestone 1).
3. **Run full verification:**
   - `.venv/bin/python manage.py check`
   - `.venv/bin/python manage.py makemigrations --check --dry-run`
   - `.venv/bin/python manage.py test`
   - `.venv/bin/python manage.py audit_invariants` (against a migrated database)
   - `docker compose up -d --build` smoke test (healthcheck green, fresh setup, data persists across restart)
4. **Check git hygiene:** inspect `git status` and `git diff` to ensure no secrets, `.env`, `db.sqlite3`, backups, or stray files are staged.
5. **Commit & tag** (when approved by the user): commit the milestone and create a matching git tag (`v0.1.0`, `v0.2.0`, …).

---

## Major Release Planning (`1.0.0`)

Completing Milestone 6 promoted Peculium directly to **`1.0.0`** (user-approved release milestone). Future major bumps (`2.0.0`, …) will be decided explicitly by the user via a dedicated *milestones-to-next-major* plan.

## Unscheduled / Future Backlog

- Per-user account and bucket permissions / visibility rules (private vs. shared accounts, read-only members).
- Additional currencies beyond EUR (with currency-specific precision ADR) and optional FX conversion.
- Bank integrations and statement imports (e.g., CSV, CAMT).
- Read-only offline PWA mode.
- Optional bucket target amounts / monthly budget caps.
- Quick adjustment transfer on a negative bucket to zero it out from another chosen bucket (e.g., covering a negative living-expenses bucket from a salary bucket for the exact deficit at month-end).
- One-step "clear / sweep bucket" transfer to move a bucket's entire remaining balance to another chosen bucket (e.g., sweeping leftover salary into savings at month-end, or emptying buckets to other accounts before closing/archiving an account).
- Create on-demand templates or scheduled recurring rules directly from past external transactions or internal transfers.
