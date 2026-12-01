from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render
from django.templatetags.static import static

from saas.models import PlatformConfig
from saas.schema import public_schema_context
from saas.urls_helper import build_portal_base_url, get_domain_context
from saas_billing.models import SubscriptionPlan


def landing_page(request):
    with public_schema_context():
        individual_plans = list(
            SubscriptionPlan.objects.filter(
                is_active=True,
                package_type=SubscriptionPlan.PackageType.INDIVIDUAL_TOURNAMENT,
            ).order_by('sort_order', 'price_bdt')
        )
        config = PlatformConfig.get_solo()

    ctx = get_domain_context(request)
    client_sub = getattr(settings, 'SAAS_CLIENT_SUBDOMAIN', 'client').lower()
    client_base = build_portal_base_url(request, client_sub)
    tenant_base = (
        f"{ctx['tenant_base_domain']}{ctx['port_suffix']}"
        if ctx['is_local']
        else ctx['tenant_base_domain']
    )
    canonical_url = request.build_absolute_uri('/')
    og_image_url = request.build_absolute_uri(static('logo-social.png'))
    return render(request, 'saas/landing.html', {
        'individual_plans': individual_plans,
        'config': config,
        'client_base': client_base,
        'tenant_base': tenant_base,
        'canonical_url': canonical_url,
        'og_image_url': og_image_url,
    })


def robots_txt(request):
    sitemap_url = request.build_absolute_uri('/sitemap.xml')
    content = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        f"Sitemap: {sitemap_url}\n"
    )
    return HttpResponse(content, content_type='text/plain; charset=utf-8')


def sitemap_xml(request):
    base_url = request.build_absolute_uri('/').rstrip('/')
    client_sub = getattr(settings, 'SAAS_CLIENT_SUBDOMAIN', 'client').lower()
    client_base = build_portal_base_url(request, client_sub)
    urls = [
        (f"{base_url}/", "1.0", "weekly"),
        (f"{client_base}/register/", "0.8", "monthly"),
        (f"{client_base}/login/", "0.6", "monthly"),
    ]
    items = "\n".join(
        f"  <url><loc>{loc}</loc><changefreq>{freq}</changefreq><priority>{prio}</priority></url>"
        for loc, prio, freq in urls
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{items}\n"
        "</urlset>\n"
    )
    return HttpResponse(xml, content_type='application/xml; charset=utf-8')
