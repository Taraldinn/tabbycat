from datetime import timedelta
from typing import Optional, Tuple

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from saas.models import Organization, SaaSAuditLog
from saas.schema import public_schema_context, schema_context


def can_create_tenant_tournament(organization: Organization) -> Tuple[bool, Optional[str], str]:
    """Check whether an organization can create another tournament under the Per-Tournament License or Subscription model."""
    with public_schema_context():
        from saas_billing.models import (
            OrganizationSubscription,
            TenantTournamentRecord,
            TournamentPackageGrant,
        )

        has_grant = TournamentPackageGrant.objects.filter(
            organization=organization,
            status=TournamentPackageGrant.Status.AVAILABLE,
        ).exists()
        if has_grant:
            return True, 'individual_grant', ''

        sub = (
            OrganizationSubscription.objects.select_related('plan')
            .filter(organization=organization)
            .first()
        )
        if sub is not None and not sub.plan.is_individual_package and sub.is_currently_valid():
            max_t = sub.plan.max_tournaments
            if max_t == 0:
                return True, 'subscription', ''
            active_count = TenantTournamentRecord.objects.filter(
                organization=organization,
                is_deactivated=False,
            ).count()
            if active_count < max_t:
                return True, 'subscription', ''
            return (
                False,
                None,
                f"Your {sub.plan.name} plan allows up to {max_t} active tournament(s).",
            )

        return (
            False,
            None,
            "No available tournament license credit. "
            "Please purchase an Individual Tournament Package in the Client Portal before creating a tournament.",
        )


def record_tournament_created(organization: Organization, tournament) -> None:
    """Create a public-schema TenantTournamentRecord for lifecycle enforcement and
    consume an Individual Tournament grant if needed.
    """
    now = timezone.now()
    with public_schema_context():
        from saas_billing.models import TenantTournamentRecord, TournamentPackageGrant

        if TenantTournamentRecord.objects.filter(
            organization=organization,
            tenant_tournament_id=tournament.pk,
        ).exists():
            return

        grant = None
        name_lock_days = 30
        auto_deactivate_days = 90

        grant = (
            TournamentPackageGrant.objects.select_related('plan')
            .filter(
                organization=organization,
                status=TournamentPackageGrant.Status.AVAILABLE,
            )
            .order_by('granted_at', 'id')
            .first()
        )
        if grant is not None:
            grant.status = TournamentPackageGrant.Status.IN_USE
            grant.consumed_at = now
            grant.save(update_fields=['status', 'consumed_at'])
            name_lock_days = grant.plan.name_lock_days
            auto_deactivate_days = grant.plan.auto_deactivate_days

        TenantTournamentRecord.objects.create(
            organization=organization,
            tenant_tournament_id=tournament.pk,
            initial_name=tournament.name,
            initial_short_name=tournament.short_name or '',
            initial_slug=tournament.slug,
            package_grant=grant,
            created_at=now,
            name_locked_at=now + timedelta(days=name_lock_days) if name_lock_days > 0 else None,
            deactivate_at=now + timedelta(days=auto_deactivate_days) if auto_deactivate_days > 0 else None,
        )


def validate_tournament_update(organization: Organization, tournament) -> None:
    """Enforce 1-month name-change restriction and block reactivation after 3-month expiry."""
    if tournament.pk is None:
        return

    with schema_context(organization.schema_name, tenant=organization):
        from tournaments.models import Tournament

        existing = (
            Tournament.objects.filter(pk=tournament.pk)
            .values('name', 'short_name', 'slug', 'active')
            .first()
        )
    if existing is None:
        return

    with public_schema_context():
        from saas_billing.models import TenantTournamentRecord

        record = TenantTournamentRecord.objects.filter(
            organization=organization,
            tenant_tournament_id=tournament.pk,
        ).first()

    if record is None:
        return

    now = timezone.now()
    if record.is_name_locked(now):
        name_changed = (
            tournament.name != existing['name']
            or (tournament.short_name or '') != (existing['short_name'] or '')
            or tournament.slug != existing['slug']
        )
        if name_changed:
            raise ValidationError(
                "Tournament name, short name, and slug cannot be changed after 1 month (30 days) of creation."
            )

    if (record.is_deactivated or record.should_deactivate(now)) and tournament.active and not existing['active']:
        raise ValidationError(
            "This tournament was deactivated after 3 months and cannot be reactivated."
        )


def deactivate_expired_tournaments_for_org(organization: Organization) -> int:
    """Deactivate any tournaments in this organization that have passed their 3-month expiry."""
    if not organization.db_provisioned:
        return 0
    now = timezone.now()
    with public_schema_context():
        from saas_billing.models import TenantTournamentRecord, TournamentPackageGrant

        due_records = list(
            TenantTournamentRecord.objects.select_related('package_grant')
            .filter(
                organization=organization,
                is_deactivated=False,
                deactivate_at__isnull=False,
                deactivate_at__lte=now,
            )
        )
    if not due_records:
        return 0

    tournament_ids = [r.tenant_tournament_id for r in due_records]
    with schema_context(organization.schema_name, tenant=organization):
        from tournaments.models import Tournament

        slugs = list(Tournament.objects.filter(pk__in=tournament_ids).values_list('slug', flat=True))
        Tournament.objects.filter(pk__in=tournament_ids, active=True).update(active=False)
        for slug in slugs:
            cache.delete(f"{slug}_object")

    with public_schema_context():
        with transaction.atomic():
            for rec in due_records:
                rec.is_deactivated = True
                rec.deactivated_at = now
                rec.save(update_fields=['is_deactivated', 'deactivated_at'])
                if rec.package_grant_id:
                    TournamentPackageGrant.objects.filter(pk=rec.package_grant_id).update(
                        status=TournamentPackageGrant.Status.EXPIRED
                    )
            SaaSAuditLog.objects.create(
                organization=organization,
                action='tournament.auto_deactivated',
                details={'count': len(due_records), 'tournament_ids': tournament_ids},
            )
    return len(due_records)


def deactivate_all_expired_tournaments() -> int:
    """Iterate all provisioned organizations and deactivate expired tournaments."""
    with public_schema_context():
        orgs = list(Organization.objects.filter(db_provisioned=True))
    total = 0
    for org in orgs:
        total += deactivate_expired_tournaments_for_org(org)
    return total
