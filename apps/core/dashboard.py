"""بناء بطاقات لوحة المؤشرات حسب دور المستخدم — قيم جاهزة لعرضها في قوالب core/dashboard."""

from django.contrib.auth import get_user_model
from django.db.models import Q, Sum
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.engagements.models import Engagement, EngagementStatus
from apps.findings.models import Finding, FollowupRound, FollowupRoundStatus, Severity
from apps.findings.models import Status as FindingStatus
from apps.findings.views import visible_findings
from apps.planning.models import PlanItem, PlanStatus
from apps.tasks.models import Status as TaskStatus
from apps.tasks.models import Task
from apps.workpapers.models import Status as WorkpaperStatus
from apps.workpapers.models import Workpaper
from apps.workpapers.views import visible_workpapers


def _tone(count):
    return "danger" if count else ""


def _findings_overdue(queryset):
    today = timezone.localdate()
    return (
        queryset.exclude(status=FindingStatus.CLOSED)
        .filter(closure_due_date__isnull=False, closure_due_date__lt=today)
        .count()
    )


def _head(user):
    items = PlanItem.objects.filter(annual_plan__status=PlanStatus.EFFECTIVE, is_deleted=False)
    total = items.count()
    covered = items.filter(engagements__isnull=False, engagements__is_deleted=False).distinct().count()
    engagements = Engagement.objects.filter(is_deleted=False)
    findings = Finding.objects.filter(is_deleted=False)
    critical = findings.filter(severity=Severity.CRITICAL).count()
    high = findings.filter(severity=Severity.HIGH).count()
    overdue = _findings_overdue(findings)
    return {
        "plan_value": f"{covered}/{total}",
        "plan_percent": round(covered / total * 100) if total else 0,
        "eng_in_progress": engagements.filter(status=EngagementStatus.IN_PROGRESS).count(),
        "eng_under_review": engagements.filter(status=EngagementStatus.UNDER_REVIEW).count(),
        "eng_reporting": engagements.filter(status=EngagementStatus.REPORTING).count(),
        "findings_critical": critical,
        "findings_critical_tone": _tone(critical),
        "findings_high": high,
        "findings_high_tone": _tone(high),
        "findings_overdue": overdue,
        "findings_overdue_tone": _tone(overdue),
    }


def _supervisor(user):
    papers = visible_workpapers(user)
    pending = papers.filter(status=WorkpaperStatus.SUBMITTED_FOR_REVIEW).count()
    engagements = Engagement.objects.filter(is_deleted=False, lead_supervisor=user)
    today = timezone.localdate()
    week_ahead = today + timezone.timedelta(days=7)
    tasks = Task.objects.filter(engagement__lead_supervisor=user)
    due_soon = tasks.filter(
        due_date__gte=today, due_date__lte=week_ahead
    ).exclude(status__in=[TaskStatus.DONE, TaskStatus.CANCELLED]).count()
    overdue = tasks.filter(due_date__lt=today).exclude(
        status__in=[TaskStatus.DONE, TaskStatus.CANCELLED]
    ).count()
    findings = visible_findings(user)
    return {
        "papers_pending": pending,
        "papers_pending_tone": _tone(pending),
        "eng_under_review": engagements.filter(status=EngagementStatus.UNDER_REVIEW).count(),
        "findings_responded": findings.filter(status=FindingStatus.RESPONDED).count(),
        "tasks_due_soon": due_soon,
        "tasks_overdue": overdue,
        "tasks_overdue_tone": _tone(overdue),
    }


def _auditor(user):
    my_tasks = Task.objects.filter(assignee=user)
    active = my_tasks.filter(status__in=[TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS]).count()
    blocked = my_tasks.filter(status=TaskStatus.BLOCKED).count()
    overdue = (
        my_tasks.exclude(status__in=[TaskStatus.DONE, TaskStatus.CANCELLED])
        .filter(due_date__lt=timezone.localdate())
        .count()
    )
    hours = my_tasks.aggregate(total=Sum("actual_hours"))["total"] or 0
    returned = Workpaper.objects.filter(
        prepared_by=user, status=WorkpaperStatus.RETURNED_FOR_REVISION, is_deleted=False
    ).count()
    return {
        "tasks_active": active,
        "tasks_blocked": blocked,
        "tasks_blocked_tone": _tone(blocked),
        "tasks_overdue": overdue,
        "tasks_overdue_tone": _tone(overdue),
        "actual_hours": hours,
        "papers_returned": returned,
        "papers_returned_tone": _tone(returned),
    }


def _auditee(user):
    findings = Finding.objects.filter(
        is_deleted=False, engagement__is_deleted=False, engagement__linked_entity=user.entity
    )
    awaiting = findings.filter(
        status__in=[FindingStatus.SENT_TO_AUDITEE, FindingStatus.AWAITING_RESPONSE]
    ).count()
    overdue = _findings_overdue(findings)
    rounds = FollowupRound.objects.filter(
        is_deleted=False,
        status=FollowupRoundStatus.IN_PROGRESS,
        recommendation__finding__engagement__linked_entity=user.entity,
    ).count()
    return {
        "findings_awaiting": awaiting,
        "findings_awaiting_tone": _tone(awaiting),
        "findings_overdue": overdue,
        "findings_overdue_tone": _tone(overdue),
        "findings_in_treatment": findings.filter(status=FindingStatus.IN_TREATMENT).count(),
        "rounds_in_progress": rounds,
    }


def _viewer(user):
    engagements = Engagement.objects.filter(is_deleted=False)
    findings = Finding.objects.filter(is_deleted=False)
    return {
        "eng_total": engagements.exclude(status=EngagementStatus.CANCELLED).count(),
        "eng_completed": engagements.filter(status=EngagementStatus.COMPLETED).count(),
        "findings_open": findings.exclude(status=FindingStatus.CLOSED).count(),
        "findings_closed": findings.filter(status=FindingStatus.CLOSED).count(),
    }


def _sysadmin(user):
    now = timezone.now()
    recent = AuditEvent.objects.filter(created_at__gte=now - timezone.timedelta(hours=24))
    failed = recent.filter(result=AuditEvent.RESULT_FAILED).count()
    users = get_user_model().objects.filter(is_deleted=False)
    return {
        "users_active": users.filter(is_active=True).count(),
        "users_disabled": users.filter(is_active=False).count(),
        "events_recent": recent.count(),
        "events_failed": failed,
        "events_failed_tone": _tone(failed),
    }


DASHBOARD_BY_ROLE = {
    "head": _head,
    "supervisor": _supervisor,
    "auditor": _auditor,
    "auditee": _auditee,
    "viewer": _viewer,
    "sysadmin": _sysadmin,
}


def dashboard_context(user):
    """يرجع سياق بطاقات اللوحة المناسب لدور المستخدم (الافتراضي: عارض)."""
    role = user.role.code if user.role else "viewer"
    if role not in DASHBOARD_BY_ROLE:
        role = "viewer"
    return {"role": role, **DASHBOARD_BY_ROLE[role](user)}
