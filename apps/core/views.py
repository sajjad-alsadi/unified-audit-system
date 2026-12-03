from django.shortcuts import render

from django.conf import settings


def dashboard(request):
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login

        return redirect_to_login(request.get_full_path())
    return render(
        request,
        "core/dashboard.html",
        {
            "policy_notice_version": settings.POLICY_NOTICE_VERSION,
            "policy_notice_pending": request.user.policy_notice_version != settings.POLICY_NOTICE_VERSION,
        },
    )
