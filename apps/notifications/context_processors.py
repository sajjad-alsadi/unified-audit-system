from apps.notifications.service import own_notifications


def unread_notifications(request):
    if not request.user.is_authenticated:
        return {"unread_notifications_count": 0}
    return {"unread_notifications_count": own_notifications(request.user).filter(read_at__isnull=True).count()}
