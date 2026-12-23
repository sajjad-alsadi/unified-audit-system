# فهرس الوثائق

هذا المجلد يجمع وثائق المشروع كلها. الوثيقة الحاكمة على كل شيء هي PRD؛ أي تعارض بين فهم الوكيل أو الكود وبينها: **الوثيقة تسبق**.

## الوثائق

| الوثيقة | الوصف |
|---|---|
| [`PRD-unified-audit-system-v0.7.md`](PRD-unified-audit-system-v0.7.md) | **الوثيقة الحاكمة** — ملف PRD المعتمد، وسجل تعديلاته الداخلي حتى v0.10: النطاق، الوحدات، الأمن، الأدوار، الامتثال، وسجل قرارات المالك (16.2) |
| [`../design-system/README.md`](../design-system/README.md) | **الوثيقة الحاكمة لتصميم الواجهة** (بعد PRD 5 و10): المبادئ، والمكونات بمعايناتها، ولقطات الشاشات |
| [`design-system.md`](design-system.md) | دليل تنفيذ التصميم في القوالب والحواجز الآلية |
| [`spacing-system.md`](spacing-system.md) · [`microinteractions.md`](microinteractions.md) | المسافات والتفاعلات الدقيقة |
| [`deployment.md`](deployment.md) | النشر والتشغيل: البيئة، Docker Compose، المتغيرات، الإعدادات الأولية، والنسخ الاحتياطي |

## مواصفات الوحدات (`specs/`)

مواصفة لكل وحدة من خريطة الوحدات في PRD 4.1، تُكتب قبل بناء الوحدة وفق النمط المعتمد في [`specs/README.md`](specs/README.md). القائمة الكاملة والحالة الحالية في ذلك الفهرس:

| المواصفة | الحالة |
|---|---|
| [`specs/identity-access.md`](specs/identity-access.md) | v1.1 معتمدة ومنفَّذة |
| [`specs/system-audit-log.md`](specs/system-audit-log.md) | v1.0 منفَّذة |
| [`specs/settings-i18n.md`](specs/settings-i18n.md) | v1.0 منفَّذة |
| [`specs/audit-universe.md`](specs/audit-universe.md) | v1.1 معتمدة ومنفَّذة |
| [`specs/annual-plan.md`](specs/annual-plan.md) | v1.1 معتمدة ومنفَّذة |
| [`specs/engagements.md`](specs/engagements.md) | v1.1 معتمدة ومنفَّذة |
| [`specs/tasks.md`](specs/tasks.md) | v1.1 معتمدة ومنفَّذة |
| [`specs/workpapers-evidence.md`](specs/workpapers-evidence.md) | v1.0 معتمدة ومنفَّذة |
| [`specs/findings-recommendations.md`](specs/findings-recommendations.md) | v1.0 معتمدة ومنفَّذة مع إضافات v1.1 |
| [`specs/auditee-response.md`](specs/auditee-response.md) | v1.0 معتمدة ومنفَّذة |
| [`specs/followup.md`](specs/followup.md) | v1.0 معتمدة ومنفَّذة |
| [`specs/notifications.md`](specs/notifications.md) | v1.0 معتمدة ومنفَّذة مع توسعة v1.1 |
| [`specs/reporting.md`](specs/reporting.md) | v1.1 معتمدة ومنفَّذة مع إضافات v1.2/v1.3 |
| [`specs/periodic-review.md`](specs/periodic-review.md) | v1.1 معتمدة ومنفَّذة |
| [`specs/periodic-review-advances.md`](specs/periodic-review-advances.md) | امتداد معتمد للسلف والقيود والمعاملات المالية |
| [`specs/ops.md`](specs/ops.md) | v1.0 منفَّذة مع إضافة v1.1 |
| [`specs/retention.md`](specs/retention.md) | v1.0 منفَّذة مع إضافة v1.1 |
| [`specs/rcm.md`](specs/rcm.md) | v1.0 منفَّذة |
| [`specs/sampling.md`](specs/sampling.md) | v1.0 منفَّذة |
| [`specs/txn-analysis.md`](specs/txn-analysis.md) | v1.0 منفَّذة |

## قواعد الإضافة

- مواصفات الوحدات الجديدة تُضاف في `docs/specs/<module-id>.md` وفق النمط الموجود (CONTRIBUTING).
- قرارات البنية الجوهرية تُوثَّق لاحقاً كـ ADR في `docs/adr/NNNN-<عنوان>.md` (CONTRIBUTING).
- أي تعديل على PRD يمر بمراجعة المالك ويُسجَّل في قسم سجل التعديلات ضمن الوثيقة وفي `CHANGELOG.md`.
