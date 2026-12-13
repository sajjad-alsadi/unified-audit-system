# تنفيذ خطة plan-spacing-export.md

- [x] إصلاح إخفاء htmx-indicator (display بدل opacity) في app.css
- [x] إضافة صنف uas-end لدفع أزرار التصدير إلى أعلى اليسار
- [x] تحديث قوالب التصدير الخمسة
- [x] رموز مسافات --space-* في tokens.css
- [x] مواصفة docs/spacing-system.md الملزمة
- [x] تحديث DESIGN.md وdocs/design-system.md
- [x] اختبارات tests/test_spacing_rules.py + تشغيل الحزمة

## المراجعة الثانية (ملاحظات PR #90)

- [x] log_list.html: نقل زر التصدير من `<p>` إلى حاوية `uas-actions`
- [x] my_list.html وfollowup_list.html: إعادة ترتيب DOM — التصدير آخر عنصر بعد التبويبات
- [x] app.css: حذف margin-block-end من .uas-filters (ابن شبكة: الهامش يُضاف إلى gap) مع إبقاء الفاصل داخل البطاقات `.card .uas-filters`
- [x] تصحيح §2/§3/§4/§6 في docs/spacing-system.md (قاعدة الهامش+gap الحاكمة)
- [x] توسيع tests/test_spacing_rules.py: 12 فحصًا بنيويًا + 7 فحوص سلوكية عبر عميل Django (شجرة HTML مُصيَّرة)
