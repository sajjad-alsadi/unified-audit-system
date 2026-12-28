# AGENTS.md — دليل عمل وكلاء الذكاء الاصطناعي

هذا الملف مرجع العمل اليومي في المستودع، مشتق من الوثيقة الحاكمة [`docs/PRD-unified-audit-system-v0.7.md`](docs/PRD-unified-audit-system-v0.7.md) (سجل تعديلاتها الداخلي يوثّق حتى v0.10). عند التعارض: **PRD تسبق**، ثم هذا الملف، ثم بقية الوثائق. إن وجدت تناقضاً داخلياً فتوقف واسأل المالك بدل التخمين.

## 1. السياق والحدود

- منصة تدقيق داخلية **air-gapped** لقسم الرقابة والتدقيق الداخلي: Django 5.2.20 + PostgreSQL + قوالب HTML + HTMX. لا تقترح بدائل تقنية.
- الإصدارات مثبتة في `requirements.txt`؛ لا تحدّثها من تلقاء نفسك.
- تصنيف المشروع «محدود التداول»: لا تضع أسماء أو بيانات أو أسراراً حقيقية في الكود أو الوثائق أو أدوات الذكاء الاصطناعي.
- الردود والوثائق والـcommits والـPRs **بالعربية**؛ معرّفات الكود إنكليزية؛ حقول القوائم المرجعية `name_ar`/`name_en`.
- التواريخ `yyyy/mm/dd` بأرقام لاتينية، والتوقيت `Asia/Baghdad`.
- التطبيقات المنفذة (20): `core`, `auditlog`, `accounts`, `universe`, `planning`, `engagements`, `tasks`, `workpapers`, `findings`, `responses`, `notifications`, `reports`, `periodic_review`, `settings_i18n`, `ops`, `retention`, `rcm`, `sampling`, `txn_analysis`, `correspondence`.

## 2. التشغيل والاختبار

- كل أمر `manage.py` يحتاج `DEBUG=1` أو مفاتيح إنتاج، وإلا يفشل تحميل الإعدادات. في PowerShell:
  ```powershell
  $env:DEBUG="1"; $env:SECRET_KEY="test"
  ```
  الإنتاج (`DEBUG=0`) يفرض `SECRET_KEY` عشوائيًا من 32 حرفًا على الأقل و`FIELD_ENCRYPTION_KEY` (base64 لـ32 بايت) و`SMTP_HOST` مع TLS.
- قاعدة التطوير SQLite (`db.sqlite3`، غير متتبعة). PostgreSQL تُستخدم فقط عند ضبط `POSTGRES_HOST` مع `POSTGRES_DB` و`POSTGRES_USER` و`POSTGRES_PASSWORD`.
- `ALLOWED_HOSTS` افتراضياً `localhost,127.0.0.1`؛ للوصول من الشبكة أضف عنوان الجهاز أو النطاق.
- من قاعدة فارغة:
  ```powershell
  python manage.py migrate
  python manage.py seed_roles
  python manage.py seed_first_admin   # متغيرات FIRST_ADMIN_*، مرة واحدة فقط
  python manage.py runserver 127.0.0.1:8000
  ```
- `DEBUG=0` يتطلب `collectstatic` (WhiteNoise manifest) وإلا تفشل الأصول.
- الاختبارات: `python manage.py test tests` — Django test runner، لا pytest/ruff/mypy في المستودع. اختبار واحد: `python manage.py test tests.test_mfa_totp` أو `tests.test_mfa_totp.<Class>.<method>`. شغّل الوحدة المتأثرة أثناء التطوير، والحزمة كاملة قبل التسليم.
- الاختبارات تعمل على SQLite افتراضياً. محفِّز سجل التدقيق (هجرة `auditlog/0002`) **PostgreSQL فقط**؛ أي تغيير يمس المحفِّز أو القيود أو هجرة خام يجب اختباره بإعدادات `POSTGRES_*`.
- استخدم مساعدات `tests/base.py`: `make_user`, `enable_mfa`, `totp_now`, `assertInAuditLog` بدل بناء TOTP يدوياً.
- `python manage.py makemigrations --check --dry-run` يجب أن يخرج «No changes detected».
- الترجمة: العربية هي المصدر؛ الكتالوج الوحيد `locale/en/LC_MESSAGES/django.po`. لا تعتمد على gettext/`makemessages`: أضف النصوص يدوياً إلى `.po` ثم `python scripts/po_tools.py compile locale/en/LC_MESSAGES/django.po`.
- CI (`.github/workflows/tests.yml`): Python 3.12، `pip-audit -r requirements.txt`، `check`، ثم الحزمة كاملة.

## 3. المهارات وسير العمل

- منهجية Agent Skills إلزامية. اقرأ `.vibe/skills/using-agent-skills/SKILL.md` واختر المهارة حسب المرحلة.
- **جدول الإلزام (المرحلة ← المهارة):**

| المرحلة | المهارات |
|---|---|
| تعريف/تخطيط | `spec-driven-development`، `planning-and-task-breakdown` |
| بناء | `incremental-implementation`، `frontend-ui-engineering`، `security-and-hardening` |
| تحقق | `test-driven-development`، `debugging-and-error-recovery` |
| مراجعة/إطلاق | `code-review-and-quality`، `security-and-hardening`، `documentation-and-adrs` |

- الكتالوج الكامل (26 مهارة) في `.vibe/skills/`.
- قبل مهمة تتجاوز تغييراً بموضع واحد: اكتب الخطة في `tasks/` على نمط `plan-<slug>.md` وقائمة التنفيذ `todo-<slug>.md` (ولا تكتب فوق خطط منجزة)، **ولا تبدأ الكود قبل موافقة المالك على الخطة**.
- `security-and-hardening` إلزامية لأي تغيير يمس المصادقة/الجلسات/الصلاحيات/رفع الملفات/الأسرار/الاعتماديات أو `config/`/`apps/accounts/`/`requirements.txt`.
- لا تدفع إلى `main`. فرع لكل مهمة بصيغة `vibe/<slug-قصير>-<suffix>` (كما في `CONTRIBUTING.md` وتاريخ الفروع) ثم **Draft PR**؛ الدمج والنشر بيد المالك.
- commits عربية بصيغة الأمر، ذرية، ومع مرجع PRD عند الاقتضاء؛ جسم PR يضم الملخص والتغييرات وأوامر التحقق ونتائجها.
- عند اكتشاف خلل أمني أو رقابي: أبلغ فوراً، ولا تصلحه صامتاً داخل تغيير غير متعلق.

## 4. تعريف الإنجاز (DoD)

- **لا يُبنى شيء بدون اختبارات:** كل سلوك جديد أو إصلاح يُثبَت باختبار يفشل قبله وينجح بعده — القاعدة الكاملة في [`CONSTRAINTS.md`](CONSTRAINTS.md)، ولا يُضعَف ذلك الملف لإجبار تغيير على النجاح.
- الحزمة كاملة خضراء بلا انحدار في عزل `auditee` أو الصلاحيات، وتحقق بالتشغيل الفعلي لا بالافتراض.
- `check` و`makemigrations --check`؛ `pip-audit` نظيف؛ و`check --deploy` بإعدادات إنتاجية (`DEBUG=0` ومفاتيح) بلا تحذيرات جديدة.
- اختبار الهوية، ومسارا `ar`/`en`، وحدث تدقيق لكل إجراء، ووثائق محدثة.
- **الإصدار إلزامي مع كل تغيير:** ارفع `APP_VERSION` (SemVer) وأضف قسماً مرقّماً في أعلى `CHANGELOG.md` وفق [`docs/release-policy.md`](docs/release-policy.md)؛ يفرضه `tests/test_release_policy.py` ووظيفة CI `release-policy`. لا PR يصل تغييره إلى المنتَج دون رفع.
- القائمة الكاملة في `CONTRIBUTING.md`.

## 5. ضوابط رقابية وأمنية لا تُكسر

- **سجل التدقيق Append-only:** لا `UPDATE`/`DELETE`/`TRUNCATE` على `auditlog_auditevent`. اكتب الحدث عبر `apps.auditlog.service.record` داخل نفس `transaction.atomic`؛ فشل التسجيل يُفشل الإجراء. المحفِّز الحالي يمنع `UPDATE`/`DELETE` على PostgreSQL فقط، وPRD D4 يوجب أيضاً سحب الصلاحيات من دور التطبيق (تحقق عند النشر).
- **PAN:** فحص Luhn على الخادم قبل حفظ أي دليل؛ ارفض أو قنّع (أول 6/آخر 4). تقنيع المتصفح مساعد وليس ضابطاً.
- **الصلاحيات:** تُفرض على الخادم لكل طلب، بمعرّفات غير قابلة للتخمين ومنع لاجتياز المسارات، ولا تعتمد على إخفاء عناصر الواجهة. استخدم الصلاحيات المسمّاة (`plan.approve`...) لا `role.code` ولا `is_superuser`. الصلاحيات تُعرَّف في `apps/accounts/management/commands/seed_roles.py`؛ الأمر يحذف أي صلاحية غير مدرجة، فحدّثه مع `tests/test_seeds.py`.
- **فصل المهام:** لا يعتمد أحد عمله؛ حقول `requested_by`/`approved_by`/`executed_by` تُكتب مرة واحدة، وإعادة ضبط MFA تتطلب اعتماداً ثانياً.
- **TOTP:** إلزامي للجميع بحد 3 محاولات، ولا يُقبل الرمز مرتين؛ مسارات الاسترداد/إعادة الضبط تخضع للحدود نفسها.
- **عزل `auditee`:** يرى ملاحظات جهته فقط، والفرض على الخادم ومختبَر.
- **الأدوار الستة:** `head`, `supervisor`, `auditor`, `viewer`, `sysadmin`, `auditee` (مصفوفة PRD 9.2).
- **الحالات:** مهمة `مخططة→قيد التنفيذ→قيد المراجعة→التقرير→مكتملة/ملغاة`، وتقرير `مسودة→قيد مراجعة الشعبة→معتمد→صادر→مصحَّح`؛ «متأخرة» علامة محسوبة لا حالة.
- **حذف منطقي فقط:** `is_deleted`؛ لا حذف نهائي للسجلات المعتمدة.
- **i18n:** لا نص واجهة ثابتاً؛ كل النصوص في كتالوج الترجمة. المسارات: العربية بلا بادئة `/`، الإنكليزية `/en/` — اختبر الاثنين. لا تتخذ قرار صلاحية بمقارنة `request.path`؛ استخدم أسماء URL/`resolve()`.
- **بلا إنترنت:** لا CDN ولا خطوط أو سكربتات خارجية؛ كل الأصول محلية.
- **رسائل المستخدم:** لا تكشف وجود الحساب ولا تحوي رموز PRD الداخلية.
- **الفشل المغلق:** أي خطأ في ضابط أمني (تحقق/تشفير/تسجيل) يرفض الإجراء ولا يُتجاوز.

## 6. الواجهة (إلزامي)

- **[`design-system/README.md`](design-system/README.md) هو الوثيقة الحاكمة للتصميم** (بعد PRD 5 و10). اقرأه قبل أي تغيير بصري، وافتح لقطة أقرب شاشة في `design-system/screens/` وREADME كل مكوّن تستعمله. التنفيذ في القوالب: `docs/design-system.md`، والمعرض الحي `/design/` في DEBUG.
- لا تأخذ شكلاً من مصدر آخر: لا من مهارة تصميم، ولا من صورة قديمة، ولا من خطط `tasks/` السابقة.
- كل قالب مشترك جديد في `templates/components/` يحتاج مجلداً في `design-system/components/`، وكل تغيير في شكل شاشة مرجعية يحدّث لقطتها؛ يحرسه `tests/test_design_source.py`.
- استخدم `base.html`/`base_auth.html` ومكونات `templates/components/` ووسوم `{% load ui %}`. ممنوع: `style=`, ألوان hex, أصناف CSS غير معرّفة, روابط خارجية, نص عربي ثابت, صفحة بلا `extends`.
- الألوان والخط من `static/css/tokens.css` فقط، والوضع فاتح أو داكن عبر `data-theme="dark"` (تعديل PRD 0.7). درجات الخطر عبر `{% risk_badge %}` حصراً.
- `tests/test_design_system.py` حارس ratchet: يفشل عند زيادة المخالفات **وعند نقصها** (يجب تحديث الحد). لا ترفع `tests/design_baseline.json` لتبرير مخالفة جديدة. عند تنظيف قالب:
  `UPDATE_DESIGN_BASELINE=1 python manage.py test tests.test_design_system` (PowerShell: `$env:UPDATE_DESIGN_BASELINE="1"`).
- `/django-admin/` و`/design/` متاحان فقط عند `DEBUG=True`.

## 7. المراجع

- الوثيقة الحاكمة: `docs/PRD-unified-audit-system-v0.7.md`
- مواصفات الوحدات: `docs/specs/<module-id>.md`
- التشغيل والنشر: `docs/deployment.md`
- **نظام التصميم (الحاكم للواجهة): `design-system/README.md`**، ودليل تنفيذه `docs/design-system.md`
- الفروع والـPRs والمراجعة: `CONTRIBUTING.md`
