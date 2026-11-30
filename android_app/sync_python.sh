#!/bin/bash
set -e
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PY_DEST="$(cd "$(dirname "$0")" && pwd)/app/src/main/python"

mkdir -p "$PY_DEST/templates"
cp "$ROOT_DIR/app.py" "$ROOT_DIR/db.py" "$ROOT_DIR/backup.py" "$ROOT_DIR/reports.py" "$ROOT_DIR/excel_sync.py" "$PY_DEST/"
cp "$ROOT_DIR/templates/app.html" "$ROOT_DIR/templates/login.html" "$PY_DEST/templates/"
echo "Synced Python sources and templates into $PY_DEST"
