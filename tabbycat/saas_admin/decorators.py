from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponseForbidden


def saas_owner_required(view_func):
    """Ensure only authenticated platform superusers can access admin.<base_domain>."""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), login_url='/login/')
        if not request.user.is_superuser:
            return HttpResponseForbidden("Platform superuser access required.")
        return view_func(request, *args, **kwargs)

    return _wrapped
