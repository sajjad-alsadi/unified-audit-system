# دليل النشر والتشغيل — نظام التدقيق الموحّد

> **التصنيف:** محدود التداول — هذا الدليل يوثّق آلية النشر والتشغيل وفق PRD القسم 13 (البنية التحتية والنشر) و13.3 (إدارة التغيير).
> **آخر تحديث:** كود M0 (PRD 15.1 المرحلة M0).

---

## 1. البيئات (PRD 13.1)

| البيئة | الغرض | القاعدة | ملاحظات |
|---|---|---|---|
| التطوير | جهاز المطور | SQLite محلياً (`DEBUG=1`) | بلا بيانات حقيقية أبداً (CBI 14.2.6) |
| الاختبار (UAT) | اختبار القبول قبل كل إصدار | PostgreSQL على خادم/آلة منفصلة | بيئة اختبار الاختراق أيضاً (س13.6) |
| الإنتاج | التشغيل الفعلي | PostgreSQL عبر Docker Compose | نشرها بيد تقنية المعلومات فقط (قرار س9.2) |

**قاعدة فاصلة:** لا تُنقل قاعدة بيانات الإنتاج إلى أي بيئة أخرى، ولا تُستخدم بيانات حقيقية خارج الإنتاج (PRD D9، CBI 12.1.5 و14.2.3).

---

## 2. التشغيل المحلي (بيئة التطوير)

متطلبات: Python 3.12.

```bash
# البيئة الافتراضية والاعتماديات
python -m venv /tmp/uas-venv
/tmp/uas-venv/bin/pip install -r requirements.txt

# الهجرات وزرع الأدوار والصلاحيات (SQLite محلياً في وضع DEBUG)
export DEBUG=1 SECRET_KEY=local-dev-only
/tmp/uas-venv/bin/python manage.py migrate
/tmp/uas-venv/bin/python manage.py seed_roles

# إنشاء المدير الأول (مرة واحدة فقط)
export FIRST_ADMIN_USERNAME=head.admin \
       FIRST_ADMIN_EMAIL=head.admin@alsaqi.iq \
       FIRST_ADMIN_FULL_NAME="مدير القسم" \
       FIRST_ADMIN_PASSWORD='كلمة-مرور-قوية'
/tmp/uas-venv/bin/python manage.py seed_first_admin

# تشغيل الخادم
/tmp/uas-venv/bin/python manage.py runserver 127.0.0.1:8000
```

ثم افتح `http://127.0.0.1:8000/` (عربي افتراضياً) أو `/en/` للإنكليزية.

**مسار أول دخول (مصمَّم عمداً بهذا الترتيب):**
1. الدخول باسم المستخدم وكلمة المرور المؤقتة.
2. تفعيل المصادقة الثنائية: مسح رمز QR بتطبيق Authenticator ثم تأكيد برمز، وحفظ رموز الاسترداد المعروضة مرة واحدة.
3. إلزام تغيير كلمة المرور عند أول دخول (POL-IS02).

> **تنبيه:** `DEBUG=1` يعطّل `SESSION_COOKIE_SECURE` ويستخدم SQLite ولا يجوز أبداً خارج التطوير والاختبار (PRD 11: الأمن).

**أوامر فحص مفيدة:**

```bash
DEBUG=1 SECRET_KEY=local-dev-only /tmp/uas-venv/bin/python manage.py check          # فحص الإعدادات
DEBUG=1 SECRET_KEY=local-dev-only /tmp/uas-venv/bin/python manage.py test tests     # حزمة الاختبارات
/tmp/uas-venv/bin/python manage.py makemigrations --check --dry-run                 # اتساق الهجرات (يجب ألا يخرج شيئاً)
```

**متطلبات توليد PDF (وحدة reporting — M4):**

محرك WeasyPrint يحتاج مكتبات النظام `libpango-1.0-0` و`libpangocairo-1.0-0` و`libgdk-pixbuf-2.0-0` — معثبة مسبقًا في `Dockerfile` (CI يثبتها أيضًا). على خادم bare-metal ثبتها يدويًا قبل النشر:

```bash
sudo apt-get install -y --no-install-recommends libpango-1.0-0 libpangocairo-1.0-0 libgdk-pixbuf-2.0-0
```

خط Noto Naskh Arabic اللازم للنموذج §4.8 مضمَّن في المستودع لا يحتاج تثبيتًا منفصلًا (البيئة معزولة بلا إنترنت — B13).

---

## 3. النشر في الإنتاج (Docker Compose)

### 3.1 المتطلبات المسبقة

| البند | التفصيل |
|---|---|
| الخادم | Ubuntu LTS، 4 أنوية / 8GB RAM / 500GB+ تخزين (PRD 13.1)، مخصص لوظيفة النظام وحدها، والخدمات والمنافذ غير الضرورية مغلقة (POL-IS03 ثانياً-1) |
| البرمجيات | Docker + Compose plugin (من مستودع محلي/مرآة — الخادم بلا إنترنت، PRD 13.1) |
| الوقت | خادم NTP داخلي مضبوط على الخادم — **ضروري لـTOTP**؛ انحراف الساعة يُفشل الرموز (PRD 6.2) |
| الشهادة | شهادة TLS من جهة إصدار داخلية: `certs/server.crt` و`certs/server.key` على جذر المشروع |

### 3.2 إعداد `.env`

انسخ `.env.example` إلى `.env` واملأ القيم (`.env` مغتنٍ بـ`.gitignore` ولا يُرفع أبداً):

```bash
cp .env.example .env
```

| المتغير | القيمة |
|---|---|
| `SECRET_KEY` | **إلزامي في الإنتاج** — قيمة عشوائية طويلة فريدة (يولّدها: `python -c "import secrets; print(secrets.token_urlsafe(64))"`). يرفض النظام الإقلاع في الإنتاج دونها أو بالقيمة الافتراضية التطويرية |
| `DEBUG` | `0` حصراً في الإنتاج |
| `ALLOWED_HOSTS` | اسم النطاق الداخلي للنظام مفصولاً بفواصل |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | بيانات قاعدة الإنتاج (كلمة مرور قوية تخضع لسياسة POL-IS02 — PRD B9) |
| `POSTGRES_APP_USER` / `POSTGRES_APP_PASSWORD` | **دور التطبيق محدود الصلاحيات** الذي يشغّله Django وقت التشغيل: بلا SUPERUSER وبلا إنشاء كائنات، ويُسحب منه UPDATE/DELETE على جدول سجل التدقيق تلقائياً (PRD D4). يُنشئه `deploy/postgres/init/01-create-app-role.sh` عند أول تهيئة ويجب أن يختلف عن `POSTGRES_USER` |
| `POSTGRES_HOST` | `db` (داخل شبكة الحاويات) |
| `FIELD_ENCRYPTION_KEY` | **إلزامي في الإنتاج** — base64 لـ32 بايتاً: `python -c "import base64,os; print(base64.b64encode(os.urandom(32)).decode())"`. يشفّر أسرار TOTP؛ يُحفظ منفصلاً عن النسخ الاحتياطية ويديره مدير التطبيق (PRD 9.5 وD8) |
| `FIRST_ADMIN_*` | بيانات المدير الأول (كلمة المرور بقناة مستقلة عن هذا الملف) |
| `TRUSTED_PROXIES` | `172.28.0.0/24` (يضبطه `docker-compose.yml` تلقائياً — قائمة الوكلاء الموثوقين لقراءة `X-Real-IP`) |
| `LOGIN_IP_MAX_FAILURES` / `LOGIN_IP_WINDOW_MINUTES` | اختياريان — حد معدل الدخول لكل IP ضد رشّ كلمات المرور؛ الافتراضي 20 فشلًا خلال 15 دقيقة، وبعده ردّ عام دون فحص كلمة المرور وحدث `login_throttled` في سجل التدقيق (PRD A7) |

### 3.3 البناء والتشغيل

```bash
# من جذر المشروع على خادم الإنتاج (بعد نقل الكود أو صورة الحاوية من المستودع المحلي)
docker compose build
docker compose up -d
docker compose ps                 # web وdb وproxy كلها healthy
```

ما يفعله التركيب:

- `web`: Gunicorn على المنفذ الداخلي 8000 بمستخدم غير جذر (`uas`)، والملفات الثابتة مجمعّة أثناء البناء (`collectstatic`)، ومجلد `media/` (أدلة العمل والمرفقات) على وحدة تخزين دائمة `media` تحفظ الملفات المرفوعة عبر عمليات تحديث الإصدار وإعادة البناء (POL-IS05). يتصل بقاعدة البيانات بـ**دور التطبيق** `POSTGRES_APP_USER` لا بحساب الإدارة.
- `migrate`: خدمة لمرة واحدة تُطبّق الترحيلات بـ**حساب الإدارة** `POSTGRES_USER` (المالك الوحيد لكائنات قاعدة البيانات)، ولا تبدأ `web` إلا بعد اكتمالها بنجاح.
- `db`: PostgreSQL 16 بحجم `pgdata` دائم، منفذه **غير معروض خارج شبكة الحاويات** (PRD 13.3). عند أول تهيئة يُنشئ `deploy/postgres/init/01-create-app-role.sh` دور التطبيق محدود الصلاحيات تلقائياً.
- `proxy`: nginx يستمع على 443 (TLS 1.2/1.3) ويحوّل 80 إليه، ويرفع ترويسات `X-Real-IP` و`X-Forwarded-Proto`.
- الشبكة الداخلية `172.28.0.0/24` ثابتة، والمنفذان `80` و`443` منشوران للشبكة المحلية (80 للتحويل إلى HTTPS فقط). حاوية `worker` للمهام المجدولة تُعاد عند وصول مرحلتها.

### 3.4 التهيئة الأولى (مرة واحدة بعد أول نشر)

```bash
docker compose run --rm migrate
docker compose exec web python manage.py seed_roles

# المدير الأول — كلمة المرور المؤقتة تُسلَّم بقناتين مختلفتين (PRD A13)
docker compose exec \
  -e FIRST_ADMIN_USERNAME=head.admin \
  -e FIRST_ADMIN_EMAIL=head.admin@alsaqi.iq \
  -e FIRST_ADMIN_FULL_NAME="مدير القسم" \
  -e FIRST_ADMIN_PASSWORD='كلمة-مرور-مؤقتة-قوية' \
  web python manage.py seed_first_admin
```

ثم يدخل المدير الأول عبر `https://<النطاق>/` فيُلزَم بتفعيل TOTP ثم تغيير كلمة المرور، وينشئ بقية الحسابات من واجهة الإدارة (كل حساب يُنشأ بطلب موافَق عليه مسبقاً — PRD A15).
المدير الأول يُنشأ بدور `sysadmin` فيملك `users.manage` و`mfa.reset` و`settings.edit` اللازمة لإدارة الحسابات والأدوار، بينما يبقى دور `head` بلا صلاحيات إدارة النظام.

### 3.5 جدار الحماية

- اسمح فقط بـ`443/tcp` من شبكة القسم والجهات الخاضعة للتدقيق.
- وصول إدارة الخادم عبر SSH من مضيفين محددين مع مصادقة إضافية (CBI 1.2).
- منفذ قاعدة البيانات غير معروض إطلاقاً؛ الوصول المباشر للقاعدة لمديريها فقط عبر `docker compose exec db psql` (PRD D9).

### 3.6 محرّك التنبيهات الدوري (قرار ق1 من مواصفة الوحدة 12)

يُدار المحرّك الدوري للتنبيهات بأمر إدارة Django يُجدوله المشغّل خارجياً (بدون مواطين Celery — فرض العزل B4):

```bash
docker compose exec web python manage.py notifications_scan
```

حدث المسح منعكّس (idempotent) ويمكن تنفيذه أكثر من مرة دون تكرير التنبيهات؛ يُوصى بجدولته مرة واحدة يومياً في وقت ثابت فوق توقيت المحلي (مفضّلاً مبكراً في الصباح) لتغطية تذكيرات مهلة الرد وتأخرات الرد والإغلاق 30/60/90 والمهام المتأخرة واقتراب مواعيد التدقيق، وهو المسؤول أيضاً عن إعادة إرسال البريد المعلَّق في حال فشل خادم SMTP (قرار ق2: فشل البريد لا يُفشل الإجراء المصدر).

مثال جدولة cron على المضيف (يومياً عند الساعة 07:15 بتوقيت بغداد):

```cron
15 7 * * * cd /srv/unified-audit-system && docker compose exec -T web python manage.py notifications_scan >> /var/log/uas-notifications.log 2>&1
```

متغير البيئة `NOTIFICATIONS_BASE_URL` (اختياري) يحدّد العنوان الأساسي للروابط الداخلية في بريد التنبيهات؛ في حالته يُشتق من أول قيمة في `ALLOWED_HOSTS`.
روابط إعادة ضبط كلمة المرور وتفعيل الحساب تستخدم `NOTIFICATIONS_BASE_URL` إن ضُبط؛ وفي غيابه تُبنى من عنوان الطلب نفسه (البروتوكول والمنفذ الفعليان) شرط أن تكون `ALLOWED_HOSTS` قائمة صريحة بلا `*` ولا نطاق يبدأ بنقطة، وإلا رجعت إلى أول قيمة فيها. يُنصح بضبط `NOTIFICATIONS_BASE_URL` في الإنتاج.

### 3.7 النسخ الاحتياطي المجدول (PRD 8.1)

يوفّر المستودع سكربت نسخ احتياطي يومي مع سياسة احتفاظ:

```bash
sudo /srv/unified-audit-system/scripts/backup.sh
```

المتغيرات: `COMPOSE_FILE`، `BACKUP_DIR` (الافتراضي `/var/backups/unified-audit-system`)، `RETENTION_DAYS` (الافتراضي 14). أرشفة الأدلة تتم من داخل حاوية `web` (`/app/media`) فتعمل مع وحدة Docker المسمّاة `media` دون مسار على المضيف؛ وتعذّر الوصول إليها يوقف النسخ الاحتياطي بخطأ بدل تخطّيها بصمت.

النسخة مشفرة افتراضيًا بـ AES-256 (`openssl enc -pbkdf2`) وتُنشأ بأذونات `600` (ومجلد النسخ `700`)؛ اضبط `BACKUP_PASSPHRASE` بجملة سر طويلة عشوائية، ولا تعطّل التشفير بـ `BACKUP_ENCRYPT=0` إلا إذا كانت وسيطة التخزين مشفرة بذاتها. عند فشل `pg_dump` يتوقف السكربت بخطأ قبل التدوير ولا تُحذف النسخ القديمة.

كل نسخة تنتج ملف قاعدة البيانات `uas-<زمن>.sql.gz(.enc)` وأرشيف أدلة `media/` كاملاً `uas-<زمن>.media.tar.gz(.enc)` وملف سلامة `uas-<زمن>.sha256` بتجزئة SHA-256 لكل ملفات النسخة؛ يُتحقق منه آلياً قبل أي استعادة (انظر القسم 3.8).

مثال جدولة cron يوميًا عند الساعة 02:30:

```cron
30 2 * * * POSTGRES_USER=audit_admin POSTGRES_DB=audit_system BACKUP_PASSPHRASE='جملة-سر-طويلة' /srv/unified-audit-system/scripts/backup.sh >> /var/log/uas-backup.log 2>&1
```
### 3.7.1 أثر الإتلاف على النسخ الاحتياطية (M6-03b — قرار D-21)

عند تنفيذ الإتلاف من سجل الاحتفاظ (`/retention/` — حذف صلب للبنود والملفات الفيزيائية وفق PRD D11 وPOL-IS05) تبقى النسخ الاحتياطية المشفّرة تحتفظ بالبيانات المتلفة حتى تداولها بحسب `RETENTION_DAYS`. يُنظر إلى ذلك كضمانة استرجاع لا كسرًا للإتلاف؛ إذ لا يمكن الوصول إلى هذه البيانات من واجهة التطبيق بعد الإتلاف، وسجل الإتلاف (`retention_destructionrecord`) إلحاقي دائم يوثّق نوع البيانات وتاريخ الإتلاف وطريقته والمسؤول والموافقة. من يريد ضمان إتلاف مطلق يشمل النسخ يقلّص `RETENTION_DAYS` ويدوّر النسخ بعد كل دورية إتلاف.

### 3.8 اختبار الاستعادة الشهري الإلزامي (POL-IS06)

**نسخة لم تُختبر استعادتها تُعدّ غير موجودة.** كل شهر (مثلاً أول يوم أحد، 03:00) شغّل:

```bash
sudo BACKUP_PASSPHRASE='جملة-سر-طويلة' /srv/unified-audit-system/scripts/restore_test.sh
```

يتحقق السكربت من مظف SHA-256 لآخر نسخة، ثم يستعيد القاعدة في حاوية `postgres:16-alpine` مؤقتة معزولة (لا تلمس الإنتاج) مع `ON_ERROR_STOP`، ويفحص أرشيف الأدلة، ويقيس زمن الاستعادة RTO ويفشل صراحةً عند أي تلف أو تجاوز الحد الأقصى (افتراضياً 14400 ثانية = 4 ساعات وفق PRD 11). **وثّق نتيجة كل تشغيل (النسخة، RTO بالثواني، التاريخ، المنفّذ) في سجل اختبارات الاستعادة الشهري** — هذا السجل دليل مطابقة يتطلبه المدقق الخارجي.

**التحقق من سلسلة التدقيق وسلامة الأدلة على النسخة المستعادة (M6-04):** بعد نجاح استعادة psql يُنشئ السكربت شبكة Docker مؤقتة معزولة (`uas-restore-net-<pid>`) ويربط حاوية القاعدة بها بـ alias `db`، ثم يشغّل صورة التطبيق (عبر `RESTORE_WEB_IMAGE` أو حلّها من `docker compose images -q web`) مع ربط الأدلة المستخرجة للقراءة فقط على `/app/media` لينفّذ على القاعدة المستعادة:

```bash
python manage.py check_audit_chain        # سلامة سلسلة تجزئة سجل التدقيق
python manage.py verify_media_integrity   # مطابقة SHA-256 لكل ملف أدلة ومرفق (حتى الملغاة منطقيًا)
```

**قاعدة أي نقص = فشل:** فشل أي خطوة — فحص التجزئة، الاستعادة، فحص السلسلة، مطابقة الأدلة، حماية المساحة (يُجمع حجم الأرشيف + المجموع غير المضغوط مقابل المساحة الحرة قبل الاستخراج) — يُفشل الاختبار الكامل برمز خروج 1 ويسجَّل سبب الفشل عبر `record_ops_status` في وحدة `ops`.

للاستعادة اليدارية في بيئة معزولة:
`openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -in uas-YYYYMMDD-HHMMSS.sql.gz.enc -pass pass:جملة-السر | gunzip -c | docker compose exec -T db psql -U $POSTGRES_USER $POSTGRES_DB`.
وللنسخ غير المشفرة (عند `BACKUP_ENCRYPT=0`): `gunzip -c uas-YYYYMMDD-HHMMSS.sql.gz | docker compose exec -T db psql -U $POSTGRES_USER $POSTGRES_DB`.

---



### 3.9 حصانة سجل التدقيق (PRD D4)

حصانة سجل التدقيق ثلاث طبقات يجب توفرها معاً في الإنتاج، وكلها تُطبَّق آلياً عند اتباع البنية أعلاه:

1. **مُحفِِّز قاعدة البيانات append-only:** ترحيل `apps/auditlog/migrations/0002_append_only.py` ينشئ على PostgreSQL مُحفِِّز `audit_event_append_only` يرفض أي `UPDATE` أو `DELETE` على جدول `auditlog_auditevent` برفع استثناء.
2. **فصل حساب التطبيق عن حساب الإدارة:** خدمة `web` (وقت التشغيل) تعمل بـ**دور التطبيق** `POSTGRES_APP_USER` المحدود: بلا SUPERUSER، بلا ملكية جداول (المالك هو حساب الإدارة الذي يشغّل الترحيلات فقط)، وبلا `CREATE` على المخطط. يُنشئه `deploy/postgres/init/01-create-app-role.sh` عند أول تهيئة، ويُسحب منه `UPDATE`/`DELETE` على جدول سجل التدقيق آلياً بواسطة ترحيل `apps/auditlog/migrations/0006_restrict_app_role.py` (يقرأ `POSTGRES_APP_USER` من البيئة وقت الترحيل). وبهذا لا يعتمد المنع على المُحفِِّز وحده: حتى لو أسقط مالك الجدول المُحفِِّز يبقى دور التطبيق عاجزاً عن التعديل والحذف.
3. **فحص نشر آلي:** `docker compose exec web python manage.py check --deploy` يفحص فعلياً على PostgreSQL أن حساب التطبيق ليس Superuser (`auditlog.E001`)، وليس مالك جدول سجل التدقيق (`auditlog.E002`)، ولا يملك صلاحية UPDATE/DELETE عليه (`auditlog.E003`)، ويفشل النشر إن انتُهك أي شرط.

**الإثبات الفعلي (إلزامي بعد كل نشر وكل استعادة):**

```bash
POSTGRES_USER=audit_admin POSTGRES_APP_USER=audit_app scripts/verify_db_privileges.sh
```

يُفشل السكربت إن كان دور التطبيق Superuser أو مالك الجدول أو يملك UPDATE/DELETE، ويجرّب فعلياً `UPDATE` و`DELETE` بحساب التطبيق فيجب أن يُرفضا بصلاحية، ويتحقق من وجود المُحفِِّز.

> ملاحظة: في بيئة التطوير على SQLite تُتجاهل هذه الفحوص (لا صلاحيات PostgreSQL)، وترحيل 0006 لا يفعل شيئاً إلا على PostgreSQL مع ضبط `POSTGRES_APP_USER`.
> **للترقيات على تركيبات قائمة:** بيانات `pgdata` الحالية لا يُعاد تشغيل init scripts عليها؛ طبّق يدوياً بحساب الإدارة: أنشئ دور التطبيق بأذونات `01-create-app-role.sh`، ثم `ALTER DEFAULT PRIVILEGES FOR ROLE "<المالك>" ...`، ثم شغّل الترحيلات (`docker compose run --rm migrate`) لسحب صلاحيات سجل التدقيق، ثم `manage.py check --deploy` و`verify_db_privileges.sh`.

---
### 3.10 سلسلة تجزئة سجل التدقيق والفحص الأسبوعي (LOG-001)

كل إدخال في سجل التدقيق يحمل `prev_hash` و`entry_hash` (SHA-256) مربوطاً بالإدخال السابق بدءاً من بذرة `0000…0`، فيكشف أي تعديل أو حذف أو إعادة ترتيب بعد وقوعه. يُنشأ الإدخال داخل معاملة واحدة مع قفل استشاري (`pg_advisory_xact_lock`) يمنع سباق تسلسل السلسلة عند التزامن.

**الإجراء الأسبوعي الإلزامي (يوثَّق نتيجته في محضر المراجعة الأسبوعية):**

```bash
docker compose exec web python manage.py check_audit_chain
# المتوقع: check_audit_chain: OK (N events verified)
```

- عند فشل الأمر (رمز خروج 1) مع «prev_hash does not match» أو «entry_hash mismatch»: يُعامل فوراً كحادثة أمنية محتملة (محاولة عبث بسجل التدقيق) — تُعزل النسخة الاحتياطية الأخيرة السليمة وتُصعَّد لمدير القسم ولجنة التدقيق وفق خطة الطوارئ.
- لا تُستخدم أداة `backfill_audit_chain` في الإنتاج إلا بإدارة تغيير موثّقة وبعد عزل الحادثة، لأنها تُعيد بناء السلسلة وتُطمس أثر العبث في السلسلة (يبقى أثر العبث في النسخ الاحتياطية).
- تُستكمل حماية الطبقة-الأولى (مُحفِّز append-only وسحب صلاحيات UPDATE/DELETE) وفق §3.9 أعلاه؛ فحص السلسلة طبقة كشف وليست بديلاً عن المنع.

### 3.11 التثبيت المعزول عن الإنترنت (Air-gapped)

النظام يجب ألا يعتمد على أي اتصال خارجي وقت التشغيل (لا CDN ولا خطوط خارجية ولا `pip install` وقت التشغيل). كل الاعتماديات تدخل البيئة المعزولة عبر الحزم المعتمدة:

1. **الصور مثبّتة بالـdigest:** `docker-compose.yml` يثبّت صور PostgreSQL وNginx بوسم + digest (`postgres:16-alpine@sha256:…`) وبناء مشتق للـproxy من أساس مثبت بالـdigest (`deploy/Dockerfile.proxy`: `nginx:1.29-alpine@sha256:…` + `apk upgrade`) فلا تتغير الصورة خلف الوسم ولا تُنشر إلا بعد ترقية حزمها الأمنية. أي ترقية للصور الأساسية يجري بإدارة تغيير مع digest جديد مُدقَّق بـTrivy أولاً.
2. **نقل الصور:** من جهاز متصل مؤقت ومُراجَع:

```bash
docker compose build web
docker save unified-audit-system-web:latest | gzip > uas-web-<version>.tar.gz
docker pull postgres:16-alpine@sha256:32d89e53fae4fdd5b1dfc4d5b3bab30ddc63bc11828467ac89f80e4fcb9ae585
docker pull nginx:1.29-alpine@sha256:5616878291a2eed594aee8db4dade5878cf7edcb475e59193904b198d9b830de
# صورة الـproxy تُبنى من الأساس أعلاه: docker compose build proxy
# يُحفظ بمراجع الوسم+digest نفسها المثبتة في docker-compose.yml لا بالوسم الحرج
# («docker save postgres nginx» يستخدم :latest افتراضياً وقد يفشل أو يحفظ صوراً غير صور النشر):
docker save postgres:16-alpine@sha256:32d89e53fae4fdd5b1dfc4d5b3bab30ddc63bc11828467ac89f80e4fcb9ae585 \
  uas-proxy:local \
  | gzip > uas-base-images.tar.gz
```

ثم على الخادم المعزول: `docker load -i uas-*.tar.gz` قبل `docker compose up -d`.

3. **حزم بايثون:** تُبنى wheelhouse محلياً وتُنقل كاملة:

```bash
pip download -r requirements.txt -d wheelhouse/
# تُنقل wheelhouse/ مع الكود، ثم على الخادم المعزول:
pip install --no-index --find-links=wheelhouse/ -r requirements.txt
```

4. **التحقق من عدم الاتصال:** لا توجد أي `pip install` أو سحب صور في نقطة التشغيل؛ فحص Trivy الدوري يجري في CI (خارج الشبكة المعزولة) على نفس الـdigests المستخدمة في الإنتاج، وتُنقل نتائجه مع حزمة الإصدار.

### 3.12 الحالة التشغيلية ومزامنة الوقت (M6 — PR 2)

يحافظ النظام صفوف حالة تشغيلية لكل مكوِّن من مكونات المراقبة (النسخ الاحتياطي، اختبار الاستعادة، سلامة سلسلة التدقيق، مزامنة الوقت، المسح الدوري للتنبيهات، فحص البرمجيات الخبيثة) في جدول `ops_opsstatus`: صف وحيد لكل مكوِّن يحمل الحالة (سليم/فشل/غير معروف)، المصدر، وصفاً قصيراً، ووقت آخر مراقبة. تُسجل كل قيمة أحداث تدقيق من نوع `ops_status_recorded`، باستثناء تسجيل مكوِّن `audit_chain` من داخل فحص السلسلة نفسه لألا يلوث السلسلة الذي يفحصها.

المصادر الموصولة تلقائياً:

- `scripts/backup.sh`: يسجل `ok` بعد إكمال النسخة (الوصف يحمل الطابع الزمني)، و`failed` عند أي فشل عبر مصيد الخروج.
- `scripts/restore_test.sh`: يسجل من جانب الإنتاج بعد الاختبار المعزول — `ok` مع RTO المقاس، أو `failed` قبل الخروج عند أي فشل.
- `manage.py check_audit_chain`: يسجل `ok` مع عدد الأحداث المتحققة أو `failed` مع معرّف الحدث المكسور.
- `manage.py notifications_scan`: يسجل `ok` مع عدد التنبيهات والبريد المعاد ، أو `failed` مع نص الخطأ.

تسجيل مزامنة الوقت يتم عبر سكربت المضيف `scripts/ntp_check.sh` الذي يقرأ `chronyc tracking`: إذا كان `Leap status: Normal` يسجل `ok`، وإلا يسجل `failed`. مثال جدولة cron على المضيف (كل 15 دقيقة):

```cron
*/15 * * * * /srv/unified-audit-system/scripts/ntp_check.sh >> /var/log/uas-ntp.log 2>&1
```

للتسجيل اليدوي أو البرمجي من أي مصدر آخر:

```bash
docker compose exec -T web python manage.py record_ops_status \
  --component backup --status ok --source "scripts/backup.sh" --detail "stamp=uas-20261215-023000"
```

يفشل الأمر بـ `CommandError` عند مكوِّن غير معروف أو حالة غير صالحة. المكوِّن `clamav` محجوز لمهمة الحجر الوقائي (M6 — PR 3).

لوحة الصحة التشغيلية (M6 — PR 5): صفحة قراءة فقط على `GET /ops/health/` لدور `sysadmin` الذي يملك الصلاحية `system.health_view` (تُزرع عبر `manage.py seed_roles`). تعرض الصفحة حالة كل مكوِّن مع وقت آخر مراقبة والمصدر، وتطبق عتبات القِدَم (D-10): تجاوز العتبة — `ntp` ساعة، `backup`/`notifications_scan`/`clamav` 26 ساعة، `audit_chain` 8 أيام، `restore_test` 32 يومًا — يجعل الحالة المعروضة «غير معروف (قِدَم)» وليس «سليم». غياب البيانات يعني `unknown` ليس `ok`.

---

## 4. تحديث الإصدار (إدارة التغيير — PRD 13.3)

كل تحديث يمر بعملية إدارة التغيير المعتمدة (SES) مع توثيق UAT قبل النشر ولا يُنشر إصدار دونها:

```bash
# 1) نسخة احتياطية قبل كل هجرة (إجراء مطلوب — PRD 8.1)
docker compose exec db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip > backup_pre_$(date +%F).sql.gz

# 2) نقل الكود/الصورة الجديدة من المستودع المحلي، ثم
docker compose build && docker compose up -d

# 3) تطبيق الهجرات (بحساب الإدارة عبر خدمة migrate)
docker compose run --rm migrate

# 4) تحقق بعد التنفيذ (PRD CBI 10.1)
docker compose exec web python manage.py check
docker compose exec web python manage.py check --deploy
docker compose exec web python manage.py makemigrations --check --dry-run
POSTGRES_USER=audit_admin POSTGRES_APP_USER=audit_app scripts/verify_db_privileges.sh
```

**خطة التراجع:** أعد الصورة السابقة (`docker compose down && docker compose up -d` بالوسم السابق) واستعد النسخة الاحتياطية إن لزم — الهجرات في PostgreSQL معاملاتية فتتراجع تلقائياً عند الفشل، لكن النسخة الاحتياطية تبقى خط الدفاع (PRD 8.1).

**مهل التحديثات الأمنية:** الحرجة خلال 14 يوماً كحد أقصى (POL-RM02)، وغير الحرجة خلال 3 أشهر (POL-IS03) — تُراجع النشرات من جهاز متصل وتُنقل الحزم المعتمدة إلى المستودع المحلي.

---

## 5. النسخ الاحتياطي والاستعادة (POL-IS06 — PRD D7/D8)

- تتولى **تقنية المعلومات** النسخ والاختبار وفق قرار س13.5: نسخة موقعية يومية وأخرى في موقع التعافي من الكوارث (DR Site)، مشفرة AES-256، ونقلها عبر TLS 1.2+، ومفاتيح التشفير **منفصلة** عن النسخ.
- يُشمل مجلد `pgdata` ومجلد `media/` (أدلة العمل والمرفقات على وحدة التخزين الدائمة) وسجلات التطبيق في نطاق النسخ (PRD B14).
- **اختبار الاستعادة** شهري وموثّق عبر `scripts/restore_test.sh` (القسم 3.8) مع تدوين RTO في سجل الاختبارات الشهري.
- أهداف الاستعادة المقترحة (PRD 11): RPO ≤ 24 ساعة، RTO ≤ 4 ساعات، وتعتمدها تقنية المعلومات.

---

## 6. قائمة التحقق بعد النشر

- [ ] `https://<النطاق>/` تفتح بشهادة TLS صالحة، و`http` يُحوَّل إليها.
- [ ] صفحة الدخول عربية RTL، و`/en/` إنكليزية LTR، وتبديل اللغة يعمل.
- [ ] المدير الأول يدخل ويُلزَم بتفعيل TOTP (رمز خاطئ يُرفض) ثم تغيير كلمة المرور.
- [ ] رموز الاسترداد تُعرض مرة واحدة وتعمل.
- [ ] 3 محاولات دخول فاشلة تقفل الحساب 30 دقيقة.
- [ ] `/django-admin/` غير متاح في الإنتاج (مسار التطوير فقط، DEBUG=1) — كل الإدارة تتم من واجهة النظام المحمية بـ TOTP.
- [ ] سجل التدقيق يُظهر كل محاولة دخول بالوقت وعنوان IP **الحقيقي** للعميل (لا عنوان الحاوية الوسيطة).
- [ ] الملفات الثابتة (الشعار، Tajawal، HTMX) تُحمَّل من الخادم دون أي طلب خارجي (PRD F4).
- [ ] `docker compose exec web python manage.py check` نظيف.
- [ ] صلاحيات `UPDATE`/`DELETE` مسحوبة من دور التطبيق على `auditlog_auditevent` وفق 3.8، والمُحفِّز `audit_event_append_only` موجود (PRD D4).
- [ ] تجاوز عتبة الفشل من عنوان واحد (20/15 دقيقة افتراضيًا) يردّ ردًّا عامًا ويقيّد `login_throttled` في سجل التدقيق دون قفل الحسابات نفسها.

---

## 7. استكشاف الأخطاء الشائعة

| العرض | السبب المرجّح | المعالجة |
|---|---|---|
| رموز TOTP تُرفض رغم صحتها | انحراف ساعة الخادم | تحقق من مزامنة NTP الداخلي (`timedatectl`) — PRD 6.2 |
| كل عناوين سجل التدقيق بعنوان واحد | `X-Real-IP` لا يُقرأ لأن الوكيل غير موثوق | تحقق من `TRUSTED_PROXIES` في `.env`/`docker-compose.yml` مطابقةً لشبكة الحاويات |
| `FIELD_ENCRYPTION_KEY must be base64 of 32 bytes` | المتغير غائب أو غير سليم في الإنتاج | ولّد المفتاح كما في 3.2 وأعد التشغيل |
| `DisallowedHost` | النطاق غير مدرج في `ALLOWED_HOSTS` | أضف النطاق الداخلي في `.env` |
| فشل `docker compose up` لغياب شهادة | `certs/server.crt` أو `server.key` غير موجودين | ضع شهادة جهة الإصدار الداخلية في `certs/` |


## تشغيل توسعة الأعمال الدورية والسلف 0.8.0

1. احتفظ بنسخة قابلة للاستعادة قبل التغيير. وثّق عدد القيود العامة وروابط المخالفات. طبّق `python manage.py migrate` ثم `python manage.py seed_roles` من الإصدار نفسه. لا تقرن قيود إطلاق السلف وإطفائها التاريخية.
2. تحقّق من بقاء عدد القيود وروابطها. تمنح `advance.view` عرض السلف وتصديرها لرئيس القسم والمشرف والمدقق. تقتصر `advance.approve_note` و`advance.send_note` و`advance.approve_closure` على رئيس القسم والمشرف. تبقى الكتابة عبر `periodic_review.write`. لا تضف منحًا عامة للمحاسب. تأكد من ربط حسابه بجهته.
3. طبّق إجراءات الترجمة والأصول للإنتاج. تحقّق بعينة اصطناعية من منع الاعتماد الذاتي، وظهور الرسالة بعد الإرسال فقط للجهة المقصودة، ومن تسجيل تصدير السجل العام وتقرير السلف. راجع [دليل الدورة](specs/periodic-review-advances.md).
4. المرفقات الجديدة مؤجّلة لحين موافقة تقنية المعلومات على M6-01 وتوفّر الفحص والحجر واجتياز اختبارات الرفع والتنزيل. لا يوجد مسار رفع للسلف في هذا الإصدار.
5. للرجوع أوقف الكتابة واحتفظ بنسخة متسقة، وحافظ على جداول السلف والسجل الرقابي. أعد نسخة تطبيق متوافقة بعد التحقق من تعاملها مع الأنواع الجديدة. لا تشغّل تهيئة صلاحيات قديمة تحذف المنح الجديدة دون مراجعة، ولا تعكس الهجرات بحذف البيانات. اختبر العزل وسلامة السجل قبل إعادة الخدمة.
