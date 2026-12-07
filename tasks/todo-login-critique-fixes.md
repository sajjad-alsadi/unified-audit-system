# قائمة التنفيذ: معالجة ملاحظات نقد صفحة تسجيل الدخول

- [ ] 1. F4+F3: رسائل الدخول في `apps/accounts/views.py` (رسالة عامة بلا «الرمز»، رسالة TOTP خاصة، رسالة throttle محايدة) + مداخل الترجمة في `locale/en/…/django.po` ثم compile
- [ ] 2. F1: لفّ أخطاء النموذج في `.alert alert-error` مع `role="alert"` وتركيز تلقائي في `login.html` و`login_totp.html`
- [ ] 3. F5+F9: مبدّل اللغة وإزالة `aria-hidden` في `base_auth.html`
- [ ] 4. F6+F10: لون فقرة اللوحة وموتيف سجل التمرير في `app.css`
- [ ] 5. F7: `autofocus` في `LoginForm`
- [ ] 6. F8+F11: تلميح Caps Lock وزر إظهار كلمة المرور (قوالب + `app.js` + أصناف في `app.css`)
- [ ] 7. F2: حسب قرار المالك (توثيق استثناء أو تبديل الأصل أو إزالة الأيقونة)
- [ ] 8. تحديث `docs/design-system.md` و`DESIGN.md` بما يطرأ على الأصناف والسلوك
- [ ] 9. `UPDATE_DESIGN_BASELINE=1` إن انخفض أي عدّاد مخالفات (ratchet)
- [ ] 10. الحزمة كاملة: `python manage.py test tests` + `check` + `makemigrations --check`
- [ ] 11. Draft PR عربي بالملخص ونتائج التحقق
