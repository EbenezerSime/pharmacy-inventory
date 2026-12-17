#!/usr/bin/env bash
set -euo pipefail

# Run the Pharmacy Inventory System in ONLINE production mode (PostgreSQL by default).

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

export APP_MODE=online
if [[ -z "${DATABASE_URL:-}" ]]; then
  export DB_ENGINE="${DB_ENGINE:-postgres}"
fi
export DEBUG="${DEBUG:-False}"
export ALLOWED_HOSTS="${ALLOWED_HOSTS:-*}"
PORT="${PORT:-8000}"

python3 manage.py migrate --noinput
python3 manage.py collectstatic --noinput

echo "============================================================"
echo " Pharmacy Inventory Online Server Starting on 0.0.0.0:${PORT}"
echo "============================================================"

if command -v gunicorn >/dev/null 2>&1; then
  exec gunicorn pharmacy_project.wsgi:application \
    --bind "0.0.0.0:${PORT}" \
    --workers "${WEB_WORKERS:-3}"
elif python3 -c "import uvicorn" >/dev/null 2>&1; then
  exec python3 -m uvicorn pharmacy_project.asgi:application \
    --host 0.0.0.0 \
    --port "${PORT}"
else
  exec python3 manage.py runserver "0.0.0.0:${PORT}" --insecure
fi
