from apps.notifications.models import Notification


def unread_notifications(request):
    if not request.user.is_authenticated:
        return {"unread_notifications_count": 0}
    count = Notification.objects.filter(
        recipient=request.user,
        is_deleted=False,
        read_at__isnull=True,
    ).count()
    return {"unread_notifications_count": count}
