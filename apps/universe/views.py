from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.universe.forms import AuditableEntityForm
from apps.universe.models import AuditableEntity
from apps.universe.models import EntityType

TRACKED_FIELDS = ("name_ar", "name_en", "entity_type", "parent_id", "description", "last_audit_date")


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
    return render(
        request,
        "universe/entity_list.html",
        {
            "rows": _tree_rows(list(entities)),
            "entity_type_choices": EntityType.choices,
            "selected_type": request.GET.get("type", ""),
            "query": request.GET.get("q", "").strip(),
        },
    )


@require_permission("universe.view")
def entity_detail(request, pk):
    entity = get_object_or_404(AuditableEntity, pk=pk, is_deleted=False)
    assessments = entity.risk_assessments.all()
    return render(
        request,
        "universe/entity_detail.html",
        {"entity": entity, "assessments": assessments},
    )


@require_permission("universe.manage")
def entity_create(request):
    form = AuditableEntityForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        entity = form.save(commit=False)
        entity.created_by = request.user
        entity.updated_by = request.user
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
        messages.success(request, _("أُنشئ الكيان برمز %(code)s.") % {"code": entity.code})
        return redirect("universe:entity_detail", entity.pk)
    return render(request, "universe/entity_form.html", {"form": form})


@require_permission("universe.manage")
def entity_edit(request, pk):
    entity = get_object_or_404(AuditableEntity, pk=pk, is_deleted=False)
    form = AuditableEntityForm(request.POST or None, instance=entity)
    if request.method == "POST" and form.is_valid():
        before = {field: getattr(entity, field) for field in TRACKED_FIELDS}
        updated = form.save(commit=False)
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
        return redirect("universe:entity_detail", updated.pk)
    return render(request, "universe/entity_form.html", {"form": form, "entity": entity})


@require_POST
@require_permission("universe.manage")
def entity_toggle_active(request, pk):
    entity = get_object_or_404(AuditableEntity, pk=pk, is_deleted=False)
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
        messages.success(request, _("أُعيد تفعيل الكيان."))
    else:
        record(
            "entity_deactivated",
            actor=request.user,
            ip=client_ip(request),
            object_type="AuditableEntity",
            object_id=entity.id,
            code=entity.code,
        )
        messages.success(request, _("عُطِّل الكيان ولن يظهر في اختيارات الخطة."))
    return redirect("universe:entity_detail", entity.pk)


@require_POST
@require_permission("universe.manage")
def entity_delete(request, pk):
    entity = get_object_or_404(AuditableEntity, pk=pk, is_deleted=False)
    try:
        entity.delete()
    except ValidationError:
        messages.error(request, _("لا يمكن حذف كيان مرتبط بتقييم مخاطر؛ عطّله بدلاً من ذلك."))
        return redirect(reverse("universe:entity_detail", args=[entity.pk]))
    record(
        "entity_deleted",
        actor=request.user,
        ip=client_ip(request),
        object_type="AuditableEntity",
        object_id=entity.id,
        code=entity.code,
    )
    messages.success(request, _("أُزيل الكيان إزالة منطقية."))
    return redirect("universe:entity_list")
