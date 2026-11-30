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


def server_error(request):
    """Render a clean, branded 500 page for SaaS landing, admin, and client URLconfs."""
    return render(
        request,
        'saas/tenant_status.html',
        {
            'title': 'Server Error | Bengal Tab',
            'status_code': 500,
            'heading': 'Something Went Wrong',
            'message': 'An unexpected error occurred while processing your request. Please try again in a moment.',
            'back_url': '/',
            'back_label': 'Go to Homepage',
        },
        status=500,
    )
