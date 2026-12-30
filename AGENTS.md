# AGENTS.md — Peculium contributor guide

Peculium is at **`1.0.1` (Milestone 6 complete)**: the `ledger/` domain core (including insights, trends, transfer-deduplicated search, recent label suggestions, consistency-safe SQLite online backup/restore, and JSON/CSV/ZIP exports), `web/` UI, household auth, actual bank balance snapshots/reconciliation, on-demand templates, UTC recurring rules with background scheduler, display-timezone UI, server-rendered inline SVG charts, archive view, installable PWA (manifest, local icons, versioned static-only service worker, offline notice), mobile/desktop polish with `/quick/` routine booking flow, Horreum-style Docker Compose deployment, GitHub Actions CI, and public repo docs (`LICENSE`, `SECURITY.md`, `docs/DEPLOYMENT.md`) are implemented and verified against [docs/SPEC.md](docs/SPEC.md). Read [docs/SPEC.md](docs/SPEC.md) and [docs/ROADMAP.md](docs/ROADMAP.md) before changing scope or architecture.

## Verification commands

```bash
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test -v 2
.venv/bin/python manage.py audit_invariants  # requires a migrated database
```

Local setup matches Horreum: `python3 -m venv .venv && .venv/bin/pip install -e . && .venv/bin/python manage.py migrate` (standard `pyproject.toml`, no lockfile required). GitHub Actions CI (`.github/workflows/ci.yml`) runs Django checks, migration checks, tests, `audit_invariants`, CLI backup/restore round-trip, and Docker Compose smoke tests. No linter, typechecker, or browser-test config exists yet—do not claim unrun checks passed.

## Architecture & build boundaries

- `peculium/` — Django project settings, URLs, WSGI/ASGI.
- `ledger/` — Financial models, validations, services, selectors, UTC timezone helpers, and `audit_invariants`.
- `web/` — HTTP forms, views, Django Templates, and locally served static assets (vendored HTMX 2 and Alpine.js 3, plus a single hand-written stylesheet `web/static/css/peculium.css` using CSS custom properties and `@media (prefers-color-scheme: dark)` via WhiteNoise; zero external build toolchains).

Keep financial rules, calculations, and invariants inside `ledger/`. Views, templates, and Alpine.js must not compute balances or bypass services. Follow the Horreum-style single-container Docker build described in [docs/SPEC.md](docs/SPEC.md).

## Financial & data rules

1. **Household multi-user (v1):** One instance = one shared household; first-run admin manages household users; all share data in v1 (per-user permissions are unscheduled).
2. **Use `Decimal` end to end—never floats.** v1 is **EUR only** with exactly two decimal places; reject unsupported currencies and `>2` decimals at service/form boundaries.
3. **Accounts & buckets:** Every bucket belongs to one account. There is **no** forced `Unallocated/Available` bucket. Accounts/buckets can be renamed and archived anytime; empty ones (no entries, and no snapshots for accounts) can be deleted, while ones with history are archived.
4. **One signed entry model:** Nonzero signed entries (`+` incoming, `-` outgoing). External transactions carry a simple `label`, `date`, optional `note`, and `created_by`/`updated_by`/`updated_at`. Only external entries change `system_total`.
5. **Internal transfers:** Atomic balanced two-leg commands (`-X` / `+X`) sharing a `transfer_group` between distinct same-currency buckets (same-account or cross-account), with blank `label` and visible in both account histories.
6. **Balances & snapshots:** `account_calculated_balance` sums all bucket balances (including archived buckets). `ActualBankBalanceSnapshot` stays separate, never mutates the ledger automatically, supports history + rollback, and pairs with an optional one-click adjustment helper (Milestone 2).
7. **Direct, simple editing:** Transactions and transfers support direct edit and delete (no heavy change-request/reversal bureaucracy). Editing or deleting a 2-leg transfer must always be atomic across both legs.
8. **Negative balances** are allowed (overspending/overdraft) and require clear warnings.
9. **Timezones:** Store, calculate, and schedule in **UTC**; display timezone is UI-only.
10. **Recurring & templates (Milestone 3):** On-demand templates and scheduled recurring rules cover **both** external transactions and internal transfers, with per-rule Manual/Automatic mode and anchored month-end / leap-day / skip / future-only-edit rules defined in [docs/SPEC.md](docs/SPEC.md).

## Milestone & working practices

- **Milestone versioning:** Milestones start at **Milestone 1 = `0.1.0`** (`0.2.0`, `0.3.0`, …). Major bumps (`1.0.0`, …) are decided explicitly by the user via a *milestones-to-next-major* plan. Complete the **End-of-Milestone Checklist** in [docs/ROADMAP.md](docs/ROADMAP.md) at the end of each milestone.
- **TDD for financial invariants:** Write or update a failing test covering the invariant, edge cases, rollback, and idempotency before or with the implementation. Never weaken or delete a financial test just to make code pass.
- **Document SQLite boundaries honestly:** Do not assume `select_for_update()` enforces row locking in SQLite, and note where integrity is service/`audit_invariants`-enforced rather than purely DB-enforced.
- **Keep docs accurate and concise:** Never describe planned features as implemented. Update [docs/SPEC.md](docs/SPEC.md) / [docs/ROADMAP.md](docs/ROADMAP.md) when decisions or milestone status change.
- **Security & git hygiene:** Never commit secrets, real `db.sqlite3`, `.env`, backups, `.venv`, or caches. Do not blindly trust `X-Forwarded-*` headers. Only commit/push when explicitly asked.
