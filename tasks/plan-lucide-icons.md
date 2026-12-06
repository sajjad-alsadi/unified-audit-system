# خطة اعتماد أيقونات Lucide الموحّدة (sprite + مكوّن استهلاك)

> الطلب (2026-12-06): اعتماد مكتبة [Lucide](https://lucide.dev/icons/) بديلًا عن الـsprite اليدوي في
> `templates/components/_icons.html`، مع تفريق الأيقونات المكرّرة دلاليًا في `templates/base.html`،
> وتوفير مكوّن استهلاك واحد تُبنى عليه الأيقونات مستقبلًا دون إعادة بناء.
> **التوافق:** Basecoat المستخدمة فعليًا (`static/vendor/basecoat/basecoat.css`) تضمّن أيقونات Lucide أصلًا؛
> وLucide خالصة SVG (ISC) قابلة للتزويد المحلي في بيئة air-gapped بلا npm/CDN.

## المرحلة 1: المورد (sprite Lucide الرسمي)
- **المهمة 1 (S):** إعادة كتابة `templates/components/_icons.html` كـsprite بأسماء Lucide الرسمية
  (`i-` + اسم الأيقونة) من `lucide-static v0.548.0` — 16 رمزًا فقط المستخدمة فعليًا، بنفس اصطلاح
  `viewBox="0 0 24 24"` وstroke 2 مع تعليق `{# #}` يوثّق الإصدار وطريقة إضافة أيقونة جديدة.
- **المهمة 2 (S):** إضافة `static/vendor/lucide/LICENSE-lucide.md` (نص ترخيص ISC + الإصدار) على نمط
  `LICENSE-basecoat.md` لبيان مصدر المسارات.

## المرحلة 2: مكوّن الاستهلاك الموحّد
- **المهمة 3 (S):** مكوّن `templates/components/icon.html` — نقطة الاستهلاك الوحيدة للأيقونات:
  `{% include "components/icon.html" with name="bell" %}` (مع علم `flip` اختياري للأيقونات الاتجاهية).
- **المهمة 4 (S):** CSS في `static/css/app.css`: صنف `.uas-icon` (حجم 1.1rem وstroke 1.8 على نمط
  `.uas-nav svg` الحالي) + قاعدة انعكاس `[dir="rtl"] .uas-icon-flip{transform:scaleX(-1)}`
  استيفاءً للمادة بصري.10.1 («الأيقونات الاتجاهية تنعكس تلقائيًا في RTL») — تُطبَّق على سهم طي
  الشريط وأيقونة الخروج دون تغيير سلوك LTR.

## المرحلة 3: تفريق الأيقونات المكرّرة في base.html (كل أيقونة في مكانها الصحيح)
| الرابط | القديم (مكرر) | الجديد (Lucide) |
|---|---|---|
| لوحة المؤشرات | `#i-grid` | `i-layout-dashboard` |
| عالم التدقيق | `#i-building` | `i-building-2` |
| الخطة السنوية | `#i-calendar` | `i-calendar-days` |
| مهام التدقيق | `#i-check` | `i-clipboard-check` |
| مهامي | `#i-list` | `i-list-checks` |
| متابعة الملاحظات | `#i-list` | `i-file-search` |
| الأعمال الرقابية الدورية | `#i-calendar` | `i-calendar-sync` |
| سجل التدقيق | `#i-shield` | `i-shield-check` |
| الإدارة | `#i-shield` | `i-users-round` |
| الإعدادات | `#i-globe` | `i-sliders-horizontal` |
| ملاحظات جهتي | `#i-list` | `i-inbox` |
| التنبيةات | `#i-bell` | `i-bell` |
| الملف الشخصي | `#i-user` | `i-user-round` |
| اللغة | `#i-globe` | `i-globe` |
| خروج | `#i-logout` | `i-log-out` (+flip في RTL) |
| طي الشريط | `#i-chevron` | `i-chevron-left` (+flip في RTL) |

- **المهمة 5 (M):** استبدال 17 مرجعًا في `templates/base.html` بمكوّن `icon.html` وفق الجدول أعلاه،
  بحيث لا يبقى أي `<svg><use>` مكتوب يدويًا في القوالب.

## المرحلة 4: حارس الاختبار
- **المهمة 6 (M):** `tests/test_icons.py` — يفشل عند: مرجع `#i-*` بلا رمز مقابل في الـsprite،
  تكرار معرّف رمز، أو أيقونة مستهلكة خارج `icon.html` (نمط `<use href="#i-` مباشرة)،
  مع اختبار تصيير فعلي للوحة المؤشرات يتحقق من تطابق المراجع المُصيَّرة مع الرموز المعرَّفة.

## المرحلة 5: التوثيق والإغلاق
- **المهمة 7 (S):** تحديث `DESIGN.md` (الشريط الجانبي + جدول المكوّنات: sprite Lucide و`icon.html`)،
  و`CHANGELOG.md` (قسم [غير منشور])، و`README.md` (عدّاد الاختبارات).
- **المهمة 8 (S):** نقطة التفتيش: الحزمة الكاملة خضراء + `check` + `makemigrations --check`،
  ثم فرع `vibe/lucide-icons-0eb98e` وDraft PR — الدمج بيد المالك.

## خارج النطاق
- أيقونات صفحات البدء `base_auth.html` (شعار PNG فقط بلا sprite).
- صفحة معرض المطورين `core/design_gallery.html` (مستثناة من فحص الترجمة؛ لا أعيد تصميمها هنا).
- تغيير ألوان/أحجام الأيقونات (تبقى وفق بصري.10.2 وtokens.css).
