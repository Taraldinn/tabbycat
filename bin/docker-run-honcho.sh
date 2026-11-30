#!/usr/bin/env bash
#   Shorthand to migrate and run honcho in docker / railpack / cloud platforms

# Ensure /tcd symlink points to working directory if running in /app or custom root
if [ ! -d /tcd ] && [ -d "$(pwd)" ]; then
    ln -s "$(pwd)" /tcd 2>/dev/null || true
fi

# Dynamically bind nginx to $PORT if assigned by cloud platform (e.g. Railway / PaaS)
if [ -n "$PORT" ] && [ -f ./config/nginx.conf ]; then
    sed -i "s/listen [0-9]\+;/listen ${PORT};/g" ./config/nginx.conf
fi

cd tabbycat

# Migrate public SaaS schema, initialize defaults, and migrate provisioned tenant schemas
python ./manage.py migrate --no-input
python ./manage.py setup_saas_defaults
python ./manage.py migrate_tenants

# Upload compiled static files to Cloudflare R2 / S3 if configured
if { [ -n "$R2_BUCKET_NAME" ] || [ -n "$AWS_STORAGE_BUCKET_NAME" ]; } && [ "${R2_SERVE_STATIC:-true}" != "false" ]; then
    echo "[startup] Uploading static files to Cloudflare R2 / S3..."
    python ./manage.py collectstatic --noinput -v 1 || echo "[startup] WARNING: collectstatic to R2/S3 failed!"
fi

# Needed to ensure daphne works properly
rm -f /tmp/asgi.socket /tmp/asgi.socket.lock

# Run honcho
cd ..
honcho -f ./ProcfileMulti.docker start
