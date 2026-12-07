# خطة: معالجة ملاحظات نقد صفحة تسجيل الدخول (11 ملاحظة)

> المصدر: جلسة `/impeccable critique <login page>` (درجة 27/40). النطاق المعتمد من المالك: الملاحظات الأحد عشر كلها.
> المرجع الحاكم: PRD 10 (الهوية) و5.1 (RTL) و6 (المصادقة)، و`docs/design-system.md`، وقاعدة ratchet في `tests/test_design_system.py`.
> قيود ratchet: لا نص عربي ثابتاً خارج `{% translate %}`، ولا hex في القوالب أو `app.css`، ولا روابط خارجية، وأي صنف CSS جديد يُعرَّف في `app.css` (أو `tokens.css`). انخفاض عدّاد مخالفة يوجب `UPDATE_DESIGN_BASELINE=1`.

## التغييرات

| ID | الملاحظة | المعالجة | الملفات |
|----|----------|----------|---------|
| F1 | خطأ النموذج غير مُعلَن لقارئ الشاشة | لفّ `non_field_errors` في `.alert alert-error` مع `role="alert"` و`tabindex="-1"`، وسكربت تركيز قصير (نمط السكربت المضمّن القائم في `base_auth.html`) | `templates/accounts/login.html`، `templates/accounts/login_totp.html` (للاتساق) |
| F2 | الفلتر يعيد تلوين الشعار في اللوحة | **قرار مالك معلّق** — الخيارات: (أ) نسخة `logo-icon-white.png` رسمية من المالك ثم `src` بديل بلا فلتر؛ (ب) اعتماد الفلتر استثناءً موثّقاً في `DESIGN.md` و`docs/design-system.md`؛ (ج) إزالة الأيقونة من اللوحة. لا تنفيذ قبل القرار | `static/css/app.css`، `templates/base_auth.html` |
| F3 | رسالة القفل/throttle غير متمايزة | ثابت جديد `THROTTLE_LOGIN_ERROR` برسالة محايدة (لـthrottle على مستوى IP فقط؛ حالة القفل تبقى على الرسالة العامة حفاظاً على عدم كشف صحة بيانات الاعتماد) | `apps/accounts/views.py`، `locale/en/LC_MESSAGES/django.po` |
| F4 | «الرمز» في رسالة خطوة كلمة المرور | `GENERIC_LOGIN_ERROR` تصبح «اسم المستخدم أو كلمة المرور غير صحيحة.»؛ شاشة TOTP تحصل على رسالة خاصة «رمز المصادقة غير صحيح.» (المستخدم متجاوز كلمة المرور، فلا تسريب) | `apps/accounts/views.py`، `locale/…/django.po` |
| F5 | لا مبدّل لغة | رابط `switch_language` (الوسم محمّل أصلاً في `base_auth.html`) بنمط `base.html:39` | `templates/base_auth.html` |
| F6 | فقرة اللوحة 4.11:1 | لون الفقرة إلى `var(--color-surface)` (أبيض كامل: 4.83–6.71 على التدرج) | `static/css/app.css` |
| F7 | لا `autofocus` | إضافة `autofocus` إلى وidget اسم المستخدم في `LoginForm` | `apps/accounts/forms.py` |
| F8 | لا تنبيه Caps Lock | تلميح مخفي `hidden aria-live="polite"` تحت حقل كلمة المرور + JS في `app.js` عبر `getModifierState("CapsLock")` لكل `input[type=password]` | `templates/accounts/login.html`، `static/js/app.js`، `static/css/app.css` |
| F9 | اللوحة `aria-hidden` وهي تحمل تصنيفاً وإصداراً | إزالة `aria-hidden="true"` من `aside` (الأيقونة تبقى `alt=""`) | `templates/base_auth.html` |
| F10 | زخرفة الدائرتين عامة | استبدال `::before`/`::after` بموتيف «سجل تمرير»: صفوف مستطيلة باهتة متفاوتة العرض (`repeating-linear-gradient` بـ`rgb()` دون hex) تُحاكي مدخلات السجل — هادئ، بلا حركة | `static/css/app.css` |
| F11 | لا زر إظهار كلمة المرور | زر `uas-pw-toggle` بأيقونة `eye`/`eye-off` من مكوّن الأيقونات المحلي، `aria-pressed` و`aria-label` عبر `{% translate %}`، وتبديل `type` في `app.js` | `templates/accounts/login.html`، `static/js/app.js`، `static/css/app.css` |

## الترجمات

إضافة المداخل الجديدة يدوياً إلى `locale/en/LC_MESSAGES/django.po` (رسائل F3 وF4 والوسمان الجديدان F8/F11) ثم `python scripts/po_tools.py compile locale/en/LC_MESSAGES/django.po`.

## التحقق

1. `python manage.py test tests` — الحزمة كاملة خضراء، خصوصاً `tests.test_design_system` (ratchet) واختبارات `accounts`.
2. `DEBUG=1 SECRET_KEY=test python3 manage.py check` و`makemigrations --check --dry-run`.
3. عميل اختبار Django: تصيير `/login/` بحالتَي النجاح والخطأ والتأكد من `role="alert"`، و`autocomplete`، والتلميحات، وأن F6/F10 انعكستا في CSS.
4. حساب تباينات WCAG للقيم الجديدة (≥4.5 نصاً، ≥3 للرموز).
5. مراجعة `git diff` بلا أسرار ولا بيانات حقيقية.

## التسليم

فرع `vibe/login-critique-fixes-220384` → Draft PR بالعربية مع ملخص الملاحظات المستجابة (F1–F11) ونتائج التحقق.

## قرارات معلّقة للمالك

- **F2 فقط**: الخيار (أ) يتطلب أصلاً من المالك (نسخة بيضاء رسمية)؛ (ب) و(ج) قابلان للتنفيذ في هذه الجولة. الخطة تفترض (ب) توثيقاً إلا إذا اختار المالك غير ذلك.
