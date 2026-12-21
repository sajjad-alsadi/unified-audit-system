"""بناء بطاقات لوحة المؤشرات حسب دور المستخدم — قيم جاهزة لعرضها في قوالب core/dashboard."""

from datetime import datetime

from django.db.models import Count, Sum
from django.db.models.functions import TruncDay, TruncMonth
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.auditlog.models import AuditEvent
from apps.engagements.models import Engagement, EngagementStatus
from apps.findings.models import (
    AUDITEE_FINDING_STATUSES,
    Finding,
    FollowupRound,
    FollowupRoundStatus,
    Severity,
)
from apps.findings.models import Status as FindingStatus
from apps.planning.models import AnnualPlan, PlanItem, PlanStatus
from apps.tasks.models import Status as TaskStatus
from apps.tasks.models import Task
from apps.workpapers.models import Status as WorkpaperStatus
from apps.workpapers.models import Workpaper

_TONE_ORDER = {"danger": 0, "warning": 1, "info": 2, "success": 3}
_ALERTS_LIMIT = 5
_PERIOD_DAYS = {"month": 30, "quarter": 90, "year": 365}


def _tone(count):
    return "danger" if count else ""


def _monthly_bars(queryset, field="opened_at", periods=6):
    today = timezone.localdate()
    months = []
    year, month = today.year, today.month
    for _ in range(periods):
        months.append((year, month))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    months.reverse()
    first = timezone.make_aware(datetime(months[0][0], months[0][1], 1))
    end_year, end_month = (today.year, today.month + 1) if today.month < 12 else (today.year + 1, 1)
    end = timezone.make_aware(datetime(end_year, end_month, 1))
    rows = (
        queryset.filter(**{f"{field}__gte": first, f"{field}__lt": end})
        .annotate(bucket=TruncMonth(field))
        .values("bucket")
        .annotate(total=Count("id"))
    )
    counts = {(row["bucket"].year, row["bucket"].month): row["total"] for row in rows}
    peak = max(counts.values(), default=0) or 1
    bars = []
    for key in months:
        count = counts.get(key, 0)
        pct = min(100, max(4, round(count / peak * 100 / 5) * 5)) if count else 4
        bars.append(
            {
                "count": count,
                "pct": pct,
                "label": date_format(datetime(key[0], key[1], 1), "F", use_l10n=True),
            }
        )
    return bars


def _daily_bars(queryset, field="created_at", periods=7):
    today = timezone.localdate()
    days = [today - timezone.timedelta(days=offset) for offset in range(periods - 1, -1, -1)]
    start = timezone.make_aware(datetime(days[0].year, days[0].month, days[0].day))
    end = timezone.make_aware(
        datetime(today.year, today.month, today.day) + timezone.timedelta(days=1)
    )
    rows = (
        queryset.filter(**{f"{field}__gte": start, f"{field}__lt": end})
        .annotate(bucket=TruncDay(field))
        .values("bucket")
        .annotate(total=Count("id"))
    )
    counts = {(row["bucket"].date()): row["total"] for row in rows}
    peak = max(counts.values(), default=0) or 1
    bars = []
    for day in days:
        count = counts.get(day, 0)
        pct = min(100, max(4, round(count / peak * 100 / 5) * 5)) if count else 4
        bars.append(
            {
                "count": count,
                "pct": pct,
                "label": date_format(day, "j/m", use_l10n=True),
            }
        )
    return bars


def _findings_scope(user):
    role_code = user.role.code if user.role else ""
    if role_code == "auditee":
        if not user.entity:
            return Finding.objects.none()
        return Finding.objects.filter(
            is_deleted=False,
            engagement__is_deleted=False,
            engagement__linked_entity=user.entity,
            status__in=AUDITEE_FINDING_STATUSES,
        )
    if role_code == "auditor":
        return Finding.objects.filter(
            is_deleted=False, engagement__is_deleted=False, engagement__members__user=user
        ).distinct()
    return Finding.objects.filter(is_deleted=False)


def _finding_alerts(findings, auditee=False):
    today = timezone.localdate()
    week_ahead = today + timezone.timedelta(days=7)
    alerts = []
    overdue = (
        findings.exclude(status=FindingStatus.CLOSED)
        .filter(closure_due_date__isnull=False, closure_due_date__lt=today)
        .order_by("closure_due_date")[:3]
    )
    for finding in overdue:
        alerts.append(
            {
                "kind": "overdue_finding",
                "tone": "danger",
                "title": finding.title_ar,
                "date": finding.closure_due_date,
                "url": reverse("responses:my_findings")
                if auditee
                else reverse("findings:finding_detail", args=[finding.pk]),
            }
        )
    due = (
        findings.filter(
            status=FindingStatus.AWAITING_RESPONSE,
            response_deadline__isnull=False,
            response_deadline__date__lte=week_ahead,
        )
        .order_by("response_deadline")[:3]
    )
    for finding in due:
        alerts.append(
            {
                "kind": "response_due",
                "tone": "warning",
                "title": finding.title_ar,
                "date": finding.response_deadline.date(),
                "url": reverse("responses:my_findings")
                if auditee
                else reverse("findings:finding_detail", args=[finding.pk]),
            }
        )
    ready = findings.filter(status=FindingStatus.RESPONDED).order_by("-updated_at")[:2]
    for finding in ready:
        alerts.append(
            {
                "kind": "response_ready",
                "tone": "info",
                "title": finding.title_ar,
                "date": finding.updated_at.date(),
                "url": reverse("responses:my_findings")
                if auditee
                else reverse("findings:finding_detail", args=[finding.pk]),
            }
        )
    return alerts


def _task_alerts(tasks):
    today = timezone.localdate()
    week_ahead = today + timezone.timedelta(days=7)
    alerts = []
    overdue = (
        tasks.exclude(status__in=[TaskStatus.DONE, TaskStatus.CANCELLED])
        .filter(due_date__lt=today)
        .order_by("due_date")[:3]
    )
    for task in overdue:
        alerts.append(
            {
                "kind": "task_overdue",
                "tone": "danger",
                "title": task.title_ar,
                "date": task.due_date,
                "url": reverse("tasks:my_tasks"),
            }
        )
    due_soon = (
        tasks.exclude(status__in=[TaskStatus.DONE, TaskStatus.CANCELLED])
        .filter(due_date__gte=today, due_date__lte=week_ahead)
        .order_by("due_date")[:3]
    )
    for task in due_soon:
        alerts.append(
            {
                "kind": "task_due",
                "tone": "warning",
                "title": task.title_ar,
                "date": task.due_date,
                "url": reverse("tasks:my_tasks"),
            }
        )
    return alerts


def _supervisor_alerts(user):
    alerts = []
    pending = Workpaper.objects.filter(
        is_deleted=False,
        status=WorkpaperStatus.SUBMITTED_FOR_REVIEW,
        procedure__work_program__engagement__lead_supervisor=user,
    ).order_by("submitted_at")[:3]
    for paper in pending:
        alerts.append(
            {
                "kind": "paper_pending",
                "tone": "info",
                "title": paper.title_ar,
                "date": paper.submitted_at.date() if paper.submitted_at else timezone.localdate(),
                "url": reverse("workpapers:workpaper_detail", args=[paper.pk]),
            }
        )
    alerts.extend(_task_alerts(Task.objects.filter(engagement__lead_supervisor=user)))
    return alerts


def _auditor_alerts(user):
    alerts = _task_alerts(Task.objects.filter(assignee=user))
    returned = Workpaper.objects.filter(
        prepared_by=user, status=WorkpaperStatus.RETURNED_FOR_REVISION, is_deleted=False
    ).order_by("-updated_at")[:2]
    for paper in returned:
        alerts.append(
            {
                "kind": "paper_returned",
                "tone": "warning",
                "title": paper.title_ar,
                "date": paper.updated_at.date(),
                "url": reverse("workpapers:workpaper_detail", args=[paper.pk]),
            }
        )
    return alerts


def _sysadmin_alerts():
    failed = AuditEvent.objects.filter(
        result=AuditEvent.RESULT_FAILED,
        created_at__gte=timezone.now() - timezone.timedelta(hours=24),
    ).order_by("-created_at")[:3]
    return [
        {
            "kind": "audit_event_failed",
            "tone": "danger",
            "title": event.event_code,
            "date": event.created_at.date(),
            "url": reverse("auditlog:list"),
        }
        for event in failed
    ]


def _limit(alerts):
    alerts.sort(key=lambda a: (_TONE_ORDER.get(a["tone"], 9), a["date"]))
    return alerts[:_ALERTS_LIMIT]


def _widgets(user, role, period="all"):
    if role == "sysadmin":
        events = AuditEvent.objects.all()
        context = {"chart_bars": _daily_bars(events), "alerts": _limit(_sysadmin_alerts())}
        if period == "month":
            context["chart_bars"] = _daily_bars(events, periods=14)
        elif period in {"quarter", "year"}:
            context["chart_bars"] = _monthly_bars(events, field="created_at", periods=3 if period == "quarter" else 12)
        return context
    findings = _findings_scope(user)
    if role == "supervisor":
        alerts = _supervisor_alerts(user)
    elif role == "auditor":
        alerts = _auditor_alerts(user)
    else:
        alerts = _finding_alerts(findings, auditee=role == "auditee")
    context = {"chart_bars": _monthly_bars(findings), "alerts": _limit(alerts)}
    if period in _PERIOD_DAYS:
        start = timezone.localdate() - timezone.timedelta(days=_PERIOD_DAYS[period])
        scoped = findings.filter(opened_at__date__gte=start)
        context["period_label"] = {"month": _("آخر 30 يومًا"), "quarter": _("آخر 90 يومًا"), "year": _("آخر سنة")}[period]
        context["period_findings"] = scoped.count()
        context["period_critical"] = scoped.filter(severity=Severity.CRITICAL).count()
        context["period_critical_tone"] = _tone(context["period_critical"])
        if period == "month":
            context["chart_bars"] = _daily_bars(findings, periods=14)
        else:
            context["chart_bars"] = _monthly_bars(findings, periods=3 if period == "quarter" else 12)
    return context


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
    # نطاق البطاقات مطابق للتنبيهات والخطوات التالية: مهام يقودها المشرف (ن-46)
    papers = Workpaper.objects.filter(
        is_deleted=False, procedure__work_program__engagement__lead_supervisor=user
    )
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
    from apps.findings.views import visible_findings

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
    # المؤشرات من نطاق العميل نفسه (_findings_scope): جهته فقط وحالات ما بعد الإرسال إليه،
    # وعميل بلا جهة لا يرى أعداداً (م-35)
    findings = _findings_scope(user)
    awaiting = findings.filter(status=FindingStatus.AWAITING_RESPONSE).count()
    overdue = _findings_overdue(findings)
    rounds = FollowupRound.objects.filter(
        is_deleted=False,
        status=FollowupRoundStatus.IN_PROGRESS,
        recommendation__finding__in=findings,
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
    from django.contrib.auth import get_user_model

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


def _next_steps(user, role):
    """خطوات عملية تنتظر من المستخدم إجراءً، بأحدث ثلاث، ولكل دور ما يناسبه."""
    steps = []
    if role in {"head", "supervisor"}:
        drafts = AnnualPlan.objects.filter(is_deleted=False, status=PlanStatus.DRAFT).count()
        if drafts:
            steps.append(
                {"label": _("خطط سنوية بانتظار الاستكمال والاعتماد الداخلي"), "count": drafts, "url": reverse("planning:plan_list")}
            )
    if role == "supervisor":
        pending = Workpaper.objects.filter(
            is_deleted=False,
            status=WorkpaperStatus.SUBMITTED_FOR_REVIEW,
            procedure__work_program__engagement__lead_supervisor=user,
        ).count()
        if pending:
            steps.append(
                {"label": _("أوراق عمل بانتظار مراجعتك"), "count": pending, "url": reverse("engagements:engagement_list")}
            )
    if role != "auditee" and user.has_permission("followup.update"):
        from apps.findings.views import visible_findings

        responded = visible_findings(user).filter(status=FindingStatus.RESPONDED).count()
        if responded:
            steps.append(
                {"label": _("ردود معالجة بانتظار المتابعة"), "count": responded, "url": reverse("findings:followup_list")}
            )
    if role != "auditee":
        open_tasks = (
            Task.objects.filter(assignee=user)
            .exclude(status__in=[TaskStatus.DONE, TaskStatus.CANCELLED])
            .count()
        )
        if open_tasks:
            steps.append({"label": _("مهام مسندة إليك لم تُنجَز"), "count": open_tasks, "url": reverse("tasks:my_tasks")})
    if role == "auditee" and user.entity:
        awaiting = Finding.objects.filter(
            is_deleted=False,
            engagement__linked_entity=user.entity,
            status=FindingStatus.AWAITING_RESPONSE,
        ).count()
        if awaiting:
            steps.append(
                {"label": _("ملاحظات تنتظر رد جهتك"), "count": awaiting, "url": reverse("responses:my_findings")}
            )
    return steps[:3]


NO_ROLE = "none"


def dashboard_context(user, period="all"):
    """يرجع سياق بطاقات اللوحة المناسب لدور المستخدم.

    المستخدم بلا دور معروف لا يرث لوحة «مطّلع»: لا أعداد ولا تنبيهات حتى يُسنَد إليه دور (ن-46).
    """
    role = user.role.code if user.role else ""
    if role not in DASHBOARD_BY_ROLE:
        return {
            "role": NO_ROLE,
            "chart_bars": _monthly_bars(Finding.objects.none()),
            "alerts": [],
            "next_steps": [],
        }
    return {"role": role, **DASHBOARD_BY_ROLE[role](user), **_widgets(user, role, period), "next_steps": _next_steps(user, role)}
