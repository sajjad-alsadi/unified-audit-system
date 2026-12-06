# فهرس الوثائق

هذا المجلد يجمع وثائق المشروع كلها. الوثيقة الحاكمة على كل شيء هي PRD؛ أي تعارض بين فهم الوكيل أو الكود وبينها: **الوثيقة تسبق**.

## الوثائق

| الوثيقة | الوصف |
|---|---|
| [`PRD-unified-audit-system-v0.6.md`](PRD-unified-audit-system-v0.6.md) | **الوثيقة الحاكمة** — وثيقة متطلبات المنتج v0.6 المعتمدة: النطاق، الوحدات، الأمن، الأدوار، الامتثال، وسجل قرارات المالك (16.2) |
| [`deployment.md`](deployment.md) | النشر والتشغيل: البيئة، Docker Compose، المتغيرات، الإعدادات الأولية، والنسخ الاحتياطي |

## مواصفات الوحدات (`specs/`)

مواصفة لكل وحدة من خريطة الوحدات في PRD 4.1، تُكتب قبل بناء الوحدة وفق النمط المعتمد في [`specs/README.md`](specs/README.md):

| المواصفة | الحالة |
|---|---|
| [`specs/identity-access.md`](specs/identity-access.md) | v1.1 معتمدة (منفَّذة في المرحلة M0) |
| [`specs/audit-universe.md`](specs/audit-universe.md) | v1.1 معتمدة (منفَّذة في المرحلة M1 — PR #17) |
| [`specs/annual-plan.md`](specs/annual-plan.md) | v1.1 معتمدة (منفَّذة في المرحلة M1 — PR #18) |
| [`specs/engagements.md`](specs/engagements.md) | v1.1 معتمدة (منفَّذة في المرحلة M1 — PR #19) |
| [`specs/tasks.md`](specs/tasks.md) | v1.1 معتمدة (منفَّذة في المرحلة M1 — PR #20) |
| [`specs/workpapers-evidence.md`](specs/workpapers-evidence.md) | v1.0 معتمدة (منفَّذة في المرحلة M2 — PR #21) |
| [`specs/findings-recommendations.md`](specs/findings-recommendations.md) | v1.0 معتمدة (منفَذة في المرحلة M2 — PR #24) |
| [`specs/auditee-response.md`](specs/auditee-response.md) | v1.0 معتمدة (منفَذَّة في المرحلة M3 — PR #25) |

## قواعد الإضافة

- مواصفات الوحدات الجديدة تُضاف في `docs/specs/<module-id>.md` وفق النمط الموجود (CONTRIBUTING).
- قرارات البنية الجوهرية تُوثَّق لاحقاً كـ ADR في `docs/adr/NNNN-<عنوان>.md` (CONTRIBUTING).
- أي تعديل على PRD يمر بمراجعة المالك ويُسجَّل في قسم سجل التعديلات ضمن الوثيقة وفي `CHANGELOG.md`.
