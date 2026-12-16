# Todo — PR 7: سير عمل الإتلاف (M6-03b)

- [x] 1. اعتماد المالك للخطة الفرعية وإغلاق القرارات D-18..D-21 (طالب=review، معتمد=head بصلاحية واحدة جديدة، منفّذ=review بلا صلاحية جديدة، دفعة لكل مهمة، حذف صلب بمعاملة، توثيق النسخ).
- [x] 2. كتابة الاختبارات الحمراء (`tests/test_retention_destruction.py`) + تحديثات المصفوفات الثابتة، والتأكد من فشلها قبل التنفيذ.
- [x] 3. النماذج (`DestructionRequest`/`DestructionRecord`) + الترحيلات + محفِّز append-only.
- [x] 4. الخدمة ونقاط النهاية (طلب/اعتماد/رفض/تنفيذ بمعاملة واحدة) + القوالب + nav + أيقونة إن لزم.
- [x] 5. seed_roles (صلاحية واحدة جديدة `retention.approve_destruction` لـ head — 35 إجمالًا) + `test_seeds` + `PRD_9_2_MATRIX`.
- [x] 6. التوثيق (`docs/specs/retention.md` §03b + `docs/deployment.md` D-21 + specs README + CHANGELOG) + الترجمات (48 msgid جديد + po_tools compile).
- [x] 7. التحقق الشامل: `manage.py check` نظيف + `makemigrations --check --dry-run`: No changes detected + المجموعة الكاملة 1475 اختبارًا OK (skipped=13).
- [x] 8. Commit `b2fead0` برسالة عربية + Push + Draft PR #108 + متابعة CI: كل الفحوص خضراء (CodeQL، codeql، image-scan، tests 17m45s، tests-postgres 20m3s).
