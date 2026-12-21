from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core.editor import render_editor, saved
from apps.core.htmx import is_partial_request
from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.core.export import xlsx_response
from apps.core.pagination import paginate
from apps.universe.forms import AuditableEntityForm, RiskAssessmentForm
from apps.universe.models import (
    AuditableEntity,
    AuditPriority,
    EntityType,
    RiskAppetite,
    RiskAssessment,
    RiskLevel,
)
from apps.universe.priority import resolve_priority

CODE_RETRIES = 3
TRACKED_FIELDS = ("name_ar", "name_en", "entity_type", "parent_id", "description", "last_audit_date")


def _lock_entity(pk):
    """يقفل صف الكيان داخل المعاملة الجارية قبل تغييره (ع-01، PRD D4)."""
    return get_object_or_404(AuditableEntity.objects.select_for_update(), pk=pk, is_deleted=False)


def _code_key(entity):
    parts = entity.code.split("-")
    if len(parts) == 2 and parts[1].isdigit():
        return (0, int(parts[1]))
    return (1, entity.code)


def _tree_rows(entities):
    visible = {entity.id for entity in entities}
    by_parent = {}
    for entity in entities:
        parent_id = entity.parent_id if entity.parent_id in visible else None
        by_parent.setdefault(parent_id, []).append(entity)
    for group in by_parent.values():
        group.sort(key=_code_key)
    rows = []

    def walk(parent_id, depth):
        for entity in by_parent.get(parent_id, []):
            rows.append((entity, depth))
            walk(entity.id, depth + 1)

    walk(None, 0)
    return rows


def _visible_entities(request):
    entities = AuditableEntity.objects.filter(is_deleted=False).select_related("parent")
    entity_type = request.GET.get("type", "")
    query = request.GET.get("q", "").strip()
    if entity_type:
        entities = entities.filter(entity_type=entity_type)
    if query:
        from django.db.models import Q

        entities = entities.filter(
            Q(name_ar__icontains=query) | Q(name_en__icontains=query) | Q(code__icontains=query)
        )
    return entities


@require_permission("universe.view")
def entity_list(request):
    entities = _visible_entities(request)
    page_obj, querystring = paginate(request, entities)
    context = {
        "rows": _tree_rows(list(page_obj.object_list)),
        "page_obj": page_obj,
        "querystring": querystring,
        "entity_type_choices": EntityType.choices,
        "selected_type": request.GET.get("type", ""),
        "query": request.GET.get("q", "").strip(),
    }
    if is_partial_request(request):
        return render(request, "universe/_entity_results.html", context)
    return render(request, "universe/entity_list.html", context)


@require_permission("universe.view")
def entity_detail(request, pk):
    entity = get_object_or_404(AuditableEntity, pk=pk, is_deleted=False)
    assessments = entity.risk_assessments.prefetch_related("factors")
    return render(
        request,
        "universe/entity_detail.html",
        {"entity": entity, "assessments": assessments},
    )


@require_permission("universe.manage")
def assessment_create(request, entity_pk):
    entity = get_object_or_404(AuditableEntity, pk=entity_pk, is_deleted=False)
    form = RiskAssessmentForm(request.POST or None)
    preview = None
    if request.method == "POST":
        impact = request.POST.get("impact")
        likelihood = request.POST.get("likelihood")
        if impact and likelihood:
            try:
                result = resolve_priority(impact, likelihood)
            except ValueError:
                result = None
            if result is not None and not result.defined:
                preview = {
                    "level": RiskLevel(result.proposed_level).label,
                    "priority": AuditPriority(result.proposed_priority).label,
                    "appetite": RiskAppetite(result.proposed_appetite).label,
                }
        if form.is_valid():
            with transaction.atomic():
                entity = _lock_entity(entity.pk)
                assessment = form.save(commit=False)
                assessment.entity = entity
                assessment.created_by = request.user
                assessment.save()
                form.save_m2m()
                record(
                    "risk_assessment_created",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="RiskAssessment",
                    object_id=assessment.id,
                    entity_code=entity.code,
                    impact=assessment.impact,
                    likelihood=assessment.likelihood,
                    matrix_defined=assessment.matrix_defined,
                    level=assessment.inherent_risk_level or assessment.proposed_level,
                )
            messages.success(request, _("حُفظ تقييم المخاطر كنسخة تاريخية جديدة."))
            return saved(request, redirect("universe:entity_detail", entity.pk))
    return render_editor(
        request,
        "universe/assessment_form.html",
        {"form": form, "entity": entity, "preview": preview},
    )


@require_POST
@require_permission("universe.manage")
def assessment_approve(request, entity_pk, assessment_pk):
    entity = get_object_or_404(AuditableEntity, pk=entity_pk, is_deleted=False)
    get_object_or_404(RiskAssessment, pk=assessment_pk, entity=entity)
    with transaction.atomic():
        assessment = get_object_or_404(RiskAssessment.objects.select_for_update(), pk=assessment_pk, entity=entity)
        if assessment.matrix_defined:
            messages.error(request, _("التقييمات المعرَّفة في المصفوفة تصير حالية فور الحفظ دون اعتماد."))
            return redirect("universe:entity_detail", entity.pk)
        if assessment.approved_at is not None:
            messages.error(request, _("التقييم معتمد مسبقاً."))
            return redirect("universe:entity_detail", entity.pk)
        if assessment.created_by_id == request.user.id:
            messages.error(request, _("لا يمكن اعتماد تقييم أعددته بنفسك (فصل المهام)."))
            return redirect("universe:entity_detail", entity.pk)
        assessment.approve(request.user)
        record(
            "risk_assessment_override_approved",
            actor=request.user,
            ip=client_ip(request),
            object_type="RiskAssessment",
            object_id=assessment.id,
            entity_code=entity.code,
            level=assessment.proposed_level,
            override_reason=assessment.override_reason,
        )
    messages.success(request, _("أُعتمد التقييم وصار التقييم الحالي للكيان."))
    return redirect("universe:entity_detail", entity.pk)


@require_permission("universe.manage")
def entity_create(request):
    form = AuditableEntityForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        entity = form.save(commit=False)
        entity.created_by = request.user
        entity.updated_by = request.user
        for attempt in range(CODE_RETRIES):
            try:
                with transaction.atomic():
                    entity.save()
                    record(
                        "entity_created",
                        actor=request.user,
                        ip=client_ip(request),
                        object_type="AuditableEntity",
                        object_id=entity.id,
                        code=entity.code,
                        entity_type=entity.entity_type,
                    )
                break
            except IntegrityError:
                # ن-29: إنشاء متزامن أخذ الرمز نفسه؛ يُعاد توليد الرمز بدل خطأ 500.
                entity.code = ""
                entity._state.adding = True
                if attempt == CODE_RETRIES - 1:
                    form.add_error(None, _("تم إنشاء كيان آخر في اللحظة ذاتها؛ أعد المحاولة."))
                    return render_editor(request, "universe/entity_form.html", {"form": form})
        messages.success(request, _("أُنشئ الكيان برمز %(code)s.") % {"code": entity.code})
        return saved(request, redirect("universe:entity_detail", entity.pk))
    return render_editor(request, "universe/entity_form.html", {"form": form})


@require_permission("universe.manage")
def entity_edit(request, pk):
    entity = get_object_or_404(AuditableEntity, pk=pk, is_deleted=False)
    form = AuditableEntityForm(request.POST or None, instance=entity)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            updated = _lock_entity(entity.pk)
            before = {field: getattr(updated, field) for field in TRACKED_FIELDS}
            for field in form.fields:
                setattr(updated, field, form.cleaned_data[field])
            updated.updated_by = request.user
            updated.save()
            changed = [field for field in TRACKED_FIELDS if getattr(updated, field) != before[field]]
            record(
                "entity_updated",
                actor=request.user,
                ip=client_ip(request),
                object_type="AuditableEntity",
                object_id=updated.id,
                code=updated.code,
                changed_fields=changed,
            )
        messages.success(request, _("حُدِّث الكيان."))
        return saved(request, redirect("universe:entity_detail", updated.pk))
    return render_editor(request, "universe/entity_form.html", {"form": form, "entity": entity})


def _has_open_engagements(entity):
    from apps.engagements.access import NON_TERMINAL_STATUSES
    from apps.engagements.models import Engagement

    return Engagement.objects.filter(
        linked_entity=entity, is_deleted=False, status__in=NON_TERMINAL_STATUSES
    ).exists()


@require_POST
@require_permission("universe.manage")
def entity_toggle_active(request, pk):
    get_object_or_404(AuditableEntity, pk=pk, is_deleted=False)
    with transaction.atomic():
        entity = _lock_entity(pk)
        if entity.is_active and _has_open_engagements(entity):
            # ن-34: تعطيل كيان تحت تدقيق جارٍ يخفيه من الاختيارات والمهمة ما زالت مفتوحة.
            messages.error(request, _("لا يُعطَّل كيان مرتبط بمهمة تدقيق مفتوحة؛ يُعطَّل بعد إغلاقها."))
            return redirect("universe:entity_detail", entity.pk)
        entity.is_active = not entity.is_active
        entity.updated_by = request.user
        entity.save(update_fields=["is_active", "updated_by", "updated_at"])
        if entity.is_active:
            record(
                "entity_updated",
                actor=request.user,
                ip=client_ip(request),
                object_type="AuditableEntity",
                object_id=entity.id,
                code=entity.code,
                action="activated",
            )
        else:
            record(
                "entity_deactivated",
                actor=request.user,
                ip=client_ip(request),
                object_type="AuditableEntity",
                object_id=entity.id,
                code=entity.code,
            )
    if entity.is_active:
        messages.success(request, _("أُعيد تفعيل الكيان."))
    else:
        messages.success(request, _("عُطِّل الكيان ولن يظهر في اختيارات الخطة."))
    return redirect("universe:entity_detail", entity.pk)


@require_POST
@require_permission("universe.manage")
def entity_delete(request, pk):
    entity = get_object_or_404(AuditableEntity, pk=pk, is_deleted=False)
    try:
        with transaction.atomic():
            entity = _lock_entity(entity.pk)
            entity.delete()
            record(
                "entity_deleted",
                actor=request.user,
                ip=client_ip(request),
                object_type="AuditableEntity",
                object_id=entity.id,
                code=entity.code,
            )
    except ValidationError:
        messages.error(request, _("لا يمكن حذف كيان مرتبط بتقييم مخاطر؛ عطّله بدلاً من ذلك."))
        return redirect(reverse("universe:entity_detail", args=[entity.pk]))
    messages.success(request, _("أُزيل الكيان إزالة منطقية."))
    return redirect("universe:entity_list")


@require_permission("universe.view")
def entity_export(request):
    from django.utils.translation import get_language

    prefer_english = (get_language() or "").startswith("en")
    rows = []
    for entity in _visible_entities(request).order_by("code"):
        name = entity.name_en if prefer_english and entity.name_en else entity.name_ar
        rows.append(
            [
                entity.code,
                name,
                entity.get_entity_type_display(),
                str(entity.parent) if entity.parent_id else "—",
                str(_("نشط")) if entity.is_active else str(_("معطَّل")),
                entity.last_audit_date.isoformat() if entity.last_audit_date else "—",
                entity.next_due_date.isoformat() if entity.next_due_date else "—",
            ]
        )
    return xlsx_response(
        request,
        audit_event="entity_exported",
        sheet_title=_("عالم التدقيق"),
        headers=[_("الرمز"), _("الاسم"), _("النوع"), _("الجهة الأعلى"), _("الحالة"), _("آخر تدقيق"), _("التدقيق المستحق التالي")],
        rows=rows,
        filename_prefix="audit-universe",
    )
