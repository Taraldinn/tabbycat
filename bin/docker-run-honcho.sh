#!/usr/bin/env bash
#   Shorthand to migrate and run honcho in docker / railpack / cloud platforms

# Ensure Railpack virtualenv binaries (python, honcho, gunicorn) are on PATH if present
if [ -d /app/.venv/bin ]; then
    export PATH="/app/.venv/bin:$PATH"
fi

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

# Static files are compiled during Docker build; R2 upload is run post-init via Dokploy Run Command.

# Needed to ensure daphne works properly
rm -f /tmp/asgi.socket /tmp/asgi.socket.lock

# Run honcho
cd ..
honcho -f ./ProcfileMulti.docker start
