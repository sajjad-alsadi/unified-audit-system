# خطة: وحدة `periodic-review` — سجل الأعمال الرقابية الدورية (M5)

- **المصدر:** قرار PRD §3.1 و§15.1 (M5)، والمواصفة المعتمدة [docs/specs/periodic-review.md](../docs/specs/periodic-review.md) — القرارات ق1–ق6 أُغلقت بموافقة المالك (2026-12-06).
- **المرجع:** AGENTS.md §2 (التشغيل والاختبار)، §3 (سير العمل)، §5 (الضوابط الرقابية)؛ CONTRIBUTING.md (الفروع والـPRs).
- **الفرع:** `vibe/periodic-review-spec-4aa5eb` ثم **Draft PR** (#30) إلى `main`.
- **اللغة:** التعديلات والـcommits والـPR بالعربية.

## نطاق التنفيذ (وفق المواصفة المعتمدة)

1. **تطبيق `apps/periodic_review`**: نموذج `PeriodicReview` بحقول المواصفة §2.1، وقائمة أنواع §3.3 الثابتة (عشرة)، ونتائج القرار الثلاث، وقاعدة «الربط بملاحظة عند المخالفة فقط» (تحقق نموذج + CheckConstraint قاعدي)، وترحيل.
2. **الصلاحيات**: إضافة `periodic_review.write` إلى `seed_roles.py` ومنحها لـ`supervisor` و`auditor` (و`head` يملك الكل)؛ العرض لمن يملك `dashboard.view`.
3. **الشاشات**: قائمة `/periodic-review/` مع تصفية (النوع، الشعبة، المدقق، النتيجة، مدى التاريخ) وترقيم، ونموذج إضافة وتعديل مع حقل ربط الملاحظة، ورابط في شريط التنقل.
4. **سجل التدقيق**: أحداث `periodic_review_created` و`periodic_review_updated` و`periodic_review_finding_linked` و`periodic_review_finding_unlinked` داخل نفس `transaction.atomic`.
5. **i18n**: إلحاق الترجمات الإنجليزية إضافات-فقط ثم الترجمة عبر `scripts/po_tools.py compile`، واختبار المسارين `ar`/`en`.
6. **الاختبارات**: `tests/test_periodic_review.py` — القواعد النموذجية، والصلاحيات حسب الدور (auditee/sysadmin/viewer)، والأحداث الأربعة، والتصفية، والمساران اللغويان.
7. **التوثيق**: `CHANGELOG.md` و`docs/specs/README.md` (حالة الوحدة 14) و`README.md` (عدد الاختبارات)، وإقفال خطة وقائمة التنفيذ.

## خارج النطاق (قرار ق6)

- لوحات المؤشرات والتقارير والتصدّر من بيانات السجل — مهمة منفصلة عند طلب المالك.

## التحقق (DoD — AGENTS.md §4)

- `python manage.py check` و`makemigrations --check --dry-run` نظيفان.
- الحزمة الكاملة `DEBUG=1 SECRET_KEY=test python manage.py test tests` خضراء بالكامل.
- `pip-audit -r requirements.txt` نظيف.
- تدقيق الـdiff النهائي: لا أسرار، لا ملفات غير مرتبطة.

---

**حالة الإقفال (2026-12-06):** نُفِّذت الخطة كاملة على فرع `vibe/periodic-review-spec-4aa5eb` ضمن PR #30 — الحزمة الكاملة 692/692 خضراء محليًا. خارج النطاق الموثَّق (ق6): لوحات المؤشرات والتقارير من بيانات السجل — مهمة منفصلة عند طلب المالك.
