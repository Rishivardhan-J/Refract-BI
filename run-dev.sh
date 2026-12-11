#!/usr/bin/env bash
# Start the database, API (:8000) and web (:5173) together. Ctrl-C stops the servers.
#
# Database: Postgres from docker-compose when Docker is available (REFRACT_PG_PORT to change the host port, default
# 5432), otherwise a local SQLite file so a plain checkout still runs. Set REFRACT_DATABASE_URL (shell or
# apps/api/.env) to use your own and this script leaves it alone.
set -euo pipefail
cd "$(dirname "$0")"

if [ -z "${REFRACT_DATABASE_URL:-}" ] && ! grep -qs '^REFRACT_DATABASE_URL=' apps/api/.env; then
  PORT="${REFRACT_PG_PORT:-5432}"
  if command -v docker >/dev/null 2>&1 && REFRACT_PG_PORT="$PORT" docker compose up -d --wait postgres >/dev/null 2>&1; then
    export REFRACT_DATABASE_URL="postgresql://refract:refract@localhost:${PORT}/refract"
    echo "database: Postgres (docker compose, port ${PORT})"
  else
    mkdir -p apps/api/.data
    export REFRACT_DATABASE_URL="sqlite:///./.data/refract.db"
    echo "database: SQLite (apps/api/.data/refract.db). For Postgres: install Docker, or set REFRACT_PG_PORT if 5432 is taken."
  fi
fi

(cd apps/api && uv run uvicorn refract.api.app:app --reload --port 8000) &
API=$!
trap 'kill $API 2>/dev/null' EXIT
cd apps/web && pnpm dev
