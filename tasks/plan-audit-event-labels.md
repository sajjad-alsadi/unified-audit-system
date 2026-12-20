# خطة: تسمية أحداث سجل التدقيق (بدءاً بـ`response_attachment_downloaded`)

> الحالة: **بانتظار موافقة المالك** (AGENTS §3). المهارات: `incremental-implementation`، `test-driven-development`، `documentation-and-adrs`.
> سبب عدم اعتبارها «موضعاً واحداً»: تمسّ `labels.py` وكتالوج الترجمة وحارساً جديداً وتوثيقاً.

## 1. المشكلة

صفحة سجل التدقيق تعرض اسماً مقروءاً لكل حدث من `EVENT_LABELS` (`apps/auditlog/labels.py`)، وما لا تسمية له يظهر **برمزه الخام** (`response_attachment_downloaded`). طلبك: تسمية هذا الحدث.

**اكتشاف أثناء الفحص (قرارك):** المسح البرمجي لكل نداءات `record(...)` في `apps/` يعطي 128 رمز حدث مسجَّل، منها **38 بلا تسمية** (أي العيب نفسه في أحداث كثيرة، لا في واحد):

| المجموعة | الرموز |
|---|---|
| الردود والملاحظات | `response_attachment_downloaded`، `response_accepted`، `response_clarification_requested`، `response_objection_kept`، `response_deadline_recomputed`، `finding_approved`، `finding_returned`، `finding_sent_to_auditee` |
| أوراق العمل | `workpaper_submitted`، `workpaper_reviewed`، `workpaper_returned` |
| التقارير | `annual_opinion_saved`، `annual_opinion_approved`، `management_pack_generated`، `report_import_finding_created`، `report_import_finding_updated` |
| RCM | `rcm_template_created`، `rcm_copied_to_engagement`، `rcm_version_new_draft`، `rcm_version_submitted`، `rcm_version_reviewed`، `rcm_version_approved`، `rcm_finding_linked`، `rcm_finding_unlinked` |
| تحليل المعاملات والعينات | `txn_import_previewed`، `txn_import_committed`، `txn_rule_version_created`، `txn_rule_approved`، `txn_rule_disabled`، `txn_exemption_converted`، `sampling_executed` |
| الاحتفاظ والإتلاف | `destruction.request`، `destruction.approve`، `destruction.reject`، `destruction.execute` |
| تشغيلية/أمنية | `notification_preferences_updated`، `ops_status_recorded`، `totp_replay` |

## 2. الخياران (قرارك)

- **أ) الحدث المطلوب وحده** (الأضيق): سطر في `EVENT_LABELS` + ترجمة + اختبار. يبقى 37 حدثاً بلا اسم.
- **ب) الـ38 كلها + حارس دائم (موصى به):** الإصلاح نفسه بنمط واحد، ومعه اختبار يمسح شيفرة `record("…")` ويفشل إن ظهر رمز مسجَّل بلا تسمية مستقبلاً، فلا يعود العيب بعد اليوم.

## 3. التصميم (للخيار ب؛ الخيار أ مجموعة جزئية منه)

| # | الموضع | التغيير |
|---|---|---|
| 1 | `apps/auditlog/labels.py` | تسمية عربية موجزة لكل رمز بنمط الموجود («تنزيل مرفق رد»، «اعتماد ملاحظة»، «إلغاء إتلاف»…) |
| 2 | `locale/en/…/django.po` + `compile` | ترجمة إنكليزية لكل تسمية |
| 3 | `tests/test_auditlog_views.py` | تحديث العدّاد المتعمَّد `len(EVENT_LABELS)` (90 ← 128 للخيار ب) |
| 4 | `tests/test_auditlog_labels_coverage.py` (جديد، للخيار ب) | يمسح `apps/**/*.py` عن `record("code"` و`event_code="code"` ويُقارنها بـ`EVENT_LABELS`؛ يفشل ويسمّي الرموز غير المسمّاة |
| 5 | `docs/specs/system-audit-log.md` | سطر: كل حدث جديد يلزمه تسمية (يفرضه الحارس) |

لا تغيير في أي سلوك خادمي ولا في المخطط ولا في الصلاحيات؛ عرض فقط. ولا يُلمس سجل التدقيق نفسه (append-only) ولا الأحداث المخزَّنة سابقاً: التسمية تُحسب وقت العرض من الرمز.

## 4. الاختبارات (أحمر أولاً)

- الحارس (ب): يفشل الآن بـ38 رمزاً ويصير أخضر بعد التسمية. وللخيار أ: اختبار يقيس تسمية الحدث المطلوب فقط.
- العرض: صفحة سجل التدقيق تُظهر الاسم العربي والإنكليزي بدل الرمز لحدث نموذجي من كل مجموعة.
- لا رمز يطابق نصُّ تسميته رمزَه (لا تسمية زائفة).

## 5. الإصدار والتسليم

PATCH تالٍ (0.6.5 إن سبقت هذه الشريحة غيرها)، `CHANGELOG.md`، Draft PR مستقل، فحوص CI كاملة، ولا دمج دون أمرك.

## 6. خارج النطاق

- تسمية رموز قد تُسجَّل ديناميكياً بنص مركَّب (لم يظهر منها شيء في المسح).
- إعادة تسمية التسميات الموجودة.

## 7. تحديث أثناء التنفيذ (مراجعة Codex على PR #143)

المسح الأول فاته نمط الدالتين الوسيطتين `_record(request, "code", …)` (في `findings` و`responses`)، فتبيّن أن الأحداث بلا تسمية **53** لا 38 (من 143 مسجَّلاً): أُضيفت إليها 15 (12 للملاحظات و3 للردود)، ووُسِّع الحارس لالتقاط النمط مع اختبار يؤكد اكتشافه.
