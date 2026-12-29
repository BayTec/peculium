# Peculium Roadmap

## Versioning Convention

Milestones are numbered starting at **Milestone 1** and map directly to pre-1.0 versions: **Milestone 1 = `0.1.0`**, **Milestone 2 = `0.2.0`**, and so on. Major version bumps (`1.0.0`, …) are decided explicitly by the user via a dedicated *milestones-to-next-major* plan.

All requirements, invariants, and build details are defined in [SPEC.md](SPEC.md).

## Current Status (`0.5.0`)

Milestone 5 (`0.5.0`) is complete with installable PWA support, mobile/desktop polish, and a thumb-friendly quick-entry flow on top of the `ledger/` domain core, `web/` UI, snapshots/reconciliation, templates, UTC recurring rules, display-timezone UI, insights/trends/search, archive view, and Horreum-style Docker Compose deployment:
- Local PWA icons (`web/static/icons/icon.svg`, `icon-192.png`, `icon-512.png`, `icon-maskable-512.png`, `apple-touch-icon.png`) and standalone non-financial offline fallback page (`web/static/pwa/offline.html`).
- Public root-scope `GET /manifest.webmanifest` (`application/manifest+json`, `Cache-Control: no-cache`, same-origin `id`/`start_url`/`scope`, shortcuts to `/quick/`, `/quick/?tab=transfer`, and `/quick/?tab=templates`, WhiteNoise-compatible `static()` URLs) and versioned `GET /sw.js` (`Service-Worker-Allowed: /`, `Cache-Control: no-cache`, caching `/static/` assets only — never caching authenticated financial HTML and never queueing offline `POST`s).
- Deferred `web/static/js/pwa.js` registering `/sw.js`, handling `beforeinstallprompt` / `appinstalled` / standalone status on `/settings/` and mobile drawer, and toggling a live offline notice banner.
- Read-only `ledger.selectors.recent_external_labels` feeding `<datalist id="recent-labels">` autocomplete suggestions on `/quick/` and external transaction forms.
- Fast `/quick/` routine booking flow (instant Expense/Income, Transfer with 1-tap bucket swap, and Templates launch tabs, large decimal amount input first, collapsible Date/Note, `Save & add another`, and safe `next` return on template execution).
- Desktop & phone (`360 px`) polish: active-route `aria-current="page"` navigation states via `web.context_processors.ui_context`, sticky topbar with `+ Quick`, fixed `< 768px` mobile bottom navigation bar with safe-area insets, iOS Safari 16px input anti-zoom rules, `>= 44px` mobile touch targets, compact table padding, and PWA installation status card on `/settings/`.

| Milestone | Version | Status | Focus |
| --- | --- | --- | --- |
| **Milestone 1** | `0.1.0` | **Done** | Web UI, household setup/auth & Horreum-style Docker Compose |
| **Milestone 2** | `0.2.0` | **Done** | Actual bank balance snapshots, history/rollback & gap adjustment |
| **Milestone 3** | `0.3.0` | **Done** | Recurring transactions (external & transfers) & on-demand templates |
| **Milestone 4** | `0.4.0` | **Done** | Budget insights, spending trends & search/filtering |
| **Milestone 5** | `0.5.0` | **Done** | Installable PWA & mobile polish |
| **Milestone 6** | `0.6.0` | **Next** | Backups, exports, CI & public repo prep |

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

## Milestone 6 (`0.6.0`) — Backups, Exports, CI & Public Repo Prep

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

Triggered explicitly by the user with a *milestones-to-next-major* plan once the `0.x` milestones are complete.

## Unscheduled / Future Backlog

- Per-user account and bucket permissions / visibility rules (private vs. shared accounts, read-only members).
- Additional currencies beyond EUR (with currency-specific precision ADR) and optional FX conversion.
- Bank integrations and statement imports (e.g., CSV, CAMT).
- Read-only offline PWA mode.
- Optional bucket target amounts / monthly budget caps.
