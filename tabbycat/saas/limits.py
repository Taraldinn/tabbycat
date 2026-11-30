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

    grant_custom_domains = max(
        [g.plan.max_custom_domains for g in (available_grants + in_use_grants)],
        default=0,
    )
    grant_teams = max(
        [g.plan.max_teams_per_tournament for g in (available_grants + in_use_grants)],
        default=0,
    )

    primary_plan = (available_grants[0].plan if available_grants
                    else (in_use_grants[0].plan if in_use_grants else None))

    if primary_plan is not None:
        limits.update({
            'plan_name': primary_plan.name,
            'package_type': 'INDIVIDUAL_TOURNAMENT',
            'subscription_status': 'ACTIVE' if available_grants else 'DEPLETED',
            'is_valid': True,
            'max_tournaments': len(available_grants) + len(in_use_grants),
            'max_teams_per_tournament': grant_teams,
            'max_custom_domains': grant_custom_domains,
        })
    else:
        from saas_billing.models import OrganizationSubscription

        sub = (
            OrganizationSubscription.objects.select_related('plan')
            .filter(organization=organization)
            .first()
        )
        if sub is not None and not sub.plan.is_individual_package:
            is_valid = sub.is_currently_valid()
            limits.update({
                'plan_name': sub.plan.name,
                'package_type': sub.plan.package_type,
                'subscription_status': sub.status,
                'is_valid': is_valid,
                'max_tournaments': sub.plan.max_tournaments,
                'max_teams_per_tournament': sub.plan.max_teams_per_tournament,
                'max_custom_domains': sub.plan.max_custom_domains if is_valid else 0,
            })
        else:
            limits.update({
                'plan_name': 'Per-Tournament License',
                'package_type': 'INDIVIDUAL_TOURNAMENT',
                'subscription_status': 'NONE',
                'is_valid': False,
                'max_tournaments': 0,
                'max_teams_per_tournament': 0,
                'max_custom_domains': 0,
            })

    total_grants = len(available_grants) + len(in_use_grants)
    if total_grants > 0:
        limits['tournament_limit_display'] = f"{len(in_use_grants)} / {total_grants} licenses used"
    else:
        limits['tournament_limit_display'] = "0 / 0 licenses (Buy credits)"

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
