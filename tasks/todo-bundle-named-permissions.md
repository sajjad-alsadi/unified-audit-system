# قائمة تنفيذ — استبدال شرط role.code في engagement_bundle (M0-01 / البند 0.2)

> المرجع: `tasks/plan-bundle-named-permissions.md`. الفرع: `vibe/bundle-named-permissions-79abad`.

- [x] 1. أحمر: الصلاحيتان في `PRD_9_2_MATRIX` (`tests/test_role_matrix.py`) + اختبار مصفوفة الحزمة في `tests/test_seeds.py` — فشل قبل التعديل.
- [x] 2. أخضر: `seed_roles.py` (الصلاحيتان + المصفوفة) و`engagement_bundle` (المُزيّن + النطاق).
- [x] 3. `tests/test_bundle_idor.py` خضراء بلا تعديل.
- [x] 4. مصفوفة PRD 9.2: صف تصدير الحزمة.
- [x] 5. الحزمة الكاملة `DEBUG=1 SECRET_KEY=test python manage.py test tests` خضراء.
- [x] 6. `check` و`check --deploy` و`makemigrations --check --dry-run` نظيفة.
- [x] 7. `CHANGELOG.md` + Draft PR.
