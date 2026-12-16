# خطة: لوحة الصحة التشغيلية (M6-05 — PR 5)

> المرجع الحاكم: PRD v0.7 — 9.2 (`system.health_view`)، قرارات D-10/D-11، خارطة M6-M8 (M6-05)، docs/specs/ops.md §1.2.

## المتطلبات

- **مصدر الحقيقة:** جدول `OpsStatus` (المكوِّن، الحالة `ok|failed|unknown`، وقت المراقبة، وصف قصير، المصدر) الذي يكتبه مُغذِّي الحالة من PR 2 عبر `record_status`.
- **الشيخوخة (D-10):** لكل مكوِّن عتبة قِدَم؛ تجاوزها يجعل الحالة الفعّالة `unknown` (وليس `ok`) مع وسم stale.
- **الصلاحية (D-11):** `system.health_view` جديدة لدور `sysadmin` فقط، عبر `seed_roles.py` + `tests/test_seeds.py` + مصفوفة PRD 9.2 (السطر 663: sysadmin فقط ✅).
- **قراءة فقط:** لا عرض لمحتوى الأدلة أو الملاحظات؛ جدول حالة فقط.

## عتبات D-10 المعتمدة (ثوانٍ)

| المكوِّن | العتبة | المبرر |
|---|---|---|
| `ntp` | 3600 | الدورية كل 15 دقيقة (deployment.md §3) |
| `backup` | 93600 (26h) | دورية يومية + هامش ساعتين |
| `notifications_scan` | 93600 (26h) | دورية يومية 07:15 + هامش |
| `clamav` | 93600 (26h) | دورية يومية + هامش |
| `audit_chain` | 691200 (8 أيام) | فحص أسبوعي + هامش يوم |
| `restore_test` | 2764800 (32 يومًا) | دورية شهرية + هامش يومين |

## التصميم

- `apps/ops/health.py`:
  - `STALENESS_THRESHOLDS: dict[str, int]` (المكوِّن → ثوانٍ، يغطي `Component.values` كاملة).
  - `effective_status(row, now)` → `(status, stale)`؛ `row=None → ("unknown", False)`؛ تجاوز العتبة → `("unknown", True)`؛ وإلا `(row.status, False)`.
  - `build_health(now=None)` → قائمة صفوف لكل `Component.values` (label من `Component(...).label`).
- `apps/ops/views.py`: `health` مع `@require_permission("system.health_view")`.
- `apps/ops/urls.py`: `app_name="ops"` + `path("health/", ...)`؛ `config/urls.py`: `path("ops/", include("apps.ops.urls"))`.
- `templates/ops/health.html`: يمتد base.html + page_header + جدول بأسلوب auditlog؛ شارة `badge` بال variant: ok→success، failed→destructive، unknown→warning.
- `static/css/app.css`: إضافة `badge[data-variant=success]` و`badge[data-variant=warning]` بجانب destructive.
- `templates/base.html`: رابط في قسم «الإدارة والرقابة» مشروط بـ `{% has_permission %}` مع أيقونة `heart-pulse`.
- `templates/components/_icons.html`: symbol جديد `i-heart-pulse` (Lucide).
- `seed_roles.py`: إضافة `system.health_view` إلى PERMISSIONS + ADMIN_PERMISSIONS (كيا لا يتسرب لـ head) + MATRIX["sysadmin"].

## الاختبارات (TDD — حمراء أولًا)

- `tests/test_health_dashboard.py`:
  - الصلاحيات: sysadmin 200؛ head/auditor 403؛ مجهول 302.
  - غياب البيانات: كل المكوِّنات `unknown` وHTML لا يحتوي «سليم».
  - ok طازج → ok؛ failed → failed؛ قِدَم تجاوز العتبة → unknown + stale (ولو كانت الحالة المسجلة failed).
  - ar/en كلاهما 200.
  - رابط nav يظهر لـ sysadmin ولا يظهر لغيره.
- `tests/test_seeds.py`: `system.health_view` لـ sysadmin فقط، وليس head.

## التوثيق والترجمات

- `docs/specs/ops.md`: قسم لوحة الصحة + جدول العتبات.
- `docs/deployment.md` §3.12، `docs/specs/README.md`، `CHANGELOG.md`.
- الترجمات: إلحاق السلاسل الجديدة بـ `locale/en/LC_MESSAGES/django.po` + `po_tools.py compile`.
