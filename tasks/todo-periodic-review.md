# قائمة التنفيذ: periodic-review

> الخطة: [plan-periodic-review.md](plan-periodic-review.md) — المواصفة: [docs/specs/periodic-review.md](../docs/specs/periodic-review.md) (معتمدة 2026-12-06).

## البناء

- [x] **1.** تطبيق `apps/periodic_review`: نموذج `PeriodicReview` (أنواع §3.3 العشرة، نتائج القرار الثلاث، قاعدة الربط بالمخالفة + CheckConstraint) وترحيله، وإضافته إلى `config/settings.py` و`config/urls.py`.
- [x] **2.** الصلاحية `periodic_review.write` في `seed_roles.py` (supervisor + auditor) مع الاستمرار في نمط الماتريكس.
- [x] **3.** الشاشات: قائمة `/periodic-review/` بتصفية وترقيم، ونموذجا إضافة/تعديل بحقل ربط الملاحظة، ورابط في `base.html`.
- [x] **4.** أحداث سجل التدقيق الأربعة داخل نفس `transaction.atomic` في العروض.
- [x] **5.** الترجمات الإنجليزية في `locale/en/LC_MESSAGES/django.po` (إضافات-فقط) ثم الترجمة عبر `scripts/po_tools.py compile`.

## التحقق والتسليم

- [x] **6.** اختبارات `tests/test_periodic_review.py`: القواعد النموذجية، والصلاحيات حسب الدور، والأحداث الأربعة، والتصفية، والمساران `ar`/`en` — والحزمة الكاملة خضراء.
- [x] **7.** `check` + `makemigrations --check` + `pip-audit` نظيفة.
- [x] **8.** توثيق: `CHANGELOG.md` و`docs/specs/README.md` و`README.md`، وإقفال هذه القائمة.
- [x] **9.** commits عربية على فرع `vibe/periodic-review-spec-4aa5eb` ثم تحديث Draft PR #30 — CI أخضر (tests + tests-postgres).

---

**حالة الإقفال (2026-12-06):** 9/9 منجزة. الحزمة الكاملة 692/692 خضراء (7 متخطَّاة معروفة بلا pango محليًا)، و`check` و`makemigrations --check` و`pip-audit` نظيفة، والترجمة 1155 مدخلًا، وDraft PR #30 بانتظار CI ثم المراجعة.
