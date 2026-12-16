# Todo — PR 7: سير عمل الإتلاف (M6-03b)

- [x] 1. اعتماد المالك للخطة الفرعية وإغلاق القرارات D-18..D-21 (طالب=review، معتمد=head بصلاحية واحدة جديدة، منفّذ=review بلا صلاحية جديدة، دفعة لكل مهمة، حذف صلب بمعاملة، توثيق النسخ).
- [ ] 2. كتابة الاختبارات الحمراء (`tests/test_retention_destruction.py`) + تحديثات المصفوفات الثابتة، والتأكد من فشلها قبل التنفيذ.
- [ ] 3. النماذج (`DestructionRequest`/`DestructionRecord`) + الترحيلات + محفِّز append-only.
- [ ] 4. الخدمة ونقاط النهاية (طلب/اعتماد/رفض/تنفيذ بمعاملة واحدة) + القوالب + nav + أيقونة إن لزم.
- [ ] 5. seed_roles (صلاحية واحدة جديدة `retention.approve_destruction` لـ head — 35 إجمالًا) + `test_seeds` + `PRD_9_2_MATRIX` + `EXPECTED_MATRIX`.
- [ ] 6. التوثيق (`docs/specs/retention.md` §03b + `docs/deployment.md` D-21 + specs README + CHANGELOG) + الترجمات (po_tools compile).
- [ ] 7. التحقق الشامل: `manage.py check` + `makemigrations --check --dry-run` + المجموعة الكاملة عبر nohup (الأساس 1447؛ المتوقع +24 تقريبًا).
- [ ] 8. Commit برسالة عربية + Push + Draft PR (نمط HEREDOC) + الإبلاغ فورًا + متابعة CI حتى الخضرة.
