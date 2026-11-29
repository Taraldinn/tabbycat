from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import saas.models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='PlatformConfig',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('registration_mode', models.CharField(
                    choices=[('APPROVAL_REQUIRED', 'Admin Approval Required'), ('INSTANT_TRIAL', 'Instant Trial Provisioning')],
                    default='APPROVAL_REQUIRED',
                    max_length=30,
                )),
                ('default_trial_days', models.PositiveIntegerField(default=14)),
                ('enforce_subscription_access', models.BooleanField(default=False)),
                ('bkash_number', models.CharField(default='01700-000000 (Personal/Merchant)', max_length=40)),
                ('nagad_number', models.CharField(default='01800-000000 (Personal/Merchant)', max_length=40)),
                ('rocket_number', models.CharField(default='01900-0000000', max_length=40)),
                ('bank_details', models.TextField(blank=True, default='Bank: Dutch-Bangla Bank PLC\nAccount Name: Tabbycat SaaS\nAccount No: 123.456.7890')),
                ('payment_instructions', models.TextField(blank=True, default='Send the plan fee via bKash, Nagad, Rocket, or Bank transfer and submit your Transaction ID & sender number below. Your subscription activates once verified by the platform admin.')),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.CreateModel(
            name='Organization',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=150)),
                ('slug', models.SlugField(unique=True, validators=[saas.models.validate_org_slug])),
                ('schema_name', models.CharField(editable=False, max_length=63, unique=True)),
                ('contact_email', models.EmailField(max_length=254)),
                ('status', models.CharField(
                    choices=[('PENDING', 'Pending Approval'), ('ACTIVE', 'Active'), ('SUSPENDED', 'Suspended'), ('REJECTED', 'Rejected')],
                    default='PENDING',
                    max_length=20,
                )),
                ('db_provisioned', models.BooleanField(default=False)),
                ('last_migrated_at', models.DateTimeField(blank=True, null=True)),
                ('initial_admin_username', models.CharField(default='admin', max_length=150)),
                ('notes', models.TextField(blank=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('approved_at', models.DateTimeField(blank=True, null=True)),
                ('approved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='approved_organizations', to=settings.AUTH_USER_MODEL)),
                ('owner', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='owned_organizations', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['-created_at'],
            },
        ),
        migrations.CreateModel(
            name='OrganizationDomain',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('domain', models.CharField(max_length=255, unique=True, validators=[saas.models.validate_domain_name])),
                ('is_primary', models.BooleanField(default=False)),
                ('is_custom', models.BooleanField(default=True)),
                ('verification_token', models.CharField(blank=True, editable=False, max_length=64)),
                ('status', models.CharField(
                    choices=[('PENDING_DNS', 'Pending DNS Verification'), ('ACTIVE', 'Active'), ('DISABLED', 'Disabled')],
                    default='PENDING_DNS',
                    max_length=20,
                )),
                ('verified_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='domains', to='saas.organization')),
            ],
            options={
                'ordering': ['-is_primary', 'is_custom', 'domain'],
            },
        ),
        migrations.CreateModel(
            name='SaaSAuditLog',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(max_length=100)),
                ('details', models.JSONField(blank=True, default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='saas_audit_logs', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='audit_logs', to='saas.organization')),
            ],
            options={
                'ordering': ['-created_at'],
            },
        ),
    ]
