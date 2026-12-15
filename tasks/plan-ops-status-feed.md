# خطة PR 2 من M6: تغذية الحالة التشغيلية `ops-status-feed` (M6 — PR 2)

> المرجع: `tasks/plan-m6-m8-roadmap.md` (M6 PR 2 وM6-05) و`tasks/todo-m6-m8-roadmap.md` (PR 2) و`tasks/decisions-m6-m8.md`.
> المرجع الحاكم: PRD v0.7 — 4.7 (لوحة المؤشرات)، 9.2 (`system.health_view` — لاحقًا في PR 5)، قرار س11.2.

## المطلوب (من الخارطة والتو-دو)

1. وحدة جديدة `ops` (التطبيق الوحيد الجديد في M6–M8) مع صف في `docs/specs/README.md` وتحديث AGENTS §1.
2. نموذج `OpsStatus` + أمر إدارة `record_ops_status` (مكوِّن، حالة، وقت، وصف قصير، مصدر).
3. استدعاء الأمر من: `scripts/backup.sh`، `scripts/restore_test.sh` (من جهة الإنتاج بعد الاختبار المعزول)، فحص السلسلة `check_audit_chain`، فحص NTP، cron `notifications_scan`.
4. اختبارات: قبول مكوِّنات معروفة فقط، رفض حالة غير صالحة، حدث تدقيق.

## التصميم (8 نقاط)

1. **التطبيق** `apps/ops` بلا urls/views — كتابة فقط عبر الأوامر والخدمة؛ القراءة لصفحة الصحة تأتي في PR 5 (D-11).
2. **نموذج `OpsStatus`**: صف واحد لكل مكوِّن (upsert) — `component` (فريد)، `status` (`ok`/`failed`/`unknown`)، `source` (نص ≤64: اسم السكربت/الأمر)، `detail` (وصف قصير ≤255: مثل طابع النسخة أو RTO المقاس)، `checked_at` (وقت المراقبة). `unknown` قيمة افتراضية صالحة يكتبها المشغّل عند الشك؛ غياب الصف = `unknown` ضمنيًا في PR 5 (غياب البيانات ≠ نجاح).
3. **قائمة المكوِّنات المعروفة** `Component` (TextChoices): `backup`، `restore_test`، `audit_chain`، `ntp`، `notifications_scan`، و`clamav` (محجوز لمهام PR 3). الأمر يرفض أي مكوِّن آخر ويرفض أي حالة خارج القائمة الثلاث.
4. **خدمة `record_status`** في `apps/ops/service.py`: `update_or_create` على `component` ثم حدث تدقيق واحد `ops_status_recorded` عبر `apps.auditlog.service.record` داخل `transaction.atomic` (تفصيل: المكوِّن والحالة والمصدر والوصف) — وفق «حدث تدقيق» في التو-دو. فشل حدث التدقيق يُفشل (سلوك سجل التدقيق القياسي).
5. **الأمر** `manage.py record_ops_status --component X --status ok|failed|unknown --source S --detail "..."` — تحقق صارم قبل أي كتابة (CommandError على مكوِّن غير معروف أو حالة غير صالحة).
6. **السكربتات على المضيف**: كلها تستدعي عبر `docker compose exec -T web python manage.py record_ops_status ...` داخل دالة `record_status()` غير قاطعة (`|| true` — فشل التسجيل لا يُفشل السكربت ولا يُخفي نتيجته):
   - `backup.sh`: نجاح → `ok` بوصف طابع النسخة؛ أي خروج غير صفري → `failed` (عبر فخ EXIT).
   - `restore_test.sh` (من جهة الإنتاج بعد انتهاء الاختبار المعزول): نجاح → `ok` بوصف RTO المقاس؛ `fail()` يسجل `failed` قبل الخروج.
   - `scripts/ntp_check.sh` (جديد): `chronyc tracking` — `Leap status: Normal` → `ok`، غير ذلك/فشل الأمر → `failed`؛ يُجدول cron وفق `docs/deployment.md`.
7. **داخل التطبيق**: `check_audit_chain` يسجل `audit_chain` (`ok` مع عدد الأحداث؛ `failed` مع موقع الكسر قبل رفع CommandError)؛ `notifications_scan` يسجل `notifications_scan` (`ok`/`failed` مع العدّادات) — cron الموجود يغطي التوقيت دون جدولة جديدة.
8. **خارج النطاق**: صفحة الصحة والصلاحية `system.health_view` وعتبات القِدَم (D-10/D-11 → PR 5)؛ ClamAV (PR 3)؛ أي عرض/رابط تنقّل.

## الاختبارات (TDD — أحمر أولًا)

`tests/test_ops_status.py`:
- الأمر يكتب صفًا لمكوِّن معروف بحالة صالحة (المصدر والوصف والوقت).
- الأمر يرفض مكوِّنًا غير معروف وحالة غير صالحة (CommandError، بلا صف جديد).
- upsert: تسجيلان لنفس المكوِّن = صف واحد محدَّث.
- حدث تدقيق `ops_status_recorded` لكل تسجيل بتفصيل صحيح.
- `check_audit_chain` يسجل ok عند السلامة وfailed عند عبث (مع CommandError).
- `notifications_scan` يسجل ok عند نجاح المسح وfailed عند فشله.
- السكربتات الثلاثة على المضيف تتضمن استدعاء `record_ops_status` (تأكيد محتوى الملف).
- المساران `ar/en` لنصوص النموذج والأمر (حارس الكتالوج يغطيها).

## التحقق

- `python manage.py test tests.test_ops_status` ثم الحزمة الكاملة، `check`، `makemigrations --check`، `check --deploy`، تحديث CHANGELOG و`docs/specs/README.md` وAGENTS §1 و`docs/deployment.md` (جدولة `ntp_check.sh`).

> تنفيذي: تسجيل مكوِّن `audit_chain` من داخل `check_audit_chain` يستخدم `audit=False` (بدون حدث تدقيق) لأن كتابة حدث أثناء فحص السلسلة تغيّر السلسلة الذي يُفحص وتكسر اختبارات backfill الدقيقة — صف الحالة هو السجل الدائم هنا.
