#!/bin/sh
# Back up the Vaultwarden SQLite database into /db/backups every INTERVAL_SECONDS.
# Runs in its own container with /data/vaultwarden mounted at /db.
set -eu

KEEP_DAYS="${KEEP_DAYS:-14}"
INTERVAL="${INTERVAL_SECONDS:-86400}"
DB=/db/db.sqlite3
OUT=/db/backups

if ! command -v sqlite3 >/dev/null 2>&1; then
    apk add --no-cache sqlite >/dev/null
fi

mkdir -p "$OUT"
chmod 0700 "$OUT"

while :; do
    if [ -f "$DB" ]; then
        ts=$(date -u +%Y%m%dT%H%M%SZ)
        tmp="$OUT/.db-$ts.sqlite3"
        if sqlite3 "$DB" ".backup '$tmp'" && [ -s "$tmp" ]; then
            gzip -9 "$tmp"
            mv "$tmp.gz" "$OUT/db-$ts.sqlite3.gz"
            echo "$(date -u +%FT%TZ) backup ok: db-$ts.sqlite3.gz"
        else
            echo "$(date -u +%FT%TZ) backup FAILED" >&2
            rm -f "$tmp"
        fi
        find "$OUT" -type f -name 'db-*.sqlite3.gz' -mtime +"$KEEP_DAYS" -print -delete
    else
        echo "$(date -u +%FT%TZ) no database at $DB yet" >&2
    fi
    sleep "$INTERVAL"
done
