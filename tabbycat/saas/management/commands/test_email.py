import sys
from django.core.management.base import BaseCommand
from django.core.mail import send_mail
from django.conf import settings
from saas.email_backend import get_global_from_email


class Command(BaseCommand):
    help = "Send a test email using Tabbycat SaaS SMTP configuration"

    def add_arguments(self, parser):
        parser.add_argument(
            "recipient",
            nargs="?",
            default="kferdoush617@gmail.com",
            help="Recipient email address (default: kferdoush617@gmail.com)",
        )

    def handle(self, *args, **options):
        recipient = options["recipient"]
        from_email = get_global_from_email()

        self.stdout.write(f"Testing SMTP email sending...")
        self.stdout.write(f"  SMTP Host: {getattr(settings, 'EMAIL_HOST', 'not set')}:{getattr(settings, 'EMAIL_PORT', 587)}")
        self.stdout.write(f"  SSL/TLS:   SSL={getattr(settings, 'EMAIL_USE_SSL', False)}, TLS={getattr(settings, 'EMAIL_USE_TLS', False)}")
        self.stdout.write(f"  From:      {from_email}")
        self.stdout.write(f"  To:        {recipient}")

        try:
            count = send_mail(
                subject="Tabbycat SaaS — SMTP Verification Test",
                message=(
                    "Hello!\n\n"
                    "This test email confirms that your Tabbycat SaaS email sending configuration "
                    "is properly connected and functional.\n\n"
                    "Configuration:\n"
                    f"- SMTP Host: {getattr(settings, 'EMAIL_HOST', '')}:{getattr(settings, 'EMAIL_PORT', '')}\n"
                    f"- From: {from_email}\n"
                    f"- To: {recipient}\n\n"
                    "Regards,\nTabbycat Team"
                ),
                from_email=from_email,
                recipient_list=[recipient],
                fail_silently=False,
            )
            self.stdout.write(self.style.SUCCESS(f"SUCCESS: Sent {count} test email(s) to {recipient}!"))
        except Exception as exc:
            self.stdout.write(self.style.ERROR(f"FAILED: Could not send email: {exc}"))
            sys.exit(1)
