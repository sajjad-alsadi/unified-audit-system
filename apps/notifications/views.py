from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.middleware import client_ip
from apps.auditlog.service import record
from apps.core.pagination import paginate
from apps.core.sorting import apply_sort
from apps.notifications.models import Event, NotificationPreference, StorageCapacityState
from apps.notifications.service import own_notifications, target_url

PAGE_SIZE = 20


def _resolve_rows(user, rows):
    """الصفوف بروابطها؛ ولتنبيه البريد عدد القيد، بلا موضوع ولا جهة."""
    from apps.correspondence.access import visible_entries

    targets = [row.target_id for row in rows if row.target_type == "correspondence"]
    references = {str(entry.pk): entry.reference for entry in visible_entries(user).filter(pk__in=targets)} if targets else {}
    resolved = []
    for notification in rows:
        resolved.append(
            {
                "notification": notification,
                "url": target_url(notification),
                "reference": references.get(notification.target_id, ""),
            }
        )
    return resolved


@login_required
def notification_list(request):
    show = request.GET.get("show", "unread")
    notifications = own_notifications(request.user)
    if show == "unread":
        notifications = notifications.filter(read_at__isnull=True)
    notifications = notifications.select_related("recipient")
    notifications = apply_sort(
        request,
        notifications,
        {"created": "created_at", "read": "read_at"},
        ("-created_at",),
    )
    page, querystring = paginate(request, notifications)
    context = {
        "show": show,
        "page_obj": page,
        "rows": _resolve_rows(request.user, page.object_list),
        "querystring": querystring,
    }
    if getattr(request.user, "role", None) is not None and request.user.role.code == "sysadmin":
        state = StorageCapacityState.objects.filter(component="media").first()
        if state is not None:
            context["storage_state"] = state
            if state.last_used_bytes is not None and state.last_total_bytes is not None:
                context["storage_used_gb"] = round(state.last_used_bytes / 1_000_000_000, 1)
                context["storage_total_gb"] = round(state.last_total_bytes / 1_000_000_000, 1)
    return render(
        request,
        "notifications/notification_list.html",
        context,
    )


@login_required
@require_POST
def notification_read(request, pk):
    notification = get_object_or_404(own_notifications(request.user), pk=pk)
    with transaction.atomic():
        if notification.mark_read(request.user):
            record(
                "notification_read",
                actor=request.user,
                ip=client_ip(request),
                object_type="Notification",
                object_id=notification.id,
                notification_event=notification.event_code,
            )
            messages.success(request, _("عُلِّم التنبيه كمقروء."))
    return redirect("notifications:list")


@login_required
@require_POST
def notification_read_all(request):
    with transaction.atomic():
        count = own_notifications(request.user).filter(read_at__isnull=True).update(read_at=timezone.now())
        if count:
            record(
                "notifications_all_read",
                actor=request.user,
                ip=client_ip(request),
                marked=count,
            )
            messages.success(request, _("عُلِّمت جميع التنبيهات كمقروءة."))
    return redirect("notifications:list")


@login_required
def notification_preferences(request):
    """تفضيلات التنبيهات: إسكات أنواع أحداث لكل مستخدم؛ التنبيهات الأمنية لا تُسكَت."""
    preference, _created = NotificationPreference.objects.get_or_create(user=request.user)
    if request.method == "POST":
        chosen = set(request.POST.getlist("events"))
        with transaction.atomic():
            preference.disabled_events = [
                value for value, _label in Event.choices if value != Event.SECURITY_ALERT and value not in chosen
            ]
            preference.save()
            record(
                "notification_preferences_updated",
                actor=request.user,
                ip=client_ip(request),
                object_type="NotificationPreference",
                object_id=str(preference.user_id),
                disabled_events=preference.disabled_events,
            )
        messages.success(request, _("حُفظت تفضيلات التنبيهات."))
        return redirect("accounts:profile")
    return redirect("accounts:profile")
