# خطة — هجرة تصحيح عزو اعتماد الملاحظات المستوردة سابقاً (M0-01 / البند 0.3)

## السياق

مراجعة PR #91 (الملاحظة R7 في `tasks/plan-security-hardening-round3.md`) أثبتت أن الكود القديم
لمُنفِّذ الاستيراد (`apps/reports/importer.py::commit_batch` قبل الإصلاح `8c6fa4b`) كان يسند
الاعتماد إلى منفِّذ الاستيراد نفسه:

- مسار الإنشاء: `instance.approved_by = committed_by` و`approved_at = opened_at or timezone.now()`.
- مسار التحديث: `changes["approved_by"] = committed_by` و`changes["approved_at"] = opened_at or timezone.now()`.

الإصلاح في PR #91 أوقف السلوك مستقبلاً (`historically_imported=True` دون اعتماد)، لكنه لم يُصلح
البيانات السابقة. البند 0.3 من خارطة M6–M8 يطلب: **هجرة بيانات** تصحّح الملاحظات المستوردة سابقاً
التي أُسند اعتمادها خطأً إلى منفِّذ الاستيراد (تُحدَّد من أحداث الاستيراد ذات `batch_id`)، أو توثيق
قرار صريح بتركها.

## القرار (معتمد ضمن «موافق» على الخطة — الخيار المقترح الأول)

اعتماد **هجرة بيانات** تصحّح العزو الخاطئ بدل تركه، لأن اعتماداً منسوباً لمستخدم لم يعتمده
ينتهك موثوقية سجل التدقيق وفصل المهام، والبديل (توثيق تركها) يُبقي بيانات مضلِّلة في تقارير
الاعتماد (`findings_approved`).

## معايير الكشف (متحفظة — لا تُمس الاعتمادات المشروعة)

لحدث استيراد (`report_import_finding_created` أو `report_import_finding_updated`) على
`findings.Finding` و`detail.batch_id` غير فارغ، تُصحَّح الملاحظة فقط إذا تحققت كلها:

1. `historically_imported == False` (غير مصحَّحة سابقاً).
2. `status == approved`.
3. `approved_by == actor` للحدث الاستيرادي نفسه (منفِّذ الاستيراد).
4. دليل زمني على أن العزو جاء من الاستيراد لا من اعتماد لاحق مشروع:
   - حدث **تحديث**: `detail["new"]["approved_by"] == str(approved_by_id)` **و**
     `detail["new"]["approved_at"] == approved_at.isoformat()` (الطابع الحالي هو المكتوب بالاستيراد).
   - حدث **إنشاء**: `approved_at <= created_at` للحدث (الطابع زمن الاستيراد؛ أما اعتماد مشروع لاحق
     فيكون `approved_at > created_at` فلا يُمس). حالات `opened_at` مستقبلية تُترك عمداً (تحفُّظ).

## الإجراء

- `historically_imported = True`، `approved_by = None`، `approved_at = None` عبر `queryset.update`
  (بلا مساس بـ `updated_at`).
- قيد `chk_finding_approved_requires_approver` يُستوفى بـ `historically_imported=True`.
- تسجيل حدث تدقيق `finding_import_approver_corrected` لكل ملاحظة مُصحَّحة (فَعّال، بلا actor،
  `username_snapshot=data-migration`) داخل نفس المعاملة.
- المعكوس `noop` (لا يمكن استرجاع عزو كان خطأً من الأساس) — consistent مع `0004_backfill_audit_chain`.

## البنية

- `apps/findings/import_attribution.py` — الدالة `correct_legacy_imported_approvals()` (قابلة
  للاختبار مباشرة، تُرجع عدد الملاحظات المُصحَّحة).
- `apps/findings/migrations/0008_correct_imported_findings_approver.py` — `RunPython` يفوّض للدالة.
- `tests/test_import_attribution.py` — اختبارات أولاً (TDD).

## التحقق

- الاختبارات الجديدة، ثم الجولة الكاملة، ثم `check` / `check --deploy` / `makemigrations --check --dry-run`.
