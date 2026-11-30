#!/usr/bin/env bash
set -u

INTERVAL_HOURS="${DB_BACKUP_INTERVAL_HOURS:-24}"
if ! [[ "$INTERVAL_HOURS" =~ ^[0-9]+$ ]] || [ "$INTERVAL_HOURS" -lt 1 ]; then
    INTERVAL_HOURS=24
fi
SLEEP_SECONDS=$((INTERVAL_HOURS * 3600))

# Wait briefly on boot so database migrations finish first
sleep 30

while true; do
    ENABLED="$(printf '%s' "${DB_BACKUP_ENABLED:-true}" | tr '[:upper:]' '[:lower:]')"
    if [ "$ENABLED" = "1" ] || [ "$ENABLED" = "true" ] || [ "$ENABLED" = "yes" ]; then
        echo "[backup-scheduler] Running scheduled database backup..."
        python ./tabbycat/manage.py backup_database || echo "[backup-scheduler] Backup failed (will retry next cycle)."
        python ./tabbycat/manage.py deactivate_expired_tournaments || true
    fi
    sleep "$SLEEP_SECONDS"
done
