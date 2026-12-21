from django.db.models import Q
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.engagements.models import Engagement, EngagementStatus
from apps.findings.models import Finding, FollowupRound, Recommendation, RiskCategory
from apps.responses.models import ManagementResponse, ResponseAttachment
from apps.retention.models import RetentionCategory
from apps.workpapers.models import EvidenceFile, Workpaper

FINDINGS_RESPONSES = "findings_responses"
WORKPAPERS_EVIDENCE = "workpapers_evidence"

CATEGORY_CODES_WITH_CANDIDATES = (FINDINGS_RESPONSES, WORKPAPERS_EVIDENCE)


MIN_RETENTION_YEARS = 10


def add_years(start_point, years):
    """إضافة سنوات تقويمية (م-28، PRD س8.1): 365×السنوات تسبق التاريخ الصحيح بعدد الأيام الكبيسة.

    يوم 29 فبراير يُرحَّل إلى 1 مارس في السنة الهدف غير الكبيسة (الأحوط: لا يسبق المدة أبداً).
    """
    target_year = start_point.year + years
    try:
        return start_point.replace(year=target_year)
    except ValueError:
        return start_point.replace(year=target_year, month=3, day=1)


def _eligible_at(start_point, years):
    return add_years(start_point, years)


def held_findings_q():
    """معيار الحجز الرقابي الفعّال (PRD س8.1/س8.2، م-30): علامة حجز لم تُرفع، أو ملاحظة من فئة
    «التنظيمية والامتثال» لم يُسجَّل لها قرار رفع؛ فما يمسّ أموراً رقابية يبقى ولا يُتلف."""
    not_lifted = Q(regulatory_hold_lifted_at__isnull=True)
    return (Q(regulatory_hold=True) | Q(risk_category=RiskCategory.REGULATORY_COMPLIANCE)) & not_lifted


def build_candidates(now=None):
    """اكتشاف مرشحي الإتلاف — قراءة فقط (M6-03a).

    القاعدة المحافظة: لا يُقترح للإتلاف أي سجل داخل مهمة فيها ملاحظة ذات
    حجز رقابي فعّال (regulatory_hold بلا رفع)، ولا أي سجل يرتبط بها.
    الفئات ذات destruction_allowed=False لا تولّد مرشحين أبدًا.
    """
    now = timezone.now() if now is None else now
    language = translation.get_language() or "ar"
    categories = [
        {
            "code": cat.code,
            "name": cat.display_name(language),
            "years": cat.retention_years,
            "start_event": cat.start_event,
            "start_event_label": cat.get_start_event_display(),
            "destruction_allowed": cat.destruction_allowed,
        }
        for cat in RetentionCategory.objects.order_by("id")
    ]
    candidates = []
    holds = []
    completed = Engagement.objects.filter(
        status=EngagementStatus.COMPLETED,
        is_deleted=False,
        completed_at__isnull=False,
    )
    held_engagement_ids = set(
        Finding.objects.filter(held_findings_q(), engagement__in=completed).values_list(
            "engagement_id", flat=True
        )
    )
    categories_by_code = {cat["code"]: cat for cat in categories}
    for engagement in completed:
        for code in CATEGORY_CODES_WITH_CANDIDATES:
            category = categories_by_code[code]
            eligible = _eligible_at(engagement.completed_at, category["years"])
            if now < eligible:
                continue
            if engagement.pk in held_engagement_ids:
                holds.append(
                    {
                        "engagement_number": engagement.engagement_number,
                        "engagement_title": engagement.title_ar,
                        "eligible_at": eligible,
                    }
                )
                continue
            candidates.extend(_category_items(category, engagement, eligible))
    return {"categories": categories, "candidates": candidates, "holds": holds}


def _category_items(category, engagement, eligible):
    code = category["code"]
    start_point = engagement.completed_at
    # يشمل الملغى منطقياً ليطابق دفعة الإتلاف في destruction._item_specs (م-29)
    if code == FINDINGS_RESPONSES:
        findings = Finding.objects.filter(engagement=engagement)
        items = [(finding.pk, _("ملاحظة"), finding) for finding in findings]
        items += [
            (rec.pk, _("توصية"), rec)
            for rec in Recommendation.objects.filter(finding__engagement=engagement)
        ]
        items += [
            (round_.pk, _("جولة متابعة"), round_)
            for round_ in FollowupRound.objects.filter(
                recommendation__finding__engagement=engagement
            )
        ]
        items += [
            (resp.pk, _("رد الإدارة"), resp)
            for resp in ManagementResponse.objects.filter(finding__engagement=engagement)
        ]
        items += [
            (att.pk, _("مرفق رد"), att)
            for att in ResponseAttachment.objects.filter(
                response__finding__engagement=engagement
            )
        ]
    else:
        workpapers = Workpaper.objects.filter(
            procedure__work_program__engagement=engagement
        )
        items = [(wp.pk, _("ورقة عمل"), wp) for wp in workpapers]
        items += [
            (ev.pk, _("دليل إثبات"), ev)
            for ev in EvidenceFile.objects.filter(workpaper__in=workpapers)
        ]
    return [
        {
            "category_code": code,
            "category_name": category["name"],
            "kind": str(kind),
            "object_id": str(pk),
            "engagement_number": engagement.engagement_number,
            "start_point": start_point,
            "eligible_at": eligible,
        }
        for pk, kind, _obj in items
    ]
