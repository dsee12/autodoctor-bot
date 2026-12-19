#!/usr/bin/env bash
# Start polling only after a deliberate, verified cutover. No API calls while staged.
set -eu
umask 077
app_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
data_dir="${AUTODOCTOR_DATA_DIR:-/var/data}"
if [[ ! -d "$data_dir" || ! -w "$data_dir" ]]; then
    echo "Persistent data directory unavailable; refusing to run." >&2
    exit 1
fi
cd -- "$data_dir"
if [[ ! -f .migration-ready ]]; then
    echo "Staged: waiting for the private data migration and cutover."
    while [[ ! -f .migration-ready ]]; do sleep 10; done
fi
: "${BOT_TOKEN:?BOT_TOKEN must be configured}"
: "${ADMIN_TELEGRAM_ID:?ADMIN_TELEGRAM_ID must be configured}"
export DB_PATH=autodoctor.db MEDIA_DIR=autodoctor_media
python - <<'PY'
import os
import pathlib
import re
import sqlite3

if not re.fullmatch(r"[1-9][0-9]{0,15}", os.environ["ADMIN_TELEGRAM_ID"]):
    raise SystemExit("Invalid configured administrator ID")
if os.environ.get("PLUS_STARS") != "99":
    raise SystemExit("Expected existing PRO price 99")
for name, tables in (
    ("autodoctor.db", {"cars", "diagnostics", "service_records", "personal_limits", "subscriptions", "passes"}),
    ("autodoctor.db.payments.db", {"subscriptions", "passes"}),
):
    p = pathlib.Path(name).resolve()
    if not p.is_file():
        raise SystemExit("Required migration database missing")
    with sqlite3.connect(p.as_uri() + "?mode=ro", uri=True) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise SystemExit("Migration database integrity check failed")
        actual = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not tables.issubset(actual):
            raise SystemExit("Migration database missing required tables")
if not pathlib.Path("autodoctor_media").is_dir():
    raise SystemExit("Required media directory missing")
print("Data and settings checks passed; starting bot.")
PY
exec python -u "$app_dir/main.py"
