# قائمة تنفيذ P2 — `ui-auth` + `ui-forms`

> مرتبطة بـ`tasks/plan-ui-auth-forms.md`. **معتمدة من المالك مع قراراتها الخمس (توصياتي)؛ تُنفَّذ بالترتيب.**

- [x] **P2-أ مكوّن التاريخ المحلي** (بانتظار المصفوفة النهائية والحزمة الكاملة)
  - [x] أحمر أولاً: اختبارات `parse_ui_date` (قبول `yyyy/mm/dd` و`yyyy-mm-dd` وأرقام عربية؛ رفض يوم/شهر غير صالح ونصوص)
  - [x] `parse_ui_date` في `apps/core/parsing.py` + `UasDateInput` + وسم `date_input` + `config/formats` + JS (قناع، تحويل أرقام، `showPicker`)
  - [x] استبدال 7 نماذج (`periodic_review`، `planning`، `responses`، `settings_i18n`، `universe`) و7 قوالب و3 قراءات `fromisoformat` في reports
  - [x] ratchets `native_date_input` و`native_date_widget` ← 0؛ رحلة J-F  ·  [ ] المصفوفة بلا زيادة (قيد التشغيل) والحزمة الكاملة
- [x] **P2-ب بطاقة المصادقة**
  - [x] أحمر أولاً: قاعدة `auth_page_off_auth_card` + اختبارات الرسائل الحرفية والبوابة (معلَّق لا يتجاوز)
  - [x] `layouts/auth.html` (بدل `auth_card.html`: الفتحات أنسب من include) + نقل `mfa_setup`/`force_change`/`recovery_codes`/`password_change`
  - [x] `raw_h1` 14 ← 10؛ كل الاختبارات الأمنية القائمة خضراء بلا تعديل
- [x] **P2-ج QR وخطوتان ورموز الاسترداد**
  - [x] مؤشر الخطوة + مفتاح الإعداد النصي بنسخ + مربعات OTP نفسها في `mfa_setup`
  - [x] نسخ/طباعة الرموز + خانة «حفظتها»؛ رحلة J-E؛ اختبار عدم وجود طلبات خارجية
- [ ] **P2-د الإغلاق:** `design-system.md` + `CHANGELOG` + الحزمة كاملة + `check`/`makemigrations --check`/`pip-audit` + لقطات + Draft PR + مراجعة Codex حتى صفر
