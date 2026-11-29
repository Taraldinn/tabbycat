from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('saas', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='platformconfig',
            name='smtp_enabled',
            field=models.BooleanField(
                default=True,
                help_text='Enable global SMTP mailing for all organizations and packages.',
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='smtp_host',
            field=models.CharField(
                blank=True,
                default='',
                help_text='Global SMTP host (leave blank to use environment EMAIL_HOST).',
                max_length=255,
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='smtp_port',
            field=models.PositiveIntegerField(default=587),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='smtp_use_tls',
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='smtp_use_ssl',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='smtp_username',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='smtp_password',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='smtp_from_email',
            field=models.CharField(
                blank=True,
                default='',
                help_text='Global default From email (e.g. Tabbycat <noreply@yourdomain.com>).',
                max_length=255,
            ),
        ),
    ]
