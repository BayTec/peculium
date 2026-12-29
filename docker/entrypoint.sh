#!/bin/sh
set -eu

mkdir -p "${PECULIUM_DATA_DIR:-/data}"

python manage.py migrate --noinput

SCHEDULER_ENABLED="${RECURRING_SCHEDULER_ENABLED:-true}"
SCHEDULER_INTERVAL="${RECURRING_SCHEDULER_INTERVAL_SECONDS:-300}"

case "$SCHEDULER_INTERVAL" in
    ''|*[!0-9]*|0)
        echo "Invalid RECURRING_SCHEDULER_INTERVAL_SECONDS='${SCHEDULER_INTERVAL}'; must be a positive integer." >&2
        exit 1
        ;;
esac

start_gunicorn() {
    gunicorn peculium.wsgi:application \
        --bind "0.0.0.0:${PORT:-8000}" \
        --workers "${GUNICORN_WORKERS:-1}" \
        --threads "${GUNICORN_THREADS:-4}" \
        --access-logfile - \
        --error-logfile -
}

case "$(echo "$SCHEDULER_ENABLED" | tr '[:upper:]' '[:lower:]')" in
    1|true|yes|on)
        scheduler_loop() {
            while true; do
                python manage.py run_recurring_scheduler --quiet || echo "Recurring scheduler run failed." >&2
                sleep "$SCHEDULER_INTERVAL" &
                SLEEP_PID=$!
                wait "$SLEEP_PID" || break
            done
        }

        scheduler_loop &
        SCHEDULER_PID=$!

        start_gunicorn &
        GUNICORN_PID=$!

        cleanup() {
            kill -TERM "$GUNICORN_PID" "$SCHEDULER_PID" 2>/dev/null || true
            wait "$SCHEDULER_PID" 2>/dev/null || true
        }
        trap 'cleanup' TERM INT

        GUNICORN_STATUS=0
        wait "$GUNICORN_PID" || GUNICORN_STATUS=$?
        kill -TERM "$SCHEDULER_PID" 2>/dev/null || true
        wait "$SCHEDULER_PID" 2>/dev/null || true
        exit "$GUNICORN_STATUS"
        ;;
    *)
        exec gunicorn peculium.wsgi:application \
            --bind "0.0.0.0:${PORT:-8000}" \
            --workers "${GUNICORN_WORKERS:-1}" \
            --threads "${GUNICORN_THREADS:-4}" \
            --access-logfile - \
            --error-logfile -
        ;;
esac
