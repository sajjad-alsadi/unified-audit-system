# قائمة تنفيذ — هجرة تصحيح عزو اعتماد الملاحظات المستوردة سابقاً (M0-01 / البند 0.3)

- [ ] 1. كتابة الاختبارات أولاً (RED): تصحيح عزو إنشاء/تحديث، حفظ الاعتماد المشروع اللاحق، حفظ معتمد مختلف، حفظ مُعلَّم تاريخياً مسبقاً، حفظ اعتماد تغيّر بعد الاستيراد، batch_id مفقود، idempotency.
- [ ] 2. تنفيذ `apps/findings/import_attribution.py::correct_legacy_imported_approvals()` (GREEN).
- [ ] 3. هجرة `0008_correct_imported_findings_approver` تفوّض للدالة (RunPython + noop عكسي).
- [ ] 4. توثيق القرار في `tasks/plan-import-approver-migration.md` (تم ضمن الملف) + CHANGELOG.
- [ ] 5. جولة كاملة + `check` + `check --deploy` + `makemigrations --check --dry-run`.
