web: python3 manage.py migrate --noinput && python3 manage.py collectstatic --noinput && gunicorn pharmacy_project.wsgi:application --bind 0.0.0.0:$PORT --workers 3
