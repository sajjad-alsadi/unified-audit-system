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
- [x] الوحدات المتأثرة والمصفوفة G4 والحزمة الكاملة، PR #128 مدموج

## P4-ج2 — نماذج مكتوبة يدوياً (0.4.4)
- [x] report_form, run_form (رفع), import_form (رفع), annual_opinion_form: اختبار ساكن أحمر أولاً (12 فشلاً) + `enctype`/`action`/`accept`/`required` محفوظة حرفياً
- [x] لقطة قبل/بعد (12 حالة) بلا فرق؛ ratchet: `page_without_archetype` −4، `raw_h1` −2
- [x] المصفوفة G4 والحزمة الكاملة، PR #129 مدموج
- distribution_password ليست نموذجاً (تُرحَّل مع P4-د)

## P4-د1 — تفاصيل بسيطة (0.4.5)
- [x] log_detail, object_history, run_detail, batch_detail, entity_detail, distribution_password: اختبار ساكن أحمر أولاً (12 فشلاً) + تحصين صفحة كلمة المرور (3 اختبارات)
- [x] لقطة قبل/بعد (72 حالة: 5 صفحات × 6 أدوار × ar/en) بلا فرق؛ ratchet: `page_without_archetype` −6، `raw_h1` −2
- [ ] الوحدات المتأثرة، المصفوفة G4 والحزمة الكاملة، PR مسودة، الدمج بأمر المالك

## P4-د2-أ — تفاصيل عالية المخاطر، الجزء الأول (0.4.8)
- [x] report_detail, workpaper_detail, version_detail, work_program, plan_detail, engagement_rcm: اختبار ساكن أحمر أولاً (12 فشلاً) + حارس عام لمتغيرات `as` المحصورة بالفتحة
- [x] لقطة قبل/بعد (720 حالة بتبديل حالات الكائنات فعلياً؛ 338 استجابة 200) بلا أي فرق؛ ratchet: `page_without_archetype` −6
- [ ] المصفوفة G4 والوحدات المتأثرة والحزمة الكاملة، PR مسودة، الدمج بأمر المالك

## P4-د2-ب — الملاحظة والردود وعزل الجهة (0.4.9)
- [x] finding_detail (16 نموذجاً)، response_detail، auditee_finding_detail: اختبار ساكن أحمر أولاً (6 فشلات) + النماذج وبواباتها حرفية بلا أي مساس بالـviews
- [x] لقطة قبل/بعد (1610 حالات بتبديل الحالات؛ 576 استجابة 200؛ 1034 حالة 403/404 متطابقة وتشمل `client2` من جهة أخرى) بلا أي فرق؛ ratchet: `page_without_archetype` −3 (يبلغ **0**)
- [ ] المصفوفة G4 ووحدات العزل والحزمة الكاملة، PR مسودة، الدمج بأمر المالك

## P4-هـ — إدارة وأخرى (0.4.6)
- [x] admin_users, admin_roles, admin_access_requests, health, search_results (list) وprofile (admin): اختبار ساكن أحمر أولاً (12 فشلاً وخطأ) + النماذج وبواباتها حرفية؛ 403/404 مستثناتان عمداً (`ARCHETYPE_EXEMPT`)
- [x] لقطة قبل/بعد (108 حالات: 6 صفحات × 6 أدوار × ar/en) بلا فرق عدا مرساتي الملف الشخصي؛ ratchet: `page_without_archetype` −6
- [ ] المصفوفة G4 والحزمة الكاملة، PR مسودة، الدمج بأمر المالك

## P4-و — تقارير وتحليل (0.4.7)
- [x] kpi_dashboard, management_pack (dashboard), import_dashboard, role_exchange (list), import_batch (detail): اختبار ساكن أحمر أولاً (10 فشلات وخطآن) + النماذج وبواباتها حرفية
- [x] لقطة قبل/بعد (96 حالة: 6 صفحات منها دفعتان × 6 أدوار × ar/en) بلا فرق عدا إعادة ترتيب نص؛ ratchet: `page_without_archetype` −5
- [ ] المصفوفة G4 والحزمة الكاملة، PR مسودة، الدمج بأمر المالك

## الختامي (0.4.10)
- [x] المصفوفة G4 كاملة على main (83 صفحة × 4 أنماط؛ 146 اختبار متصفح سليماً) ولقطات المراجعة (72) والفحص البصري
- [x] إغلاق 296 مخالفة (axe «serious» في الصدفة، قصّ نص الجوال، تركيز منطقة التمرير) باختبارات حمراء أولاً؛ خط الأساس بلا إضافات
- [x] `tasks/report-ui-final.md`: قائمة العيوب المفتوحة (كلها منخفضة) وقرارات المالك
- [x] PR #135 مدموج بأمر المالك؛ **اعتمد المالك التقرير** (2026-12-19) وسُجّل في `tasks/report-ui-final.md` §7
