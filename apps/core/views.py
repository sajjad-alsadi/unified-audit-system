from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404
from django.http import HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils.translation import gettext as _

from apps.accounts.permissions import require_permission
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


@login_required
@require_permission("dashboard.view")
def global_search(request):
    query = request.GET.get("q", "").strip()
    groups = []
    if query:
        from apps.engagements.models import Engagement
        from apps.findings.views import visible_findings
        from apps.universe.models import AuditableEntity
        from apps.workpapers.views import visible_workpapers

        if request.user.has_permission("engagement.view_all"):
            engagements = (
                Engagement.objects.filter(is_deleted=False)
                .filter(
                    Q(title_ar__icontains=query)
                    | Q(title_en__icontains=query)
                    | Q(engagement_number__icontains=query)
                )
                .select_related("linked_entity")[:8]
            )
            if engagements:
                groups.append({"title": str(_("مهام التدقيق")), "rows": engagements})
        if request.user.has_permission("universe.view"):
            entities = (
                AuditableEntity.objects.filter(is_deleted=False)
                .filter(Q(name_ar__icontains=query) | Q(name_en__icontains=query) | Q(code__icontains=query))[:8]
            )
            if entities:
                groups.append({"title": str(_("الكيانات التدقيقة")), "rows": entities})
        findings = (
            visible_findings(request.user)
            .filter(Q(title_ar__icontains=query) | Q(finding_number__icontains=query))
            .select_related("engagement")[:8]
        )
        if findings:
            groups.append({"title": str(_("الملاحظات")), "rows": findings})
        workpapers = visible_workpapers(request.user).filter(title_ar__icontains=query)[:8]
        if workpapers:
            groups.append({"title": str(_("أوراق العمل")), "rows": workpapers})
    return render(request, "core/search_results.html", {"query": query, "groups": groups})
