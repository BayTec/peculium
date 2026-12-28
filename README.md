# Peculium

A household-oriented bank, money, and budget manager. Budgets are virtual **buckets** belonging to actual bank accounts, tracked in one signed ledger (positive incoming, negative outgoing) where only external transactions change the total money in the system.

**Status: pre-alpha (`0.1.0`).** Milestone 1 is complete with the `web/` UI, first-run household setup/auth, and Horreum-style Docker Compose deployment. See [docs/ROADMAP.md](docs/ROADMAP.md) for upcoming milestones.

## Stack

- **Backend:** Python 3.15, Django 6.1, SQLite (WAL mode), Gunicorn, WhiteNoise
- **Frontend:** Django Templates, vendored HTMX 2 & Alpine.js 3, Tailwind CSS compiled via the standalone CLI binary (zero Node.js)
- **Deployment:** Single-container non-root Docker Compose (`python:3.15-slim`, `/data` volume, auto-persisted `/data/.secret_key`)

## Docker Compose deployment

```bash
cp .env.example .env
# For plain-HTTP local testing only, set SECURE_COOKIES=false in .env.
docker compose up -d --build
```

Open `http://localhost:8000` to complete the single-use first-run household admin setup (`/setup/`).

## Local development

```bash
.venv/bin/python manage.py migrate
DEBUG=true .venv/bin/python manage.py runserver
```

To rebuild `web/static/css/peculium.css` after changing template classes, run the standalone Tailwind CSS CLI binary:

```bash
tailwindcss -i web/static_src/input.css -o web/static/css/peculium.css --minify
```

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
| [CHANGELOG.md](CHANGELOG.md) | Release notes per milestone version. |
| [AGENTS.md](AGENTS.md) | Concise contributor guide, architecture boundaries, and testing rules. |

No license or public release is finalized yet; see open questions in [docs/SPEC.md](docs/SPEC.md).
