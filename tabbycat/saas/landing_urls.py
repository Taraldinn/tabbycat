from django.urls import include, path

from . import landing_views
from .views_api import check_slug_availability

urlpatterns = [
    path('i18n/', include('django.conf.urls.i18n')),
    path('', landing_views.landing_page, name='saas-landing'),
    path('robots.txt', landing_views.robots_txt, name='saas-robots'),
    path('sitemap.xml', landing_views.sitemap_xml, name='saas-sitemap'),
    path('api/check-slug/', check_slug_availability, name='saas-check-slug'),
]

handler404 = 'saas.error_views.page_not_found'
handler500 = 'saas.error_views.server_error'
