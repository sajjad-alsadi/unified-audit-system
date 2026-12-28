"""تصحيح التقرير الصادر: يُقدَّم بمحتواه، ثم يعتمده غير مقدّمه فيصدر، أو يرفضه، أو يسحبه مقدّمه (docs/specs/reporting.md §2.8).

الأصل نافذ حتى الاعتماد، ولا طريق آخر إلى نسخة تصحيح. ترتيب القفل: المهمة ← التقرير ← التصحيح ← قيد التقرير ← أول حدث،
وكل شرط يُفحص بعد القفل.
"""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from apps.auditlog.service import record
from apps.correspondence.services import report_corrected
from apps.notifications import service as notification_service
from apps.reports import actions
from apps.reports import pdf as pdf_service
from apps.reports.actions import correction_approver_problem as approver_problem  # noqa: F401
from apps.reports.models import CorrectionStatus, ReportCorrection, ReportState, latest_version_no


def submit(report_id, reason, *, actor, ip) -> ReportCorrection:
    """يحفظ ما سيُعاين ويُعتمد بعينه، ولا يصدر شيئاً."""
    with transaction.atomic():
        report = actions.locked_with_engagement(report_id)
        actions.require("correct", actor, report)
        content = pdf_service.correction_snapshot(report)
        correction = ReportCorrection.objects.create(
            report=report,
            reason=reason.strip(),
            submitted_by=actor,
            content=content,
            content_sha256=pdf_service.snapshot_sha256(content),
            base_version_no=latest_version_no(report.pk),
        )
        event = _record("report_correction_submitted", correction, actor, ip, reason=correction.reason, content_sha256=correction.content_sha256)
        notification_service.notify_report_correction_submitted(
            report, actions.correction_approvers(report, actor.pk), actor=actor, audit_event=event
        )
    return correction


def approve(correction_id, *, actor, ip):
    """يصدر التصحيح نسخةً في اللحظة نفسها: الرقم ورمز مُصدِره كما هما، والمطبوع باسم من اعتمده الآن."""
    with pdf_service.discard_on_failure(), transaction.atomic():
        correction = _locked(correction_id)
        report = correction.report
        # بعد فحص أنه معلّق وقبل فصل المهام: اختلال المحتوى يُسجَّل ولو وُجد مانع آخر، كما في الإصدار
        content = pdf_service.submitted_correction_content(correction)
        _require("approve", actor, correction)
        report.state = ReportState.CORRECTED
        report.save()
        version = pdf_service.generate_report_version(
            report,
            actor,
            watermarked=False,
            snapshot=pdf_service.issued_correction_snapshot(content, actor),
            correction_reason=correction.reason,
        )
        _decide(correction, CorrectionStatus.APPROVED, actor, version=version)
        # يبقى الرقم، ويعود قيده المؤرشف إلى المفتوح حتى النسخة الموقّعة لهذه النسخة
        report_corrected(report, version, actor=actor, ip=ip)
        event = _record(
            "report_corrected",
            correction,
            actor,
            ip,
            version_no=version.version_no,
            sha256=version.sha256,
            content_sha256=version.content_sha256,
            reason=correction.reason,
            submitted_by=correction.submitted_by.username,
            approved_by=actor.username,
        )
        notification_service.notify_report_issued(report, actor=actor, audit_event=event)
        notification_service.notify_report_correction_decided(correction, actor=actor, audit_event=event)
    return version


def reject(correction_id, reason, *, actor, ip) -> ReportCorrection:
    with transaction.atomic():
        correction = _locked(correction_id)
        _require("reject", actor, correction)
        _decide(correction, CorrectionStatus.REJECTED, actor, rejection_reason=reason.strip())
        event = _record(
            "report_correction_rejected",
            correction,
            actor,
            ip,
            reason=correction.rejection_reason,
            submitted_by=correction.submitted_by.username,
        )
        notification_service.notify_report_correction_decided(correction, actor=actor, audit_event=event)
    return correction


def withdraw(correction_id, *, actor, ip) -> ReportCorrection:
    with transaction.atomic():
        correction = _locked(correction_id)
        _require("withdraw", actor, correction)
        _decide(correction, CorrectionStatus.WITHDRAWN, actor)
        _record("report_correction_withdrawn", correction, actor, ip)
    return correction


def _locked(correction_id):
    """المهمة ثم التقرير ثم التصحيح، وهو ما يزال معلّقاً: من سبقه قرار آخر يُرفض هنا."""
    report_id = get_object_or_404(ReportCorrection.objects.only("report_id"), pk=correction_id).report_id
    report = actions.locked_with_engagement(report_id)
    correction = ReportCorrection.objects.select_for_update().get(pk=correction_id)
    correction.report = report
    if problem := actions.correction_decided(correction):
        raise ValidationError(problem)
    return correction


def _require(action, actor, correction):
    if problem := actions.correction_refusal(action, actor, correction):
        raise ValidationError(problem.message)


def _decide(correction, status, actor, **values):
    correction.status, correction.decided_by, correction.decided_at = status, actor, timezone.now()
    for name, value in values.items():
        setattr(correction, name, value)
    correction.save()


def _record(event_code, correction, actor, ip, **detail):
    return record(
        event_code,
        actor=actor,
        ip=ip,
        object_type="reports.PeriodicReport",
        object_id=correction.report_id,
        correction_id=str(correction.pk),
        **detail,
    )
