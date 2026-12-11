# تنفيذ: مطابقة صفحة تسجيل الدخول مع التصميم المرجعي

> الخطة: `tasks/plan-login-reference.md` — لا يبدأ التنفيذ قبل موافقة المالك.

## المرحلة 1: اختبارات فاشلة

- [x] إنشاء `tests/test_login_reference.py` بتغطية G1–G9 (عربي/إنكليزي).
- [x] تشغيل `python manage.py test tests.test_login_reference` والتأكد من فشله.

## المرحلة 2: الأصول المشتركة

- [x] إضافة أيقونتَي `lock` و`crosshair` إلى `templates/components/_icons.html` وتحديث `tests/test_icons.py` إن لزم.
- [x] `static/css/app.css`: أصناف اللوحة الجديدة (حلقات، مزايا)، ترويسة البطاقة، أيقونات الحقول، صف الروابط، ملاحظة الأمان، التذييل ونافذة الإصدار، المتجاوب.

## المرحلة 3: القوالب

- [x] `templates/base_auth.html`: اللوحة + مبدّل اللغة + التذييل الجديد.
- [x] `templates/accounts/login.html`: الترويسة + أيقونات الحقول + صف الروابط + ملاحظة الأمان.

## المرحلة 4: السلوك

- [x] `static/js/app.js`: حالة تحميل زر الدخول + نافذة الإصدار (Escape/نقر خارجي).

## المرحلة 5: الترجمة والتحقق

- [x] إلحاق msgids الجديدة في `locale/en/LC_MESSAGES/django.po` وتجميعها بـ`scripts/po_tools.py`.
- [x] `python manage.py test tests` كاملة خضراء (خصوصاً `test_design_system`, `test_app_version`, `test_icons`, `test_login_lockout`).
- [x] `DEBUG=1 SECRET_KEY=test python3 manage.py check` و`makemigrations --check --dry-run`.
- [x] فحص `git diff` بلا أسرار، ثم فرع `vibe/login-reference-<suffix>` وDraft PR.
