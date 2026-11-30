from datetime import timedelta

from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from saas.channels import TenantInMemoryChannelLayer
from saas.lifecycle import deactivate_all_expired_tournaments
from saas.models import Organization, OrganizationDomain, PlatformConfig
from saas.schema import (
    drop_tenant_schema,
    get_schema_stats,
    provision_tenant_schema,
    public_schema_context,
    schema_context,
    schema_exists,
)
from saas_billing.models import (
    OrganizationSubscription,
    PaymentRequest,
    SubscriptionPlan,
    TenantTournamentRecord,
    TournamentPackageGrant,
)

User = get_user_model()


@override_settings(
    CACHES={
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'KEY_FUNCTION': 'saas.cache.make_tenant_cache_key',
        }
    }
)
class SaaSBaseTransactionTestCase(TransactionTestCase):
    """Base test case that cleans up any tenant PostgreSQL schemas created during tests."""

    def setUp(self):
        super().setUp()
        self._created_schemas = []
        cache.clear()
        with public_schema_context():
            PlatformConfig.get_solo()

    def tearDown(self):
        for schema_name in self._created_schemas:
            try:
                drop_tenant_schema(schema_name)
            except Exception:
                pass
        cache.clear()
        super().tearDown()

    def create_provisioned_org(self, name, slug, owner, admin_password='secret123', plan=None):
        with public_schema_context():
            org = Organization.objects.create(
                name=name,
                slug=slug,
                owner=owner,
                contact_email=f'{slug}@example.com',
                status=Organization.Status.ACTIVE,
                initial_admin_username='admin',
            )
            org.ensure_system_domain()
            if plan is not None:
                OrganizationSubscription.activate_for_plan(org, plan, is_trial=plan.is_trial)
        self._created_schemas.append(org.schema_name)
        provision_tenant_schema(
            org,
            admin_username='admin',
            admin_email=org.contact_email,
            admin_password=admin_password,
        )
        return org


@override_settings(
    TABBYCAT_BASE_DOMAIN='example.com',
    TENANT_BASE_DOMAIN='example.com',
    ALLOWED_HOSTS=['*'],
)
class SchemaIsolationTests(SaaSBaseTransactionTestCase):

    def test_schema_isolation_between_tenants_and_public(self):
        owner = User.objects.create_user(username='owner1', email='o1@example.com', password='pw1')
        test_plan = SubscriptionPlan.objects.create(
            name='Unlimited Test',
            slug='unlimited-test',
            package_type=SubscriptionPlan.PackageType.SUBSCRIPTION,
            max_tournaments=0,
            billing_cycle_days=30,
        )
        puds = self.create_provisioned_org('PUDS', 'puds', owner, plan=test_plan)
        du = self.create_provisioned_org('DUDS', 'duds', owner, plan=test_plan)

        self.assertTrue(schema_exists('tenant_puds'))
        self.assertTrue(schema_exists('tenant_duds'))

        # Verify public schema does NOT contain core Tournament table,
        # and tenant schemas do NOT contain SaaS Organization table.
        with public_schema_context():
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                )
                public_tables = {r[0] for r in cur.fetchall()}
            self.assertIn('saas_organization', public_tables)
            self.assertNotIn('tournaments_tournament', public_tables)

        with schema_context('tenant_puds', tenant=puds):
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'tenant_puds'"
                )
                puds_tables = {r[0] for r in cur.fetchall()}
            self.assertIn('tournaments_tournament', puds_tables)
            self.assertNotIn('saas_organization', puds_tables)

            from tournaments.models import Tournament

            t_puds = Tournament.objects.create(name='PUDS Open', short_name='PUDS', slug='open')
            User.objects.create_user(username='puds_tabber', password='pw')

        # Create tournament with the EXACT same slug 'open' in duds
        with schema_context('tenant_duds', tenant=du):
            from tournaments.models import Tournament

            t_du = Tournament.objects.create(name='DUDS Open', short_name='DUDS', slug='open')
            self.assertEqual(Tournament.objects.count(), 1)
            self.assertEqual(Tournament.objects.first().name, 'DUDS Open')
            self.assertFalse(User.objects.filter(username='puds_tabber').exists())
            self.assertNotEqual(t_puds.name, t_du.name)

        with schema_context('tenant_puds', tenant=puds):
            from tournaments.models import Tournament

            self.assertEqual(Tournament.objects.count(), 1)
            self.assertEqual(Tournament.objects.first().name, 'PUDS Open')

    def test_cache_and_channel_layer_isolation(self):
        with schema_context('tenant_puds'):
            cache.set('open_object', 'puds-cached', 60)
            self.assertEqual(cache.get('open_object'), 'puds-cached')

        with schema_context('tenant_duds'):
            self.assertIsNone(cache.get('open_object'))
            cache.set('open_object', 'duds-cached', 60)
            self.assertEqual(cache.get('open_object'), 'duds-cached')

        with schema_context('tenant_puds'):
            self.assertEqual(cache.get('open_object'), 'puds-cached')

        # Channel layer group prefixing & worker schema propagation
        layer = TenantInMemoryChannelLayer()
        with schema_context('tenant_puds'):
            async_to_sync(layer.group_add)('draw_open', 'chan1')
            self.assertIn('tenant_puds__draw_open', layer.groups)
            async_to_sync(layer.send)('notifications', {'type': 'email', 'extra': {}})
            msg = async_to_sync(layer.receive)('notifications')
            self.assertEqual(msg['_tenant_schema'], 'tenant_puds')


@override_settings(
    TABBYCAT_BASE_DOMAIN='example.com',
    TENANT_BASE_DOMAIN='example.com',
    ALLOWED_HOSTS=['*'],
)
class PortalRoutingAndWorkflowTests(SaaSBaseTransactionTestCase):

    def setUp(self):
        super().setUp()
        self.superuser = User.objects.create_superuser(
            username='saasadmin', email='admin@example.com', password='adminpassword'
        )
        self.client_user = User.objects.create_user(
            username='client1', email='client1@example.com', password='clientpassword'
        )
        self.trial_plan = SubscriptionPlan.objects.create(
            name='Free Trial',
            slug='free-trial',
            price_bdt=0,
            billing_cycle_days=14,
            max_tournaments=1,
            max_custom_domains=0,
            is_trial=True,
            sort_order=1,
        )
        self.pro_plan = SubscriptionPlan.objects.create(
            name='Pro Plan',
            slug='pro-plan',
            price_bdt=2500,
            billing_cycle_days=30,
            max_tournaments=5,
            max_custom_domains=2,
            is_trial=False,
            sort_order=2,
        )

    def test_bare_domain_renders_landing_page(self):
        resp = self.client.get('/', HTTP_HOST='example.com')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Tabbycat')
        self.assertContains(resp, 'http://client.example.com/register/')
        self.assertContains(resp, 'http://client.example.com/login/')
        self.assertContains(resp, 'Free Trial')
        self.assertContains(resp, 'Pro Plan')

        resp_www = self.client.get('/', HTTP_HOST='www.example.com')
        self.assertEqual(resp_www.status_code, 200)
        self.assertContains(resp_www, 'Register Organization')

    def test_tenant_runs_unmodified_core_tabbycat_and_custom_domain(self):
        puds = self.create_provisioned_org('PUDS Tab', 'puds', self.client_user, plan=self.pro_plan)

        # Core Tabbycat public index renders on puds.example.com
        resp = self.client.get('/', HTTP_HOST='puds.example.com')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Tabbycat')

        # Core Tabbycat login works with tenant-isolated admin user (not public superuser)
        bad_login = self.client.post(
            '/accounts/login/',
            {'username': 'saasadmin', 'password': 'adminpassword'},
            HTTP_HOST='puds.example.com',
        )
        # Should NOT log in as platform superuser inside tenant schema
        self.assertEqual(bad_login.status_code, 200)

        good_login = self.client.post(
            '/accounts/login/',
            {'username': 'admin', 'password': 'secret123'},
            HTTP_HOST='puds.example.com',
        )
        self.assertEqual(good_login.status_code, 302)

        # Custom domain routing to same isolated schema
        with public_schema_context():
            OrganizationDomain.objects.create(
                organization=puds,
                domain='tab.puds.org',
                is_custom=True,
                is_primary=True,
                status=OrganizationDomain.Status.ACTIVE,
            )
        resp_custom = self.client.get('/', HTTP_HOST='tab.puds.org')
        self.assertEqual(resp_custom.status_code, 200)
        self.assertContains(resp_custom, 'Tabbycat')

    def test_pending_and_suspended_tenant_blocked(self):
        org = Organization.objects.create(
            name='Pending Club',
            slug='pendingclub',
            owner=self.client_user,
            contact_email='p@example.com',
            status=Organization.Status.PENDING,
        )
        resp = self.client.get('/', HTTP_HOST='pendingclub.example.com')
        self.assertEqual(resp.status_code, 403)
        self.assertContains(resp, 'awaiting activation', status_code=403)

        org.status = Organization.Status.SUSPENDED
        org.save()
        resp2 = self.client.get('/', HTTP_HOST='pendingclub.example.com')
        self.assertEqual(resp2.status_code, 403)
        self.assertContains(resp2, 'suspended', status_code=403)

    def test_end_to_end_registration_approval_billing_domain_and_db_management(self):
        # 1. Client registers org on client.example.com (approval required)
        reg_resp = self.client.post(
            '/register/',
            {
                'username': 'nsudc_owner',
                'email': 'nsudc@example.com',
                'password': 'ownerpass123',
                'organization_name': 'NSU Debate Club',
                'organization_slug': 'nsudc',
                'tenant_admin_username': 'tabadmin',
                'tenant_admin_password': 'tabpassword123',
            },
            HTTP_HOST='client.example.com',
        )
        self.assertEqual(reg_resp.status_code, 302)
        org = Organization.objects.get(slug='nsudc')
        self._created_schemas.append(org.schema_name)
        self.assertEqual(org.status, Organization.Status.PENDING)
        self.assertFalse(org.db_provisioned)

        # 2. SaaS Owner logs into admin.example.com and approves registration
        self.client.logout()
        admin_login = self.client.post(
            '/login/',
            {'username': 'saasadmin', 'password': 'adminpassword'},
            HTTP_HOST='admin.example.com',
        )
        self.assertEqual(admin_login.status_code, 302)

        approve_resp = self.client.post(
            f'/registrations/{org.id}/approve/',
            {'tenant_admin_password': 'tabpassword123'},
            HTTP_HOST='admin.example.com',
        )
        self.assertEqual(approve_resp.status_code, 302)
        org.refresh_from_db()
        self.assertEqual(org.status, Organization.Status.ACTIVE)
        self.assertTrue(org.db_provisioned)
        self.assertTrue(schema_exists(org.schema_name))

        # Check DB inspector & stats on admin.example.com
        inspect_resp = self.client.get(f'/databases/{org.id}/inspect/', HTTP_HOST='admin.example.com')
        self.assertEqual(inspect_resp.status_code, 200)
        stats = get_schema_stats(org.schema_name)
        self.assertGreater(stats['table_count'], 20)

        # 3. Client logs into client.example.com, submits bKash payment for Pro Plan
        self.client.logout()
        self.client.post(
            '/login/',
            {'username': 'nsudc_owner', 'password': 'ownerpass123'},
            HTTP_HOST='client.example.com',
        )
        # Before upgrade (trial max_custom_domains=0), adding custom domain is rejected
        blocked_dom = self.client.post(
            '/domains/',
            {'domain': 'tab.nsudc.org'},
            HTTP_HOST='client.example.com',
        )
        self.assertEqual(blocked_dom.status_code, 302)
        self.assertFalse(OrganizationDomain.objects.filter(domain='tab.nsudc.org').exists())

        checkout_resp = self.client.post(
            f'/subscription/checkout/{self.pro_plan.id}/',
            {
                'payment_method': PaymentRequest.Method.BKASH,
                'sender_number': '01711223344',
                'transaction_id': 'BKX99887766',
                'notes': 'Paid for Pro',
            },
            HTTP_HOST='client.example.com',
        )
        self.assertEqual(checkout_resp.status_code, 302)
        payment = PaymentRequest.objects.get(transaction_id='BKX99887766')
        self.assertEqual(payment.status, PaymentRequest.Status.PENDING)

        # 4. SaaS Owner approves bKash payment on admin.example.com
        self.client.logout()
        self.client.post(
            '/login/',
            {'username': 'saasadmin', 'password': 'adminpassword'},
            HTTP_HOST='admin.example.com',
        )
        review_resp = self.client.post(
            f'/payments/{payment.id}/review/',
            {'action': 'approve', 'admin_note': 'Verified in bKash app'},
            HTTP_HOST='admin.example.com',
        )
        self.assertEqual(review_resp.status_code, 302)
        org.refresh_from_db()
        self.assertEqual(org.subscription.plan_id, self.pro_plan.id)
        self.assertEqual(org.subscription.status, OrganizationSubscription.Status.ACTIVE)

        # 5. Client adds custom domain and uses Redirect to Tab Site
        self.client.logout()
        self.client.post(
            '/login/',
            {'username': 'nsudc_owner', 'password': 'ownerpass123'},
            HTTP_HOST='client.example.com',
        )
        add_dom = self.client.post(
            '/domains/',
            {'domain': 'tab.nsudc.org'},
            HTTP_HOST='client.example.com',
        )
        self.assertEqual(add_dom.status_code, 302)
        self.assertTrue(OrganizationDomain.objects.filter(domain='tab.nsudc.org').exists())

        redir = self.client.get('/redirect-tab/', HTTP_HOST='client.example.com')
        self.assertEqual(redir.status_code, 302)
        self.assertEqual(redir['Location'], 'http://nsudc.example.com/')

        # 6. Core Tabbycat works on nsudc.example.com
        core_resp = self.client.get('/', HTTP_HOST='nsudc.example.com')
        self.assertEqual(core_resp.status_code, 200)
        self.assertContains(core_resp, 'Tabbycat')

        # 7. Admin DB management: reset tenant admin password & drop schema
        self.client.logout()
        self.client.post(
            '/login/',
            {'username': 'saasadmin', 'password': 'adminpassword'},
            HTTP_HOST='admin.example.com',
        )
        reset_resp = self.client.post(
            f'/databases/{org.id}/reset-admin/',
            {'username': 'tabadmin', 'new_password': 'newtabpassword99'},
            HTTP_HOST='admin.example.com',
        )
        self.assertEqual(reset_resp.status_code, 302)

        # Log into core app with newly reset password
        self.client.logout()
        tenant_login = self.client.post(
            '/accounts/login/',
            {'username': 'tabadmin', 'password': 'newtabpassword99'},
            HTTP_HOST='nsudc.example.com',
        )
        self.assertEqual(tenant_login.status_code, 302)

    def test_instant_trial_registration_and_admin_org_create(self):
        with public_schema_context():
            cfg = PlatformConfig.get_solo()
            cfg.registration_mode = PlatformConfig.RegistrationMode.INSTANT_TRIAL
            cfg.save()

        reg_resp = self.client.post(
            '/register/',
            {
                'username': 'instant_owner',
                'email': 'inst@example.com',
                'password': 'ownerpass123',
                'organization_name': 'Instant Debate Society',
                'organization_slug': 'instantds',
                'tenant_admin_username': 'admin',
                'tenant_admin_password': 'tabpassword123',
            },
            HTTP_HOST='client.example.com',
        )
        self.assertEqual(reg_resp.status_code, 302)
        org = Organization.objects.get(slug='instantds')
        self._created_schemas.append(org.schema_name)
        self.assertEqual(org.status, Organization.Status.ACTIVE)
        self.assertTrue(org.db_provisioned)
        self.assertTrue(schema_exists(org.schema_name))

        # Admin creates another org directly
        self.client.logout()
        self.client.post(
            '/login/',
            {'username': 'saasadmin', 'password': 'adminpassword'},
            HTTP_HOST='admin.example.com',
        )
        create_resp = self.client.post(
            '/organizations/create/',
            {
                'name': 'Admin Created Org',
                'slug': 'adminorg',
                'contact_email': 'adminorg@example.com',
                'existing_owner': self.client_user.id,
                'tenant_admin_username': 'admin',
                'tenant_admin_password': 'adminorgpass123',
                'plan': self.pro_plan.id,
                'provision_now': 'on',
            },
            HTTP_HOST='admin.example.com',
        )
        self.assertEqual(create_resp.status_code, 302)
        created_org = Organization.objects.get(slug='adminorg')
        self._created_schemas.append(created_org.schema_name)
        self.assertTrue(created_org.db_provisioned)
        self.assertEqual(created_org.subscription.plan_id, self.pro_plan.id)

        # Admin drop schema requires exact confirmation and cleans schema
        drop_resp = self.client.post(
            f'/databases/{created_org.id}/drop/',
            {'confirm_schema': created_org.schema_name},
            HTTP_HOST='admin.example.com',
        )
        self.assertEqual(drop_resp.status_code, 302)
        created_org.refresh_from_db()
        self.assertFalse(created_org.db_provisioned)
        self.assertFalse(schema_exists(created_org.schema_name))

    def test_localhost_vs_production_domain_and_scheme_resolution(self):
        puds = self.create_provisioned_org('PUDS', 'puds', self.client_user, plan=self.pro_plan)

        # Localhost mode: landing, admin, and client use http://<slug>.localhost:8000
        landing_local = self.client.get('/', HTTP_HOST='localhost:8000')
        self.assertEqual(landing_local.status_code, 200)
        self.assertContains(landing_local, 'http://client.localhost:8000/register/')
        self.assertContains(landing_local, '{your-org}.localhost:8000')
        self.assertNotContains(landing_local, 'example.com')

        self.client.post(
            '/login/',
            {'username': 'saasadmin', 'password': 'adminpassword'},
            HTTP_HOST='admin.localhost:8000',
        )
        admin_detail = self.client.get(f'/organizations/{puds.id}/', HTTP_HOST='admin.localhost:8000')
        self.assertEqual(admin_detail.status_code, 200)
        self.assertContains(admin_detail, 'http://puds.localhost:8000/')
        self.assertContains(admin_detail, 'puds.localhost')

        self.client.logout()
        self.client.post(
            '/login/',
            {'username': 'client1', 'password': 'clientpassword'},
            HTTP_HOST='client.localhost:8000',
        )
        redir_local = self.client.get('/redirect-tab/', HTTP_HOST='client.localhost:8000')
        self.assertEqual(redir_local.status_code, 302)
        self.assertEqual(redir_local['Location'], 'http://puds.localhost:8000/')

        # Production HTTPS mode: uses configured production domain & https://
        with override_settings(
            TABBYCAT_BASE_DOMAIN='tabbycatbd.com',
            TENANT_BASE_DOMAIN='tabbycatbd.com',
        ):
            landing_prod = self.client.get(
                '/', HTTP_HOST='tabbycatbd.com', HTTP_X_FORWARDED_PROTO='https'
            )
            self.assertEqual(landing_prod.status_code, 200)
            self.assertContains(landing_prod, 'https://client.tabbycatbd.com/register/')

            redir_prod = self.client.get(
                '/redirect-tab/', HTTP_HOST='client.tabbycatbd.com', HTTP_X_FORWARDED_PROTO='https'
            )
            self.assertEqual(redir_prod.status_code, 302)
            self.assertEqual(redir_prod['Location'], 'https://puds.tabbycatbd.com/')


@override_settings(
    TABBYCAT_BASE_DOMAIN='example.com',
    TENANT_BASE_DOMAIN='example.com',
    ALLOWED_HOSTS=['*'],
)
class PackageSystemsAndLifecycleTests(SaaSBaseTransactionTestCase):

    def setUp(self):
        super().setUp()
        self.superuser = User.objects.create_superuser(
            username='pkgadmin', email='pkgadmin@example.com', password='adminpassword'
        )
        self.client_user = User.objects.create_user(
            username='pkgclient', email='pkgclient@example.com', password='clientpassword'
        )
        self.single_pkg = SubscriptionPlan.objects.create(
            name='Single Tournament Package',
            slug='single-tournament',
            package_type=SubscriptionPlan.PackageType.INDIVIDUAL_TOURNAMENT,
            price_bdt=800,
            billing_cycle_days=90,
            tournaments_granted=1,
            max_tournaments=1,
            name_lock_days=30,
            auto_deactivate_days=90,
            sort_order=10,
        )
        self.present_pkg = SubscriptionPlan.objects.create(
            name='Club Monthly',
            slug='club-monthly',
            package_type=SubscriptionPlan.PackageType.SUBSCRIPTION,
            price_bdt=1500,
            billing_cycle_days=30,
            max_tournaments=2,
            name_lock_days=30,
            auto_deactivate_days=90,
            sort_order=2,
        )

    def test_individual_tournament_package_quota_1_month_name_lock_and_3_month_deactivation(self):
        org = self.create_provisioned_org('Solo Club', 'soloclub', self.client_user, plan=None)

        # Without a subscription or individual tournament package, tournament creation is blocked
        load_demo_resp = self.client.post(
            '/load-demo/',
            {'source': 'minimal8team'},
            HTTP_HOST='soloclub.example.com',
        )
        self.assertEqual(load_demo_resp.status_code, 403)
        self.assertContains(load_demo_resp, 'Tournament package limit reached', status_code=403)

        with schema_context(org.schema_name, tenant=org):
            from tournaments.models import Tournament

            with self.assertRaises(ValidationError):
                Tournament.objects.create(name='Blocked Tourney', short_name='BLK', slug='blocked')

        # Client purchases Individual Tournament Package via bKash on client.example.com
        self.client.post(
            '/login/',
            {'username': 'pkgclient', 'password': 'clientpassword'},
            HTTP_HOST='client.example.com',
        )
        self.client.post(
            f'/subscription/checkout/{self.single_pkg.id}/',
            {
                'payment_method': PaymentRequest.Method.BKASH,
                'sender_number': '01712345678',
                'transaction_id': 'INDIV001',
            },
            HTTP_HOST='client.example.com',
        )
        payment = PaymentRequest.objects.get(transaction_id='INDIV001')

        # SaaS Admin approves payment -> grants 1 Individual Tournament credit
        self.client.logout()
        self.client.post(
            '/login/',
            {'username': 'pkgadmin', 'password': 'adminpassword'},
            HTTP_HOST='admin.example.com',
        )
        self.client.post(
            f'/payments/{payment.id}/review/',
            {'action': 'approve'},
            HTTP_HOST='admin.example.com',
        )
        self.assertEqual(
            TournamentPackageGrant.objects.filter(
                organization=org, status=TournamentPackageGrant.Status.AVAILABLE
            ).count(),
            1,
        )

        # Creating 1st tournament succeeds and consumes the grant
        with schema_context(org.schema_name, tenant=org):
            from tournaments.models import Tournament

            t1 = Tournament.objects.create(name='Solo Open 2026', short_name='Solo26', slug='solo26')
            self.assertTrue(t1.active)

            # 2nd tournament is blocked (only 1 grant purchased)
            with self.assertRaises(ValidationError):
                Tournament.objects.create(name='Second Open', short_name='Sec26', slug='sec26')

            # Renaming BEFORE 1 month (day 10) is allowed
            t1.name = 'Solo Open Updated'
            t1.full_clean()
            t1.save()

        self.assertEqual(
            TournamentPackageGrant.objects.filter(
                organization=org, status=TournamentPackageGrant.Status.IN_USE
            ).count(),
            1,
        )
        rec = TenantTournamentRecord.objects.get(organization=org, tenant_tournament_id=t1.id)
        self.assertIsNotNone(rec.package_grant)

        # Fast-forward past 1 month (31 days): renaming name / short_name / slug MUST be blocked
        rec.name_locked_at = timezone.now() - timedelta(days=1)
        rec.save(update_fields=['name_locked_at'])

        with schema_context(org.schema_name, tenant=org):
            from tournaments.models import Tournament

            t1.refresh_from_db()
            t1.name = 'Hijacked Next Month Tournament'
            with self.assertRaises(ValidationError):
                t1.full_clean()
            with self.assertRaises(ValidationError):
                t1.save()

            t1.refresh_from_db()
            t1.slug = 'hijacked-slug'
            with self.assertRaises(ValidationError):
                t1.save()

        # Deleting the tournament in tenant schema does NOT refund the consumed grant
        with schema_context(org.schema_name, tenant=org):
            from tournaments.models import Tournament

            Tournament.objects.filter(pk=t1.pk).delete()
            with self.assertRaises(ValidationError):
                Tournament.objects.create(name='Recycled Tourney', short_name='Rec', slug='recycled')

        # Re-seed t1 record check for 3-month auto-deactivation using Present System subscription
        with public_schema_context():
            OrganizationSubscription.activate_for_plan(org, self.present_pkg, is_trial=False)

        with schema_context(org.schema_name, tenant=org):
            from tournaments.models import Tournament

            t2 = Tournament.objects.create(name='Club Major 2026', short_name='Club26', slug='club26')
            self.assertTrue(t2.active)

        rec2 = TenantTournamentRecord.objects.get(organization=org, tenant_tournament_id=t2.id)
        rec2.deactivate_at = timezone.now() - timedelta(days=1)
        rec2.save(update_fields=['deactivate_at'])

        # Deactivation command / middleware deactivates expired tournament and blocks reactivation
        deactivated_count = deactivate_all_expired_tournaments()
        self.assertGreaterEqual(deactivated_count, 1)

        with schema_context(org.schema_name, tenant=org):
            from tournaments.models import Tournament

            t2.refresh_from_db()
            self.assertFalse(t2.active)
            t2.active = True
            with self.assertRaises(ValidationError):
                t2.full_clean()
            with self.assertRaises(ValidationError):
                t2.save()

    def test_global_smtp_settings_available_for_all_tenants(self):
        from unittest.mock import MagicMock, patch
        from django.core.mail import EmailMessage, get_connection
        from saas.email_backend import SaaSEmailBackend, get_global_from_email

        with public_schema_context():
            cfg = PlatformConfig.get_solo()
            cfg.smtp_enabled = True
            cfg.smtp_host = 'smtp.global-provider.example'
            cfg.smtp_port = 587
            cfg.smtp_use_tls = True
            cfg.smtp_use_ssl = False
            cfg.smtp_username = 'mailer@global-provider.example'
            cfg.smtp_password = 'super-secret-smtp-password'
            cfg.smtp_from_email = 'Tabbycat Mail <noreply@global-provider.example>'
            cfg.save()

        # Provision two separate tenant orgs (one Subscription, one Individual Tournament)
        owner = User.objects.create_user(username='smtp_owner', email='s@example.com', password='pw')
        org_sub = Organization.objects.create(
            name='SMTP Sub Org',
            slug='smtpsub',
            owner=owner,
            status=Organization.Status.ACTIVE,
        )
        org_sub.ensure_system_domain()
        provision_tenant_schema(org_sub, 'admin', 's@example.com', 'tabpass123')
        self._created_schemas.append(org_sub.schema_name)
        OrganizationSubscription.activate_for_plan(org_sub, self.present_pkg, is_trial=False)

        org_ind = Organization.objects.create(
            name='SMTP Ind Org',
            slug='smtpind',
            owner=owner,
            status=Organization.Status.ACTIVE,
        )
        org_ind.ensure_system_domain()
        provision_tenant_schema(org_ind, 'admin', 's@example.com', 'tabpass123')
        self._created_schemas.append(org_ind.schema_name)
        OrganizationSubscription.activate_for_plan(org_ind, self.single_pkg, is_trial=False)

        # Both tenant schemas resolve global PlatformConfig SMTP settings automatically
        for org in (org_sub, org_ind):
            with schema_context(org.schema_name, tenant=org):
                backend = get_connection(backend='saas.email_backend.SaaSEmailBackend')
                self.assertIsInstance(backend, SaaSEmailBackend)
                self.assertEqual(backend.host, 'smtp.global-provider.example')
                self.assertEqual(backend.port, 587)
                self.assertTrue(backend.use_tls)
                self.assertEqual(backend.username, 'mailer@global-provider.example')
                self.assertEqual(backend.password, 'super-secret-smtp-password')
                self.assertEqual(get_global_from_email(), 'Tabbycat Mail <noreply@global-provider.example>')

                msg = EmailMessage(
                    subject='Tenant Round Draw',
                    body='Your round 1 draw is ready.',
                    from_email='Tabbycat Tournament <webmaster@localhost>',
                    to=['speaker@example.com'],
                    connection=backend,
                )
                with patch('django.core.mail.backends.smtp.EmailBackend.send_messages', return_value=1) as mock_send:
                    sent = msg.send()
                    self.assertEqual(sent, 1)
                    mock_send.assert_called_once()
                    self.assertEqual(msg.from_email, 'Tabbycat Tournament <noreply@global-provider.example>')


@override_settings(TENANT_BASE_DOMAIN='example.com', TABBYCAT_BASE_DOMAIN='example.com')
class SlugAvailabilityAndFormsTestCase(SaaSBaseTransactionTestCase):
    def setUp(self):
        super().setUp()
        self.owner = User.objects.create_user('testowner', 'owner@example.com', 'password123')

    def test_check_slug_api_available(self):
        import json
        from django.test import RequestFactory
        from saas.views_api import check_slug_availability

        factory = RequestFactory()
        request = factory.get('/api/check-slug/?slug=puds', HTTP_HOST='example.com')
        response = check_slug_availability(request)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content.decode('utf-8'))
        self.assertTrue(data['available'])
        self.assertEqual(data['slug'], 'puds')
        self.assertEqual(data['full_domain'], 'puds.example.com')

    def test_check_slug_api_taken(self):
        import json
        from django.test import RequestFactory
        from saas.views_api import check_slug_availability

        Organization.objects.create(name='Puds Org', slug='puds', owner=self.owner)
        factory = RequestFactory()
        request = factory.get('/api/check-slug/?slug=puds', HTTP_HOST='example.com')
        response = check_slug_availability(request)
        data = json.loads(response.content.decode('utf-8'))
        self.assertFalse(data['available'])
        self.assertIn('already taken', data['error'])

    def test_check_slug_api_reserved(self):
        import json
        from django.test import RequestFactory
        from saas.views_api import check_slug_availability

        factory = RequestFactory()
        request = factory.get('/api/check-slug/?slug=admin', HTTP_HOST='example.com')
        response = check_slug_availability(request)
        data = json.loads(response.content.decode('utf-8'))
        self.assertFalse(data['available'])
        self.assertIn('reserved', data['error'])

    def test_check_slug_api_invalid(self):
        import json
        from django.test import RequestFactory
        from saas.views_api import check_slug_availability

        factory = RequestFactory()
        request = factory.get('/api/check-slug/?slug=-bad-slug', HTTP_HOST='example.com')
        response = check_slug_availability(request)
        data = json.loads(response.content.decode('utf-8'))
        self.assertFalse(data['available'])

    def test_form_validation_rejects_taken_slug(self):
        from saas_admin.forms import CreateOrganizationForm
        from saas_client.forms import CreateAdditionalOrgForm

        Organization.objects.create(name='Puds Org', slug='puds', owner=self.owner)

        admin_form = CreateOrganizationForm(data={
            'name': 'Duplicate Org',
            'slug': 'puds',
            'contact_email': 'contact@example.com',
            'existing_owner': self.owner.id,
            'tenant_admin_username': 'admin',
            'tenant_admin_password': 'password123',
        })
        self.assertFalse(admin_form.is_valid())
        self.assertIn('slug', admin_form.errors)
        self.assertIn('already taken', admin_form.errors['slug'][0])

        client_form = CreateAdditionalOrgForm(data={
            'organization_name': 'Duplicate Org',
            'organization_slug': 'puds',
            'contact_email': 'contact@example.com',
            'tenant_admin_username': 'admin',
            'tenant_admin_password': 'password123',
        })
        self.assertFalse(client_form.is_valid())
        self.assertIn('organization_slug', client_form.errors)
        self.assertIn('already taken', client_form.errors['organization_slug'][0])

    def test_saas_context_processor(self):
        from django.test import RequestFactory
        from saas.context_processors import saas_context

        factory = RequestFactory()
        request = factory.get('/', HTTP_HOST='example.com')
        ctx = saas_context(request)
        self.assertEqual(ctx['tenant_base'], 'example.com')
        self.assertEqual(ctx['tenant_base_domain'], 'example.com')

    def test_grant_tournament_package_and_per_tournament_limits(self):
        from saas.limits import get_organization_limits
        from saas_billing.models import SubscriptionPlan, TournamentPackageGrant

        org = Organization.objects.create(name='Puds Org', slug='puds', owner=self.owner)
        plan = SubscriptionPlan.objects.create(
            name='Single Tournament Package',
            slug='single-tourney-test',
            package_type=SubscriptionPlan.PackageType.INDIVIDUAL_TOURNAMENT,
            price_bdt=800,
            billing_cycle_days=90,
            tournaments_granted=2,
            max_tournaments=1,
            sort_order=1,
        )

        # Grant 2 tournament licenses
        for _ in range(plan.tournaments_granted):
            TournamentPackageGrant.objects.create(organization=org, plan=plan)

        limits = get_organization_limits(org)
        self.assertEqual(limits['available_tournament_credits'], 2)
        self.assertEqual(limits['package_type'], 'INDIVIDUAL_TOURNAMENT')
        self.assertEqual(limits['subscription_status'], 'ACTIVE')
        self.assertIn('0 / 2 licenses used', limits['tournament_limit_display'])


