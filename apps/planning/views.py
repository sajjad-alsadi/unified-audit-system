import uuid

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_POST

from apps.core.editor import render_editor, saved
from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.notifications import service as notification_service
from apps.core.export import xlsx_response
from apps.core.pagination import paginate
from apps.core.sorting import apply_sort
from apps.engagements.access import role_code
from apps.planning.forms import (
    AnnualPlanForm,
    DecisionRecordForm,
    PlanItemChangeForm,
    PlanItemForm,
)
from apps.planning.models import (
    AnnualPlan,
    ChangeType,
    PlanItem,
    PlanItemChange,
    Quarter,
)

PLAN_TRACKED_FIELDS = ("year", "title_ar", "title_en")
ITEM_TRACKED_FIELDS = (
    "sequence",
    "activity_name",
    "quarter",
    "linked_entity_id",
    "concerned_departments",
    "core_processes",
    "deliverables",
    "audit_type",
    "audit_method",
    "mandatory_reference_id",
    "planned_hours",
    "objective",
)
CHANGE_SNAPSHOT_FIELDS = ITEM_TRACKED_FIELDS + ("is_deleted",)


def _snapshot_dict(getter):
    snapshot = {}
    for field in CHANGE_SNAPSHOT_FIELDS:
        value = getter(field)
        if isinstance(value, uuid.UUID):
            value = str(value)
        elif hasattr(value, "isoformat"):
            value = value.isoformat()
        snapshot[field] = value
    return snapshot


def _item_snapshot(item):
    return _snapshot_dict(lambda field: getattr(item, field))


def _row_snapshot(row):
    return _snapshot_dict(lambda field: row.get(field))


def _detect_change_type(updated, before):
    if updated.sequence != before["sequence"]:
        return ChangeType.PRIORITY_REORDER
    if updated.quarter != before["quarter"]:
        return ChangeType.RESCHEDULE
    return ChangeType.CONTENT_EDIT


def _create_item_change(*, plan, item, change_type, change_form, snapshot_before, snapshot_after, actor, ip):
    change = PlanItemChange.objects.create(
        annual_plan=plan,
        plan_item=item,
        change_type=change_type,
        reason=change_form.cleaned_data["change_reason"],
        discussion_ref=change_form.cleaned_data.get("discussion_ref", ""),
        snapshot_before=snapshot_before,
        snapshot_after=snapshot_after,
        changed_by=actor,
    )
    event = record(
        "plan_change_logged",
        actor=actor,
        ip=ip,
        object_type="PlanItemChange",
        object_id=change.id,
        year=plan.year,
        change_type=change_type,
        plan_item_id=str(item.id),
        reason=change.reason,
        discussion_ref=change.discussion_ref,
    )
    notification_service.notify_plan_changed(plan, actor=actor, audit_event=event)
    return change


def _item_view_context(plan):
    items = list(plan.items.filter(is_deleted=False).select_related("linked_entity", "mandatory_reference"))
    by_quarter = {quarter: [] for quarter, _ in Quarter.choices}
    for item in items:
        by_quarter.setdefault(item.quarter, []).append(item)
    total_hours = sum(item.planned_hours or 0 for item in items)
    quarter_groups = [
        {
            "value": quarter,
            "label": label,
            "items": by_quarter.get(quarter, []),
            "hours": sum(item.planned_hours or 0 for item in by_quarter.get(quarter, [])),
        }
        for quarter, label in Quarter.choices
    ]
    return {
        "plan": plan,
        "quarter_groups": quarter_groups,
        "total_hours": total_hours,
        "items_count": len(items),
    }


def _lock_plan(pk):
    """يقفل صف الخطة داخل المعاملة الجارية لإعادة فحص حالتها قبل التغيير (ع-01، PRD D4)."""
    return get_object_or_404(AnnualPlan.objects.select_for_update(), pk=pk, is_deleted=False)


CONCURRENT_CHANGE_MESSAGE = _lazy("تغيّرت الخطة أو البند أثناء التعديل؛ أعد المحاولة.")


def _plan_changed_under_lock(request, plan, *, needs_change_record):
    """يعيد فحص حالة الخطة على الصف المقفل: المؤرشفة ترفض، وتغيّر الحاجة لسجل التعديل يستوجب إعادة المحاولة."""
    if _reject_archived(request, plan):
        return True
    if (plan.status != "draft") != needs_change_record:
        messages.error(request, CONCURRENT_CHANGE_MESSAGE)
        return True
    return False


def _plan_contributor_ids(plan):
    """من أعدّ الخطة أو حرّرها أو كتب بنداً فيها أو عدّله (ومنها البنود المحذوفة منطقياً)."""
    ids = {plan.created_by_id, plan.updated_by_id}
    for created_by_id, updated_by_id in plan.items.values_list("created_by_id", "updated_by_id"):
        ids.update((created_by_id, updated_by_id))
    ids.discard(None)
    return ids


def _reject_archived(request, plan):
    if plan.status == "archived":
        messages.error(request, _("الخطة مؤرشفة ولا تقبل أي تعديل."))
        return True
    return False


PLAN_SORTS = {
    "year": "year",
    "title": "title_ar",
    "status": "status",
    "internal": "internal_approved_at",
    "external": "external_decision_date",
}


@require_permission("plan.view")
def plan_list(request):
    plans = AnnualPlan.objects.filter(is_deleted=False)
    plans = apply_sort(request, plans, PLAN_SORTS, ("-year",))
    page, querystring = paginate(request, plans)
    return render(request, "planning/plan_list.html", {"page_obj": page, "querystring": querystring})


@require_permission("plan.view")
def plan_export(request):
    plans = apply_sort(request, AnnualPlan.objects.filter(is_deleted=False), PLAN_SORTS, ("-year",))
    prefer_english = (get_language() or "").startswith("en")

    def _title(plan):
        if prefer_english and plan.title_en:
            return plan.title_en
        return plan.title_ar

    rows = [
        [
            plan.year,
            _title(plan),
            plan.get_status_display(),
            plan.internal_approved_at.date().isoformat() if plan.internal_approved_at else "—",
            plan.external_decision_date.isoformat() if plan.external_decision_date else "—",
        ]
        for plan in plans
    ]
    return xlsx_response(
        request,
        audit_event="plan_exported",
        sheet_title=_("الخطط السنوية للتدقيق"),
        headers=[_("السنة"), _("العنوان"), _("الحالة"), _("اعتماد داخلي"), _("قرار الإدارة العليا")],
        rows=rows,
        filename_prefix="annual-plans",
    )


@require_permission("plan.view")
def plan_detail(request, pk):
    plan = get_object_or_404(AnnualPlan, pk=pk, is_deleted=False)
    context = _item_view_context(plan)
    context["is_head"] = role_code(request.user) == "head"
    context["can_approve_internally"] = context["is_head"] and request.user.id not in _plan_contributor_ids(plan)
    context["can_manage"] = request.user.has_permission("plan.manage")
    context["decision_form"] = DecisionRecordForm()
    context["changes"] = plan.item_changes.select_related("plan_item", "changed_by")
    return render(request, "planning/plan_detail.html", context)


@require_permission("plan.manage")
def plan_create(request):
    form = AnnualPlanForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        plan = form.save(commit=False)
        plan.created_by = request.user
        plan.updated_by = request.user
        with transaction.atomic():
            plan.save()
            record(
                "annual_plan_created",
                actor=request.user,
                ip=client_ip(request),
                object_type="AnnualPlan",
                object_id=plan.id,
                year=plan.year,
                title_ar=plan.title_ar,
            )
        messages.success(request, _("أُنشئت الخطة السنوية كمسودة."))
        return saved(request, redirect("planning:plan_detail", plan.pk))
    return render_editor(request, "planning/plan_form.html", {"form": form})


@require_permission("plan.manage")
def plan_edit(request, pk):
    plan = get_object_or_404(AnnualPlan, pk=pk, is_deleted=False)
    if plan.status != "draft":
        messages.error(request, _("بيانات الخطة المعتمدة لا تُحرَّر؛ تعديل بنودها يتم عبر سجل تعديلات الملحق التشغيلي."))
        return redirect("planning:plan_detail", plan.pk)
    form = AnnualPlanForm(request.POST or None, instance=plan)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            updated = _lock_plan(plan.pk)
            if updated.status != "draft":
                messages.error(request, _("بيانات الخطة المعتمدة لا تُحرَّر؛ تعديل بنودها يتم عبر سجل تعديلات الملحق التشغيلي."))
                return redirect("planning:plan_detail", updated.pk)
            before = {field: getattr(updated, field) for field in PLAN_TRACKED_FIELDS}
            for field in form.fields:
                setattr(updated, field, form.cleaned_data[field])
            updated.updated_by = request.user
            updated.save()
            changed = [field for field in PLAN_TRACKED_FIELDS if getattr(updated, field) != before[field]]
            record(
                "annual_plan_updated",
                actor=request.user,
                ip=client_ip(request),
                object_type="AnnualPlan",
                object_id=updated.id,
                year=updated.year,
                changed_fields=changed,
            )
        messages.success(request, _("حُدِّثت بيانات الخطة."))
        return saved(request, redirect("planning:plan_detail", updated.pk))
    return render_editor(request, "planning/plan_form.html", {"form": form, "plan": plan})


@require_POST
@require_permission("plan.manage")
def plan_internal_approve(request, pk):
    plan = get_object_or_404(AnnualPlan, pk=pk, is_deleted=False)
    if role_code(request.user) != "head":
        messages.error(request, _("الاعتماد الداخلي للخطة من صلاحية مدير القسم ومعاونه وحدهما (فصل المهام)."))
        return redirect("planning:plan_detail", plan.pk)
    try:
        with transaction.atomic():
            plan = _lock_plan(plan.pk)
            if plan.status != "draft":
                messages.error(request, _("الخطة معتمدة داخلياً مسبقاً."))
                return redirect("planning:plan_detail", plan.pk)
            if not plan.items.filter(is_deleted=False).exists():
                messages.error(request, _("لا يمكن اعتماد خطة بلا بنود أنشطة."))
                return redirect("planning:plan_detail", plan.pk)
            if request.user.id in _plan_contributor_ids(plan):
                # لا يعتمد أحد عمله (PRD 9.3): منشئ الخطة وآخر من حرّرها وكاتب أي بند أو آخر من عدّله.
                messages.error(request, _("من أعدّ الخطة أو كتب أحد بنودها أو عدّله لا يعتمدها داخلياً (فصل المهام)."))
                return redirect("planning:plan_detail", plan.pk)
            plan.status = "internally_approved"
            plan.internal_approved_at = timezone.now()
            plan.internal_approved_by = request.user
            plan.updated_by = request.user
            plan.save()
            event = record(
                "annual_plan_internally_approved",
                actor=request.user,
                ip=client_ip(request),
                object_type="AnnualPlan",
                object_id=plan.id,
                year=plan.year,
                approved_at=plan.internal_approved_at.isoformat(),
            )
            notification_service.notify_plan_approved(plan, actor=request.user, audit_event=event)
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return redirect("planning:plan_detail", plan.pk)
    messages.success(request, _("أُعتمدت الخطة داخلياً؛ يُسجَّل قرار الإدارة العليا لتصبح فعّالة."))
    return redirect("planning:plan_detail", plan.pk)


@require_POST
@require_permission("plan.manage")
def plan_record_decision(request, pk):
    plan = get_object_or_404(AnnualPlan, pk=pk, is_deleted=False)
    if role_code(request.user) != "head":
        messages.error(request, _("تسجيل قرار الإدارة العليا من صلاحية مدير القسم ومعاونه وحدهما (فصل المهام)."))
        return redirect("planning:plan_detail", plan.pk)
    if plan.status != "internally_approved":
        messages.error(request, _("يُسجَّل القرار لخطة معتمدة داخلياً فقط."))
        return redirect("planning:plan_detail", plan.pk)
    form = DecisionRecordForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("تاريخ القرار ومرجعه إلزاميان لتصبح الخطة فعّالة."))
        return redirect("planning:plan_detail", plan.pk)
    try:
        with transaction.atomic():
            plan = _lock_plan(plan.pk)
            if plan.status != "internally_approved":
                messages.error(request, _("يُسجَّل القرار لخطة معتمدة داخلياً فقط."))
                return redirect("planning:plan_detail", plan.pk)
            plan.external_decision_date = form.cleaned_data["external_decision_date"]
            plan.external_decision_ref = form.cleaned_data["external_decision_ref"].strip()
            plan.external_decision_recorded_by = request.user
            plan.external_decision_recorded_at = timezone.now()
            plan.status = "effective"
            plan.updated_by = request.user
            plan.save()
            for old_plan in AnnualPlan.objects.select_for_update().filter(status="effective").exclude(pk=plan.pk):
                old_plan.status = "archived"
                old_plan.save()
                record(
                    "annual_plan_archived",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="AnnualPlan",
                    object_id=old_plan.id,
                    year=old_plan.year,
                )
            event = record(
                "annual_plan_decision_recorded",
                actor=request.user,
                ip=client_ip(request),
                object_type="AnnualPlan",
                object_id=plan.id,
                year=plan.year,
                decision_date=str(plan.external_decision_date),
                decision_ref=plan.external_decision_ref,
            )
            notification_service.notify_plan_approved(plan, actor=request.user, audit_event=event)
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return redirect("planning:plan_detail", plan.pk)
    messages.success(request, _("صارت الخطة فعّالة بعد تسجيل قرار الإدارة العليا."))
    return redirect("planning:plan_detail", plan.pk)


@require_permission("plan.manage")
def item_create(request, plan_pk):
    plan = get_object_or_404(AnnualPlan, pk=plan_pk, is_deleted=False)
    if _reject_archived(request, plan):
        return redirect("planning:plan_detail", plan.pk)
    needs_change_record = plan.status != "draft"
    form = PlanItemForm(request.POST or None)
    change_form = PlanItemChangeForm(request.POST or None, prefix="change") if needs_change_record else None
    if request.method == "POST" and form.is_valid() and (change_form is None or change_form.is_valid()):
        item = form.save(commit=False)
        item.annual_plan = plan
        item.created_by = request.user
        item.updated_by = request.user
        try:
            with transaction.atomic():
                plan = _lock_plan(plan.pk)
                if _plan_changed_under_lock(request, plan, needs_change_record=needs_change_record):
                    return redirect("planning:plan_detail", plan.pk)
                item.annual_plan = plan
                item.save()
                if change_form:
                    _create_item_change(
                        plan=plan,
                        item=item,
                        change_type=ChangeType.ADDITION,
                        change_form=change_form,
                        snapshot_before={},
                        snapshot_after=_item_snapshot(item),
                        actor=request.user,
                        ip=client_ip(request),
                    )
                record(
                    "plan_item_created",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="PlanItem",
                    object_id=item.id,
                    year=plan.year,
                    sequence=item.sequence,
                    quarter=item.quarter,
                    entity_code=item.linked_entity.code,
                )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, _("أُضيف بند النشاط إلى الخطة."))
            return saved(request, redirect("planning:plan_detail", plan.pk))
    return render_editor(
        request,
        "planning/item_form.html",
        {"form": form, "plan": plan, "change_form": change_form},
    )


@require_permission("plan.manage")
def item_edit(request, plan_pk, pk):
    plan = get_object_or_404(AnnualPlan, pk=plan_pk, is_deleted=False)
    item = get_object_or_404(PlanItem, pk=pk, annual_plan=plan, is_deleted=False)
    if _reject_archived(request, plan):
        return redirect("planning:plan_detail", plan.pk)
    needs_change_record = plan.status != "draft"
    form = PlanItemForm(request.POST or None, instance=item)
    change_form = PlanItemChangeForm(prefix="change") if needs_change_record else None
    if request.method == "POST" and form.is_valid():
        before = PlanItem.objects.filter(pk=item.pk).values(*ITEM_TRACKED_FIELDS).first() or {}
        updated = form.save(commit=False)
        updated.updated_by = request.user
        if needs_change_record:
            change_form = PlanItemChangeForm(
                request.POST,
                prefix="change",
                prospective_type=_detect_change_type(updated, before),
            )
            if not change_form.is_valid():
                return render_editor(
                    request,
                    "planning/item_form.html",
                    {"form": form, "plan": plan, "item": item, "change_form": change_form},
                )
        try:
            with transaction.atomic():
                plan = _lock_plan(plan.pk)
                if _plan_changed_under_lock(request, plan, needs_change_record=needs_change_record):
                    return redirect("planning:plan_detail", plan.pk)
                current = PlanItem.objects.select_for_update().filter(pk=item.pk, is_deleted=False).values(*ITEM_TRACKED_FIELDS).first()
                if current != before:
                    messages.error(request, CONCURRENT_CHANGE_MESSAGE)
                    return redirect("planning:plan_detail", plan.pk)
                updated.save()
                if change_form:
                    _create_item_change(
                        plan=plan,
                        item=updated,
                        change_type=_detect_change_type(updated, before),
                        change_form=change_form,
                        snapshot_before=_row_snapshot(before),
                        snapshot_after=_item_snapshot(updated),
                        actor=request.user,
                        ip=client_ip(request),
                    )
                changed = [field for field in ITEM_TRACKED_FIELDS if getattr(updated, field) != before[field]]
                record(
                    "plan_item_updated",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="PlanItem",
                    object_id=updated.id,
                    year=plan.year,
                    sequence=updated.sequence,
                    changed_fields=changed,
                )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, _("حُدِّث بند النشاط."))
            return saved(request, redirect("planning:plan_detail", plan.pk))
    return render_editor(
        request,
        "planning/item_form.html",
        {"form": form, "plan": plan, "item": item, "change_form": change_form},
    )


@require_POST
@require_permission("plan.manage")
def item_delete(request, plan_pk, pk):
    plan = get_object_or_404(AnnualPlan, pk=plan_pk, is_deleted=False)
    item = get_object_or_404(PlanItem, pk=pk, annual_plan=plan, is_deleted=False)
    if _reject_archived(request, plan):
        return redirect("planning:plan_detail", plan.pk)
    change_form = None
    if plan.status != "draft":
        change_form = PlanItemChangeForm(request.POST, prefix="change", prospective_type=ChangeType.DELETION)
        if not change_form.is_valid():
            errors = "; ".join(message for messages_list in change_form.errors.values() for message in messages_list)
            messages.error(request, errors)
            return redirect("planning:plan_detail", plan.pk)
    before_snapshot = _item_snapshot(item)
    needs_change_record = change_form is not None
    try:
        with transaction.atomic():
            plan = _lock_plan(plan.pk)
            if _plan_changed_under_lock(request, plan, needs_change_record=needs_change_record):
                return redirect("planning:plan_detail", plan.pk)
            item = get_object_or_404(PlanItem.objects.select_for_update(), pk=item.pk, annual_plan=plan, is_deleted=False)
            before_snapshot = _item_snapshot(item)
            item.delete()
            if change_form:
                _create_item_change(
                    plan=plan,
                    item=item,
                    change_type=ChangeType.DELETION,
                    change_form=change_form,
                    snapshot_before=before_snapshot,
                    snapshot_after=dict(before_snapshot, is_deleted=True),
                    actor=request.user,
                    ip=client_ip(request),
                )
            record(
                "plan_item_deleted",
                actor=request.user,
                ip=client_ip(request),
                object_type="PlanItem",
                object_id=item.id,
                year=plan.year,
                sequence=item.sequence,
                activity_name=item.activity_name,
            )
    except ValidationError:
        record(
            "plan_item_delete_blocked",
            actor=request.user,
            ip=client_ip(request),
            object_type="PlanItem",
            object_id=item.id,
            year=plan.year,
            sequence=item.sequence,
        )
        messages.error(request, _("لا يمكن حذف بند الخطة لأنه مرتبط بمهمة تدقيق غير ملغاة."))
        return redirect("planning:plan_detail", plan.pk)
    messages.success(request, _("أُزيل بند النشاط إزالة منطقية وسيظهر في سجل تعديلات الملحق."))
    return redirect("planning:plan_detail", plan.pk)
