from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout, update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.hashers import make_password
from django.db.models import Q, Sum
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from saas.emails import (
    send_admin_bulk_notice_email,
    send_organization_status_email,
    send_payment_reviewed_email,
    send_registration_approved_email,
    send_registration_rejected_email,
    send_registration_welcome_email,
    send_tenant_password_reset_email,
)
from saas.models import Organization, OrganizationDomain, PlatformConfig, SaaSAuditLog
from saas.schema import (
    drop_tenant_schema,
    get_schema_stats,
    get_schema_tables,
    migrate_tenant_schema,
    provision_tenant_schema,
    provision_tenant_schema_async,
    reset_tenant_admin_password,
)
from saas.urls_helper import (
    build_org_url,
    get_org_default_domain_for_request,
    get_org_primary_domain_for_request,
)
from saas.views_api import check_slug_availability
from saas_billing.models import (
    OrganizationSubscription,
    PaymentRequest,
    SubscriptionPlan,
    TenantTournamentRecord,
    TournamentPackageGrant,
)

from .decorators import saas_owner_required
from .forms import (
    AddDomainForm,
    AdminNoticeForm,
    CreateOrganizationForm,
    OrganizationEditForm,
    PlatformConfigForm,
    ResetTenantAdminPasswordForm,
    SubscriptionPlanForm,
    TestSMTPForm,
)

User = get_user_model()


def admin_login(request):
    if request.user.is_authenticated and request.user.is_superuser:
        return redirect('saas_admin:dashboard')
    error = None
    if request.method == 'POST':
        username = (request.POST.get('username') or '').strip()
        password = request.POST.get('password') or ''
        user = authenticate(request, username=username, password=password)
        if user is not None and user.is_superuser:
            login(request, user)
            return redirect(request.GET.get('next') or 'saas_admin:dashboard')
        error = 'Invalid superuser credentials.'
    return render(request, 'saas_admin/login.html', {'error': error})


@require_POST
def admin_logout(request):
    logout(request)
    return redirect('saas_admin:login')


@saas_owner_required
def change_password(request):
    """Let the signed-in platform superuser change their own password."""
    if request.method == 'POST':
        form = PasswordChangeForm(request.user, request.POST)
        if form.is_valid():
            user = form.save()
            # Keep this session valid; other sessions for this user are logged out.
            update_session_auth_hash(request, user)
            SaaSAuditLog.objects.create(actor=user, action='account.password_changed', details={})
            messages.success(request, "Your password has been changed.")
            return redirect('saas_admin:change_password')
    else:
        form = PasswordChangeForm(request.user)
    return render(request, 'saas_admin/change_password.html', {'form': form})


@saas_owner_required
def dashboard(request):
    orgs = Organization.objects.select_related('owner', 'subscription__plan').all()
    total_orgs = orgs.count()
    active_orgs = orgs.filter(status=Organization.Status.ACTIVE).count()
    pending_orgs = orgs.filter(status=Organization.Status.PENDING).count()
    suspended_orgs = orgs.filter(status=Organization.Status.SUSPENDED).count()

    active_subs = (
        Organization.objects.filter(
            Q(
                subscription__status__in=[
                    OrganizationSubscription.Status.ACTIVE,
                    OrganizationSubscription.Status.TRIAL,
                ]
            )
            | Q(
                tournament_grants__status__in=[
                    TournamentPackageGrant.Status.AVAILABLE,
                    TournamentPackageGrant.Status.IN_USE,
                ]
            )
        )
        .distinct()
        .count()
    )
    approved_revenue = (
        PaymentRequest.objects.filter(status=PaymentRequest.Status.APPROVED).aggregate(total=Sum('amount_bdt'))['total']
        or 0
    )
    pending_payments = PaymentRequest.objects.filter(status=PaymentRequest.Status.PENDING).count()

    db_rows = []
    total_size_bytes = 0
    total_tournaments = 0
    total_teams = 0
    for org in orgs:
        stats = get_schema_stats(org.schema_name) if org.db_provisioned else {
            'schema_name': org.schema_name,
            'exists': False,
            'table_count': 0,
            'size_bytes': 0,
            'size_mb': 0.0,
            'estimated_rows': 0,
            'tournament_count': 0,
            'team_count': 0,
        }
        total_size_bytes += stats['size_bytes']
        total_tournaments += stats['tournament_count']
        total_teams += stats['team_count']
        db_rows.append({'org': org, 'stats': stats})

    context = {
        'total_orgs': total_orgs,
        'active_orgs': active_orgs,
        'pending_orgs': pending_orgs,
        'suspended_orgs': suspended_orgs,
        'active_subs': active_subs,
        'approved_revenue': approved_revenue,
        'pending_payments': pending_payments,
        'total_size_mb': round(total_size_bytes / (1024 * 1024), 2),
        'total_tournaments': total_tournaments,
        'total_teams': total_teams,
        'pending_registrations': orgs.filter(status=Organization.Status.PENDING)[:8],
        'recent_payments': PaymentRequest.objects.select_related('organization', 'plan').filter(
            status=PaymentRequest.Status.PENDING
        )[:8],
        'db_rows': db_rows[:12],
        'recent_logs': SaaSAuditLog.objects.select_related('actor', 'organization')[:12],
        'config': PlatformConfig.get_solo(),
    }
    return render(request, 'saas_admin/dashboard.html', context)


@saas_owner_required
def registration_queue(request):
    config = PlatformConfig.get_solo()
    pending = list(
        Organization.objects.select_related('owner', 'subscription__plan').filter(
            status=Organization.Status.PENDING
        )
    )
    for org in pending:
        org.display_default_domain = get_org_default_domain_for_request(request, org)
    reviewed = Organization.objects.select_related('owner', 'approved_by').exclude(
        status=Organization.Status.PENDING
    )[:20]
    return render(request, 'saas_admin/registrations.html', {
        'pending_orgs': pending,
        'reviewed_orgs': reviewed,
        'config': config,
    })


@saas_owner_required
@require_POST
def approve_registration(request, org_id):
    org = get_object_or_404(Organization, pk=org_id)
    org.status = Organization.Status.ACTIVE
    org.approved_at = timezone.now()
    org.approved_by = request.user
    org.save(update_fields=['status', 'approved_at', 'approved_by', 'updated_at'])
    org.ensure_system_domain()

    queued_async = False
    if not org.db_provisioned:
        temp_password = (request.POST.get('tenant_admin_password') or '').strip() or None
        queued_async = provision_tenant_schema_async(
            org,
            admin_username=org.initial_admin_username or 'admin',
            admin_email=org.contact_email,
            admin_password=temp_password,
        )

    if not hasattr(org, 'subscription') and not org.tournament_grants.exists():
        trial_plan = (
            SubscriptionPlan.objects.filter(is_active=True, is_trial=True).order_by('sort_order').first()
            or SubscriptionPlan.objects.filter(is_active=True).order_by('sort_order').first()
        )
        if trial_plan:
            if trial_plan.is_individual_package:
                for _ in range(max(1, trial_plan.tournaments_granted)):
                    TournamentPackageGrant.objects.create(organization=org, plan=trial_plan)
            else:
                OrganizationSubscription.activate_for_plan(org, trial_plan, is_trial=trial_plan.is_trial)

    SaaSAuditLog.objects.create(
        actor=request.user,
        organization=org,
        action='org.registration_approved',
        details={'schema_name': org.schema_name},
    )
    send_registration_approved_email(org, request=request)
    if queued_async:
        messages.success(
            request,
            f"Approved '{org.name}' ({get_org_default_domain_for_request(request, org)}). "
            "Database schema is provisioning in the background and will be ready shortly.",
        )
    else:
        messages.success(
            request,
            f"Approved and provisioned '{org.name}' ({get_org_default_domain_for_request(request, org)}).",
        )
    return redirect('saas_admin:registrations')


@saas_owner_required
@require_POST
def reject_registration(request, org_id):
    org = get_object_or_404(Organization, pk=org_id)
    reason = (request.POST.get('reason') or '').strip()
    org.status = Organization.Status.REJECTED
    if reason:
        org.notes = f"{org.notes}\nRejected: {reason}".strip()
    org.save(update_fields=['status', 'notes', 'updated_at'])
    SaaSAuditLog.objects.create(
        actor=request.user,
        organization=org,
        action='org.registration_rejected',
        details={'reason': reason},
    )
    send_registration_rejected_email(org, reason=reason, request=request)
    messages.warning(request, f"Rejected registration for '{org.name}'.")
    return redirect('saas_admin:registrations')


@saas_owner_required
@require_POST
def toggle_registration_mode(request):
    config = PlatformConfig.get_solo()
    if config.registration_mode == PlatformConfig.RegistrationMode.APPROVAL_REQUIRED:
        config.registration_mode = PlatformConfig.RegistrationMode.INSTANT_TRIAL
    else:
        config.registration_mode = PlatformConfig.RegistrationMode.APPROVAL_REQUIRED
    config.save(update_fields=['registration_mode', 'updated_at'])
    messages.info(request, f"Registration mode updated to {config.get_registration_mode_display()}.")
    return redirect('saas_admin:registrations')


@saas_owner_required
def organization_list(request):
    query = (request.GET.get('q') or '').strip()
    status_filter = (request.GET.get('status') or '').strip()
    orgs = (
        Organization.objects.select_related('owner', 'subscription__plan')
        .prefetch_related('tournament_grants__plan', 'payment_requests__plan')
        .all()
    )
    if query:
        orgs = orgs.filter(Q(name__icontains=query) | Q(slug__icontains=query) | Q(contact_email__icontains=query))
    if status_filter:
        orgs = orgs.filter(status=status_filter)
    org_list = list(orgs)
    for org in org_list:
        org.display_primary_domain = get_org_primary_domain_for_request(request, org)
        grants = list(org.tournament_grants.all())
        active_grants = [
            g for g in grants
            if g.status in {TournamentPackageGrant.Status.AVAILABLE, TournamentPackageGrant.Status.IN_USE}
        ]
        pending_payments = [
            p for p in org.payment_requests.all()
            if p.status == PaymentRequest.Status.PENDING
        ]
        org.pending_payment_count = len(pending_payments)
        if active_grants:
            avail = sum(1 for g in active_grants if g.status == TournamentPackageGrant.Status.AVAILABLE)
            org.display_plan = f"{active_grants[-1].plan.name} ({avail} avail / {len(active_grants)} total)"
        elif hasattr(org, 'subscription') and org.subscription.is_currently_valid():
            org.display_plan = org.subscription.plan.name
        elif pending_payments:
            org.display_plan = f"Pending: {pending_payments[0].plan.name}"
        elif grants:
            org.display_plan = f"{grants[-1].plan.name} (Expired)"
        else:
            org.display_plan = "None"
    return render(request, 'saas_admin/organizations_list.html', {
        'organizations': org_list,
        'query': query,
        'status_filter': status_filter,
        'status_choices': Organization.Status.choices,
    })


@saas_owner_required
def organization_create(request):
    if request.method == 'POST':
        form = CreateOrganizationForm(request.POST)
        if form.is_valid():
            owner = form.cleaned_data['existing_owner']
            if owner is None:
                owner = User.objects.create_user(
                    username=form.cleaned_data['new_owner_username'].strip(),
                    email=form.cleaned_data['contact_email'],
                    password=form.cleaned_data['new_owner_password'],
                )
            provision_now = bool(form.cleaned_data.get('provision_now'))
            tenant_admin_password = form.cleaned_data.get('tenant_admin_password') or ''
            org = Organization.objects.create(
                name=form.cleaned_data['name'],
                slug=form.cleaned_data['slug'],
                owner=owner,
                contact_email=form.cleaned_data['contact_email'],
                status=Organization.Status.ACTIVE,
                initial_admin_username=form.cleaned_data['tenant_admin_username'],
                initial_admin_password_hash='' if provision_now or not tenant_admin_password else make_password(tenant_admin_password),
                notes=form.cleaned_data.get('notes', ''),
                approved_at=timezone.now(),
                approved_by=request.user,
            )
            org.ensure_system_domain()

            plan = form.cleaned_data.get('plan')
            if plan:
                for _ in range(max(1, plan.tournaments_granted)):
                    TournamentPackageGrant.objects.create(organization=org, plan=plan)

            if form.cleaned_data.get('provision_now'):
                provision_tenant_schema_async(
                    org,
                    admin_username=form.cleaned_data['tenant_admin_username'],
                    admin_email=org.contact_email,
                    admin_password=form.cleaned_data['tenant_admin_password'],
                )

            SaaSAuditLog.objects.create(
                actor=request.user,
                organization=org,
                action='org.created',
                details={'slug': org.slug, 'provisioned': org.db_provisioned},
            )
            if form.cleaned_data.get('provision_now'):
                send_registration_welcome_email(org, is_instant=True, request=request)
            messages.success(
                request,
                f"Created organization '{org.name}' ({get_org_default_domain_for_request(request, org)}).",
            )
            return redirect('saas_admin:organization_detail', org_id=org.id)
    else:
        form = CreateOrganizationForm()
    return render(request, 'saas_admin/organization_create.html', {'form': form})


@saas_owner_required
def organization_detail(request, org_id):
    org = get_object_or_404(Organization.objects.select_related('owner', 'subscription__plan'), pk=org_id)
    if request.method == 'POST':
        form = OrganizationEditForm(request.POST, instance=org)
        if form.is_valid():
            form.save()
            SaaSAuditLog.objects.create(
                actor=request.user,
                organization=org,
                action='org.updated',
                details={'status': org.status},
            )
            messages.success(request, f"Updated '{org.name}'.")
            return redirect('saas_admin:organization_detail', org_id=org.id)
    else:
        form = OrganizationEditForm(instance=org)

    stats = get_schema_stats(org.schema_name) if org.db_provisioned else None
    domains = org.domains.all()
    payments = org.payment_requests.select_related('plan')[:10]
    individual_plans = SubscriptionPlan.objects.filter(
        is_active=True,
        package_type=SubscriptionPlan.PackageType.INDIVIDUAL_TOURNAMENT,
    ).order_by('sort_order')
    grants = org.tournament_grants.select_related('plan').order_by('-granted_at')[:20]
    available_grants_count = org.tournament_grants.filter(status=TournamentPackageGrant.Status.AVAILABLE).count()
    in_use_grants_count = org.tournament_grants.filter(status=TournamentPackageGrant.Status.IN_USE).count()
    total_grants_count = org.tournament_grants.count()
    tournament_records = org.tournament_records.select_related('package_grant__plan').all()[:20]
    return render(request, 'saas_admin/organization_detail.html', {
        'org': org,
        'primary_domain': get_org_primary_domain_for_request(request, org),
        'tab_url': build_org_url(request, org),
        'form': form,
        'stats': stats,
        'domains': domains,
        'payments': payments,
        'individual_plans': individual_plans,
        'available_grants_count': available_grants_count,
        'in_use_grants_count': in_use_grants_count,
        'total_grants_count': total_grants_count,
        'grants': grants,
        'tournament_records': tournament_records,
        'reset_form': ResetTenantAdminPasswordForm(initial={'username': org.initial_admin_username or 'admin'}),
    })


@saas_owner_required
@require_POST
def organization_status_action(request, org_id):
    org = get_object_or_404(Organization, pk=org_id)
    action = request.POST.get('action')
    if action == 'suspend':
        org.status = Organization.Status.SUSPENDED
        org.save(update_fields=['status', 'updated_at'])
        SaaSAuditLog.objects.create(actor=request.user, organization=org, action='org.suspended')
        send_organization_status_email(org, action='suspend', request=request)
        messages.warning(request, f"Suspended '{org.name}'.")
    elif action == 'activate':
        org.status = Organization.Status.ACTIVE
        org.approved_at = org.approved_at or timezone.now()
        org.approved_by = org.approved_by or request.user
        org.save(update_fields=['status', 'approved_at', 'approved_by', 'updated_at'])
        org.ensure_system_domain()
        if not org.db_provisioned:
            provision_tenant_schema_async(
                org,
                admin_username=org.initial_admin_username or 'admin',
                admin_email=org.contact_email,
            )
        SaaSAuditLog.objects.create(actor=request.user, organization=org, action='org.activated')
        send_organization_status_email(org, action='activate', request=request)
        messages.success(request, f"Activated '{org.name}'.")
    elif action in ('assign_plan', 'grant_individual_package'):
        plan_id = request.POST.get('plan_id')
        plan = get_object_or_404(SubscriptionPlan, pk=plan_id)
        granted_count = max(1, plan.tournaments_granted)
        for _ in range(granted_count):
            TournamentPackageGrant.objects.create(organization=org, plan=plan)
        SaaSAuditLog.objects.create(
            actor=request.user,
            organization=org,
            action='package.individual_granted',
            details={'plan': plan.slug, 'count': granted_count},
        )
        messages.success(request, f"Granted {granted_count} '{plan.name}' tournament license(s) to '{org.name}'.")
    return redirect('saas_admin:organization_detail', org_id=org.id)


@saas_owner_required
@require_POST
def organization_delete(request, org_id):
    org = get_object_or_404(Organization, pk=org_id)
    confirm = (request.POST.get('confirm_slug') or '').strip().lower()
    if confirm != org.slug:
        messages.error(request, f"Confirmation mismatch. Type '{org.slug}' to permanently delete '{org.name}'.")
        return redirect('saas_admin:organization_detail', org_id=org.id)

    org_name = org.name
    org_slug = org.slug
    schema_name = org.schema_name
    drop_tenant_schema(schema_name)
    org.delete()
    SaaSAuditLog.objects.create(
        actor=request.user,
        organization=None,
        action='org.deleted',
        details={'name': org_name, 'slug': org_slug, 'schema_name': schema_name},
    )
    messages.warning(
        request,
        f"Permanently deleted organization '{org_name}' ({org_slug}) and dropped schema '{schema_name}'.",
    )
    return redirect('saas_admin:organizations')


@saas_owner_required
def database_management(request):
    from saas.backup import get_retention_days, is_s3_backup_enabled, list_database_backups

    orgs = Organization.objects.select_related('owner').all()
    db_rows = []
    for org in orgs:
        stats = get_schema_stats(org.schema_name)
        db_rows.append({'org': org, 'stats': stats})

    backups = []
    backup_error = ''
    try:
        backups = list_database_backups(limit=25)
    except Exception as exc:
        backup_error = str(exc)

    return render(
        request,
        'saas_admin/databases.html',
        {
            'db_rows': db_rows,
            'backups': backups,
            'backup_error': backup_error,
            's3_backup_enabled': is_s3_backup_enabled(),
            'backup_retention_days': get_retention_days(),
        },
    )


@saas_owner_required
@require_POST
def database_backup(request):
    from saas.backup import run_database_backup

    try:
        result = run_database_backup()
        SaaSAuditLog.objects.create(
            actor=request.user,
            action='database.backup_created',
            metadata={'filename': result['filename'], 'storage': result['storage'], 'size_mb': result['size_mb']},
        )
        messages.success(
            request,
            f"Backup '{result['filename']}' ({result['size_mb']} MB) uploaded to {result['storage'].upper()}.",
        )
    except Exception as exc:
        messages.error(request, f"Backup failed: {exc}")
    return redirect('saas_admin:databases')


@saas_owner_required
def database_backup_download(request, filename):
    from saas.backup import get_backup_download

    try:
        info = get_backup_download(filename)
    except (ValueError, FileNotFoundError) as exc:
        raise Http404(str(exc)) from exc

    if info['storage'] == 'r2':
        return redirect(info['url'])
    return FileResponse(open(info['path'], 'rb'), as_attachment=True, filename=filename)


@saas_owner_required
@require_POST
def database_provision(request, org_id):
    org = get_object_or_404(Organization, pk=org_id)
    queued_async = provision_tenant_schema_async(
        org,
        admin_username=org.initial_admin_username or 'admin',
        admin_email=org.contact_email,
    )
    SaaSAuditLog.objects.create(
        actor=request.user,
        organization=org,
        action='db.provisioned',
        details={'schema_name': org.schema_name, 'async': queued_async},
    )
    if queued_async:
        messages.success(request, f"Provisioning isolated schema '{org.schema_name}' in the background.")
    else:
        messages.success(request, f"Provisioned isolated schema '{org.schema_name}'.")
    return redirect(request.POST.get('next') or 'saas_admin:databases')


@saas_owner_required
@require_POST
def database_migrate(request, org_id):
    org = get_object_or_404(Organization, pk=org_id)
    migrate_tenant_schema(org)
    SaaSAuditLog.objects.create(
        actor=request.user,
        organization=org,
        action='db.migrated',
        details={'schema_name': org.schema_name},
    )
    messages.success(request, f"Migrated schema '{org.schema_name}'.")
    return redirect(request.POST.get('next') or 'saas_admin:databases')


@saas_owner_required
@require_POST
def database_migrate_all(request):
    orgs = list(Organization.objects.filter(db_provisioned=True))
    for org in orgs:
        migrate_tenant_schema(org)
    SaaSAuditLog.objects.create(
        actor=request.user,
        action='db.migrated_all',
        details={'count': len(orgs)},
    )
    messages.success(request, f"Migrated {len(orgs)} tenant schema(s).")
    return redirect('saas_admin:databases')


@saas_owner_required
def database_inspect(request, org_id):
    org = get_object_or_404(Organization, pk=org_id)
    stats = get_schema_stats(org.schema_name)
    tables = get_schema_tables(org.schema_name) if stats['exists'] else []
    return render(request, 'saas_admin/database_inspect.html', {
        'org': org,
        'stats': stats,
        'tables': tables,
        'reset_form': ResetTenantAdminPasswordForm(initial={'username': org.initial_admin_username or 'admin'}),
    })


@saas_owner_required
@require_POST
def database_reset_admin(request, org_id):
    org = get_object_or_404(Organization, pk=org_id)
    form = ResetTenantAdminPasswordForm(request.POST)
    if form.is_valid():
        ok = reset_tenant_admin_password(
            org,
            username=form.cleaned_data['username'],
            new_password=form.cleaned_data['new_password'],
        )
        if ok:
            SaaSAuditLog.objects.create(
                actor=request.user,
                organization=org,
                action='db.tenant_admin_reset',
                details={'username': form.cleaned_data['username']},
            )
            send_tenant_password_reset_email(org, username=form.cleaned_data['username'], request=request)
            messages.success(request, f"Updated tenant admin '{form.cleaned_data['username']}' inside {org.schema_name}.")
        else:
            messages.error(request, "Tenant schema is not provisioned yet.")
    else:
        messages.error(request, "Invalid password reset input: passwords must match and be at least 6 characters.")
    return redirect(request.POST.get('next') or 'saas_admin:organization_detail', org_id=org.id)


@saas_owner_required
@require_POST
def database_drop(request, org_id):
    org = get_object_or_404(Organization, pk=org_id)
    confirm = (request.POST.get('confirm_schema') or '').strip()
    if confirm != org.schema_name:
        messages.error(request, f"Confirmation mismatch. Type '{org.schema_name}' to drop the schema.")
        return redirect('saas_admin:database_inspect', org_id=org.id)

    drop_tenant_schema(org.schema_name)
    org.db_provisioned = False
    org.last_migrated_at = None
    org.save(update_fields=['db_provisioned', 'last_migrated_at', 'updated_at'])
    SaaSAuditLog.objects.create(
        actor=request.user,
        organization=org,
        action='db.dropped',
        details={'schema_name': org.schema_name},
    )
    messages.warning(request, f"Dropped isolated schema '{org.schema_name}'.")
    return redirect('saas_admin:databases')


@saas_owner_required
def domain_management(request):
    if request.method == 'POST':
        form = AddDomainForm(request.POST)
        if form.is_valid():
            org = form.cleaned_data['organization']
            active = form.cleaned_data['activate_immediately']
            dom = OrganizationDomain.objects.create(
                organization=org,
                domain=form.cleaned_data['domain'],
                is_custom=form.cleaned_data['is_custom'],
                is_primary=form.cleaned_data['is_primary'] and active,
                status=OrganizationDomain.Status.ACTIVE if active else OrganizationDomain.Status.PENDING_DNS,
                verified_at=timezone.now() if active else None,
            )
            SaaSAuditLog.objects.create(
                actor=request.user,
                organization=org,
                action='domain.added',
                details={'domain': dom.domain, 'status': dom.status},
            )
            messages.success(request, f"Added domain '{dom.domain}' to '{org.name}'.")
            return redirect('saas_admin:domains')
    else:
        form = AddDomainForm()

    domains = OrganizationDomain.objects.select_related('organization').all()
    return render(request, 'saas_admin/domains.html', {'domains': domains, 'form': form})


@saas_owner_required
@require_POST
def domain_action(request, domain_id):
    dom = get_object_or_404(OrganizationDomain, pk=domain_id)
    action = request.POST.get('action')
    if action == 'activate':
        dom.status = OrganizationDomain.Status.ACTIVE
        dom.verified_at = timezone.now()
        dom.save(update_fields=['status', 'verified_at'])
        messages.success(request, f"Activated '{dom.domain}'.")
    elif action == 'disable':
        dom.status = OrganizationDomain.Status.DISABLED
        dom.is_primary = False
        dom.save(update_fields=['status', 'is_primary'])
        messages.warning(request, f"Disabled '{dom.domain}'.")
    elif action == 'set_primary':
        dom.status = OrganizationDomain.Status.ACTIVE
        dom.verified_at = dom.verified_at or timezone.now()
        dom.is_primary = True
        dom.save()
        messages.success(request, f"Set '{dom.domain}' as primary for {dom.organization.slug}.")
    elif action == 'delete':
        if not dom.is_custom:
            messages.error(request, "System subdomain cannot be deleted.")
        else:
            name = dom.domain
            dom.delete()
            messages.warning(request, f"Deleted custom domain '{name}'.")
    return redirect(request.POST.get('next') or 'saas_admin:domains')


@saas_owner_required
def plan_list(request):
    if request.method == 'POST':
        form = SubscriptionPlanForm(request.POST)
        if form.is_valid():
            plan = form.save()
            messages.success(request, f"Created plan '{plan.name}'.")
            return redirect('saas_admin:plans')
    else:
        form = SubscriptionPlanForm()
    plans = SubscriptionPlan.objects.all()
    return render(request, 'saas_admin/plans.html', {'plans': plans, 'form': form})


@saas_owner_required
def plan_edit(request, plan_id):
    plan = get_object_or_404(SubscriptionPlan, pk=plan_id)
    if request.method == 'POST':
        form = SubscriptionPlanForm(request.POST, instance=plan)
        if form.is_valid():
            form.save()
            messages.success(request, f"Updated plan '{plan.name}'.")
            return redirect('saas_admin:plans')
    else:
        form = SubscriptionPlanForm(instance=plan)
    return render(request, 'saas_admin/plan_edit.html', {'plan': plan, 'form': form})


@saas_owner_required
def payment_list(request):
    status_filter = (request.GET.get('status') or '').strip()
    payments = PaymentRequest.objects.select_related('organization', 'plan', 'submitted_by', 'reviewed_by').all()
    if status_filter:
        payments = payments.filter(status=status_filter)
    return render(request, 'saas_admin/payments.html', {
        'payments': payments,
        'status_filter': status_filter,
        'status_choices': PaymentRequest.Status.choices,
    })


@saas_owner_required
@require_POST
def payment_review(request, payment_id):
    payment = get_object_or_404(PaymentRequest, pk=payment_id)
    action = request.POST.get('action')
    note = (request.POST.get('admin_note') or '').strip()
    if action == 'approve':
        if payment.approve(request.user, admin_note=note):
            send_payment_reviewed_email(payment, approved=True, request=request)
            messages.success(
                request,
                f"Approved {payment.get_payment_method_display()} payment {payment.transaction_id} for {payment.organization.name}.",
            )
        else:
            messages.info(request, f"Payment {payment.transaction_id} was already {payment.get_status_display().lower()}.")
    elif action == 'reject':
        if payment.reject(request.user, admin_note=note):
            send_payment_reviewed_email(payment, approved=False, request=request)
            messages.warning(request, f"Rejected payment {payment.transaction_id}.")
        else:
            messages.info(request, f"Payment {payment.transaction_id} was already {payment.get_status_display().lower()}.")
    next_url = (request.POST.get('next') or '').strip()
    if next_url.startswith('/') and not next_url.startswith('//'):
        return redirect(next_url)
    return redirect('saas_admin:payments')


@saas_owner_required
def platform_settings(request):
    config = PlatformConfig.get_solo()
    test_form = TestSMTPForm(initial={'recipient_email': getattr(request.user, 'email', '') or ''})
    if request.method == 'POST' and request.POST.get('action') == 'test_smtp':
        form = PlatformConfigForm(instance=config)
        test_form = TestSMTPForm(request.POST)
        if test_form.is_valid():
            recipient = test_form.cleaned_data['recipient_email']
            try:
                from django.conf import settings as django_settings
                from django.core.mail import send_mail
                from saas.email_backend import get_global_from_email

                if not config.smtp_enabled:
                    messages.warning(request, "Global SMTP is disabled. Enable 'SMTP enabled' and save settings first.")
                elif not (config.smtp_host or '').strip() and not getattr(django_settings, 'EMAIL_HOST', ''):
                    messages.error(request, "SMTP host is not configured in Platform Settings or EMAIL_HOST environment variables.")
                else:
                    sent = send_mail(
                        subject='Tabbycat SaaS Global SMTP Test',
                        message='Global SMTP email settings are working for all Tabbycat organizations and packages.',
                        from_email=get_global_from_email(),
                        recipient_list=[recipient],
                        fail_silently=False,
                    )
                    if sent:
                        messages.success(request, f"Test email sent to {recipient}.")
                    else:
                        messages.warning(request, "Test email was not sent (backend returned 0).")
            except Exception as exc:
                messages.error(request, f"SMTP test failed: {exc}")
            return redirect('saas_admin:settings')
    elif request.method == 'POST':
        form = PlatformConfigForm(request.POST, instance=config)
        if form.is_valid():
            form.save()
            SaaSAuditLog.objects.create(actor=request.user, action='platform.config_updated')
            messages.success(request, "Platform settings updated.")
            return redirect('saas_admin:settings')
    else:
        form = PlatformConfigForm(instance=config)
    return render(
        request,
        'saas_admin/settings.html',
        {
            'form': form,
            'test_form': test_form,
            'config': config,
            'smtp_password_set': bool(config.smtp_password),
        },
    )


@saas_owner_required
@require_POST
def reveal_smtp_password(request):
    admin_password = request.POST.get('admin_password', '')
    if not admin_password or not request.user.check_password(admin_password):
        return JsonResponse({'ok': False, 'error': 'Incorrect account password.'}, status=403)
    config = PlatformConfig.get_solo()
    SaaSAuditLog.objects.create(actor=request.user, action='platform.smtp_password_revealed')
    return JsonResponse({
        'ok': True,
        'has_password': bool(config.smtp_password),
        'smtp_password': config.smtp_password or '',
    })


@saas_owner_required
def notice_center(request):
    if request.method == 'POST':
        form = AdminNoticeForm(request.POST)
        if form.is_valid():
            audience = form.cleaned_data['audience']
            if audience == AdminNoticeForm.AUDIENCE_SELECTED:
                orgs = list(form.cleaned_data['organizations'].select_related('owner'))
            elif audience == AdminNoticeForm.AUDIENCE_ACTIVE:
                orgs = list(Organization.objects.select_related('owner').filter(status=Organization.Status.ACTIVE))
            elif audience == AdminNoticeForm.AUDIENCE_PENDING:
                orgs = list(Organization.objects.select_related('owner').filter(status=Organization.Status.PENDING))
            elif audience == AdminNoticeForm.AUDIENCE_SUSPENDED:
                orgs = list(Organization.objects.select_related('owner').filter(status=Organization.Status.SUSPENDED))
            else:
                orgs = list(Organization.objects.select_related('owner').all())

            sent_count = send_admin_bulk_notice_email(
                orgs,
                subject=form.cleaned_data['subject'],
                message=form.cleaned_data['message'],
                request=request,
            )
            SaaSAuditLog.objects.create(
                actor=request.user,
                action='platform.bulk_notice_sent',
                details={
                    'audience': audience,
                    'org_count': len(orgs),
                    'recipient_count': sent_count,
                    'subject': form.cleaned_data['subject'],
                },
            )
            if sent_count:
                messages.success(request, f"Dispatched notice '{form.cleaned_data['subject']}' to {sent_count} recipient(s).")
            else:
                messages.warning(request, "No valid recipient email addresses found for the selected audience.")
            return redirect('saas_admin:notices')
    else:
        form = AdminNoticeForm()

    recent_notices = SaaSAuditLog.objects.select_related('actor').filter(
        action='platform.bulk_notice_sent'
    )[:15]
    return render(
        request,
        'saas_admin/notices.html',
        {
            'form': form,
            'recent_notices': recent_notices,
        },
    )
