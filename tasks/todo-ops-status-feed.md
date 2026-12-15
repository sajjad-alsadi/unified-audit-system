# قائمة تنفيذ PR 2: تغذية الحالة التشغيلية `ops-status-feed` (M6 — PR 2)

- [x] 1. تطبيق `ops` جديد + نموذج `OpsStatus` (مكوِّن فريد، ok/failed/unknown، مصدر، وصف، وقت) + خدمة upsert مع حدث تدقيق `ops_status_recorded` + الهجرة.
- [x] 2. أمر `record_ops_status` بتحقق صارم: مكوِّنات معروفة فقط وحالات صالحة فقط.
- [x] 3. اختبارات أولًا (TDD أحمر): `tests/test_ops_status.py` — قبول/رفض، upsert، حدث التدقيق، فحص السلسلة ok/failed، notifications_scan ok/failed، محتوى السكربتات، `ar/en`.
- [x] 4. استدعاءات السكربتات: `backup.sh` (ok/failed عبر فخ EXIT)، `restore_test.sh` (ok بعد النجاح بوصف RTO / failed في `fail()`)، `scripts/ntp_check.sh` جديد (chronyc tracking).
- [x] 5. داخل التطبيق: `check_audit_chain` و`notifications_scan` يسجّلان حالتهما.
- [x] 6. التوصيل: `INSTALLED_APPS` وAGENTS §1 (14→15) و`docs/specs/ops.md` وصف `docs/specs/README.md` (⏳→✅) و`docs/deployment.md` (جدولة ntp_check).
- [x] 7. الترجمات يدويًا في `.po` ثم `scripts/po_tools.py compile` (حارس الكتالوج).
- [x] 8. CHANGELOG بعد أول «[غير منشور]».
- [x] 9. التحقق: الاختبارات الجديدة خضراء + الحزمة الكاملة + `check --deploy` + `makemigrations --check`.
