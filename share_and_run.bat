@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\activate.bat" (
  call ".venv\Scripts\activate.bat"
)

set APP_MODE=offline
set DB_ENGINE=sqlite
set DEBUG=False
set ALLOWED_HOSTS=*

python manage.py migrate --noinput
python manage.py collectstatic --noinput

start "" /b python manage.py sync_remote --watch --interval 60
start "" /b python manage.py runserver 0.0.0.0:8000 --insecure

timeout /t 3 /nobreak >nul
echo.
echo Generating live HTTPS share link (no cloud deploy required)...
python manage.py share_link --port 8000 --wait
