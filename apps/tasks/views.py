from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

import uuid
import logging

from apps.core.editor import render_editor, saved
from apps.engagements.tabs import tab_url
from apps.core.htmx import is_partial_request
from apps.accounts.middleware import client_ip
from apps.accounts.models import User
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.core.export import xlsx_response
from apps.core.pagination import paginate
from apps.engagements.access import can_modify_engagement, role_code
from apps.engagements.models import Engagement, EngagementStatus
from apps.notifications.service import notify_task_assigned, notify_task_status_changed
from apps.tasks.forms import (
    TaskBlockedForm,
    TaskCancelForm,
    TaskDoneForm,
    TaskEditForm,
    TaskForm,
    TaskReopenForm,
)
from apps.tasks.models import Status, Task

logger = logging.getLogger(__name__)


def _detail_url(engagement):
    return redirect(tab_url(engagement.pk, "tasks"))


def _can_manage(engagement, user):
    """إدارة المهام الفرعية: مدير القسم أو المشرف الرئيسي على المهمة، ضمن نطاق تعديل المهمة (ع-06، PRD 9.1).

    can_modify_engagement يرفض المهمة المحذوفة ومن خارج النطاق؛ والقيد الأضيق (المشرف الرئيسي) يبقى كما هو.
    """
    if not can_modify_engagement(user, engagement):
        return False
    return role_code(user) == "head" or engagement.lead_supervisor_id == user.id


def _reject_manage(request, engagement):
    if not _can_manage(engagement, request.user):
        messages.error(request, _("إدارة المهام الفرعية لمسؤول الشعبة المشرف على المهمة ومدير القسم حصراً."))
        return True
    return False


def _reject_terminal(request, engagement):
    if engagement.status in {EngagementStatus.COMPLETED, EngagementStatus.CANCELLED}:
        messages.error(request, _("مهمة التدقيق مغلقة ولا تقبل مهاماً فرعية."))
        return True
    return False


def _reject_non_assignee(request, task):
    if task.assignee_id != request.user.id:
        messages.error(request, _("انتقال حالة المهمة الفرعية يفعله صاحبها وحده."))
        return True
    return False


def _save_transition(request, task, *, old_status):
    # الحفظ وحدث التدقيق والتنبيه في معاملة واحدة: فشل أيٌّ منها يسحب الجميع (AGENTS §5)
    with transaction.atomic():
        task.updated_by = request.user
        task.save()
        event = record(
            "task_status_changed",
            actor=request.user,
            ip=client_ip(request),
            object_type="Task",
            object_id=task.id,
            engagement_number=task.engagement.engagement_number,
            from_status=old_status,
            to_status=task.status,
        )
        notify_task_status_changed(task, actor=request.user, audit_event=event)


def _lock_task(pk):
    """يقفل صف المهمة الفرعية داخل المعاملة الجارية لإعادة فحص حالتها وصاحبها قبل التغيير."""
    return get_object_or_404(Task.objects.select_for_update(of=("self",)).select_related("engagement"), pk=pk)


def _error_messages(request, error):
    messages.error(request, "; ".join(str(message) for message in error.messages))


@require_permission("task.assign")
def task_create(request, engagement_pk):
    engagement = get_object_or_404(Engagement, pk=engagement_pk, is_deleted=False)
    if _reject_terminal(request, engagement) or _reject_manage(request, engagement):
        return _detail_url(engagement)
    form = TaskForm(request.POST or None, engagement=engagement)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                engagement = get_object_or_404(Engagement.objects.select_for_update(), pk=engagement.pk, is_deleted=False)
                if _reject_terminal(request, engagement) or _reject_manage(request, engagement):
                    return _detail_url(engagement)
                task = form.save(commit=False)
                task.engagement = engagement
                task.assigned_by = request.user
                task.full_clean()
                task.save()
                event = record(
                    "task_created",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="Task",
                    object_id=task.id,
                    engagement_number=engagement.engagement_number,
                    assignee=task.assignee.username,
                    due_date=str(task.due_date),
                )
                notify_task_assigned(task, actor=request.user, audit_event=event)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, _("أُسندت المهمة الفرعية إلى المسؤول بالتاريخ المحدد."))
            return saved(request, _detail_url(engagement))
    return render_editor(request, "tasks/task_form.html", {"form": form, "engagement": engagement})


@require_permission("task.assign")
def task_edit(request, pk):
    task = get_object_or_404(Task.objects.select_related("engagement"), pk=pk)
    engagement = task.engagement
    if _reject_manage(request, engagement) or _reject_terminal(request, engagement):
        return _detail_url(engagement)
    form = TaskEditForm(request.POST or None, instance=task)
    if request.method == "POST" and form.is_valid():
        tracked = ("title_ar", "title_en", "description", "due_date", "planned_hours")
        try:
            with transaction.atomic():
                locked = _lock_task(task.pk)
                if _reject_manage(request, locked.engagement) or _reject_terminal(request, locked.engagement):
                    return _detail_url(locked.engagement)
                before = {field: getattr(locked, field) for field in tracked}
                for field in form.fields:
                    setattr(locked, field, form.cleaned_data[field])
                locked.updated_by = request.user
                locked.save()
                changed = [field for field in tracked if getattr(locked, field) != before[field]]
                record(
                    "task_updated",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="Task",
                    object_id=locked.id,
                    engagement_number=engagement.engagement_number,
                    changed_fields=changed,
                )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, _("حُدِّثت المهمة الفرعية."))
            return saved(request, _detail_url(engagement))
    return render_editor(request, "tasks/task_form.html", {"form": form, "engagement": engagement, "task": task})


def _manager_transition(request, pk, target_status, *, reason_field, reason, event_code):
    """انتقال يجريه مدير المهمة (إلغاء/إعادة فتح) على صف مقفل مع حدثيه في المعاملة نفسها."""
    try:
        with transaction.atomic():
            task = _lock_task(pk)
            if _reject_manage(request, task.engagement) or _reject_terminal(request, task.engagement):
                return task, False
            old_status = task.status
            task.status = target_status
            setattr(task, reason_field, reason)
            _save_transition(request, task, old_status=old_status)
            record(
                event_code,
                actor=request.user,
                ip=client_ip(request),
                object_type="Task",
                object_id=task.id,
                engagement_number=task.engagement.engagement_number,
                from_status=old_status,
                reason=reason,
            )
    except ValidationError as error:
        _error_messages(request, error)
        return None, False
    return task, True


@require_POST
@require_permission("task.assign")
def task_cancel(request, pk):
    task = get_object_or_404(Task.objects.select_related("engagement"), pk=pk)
    engagement = task.engagement
    if _reject_manage(request, engagement) or _reject_terminal(request, engagement):
        return _detail_url(engagement)
    form = TaskCancelForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("سبب الإلغاء إلزامي."))
        return _detail_url(engagement)
    _task, done = _manager_transition(
        request,
        task.pk,
        Status.CANCELLED,
        reason_field="cancelled_reason",
        reason=form.cleaned_data["cancelled_reason"],
        event_code="task_cancelled",
    )
    if done:
        messages.success(request, _("أُلغيت المهمة الفرعية بسبب مسجَّل."))
    return _detail_url(engagement)


@require_POST
@require_permission("task.assign")
def task_reopen(request, pk):
    task = get_object_or_404(Task.objects.select_related("engagement"), pk=pk)
    engagement = task.engagement
    if _reject_manage(request, engagement) or _reject_terminal(request, engagement):
        return _detail_url(engagement)
    form = TaskReopenForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("سبب إعادة الفتح إلزامي."))
        return _detail_url(engagement)
    _task, done = _manager_transition(
        request,
        task.pk,
        Status.IN_PROGRESS,
        reason_field="reopen_reason",
        reason=form.cleaned_data["reopen_reason"],
        event_code="task_reopened",
    )
    if done:
        messages.success(request, _("أُعيد فتح المهمة الفرعية بسبب مسجَّل."))
    return _detail_url(engagement)


def _assignee_transition(request, pk, target_status, *, apply=None, extra_event=None, allowed_from=None):
    """انتقال يجريه صاحب المهمة الفرعية على صف مقفل؛ الحدث (والحدث الإضافي إن وُجد) في المعاملة نفسها.

    `allowed_from` يقيّد الحالات المصدر (ن-27): إعادة فتح المنجزة قرار إداري بسبب لا يجريه صاحبها.
    """
    try:
        with transaction.atomic():
            task = _lock_task(pk)
            if _reject_non_assignee(request, task):
                return False
            if _reject_terminal(request, task.engagement):
                # م-21: لا تتغيّر المهام الفرعية وساعاتها بعد إغلاق مهمة التدقيق.
                return False
            if allowed_from is not None and task.status not in allowed_from:
                messages.error(request, _("انتقال حالة غير مصرَّح به في دورة حياة المهمة الفرعية."))
                return False
            old_status = task.status
            task.status = target_status
            if apply is not None:
                apply(task)
            _save_transition(request, task, old_status=old_status)
            if extra_event is not None:
                extra_event(task)
    except ValidationError as error:
        _error_messages(request, error)
        return False
    return True


@require_POST
@require_permission("task.execute")
def task_start(request, pk):
    task = get_object_or_404(Task.objects.select_related("engagement"), pk=pk)
    engagement = task.engagement
    if _reject_non_assignee(request, task):
        return _detail_url(engagement)
    if _assignee_transition(request, task.pk, Status.IN_PROGRESS, allowed_from={Status.ASSIGNED}):
        messages.success(request, _("بدأ تنفيذ المهمة الفرعية."))
    return _detail_url(engagement)


@require_POST
@require_permission("task.execute")
def task_resume(request, pk):
    task = get_object_or_404(Task.objects.select_related("engagement"), pk=pk)
    engagement = task.engagement
    if _reject_non_assignee(request, task):
        return _detail_url(engagement)
    if _assignee_transition(request, task.pk, Status.IN_PROGRESS, allowed_from={Status.BLOCKED}):
        messages.success(request, _("استؤنف تنفيذ المهمة الفرعية."))
    return _detail_url(engagement)


@require_POST
@require_permission("task.execute")
def task_block(request, pk):
    task = get_object_or_404(Task.objects.select_related("engagement"), pk=pk)
    engagement = task.engagement
    if _reject_non_assignee(request, task):
        return _detail_url(engagement)
    form = TaskBlockedForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("سبب الحجب إلزامي."))
        return _detail_url(engagement)
    reason = form.cleaned_data["blocked_reason"]

    def _apply(locked):
        locked.blocked_reason = reason

    if _assignee_transition(request, task.pk, Status.BLOCKED, apply=_apply):
        messages.success(request, _("حُجبت المهمة الفرعية بسبب مسجَّل."))
    return _detail_url(engagement)


@require_POST
@require_permission("task.execute")
def task_done(request, pk):
    task = get_object_or_404(Task.objects.select_related("engagement"), pk=pk)
    engagement = task.engagement
    if _reject_non_assignee(request, task):
        return _detail_url(engagement)
    form = TaskDoneForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("الساعات الفعلية إلزامية عند الإنجاز."))
        return _detail_url(engagement)
    actual_hours = form.cleaned_data["actual_hours"]

    def _apply(locked):
        locked.actual_hours = actual_hours

    def _hours_event(locked):
        record(
            "task_hours_recorded",
            actor=request.user,
            ip=client_ip(request),
            object_type="Task",
            object_id=locked.id,
            engagement_number=locked.engagement.engagement_number,
            actual_hours=locked.actual_hours,
        )

    if _assignee_transition(request, task.pk, Status.DONE, apply=_apply, extra_event=_hours_event):
        messages.success(request, _("أُنجزت المهمة الفرعية وسُجِّلت ساعاتها الفعلية."), extra_tags="celebrate")
    return _detail_url(engagement)


@require_permission("task.execute")
def my_tasks(request):
    tasks = Task.objects.filter(assignee=request.user).select_related("engagement")
    status_filter = request.GET.get("status", "")
    engagement_filter = request.GET.get("engagement", "")
    overdue_filter = request.GET.get("overdue", "")
    view = request.GET.get("view", "list")
    if status_filter in Status.values:
        tasks = tasks.filter(status=status_filter)
    if overdue_filter == "1":
        tasks = tasks.exclude(status__in=[Status.DONE, Status.CANCELLED]).filter(due_date__lt=timezone.localdate())
    engagements = Engagement.objects.filter(members__user=request.user, is_deleted=False).distinct()
    if engagement_filter:
        try:
            tasks = tasks.filter(engagement_id=engagement_filter)
        except (ValidationError, ValueError, TypeError):
            tasks = Task.objects.none()
    params = request.GET.copy()
    params.pop("view", None)
    if view == "board":
        page_obj = None
        qs = params.urlencode()
    else:
        page_obj, qs = paginate(request, tasks)
        tasks = page_obj.object_list
    context = {
        "tasks": tasks,
        "statuses": Status,
        "engagements": engagements,
        "status_filter": status_filter,
        "engagement_filter": engagement_filter,
        "overdue_filter": overdue_filter,
        "view": view if view in {"list", "board"} else "list",
        "base_qs": params.urlencode(),
        "page_obj": page_obj,
        "qs": qs,
        "task_done_form": TaskDoneForm(),
        "task_block_form": TaskBlockedForm(),
    }
    if is_partial_request(request):
        return render(request, "tasks/_my_results.html", context)
    return render(request, "tasks/my_list.html", context)


@require_permission("task.execute")
def my_tasks_export(request):
    tasks = Task.objects.filter(assignee=request.user).select_related("engagement")
    status_filter = request.GET.get("status", "")
    engagement_filter = request.GET.get("engagement", "")
    overdue_filter = request.GET.get("overdue", "")
    if status_filter in Status.values:
        tasks = tasks.filter(status=status_filter)
    if overdue_filter == "1":
        tasks = tasks.exclude(status__in=[Status.DONE, Status.CANCELLED]).filter(due_date__lt=timezone.localdate())
    if engagement_filter:
        try:
            tasks = tasks.filter(engagement_id=engagement_filter)
        except (ValidationError, ValueError, TypeError):
            tasks = Task.objects.none()
    today = timezone.localdate()
    rows = [
        [
            str(task),
            str(task.engagement),
            task.get_status_display(),
            task.due_date.isoformat() if task.due_date else "—",
            str(_("نعم")) if task.due_date and task.status not in [Status.DONE, Status.CANCELLED] and task.due_date < today else str(_("لا")),
        ]
        for task in tasks
    ]
    return xlsx_response(
        request,
        audit_event="my_tasks_exported",
        sheet_title=_("مهامي"),
        headers=[_("المهمة"), _("مهمة التدقيق"), _("الحالة"), _("الاستحقاق"), _("متأخرة")],
        rows=rows,
        filename_prefix="my-tasks",
    )


BULK_LIMIT = 100


def _bulk_ids(request):
    """معرفات الطلب الجماعي: تحقق UUID قبل أي استعلام، وإزالة التكرار، وحد 100.

    أي معرف غير صالح يرفض الطلب كاملاً برسالة مترجمة بدلاً من 500 في ORM.
    """
    raw_ids = request.POST.getlist("ids")
    if not raw_ids or len(raw_ids) > BULK_LIMIT:
        return None
    ids = []
    for raw in raw_ids:
        try:
            pk = uuid.UUID(str(raw))
        except (ValueError, AttributeError, TypeError):
            return None
        if pk not in ids:
            ids.append(pk)
    return ids


@require_POST
@require_permission("task.execute")
def task_bulk_start(request):
    ids = _bulk_ids(request)
    if ids is None:
        messages.error(request, _("التحديد مطلوب، وبحد أقصى 100 مهمة في المرة الواحدة."))
        return redirect("tasks:my_tasks")
    tasks = Task.objects.filter(pk__in=ids).select_related("engagement")
    updated = 0
    try:
        for task in tasks:
            try:
                with transaction.atomic():
                    # ن-29، م-21: يُعاد الفحص على الصف المقفل، ولا تُمس مهام مهمة تدقيق مغلقة.
                    task = _lock_task(task.pk)
                    if task.assignee_id != request.user.id:
                        continue
                    if task.status not in {Status.ASSIGNED, Status.BLOCKED}:
                        continue
                    if task.engagement.status in {EngagementStatus.COMPLETED, EngagementStatus.CANCELLED}:
                        continue
                    old_status = task.status
                    task.status = Status.IN_PROGRESS
                    _save_transition(request, task, old_status=old_status)
            except ValidationError:
                continue
            updated += 1
    except Exception:
        logger.exception("task_bulk_start stopped after %s of %s items", updated, len(tasks))
        messages.warning(request, _(
            "توقّف بدء التنفيذ الجماعي بسبب خطأ غير متوقع؛ أُنجزت %(done)s من %(total)s المهام. أعد المحاولة للباقي."
        ) % {"done": updated, "total": len(tasks)})
        return redirect("tasks:my_tasks")
    if updated and updated == len(tasks):
        messages.success(request, _("بدأ تنفيذ المهام المحددة."))
    elif updated:
        messages.warning(request, _("بدأ تنفيذ بعض المهام المحددة، وتعذّر الباقي لعدم كونك مسؤولاً عنها أو لحالتها الحالية."))
    else:
        messages.error(request, _("تعذّر بدء تنفيذ المهام المحددة."))
    return redirect("tasks:my_tasks")


@require_POST
@require_permission("task.assign")
def task_bulk_assign(request):
    ids = _bulk_ids(request)
    assignee_raw = request.POST.get("assignee", "")
    try:
        assignee = User.objects.get(pk=assignee_raw, is_active=True)
    except (User.DoesNotExist, ValidationError, ValueError, TypeError):
        assignee = None
    if ids is None or assignee is None:
        messages.error(request, _("حدِّد المهام (بحد أقصى 100) واختر مسؤولاً صالحاً من أعضاء فريق المهمة."))
        return redirect("tasks:my_tasks")
    tasks = list(Task.objects.filter(pk__in=ids).select_related("engagement"))
    if not tasks:
        messages.error(request, _("لم تُطابق المهام المحددة أي مهمة قائمة."))
        return redirect("tasks:my_tasks")
    engagement = tasks[0].engagement
    if any(task.engagement_id != engagement.id for task in tasks):
        messages.error(request, _("المهام المحددة تابعة لمهمات تدقيق مختلفة — أسندها في دفعة لكل مهمة تدقيق."))
        return redirect("tasks:my_tasks")
    updated = 0
    try:
        for task in tasks:
            try:
                with transaction.atomic():
                    # ن-29: الإسناد على الصف المقفل فلا يُكتب فوق انتقال حالة متزامن.
                    task = _lock_task(task.pk)
                    if not _can_manage(task.engagement, request.user):
                        continue
                    if task.engagement.status in {EngagementStatus.COMPLETED, EngagementStatus.CANCELLED}:
                        continue
                    if not task.engagement.members.filter(user=assignee).exists():
                        continue
                    previous_assignee_id = task.assignee_id
                    task.assignee = assignee
                    task.assigned_by = request.user
                    task.updated_by = request.user
                    task.full_clean()
                    task.save()
                    event = record(
                        "task_updated",
                        actor=request.user,
                        ip=client_ip(request),
                        object_type="Task",
                        object_id=task.id,
                        engagement_number=engagement.engagement_number,
                        changed_fields=["assignee"],
                        assignee=assignee.username,
                    )
                    if previous_assignee_id != assignee.id:
                        notify_task_assigned(task, actor=request.user, audit_event=event)
            except ValidationError:
                continue
            updated += 1
    except Exception:
        logger.exception("task_bulk_assign stopped after %s of %s items", updated, len(tasks))
        messages.warning(request, _(
            "توقّف الإسناد الجماعي بسبب خطأ غير متوقع؛ أُسندت %(done)s من %(total)s المهام. أعد المحاولة للباقي."
        ) % {"done": updated, "total": len(tasks)})
        return redirect(tab_url(engagement.pk, "tasks"))
    if updated and updated == len(tasks):
        messages.success(request, _("أُسندت المهام المحددة إلى المسؤول المختار."))
    elif updated:
        messages.warning(request, _("أُسندت بعض المهام المحددة، وتعذّر الباقي لعدم صلاحيتك عليها أو لخروج المسؤول عن فريقها."))
    else:
        messages.error(request, _("تعذّر إسناد المهام المحددة."))
    return redirect(tab_url(engagement.pk, "tasks"))
