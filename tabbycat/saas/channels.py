import logging
from urllib.parse import parse_qs

from channels.layers import InMemoryChannelLayer
from channels_redis.core import RedisChannelLayer

from saas.models import Organization, OrganizationDomain
from saas.schema import PUBLIC_SCHEMA, get_current_schema, public_schema_context, schema_context

logger = logging.getLogger(__name__)

WORKER_CHANNELS = frozenset({'notifications', 'adjallocation', 'venues'})


def _prefix_group(group: str, schema: str) -> str:
    if schema == PUBLIC_SCHEMA:
        return group
    prefix = f"{schema}__"
    if group.startswith(prefix):
        return group
    return f"{prefix}{group}"


class TenantChannelLayerMixin:
    """Isolate Channels group broadcasts per tenant schema and propagate
    tenant context into background worker queue messages.
    """

    async def group_add(self, group, channel):
        schema = get_current_schema()
        return await super().group_add(_prefix_group(group, schema), channel)

    async def group_discard(self, group, channel):
        schema = get_current_schema()
        return await super().group_discard(_prefix_group(group, schema), channel)

    async def group_send(self, group, message):
        schema = get_current_schema()
        return await super().group_send(_prefix_group(group, schema), message)

    async def send(self, channel, message):
        schema = get_current_schema()
        if channel in WORKER_CHANNELS and '_tenant_schema' not in message:
            message = {**message, '_tenant_schema': schema}
        return await super().send(channel, message)


class TenantRedisChannelLayer(TenantChannelLayerMixin, RedisChannelLayer):
    pass


class TenantInMemoryChannelLayer(TenantChannelLayerMixin, InMemoryChannelLayer):
    pass


def _extract_host_from_scope(scope) -> str:
    for name, value in scope.get('headers', []):
        if name == b'host':
            return value.decode('latin1').split(':')[0].strip().lower()
    return ''


def _resolve_tenant_for_host(host: str):
    if not host:
        return None
    with public_schema_context():
        domain_obj = (
            OrganizationDomain.objects.select_related('organization')
            .filter(domain=host, status=OrganizationDomain.Status.ACTIVE)
            .first()
        )
        if domain_obj:
            org = domain_obj.organization
        else:
            from django.conf import settings

            tenant_base = getattr(settings, 'TENANT_BASE_DOMAIN', 'example.com').lower()
            slug = None
            if host.endswith(f".{tenant_base}"):
                slug = host[: -(len(tenant_base) + 1)]
            elif host.endswith('.localhost'):
                slug = host[: -len('.localhost')]
            if not slug or '.' in slug:
                return None
            org = Organization.objects.filter(slug=slug).first()

        if org and org.status == Organization.Status.ACTIVE and org.db_provisioned:
            return org
        return None


class TenantWebsocketMiddleware:
    """ASGI middleware that resolves the incoming WebSocket host to an active
    tenant and runs the consumer inside that tenant's isolated PostgreSQL schema.
    """

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        from asgiref.sync import sync_to_async

        host = _extract_host_from_scope(scope)
        org = await sync_to_async(_resolve_tenant_for_host)(host)
        if org is None:
            # Close unauthorized/unknown tenant websockets cleanly
            if scope.get('type') == 'websocket':
                await send({'type': 'websocket.close', 'code': 4404})
                return
            return await self.inner(scope, receive, send)

        scope['tenant'] = org
        scope['tenant_schema'] = org.schema_name
        with schema_context(org.schema_name, tenant=org):
            return await self.inner(scope, receive, send)


def wrap_tenant_worker(consumer_cls):
    """Wrap a Channels consumer class so each dispatched worker message executes
    inside the originating tenant's PostgreSQL schema context.
    """

    class TenantAwareWorkerConsumer(consumer_cls):
        async def dispatch(self, message):
            schema = PUBLIC_SCHEMA
            if isinstance(message, dict) and '_tenant_schema' in message:
                message = dict(message)
                schema = message.pop('_tenant_schema') or PUBLIC_SCHEMA
            with schema_context(schema):
                return await super().dispatch(message)

    TenantAwareWorkerConsumer.__name__ = f"TenantAware{consumer_cls.__name__}"
    return TenantAwareWorkerConsumer
