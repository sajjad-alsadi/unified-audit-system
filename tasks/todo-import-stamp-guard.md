# قائمة تنفيذ البند 0.4: حارس `historically_imported` (M0-01 — P2)

- [x] 1. اختبارات RED: رفض الضبط خارج سياق المستورد (إنشاء + انتقال)، سماح داخل السياق، سماح التصفير.
- [x] 2. GREEN: `allow_historical_import()` في `apps/findings/models.py` + حارس في `Finding.save()`.
- [x] 3. تغليف `commit_batch` في `apps/reports/importer.py` بالسياق.
- [x] 4. الحزمة الكاملة + `check --deploy` + `makemigrations --check --dry-run` (تُستكمل بعد نجاح الحزمة).
- [x] 5. `CHANGELOG.md` + فتح Draft PR.
