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

# Upload compiled static files to Cloudflare R2 / S3 if configured (only when static bundle changed)
if { [ -n "$R2_BUCKET_NAME" ] || [ -n "$AWS_STORAGE_BUCKET_NAME" ]; } && [ "${R2_SERVE_STATIC:-true}" != "false" ]; then
    STATIC_STAMP=$(python -c "
import hashlib, os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'settings')
django.setup()
from django.conf import settings
root = getattr(settings, 'STATIC_ROOT', None)
h = hashlib.sha256()
if root and os.path.isdir(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            fp = os.path.join(dirpath, fn)
            rel = os.path.relpath(fp, root)
            st = os.stat(fp)
            h.update(f'{rel}:{st.st_size}\n'.encode())
else:
    h.update(b'no-static-root')
print(f'.collectstatic-stamp-{h.hexdigest()[:16]}')
" 2>/dev/null || echo "")

    NEEDS_UPLOAD="true"
    if [ "${FORCE_STATIC_UPLOAD:-false}" != "true" ] && [ -n "$STATIC_STAMP" ]; then
        if python -c "
import os, sys, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'settings')
django.setup()
from django.core.files.storage import storages
sys.exit(0 if storages['staticfiles'].exists('$STATIC_STAMP') else 1)
" 2>/dev/null; then
            NEEDS_UPLOAD="false"
        fi
    fi

    if [ "$NEEDS_UPLOAD" = "true" ]; then
        echo "[startup] Uploading static files to Cloudflare R2 / S3..."
        if python ./manage.py collectstatic --noinput -v 1; then
            if [ -n "$STATIC_STAMP" ]; then
                python -c "
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'settings')
django.setup()
from django.core.files.base import ContentFile
from django.core.files.storage import storages
storages['staticfiles'].save('$STATIC_STAMP', ContentFile(b'ok'))
" 2>/dev/null || true
            fi
        else
            echo "[startup] WARNING: collectstatic to R2/S3 failed!"
        fi
    else
        echo "[startup] Static files already synced to R2 / S3 ($STATIC_STAMP); skipping collectstatic."
    fi
fi

# Needed to ensure daphne works properly
rm -f /tmp/asgi.socket /tmp/asgi.socket.lock

# Run honcho
cd ..
honcho -f ./ProcfileMulti.docker start
