from functools import wraps

from django.contrib.auth.views import redirect_to_login


def client_login_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), login_url='/login/')
        return view_func(request, *args, **kwargs)

    return _wrapped
