# قائمة تنفيذ — إصلاح تهيئة المدير الأول بدور sysadmin (M0-01 / البند 0.1)

> المرجع: `tasks/plan-first-admin-sysadmin.md`. الفرع: `vibe/first-admin-sysadmin-79abad`.

- [x] 1. اختبارات أولاً (أحمر): تحديث `test_seed_first_admin_once_only` ليطالب بدور `sysadmin`، وإضافة `test_first_admin_can_create_app_admin` (قاعدة جديدة ← `seed_roles` ← `seed_first_admin` ← يملك `users.manage` ويُنشئ حسابًا بدور `sysadmin`).
- [x] 2. إصلاح `seed_first_admin.py` (أخضر): الدور `sysadmin` + تحديث النصوص.
- [x] 3. توثيق: `docs/deployment.md` و`README.md` — المدير الأول بدور `sysadmin`.
- [x] 4. تسجيل إغلاق D-01 في `tasks/decisions-m6-m8.md`.
- [x] 5. الحزمة الكاملة `DEBUG=1 SECRET_KEY=test python manage.py test tests` خضراء.
- [x] 6. `check` و`check --deploy` و`makemigrations --check --dry-run` نظيفة.
- [x] 7. `CHANGELOG.md` + فرع وDraft PR.
