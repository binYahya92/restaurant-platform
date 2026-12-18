#!/bin/sh
# Copies the live Railway database to a file on this computer, in backups/.
#
# Run it from the project folder:   sh scripts/backup_database.sh
#
# Needs (one-time setup, see the thread "Finish the hosting safety list"):
#   - the Railway CLI, logged in ("railway login") and linked to the project ("railway link")
#   - pg_dump version 18 (sudo apt install postgresql-client-18)
#
# The file holds customer names and phone numbers: keep it private, never put it in git.
set -e

# Ask Railway for the Postgres service's outside address (the inside one only works on Railway).
URL=$(railway variables --service Postgres --kv | grep '^DATABASE_PUBLIC_URL=' | cut -d= -f2-)
if [ -z "$URL" ]; then
    echo "Could not get DATABASE_PUBLIC_URL. Run 'railway link' in this folder first."
    exit 1
fi

mkdir -p backups
FILE="backups/railway-$(date +%Y-%m-%d-%H%M).dump"

# --format=custom: one compressed file that pg_restore can read.
# --no-owner: the copy can be loaded into any database, not just Railway's.
pg_dump "$URL" --format=custom --no-owner --file="$FILE"

# Check the file can be read back, and show how big it is.
TABLES=$(pg_restore --list "$FILE" | grep -c "TABLE DATA" || true)
echo "Saved $FILE ($(du -h "$FILE" | cut -f1), $TABLES tables)."

# Keep the newest 8 backups (two months of weekly ones); delete older ones.
ls -1t backups/railway-*.dump | tail -n +9 | while read -r old; do rm -f "$old"; done
