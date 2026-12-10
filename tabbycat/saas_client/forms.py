from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordResetForm
from django.urls import reverse

from saas.emails import send_client_password_reset_email
from saas.models import Organization, OrganizationDomain, validate_domain_name, validate_org_slug
from saas_billing.models import PaymentRequest

User = get_user_model()


class ClientRegistrationForm(forms.Form):
    def __init__(self, *args, tenant_base='example.com', **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['organization_slug'].help_text = f"Your Tabbycat site will live at {{slug}}.{tenant_base}"

    username = forms.CharField(max_length=150, label='Portal Username')
    email = forms.EmailField(label='Email Address')
    password = forms.CharField(widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}), min_length=6, label='Portal Password')
    organization_name = forms.CharField(max_length=150, label='Organization Name')
    organization_slug = forms.SlugField(
        max_length=50,
        validators=[validate_org_slug],
        label='Subdomain Slug',
        help_text='Your Tabbycat site will live at {slug}.localhost',
    )
    tenant_admin_username = forms.CharField(
        max_length=150,
        initial='admin',
        label='Tab Site Admin Username',
    )
    tenant_admin_password = forms.CharField(
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        min_length=6,
        label='Tab Site Admin Password',
    )

    def clean_username(self):
        username = self.cleaned_data['username'].strip()
        if User.objects.filter(username=username).exists():
            raise forms.ValidationError("This portal username is already taken.")
        return username

    def clean_organization_slug(self):
        slug = self.cleaned_data['organization_slug'].strip().lower()
        validate_org_slug(slug)
        if Organization.objects.filter(slug=slug).exists():
            raise forms.ValidationError(f"The subdomain '{slug}' is already taken. Please choose another one.")
        return slug


class CreateAdditionalOrgForm(forms.Form):
    organization_name = forms.CharField(max_length=150, label='Organization Name')
    organization_slug = forms.SlugField(max_length=50, validators=[validate_org_slug], label='Subdomain Slug')
    contact_email = forms.EmailField(label='Contact Email')
    tenant_admin_username = forms.CharField(max_length=150, initial='admin', label='Tab Site Admin Username')
    tenant_admin_password = forms.CharField(
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        min_length=6,
        label='Tab Site Admin Password',
    )

    def clean_organization_slug(self):
        slug = self.cleaned_data['organization_slug'].strip().lower()
        validate_org_slug(slug)
        if Organization.objects.filter(slug=slug).exists():
            raise forms.ValidationError(f"The subdomain '{slug}' is already taken. Please choose another one.")
        return slug


class CustomDomainForm(forms.Form):
    domain = forms.CharField(
        max_length=255,
        validators=[validate_domain_name],
        label='Custom Domain',
        help_text='Example: tab.yoursociety.org',
    )

    def clean_domain(self):
        domain = self.cleaned_data['domain'].strip().lower()
        if OrganizationDomain.objects.filter(domain=domain).exists():
            raise forms.ValidationError("This domain is already registered on the platform.")
        return domain


class ManualPaymentForm(forms.Form):
    payment_method = forms.ChoiceField(choices=PaymentRequest.Method.choices, label='Payment Method')
    sender_number = forms.CharField(max_length=40, label='Sender Wallet / Account Number')
    transaction_id = forms.CharField(max_length=100, label='Transaction ID (TrxID)')
    notes = forms.CharField(widget=forms.Textarea(attrs={'rows': 2}), required=False, label='Additional Note (Optional)')


class ClientResetTabPasswordForm(forms.Form):
    username = forms.CharField(
        max_length=150, initial='admin', label='Tab Site Admin Username',
        widget=forms.TextInput(attrs={'autocomplete': 'off'}),
    )
    new_password = forms.CharField(widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}), min_length=6, label='New Password')
    confirm_password = forms.CharField(widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}), min_length=6, label='Confirm New Password')

    def clean(self):
        cleaned = super().clean()
        pw1 = cleaned.get('new_password')
        pw2 = cleaned.get('confirm_password')
        if pw1 and pw2 and pw1 != pw2:
            raise forms.ValidationError("New password and confirmation do not match.")
        return cleaned


class ClientPasswordResetForm(PasswordResetForm):
    def send_mail(
        self,
        subject_template_name,
        email_template_name,
        context,
        from_email,
        to_email,
        html_email_template_name=None,
    ):
        reset_path = reverse(
            'saas_client:password_reset_confirm',
            kwargs={'uidb64': context['uid'], 'token': context['token']},
        )
        reset_url = f"{context['protocol']}://{context['domain']}{reset_path}"
        send_client_password_reset_email(context['user'], reset_url=reset_url)

