from django import forms
from django.contrib.auth import get_user_model

from saas.models import Organization, OrganizationDomain, PlatformConfig, validate_org_slug
from saas_billing.models import SubscriptionPlan

User = get_user_model()


class CreateOrganizationForm(forms.Form):
    name = forms.CharField(max_length=150, label='Organization Name')
    slug = forms.SlugField(max_length=50, validators=[validate_org_slug], label='Subdomain Slug')
    contact_email = forms.EmailField(label='Contact Email')
    existing_owner = forms.ModelChoiceField(
        queryset=User.objects.order_by('username'),
        required=False,
        label='Existing Owner Account (optional)',
        help_text='Select an existing platform user, or leave blank to create a new owner user below.',
    )
    new_owner_username = forms.CharField(max_length=150, required=False, label='New Owner Username')
    new_owner_password = forms.CharField(
        widget=forms.PasswordInput,
        required=False,
        label='New Owner Password',
    )
    tenant_admin_username = forms.CharField(max_length=150, initial='admin', label='Tenant Tab Admin Username')
    tenant_admin_password = forms.CharField(
        widget=forms.PasswordInput,
        initial='changeme123',
        label='Tenant Tab Admin Password',
    )
    plan = forms.ModelChoiceField(
        queryset=SubscriptionPlan.objects.filter(is_active=True).order_by('sort_order'),
        required=False,
        label='Initial Subscription Plan',
    )
    provision_now = forms.BooleanField(initial=True, required=False, label='Provision isolated schema immediately')
    notes = forms.CharField(widget=forms.Textarea(attrs={'rows': 2}), required=False)

    def clean_slug(self):
        slug = self.cleaned_data['slug'].strip().lower()
        if Organization.objects.filter(slug=slug).exists():
            raise forms.ValidationError("An organization with this slug already exists.")
        return slug

    def clean(self):
        cleaned = super().clean()
        existing_owner = cleaned.get('existing_owner')
        new_username = (cleaned.get('new_owner_username') or '').strip()
        new_password = cleaned.get('new_owner_password') or ''
        if not existing_owner:
            if not new_username or not new_password:
                raise forms.ValidationError(
                    "Either choose an existing owner account or provide both new owner username and password."
                )
            if User.objects.filter(username=new_username).exists():
                raise forms.ValidationError(f"Platform username '{new_username}' already exists.")
        return cleaned


class OrganizationEditForm(forms.ModelForm):
    class Meta:
        model = Organization
        fields = ['name', 'contact_email', 'status', 'notes']


class AddDomainForm(forms.Form):
    organization = forms.ModelChoiceField(queryset=Organization.objects.order_by('name'))
    domain = forms.CharField(max_length=255)
    is_custom = forms.BooleanField(initial=True, required=False)
    activate_immediately = forms.BooleanField(initial=True, required=False)
    is_primary = forms.BooleanField(initial=False, required=False)

    def clean_domain(self):
        domain = self.cleaned_data['domain'].strip().lower()
        if OrganizationDomain.objects.filter(domain=domain).exists():
            raise forms.ValidationError("This domain is already registered.")
        return domain


class SubscriptionPlanForm(forms.ModelForm):
    class Meta:
        model = SubscriptionPlan
        fields = [
            'name',
            'slug',
            'package_type',
            'tagline',
            'price_bdt',
            'billing_cycle_days',
            'max_tournaments',
            'tournaments_granted',
            'max_teams_per_tournament',
            'max_custom_domains',
            'name_lock_days',
            'auto_deactivate_days',
            'is_trial',
            'is_active',
            'sort_order',
        ]


class PlatformConfigForm(forms.ModelForm):
    smtp_password = forms.CharField(
        required=False,
        widget=forms.PasswordInput(attrs={'placeholder': 'Leave blank to keep existing password'}),
        label='SMTP Password',
    )

    class Meta:
        model = PlatformConfig
        fields = [
            'registration_mode',
            'default_trial_days',
            'enforce_subscription_access',
            'bkash_number',
            'nagad_number',
            'rocket_number',
            'bank_details',
            'payment_instructions',
            'smtp_enabled',
            'smtp_host',
            'smtp_port',
            'smtp_use_tls',
            'smtp_use_ssl',
            'smtp_username',
            'smtp_password',
            'smtp_from_email',
        ]

    def clean_smtp_password(self):
        pw = self.cleaned_data.get('smtp_password')
        if not pw and self.instance and self.instance.pk:
            return self.instance.smtp_password
        return pw


class TestSMTPForm(forms.Form):
    recipient_email = forms.EmailField(label='Test Recipient Email')


class ResetTenantAdminPasswordForm(forms.Form):
    username = forms.CharField(max_length=150, initial='admin')
    new_password = forms.CharField(widget=forms.PasswordInput, min_length=6)
