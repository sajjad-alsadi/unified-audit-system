# دليل النشر والتشغيل — نظام التدقيق الموحّد

> **التصنيف:** محدود التداول — هذا الدليل يوثّق آلية النشر والتشغيل وفق PRD القسم 13 (البنية التحتية والنشر) و13.3 (إدارة التغيير).
> **آخر تحديث:** مراجعة أمنية شاملة — توحيد متطلبات الإنتاج وحدود حماية سجل التدقيق.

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
| `POSTGRES_APP_USER` / `POSTGRES_APP_PASSWORD` | **دور التطبيق محدود الصلاحيات** الذي يشغّله Django وقت التشغيل: بلا SUPERUSER وبلا إنشاء كائنات، ويُسحب منه UPDATE/DELETE على جدول سجل التدقيق تلقائياً (PRD D4). يُنشئه `deploy/postgres/init/01-create-app-role.sh` عند أول تهيئة ويجب أن يختلف عن `POSTGRES_USER`. **`POSTGRES_APP_USER` إلزامي في `.env` ولو كان `audit_app`:** تقرؤه خدمة `migrate` لتسحب صلاحيات هذا الدور، وتقف الترحيلات في الإنتاج برسالة `POSTGRES_APP_USER must be a valid role name in production` إن غاب |
| `POSTGRES_HOST` | `db` (داخل شبكة الحاويات) |
| `FIELD_ENCRYPTION_KEY` | **إلزامي في الإنتاج** — base64 لـ32 بايتاً: `python -c "import base64,os; print(base64.b64encode(os.urandom(32)).decode())"`. يشفّر أسرار TOTP؛ يُحفظ منفصلاً عن النسخ الاحتياطية ويديره مدير التطبيق (PRD 9.5 وD8) |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_TLS` | **إلزامي في الإنتاج** — مزود SMTP فعلي وTLS مدعوم؛ لا يُسمح بـ`console.EmailBackend` في الإنتاج، ويفشل الفحص عند غيابه |
| `SMTP_USER` / `SMTP_PASSWORD` | بيانات مصادقة SMTP عند طلب المزود لها؛ تُحفظ في `.env` المحمي أو في secret manager، ولا تُكتب في السجلات |
| `DEFAULT_FROM_EMAIL` | عنوان المرسل المعتمد لرسائل الاستعادة والتنبيهات |
| `NOTIFICATIONS_BASE_URL` | اختياري ومطلوب عملياً في الإنتاج — العنوان الخارجي الأساسي للروابط في البريد؛ إن غاب تُبنى الروابط من الطلب مع القيود الموثقة أدناه |
| `FIRST_ADMIN_*` | بيانات المدير الأول (كلمة المرور بقناة مستقلة عن هذا الملف) |
| `TRUSTED_PROXIES` | `172.28.0.0/24` (يضبطه `docker-compose.yml` تلقائياً — قائمة الوكلاء الموثوقين لقراءة `X-Real-IP`) |
| `LOGIN_IP_MAX_FAILURES` / `LOGIN_IP_WINDOW_MINUTES` | اختياريان — حد معدل الدخول لكل IP ضد رشّ كلمات المرور؛ الافتراضي 20 فشلًا خلال 15 دقيقة، وبعده ردّ عام دون فحص كلمة المرور وحدث `login_throttled` في سجل التدقيق (PRD A7) |
| `CORRESPONDENCE_UPLOADS_UNTIL` | آخر يوم يُسمح فيه برفع ملفات سجل البريد قبل تشغيل فحص البرمجيات الخبيثة، بصيغة `YYYY-MM-DD` وتوقيت بغداد، واليوم نفسه مسموح (مواصفة سجل البريد §9). إن غاب في الإنتاج أو انقضى رُفض الرفع وحده، ويبقى العرض والتنزيل والسحب. القيمة غير الصحيحة ترفض الإقلاع. لا يُمدَّد إلا بتجديد مكتوب من المالك |

### 3.3 البناء والتشغيل

```bash
# من جذر المشروع على خادم الإنتاج (بعد نقل الكود أو صورة الحاوية من المستودع المحلي)
docker compose build
docker compose up -d
docker compose ps                 # web وdb وproxy كلها healthy
```

ما يفعله التركيب:

- `web`: Gunicorn على المنفذ الداخلي 8000 بمستخدم غير جذر (`uas`)، والملفات الثابتة مجمعّة أثناء البناء (`collectstatic`)، ومجلد `media/` (أدلة العمل والمرفقات) على وحدة تخزين دائمة `media` تحفظ الملفات المرفوعة عبر عمليات تحديث الإصدار وإعادة البناء (POL-IS05). يتصل بقاعدة البيانات بـ**دور التطبيق** `POSTGRES_APP_USER` لا بحساب الإدارة. مهلة العامل 120 ثانية (`--timeout`) ومهلة قراءة nginx 130 ثانية، وعدد العمال يُضبط بالمتغير `WEB_CONCURRENCY` (الافتراضي 3).
- `migrate`: خدمة لمرة واحدة تُطبّق الترحيلات بـ**حساب الإدارة** `POSTGRES_USER` (المالك الوحيد لكائنات قاعدة البيانات)، وتحتاج `POSTGRES_APP_USER` في `.env` (§3.2)، ولا تبدأ `web` إلا بعد اكتمالها بنجاح.
- `db`: PostgreSQL 16 بحجم `pgdata` دائم، منفذه **غير معروض خارج شبكة الحاويات** (PRD 13.3). عند أول تهيئة يُنشئ `deploy/postgres/init/01-create-app-role.sh` دور التطبيق محدود الصلاحيات تلقائياً.
- `proxy`: nginx يستمع على 443 (TLS 1.2/1.3) ويحوّل 80 إليه، ويرفع ترويسات `X-Real-IP` و`X-Forwarded-Proto`. يخفي إصداره (`server_tokens off`)، ويقيّد معدل طلبات مسار الدخول لكل IP (`limit_req`، ردّ 429)، ويترك ترويستي HSTS وX-Frame-Options لـDjango وحده.
- الشبكة الداخلية `172.28.0.0/24` ثابتة، والمنفذان `80` و`443` منشوران للشبكة المحلية (80 للتحويل إلى HTTPS فقط). لا توجد حاوية `worker` في هذا التركيب؛ مهام التنبيهات الدورية تُدار بأمر Django عبر جدولة خارجية كما في §3.6.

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

**بريد الإنتاج:** عند `DEBUG=0` يرفض الإقلاع إذا غاب `SMTP_HOST` أو عُدّ `SMTP_TLS` معطلاً، ويُستخدم مزود SMTP بدلاً من Console backend. هذا فحص للإعداد فقط ولا يثبت تسليم الرسالة؛ قبل اعتماد النشر أرسل رسالة اختبار إلى عنوان داخلي معتمد وتحقق من عدم ظهور رموز الاستعادة أو روابط التفعيل في سجلات الحاوية.

### 3.7 النسخ الاحتياطي المجدول (PRD 8.1)

يوفّر المستودع سكربت نسخ احتياطي يومي مع سياسة احتفاظ:

```bash
sudo /srv/unified-audit-system/scripts/backup.sh
```

المتغيرات: `COMPOSE_FILE`، `BACKUP_DIR` (الافتراضي `/var/backups/unified-audit-system`)، `RETENTION_DAYS` (الافتراضي 14). أرشفة الأدلة تتم من داخل حاوية `web` (`/app/media`) فتعمل مع وحدة Docker المسمّاة `media` دون مسار على المضيف؛ وتعذّر الوصول إليها يوقف النسخ الاحتياطي بخطأ بدل تخطّيها بصمت.

التشفير إلزامي ومصادَق عليه: يمرّ تصريف القاعدة وأرشيف الأدلة في أنبوب واحد `… | gzip | gpg --symmetric --cipher-algo AES256` مع `pipefail`، فلا يُكتب على القرص أي محتوى نصي واضح، ويكشف رمز MDC في صيغة OpenPGP أي تعديل على النسخة عند فك التشفير. `BACKUP_ENCRYPT=0` يُرفض فشلًا، وكذلك ضبط `BACKUP_PASSPHRASE` في البيئة. يتطلب ذلك وجود `gpg` على الخادم (`gnupg` في Ubuntu). تُنشأ الملفات بأذونات `600` ومجلد النسخ `700`، وعند فشل أي مرحلة يتوقف السكربت قبل التدوير ولا تُحذف النسخ القديمة.

**مفاتيح منفصلة في ملفات مقيّدة (POL-IS06):** عبارة مرور للقاعدة وأخرى مختلفة للأدلة، كلٌّ في ملف يملكه `root` بأذونات `600` (أو `400`). يرفض السكربت ملفًا مفقودًا أو مقروءًا للمجموعة أو للآخرين أو مملوكًا لغير المشغِّل، ويرفض تطابق العبارتين. احفظ نسخة من العبارتين خارج الخادم لدى أمين المفاتيح؛ فقدانهما يعني فقدان النسخ.

```bash
sudo install -d -m 700 /etc/unified-audit-system
sudo sh -c 'umask 077; openssl rand -base64 48 > /etc/unified-audit-system/backup-db.key'
sudo sh -c 'umask 077; openssl rand -base64 48 > /etc/unified-audit-system/backup-media.key'
```

المتغيران `BACKUP_DB_KEY_FILE` و`BACKUP_MEDIA_KEY_FILE` يحددان مساري الملفين (الافتراضيان أعلاه).

كل نسخة تنتج ملف قاعدة البيانات `uas-<زمن>.sql.gz.gpg` وأرشيف أدلة `media/` كاملاً `uas-<زمن>.media.tar.gz.gpg` وملف سلامة `uas-<زمن>.sha256` بتجزئة SHA-256 لكل ملفات النسخة؛ يُتحقق منه آلياً قبل أي استعادة (انظر القسم 3.8). النسخ القديمة بصيغة `.enc` تبقى قابلة للاستعادة حتى يدوّرها `RETENTION_DAYS`.

مثال جدولة cron يوميًا عند الساعة 02:30 (لا عبارة مرور في سطر الجدولة):

```cron
30 2 * * * POSTGRES_USER=audit_admin POSTGRES_DB=audit_system /srv/unified-audit-system/scripts/backup.sh >> /var/log/uas-backup.log 2>&1
```

> نسخة موقع التعافي (DR) خارج الخادم ليست جزءًا من السكربت؛ نقلها وتوقيع بيانها قرار بنية تحتية لدى تقنية المعلومات.
### 3.7.1 أثر الإتلاف على النسخ الاحتياطية (M6-03b — قرار D-21)

عند تنفيذ الإتلاف من سجل الاحتفاظ (`/retention/` — حذف صلب للبنود والملفات الفيزيائية وفق PRD D11 وPOL-IS05) تبقى النسخ الاحتياطية المشفّرة تحتفظ بالبيانات المتلفة حتى تداولها بحسب `RETENTION_DAYS`. يُنظر إلى ذلك كضمانة استرجاع لا كسرًا للإتلاف؛ إذ لا يمكن الوصول إلى هذه البيانات من واجهة التطبيق بعد الإتلاف، وسجل الإتلاف (`retention_destructionrecord`) إلحاقي دائم يوثّق نوع البيانات وتاريخ الإتلاف وطريقته والمسؤول والموافقة. من يريد ضمان إتلاف مطلق يشمل النسخ يقلّص `RETENTION_DAYS` ويدوّر النسخ بعد كل دورية إتلاف.

### 3.8 اختبار الاستعادة الشهري الإلزامي (POL-IS06)

**نسخة لم تُختبر استعادتها تُعدّ غير موجودة.** كل شهر (مثلاً أول يوم أحد، 03:00) شغّل:

```bash
sudo /srv/unified-audit-system/scripts/restore_test.sh
```

يتحقق السكربت من مظف SHA-256 لآخر نسخة، ثم يستعيد القاعدة في حاوية `postgres:16-alpine` مؤقتة معزولة (لا تلمس الإنتاج) مع `ON_ERROR_STOP`، ويفحص أرشيف الأدلة، ويقيس زمن الاستعادة RTO ويفشل صراحةً عند أي تلف أو تجاوز الحد الأقصى (افتراضياً 14400 ثانية = 4 ساعات وفق PRD 11). **وثّق نتيجة كل تشغيل (النسخة، RTO بالثواني، التاريخ، المنفّذ) في سجل اختبارات الاستعادة الشهري** — هذا السجل دليل مطابقة يتطلبه المدقق الخارجي.

**التحقق من سلسلة التدقيق وسلامة الأدلة على النسخة المستعادة (M6-04):** بعد نجاح استعادة psql يُنشئ السكربت شبكة Docker مؤقتة معزولة (`uas-restore-net-<pid>`) ويربط حاوية القاعدة بها بـ alias `db`، ثم يشغّل صورة التطبيق (عبر `RESTORE_WEB_IMAGE` أو حلّها من `docker compose images -q web`) مع ربط الأدلة المستخرجة للقراءة فقط على `/app/media` لينفّذ على القاعدة المستعادة:

```bash
python manage.py check_audit_chain        # سلامة سلسلة تجزئة سجل التدقيق
python manage.py verify_media_integrity   # مطابقة SHA-256 لكل ملف أدلة ومرفق وملف سجل بريد (حتى الملغاة منطقيًا والمسحوبة)
```

**قاعدة أي نقص = فشل:** فشل أي خطوة — فحص التجزئة، الاستعادة، فحص السلسلة، مطابقة الأدلة، حماية المساحة (يُجمع حجم الأرشيف + المجموع غير المضغوط مقابل المساحة الحرة قبل الاستخراج) — يُفشل الاختبار الكامل برمز خروج 1 ويسجَّل سبب الفشل عبر `record_ops_status` في وحدة `ops`.

يقرأ السكربت ملفي المفاتيح نفسيهما (`BACKUP_DB_KEY_FILE` و`BACKUP_MEDIA_KEY_FILE`)، ويُفشل الاختبار إن فشل فك التشفير أو تحقق MDC. للنسخ القديمة بصيغة `.enc` فقط اضبط `BACKUP_PASSPHRASE` عند التشغيل اليدوي.

#### الاستعادة اليدوية

تُستعاد النسخة إلى **قاعدة فارغة لم يُشغَّل عليها `migrate`**، وبـ`ON_ERROR_STOP=1`. النسخة تُنشئ جداولها بنفسها، فالاستعادة فوق قاعدة مُرحَّلة تخلط الاثنتين؛ ودون `ON_ERROR_STOP` يتجاوز `psql` كل خطأ وينتهي برمز نجاح. الأدلة والملفات في أرشيف `media` المستقل، وتُستعاد وحدها إلى وحدة `media`.

**حدد الحالة أولاً**، فالخطوة 3 تختلف:

- **البقاء على 0.27.0 أو أحدث:** أياً كان إصدار النسخة، ومنه نسخة أُخذت قبل الترقية إلى 0.27.0. ومنه أيضاً الرجوع من 0.31.0 إلى 0.30.0، أو من 0.30.0 إلى 0.29.0، أو من 0.29.0 إلى 0.28.0، أو من 0.28.0 إلى 0.27.0، أو أكثر من إصدار منها معاً: بنسخة أُخذت قبل الترقية من الإصدار المطلوب، ومع كود الإصدار الأقدم وصورته قبل الخطوة 1.
- **التراجع إلى إصدار أقدم من 0.27.0:** بنسخة أُخذت قبل الترقية إلى 0.27.0. ضع كود ذلك الإصدار وصورته مكان الحاليين قبل الخطوة 1، فكل الأوامر التالية منه، ومنها `scripts/verify_db_privileges.sh`.

تقرأ الأوامر `POSTGRES_USER` و`POSTGRES_DB` و`POSTGRES_APP_USER` من بيئة الصدفة، فصدّرها أولاً بقيم `.env`.

1. **شغّل القاعدة وحدها على وحدة بيانات جديدة، وأبقِ القديمة.** أوقف الخدمات بـ`docker compose down` **بلا `-v`** (وسيط `-v` يحذف وحدات البيانات). ثم أضف سطر `name` إلى كتلة `volumes:` الموجودة في آخر `docker-compose.yml` (عدّلها ولا تكررها) لتصير:

```yaml
volumes:
  pgdata:
    name: uas_pgdata_restore_YYYYMMDD
  media:
```

   ثم شغّلها، و`--wait` ينتظر جاهزيتها. ينشئ سكربت التهيئة دور التطبيق، وتحتاجه النسخة. لا تشغّل `web` ولا `migrate` قبل موضعهما أدناه.

```bash
docker compose up -d --wait db
```

   أبقِ السطر `name` ما دامت هذه القاعدة هي العاملة، فحذفه يعيد النظام إلى الوحدة القديمة. ولا تُحذف القديمة قبل قبول الاستعادة.

2. استعد النسخة (`pipefail` يُفشل السطر إن فشل فك التشفير). نسخة `scripts/backup.sh` المشفّرة:

```bash
set -o pipefail
gpg --batch --pinentry-mode loopback --passphrase-file /etc/unified-audit-system/backup-db.key \
  --decrypt uas-YYYYMMDD-HHMMSS.sql.gz.gpg | gunzip -c \
  | docker compose exec -T db psql -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" "$POSTGRES_DB"
```

   ونسخة ما قبل الترقية (§4) بلا تشفير، فبلا `gpg`:

```bash
set -o pipefail
gunzip -c backup_pre_YYYY-MM-DD.sql.gz \
  | docker compose exec -T db psql -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" "$POSTGRES_DB"
```

3. **أعد سحب صلاحيات دور التطبيق.** سكربت التهيئة يمنح الدور `UPDATE` و`DELETE` على كل جدول جديد، والنسخة لا تسحبهما، فيستعيدهما الدور حتى على سجل التدقيق. ولا يكفي لذلك تشغيل `migrate`، لأن ما سُجّل في النسخة أنه طُبّق لا يُعاد. نفّذ حالتك وحدها:

   **البقاء على 0.27.0 أو أحدث.** رحّل أولاً، فنسخة أقدم من 0.27.0 بلا جداول سجل البريد، ودونها يفشل الأمر الثاني كله ويبقى سجل التدقيق قابلاً للتعديل:

```bash
docker compose run --rm migrate
docker compose exec -T db psql -v ON_ERROR_STOP=1 -v app_user="$POSTGRES_APP_USER" -U "$POSTGRES_USER" -d "$POSTGRES_DB" <<'SQL'
BEGIN;
REVOKE UPDATE, DELETE, TRUNCATE, TRIGGER ON auditlog_auditevent, correspondence_entryfile, correspondence_filewithdrawal, correspondence_entryparticipant FROM :"app_user";
REVOKE DELETE, TRUNCATE, TRIGGER ON correspondence_entry, correspondence_registercounter FROM :"app_user";
REVOKE TRUNCATE, TRIGGER ON reports_periodicreport FROM :"app_user";
REVOKE DELETE, TRUNCATE, TRIGGER ON reports_reportpreparer FROM :"app_user";
REVOKE DELETE, TRUNCATE, TRIGGER ON reports_reportcorrection FROM :"app_user";
REVOKE DELETE, TRUNCATE, TRIGGER ON correspondence_lettertemplate, correspondence_templateversion FROM :"app_user";
REVOKE UPDATE, DELETE, TRUNCATE, TRIGGER ON correspondence_templateeditor, correspondence_gapdismissal FROM :"app_user";
REVOKE UPDATE, DELETE, TRUNCATE, TRIGGER ON correspondence_referral FROM :"app_user";
COMMIT;
SQL
```

   وإن بقيت على إصدار أقدم من 0.31.0 فاحذف سطر `reports_reportcorrection` قبل التنفيذ، وإن بقيت على أقدم من 0.30.0 فاحذف معه سطر `correspondence_referral`، وإن بقيت على أقدم من 0.29.0 فاحذف معهما سطري `correspondence_lettertemplate` و`correspondence_templateeditor`، وإن بقيت على 0.27.0 نفسه فاحذف معها سطر `reports_reportpreparer`: جداولها أُضيفت في 0.31.0 و0.30.0 و0.29.0 و0.28.0، وتسمية جدول غير موجود تُفشل الأمر كله.

   **التراجع إلى إصدار أقدم من 0.27.0.** سجل التدقيق وحده، وبلا ترحيل:

```bash
docker compose exec -T db psql -v ON_ERROR_STOP=1 -v app_user="$POSTGRES_APP_USER" -U "$POSTGRES_USER" -d "$POSTGRES_DB" <<'SQL'
REVOKE UPDATE, DELETE, TRUNCATE, TRIGGER ON auditlog_auditevent FROM :"app_user";
SQL
```

4. تحقق ثم شغّل البقية. لا يُفتح النظام إن فشل السكربت:

```bash
scripts/verify_db_privileges.sh && docker compose up -d
docker compose exec web python manage.py check --deploy
docker compose exec web python manage.py check_audit_chain
docker compose exec web python manage.py verify_media_integrity
```

   إن بقيت على 0.27.0 بنسخة أقدم منه فأكمل بعدها «تشغيل سجل البريد ورقم التقارير 0.27.0» من خطوته 4 (زرع الصلاحيات).

---

### 3.9 حصانة سجل التدقيق (PRD D4)

حصانة سجل التدقيق ثلاث طبقات يجب توفرها معاً في الإنتاج، وكلها تُطبَّق آلياً عند اتباع البنية أعلاه:

1. **مُحفِِّز قاعدة البيانات append-only:** ترحيل `apps/auditlog/migrations/0002_append_only.py` ينشئ على PostgreSQL مُحفِِّز `audit_event_append_only` يرفض أي `UPDATE` أو `DELETE` على جدول `auditlog_auditevent` برفع استثناء.
2. **فصل حساب التطبيق عن حساب الإدارة:** خدمة `web` (وقت التشغيل) تعمل بـ**دور التطبيق** `POSTGRES_APP_USER` المحدود: بلا SUPERUSER، بلا ملكية جداول (المالك هو حساب الإدارة الذي يشغّل الترحيلات فقط)، وبلا `CREATE` على المخطط. يُنشئه `deploy/postgres/init/01-create-app-role.sh` عند أول تهيئة، ويُسحب منه `UPDATE`/`DELETE` على جدول سجل التدقيق آلياً بواسطة ترحيل `apps/auditlog/migrations/0007_enforce_app_role_restrictions.py` (يقرأ `POSTGRES_APP_USER` من البيئة وقت الترحيل). وبهذا لا يعتمد المنع على المُحفِِّز وحده: حتى لو أسقط مالك الجدول المُحفِِّز يبقى دور التطبيق عاجزاً عن التعديل والحذف.
3. **فحص نشر آلي:** `docker compose exec web python manage.py check --deploy` يفحص فعلياً على PostgreSQL أن حساب التطبيق ليس Superuser (`auditlog.E001`)، وليس مالك جدول سجل التدقيق (`auditlog.E002`)، ولا يملك صلاحية UPDATE/DELETE عليه (`auditlog.E003`)، ويفشل النشر إن انتُهك أي شرط.

**سجل البريد وإحالاته وقوالب الكتب ونواقصها المغلقة ورقم التقرير الرسمي ومُعدّو التقرير وتصحيحاته** محميون بالطريقة نفسها: محفِّزات `apps/correspondence/migrations/0003_register_protection.py` و`apps/correspondence/migrations/0004_letter_templates.py` و`apps/correspondence/migrations/0006_letter_gaps.py` و`apps/correspondence/migrations/0007_referrals.py` و`apps/correspondence/migrations/0008_replies.py` و`apps/correspondence/migrations/0009_commissions.py` و`apps/correspondence/migrations/0010_end_letters.py` و`apps/reports/migrations/0009_official_reference_trigger.py` و`apps/reports/migrations/0013_report_preparers_protection.py` و`apps/reports/migrations/0015_report_corrections.py` ترفض تغيير القيد المرقّم وملفاته وسحوبها وإضافة محتوى إلى كتاب مرقّم وتغيير نسخة قالب بعد تفعيلها أو إهمالها وتغيير بند نواقص مغلق وتغيير إحالة أو نسبتها إلى قيد غيرها وربط رد بغير وارد وإغلاق وارد برد لم يصدر وتكليف مهمة بغير وارد أو تكليف مهمة مجدولة وتغيير مصدر المرجع المطبوع في كتاب ونسبة كتاب انتهاء إلى تقرير لم يصدر أو إلى كتاب بدء مهمة أخرى ورجوع العدّاد وتغيير رقم التقرير ووقت اعتماده وحذف مُعِدّ أو استبداله وتغيير ما قُدّم في تصحيح تقرير أو قُرّر فيه وحذفه واعتماده بغير نسخته، ويُسحب من دور التطبيق `TRUNCATE` و`TRIGGER` على هذه الجداول وما لا يفعله التطبيق عليها من `UPDATE` و`DELETE`. يلزم ضبط `POSTGRES_APP_USER` وقت الترحيل، وتقف الهجرة في الإنتاج دونه.

**الإثبات الفعلي (إلزامي بعد كل نشر وكل استعادة):**

```bash
POSTGRES_USER=audit_admin POSTGRES_APP_USER=audit_app scripts/verify_db_privileges.sh
```

يُفشل السكربت إن كان دور التطبيق Superuser أو مالك الجدول أو يملك UPDATE/DELETE، ويجرّب فعلياً `UPDATE` و`DELETE` بحساب التطبيق فيجب أن يُرفضا بصلاحية، ويتحقق من وجود المُحفِِّز. ويُفشل كذلك إن استعاد دور التطبيق صلاحية مسحوبة على سجل البريد أو جدولي التقارير ومُعدّيها.

> ملاحظة: في بيئة التطوير على SQLite تُتجاهل هذه الفحوص (لا صلاحيات PostgreSQL)، وترحيل 0007 يطبّق الفحص fail-closed على PostgreSQL مع ضبط `POSTGRES_APP_USER`، بينما يبقى ترحيل 0006 المنشور دون تعديل.
> **للترقيات على تركيبات قائمة:** بيانات `pgdata` الحالية لا يُعاد تشغيل init scripts عليها؛ طبّق يدوياً بحساب الإدارة: أنشئ دور التطبيق بأذونات `01-create-app-role.sh`، ثم `ALTER DEFAULT PRIVILEGES FOR ROLE "<المالك>" ...`، ثم شغّل الترحيلات (`docker compose run --rm migrate`) لسحب صلاحيات سجل التدقيق، ثم `manage.py check --deploy` و`verify_db_privileges.sh`.

---
### 3.10 سلسلة تجزئة سجل التدقيق والفحص الأسبوعي (LOG-001)

كل إدخال في سجل التدقيق يحمل `prev_hash` و`entry_hash` (SHA-256) مربوطاً بالإدخال السابق بدءاً من بذرة `0000…0`، فيكشف التلف أو الانقطاع أو إعادة الترتيب عند الفحص. يُنشأ الإدخال داخل معاملة واحدة مع قفل استشاري (`pg_advisory_xact_lock`) يمنع سباق تسلسل السلسلة عند التزامن.

**حد التهديد:** السلسلة وبيانات التحقق منها داخل قاعدة البيانات نفسها، لذلك لا تكشف عبثاً متعمداً من مالك قاعدة البيانات أو Superuser يستطيع إعادة حساب السلسلة. الحماية الحالية ضد دور التطبيق والتعديلات العرضية، وليست دليلاً خارجياً ضد مسؤول القاعدة. نقاط التحقق الموقّعة خارج قاعدة البيانات أو مخزن WORM تبقى قرار بنية ومفاتيح لم يُنفَّذ بعد، ولا يجب اعتبارها متوفرة.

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
# 1) نسخة احتياطية قبل كل هجرة (إجراء مطلوب — PRD 8.1)؛ وpipefail يُظهر فشل النسخ
set -o pipefail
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

**خطة التراجع:** الهجرات في PostgreSQL معاملاتية فتتراجع تلقائياً عند الفشل. بعد نجاحها أعد الصورة السابقة (`docker compose down && docker compose up -d` بالوسم السابق)، واستعد النسخة الاحتياطية إن لزم (PRD 8.1).

**الرجوع من 0.31.0 إلى 0.30.0:** إعادة الصورة وحدها لا تكفي، فالكود القديم يفشل في تسجيل أي قيد بريد على القاعدة المُرحَّلة. والطريق بحسب ما استُعمل:

- **لم يُستعمل من ميزاتها شيء بعد:** لم يُقدَّم تصحيح لتقرير ولو رُفض أو سُحب، ولا كتاب انتهاء ولو كان مسودة حُذفت، ولا بند «انتهاء» أغلقه مستخدم. أوقف الخدمة وافحص بصورة 0.31.0 **قبل** تبديلها:

```bash
docker compose stop web
docker compose run --rm migrate python manage.py shell -c "
from apps.correspondence.models import Entry, GapDismissal
from apps.reports.models import ReportCorrection
print('corrections:', ReportCorrection.objects.count())
print('end letters:', Entry.objects.filter(kind='end').count())
print('closed end gaps:', GapDismissal.objects.filter(kind='end', by__isnull=False).count())
"
```

  إن كانت الثلاثة أصفاراً فأعد الهجرات، ولا يُفقد ما أُدخل بعد الترقية:

```bash
docker compose run --rm migrate python manage.py migrate correspondence 0009 &&
docker compose run --rm migrate python manage.py migrate reports 0014
```

  ثم شغّل صورة 0.30.0. الأمر الأول يعيد `correspondence/0010`، ويقف إن وُجد كتاب انتهاء أو بند أغلقه مستخدم. والثاني يعيد `notifications/0011` ثم `reports/0015`، ويقف إن وُجد تصحيح أو تنبيه عنه. كل منهما يفحص موانعه وحده قبل أن يغيّر شيئاً، ولا يعرف موانع الآخر، فلا تتخطَّ الفحص. إن وقف الأول فلا يعمل الثاني ولم يتغير شيء، فاسلك الطريق الثاني. وإن نجح الأول ووقف الثاني فلا تشغّل صورة 0.30.0: أعد `docker compose run --rm migrate` بصورة 0.31.0 فيعود مخطط القاعدة، ثم اسلك الطريق الثاني.

  **إن بقيت على 0.31.0 بعد أن تراجعت عن `correspondence/0010` ثم طُبّقت من جديد، فراجع المهام التي اكتملت أو أُلغيت منذ الترقية.** تطبيقها ثانية يستثني كل مهمة منتهية لحظتها من نقص كتاب الانتهاء كما فعلت الترقية أول مرة، فتزول هذه المهام من «النواقص» ولا يُنشأ كتاب انتهائها. ما لم تُبلَّغ جهته منها يُكتب لها كتاب عام.
- **استُعمل منها شيء:** لا رجوع إلا باستعادة نسخة ما قبل الترقية (§3.8)، القاعدة وملفات `media` معاً من النسخة نفسها، ويُفقد ما أُدخل بعدها. أول تقرير نتائج يصدر بعد الترقية يُنشئ مسودة كتاب انتهائه تلقائياً، وأول تصحيح يُقدَّم يغلق الطريق كذلك، فالطريق الأول لا يبقى متاحاً طويلاً.

**الرجوع أكثر من إصدار واحد، كمن 0.31.0 إلى 0.29.0:** باستعادة نسخة أُخذت قبل الترقية من ذلك الإصدار (§3.8)، لا بعكس الهجرات: يُعكس الأحدث الخالي ثم يقف الأمر عند أول ما استُعمل من الأقدم، فتبقى القاعدة بين إصدارين لا يعمل عليها أي منهما كاملاً. إن حدث ذلك فأعد `docker compose run --rm migrate` بصورة 0.31.0 فيعود مخطط القاعدة، ثم استعد النسخة. ومن يبقى على 0.31.0 بدل الاستعادة يراجع المهام المنتهية منذ الترقية كما في الطريق الأول أعلاه.

**الرجوع من 0.30.0 إلى 0.29.0:** إعادة الصورة وحدها لا تكفي، فالكود القديم يفشل في تسجيل أي قيد بريد على القاعدة المُرحَّلة. والطريق بحسب ما استُعمل:

- **لم يُستعمل من ميزاتها شيء بعد:** لم يُحل وارد، ولم يُربط كتاب بوارد، ولم تُنشأ مهمة من وارد، ولم يُكتب بعد الترقية كتاب داخل النظام بقي بلا رقم ولو حُذف، ومنه المسودة التي ينشئها بدء المهمة أو أُعيد ملؤها من القالب. أوقف الخدمة وأعد الهجرات بصورة 0.30.0 **قبل** تبديلها، فلا يُفقد ما أُدخل بعد الترقية:

```bash
docker compose stop web
docker compose run --rm migrate python manage.py migrate correspondence 0006
```

  ثم شغّل صورة 0.29.0. الأمر يعيد معه هجرة أنواع التنبيهات `notifications/0010`، ويفحص الموانع كلها أولاً، فإن وجد واحداً وقف برسالة ولم يغيّر شيئاً. لا تكمل إلى ما قبل 0006: بيانات كتب 0.29.0 تمنعه.
- **استُعمل منها شيء:** لا رجوع إلا باستعادة نسخة ما قبل الترقية (§3.8)، القاعدة وملفات `media` معاً من النسخة نفسها، ويُفقد ما أُدخل بعدها. أول إحالة، وأول مهمة تبدأ بعد الترقية، تغلقان الطريق الأول.

**الرجوع من 0.29.0 إلى 0.28.0:** إعادة الصورة وحدها لا تكفي، فالكود القديم يفشل في تسجيل أي قيد بريد على القاعدة المُرحَّلة. والطريق بحسب ما استُعمل:

- **لم يُستعمل من ميزاتها شيء بعد:** لا كتاب محرَّر ولو كان مسودة حُذفت، ولا نسخة قالب أنشأها مستخدم، ولا بند نواقص أغلقه مستخدم. أوقف الخدمة وأعد الهجرات بصورة 0.29.0 **قبل** تبديلها، فلا يُفقد ما أُدخل بعد الترقية:

```bash
docker compose stop web
docker compose run --rm migrate python manage.py migrate correspondence 0003
```

  ثم شغّل صورة 0.28.0. والأمر يفحص الموانع كلها أولاً، فإن وجد واحداً وقف برسالة ولم يغيّر شيئاً.
- **استُعمل منها شيء:** لا رجوع إلا باستعادة نسخة ما قبل الترقية (§3.8)، القاعدة وملفات `media` معاً من النسخة نفسها، ويُفقد ما أُدخل بعدها. أول مهمة تبدأ بعد الترقية تُنشئ مسودة كتابها تلقائياً، فالطريق الأول لا يبقى متاحاً طويلاً.

**الرجوع من 0.28.0 إلى 0.27.0 يتطلب كذلك استعادة نسخة ما قبل الترقية:** الكود القديم يفشل في إنشاء تقرير على القاعدة المُرحَّلة، ولا يعرف محتوى ما اعتُمد بالقالب الجديد.

**الرجوع إلى ما قبل 0.27.0 يتطلب دائماً استعادة نسخة ما قبل الترقية (الخطوة 1)، في أي وقت، ويفقد كل ما أُدخل بعدها.** إعادة الصورة وحدها على القاعدة المُرحَّلة لا تكفي: الكود القديم يفشل في إنشاء تقرير ومستخدم، لأن أعمدة أضافها 0.27.0 إلزامية ولا يعرفها. الخطوات في «الاستعادة اليدوية» (§3.8)، حالة التراجع. النسخة بصيغة `.sql.gz` بلا تشفير، فتُقرأ بـ`gunzip -c` بلا `gpg`.

> **تنبيه:** الإصدار 0.25.1 كما نُشر لا يستطيع كتابة أي حدث تدقيق بدور التطبيق المقيّد، فيفشل فيه الدخول وكل إجراء مسجَّل. أُصلح ذلك في 0.27.0. قبل التراجع إليه اطلب من مالك المنتج نسخة تتضمن الإصلاح، ولا تمنح الدور `UPDATE` بديلاً عنه.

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
| `SECRET_KEY must be a unique random value...` | السر غائب أو قصير أو افتراضي/معروف في الإنتاج | ولّد سراً عشوائياً من 32 حرفاً على الأقل وضعه في secret manager، ولا تستعمل قيمة التطوير |
| `SMTP_HOST must be configured with TLS in production` | مزود البريد غائب أو TLS معطّل في الإنتاج | اضبط `SMTP_HOST` و`SMTP_TLS=1` وبيانات SMTP، ثم اختبر إرسال رسالة |
| `DisallowedHost` | النطاق غير مدرج في `ALLOWED_HOSTS` | أضف النطاق الداخلي في `.env` |
| فشل `docker compose up` لغياب شهادة | `certs/server.crt` أو `server.key` غير موجودين | ضع شهادة جهة الإصدار الداخلية في `certs/` |


## تشغيل اعتماد التصحيح وكتاب الانتهاء 0.31.0

إن كنت ترقّي من إصدار أقدم من 0.30.0 فالترقية واحدة: نفّذ أولاً ما يخص «قبل الترقية» في أقسام الإصدارات التي تتخطاها أدناه، ثم رقِّ مرة واحدة، ثم أكمل بقية خطواتها ومعها ما هنا.

لا متغيرات جديدة في `.env`، ولا صلاحيات تُزرع، ولا اعتماديات جديدة.

**قبل الترقية:**

1. **تأكد من وجود من يعتمد التصحيح.** تصحيح تقرير صادر صار يحتاج معتمداً غير مقدّمه: مدير القسم أو معاونه، بصفة محددة وحساب فعّال، يملك اعتماد التقارير وعرضها، وليس من مُعدّي التقرير. **مدير بلا معاون لا يقدر أن يصدر تصحيحاً قدّمه بنفسه**، ويُرفض تقديمه برسالة تقول من يلزم. راجع الحسابات والصفات:

```bash
docker compose exec -T web python manage.py shell -c "
from apps.accounts.models import User
for u in User.objects.filter(role__code='head', is_active=True, is_deleted=False):
    print(u.username, getattr(u, 'head_title', '') or '-', u.has_permission('report.approve'), u.has_permission('reports.view_all'))
"
```

   - **من 0.27.0 أو أحدث:** يلزم سطران على الأقل فيهما `director` أو `deputy` ثم `True True`. ما نقصت صفته يضبطها مدير التطبيق: «إدارة المستخدمين» ← «ضبط الصفة».
   - **من أقدم من 0.27.0:** لا صفة في الإصدار الحالي، فيظهر مكانها `-` في كل سطر. يكفي قبل الترقية سطران على الأقل فيهما `True True`، لحسابين يصلحان مديراً للقسم أو معاوناً له، وتُضبط صفتاهما بعدها (قسم 0.27.0، الخطوة 5).
2. **احصر التقارير السنوية المعتمدة التي لم تصدر:**

```bash
docker compose exec -T web python manage.py shell -c "
from apps.reports.models import PeriodicReport
for r in PeriodicReport.objects.filter(report_type='annual_internal_audit', state='approved'):
    print(r.pk, r.report_number, r.period_year)
"
```

   ما اعتُمد منها من الواجهة الإنكليزية حُفظت بعض قيمه بها، ويصدر بها كما اعتُمد. راجع معاينته قبل إصداره. وتصحيحه بعد صدوره يُكتب بالعربية.
3. **احصر المهام التي صدر تقرير نتائجها ولم تُغلق.** تظهر كلها بعد الترقية في «النواقص» لأن لا كتاب انتهاء لها في النظام. جهّز لكل منها قراراً: يُنشأ كتابها، أو يُغلق بندها بسبب إن كانت الجهة أُبلغت بكتاب سابق. والمكتملة والملغاة قبل الترقية لا تدخل القائمة.

```bash
docker compose exec -T web python manage.py shell -c "
from apps.engagements.models import Engagement
for e in Engagement.objects.filter(is_deleted=False, reports__report_type='engagement_results', reports__state__in=('issued', 'corrected')).exclude(status__in=('completed', 'cancelled')).distinct():
    print(e.engagement_number, e.status, e.division)
"
```

**الترقية:**

4. نسخة احتياطية للقاعدة **ولملفات `media` معاً**، ثم بناء الصورة والترقية والتحقق كما في §4، ومنه `scripts/verify_db_privileges.sh` بنسخته الجديدة: صار يتحقق من جدول التصحيحات. الهجرات `correspondence/0010` و`reports/0015` و`notifications/0011`. احفظ النسختين، فهما طريق الرجوع بعد الاستعمال.
5. التقارير الصادرة والمصحَّحة ونسخها وأرقامها ونسخها الموقّعة لا تتغير. نزّل ملف تقرير صادر وتأكد أنه يُفتح كما كان. والكتب التي كانت تنتظر الاعتماد تبقى مراجعتها صالحة.

**قبل أول تصحيح وأول كتاب انتهاء:**

6. **أبلغ من يصدر التقارير:** «تقديم التصحيح للاعتماد» لا يصدر شيئاً، ويبقى التقرير الصادر نافذاً حتى يعتمد غيره التصحيح. وعند الاعتماد يصدر بالرقم نفسه وباسم من اعتمده.
7. **جرّب داخل الصورة معاينة تصحيح ومعاينة مسودة كتاب انتهاء.** لم يُجرَّب ذلك قبل التسليم في صورة Docker النهائية، بل بالكود نفسه خارجها. والتجربة نفسها استعمال، فلا يبقى بعدها إلا الرجوع بالاستعادة.
8. **راجع قالبي «كتاب انتهاء»:** «سجل البريد» ← «قوالب الكتب».
9. **عالج النواقص:** «سجل البريد» ← «النواقص»، بحسب ما جهّزته في الخطوة 3. مهمة بدأت بكتاب خارج النظام يُكتب عدده وتاريخه في حقلي «كتاب بدء خارج النظام». وإغلاق البند لا يُتراجع عنه، ولا يُنشأ كتابه بعده.
10. **كل ملف مطبوع للتقارير صار بالعربية**، ومنه حزمة التقرير الإداري، أياً كانت لغة واجهة من يطبعه. وما صدر قبل الترقية يبقى كما صدر.

**للرجوع إلى 0.30.0:** قبل أول استعمال بإعادة الهجرات، وبعده باستعادة القاعدة وملفاتها معاً (§4، خطة التراجع). وإن اعتُمد كتاب أو سُجّل وارد أو صدر تقرير بعد الترقية فدوّن رقمه قبل الاستعادة: يعود العدّاد إلى ما قبله، فيُمنح الرقم نفسه مرة أخرى.

## تشغيل متابعة الوارد 0.30.0

إن كنت ترقّي من إصدار أقدم من 0.29.0 فالترقية واحدة: نفّذ أولاً ما يخص «قبل الترقية» في أقسام الإصدارات التي تتخطاها أدناه، ثم رقِّ مرة واحدة، ثم أكمل بقية خطواتها ومعها ما هنا.

لا متغيرات جديدة في `.env`، ولا صلاحيات تُزرع، ولا اعتماديات جديدة.

**الترقية:**

1. نسخة احتياطية للقاعدة **ولملفات `media` معاً**، ثم بناء الصورة والترقية والتحقق كما في §4، ومنه `scripts/verify_db_privileges.sh` بنسخته الجديدة: صار يتحقق من جدول الإحالات. الهجرات `correspondence/0007` إلى `0009` و`notifications/0010`. احفظ النسختين، فهما طريق الرجوع بعد الاستعمال.
2. القيود والكتب القائمة لا تتغير. والكتب التي كانت تنتظر الاعتماد تبقى مراجعتها صالحة: اعتمد واحداً منها إن وُجد وتأكد من عدده.

**قبل أول إحالة بمهلة:**

3. **تأكد أن المسح الدوري يعمل يومياً.** تنبيها «بقي يوم» و«تجاوز المهلة» منه وحده. شغّله يدوياً مرة، ثم تحقق من جدولته:

```bash
docker compose exec -T web python manage.py notifications_scan
```

   إن توقف يوماً نبّه بالتجاوز عند عودته، ولا يعوّض تذكير «بقي يوم» الذي فات يومه. وإحالة سُجّلت بعد مسح اليوم ومهلتها غداً لا يصلها هذا التذكير.

   إن لم يبق من يصله تنبيه التجاوز، بتعطيل الحساب أو سقوط الرؤية، وصل المدير ومعاونه.

   إن ظهر المسح فاشلاً بنص `correspondence_due: failed_referrals=…` فقد فشل تنبيه إحالة أو أكثر واكتملت البقية. ابحث في سجل الخدمة عن `correspondence scan: referral` لمعرفة معرّف الإحالة ونوع الخطأ، والمسح التالي يعيد المحاولة.
4. **راجع شُعب المستخدمين.** مسؤول الشعبة يحيل إلى أعضاء شعبته وحدهم، ومن نُقل من شعبته تسقط رؤيته لما أُحيل إليه فيها.
5. **التنبيهات القديمة:** قد ينقص عدّاد بعض المستخدمين بعد الترقية، لأن تنبيه القيد الذي لم يعد صاحبه يراه صار لا يظهر.

**للرجوع إلى 0.29.0:** قبل أول استعمال بإعادة الهجرات، وبعده باستعادة القاعدة وملفاتها معاً (§4، خطة التراجع). وإن اعتُمد كتاب أو سُجّل وارد أو صدر تقرير بعد الترقية فدوّن رقمه قبل الاستعادة: يعود العدّاد إلى ما قبله، فيُمنح الرقم نفسه مرة أخرى.

## تشغيل كتب المهام وقوالبها 0.29.0

إن كنت ترقّي من إصدار أقدم من 0.28.0 فالترقية واحدة: نفّذ أولاً ما يخص «قبل الترقية» في قسمي 0.28.0 و0.27.0 أدناه، ثم رقِّ مرة واحدة، ثم أكمل بقية خطواتهما ومعها ما هنا.

لا متغيرات جديدة في `.env`، ولا اعتماديات جديدة. وصلاحية واحدة جديدة تُزرع.

**قبل الترقية:**

1. **احصر المهام الجارية.** كل مهمة بدأت ولم تكتمل تظهر بعد الترقية في «النواقص» لأن لا كتاب بدء لها في النظام. جهّز لكل منها قراراً: يُنشأ كتابها، أو يُغلق بندها بسبب إن كانت الجهة أُبلغت بكتاب سابق. والمكتملة والملغاة لا تدخل القائمة.

```bash
docker compose exec -T web python manage.py shell -c "
from apps.engagements.models import Engagement
for e in Engagement.objects.filter(is_deleted=False, started_at__isnull=False).exclude(status__in=('completed', 'cancelled')):
    print(e.engagement_number, e.status, e.division)
"
```

**الترقية:**

2. نسخة احتياطية للقاعدة **ولملفات `media` معاً**، ثم **بناء الصورة من جديد** والترقية والتحقق كما في §4، ومنه `scripts/verify_db_privileges.sh` بنسخته الجديدة. في الصورة ملف جديد للورقة الرسمية، والهجرات `correspondence/0004` إلى `0006`. احفظ النسختين، فهما طريق الرجوع بعد الاستعمال.
3. زرع الصلاحيات: `docker compose exec web python manage.py seed_roles`. دونه لا تظهر شاشة «قوالب الكتب» لأحد.
4. **الكتب التي كانت تنتظر الاعتماد تبقى كما هي**، ومراجعتها المسجّلة صالحة. اعتمد واحداً منها إن وُجد وتأكد من عدده.

**قبل أول اعتماد لكتاب:**

5. **جرّب توليد PDF داخل الصورة.** لم يُجرَّب ذلك قبل التسليم في صورة Docker النهائية، بل بالكود نفسه خارجها. افتح معاينة مسودة كتاب وتأكد من الترويسة والتذييل، واتصال الحروف العربية، وموضع العدد والتاريخ والتوقيع. إن ظهرت مربعات أو غابت الترويسة فأوقف الاعتماد وأبلغ مالك المنتج.
6. **راجع القوالب المفعّلة:** «سجل البريد» ← «قوالب الكتب». إن لزم تعديل فمن يعدّل النسخة لا يفعّلها، فيلزم حسابان بدور مدير القسم ومعاونه.
7. **عالج النواقص:** «سجل البريد» ← «النواقص»، بحسب ما جهّزته في الخطوة 1. إغلاق البند لا يُتراجع عنه، ولا يُنشأ كتابه بعده.

**للرجوع إلى 0.28.0:** قبل أول استعمال بإعادة الهجرات، وبعده باستعادة القاعدة وملفاتها معاً (§4، خطة التراجع). وإن اعتُمد كتاب أو صدر تقرير بعد الترقية فدوّن رقمه قبل الرجوع: يعود العدّاد إلى ما قبله، فيُمنح الرقم نفسه مرة أخرى.

## تشغيل قالب التقرير المطابق 0.28.0

إن كنت ترقّي من إصدار أقدم من 0.27.0 فالترقية واحدة: نفّذ خطوات «تشغيل سجل البريد ورقم التقارير 0.27.0» أدناه، ومعها حصر الخطوة 1 هنا، ثم أكمل من الخطوة 3 هنا.

لا متغيرات جديدة في `.env`، ولا صلاحيات جديدة تُزرع.

**قبل الترقية:**

1. **احصر تقارير نتائج التدقيق التي لم تصدر:**

```bash
docker compose exec -T web python manage.py shell -c "
from apps.reports.models import PeriodicReport
for r in PeriodicReport.objects.filter(report_type='engagement_results', state__in=('under_review', 'approved')).order_by('state'):
    print(r.state, r.pk, r.report_number, r.period_year)
"
```

   - `approved`: يصدر بقالبه القديم قبل الترقية أو بعدها. وبعدها يُطلب له تاريخ اجتماع مناقشة الملاحظات وحضوره، فأصدره قبلها إن كان جاهزاً.
   - `under_review`: بعد الترقية تُدخل فترته واجتماعه وتُعاد مراجعته، ويصدر بالقالب الجديد. المسجَّل من مُعدّيه منشئه وحده؛ لتُطبع أسماء الفريق كله أعده إلى المسودة ثم أرسله.

**الترقية:**

2. نسخة احتياطية ثم **بناء الصورة من جديد** والترقية والتحقق كما في §4، ومنه `scripts/verify_db_privileges.sh` بنسخته الجديدة. في الصورة خطوط وشعاران جديدان في `deploy/fonts/` و`deploy/pdf_assets/`، والهجرات `reports/0011` إلى `0014`. احفظ النسخة، فهي طريق الرجوع.
3. إن كان في السجل تقرير صادر، نزّل ملفه وتأكد أنه يُفتح كما كان.

**قبل أول اعتماد:**

4. **جرّب توليد PDF داخل الصورة.** لم يُجرَّب ذلك قبل التسليم في صورة Docker النهائية، بل بالكود نفسه خارجها. افتح معاينة مسودة تقرير نتائج تدقيق وتأكد من الإطار والشعارين، والنص العربي متصل الحروف، وترقيم الصفحات. إن ظهرت مربعات أو غاب شعار فأوقف الاعتماد وأبلغ مالك المنتج. أما نص مثل `[U+2705]` فرقم رمز لا تغطيه الخطوط، ولا يوقف التقرير.
5. راجع في المعاينة نفسها ما يأتي من الإعدادات: اسم الشركة واسم القسم والتذييل من «الإعدادات» ← «بيانات المؤسسة»، والمقدمة والإيضاحات من «النصوص الثابتة للتقارير». نص بلا إصدار نافذ يُطبع «—». تعديلها بعد الاعتماد لا يغيّر تقريراً معتمداً.
6. **تأكد من وجود مراجع ومعتمد من خارج فريق كل مهمة.** أعضاء الفريق كلهم مُعدّون، فلا يراجعون تقريرها ولا يعتمدونه، ويُرفض إرساله إن لم يبق غيرهم.

**للرجوع إلى 0.27.0:** استعد نسخة ما قبل الترقية (§4، خطة التراجع)، ويُفقد ما أُدخل بعدها. وإن صدر تقرير أو اعتُمد كتاب بعد الترقية فدوّن رقمه قبل الرجوع: يعود العدّاد إلى ما قبله، فيُمنح الرقم نفسه مرة أخرى.

## تشغيل سجل البريد ورقم التقارير 0.27.0

من يوم التشغيل يُغلق السجل الورقي للصادر والوارد، ويأخذ كل كتاب وتقرير رقمه من النظام. **الخطوات بترتيبها.** إلى أن تكتمل الخطوتان 5 و7 يتوقف اعتماد التقارير وإصدارها واعتماد الكتب، ويتوقف تسجيل الوارد إلى الخطوة 7.

**قبل الترقية، على الإصدار الحالي:**

1. **أصدر كل تقرير «معتمد» لم يصدر.** يصدر برقمه القديم. إن كان الإصدار الحالي يعمل بدور التطبيق المقيّد ويفشل فيه الدخول، فالإصدار قبل الترقية متعذر: راجع التنبيه في §4 وارجع إلى مالك المنتج. وما بقي منها معتمداً يأخذ عند إصداره رقماً من السجل برمز صفة معتمده. لحصرها، ومعها ما لا معتمد مسجّلاً له:

```bash
docker compose exec -T web python manage.py shell -c "
from apps.reports.models import PeriodicReport
for r in PeriodicReport.objects.filter(state='approved').select_related('approved_by__role'):
    a = r.approved_by
    print(r.pk, r.report_number, r.period_year, *((a.username, a.role.code if a.role else 'NO ROLE') if a else ['NO APPROVER']))
"
```

   - سطر ينتهي بـ`NO APPROVER`: أصدره قبل الترقية. بعدها يُرفض إصداره، ولا شاشة تضيف معتمداً لتقرير معتمد أو تعيده إلى مسودة. فإن اكتُشف بعد الترقية فلا يُعدَّل في القاعدة يدوياً، ويُرفع إلى مالك المنتج.
   - سطر ينتهي بدور غير `head`: معتمده لم يعد بدور مدير القسم ومعاونه. أصدره قبل الترقية أيضاً، فبعدها لا تُضبط له صفة ويُرفض إصداره. فإن اكتُشف بعد الترقية: يُعاد إليه الدور مؤقتاً بطلب صلاحية نوعه «تغيير دور»، وتُضبط صفته، ويصدر التقرير، ثم يُعاد دوره بطلب ثانٍ. حسابه يجب أن يكون فعّالاً، وكل طلب يحتاج ثلاثة حسابات مختلفة تدير المستخدمين: من يطلب ومن يعتمد ومن ينفّذ. تسقط صفته تلقائياً مع عودة دوره، وتسقط صلاحياته الشخصية مع كل تغيير فتُطلب من جديد.
   - سطر ينتهي بـ`head`: يصدر بعد الترقية إن ضُبطت صفة هذا الحساب في الخطوة 5.
2. **اضبط `.env`:** `POSTGRES_APP_USER` (تقف خدمة `migrate` دونه)، و`CORRESPONDENCE_UPLOADS_UNTIL` على ستة أشهر من يوم التشغيل بصيغة `YYYY-MM-DD`. هو موعد المراجعة الإلزامية للاستثناء من فحص البرمجيات الخبيثة (PRD س11.1)، ويمدده المالك كتابةً. إن بقي فارغاً توقف رفع ملفات السجل، ومنه ملف الصادر الجاهز والنسخة الموقّعة.

**الترقية:**

3. نسخة احتياطية ثم الترقية والتحقق كما في §4، ومنه `scripts/verify_db_privileges.sh`. احفظ هذه النسخة، فهي طريق الرجوع الوحيد.
4. زرع الصلاحيات: `docker compose exec web python manage.py seed_roles`. دونه لا يظهر السجل لأحد.
5. **مدير التطبيق يضبط الصفتين:** «إدارة المستخدمين» ← «ضبط الصفة» لكل حساب بدور مدير القسم ومعاونه: «مدير القسم» أو «معاون المدير». الحسابات القائمة تبدأ «غير محدد»، ولا يعتمد صاحبها ولا يظهر موقّعاً.

**التحويل من الورق:**

6. **أوقف منح الأرقام في السجل الورقي للاتجاهين.** أي رقم يُمنح على الورق بعد الخطوة 7 يتكرر في النظام.
7. **مدير القسم يُدخل رقمي الافتتاح:** «سجل البريد» ← «رقم الافتتاح»: آخر رقم مستعمل في الصادر وآخر رقم في الوارد لهذه السنة، بعد التحقق منهما على الورق. الصفر يعني سجلاً لم يُستعمل. يُصحَّح كل رقم ما دام اتجاهه لم يمنح رقماً، ثم يُقفل نهائياً. السنوات التالية تبدأ من 1 تلقائياً.
8. **طابق أول رقم في كل اتجاه** مع المتوقع (آخر رقم ورقي + 1) قبل تدوينه على الأصل. إن خالفه فتوقف عن التسجيل وأبلغ مالك المنتج، لأن الرقم الممنوح لا يُعاد استعماله.

**للرجوع:** يتطلب دائماً استعادة نسخة ما قبل الترقية ولو لم يُمنح رقم، ويفقد كل ما أُدخل بعدها (§4، خطة التراجع). وإن مُنح رقم فانقل الأرقام الممنوحة وكتبها إلى السجل الورقي قبل الرجوع.

## تشغيل توسعة الأعمال الدورية والسلف 0.8.0

1. احتفظ بنسخة قابلة للاستعادة قبل التغيير. وثّق عدد القيود العامة وروابط المخالفات. طبّق `python manage.py migrate` ثم `python manage.py seed_roles` من الإصدار نفسه. لا تقرن قيود إطلاق السلف وإطفائها التاريخية.
2. تحقّق من بقاء عدد القيود وروابطها. تمنح `advance.view` عرض السلف وتصديرها لرئيس القسم والمشرف والمدقق. تقتصر `advance.approve_note` و`advance.send_note` و`advance.approve_closure` على رئيس القسم والمشرف. تبقى الكتابة عبر `periodic_review.write`. لا تضف منحًا عامة للمحاسب. تأكد من ربط حسابه بجهته.
3. طبّق إجراءات الترجمة والأصول للإنتاج. تحقّق بعينة اصطناعية من منع الاعتماد الذاتي، وظهور الرسالة بعد الإرسال فقط للجهة المقصودة، ومن تسجيل تصدير السجل العام وتقرير السلف. راجع [دليل الدورة](specs/periodic-review-advances.md).
4. المرفقات الجديدة مؤجّلة لحين موافقة تقنية المعلومات على M6-01 وتوفّر الفحص والحجر واجتياز اختبارات الرفع والتنزيل. لا يوجد مسار رفع للسلف في هذا الإصدار.
5. للرجوع أوقف الكتابة واحتفظ بنسخة متسقة، وحافظ على جداول السلف والسجل الرقابي. أعد نسخة تطبيق متوافقة بعد التحقق من تعاملها مع الأنواع الجديدة. لا تشغّل تهيئة صلاحيات قديمة تحذف المنح الجديدة دون مراجعة، ولا تعكس الهجرات بحذف البيانات. اختبر العزل وسلامة السجل قبل إعادة الخدمة.
