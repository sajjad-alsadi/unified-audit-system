from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404, HttpResponse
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
            **dashboard_context(request.user, request.GET.get("period", "all")),
            "period": request.GET.get("period", "all"),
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
        from apps.planning.models import AnnualPlan
        from apps.reports.models import PeriodicReport
        from apps.tasks.models import Task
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
                .select_related("linked_entity")
                .order_by("-engagement_year", "-sequence")[:8]
            )
            if engagements:
                groups.append({"kind": "engagement", "title": str(_("مهام التدقيق")), "rows": engagements})
        if request.user.has_permission("universe.view"):
            entities = (
                AuditableEntity.objects.filter(is_deleted=False)
                .filter(Q(name_ar__icontains=query) | Q(name_en__icontains=query) | Q(code__icontains=query))
                .order_by("code")[:8]
            )
            if entities:
                groups.append({"kind": "entity", "title": str(_("الكيانات التدقيقة")), "rows": entities})
        findings = (
            visible_findings(request.user)
            .filter(Q(title_ar__icontains=query) | Q(finding_number__icontains=query))
            .select_related("engagement")
            .order_by("-created_at")[:8]
        )
        if findings:
            groups.append({"kind": "finding", "title": str(_("الملاحظات")), "rows": findings})
        workpapers = visible_workpapers(request.user).filter(title_ar__icontains=query).order_by("-updated_at")[:8]
        if workpapers:
            groups.append({"kind": "workpaper", "title": str(_("أوراق العمل")), "rows": workpapers})
        tasks = (
            Task.objects.filter(
                Q(assignee=request.user)
                | Q(assigned_by=request.user)
                | Q(engagement__members__user=request.user)
            )
            .filter(Q(title_ar__icontains=query) | Q(title_en__icontains=query))
            .select_related("engagement")
            .distinct()
            .order_by("due_date", "title_ar")[:8]
        )
        if tasks:
            groups.append({"kind": "task", "title": str(_("المهام")), "rows": tasks})
        if request.user.has_permission("plan.view"):
            # الخطط الملغاة منطقياً لا تظهر في البحث (ن-46)
            plans = AnnualPlan.objects.filter(is_deleted=False)
            if query.isdigit():
                plans = plans.filter(Q(title_ar__icontains=query) | Q(year=int(query)))
            else:
                plans = plans.filter(title_ar__icontains=query)
            plans = plans.order_by("-year")
            if plans:
                groups.append({"kind": "plan", "title": str(_("الخطط السنوية")), "rows": plans[:8]})
        if request.user.has_permission("reports.view_all"):
            reports = PeriodicReport.objects.filter(period_year__icontains=query)
            if query.isdigit():
                reports = PeriodicReport.objects.filter(
                    Q(period_year=int(query)) | Q(report_number=int(query))
                )
            if reports:
                reports = reports.select_related("engagement").order_by("-period_year", "-report_number")
                groups.append({"kind": "report", "title": str(_("التقارير")), "rows": reports[:8]})
    return render(request, "core/search_results.html", {"query": query, "groups": groups})
