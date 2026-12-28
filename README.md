# Peculium

A household-oriented bank, money, and budget manager. Budgets are virtual **buckets** belonging to actual bank accounts, tracked in one signed ledger (positive incoming, negative outgoing) where only external transactions change the total money in the system.

**Status: pre-alpha (clean pre-M1 baseline, `0.0.0`).** The `ledger/` domain core is refactored and verified against [docs/SPEC.md](docs/SPEC.md) with a fresh `0001_initial` migration. **Milestone 1 (`0.1.0`)** builds forward with the `web/` UI, household auth, and Horreum-style Docker Compose deployment.

## Stack

- **Current:** Python 3.15, Django 6.1, SQLite (`uv` managed)
- **Target (from Milestone 1 / `0.1.0`):** Django Templates, vendored HTMX 2 & Alpine.js, Tailwind CSS via the standalone CLI binary (zero Node.js), WhiteNoise, Gunicorn, single-container non-root Docker Compose (`python:3.15-slim`, `/data` volume, WAL SQLite); installable desktop-first / phone-usable PWA (Milestone 5)

## Local setup

```bash
uv sync
uv run python manage.py migrate
uv run python manage.py runserver
```

Or using the existing virtual environment:

```bash
.venv/bin/python manage.py migrate
.venv/bin/python manage.py runserver
```

Django admin (`/admin/`) is currently the only configured URL.

## Verification commands

```bash
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test
.venv/bin/python manage.py audit_invariants  # requires a migrated database
```

## Documentation

| Document | Purpose |
| --- | --- |
| [docs/SPEC.md](docs/SPEC.md) | Finalized product rules, domain invariants, Horreum-style build/Docker spec, and unscheduled backlog. |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Milestone & version plan (`0.1.0`–`0.6.0`) and End-of-Milestone Checklist. |
| [AGENTS.md](AGENTS.md) | Concise contributor guide, architecture boundaries, and testing rules. |

No license or public release is finalized yet; see open questions in [docs/SPEC.md](docs/SPEC.md).
