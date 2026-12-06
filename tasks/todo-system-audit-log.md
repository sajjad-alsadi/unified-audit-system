# قائمة تنفيذ — وحدة سجل تدقيق النظام (الوحدة 2 — v1.0)

- [x] 1. إقفال القرارات س1–س4 في مواصفة `system-audit-log.md` (الحالة → ✅ معتمدة v1.0) وتحديث فهرس المواصفات.
- [x] 2. `apps/auditlog/views.py` (`log_list`/`log_detail`/`log_export` بصرية `auditlog.view` وترقيم 50 وفلاتر) + `apps/auditlog/urls.py` + التضمين في `config/urls.py`.
- [x] 3. قاموس تسميات الأحداث (80 رمزًا) مع سقوط آمن إلى الرمز الخام.
- [x] 4. قالبا `log_list.html` و`log_detail.html` + رابط «سجل التدقيق» في `templates/base.html` بشرط `auditlog.view`.
- [x] 5. إلحاق الترجمات الإنجليزية الجديدة + compile.
- [x] 6. اختبارات `tests/test_auditlog_views.py` (الصلاحيات، الفلاتر، التفاصيل، التصدير، ثبات القراءة).
- [x] 7. الحزمة الكاملة + `check` + `makemigrations --check` + `pip-audit` + حارس التصميم.
- [x] 8. التوثيق: CHANGELOG + README (عدد الاختبارات) + فهرس المواصفات (✅ منفَّذة — PR #32) + إقفال الخطة والقائمة.
- [x] 9. commits ودفع وتحديث PR #32 وجاهزيته ومراقبة CI.
