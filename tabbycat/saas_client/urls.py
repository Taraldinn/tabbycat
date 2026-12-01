from django.urls import include, path

from . import views

_client_patterns = [
    path('login/', views.client_login, name='login'),
    path('logout/', views.client_logout, name='logout'),
    path('register/', views.client_register, name='register'),
    path('password-reset/', views.ClientPasswordResetView.as_view(), name='password_reset'),
    path('password-reset/done/', views.ClientPasswordResetDoneView.as_view(), name='password_reset_done'),
    path('reset/<uidb64>/<token>/', views.ClientPasswordResetConfirmView.as_view(), name='password_reset_confirm'),
    path('reset/done/', views.ClientPasswordResetCompleteView.as_view(), name='password_reset_complete'),
    path('', views.dashboard, name='dashboard'),
    path('organizations/new/', views.create_additional_organization, name='create_org'),
    path('redirect-tab/', views.redirect_tab_site, name='redirect_tab'),
    path('reset-tab-password/', views.reset_tab_password, name='reset_tab_password'),
    path('subscription/', views.subscription_overview, name='subscription'),
    path('subscription/checkout/<int:plan_id>/', views.subscription_checkout, name='checkout'),
    path('domains/', views.domain_list, name='domains'),
    path('domains/<int:domain_id>/verify/', views.domain_verify, name='domain_verify'),
    path('domains/<int:domain_id>/primary/', views.domain_set_primary, name='domain_primary'),
    path('domains/<int:domain_id>/delete/', views.domain_delete, name='domain_delete'),
    path('api/check-slug/', views.check_slug_availability, name='check_slug'),
]

urlpatterns = [
    path('i18n/', include('django.conf.urls.i18n')),
    path('', include((_client_patterns, 'saas_client'), namespace='saas_client')),
]

handler404 = 'saas.error_views.page_not_found'
handler500 = 'saas.error_views.server_error'
