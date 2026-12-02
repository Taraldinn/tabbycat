import socket
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.hashers import make_password
from django.contrib.auth.views import (
    PasswordResetCompleteView,
    PasswordResetConfirmView,
    PasswordResetDoneView,
    PasswordResetView,
)
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST

from saas.emails import (
    send_admin_new_payment_email,
    send_admin_new_registration_email,
    send_payment_submitted_email,
    send_registration_welcome_email,
    send_tenant_password_reset_email,
)
from saas.limits import get_tenant_usage
from saas.models import Organization, OrganizationDomain, PlatformConfig, SaaSAuditLog
from saas.schema import provision_tenant_schema_async, reset_tenant_admin_password
from saas.urls_helper import (
    build_org_url,
    get_domain_context,
    get_org_default_domain_for_request,
    get_org_primary_domain_for_request,
)
from saas.views_api import check_slug_availability
from saas_billing.models import (
    OrganizationSubscription,
    PaymentRequest,
    SubscriptionPlan,
    TournamentPackageGrant,
)

from .decorators import client_login_required
from .forms import (
    ClientPasswordResetForm,
    ClientRegistrationForm,
    ClientResetTabPasswordForm,
    CreateAdditionalOrgForm,
    CustomDomainForm,
    ManualPaymentForm,
)

User = get_user_model()


def _get_active_client_org(request):
    orgs = list(
        Organization.objects.select_related('subscription__plan')
        .filter(owner=request.user)
        .order_by('id')
    )
    if not orgs:
        return None, orgs
    selected_id = request.GET.get('org') or request.session.get('client_org_id')
    selected = next((o for o in orgs if str(o.id) == str(selected_id)), None) or orgs[0]
    request.session['client_org_id'] = selected.id
    return selected, orgs


def _build_tenant_url(request, org: Organization) -> str:
    return build_org_url(request, org)


def _provision_new_org(user, name, slug, email, tenant_admin_username, tenant_admin_password, config, request=None):
    is_instant = config.registration_mode == PlatformConfig.RegistrationMode.INSTANT_TRIAL
    org = Organization.objects.create(
        name=name,
        slug=slug,
        owner=user,
        contact_email=email,
        status=Organization.Status.ACTIVE if is_instant else Organization.Status.PENDING,
        initial_admin_username=tenant_admin_username,
        initial_admin_password_hash='' if is_instant or not tenant_admin_password else make_password(tenant_admin_password),
        approved_at=timezone.now() if is_instant else None,
    )
    if is_instant:
        org.ensure_system_domain()
        provision_tenant_schema_async(
            org,
            admin_username=tenant_admin_username,
            admin_email=email,
            admin_password=tenant_admin_password,
        )
        trial_plan = (
            SubscriptionPlan.objects.filter(is_active=True, is_trial=True).order_by('sort_order').first()
            or SubscriptionPlan.objects.filter(is_active=True).order_by('sort_order').first()
        )
        if trial_plan:
            if trial_plan.is_individual_package:
                for _ in range(max(1, trial_plan.tournaments_granted)):
                    TournamentPackageGrant.objects.create(organization=org, plan=trial_plan)
            else:
                sub = OrganizationSubscription.activate_for_plan(org, trial_plan, is_trial=True)
                if config.default_trial_days:
                    sub.ends_at = timezone.now() + timedelta(days=config.default_trial_days)
                    sub.save(update_fields=['ends_at', 'updated_at'])
        SaaSAuditLog.objects.create(
            actor=user,
            organization=org,
            action='org.registered_instant_trial',
            details={'slug': org.slug},
        )
    else:
        SaaSAuditLog.objects.create(
            actor=user,
            organization=org,
            action='org.registered_pending',
            details={'slug': org.slug},
        )
    send_registration_welcome_email(org, is_instant=is_instant, request=request)
    if not is_instant:
        send_admin_new_registration_email(org, request=request)
    return org, is_instant


def client_login(request):
    if request.user.is_authenticated:
        return redirect('saas_client:dashboard')
    error = None
    if request.method == 'POST':
        username = (request.POST.get('username') or '').strip()
        password = request.POST.get('password') or ''
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            return redirect(request.GET.get('next') or 'saas_client:dashboard')
        error = 'Invalid username or password.'
    return render(request, 'saas_client/login.html', {'error': error})


@require_POST
def client_logout(request):
    logout(request)
    return redirect('saas_client:login')


class ClientPasswordResetView(PasswordResetView):
    template_name = 'saas_client/password_reset_form.html'
    form_class = ClientPasswordResetForm
    success_url = reverse_lazy('saas_client:password_reset_done')


class ClientPasswordResetDoneView(PasswordResetDoneView):
    template_name = 'saas_client/password_reset_done.html'


class ClientPasswordResetConfirmView(PasswordResetConfirmView):
    template_name = 'saas_client/password_reset_confirm.html'
    success_url = reverse_lazy('saas_client:password_reset_complete')


class ClientPasswordResetCompleteView(PasswordResetCompleteView):
    template_name = 'saas_client/password_reset_complete.html'


def client_register(request):
    if request.user.is_authenticated:
        return redirect('saas_client:dashboard')
    config = PlatformConfig.get_solo()
    if request.method == 'POST':
        form = ClientRegistrationForm(request.POST)
        if form.is_valid():
            user = User.objects.create_user(
                username=form.cleaned_data['username'],
                email=form.cleaned_data['email'],
                password=form.cleaned_data['password'],
            )
            org, is_instant = _provision_new_org(
                user=user,
                name=form.cleaned_data['organization_name'],
                slug=form.cleaned_data['organization_slug'],
                email=form.cleaned_data['email'],
                tenant_admin_username=form.cleaned_data['tenant_admin_username'],
                tenant_admin_password=form.cleaned_data['tenant_admin_password'],
                config=config,
                request=request,
            )
            login(request, user)
            request.session['client_org_id'] = org.id
            if is_instant:
                messages.success(request, f"Welcome! '{org.name}' is provisioned and ready.")
            else:
                messages.info(request, f"Registration submitted for '{org.name}'. Awaiting admin approval.")
            return redirect('saas_client:dashboard')
    else:
        form = ClientRegistrationForm(tenant_base=get_domain_context(request)['tenant_base_domain'])
    return render(request, 'saas_client/register.html', {'form': form, 'config': config})


@client_login_required
def dashboard(request):
    org, orgs = _get_active_client_org(request)
    usage = get_tenant_usage(org) if org else None
    tab_url = _build_tenant_url(request, org) if org else None
    primary_domain = get_org_primary_domain_for_request(request, org) if org else None
    recent_payments = org.payment_requests.select_related('plan')[:5] if org else []
    domains = org.domains.all() if org else []
    tournament_records = org.tournament_records.select_related('package_grant__plan').all()[:10] if org else []
    return render(request, 'saas_client/dashboard.html', {
        'org': org,
        'orgs': orgs,
        'usage': usage,
        'tab_url': tab_url,
        'primary_domain': primary_domain,
        'recent_payments': recent_payments,
        'domains': domains,
        'tournament_records': tournament_records,
        'reset_form': ClientResetTabPasswordForm(initial={'username': org.initial_admin_username or 'admin'}) if org else None,
    })


@client_login_required
def create_additional_organization(request):
    config = PlatformConfig.get_solo()
    if request.method == 'POST':
        form = CreateAdditionalOrgForm(request.POST)
        if form.is_valid():
            org, is_instant = _provision_new_org(
                user=request.user,
                name=form.cleaned_data['organization_name'],
                slug=form.cleaned_data['organization_slug'],
                email=form.cleaned_data['contact_email'],
                tenant_admin_username=form.cleaned_data['tenant_admin_username'],
                tenant_admin_password=form.cleaned_data['tenant_admin_password'],
                config=config,
                request=request,
            )
            request.session['client_org_id'] = org.id
            if is_instant:
                messages.success(request, f"Created and provisioned '{org.name}'.")
            else:
                messages.info(request, f"Submitted '{org.name}' for admin approval.")
            return redirect('saas_client:dashboard')
    else:
        form = CreateAdditionalOrgForm(initial={'contact_email': request.user.email})
    return render(request, 'saas_client/create_org.html', {'form': form, 'config': config})


@client_login_required
def redirect_tab_site(request):
    org, _orgs = _get_active_client_org(request)
    if org is None:
        messages.error(request, "Create an organization first.")
        return redirect('saas_client:create_org')
    if org.status != Organization.Status.ACTIVE or not org.db_provisioned:
        messages.warning(request, f"'{org.name}' is currently {org.get_status_display()} and cannot be opened yet.")
        return redirect('saas_client:dashboard')
    return HttpResponseRedirect(_build_tenant_url(request, org))


@client_login_required
@require_POST
def reset_tab_password(request):
    org, _orgs = _get_active_client_org(request)
    if org is None:
        return redirect('saas_client:create_org')
    if org.status != Organization.Status.ACTIVE or not org.db_provisioned:
        messages.warning(request, f"'{org.name}' must be active and provisioned before resetting its Tab Site password.")
        return redirect('saas_client:dashboard')

    form = ClientResetTabPasswordForm(request.POST)
    if form.is_valid():
        username = form.cleaned_data['username'].strip()
        ok = reset_tenant_admin_password(
            org,
            username=username,
            new_password=form.cleaned_data['new_password'],
        )
        if ok:
            SaaSAuditLog.objects.create(
                actor=request.user,
                organization=org,
                action='db.tenant_admin_reset',
                details={'username': username, 'source': 'client_portal'},
            )
            send_tenant_password_reset_email(org, username=username, request=request)
            messages.success(request, f"Tab Site admin password updated for user '{username}' on {org.name}.")
        else:
            messages.error(request, "Tenant database is not provisioned yet.")
    else:
        error_msg = '; '.join(
            f"{err}" for errs in form.errors.values() for err in errs
        ) or "Invalid password reset input."
        messages.error(request, error_msg)
    return redirect('saas_client:dashboard')


@client_login_required
def subscription_overview(request):
    org, orgs = _get_active_client_org(request)
    if org is None:
        return redirect('saas_client:create_org')
    usage = get_tenant_usage(org)
    individual_plans = SubscriptionPlan.objects.filter(
        is_active=True,
        package_type=SubscriptionPlan.PackageType.INDIVIDUAL_TOURNAMENT,
    ).order_by('sort_order', 'price_bdt')
    grants = org.tournament_grants.select_related('plan').order_by('-granted_at')
    tournament_records = org.tournament_records.select_related('package_grant__plan').all()
    payments = org.payment_requests.select_related('plan').all()
    return render(request, 'saas_client/subscription.html', {
        'org': org,
        'orgs': orgs,
        'usage': usage,
        'individual_plans': individual_plans,
        'grants': grants,
        'tournament_records': tournament_records,
        'payments': payments,
    })


@client_login_required
def subscription_checkout(request, plan_id):
    org, orgs = _get_active_client_org(request)
    if org is None:
        return redirect('saas_client:create_org')
    plan = get_object_or_404(SubscriptionPlan, pk=plan_id, is_active=True)
    config = PlatformConfig.get_solo()
    is_free_plan = plan.price_bdt <= 0

    if request.method == 'POST':
        if is_free_plan:
            already_requested = PaymentRequest.objects.filter(
                organization=org,
                plan=plan,
                status__in=[PaymentRequest.Status.PENDING, PaymentRequest.Status.APPROVED],
            ).exists()
            if already_requested:
                messages.info(request, f"You have already requested or claimed '{plan.name}' for '{org.name}'.")
                return redirect('saas_client:subscription')
            payment = PaymentRequest.objects.create(
                organization=org,
                plan=plan,
                submitted_by=request.user,
                payment_method=PaymentRequest.Method.BANK,
                amount_bdt=0,
                transaction_id=f"FREE-{org.id}-{int(timezone.now().timestamp())}",
                sender_number='N/A',
                notes=(request.POST.get('notes') or 'Free package request').strip(),
            )
            SaaSAuditLog.objects.create(
                actor=request.user,
                organization=org,
                action='payment.submitted',
                details={
                    'payment_id': payment.id,
                    'method': payment.payment_method,
                    'transaction_id': payment.transaction_id,
                    'plan': plan.slug,
                },
            )
            send_payment_submitted_email(payment, request=request)
            send_admin_new_payment_email(payment, request=request)
            messages.success(request, f"Request for '{plan.name}' submitted for admin verification.")
            return redirect('saas_client:subscription')

        form = ManualPaymentForm(request.POST)
        if form.is_valid():
            payment = PaymentRequest.objects.create(
                organization=org,
                plan=plan,
                submitted_by=request.user,
                payment_method=form.cleaned_data['payment_method'],
                amount_bdt=plan.price_bdt,
                transaction_id=form.cleaned_data['transaction_id'].strip(),
                sender_number=form.cleaned_data['sender_number'].strip(),
                notes=form.cleaned_data.get('notes', ''),
            )
            SaaSAuditLog.objects.create(
                actor=request.user,
                organization=org,
                action='payment.submitted',
                details={
                    'payment_id': payment.id,
                    'method': payment.payment_method,
                    'transaction_id': payment.transaction_id,
                    'plan': plan.slug,
                },
            )
            send_payment_submitted_email(payment, request=request)
            send_admin_new_payment_email(payment, request=request)
            messages.success(
                request,
                f"Payment proof ({payment.get_payment_method_display()} TrxID: {payment.transaction_id}) submitted for verification.",
            )
            return redirect('saas_client:subscription')
    else:
        form = None if is_free_plan else ManualPaymentForm()

    return render(request, 'saas_client/checkout.html', {
        'org': org,
        'orgs': orgs,
        'plan': plan,
        'config': config,
        'form': form,
        'is_free_plan': is_free_plan,
    })


@client_login_required
def domain_list(request):
    org, orgs = _get_active_client_org(request)
    if org is None:
        return redirect('saas_client:create_org')
    usage = get_tenant_usage(org)
    ctx = get_domain_context(request)
    tenant_base = ctx['tenant_base_domain']
    default_domain = get_org_default_domain_for_request(request, org)

    if request.method == 'POST':
        form = CustomDomainForm(request.POST)
        if not usage['can_add_custom_domain']:
            messages.error(
                request,
                f"Your current plan ({usage['plan_name']}) allows up to {usage['max_custom_domains']} custom domain(s). Upgrade to add more.",
            )
            return redirect('saas_client:domains')
        if form.is_valid():
            dom = OrganizationDomain.objects.create(
                organization=org,
                domain=form.cleaned_data['domain'],
                is_custom=True,
                is_primary=False,
                status=OrganizationDomain.Status.PENDING_DNS,
            )
            SaaSAuditLog.objects.create(
                actor=request.user,
                organization=org,
                action='domain.custom_added',
                details={'domain': dom.domain},
            )
            messages.success(request, f"Added '{dom.domain}'. Point your DNS CNAME to {default_domain} and verify.")
            return redirect('saas_client:domains')
    else:
        form = CustomDomainForm()

    return render(request, 'saas_client/domains.html', {
        'org': org,
        'orgs': orgs,
        'usage': usage,
        'domains': org.domains.all(),
        'form': form,
        'tenant_base': tenant_base,
        'default_domain': default_domain,
    })


@client_login_required
@require_POST
def domain_verify(request, domain_id):
    org, _orgs = _get_active_client_org(request)
    if org is None:
        return redirect('saas_client:create_org')
    dom = get_object_or_404(OrganizationDomain, pk=domain_id, organization=org, is_custom=True)
    default_domain = get_org_default_domain_for_request(request, org)
    # Check DNS resolution (A/CNAME resolves without error)
    try:
        resolved = socket.gethostbyname_ex(dom.domain)
        if resolved and resolved[2]:
            dom.status = OrganizationDomain.Status.ACTIVE
            dom.verified_at = timezone.now()
            dom.save(update_fields=['status', 'verified_at'])
            messages.success(request, f"DNS verified and '{dom.domain}' is now ACTIVE.")
            return redirect('saas_client:domains')
    except OSError:
        pass
    messages.warning(
        request,
        f"DNS for '{dom.domain}' has not propagated yet. Ensure CNAME points to {default_domain} or ask Admin to verify.",
    )
    return redirect('saas_client:domains')


@client_login_required
@require_POST
def domain_set_primary(request, domain_id):
    org, _orgs = _get_active_client_org(request)
    if org is None:
        return redirect('saas_client:create_org')
    dom = get_object_or_404(OrganizationDomain, pk=domain_id, organization=org, status=OrganizationDomain.Status.ACTIVE)
    dom.is_primary = True
    dom.save()
    messages.success(request, f"Primary domain updated to '{dom.domain}'.")
    return redirect('saas_client:domains')


@client_login_required
@require_POST
def domain_delete(request, domain_id):
    org, _orgs = _get_active_client_org(request)
    if org is None:
        return redirect('saas_client:create_org')
    dom = get_object_or_404(OrganizationDomain, pk=domain_id, organization=org, is_custom=True)
    name = dom.domain
    dom.delete()
    messages.info(request, f"Removed custom domain '{name}'.")
    return redirect('saas_client:domains')
