#!/usr/bin/env bash
# Start API (:8000) and web (:5173) together. Ctrl-C stops both.
set -euo pipefail
cd "$(dirname "$0")"
(cd apps/api && uv run uvicorn refract.api.app:app --reload --port 8000) &
API=$!
trap 'kill $API 2>/dev/null' EXIT
cd apps/web && pnpm dev
