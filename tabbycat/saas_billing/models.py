from datetime import timedelta

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from saas.models import Organization, SaaSAuditLog


class SubscriptionPlan(models.Model):
    class PackageType(models.TextChoices):
        SUBSCRIPTION = 'SUBSCRIPTION', _('Present System (Organization Subscription)')
        INDIVIDUAL_TOURNAMENT = 'INDIVIDUAL_TOURNAMENT', _('Individual Tournament Package')

    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=50, unique=True)
    package_type = models.CharField(
        max_length=30,
        choices=PackageType.choices,
        default=PackageType.SUBSCRIPTION,
    )
    tagline = models.CharField(max_length=200, blank=True)
    price_bdt = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    billing_cycle_days = models.PositiveIntegerField(
        default=30,
        help_text="Subscription validity in days (for Present System) or tournament duration.",
    )
    max_tournaments = models.PositiveIntegerField(
        default=1,
        help_text="For Present System: max active tournaments (0 means unlimited).",
    )
    tournaments_granted = models.PositiveIntegerField(
        default=1,
        help_text="For Individual Tournament Package: number of tournament licenses granted per purchase.",
    )
    max_teams_per_tournament = models.PositiveIntegerField(default=0, help_text="0 means unlimited")
    max_custom_domains = models.PositiveIntegerField(default=0, help_text="0 means none allowed unless plan grants >0")
    name_lock_days = models.PositiveIntegerField(
        default=30,
        help_text="Days after tournament creation before renaming is blocked (0 = no lock).",
    )
    auto_deactivate_days = models.PositiveIntegerField(
        default=90,
        help_text="Days after tournament creation before tournament is automatically deactivated (0 = never).",
    )
    is_trial = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['package_type', 'sort_order', 'price_bdt', 'id']

    def __str__(self):
        return f"{self.name} (৳{self.price_bdt})"

    @property
    def is_individual_package(self) -> bool:
        return self.package_type == self.PackageType.INDIVIDUAL_TOURNAMENT


class OrganizationSubscription(models.Model):
    class Status(models.TextChoices):
        TRIAL = 'TRIAL', _('Trial')
        ACTIVE = 'ACTIVE', _('Active')
        EXPIRED = 'EXPIRED', _('Expired')
        CANCELLED = 'CANCELLED', _('Cancelled')

    organization = models.OneToOneField(
        Organization,
        on_delete=models.CASCADE,
        related_name='subscription',
    )
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name='subscriptions')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.TRIAL)
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.organization.slug} -> {self.plan.name} ({self.status})"

    def is_currently_valid(self) -> bool:
        if self.status not in {self.Status.TRIAL, self.Status.ACTIVE}:
            return False
        if self.ends_at and self.ends_at < timezone.now():
            return False
        return True

    @classmethod
    def activate_for_plan(cls, organization: Organization, plan: SubscriptionPlan, is_trial: bool = False):
        now = timezone.now()
        sub, created = cls.objects.get_or_create(
            organization=organization,
            defaults={
                'plan': plan,
                'status': cls.Status.TRIAL if is_trial else cls.Status.ACTIVE,
                'starts_at': now,
                'ends_at': now + timedelta(days=plan.billing_cycle_days),
            },
        )
        if not created:
            base_start = sub.ends_at if (sub.ends_at and sub.ends_at > now and sub.plan_id == plan.id) else now
            sub.plan = plan
            sub.status = cls.Status.TRIAL if is_trial else cls.Status.ACTIVE
            if base_start == now:
                sub.starts_at = now
            sub.ends_at = base_start + timedelta(days=plan.billing_cycle_days)
            sub.save()
        return sub


class PaymentRequest(models.Model):
    class Method(models.TextChoices):
        BKASH = 'BKASH', _('bKash')
        NAGAD = 'NAGAD', _('Nagad')
        ROCKET = 'ROCKET', _('Rocket')
        BANK = 'BANK', _('Bank Transfer')

    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending Verification')
        APPROVED = 'APPROVED', _('Approved')
        REJECTED = 'REJECTED', _('Rejected')

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='payment_requests',
    )
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name='payment_requests')
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='submitted_payments',
    )
    payment_method = models.CharField(max_length=20, choices=Method.choices, default=Method.BKASH)
    amount_bdt = models.DecimalField(max_digits=10, decimal_places=2)
    transaction_id = models.CharField(max_length=100)
    sender_number = models.CharField(max_length=40)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='reviewed_payments',
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    admin_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.organization.slug} | {self.payment_method} {self.transaction_id} ({self.status})"

    @transaction.atomic
    def approve(self, reviewer, admin_note: str = ''):
        if self.status != self.Status.PENDING:
            return False
        self.status = self.Status.APPROVED
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.admin_note = admin_note
        self.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'admin_note'])

        if self.plan.is_individual_package:
            count = max(1, self.plan.tournaments_granted)
            for _ in range(count):
                TournamentPackageGrant.objects.create(
                    organization=self.organization,
                    plan=self.plan,
                    payment_request=self,
                )
        else:
            OrganizationSubscription.activate_for_plan(self.organization, self.plan, is_trial=False)

        SaaSAuditLog.objects.create(
            actor=reviewer,
            organization=self.organization,
            action='payment.approved',
            details={
                'payment_id': self.id,
                'plan': self.plan.slug,
                'package_type': self.plan.package_type,
                'method': self.payment_method,
                'amount_bdt': str(self.amount_bdt),
                'transaction_id': self.transaction_id,
            },
        )
        return True

    @transaction.atomic
    def reject(self, reviewer, admin_note: str = ''):
        if self.status != self.Status.PENDING:
            return False
        self.status = self.Status.REJECTED
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.admin_note = admin_note
        self.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'admin_note'])
        SaaSAuditLog.objects.create(
            actor=reviewer,
            organization=self.organization,
            action='payment.rejected',
            details={
                'payment_id': self.id,
                'transaction_id': self.transaction_id,
                'admin_note': admin_note,
            },
        )
        return True


class TournamentPackageGrant(models.Model):
    """Per-tournament license granted by purchasing an Individual Tournament Package."""

    class Status(models.TextChoices):
        AVAILABLE = 'AVAILABLE', _('Available')
        IN_USE = 'IN_USE', _('Active on Tournament')
        EXPIRED = 'EXPIRED', _('Expired / Deactivated')

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='tournament_grants',
    )
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name='tournament_grants')
    payment_request = models.ForeignKey(
        PaymentRequest,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='tournament_grants',
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.AVAILABLE)
    granted_at = models.DateTimeField(auto_now_add=True)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['granted_at', 'id']

    def __str__(self):
        return f"{self.organization.slug} | {self.plan.name} ({self.status})"


class TenantTournamentRecord(models.Model):
    """Public-schema tracking record for every tournament created inside a tenant schema.
    Enforces 1-month (30-day) name-change lock and 3-month (90-day) auto-deactivation
    even if a tournament is deleted or edited from inside the tenant schema.
    """

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='tournament_records',
    )
    tenant_tournament_id = models.PositiveIntegerField()
    initial_name = models.CharField(max_length=150)
    initial_short_name = models.CharField(max_length=50, blank=True)
    initial_slug = models.CharField(max_length=100)
    package_grant = models.OneToOneField(
        TournamentPackageGrant,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='tournament_record',
    )
    created_at = models.DateTimeField(default=timezone.now)
    name_locked_at = models.DateTimeField(null=True, blank=True)
    deactivate_at = models.DateTimeField(null=True, blank=True)
    is_deactivated = models.BooleanField(default=False)
    deactivated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'tenant_tournament_id'],
                name='uniq_org_tenant_tournament_id',
            ),
        ]

    def __str__(self):
        return f"{self.organization.slug} / {self.initial_slug} (#{self.tenant_tournament_id})"

    def is_name_locked(self, now=None) -> bool:
        now = now or timezone.now()
        return bool(self.name_locked_at and now >= self.name_locked_at)

    def should_deactivate(self, now=None) -> bool:
        now = now or timezone.now()
        return bool(self.deactivate_at and now >= self.deactivate_at)
