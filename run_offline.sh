#!/usr/bin/env bash
set -euo pipefail

# Run the Pharmacy Inventory System in OFFLINE / LAN mode (SQLite + WAL, zero internet required, zero browser storage).
# Flags:
#   --lan    Listen on 0.0.0.0:8000 so phones, tablets, and other PCs on your Wi-Fi/LAN can connect.
#   --share  Also start a zero-deploy public HTTPS link so anyone can open & install the app from anywhere.

cd "$(dirname "$0")"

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
SHARE_LINK=0

for arg in "$@"; do
  case "$arg" in
    --lan)
      HOST="0.0.0.0"
      export ALLOWED_HOSTS="${ALLOWED_HOSTS:-*}"
      ;;
    --share)
      HOST="0.0.0.0"
      export ALLOWED_HOSTS="${ALLOWED_HOSTS:-*}"
      SHARE_LINK=1
      ;;
  esac
done

python3 manage.py migrate --noinput
python3 manage.py collectstatic --noinput

# Background auto-backup & sync watcher: quietly skips when unconfigured or offline,
# and automatically syncs/uploads backups whenever internet & settings are available.
python3 manage.py sync_remote --watch --interval "${SYNC_INTERVAL:-60}" >/dev/null 2>&1 &
SYNC_PID=$!

SERVER_PID=""
cleanup() {
  if [[ "${SHARE_LINK}" == "1" ]]; then
    python3 manage.py share_link --stop >/dev/null 2>&1 || true
  fi
  if [[ -n "${SERVER_PID}" ]]; then
    kill "${SERVER_PID}" 2>/dev/null || true
  fi
  kill "${SYNC_PID}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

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

if [[ "${SHARE_LINK}" == "1" ]]; then
  if python3 -c "import uvicorn" >/dev/null 2>&1; then
    python3 -m uvicorn pharmacy_project.asgi:application --host "${HOST}" --port "${PORT}" &
  elif command -v gunicorn >/dev/null 2>&1; then
    gunicorn pharmacy_project.wsgi:application --bind "${HOST}:${PORT}" --workers "${WEB_WORKERS:-2}" &
  else
    python3 manage.py runserver "${HOST}:${PORT}" --insecure &
  fi
  SERVER_PID=$!

  # Wait briefly for local server to accept connections before opening HTTPS tunnel
  python3 -c "
import time, urllib.request
for _ in range(30):
    try:
        urllib.request.urlopen('http://127.0.0.1:${PORT}/health/', timeout=1)
        break
    except Exception:
        time.sleep(0.5)
"
  echo ""
  echo "Starting instant HTTPS share link (no cloud deploy required)..."
  python3 manage.py share_link --port "${PORT}" || true
  echo "Keep this window open while others access or install the app."
  echo "============================================================"
  wait "${SERVER_PID}"
else
  if python3 -c "import uvicorn" >/dev/null 2>&1; then
    exec python3 -m uvicorn pharmacy_project.asgi:application --host "${HOST}" --port "${PORT}"
  elif command -v gunicorn >/dev/null 2>&1; then
    exec gunicorn pharmacy_project.wsgi:application --bind "${HOST}:${PORT}" --workers "${WEB_WORKERS:-2}"
  else
    exec python3 manage.py runserver "${HOST}:${PORT}" --insecure
  fi
fi
