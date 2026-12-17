#!/usr/bin/env bash
set -euo pipefail

# One-step installer & launcher for Linux / macOS laptops & computers.
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: Python 3 is required. Please install Python 3.10+ first."
  exit 1
fi

if [[ ! -d .venv ]]; then
  echo "Creating virtual environment (.venv)..."
  python3 -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate

echo "Installing dependencies..."
pip install --upgrade pip >/dev/null
pip install -r requirements.txt

if [[ ! -f .env ]]; then
  cp .env.example .env
  SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')"
  python3 -c "
from pathlib import Path
p = Path('.env')
text = p.read_text(encoding='utf-8')
text = text.replace('SECRET_KEY=change-me-to-a-long-random-secret-key', 'SECRET_KEY=${SECRET}')
text = text.replace('DEBUG=True', 'DEBUG=False')
text = text.replace('ALLOWED_HOSTS=localhost,127.0.0.1', 'ALLOWED_HOSTS=*')
text = text.replace('APP_MODE=auto', 'APP_MODE=offline')
p.write_text(text, encoding='utf-8')
"
  echo "Created .env with a fresh SECRET_KEY."
fi

python3 manage.py migrate --noinput
python3 manage.py collectstatic --noinput

USER_COUNT="$(python3 -c "import os, django; os.environ.setdefault('DJANGO_SETTINGS_MODULE','pharmacy_project.settings'); django.setup(); from inventory.models import User; print(User.objects.count())")"
if [[ "$USER_COUNT" == "0" ]]; then
  echo ""
  echo "No staff users found yet. Let's create your Admin account (or press Ctrl+C to skip):"
  python3 manage.py createsuperuser || true
fi

exec ./run_offline.sh --lan
