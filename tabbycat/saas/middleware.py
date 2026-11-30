from django.conf import settings
from django.shortcuts import render

from saas.lifecycle import can_create_tenant_tournament, deactivate_expired_tournaments_for_org
from saas.limits import get_organization_limits
from saas.models import Organization, OrganizationDomain, PlatformConfig
from saas.schema import (
    PUBLIC_SCHEMA,
    public_schema_context,
    set_current_schema,
    set_current_tenant,
    set_current_tenant_limits,
)
from saas.urls_helper import build_portal_base_url, split_host_port


class TenantMiddleware:
    """Host-based router and schema isolation middleware:
    - admin.<base_domain> -> saas_admin (public schema)
    - client.<base_domain> -> saas_client (public schema)
    - <base_domain> / www.<base_domain> -> landing page
    - <org>.<tenant_base_domain> or custom domain -> unmodified Tabbycat core (tenant_<org> schema)
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        set_current_schema(PUBLIC_SCHEMA)
        set_current_tenant(None)
        set_current_tenant_limits(None)

        host, port = split_host_port(request)
        base_domain = getattr(settings, 'TABBYCAT_BASE_DOMAIN', 'example.com').lower()
        tenant_base = getattr(settings, 'TENANT_BASE_DOMAIN', base_domain).lower()
        admin_sub = getattr(settings, 'SAAS_ADMIN_SUBDOMAIN', 'admin').lower()
        client_sub = getattr(settings, 'SAAS_CLIENT_SUBDOMAIN', 'client').lower()

        try:
            # 1. Admin portal
            if host in {f"{admin_sub}.{base_domain}", f"{admin_sub}.localhost"}:
                request.portal = 'admin'
                request.urlconf = 'saas_admin.urls'
                return self.get_response(request)

            # 2. Client portal
            if host in {f"{client_sub}.{base_domain}", f"{client_sub}.localhost"}:
                request.portal = 'client'
                request.urlconf = 'saas_client.urls'
                return self.get_response(request)

            # 3. Bare / www domain -> serve landing page on example.com
            if host in {base_domain, f"www.{base_domain}", 'localhost', '127.0.0.1'}:
                request.portal = 'landing'
                request.urlconf = 'saas.landing_urls'
                return self.get_response(request)

            # 4. Tenant subdomain or custom domain
            org, domain_record = self._resolve_tenant(host, tenant_base)
            if org is None:
                return render(
                    request,
                    'saas/tenant_status.html',
                    {
                        'status_code': 404,
                        'title': 'Organization Not Found',
                        'heading': 'No organization is hosted at this domain',
                        'message': f'The domain "{host}" is not registered on this platform.',
                        'client_url': self._build_client_url(request, host, base_domain, client_sub, port),
                    },
                    status=404,
                )

            if org.status == Organization.Status.PENDING:
                return render(
                    request,
                    'saas/tenant_status.html',
                    {
                        'status_code': 403,
                        'title': 'Pending Approval',
                        'heading': f'{org.name} is awaiting activation',
                        'message': 'This organization registration is pending platform administrator approval.',
                        'client_url': self._build_client_url(request, host, base_domain, client_sub, port),
                    },
                    status=403,
                )

            if org.status in {Organization.Status.SUSPENDED, Organization.Status.REJECTED}:
                return render(
                    request,
                    'saas/tenant_status.html',
                    {
                        'status_code': 403,
                        'title': 'Organization Unavailable',
                        'heading': f'{org.name} is currently {org.get_status_display().lower()}',
                        'message': 'Please contact the organization owner or platform support.',
                        'client_url': self._build_client_url(request, host, base_domain, client_sub, port),
                    },
                    status=403,
                )

            if not org.db_provisioned:
                return render(
                    request,
                    'saas/tenant_status.html',
                    {
                        'status_code': 503,
                        'title': 'Provisioning In Progress',
                        'heading': f'{org.name} database is not provisioned yet',
                        'message': 'Please ask the platform administrator to provision the tenant database.',
                        'client_url': self._build_client_url(request, host, base_domain, client_sub, port),
                    },
                    status=503,
                )

            # Check subscription limits & enforcement in public schema before switching search_path
            with public_schema_context():
                config = PlatformConfig.get_solo()
                limits = get_organization_limits(org)

            if config.enforce_subscription_access and not limits.get('is_valid', True):
                return render(
                    request,
                    'saas/tenant_status.html',
                    {
                        'status_code': 402,
                        'title': 'Subscription Expired',
                        'heading': f'{org.name} subscription has expired',
                        'message': 'Renew the organization subscription in the Client Portal to restore access.',
                        'client_url': self._build_client_url(request, host, base_domain, client_sub, port),
                    },
                    status=402,
                )

            # Activate isolated tenant schema; leave request.urlconf untouched (master core app!)
            request.portal = 'tenant'
            request.tenant = org
            request.tenant_domain = domain_record
            request.tenant_limits = limits
            request.client_subscription_url = build_portal_base_url(request, client_sub) + '/subscription/'
            set_current_tenant(org)
            set_current_tenant_limits(limits)
            set_current_schema(org.schema_name)

            # Enforce 3-month tournament auto-deactivation lazily on tenant requests
            deactivate_expired_tournaments_for_org(org)

            # Enforce tournament quota across Present System & Individual Tournament packages
            is_create_request = (
                request.method == 'POST'
                and request.path.rstrip('/') in (
                    '/create',
                    '/load-demo',
                    '/archive/import',
                    '/api/v1/tournaments',
                )
            )
            if is_create_request:
                allowed, _source, reason = can_create_tenant_tournament(org)
                if not allowed:
                    return render(
                        request,
                        'saas/tenant_status.html',
                        {
                            'status_code': 403,
                            'title': 'Tournament Limit Reached',
                            'heading': 'Tournament package limit reached',
                            'message': reason,
                            'client_url': self._build_client_url(request, host, base_domain, client_sub, port),
                        },
                        status=403,
                    )

            return self.get_response(request)
        finally:
            set_current_schema(PUBLIC_SCHEMA)
            set_current_tenant(None)
            set_current_tenant_limits(None)

    def _resolve_tenant(self, host: str, tenant_base: str):
        with public_schema_context():
            domain_record = (
                OrganizationDomain.objects.select_related('organization', 'organization__subscription__plan')
                .filter(domain=host, status=OrganizationDomain.Status.ACTIVE)
                .first()
            )
            if domain_record:
                return domain_record.organization, domain_record

            # Fallback to dynamic subdomain resolution (<slug>.<tenant_base> or <slug>.localhost)
            slug = None
            if host.endswith(f".{tenant_base}"):
                slug = host[: -(len(tenant_base) + 1)]
            elif host.endswith('.localhost'):
                slug = host[: -len('.localhost')]

            if slug and '.' not in slug:
                org = (
                    Organization.objects.select_related('subscription__plan')
                    .filter(slug=slug)
                    .first()
                )
                if org:
                    return org, None
            return None, None

    def _build_client_url(self, request, host: str, base_domain: str, client_sub: str, port: str) -> str:
        return build_portal_base_url(request, client_sub) + '/'
