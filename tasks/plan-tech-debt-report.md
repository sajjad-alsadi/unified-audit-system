# خطة: معالجة ديون تقنية من تقرير الفحص الشامل — tech-debt-report

- **المصدر:** تقرير الديون التقنية والنواقص (فحص شامل للمستودع، 2025/12/05).
- **المرجع:** AGENTS.md §2 (التشغيل والاختبار)، §3 (سير العمل)، §5 (الضوابط الرقابية)؛ CONTRIBUTING.md (الفروع والـPRs).
- **الفرع:** `vibe/tech-debt-report-e8b5b5` ثم **Draft PR** إلى `main`.
- **اللغة:** التعديلات والـcommits والـPR بالعربية.

## نطاق مقترح لهذه المهمة (بانتظار موافقة المالك)

### البنود الحمراء (Required)

**1. إنشاء `.env.example` (البند 1 من التقرير)**
- إنشاء الملف بقيم placeholder لكل متغيرات البيئة المقروءة في `config/settings.py` و`seed_first_admin.py`:
  `DEBUG`، `SECRET_KEY`، `FIELD_ENCRYPTION_KEY`، `ALLOWED_HOSTS`، `POSTGRES_HOST/DB/USER/PASSWORD/PORT`، `TRUSTED_PROXIES`، `FIRST_ADMIN_USERNAME/EMAIL/FULL_NAME/PASSWORD`، `LOGIN_IP_MAX_FAILURES`، `LOGIN_IP_WINDOW_MINUTES`، `DEFAULT_FROM_EMAIL`، `SMTP_HOST/PORT/USER/PASSWORD`، `LOG_LEVEL`.
- جميع القيم placeholder لا سر حقيقي فيها (تدقيق staged diff قبل الـcommit).
- **تعديل `.gitignore`:** القاعدة الحالية `.env.*` تُغلق `.env.example` نفسه؛ يُضاف سطر النفي `!.env.example` قبل إنشاء الملف وإلا لن يُرفع.
- يغلق الإشارة في `docs/deployment.md:80` و`README.md:74` دون تعديل النصين (الإشارتان تصبحان صحيحتين كما هما).

**2. بند ملكية صريح في README (البند 2)**
- إضافة قسم «الترخيص والاستخدام» في `README.md`: جميع الحقوق محفوظة — نظام داخلي لقسم الرقابة والتدقيق، تصنيف «محدود التداول» (AGENTS.md §1)، لا إذن استخدام/نسخ/تعديل/توزيع دون إذن كتابي مسبق من المالك.
- عدم إضافة ملف LICENSE (يتنافى مع تصنيف «محدود التداول»؛ البند الصريح في README هو ما اقترحه التقرير).

**3. job ثانٍ في CI على PostgreSQL (البند 3)**
- في `.github/workflows/tests.yml`: job `tests-postgres` بخدمة `postgres:16-alpine` (نفس إصدار الإنتاج في `docker-compose.yml`)، مع `POSTGRES_*` وتشغيل نفس الخطوات: تثبيت الاعتماديات، `pip-audit`، `check`، الحزمة الكاملة.
- يُختبِر فعليًا المُحفِز append-only في `apps/auditlog/migrations/0002*` وقواعد CHECK التي لا تنشط إلا على PostgreSQL — أهم ضابط رقابي في النظام (AGENTS.md §5، PRD D4).
- job SQLite الأصلي يبقى كما هو (الافتراضي التطويري).

### بنود منخفضة المخاطر (Consider — تُنفَّذ في نفس المهمة)

**4. حذف `static/css/base.css` (البند 4)**
- تحقق شامل: لا إشارة إليه في أي قالب أو كود أو اختبار أو `tests/design_baseline.json`؛ `workpapers/plan.md:46` يوثّق أنه «ملف قديم غير مُشار إليه» بعد PR #23.
- حذف الملف فقط؛ حارس التصميم (`tests/test_design_system.py`) لا يتأثر (تحقق بالتشغيل).

**5. إزالة خدمة `worker` الساكنة (البند 8)**
- حذف الخدمة من `docker-compose.yml` (تعمل `sleep infinity` بلا وظيفة حاليًا).
- تحديث الإشارات: `docs/deployment.md:101,109` و`README.md:19`.
- تُعاد الخدمة عند وصول مرحلة المهام المجدولة؛ حذفها الآن لا يغيّر أي سلوك تشغيلي.

### خارج نطاق هذه المهمة (بحاجة قرار مالك منفصل)

- **البند 5 من التقرير (نقل مجلدات الخطط):** نقل `tasks/` يتعارض مع اصطلاح AGENTS.md §3 نفسه («اكتب الخطة في tasks/»)؛ يحتاج قرارًا بتعديل الاصطلاح أو أرشفة المراحل المنجزة في `tasks/archive/`.
- **البند 6 (قياس التغطية):** يضيف اعتمادية جديدة إلى `requirements.txt` — يوجب مهارة `security-and-hardening` وتدقيق `pip-audit`؛ مقترح كمهمة مستقلة.
- **البند 7 (lint/mypy):** قرار موثّق بالرفض في AGENTS.md §2؛ لا يُقوَّض إلا بقرار مالك.

## التحقق (DoD — AGENTS.md §4)

- `python manage.py check` و`makemigrations --check --dry-run` نظيفان.
- الحزمة الكاملة `python manage.py test tests` خضراء (547/547) على SQLite.
- حارس التصميم `tests.test_design_system` أخضر بعد حذف `base.css`.
- التحقق من job PostgreSQL يتم فعليًا في CI بعد فتح الـPR (البيئة المحلية بلا Docker/PostgreSQL).
- تدقيق الـdiff النهائي: لا أسرار، لا ملفات غير مرتبطة.
