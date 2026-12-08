# خطة: إصلاح ملاحظات تدقيق الهوية البصرية (UI-003…UI-012)

> المصدر: تقرير التدقيق `~/audit-output/ui-identity-audit-2026-12-08.md` (قراءة فقط @ `ae12d05`).
> النطاق: الإصلاحات التقنية غير المتنازع عليها المبنية على قيم [م] المعتمدة. الملاحظات المحتاجة قرار مالك (UI-001، UI-002، وبقية UI-010) تُؤجَّل بعد سؤال المالك.

## الإصلاحات

| الملاحظة | الإجراء | الملفات |
|---|---|---|
| UI-003 | رفع `.72rem→.75rem` و`.65rem→.75rem` (حد 12px) مع رفع `min-width` رابط الجوال إلى `3rem` | `static/css/app.css` |
| UI-004 | قيمة KPI `1.85rem→2rem` وشريط التقدم `.375rem→.45rem` + تحديث DESIGN.md | `static/css/app.css`، `DESIGN.md` |
| UI-005 | صنف `.uas-num{font-variant-numeric:tabular-nums;text-align:end}` وتطبيقه على الأعمدة الرقمية | `static/css/app.css`، قوالب الجداول |
| UI-006 | مرشح قوالب `bdi` يغلّف التواريخ/الأرقام بعنصر `<bdi>` لعزل الاتجاه | `apps/core/templatetags/ui.py`، القوالب |
| UI-007 | توحيد تواريخ العرض `Y-m-d→Y/m/d` (باستثناء قيم `input[type=date]`) | قوالب `reports/` و`findings/` |
| UI-008 | استبدال الفاصلة العربية الصلبة «،» بسلسلة مترجمة + إضافة الترجمة يدويًا وترجيع العدّاد إلى 0 | `templates/universe/entity_detail.html`، `locale/en/.../django.po`، `tests/design_baseline.json` |
| UI-009 | تحديث DESIGN.md §1 (إزالة ذكر `base.css`) وتوسيع نطاق الحرس ليشمل `templates_pdf/` مع استثناء سدادات hex الموثّق (PRD §10.5) | `DESIGN.md`، `tests/test_design_system.py`، `tests/design_baseline.json` |
| UI-010 (جزئي) | مؤشر التبويب النشط `3px→4px` | `static/css/app.css` |
| UI-012 | إصلاح التمرير الأفقي في `/periodic-review/` عند 390/320px: `minmax(0,1fr)` للشِل و`min-width:0` للمحتوى و`overflow-wrap` لعناوين الجوال | `static/css/app.css` |

## خارج النطاق (يحتاج قرار المالك)
- UI-001: قيم tokens.css المعتمدة 2026-12-07 مقابل [ق].
- UI-002: ألوان مخاطر الوضع الداكن مقابل PRD §10.3/0.7.
- UI-010 (الباقي): أسماء الأقسام والشريط العلوي 3.5rem.
- UI-011: انهيار العارض في بيئة الحاوية — يُعاد اختباره على بيئة مكتبية قياسية.

## التحقق
- `python manage.py test tests.test_design_system tests.test_icons`
- `python manage.py check` و`makemigrations --check --dry-run`
- قياس تشغيلي: عناصر <12px = 0، ولا تمرير أفقي على `/periodic-review/` عند 390/320px.

---

## المرحلة 2 — قرارات المالك المطبَّقة (2026-12-08)

| البند | القرار | الإجراء | الملفات |
|---|---|---|---|
| UI-001 | العودة إلى قيم [ق] من PRD 10 | `--color-bg #f4f7f8` · `--border-soft #dde3e8` · `--radius-lg 0.75rem` · `--shadow-sm` بطبقة واحدة `0 1px 2px rgba(15,40,48,.06)` · `.uas-risk` استدارتها `.35rem` بدل `999px` | `static/css/tokens.css`، `static/css/app.css`، `docs/design-system.md`، `DESIGN.md` |
| UI-002 | إبقاء الداكن الحالي | لا تعديل كود — توثيق القرار في تعليق tokens.css وجسم PR (يتجاوز PRD §10.3/0.7 بقرار مالك صريح) | — |
| UI-010 (الباقي) | تطبيق البرومبت §2.9 | أسماء الأقسام: العمليات / المتابعة / الإدارة والرقابة · شريط علوي ثابت 3.5rem (مسار تنقّل بدايةً + أزرار اللغة والمظهر والتنبيهات مع عدّاد نهايةً) · نقل مبدّلَي اللغة والمظهر من الجانبي إلى العلوي | `templates/base.html`، `static/css/app.css`، `apps/accounts/templatetags/account_tags.py`، `locale/en/.../django.po(.mo)` |

توزيع الروابط الاثني عشر: العمليات (لوحة المؤشرات، عالم التدقيق، الخطة السنوية، مهام التدقيق، مهامي) · المتابعة (متابعة الملاحظات، ملاحظات جهتي، التنبيهات) · الإدارة والرقابة (الأعمال الرقابية الدورية، سجل التدقيق، الإدارة، الإعدادات).
