# قائمة التنفيذ: معالجة ملاحظات نقد تدفق الدخول (F1–F11 + مُدخل TOTP المربّع)

> الخطة الحاكمة: `tasks/plan-auth-flow-critique-fixes.md`. لا بدّ من موافقة المالك على الخطة قبل البدء.

## المرحلة 1 — القاعدة والاتساق (الأولوية «أ»)

- [ ] F1/F7: امتداد `base_auth.html` للقوالب الخمسة (`login_totp`، `login_recovery`، `forgot`، `reset`، `reset_invalid`) وإبدال `card uas-narrow` بـ`card`.
- [ ] F10: رابط «العودة إلى تسجيل الدخول» في `reset_invalid.html`.
- [ ] F2: رابط «إلغاء والدخول بحساب آخر» في `login_totp.html` ورابط «استخدام تطبيق المصادقة بدلًا من ذلك» في `login_recovery.html`.

## المرحلة 2 — الإرشاد والرسائل

- [ ] F3: فقرة إرشاد رمز الاسترداد + نمط الخطأ المعلن (`role="alert"` + `data-focus-error`) في `login_recovery.html`.
- [ ] F4: تلميح متطلبات كلمة المرور + `uas-pw`/`data-pw-toggle`/`uas-caps` في `reset.html`.
- [ ] F5: سطر المسار البديل ومدة الصلاحية في `forgot.html` مع تمرير `PASSWORD_RESET_TOKEN_MINUTES` من العرض.

## المرحلة 3 — الخادم والرسائل

- [ ] F6: عدّاد المحاولات المتبقية في login وTOTP والاسترداد.
- [ ] F9: توحيد «تم ضبط كلمة المرور» في رسالة النجاح.
- [ ] F11: استيفاء دقائق الحجب من `settings.TOTP_BLOCK_MINUTES`.
- [ ] F8: `autofocus` لويدجت `TotpForm.code` و`RecoveryCodeForm.code`.

## المرحلة 4 — مُدخل TOTP المربّعات (NEW)

- [ ] هيكل القالب: حاوية `dir="ltr"` + 6 مربعات + حقل خفي `name="code"` + بديل `<noscript>`.
- [ ] `app.js`: تقدّم تلقائي، Backspace، أسهم، لصق الرمز الكامل، تزامن الحقل الخفي.
- [ ] `app.css`: أصناف `uas-otp*` (بلا hex وبلا حركة).
- [ ] الإتاحة: `role="group"` + `aria-label` + تسمية «الرقم n من 6» لكل مربع.

## المرحلة 5 — الترجمات والتوثيق

- [ ] إضافة مداخل `.po` الجديدة يدويًا ثم `python scripts/po_tools.py compile locale/en/LC_MESSAGES/django.po`.
- [ ] سطر مكوّن `uas-otp` في `DESIGN.md` و`docs/design-system.md`.

## المرحلة 6 — التحقق والتسليم

- [ ] `python manage.py test tests` (خاصة `test_mfa_totp` و`test_login_lockout` و`test_design_system` و`test_icons`).
- [ ] `check` + `makemigrations --check --dry-run` + `pip-audit`.
- [ ] فحص يدوي للتدفق الكامل بالعربية و`/en/`.
- [ ] مراجعة `git diff` بلا أسرار، ثم تحديث Draft PR وتقديمه للمالك.
