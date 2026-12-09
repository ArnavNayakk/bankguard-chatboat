#!/usr/bin/env bash
# Local development on Linux/macOS: creates .env (with a random admin token) if missing, installs dependencies
# on first run, then starts the API (port 8000) and the UI (port 5173).  Usage:  ./scripts/dev.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  token="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
  sed "s|^BANKGUARD_ADMIN_TOKEN=.*|BANKGUARD_ADMIN_TOKEN=${token}|" .env.example > .env
  echo "Created .env. Admin token (for the admin pages): ${token}"
fi

if [ ! -d backend/.venv ]; then
  python3 -m venv backend/.venv
  backend/.venv/bin/pip install -e "backend[dev]"
fi
[ -d frontend/node_modules ] || (cd frontend && npm ci)

(cd backend && .venv/bin/python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000) &
api_pid=$!
trap 'kill "$api_pid" 2>/dev/null || true' EXIT INT TERM
echo "API  http://127.0.0.1:8000  (docs at /docs)"
echo "UI   http://localhost:5173"
cd frontend && npm run dev
