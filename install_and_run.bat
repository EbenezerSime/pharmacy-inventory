@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python 3 is required. Download it from https://www.python.org/downloads/
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  python -m venv .venv
)

call ".venv\Scripts\activate.bat"
echo Installing dependencies...
pip install --upgrade pip >nul
pip install -r requirements.txt

if not exist ".env" (
  copy ".env.example" ".env" >nul
  for /f "delims=" %%S in ('python -c "import secrets; print(secrets.token_urlsafe(50))"') do set NEWSECRET=%%S
  python -c "from pathlib import Path; p=Path('.env'); t=p.read_text(encoding='utf-8'); t=t.replace('SECRET_KEY=change-me-to-a-long-random-secret-key','SECRET_KEY=!NEWSECRET!').replace('DEBUG=True','DEBUG=False').replace('ALLOWED_HOSTS=localhost,127.0.0.1','ALLOWED_HOSTS=*').replace('APP_MODE=auto','APP_MODE=offline'); p.write_text(t, encoding='utf-8')"
)

set APP_MODE=offline
set DB_ENGINE=sqlite
set DEBUG=False
set ALLOWED_HOSTS=*

python manage.py migrate --noinput
python manage.py collectstatic --noinput

for /f "delims=" %%C in ('python -c "import os,django; os.environ.setdefault('DJANGO_SETTINGS_MODULE','pharmacy_project.settings'); django.setup(); from inventory.models import User; print(User.objects.count())"') do set UCOUNT=%%C
if "%UCOUNT%"=="0" (
  echo.
  echo Creating default Admin account (admin@pharmacy.local / Password123!)...
  python manage.py reset_default_user
)

start "" /b python manage.py sync_remote --watch --interval 60
start "" http://127.0.0.1:8000
echo Starting Pharmacy Inventory Server at http://127.0.0.1:8000 (and Wi-Fi LAN port 8000)
python manage.py runserver 0.0.0.0:8000 --insecure
