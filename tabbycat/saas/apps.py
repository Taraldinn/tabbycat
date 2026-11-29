from django.apps import AppConfig


class SaasConfig(AppConfig):
    default_auto_field = 'django.db.models.AutoField'
    name = 'saas'
    verbose_name = 'Multi-Tenant SaaS Core'

    def ready(self):
        import saas.signals  # noqa: F401
        from saas.signals import install_tournament_clean_hook

        install_tournament_clean_hook()
