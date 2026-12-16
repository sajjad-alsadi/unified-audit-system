# تودو M7-03 — حزمة التقرير الإداري

- [x] D-14: المستلم `internal_audit_head`، «محدود التداول»، المحتويات الستة، التوزيع عبر `reports.distribution` بقيادة `report.distribute`.
- [x] اختبارات أولًا (`tests/test_management_pack.py` — 19 اختبارًا).
- [x] `ReportType.MANAGEMENT_PACK` + `RecipientEntity.INTERNAL_AUDIT_HEAD` + ترحيل `0004`.
- [x] كتالوج `on_demand/PDF` + استثناء النوع من نموذج الإنشاء العام.
- [x] `apps/reports/labels.py` + `apps/reports/management_pack.py` + قالب PDF + شاشة الواجهة + المسارات + رابط لوحة المؤشرات.
- [x] i18n (إضافات فقط) + تجميع `.mo`.
- [x] توثيق `docs/specs/reporting.md` §3.4 + `docs/specs/README.md` v1.3 + `CHANGELOG.md`.
- [x] حزمة الاختبارات الكاملة + `check` + `check --deploy` + `makemigrations --check --dry-run` + حارس التصميم.
- [x] مسودة PR (مبنية على فرع M7-02؛ تُعاد قاعدتها إلى `main` بعد دمج PR #111).
