from django.core.management.base import BaseCommand

from saas.lifecycle import deactivate_all_expired_tournaments


class Command(BaseCommand):
    help = "Deactivate tournaments across all tenant schemas that have passed their 3-month expiry."

    def handle(self, *args, **options):
        count = deactivate_all_expired_tournaments()
        self.stdout.write(self.style.SUCCESS(f"Deactivated {count} expired tournament(s)."))
