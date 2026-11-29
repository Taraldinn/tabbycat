from typing import Any, Dict

from saas.schema import PUBLIC_SCHEMA, get_current_schema, schema_context


def get_organization_limits(organization) -> Dict[str, Any]:
    """Read subscription plan + Individual Tournament grant limits from the public schema."""
    from saas_billing.models import TenantTournamentRecord, TournamentPackageGrant

    limits: Dict[str, Any] = {
        'plan_name': 'No Active Plan',
        'package_type': 'SUBSCRIPTION',
        'subscription_status': 'NONE',
        'is_valid': True,
        'max_tournaments': 0,
        'max_teams_per_tournament': 0,
        'max_custom_domains': 0,
        'available_tournament_credits': 0,
        'active_individual_grants': 0,
        'tracked_active_tournaments': 0,
    }

    available_grants = list(
        TournamentPackageGrant.objects.select_related('plan').filter(
            organization=organization,
            status=TournamentPackageGrant.Status.AVAILABLE,
        )
    )
    in_use_grants = list(
        TournamentPackageGrant.objects.select_related('plan').filter(
            organization=organization,
            status=TournamentPackageGrant.Status.IN_USE,
        )
    )
    tracked_active = TenantTournamentRecord.objects.filter(
        organization=organization,
        is_deactivated=False,
    ).count()

    limits['available_tournament_credits'] = len(available_grants)
    limits['active_individual_grants'] = len(in_use_grants)
    limits['tracked_active_tournaments'] = tracked_active

    sub = getattr(organization, 'subscription', None)
    grant_custom_domains = max(
        [g.plan.max_custom_domains for g in (available_grants + in_use_grants)],
        default=0,
    )
    grant_teams = max(
        [g.plan.max_teams_per_tournament for g in (available_grants + in_use_grants)],
        default=0,
    )

    if sub is not None:
        plan = sub.plan
        sub_valid = sub.is_currently_valid()
        limits.update({
            'plan_name': plan.name,
            'package_type': plan.package_type,
            'subscription_status': sub.status,
            'is_valid': sub_valid or bool(available_grants or in_use_grants),
            'max_tournaments': plan.max_tournaments if sub_valid else 0,
            'max_teams_per_tournament': plan.max_teams_per_tournament if sub_valid else grant_teams,
            'max_custom_domains': max(plan.max_custom_domains if sub_valid else 0, grant_custom_domains),
        })
    else:
        limits.update({
            'is_valid': bool(available_grants or in_use_grants),
            'max_teams_per_tournament': grant_teams,
            'max_custom_domains': grant_custom_domains,
        })
        if available_grants or in_use_grants:
            limits['plan_name'] = 'Individual Tournament Package'
            limits['package_type'] = 'INDIVIDUAL_TOURNAMENT'
            limits['subscription_status'] = 'ACTIVE'

    return limits


def get_tenant_tournament_count(organization) -> int:
    """Count tournaments inside an organization's isolated schema."""
    if not organization.db_provisioned:
        return 0
    with schema_context(organization.schema_name, tenant=organization):
        from tournaments.models import Tournament

        return Tournament.objects.count()


def get_tenant_usage(organization) -> Dict[str, Any]:
    from saas.lifecycle import can_create_tenant_tournament

    limits = get_organization_limits(organization)
    tournament_count = get_tenant_tournament_count(organization)
    custom_domain_count = organization.domains.filter(is_custom=True).exclude(status='DISABLED').count()
    can_create, _source, _reason = can_create_tenant_tournament(organization)
    return {
        **limits,
        'tournament_count': tournament_count,
        'custom_domain_count': custom_domain_count,
        'can_create_tournament': can_create,
        'can_add_custom_domain': (
            limits['max_custom_domains'] > 0 and custom_domain_count < limits['max_custom_domains']
        ),
    }


def current_schema_is_tenant() -> bool:
    return get_current_schema() != PUBLIC_SCHEMA
