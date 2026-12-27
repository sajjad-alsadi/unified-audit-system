import contextlib
import csv
import logging
import os
import tempfile
import traceback
import zipfile
from collections import Counter
from io import StringIO

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, ProtectedError, Q
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_POST

from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.core.editor import render_editor, saved
from apps.core.pagination import paginate
from apps.core.sorting import apply_sort
from apps.core.templatetags.ui import STATUS_VARIANTS
from apps.correspondence.services import (
    CancelOutcome,
    cancellation_to_complete,
    commission_text,
    create_start_draft,
    engagement_cancelled,
    engagement_letters,
    link_commission,
    may_request_letters,
    record_commission,
)
from apps.engagements.access import can_modify_engagement, is_working_member, role_code
from apps.engagements.forms import (
    CancelEngagementForm,
    DeclarationSignForm,
    EngagementEditForm,
    EngagementScheduledForm,
    EngagementUnscheduledForm,
    MemberAssignForm,
    ReopenEngagementForm,
    WorkProgramProcedureForm,
)
from apps.engagements.tabs import tab_url
from apps.notifications.service import notify_engagement_member
from apps.engagements.models import (
    Engagement,
    EngagementMember,
    EngagementStatus,
    IndependenceDeclaration,
    ProgramStatus,
    WorkProgram,
    WorkProgramProcedure,
    next_sequence,
)
from apps.findings.models import Severity as FindingSeverity
from apps.findings.models import Status as FindingStatus
from apps.findings.views import _can_write, visible_findings
from apps.tasks.forms import (
    TaskBlockedForm,
    TaskCancelForm,
    TaskDoneForm,
    TaskReopenForm,
)
from apps.workpapers.forms import WorkpaperReturnForm, WorkpaperReviewForm
from apps.reports.models import PeriodicReport, printed_preparers_of
from apps.responses.models import ResponseAttachment
from apps.workpapers.models import (
    NON_TERMINAL_ENGAGEMENT_STATUSES,
    EvidenceFile,
    Workpaper,
)
from apps.workpapers.models import Status as WorkpaperStatus
from apps.workpapers.views import engagement_workpapers, visible_workpapers

logger = logging.getLogger(__name__)

DECLARATION_TEXT = _(
    "أقر بأنني لا أملك أي مصلحة مباشرة أو غير مباشرة تتعارض مع أداء واجباتي في هذه المهمة، "
    "وسأبلغ فوراً عن أي تضارب محتمل وفق الميثاق."
)


def _evidence_tab(request, user, engagement, *, can_view_workpapers, can_view_findings):
    """تبويب «الأدلة» (tasks/plan-engagement-tabs-evidence-report.md): مصدران بنطاق كل منهما، وجدول واحد بالترقيم القائم.

    تجميع لما يراه المستخدم فعلاً لا كشف جديد: أدلة الأوراق بنطاق `visible_workpapers` (مرتبطة بالمهمة)، ومرفقات ردود الإدارة بنطاق
    `visible_findings` (البوابة نفسها لـ`attachment_download` و`response_detail`)، والمحذوف منطقياً مستبعَد من كل مستوى.
    `src` من الطلب فيُقبل من قائمة بيضاء ويسقط إلى أول مصدر متاح.
    """
    querysets = {}
    if can_view_workpapers:
        workpaper_ids = visible_workpapers(user).filter(procedure__work_program__engagement=engagement).values("pk")
        querysets["workpapers"] = (
            EvidenceFile.objects.filter(is_deleted=False, workpaper__in=workpaper_ids)
            .select_related("workpaper", "uploaded_by")
            .order_by("-uploaded_at", "original_filename")
        )
    if can_view_findings:
        finding_ids = visible_findings(user).filter(engagement=engagement).values("pk")
        querysets["responses"] = (
            ResponseAttachment.objects.filter(is_deleted=False, response__is_deleted=False, response__finding__in=finding_ids)
            .select_related("response", "response__finding", "uploaded_by")
            .order_by("-uploaded_at", "original_name")
        )
    requested = request.GET.get("src", "")
    active = requested if requested in querysets else next(iter(querysets))
    labels = {"workpapers": _("أوراق العمل"), "responses": _("ردود الإدارة")}
    page, querystring = paginate(request, querysets[active])
    return {
        "evidence_sources": [
            {"key": key, "label": labels[key], "count": qs.count(), "url": f"{tab_url(engagement.pk, 'evidence')}&src={key}", "active": key == active}
            for key, qs in querysets.items()
        ],
        "evidence_source": active,
        "evidence_page": page,
        "evidence_qs": querystring,
    }


def _report_tab(request, engagement):
    """تبويب «التقرير»: تقارير هذه المهمة بصلاحية `reports.view_all` نفسها لـ`report_list` وبكل الحالات (قرار المالك)."""
    reports = PeriodicReport.objects.filter(engagement=engagement).select_related("created_by").order_by("-period_year", "-report_number")
    page, querystring = paginate(request, reports)
    names = printed_preparers_of(page.object_list)
    rows = [{"report": report, "preparers": names[report.pk]} for report in page.object_list]
    return {"report_page": page, "report_rows": rows, "report_qs": querystring}


def _status_changed(engagement, old_status, *, actor, ip, reason=""):
    record(
        "engagement_status_changed",
        actor=actor,
        ip=ip,
        object_type="Engagement",
        object_id=engagement.id,
        engagement_number=engagement.engagement_number,
        from_status=old_status,
        to_status=engagement.status,
        reason=reason,
    )


ENGAGEMENT_SORTS = {
    "number": "engagement_number",
    "title": "title_ar",
    "year": "engagement_year",
    "quarter": "quarter",
    "division": "division",
    "status": "status",
}


@require_permission("engagement.view_all")
def engagement_list(request):
    engagements = Engagement.objects.filter(is_deleted=False).select_related("lead_supervisor", "linked_entity", "plan_item__annual_plan")
    engagements = apply_sort(request, engagements, ENGAGEMENT_SORTS, ("-engagement_year", "engagement_number"))
    page, querystring = paginate(request, engagements)
    return render(request, "engagements/engagement_list.html", {"page_obj": page, "querystring": querystring})


@require_permission("engagement.view_all")
def engagement_detail(request, pk):
    engagement = get_object_or_404(Engagement, pk=pk, is_deleted=False)
    user = request.user
    is_head = role_code(user) == "head"
    can_manage = user.has_permission("engagement.create") and can_modify_engagement(user, engagement)
    is_member = engagement.members.filter(user=user).exists()
    member = engagement.members.filter(user=user).first()
    signed = bool(member and engagement.independence_declarations.filter(member=member).exists())
    user_role = role_code(user)
    can_view_tasks = user_role in {"head", "supervisor", "auditor"}
    can_manage_tasks = can_modify_engagement(user, engagement) and (user_role == "head" or engagement.lead_supervisor_id == user.id)
    can_view_workpapers = user_role in {"head", "supervisor", "auditor"}
    can_view_findings = user_role in {"head", "supervisor", "auditor", "viewer"}
    can_view_evidence = can_view_workpapers or can_view_findings
    can_view_reports = user.has_permission("reports.view_all")
    visible_tabs = [
        key
        for key, allowed in (
            ("overview", True),
            ("tasks", can_view_tasks),
            ("program", True),
            ("workpapers", can_view_workpapers),
            ("evidence", can_view_evidence),
            ("findings", can_view_findings),
            ("report", can_view_reports),
            ("letters", user.has_permission("correspondence.view")),
        )
        if allowed
    ]
    requested_tab = request.GET.get("tab", "")
    active_tab = requested_tab if requested_tab in visible_tabs else "overview"
    can_review_workpaper = user.has_permission("workpaper.review")
    can_create_workpaper = (
        user.has_permission("workpaper.execute")
        and is_working_member(user, engagement)
        and engagement.status in NON_TERMINAL_ENGAGEMENT_STATUSES
    )
    work_program = WorkProgram.objects.filter(engagement=engagement).first()
    workpaper_counts = []
    workpaper_rows = []
    if active_tab == "workpapers":
        workpapers = engagement_workpapers(user, engagement)
        status_counts = Counter(workpapers.values_list("status", flat=True))
        workpaper_counts = [
            {
                "status": status,
                "label": label,
                "variant": STATUS_VARIANTS.get(status, "secondary"),
                "count": status_counts.get(status, 0),
            }
            for status, label in WorkpaperStatus.choices
        ]
        if work_program is not None:
            for procedure in work_program.procedures.filter(is_deleted=False).order_by("sequence"):
                papers = [wp for wp in workpapers if wp.procedure_id == procedure.id]
                if papers:
                    workpaper_rows.extend({"procedure": procedure, "paper": paper} for paper in papers)
                else:
                    workpaper_rows.append({"procedure": procedure, "paper": None})
    findings_rows = []
    finding_status_counts = []
    finding_severity_counts = []
    if active_tab == "findings":
        findings = (
            visible_findings(user)
            .filter(engagement=engagement)
            .select_related("prepared_by")
            .annotate(
                # ن-32: نطاق مسؤول الشعبة يضمّ الأعضاء فيكرّر الصفوف؛ العدّ المميَّز يمنع التضخيم.
                recommendation_count=Count(
                    "recommendations", filter=Q(recommendations__is_deleted=False), distinct=True
                )
            )
            .order_by("finding_number")
        )
        findings_rows = list(findings)
        status_counter = Counter(finding.status for finding in findings_rows)
        severity_counter = Counter(finding.severity for finding in findings_rows)
        finding_status_counts = [
            {
                "label": label,
                "variant": STATUS_VARIANTS.get(status, "secondary"),
                "count": status_counter.get(status, 0),
            }
            for status, label in FindingStatus.choices
        ]
        finding_severity_counts = [
            {"level": severity, "count": severity_counter.get(severity, 0)}
            for severity, label in FindingSeverity.choices
            if severity_counter.get(severity, 0)
        ]
    can_create_finding = (
        user.has_permission("finding.write")
        and _can_write(user, engagement)
        and engagement.status in NON_TERMINAL_ENGAGEMENT_STATUSES
    )
    context = {
        "engagement": engagement,
        "members": engagement.members.select_related("user", "user__role"),
        "declarations": engagement.independence_declarations.select_related("member", "member__user", "declared_by"),
        "member_form": MemberAssignForm(),
        "cancel_form": CancelEngagementForm(),
        "declaration_form": DeclarationSignForm(),
        "reopen_form": ReopenEngagementForm(),
        "declaration_text": DECLARATION_TEXT,
        "is_head": is_head,
        "can_manage": can_manage,
        "is_member": is_member,
        "already_signed": signed,
        "work_program": work_program,
        "can_view_workpapers": can_view_workpapers,
        "can_review_workpaper": can_review_workpaper,
        "can_create_workpaper": can_create_workpaper,
        "workpaper_counts": workpaper_counts,
        "workpaper_rows": workpaper_rows,
        "can_view_findings": can_view_findings,
        "can_view_evidence": can_view_evidence,
        "can_view_reports": can_view_reports,
        "findings_rows": findings_rows,
        "finding_status_counts": finding_status_counts,
        "finding_severity_counts": finding_severity_counts,
        "can_create_finding": can_create_finding,
        "wp_review_form": WorkpaperReviewForm(),
        "wp_return_form": WorkpaperReturnForm(),
        "can_sign": is_member and not signed and engagement.status in {EngagementStatus.PLANNED, EngagementStatus.IN_PROGRESS},
        "tasks": engagement.tasks.select_related("assignee") if active_tab == "tasks" else [],
        "letters": engagement_letters(user, engagement) if active_tab == "letters" else None,
        "cancellation_letter": cancellation_to_complete(user, engagement),
        "active_tab": active_tab,
        "tabs": [
            {"key": key, "label": label, "url": tab_url(engagement.pk, key), "active": key == active_tab}
            for key, label in (
                ("overview", _("نظرة عامة")),
                ("tasks", _("المهام الفرعية")),
                ("program", _("برنامج العمل")),
                ("workpapers", _("أوراق العمل")),
                ("evidence", _("الأدلة")),
                ("findings", _("الملاحظات")),
                ("report", _("التقرير")),
                ("letters", _("المراسلات")),
            )
            if key in visible_tabs
        ],
        "can_view_tasks": can_view_tasks,
        "can_manage_tasks": can_manage_tasks,
        "task_done_form": TaskDoneForm(),
        "task_block_form": TaskBlockedForm(),
        "task_cancel_form": TaskCancelForm(),
        "task_reopen_form": TaskReopenForm(),
    }
    if active_tab == "evidence":
        context.update(
            _evidence_tab(request, user, engagement, can_view_workpapers=can_view_workpapers, can_view_findings=can_view_findings)
        )
    if active_tab == "report":
        context.update(_report_tab(request, engagement))
    return render(request, "engagements/engagement_detail.html", context)


TERMINAL_STATUSES = frozenset({EngagementStatus.COMPLETED, EngagementStatus.CANCELLED})


def _reject_terminal(request, engagement):
    if engagement.status in TERMINAL_STATUSES:
        messages.error(request, _("المهمة مغلقة ولا تقبل أي تعديل."))
        return True
    return False


def _error_messages(request, error):
    messages.error(request, "; ".join(str(message) for message in error.messages))


def _is_head(user):
    return role_code(user) == "head"


def _modifiable_engagement(request, pk):
    """المهمة غير المحذوفة إن كانت ضمن نطاق تعديل المستخدم، وإلا 403 (ع-06، PRD 9.1، 9.3).

    النطاق: مدير القسم، أو المشرف الرئيسي على المهمة، أو مسؤول الشعبة المنفِّذة نفسها؛
    الصلاحية العامة engagement.create وحدها لا تكفي لتعديل مهمة شعبة أخرى.
    """
    engagement = get_object_or_404(Engagement, pk=pk, is_deleted=False)
    if not can_modify_engagement(request.user, engagement):
        raise PermissionDenied
    return engagement


def _lock_engagement(pk, user=None):
    """يقفل صف المهمة داخل المعاملة الجارية ليُعاد فحص حالتها قبل التغيير (ع-01، PRD D4).

    مع `user` يُعاد فحص نطاق التعديل على الصف المقفل (ع-06): الشعبة أو المشرف قد يتغيّران بالتزامن.
    """
    engagement = get_object_or_404(Engagement.objects.select_for_update(), pk=pk, is_deleted=False)
    if user is not None and not can_modify_engagement(user, engagement):
        raise PermissionDenied
    return engagement


@require_permission("engagement.create")
def engagement_create(request):
    kind = request.POST.get("kind") or request.GET.get("kind") or "scheduled"
    is_unscheduled = kind == "unscheduled"
    if is_unscheduled and role_code(request.user) != "head":
        messages.error(request, _("المهمة غير المجدولة ينشئها مدير القسم وحده بمرجع تكليف."))
        return redirect("engagements:engagement_list")
    form_class = EngagementUnscheduledForm if is_unscheduled else EngagementScheduledForm
    form = form_class(request.POST or None, **({"user": request.user} if is_unscheduled else {}))
    if request.method == "POST" and form.is_valid():
        engagement = form.save(commit=False)
        engagement.is_unscheduled = is_unscheduled
        chosen = form.cleaned_data.get("commission")
        if is_unscheduled:
            engagement.engagement_year = form.cleaned_data["engagement_year"]
        else:
            item = form.cleaned_data["plan_item"]
            engagement.engagement_year = item.annual_plan.year
            engagement.quarter = item.quarter
            engagement.linked_entity = item.linked_entity
            engagement.engagement_type = item.audit_type
            engagement.audit_method = item.audit_method
            engagement.planned_hours = item.planned_hours
        engagement.lead_supervisor = request.user
        engagement.created_by = request.user
        engagement.updated_by = request.user
        try:
            with transaction.atomic():
                engagement.sequence = next_sequence(engagement.engagement_year)
                engagement.save()
                commission = None
                if chosen:
                    commission = link_commission(engagement, chosen.pk, actor=request.user)
                    if form.derives_reference:
                        engagement.commission_ref = commission_text(commission)
                        engagement.save(update_fields=["commission_ref"])
                # م-20: المشرف الرئيسي عضو في الفريق تلقائياً فتشمله بوابة إقرار الاستقلالية قبل البدء.
                lead_member = EngagementMember.objects.create(
                    engagement=engagement,
                    user=request.user,
                    role_in_team=EngagementMember.TeamRole.LEAD_SUPERVISOR,
                    assigned_by=request.user,
                )
                # نص المرجع لا يُكتب مع الارتباط ولو كُتب يدوياً: الحدث لا يتغير إن رُفع تصنيف الوارد بعده (سجل البريد §8.3)
                reference = (
                    {"related_entry_id": str(commission.pk)} if commission else {"commission_ref": engagement.commission_ref}
                )
                record(
                    "engagement_created",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="Engagement",
                    object_id=engagement.id,
                    engagement_number=engagement.engagement_number,
                    year=engagement.engagement_year,
                    quarter=engagement.quarter,
                    is_unscheduled=engagement.is_unscheduled,
                    **reference,
                    plan_item_id=str(engagement.plan_item_id or ""),
                    division=engagement.division,
                )
                if commission:
                    record_commission(commission, actor=request.user, ip=client_ip(request))
                record(
                    "engagement_member_assigned",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="EngagementMember",
                    object_id=lead_member.id,
                    engagement_number=engagement.engagement_number,
                    member=str(request.user.username),
                    role_in_team=lead_member.role_in_team,
                )
        except IntegrityError:
            form.add_error(None, _("تم إنشاء مهمة أخرى في اللحظة ذاتها؛ أعد المحاولة."))
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, _("أُنشئت المهمة {number}.").format(number=engagement.engagement_number))
            return saved(request, redirect("engagements:engagement_detail", engagement.pk))
    return render_editor(
        request,
        "engagements/engagement_form.html",
        {"form": form, "is_unscheduled": is_unscheduled, "kind": kind},
    )


@require_permission("engagement.create")
def engagement_edit(request, pk):
    engagement = _modifiable_engagement(request, pk)
    if engagement.status != EngagementStatus.PLANNED:
        messages.error(request, _("تُحرَّر بيانات المهمة وهي مخططة فقط."))
        return redirect("engagements:engagement_detail", engagement.pk)
    can_change_division = _is_head(request.user)
    form = EngagementEditForm(request.POST or None, instance=engagement, can_change_division=can_change_division)
    if request.method == "POST" and form.is_valid():
        tracked = ("division", "title_ar", "title_en", "objective", "scope")
        try:
            with transaction.atomic():
                locked = _lock_engagement(engagement.pk, request.user)
                if locked.status != EngagementStatus.PLANNED:
                    messages.error(request, _("تُحرَّر بيانات المهمة وهي مخططة فقط."))
                    return redirect("engagements:engagement_detail", locked.pk)
                before = {field: getattr(locked, field) for field in tracked}
                for name, field in form.fields.items():
                    if field.disabled:
                        continue
                    setattr(locked, name, form.cleaned_data[name])
                if locked.division != before["division"] and not can_change_division:
                    raise PermissionDenied
                locked.updated_by = request.user
                locked.save()
                changed = [field for field in tracked if getattr(locked, field) != before[field]]
                record(
                    "engagement_updated",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="Engagement",
                    object_id=locked.id,
                    engagement_number=locked.engagement_number,
                    changed_fields=changed,
                )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, _("حُدِّثت بيانات المهمة."))
            return saved(request, redirect("engagements:engagement_detail", locked.pk))
    return render_editor(request, "engagements/engagement_form.html", {"form": form, "engagement": engagement, "is_unscheduled": False, "kind": "edit"})


@require_POST
@require_permission("engagement.create")
def member_assign(request, pk):
    engagement = _modifiable_engagement(request, pk)
    if _reject_terminal(request, engagement):
        return redirect("engagements:engagement_detail", engagement.pk)
    form = MemberAssignForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("اختر عضواً من منتسبي القسم ودوره في الفريق."))
        return redirect("engagements:engagement_detail", engagement.pk)
    if form.cleaned_data["user"].pk == request.user.pk and not _is_head(request.user):
        # الإسناد الذاتي يمنح حق الكتابة على الملاحظات وأوراق العمل؛ يقرره مدير القسم (PRD 9.1، 9.3).
        messages.error(request, _("لا تُسند نفسك إلى فريق المهمة؛ يسندك مدير القسم."))
        return redirect("engagements:engagement_detail", engagement.pk)
    try:
        with transaction.atomic():
            engagement = _lock_engagement(engagement.pk, request.user)
            if _reject_terminal(request, engagement):
                return redirect("engagements:engagement_detail", engagement.pk)
            member = form.save(commit=False)
            member.engagement = engagement
            member.assigned_by = request.user
            member.full_clean()
            member.save()
            event = record(
                "engagement_member_assigned",
                actor=request.user,
                ip=client_ip(request),
                object_type="EngagementMember",
                object_id=member.id,
                engagement_number=engagement.engagement_number,
                member=str(member.user.username),
                role_in_team=member.role_in_team,
            )
            notify_engagement_member(member, actor=request.user, audit_event=event)
    except ValidationError as error:
        _error_messages(request, error)
        return redirect("engagements:engagement_detail", engagement.pk)
    messages.success(request, _("أُسندت المهمة إلى العضو."))
    return redirect("engagements:engagement_detail", engagement.pk)


@require_POST
@require_permission("engagement.create")
def member_remove(request, pk, member_pk):
    engagement = _modifiable_engagement(request, pk)
    get_object_or_404(EngagementMember, pk=member_pk, engagement=engagement)
    if _reject_terminal(request, engagement):
        return redirect("engagements:engagement_detail", engagement.pk)
    try:
        with transaction.atomic():
            engagement = _lock_engagement(engagement.pk, request.user)
            if _reject_terminal(request, engagement):
                return redirect("engagements:engagement_detail", engagement.pk)
            member = get_object_or_404(EngagementMember.objects.select_for_update(), pk=member_pk, engagement=engagement)
            member_id, username = member.id, str(member.user.username)
            member.delete()
            event = record(
                "engagement_member_unassigned",
                actor=request.user,
                ip=client_ip(request),
                object_type="EngagementMember",
                object_id=member_id,
                engagement_number=engagement.engagement_number,
                member=username,
            )
            notify_engagement_member(member, actor=request.user, audit_event=event)
    except (ValidationError, ProtectedError):
        messages.error(request, _("لا يُسحب العضو قبل إزالة إقرار استقلاليته (سجل إلحاقي)."))
        return redirect("engagements:engagement_detail", engagement.pk)
    messages.success(request, _("سُحبت المهمة من العضو."))
    return redirect("engagements:engagement_detail", engagement.pk)


@require_POST
@require_permission("engagement.view_all")
def declaration_sign(request, pk):
    engagement = get_object_or_404(Engagement, pk=pk, is_deleted=False)
    if _reject_terminal(request, engagement):
        # م-20: الإقرار يسبق العمل؛ لا يوقَّع على مهمة مغلقة.
        return redirect("engagements:engagement_detail", engagement.pk)
    member = engagement.members.filter(user=request.user).first()
    if member is None:
        messages.error(request, _("الإقرار يوقّعه كل عضو بحسابه؛ أنت لست عضواً في فريق هذه المهمة."))
        return redirect("engagements:engagement_detail", engagement.pk)
    if engagement.independence_declarations.filter(member=member).exists():
        messages.error(request, _("أنت موقع إقرارك مسبقاً."))
        return redirect("engagements:engagement_detail", engagement.pk)
    form = DeclarationSignForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("يلزم تأكيد الإقرار بعدم وجود تضارب المصالح."))
        return redirect("engagements:engagement_detail", engagement.pk)
    try:
        with transaction.atomic():
            engagement = _lock_engagement(engagement.pk)
            if _reject_terminal(request, engagement):
                return redirect("engagements:engagement_detail", engagement.pk)
            member = get_object_or_404(EngagementMember.objects.select_for_update(), pk=member.pk, engagement=engagement)
            if engagement.independence_declarations.filter(member=member).exists():
                messages.error(request, _("أنت موقع إقرارك مسبقاً."))
                return redirect("engagements:engagement_detail", engagement.pk)
            declaration = IndependenceDeclaration.objects.create(
                engagement=engagement,
                member=member,
                declaration_text=DECLARATION_TEXT,
                no_conflict_confirmed=True,
                declared_by=request.user,
            )
            record(
                "independence_declared",
                actor=request.user,
                ip=client_ip(request),
                object_type="IndependenceDeclaration",
                object_id=declaration.id,
                engagement_number=engagement.engagement_number,
                member=str(request.user.username),
            )
    except ValidationError as error:
        _error_messages(request, error)
        return redirect("engagements:engagement_detail", engagement.pk)
    messages.success(request, _("سُجِّل إقرار الاستقلالية."))
    return redirect("engagements:engagement_detail", engagement.pk)


def _transition(request, pk, target_status, *, reason="", guard=None, before_save=None):
    """ينقل المهمة إلى حالة جديدة على صف مقفل، ويكتب الحدث في المعاملة نفسها (ع-01، PRD D4).

    `guard(engagement)` يعيد رسالة خطأ إن كانت الحالة الحالية لا تسمح، و`before_save(engagement)` يضبط حقولاً إضافية.
    يعيد (engagement، رسالة خطأ أو None).
    """
    try:
        with transaction.atomic():
            engagement = _lock_engagement(pk, request.user)
            if guard is not None:
                problem = guard(engagement)
                if problem:
                    return engagement, problem
            old_status = engagement.status
            engagement.status = target_status
            if before_save is not None:
                before_save(engagement)
            engagement.save()
            _status_changed(engagement, old_status, actor=request.user, ip=client_ip(request), reason=reason)
    except ValidationError as error:
        return get_object_or_404(Engagement, pk=pk, is_deleted=False), "; ".join(str(message) for message in error.messages)
    return engagement, None


def _transition_response(request, engagement, problem, success_message):
    if problem:
        messages.error(request, problem)
    else:
        messages.success(request, success_message)
    return redirect("engagements:engagement_detail", engagement.pk)


def _start_guard(engagement):
    # م-19: البدء من «مخططة» وحدها؛ العودة من المراجعة إلى التنفيذ عبر إعادة الفتح بسبب إلزامي.
    if engagement.status != EngagementStatus.PLANNED:
        return _("يبدأ تنفيذ المهمة من حالة «مخططة» وحدها؛ إعادة الفتح من المراجعة بسبب مسجَّل.")
    return None


def _log_letter_failure(step, engagement, error):
    """الصنف والموضع بلا الرسالة: خطأ القاعدة قد يحمل صف الكتاب كله، ونصه لا يدخل سجل الخادم."""
    frames = "".join(traceback.format_tb(error.__traceback__))
    logger.error("%s failed for engagement %s: %s\n%s", step, engagement.pk, type(error).__name__, frames)


@require_POST
@require_permission("engagement.create")
def engagement_start(request, pk):
    engagement = _modifiable_engagement(request, pk)
    engagement, problem = _transition(request, engagement.pk, EngagementStatus.IN_PROGRESS, guard=_start_guard)
    if not problem:
        # بعد تثبيت البدء وبمعاملة مستقلة: فشل الكتاب، أياً كان، لا يعيد المهمة إلى «مخططة» (المواصفة §6.1)
        try:
            letter = create_start_draft(engagement.pk, actor=request.user, ip=client_ip(request))
        except Exception as error:
            _log_letter_failure("start letter draft", engagement, error)
            if may_request_letters(request.user, engagement):
                warning = _("بدأ تنفيذ المهمة، لكن تعذر إنشاء مسودة كتاب البدء. أنشئها من تبويب «المراسلات».")
            else:
                warning = _("بدأ تنفيذ المهمة، لكن تعذر إنشاء مسودة كتاب البدء. أبلغ مسؤول الشعبة أو مدير القسم لينشئها.")
            messages.warning(request, warning)
            return redirect("engagements:engagement_detail", engagement.pk)
    success = _("بدأ تنفيذ المهمة بعد اكتمال الاعتماد والإقرارات.")
    if not problem and letter and request.user.has_permission("correspondence.view"):
        link = reverse("correspondence:entry_detail", args=[letter.pk])
        success = format_html('<span>{} <a class="linklike" href="{}">{}</a></span>', success, link, _("افتح مسودة كتاب البدء"))
    return _transition_response(request, engagement, problem, success)


@require_POST
@require_permission("engagement.create")
def engagement_under_review(request, pk):
    engagement = _modifiable_engagement(request, pk)
    engagement, problem = _transition(request, engagement.pk, EngagementStatus.UNDER_REVIEW)
    return _transition_response(request, engagement, problem, _("انتقلت المهمة إلى المراجعة."))


def _reopen_guard(engagement):
    if engagement.status != EngagementStatus.UNDER_REVIEW:
        return _("إعادة الفتح متاحة من حالة المراجعة فقط.")
    return None


@require_POST
@require_permission("engagement.create")
def engagement_reopen(request, pk):
    engagement = _modifiable_engagement(request, pk)
    if engagement.status != EngagementStatus.UNDER_REVIEW:
        messages.error(request, _("إعادة الفتح متاحة من حالة المراجعة فقط."))
        return redirect("engagements:engagement_detail", engagement.pk)
    form = ReopenEngagementForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("سبب إعادة الفتح إلزامي."))
        return redirect("engagements:engagement_detail", engagement.pk)
    engagement, problem = _transition(
        request, engagement.pk, EngagementStatus.IN_PROGRESS, reason=form.cleaned_data["reason"], guard=_reopen_guard
    )
    return _transition_response(request, engagement, problem, _("أُعيدت المهمة إلى التنفيذ."))


def _head_transition(request, engagement, target_status, success_message, guard=None, before_save=None):
    if role_code(request.user) != "head":
        messages.error(request, _("هذا الانتقال من صلاحية مدير القسم وحده."))
        return redirect("engagements:engagement_detail", engagement.pk)
    engagement, problem = _transition(request, engagement.pk, target_status, guard=guard, before_save=before_save)
    return _transition_response(request, engagement, problem, success_message)


@require_POST
@require_permission("engagement.create")
def engagement_to_reporting(request, pk):
    engagement = _modifiable_engagement(request, pk)
    return _head_transition(request, engagement, EngagementStatus.REPORTING, _("بدأ إعداد التقرير."))


@require_POST
@require_permission("engagement.create")
def engagement_complete(request, pk):
    engagement = _modifiable_engagement(request, pk)

    def _derive_last_audit(locked):
        # ن-31: تاريخ آخر تدقيق للجهة يُشتق من اكتمال المهمة بدل بقائه يدوياً قديماً.
        entity = locked.linked_entity
        today = timezone.localdate()
        if entity is not None and (entity.last_audit_date is None or entity.last_audit_date < today):
            type(entity).objects.filter(pk=entity.pk).update(last_audit_date=today, updated_at=timezone.now())
            record(
                "entity_updated",
                actor=request.user,
                ip=client_ip(request),
                object_type="AuditableEntity",
                object_id=entity.id,
                code=entity.code,
                changed_fields=["last_audit_date"],
                engagement_number=locked.engagement_number,
            )

    return _head_transition(
        request,
        engagement,
        EngagementStatus.COMPLETED,
        _("اكتملت المهمة."),
        guard=_complete_guard,
        before_save=_derive_last_audit,
    )


def _complete_guard(engagement):
    """م-18: تكتمل المهمة عند اعتماد تقريرها وإصداره (PRD 4.2، س4.16)؛ completed_at يبدأ عداد الاحتفاظ."""
    from apps.reports.models import ReportState, ReportType

    issued = engagement.reports.filter(
        report_type=ReportType.ENGAGEMENT_RESULTS,
        state__in=[ReportState.ISSUED, ReportState.CORRECTED],
    ).exists()
    if not issued:
        return _("لا تكتمل المهمة قبل اعتماد تقريرها وإصداره.")
    return None


@require_POST
@require_permission("engagement.create")
def engagement_cancel(request, pk):
    engagement = _modifiable_engagement(request, pk)
    if role_code(request.user) != "head":
        messages.error(request, _("إلغاء المهمة من صلاحية مدير القسم وحده."))
        return redirect("engagements:engagement_detail", engagement.pk)
    form = CancelEngagementForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("سبب الإلغاء إلزامي."))
        return redirect("engagements:engagement_detail", engagement.pk)
    reason = form.cleaned_data["cancelled_reason"]

    def _set_reason(locked):
        locked.cancelled_reason = reason

    engagement, problem = _transition(request, engagement.pk, EngagementStatus.CANCELLED, reason=reason, before_save=_set_reason)
    success = _("أُلغيت المهمة بتسجيل السبب.")
    if not problem:
        # بعد تثبيت الإلغاء وبمعاملة مستقلة: فشل الكتاب، أياً كان، لا يرجع الإلغاء (المواصفة §6.3)
        try:
            outcome = engagement_cancelled(engagement.pk, actor=request.user, ip=client_ip(request))
        except Exception as error:
            _log_letter_failure("letters of the cancellation", engagement, error)
            messages.warning(request, _("أُلغيت المهمة، لكن تعذرت معالجة كتاب بدئها. أكمل ذلك من تبويب «المراسلات»."))
            return redirect("engagements:engagement_detail", engagement.pk)
        if outcome != CancelOutcome.NOTHING:
            success = f"{success} {outcome.label}"
    return _transition_response(request, engagement, problem, success)


@require_permission("engagement.view_all")
def work_program_manage(request, pk):
    engagement = get_object_or_404(Engagement, pk=pk, is_deleted=False)
    program = WorkProgram.objects.filter(engagement=engagement).first()
    procedures = program.procedures.filter(is_deleted=False).order_by("sequence") if program else WorkProgramProcedure.objects.none()
    is_contributor = bool(program) and request.user.id in program.contributor_ids()
    can_approve = bool(
        role_code(request.user) == "head"
        and engagement.created_by_id != request.user.id
        and not is_contributor
        and program
        and program.status == ProgramStatus.DRAFT
    )
    context = {
        "engagement": engagement,
        "program": program,
        "procedures": procedures,
        "procedure_form": WorkProgramProcedureForm(),
        "can_manage": request.user.has_permission("engagement.create") and can_modify_engagement(request.user, engagement),
        "is_head": role_code(request.user) == "head",
        "is_creator": engagement.created_by_id == request.user.id or is_contributor,
        "can_approve": can_approve,
        "is_draft": bool(program and program.status == ProgramStatus.DRAFT),
    }
    return render(request, "engagements/work_program.html", context)


@require_POST
@require_permission("engagement.create")
def work_program_create(request, pk):
    engagement = _modifiable_engagement(request, pk)
    if _reject_terminal(request, engagement):
        return redirect("engagements:work_program", engagement.pk)
    with transaction.atomic():
        engagement = _lock_engagement(engagement.pk, request.user)
        if _reject_terminal(request, engagement):
            return redirect("engagements:work_program", engagement.pk)
        if WorkProgram.objects.filter(engagement=engagement).exists():
            messages.error(request, _("برنامج العمل منشأ مسبقاً لهذه المهمة."))
            return redirect("engagements:work_program", engagement.pk)
        program = WorkProgram.objects.create(engagement=engagement, created_by=request.user)
        record(
            "work_program_updated",
            actor=request.user,
            ip=client_ip(request),
            object_type="WorkProgram",
            object_id=program.id,
            engagement_number=engagement.engagement_number,
            action="created",
        )
    messages.success(request, _("أُنشئ برنامج العمل كمسودة."))
    return redirect("engagements:work_program", engagement.pk)


def _procedure_context(engagement_pk):
    return redirect("engagements:work_program", engagement_pk)


def _lock_program(engagement):
    """يقفل برنامج عمل المهمة داخل المعاملة الجارية؛ حالته تحكم قبول تعديل الإجراءات واعتمادها."""
    return get_object_or_404(WorkProgram.objects.select_for_update(), engagement=engagement)


@require_POST
@require_permission("engagement.create")
def procedure_add(request, pk):
    engagement = _modifiable_engagement(request, pk)
    get_object_or_404(WorkProgram, engagement=engagement)
    if _reject_terminal(request, engagement):
        return _procedure_context(engagement.pk)
    form = WorkProgramProcedureForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("يرجى تعبئة التسلسل ووصف الإجراء."))
        return _procedure_context(engagement.pk)
    try:
        with transaction.atomic():
            engagement = _lock_engagement(engagement.pk, request.user)
            if _reject_terminal(request, engagement):
                return _procedure_context(engagement.pk)
            program = _lock_program(engagement)
            procedure = form.save(commit=False)
            procedure.work_program = program
            procedure.created_by = request.user
            procedure.updated_by = request.user
            procedure.full_clean()
            procedure.save()
            record(
                "work_program_updated",
                actor=request.user,
                ip=client_ip(request),
                object_type="WorkProgramProcedure",
                object_id=procedure.id,
                engagement_number=engagement.engagement_number,
                action="procedure_added",
                sequence=procedure.sequence,
            )
    except ValidationError as error:
        _error_messages(request, error)
        return _procedure_context(engagement.pk)
    messages.success(request, _("أُضيف الإجراء إلى برنامج العمل."))
    return _procedure_context(engagement.pk)


@require_POST
@require_permission("engagement.create")
def procedure_edit(request, pk, procedure_pk):
    engagement = _modifiable_engagement(request, pk)
    procedure = get_object_or_404(WorkProgramProcedure, pk=procedure_pk, work_program__engagement=engagement, is_deleted=False)
    if _reject_terminal(request, engagement):
        return _procedure_context(engagement.pk)
    form = WorkProgramProcedureForm(request.POST, instance=procedure)
    if not form.is_valid():
        messages.error(request, _("يرجى تعبئة التسلسل ووصف الإجراء."))
        return _procedure_context(engagement.pk)
    reason = (request.POST.get("change_reason") or "").strip()
    try:
        with transaction.atomic():
            engagement = _lock_engagement(engagement.pk, request.user)
            if _reject_terminal(request, engagement):
                return _procedure_context(engagement.pk)
            program = _lock_program(engagement)
            locked = get_object_or_404(
                WorkProgramProcedure.objects.select_for_update(), pk=procedure_pk, work_program=program, is_deleted=False
            )
            is_approved = program.status == ProgramStatus.APPROVED
            if is_approved and not reason:
                messages.error(request, _("تعديل إجراء بعد الاعتماد يتطلب سبباً موثَّقاً."))
                return _procedure_context(engagement.pk)
            old_sequence, old_description = locked.sequence, locked.description
            locked.sequence = form.cleaned_data["sequence"]
            locked.description = form.cleaned_data["description"]
            if (locked.sequence, locked.description) == (old_sequence, old_description):
                messages.info(request, _("لم يتغير شيء في الإجراء."))
                return _procedure_context(engagement.pk)
            locked.updated_by = request.user
            locked.full_clean()
            locked.save()
            change_detail = {
                "old_sequence": old_sequence,
                "old_description": old_description,
                "new_description": locked.description,
            }
            if is_approved:
                previous_approver = program.approved_by.get_username() if program.approved_by_id else ""
                # أي تعديل بعد الاعتماد يُسقط الاعتماد: النص الجديد لم يعتمده أحد (ع-05، PRD 9.3).
                program.return_to_draft()
                record(
                    "work_program_procedure_changed",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="WorkProgramProcedure",
                    object_id=locked.id,
                    engagement_number=engagement.engagement_number,
                    sequence=locked.sequence,
                    reason=reason,
                    program_returned_to_draft=True,
                    previous_approved_by=previous_approver,
                    **change_detail,
                )
            else:
                record(
                    "work_program_updated",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="WorkProgramProcedure",
                    object_id=locked.id,
                    engagement_number=engagement.engagement_number,
                    action="procedure_edited",
                    sequence=locked.sequence,
                    **change_detail,
                )
    except ValidationError as error:
        _error_messages(request, error)
        return _procedure_context(engagement.pk)
    if is_approved:
        messages.success(request, _("عُدِّل الإجراء وأُعيد برنامج العمل إلى مسودة تنتظر إعادة الاعتماد."))
    else:
        messages.success(request, _("عُدِّل الإجراء."))
    return _procedure_context(engagement.pk)


@require_POST
@require_permission("engagement.create")
def procedure_remove(request, pk, procedure_pk):
    engagement = _modifiable_engagement(request, pk)
    get_object_or_404(WorkProgramProcedure, pk=procedure_pk, work_program__engagement=engagement, is_deleted=False)
    if _reject_terminal(request, engagement):
        return _procedure_context(engagement.pk)
    with transaction.atomic():
        engagement = _lock_engagement(engagement.pk, request.user)
        if _reject_terminal(request, engagement):
            return _procedure_context(engagement.pk)
        program = _lock_program(engagement)
        procedure = get_object_or_404(
            WorkProgramProcedure.objects.select_for_update(), pk=procedure_pk, work_program=program, is_deleted=False
        )
        if program.status == ProgramStatus.APPROVED:
            messages.error(request, _("لا يُحذف إجراء بعد الاعتماد؛ يُعدَّل توثيقاً بالسبب."))
            return _procedure_context(engagement.pk)
        if procedure.workpapers.filter(is_deleted=False).exists():
            # البرنامج قد يعود مسودة بعد تعديل لاحق للاعتماد (ع-05)؛ لا يُحذف إجراء نُفِّذت عليه أوراق عمل.
            messages.error(request, _("لا يُحذف إجراء مرتبط بأوراق عمل؛ يُعدَّل توثيقاً بالسبب."))
            return _procedure_context(engagement.pk)
        sequence = procedure.sequence
        procedure.delete(by=request.user)
        record(
            "work_program_updated",
            actor=request.user,
            ip=client_ip(request),
            object_type="WorkProgramProcedure",
            object_id=procedure.id,
            engagement_number=engagement.engagement_number,
            action="procedure_removed",
            sequence=sequence,
        )
    messages.success(request, _("حُذف الإجراء حذفاً منطقياً."))
    return _procedure_context(engagement.pk)


@require_POST
@require_permission("engagement.create")
def work_program_approve(request, pk):
    engagement = _modifiable_engagement(request, pk)
    get_object_or_404(WorkProgram, engagement=engagement)
    if _reject_terminal(request, engagement):
        return _procedure_context(engagement.pk)
    if role_code(request.user) != "head":
        messages.error(request, _("اعتماد برنامج العمل من صلاحية مدير القسم وحده."))
        return _procedure_context(engagement.pk)
    try:
        with transaction.atomic():
            engagement = _lock_engagement(engagement.pk, request.user)
            if _reject_terminal(request, engagement):
                return _procedure_context(engagement.pk)
            program = _lock_program(engagement)
            if engagement.created_by_id == request.user.id:
                messages.error(request, _("من أنشأ المهمة لا يعتمد برنامج عملها (فصل المهام)."))
                return _procedure_context(engagement.pk)
            if request.user.id in program.contributor_ids():
                # منشئ البرنامج وكاتب أي إجراء أو آخر من عدّله أو حذفه لا يعتمد عمله (ع-05، PRD 9.3).
                messages.error(request, _("من أعدّ برنامج العمل أو كتب أحد إجراءاته أو عدّله لا يعتمده (فصل المهام)."))
                return _procedure_context(engagement.pk)
            if program.status == ProgramStatus.APPROVED:
                messages.error(request, _("البرنامج معتمد مسبقاً."))
                return _procedure_context(engagement.pk)
            program.status = ProgramStatus.APPROVED
            program.approved_by = request.user
            program.approved_at = timezone.now()
            program.save()
            record(
                "work_program_approved",
                actor=request.user,
                ip=client_ip(request),
                object_type="WorkProgram",
                object_id=program.id,
                engagement_number=engagement.engagement_number,
                approved_at=program.approved_at.isoformat(),
            )
    except ValidationError as error:
        _error_messages(request, error)
        return _procedure_context(engagement.pk)
    messages.success(request, _("اعتُمد برنامج العمل بالتاريخ والوقت ومعرّف المعتمد."))
    return _procedure_context(engagement.pk)


def _csv_safe(value):
    """يحيد الخلايا التي تبدأ بعلامات صيغ جداول البيانات قبل كتابتها في ملفات التصدير."""
    text = str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def _archive_safe_name(filename):
    """يقتصر اسم مدخل الأرشيف على الاسم الأساسي دون مسارات أو محارف خطر."""
    name = str(filename).replace("\\", "/").rsplit("/", 1)[-1].strip()
    if name in {"", ".", ".."}:
        return "ملف"
    return name


def _write_bundle_archive(archive, workpapers):
    metadata = StringIO()
    writer = csv.writer(metadata)
    writer.writerow(
        [
            str(_lazy("ورقة العمل")),
            str(_lazy("الإجراء")),
            str(_lazy("الحالة")),
            str(_lazy("الدليل")),
            str(_lazy("البصمة SHA-256")),
            str(_lazy("الحجم بالبايت")),
        ]
    )
    for workpaper in workpapers:
        for evidence in workpaper.evidence_files.filter(is_deleted=False).order_by("uploaded_at"):
            writer.writerow(
                [
                    _csv_safe(workpaper.title_ar),
                    _csv_safe(workpaper.procedure.description),
                    _csv_safe(workpaper.get_status_display()),
                    _csv_safe(evidence.original_filename),
                    evidence.sha256,
                    evidence.size_bytes,
                ]
            )
            folder = f"{workpaper.pk}/{evidence.pk}-{_archive_safe_name(evidence.original_filename)}"
            with evidence.file.open("rb") as stored:
                with archive.open(folder, "w") as target:
                    for chunk in stored.chunks():
                        target.write(chunk)
    archive.writestr("index.csv", metadata.getvalue().encode("utf-8-sig"))


@require_permission("engagement.export_bundle")
def engagement_bundle(request, pk):
    engagement = get_object_or_404(Engagement, pk=pk, is_deleted=False)
    full_bundle = request.user.has_permission("engagement.bundle_full")
    workpapers = engagement_workpapers(request.user, engagement).order_by("created_at")
    if (
        not full_bundle
        and not workpapers.exists()
        and Workpaper.objects.filter(procedure__work_program__engagement=engagement, is_deleted=False).exists()
    ):
        raise PermissionDenied
    tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as archive:
            _write_bundle_archive(archive, workpapers)
    except Exception:
        tmp.close()
        with contextlib.suppress(OSError):
            os.unlink(tmp.name)
        raise
    tmp.close()
    try:
        # الحدث قبل تسليم الملف: إن فشلت كتابته لا يُسلَّم الأرشيف (فشل مغلق، ع-01).
        record(
            "engagement_bundle_exported",
            actor=request.user,
            ip=client_ip(request),
            object_type="Engagement",
            object_id=engagement.id,
            engagement_number=engagement.engagement_number,
            workpaper_count=workpapers.count(),
        )
        archive_handle = open(tmp.name, "rb")
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp.name)
    filename = f"engagement-{engagement.engagement_number}.zip"
    return FileResponse(archive_handle, as_attachment=True, filename=filename)
