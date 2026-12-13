# خطة: إصلاح الفراغ الأبيض في القوائم + توحيد موضع تصدير XLSX + مواصفة المسافات

**الحالة:** منفَّذة بموجب طلب المالك المباشر (2026-12 رسالة المهمة).
**المرجعية:** `docs/design-system.md` + `DESIGN.md` + PRD القسمان 5 و10.

## 1. التشخيص

- **سبب الفراغ:** في `static/css/app.css` يُخفى `htmx-indicator` (spinnerskeleton) بـ `opacity:0` فقط، فيبقى محتلاً للمساحة في التخطيط. الهيكل العظمي في بداية كل نتائج القوائم (`_entity_results` و`_my_results` و`_log_results` و`_review_results`) يحتل نحو 280px غير مرئية بين شريط التصفية وزر التصدير — في كل قسم يستعملها.
- **موضع التصدير:** زر «تصدير XLSX» يبدأ من جهة البداية (اليمين في RTL) داخل `.uas-actions`، والمطلوب أعلى اليسار (نهاية المحور في RTL).

## 2. التغييرات

1. `app.css`: إخفاء `.htmx-indicator` بـ `display:none` وإظهاره أثناء الطلب بـ `display:block` مع إبقاء `inline-flex` للدوّّارة، وإبقاء ظهور الهيكل العظمي المتأخر (300ms).
2. `app.css`: صنف جديد `.uas-end{margin-inline-start:auto}` لدفع زر التصدير إلى نهاية الصف (أعلى اليسار في RTL).
3. القوالب الخمسة ذات «تصدير XLSX»: إضافة `uas-end` لرابط التصدير (universe، planning، tasks، findings، reports KPI).
4. `tokens.css`: إضافة سلم مسافات ملزم `--space-*` مطابق للقيم المستخدمة فعليًا.
5. `docs/spacing-system.md`: مواصفة ملزمة كاملة للمسافات والتباعد (دراسة + قواعد حوكمة).
6. تحديث `DESIGN.md` و`docs/design-system.md` للإشارة للمواصفة وقاعدة «التصدير أعلى اليسار».
7. اختبارات ترجيع في `tests/test_spacing_rules.py`.

## 3. التحقق

- `python manage.py test tests.test_spacing_rules tests.test_design_system`
- الحزمة الكاملة `python manage.py test tests`
