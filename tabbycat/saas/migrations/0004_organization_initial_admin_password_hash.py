from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('saas', '0003_platformconfig_footer'),
    ]

    operations = [
        migrations.AddField(
            model_name='organization',
            name='initial_admin_password_hash',
            field=models.CharField(blank=True, default='', editable=False, max_length=128),
        ),
    ]
