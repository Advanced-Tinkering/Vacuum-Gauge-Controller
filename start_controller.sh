#!/usr/bin/env bash
# Start using this version folder's own virtual environment.
set -euo pipefail
APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"
PYTHON="$APP_DIR/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
    echo "Gauge Controller: missing executable $PYTHON" >&2
    echo "Create the virtual environment in this folder and install the Raspberry Pi requirements." >&2
    exit 1
fi
if [[ "${1:-}" == "--windowed" ]]; then
    shift
    exec "$PYTHON" "$APP_DIR/main.py" "$@"
fi
exec "$PYTHON" "$APP_DIR/main.py" --kiosk "$@"
