# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `1.0.x` | Yes |
| `< 1.0.0` | No (pre-alpha milestones) |

## Reporting a Vulnerability

If you discover a security vulnerability in Peculium, please do **not** open a public issue with exploit details.

Instead, report it privately using one of the following channels:
1. **GitHub Security Advisories** (preferred): open a private advisory under the repository's **Security** tab.
2. Otherwise, contact the maintainer directly via the repository owner's profile.

Please include:
- A clear description of the vulnerability and potential impact.
- Minimal steps to reproduce or a proof of concept.
- Your Peculium version and deployment setup (e.g., Docker Compose, reverse proxy).

## Security Model & Hardening Notes

Peculium is designed for **self-hosted, single-household** deployments:

- **Shared household access:** All authenticated users on an instance share full access to household accounts, buckets, entries, and JSON/CSV exports. Raw SQLite database backup downloads (`/settings/backup/download/`) are restricted to household admins because the database file contains user password hashes and sessions.
- **No external CDNs or telemetry:** Frontend dependencies (HTMX 2, Alpine.js 3) are vendored locally, charts are inline SVGs, and the service worker caches static assets only (never authenticated financial HTML and never queueing offline `POST` requests).
- **Reverse-proxy headers:** `TrustedProxyMiddleware` strips all `X-Forwarded-*` headers unless `REMOTE_ADDR` matches `TRUSTED_PROXY_IPS`. Keep `TRUSTED_PROXY_IPS` empty unless Peculium runs behind a trusted reverse proxy you control.
- **HTTPS & cookies:** Keep `SECURE_COOKIES=true` (the default) in production behind HTTPS, and configure `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, and `SECURE_HSTS_SECONDS` for your domain.
- **Secrets & backups:** Never commit `.env`, `.secret_key`, `db.sqlite3`, or SQLite backups to version control. Encrypt off-site backups on the host (e.g., with `age`, `gpg`, or `restic`).
- **SQLite boundaries:** Peculium runs with `GUNICORN_WORKERS=1` for SQLite single-writer safety. See [docs/SPEC.md](docs/SPEC.md) and [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for details.
