"""متى يُقبل كل إجراء على التقرير: قاعدة واحدة تقرؤها الصفحة قبل العرض والخادم على الصف المقفل.

الصلاحية المسمّاة ليست هنا: مصدرها محدِّد كل عرض (`require_permission`)، وتقرؤها الصفحة منه بـ`permits`.
والنموذج يعيد فحص الحالة وفصل المهام في `save`، فيبقى الرفض ولو تجاوزه مستدعٍ.

استثناء واحد: عدم تطابق بصمة المحتوى المعتمد لا يُخفي زر الإصدار ولا يُذكر هنا؛ يُرفض عند الضغط وحده،
لأن الضغط يسجّل `report_issue_blocked`، وإخفاء الزر يُخفي أثر المحاولة.
"""
from typing import NamedTuple

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.translation import gettext as _

from apps.accounts.models import User, users_with_permission_q
from apps.correspondence.services import report_approval_problem, report_issue_problem
from apps.engagements.access import NON_TERMINAL_STATUSES
from apps.engagements.models import EngagementMember
from apps.reports import pdf as pdf_service
from apps.reports.models import ReportState, ReportType

STATES = {
    "submit": {ReportState.DRAFT},
    "review": {ReportState.UNDER_REVIEW},
    "return_draft": {ReportState.UNDER_REVIEW},
    "approve": {ReportState.UNDER_REVIEW},
    "issue": {ReportState.APPROVED},
    "correct": {ReportState.ISSUED, ReportState.CORRECTED},
}


def no_template_message():
    return _("لا يتوفر قالب PDF رسمي معتمد لهذا النوع من التقارير بعد؛ لا يمكن إصداره أو معاينته.")


class Refusal(NamedTuple):
    """سبب الرفض. `shown`: الإجراء للمستخدم وينقصه إعداد، فتعرض الصفحة السبب بدل الزر؛ وغيره يُخفى معه."""

    message: str
    shown: bool = False


def is_open(action, report) -> bool:
    """هل التقرير في حالة تقبل الإجراء من أي أحد؟"""
    return report.state in STATES[action] and not (action == "review" and report.reviewed_by_id is not None)


def refusal(action, user, report) -> Refusal | None:
    """ما يمنع هذا المستخدم من إجراء مفتوح، أو None."""
    if action == "submit" and (problem := path_problem(report, user)):
        return Refusal(problem, shown=True)
    if action == "review":
        if problem := report.reviewer_problem(user.pk):
            return Refusal(problem)
        if problem := path_problem(report, report.submitted_by, reviewer=user):
            return Refusal(problem, shown=True)
    if action == "approve":
        if problem := report.review_missing() or report.approver_problem(user.pk):
            return Refusal(problem)
        if problem := report_approval_problem(user) or report.opinion_missing():
            return Refusal(problem, shown=True)
    if action in ("issue", "correct") and not pdf_service.has_pdf_template(report.report_type):
        return Refusal(no_template_message())
    if action == "issue" and (problem := report_issue_problem(report)):
        return Refusal(problem, shown=True)
    return None


def _qualified(code, barred):
    return User.objects.filter(users_with_permission_q(code), is_active=True, is_deleted=False).exclude(pk__in=barred).distinct()


def _approver_ids(barred):
    return {user.pk for user in _qualified("report.approve", barred) if report_approval_problem(user) is None}


def _has_path(barred, submitter):
    """هل يبقى خارج `barred` مراجع غير المُرسِل، ومعتمد غيره؟"""
    approvers = _approver_ids(barred)
    reviewers = set(_qualified("report.review", {*barred, submitter.pk}).values_list("pk", flat=True))
    return bool(approvers and reviewers) and len(approvers | reviewers) > 1


def path_problem(report, submitter, reviewer=None) -> str | None:
    """ما يمنع وصول التقرير إلى الاعتماد إن أرسله `submitter`، أو إن راجعه `reviewer` بعد إرساله؛ أو None."""
    no_people = _(
        "لا يبقى للتقرير مراجع ومعتمد مختلفان من غير مُعدّيه (فصل المهام). يلزم مراجع مستقل آخر، أو معتمد مستقل آخر "
        "محدد الصفة؛ فإن لم يوجد فاطلب من مدير النظام توفيره."
    )
    recorded = report.preparer_ids()
    if reviewer is not None:
        return no_people if _approver_ids(recorded) == {reviewer.pk} else None
    if _has_path(recorded | {user.pk for user in report.team_preparers()}, submitter):
        return None
    if _has_path(recorded | _fixed_member_ids(report), submitter):
        return _(
            "لا يُرسل التقرير: فريق المهمة لا يترك له مراجعاً ومعتمداً مختلفين من غير مُعدّيه (فصل المهام). "
            "اطلب تعديل فريق المهمة ثم أرسله."
        )
    return no_people


def _fixed_member_ids(report):
    """أعضاء لا يُسحبون من الفريق: وقّعوا إقرار استقلاليتهم، أو أُغلقت المهمة (`member_remove`)."""
    team = EngagementMember.objects.filter(engagement_id=report.engagement_id, role_in_team=EngagementMember.TeamRole.MEMBER)
    if report.engagement_id is not None and report.engagement.status in NON_TERMINAL_STATUSES:
        team = team.filter(independence_declarations__isnull=False)
    return set(team.values_list("user_id", flat=True))


def opinion_problem(action, report, opinion) -> str | None:
    """ما يمنع كتابة الرأي المهني (write_opinion) أو اعتماده (approve_opinion) من أي أحد، أو None."""
    if report.report_type != ReportType.ANNUAL_INTERNAL_AUDIT:
        return _("الرأي المهني المستقل للتقرير السنوي وحده.")
    if problem := report.opinion_closed():
        return problem
    approved = opinion is not None and opinion.approved_at is not None
    if action == "write_opinion":
        return _("الرأي المهني المعتمد مُجمَّد ولا يقبل التعديل بعد الاعتماد.") if approved else None
    if opinion is None or not opinion.body.strip():
        return _("اكتب نص الرأي المهني قبل اعتماده.")
    return _("الرأي المهني معتمد من قبل.") if approved else None


def require(action, user, report) -> None:
    """يُستدعى والتقرير مقفل: 403 لحالة لا تقبل الإجراء، ورسالة لما يمنع هذا المستخدم."""
    if not is_open(action, report):
        raise PermissionDenied
    if problem := refusal(action, user, report):
        raise ValidationError(problem.message)


def may_preview(report) -> bool:
    """للصادر نسخته المخزّنة، ولغيره معاينة من قالب نوعه."""
    return report.versions.exists() if report.is_issued else pdf_service.has_pdf_template(report.report_type)


def distributable_version(report):
    """آخر نسخة، وهي التي تُوزَّع؛ أو None قبل أول نسخة."""
    return report.versions.order_by("-version_no").first()
