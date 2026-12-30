# Deployment, Reverse Proxy, Backups & Restore Guide

This guide covers running **Peculium `1.0.x`** in production with Docker Compose, placing it behind a TLS reverse proxy, automating consistency-safe SQLite backups, encrypting off-site copies, and restoring onto a fresh volume.

---

## 1. Quick Production Setup (Docker Compose)

```bash
cp .env.example .env
# Edit .env with your domain, proxy settings, and security options.
docker compose up -d --build
```

Verify the container is healthy:

```bash
docker compose ps
curl -fsS http://127.0.0.1:8000/health/
```

Open your HTTPS URL (or `http://localhost:8000` for local testing with `SECURE_COOKIES=false`) and complete the single-use first-run admin setup at `/setup/`.

### Key `.env` variables

| Variable | Default | Production guidance |
| --- | --- | --- |
| `PECULIUM_PORT` | `8000` | Host port bound by Compose. When behind a reverse proxy on the same host, bind to `127.0.0.1` in an override or restrict with a firewall. |
| `DEBUG` | `false` | Always keep `false` in production. |
| `SECRET_KEY` | *(blank)* | Optional. When blank, Peculium generates and persists `/data/.secret_key` (`0600`). Back it up separately if you want active sessions to survive full host rebuilds. |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated hostnames, e.g., `budget.example.com`. |
| `CSRF_TRUSTED_ORIGINS` | `http://localhost:8000,http://127.0.0.1:8000` | Exact scheme + host (+ non-default port), e.g., `https://budget.example.com`. |
| `SECURE_COOKIES` | `true` | Keep `true` behind HTTPS. Set `false` **only** for plain-HTTP local testing. |
| `SECURE_SSL_REDIRECT` | `false` | Set `true` if TLS terminates upstream and you want HTTP requests redirected to HTTPS (`/health/` is exempt). |
| `SECURE_HSTS_SECONDS` | `0` | Once HTTPS is verified working, set e.g. `31536000`. |
| `USE_X_FORWARDED_HOST` | `false` | Set `true` **only** when `TRUSTED_PROXY_IPS` is configured. |
| `TRUSTED_PROXY_IPS` | *(empty)* | Comma-separated IP/CIDR allowlist of your reverse proxy (IPv4 and IPv6 supported). All `X-Forwarded-*` headers from other sources are stripped. |
| `GUNICORN_WORKERS` | `1` | Keep `1` for SQLite single-writer safety. |
| `GUNICORN_THREADS` | `4` | Adjust if needed for concurrent household requests. |
| `RECURRING_SCHEDULER_ENABLED` | `true` | Runs `manage.py run_recurring_scheduler` in UTC in the background. |
| `RECURRING_SCHEDULER_INTERVAL_SECONDS` | `300` | Scheduler interval in seconds (default 5 minutes). |
| `TZ` | `UTC` | Storage, calculations, and scheduling always use UTC regardless. |

---

## 2. Reverse Proxy Configuration (HTTPS)

Peculium's `TrustedProxyMiddleware` strips `X-Forwarded-Host`, `X-Forwarded-Proto`, `X-Forwarded-For`, and `X-Forwarded-Port` unless `REMOTE_ADDR` matches `TRUSTED_PROXY_IPS`.

Set these in `.env`:

```dotenv
ALLOWED_HOSTS=budget.example.com
CSRF_TRUSTED_ORIGINS=https://budget.example.com
SECURE_COOKIES=true
USE_X_FORWARDED_HOST=true
# Replace with the exact IP or Docker network CIDR of your reverse proxy:
TRUSTED_PROXY_IPS=172.18.0.0/16
```

To inspect the exact gateway/proxy IP seen by the container:

```bash
docker network inspect peculium_default --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}'
```

> Avoid adding broad ranges like `0.0.0.0/0` or `::/0`. Trust only the specific proxy IP or internal Docker network CIDR that reaches Gunicorn.

### Caddy

```caddyfile
budget.example.com {
    reverse_proxy peculium:8000
}
```

### Nginx

```nginx
server {
    listen 443 ssl http2;
    server_name budget.example.com;

    ssl_certificate     /etc/letsencrypt/live/budget.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/budget.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Port $server_port;
    }
}
```

### Traefik (Docker labels)

```yaml
services:
  peculium:
    labels:
      - traefik.enable=true
      - traefik.http.routers.peculium.rule=Host(`budget.example.com`)
      - traefik.http.routers.peculium.entrypoints=websecure
      - traefik.http.routers.peculium.tls.certresolver=letsencrypt
      - traefik.http.services.peculium.loadbalancer.server.port=8000
```

---

## 3. Consistency-Safe Backups

Peculium uses SQLite's **Online Backup API** (`sqlite3.Connection.backup()`), so live WAL-mode databases can be backed up safely without stopping Gunicorn or risking torn `-wal`/`-shm` copies. Every backup is written atomically with `0600` permissions and verified with `PRAGMA integrity_check` and required table checks.

### Option A: Automated CLI backup on the host

Create a backup inside `/data/backups` and keep the newest 14 backups:

```bash
docker compose exec -T peculium python manage.py backup_db --retain 14
```

Example daily cron job on the host (`crontab -e`), running at `02:15 UTC`:

```cron
15 2 * * * cd /srv/peculium && /usr/bin/docker compose exec -T peculium python manage.py backup_db --retain 14 >> /var/log/peculium-backup.log 2>&1
```

Copy backups off-host (avoid relying on the same Docker volume alone):

```bash
docker cp peculium:/data/backups/. /srv/backups/peculium/
```

### Option B: Admin-only download in the web UI

Household admins can go to **Settings → Data export & backups** and click **Download SQLite backup (.sqlite3)**. This is a CSRF-protected `POST` endpoint restricted to admins because raw SQLite files include user password hashes and sessions.

### Host-side encryption for off-site backups

Peculium intentionally keeps its Python image free of extra cryptography packages. Encrypt backups on the host before uploading to cloud storage or NAS shares:

- **With `age`:**
  ```bash
  age -r age1yourpublickey... -o peculium-backup.sqlite3.age peculium-backup.sqlite3
  ```
- **With `gpg`:**
  ```bash
  gpg --symmetric --cipher-algo AES256 peculium-backup.sqlite3
  ```
- **With `restic` (recommended for deduplicated, encrypted off-site snapshots):**
  ```bash
  restic -r s3:https://... backup /srv/backups/peculium/
  ```

### Portable exports (JSON & CSV)

Any authenticated household member can also download portable exports from **Settings → Data export & backups**:
- **JSON** (`GET /exports/json/`): schema-versioned full household snapshot (accounts, buckets, entries, transfer links, snapshots, templates, recurring rules, and occurrences) with exact 2-decimal EUR strings and UTC ISO-8601 (`Z`) timestamps. Excludes password hashes and sessions.
- **CSV / ZIP bundle** (`GET /exports/csv/?dataset=entries|snapshots|bundle`): spreadsheet-friendly UTF-8 CSVs with exact 2-decimal EUR strings and transfer counterparty columns.

---

## 4. Rehearsed Fresh-Volume Restore Runbook

Always test restores occasionally on a staging directory or fresh volume.

1. **Decrypt** your backup file on the host if encrypted (e.g., `age -d ...`).
2. **Start a fresh volume** (warning: `down -v` deletes the current volume—make sure you have a valid backup first):
   ```bash
   docker compose down -v
   docker compose up -d
   ```
3. **Wait until healthy:**
   ```bash
   docker compose ps
   ```
4. **Stream the backup into the container (preserves non-root `peculium` ownership and `0600` permissions) and restore:**
   ```bash
   docker compose exec -T peculium sh -c 'umask 077 && cat > /tmp/restore.sqlite3' < /path/to/peculium-backup.sqlite3
   docker compose exec -T peculium python manage.py restore_db /tmp/restore.sqlite3 --force
   docker compose exec -T peculium rm -f /tmp/restore.sqlite3
   ```
   `restore_db`:
   - verifies `PRAGMA integrity_check` and required Peculium tables before touching the target DB,
   - creates a pre-restore safety backup in `/data/backups/` unless `--no-pre-backup` is passed,
   - removes stale `-wal`/`-shm` sidecars and replaces `/data/db.sqlite3` atomically (`0600`),
   - runs `audit_invariants` automatically unless `--skip-audit` is passed.
5. **Restart the container** so Gunicorn and the recurring scheduler reopen clean connections:
   ```bash
   docker compose restart
   ```
6. **Verify health, invariants, and UI:**
   ```bash
   curl -fsS http://127.0.0.1:8000/health/
   docker compose exec -T peculium python manage.py audit_invariants
   ```
   Log in with a restored household account and verify balances and recent entries.

> **Note on `.secret_key`:** Restoring onto a fresh volume without copying the old `/data/.secret_key` generates a new key (`0600`). Users simply sign in again; no financial data is affected.

---

## 5. Upgrading

1. Create a pre-upgrade backup:
   ```bash
   docker compose exec -T peculium python manage.py backup_db --retain 14
   ```
2. Pull the new release and rebuild:
   ```bash
   git pull
   docker compose up -d --build
   ```
3. `docker/entrypoint.sh` runs `python manage.py migrate --noinput` automatically before starting Gunicorn.
4. Confirm health and invariants:
   ```bash
   curl -fsS http://127.0.0.1:8000/health/
   docker compose exec -T peculium python manage.py audit_invariants
   ```
