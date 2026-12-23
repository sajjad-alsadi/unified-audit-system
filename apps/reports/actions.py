"""متى يُقبل كل إجراء على التقرير: قاعدة واحدة تقرؤها الصفحة قبل العرض والخادم على الصف المقفل.

الصلاحية المسمّاة ليست هنا: مصدرها محدِّد كل عرض (`require_permission`)، وتقرؤها الصفحة منه بـ`permits`.
والنموذج يعيد فحص الحالة وفصل المهام في `save`، فيبقى الرفض ولو تجاوزه مستدعٍ.

استثناء واحد: عدم تطابق بصمة المحتوى المعتمد لا يُخفي زر الإصدار ولا يُذكر هنا؛ يُرفض عند الضغط وحده،
لأن الضغط يسجّل `report_issue_blocked`، وإخفاء الزر يُخفي أثر المحاولة.
"""
from typing import NamedTuple

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.translation import gettext as _

from apps.correspondence.services import report_approval_problem, report_issue_problem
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
    if action == "review" and (problem := report.reviewer_problem(user.pk)):
        return Refusal(problem)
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
