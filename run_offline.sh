#!/usr/bin/env bash
set -euo pipefail

# Run the Pharmacy Inventory System in OFFLINE / LAN mode (SQLite + WAL, zero internet required, zero browser storage).
# Pass --lan to listen on 0.0.0.0:8000 so phones, tablets, and other PCs on your Wi-Fi/LAN can connect.

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

export APP_MODE=offline
export DB_ENGINE="${DB_ENGINE:-sqlite}"
export DEBUG="${DEBUG:-False}"

HOST="127.0.0.1"
PORT="${PORT:-8000}"

if [[ "${1:-}" == "--lan" ]]; then
  HOST="0.0.0.0"
  export ALLOWED_HOSTS="${ALLOWED_HOSTS:-*}"
fi

python3 manage.py migrate --noinput
python3 manage.py collectstatic --noinput

# Background auto-backup & sync watcher: quietly skips when unconfigured or offline,
# and automatically syncs/uploads backups whenever internet & settings are available.
python3 manage.py sync_remote --watch --interval "${SYNC_INTERVAL:-60}" >/dev/null 2>&1 &
SYNC_PID=$!
trap 'kill "$SYNC_PID" 2>/dev/null || true' EXIT

echo "============================================================"
echo " Pharmacy Inventory Server Starting"
echo " Laptop / Computer : http://127.0.0.1:${PORT}"
if [[ "${HOST}" == "0.0.0.0" ]]; then
  LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
  if [[ -n "${LAN_IP}" ]]; then
    echo " Phone / Other PCs : http://${LAN_IP}:${PORT}"
  fi
fi
echo "============================================================"

if python3 -c "import uvicorn" >/dev/null 2>&1; then
  exec python3 -m uvicorn pharmacy_project.asgi:application --host "${HOST}" --port "${PORT}"
elif command -v gunicorn >/dev/null 2>&1; then
  exec gunicorn pharmacy_project.wsgi:application --bind "${HOST}:${PORT}" --workers "${WEB_WORKERS:-2}"
else
  exec python3 manage.py runserver "${HOST}:${PORT}" --insecure
fi
