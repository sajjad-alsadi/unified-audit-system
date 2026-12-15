# قائمة تنفيذ البند 0.6: التحقق من `tests-postgres` في CI (M0-01)

- [x] 1. التحقق من وجود وظيفة `tests-postgres` في `.github/workflows/tests.yml` مع `UAS_TEST_POSTGRES_*`.
- [x] 2. فحص سجل تشغيل main الأخير (49457406350): اختبارات التكامل الأربعة `ok` في `tests-postgres`، والمجموع 1362 — OK.
- [x] 3. فحص سجل وظيفة `tests` في نفس التشغيل: نفس الاختبارات `skipped` (سلوك متوقع على sqlite).
- [x] 4. توثيق النتيجة في `CHANGELOG.md` (لا تغيير شيفرة مطلوب).
