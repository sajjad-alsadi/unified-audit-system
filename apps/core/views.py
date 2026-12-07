from django.conf import settings
from django.http import Http404
from django.http import HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string

from apps.core.dashboard import dashboard_context


def dashboard(request):
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login

        return redirect_to_login(request.get_full_path())
    return render(
        request,
        "core/dashboard.html",
        {
            **dashboard_context(request.user),
            "policy_notice_version": settings.POLICY_NOTICE_VERSION,
            "policy_notice_pending": request.user.policy_notice_version != settings.POLICY_NOTICE_VERSION,
        },
    )


def permission_denied(request, exception=None):
    return render(request, "core/403.html", status=403)


def page_not_found(request, exception=None):
    return render(request, "core/404.html", status=404)


def server_error(request):
    """صفحة 500 مستقلة عن قاعدة البيانات وسياق المستخدم لضمان ظهورها دائمًا."""
    return HttpResponse(render_to_string("core/_500.html"), status=500)


def design_gallery(request):
    """معرض مكونات الهوية البصرية — للتطوير فقط (DEBUG)؛ يُرجع 404 في الإنتاج."""
    if not settings.DEBUG:
        raise Http404
    from django.core.paginator import Paginator

    gallery_page = Paginator(list(range(23)), 10).get_page(2)
    return render(request, "core/design_gallery.html", {"gallery_page": gallery_page})
