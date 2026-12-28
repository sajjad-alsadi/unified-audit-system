# مواصفات الوحدات

كل وحدة من خريطة الوحدات (PRD 4.1) تأخذ مواصفة مستقلة هنا قبل بنائها، بمعرّفها الثابت. المواصفة تُشتق من PRD ولا تعيد ترجمته: مخطط بيانات تفصيلي، سلوك الحالات، الشاشات والنهايات، ومعايير قبول تنفيذية.

| # | الوحدة | معرّف الوحدة | المواصفة | الحالة |
|---|---|---|---|---|
| 1 | الحسابات والمصادقة والأدوار | `identity-access` | [`identity-access.md`](identity-access.md) | ✅ معتمدة v1.1 — القرارات مغلقة |
| 2 | سجل تدقيق النظام | `system-audit-log` | [`system-audit-log.md`](system-audit-log.md) | ✅ منفَّذة v1.0 |
| 3 | الإعدادات والترجمات | `settings-i18n` | [`settings-i18n.md`](settings-i18n.md) | ✅ منفَّذة v1.0 |
| 4 | عالم التدقيق | `audit-universe` | [`audit-universe.md`](audit-universe.md) | ✅ منفذة v1.1 |
| 5 | الخطة السنوية | `annual-plan` | [`annual-plan.md`](annual-plan.md) | ✅ منفذة v1.1 |
| 6 | مهام التدقيق | `engagements` | [`engagements.md`](engagements.md) | ✅ منفذة v1.1 |
| 7 | المهام المسندة | `tasks` | [`tasks.md`](tasks.md) | ✅ منفذة v1.1 |
| 8 | أوراق العمل والأدلة | `workpapers-evidence` | [`workpapers-evidence.md`](workpapers-evidence.md) | ✅ منفذة v1.0 |
| 9 | الملاحظات والتوصيات | `findings-recommendations` | [`findings-recommendations.md`](findings-recommendations.md) | ✅ منفذة v1.0 مع إضافات v1.1 (تصنيف الأسباب الجذرية ومؤشرات التكرار) |
| 10 | ردود عميل التدقيق | `auditee-response` | [`auditee-response.md`](auditee-response.md) | ✅ منفذة v1.0 |
| 11 | المتابعة | `followup` | [`followup.md`](followup.md) | ✅ منفذة v1.0 |
| 12 | التنبيهات | `notifications` | [`notifications.md`](notifications.md) | ✅ منفذة v1.0 مع توسعة v1.1 (تنبيهات السعة وفجوة إعادة التسلح) |
| 13 | التقارير ولوحات المؤشرات | `reporting` | [`reporting.md`](reporting.md) | ✅ منفذة v1.1 مع إضافات v1.2/v1.3 (رسوم KPI وحزمة التقرير الإداري PDF) |
| 14 | سجل الأعمال الرقابية الدورية (M5 — قرار §3.1) | `periodic-review` | [`periodic-review.md`](periodic-review.md) | ✅ منفَّذة v1.0 مع إضافة v1.1 (لوحة مؤشرات ق6) |
| 15 | الصحة وحالة التشغيل (M6 — PR 2) | `ops` | [`ops.md`](ops.md) | ✅ منفذة v1.0 مع إضافة v1.1 (لوحة الصحة التشغيلية) |
| 16 | سجل الاحتفاظ وسير الإتلاف (M6-03a/b) | `retention` | [`retention.md`](retention.md) | ✅ منفذة v1.0 مع إضافة v1.1 (سير الإتلاف بثلاثي فصل المهام) |
| 17 | مكتبة قوالب RCM (M8-01/02 — PRD §9.3) | `rcm` | [`rcm.md`](rcm.md) | ✅ منفذة v1.0 |
| 18 | أداة العينات (M8-03 — PRD §9.2) | `sampling` | [`sampling.md`](sampling.md) | ✅ منفذة v1.0 |
| 19 | تحليل المعاملات الدورية (M8-04) | `txn-analysis` | [`txn-analysis.md`](txn-analysis.md) | ✅ منفذة v1.0 |
| 20 | سجل البريد الصادر والوارد والكتب الرسمية | `correspondence` | [`correspondence.md`](correspondence.md) | ✅ معتمدة v1.0 — المراحل 1 إلى 6 كلها منفَّذة (0.32.0) |
| 21 | مكتبة متطلبات البنك المركزي (M10-05) | `regulatory-library` | [`regulatory-library.md`](regulatory-library.md) | 📝 مسودة v0.3 للمراجعة — قرارات D-27 إلى D-32 مفتوحة |

ترتيب البناء الأساسي: `identity-access` ← `system-audit-log` + `settings-i18n` ← `audit-universe` ← `annual-plan` ← `engagements` ← `tasks` + `workpapers-evidence` ← `findings-recommendations` ← `auditee-response` + `followup` ← `notifications` ← `reporting`.

الوحدات اللاحقة (`ops` و`retention` و`rcm` و`sampling` و`txn-analysis`) موصَّفة أعلاه وفق خططها المعتمدة، ولا يعني ترتيب هذا الجدول أنها غير منفَّذة. لا توجد صفوف مخطَّطة إضافية حالياً؛ تُكتب مواصفة كل وحدة جديدة وصفها في هذا الجدول عند بدء مهمتها وفق المتطلبات المشتركة. امتداد التحقق من سلسلة التدقيق وسلامة الأدلة بعد الاستعادة يبقى ضمن وحدة `ops` عبر مُغذّي الحالة فقط ولا يستلزم مواصفة وحدة جديدة؛ أوامر `check_audit_chain` و`verify_media_integrity` موثّقة في `docs/deployment.md` §3.8.

> عدد الاختبارات ليس جزءاً من حالة المواصفة: المصدر الموثوق هو نتيجة تشغيل `manage.py test tests` وCI في كل إصدار، ولا تُنسخ أرقام تاريخية هنا.
