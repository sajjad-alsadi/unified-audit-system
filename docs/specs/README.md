# مواصفات الوحدات

كل وحدة من خريطة الوحدات (PRD 4.1) تأخذ مواصفة مستقلة هنا قبل بنائها، بمعرّفها الثابت. المواصفة تُشتق من PRD ولا تعيد ترجمته: مخطط بيانات تفصيلي، سلوك الحالات، الشاشات والنهايات، ومعايير قبول تنفيذية.

| # | الوحدة | معرّف الوحدة | المواصفة | الحالة |
|---|---|---|---|---|
| 1 | الحسابات والمصادقة والأدوار | `identity-access` | [`identity-access.md`](identity-access.md) | ✅ معتمدة v1.1 — القرارات مغلقة |
| 2 | سجل تدقيق النظام | `system-audit-log` | [`system-audit-log.md`](system-audit-log.md) | ✅ منفَّذة v1.0 — 719 اختبارًا ناجحًا (الإجمالي) — PR #32 |
| 3 | الإعدادات والترجمات | `settings-i18n` | [`settings-i18n.md`](settings-i18n.md) | ✅ منفَّذة v1.0 — 735 اختبارًا ناجحًا (الإجمالي) — PR #33 |
| 4 | عالم التدقيق | `audit-universe` | [`audit-universe.md`](audit-universe.md) | ✅ منفذة v1.1 — 110 اختباراً |
| 5 | الخطة السنوية | `annual-plan` | [`annual-plan.md`](annual-plan.md) | ✅ منفذة v1.1 — 162 اختباراً |
| 6 | مهام التدقيق | `engagements` | [`engagements.md`](engagements.md) | ✅ منفذة v1.1 — 201 اختباراً |
| 7 | المهام المسندة | `tasks` | [`tasks.md`](tasks.md) | ✅ منفذة v1.1 — 234 اختباراً (الإجمالي) |
| 8 | أوراق العمل والأدلة | `workpapers-evidence` | [`workpapers-evidence.md`](workpapers-evidence.md) | ✅ منفذة v1.0 — 335 اختباراً (الإجمالي) |
| 9 | الملاحظات والتوصيات | `findings-recommendations` | [`findings-recommendations.md`](findings-recommendations.md) | ✅ منفذة v1.0 — 449 اختباراً (الإجمالي) — PR #24؛ ✅ إضافة v1.1 (تصنيف الأسباب الجذرية بقائمة مرجعية وإلزامية الإنشاء والاستيراد D-12 + مؤشرات التكرار بالاستعلام D-13 — M7-01) |
| 10 | ردود عميل التدقيق | `auditee-response` | [`auditee-response.md`](auditee-response.md) | ✅ منفذة v1.0 — 547 اختباراً (الإجمالي) — PR #25 |
| 11 | المتابعة | `followup` | [`followup.md`](followup.md) | ✅ منفذة v1.0 — 610 اختبارات ناجحة (الإجمالي) |
| 12 | التنبيهات | `notifications` | [`notifications.md`](notifications.md) | ✅ منفذة v1.0 — 644 اختباراً ناجحاً (الإجمالي)؛ ✅ توسعة v1.1 (تنبيهات السعة 70%/85% مع فجوة إعادة التسلح D-09) — M6-02 |
| 13 | التقارير ولوحات المؤشرات | `reporting` | [`reporting.md`](reporting.md) | ✅ منفَذة v1.1 — التقرير السنوي والرأي المهني المستقل (M6-06) — 680+ اختبارًا ناجحًا — PR #29؛ ✅ إضافة v1.2 (رسوم KPI بصيغة SVG بلوحتَي ألوان وتطابق الأرقام — M7-02)؛ ✅ إضافة v1.3 (حزمة التقرير الإداري PDF موحّدة محمية بتوزيع مسجَّل — M7-03) |
| 14 | سجل الأعمال الرقابية الدورية (M5 — قرار §3.1) | `periodic-review` | [`periodic-review.md`](periodic-review.md) | ✅ منفَّذة v1.0 — 692 اختبارًا ناجحًا (الإجمالي) — PR #30؛ ✅ إضافة v1.1 (لوحة مؤشرات ق6 — ضمن `/reports/kpis/`) — PR #31 |
| 15 | الصحة وحالة التشغيل (M6 — PR 2) | `ops` | [`ops.md`](ops.md) | ✅ منفذة v1.0 — M6 PR 2؛ ✅ إضافة v1.1 (لوحة الصحة التشغيلية مع عتبات القِدَم D-10 والصلاحية `system.health_view` D-11) — M6 PR 5 |
| 16 | سجل الاحتفاظ وسير الإتلاف (M6-03a/b) | `retention` | [`retention.md`](retention.md) | ✅ منفذة v1.0 (الفئات والمدد D-04/D-05 + اكتشاف المرشحين والحجوزات الرقابية §8.2 — M6 PR 6)؛ ✅ إضافة v1.1 (سير عمل الإتلاف بثلاثي فصل المهام D-18..D-21 وسجل إتلاف إلحاقي بمحفّز PostgreSQL وصلاحية `retention.approve_destruction` لـ head) — M6 PR 7 |
| 17 | مكتبة قوالب RCM (M8-01/02 — PRD §9.3) | `rcm` | [`rcm.md`](rcm.md) | ✅ منفذة v1.0 (قالب ← نسخة مجمّدة عند الاعتماد ← نسخ عميق إلى المهمة بمرجع المصدر، وفصل المهام author/review/approve D-17) — M8-01/02 |

ترتيب البناء كامل: `identity-access` ← `system-audit-log` + `settings-i18n` ← `audit-universe` ← `annual-plan` ← `engagements` ← `tasks` + `workpapers-evidence` ← `findings-recommendations` ← `auditee-response` + `followup` ← `notifications` ← `reporting`

الصفوف المخطَّطة (⏳): لا يوجد حالياً صف مخطَّط — وحدة `ops` أُنفذت في M6 PR 2 وكاملت لوحة الدلالات التفريط D-10/D-11 في M6 PR 5 (موثقة في [مواصفتها](ops.md) §6) (PR 2 من M6 في [`خارطة الطريق`](../../tasks/plan-m6-m8-roadmap.md))؛ وما عداها امتدادات على مواصفات الوحدات القائمة أعلاه. تُكتب مواصفة كل وحدة جديدة وصفها في هذا الجدول عند بدء مهمتها وفق المتطلبات المشتركة (§7 من خارطة الطريق) — لا تُنشأ ملفات مواصفات قبل ذلك. امتداد M6-04 (التحقق من سلسلة التدقيق وسلامة الأدلة بعد الاستعادة — PR 4) يبقى ضمن وحدة `ops` عبر مُغذّي الحالة فقط ولا يستلزم مواصفة وحدة جديدة؛ أوامر `check_audit_chain` و`verify_media_integrity` موثّقة في `docs/deployment.md` §3.8.
