from django.urls import include, path

from . import views

_admin_patterns = [
    path('login/', views.admin_login, name='login'),
    path('logout/', views.admin_logout, name='logout'),
    path('account/password/', views.change_password, name='change_password'),
    path('', views.dashboard, name='dashboard'),
    path('registrations/', views.registration_queue, name='registrations'),
    path('registrations/<int:org_id>/approve/', views.approve_registration, name='approve_registration'),
    path('registrations/<int:org_id>/reject/', views.reject_registration, name='reject_registration'),
    path('registrations/toggle-mode/', views.toggle_registration_mode, name='toggle_registration_mode'),
    path('organizations/', views.organization_list, name='organizations'),
    path('organizations/create/', views.organization_create, name='organization_create'),
    path('organizations/<int:org_id>/', views.organization_detail, name='organization_detail'),
    path('organizations/<int:org_id>/action/', views.organization_status_action, name='organization_action'),
    path('organizations/<int:org_id>/delete/', views.organization_delete, name='organization_delete'),
    path('databases/', views.database_management, name='databases'),
    path('databases/backup/', views.database_backup, name='database_backup'),
    path('databases/backup/<str:filename>/download/', views.database_backup_download, name='database_backup_download'),
    path('databases/migrate-all/', views.database_migrate_all, name='database_migrate_all'),
    path('databases/<int:org_id>/provision/', views.database_provision, name='database_provision'),
    path('databases/<int:org_id>/migrate/', views.database_migrate, name='database_migrate'),
    path('databases/<int:org_id>/inspect/', views.database_inspect, name='database_inspect'),
    path('databases/<int:org_id>/reset-admin/', views.database_reset_admin, name='database_reset_admin'),
    path('databases/<int:org_id>/drop/', views.database_drop, name='database_drop'),
    path('domains/', views.domain_management, name='domains'),
    path('domains/<int:domain_id>/action/', views.domain_action, name='domain_action'),
    path('plans/', views.plan_list, name='plans'),
    path('plans/<int:plan_id>/edit/', views.plan_edit, name='plan_edit'),
    path('payments/', views.payment_list, name='payments'),
    path('payments/<int:payment_id>/review/', views.payment_review, name='payment_review'),
    path('notices/', views.notice_center, name='notices'),
    path('settings/', views.platform_settings, name='settings'),
    path('settings/reveal-smtp-password/', views.reveal_smtp_password, name='reveal_smtp_password'),
    path('api/check-slug/', views.check_slug_availability, name='check_slug'),
]

urlpatterns = [
    path('i18n/', include('django.conf.urls.i18n')),
    path('', include((_admin_patterns, 'saas_admin'), namespace='saas_admin')),
]

handler404 = 'saas.error_views.page_not_found'
handler500 = 'saas.error_views.server_error'
