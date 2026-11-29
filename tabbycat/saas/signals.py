from django.core.exceptions import ValidationError
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from saas.lifecycle import (
    can_create_tenant_tournament,
    record_tournament_created,
    validate_tournament_update,
)
from saas.schema import PUBLIC_SCHEMA, get_current_schema, get_current_tenant


def _is_active_tenant_context() -> bool:
    return get_current_schema() != PUBLIC_SCHEMA and get_current_tenant() is not None


@receiver(pre_save, sender='tournaments.Tournament')
def saas_tournament_pre_save(sender, instance, **kwargs):
    if not _is_active_tenant_context():
        return
    tenant = get_current_tenant()
    if instance.pk is None:
        allowed, _source, reason = can_create_tenant_tournament(tenant)
        if not allowed:
            raise ValidationError(reason)
    else:
        validate_tournament_update(tenant, instance)


@receiver(post_save, sender='tournaments.Tournament')
def saas_tournament_post_save(sender, instance, created, **kwargs):
    if not created or not _is_active_tenant_context():
        return
    tenant = get_current_tenant()
    record_tournament_created(tenant, instance)


def install_tournament_clean_hook():
    """Wrap Tournament.clean so forms and Django Admin surface 1-month name-lock and
    3-month expiry errors as inline form ValidationErrors rather than server errors.
    """
    from tournaments.models import Tournament

    if getattr(Tournament, '_saas_clean_hooked', False):
        return

    orig_clean = Tournament.clean

    def _saas_clean(self, *args, **kwargs):
        orig_clean(self, *args, **kwargs)
        if _is_active_tenant_context():
            tenant = get_current_tenant()
            if self.pk is None:
                allowed, _source, reason = can_create_tenant_tournament(tenant)
                if not allowed:
                    raise ValidationError(reason)
            else:
                validate_tournament_update(tenant, self)

    Tournament.clean = _saas_clean
    Tournament._saas_clean_hooked = True
