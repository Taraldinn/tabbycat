import os

# ==============================================================================
# Multi-Tenant SaaS Configuration (Applied after environment-specific settings)
# ==============================================================================

def _clean_domain(val: str, default: str = 'example.com') -> str:
    val = (val or default).strip().strip('"').strip("'").lower()
    if '://' in val:
        val = val.split('://', 1)[1]
    return val.split('/')[0].split(':')[0].strip('.')


TABBYCAT_BASE_DOMAIN = _clean_domain(os.environ.get('TABBYCAT_BASE_DOMAIN', ''), 'example.com')
TENANT_BASE_DOMAIN = _clean_domain(os.environ.get('TENANT_BASE_DOMAIN', ''), TABBYCAT_BASE_DOMAIN)
SAAS_ADMIN_SUBDOMAIN = os.environ.get('SAAS_ADMIN_SUBDOMAIN', 'admin').strip().lower()
SAAS_CLIENT_SUBDOMAIN = os.environ.get('SAAS_CLIENT_SUBDOMAIN', 'client').strip().lower()

if os.environ.get('DJANGO_SECRET_KEY'):
    SECRET_KEY = os.environ['DJANGO_SECRET_KEY']

# Allow wildcard subdomains & client custom domains
ALLOWED_HOSTS = ['*']
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True

CSRF_TRUSTED_ORIGINS = list(globals().get('CSRF_TRUSTED_ORIGINS', []))
for _origin in (
    f"https://{TABBYCAT_BASE_DOMAIN}",
    f"http://{TABBYCAT_BASE_DOMAIN}",
    f"https://*.{TABBYCAT_BASE_DOMAIN}",
    f"http://*.{TABBYCAT_BASE_DOMAIN}",
    f"https://*.{TENANT_BASE_DOMAIN}",
    f"http://*.{TENANT_BASE_DOMAIN}",
    "http://*.localhost:8000",
    "http://localhost:8000",
):
    if _origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_origin)

DATABASE_ROUTERS = ['saas.db_router.TenantDatabaseRouter']

# Ensure PostgreSQL connections use our schema-aware backend
if 'DATABASES' in globals() and 'default' in DATABASES:
    _engine = DATABASES['default'].get('ENGINE', '')
    if 'postgresql' in _engine or _engine == 'saas.postgresql_backend':
        DATABASES['default']['ENGINE'] = 'saas.postgresql_backend'

# Isolate cache keys per tenant schema and persist sessions in DB + cache
if 'CACHES' in globals() and 'default' in CACHES:
    CACHES['default']['KEY_FUNCTION'] = 'saas.cache.make_tenant_cache_key'

SESSION_ENGINE = 'django.contrib.sessions.backends.cached_db'

# Isolate Channels groups and propagate tenant context to background workers
if 'CHANNEL_LAYERS' in globals() and 'default' in CHANNEL_LAYERS:
    _backend = CHANNEL_LAYERS['default'].get('BACKEND', '')
    if 'RedisChannelLayer' in _backend:
        CHANNEL_LAYERS['default']['BACKEND'] = 'saas.channels.TenantRedisChannelLayer'
    elif 'InMemoryChannelLayer' in _backend:
        CHANNEL_LAYERS['default']['BACKEND'] = 'saas.channels.TenantInMemoryChannelLayer'

# ==============================================================================
# Global SMTP Email Settings (Available to all tenant packages & worker)
# ==============================================================================
EMAIL_BACKEND = os.environ.get('EMAIL_BACKEND', 'saas.email_backend.SaaSEmailBackend')
if os.environ.get('EMAIL_HOST'):
    EMAIL_HOST = os.environ['EMAIL_HOST'].strip()
    EMAIL_PORT = int(os.environ.get('EMAIL_PORT', 587))
    EMAIL_USE_SSL = os.environ.get('EMAIL_USE_SSL', 'false').strip().lower() in ('1', 'true', 'yes')
    EMAIL_USE_TLS = (
        False
        if EMAIL_USE_SSL
        else os.environ.get('EMAIL_USE_TLS', 'true').strip().lower() in ('1', 'true', 'yes')
    )
    EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '').strip()
    EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')

if os.environ.get('DEFAULT_FROM_EMAIL'):
    DEFAULT_FROM_EMAIL = os.environ['DEFAULT_FROM_EMAIL'].strip()
    SERVER_EMAIL = os.environ.get('SERVER_EMAIL', DEFAULT_FROM_EMAIL).strip()

# ==============================================================================
# Cloudflare R2 / S3-Compatible Object Storage (Static Files & Media / Images)
# ==============================================================================
_s3_bucket = (os.environ.get('R2_BUCKET_NAME') or os.environ.get('AWS_STORAGE_BUCKET_NAME') or '').strip()
_s3_endpoint = (os.environ.get('R2_ENDPOINT_URL') or os.environ.get('AWS_S3_ENDPOINT_URL') or '').strip().rstrip('/')
if _s3_bucket and _s3_endpoint.endswith(f'/{_s3_bucket}'):
    _s3_endpoint = _s3_endpoint[: -(len(_s3_bucket) + 1)]
_s3_access_key = (os.environ.get('R2_ACCESS_KEY_ID') or os.environ.get('AWS_ACCESS_KEY_ID') or '').strip()
_s3_secret_key = (os.environ.get('R2_SECRET_ACCESS_KEY') or os.environ.get('AWS_SECRET_ACCESS_KEY') or '').strip()
_s3_region = (os.environ.get('R2_REGION') or os.environ.get('AWS_S3_REGION_NAME') or 'auto').strip()
_s3_custom_domain = (
    (os.environ.get('R2_PUBLIC_DOMAIN') or os.environ.get('AWS_S3_CUSTOM_DOMAIN') or '')
    .strip()
    .removeprefix('https://')
    .removeprefix('http://')
    .rstrip('/')
)
_s3_media_location = os.environ.get('R2_MEDIA_LOCATION', 'media').strip('/') or 'media'
_s3_static_location = os.environ.get('R2_STATIC_LOCATION', 'static').strip('/') or 'static'
_s3_serve_static = os.environ.get('R2_SERVE_STATIC', 'false').strip().lower() in ('1', 'true', 'yes')

if _s3_bucket and _s3_access_key and _s3_secret_key:
    AWS_STORAGE_BUCKET_NAME = _s3_bucket
    AWS_ACCESS_KEY_ID = _s3_access_key
    AWS_SECRET_ACCESS_KEY = _s3_secret_key
    AWS_S3_REGION_NAME = _s3_region
    AWS_S3_SIGNATURE_VERSION = 's3v4'
    AWS_DEFAULT_ACL = None
    AWS_QUERYSTRING_AUTH = not bool(_s3_custom_domain)

    if _s3_endpoint:
        AWS_S3_ENDPOINT_URL = _s3_endpoint
        AWS_S3_ADDRESSING_STYLE = os.environ.get('AWS_S3_ADDRESSING_STYLE', 'path')
    if _s3_custom_domain:
        AWS_S3_CUSTOM_DOMAIN = _s3_custom_domain
        MEDIA_URL = f'https://{_s3_custom_domain}/{_s3_media_location}/'

    _current_storages = dict(globals().get('STORAGES', {}))
    _current_storages['default'] = {
        'BACKEND': 'storages.backends.s3.S3Storage',
        'OPTIONS': {
            'location': _s3_media_location,
            'file_overwrite': False,
            'querystring_auth': not bool(_s3_custom_domain),
        },
    }
    if _s3_serve_static:
        _current_storages['staticfiles'] = {
            'BACKEND': 'storages.backends.s3.S3Storage',
            'OPTIONS': {
                'location': _s3_static_location,
                'file_overwrite': True,
                'querystring_auth': False,
                'object_parameters': {
                    'CacheControl': 'max-age=31536000, public, immutable',
                },
            },
        }
        if _s3_custom_domain:
            STATIC_URL = f'https://{_s3_custom_domain}/{_s3_static_location}/'

    STORAGES = _current_storages
