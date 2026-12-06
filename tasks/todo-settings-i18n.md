# قائمة تنفيذ — وحدة الإعدادات المركزية والترجمات والقوائم المرجعية (الوحدة 3 — v1.0)

- [x] 1. إقفال القرارات س1–س4 في مواصفة `settings-i18n.md` (الحالة → ✅ معتمدة v1.0) وتحديث فهرس المواصفات.
- [x] 2. `apps/settings_i18n` (models بـ`SystemSettings.load()` و`OfficialHoliday` و`WORKING_WEEKDAYS` + forms + views + urls) + الإضافة إلى `INSTALLED_APPS` في `config/settings.py` + تضمين `settings/` في `config/urls.py` + الترحيلات.
- [x] 3. قالب `templates/settings_i18n/settings_page.html` + رابط «الإعدادات» في `templates/base.html` بشرط `settings.edit` (بعد رابط الإدارة).
- [x] 4. رموز الأحداث الثلاثة في `apps/auditlog/labels.py` + إلحاق الترجمات الإنجليزية الجديدة + compile.
- [x] 5. اختبارات `tests/test_settings_views.py` (الصلاحيات، الحفظ والحدث، singleton، رفض التكرار والفراغ، إضافة/حذف عطلة وأحداثها، المساران ar/en، فلتر السنة).
- [x] 6. الحزمة الكاملة + `check` + `makemigrations --check` + `pip-audit` + حارس نظام التصميم.
- [x] 7. التوثيق: CHANGELOG + README (عدد الاختبارات) + فهرس المواصفات (✅ منفَّذة — PR #33) + إقفال الخطة والقائمة.
- [x] 8. commits ودفع وتحديث PR #33 وجاهزيته ومراقبة CI.
