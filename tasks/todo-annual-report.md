# تودو M6-06 — التقرير السنوي للتدقيق الداخلي (PR 8)

> الشرط الإجرائي: لا تنفيذ قبل اعتماد المالك للخطة (`tasks/plan-annual-report.md`) وإغلاق D-08.

1. [x] **D-08:** عرض الخيارات على المالك — **اعتمد المالك الخيار (ب)**: بلا صلاحيات جديدة (الكتابة عبر `report.create`، الاعتماد عبر `report.approve`، مع قيد `approved_by ≠ prepared_by`).
2. [x] إغلاق D-08 في `tasks/decisions-m6-m8.md` بصياغة الاعتماد الفعلي + تحديث الخطة (commit توثيقي).
3. [x] اختبارات حمراء: `tests/test_annual_report.py` (17 اختبارًا) — تأكد الفشل (ImportError) قبل التنفيذ ثم الخضرة الكاملة.
4. [x] النوع والكتالوج: `ReportType.ANNUAL_INTERNAL_AUDIT` + مدخل `CATALOG` (ANNUAL/المدير المفوض/PDF) + ترحيل `0003_alter_periodicreport_report_type_annualauditopinion`.
5. [x] نموذج `AnnualAuditOpinion` (OneToOne/body/prepared_by/approved_by/approved_at) + CheckConstraint فصل المهام + حارس تجميد + ترحيل.
6. [x] قيد الحالة: رفض under_review → approved للتقرير السنوي دون رأي مكتمل (في `PeriodicReport.save()`) + رسالة في `report_approve` بدل 500.
7. [x] الخدمات والمسارات: `save_annual_opinion`/`approve_annual_opinion` (فصل المهام 403) + `annual_opinion_write`/`annual_opinion_approve` + أحداث `annual_opinion_saved`/`annual_opinion_approved`.
8. [x] المؤشرات: `_annual_extras` في `pdf.py` يضم `compute_kpis(year, quarter=None)` والرأي المعتمد وخطة Y+1 — اللقطة في نسخة الإصدار الموقّعة (append-only قائم).
9. [x] خطة السنة التالية: عرض علاقة `AnnualPlan` الفعّالة لسنة Y+1 (تفاصيل + PDF) بلا نسخ، و«غير مرتبطة» عند الغياب.
10. [x] القوالب: قسم الرأي وخطة Y+1 في `report_detail.html` (للنوع السنوي فقط) + `annual_opinion_form.html` + أقسام السنوي في قالب PDF + CSS معرفة.
11. [x] الصلاحيات: **لا صلاحيات جديدة (D-08 خيار ب)** — مصفوفة seed_roles بلا تغيير (الإجمالي يبقى 35)؛ اختبار test_seeds يبقى كما هو.
12. [x] التوثيق: `docs/specs/reporting.md` (§3.3 + صف الكتالوج §3.1 + report_type + تحديث §1.2) + `docs/specs/README.md` (v1.1) + `CHANGELOG.md`. PRD §9.2 بلا تغيير (بلا صلاحيات جديدة — D-08 خيار ب).
13. [x] الترجمات: 38 msgid جديدة إلى `locale/en/.../django.po` + `po_tools.py compile` (اختبار تغطية i18n أخضر).
14. [x] التحقق الشامل: المجموعة الكاملة 1492 اختبارًا — OK (skipped=13) بعد إصلاح مطابقة اتفاقية data-variant="destructive" في test_ui_components.
15. [x] Commit عربي (5 commits) + push إلى `vibe/annual-report-79abad` + Draft PR #109 + الإبلاغ بالرابط + متابعة CI حتى الخضرة.
