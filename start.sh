#!/bin/sh
# Dev launcher for macOS/Linux.
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -r requirements.txt; }
exec .venv/bin/uvicorn backend.app:app --host 127.0.0.1 --port 8000 --reload
