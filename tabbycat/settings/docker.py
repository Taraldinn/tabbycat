# ==============================================================================
# Docker
# ==============================================================================

import os
import dj_database_url

ALLOWED_HOSTS = ["*"]

# Database: use DATABASE_URL if available, else individual POSTGRES_* env vars
if os.environ.get('DATABASE_URL'):
    DATABASES = {
        'default': dj_database_url.config(
            default=os.environ['DATABASE_URL'],
            conn_max_age=None,
        )
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ.get('POSTGRES_DB', 'tabbycat'),
            'USER': os.environ.get('POSTGRES_USER', 'tabbycat'),
            'PASSWORD': os.environ.get('POSTGRES_PASSWORD', 'tabbycat'),
            'HOST': os.environ.get('POSTGRES_HOST', 'db'),
            'PORT': int(os.environ.get('POSTGRES_PORT', 5432)),
        }
    }

# Redis: use REDIS_URL or default to redis://redis:6379/1
redis_url = os.environ.get('REDIS_URL', 'redis://redis:6379/1')
use_redis = bool(int(os.environ.get('DOCKER_REDIS', '1'))) if os.environ.get('DOCKER_REDIS') else bool(os.environ.get('REDIS_URL'))

if use_redis:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": redis_url,
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "IGNORE_EXCEPTIONS": True,  # Don't crash on ConnectionError if Redis is unavailable
                "SOCKET_CONNECT_TIMEOUT": 5,
                "SOCKET_TIMEOUT": 60,
            },
        },
    }

    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            "CONFIG": {
                "hosts": [{"address": redis_url, "socket_timeout": 10}],
                "group_expiry": 10800,
            },
        },
    }
