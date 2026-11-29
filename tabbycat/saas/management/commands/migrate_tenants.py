from django.core.management.base import BaseCommand

from saas.models import Organization
from saas.schema import migrate_tenant_schema, public_schema_context


class Command(BaseCommand):
    help = "Migrate all provisioned (or specified) tenant PostgreSQL schemas."

    def add_arguments(self, parser):
        parser.add_argument(
            '--slug',
            type=str,
            help='Migrate only the tenant schema with this organization slug.',
        )
        parser.add_argument(
            '--all',
            action='store_true',
            help='Include non-provisioned organizations as well.',
        )

    def handle(self, *args, **options):
        with public_schema_context():
            qs = Organization.objects.all()
            if options.get('slug'):
                qs = qs.filter(slug=options['slug'].strip().lower())
            elif not options.get('all'):
                qs = qs.filter(db_provisioned=True)
            orgs = list(qs)

        if not orgs:
            self.stdout.write(self.style.WARNING("No matching tenant schemas to migrate."))
            return

        for org in orgs:
            self.stdout.write(f"Migrating schema {org.schema_name} ({org.slug})...")
            migrate_tenant_schema(org)
            self.stdout.write(self.style.SUCCESS(f"  Done: {org.schema_name}"))
