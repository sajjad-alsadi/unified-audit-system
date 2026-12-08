# قائمة التنفيذ: معالجة ملاحظات نقد تدفق الدخول (F1–F11 + مُدخل TOTP المربّع)

> الخطة الحاكمة: `tasks/plan-auth-flow-critique-fixes.md`. لا بدّ من موافقة المالك على الخطة قبل البدء.

## المرحلة 1 — القاعدة والاتساق (الأولوية «أ»)

- [x] F1/F7: امتداد `base_auth.html` للقوالب الخمسة (`login_totp`، `login_recovery`، `forgot`، `reset`، `reset_invalid`) وإبدال `card uas-narrow` بـ`card`.
- [x] F10: رابط «العودة إلى تسجيل الدخول» في `reset_invalid.html`.
- [x] F2: رابط «إلغاء والدخول بحساب آخر» في `login_totp.html` ورابط «استخدام تطبيق المصادقة بدلًا من ذلك» في `login_recovery.html`.

## المرحلة 2 — الإرشاد والرسائل

- [x] F3: فقرة إرشاد رمز الاسترداد + نمط الخطأ المعلن (`role="alert"` + `data-focus-error`) في `login_recovery.html`.
- [x] F4: تلميح متطلبات كلمة المرور + `uas-pw`/`data-pw-toggle`/`uas-caps` في `reset.html`.
- [x] F5: سطر المسار البديل ومدة الصلاحية في `forgot.html` مع تمرير `PASSWORD_RESET_TOKEN_MINUTES` من العرض.

## المرحلة 3 — الخادم والرسائل

- [x] F6 (انحراف مُوثَّق: العدّاد لـ TOTP فقط — login يكشف وجود الحساب وPRODUCT.md يمنعه، والاسترداد بلا آلية عدّ محاولات/حجب): عدّاد المحاولات المتبقية في login وTOTP والاسترداد.
- [x] F9: توحيد «تم ضبط كلمة المرور» في رسالة النجاح.
- [x] F11: استيفاء دقائق الحجب من `settings.TOTP_BLOCK_MINUTES`.
- [x] F8: `autofocus` لويدجت `TotpForm.code` و`RecoveryCodeForm.code`.

## المرحلة 4 — مُدخل TOTP المربّعات (NEW)

- [x] هيكل القالب: حاوية `dir="ltr"` + 6 مربعات + حقل خفي `name="code"` + بديل `<noscript>`.
- [x] `app.js`: تقدّم تلقائي، Backspace، أسهم، لصق الرمز الكامل، تزامن الحقل الخفي.
- [x] `app.css`: أصناف `uas-otp*` (بلا hex وبلا حركة).
- [x] الإتاحة: `role="group"` + `aria-label` + تسمية «الرقم n من 6» لكل مربع.

## المرحلة 5 — الترجمات والتوثيق

- [x] إضافة مداخل `.po` الجديدة يدويًا ثم `python scripts/po_tools.py compile locale/en/LC_MESSAGES/django.po`.
- [x] سطر مكوّن `uas-otp` في `DESIGN.md` و`docs/design-system.md`.

## NEW-2 — مربّعات رمز الاسترداد + الإرسال التلقائي (طلب المالك 2026-12-08)

- [x] `login_recovery.html`: 8 مربعات + شرطة فاصلة + `data-otp-letters`/`data-otp-hyphen` + بديل `<noscript>`.
- [x] `app.js`: تعميم الوحدة على مجموعات متعددة، تصفية محارف مع أحرف كبيرة، دمج بالشرطة، تخطّي "-"، إرسال تلقائي عند الاكتمال (`requestSubmit`) بلا إرسال عند التعبئة الأولية.
- [x] `app.css`: أصناف `uas-otp--code` و`uas-otp__dash`.
- [x] الترجمة «المحرف n من 8» وترجمة `.mo`.

## المرحلة 6 — التحقق والتسليم

- [x] `python manage.py test tests` (خاصة `test_mfa_totp` و`test_login_lockout` و`test_design_system` و`test_icons`).
- [x] `check` + `makemigrations --check --dry-run` + `pip-audit`.
- [x] فحص يدوي للتدفق الكامل بالعربية و`/en/`.
- [x] مراجعة `git diff` بلا أسرار، ثم تحديث Draft PR وتقديمه للمالك.
