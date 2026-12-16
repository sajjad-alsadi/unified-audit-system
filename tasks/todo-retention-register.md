# قائمة تنفيذ PR 6 — `retention-register` (M6-03a)

- [x] 1. عرض قرارات D-04..D-07 (المقترح من PRD §8.5) على المالك واعتمادها، ثم قيدها في `tasks/decisions-m6-m8.md` + قيد إغلاق D-10/D-11 المتأخر. ✅ (2026-12-16، وصلاحية العرض = `retention.review`)
- [x] 2. كتابة المواصفة `docs/specs/retention.md` (النطاق، رسم العلاقات، المصفوفة، القاعدة المحافظة). ✅
- [x] 3. الاختبارات الحمراء: `tests/test_retention_register.py` (18 اختبارًا — حجز مباشر/غير مباشر، رفع الحجز، علاقات تابعة، اختلاف الفئات، لا حذف تلقائي، صلاحيات، ar/en) + تحديث `tests/test_seeds.py` والمصفوفات الثابتة. ✅
- [x] 4. التطبيق `apps/retention/`: نموذج `RetentionCategory` + ترحيل بذر فئات D-04 + `service.py::build_candidates` (قراءة فقط). ✅
- [x] 5. العرض: `views.py` + `urls.py` + `config/urls.py` + قالب `templates/retention/register.html` + رابط nav مشروط + أيقونة archive + nav_label. ✅
- [x] 6. التوثيق: `docs/specs/README.md` + `CHANGELOG.md`. ✅
- [x] 7. الترجمات: إلحاق msgids + `python scripts/po_tools.py compile locale/en/LC_MESSAGES/django.po`. ✅
- [ ] 8. التحقق الشامل: `check` + `makemigrations --check --dry-run` + المجموعة الكاملة → Commit برسالة عربية → Push → Draft PR → متابعة CI حتى الخضرة.
