from django.core.management.base import BaseCommand, CommandError

from saas.backup import run_database_backup


class Command(BaseCommand):
    help = "Create a gzip-compressed PostgreSQL backup and upload to Cloudflare R2 / S3 (or local backups/)."

    def add_arguments(self, parser):
        parser.add_argument(
            '--schema',
            dest='schema',
            default=None,
            help='Optional single PostgreSQL schema name to back up (defaults to full database).',
        )
        parser.add_argument(
            '--retention-days',
            dest='retention_days',
            type=int,
            default=None,
            help='Delete backups older than this many days (defaults to DB_BACKUP_RETENTION_DAYS or 14).',
        )

    def handle(self, *args, **options):
        try:
            result = run_database_backup(
                schema_name=options.get('schema'),
                retention_days=options.get('retention_days'),
            )
        except Exception as exc:
            raise CommandError(f"Database backup failed: {exc}") from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Backup complete: {result['filename']} ({result['size_mb']} MB) -> "
                f"{result['location']} (pruned {result['pruned']} old backup(s))."
            )
        )
