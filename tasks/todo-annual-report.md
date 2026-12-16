# تودو M6-06 — التقرير السنوي للتدقيق الداخلي (PR 8)

> الشرط الإجرائي: لا تنفيذ قبل اعتماد المالك للخطة (`tasks/plan-annual-report.md`) وإغلاق D-08.

1. [ ] **D-08:** عرض الخيار المقترح (أ): `report.opinion_write` (supervisor/head) + `report.opinion_approve` (head) + قيد `approved_by ≠ prepared_by` — وانتظار اعتماد المالك.
2. [ ] إغلاق D-08 في `tasks/decisions-m6-m8.md` بصياغة الاعتماد الفعلي + commit توثيقي.
3. [ ] اختبارات حمراء: `tests/test_annual_report.py` (البنود 1–10 في الخطة §4) + توسعة `tests/test_seeds.py` — تشغيل مؤكد للفشل قبل التنفيذ.
4. [ ] النوع والكتالوج: `ReportType.ANNUAL_INTERNAL_AUDIT` + مدخل `CATALOG` (ANNUAL/المدير المفوض/PDF) + ترحيل choices.
5. [ ] نموذج `AnnualAuditOpinion` (OneToOne/body/prepared_by/approved_by/approved_at) + قيد فصل المهام + ترحيل.
6. [ ] قيد الحالة: رفض under_review → approved للتقرير السنوي دون رأي مكتمل (في `PeriodicReport.save()`).
7. [ ] الخدمات والمسارات: حفظ/تعديل الرأي (قبل الاعتماد) واعتماده (بعد فصل المهام) + تجميد النص بعد الاعتماد + audit record.
8. [ ] المؤشرات: سياق `build_report_context` للتقرير السنوي يضم `compute_kpis(year, quarter=None)` واللقط في نسخة الإصدار الموقّعة.
9. [ ] خطة السنة التالية: عرض علاقة `AnnualPlan` الفعّالة لسنة Y+1 (تفاصيل + PDF) بلا نسخ، و«غير مرتبطة» عند الغياب.
10. [ ] القوالب: قسم الرأي في `report_detail.html` (للنوع السنوي فقط) + نموذج كتابة/اعتماد + حراس الجودة (sr-only/scope/data-label/CSS معرفة).
11. [ ] الصلاحيات: `seed_roles.py` (صلاحيتان؛ الإجمالي 37) + مصفوفة PRD 9.2 + `tests/test_seeds.py` + `test_role_matrix.py` إن لزم.
12. [ ] التوثيق: `docs/specs/reporting.md` (الكتالوج + قسم السنوي) + PRD §9.2 + `docs/specs/README.md` + `CHANGELOG.md`.
13. [ ] الترجمات: msgid الجديدة إلى `locale/en/.../django.po` + `po_tools.py compile` (اختبار i18n أخضر).
14. [ ] التحقق الشامل: `check` + `makemigrations --check` + المجموعة الكاملة عبر nohup (الأساس 1475، skipped=13).
15. [ ] Commit عربي + push إلى `vibe/annual-report-79abad` + Draft PR (HEREDOC، بلا سطر Closes) + الإبلاغ بالرابط + متابعة CI حتى الخضرة ومعالجة أي فشل.
