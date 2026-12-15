# قائمة تنفيذ: التحقق من سلسلة التدقيق وسلامة الأدلة بعد الاستعادة (M6-04 — PR 4)

- [x] 1. اختبارات TDD حمراء: `tests/test_verify_media_integrity.py` + `tests/test_restore_verification_wiring.py`
- [x] 2. تنفيذ أمر `verify_media_integrity` في `apps/core/management/commands/`
- [x] 3. تمديد `scripts/restore_test.sh` (شبكة مؤقتة + حل الصورة + تشغيل الأمرين + cleanup + تفصيل النجاح)
- [x] 4. توثيق `docs/deployment.md` §3.8
- [x] 5. الترجمات (إلحاق يدوي للـ .po + compile عبر po_tools)
- [x] 6. `docs/specs/README.md` + CHANGELOG (بعد أول `## [غير منشور]`)
- [x] 7. التحقق: اختبارات مستهدفة خضراء + المجموعة الكاملة + check + makemigrations --check + sh -n
- [ ] 8. Commit + Push + Draft PR + متابعة CI
