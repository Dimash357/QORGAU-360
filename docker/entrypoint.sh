#!/bin/sh
# web:    apply migrations, then serve with gunicorn
# worker: background jobs (escalations, notification retries, offline devices, simulators in DEMO_MODE)
set -e

case "${1:-web}" in
  web)
    python manage.py migrate --noinput
    python manage.py createcachetable
    exec gunicorn config.wsgi:application \
      --bind 0.0.0.0:8000 \
      --workers "${WEB_CONCURRENCY:-3}" \
      --threads 4 \
      --timeout 60 \
      --access-logfile - \
      --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}"
    ;;
  worker)
    # Waits until the web container has applied migrations.
    until python manage.py migrate --check >/dev/null 2>&1; do
      echo "worker: waiting for migrations"; sleep 3
    done
    exec python manage.py qorgau_worker --interval "${WORKER_INTERVAL_SECONDS:-15}"
    ;;
  *)
    exec "$@"
    ;;
esac
