import logging
import shutil
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.notifications.models import Event, StorageCapacityState
from apps.notifications.service import notify, notify_correspondence_due, notify_correspondence_overdue

logger = logging.getLogger(__name__)

CLOSURE_OVERDUE_MILESTONES = (30, 60, 90)
AUDIT_DUE_THRESHOLD_DAYS = 30
RESPONSE_OVERDUE_STATUSES = ("sent_to_auditee", "awaiting_response")
TASK_OVERDUE_STATUSES = ("done", "cancelled")
STORAGE_COMPONENT_MEDIA = "media"
STORAGE_WARNING_THRESHOLD = 70
STORAGE_CRITICAL_THRESHOLD = 85
STORAGE_HYSTERESIS_POINTS = 5
STORAGE_LEVEL_TRANSITIONS = {
    ("none", "70"): Event.STORAGE_CAPACITY_WARNING,
    ("none", "85"): Event.STORAGE_CAPACITY_CRITICAL,
    ("70", "85"): Event.STORAGE_CAPACITY_CRITICAL,
}


def active_users(role_code, division=None):
    user_model = get_user_model()
    filters = Q(role__code=role_code, is_active=True, is_deleted=False)
    if division:
        filters &= Q(division=division)
    return list(user_model.objects.filter(filters).distinct())


def auditees_of(entity):
    user_model = get_user_model()
    return list(
        user_model.objects.filter(
            entity=entity,
            role__code="auditee",
            is_active=True,
            is_deleted=False,
        )
    )


def engagement_watchers(finding):
    recipients = {user.pk: user for user in active_users("head")}
    for user in active_users("supervisor", division=finding.engagement.division):
        recipients[user.pk] = user
    for member in finding.engagement.members.select_related("user"):
        user = member.user
        if user.is_active and not user.is_deleted:
            recipients[user.pk] = user
    return list(recipients.values())


def scan_deadline_reminders(today):
    from apps.findings.models import Finding

    deadline_date = today + timedelta(days=1)
    findings = Finding.objects.filter(
        is_deleted=False,
        status__in=RESPONSE_OVERDUE_STATUSES,
        response_deadline__date=deadline_date,
    ).select_related("engagement__linked_entity")
    created = []
    for finding in findings:
        created += notify(
            Event.RESPONSE_DEADLINE_REMINDER,
            recipients=auditees_of(finding.engagement.linked_entity),
            target_type="finding",
            target_id=finding.id,
            due_date=deadline_date,
            reference=finding.finding_number,
        )
    return created


def scan_response_overdue(today):
    from apps.findings.models import Finding

    findings = Finding.objects.filter(
        is_deleted=False,
        status__in=RESPONSE_OVERDUE_STATUSES,
        response_deadline__lt=timezone.now(),
    ).select_related("engagement")
    created = []
    for finding in findings:
        deadline_date = timezone.localdate(finding.response_deadline)
        created += notify(
            Event.RESPONSE_OVERDUE,
            recipients=engagement_watchers(finding),
            target_type="finding",
            target_id=finding.id,
            due_date=deadline_date,
            reference=finding.finding_number,
        )
    return created


def scan_closure_overdue(today):
    from apps.findings.models import Finding

    created = []
    for milestone in CLOSURE_OVERDUE_MILESTONES:
        findings = Finding.objects.filter(
            is_deleted=False,
            closure_due_date__isnull=False,
            closure_due_date__lte=today - timedelta(days=milestone),
        ).exclude(status="closed").select_related("engagement")
        for finding in findings:
            period_key = finding.closure_due_date + timedelta(days=milestone)
            created += notify(
                Event.CLOSURE_OVERDUE,
                recipients=engagement_watchers(finding),
                target_type="finding",
                target_id=finding.id,
                due_date=period_key,
                reference=finding.finding_number,
            )
    return created


def scan_task_overdue(today):
    from apps.tasks.models import Task

    week_start = today - timedelta(days=today.weekday())
    tasks = Task.objects.filter(
        due_date__lt=today,
    ).exclude(status__in=TASK_OVERDUE_STATUSES).select_related("engagement", "assignee")
    created = []
    for task in tasks:
        created += notify(
            Event.TASK_OVERDUE,
            recipients=[task.assignee],
            target_type="task",
            target_id=task.id,
            due_date=week_start,
            reference=task.engagement.engagement_number,
        )
    return created


def scan_audit_due(today):
    from apps.universe.models import AuditableEntity

    horizon = today + timedelta(days=AUDIT_DUE_THRESHOLD_DAYS)
    created = []
    for entity in AuditableEntity.objects.filter(is_deleted=False, is_active=True):
        due_date = entity.next_due_date
        if due_date is None or not (today <= due_date <= horizon):
            continue
        created += notify(
            Event.AUDIT_DUE_APPROACHING,
            recipients=active_users("head"),
            target_type="entity",
            target_id=entity.id,
            due_date=due_date,
            reference=entity.code,
        )
    return created


class CorrespondenceScanError(RuntimeError):
    """فشل تنبيه إحالة أو أكثر، ونصه بلا شيء من القيد لأنه يُحفظ في حالة التشغيل."""


def scan_correspondence_due(today):
    """تذكير بمهلة وارد محال تنتهي غداً، وتنبيه بما تجاوزها (docs/specs/correspondence.md §14).

    المفتاح معرّف الإحالة، فالتنبيه مرة لكل إحالة ولو فات المسح أيامها. ويُقفل القيد ويُعاد فحصه قبل تنبيهه،
    فلا ينبَّه عن إحالة أُغلق قيدها أو أُحيل إلى غير صاحبها أثناء المسح.
    وفشل إحالة لا يوقف غيرها: تُسجَّل بمعرّفها ونوع الخطأ وحدهما، ثم يُرفع `CorrespondenceScanError` بعد آخرها.
    """
    from apps.correspondence.models import Entry, Status

    referred = Entry.objects.filter(status=Status.REFERRED)
    created, failed = [], 0
    for entries, notify_deadline in (
        (referred.filter(current_referral__due_on=today + timedelta(days=1)), notify_correspondence_due),
        (referred.overdue(today), notify_correspondence_overdue),
    ):
        for pk, referral_id in entries.order_by("pk").values_list("pk", "current_referral_id"):
            try:
                with transaction.atomic():
                    rows = Entry.objects.select_for_update().filter(pk=pk, status=Status.REFERRED, current_referral=referral_id)
                    entry = rows.first()
                    if entry is not None:
                        created += notify_deadline(entry)
            except Exception as error:  # نص الخطأ قد يحمل بيانات القيد، فلا يُسجَّل
                failed += 1
                logger.error("correspondence scan: referral %s failed (%s)", referral_id, type(error).__name__)
    if failed:
        raise CorrespondenceScanError(f"correspondence_due: failed_referrals={failed}")
    return created


def _disk_usage(path):
    return shutil.disk_usage(path)


def _next_alert_level(percent, current):
    if percent >= STORAGE_CRITICAL_THRESHOLD:
        return StorageCapacityState.AlertLevel.CRITICAL
    if (
        current == StorageCapacityState.AlertLevel.CRITICAL
        and percent >= STORAGE_CRITICAL_THRESHOLD - STORAGE_HYSTERESIS_POINTS
    ):
        return StorageCapacityState.AlertLevel.CRITICAL
    if percent >= STORAGE_WARNING_THRESHOLD:
        return StorageCapacityState.AlertLevel.WARNING
    if (
        current == StorageCapacityState.AlertLevel.WARNING
        and percent >= STORAGE_WARNING_THRESHOLD - STORAGE_HYSTERESIS_POINTS
    ):
        return StorageCapacityState.AlertLevel.WARNING
    return StorageCapacityState.AlertLevel.NONE


def _storage_recipients():
    return active_users("sysadmin")


def scan_storage_capacity(now=None):
    from django.utils.translation import gettext as _

    now = now or timezone.now()
    state, _created = StorageCapacityState.objects.get_or_create(component=STORAGE_COMPONENT_MEDIA)
    try:
        usage = _disk_usage(settings.MEDIA_ROOT)
        total = int(usage.total)
        used = int(usage.used)
        if total <= 0:
            raise OSError("disk usage reports zero total size")
        percent = (Decimal(used) * 100 / Decimal(total)).quantize(Decimal("0.01"))
    except OSError as exc:
        previous_status = state.last_status
        state.last_status = StorageCapacityState.Status.FAILED
        state.last_used_bytes = None
        state.last_total_bytes = None
        state.last_percent = None
        state.last_checked_at = now
        state.last_error = str(exc)[:255]
        state.save(
            update_fields=[
                "last_status",
                "last_used_bytes",
                "last_total_bytes",
                "last_percent",
                "last_checked_at",
                "last_error",
            ]
        )
        created = []
        if previous_status == StorageCapacityState.Status.OK:
            created += notify(
                Event.STORAGE_CAPACITY_CHECK_FAILED,
                recipients=_storage_recipients(),
                target_type="storage",
                target_id=STORAGE_COMPONENT_MEDIA,
                reference=_("فشل قراءة السعة"),
                force=True,
            )
        return created

    previous_level = state.last_alert_level
    new_level = _next_alert_level(float(percent), previous_level)
    created = []
    event = STORAGE_LEVEL_TRANSITIONS.get((previous_level, new_level))
    if event:
        created += notify(
            event,
            recipients=_storage_recipients(),
            target_type="storage",
            target_id=STORAGE_COMPONENT_MEDIA,
            reference=f"{percent}%",
            force=True,
        )
    state.last_status = StorageCapacityState.Status.OK
    state.last_used_bytes = used
    state.last_total_bytes = total
    state.last_percent = percent
    state.last_checked_at = now
    state.last_success_at = now
    state.last_error = ""
    state.last_alert_level = new_level
    state.save(
        update_fields=[
            "last_status",
            "last_used_bytes",
            "last_total_bytes",
            "last_percent",
            "last_checked_at",
            "last_success_at",
            "last_error",
            "last_alert_level",
        ]
    )
    return created


def run_scan(today=None):
    today = today or timezone.localdate()
    created = []
    created += scan_deadline_reminders(today)
    created += scan_response_overdue(today)
    created += scan_closure_overdue(today)
    created += scan_task_overdue(today)
    created += scan_audit_due(today)
    failure = None
    try:
        created += scan_correspondence_due(today)
    except CorrespondenceScanError as error:
        failure = error  # يُرفع بعد بقية المسح، فيبقى فاشلاً ولا يوقفها
    created += scan_storage_capacity()
    retried = retry_emails()
    if failure:
        raise failure
    return created, retried


def retry_emails():
    from apps.notifications.service import retry_pending_emails

    return retry_pending_emails()
