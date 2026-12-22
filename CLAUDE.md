# CLAUDE.md

@AGENTS.md

> `AGENTS.md` هو المصدر الحاكم لقواعد العمل (يُستورَد أعلاه). هذا الملف لا يكرر قواعده.

## أوامر العمل

```bash
export DEBUG=1 SECRET_KEY=test
python manage.py check
python manage.py test tests                  # الحزمة كاملة؛ للتسريع: tests.<module>
python manage.py makemigrations --check --dry-run
python scripts/po_tools.py compile locale/en/LC_MESSAGES/django.po   # بعد تعديل ملف .po
```

الأوامر الأخرى (التشغيل المحلي، النشر): [`docs/deployment.md`](docs/deployment.md).

## تذكير سريع

- **الوثيقة الحاكمة:** [`docs/PRD-unified-audit-system-v0.7.md`](docs/PRD-unified-audit-system-v0.7.md) — اقرأ القسم المتعلق بمهمتك واذكر رقم البند (مثل س4.2، B11، D5).
- **التصميم:** [`design-system/README.md`](design-system/README.md) يحكم كل واجهة؛ ابدأ من أقرب شاشة في `design-system/screens/`.
- **التقنية** معتمدة نهائياً: Django + PostgreSQL + HTMX. لا اقتراح بدائل.
- **اللغة:** الرد والوثائق والـcommits بالعربية؛ معرّفات الكود بالإنكليزية.
- **الفرع:** `vibe/<slug-قصير>-<suffix>` (كما في CONTRIBUTING) ثم Draft PR؛ لا دفع مباشر إلى `main`.
- **المهارات:** `.vibe/skills/` — تُفعَّل بحسب مرحلة المهمة (AGENTS.md §3)، ولا تُفعَّل للمهام الصغيرة (تصحيح نص أو ترجمة).
- **التناقض:** إن تعارض الكود مع AGENTS.md أو PRD فتوقف وأبلغ باسم البند؛ لا تعدّل أحدهما صامتاً.
- **الإصدار:** كل تغيير يصل إلى المنتَج يرفع `APP_VERSION` ويضيف قسماً في `CHANGELOG.md` ([`docs/release-policy.md`](docs/release-policy.md))؛ `python scripts/release_policy.py check` و`bump-check --base origin/main`.
- **قبل اعتبار المهمة منجزة:** قائمة تعريف الإنجاز (AGENTS.md §4) بنداً بنداً، مع دليل تحقق.
