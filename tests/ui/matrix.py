"""مصفوفة تغطية الواجهة (G3/G4): أي صفحات تُفحص، ببيانات من أي كائنات، وبأي أدوار وأنماط عرض.

- الصفحات بلا معاملات تدخل تلقائياً من سجل المسارات (route_kinds.py).
- الصفحات بمعاملات تحتاج مزوّد بيانات في PARAMS، أو استثناءً مكتوباً بسببه في EXEMPT_PAGES؛
  وإلا يفشل tests/ui/test_matrix_registry.py (فلا يهرب مسار بالصدفة).
- صفحات المصادقة تُسجَّل طريقة الوصول إليها في AUTH_ENTRY.
"""
from dataclasses import dataclass

from django.urls import reverse

from tests.ui.route_kinds import ROUTE_KINDS
from tests.ui.routes import collect_routes

# ترتيب الأدوار عند البحث عن أعلى دور يرى الصفحة (يُستعمل أول دور تُجيب صفحته بـ200)
ROLE_ORDER = ("head1", "sup1", "aud1", "sys1", "view1", "client1")

# كيف تُفحص كل صفحة مصادقة: anonymous = زائر مجهول؛ journey = تحتاج جلسة معلّقة (تُفحص في اختبارات الرحلة)
AUTH_ENTRY = {
    "accounts:login": "anonymous",
    "accounts:forgot_password": "anonymous",
    "accounts:password_reset": "anonymous",  # برمز غير صالح ← صفحة reset_invalid
    "accounts:login_totp": "journey",
    "accounts:login_recovery": "journey",
    "accounts:mfa_setup": "journey",
    "accounts:mfa_recovery_codes": "journey",
    "accounts:force_change_password": "journey",
}

# صفحات بمعاملات تحتاج حالة غير موجودة في باني البيانات؛ استثناء مكتوب لا إخفاء
EXEMPT_PAGES = {
    "reports:distribution_password": "تحتاج توزيع تقرير بنسخة ملف PDF مولَّدة وكلمة مرور مشفّرة؛ تُغطّى حين يُوسَّع الباني بملفات مؤقتة (P0-ج).",
    "reports:import_batch": "تحتاج دفعة استيراد تقارير من ملف Excel بحالة معاينة؛ تُغطّى حين يُوسَّع الباني بملفات مؤقتة (P0-ج).",
}


def _diverse(items, key, limit):
    """أول عنصر من كل قيمة مختلفة للمفتاح (لتغطية الحالات المختلفة) حتى حد معيّن."""
    seen, out = set(), []
    for item in items:
        k = key(item)
        if k not in seen:
            seen.add(k)
            out.append(item)
        if len(out) == limit:
            break
    return out


def _ordered(model):
    """ترتيب حتمي بحقل زمني/تسلسلي موجود في النموذج (الترتيب بالـUUID غير حتمي ويفسد فهرس الخط الأساس)."""
    names = {f.name for f in model._meta.concrete_fields}
    field = next(f for f in ("created_at", "executed_at", "sequence") if f in names)
    return model.objects.order_by(field)


def _in_progress(d):
    return next(e for e in d.engagements if e.status == "in_progress")


def _p(**kwargs):
    return [kwargs]


def _providers():
    """مزوّدات المعاملات: دالة (dataset) ← قائمة kwargs لـreverse. ترتيبها حتمي ليثبت فهرس الخط الأساس."""
    from apps.auditlog.models import AuditEvent
    from apps.engagements.models import WorkProgram, WorkProgramProcedure
    from apps.findings.models import Recommendation
    from apps.periodic_review.models import Advance, PeriodicReview
    from apps.planning.models import PlanItem
    from apps.rcm.models import RcmTemplateVersion
    from apps.reports.models import PeriodicReport
    from apps.responses.models import ManagementResponse
    from apps.sampling.models import SamplingRun
    from apps.tasks.models import Task
    from apps.txn_analysis.models import TxnBatch
    from apps.workpapers.models import Workpaper

    def sent_to_client(d):
        eligible = [f for f in d.auditee_entity_findings if f.status in ("sent_to_auditee", "awaiting_response")]
        return (eligible or d.auditee_entity_findings)[:2]

    return {
        "universe:entity_detail": lambda d: [{"pk": e.pk} for e in d.entities[:2]],
        "universe:entity_edit": lambda d: _p(pk=d.entities[0].pk),
        "universe:assessment_create": lambda d: _p(entity_pk=d.entities[0].pk),
        "planning:plan_detail": lambda d: _p(pk=d.plan.pk),
        "planning:plan_edit": lambda d: _p(pk=d.draft_plan.pk),  # الخطة غير المسودة تُحوَّل إلى التفاصيل فلا تُفحص صفحة التعديل
        "planning:item_create": lambda d: _p(plan_pk=d.plan.pk),
        "planning:item_edit": lambda d: _p(plan_pk=d.plan.pk, pk=_ordered(PlanItem).first().pk),
        "engagements:engagement_detail": lambda d: [{"pk": e.pk} for e in _diverse(d.engagements, lambda e: e.status, 4)],
        "engagements:engagement_edit": lambda d: _p(pk=_in_progress(d).pk),
        "engagements:work_program": lambda d: _p(pk=_ordered(WorkProgram).first().engagement_id),
        "correspondence:entry_detail": lambda d: [{"pk": e.pk} for e in [*d.mail, *d.letters, *d.past_mail, d.composed, d.start_letter]],
        "correspondence:archive_year": lambda d: _p(year=d.past_mail[0].year),
        "correspondence:gap_dismiss": lambda d: _p(pk=d.missing_letter.pk, kind="start"),
        "correspondence:incoming_edit": lambda d: _p(pk=d.mail[0].pk),
        "correspondence:incoming_refer": lambda d: _p(pk=d.past_mail[1].pk),
        "correspondence:ready_edit": lambda d: _p(pk=d.letters[0].pk),
        "correspondence:letter_edit": lambda d: _p(pk=d.composed.pk),
        "correspondence:template_detail": lambda d: [{"pk": v.pk} for v in d.template_versions],
        "correspondence:template_edit": lambda d: _p(pk=d.template_versions[0].pk),
        "tasks:task_create": lambda d: _p(engagement_pk=_in_progress(d).pk),
        "tasks:task_edit": lambda d: _p(pk=_ordered(Task).first().pk),
        "workpapers:workpaper_create": lambda d: _p(procedure_pk=_ordered(WorkProgramProcedure).first().pk),
        "workpapers:workpaper_detail": lambda d: [{"pk": w.pk} for w in _diverse(_ordered(Workpaper), lambda w: w.status, 3)],
        "workpapers:workpaper_edit": lambda d: _p(pk=d.edit_workpaper.pk),  # مسودة مُعِدّها aud1: غيرها يُحوَّل إلى التفاصيل
        "findings:finding_create": lambda d: _p(engagement_pk=_in_progress(d).pk),
        "findings:finding_detail": lambda d: [{"pk": f.pk} for f in _diverse(d.findings, lambda f: f.status, 4)],
        "findings:finding_edit": lambda d: _p(pk=d.edit_finding.pk),  # مسودة كاتبها aud1: غيرها يُحوَّل إلى التفاصيل
        "findings:recommendation_edit": lambda d: _p(pk=d.edit_finding.pk, recommendation_pk=Recommendation.objects.filter(finding=d.edit_finding).first().pk),
        "responses:auditee_finding_detail": lambda d: [{"finding_pk": f.pk} for f in sent_to_client(d)],
        "responses:response_create": lambda d: [{"finding_pk": f.pk} for f in sent_to_client(d)[:1]],
        "responses:response_detail": lambda d: _p(pk=_ordered(ManagementResponse).first().pk),
        "reports:report_detail": lambda d: [{"pk": r.pk} for r in _ordered(PeriodicReport)[:2]],
        "reports:report_details_edit": lambda d: _p(pk=PeriodicReport.objects.get(report_type="engagement_results").pk),
        "reports:annual_opinion_write": lambda d: _p(pk=PeriodicReport.objects.get(report_type="annual_internal_audit").pk),
        "periodic_review:advance": lambda d: _p(pk=_ordered(Advance).first().pk),
        "periodic_review:advance_action": lambda d: [
            {"pk": _ordered(Advance).first().pk, "action": action} for action in ("review", "note", "settle")
        ],
        "periodic_review:edit": lambda d: _p(pk=_ordered(PeriodicReview).first().pk),
        "auditlog:object_history": lambda d: _p(object_type="engagements.Engagement", object_id=str(d.engagements[0].pk)),
        "auditlog:detail": lambda d: _p(pk=_ordered(AuditEvent).first().pk),
        "rcm:version_detail": lambda d: _p(pk=_ordered(RcmTemplateVersion).first().pk),
        "rcm:engagement_rcm": lambda d: _p(pk=_in_progress(d).pk),
        "sampling:run_create": lambda d: _p(engagement_pk=_in_progress(d).pk),
        "sampling:run_detail": lambda d: _p(pk=_ordered(SamplingRun).first().pk),
        "txn_analysis:batch_detail": lambda d: _p(pk=_ordered(TxnBatch).first().pk),
    }


PARAMS = _providers()


@dataclass(frozen=True)
class MatrixPage:
    route_key: str
    index: int
    path: str

    @property
    def key(self):
        return f"{self.route_key}#{self.index}"


def matrix_plan(dataset=None):
    """قائمة الصفحات المخطَّط فحصها. بلا dataset: الصفحات بلا معاملات فقط؛ معه: تُضاف صفحات المعاملات."""
    routes = {r.key: r for r in collect_routes()}
    plan = []
    for key, kind in sorted(ROUTE_KINDS.items()):
        if kind != "page":
            continue
        if "<" not in routes[key].pattern:
            plan.append(MatrixPage(key, 0, reverse(key)))
        elif dataset is not None and key in PARAMS:
            for i, kwargs in enumerate(PARAMS[key](dataset)):
                plan.append(MatrixPage(key, i, reverse(key, kwargs=kwargs)))
    return plan


def landed_on_requested(requested_path, final_url, locale_prefix=""):
    """هل بقي المتصفح في الصفحة المطلوبة؟ 200 بعد تحويل إلى صفحة أخرى لا تعني أن المطلوبة فُحصت."""
    from urllib.parse import urlsplit

    return urlsplit(final_url).path == f"{locale_prefix}{requested_path}"


def compare_with_baseline(current, base):
    """يقارن نتيجة المصفوفة بخط الأساس ويعيد (worse, better): قائمتا سطور نصية.

    كل خانة إمّا {"role", "checks"} لصفحة أجابت 200، أو {"status"} لصفحة لم تُجب 200.
    دالة نقية تُثبَت بقصاصات اصطناعية في الحزمة العادية بلا متصفح (tests/ui/test_matrix_compare.py).
    """
    worse, better = [], []
    for variant in current.keys() | base.keys():
        cur, old = current.get(variant, {}), base.get(variant, {})
        for key in cur.keys() | old.keys():
            c, o = cur.get(key), old.get(key)
            if c is None or o is None:
                (worse if o is None else better).append(f"{variant} {key}: {'صفحة جديدة غير مسجَّلة في الخط الأساس' if o is None else 'صفحة لم تعد في المصفوفة'}")
                continue
            if ("status" in c) != ("status" in o):
                (worse if "status" in c else better).append(f"{variant} {key}: {'أصبحت غير متاحة' if 'status' in c else 'صارت متاحة'} ({o.get('status', 200)} → {c.get('status', 200)})")
                continue
            if "status" in c:
                if c["status"] != o["status"]:  # الرمز الأعلى أسوأ (400 ← 500 أخطرها)؛ وأي تغيّر يوجب قراراً صريحاً
                    (worse if c["status"] > o["status"] else better).append(f"{variant} {key}: تغيّر رمز الاستجابة ({o['status']} → {c['status']})")
                continue
            for check in c["checks"].keys() | o["checks"].keys():
                a, b = c["checks"].get(check, 0), o["checks"].get(check, 0)
                if a > b:
                    worse.append(f"{variant} {key} {check}: {b} ← {a}")
                elif a < b:
                    better.append(f"{variant} {key} {check}: {b} → {a}")
    return worse, better
