# قائمة التنفيذ: معالجة ملاحظات نقد صفحة تسجيل الدخول

- [x] 1. F4+F3: رسائل الدخول في `apps/accounts/views.py` (رسالة عامة بلا «الرمز»، رسالة TOTP خاصة، رسالة throttle محايدة) + مداخل الترجمة في `locale/en/…/django.po` ثم compile
- [x] 2. F1: لفّ أخطاء النموذج في `.alert alert-error` مع `role="alert"` وتركيز تلقائي في `login.html` و`login_totp.html`
- [x] 3. F5+F9: مبدّل اللغة وإزالة `aria-hidden` في `base_auth.html`
- [x] 4. F6+F10: لون فقرة اللوحة وموتيف سجل التمرير في `app.css`
- [x] 5. F7: `autofocus` في `LoginForm`
- [x] 6. F8+F11: تلميح Caps Lock وزر إظهار كلمة المرور (قوالب + `app.js` + أصناف في `app.css`)
- [x] 7. F2: وُثّق كاستثناء معتمد من المالك (2026-12-07) في `docs/design-system.md` و`DESIGN.md` حتى توفير `logo-icon-white.png` رسمية؛ لا يُنسخ النمط لمواضع أخرى
- [x] 8. تحديث `docs/design-system.md` و`DESIGN.md` بما يطرأ على الأصناف والسلوك
- [x] 9. ratchet: عدّادات المخالفات لم تتغير — لا حاجة لـ`UPDATE_DESIGN_BASELINE` (الخط الأساسي ظل فارغاً {})
- [x] 10. الحزمة كاملة: `python manage.py test tests` (849 اختباراً: OK، 7 متجاوزة) + `check` (0 مشكلات) + `makemigrations --check` (لا تغييرات) + تحقّق تصيير فعلي لـ`/login/` و`/login/totp/` و`/en/login/` (بلوك الخطأ بـ`role="alert"` و`data-focus-error`، الرسائل الجديدة، مبدّل اللغة، مبدّل كلمة المرور، تلميح Caps Lock)
- [ ] 11. Draft PR عربي بالملخص ونتائج التحقق
