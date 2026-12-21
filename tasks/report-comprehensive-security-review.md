# تقرير المراجعة الأمنية والتقنية الشاملة — Unified Audit System

التاريخ: 2026/12/21
المستودع: `sajjad-alsadi/unified-audit-system`
الفرع: `vibe/comprehensive-security-review-0c6a53`
الإصدار: `0.21.0`

## 1. الملخص التنفيذي

شملت الدفعة مراجعة الكود والإعدادات والهجرات وسكربتات PostgreSQL وDocker/CI والاختبارات والتوثيق، مع إصلاحات مختبرة للعيوب المؤكدة. لم يثبت في نطاق الفحص **P0** حتى الآن، لكن هذا ليس إثباتاً لخلو النظام من الثغرات.

تم إصلاح مشكلات الإنتاج والبريد والأسرار، وتزامن استعادة كلمة المرور وتغييرها، وإبطال الجلسات، ونطاق منح الصلاحية، وتصادم تجزئة في سلسلة التدقيق، وتجاوزات ترحيل صلاحيات PostgreSQL، وحقن SQL في سكربتات التهيئة، وparser المعاملات واعتماد القواعد. أضيفت اختبارات للرجع، وبعضها يختبر PostgreSQL فعلياً عند توافر الخدمة.

**جاهزية الإنتاج: مشروطة وليست نهائية.** تبقى نقاط التحقق الموقّعة خارج قاعدة البيانات، وفرض SoD على مستوى النموذج/قاعدة البيانات، وقياس قفل الاستيراد، وتشغيل اختبارات PostgreSQL وCI مفتوحةً. لا تُعتبر الحزمة المحلية بديلاً عن تلك التحقق.

## 2. نطاق الجرد وطريقة الفحص

- إجمالي ملفات المستودع بعد إضافة هذا التقرير: **976** ملفاً، منها **55** ملف أداة وكيل تحت `.vibe/` خارج نطاق مشروع التطبيق.
- نطاق المشروع المستبعد لأدوات الوكيل: **921** ملفاً، و**19** تطبيقاً فعلياً تحت `apps/`.
- فحص آلي فعلي على **880** ملفاً نصياً UTF-8 بعد استبعاد 8 ملفات Vendor/minified؛ وتمت مراجعة يدوية للـdiff والملفات الحساسة ونتائج الفحص.
- استُبعدت 33 ملفاً ثنائياً (صور وخطوط و`.mo`) و8 ملفات Vendor/minified من القراءة النصية سطراً سطراً؛ هي ملفات مولّدة أو أصول ثالثة، وليست ملفات مصدر تعذّر الوصول إليها. لا يوجد ملف مصدر في نطاق التطبيق تعذّر فحصه بسبب صلاحيات.
- الفحص الآلي بحث عن تنفيذ أوامر، وفك تسلسل غير آمن، وXSS، وSQL خام، وأسرار مضمّنة، وتخطي اختبارات. النتائج الحساسة روقعت يدوياً؛ الفحص الآلي وحده لا يثبت أمن مسار.

## 3. نتائج المشكلات المثبتة والمُصلحة

| الرقم | الخطورة | الملف/الموقع | المشكلة والسيناريو والأثر | الجذر والحل | الاختبار والحالة |
|---|---|---|---|---|---|
| SEC-01 | P1 | `config/settings.py:62-102,313-328`؛ `apps/accounts/views.py:485-509,592-611` | غياب SMTP كان يسمح بـConsole backend في الإنتاج، وقد تُظهر السجلات روابط استعادة؛ قيم `SECRET_KEY` الافتراضية والضعيفة مقبولة؛ تفاصيل الاستثناء قد تتسرب | fail-closed للإنتاج، رفض القيم المعروفة والضعيفة، إلزام SMTP/TLS، تسجيل نوع الاستثناء فقط | `tests/test_settings_security.py` و`test_password_reset.py` — **مصلحة محلياً**؛ تسليم SMTP الفعلي يحتاج بيئة مزود |
| SEC-02 | P1 | `apps/accounts/views.py:552-662` | طلبان متزامنان قد ينشئان رمزين نشطين أو يستهلكان رمزين مختلفين؛ قفل الرمز وحده غير كافٍ | قفل صف `User` داخل المعاملة، إعادة التحقق، إبطال الرموز والجلسات السابقة | `tests/test_password_reset_race.py` — الكود مصلح؛ اختبارات PostgreSQL تنتظر CI |
| SEC-03 | P1 | `apps/auditlog/service.py:43-88` | تجميع حقول السلسلة بـ`|` يسمح بتصادم بين قيم تحوي الفاصل | `HASH_VERSION_V3` بـcanonical JSON مع بقاء V1/V2 ورفض الإصدارات المجهولة | `tests/test_auditlog_chain.py` — **مصلحة ومختبرة** |
| SEC-04 | P1 | `apps/auditlog/migrations/0007_enforce_app_role_restrictions.py:13-68` | ترحيل `0006` كان يعود بنجاح عند غياب PostgreSQL/الدور/الجدول/المتغيرات؛ وتعديله وحده لا يصل إلى القواعد القائمة | ترحيل جديد بعد المنشور، fail-closed في الإنتاج، REVOKE وverification لـUPDATE/DELETE/TRUNCATE/TRIGGER؛ `0006` يبقى دون تغيير صافي | `tests/test_auditlog_migration.py` — **10 اختبارات ناجحة**؛ تطبيق فعلي على PostgreSQL ينتظر CI |
| SEC-05 | P1 | `deploy/postgres/init/01-create-app-role.sh:13-49`؛ `scripts/verify_db_privileges.sh`؛ `scripts/restore_test.sh` | إدراج متغيرات البيئة داخل SQL قد يتيح injection عبر أسماء الأدوار وكلمات المرور وعلامات الاقتباس | validation صارمة وpsql variables/quoting، وكلمة المرور خارج argv ونص SQL، و`ON_ERROR_STOP` | `tests/test_postgres_scripts.py` — **مصلحة بمحاكاة psql**؛ التحقق الفعلي ينتظر PostgreSQL |
| SEC-06 | P1 | `apps/accounts/views.py:1064-1081` | تغيير الدور لا يُبطل جلسات المستخدم رغم سياسة إبطال الجلسات وإعادة التحقق | إبطال الجلسات داخل المعاملة عند تغيير الدور | `tests/test_access_requests.py` — **مصلحة** |
| SEC-09 | P2 | `apps/accounts/views.py:1086-1100`؛ `templates/accounts/admin_access_requests.html`؛ `docs/specs/identity-access.md` | نطاق منح `RolePermission` غير واضح؛ قد تُوصف صلاحية مستهدف كمنح فردي بينما تؤثر في كل مستخدمي الدور | تسجيل `scope=role` وتنبيه صريح في الطلب والموافقة والوثائق | اختبارات `test_access_requests.py` — **مصلحة**؛ ثم صار المنح فردياً للمستخدم المستهدف (`UserPermission`) بقرار المالك 2026-12-21 |
| SEC-07 | P2 | `apps/accounts/views.py::login_view`؛ `tests/test_login_lockout.py` | حساب Soft-deleted نشط قد يسبب رسالة مختلفة أو خطأ | رفض الحساب بالرسالة العامة نفسها ومنع إنشاء حالة pending | الاختبار المضاف — **مصلح** |
| SEC-08 | P2 | `apps/txn_analysis/services.py:89-106` | `text[:16]` يقبل ثواني/محتوى trailing ويقتطع المدخل | parsing صارم للصيغة `yyyy-mm-dd hh:mm` مع ISO minute accepted | `tests/test_txn_analysis.py` — **مصلح** |
| SEC-13 | P2 | `apps/accounts/views.py:512-531` | طلبا تغيير كلمة مرور متزامنان قد يلغيان أحدهما دون كشف | قفل `User` وإعادة مقارنة old hash داخل المعاملة ورفض Conflict | `tests/test_password_change_race.py` — الكود مصلح؛ PostgreSQL ينتظر CI |
| SEC-10 | P2 | `apps/txn_analysis/services.py:532-555` | سباق اعتماد قاعدة قد يسمح باعتمادين أو اعتماد المنشئ | `select_for_update` وإعادة قراءة الحالة قبل الاعتماد | `tests/test_txn_rule_race.py` — الكود مصلح؛ PostgreSQL ينتظر CI |
| SEC-14 | P2 | `apps/auditlog/management/commands/check_audit_chain.py:22-41`؛ `apps/auditlog/service.py:45-49` | إصدار hash مجهول raises `ValueError` بدلاً من `CommandError` ولا يسجل حالة فشل | تحويله إلى chain broken، تسجيل `OpsStatus.failed`، ورفض Version 0 أيضاً | اختبارات red-green في `test_auditlog_chain.py` — **مصلحة** |
| DOC-01 | P3 | `README.md`، `PRODUCT.md`، `AGENTS.md`، `docs/`، `tasks/` | أرقام اختبارات قديمة، تعداد تطبيقات ناقص، PRD متعارض، وحاوية `worker` غير موجودة | توحيد المرجع، تصحيح البنية والإعدادات وإزالة أرقام غير موثقة | اختبارات الواجهة/i18n/release-policy — **مصلحة توثيقياً** |

## 4. مشكلات مفتوحة تحتاج قراراً أو بيئة

### OPS-01 — P1: لا نقاط تحقق موقّعة خارج قاعدة البيانات

- **الملف/النموذج:** `apps/auditlog/service.py` و`docs/deployment.md` §3.10.
- **السيناريو والأثر:** مالك قاعدة البيانات أو Superuser يستطيع تعديل صف قديم وحذف صف وإعادة حساب السلسلة؛ فحص السلسلة داخل DB لا يكشف هذا العبث.
- **الحالة:** **تحتاج قرار مالك**، لم تُنفَّذ signed checkpoints أو WORM. HMAC داخل نفس DB لا يحل تهديد مسؤول DB.
- **المطلوب:** اختيار HMAC خارجي أو توقيع دوري مع rotation/retention ومخزن مستقل، واختبار tamper/delete/rebuild.

### SEC-10-SOD — P1: SoD غير مفروض بالكامل على مستوى النموذج/قاعدة البيانات

- **الملفات:** `apps/findings/models.py:285-390` (`prepared_by` مقابل `approved_by`)، `apps/workpapers/models.py:50-110` (`prepared_by` مقابل `reviewed_by`)، `apps/universe/models.py:216-283` (`created_by` مقابل `approved_by`).
- **السيناريو والأثر:** بعض مسارات Views تتحقق، لكن مسار نموذج/استيراد/كتابة مباشرة قد يخالف فصل المهام إن لم توجد قيود أو clean متسقة.
- **الحالة:** **مفتوحة**؛ لا تُفرض قيود جديدة بلا مراجعة البيانات القديمة وfixtures وخطة migration.

### SEC-11 — P2: قفل الاستيراد لم يُقَس

- **الملفات:** `apps/reports/importer.py:402,528,622` و`apps/auditlog/service.py:94-114`.
- **السيناريو والأثر:** `pg_advisory_xact_lock` قد يُحفظ طوال معاملة استيراد كبيرة ويعطل أحداث أمنية أخرى.
- **الحالة:** **تحتاج benchmark على PostgreSQL** قبل أي تغيير؛ لا تغيير بلا قياس.

### DOC-02 — P4: اختلاف PRD والتركيب

- `docs/PRD-unified-audit-system-v0.7.md` يذكر `worker` وسجله الداخلي حتى v0.8 بينما `docker-compose.yml` يحوي `web`, `migrate`, `db`, `proxy` فقط، واسم الملف v0.7.
- **الحالة:** **تحتاج قرار مالك**؛ لم يُعدّل PRD لإخفاء الاختلاف. التوثيق الحالي يسمي المرجع الحاكم ويذكر الاختلاف.

## 5. التحقق المنفذ

| الأمر/الفحص | النتيجة |
|---|---|
| Baseline: `DEBUG=1 SECRET_KEY=test /tmp/uas-venv/bin/python manage.py test tests --verbosity 1` | **2657 اختباراً، OK، skipped=45** |
| الحزمة النهائية بالأمر نفسه | **2694 اختباراً في 1537.378s، OK، skipped=49** |
| `manage.py test tests.test_auditlog_migration` | **10 اختبارات، OK** |
| اختبارات الواجهة/i18n/التوثيق/سياسة الإصدار المختارة | **145 اختباراً، OK** |
| `manage.py test tests.test_auditlog_chain tests.test_ops_status` | **33 اختباراً، OK، skipped=1** |
| `manage.py check` و`makemigrations --check --dry-run` | **نجح؛ No changes detected** |
| `manage.py check --deploy` ببيئة إنتاج اصطناعية | **exit 0** مع `auditlog.W003` لعدم DB حقيقية و`security.W009` لسر اختبار قصير؛ ليس إثبات إنتاج |
| `scripts/release_policy.py check` و`bash -n` للسكربتات | **نجح** |
| `pip-audit -r requirements.txt` | **غير منفذ محلياً: pip-audit غير مثبت**؛ CI يثبّته ويشغّله |
| PostgreSQL/Docker محلياً | **غير متاح**: لا Docker daemon ولا binaries PostgreSQL؛ اختبارات التزامن/الصلاحيات الفعلية متخطاة محلياً |

التخطيات **49** ليست نجاحات؛ أسبابها مبرمجة وتشمل PostgreSQL وWeasyPrint وbash/gpg وNode/Meta. يجب قراءة نتيجة `tests-postgres` و`ui-audit` و`image-scan` في CI قبل اعتماد النشر.

## 6. نقاط ضعف معمارية وتوصيات طويلة المدى

1. الفصل بين طبقة التحقق داخل DB وطبقة أدلة خارجية موقّعة؛ بدونها يبقى نموذج تهديد مسؤول DB غير محلول.
2. نقل invariants الحساسة من Views إلى constraints/خدمات ذرية مع خطة بيانات قديمة، لا إخفاء التعارض باختبارات معدّلة.
3. قياس قفل السلسلة والاستيراد تحت حمل PostgreSQL حقيقي قبل تحسين الأداء.
4. توحيد مصدر PRD وإصداره وقرارات owner، وعدم نسخ أرقام الاختبارات إلى الوثائق.
5. تشغيل CI الكامل وقراءة نتائج PostgreSQL وDocker/Trivy وpip-audit، ثم مراجعة Regression على الـdiff النهائي.

## 7. قرار الجاهزية

الدفعة جاهزة ك Draft PR للمراجعة، وليست موافقة إنتاج. شروط الإغلاق: قرار OPS-01 وSEC-10-SOD، وbenchmark SEC-11، ونجاح CI على PostgreSQL وDocker وpip-audit، مع عدم إخفاء أي تخطٍّ أو فشل.
