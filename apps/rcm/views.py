import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.core.pagination import paginate
from apps.auditlog.service import record
from apps.engagements.access import NON_TERMINAL_STATUSES, can_write_engagement, engagement_for_write
from apps.engagements.models import Engagement
from apps.rcm import services
from apps.rcm.models import (
    RcmTemplate,
    RcmTemplateVersion,
    VersionState,
)
from apps.planning.models import AuditType


def _uuid_or_none(value):
    """ن-45: معرّف من النموذج يُحوَّل إلى UUID أو None بدل أن يصل نصاً غير صالح إلى الاستعلام فيعطي 500."""
    try:
        return uuid.UUID(str(value or ""))
    except ValueError:
        return None


def _writable_engagements(user):
    """المهام غير المحذوفة وغير المنتهية التي يملك المستخدم الكتابة فيها (ع-07)."""
    candidates = Engagement.objects.filter(is_deleted=False, status__in=NON_TERMINAL_STATUSES).order_by(
        "-engagement_year", "sequence"
    )
    return [engagement for engagement in candidates if can_write_engagement(user, engagement)]


@login_required
@require_permission("rcm.review")
def template_list(request):
    templates = (
        RcmTemplate.objects.filter(is_deleted=False)
        .prefetch_related("versions")
        .order_by("-created_at")
    )
    page_obj, querystring = paginate(request, templates)
    return render(
        request,
        "rcm/template_list.html",
        {
            "templates": page_obj,
            "page_obj": page_obj,
            "querystring": querystring,
            "audit_type_choices": AuditType.choices,
        },
    )


@login_required
@require_POST
@require_permission("rcm.author")
def template_create(request):
    if request.POST.get("audit_type") not in AuditType.values:
        messages.error(request, _("نوع التدقيق غير معروف."))
        return redirect("rcm:template_list")
    try:
        template, version = services.create_template(
            request.user,
            request.POST.get("title_ar"),
            request.POST.get("audit_type"),
            request.POST.get("description") or "",
        )
    except (ValueError, ValidationError) as exc:
        messages.error(request, str(exc))
        return redirect("rcm:template_list")
    messages.success(request, _("أُنشئ القالب بنسخة مسودة رقم 1."))
    return redirect("rcm:version_detail", pk=version.pk)


@login_required
@require_permission("rcm.review")
def version_detail(request, pk):
    version = get_object_or_404(
        RcmTemplateVersion.objects.select_related("template", "created_by", "reviewed_by", "approved_by"),
        pk=pk,
    )
    risks = version.risks.prefetch_related("controls__procedures").order_by("sequence")
    return render(
        request,
        "rcm/version_detail.html",
        {
            "version": version,
            "risks": risks,
            "engagements": _writable_engagements(request.user)[:50],
        },
    )


@login_required
@require_POST
@require_permission("rcm.author")
def version_edit(request, pk):
    version = get_object_or_404(RcmTemplateVersion, pk=pk)
    try:
        kind = request.POST.get("kind")
        if kind == "risk":
            services.add_risk(
                request.user,
                version,
                int(request.POST.get("sequence") or 0),
                request.POST.get("title_ar"),
                request.POST.get("description") or "",
            )
        elif kind == "control":
            from apps.rcm.models import RcmRisk

            risk = get_object_or_404(RcmRisk, pk=_uuid_or_none(request.POST.get("risk_id")), version=version)
            services.add_control(
                request.user,
                risk,
                int(request.POST.get("sequence") or 0),
                request.POST.get("title_ar"),
                request.POST.get("description") or "",
            )
        elif kind == "procedure":
            from apps.rcm.models import RcmControl

            control = get_object_or_404(RcmControl, pk=_uuid_or_none(request.POST.get("control_id")))
            if control.risk.version_id != version.pk:
                raise PermissionDenied()
            services.add_procedure(
                request.user,
                control,
                int(request.POST.get("sequence") or 0),
                request.POST.get("description"),
            )
        else:
            raise ValueError(_("نوع إضافة غير معروف."))
    except (ValueError, ValidationError) as exc:
        messages.error(request, str(exc))
        return redirect("rcm:version_detail", pk=version.pk)
    messages.success(request, _("أُضيف العنصر إلى النسخة."))
    return redirect("rcm:version_detail", pk=version.pk)


def _transition(request, pk, func, success_message):
    version = get_object_or_404(RcmTemplateVersion, pk=pk)
    try:
        func(version, request.user)
    except PermissionDenied:
        raise
    except (ValueError, ValidationError) as exc:
        messages.error(request, str(exc))
        return redirect("rcm:version_detail", pk=version.pk)
    messages.success(request, success_message)
    return redirect("rcm:version_detail", pk=version.pk)


@login_required
@require_POST
@require_permission("rcm.author")
def version_submit(request, pk):
    return _transition(request, pk, services.submit_review, _("أُرسلت النسخة لمراجعة."))


@login_required
@require_POST
@require_permission("rcm.review")
def version_review(request, pk):
    return _transition(request, pk, services.record_review, _("أُقرّت النسخة للاعتماد."))


@login_required
@require_POST
@require_permission("rcm.review")
def version_return(request, pk):
    reason = request.POST.get("reason")
    return _transition(
        request,
        pk,
        lambda version, user: services.return_to_draft(version, user, reason),
        _("أُعيدت النسخة إلى المسودة مع سبب الإعادة."),
    )


@login_required
@require_POST
@require_permission("rcm.approve")
def version_approve(request, pk):
    return _transition(request, pk, services.approve_version, _("اعتُمدت النسخة وأُجمِّدت."))


@login_required
@require_POST
@require_permission("rcm.author")
def version_new_draft(request, pk):
    source = get_object_or_404(RcmTemplateVersion, pk=pk)
    try:
        draft = services.new_draft_from(source, request.user)
    except (ValueError, ValidationError) as exc:
        messages.error(request, str(exc))
        return redirect("rcm:version_detail", pk=source.pk)
    messages.success(request, _("أُنشئت مسودة إصدار جديد من النسخة المعتمدة."))
    return redirect("rcm:version_detail", pk=draft.pk)


@login_required
@require_POST
@require_permission("rcm.author")
def copy_to_engagement(request, pk):
    version = get_object_or_404(RcmTemplateVersion, pk=pk)
    try:
        engagement_pk = uuid.UUID(str(request.POST.get("engagement") or ""))
        engagement = engagement_for_write(request.user, engagement_pk)
    except (ValueError, Http404):
        messages.error(request, _("المهمة غير موجودة."))
        return redirect("rcm:version_detail", pk=version.pk)
    try:
        services.copy_to_engagement(version, engagement, request.user)
    except (ValueError, ValidationError) as exc:
        messages.error(request, str(exc))
        return redirect("rcm:version_detail", pk=version.pk)
    messages.success(request, _("نُسخت النسخة إلى المهمة بنسخ عميق بمرجع المصدر."))
    return redirect("rcm:engagement_rcm", pk=engagement.pk)


@login_required
@require_permission("engagement.view_all")
def engagement_rcm(request, pk):
    engagement = get_object_or_404(Engagement, pk=pk, is_deleted=False)
    # م-51: الملاحظات المرتبطة بكل ضابط تُجلب مسبقاً بدل استعلام لكل ربط
    risks = engagement.rcm_risks.prefetch_related(
        "controls__procedures", "controls__finding_links__finding"
    ).order_by("sequence")
    approved_versions = RcmTemplateVersion.objects.filter(
        state=VersionState.APPROVED,
        template__audit_type=engagement.engagement_type,
        template__is_deleted=False,
    ).select_related("template")
    procedures = engagement.rcm_procedures.select_related("control")
    findings = engagement.findings.filter(is_deleted=False).exclude(status="draft")
    work_procedures = (
        getattr(engagement, "work_program", None).procedures.filter(is_deleted=False)
        if getattr(engagement, "work_program", None) is not None
        else []
    )
    return render(
        request,
        "rcm/engagement_rcm.html",
        {
            "engagement": engagement,
            "risks": risks,
            "approved_versions": approved_versions,
            "procedures": procedures,
            "findings": findings,
            "work_procedures": work_procedures,
            "can_edit_work_program": request.user.has_permission("engagement.create")
            and can_write_engagement(request.user, engagement),
            "can_write_finding": request.user.has_permission("finding.write")
            and can_write_engagement(request.user, engagement),
        },
    )


@login_required
@require_POST
@require_permission("engagement.create")
def link_work_procedure(request, pk):
    from apps.rcm.models import EngagementProcedure, WorkProgramProcedure as _WPP

    engagement = engagement_for_write(request.user, pk)
    work_procedure = _WPP.objects.filter(
        pk=_uuid_or_none(request.POST.get("work_procedure")),
        work_program__engagement=engagement,
    ).first()
    rcm_procedure = EngagementProcedure.objects.filter(
        pk=_uuid_or_none(request.POST.get("rcm_procedure")),
        engagement=engagement,
    ).first()
    if work_procedure is None or rcm_procedure is None:
        messages.error(request, _("إجراء برنامج العمل وإجراء الاختبار المنسوخ مطلوبان."))
        return redirect("rcm:engagement_rcm", pk=engagement.pk)
    try:
        services.link_work_program_procedure(work_procedure, rcm_procedure, request.user)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect("rcm:engagement_rcm", pk=engagement.pk)
    messages.success(request, _("رُبط إجراء برنامج العمل بإجراء الاختبار المنسوخ."))
    return redirect("rcm:engagement_rcm", pk=engagement.pk)


@login_required
@require_POST
@require_permission("finding.write")
def link_finding(request, pk):
    from apps.findings.models import Finding
    from apps.rcm.models import EngagementControl, FindingControlLink

    engagement = engagement_for_write(request.user, pk)
    finding = Finding.objects.filter(
        pk=_uuid_or_none(request.POST.get("finding")),
        engagement=engagement,
        is_deleted=False,
    ).first()
    control = EngagementControl.objects.filter(
        pk=_uuid_or_none(request.POST.get("control")),
        engagement=engagement,
    ).first()
    if finding is None or control is None:
        messages.error(request, _("الملاحظة والضابط مطلوبان ومن نفس المهمة."))
        return redirect("rcm:engagement_rcm", pk=engagement.pk)
    try:
        services.link_finding(request.user, finding, control)
    except (ValueError, ValidationError) as exc:
        messages.error(request, str(exc))
        return redirect("rcm:engagement_rcm", pk=engagement.pk)
    messages.success(request, _("رُبطت الملاحظة بالضابط."))
    return redirect("rcm:engagement_rcm", pk=engagement.pk)


@login_required
@require_POST
@require_permission("finding.write")
def unlink_finding(request, pk):
    from apps.rcm.models import FindingControlLink

    engagement = engagement_for_write(request.user, pk)
    try:
        link_pk = uuid.UUID(str(request.POST.get("link") or ""))
    except ValueError as error:
        raise Http404 from error
    # الربط يُحمَّل من ضوابط المهمة في الرابط حصراً: معرّف ربط من مهمة أخرى يعطي 404 (ع-07)
    link = get_object_or_404(FindingControlLink, pk=link_pk, control__engagement=engagement)
    services.unlink_finding(request.user, link, engagement=engagement)
    messages.success(request, _("فُصِل ربط الملاحظة بالضابط."))
    return redirect("rcm:engagement_rcm", pk=engagement.pk)


@login_required
@require_permission("reports.view_all")
def failure_report(request):
    page_obj, querystring = paginate(request, services.failure_report())
    return render(
        request,
        "rcm/failure_report.html",
        {"controls": page_obj, "page_obj": page_obj, "querystring": querystring},
    )
