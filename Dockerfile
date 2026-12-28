FROM python:3.15.3-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PECULIUM_DATA_DIR=/data

RUN groupadd --system --gid 1000 peculium \
    && useradd --system --uid 1000 --gid 1000 --home-dir /app --shell /usr/sbin/nologin peculium \
    && mkdir -p /app /data \
    && chown -R peculium:peculium /app /data

WORKDIR /app

COPY pyproject.toml ./
COPY peculium ./peculium
COPY ledger ./ledger
COPY web ./web
COPY manage.py ./
COPY docker/entrypoint.sh /usr/local/bin/peculium-entrypoint.sh

RUN chmod +x /usr/local/bin/peculium-entrypoint.sh \
    && pip install --no-cache-dir . \
    && SECRET_KEY=build-only-placeholder PECULIUM_DATA_DIR=/tmp/peculium-build \
       python manage.py collectstatic --noinput \
    && rm -rf /tmp/peculium-build \
    && chown -R peculium:peculium /app

USER peculium

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/', timeout=3)"

ENTRYPOINT ["/usr/local/bin/peculium-entrypoint.sh"]
