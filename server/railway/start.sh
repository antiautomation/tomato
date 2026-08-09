#!/bin/bash
# Railway single-service entrypoint: runs gunicorn (Django app), uvicorn (websocket
# api), huey (task workers), and nginx multiplexing them all on $PORT. Requires
# DATABASE_URL, REDIS_URL, and SECRET_KEY in the environment; DOMAIN_NAME should be
# the service's public domain.
set -e
cd /app

# settings.py sources /.env if present; on Railway everything comes from the environment
touch /.env

export PORT="${PORT:-8080}"

# No log-viewer ("logs") service in the single-service deployment; use Railway's
# own log dashboard instead
export SERVER_LOGS_VIEWER="${SERVER_LOGS_VIEWER:-0}"

echo 'Waiting for database...'
i=0
until ./manage.py shell -v 0 -c 'from django.db import connection; connection.ensure_connection()' 2>/dev/null; do
    i=$((i + 1))
    [ "$i" -gt 30 ] && echo 'Database never came up' && exit 1
    sleep 2
done

./manage.py createcachetable -v0
./manage.py migrate
./manage.py collectstatic --noinput -v0
mkdir -p /serve/assets /serve/downloads

if [ "$(./manage.py shell -v 0 -c 'from tomato.models import User; print("" if User.objects.exists() else "1")')" = 1 ]; then
    echo 'Creating initial superuser "tomato"...'
    DJANGO_SUPERUSER_PASSWORD="${TOMATO_ADMIN_PASSWORD:-tomato}" \
        ./manage.py createsuperuser --noinput --username tomato
fi

# Optionally seed the library with the official sample data (test environments)
if [ "$TOMATO_PREFILL_SAMPLE_DATA" = "1" ]; then
    if [ "$(./manage.py shell -v 0 -c 'from tomato.models import Asset; print("" if Asset.objects.exists() else "1")')" = 1 ]; then
        echo 'No assets found -- prefilling sample data in the background...'
        (./manage.py prefill_sample_data --created-by tomato --noinput \
            || echo 'Sample data prefill failed; will retry on next restart') &
    fi
fi

envsubst '${PORT}' < railway/nginx.conf.template > /etc/nginx/conf.d/default.conf
rm -f /etc/nginx/sites-enabled/default

./manage.py run_huey --workers "${NUM_HUEY_WORKERS:-4}" --flush-locks &
API_PORT=8001 python api &
gunicorn --forwarded-allow-ips '*' -b 127.0.0.1:8000 -w "${NUM_GUNICORN_WORKERS:-3}" \
    --capture-output --access-logfile - --timeout 150 tomato.wsgi &
nginx -g 'daemon off;' &

# If any process dies, exit so Railway restarts the whole service
wait -n
exit 1
