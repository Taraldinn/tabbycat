from django.conf import settings

from saas.schema import PUBLIC_SCHEMA, get_current_schema


class TenantDatabaseRouter:
    """Separate SaaS control-plane migrations (public) from Tabbycat core migrations (tenant schemas)."""

    PUBLIC_ONLY_APPS = frozenset({'saas', 'saas_billing'})
    PUBLIC_SHARED_APPS = frozenset({'contenttypes', 'auth', 'sessions', 'admin', 'messages', 'authtoken'})

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        schema = get_current_schema()
        if schema == PUBLIC_SCHEMA:
            if getattr(settings, 'SAAS_ALLOW_CORE_IN_PUBLIC', False):
                return True
            return app_label in self.PUBLIC_ONLY_APPS or app_label in self.PUBLIC_SHARED_APPS
        return app_label not in self.PUBLIC_ONLY_APPS
