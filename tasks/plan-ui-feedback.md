# خطة الدفعة السادسة: تحديث جزئي لـ«مهامي»، تغذية راجعة للنماذج الطويلة، وإكمال طبقة الحقول

الفرع: `vibe/ui-feedback-08ab71` من `origin/main` (دمج PR #42).

## المجموعة 1: صفحة «مهامي» — ترقيم + تحديث جزئي HTMX
- `apps/tasks/views.py::my_tasks`: ترقيم عبر `apps.core.pagination.paginate` (25 صفًا) مع الحفاظ على الفلاتر؛ فرع `HX-Request` القائم يرسم `_my_results.html` (يصبح المستخدم الفعلي).
- `templates/tasks/my_list.html`: فصل النتائج في عنصر هدف `id="my-results"`؛ الفلاتر عبر `{% filters action_url=... hx_get=... hx_target="#my-results" %}`؛ الـ pager داخل `_my_results.html` بروابط hx-get (مع push-url للحفاظ على العمق).
- `_my_results.html`: إضافة الـ pager + إظهار مؤشر التحميل أثناء الجلب (htmx-indicator).

## المجموعة 2: تغذية راجعة للنماذج الطويلة
- `static/js/app.js`: عند إرسال نموذج `enctype="multipart/form-data"` أو نموذج يحمل `data-loading` — تعطيل زر الإرسال (بالحماية القائمة) + إظهار spinner داخل الزر (`.uas-btn-spinner`) مع نص «جارٍ…». لا يُطبَّق على نماذج `data-confirm` قبل التأكيد (يعمل فقط بعد العلامة).
- CSS: `.uas-btn-spinner` (حلقة دوّارة داخلية) + حالة `[disabled]` باهتة للزر.

## المجموعة 3: إكمال طبقة الحقول
- نماذج الإدخال الحقيقية المتبقية من as_p/bare إلى `{% field %}`:
  - `response_detail.html`: رفع المرفق (bare p/label).
  - `workpaper_detail.html`: رفع الدليل (bare p/label).
  - `settings_page.html`: نموذج إضافة إجازة رسمية (`{{ form.as_p }}`).
- نماذج التأكيد المضمنة (`cancel_form.as_p` وغيرها من نماذج العرض/التأكيد) تبقى كما هي (خارج النطاق الموثق).

## المجموعة 4: المرافقات
- المعرض: بطاقة «حالة الانتظار» (زر يعطّل مع spinner) وتحديث بطاقة الفلاتر (مثال hx_target) + بطاقة «مهامي» التوضيحية إن لزم.
- docs/design-system.md §3 (بنود: الترقيم الجزئي HTMX، حالة الانتظار)، DESIGN.md (تحديث بنود الفجوات ذات الصلة)، CHANGELOG.md (2026-12-07).
- po: الرسائل الجديدة («جارٍ التنفيذ…» وغيرها) + ترجمة الإنجليزية + compile.
- baseline: إعادة توليد عند الحاجة فقط (لا يُتوقع تغيير).

## المجموعة 5: الاختبارات والالتزام
- صنف `FeedbackAndPartialUpdatesTest` في tests/test_ui_components.py.
- الاختبارات الضيقة ثم الحزمة الكاملة (791+) + check + makemigrations --check.
- التزام عربي + دفع + مسودة PR.

## خارج النطاق
- المكسب السريع غير المعتمد (زر إظهار كلمة المرور).
- بطاقات الجوال، ألوان KPI (فجوة 4)، entity_list الشجرية، أنماط الطباعة.
- تحويل بقية نماذج العرض/التأكيد from as_p.
