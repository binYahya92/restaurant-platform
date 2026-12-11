#!/bin/sh
# Railway runs this file to start the site (Settings > Deploy > Custom Start Command: sh start.sh).
# Each step must succeed, or the deploy stops and the old version keeps running.
set -e

# Update the database tables to match the code (new migrations).
python manage.py migrate --noinput

# Make the table the order and login limits use (does nothing if it already exists).
python manage.py createcachetable

# Make the superuser once, if the DJANGO_SUPERUSER_USERNAME and DJANGO_SUPERUSER_PASSWORD
# variables are set on Railway (DJANGO_SUPERUSER_EMAIL too). If that user already exists,
# Django says so and we carry on. Delete the password variable afterwards.
if [ -n "$DJANGO_SUPERUSER_USERNAME" ] && [ -n "$DJANGO_SUPERUSER_PASSWORD" ]; then
    python manage.py createsuperuser --noinput || echo "Superuser not created (it probably exists already)."
fi

# Copy CSS/JavaScript (for example the admin's) into staticfiles/ for WhiteNoise.
python manage.py collectstatic --noinput

# Start the real web server. 2 processes x 4 threads handles a small restaurant easily.
exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT:-8000}" --workers 2 --threads 4 --timeout 60
