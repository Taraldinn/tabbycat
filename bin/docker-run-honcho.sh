#!/usr/bin/env bash
#   Shorthand to migrate and run honcho in docker

cd tabbycat

# Migrate public SaaS schema, initialize defaults, and migrate provisioned tenant schemas
python ./manage.py migrate --no-input
python ./manage.py setup_saas_defaults
python ./manage.py migrate_tenants

# Needed to ensure daphne works properly
rm -f /tmp/asgi.socket /tmp/asgi.socket.lock

# Run honcho
cd ..
honcho -f ./ProcfileMulti.docker start
