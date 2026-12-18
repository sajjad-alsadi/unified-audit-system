# قائمة تنفيذ P3 — `ui-shell` + `ui-interaction`

> مرتبطة بـ`tasks/plan-ui-shell-interaction.md`. **لا بند يبدأ قبل اعتماد المالك للخطة وقراراتها الثمانية (§6).**

- [x] **P3-أ الصدفة**
  - [x] أحمر/أخضر: اختبار توصيفي يلتقط عناصر القائمة لكل دور من الأدوار الستة قبل الاستبدال
  - [x] `apps/core/navigation.py` + معالج سياق + استبدال أسطر `base.html` و`nav_label`
  - [x] إزالة تكرار الجرس، أيقونات فريدة، `aria-current` للإدارة
  - [x] مجموعات قابلة للطي بعدّاد (تفضيل عرض فقط)
  - [x] شريط الجوال «4 + المزيد» (ورقة سفلية) وأهداف لمس ≥44px
  - [ ] ratchet `nav_hardcoded_link`؛ المصفوفة بلا زيادة؛ لقطات؛ PR + Codex
- [x] **P3-ب التعزيز الآمن**
  - [x] سجل `UAS.init` (إعادة هيكلة بلا تغيير سلوك، الرحلات القائمة شاهد)
  - [x] نقل السكربت المضمَّن في `admin_access_requests` إلى `app.js`
  - [x] `hx-boost` + `historyCacheSize=0` + `refreshOnHistoryMiss` + `allowEval=false` + `selfRequestsOnly=true`
  - [x] استثناءات التعزيز + ratchet `download_link_boosted`
  - [x] اعتراض `htmx:confirm` لحارس البيانات؛ عودة لتنقل كامل عند 4xx/5xx
  - [x] a11y: العنوان، `aria-live`، التركيز، `aria-current`
  - [x] رحلات J-G…J-K (16 اختباراً)
  - [ ] الحزمة والمصفوفة؛ لقطات؛ PR + Codex
- [x] (الكود والاختبارات؛ الحزمة والـPR قيد التنفيذ) **P3-ج لوحة الأوامر** (`Ctrl/⌘+K`، `/`، `?`)؛ اختبار القائمة=اللوحة لكل دور؛ لوحة المفاتيح؛ PR + Codex
- [x] **P3-د التصفية الحية** 300ms على `{% filters %}`؛ PR + Codex
- [ ] **الإغلاق:** `design-system.md` + `CHANGELOG` + الحزمة كاملة + المصفوفة + لقطات + توقيع المالك
