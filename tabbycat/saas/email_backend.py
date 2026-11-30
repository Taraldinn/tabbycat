import logging
from email.utils import formataddr, parseaddr
from typing import Optional

from django.conf import settings
from django.core.mail.backends.smtp import EmailBackend as DjangoSMTPEmailBackend

from saas.schema import public_schema_context

logger = logging.getLogger(__name__)


def get_global_smtp_config() -> Optional[object]:
    """Safely load PlatformConfig from the public schema."""
    try:
        from saas.models import PlatformConfig
        with public_schema_context():
            return PlatformConfig.get_solo()
    except Exception:
        return None


def get_global_from_email() -> str:
    """Return configured global From email (PlatformConfig first, then settings.DEFAULT_FROM_EMAIL)."""
    config = get_global_smtp_config()
    if config and getattr(config, 'smtp_from_email', '').strip():
        return config.smtp_from_email.strip()
    return getattr(settings, 'DEFAULT_FROM_EMAIL', 'webmaster@localhost')


class SaaSEmailBackend(DjangoSMTPEmailBackend):
    """Global SMTP backend shared across all tenant organizations and packages.

    Reads SMTP credentials from PlatformConfig (editable in SaaS Admin /settings/)
    when `smtp_host` is configured, otherwise falls back to Django EMAIL_* env settings.
    """

    def __init__(
        self,
        host=None,
        port=None,
        username=None,
        password=None,
        use_tls=None,
        fail_silently=False,
        use_ssl=None,
        timeout=None,
        ssl_keyfile=None,
        ssl_certfile=None,
        **kwargs,
    ):
        config = get_global_smtp_config()
        self._smtp_enabled = True if config is None else bool(config.smtp_enabled)
        self._global_from_email = (
            config.smtp_from_email.strip()
            if config and getattr(config, 'smtp_from_email', '').strip()
            else ''
        )

        if config and getattr(config, 'smtp_host', '').strip():
            host = host or config.smtp_host.strip()
            port = port if port is not None else (config.smtp_port or 587)
            username = config.smtp_username.strip() if username is None else username
            password = config.smtp_password if password is None else password
            if use_ssl is None:
                use_ssl = bool(config.smtp_use_ssl)
            if use_tls is None:
                use_tls = False if use_ssl else bool(config.smtp_use_tls)

        if timeout is None:
            timeout = getattr(settings, 'EMAIL_TIMEOUT', None) or 10

        super().__init__(
            host=host,
            port=port,
            username=username,
            password=password,
            use_tls=use_tls,
            fail_silently=fail_silently,
            use_ssl=use_ssl,
            timeout=timeout,
            ssl_keyfile=ssl_keyfile,
            ssl_certfile=ssl_certfile,
            **kwargs,
        )

    def _apply_global_from_email(self, message) -> None:
        if not self._global_from_email:
            return
        display_name, addr = parseaddr(message.from_email or '')
        default_from = getattr(settings, 'DEFAULT_FROM_EMAIL', 'webmaster@localhost')
        if not addr or addr in (default_from, 'webmaster@localhost'):
            _g_name, g_addr = parseaddr(self._global_from_email)
            target_addr = g_addr or self._global_from_email
            if display_name:
                message.from_email = formataddr((display_name, target_addr))
            else:
                message.from_email = self._global_from_email

    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        if not self._smtp_enabled:
            logger.warning("Global SMTP mailing is disabled in PlatformConfig; skipping %d email(s).", len(email_messages))
            return 0
        for msg in email_messages:
            self._apply_global_from_email(msg)
        return super().send_messages(email_messages)
