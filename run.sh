#!/usr/bin/env bash
# DriveOps one-click launcher for Linux/macOS.
# - creates a local virtualenv on first run
# - installs runtime dependencies
# - starts the server (host/port/data dir come from config.toml / environment)
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${DRIVEOPS_PYTHON:-python3}"

if ! "$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    echo "ERROR: Python 3.11+ is required (found: $($PYTHON_BIN --version 2>&1 || echo 'not found'))." >&2
    echo "Set DRIVEOPS_PYTHON=/path/to/python3.11 to point at a specific interpreter." >&2
    exit 1
fi

if [ ! -d .venv ]; then
    echo "Creating virtualenv (.venv)..."
    "$PYTHON_BIN" -m venv .venv
fi

if [ ! -f .venv/.deps-installed ] || [ requirements.txt -nt .venv/.deps-installed ]; then
    echo "Installing dependencies..."
    .venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt
    touch .venv/.deps-installed
fi

echo "Starting DriveOps..."
exec .venv/bin/python -m driveops serve
