# قائمة تنفيذ PR 6 — `retention-register` (M6-03a)

- [ ] 1. عرض قرارات D-04..D-07 (المقترح من PRD §8.5) على المالك واعتمادها، ثم قيدها في `tasks/decisions-m6-m8.md` + قيد إغلاق D-10/D-11 المتأخر.
- [ ] 2. كتابة المواصفة `docs/specs/retention.md` (النطاق، رسم العلاقات، المصفوفة، القاعدة المحافظة).
- [ ] 3. الاختبارات الحمراء: `tests/test_retention_register.py` (حجز مباشر/غير مباشر، رفع الحجز، علاقات تابعة، اختلاف الفئات، لا حذف تلقائي، صلاحيات، ar/en) + تحديث `tests/test_seeds.py` والمصفوفات الثابتة إن قُررت صلاحية جديدة.
- [ ] 4. التطبيق `apps/retention/`: نموذج `RetentionCategory` + ترحيل بذر فئات D-04 + `service.py::build_candidates` (قراءة فقط).
- [ ] 5. العرض: `views.py` + `urls.py` + `config/urls.py` + قالب `templates/retention/register.html` + رابط nav مشروط.
- [ ] 6. التوثيق: `docs/specs/README.md` + `CHANGELOG.md`.
- [ ] 7. الترجمات: إلحاق msgids + `python scripts/po_tools.py compile locale/en/LC_MESSAGES/django.po`.
- [ ] 8. التحقق الشامل: `check` + `makemigrations --check --dry-run` + المجموعة الكاملة (الأساس 1428/skipped=13) → Commit برسالة عربية → Push → Draft PR → متابعة CI حتى الخضرة.
