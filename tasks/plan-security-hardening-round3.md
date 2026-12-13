# خطة معالجة المراجعة الأمنية — الجولة الثالثة (بعد 441ff4d)

> المرجع: طلب معالجة شاملة لملاحظات المراجعة الأمنية. النسخة الحالية على `main` = `441ff4d`
> (أحدث من النسخة المرجعية `873e0a5`). كل ملاحظة أُعيد التحقق منها في الشيفرة الحالية قبل قبولها.

## ملاحظات مُغلقة سابقاً (دليل الإغلاق في `main` الحالي)

| الملاحظة | الدليل |
|---|---|
| سجل التدقيق Append-only + سلسلة SHA-256 + قفل advisory | `apps/auditlog/service.py` (pg_advisory_xact_lock + مُحفِّز `audit_event_append_only`)، `apps/auditlog/checks.py`، اختبارات `tests/test_auditlog_chain.py` |
| حدود الملفات (SHA-256, Magic Bytes, PAN/Luhn, ZIP bomb) | `apps/workpapers/evidence.py` |
| إعادة استخدام رمز TOTP (Replay) | `login_totp` يقفل الصف بـ select_for_update ويتحقق من `totp_last_timestep` |
| إبطال الجلسات عند تغيير كلمة المرور/التعطيل | `UserSession.invalidate_user_sessions` في `_apply_password_change` و`admin_user_deactivate` |
| فصل المهام في اعتماد/تنفيذ طلبات الوصول (change_role/grant) | `admin_access_request_decide`/`admin_access_request_execute` + اختبارات `tests/test_access_requests.py` |
| تدوير معرف الجلسة عند الدخول | `login_view`/`_complete_login` (cycle_key + جلسة نشطة واحدة) |
| Rate limit لإعادة ضبط كلمة المرور (حساب + IP) ورد عام | `forgot_password` + `tests/test_password_reset.py` |
| استهلاك رمز إعادة الضبط مرة واحدة داخل معاملة | `password_reset` (select داخل atomic + `reset.consume()`) |
| إعدادات الإنتاج (SECRET_KEY / FIELD_ENCRYPTION_KEY / TLS / HSTS) | `config/settings.py` + `tests/test_settings_security.py` |
| فحوصات `check --deploy` لصلاحيات سجل التدقيق | `apps/auditlog/checks.py` |

## المشكلات المُثبَتة (تُنفَّذ في هذه الجولة)

| # | الخطورة | الموضع | المشكلة | الإصلاح |
|---|---|---|---|---|
| R1 | حرجة | `seed_roles.py` | `head` يملك كل الصلاحيات بما فيها `users.manage`/`mfa.reset`/`settings.edit` مخالفاً PRD 9.2 ومواصفة الهوية §4.2 (❌) | مصفوفة صريحة لـ head تُقصي الثلاث الصلاحيات الإدارية + اختبار مصفوفة كاملة للأدوار الستة |
| R2 | حرجة | `engagements/views.py::engagement_bundle` | تصدير ZIP يتجاوز نطاق الرؤية: يستخدم `Workpaper.objects` مباشرة بدل `visible_workpapers` — viewer يرى أوراق عمل وأدلة يمنعه PRD 9.5، والمدقق يرى مهاماً غير مُسندة إليه | تطبيق نطاق الرؤية + منع الأدوار بلا وصول (viewer/sysadmin/auditee) |
| R3 | عالية | `accounts/views.py::admin_user_mfa_reset` | يتطلب `users.manage` بدل `mfa.reset`، ولا يسجل سبباً موثقاً | صلاحية `mfa.reset` + سبب إلزامي في الحدث الرقابي، داخل المعاملة |
| R4 | عالية | `accounts/views.py::admin_user_create` | لا يمنع طالب الطلب من تنفيذ إنشاء الحساب؛ لا يقفل صف الطلب؛ يسمح بإعادة الاستخدام المتزامن | `select_for_update` + منع requester==executor + منع إعادة التنفيذ |
| R5 | عالية | `accounts/views.py::mfa_setup` | لا يفحص `totp_blocked_until` قبل التحقق — رمز صحيح ينجح أثناء الحظر (عكس `login_totp`) | فحص الحظر مع قفل الصف قبل التحقق + اختبار المحاولة الرابعة |
| R6 | عالية | مسارات متعددة في `accounts/views.py` | `record()` بعد `transaction.atomic()` — فشل التسجيل لا يتراجع عن العملية (تغيير كلمة مرور، تعطيل، فك قفل، إعادة ضبط MFA، إعادة ضبط كلمة مرور) | نقل التسجيل داخل المعاملة |
| R7 | عالية | `reports/importer.py` | استيراد ملاحظة معتمدة يُسند الاعتماد إلى منفذ الاستيراد (`approved_by=committed_by`) — اختلاق هوية معتمد تاريخي | حقل `historically_imported` + قيد قاعدة بديل + عدم اللمس في مسار التحديث + إثبات المصدر في حدث التدقيق |
| R8 | عالية | `scripts/restore_test.sh` | سطر إنشاء دور التطبيق كسر نحوياً (أمر `-c` مستقل يفشل بصمت مع `|| true`) → دور `audit_app` لا يُنشأ وقد يفشل الاستيراد | تصحيح الأوامر + إخفاق صريح |
| R9 | متوسطة | `docs/deployment.md` | مثال cron يستخدم الخدمة `app` غير الموجودة (الصحيح `web`)؛ ومثال النسخ الاحتياطي يستخدم `POSTGRES_USER=audit_app` دون صلاحيات pg_dump | توحيد أسماء الخدمات وحساب المالك |
| R10 | متوسطة | `scripts/restore_test.sh` | فحص أرشيف الأدلة بـ `tar -tzf` فقط | استخراج فعلي لمجلد مؤقت + تحقق عدد الملفات وحجمها |

## قرارات موثقة (بدون تغيير مواصفات)

1. **grant_permission على مستوى الدور**: مواصفة الهوية §2.6 تُعرِّف منح الصلاحية عبر `RolePermission` (لا صلاحية فردية على مستوى مستخدم)، وحدث التدقيق يسجل الدور المستهدف والأثر الجماعي (`role` + `permission`). يبقى السلوك كما هو وفق المواصفة، ويُوثق الأثر الجماعي في حدث التدقيق.
2. **تشفير النسخ الاحتياطي AES-256-CBC**: تحويله إلى AEAD (AES-GCM) يتغير فيه جزء التحقق فقط في openssl، ويُترك كقرار مالك مع خيار HMAC-SHA256 (encrypt-then-MAC) كمخفِّض خطر متاح دون اعتماديات — مسجَّل في المخاطر المتبقية.
3. **OCR/ClamAV**: خارج النطاق وفق قرارات مالك موثقة.

## الاختبارات الجديدة

- `tests/test_role_matrix.py`: مصفوفة كاملة 6 أدوار × كل الصلاحيات مقابل PRD 9.2.
- `tests/test_mfa_admin_reset.py`: صلاحية mfa.reset، السبب الإلزامي، إبطال الجلسات، رفض غير المخول.
- `tests/test_mfa_setup_block.py`: المحاولة الرابعة برمز صحيح أثناء الحظر تُرفض.
- `tests/test_engagement_bundle_idor.py`: viewer/auditor غير المُسند/auditee لا يستوردون أوراق عمل أو أدلة خارج نطاقهم.
- `tests/test_reports_import.py` (إضافات): ملاحظة معتمدة تاريخياً بلا اختلاق معتمد + مسار التحديث لا يمس المعتمد.

## حالة التنفيذ (2026-12-13)

جميع الملاحظات R1–R10 منفَّذة على فرع `vibe/security-hardening-batch-b6c96f` (قاعدة `441ff4d`):

| # | الحالة | الالتزام | الاختبار المُثبت |
|---|---|---|---|
| R1 | ✅ منفَّذة | `6c657a4` | `tests/test_role_matrix.py` — مصفوفة كاملة 6 أدوار، head بلا الصلاحيات الإدارية الثلاث، إعادة الزرع لا تُلغي المنح الصحيحة |
| R2 | ✅ منفَّذة | `1a63ebf` | `tests/test_bundle_idor.py` — 10 اختبارات IDOR (viewer/sysadmin/auditee/auditor مُسند وغير مُسند/مشرف شعبة أخرى/head/المحذوف منطقيًا) |
| R3 | ✅ منفَّذة | `6c657a4` | `RoleMatrixTests` — صلاحية `mfa.reset`، السبب الإلزامي، رفض غير المُخوَّل |
| R4 | ✅ منفَّذة | `6c657a4` | `AccountCreationSoDTests` — طالب≠منفذ، منع إعادة التنفيذ، المنفذ هو المنشئ المسجل |
| R5 | ✅ منفَّذة | `6c657a4` | `RoleMatrixTests` — المحاولة الرابعة خلال الحظر برمز صحيح تُرفض |
| R6 | ✅ منفَّذة | `6c657a4` | `record()` داخل `atomic()` في المسارات الخمسة؛ اختبارات RBAC الحالية تمر |
| R7 | ✅ منفَّذة | `8c6fa4b` | `tests/test_reports_import.py` — ملاحظة معتمدة تاريخيًا بلا اختلاق معتمِد، مسار التحديث يحفظ المعتمِد الحقيقي، مسودة بلا علامة تاريخية |
| R8 | ✅ منفَّذة | `8da2ace` | تحقق منطقي موضعي في `/tmp/uas-verify` (PASS)؛ التشغيل الفعلي يتطلب PostgreSQL/Docker |
| R9 | ✅ منفَّذة | `8da2ace` | مراجعة يدوية لـ `docs/deployment.md` مقابل `docker-compose.yml` |
| R10 | ✅ منفَّذة | `8da2ace` | استخراج فعلي + مطابقة عدد الملفات والأحجام (PASS موضعي) |

ملاحظات صادقة:
- الاختبارات الكاملة على SQLite فقط؛ اختبارات PostgreSQL لم تُشغَّل محليًا (لا psql/docker في بيئة التنفيذ) وتُغطّى في CI.
- تنبيه المرحلة صفر: المستودع **PUBLIC** رغم تصنيفه «محدود التداول» — التحويل إلى Private بيد المالك، ولا يُغني عن تدوير أي أسرار سابقة (الفحص لم يُظهر أسرارًا مكشوفة في الملفات أو التاريخ).
- غير منفَّذ من المطلوب الأوسع (قرارات/نطاق): عزل sysadmin لسجل التدقيق (§7.2)، AEAD للنسخ الاحتياطية (قرار مالك)، حدود PDF/OOXML الإضافية (5.3)، سباقات التسلسل/N+1 (المرحلة 7).


## إصلاحات الجولة الرابعة — ملاحظات المراجعة المتبقية على PR #91 (2026-12-13)

ملاحظات المراجعة بعد الجولة الثالثة، نُفِّذت على الفرع نفسه دون دمج:

| # | الملاحظة | الإصلاح | الاختبار المُثبِت |
|---|---|---|---|
| 1 | فصل المهام عند إنشاء الحساب (P1): المنشئ لم يكن مُلزَمًا بأن يكون المنفذ المسجل | `admin_user_create` يرفض داخل قفل `select_for_update()` ما لم يتحقق `request.user.id == request_row.executed_by_id`، مع إبقاء اختلاف مقدم/معتمد/منفّذ إلزاميًا، وبدون أي إعادة كتابة لـ `executed_by`/`executed_at`، وحدث `user_created` بفاعل المنفذ الفعلي | `AccountCreationSoDTests::test_full_sod_scenario_requester_approver_executor_and_intruder` — سيناريو A يقدم/B يعتمد/C ينفذ/D يُرفض، `executed_by` يبقى C، C وحده يُكمل، الحدث الرقابي بهوية C |
| 2 | إعادة استخدام رمز إعادة الضبط بالتزامن (P1) | التحقق النهائي داخل `transaction.atomic()` بـ `select_for_update()` مع إعادة فحص `used_at`/`expires_at` داخل المعاملة؛ `PasswordResetToken.consume` تحديث شرطي ينجح مرة واحدة؛ كلمة المرور + التاريخ + إبطال الجلسات + التدقيق في معاملة واحدة | `tests/test_password_reset_race.py` — خيطان متزامنان على PostgreSQL: واحد فقط ينجح، حدث واحد، سجل PasswordHistory واحد، وكلمة المرور النهائية لكسبت فقط. يتخطى على SQLite بتصميمه (النمط القائم لاختبارات PG — يغطيه CI)؛ الاستخدام الأحادي مغطى تسلسليًا في `test_password_reset.py` |
| 3 | ذرية عدادات MFA (P2) | `mfa_setup` وفرع الفشل في `login_totp` يحسبان العداد ويقرران الحظر من الصف المقفل بـ `select_for_update()` داخل معاملة واحدة | `tests/test_mfa_counter_race.py` — اختباران حتميان على SQLite (كائن قديم `totp_failed_count=0` مقابل DB=1 → الزيادة من قيمة DB المقفلة) واختباران بتزامن PostgreSQL بخيطين (زيادتان بلا فقد) يتخطيان على SQLite بتصميمهما |
| 4 | حد سبب MFA على الخادم (P2) | `admin_user_mfa_reset` يرفض فارغًا و>500 حرف خادميًا، بلا إعادة ضبط ولا حدث عند الفشل، مع i18n | `RoleMatrixTests::test_mfa_reset_reason_over_500_chars_rejected_server_side` — POST مباشر بـ 501 حرفًا: MFA باقية، رموز الاسترداد الثماني باقية، لا حدث `mfa_reset` |
| 5 | ذرية سجل التدقيق (P2) | أربعة عشر استدعاء `record()` خارج المعاملة في `apps/accounts/views.py` نُقلت داخل `transaction.atomic()` (تسجيل الدخول، قفل الحساب، الفشل، الجلسات عند الخروج، رموز الاسترداد، إقرار السياسة، إنشاء رمز إعادة الضبط، إنشاء طلب الوصول، اعتماده). استثناء موثق وحيد: `email_send_failed` في `forgot_password` (فشل بريد خارجي بعد إتمام معاملة إنشاء الرمز؛ لا تعديل بيانات ضمنه) | `tests/test_audit_atomicity.py::AuditRollbackTests` — `mock.patch` يجعل `record()` يرفع لخمسة مسارات (إنشاء طلب/اعتماد/إنشاء مستخدم/إعادة ضبط كلمة المرور/إعادة ضبط MFA) ويُثبت عدم تغير قاعدة البيانات؛ `AuditAtomicityGuardTests` حارس AST يمنع عودة النمط ويحافظ على صدق قائمة الاستثناءات |
| 6 | استعادة الأدلة (P2) | `scripts/restore_test.sh`: فحص أمان المسارات (مطلقة/`..` → رفض)، استخراج فعلي بـ `--no-same-owner`، مطابقة عدد الملفات المستخرجة مع مدخلات الأرشيف وحجم كل ملف مع مدخله، فشل واضح عند الفقد/اختلاف الحجم | تحقق موضعي في `/tmp/uas-verify`: أرشيف سليم (3 ملفات بأسماء عربية ومسافات — PASS)، أرشيف بمسار `../../../evil.txt` (رفض — PASS)، ملف مقصوص 5/2048 بايت (اكتشاف اختلاف الحجم — PASS). **التشغيل الفعلي الكامل بـ Docker/PostgreSQL لم يُنفذ محليًا (لا Docker في بيئة التنفيذ)** |

### نتائج التحقق النهائي (فعلية)
- `manage.py check` — نظيفة.
- `manage.py check --deploy` (DEBUG=0 + مفاتيح مؤقتة) — نظيفة.
- `manage.py makemigrations --check --dry-run` — No changes detected (لا هجرات جديدة؛ هجرة `0007` الإضافية من الجولة الثالثة غير مدمرة).
- الجولة الكاملة على SQLite: **Ran 1345 tests — OK (skipped=13)** في 778.5s (القاعدة قبل الجولة: 1331 اختبارًا/10 تخطيات؛ الجديد: 14 اختبارًا و3 تخطيات PG-only بتصميمها).
- `pip-audit -r requirements.txt` — No known vulnerabilities.
- اختبارات PostgreSQL الكاملة واختبارات التزامن الجديدة: **لم تُشغَّل محليًا** (لا psql/Docker) — نُفِّذت في CI على فرع PR #91: **Ran 1345 tests — OK** على PostgreSQL (بما فيها اختبارات التزامن الثلاثة الجديدة التي شُغِّلت فعلًا ولم تُتخطَّ: `test_single_token_cannot_be_consumed_by_two_concurrent_requests`، `test_mfa_setup_concurrent_failures_do_not_lose_increments`، `test_login_totp_concurrent_failures_do_not_lose_increments`، واختبار سيناريو SoD الكامل `test_full_sod_scenario_requester_approver_executor_and_intruder`).
- فحوصات CI (تشغيل GitHub Actions رقم 49139852180 على الالتزام `e79fed7`، فرع PR #91): **tests — success** (Ran 1345 tests — OK (skipped=8) على SQLite)، **tests-postgres — success** (Ran 1345 tests — OK على PostgreSQL)، **image-scan (Trivy) — success**، **CodeQL — success** (كلا التشغيلين). كافة الفحوصات ناجحة.
- تنبيه صراحة: اختبار استعادة الأدلة الكامل بـ Docker/PostgreSQL لم يُنفَّذ (لا Docker في بيئة التنفيذ) — ما نُفِّذ تحقق موضعي على أرشيفات اصطناعية (سليم/خبيث/مقصوص).

### دين معلوم موثق (خارج نطاق هذه الجولة)
- مسارات `record()` خارج المعاملة في تطبيقات أخرى (workpapers/planning/responses/tasks/engagements/universe/findings) — مسح AST أولي كشفها؛ كل مسار منها يحتاج اختبار rollback خاصًا به، وأُجّل لجولة مخصصة حتى لا يُعدَّل ~40 موقعًا دون تغطية.
- `apps/accounts/middleware.py` (تسجيل إبطال الجلسة الخاملة بعد التعديل) و`management/commands/restore_deactivated_users.py` — خارج `views.py` وغير مشمولة بحارس AST الحالي.
- إعادة حساب SHA-256 للأدلة المستخرجة مقابل بصمات المصدر تتطلب ملف بيانات بصمات داخل النسخة الاحتياطية نفسها (تغيير صيغة النسخ) — مؤجل لقرار المالك.
- **تنبيه مستمر**: المستودع PUBLIC رغم تصنيفه «محدود التداول» — التحويل إلى Private إجراء يدوي بيد المالك ولا يُغني عن تدوير أي أسرار سابقة (الفحص لم يُظهر أسرارًا مكشوفة في الملفات أو التاريخ).
