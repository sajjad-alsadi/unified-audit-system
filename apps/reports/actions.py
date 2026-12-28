"""متى يُقبل كل إجراء على التقرير: قاعدة واحدة تقرؤها الصفحة قبل العرض والخادم على الصف المقفل.

الصلاحية المسمّاة ليست هنا: مصدرها محدِّد كل عرض (`require_permission`)، وتقرؤها الصفحة منه بـ`permits`.
إلا `edit_details`: صلاحيتها تتبع حالة التقرير، ففحصها في `refusal`، ومحدِّد عرضها للاطلاع وحده.
والنموذج يعيد فحص الحالة وفصل المهام في `save`، فيبقى الرفض ولو تجاوزه مستدعٍ.

استثناء واحد: عدم تطابق بصمة المحتوى المعتمد لا يُخفي زر الإصدار ولا يُذكر هنا؛ يُرفض عند الضغط وحده،
لأن الضغط يسجّل `report_issue_blocked`، وإخفاء الزر يُخفي أثر المحاولة.
"""
from typing import NamedTuple

from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _

from apps.accounts.models import User, users_with_permission_q
from apps.correspondence.services import report_approval_problem, report_issue_problem
from apps.engagements.access import NON_TERMINAL_STATUSES
from apps.engagements.models import Engagement, EngagementMember
from apps.reports import pdf as pdf_service
from apps.reports.models import DETAILS_STATES, CorrectionStatus, PeriodicReport, ReportState, ReportType

STATES = {
    "submit": {ReportState.DRAFT},
    "review": {ReportState.UNDER_REVIEW},
    "return_draft": {ReportState.UNDER_REVIEW},
    "approve": {ReportState.UNDER_REVIEW},
    "issue": {ReportState.APPROVED},
    "correct": {ReportState.ISSUED, ReportState.CORRECTED},
    "edit_details": DETAILS_STATES | {ReportState.APPROVED},
}


def no_template_message():
    return _("لا يتوفر قالب PDF رسمي معتمد لهذا النوع من التقارير بعد؛ لا يمكن إصداره أو معاينته.")


def locked_with_engagement(pk):
    """المهمة ثم التقرير: ترتيب القفل المشترك مع تعديل الفريق وسجل البريد، لما يقرأ المهمة أو يصل إلى السجل."""
    engagement_id = get_object_or_404(PeriodicReport.objects.only("engagement_id"), pk=pk).engagement_id
    if engagement_id is not None:
        Engagement.objects.select_for_update(of=("self",)).get(pk=engagement_id)
    report = locked_report(pk)
    if report.engagement_id != engagement_id:
        raise ValidationError(_("تغيّرت مهمة التقرير الآن؛ أعد المحاولة."))
    return report


def locked_report(pk):
    """يُقرأ التقرير مقفلاً داخل المعاملة الجارية؛ فحص الحالة يجري على الصف المقفل (ع-01)."""
    return get_object_or_404(PeriodicReport.objects.select_for_update(), pk=pk)


class Refusal(NamedTuple):
    """سبب الرفض. `shown`: الإجراء للمستخدم وينقصه إعداد، فتعرض الصفحة السبب بدل الزر؛ وغيره يُخفى معه."""

    message: str
    shown: bool = False


def is_open(action, report) -> bool:
    """هل التقرير في حالة تقبل الإجراء من أي أحد؟"""
    if action == "edit_details":  # لتقرير نتائج التدقيق وحده، والمعتمد منه ما سبق الترقية
        if report.report_type != ReportType.ENGAGEMENT_RESULTS:
            return False
        if report.state == ReportState.APPROVED and not report.approved_without_period:
            return False
    return report.state in STATES[action] and not (action == "review" and report.reviewed_by_id is not None)


def refusal(action, user, report) -> Refusal | None:
    """ما يمنع هذا المستخدم من إجراء مفتوح، أو None."""
    if action == "edit_details" and not _may_edit_details(user, report):
        return Refusal(_("لا تملك تعديل فترة هذا التقرير واجتماع مناقشته في حالته هذه."))
    if action == "submit" and (problem := report.period_missing() or path_problem(report, user)):
        return Refusal(problem, shown=True)
    if action == "review":
        if problem := report.reviewer_problem(user.pk):
            return Refusal(problem)
        if problem := report.period_missing() or path_problem(report, report.submitted_by, reviewer=user):
            return Refusal(problem, shown=True)
    if action == "approve":
        if problem := report.review_missing() or report.approver_problem(user.pk):
            return Refusal(problem)
        if problem := report_approval_problem(user) or report.opinion_missing() or report.period_missing() or report.meeting_missing():
            return Refusal(problem, shown=True)
    if action in ("issue", "correct") and not pdf_service.has_pdf_template(report.report_type):
        return Refusal(no_template_message())
    if action == "correct":
        if report.corrections.filter(status=CorrectionStatus.PENDING).exists():
            return Refusal(_("لهذا التقرير تصحيح ينتظر القرار؛ يُقدَّم غيره بعد اعتماده أو رفضه أو سحبه."))
        if not correction_approvers(report, user.pk):
            return Refusal(
                _(
                    "لا يوجد من يعتمد التصحيح إن قدّمته، فلا يُقدَّم. يلزم مدير القسم أو معاونه، بصفة محددة وحساب فعّال "
                    "يعتمد التقارير ويراها، من غير مقدّمه ومن غير مُعدّي التقرير. اطلب من مدير التطبيق توفيره."
                ),
                shown=True,
            )
    # رقم الافتتاح أولاً: رابط ضبطه يُعرض مع رسالته
    if action == "issue" and (problem := report_issue_problem(report) or report.meeting_missing()):
        return Refusal(problem, shown=True)
    return None


def _correction_duty_problem(report, submitter_id, user) -> str | None:
    """ما يمنعه من البتّ في التصحيح غير صفته. ومن لا يرى التقرير لا يعاين ما يعتمده."""
    may = user.has_permission("report.approve") and user.has_permission("reports.view_all")
    if not user.is_active or user.is_deleted or not may:
        return _("لا يملك هذا الحساب اعتماد تصحيح التقرير.")
    if user.pk == submitter_id:
        return _("من يعتمد التصحيح أو يرفضه يجب أن يختلف عن مقدّمه (فصل المهام).")
    if user.pk in report.preparer_ids():
        return _("من يعتمد التصحيح أو يرفضه لا يكون من مُعدّي التقرير (فصل المهام).")
    return None


def correction_approver_problem(report, submitter_id, user) -> str | None:
    """لماذا لا يعتمد هذا الحساب تصحيحاً قدّمه `submitter_id` ولا يرفضه، أو None.

    قاعدة التصحيح وحده: من راجع الأصل أو اعتمده يجوز له، بخلاف `PeriodicReport.approver_problem`.
    """
    return _correction_duty_problem(report, submitter_id, user) or report_approval_problem(user)


def correction_approvers(report, submitter_id) -> list:
    """من يجوز لهم اعتماد تصحيح يقدّمه `submitter_id` الآن."""
    candidates = _qualified("report.approve", {submitter_id})
    return [user for user in candidates if correction_approver_problem(report, submitter_id, user) is None]


def correction_decided(correction) -> str | None:
    return None if correction.is_pending else _("قُرِّر في هذا التصحيح من قبل؛ راجع سجل التصحيحات في صفحة التقرير.")


def correction_refusal(action, user, correction) -> Refusal | None:
    """ما يمنع هذا المستخدم من اعتماد التصحيح (approve) أو رفضه (reject) أو سحبه (withdraw)، أو None."""
    if problem := correction_decided(correction):
        return Refusal(problem)
    if action == "withdraw":
        return None if user.pk == correction.submitted_by_id else Refusal(_("لا يسحب التصحيح إلا مقدّمه."))
    if problem := _correction_duty_problem(correction.report, correction.submitted_by_id, user):
        return Refusal(problem)
    problem = report_approval_problem(user)
    return Refusal(problem, shown=True) if problem else None


def may_preview_correction(user, correction) -> bool:
    """المعلّق وحده، لمن يرى التقرير ويقدّم التصحيحات أو يعتمدها."""
    sees = user.has_permission("reports.view_all")
    return correction.is_pending and sees and (user.has_permission("report.issue") or user.has_permission("report.approve"))


def _is_current_preparer(user, report):
    return user.pk in {preparer.pk for preparer in report.team_preparers()}


def may_see_attendees(user, report) -> bool:
    """هل يرى أسماء حضور اجتماع المناقشة؟ مُعدّوه الآن ومن يراجع أو يعتمد، ومن يصدر ما اعتُمد قبل الترقية حتى صدوره."""
    if user.has_permission("report.review") or user.has_permission("report.approve"):
        return True
    if report.approved_without_period and user.has_permission("report.issue"):
        return True
    return _is_current_preparer(user, report)


def _may_edit_details(user, report):
    """من يعدّل يرى الأسماء في النموذج، فلا يعدّل من لا يراها."""
    if not may_see_attendees(user, report):
        return False
    if report.state == ReportState.APPROVED:
        return user.has_permission("report.issue")
    if report.state == ReportState.UNDER_REVIEW and user.has_permission("report.review"):
        return True
    return user.has_permission("report.create") and _is_current_preparer(user, report)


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
