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
- [ ] المصفوفة G4 والحزمة الكاملة، PR مسودة، الدمج بأمر المالك

## P4-ب2 — قوائم نماذج الصفوف
- [ ] notification_list, rule_list, template_list, text_list, requests, register (تحليل الصلاحيات حيث تعمل نماذج POST في الصفوف)

## P4-ج … P4-و، والختامي
- [ ] لم تبدأ (انظر الخطة §2)
