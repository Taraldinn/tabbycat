import re
import secrets

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from saas.schema import slug_to_schema_name

RESERVED_SLUGS = frozenset({
    'admin', 'client', 'www', 'api', 'static', 'media', 'public',
    'localhost', 'mail', 'smtp', 'support', 'billing', 'database',
    'accounts', 'app', 'root', 'ws', 'assets', 'health', 'status',
})

ORG_SLUG_RE = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?$')
DOMAIN_RE = re.compile(r'^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')


def validate_org_slug(value: str) -> None:
    slug = (value or '').strip().lower()
    if not ORG_SLUG_RE.match(slug):
        raise ValidationError(
            _("Subdomain slug must be 1–48 lowercase letters, digits, or hyphens, and cannot start or end with a hyphen.")
        )
    if slug in RESERVED_SLUGS:
        raise ValidationError(_("The subdomain '%(slug)s' is reserved by the platform."), params={'slug': slug})


def validate_domain_name(value: str) -> None:
    domain = (value or '').strip().lower()
    if not DOMAIN_RE.match(domain):
        raise ValidationError(_("Enter a valid domain name (e.g. tab.example.org)."))


class Organization(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending Approval')
        ACTIVE = 'ACTIVE', _('Active')
        SUSPENDED = 'SUSPENDED', _('Suspended')
        REJECTED = 'REJECTED', _('Rejected')

    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=50, unique=True, validators=[validate_org_slug])
    schema_name = models.CharField(max_length=63, unique=True, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='owned_organizations',
    )
    contact_email = models.EmailField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    db_provisioned = models.BooleanField(default=False)
    last_migrated_at = models.DateTimeField(null=True, blank=True)
    initial_admin_username = models.CharField(max_length=150, default='admin')
    initial_admin_password_hash = models.CharField(max_length=128, blank=True, default='', editable=False)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='approved_organizations',
    )

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.slug})"

    def save(self, *args, **kwargs):
        self.slug = (self.slug or '').strip().lower()
        validate_org_slug(self.slug)
        if not self.schema_name:
            self.schema_name = slug_to_schema_name(self.slug)
        super().save(*args, **kwargs)

    @property
    def default_subdomain(self) -> str:
        base = getattr(settings, 'TENANT_BASE_DOMAIN', 'example.com')
        return f"{self.slug}.{base}"

    def get_primary_domain(self) -> str:
        primary = self.domains.filter(
            status=OrganizationDomain.Status.ACTIVE,
            is_primary=True,
        ).first()
        if primary:
            return primary.domain
        return self.default_subdomain

    def get_primary_url(self, scheme: str = 'http', port: str = '') -> str:
        host = self.get_primary_domain()
        if port and ':' not in host:
            host = f"{host}:{port}"
        return f"{scheme}://{host}/"

    def ensure_system_domain(self):
        domain_name = self.default_subdomain.lower()
        has_primary = self.domains.filter(is_primary=True, status=OrganizationDomain.Status.ACTIVE).exists()
        obj, created = OrganizationDomain.objects.get_or_create(
            domain=domain_name,
            defaults={
                'organization': self,
                'is_custom': False,
                'is_primary': not has_primary,
                'status': OrganizationDomain.Status.ACTIVE,
                'verified_at': timezone.now(),
            },
        )
        return obj


class OrganizationDomain(models.Model):
    class Status(models.TextChoices):
        PENDING_DNS = 'PENDING_DNS', _('Pending DNS Verification')
        ACTIVE = 'ACTIVE', _('Active')
        DISABLED = 'DISABLED', _('Disabled')

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='domains',
    )
    domain = models.CharField(max_length=255, unique=True, validators=[validate_domain_name])
    is_primary = models.BooleanField(default=False)
    is_custom = models.BooleanField(default=True)
    verification_token = models.CharField(max_length=64, editable=False, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING_DNS)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_primary', 'is_custom', 'domain']

    def __str__(self):
        return f"{self.domain} -> {self.organization.slug}"

    def save(self, *args, **kwargs):
        self.domain = (self.domain or '').strip().lower()
        if not self.verification_token:
            self.verification_token = f"tabbycat-verify={secrets.token_hex(16)}"
        super().save(*args, **kwargs)
        if self.is_primary and self.status == self.Status.ACTIVE:
            OrganizationDomain.objects.filter(
                organization=self.organization,
                is_primary=True,
            ).exclude(pk=self.pk).update(is_primary=False)


class PlatformConfig(models.Model):
    class RegistrationMode(models.TextChoices):
        APPROVAL_REQUIRED = 'APPROVAL_REQUIRED', _('Admin Approval Required')
        INSTANT_TRIAL = 'INSTANT_TRIAL', _('Instant Trial Provisioning')

    registration_mode = models.CharField(
        max_length=30,
        choices=RegistrationMode.choices,
        default=RegistrationMode.APPROVAL_REQUIRED,
    )
    default_trial_days = models.PositiveIntegerField(default=14)
    enforce_subscription_access = models.BooleanField(default=False)
    bkash_number = models.CharField(max_length=40, default='01700-000000 (Personal/Merchant)')
    nagad_number = models.CharField(max_length=40, default='01800-000000 (Personal/Merchant)')
    rocket_number = models.CharField(max_length=40, default='01900-0000000')
    bank_details = models.TextField(
        blank=True,
        default='Bank: Dutch-Bangla Bank PLC\nAccount Name: Tabbycat SaaS\nAccount No: 123.456.7890',
    )
    payment_instructions = models.TextField(
        blank=True,
        default='Send the plan fee via bKash, Nagad, Rocket, or Bank transfer and submit your Transaction ID & sender number below. Your subscription activates once verified by the platform admin.',
    )
    smtp_enabled = models.BooleanField(
        default=True,
        help_text=_('Enable global SMTP mailing for all organizations and packages.'),
    )
    smtp_host = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text=_('Global SMTP host (leave blank to use environment EMAIL_HOST).'),
    )
    smtp_port = models.PositiveIntegerField(default=587)
    smtp_use_tls = models.BooleanField(default=True)
    smtp_use_ssl = models.BooleanField(default=False)
    smtp_username = models.CharField(max_length=255, blank=True, default='')
    smtp_password = models.CharField(max_length=255, blank=True, default='')
    smtp_from_email = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text=_('Global default From email (e.g. Tabbycat <noreply@yourdomain.com>).'),
    )
    footer_brand_name = models.CharField(
        max_length=120,
        default='Tabbycat SaaS',
        help_text=_('Brand name displayed in the landing and tenant footers.'),
    )
    footer_tagline = models.CharField(
        max_length=255,
        blank=True,
        default='Multi-Tenant Debate Tabulation Platform',
        help_text=_('Short tagline shown next to the brand name in the SaaS landing footer.'),
    )
    footer_description = models.TextField(
        blank=True,
        default='',
        help_text=_('Optional description shown in the left column of the tenant tournament footer.'),
    )
    footer_promo_heading = models.CharField(
        max_length=120,
        blank=True,
        default='Still timing debates with the stopwatch app?',
        help_text=_('Heading for the middle column in the tenant tournament footer.'),
    )
    footer_promo_text = models.TextField(
        blank=True,
        default='',
        help_text=_('Custom text for the middle column in the tenant footer (leave blank to use default timekeeping links).'),
    )
    footer_org_heading = models.CharField(
        max_length=120,
        blank=True,
        default='Our Organisation',
        help_text=_('Heading for the organisation column in the tenant footer.'),
    )
    footer_org_name = models.CharField(
        max_length=120,
        blank=True,
        default='Tabbycat Debate Association',
        help_text=_('Organisation name linked in the footer.'),
    )
    footer_org_url = models.URLField(
        blank=True,
        default='https://tabbycat-debate.org/',
        help_text=_('Organisation website URL.'),
    )
    footer_org_text = models.TextField(
        blank=True,
        default='',
        help_text=_('Optional custom organisation description (leave blank to use default).'),
    )
    footer_support_email = models.EmailField(
        blank=True,
        default='',
        help_text=_('Optional support email shown in the footer.'),
    )
    footer_support_url = models.URLField(
        blank=True,
        default='https://tabbycat.readthedocs.io/en/stable/about/support.html',
        help_text=_('Support link URL (leave blank to hide).'),
    )
    footer_docs_url = models.URLField(
        blank=True,
        default='https://tabbycat.readthedocs.io/en/stable/',
        help_text=_('Documentation link URL (leave blank to hide).'),
    )
    footer_github_url = models.URLField(
        blank=True,
        default='https://github.com/TabbycatDebate/tabbycat/',
        help_text=_('GitHub link URL (leave blank to hide).'),
    )
    footer_facebook_url = models.URLField(
        blank=True,
        default='https://www.facebook.com/TabbycatDebate/',
        help_text=_('Facebook link URL (leave blank to hide).'),
    )
    footer_copyright = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text=_('Optional copyright / bottom notice shown in the footer.'),
    )
    footer_show_tabbycat_credits = models.BooleanField(
        default=True,
        help_text=_('Show Tabbycat version, OpenCollective donation text, and "Set Up A Copy" link in the tenant footer.'),
    )
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def get_solo(cls) -> 'PlatformConfig':
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return f"PlatformConfig ({self.registration_mode})"


class SaaSAuditLog(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='saas_audit_logs',
    )
    organization = models.ForeignKey(
        Organization,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='audit_logs',
    )
    action = models.CharField(max_length=100)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.created_at}] {self.action}"
