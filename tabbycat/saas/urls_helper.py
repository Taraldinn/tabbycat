from django.conf import settings


def split_host_port(request):
    raw_host = request.get_host() or ''
    if ':' in raw_host:
        host, port = raw_host.split(':', 1)
    else:
        host, port = raw_host, ''
    return host.strip().lower(), port


def is_local_host(host: str) -> bool:
    return host in {'localhost', '127.0.0.1'} or host.endswith('.localhost')


def get_domain_context(request):
    """Return active scheme, base_domain, tenant_base_domain, and port_suffix
    based on whether the request came from localhost or a production domain.
    """
    host, port = split_host_port(request)
    scheme = 'https' if request.is_secure() else 'http'
    port_suffix = f":{port}" if port else ""

    if is_local_host(host):
        return {
            'is_local': True,
            'host': host,
            'port': port,
            'port_suffix': port_suffix,
            'scheme': scheme,
            'base_domain': 'localhost',
            'tenant_base_domain': 'localhost',
        }

    base_domain = getattr(settings, 'TABBYCAT_BASE_DOMAIN', 'example.com').lower()
    tenant_base = getattr(settings, 'TENANT_BASE_DOMAIN', base_domain).lower()
    return {
        'is_local': False,
        'host': host,
        'port': port,
        'port_suffix': port_suffix,
        'scheme': scheme,
        'base_domain': base_domain,
        'tenant_base_domain': tenant_base,
    }


def get_org_default_domain_for_request(request, org) -> str:
    ctx = get_domain_context(request)
    return f"{org.slug}.{ctx['tenant_base_domain']}"


def get_org_primary_domain_for_request(request, org) -> str:
    """Return custom active primary domain if set, else <slug>.localhost (local)
    or <slug>.<TENANT_BASE_DOMAIN> (production).
    """
    custom_primary = org.domains.filter(
        is_custom=True,
        is_primary=True,
        status='ACTIVE',
    ).first()
    if custom_primary:
        return custom_primary.domain
    return get_org_default_domain_for_request(request, org)


def build_org_url(request, org) -> str:
    ctx = get_domain_context(request)
    domain = get_org_primary_domain_for_request(request, org)
    host = f"{domain}{ctx['port_suffix']}" if ':' not in domain else domain
    return f"{ctx['scheme']}://{host}/"


def build_portal_base_url(request, subdomain: str) -> str:
    ctx = get_domain_context(request)
    return f"{ctx['scheme']}://{subdomain}.{ctx['base_domain']}{ctx['port_suffix']}"
