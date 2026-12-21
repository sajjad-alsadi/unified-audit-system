import logging
import smtplib

from django.conf import settings
from django.core.mail import get_connection, send_mail
from django.db import transaction
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.notifications.models import EMAIL_EVENTS, Event, Notification, NotificationPreference

logger = logging.getLogger(__name__)

# مهلة اتصال SMTP بالثواني: بلا مهلة يعلّق خادم بريد بطيء طلب المستخدم وعامل gunicorn معه (ن-41).
DEFAULT_EMAIL_TIMEOUT = 10


def _email_timeout():
    return getattr(settings, "EMAIL_TIMEOUT", None) or DEFAULT_EMAIL_TIMEOUT


def _active(user):
    return bool(user is not None and user.is_active and not getattr(user, "is_deleted", False))

TARGET_URL_NAMES = {
    "finding": "findings:finding_detail",
    "task": None,
    "entity": "universe:entity_detail",
    "user": "accounts:admin_users",
}


def reference_for(notification):
    if notification.target_type == "finding" and notification.target_id:
        from apps.findings.models import Finding

        finding = Finding.objects.filter(pk=notification.target_id).first()
        return finding.finding_number if finding else ""
    if notification.target_type == "task" and notification.target_id:
        from apps.tasks.models import Task

        task = Task.objects.filter(pk=notification.target_id).select_related("engagement").first()
        return task.engagement.engagement_number if task else ""
    if notification.target_type == "entity" and notification.target_id:
        from apps.universe.models import AuditableEntity

        entity = AuditableEntity.objects.filter(pk=notification.target_id).first()
        return entity.code if entity else ""
    if notification.target_type == "user" and notification.target_id:
        from apps.accounts.models import User

        user = User.objects.filter(pk=notification.target_id).first()
        return user.username if user else ""
    return ""


def base_url():
    configured = getattr(settings, "NOTIFICATIONS_BASE_URL", "")
    if configured:
        return configured.rstrip("/")
    host = settings.ALLOWED_HOSTS[0] if settings.ALLOWED_HOSTS else "localhost"
    if host in {"*", ""}:
        host = "localhost"
    return f"https://{host}"


def target_url(notification):
    url_name = TARGET_URL_NAMES.get(notification.target_type)
    if url_name and notification.target_id:
        try:
            if notification.target_type in {"finding", "entity"}:
                return reverse(url_name, args=[notification.target_id])
            return reverse(url_name)
        except NoReverseMatch:
            logger.warning("notifications: failed to resolve target url %s", notification.target_type)
    return ""


def send_emails(notifications, *, reference=""):
    pending = [
        n
        for n in notifications
        if n.event_code in EMAIL_EVENTS and n.emailed_at is None and _active(n.recipient)
    ]
    if not pending:
        return
    base = base_url()
    connection = get_connection(timeout=_email_timeout())
    for notification in pending:
        subject = _("تنبيه من نظام التدقيق الموحّد") + f": {notification.title}"
        link = target_url(notification)
        item_reference = reference or reference_for(notification)
        lines = [
            _("لديك تنبيه جديد في نظام التدقيق الموحّد."),
            f"{_('الحدث')}: {notification.title}",
        ]
        if item_reference:
            lines.append(f"{_('المرجع')}: {item_reference}")
        if link:
            lines.append(f"{_('الرابط')}: {base}{link}")
        lines.append(_("هذه رسالة آلية عامة ولا تتضمن تفاصيل الملاحظات أو الأدلة."))
        try:
            send_mail(
                subject=subject,
                message="\n".join(lines),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[notification.recipient.email],
                fail_silently=False,
                connection=connection,
            )
        except (smtplib.SMTPException, OSError):
            logger.warning("notifications: email delivery failed for %s", notification.id, exc_info=True)
            continue
        notification.emailed_at = timezone.now()
        notification.save(update_fields=["emailed_at"])


def notify_security(*, target_user=None, reference="", detail=""):
    from apps.accounts.models import User

    recipients = list(
        User.objects.filter(role__code="head", is_active=True, is_deleted=False).distinct()
    )
    if target_user is not None and getattr(target_user, "division", ""):
        division_heads = [
            user for user in recipients if user.division == target_user.division
        ]
        if division_heads:
            recipients = division_heads
    return notify(
        Event.SECURITY_ALERT,
        recipients=recipients,
        target_type="user",
        target_id=target_user.id if target_user else "",
        reference=reference,
    )


def _muted_user_ids(event_code, recipients):
    """معرّفات المستخدمين الذين أسكتوا هذا النوع من التنبيهات (الأمنية لا تُسكَت)."""
    if event_code == Event.SECURITY_ALERT:
        return set()
    ids = [user.pk for user in recipients if getattr(user, "pk", None)]
    if not ids:
        return set()
    return {
        user_id
        for user_id, disabled in NotificationPreference.objects.filter(user_id__in=ids).values_list(
            "user_id", "disabled_events"
        )
        if event_code in (disabled or [])
    }


def notify(event_code, *, recipients, target_type="", target_id="", due_date=None, reference="", force=False):
    created = []
    muted = _muted_user_ids(event_code, recipients)
    for user in recipients:
        if user is None or user.pk is None or user._state.adding:
            continue
        if not _active(user):  # الحسابات المعطلة أو المحذوفة لا تتلقى تنبيهات ولا بريداً (ن-41)
            continue
        if user.pk in muted:
            continue
        if force:
            created.append(
                Notification.objects.create(
                    recipient=user,
                    event_code=event_code,
                    target_type=target_type,
                    target_id=str(target_id) if target_id else "",
                    due_date=due_date,
                )
            )
            continue
        notification, created_flag = Notification.objects.get_or_create(
            recipient=user,
            event_code=event_code,
            target_type=target_type,
            target_id=str(target_id) if target_id else "",
            due_date=due_date,
        )
        if created_flag:
            created.append(notification)
    # البريد لا يُسترجع: يُرسل بعد ثبات المعاملة فقط، فلا يصل تنبيه عن تغيير تراجع (ن-41)
    if created:
        transaction.on_commit(lambda: send_emails(created, reference=reference))
    return created


def retry_pending_emails(limit=200):
    pending = list(
        Notification.objects.filter(
            emailed_at__isnull=True,
            event_code__in=EMAIL_EVENTS,
            is_deleted=False,
            recipient__is_active=True,
            recipient__is_deleted=False,
        ).select_related("recipient")[:limit]
    )
    send_emails(pending, reference="")
    return sum(1 for notification in pending if notification.emailed_at is not None)
