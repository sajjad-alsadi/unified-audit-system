# قائمة مهام إعادة تصميم الواجهة (UAS 3.0)

المواصفة: [`plan-ui-reimagine.md`](plan-ui-reimagine.md) (وافق عليها المالك 2026-12-17، مع Playwright كاعتمادية تطوير فقط).
القاعدة: لا يبدأ إعادة تصميم صفحة قبل أن يوجد الحاجز الذي يقيس نجاحها (§1.4). كل شريحة Draft PR مستقل.

## P0-أ — شبكة الأمان بلا متصفح (منجزة)

- [x] **سجل المسارات G3** — يفشل عند مسار غير مصنَّف/متقادم/مسار POST مصنَّف صفحة. *تحقق:* `python manage.py test tests.ui.test_route_registry`؛ طفرة: حذف تصنيف `findings:finding_detail` تُفشله.
- [x] **مدقق القوالب G1/G2 + ratchet** — 9 قواعد بقصاصات اصطناعية وخط أساس `tests/ui_baseline.json`. *تحقق:* `python manage.py test tests.ui.test_template_lint`؛ طفرة: إضافة `<a class="btn">` و`<form>` في `<td>` تُفشله.
- [x] **باني البيانات الاختبارية** — `tests/ui/fixtures.py`. *تحقق:* `python manage.py test tests.ui.test_fixtures`.
- [x] **التوثيق** — CHANGELOG وdocs/design-system.md §10.

### نقطة تفتيش P0-أ
- [x] الحزمة كاملة خضراء (1678 اختباراً، 8 متجاوزة سلفاً)، `check`، `makemigrations --check`.
- [ ] مراجعة المالك لخط الأساس (`tests/ui_baseline.json`) وتأكيد أنه يطابق ما يُراد معالجته.

## P0-ب — تدقيق المتصفح واختبارات الرحلة (منجزة، بانتظار أول تشغيل لوظيفة CI `ui-audit`)

- [x] **Playwright كاعتمادية تطوير فقط** (`requirements-dev.in/.txt`، `pip-audit` نظيف، لا أثر على `requirements.txt`).
- [x] **جهاز المتصفح الحي** `tests/ui/browser/harness.py` (تخطٍّ صريح محلياً، إلزام بـ`UI_BROWSER_REQUIRED=1`).
- [x] **فاحص الصفحة G4** مثبَت بـ14 صفحة اصطناعية وطفرة (استثناء `<details>` المغلق).
- [x] **مصفوفة التغطية** (84 صفحة × 4 أنماط) + ratchet + اختبار ساكن لا يترك مساراً بلا مزوّد.
- [x] **اختبارات الرحلة J1–J12**، والعيوب المؤكدة الست `expectedFailure` بمرجع الشريحة.
- [x] **وظيفة CI `ui-audit`** (غير مجرَّبة محلياً؛ تُتحقق عند أول تشغيل على GitHub).
- [ ] **مراجعة المالك** لخطّي الأساس `tests/ui_baseline.json` و`tests/ui_browser_baseline.json`.
- [ ] **توسيع الباني** بملفات مؤقتة لإدراج صفحتين مستثناتين: `reports:distribution_password` و`reports:import_batch` (ضمن P0-ج).
- [ ] **الحالة غير المتاحة المسجَّلة:** `accounts:password_reset` يعيد 400 لرمز غير صالح (صفحة مصمَّمة؟ تُراجَع في ui-auth) و`sampling:run_list` 500.

## P0-ج — إصلاح العيوب المؤكدة (منجزة، كل إصلاح بإثبات أحمر-أخضر)

- [x] `/sampling/` 500 · [x] تنبيه الخمول والتوست في RTL (J-A) + حارس CSS ساكن · [x] شارة حالة المستخدم الفارغة · [x] ترجمة «Addition» · [x] `/search/` 403 لدورين · [x] فيض الجداول الخام على الجوال (6 جداول) · [x] شريط الجوال السفلي (إصلاح مؤقت قبل ui-shell)
- [ ] ما بقي من P0-ج: صفحتان مستثناتان من المصفوفة تحتاجان بيانات بملفات مؤقتة (`reports:distribution_password`، `reports:import_batch`).

## P0-د — تجربة الجلسة (`security-and-hardening` إلزامية)
- [ ] رسائل بعد انتهاء الخمول وبعد الخروج (J-B) وحفظ الوجهة `next` (J-B2) · [ ] `Cache-Control: no-store` وسيطاً على كل صفحة مصادَقة (J-C) · [ ] رسالة قفل TOTP في المحاولة الثالثة (J-D)

## لاحقاً: P1 (الأساس: الهياكل، الأزرار، الجداول) ← P2 (المصادقة والنماذج) ← P3 (القشرة والتفاعل) ← P4 (ترحيل الصفحات وتبويب التفاصيل) ← ختامي.
