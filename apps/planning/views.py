from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.planning.forms import AnnualPlanForm
from apps.planning.forms import DecisionRecordForm
from apps.planning.forms import PlanItemForm
from apps.planning.models import AnnualPlan
from apps.planning.models import PlanItem
from apps.planning.models import Quarter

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


@require_permission("plan.view")
def plan_list(request):
    plans = AnnualPlan.objects.filter(is_deleted=False)
    return render(request, "planning/plan_list.html", {"plans": plans})


@require_permission("plan.view")
def plan_detail(request, pk):
    plan = get_object_or_404(AnnualPlan, pk=pk, is_deleted=False)
    context = _item_view_context(plan)
    context["is_head"] = request.user.role.code == "head"
    context["can_manage"] = request.user.has_permission("plan.manage")
    context["decision_form"] = DecisionRecordForm()
    return render(request, "planning/plan_detail.html", context)


@require_permission("plan.manage")
def plan_create(request):
    form = AnnualPlanForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        plan = form.save(commit=False)
        plan.created_by = request.user
        plan.updated_by = request.user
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
        return redirect("planning:plan_detail", plan.pk)
    return render(request, "planning/plan_form.html", {"form": form})


@require_permission("plan.manage")
def plan_edit(request, pk):
    plan = get_object_or_404(AnnualPlan, pk=pk, is_deleted=False)
    if plan.status != "draft":
        messages.error(request, _("بيانات الخطة المعتمدة لا تُحرَّر؛ التعديل عبر سجل تعديلات الملحق التشغيلي."))
        return redirect("planning:plan_detail", plan.pk)
    form = AnnualPlanForm(request.POST or None, instance=plan)
    if request.method == "POST" and form.is_valid():
        before = AnnualPlan.objects.filter(pk=plan.pk).values(*PLAN_TRACKED_FIELDS).first() or {}
        updated = form.save(commit=False)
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
        return redirect("planning:plan_detail", updated.pk)
    return render(request, "planning/plan_form.html", {"form": form, "plan": plan})


@require_POST
@require_permission("plan.manage")
def plan_internal_approve(request, pk):
    plan = get_object_or_404(AnnualPlan, pk=pk, is_deleted=False)
    if request.user.role.code != "head":
        messages.error(request, _("الاعتماد الداخلي للخطة من صلاحية مدير القسم ومعاونه وحدهم (فصل المهام)."))
        return redirect("planning:plan_detail", plan.pk)
    if plan.status != "draft":
        messages.error(request, _("الخطة معتمدة داخلياً مسبقاً."))
        return redirect("planning:plan_detail", plan.pk)
    if not plan.items.filter(is_deleted=False).exists():
        messages.error(request, _("لا يمكن اعتماد خطة بلا بنود أنشطة."))
        return redirect("planning:plan_detail", plan.pk)
    plan.status = "internally_approved"
    plan.internal_approved_at = timezone.now()
    plan.internal_approved_by = request.user
    plan.updated_by = request.user
    try:
        plan.save()
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return redirect("planning:plan_detail", plan.pk)
    record(
        "annual_plan_internally_approved",
        actor=request.user,
        ip=client_ip(request),
        object_type="AnnualPlan",
        object_id=plan.id,
        year=plan.year,
        approved_at=plan.internal_approved_at.isoformat(),
    )
    messages.success(request, _("أُعتمدت الخطة داخلياً؛ يُسجَّل قرار الإدارة العليا لتصبح فعّالة."))
    return redirect("planning:plan_detail", plan.pk)


@require_POST
@require_permission("plan.manage")
def plan_record_decision(request, pk):
    plan = get_object_or_404(AnnualPlan, pk=pk, is_deleted=False)
    if request.user.role.code != "head":
        messages.error(request, _("تسجيل قرار الإدارة العليا من صلاحية مدير القسم ومعاونه وحدهم (فصل المهام)."))
        return redirect("planning:plan_detail", plan.pk)
    if plan.status != "internally_approved":
        messages.error(request, _("يُسجَّل القرار لخطة معتمدة داخلياً فقط."))
        return redirect("planning:plan_detail", plan.pk)
    form = DecisionRecordForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("تاريخ القرار ومرجعه إلزاميان لتصبح الخطة فعّالة."))
        return redirect("planning:plan_detail", plan.pk)
    plan.external_decision_date = form.cleaned_data["external_decision_date"]
    plan.external_decision_ref = form.cleaned_data["external_decision_ref"].strip()
    plan.external_decision_recorded_by = request.user
    plan.external_decision_recorded_at = timezone.now()
    plan.status = "effective"
    plan.updated_by = request.user
    try:
        plan.save()
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return redirect("planning:plan_detail", plan.pk)
    for old_plan in AnnualPlan.objects.filter(status="effective").exclude(pk=plan.pk):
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
    record(
        "annual_plan_decision_recorded",
        actor=request.user,
        ip=client_ip(request),
        object_type="AnnualPlan",
        object_id=plan.id,
        year=plan.year,
        decision_date=str(plan.external_decision_date),
        decision_ref=plan.external_decision_ref,
    )
    messages.success(request, _("صارت الخطة فعّالة بعد تسجيل قرار الإدارة العليا."))
    return redirect("planning:plan_detail", plan.pk)


def _reject_direct_item_edit(request, plan):
    if plan.status == "draft":
        return False
    messages.error(
        request,
        _("الخطة معتمدة؛ كل تعديل يمرّ عبر سجل تعديلات الملحق التشغيلي بسبب مُسجَّل."),
    )
    return True


@require_permission("plan.manage")
def item_create(request, plan_pk):
    plan = get_object_or_404(AnnualPlan, pk=plan_pk, is_deleted=False)
    if _reject_direct_item_edit(request, plan):
        return redirect("planning:plan_detail", plan.pk)
    form = PlanItemForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.annual_plan = plan
        item.created_by = request.user
        item.updated_by = request.user
        try:
            item.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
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
            messages.success(request, _("أُضيف بند النشاط إلى الخطة."))
            return redirect("planning:plan_detail", plan.pk)
    return render(request, "planning/item_form.html", {"form": form, "plan": plan})


@require_permission("plan.manage")
def item_edit(request, plan_pk, pk):
    plan = get_object_or_404(AnnualPlan, pk=plan_pk, is_deleted=False)
    item = get_object_or_404(PlanItem, pk=pk, annual_plan=plan, is_deleted=False)
    if _reject_direct_item_edit(request, plan):
        return redirect("planning:plan_detail", plan.pk)
    form = PlanItemForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        before = PlanItem.objects.filter(pk=item.pk).values(*ITEM_TRACKED_FIELDS).first() or {}
        updated = form.save(commit=False)
        updated.updated_by = request.user
        try:
            updated.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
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
            messages.success(request, _("حُدِّث بند النشاط."))
            return redirect("planning:plan_detail", plan.pk)
    return render(request, "planning/item_form.html", {"form": form, "plan": plan, "item": item})


@require_POST
@require_permission("plan.manage")
def item_delete(request, plan_pk, pk):
    plan = get_object_or_404(AnnualPlan, pk=plan_pk, is_deleted=False)
    item = get_object_or_404(PlanItem, pk=pk, annual_plan=plan, is_deleted=False)
    if _reject_direct_item_edit(request, plan):
        return redirect("planning:plan_detail", plan.pk)
    item.delete()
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
    messages.success(request, _("أُزيل بند النشاط إزالة منطقية؛ وسيظهر في سجل تعديلات الملحق."))
    return redirect("planning:plan_detail", plan.pk)
