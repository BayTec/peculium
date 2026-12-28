#!/bin/sh
set -eu

mkdir -p "${PECULIUM_DATA_DIR:-/data}"

python manage.py migrate --noinput

exec gunicorn peculium.wsgi:application \
    --bind "0.0.0.0:${PORT:-8000}" \
    --workers "${GUNICORN_WORKERS:-1}" \
    --threads "${GUNICORN_THREADS:-4}" \
    --access-logfile - \
    --error-logfile -
