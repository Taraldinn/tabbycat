from django.urls import path

from . import landing_views

urlpatterns = [
    path('', landing_views.landing_page, name='saas-landing'),
]
