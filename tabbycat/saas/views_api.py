from django.http import JsonResponse
from django.views.decorators.http import require_GET

from saas.models import ORG_SLUG_RE, RESERVED_SLUGS, Organization, OrganizationDomain
from saas.urls_helper import get_domain_context


@require_GET
def check_slug_availability(request):
    raw_slug = (request.GET.get('slug') or '').strip().lower()
    ctx = get_domain_context(request)
    tenant_base = ctx['tenant_base_domain']
    port_suffix = ctx.get('port_suffix', '')
    display_base = f"{tenant_base}{port_suffix}" if port_suffix else tenant_base
    scheme = ctx.get('scheme', 'https')

    if not raw_slug:
        return JsonResponse({
            'available': False,
            'slug': '',
            'error': 'Please enter a subdomain slug.',
        })

    if not ORG_SLUG_RE.match(raw_slug):
        return JsonResponse({
            'available': False,
            'slug': raw_slug,
            'error': 'Slug must be 1–48 lowercase letters, numbers, or hyphens (cannot start or end with a hyphen).',
        })

    if raw_slug in RESERVED_SLUGS:
        return JsonResponse({
            'available': False,
            'slug': raw_slug,
            'error': f"The subdomain '{raw_slug}' is reserved by the platform.",
        })

    if Organization.objects.filter(slug=raw_slug).exists():
        return JsonResponse({
            'available': False,
            'slug': raw_slug,
            'error': f"Subdomain '{raw_slug}' is already taken.",
        })

    expected_domain = f"{raw_slug}.{tenant_base}"
    if OrganizationDomain.objects.filter(domain=expected_domain).exists():
        return JsonResponse({
            'available': False,
            'slug': raw_slug,
            'error': f"Domain '{expected_domain}' is already in use.",
        })

    return JsonResponse({
        'available': True,
        'slug': raw_slug,
        'tenant_base': display_base,
        'full_domain': f"{raw_slug}.{display_base}",
        'url': f"{scheme}://{raw_slug}.{display_base}",
        'message': f"✓ '{raw_slug}.{display_base}' is available!",
    })
