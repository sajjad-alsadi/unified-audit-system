# خطة المهمة: التحقق من سلسلة التدقيق وسلامة الأدلة بعد الاستعادة (M6-04 — PR 4)

## المتطلبات (من خارطة الطريق M6-04)

- بعد نجاح استعادة قاعدة البيانات في `scripts/restore_test.sh`، يُنفَّذ فحص سلسلة التدقيق `check_audit_chain` على القاعدة المستعادة **كمهمة فرعية مستقلة** يفشل الاختبار الكامل عند فشلها.
- أمر جديد `verify_media_integrity` يتحقق من تطابق SHA-256 لكل ملف أدلة ومرفقات مع القيمة المخزنة في قاعدة البيانات، ويعمل على القاعدة المستعادة داخل اختبار الاستعادة.
- حماية مساحة القرص قبل الاستعادة موجودة بالفعل في `restore_test.sh` (فحص df للمجموع غير المضغوط + الأرشيف مقابل المساحة الحرة) وهي أصرم من قاعدة "ضعف حجم الأرشيف" في خارطة الطريق — تُوثَّق ولا تُكرَّر.
- استخدام GNU tar/stat المتوفرة في بيئة النشر (لا اعتماديات جديدة).
- قاعدة "أي نقص = فشل": فشل أي تحقق (سلسلة، وسائط، مساحة) يُفشل اختبار الاستعادة بالكامل.

## التصميم

1. **الأمر `verify_media_integrity`** في `apps/core/management/commands/`:
   - يمر على كل صفوف `EvidenceFile` و`ResponseAttachment` **بما فيها `is_deleted=True`** (لا يوجد حذف فعلي للملفات في الشيفرة — تحقق grep).
   - لكل صف: `storage.exists(file.name)` ثم حساب SHA-256 بالبث (مقاطع 1MiB) ومقارنته بـ `row.sha256`.
   - ملف مفقود أو mismatch → تجميع المشاكل ثم `CommandError` واحد يسردها (المسار النسبي + معرّف الصف).
   - عند النجاح: `verify_media_integrity: OK (N files verified: evidence=E, attachments=A)`.
   - للقراءة فقط: لا كتابة على أي نموذج، لا حدث تدقيق، لا إشعارات.
2. **تمديد `restore_test.sh`**: بعد نجاح استعادة psql:
   - إنشاء شبكة Docker مؤقتة (`uas-restore-net-$$`) وربط حاوية القاعدة المؤقتة بها بـ alias `db`.
   - حل صورة التطبيق عبر `RESTORE_WEB_IMAGE` (تجاوز اختياري) وإلا `docker compose -f "$COMPOSE_FILE" images -q web`.
   - `docker run --rm --network <net> -v "$WORK/media_restored":/app/media:ro` مع المتغيرات `DEBUG=1 SECRET_KEY=restore-test-only POSTGRES_HOST=db POSTGRES_USER=restore_test POSTGRES_PASSWORD=restore-test-only POSTGRES_DB=$RESTORE_DB` لتنفيذ `python manage.py check_audit_chain` ثم `python manage.py verify_media_integrity`.
   - أي فشل → `fail()` (يسجل حالة failed عبر مُغذّي PR 2 ثم يخرج بـ 1).
   - إزالة الشبكة المؤقتة في `cleanup()`.
   - بدون أرشيف وسائط → ربط مجلد فارغ (يفشل صحيحًا إذا كانت القاعدة تحتوي صفوفًا بملفات).
   - تفصيل النجاح يصبح: `RTO=${ELAPSED}s stamp=$STAMP tables=$TABLES chain=ok media=ok`.
3. **التوثيق**: `docs/deployment.md` §3.8 — خطوتا التحقق الجديدتان + قاعدة أي نقص = فشل.
4. **خارج النطاق**: ClamAV (PR 3)، لوحة الصحة (PR 5)، أي كتابة على القاعدة المستعادة.

## الاختبارات (TDD)

- `tests/test_verify_media_integrity.py`:
  - نجاح: ملفات صحيحة → المخرجات تعرض الأعداد (evidence=E, attachments=A).
  - mismatch: العبث بمحتوى ملف → `CommandError` يذكر المسار.
  - ملف مفقود → `CommandError`.
  - صفوف `is_deleted=True` تُتحقق أيضًا.
  - لا كتابات: لا حدث `ops_status_recorded`، لا إشعارات.
- `tests/test_restore_verification_wiring.py`:
  - `scripts/restore_test.sh` يحتوي `check_audit_chain` و`verify_media_integrity` و`docker network` و`RESTORE_WEB_IMAGE`.
  - `docs/deployment.md` يذكر الأمرين في §3.8.

## خطة التحقق

- الاختبارات المستهدفة خضراء، ثم المجموعة الكاملة عبر nohup (خط الأساس 1402 اختبار OK).
- `python manage.py check`، `makemigrations --check --dry-run`، `sh -n scripts/restore_test.sh`.
