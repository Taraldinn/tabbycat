from saas.schema import get_current_schema


def make_tenant_cache_key(key, key_prefix, version):
    """Isolate Django cache keys per PostgreSQL schema so tournaments, permissions,
    sessions, and public tab pages never collide across tenants.
    """
    schema = get_current_schema()
    return f"{schema}:{key_prefix}:{version}:{key}"
