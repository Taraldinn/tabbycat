from django.conf import settings
from django.shortcuts import render

from saas.models import PlatformConfig
from saas.schema import public_schema_context
from saas.urls_helper import build_portal_base_url, get_domain_context
from saas_billing.models import SubscriptionPlan


def landing_page(request):
    with public_schema_context():
        plans = list(
            SubscriptionPlan.objects.filter(
                is_active=True,
                package_type=SubscriptionPlan.PackageType.SUBSCRIPTION,
            ).order_by('sort_order', 'price_bdt')
        )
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
    return render(request, 'saas/landing.html', {
        'plans': plans,
        'individual_plans': individual_plans,
        'config': config,
        'client_base': client_base,
        'tenant_base': tenant_base,
    })
