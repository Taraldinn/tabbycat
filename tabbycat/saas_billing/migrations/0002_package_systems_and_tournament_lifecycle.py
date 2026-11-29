from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ('saas', '0001_initial'),
        ('saas_billing', '0001_initial'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='subscriptionplan',
            options={'ordering': ['package_type', 'sort_order', 'price_bdt', 'id']},
        ),
        migrations.AddField(
            model_name='subscriptionplan',
            name='auto_deactivate_days',
            field=models.PositiveIntegerField(
                default=90,
                help_text='Days after tournament creation before tournament is automatically deactivated (0 = never).',
            ),
        ),
        migrations.AddField(
            model_name='subscriptionplan',
            name='name_lock_days',
            field=models.PositiveIntegerField(
                default=30,
                help_text='Days after tournament creation before renaming is blocked (0 = no lock).',
            ),
        ),
        migrations.AddField(
            model_name='subscriptionplan',
            name='package_type',
            field=models.CharField(
                choices=[
                    ('SUBSCRIPTION', 'Present System (Organization Subscription)'),
                    ('INDIVIDUAL_TOURNAMENT', 'Individual Tournament Package'),
                ],
                default='SUBSCRIPTION',
                max_length=30,
            ),
        ),
        migrations.AddField(
            model_name='subscriptionplan',
            name='tournaments_granted',
            field=models.PositiveIntegerField(
                default=1,
                help_text='For Individual Tournament Package: number of tournament licenses granted per purchase.',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptionplan',
            name='billing_cycle_days',
            field=models.PositiveIntegerField(
                default=30,
                help_text='Subscription validity in days (for Present System) or tournament duration.',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptionplan',
            name='max_tournaments',
            field=models.PositiveIntegerField(
                default=1,
                help_text='For Present System: max active tournaments (0 means unlimited).',
            ),
        ),
        migrations.CreateModel(
            name='TournamentPackageGrant',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('status', models.CharField(
                    choices=[
                        ('AVAILABLE', 'Available'),
                        ('IN_USE', 'Active on Tournament'),
                        ('EXPIRED', 'Expired / Deactivated'),
                    ],
                    default='AVAILABLE',
                    max_length=20,
                )),
                ('granted_at', models.DateTimeField(auto_now_add=True)),
                ('consumed_at', models.DateTimeField(blank=True, null=True)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='tournament_grants', to='saas.organization')),
                ('payment_request', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='tournament_grants', to='saas_billing.paymentrequest')),
                ('plan', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='tournament_grants', to='saas_billing.subscriptionplan')),
            ],
            options={
                'ordering': ['granted_at', 'id'],
            },
        ),
        migrations.CreateModel(
            name='TenantTournamentRecord',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('tenant_tournament_id', models.PositiveIntegerField()),
                ('initial_name', models.CharField(max_length=150)),
                ('initial_short_name', models.CharField(blank=True, max_length=50)),
                ('initial_slug', models.CharField(max_length=100)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('name_locked_at', models.DateTimeField(blank=True, null=True)),
                ('deactivate_at', models.DateTimeField(blank=True, null=True)),
                ('is_deactivated', models.BooleanField(default=False)),
                ('deactivated_at', models.DateTimeField(blank=True, null=True)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='tournament_records', to='saas.organization')),
                ('package_grant', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='tournament_record', to='saas_billing.tournamentpackagegrant')),
            ],
            options={
                'ordering': ['-created_at'],
                'constraints': [models.UniqueConstraint(fields=('organization', 'tenant_tournament_id'), name='uniq_org_tenant_tournament_id')],
            },
        ),
    ]
