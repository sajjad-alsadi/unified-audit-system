# قائمة تنفيذ P4 — ترحيل الصفحات (`tasks/plan-ui-page-migration.md`)

> القرارات D1–D5 معتمدة من المالك («اعتمد التوصيات الخمس»).

## P4-أ — `ui-detail` وتفاصيل المهمة (0.4.0)
- [x] نموذج التهديد: `?tab=` غير موثوق ← قائمة بيضاء تحدّها صلاحيات الدور، والبيانات لا تُحسب لتبويب مرفوض
- [x] اختبارات خادم أحمر أولاً (`tests/test_engagement_detail_tabs.py`، 12) وتحديث اختبارات الصفحة التي تقرأ أقساماً
- [x] مكوّن `components/tabs.html` + CSS + فتحة `detail_tabs` + الـview + القالب + ترجمات
- [x] روابط العودة إلى التبويب (tasks/findings/workpapers) باختبارات فشلت قبل التعديل
- [x] اختبارات متصفح (`tests/ui/browser/test_detail_tabs.py`، 7)
- [ ] المصفوفة G4 والـratchets والحزمة الكاملة في worktree معزول
- [ ] PR مسودة + Codex + الدمج بأمر المالك

## P4-ب1 — القوائم البسيطة (0.4.1)
- [x] اختبار ساكن أحمر أولاً (`tests/ui/test_list_migration.py`) ثم ترحيل 12 قائمة إلى `layouts/list.html`
- [x] لقطة قبل/بعد لمحتوى الصفحات (ar/en) بلا فرق؛ ratchet: `page_without_archetype` −12، `raw_h1` −2
- [x] المصفوفة G4 والحزمة الكاملة، PR #126 مدموج

## P4-ب2 — قوائم نماذج الصفوف (0.4.2)
- [x] notification_list, rule_list, template_list, text_list, requests, register: اختبار ساكن أحمر أولاً + حارس يثبّت النماذج وبواباتها وcsrf
- [x] لقطة قبل/بعد (36 حالة: 3 أدوار × 6 صفحات × ar/en) بلا فرق؛ ratchet: `page_without_archetype` −6، `raw_h1` −1
- [ ] المصفوفة G4 والحزمة الكاملة، PR مسودة، الدمج بأمر المالك

## P4-ج1 — نماذج Django (0.4.3)
- [x] اختبار ساكن أحمر أولاً (`tests/ui/test_form_migration.py`) ثم ترحيل 11 نموذجاً إلى `layouts/form.html` بسمات `<form>` محفوظة
- [x] لقطة قبل/بعد (54 حالة: GET ar/en + POST فارغ) بلا فرق عدا إظهار المسار العلوي؛ ratchet: `page_without_archetype` −11، `raw_h1` −1
- [ ] الوحدات المتأثرة، المصفوفة G4 والحزمة الكاملة، PR مسودة، الدمج بأمر المالك

## P4-ج2 — نماذج مكتوبة يدوياً
- [ ] report_form, run_form (رفع ملف), import_form (رفع ملف), annual_opinion_form؛ distribution_password ليست نموذجاً (تُرحَّل مع P4-د)

## P4-د … P4-و، والختامي
- [ ] لم تبدأ (انظر الخطة §2)
