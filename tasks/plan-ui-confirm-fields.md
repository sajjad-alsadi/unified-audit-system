# خطة الدفعة الخامسة: تأكيد الإجراءات الحسّاسة، طبقة الحقول، وترحيل طبقة التوافق القديمة

الفرع: `vibe/ui-confirm-fields-08ab71` (من main عند 7ba2e0d بعد دمج PR #41).

## المجموعة 1: تأكيد الإجراءات الحسّاسة (16 نموذجًا هدميًا)
- مكوّن `components/confirm.html`: `<dialog id="uas-confirm">` واحد لكل الصفحات (يُضمَّن في `base.html`) مع `aria-labelledby` وزر إلغاء وزر تأكيد هدمي.
- `app.js`: ربط النماذج ذات `data-confirm="…"` — اعتراض submit، عرض النافذة، ثم `requestSubmit()` بعد التأكيد (يحافظ على حماية الإرسال المزدوج الموجودة).
- `app.css`: تنسيق `.uas-confirm` و`::backdrop` من الرموز، وبلا تبعيات.
- إسناد `data-variant="destructive"` + رسالة تأكيد مترجمة لكل نموذج حذف/إلغاء/أرشفة/رفض (بما فيها `btn-danger` القديمة في `admin_users` و`entity_detail`).

## المجموعة 2: طبقة الحقول المخصّصة (بديل as_p لنماذج الإضافة/التعديل)
- وسم `{% field form.title_ar %}` (inclusion_tag) في `ui.py` + مكوّن `components/field.html`: تسمية مرتبطة `for` + الحقل + أخطاء `errorlist` + تلميح اختياري، والحقول المخفية تُرسم عارية.
- تحويل 11 نموذج إنشاء/تحرير: `review_form`, `response_form`, `engagement_form`, `workpaper_form`, `finding_form`, `recommendation_form`, `assessment_form`, `entity_form`, `task_form`, `item_form`, `plan_form` — عبر `{% for f in form %}{% field f %}{% endfor %}` مع `{{ form.non_field_errors }}`.
- CSS: `.field:has(> ul.errorlist)` لإبراز الحقل الخاطئ + `.uas-hint`. تنسيق `.field` المدخلات موجود مسبقًا (سطر 94).
- خارج النطاق: نماذج العرض/التأكيد داخل صفحات التفاصيل (`cancel_form.as_p` وغيرها) ونموذج إجازات `settings_page`.

## المجموعة 3: ترحيل طبقة التوافق القديمة (الفجوة 6)
- `auth-card` (11 قالب حسابات) → `card uas-narrow` + قاعدة `.uas-narrow` الجديدة.
- `btn-danger` (2) → `btn data-variant="destructive"` (ضمن المجموعة 1).
- `dl` العام (2 قوالب تفاصيل) → `<dl class="uas-dl">` بقاعدة نطاقها.
- الصنفان غير المعرفين: `hint` → `.uas-hint`، `success`/`warning` → مكوّن `alert.html`، `codes` → `.uas-codes` الجديدة.
- حذف القواعد القديمة من `app.css`: `.auth-card` (بما فيها قاعدة h1 وقاعدة 127 المختلطة) و`.cards` و`.btn-danger` و`dl`.
- تحديث الخط الأساس: `UPDATE_DESIGN_BASELINE=1 python manage.py test tests.test_design_system`.

## التوثيق والاختبارات
- `docs/design-system.md` §3: بندا تأكيد الإجراءات وطبقة الحقول + تحديث بند الحقول والأزرار. `DESIGN.md` فجوة 6: تحديث التقدم. `CHANGELOG.md` (2026-12-07).
- معرض التصميم: بطاقة "تأكيد الإجراءات" + تحديث بطاقة النماذج بعرض `{% field %}`.
- مدخلات ترجمة جديدة لرسائل التأكيد + ترجيع.
- اختبارات `ConfirmAndFieldsTest` + الحزمة الكاملة.
