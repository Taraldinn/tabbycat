from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from saas.models import Organization
from saas.schema import provision_tenant_schema, public_schema_context
from saas_billing.models import OrganizationSubscription, SubscriptionPlan


class Command(BaseCommand):
    help = "Create and provision a new tenant organization with its own PostgreSQL schema."

    def add_arguments(self, parser):
        parser.add_argument('--name', required=True)
        parser.add_argument('--slug', required=True)
        parser.add_argument('--owner', required=True, help='Platform username for owner')
        parser.add_argument('--email', required=True)
        parser.add_argument('--tenant-admin-user', default='admin')
        parser.add_argument('--tenant-admin-password', default='changeme123')

    def handle(self, *args, **options):
        with public_schema_context():
            User = get_user_model()
            try:
                owner = User.objects.get(username=options['owner'])
            except User.DoesNotExist as exc:
                raise CommandError(f"Platform user '{options['owner']}' not found.") from exc

            org = Organization.objects.create(
                name=options['name'],
                slug=options['slug'],
                owner=owner,
                contact_email=options['email'],
                status=Organization.Status.ACTIVE,
                initial_admin_username=options['tenant_admin_user'],
            )
            org.ensure_system_domain()

            trial_plan = SubscriptionPlan.objects.filter(is_active=True).order_by('sort_order').first()
            if trial_plan:
                OrganizationSubscription.activate_for_plan(org, trial_plan, is_trial=trial_plan.is_trial)

        provision_tenant_schema(
            org,
            admin_username=options['tenant_admin_user'],
            admin_email=options['email'],
            admin_password=options['tenant_admin_password'],
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Provisioned organization '{org.name}' -> schema '{org.schema_name}' ({org.default_subdomain})"
            )
        )
