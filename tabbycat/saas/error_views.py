from django.shortcuts import render


def page_not_found(request, exception=None):
    """Render a clean, branded 404 page for SaaS landing, admin, and client URLconfs."""
    path = request.path or '/'
    return render(
        request,
        'saas/tenant_status.html',
        {
            'title': 'Page Not Found | Bengal Tab',
            'status_code': 404,
            'heading': 'Page Not Found',
            'message': f"We couldn't find anything at '{path}'. The link may be mistyped or the page may have moved.",
            'back_url': '/',
            'back_label': 'Go to Homepage',
        },
        status=404,
    )
