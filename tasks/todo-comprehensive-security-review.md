# قائمة تنفيذ المراجعة الأمنية الشاملة

- [ ] استكمال Baseline الكامل وتسجيل العدد والنتيجة الفعلية.
- [ ] الدفعة 1: تشديد SECRET_KEY وSMTP ومنع تسريب تفاصيل البريد + اختبارات.
- [ ] الدفعة 2: تزامن password reset وإبطال الجلسات وحالة Soft-deleted + اختبارات.
- [ ] الدفعة 3: HASH_VERSION_V3 وfail-closed migration 0006 وتعقيم SQL + اختبارات.
- [ ] الدفعة 4: parser التاريخ وتزامن approve_rule وbenchmark الاستيراد + اختبارات.
- [ ] الدفعة 5: توضيح RBAC وتحديث الواجهة والوثائق وAPP_VERSION/CHANGELOG.
- [ ] قرار مالك مستقل: signed audit checkpoints خارج DB وخزن منفصل/WORM.
- [ ] التحقق النهائي: full suite وPostgreSQL عند توافرها وcheck --deploy وmakemigrations وpip-audit.
- [ ] مراجعة diff وإصدار Draft PR ورفع رابطها مع التقرير النهائي.

الحالة الحالية: الخطة بانتظار موافقة المالك؛ لم يبدأ تعديل كود التطبيق.
