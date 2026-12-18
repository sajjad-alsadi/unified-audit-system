# قائمة تنفيذ P2 — `ui-auth` + `ui-forms`

> مرتبطة بـ`tasks/plan-ui-auth-forms.md`. **لا بند يبدأ قبل اعتماد المالك للخطة وقراراتها الخمسة (§5).**

- [ ] **P2-أ مكوّن التاريخ المحلي**
  - [ ] أحمر أولاً: اختبارات `parse_ui_date` (قبول `yyyy/mm/dd` و`yyyy-mm-dd` وأرقام عربية؛ رفض يوم/شهر غير صالح ونصوص)
  - [ ] `apps/core/dates.py` + `UasDateField`/`UasDateInput` + JS (قناع، تحويل أرقام، `showPicker`)
  - [ ] استبدال 7 نماذج (`periodic_review`، `planning`، `responses`، `settings_i18n`، `universe`) و7 قوالب و3 قراءات `fromisoformat` في reports
  - [ ] ratchets `native_date_input` و`native_date_widget` ← 0؛ رحلة J-F؛ المصفوفة بلا زيادة
- [ ] **P2-ب بطاقة المصادقة**
  - [ ] أحمر أولاً: قاعدة `auth_page_off_auth_card` + اختبارات الرسائل الحرفية والبوابة (معلَّق لا يتجاوز)
  - [ ] `components/auth_card.html` + نقل `mfa_setup`/`force_change`/`recovery_codes`/`password_change`
  - [ ] `raw_h1` 14 ← 10؛ كل الاختبارات الأمنية القائمة خضراء بلا تعديل
- [ ] **P2-ج QR وخطوتان ورموز الاسترداد**
  - [ ] مؤشر الخطوة + مفتاح الإعداد النصي بنسخ + مربعات OTP نفسها في `mfa_setup`
  - [ ] نسخ/طباعة الرموز + خانة «حفظتها»؛ رحلة J-E؛ اختبار عدم وجود طلبات خارجية
- [ ] **P2-د الإغلاق:** `design-system.md` + `CHANGELOG` + الحزمة كاملة + `check`/`makemigrations --check`/`pip-audit` + لقطات + Draft PR + مراجعة Codex حتى صفر
