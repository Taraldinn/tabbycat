import contextlib
import contextvars
import logging
import re
import sys
import threading
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.core.management import call_command
from django.db import connection, connections
from django.utils import timezone

logger = logging.getLogger(__name__)

PUBLIC_SCHEMA = 'public'
SCHEMA_NAME_RE = re.compile(r'^(public|tenant_[a-z0-9_]{1,50})$')

_active_schema: contextvars.ContextVar[str] = contextvars.ContextVar(
    'saas_active_schema', default=PUBLIC_SCHEMA
)
_active_tenant: contextvars.ContextVar[Optional[Any]] = contextvars.ContextVar(
    'saas_active_tenant', default=None
)
_tenant_limits: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar(
    'saas_tenant_limits', default=None
)


def validate_schema_name(schema_name: str) -> str:
    """Validate PostgreSQL schema identifier to prevent SQL injection."""
    if not schema_name or not SCHEMA_NAME_RE.match(schema_name):
        raise ValueError(f"Invalid tenant schema name: {schema_name!r}")
    return schema_name


def slug_to_schema_name(slug: str) -> str:
    """Convert a validated organization slug into a safe PostgreSQL schema name."""
    normalized = re.sub(r'[^a-z0-9]+', '_', slug.lower()).strip('_')
    return validate_schema_name(f"tenant_{normalized}")


def get_current_schema() -> str:
    return _active_schema.get()


def set_current_schema(schema_name: str) -> str:
    validated = validate_schema_name(schema_name)
    _active_schema.set(validated)
    return validated


def get_current_tenant() -> Optional[Any]:
    return _active_tenant.get()


def set_current_tenant(tenant: Optional[Any]) -> None:
    _active_tenant.set(tenant)


def get_current_tenant_limits() -> Optional[Dict[str, Any]]:
    return _tenant_limits.get()


def set_current_tenant_limits(limits: Optional[Dict[str, Any]]) -> None:
    _tenant_limits.set(limits)


def apply_search_path(cursor, schema_name: str) -> None:
    """Apply PostgreSQL search_path safely on the given DBAPI/Django cursor."""
    validated = validate_schema_name(schema_name)
    # Only include the target schema so tenant requests cannot see public tables,
    # and public requests cannot see tenant tables. PostgreSQL implicitly resolves pg_catalog.
    cursor.execute(f'SET search_path TO "{validated}"')


@contextlib.contextmanager
def schema_context(schema_name: str, tenant: Optional[Any] = None, limits: Optional[Dict[str, Any]] = None):
    """Temporarily activate a PostgreSQL schema and restore the previous state on exit."""
    validated = validate_schema_name(schema_name)
    schema_token = _active_schema.set(validated)
    tenant_token = _active_tenant.set(tenant)
    limits_token = _tenant_limits.set(limits)
    try:
        yield validated
    finally:
        _active_schema.reset(schema_token)
        _active_tenant.reset(tenant_token)
        _tenant_limits.reset(limits_token)
        # Ensure connection reflects restored schema if already open
        if connection.connection is not None:
            connection._saas_schema = None


@contextlib.contextmanager
def public_schema_context():
    """Temporarily switch to the shared public SaaS schema."""
    with schema_context(PUBLIC_SCHEMA, tenant=None, limits=None):
        yield


def schema_exists(schema_name: str) -> bool:
    validated = validate_schema_name(schema_name)
    with public_schema_context():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
                [validated],
            )
            return cursor.fetchone() is not None


def create_schema(schema_name: str) -> None:
    validated = validate_schema_name(schema_name)
    with public_schema_context():
        with connection.cursor() as cursor:
            cursor.execute(f'CREATE SCHEMA IF NOT EXISTS "{validated}"')


def drop_tenant_schema(schema_name: str) -> None:
    validated = validate_schema_name(schema_name)
    if validated == PUBLIC_SCHEMA:
        raise ValueError("Refusing to drop the public schema.")
    with public_schema_context():
        with connection.cursor() as cursor:
            cursor.execute(f'DROP SCHEMA IF EXISTS "{validated}" CASCADE')


def migrate_tenant_schema(organization) -> None:
    """Run all tenant-scoped Django and Tabbycat migrations inside the org's schema."""
    validated = validate_schema_name(organization.schema_name)
    create_schema(validated)
    with schema_context(validated, tenant=organization):
        call_command('migrate', verbosity=0, interactive=False)
    with public_schema_context():
        organization.db_provisioned = True
        organization.last_migrated_at = timezone.now()
        organization.save(update_fields=['db_provisioned', 'last_migrated_at', 'updated_at'])


def provision_tenant_schema(
    organization,
    admin_username: Optional[str] = None,
    admin_email: Optional[str] = None,
    admin_password: Optional[str] = None,
) -> None:
    """Create the isolated PostgreSQL schema, migrate core Tabbycat tables, and seed initial admin."""
    migrate_tenant_schema(organization)

    username = (admin_username or organization.initial_admin_username or 'admin').strip()
    email = (admin_email or organization.contact_email or '').strip()
    pending_password_hash = getattr(organization, 'initial_admin_password_hash', '') or ''

    with schema_context(organization.schema_name, tenant=organization):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        if not User.objects.filter(username=username).exists():
            user = User(
                username=username,
                email=email,
                is_staff=True,
                is_superuser=True,
                is_active=True,
            )
            if admin_password:
                user.set_password(admin_password)
            elif pending_password_hash:
                user.password = pending_password_hash
            else:
                user.set_unusable_password()
            user.save()

    if pending_password_hash:
        with public_schema_context():
            organization.initial_admin_password_hash = ''
            organization.save(update_fields=['initial_admin_password_hash', 'updated_at'])


def provision_tenant_schema_async(
    organization,
    admin_username: Optional[str] = None,
    admin_email: Optional[str] = None,
    admin_password: Optional[str] = None,
) -> bool:
    """Provision a tenant schema in a background daemon thread so HTTP requests return
    immediately. Runs synchronously during test runs unless SAAS_SYNC_PROVISION is False.
    Returns True if dispatched asynchronously, False if executed synchronously.
    """
    if getattr(settings, 'SAAS_SYNC_PROVISION', False) or ('test' in sys.argv):
        provision_tenant_schema(
            organization,
            admin_username=admin_username,
            admin_email=admin_email,
            admin_password=admin_password,
        )
        return False

    org_id = organization.pk
    schema_name = organization.schema_name

    def _run():
        try:
            connections.close_all()
            with public_schema_context():
                from saas.models import Organization

                org = Organization.objects.get(pk=org_id)
                provision_tenant_schema(
                    org,
                    admin_username=admin_username,
                    admin_email=admin_email,
                    admin_password=admin_password,
                )
        except Exception:
            logger.exception("Background schema provisioning failed for org_id=%s (%s)", org_id, schema_name)
        finally:
            connections.close_all()

    threading.Thread(
        target=_run,
        name=f"saas-provision-{schema_name}",
        daemon=True,
    ).start()
    return True


def reset_tenant_admin_password(organization, username: str, new_password: str) -> bool:
    """Set or create a superuser inside the tenant's isolated auth_user table."""
    if not organization.db_provisioned:
        return False
    with schema_context(organization.schema_name, tenant=organization):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        user, _created = User.objects.get_or_create(
            username=username,
            defaults={
                'email': organization.contact_email,
                'is_staff': True,
                'is_superuser': True,
                'is_active': True,
            },
        )
        user.is_staff = True
        user.is_superuser = True
        user.is_active = True
        user.set_password(new_password)
        user.save()
        return True


def get_schema_stats(schema_name: str) -> Dict[str, Any]:
    """Gather safe PostgreSQL size and row metrics for a single tenant schema."""
    validated = validate_schema_name(schema_name)
    stats: Dict[str, Any] = {
        'schema_name': validated,
        'exists': False,
        'table_count': 0,
        'size_bytes': 0,
        'size_mb': 0.0,
        'estimated_rows': 0,
        'tournament_count': 0,
        'team_count': 0,
    }
    with public_schema_context():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
                [validated],
            )
            if cursor.fetchone() is None:
                return stats
            stats['exists'] = True

            cursor.execute(
                """
                SELECT
                    COUNT(*)::bigint,
                    COALESCE(SUM(pg_total_relation_size(quote_ident(schemaname) || '.' || quote_ident(tablename))), 0)::bigint
                FROM pg_catalog.pg_tables
                WHERE schemaname = %s
                """,
                [validated],
            )
            row = cursor.fetchone()
            stats['table_count'] = int(row[0] or 0)
            stats['size_bytes'] = int(row[1] or 0)
            stats['size_mb'] = round(stats['size_bytes'] / (1024 * 1024), 2)

            cursor.execute(
                """
                SELECT COALESCE(SUM(n_live_tup), 0)::bigint
                FROM pg_stat_user_tables
                WHERE schemaname = %s
                """,
                [validated],
            )
            stats['estimated_rows'] = int((cursor.fetchone() or [0])[0] or 0)

            cursor.execute(
                """
                SELECT table_name FROM information_schema.tables
                WHERE table_schema = %s AND table_name IN ('tournaments_tournament', 'participants_team')
                """,
                [validated],
            )
            existing_tables = {r[0] for r in cursor.fetchall()}

            if 'tournaments_tournament' in existing_tables:
                cursor.execute(f'SELECT COUNT(*) FROM "{validated}"."tournaments_tournament"')
                stats['tournament_count'] = int(cursor.fetchone()[0] or 0)
            if 'participants_team' in existing_tables:
                cursor.execute(f'SELECT COUNT(*) FROM "{validated}"."participants_team"')
                stats['team_count'] = int(cursor.fetchone()[0] or 0)

    return stats


def get_schema_tables(schema_name: str) -> List[Dict[str, Any]]:
    """Return per-table size and row estimates for a tenant schema."""
    validated = validate_schema_name(schema_name)
    tables: List[Dict[str, Any]] = []
    with public_schema_context():
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    t.tablename,
                    pg_total_relation_size(quote_ident(t.schemaname) || '.' || quote_ident(t.tablename))::bigint AS total_bytes,
                    pg_size_pretty(pg_total_relation_size(quote_ident(t.schemaname) || '.' || quote_ident(t.tablename))) AS size_pretty,
                    COALESCE(s.n_live_tup, 0)::bigint AS row_estimate
                FROM pg_catalog.pg_tables t
                LEFT JOIN pg_stat_user_tables s
                    ON s.schemaname = t.schemaname AND s.relname = t.tablename
                WHERE t.schemaname = %s
                ORDER BY total_bytes DESC, t.tablename ASC
                """,
                [validated],
            )
            for table_name, total_bytes, size_pretty, row_estimate in cursor.fetchall():
                tables.append({
                    'table_name': table_name,
                    'total_bytes': int(total_bytes or 0),
                    'size_pretty': size_pretty,
                    'row_estimate': int(row_estimate or 0),
                })
    return tables
