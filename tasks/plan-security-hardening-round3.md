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
