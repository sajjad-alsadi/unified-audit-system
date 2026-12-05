from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone

from apps.notifications.models import Event
from apps.notifications.service import notify

CLOSURE_OVERDUE_MILESTONES = (30, 60, 90)
AUDIT_DUE_THRESHOLD_DAYS = 30
RESPONSE_OVERDUE_STATUSES = ("sent_to_auditee", "awaiting_response")
TASK_OVERDUE_STATUSES = ("done", "cancelled")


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


def run_scan(today=None):
    today = today or timezone.localdate()
    created = []
    created += scan_deadline_reminders(today)
    created += scan_response_overdue(today)
    created += scan_closure_overdue(today)
    created += scan_task_overdue(today)
    created += scan_audit_due(today)
    retried = retry_emails()
    return created, retried


def retry_emails():
    from apps.notifications.service import retry_pending_emails

    return retry_pending_emails()
