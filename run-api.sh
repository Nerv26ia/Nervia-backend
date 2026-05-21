#!/usr/bin/env bash
# Run API with project venv (avoids "No module named 'fastapi'" when system uvicorn is used).
set -euo pipefail
cd "$(dirname "$0")"
exec ./venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 "$@"
