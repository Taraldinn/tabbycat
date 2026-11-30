from django.urls import path

from . import landing_views
from .views_api import check_slug_availability

urlpatterns = [
    path('', landing_views.landing_page, name='saas-landing'),
    path('api/check-slug/', check_slug_availability, name='saas-check-slug'),
]

handler404 = 'saas.error_views.page_not_found'
handler500 = 'saas.error_views.server_error'
