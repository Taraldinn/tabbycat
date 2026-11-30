from saas.urls_helper import get_domain_context


def saas_context(request):
    try:
        ctx = get_domain_context(request)
        port_suffix = ctx.get('port_suffix', '')
        tenant_base = f"{ctx['tenant_base_domain']}{port_suffix}" if port_suffix else ctx['tenant_base_domain']
        return {
            'tenant_base': tenant_base,
            'tenant_base_domain': ctx['tenant_base_domain'],
            'saas_scheme': ctx.get('scheme', 'https'),
        }
    except Exception:
        return {
            'tenant_base': 'example.com',
            'tenant_base_domain': 'example.com',
            'saas_scheme': 'https',
        }
