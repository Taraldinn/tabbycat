import logging
import re
import threading
from html import unescape
from typing import Iterable, List, Optional

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils.html import strip_tags

from saas.email_backend import get_global_from_email, get_global_smtp_config
from saas.urls_helper import build_org_url, build_portal_base_url

logger = logging.getLogger(__name__)


def _dedupe_emails(emails: Iterable[Optional[str]]) -> List[str]:
    seen = set()
    result = []
    for raw in emails:
        addr = (raw or '').strip()
        if not addr or '@' not in addr:
            continue
        key = addr.lower()
        if key not in seen:
            seen.add(key)
            result.append(addr)
    return result


def _get_brand_context(config=None) -> dict:
    cfg = config or get_global_smtp_config()
    brand_name = (getattr(cfg, 'footer_brand_name', '') or '').strip() or 'Tabbycat SaaS'
    support_email = (getattr(cfg, 'footer_support_email', '') or '').strip()
    support_url = (getattr(cfg, 'footer_support_url', '') or '').strip()
    return {
        'brand_name': brand_name,
        'support_email': support_email,
        'support_url': support_url,
    }


def _get_org_recipients(org) -> List[str]:
    owner_email = getattr(getattr(org, 'owner', None), 'email', '')
    return _dedupe_emails([getattr(org, 'contact_email', ''), owner_email])


def _get_admin_recipients(config=None) -> List[str]:
    cfg = config or get_global_smtp_config()
    candidates: List[Optional[str]] = []
    if cfg and getattr(cfg, 'footer_support_email', '').strip():
        candidates.append(cfg.footer_support_email.strip())

    User = get_user_model()
    try:
        candidates.extend(
            User.objects.filter(is_superuser=True, is_active=True)
            .exclude(email='')
            .values_list('email', flat=True)
        )
    except Exception:
        logger.debug("Unable to query superuser emails for admin alert.", exc_info=True)

    for entry in getattr(settings, 'ADMINS', ()) or ():
        if isinstance(entry, str):
            candidates.append(entry)
        elif isinstance(entry, (tuple, list)) and len(entry) >= 2:
            candidates.append(entry[1])

    return _dedupe_emails(candidates)


def _get_urls(request=None, org=None) -> dict:
    client_sub = getattr(settings, 'SAAS_CLIENT_SUBDOMAIN', 'client')
    admin_sub = getattr(settings, 'SAAS_ADMIN_SUBDOMAIN', 'admin')
    base_domain = getattr(settings, 'TABBYCAT_BASE_DOMAIN', 'example.com')

    if request is not None:
        client_url = f"{build_portal_base_url(request, client_sub)}/"
        admin_url = f"{build_portal_base_url(request, admin_sub)}/"
        org_url = build_org_url(request, org) if org is not None else ''
    else:
        client_url = f"https://{client_sub}.{base_domain}/"
        admin_url = f"https://{admin_sub}.{base_domain}/"
        org_url = org.get_primary_url('https') if org is not None else ''

    return {
        'client_url': client_url,
        'admin_url': admin_url,
        'org_url': org_url,
    }


def _html_to_text(html: str) -> str:
    text = re.sub(r'<(?:br|p|div|li|tr|h[1-6])[^>]*>', '\n', html, flags=re.IGNORECASE)
    text = unescape(strip_tags(text))
    lines = [line.strip() for line in text.splitlines()]
    cleaned = '\n'.join(line for line in lines if line)
    return cleaned


def _send_saas_email(
    subject: str,
    to_emails: List[str],
    template_name: str,
    context: dict,
) -> int:
    recipients = _dedupe_emails(to_emails)
    if not recipients:
        return 0

    try:
        html_body = render_to_string(f"saas/emails/{template_name}", context)
        text_body = _html_to_text(html_body)
        msg = EmailMultiAlternatives(
            subject=subject,
            body=text_body,
            from_email=get_global_from_email(),
            to=recipients,
        )
        msg.attach_alternative(html_body, 'text/html')

        backend_path = (getattr(settings, 'EMAIL_BACKEND', '') or '').lower()
        if any(name in backend_path for name in ('locmem', 'dummy', 'console')):
            return msg.send(fail_silently=False)

        def _deliver():
            try:
                msg.send(fail_silently=False)
            except Exception:
                logger.exception("Failed to send SaaS email '%s' to %s", subject, recipients)

        threading.Thread(target=_deliver, name=f"saas-email-{template_name}", daemon=True).start()
        return 1
    except Exception:
        logger.exception("Failed to prepare SaaS email '%s' to %s", subject, recipients)
        return 0


def send_registration_welcome_email(org, is_instant: bool, request=None) -> int:
    """Send welcome email after organization registration (instant or pending)."""
    config = get_global_smtp_config()
    brand = _get_brand_context(config)
    urls = _get_urls(request=request, org=org)
    recipients = _get_org_recipients(org)

    if is_instant:
        template_name = 'welcome_instant.html'
        subject = f"Welcome to {brand['brand_name']} — {org.name} is ready!"
    else:
        template_name = 'welcome_pending.html'
        subject = f"Welcome to {brand['brand_name']} — Registration received for {org.name}"

    context = {
        **brand,
        **urls,
        'org': org,
        'is_instant': is_instant,
        'trial_days': getattr(config, 'default_trial_days', 14) if config else 14,
        'subject': subject,
    }
    return _send_saas_email(subject, recipients, template_name, context)


def send_admin_new_registration_email(org, request=None) -> int:
    """Notify platform admins when a new registration awaits approval."""
    config = get_global_smtp_config()
    brand = _get_brand_context(config)
    urls = _get_urls(request=request, org=org)
    recipients = _get_admin_recipients(config)

    subject = f"[{brand['brand_name']} Admin] New registration awaiting approval: {org.name}"
    context = {
        **brand,
        **urls,
        'org': org,
        'queue_url': f"{urls['admin_url']}registrations/",
        'subject': subject,
    }
    return _send_saas_email(subject, recipients, 'admin_new_registration.html', context)


def send_registration_approved_email(org, request=None) -> int:
    """Notify customer when their pending organization is approved and provisioned."""
    config = get_global_smtp_config()
    brand = _get_brand_context(config)
    urls = _get_urls(request=request, org=org)
    recipients = _get_org_recipients(org)

    subject = f"Your {brand['brand_name']} workspace '{org.name}' is approved!"
    context = {
        **brand,
        **urls,
        'org': org,
        'subject': subject,
    }
    return _send_saas_email(subject, recipients, 'registration_approved.html', context)


def send_registration_rejected_email(org, reason: str = '', request=None) -> int:
    """Notify customer when their organization registration is rejected."""
    config = get_global_smtp_config()
    brand = _get_brand_context(config)
    urls = _get_urls(request=request, org=org)
    recipients = _get_org_recipients(org)

    subject = f"Update on your {brand['brand_name']} registration for '{org.name}'"
    context = {
        **brand,
        **urls,
        'org': org,
        'reason': (reason or '').strip(),
        'subject': subject,
    }
    return _send_saas_email(subject, recipients, 'registration_rejected.html', context)


def send_organization_status_email(org, action: str, request=None) -> int:
    """Notify customer when their organization is suspended or reactivated."""
    config = get_global_smtp_config()
    brand = _get_brand_context(config)
    urls = _get_urls(request=request, org=org)
    recipients = _get_org_recipients(org)

    is_suspended = action == 'suspend'
    if is_suspended:
        subject = f"Your {brand['brand_name']} workspace '{org.name}' has been suspended"
    else:
        subject = f"Your {brand['brand_name']} workspace '{org.name}' has been reactivated"

    context = {
        **brand,
        **urls,
        'org': org,
        'is_suspended': is_suspended,
        'subject': subject,
    }
    return _send_saas_email(subject, recipients, 'organization_status.html', context)


def send_payment_submitted_email(payment, request=None) -> int:
    """Send confirmation receipt to customer when manual payment proof is submitted."""
    config = get_global_smtp_config()
    brand = _get_brand_context(config)
    org = payment.organization
    urls = _get_urls(request=request, org=org)
    recipients = _dedupe_emails([
        getattr(payment.submitted_by, 'email', ''),
        *_get_org_recipients(org),
    ])

    subject = f"Payment proof received for {org.name} ({payment.transaction_id})"
    context = {
        **brand,
        **urls,
        'org': org,
        'payment': payment,
        'subscription_url': f"{urls['client_url']}subscription/",
        'subject': subject,
    }
    return _send_saas_email(subject, recipients, 'payment_submitted.html', context)


def send_admin_new_payment_email(payment, request=None) -> int:
    """Notify platform admins when a new manual payment proof is submitted."""
    config = get_global_smtp_config()
    brand = _get_brand_context(config)
    org = payment.organization
    urls = _get_urls(request=request, org=org)
    recipients = _get_admin_recipients(config)

    subject = f"[{brand['brand_name']} Admin] New payment submitted: {org.name} ({payment.amount_bdt} BDT)"
    context = {
        **brand,
        **urls,
        'org': org,
        'payment': payment,
        'payments_url': f"{urls['admin_url']}payments/",
        'subject': subject,
    }
    return _send_saas_email(subject, recipients, 'admin_new_payment.html', context)


def send_payment_reviewed_email(payment, approved: bool, request=None) -> int:
    """Notify customer when their manual payment is approved or rejected."""
    config = get_global_smtp_config()
    brand = _get_brand_context(config)
    org = payment.organization
    urls = _get_urls(request=request, org=org)
    recipients = _dedupe_emails([
        getattr(payment.submitted_by, 'email', ''),
        *_get_org_recipients(org),
    ])

    if approved:
        subject = f"Payment approved — {payment.plan.name} activated for {org.name}"
    else:
        subject = f"Payment verification failed for {org.name} ({payment.transaction_id})"

    context = {
        **brand,
        **urls,
        'org': org,
        'payment': payment,
        'approved': approved,
        'subscription_url': f"{urls['client_url']}subscription/",
        'subject': subject,
    }
    return _send_saas_email(subject, recipients, 'payment_reviewed.html', context)


def send_tenant_password_reset_email(org, username: str, request=None) -> int:
    """Notify organization owner/contact when a tenant admin password is reset."""
    config = get_global_smtp_config()
    brand = _get_brand_context(config)
    urls = _get_urls(request=request, org=org)
    recipients = _get_org_recipients(org)

    subject = f"Tenant admin password updated for '{org.name}'"
    context = {
        **brand,
        **urls,
        'org': org,
        'username': username,
        'subject': subject,
    }
    return _send_saas_email(subject, recipients, 'tenant_password_reset.html', context)


def send_admin_bulk_notice_email(organizations, subject: str, message: str, request=None) -> int:
    """Send an administrative notice / bulk email to unique organization owner & contact emails."""
    config = get_global_smtp_config()
    brand = _get_brand_context(config)
    urls = _get_urls(request=request, org=None)

    raw_recipients: List[str] = []
    for org in organizations:
        raw_recipients.extend(_get_org_recipients(org))
    recipients = _dedupe_emails(raw_recipients)
    if not recipients:
        return 0

    clean_subject = (subject or '').strip()
    clean_message = (message or '').strip()
    context = {
        **brand,
        **urls,
        'notice_subject': clean_subject,
        'notice_message': clean_message,
        'subject': clean_subject,
    }
    sent_count = 0
    for recipient in recipients:
        sent_count += _send_saas_email(clean_subject, [recipient], 'admin_notice.html', context)
    return sent_count


def send_client_password_reset_email(user, reset_url: str, request=None) -> int:
    """Send a password reset link to a client portal user."""
    email = (getattr(user, 'email', '') or '').strip()
    if not email:
        return 0

    config = get_global_smtp_config()
    brand = _get_brand_context(config)
    urls = _get_urls(request=request, org=None)
    username = user.get_username() if hasattr(user, 'get_username') else getattr(user, 'username', '')

    subject = f"Reset your {brand['brand_name']} Client Portal password"
    context = {
        **brand,
        **urls,
        'user': user,
        'username': username,
        'reset_url': reset_url,
        'subject': subject,
    }
    return _send_saas_email(subject, [email], 'client_password_reset.html', context)

