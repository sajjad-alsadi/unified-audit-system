# قائمة تنفيذ — لوحة مؤشرات السجل الدوري والتصدير (ق6 — v1.1)

- [x] 1. إقفال القرارات م1–م4 في مواصفة `periodic-review.md` §8 (الحالة → ✅ معتمدة v1.1) وتحديث فهرس المواصفات.
- [x] 2. `compute_periodic_review_summary` في `apps/reports/services.py` (بطاقات + 3 توزيعات + اتجاه شهري).
- [x] 3. قسم مؤشرات السجل في `templates/reports/kpi_dashboard.html` وتمريره من `kpi_dashboard` في `apps/reports/views.py`.
- [x] 4. عرض `review_export` + مسار `export/` + زر التصدير في قائمة السجل.
- [x] 5. إلحاق الترجمات الإنجليزية الجديدة + compile.
- [x] 6. اختبارات `tests/test_periodic_review_analytics.py`.
- [x] 7. الحزمة الكاملة + `makemigrations --check` + `pip-audit`.
- [x] 8. التوثيق: CHANGELOG + README (عدد الاختبارات) + إقفال الخطة والقائمة.
- [x] 9. commits ودفع وتحديث PR #31 ومراقبة CI.
