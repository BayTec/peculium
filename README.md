# Peculium

A self-hosted, household-oriented bank, money, and budget manager. Budgets are virtual **buckets** belonging to actual bank accounts, tracked in one signed EUR ledger (positive incoming, negative outgoing) where only external transactions change the total money in the system.

**Status: `1.0.1` (Milestone 6 complete).** All v1 milestones are implemented and ready for self-hosted production use via Docker Compose.

## Features

- **Household multi-user & first-run setup:** Single-use browser setup (`/setup/`), login/logout, and admin-managed household users sharing one household ledger.
- **Accounts & virtual buckets:** Manage bank accounts and buckets with rename, archive/unarchive, empty-delete guards, and negative-balance warnings (no forced `Unallocated` bucket).
- **One signed EUR ledger:** Exact `Decimal` precision (two decimal places, never floats), external transactions (`label`, `date`, optional `note`, attribution), and atomic two-leg internal transfers (same-account and cross-account) with direct edit/delete.
- **Bank balance snapshots & reconciliation:** Timestamped `ActualBankBalanceSnapshot` records with side-by-side Actual vs. Calculated vs. Gap display, full history, revert/rollback, and an optional one-click **Book Adjustment** helper.
- **On-demand templates & UTC recurring rules:** Fixed and variable-amount templates plus daily/weekly/monthly (anchored month-end, first, or last day)/yearly (leap-day anchor) recurring rules for both external transactions and transfers, with Manual (due list) and Automatic (background UTC scheduler) modes.
- **Budget insights, trends & search:** Period income vs. spending vs. net savings summaries, server-rendered inline SVG cashflow and per-bucket charts, transfer-deduplicated search/filtering (HTMX partial updates), and archive view.
- **Installable PWA & mobile polish:** Root-scope manifest, local icons, static-only service worker (never caches authenticated financial HTML or queues offline `POST`s), responsive desktop/phone (`360 px`) UI, active navigation, and thumb-friendly `/quick/` routine booking flow.
- **Backups & portable exports:** Consistency-safe SQLite online backups (`manage.py backup_db` / `restore_db` + admin-only web download) and authenticated JSON/CSV/ZIP exports with exact 2-decimal EUR strings and UTC ISO-8601 timestamps.
- **UTC storage & display timezone:** Storage, calculations, and scheduling stay strictly in UTC; display timezone is a presentation-only UI setting.

## Stack

- **Backend:** Python >=3.15, Django 6.1, SQLite (WAL mode), Gunicorn, WhiteNoise
- **Frontend:** Django Templates, vendored HTMX 2 & Alpine.js 3, single hand-written stylesheet (`peculium.css`) with CSS custom properties and dark mode (zero external build toolchains)
- **Deployment:** Single-container non-root Docker Compose (`python:3.15.3-slim`, `/data` volume, auto-persisted `/data/.secret_key`, built-in `/health/` check)

## Docker Compose quickstart

```bash
cp .env.example .env
# For plain-HTTP local testing only, set SECURE_COOKIES=false in .env.
docker compose up -d --build
```

Open `http://localhost:8000` to complete the single-use first-run household admin setup (`/setup/`).

For TLS reverse-proxy setup (Caddy, Nginx, Traefik), automated backups, host-side encryption, upgrades, and fresh-volume restores, see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Backups & exports

- **CLI backup:** `docker compose exec -T peculium python manage.py backup_db --retain 14`
- **CLI restore:** `docker compose exec -T peculium python manage.py restore_db /path/to/backup.sqlite3 --force`
- **Web UI:** Open **Settings → Data export & backups** for JSON, entries CSV, snapshots CSV, full CSV `.zip` bundle (all household users), and raw SQLite backup download (admins only).

## Local development

```bash
python3 -m venv .venv && .venv/bin/pip install -e . && .venv/bin/python manage.py migrate
DEBUG=true .venv/bin/python manage.py runserver
```

## Verification commands

```bash
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test -v 2
.venv/bin/python manage.py audit_invariants  # requires a migrated database
```

## Documentation

| Document | Purpose |
| --- | --- |
| [docs/SPEC.md](docs/SPEC.md) | Product rules, domain invariants, backup/export contract, and build/Docker spec. |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Milestone & release history (`0.1.0`–`1.0.1`) and unscheduled backlog. |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Production deployment, reverse-proxy config, backups, encryption, and restore runbook. |
| [SECURITY.md](SECURITY.md) | Vulnerability reporting and self-hosted security model. |
| [CHANGELOG.md](CHANGELOG.md) | Release notes per version. |
| [AGENTS.md](AGENTS.md) | Contributor guide, architecture boundaries, and testing rules. |

## License

Released under the [MIT License](LICENSE). Copyright (c) 2026 Felix Bay.
