# قائمة التنفيذ: tech-debt-report

> الخطة: [plan-tech-debt-report.md](plan-tech-debt-report.md) — لا يبدأ أي بند قبل موافقة المالك (AGENTS.md §3).

## البنود الحمراء

- [x] **1.** إضافة `!.env.example` إلى `.gitignore` ثم إنشاء `.env.example` بقيم placeholder لكل متغيرات `config/settings.py` و`FIRST_ADMIN_*`.
- [x] **2.** قسم «الترخيص والاستخدام» في `README.md` (جميع الحقوق محفوظة — محدود التداول) دون ملف LICENSE.
- [x] **3.** job `tests-postgres` في `.github/workflows/tests.yml` بخدمة `postgres:16-alpine` يُشغّل نفس الخطوات بـ`POSTGRES_*`.

## بنود منخفضة المخاطر

- [x] **4.** حذف `static/css/base.css` (ميت، موثّق في workpapers/plan.md:46).
- [x] **5.** إزالة خدمة `worker` من `docker-compose.yml` وتحديث `docs/deployment.md:101,109` و`README.md:19`.

## التحقق والتسليم

- [x] **6.** التحقق: `check` + `makemigrations --check` + الحزمة الكاملة على SQLite (547/547 خضراء) + حارس التصميم ضمن الحزمة.
- [x] **7.** commit عربي واحد لكل وحدة متماسكة على فرع `vibe/tech-debt-report-e8b5b5` ثم Draft PR — CI أخضر (tests + tests-postgres) بعد إصلاح خلل كامن كشفه job PostgreSQL في ترحيل auditlog/0002.

## خارج النطاق (بحاجة قرار مالك)

- نقل/أرشفة مجلدات الخطط (تعارض اصطلاح AGENTS.md §3).
- coverage.py كاعتمادية جديدة (مهارة security-and-hardening إلزامية).
- lint/mypy (قرار موثّق بالرفض).
