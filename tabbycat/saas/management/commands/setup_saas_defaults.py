import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from saas.models import PlatformConfig
from saas.schema import public_schema_context
from saas_billing.models import OrganizationSubscription, SubscriptionPlan


class Command(BaseCommand):
    help = "Initialize default PlatformConfig, SubscriptionPlans (Present + Individual Tournament), and optional superuser."

    def handle(self, *args, **options):
        with public_schema_context():
            config = PlatformConfig.get_solo()
            self.stdout.write(f"PlatformConfig ready (mode={config.registration_mode})")

            # Deactivate legacy monthly subscription plans and expire legacy subscriptions
            SubscriptionPlan.objects.filter(
                package_type=SubscriptionPlan.PackageType.SUBSCRIPTION,
            ).update(is_active=False)
            OrganizationSubscription.objects.all().update(status=OrganizationSubscription.Status.EXPIRED)

            default_plans = [
                {
                    'slug': 'free-trial',
                    'name': 'Free Trial (1 Tournament)',
                    'package_type': SubscriptionPlan.PackageType.INDIVIDUAL_TOURNAMENT,
                    'tagline': 'Try Tabbycat SaaS with 1 complimentary tournament license',
                    'price_bdt': 0,
                    'billing_cycle_days': 90,
                    'max_tournaments': 1,
                    'tournaments_granted': 1,
                    'max_teams_per_tournament': 40,
                    'max_custom_domains': 0,
                    'name_lock_days': 30,
                    'auto_deactivate_days': 90,
                    'is_trial': True,
                    'is_active': True,
                    'sort_order': 1,
                },
                {
                    'slug': 'single-tournament',
                    'name': 'Single Tournament Package',
                    'package_type': SubscriptionPlan.PackageType.INDIVIDUAL_TOURNAMENT,
                    'tagline': 'Pay per tournament: 1 tournament active up to 3 months (name locked after 1 month)',
                    'price_bdt': 800,
                    'billing_cycle_days': 90,
                    'max_tournaments': 1,
                    'tournaments_granted': 1,
                    'max_teams_per_tournament': 80,
                    'max_custom_domains': 0,
                    'name_lock_days': 30,
                    'auto_deactivate_days': 90,
                    'is_trial': False,
                    'is_active': True,
                    'sort_order': 2,
                },
                {
                    'slug': 'major-tournament',
                    'name': 'Major Tournament Package',
                    'package_type': SubscriptionPlan.PackageType.INDIVIDUAL_TOURNAMENT,
                    'tagline': '1 flagship tournament with unlimited teams & custom domain (3 months active, 1-month name lock)',
                    'price_bdt': 2000,
                    'billing_cycle_days': 90,
                    'max_tournaments': 1,
                    'tournaments_granted': 1,
                    'max_teams_per_tournament': 0,
                    'max_custom_domains': 1,
                    'name_lock_days': 30,
                    'auto_deactivate_days': 90,
                    'is_trial': False,
                    'is_active': True,
                    'sort_order': 3,
                },
            ]
            for item in default_plans:
                slug = item.pop('slug')
                plan, created = SubscriptionPlan.objects.get_or_create(slug=slug, defaults=item)
                if not created:
                    SubscriptionPlan.objects.filter(slug=slug).update(**item)
                    plan.refresh_from_db()
                verb = "Created" if created else "Verified"
                self.stdout.write(f"  {verb} plan: {plan.name} [{plan.package_type}]")

            username = os.environ.get('DJANGO_SUPERUSER_USERNAME')
            password = os.environ.get('DJANGO_SUPERUSER_PASSWORD')
            email = os.environ.get('DJANGO_SUPERUSER_EMAIL', 'admin@example.com')
            if username and password:
                User = get_user_model()
                if not User.objects.filter(username=username).exists():
                    User.objects.create_superuser(username=username, email=email, password=password)
                    self.stdout.write(self.style.SUCCESS(f"Created platform superuser '{username}'"))
