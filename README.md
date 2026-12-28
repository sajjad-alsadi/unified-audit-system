# نظام التدقيق الموحّد

منصة ويب محلية (بلا إنترنت) لإدارة دورة التدقيق كاملة: التخطيط ← تقييم المخاطر ← برنامج العمل ← أوراق العمل ← الملاحظات ← التقرير ← متابعة المعالجة، لصالح قسم الرقابة والتدقيق الداخلي (11 مستخدماً).

> **تصنيف المشروع:** محدود التداول — لا يُنشر أي محتوى منه خارج الشركة.

## الحالة الحالية

| البند | الحالة |
|---|---|
| وثيقة المتطلبات (PRD) | ✅ المرجع الحاكم: [`PRD-unified-audit-system-v0.7.md`](docs/PRD-unified-audit-system-v0.7.md)، وسجل تعديلاته الداخلي يوثّق حتى v0.10 |
| مرحلة البناء | ✅ **M0 مكتملة ومدمجة** — الدخول وMFA، الأدوار، سجل التدقيق، الترجمة المركزية |
| الكود | ✅ Django + **20 تطبيقًا فعليًا** تحت `apps/`، والقائمة الكاملة في [`docs/specs/README.md`](docs/specs/README.md) + حزمة اختبارات تُشغَّل بـ`manage.py test tests` وراجع نتيجتها الفعلية |

## الحزمة التقنية (معتمدة في PRD القسم 7)

- **الخلفية:** Django (Python) + PostgreSQL، بنية Monolith
- **الواجهة:** قوالب Django + HTMX، عربية RTL افتراضية مع إنكليزية LTR
- **النشر:** Docker Compose (`web` + `migrate` + `db` + `proxy`) على Ubuntu LTS، بلا إنترنت (Air-gapped)
- **توليد PDF:** WeasyPrint مع خط Noto Naskh Arabic
- **الأمن:** TOTP إلزامي، RBAC، سجل تدقيق غير قابل للتعديل، HTTPS داخلي

## خارطة الطريق (PRD القسم 15)

| المرحلة | المحتوى | الهدف |
|---|---|---|
| M0 | الأساس: بيئة التطوير، الدخول وMFA، الأدوار، سجل التدقيق، الترجمة المركزية | أمان وأساس سليم |
| M1 (MVP) | عالم التدقيق، الخطة السنوية، المهام، الإسناد | استبدال تتبع Excel |
| M2 | أوراق العمل والأدلة، الملاحظات، توليد PDF | استبدال Word/Excel للتنفيذ |
| M3 | المتابعة والتنبيهات وواجهة عميل التدقيق | إغلاق دورة الملاحظات |
| M4 | التقارير ولوحات المؤشرات، ترحيل Excel من الإصدار الأول | اكتمال الدورة |
| M5 | تحسينات، وسجل الأعمال الرقابية الدورية | بحسب الحاجة |

**ترتيب بناء الوحدات** (PRD القسم 4.1):
`identity-access` ← `system-audit-log` + `settings-i18n` ← `audit-universe` ← `annual-plan` ← `engagements` ← `tasks` + `workpapers-evidence` ← `findings-recommendations` ← `auditee-response` + `followup` ← `notifications` ← `reporting`

## خريطة الوثائق

| الوثيقة | الغرض | لمن |
|---|---|---|
| [`PRD-unified-audit-system-v0.7.md`](docs/PRD-unified-audit-system-v0.7.md) | **المرجع الحاكم** لكل متطلبات المنتج | الجميع |
| [`AGENTS.md`](AGENTS.md) | قواعد عمل وكلاء الذكاء الاصطناعي في هذا المستودع + المهارات | كل وكلاء AI |
| [`CLAUDE.md`](CLAUDE.md) | نقطة دخول Claude Code (تحيل إلى AGENTS.md) | Claude |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | سير العمل: الفروع، الـcommits، الـPRs، قائمة مراجعة الدمج | المساهمون |
| [`CHANGELOG.md`](CHANGELOG.md) | سجل التغييرات الجوهرية في المستودع | الجميع |
| [`design-system/README.md`](design-system/README.md) | **الوثيقة الحاكمة لتصميم الواجهة**: المكونات بمعايناتها ولقطات الشاشات | كل من يعدّل الواجهة |
| [`docs/spacing-system.md`](docs/spacing-system.md) | **مواصفة ملزمة** للمسافات والتباعد: سلّم `--space-*`، قواعد العناصر المخفية، وموضع زر التصدير | كل من يعدّل الواجهة |
| [`.vibe/skills/`](.vibe/skills/) | كتالوج مهارات سير العمل الكامل (26 مهارة مطابقة لـ addyosmani/agent-skills) مع تفعيل تلقائي حسب مرحلة العمل — جدول الإلزام في AGENTS.md §3 | وكلاء AI |

## التشغيل والتطوير

> **الدليل الكامل:** آلية النشر والتشغيل موثّقة تفصيلياً في [`docs/deployment.md`](docs/deployment.md) — التشغيل المحلي، والنشر في الإنتاج بـDocker Compose، وتحديث الإصدارات، والنسخ الاحتياطي، وقائمة التحقق بعد النشر، واستكشاف الأخطاء.

```bash
# بيئة افتراضية وتثبيت الاعتماديات
python -m venv /tmp/uas-venv
/tmp/uas-venv/bin/pip install -r requirements.txt

# تهيئة قاعدة البيانات وزرع الأدوار ثم تشغيل الخادم محلياً
export DEBUG=1 SECRET_KEY=local-dev-only
/tmp/uas-venv/bin/python manage.py migrate
/tmp/uas-venv/bin/python manage.py seed_roles
/tmp/uas-venv/bin/python manage.py runserver 127.0.0.1:8000

# تشغيل الاختبارات — العدد يتصاعد مع كل دفعة؛ راجع الناتج الفعلي للأمر (تغطي معايير قبول M0 والوحدات المنفذة في PRD 15.2)
DEBUG=1 SECRET_KEY=test /tmp/uas-venv/bin/python manage.py test tests

# فحص الإعدادات
DEBUG=1 SECRET_KEY=test /tmp/uas-venv/bin/python manage.py check

# إعادة تجميع كتالوج الترجمة بعد تعديل ملف .po
python scripts/po_tools.py compile locale/en/LC_MESSAGES/django.po
```

> `DEBUG=1` للتطوير والاختبار فقط؛ الإنتاج يفرض `SECRET_KEY` عشوائيًا من 32 حرفًا على الأقل ومفاتيح التشفير و`SMTP_HOST` مع TLS عبر متغيرات البيئة.
> المدير الأول يُنشأ بأمر `seed_first_admin` (متغيرات `FIRST_ADMIN_*` في `.env.example`) بدور `sysadmin` — انظر [`docs/deployment.md`](docs/deployment.md).
> سكربت `scripts/po_tools.py` (بايثون خالص) بديل أدوات GNU gettext غير المتوفرة على الخادم المحجوب.

## الجدولة التشغيلية (cron على المضيف)

- مسح التنبيهات اليومي: `15 7 * * *` — التفاصيل في `docs/deployment.md` (قسم 3.6).
- النسخ الاحتياطي اليومي: `30 2 * * *` عبر `scripts/backup.sh` — التفاصيل في `docs/deployment.md` (قسم 3.7).

# هيكل المشروع المقترح (PRD 7.3)

```
audit_system/
├── config/            → الإعدادات
├── apps/
│   ├── accounts/      → identity-access
│   ├── auditlog/      → system-audit-log
│   ├── core/          → البنية المشتركة
│   ├── universe/      → audit-universe
│   ├── planning/      → annual-plan
│   ├── engagements/   → engagements
│   ├── tasks/         → tasks
│   ├── workpapers/    → workpapers-evidence
│   ├── findings/      → findings-recommendations + followup
│   ├── responses/     → auditee-response
│   ├── reports/       → reporting
│   ├── periodic_review/ → periodic-review
│   ├── notifications/ → notifications
│   ├── settings_i18n/ → settings-i18n
│   ├── ops/           → ops
│   ├── retention/     → retention
│   ├── rcm/           → rcm
│   ├── sampling/      → sampling
│   ├── txn_analysis/  → txn-analysis
│   └── correspondence/ → correspondence
├── locale/            → ملفات الترجمة المركزية (ar / en)
├── scripts/           → أدوات التطوير (po_tools.py لتجميع كتالوجات الترجمة)
├── templates/  static/  media/
└── tests/
```

## الترخيص والاستخدام

جميع الحقوق محفوظة. هذا نظام داخلي لقسم الرقابة والتدقيق مصنَّف «محدود التداول» (PRD 7.2)، ولا يجوز نسخه أو تعديله أو توزيعه أو استخدامه — كليًا أو جزئيًا — دون إذن كتابي مسبق من مالك النظام. لا تُرفق رخصة مفتوحة للمستودع عن قصد.
