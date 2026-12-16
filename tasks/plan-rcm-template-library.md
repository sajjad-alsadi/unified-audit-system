# خطة M8-01/02 — مكتبة قوالب RCM

مرجع القرار: D-17 في [`tasks/decisions-m6-m8.md`](decisions-m6-m8.md)؛ PRD §9.3/§9.4.

## النطاق
- تطبيق جديد `apps/rcm`: `RcmTemplate` ← `RcmTemplateVersion` (draft/under_review/reviewed/approved) ← `RcmRisk` ← `RcmControl` ← `RcmTestProcedure`.
- نسخ عميق إلى المهمة: `EngagementRisk/EngagementControl/EngagementProcedure` بمراجع `source_*` وقيود فريدة.
- ربط الملاحظات بالضوابط (`FindingControlLink`) وربط إجراءات برنامج العمل بإجراءات الاختبار المنسوخة.
- تقرير إخفاق الضوابط (تجميعات قراءة فقط).

## القرارات المعتمدة (D-17)
- الصلاحيات: `rcm.author` (head+supervisor)، `rcm.review` (head+supervisor)، `rcm.approve` (head فقط).
- فصل المهام: المراجع ≠ منشئ النسخة (تحقق خدمة)؛ المعتمد ≠ منشئ القالب (قيد قاعدة بيانات).
- النسخة المعتمدة مجمّدة — أي تعديل يعني إصداراً جديداً (`new_draft_from` من معتمدة فقط).
- النسخ إلى المهمة مرة واحدة لكل (نسخة، مهمة) وبمرجع مصدر، ومستقلة تماماً عن القالب بعد النسخ.

## خطوات التنفيذ
1. [x] نماذج `apps/rcm/models.py` + ترحيلات (بما فيها حقل `WorkProgramProcedure.rcm_procedure` في `apps/engagements`).
2. [x] خدمات `apps/rcm/services.py` (سير الحياة، النسخ العميق، الروابط، تقرير الإخفاق).
3. [x] عروض ومسارات (14 مساراً) وقوالب (قائمة القوالب، تفاصيل النسخة، مصفوفة المهمة، تقرير الإخفاق).
4. [x] `seed_roles`: `rcm.author/rcm.review/rcm.approve` + منح supervisor.
5. [x] اختبارات `tests/test_rcm.py` (21) + تحديث `tests/test_seeds.py`.
6. [x] رابط «مصفوفة الرقابة» من تفاصيل المهمة.
7. [x] i18n (django.po + تجميع .mo) والتحقق من الحراس (i18n/design/spacing/responsive).
8. [x] التوثيق: `docs/specs/rcm.md` + صف في `docs/specs/README.md` + CHANGELOG.

## معايير الإنجاز
- الحزمة الكاملة `tests` خضراء + `makemigrations --check` + `check --deploy`.
- تقرير نهائي بالفرع والPR.
