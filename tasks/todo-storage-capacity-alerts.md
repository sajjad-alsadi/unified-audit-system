# قائمة تنفيذ PR 1: تنبيهات السعة `storage-capacity-alerts` (M6-02)

- [x] 1. قرار D-09: فجوة إعادة التسلح = 5 نقاط مئوية (إعادة تسلح 70 دون 65، وإعادة تسلح 85 دون 80) — توثيقه في `tasks/decisions-m6-m8.md`.
- [x] 2. اختبارات أولاً (TDD أحمر): `tests/test_storage_capacity.py` — دون 70، =70 بالضبط، >70، =85 بالضبط، 70→85، تعافٍ (دون 80 ثم دون 65) ثم عبور جديد، تشغيل متكرر بلا تكرار، فشل القراءة (حالة failed + حدث واحد + لا قيمة مضللة)، المستلمون sysadmin فقط، الأمر الدوري، مسار `ar/en`.
- [x] 3. نموذج `StorageCapacityState` + أحداث `Event` الثلاثة + الهجرة (choices).
- [x] 4. `scan_storage_capacity` في `scan.py` ضمن `run_scan` بآلة حالة وفجوة D-09 ومستلمي `sysadmin`.
- [x] 5. شريط «آخر فحص للسعة» لمستخدمي `sysadmin` في صفحة قائمة التنبيهات.
- [x] 6. تحديث `docs/specs/notifications.md` إلى v1.1 وصف الوحدة في `docs/specs/README.md` وإغلاق D-09.
- [x] 7. الترجمات يدوياً في `.po` ثم `scripts/po_tools.py compile` (حارس الكتالوج).
- [x] 8. CHANGELOG بعد أول «[غير منشور]».
- [ ] 9. التحقق: الاختبارات الجديدة خضراء + الحزمة الكاملة + `check --deploy` + `makemigrations --check`.
