# خطة M8-04 — تحليل المعاملات الدورية (قواعد استيراد المعاملات)

> المرجع: خارطة M6–M8 (`tasks/plan-m6-m8-roadmap.md`) والقراران D-16/D-17 في `tasks/decisions-m6-m8.md`، والمواصفة [`docs/specs/txn-analysis.md`](../docs/specs/txn-analysis.md).

| # | المهمة | القرار المعتمد | الحالة |
|---|---|---|---|
| 1 | نماذج `TxnRule`/`TxnBatch`/`TxnRecord`/`SuggestedExemption` + ترحيل أولي | D-16 (قيد معتمِد ≠ منشئ وتجميد المعتمدة) | ✅ |
| 2 | ترحيل بيانات يزرع القواعد الافتراضية الأربع مسوداتٍ معطّلة | D-17 | ✅ |
| 3 | خدمات: تحليل الصفوف، معاينة ← التزام idempotent، تشغيل القواعد، إصدار/اعتماد/تعطيل، تحويل الاستثناء | — | ✅ |
| 4 | حماية PAN: فحص Luhn قبل أي حفظ وتقنيع الوصف | — | ✅ |
| 5 | عروض ومسارات `/txn/` وقوالب (مع تأكيد الالتزام والتحويل) + رابط من تفاصيل المهمة | — | ✅ |
| 6 | صلاحيات: `finding.write` للاستيراد/الالتزام/التحويل و`finding.approve` للاعتماد/التعطيل — بلا صلاحيات جديدة | — | ✅ |
| 7 | 39 اختباراً في `tests/test_txn_analysis.py` | — | ✅ |
| 8 | i18n (en catalog) + تجميع .mo + الحراس (i18n/design/spacing/responsive/ui_components) | — | ✅ |
| 9 | التوثيق: `docs/specs/txn-analysis.md` + صف README رقم 19 + CHANGELOG | — | ✅ |
| 10 | الحزمة الكاملة خضراء + `check --deploy` + `makemigrations --check` | — | ⏳ |
| 11 | فرع `vibe/periodic-review-import-rules-77f94f` + PR ومراقبة CI | — | ⏳ |
