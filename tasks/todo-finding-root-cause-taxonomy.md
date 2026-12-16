# قائمة تنفيذ — M7-01 `finding-root-cause-taxonomy`

> الخطة: `tasks/plan-finding-root-cause-taxonomy.md`. قرارات D-12/D-13 مغلقة (2026-12-16).

- [x] 1. اختبارات تفشل أولًا: `tests/test_root_cause_taxonomy.py` (البذر، إلزامية الإنشاء، رفض «غير مصنف» جديدًا، السماح للتاريخي، رفض الإرجاع إلى «غير مصنف»، النموذج/الاستيراد، مؤشر التكرار، `ar/en`).
- [x] 2. نموذج `RootCauseCategory` + هجرة البذر والإسناد والتقييد non-null.
- [x] 3. `Finding.root_cause_category` + قواعد `clean()`.
- [x] 4. `FindingForm` (إلزامية + استثناء «غير مصنف» + إلزام التصنيف عند أول تعديل للتاريخي).
- [x] 5. عرض التصنيف في `finding_detail.html`.
- [x] 6. `reports.importer`: عمود إلزامي + تحقق + تمرير القيمة عند الإنشاء والتحديث + أحداث التدقيق.
- [x] 7. تحديث صفوف القالب في `tests/test_reports_import.py` + اختبار رفض صف بلا تصنيف/برمز غير معروف.
- [x] 8. `apps/findings/services.py::repeat_counts` بمعادلة موثقة + اختباراتها وعزل الجهة.
- [x] 9. المواصفة `docs/specs/findings-recommendations.md` (قسم التصنيف + معادلة التكرار) و`docs/specs/README.md` و`CHANGELOG.md` و`README.md` (عدد الاختبارات).
- [x] 10. i18n: إضافة النصوص إلى `locale/en/LC_MESSAGES/django.po` + `po_tools.py compile`.
- [x] 11. البوابة: الحزمة الكاملة خضراء + `check` + `check --deploy` + `makemigrations --check --dry-run` + `test_design_system` بلا زيادة.
- [ ] 12. Draft PR.
