# خطة تنفيذ — لوحة مؤشرات سجل الأعمال الرقابية الدورية والتصدير (تحسين ق6 — إضافة v1.1)

> **الحالة:** ✅ مكتملة (2026-12-06) — PR #31. الحزمة الكاملة 702/702 خضراء، و`check` و`makemigrations --check` و`pip-audit` نظيفة. المواصفة: [`docs/specs/periodic-review.md`](../docs/specs/periodic-review.md) §8 — القرارات م1–م4 أُغلقت بموافقة المالك (2026-12-06): م1 اللوحة ضمن `reports.kpis`، م2 نطاق كامل، م3 التصدير بـ`dashboard.view`، م4 Excel xlsx عبر openpyxl.

## نطاق التنفيذ

1. **حساب المؤشرات:** دالة `compute_periodic_review_summary(year, quarter=None)` في `apps/reports/services.py` — إجمالي/مقبولة/معادة/مخالفة/نسبة المخالفات + توزيع حسب النوع والشعبة والمدقق + اتجاه شهري (أشهر السنة أو أشهر الربع المختار) — استعلامات تجميعية فقط بلا جداول جديدة.
2. **اللوحة:** قسم جديد في `templates/reports/kpi_dashboard.html` يعرض البطاقات وجداول التوزيع والاتجاه الشهري، بفلاتر السنة/الربع نفسها للوحة (الوصول عبر صلاحية `reports.view_all` القائمة أصلًا على `/reports/kpis/` — وهي نفس فئة الأدوار التي ترى السجل).
3. **التصدير:** عرض `review_export` في `apps/periodic_review/views.py` بمسار `periodic-review/export/` وصلاحية `dashboard.view` — يصدّر السجل بعد تطبيق فلاتر القائمة نفسها إلى xlsx في الذاكرة (openpyxl، ورقة RTL، بلا تخزين على القرص وبلا حدث تدقيق).
4. **زر التصدير** في `templates/periodic_review/review_list.html` مع تمرير `querystring` الفلاتر الحالية.
5. **الاختبارات:** ملف `tests/test_periodic_review_analytics.py` — بنية الملخص، الشاشة، التصدير (محتوى xlsx وفلاتره وصلاحياته).
6. **i18n:** إلحاق يدوي إضافات-فقط إلى `locale/en/LC_MESSAGES/django.po` ثم compile عبر `scripts/po_tools.py`.
7. **التوثيق:** إقفال القرارات في المواصفة (✅ v1.1)، تحديث `docs/specs/README.md` و`CHANGELOG.md` و`README.md` (عدد الاختبارات)، وإقفال هذه الخطة والقائمة.

## خارج النطاق (بحسب قرار ق6/م1–م4)

- أي مكتبة رسوم خارجية أو CDN — العرض جداول وبطاقات HTML على نمط `kpi_card` فقط.
- PDF جديد للسجل، وتعديل بيانات POL-RM02 القائمة في اللوحة.
- أي صلاحية جديدة (لا تعديل على `seed_roles.py` ولا على حارس المصفوفة).
- أي كتابة أو أحداث تدقيق للقراءة (اللوحة والتصدير قراءة فقط).

## تعريف الإنجاز (DoD)

- الحزمة الكاملة خضراء `python manage.py test tests` بـ`DEBUG=1 SECRET_KEY=test`، و`makemigrations --check` نظيف، و`pip-audit` نظيف، والتوثيق مُحدَّث، وPR جاهز للمراجعة.
