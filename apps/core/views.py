from django.conf import settings
from django.http import Http404
from django.shortcuts import render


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


def design_gallery(request):
    """معرض مكونات الهوية البصرية — للتطوير فقط (DEBUG)؛ يُرجع 404 في الإنتاج."""
    if not settings.DEBUG:
        raise Http404
    from django.core.paginator import Paginator

    gallery_page = Paginator(list(range(23)), 10).get_page(2)
    return render(request, "core/design_gallery.html", {"gallery_page": gallery_page})
