# مهام: لوحة الصحة التشغيلية (M6-05 — PR 5)

- [x] 1. اختبارات حمراء: `tests/test_health_dashboard.py` + توسعة `tests/test_seeds.py` والتحقق من فشلها.
- [x] 2. التنفيذ: `apps/ops/health.py` + `views.py` + `urls.py` + `config/urls.py`.
- [x] 3. القالب/CSS/nav/الأيقونة: `templates/ops/health.html` + badge variants success/warning + رابط base.html + heart-pulse sprite.
- [x] 4. seed_roles: `system.health_view` (PERMISSIONS + ADMIN_PERMISSIONS + MATRIX).
- [x] 5. التوثيق: docs/specs/ops.md + docs/deployment.md + specs README + CHANGELOG.
- [x] 6. الترجمات: locale/en + po_tools compile.
- [x] 7. التحقق الشامل: المجموعة الكاملة + `manage.py check` + `makemigrations --check --dry-run`.
- [x] 8. Commit + Push + Draft PR + متابعة CI.
