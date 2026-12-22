# DESIGN.md — نظام التدقيق الموحّد

> وصف للنظام البصري **كما هو في الكود اليوم**، مستخلص من `static/css/tokens.css` و`app.css` و`templates/base.html` و`templates/components/` و`apps/core/templatetags/ui.py`.
> المرجع المعتمد للقرارات: `PRODUCT.md` ثم `docs/design-system.md` ثم PRD القسم 10. هذا الملف لا يغيّر قراراً؛ إن اختلف عن الكود فالكود هو الحقيقة ويُصحَّح هذا الملف.

## 1. الطبقات (ترتيب التحميل)

| الطبقة | الملف | الدور |
|---|---|---|
| 1 | `static/vendor/basecoat/basecoat.css` | مكونات Basecoat 1.3.0 (نمط shadcn): `.btn` `.card` `.badge` `.input` `.select` `.table` `.alert` |
| 2 | `static/css/tokens.css` | **المصدر الوحيد** للألوان والخط والأبعاد، ويربط متغيرات Basecoat بالهوية |
| 3 | `static/css/app.css` | الهيكل والمكونات الخاصة بالتطبيق (`uas-*`) + طبقة توافق قديمة في آخره |

## 2. الألوان

**الهوية** (PRD 10.3)

| المتغير | القيمة | الاستخدام الفعلي في الكود |
|---|---|---|
| `--color-primary` | `#127d8e` | زر رئيسي، عنصر القائمة النشط، حلقة التركيز، تعبئة شريط التقدم |
| `--color-primary-strong` | `#0e6573` | عناوين `h1`، قيم المؤشرات، الروابط (تباين 6.71) |
| `--color-accent` | `#5bc2d1` | حدود بطاقات Kanban، حد التنبيه المعلوماتي. لا نص عليه |
| `--color-on-accent` | `#0b3b44` | النص فوق اللون الثانوي |
| `--color-tint` | `#e8f6f8` | تمرير الصفوف والقائمة، خلفية لوحة الدخول، أعمدة Kanban، مرشحات |
| `--color-text` | `#1f2933` | النص الأساسي |
| `--color-surface` | `#ffffff` | الخلفية العامة والبطاقات |

**الحالات**: `--color-danger #b3261e` / `-bg #fdecea` · `--color-success #2e7d32` / `-bg #edf7ed` · `--color-warning #8a5a00` / `-bg #fff6e0`. المعلومات تستعمل `accent` + `tint`.

**درجات الخطر** (PRD 4.2.2، تُستعمل عبر `{% risk_badge %}` فقط): حرج `#EE0000` (نص أبيض) · عالي `#FFC000` · متوسط `#FFFF00` · منخفض `#92D050` · منخفض جداً `#00B050` (نص `#1f2933` على الأربع الأخيرة). اسم الدرجة نص داخل الشارة دائماً.

**ربط Basecoat**: `--primary`، `--primary-foreground #ffffff`، `--accent` ← tint، `--accent-foreground` ← primary-strong، `--ring` ← الـ primary بشفافية (.30 فاتح / .35 داكن)، `--destructive` ← danger، `--background/--card/--foreground`.

**الوضع الداكن** (تعديل PRD 0.7): كتلة `[data-theme="dark"]` في `tokens.css` تُعرّف قيمًا جديدة بأسماء `--dark-*` (مثل `--dark-bg #0d161b`، `--dark-card #17282f`، `--dark-text #dce7eb`) ثم تُعيد ربط `--color-*` ومتغيرات Basecoat (`--background`، `--card`، `--primary`…) إليها عبر `var()` — دون تعديل أي قيمة فاتحة. قيم الوضع الفاتح ودرجات الخطورة ثابتة على قيم PRD. التفعيل: زر `#theme-toggle` في `base.html` عبر `app.js`، مع حفظ الاختيار في `localStorage` (`uas-theme`) وسكربت ما قبل الرسم في `<head>` (ومع `base_auth.html`) يمنع الوميض ويرجع إلى `prefers-color-scheme`.

## 3. الخط والنص

- العائلة: `Tajawal` (400/500/700، WOFF2 محلي، مقسّم بـ `unicode-range` إلى عربي ولاتيني) ثم Tahoma ثم Arial.
- الأساس: `16px` / `line-height 1.6`. العناوين `700` و`line-height 1.3`.
- عنوان الصفحة `.uas-head h1`: `1.6rem`، لون `primary-strong`. قيمة المؤشر: `2rem/700`. النص الثانوي: `.9rem` بلون `--muted-foreground`. الشارات: `.8rem/700`.
- الروابط: `primary-strong`؛ `.linklike` للأزرار بشكل رابط (خارج صفوف الجداول).
- **ترتيب الأزرار:** رئيسي واحد في الشاشة وأولاً، ثم `outline`، ثم «المزيد» (`.uas-menu`)، والهدّام آخراً. أزرار الصفوف في `.uas-rowactions`.

## 4. الهيكل والتخطيط

- **المسافات:** سلّم ملزم `--space-1…9` في `tokens.css` (وحدة أساس 0.25rem) — القواعد التفصيلية وقيم الترحيل في [`docs/spacing-system.md`](docs/spacing-system.md). الفصل بين كتل الصفحة عبر `gap` شبكة `.uas-main` فقط.
- **العناصر المخفية:** كل `htmx-indicator` (دوّّارة/هيكل عظمي) يُخفى بـ `display:none` ولا يحتسب مساحة عند السكون — إخفاء بـ `opacity:0` وحده ممنوع (كان سبب «الفراغ الأبيض» بين الفلاتر والنتائج).
- **زر التصدير:** «تصدير XLSX/Excel» في القوائم أعلى منطقة النتائج مدفوعاً إلى أعلى اليسار بالصنف `.uas-end{margin-inline-start:auto}` (ينعكس تلقائياً في LTR).
- **الصدفة** `.uas-shell`: شبكة عمودين، شريط جانبي `15.5rem` + محتوى. يُطوى إلى `4.5rem` (`.is-mini`) وتُحفظ الحالة في `localStorage` (`uas-nav`) عبر `app.js`. الشريط في اليمين في RTL بحكم `border-inline-end`.
- **الشريط الجانبي** `.uas-nav`: `sticky` بطول الشاشة، شعار كامل (`9.5rem`) يتحول إلى الأيقونة (`2.25rem`) عند الطي، روابط بأيقونات Lucide من sprite (`_icons.html`، مسارات رسمية v0.548.0) تُستهلك عبر `components/icon.html`، `aria-current="page"` للصفحة النشطة. الروابط تُعرض بحسب الصلاحية (`has_permission`)، والعرض ليس ضابطاً أمنياً.
- **المحتوى** `.uas-main`: `padding 1.5rem`، `max-width 78rem`، شبكة بفجوة `1.25rem`.
- **نقطة التحول الوحيدة** `max-width: 900px`: الشريط يصبح صفاً أفقياً قابلاً للتمرير، وتختفي لوحة الدخول الجانبية.
- **صفحات ما قبل الدخول**: `.uas-auth` عمودان (نموذج + لوحة متدرجة بعنوان وكلمة مميزة بلون `accent` والشعار المجسّم `.uas-auth__mark` ظلاً خلف النص وقائمة مزايا `.uas-auth__feats` بأيقونات؛ بلا شعار نصي داخل اللوحة)؛ `--single` للصفحات الفردية (صندوق `26rem`)؛ التذييل `.uas-auth__foot` داخل عمود النموذج تحت البطاقة (سطر الحقوق بالشركة الكاملة + رابط `alsaqi.iq`، وصفّ `.uas-auth__meta` يضم شارة «محدود التداول» وزر «إصدار النظام v» مع نافذة تفسير semver `.uas-auth__vpop`)، وحقول الدخول بأيقونات `.uas-icwrap` وملاحظة TOTP `.uas-auth__secnote`، والصفحة عمود flex بجسم `body:has(>main.uas-auth)`.
- **الحركة**: ظهور المحتوى فقط (`opacity .5→1` خلال `.2s`) وبشرط `prefers-reduced-motion: no-preference`.

## 5. المكونات

| المكوّن | الملف / الصنف | ملاحظات |
|---|---|---|
| رأس الصفحة | `components/page_header.html` | `h1` + عنوان فرعي + زر رئيسي اختياري (`data-variant="primary"`) |
| بطاقة مؤشر | `components/kpi_card.html` · `.uas-kpi` | تسمية، قيمة `2rem`، شريط تقدم `<progress>` بسُمك `.45rem`، `tone="danger"` يلوّن القيمة |
| تنبيه | `components/alert.html` · `.alert-{info,success,warning,error}` | حد + خلفية + نص من نفس عائلة الحالة |
| أيقونة | `components/_icons.html` + `components/icon.html` · `.uas-icon` | sprite Lucide (ISC، `static/vendor/lucide/LICENSE-lucide.md`)؛ الاستهلاك: `{% include "components/icon.html" with name="bell" %}`، و`flip="1"` للأيقونات الاتجاهية التي تنعكس في RTL (بصري.10.1)؛ لا يُكتب `<use href="#i-">` يدويًا — حارس `tests/test_icons.py` |
| حالة فارغة | `components/empty_state.html` · `.uas-empty` | أيقونة الشعار + نص مترجم، توسيط، `padding 2.5rem`؛ `variant="filtered"` + `clear_url` لـ«لا نتائج للفلترة» وحركة دخول |
| درجة الخطر | `{% risk_badge %}` · `.uas-risk--*` | شارة `border-radius:.35rem` ([ق])، `.8rem/700` |
| شارة حالة | `{% status_badge %}` · `.badge[data-variant]` | `primary` للنشط/المعتمد، `outline` للمنتظر/المرسل، `secondary` للمسودة/المغلق، `destructive` للمرفوض/المعاد |
| جدول | `.card > .uas-tablewrap > table.table` | تمرير أفقي، تمييز الصف عند المرور بـ `tint`، `th` بمحاذاة `start` |
| مرشحات | `.uas-filters` | صف مرن، حقل `12–18rem` |
| أزرار | `.btn[data-variant][data-size]` | `primary` · `secondary` · `outline` · `destructive` · `ghost` · `sm`؛ الاستدارة `--radius-sm`، وداخل `uas-actions`/`uas-tabs`/`uas-filters` يُعرض `.btn` بلا variant كـ outline هادئ والتبويب النشط عبر `aria-current` |
| حقول | `.field` + `.label` + `.input`/`.select` | |
| رابط التخطي | `.uas-skip` | يظهر عند التركيز فقط |
| مؤشر تحميل | `components/spinner.html` · `.uas-spinner` | حلقة دوّارة `currentColor`، `role="status"`، `htmx=1` يضيف `htmx-indicator` للإخفاء التلقائي |
| تنبيه لحظي | `components/toast.html` · `.uas-toast` | ثابت أسفل منتصف الشاشة، `aria-live="polite"`، يُنسخ نصه إلى المنطقة الحية `#uas-live` وله زر إغلاق، وغير الخطأ يختفي بعد 8 ثوانٍ ويتوقف العدّ أثناء مرور المؤشر أو التركيز عليه عبر `app.js` (`data-toast`)، `variant` كألوان alert |
| مُدخل الرمز المربّعات | `.uas-otp` + `.uas-otp__box` | 6 مربعات `data-otp-box` داخل حاوية `dir="ltr"` تحمل `data-otp` و`hidden` (يفعّلها `app.js`)، حقل `name="code"` خفي تُزامَن إليه القيمة المُدمجة، تقدّم تلقائي ولصق وأسهم وBackspace، وبديل `<noscript>` بحقل واحد |
| ترقيم الصفحات | `components/pager.html` · `.uas-pager` | `page_obj` + `qs` اختياري لسلسلة الاستعلام، روابط سابق/تالي وحالة «الصفحة x / y» |
| تبديل المظهر | زر `#theme-toggle` · `.uas-topbar__btn` + `.uas-theme__icon` | في الشريط العلوي بعد مبدّل اللغة ولوحة الأوامر؛ أيقونات `i-moon`/`i-sun`/`i-monitor` من sprite تبقى ظاهرة على الهاتف؛ ثلاثي الحالة فاتح/داكن/تلقائي (`data-label-light/dark/auto`) بتلاشٍ واحد للصفحة 200ms (View Transition، وفوري حيث لا يُدعم) |
| مؤشر تقدم HTMX | `.uas-progress` في `base.html` | شريط علوي رفيع يظهر بعد 150ms باتجاه RTL (`htmx:beforeRequest/afterRequest`) |
| هيكل عظمي | `components/skeleton.html` · `.uas-skeleton` | variants `table/cards/chart` بأبعاد مطابقة، يظهر بعد 300ms، لمعان RTL، `aria-busy` على الحاوية، فشل ← رسالة + إعادة محاولة |
| ستيبر المراحل | `.uas-stepper` | مراحل ورقة العمل (draft/submitted/reviewed) |
| عدّاد المهلة | `.uas-deadline` | عدّاد مرئي لمهلة رد العميل؛ الحساب الخادمي هو المرجع |
| الضغط المطوّل | `data-hold-confirm` · `.uas-hold` | 1200ms بتعبئة تقدّمية، إلغاء برفع المؤشر/Esc، بديل Enter/Space، `aria-live`؛ النقرة بلا مؤشر (قارئ الشاشة/التحكم الصوتي) تفتح `#uas-confirm` برسالة `data-hold-confirm` |
| نافذة التأكيد | `components/confirm.html` · `.uas-confirm` | رأس وتذييل ثابتان ومتن يتمرّر، توسيط كامل `position:fixed;inset:0;margin:auto` (أسفل الشاشة على الجوال)، `max-width:30rem`، حاجب 50% + `blur(6px)` |
| الجسيمات | وحدة `celebrate()` في `app.js` | 12 جسيماً بألوان الهوية، ≤900ms، لحظات إنجاز فقط، تعطيل ب`uas-particles=off` أو reduced-motion |
| الشريط العائم الجماعي | `.uas-toolbar[data-bulk-toolbar]` | أسفل منتصف الشاشة على `--z-toolbar`، عدّاد `aria-live`، رقاقات `.uas-chip` متراكبة، Esc، هامش سفلي `uas-has-toolbar`؛ الصلاحيات والتحقق الخادمي في `tasks:task_bulk_start/assign` |
| الارتداد المرن | `.uas-elastic` + `overscroll-behavior:contain` | اللوحات الطويلة والنوافذ على اللمس فقط |
| سحب الصفوف | `tr[data-swipe]` | وضع البطاقات اللمسي (≤640px)، عتبة 64px، RTL معكوس، يفتح رابط الصف |
| تنقّل الجوال | `@media(max-width:640px)` | الشريط يصبح شريط سفلي ثابتًا مع `safe-area-inset-bottom` وتحشية للمحتوى والتذييل |

**التركيز**: `:focus-visible { outline: 2px solid primary !important; outline-offset: 2px }` عام يغلب `outline-style:none` في Basecoat (تباين 4.83:1، WCAG 1.4.11)؛ حلقة `--ring` الشفافة زخرفة إضافية لا المؤشر الوحيد.
**الاستدارة**: `--radius .5rem`، والبطاقات القديمة `radius + .25rem`.

## 6. الأيقونات والشعار

- أيقونات خطية (stroke) بسُمك `1.8` وأطراف مستديرة، `1.1rem`، تأخذ `currentColor`، من sprite داخل الصفحة (لا ملفات خارجية).
- الشعار: `logo-full.png` (أفقي، PNG شفاف منذ 2026-12-07؛ نسخة واحدة تستعملها `base.html` و`base_auth.html`) و`logo-icon.png` و`favicon.png` (انظر `docs/design-system.md` §7).
- استثناء معتمد (2026-12-07): أيقونة اللوحة في `base_auth.html` تُعرض بيضاء عبر `filter: brightness(0) invert(1)` بقرار المالك حتى توفير `logo-icon-white.png` الرسمي؛ لا يُنسخ النمط إلى مواضع أخرى.

## 7. التفاعل (HTMX)

الاستجابات الجزئية تُرسم بالمكونات نفسها. رمز CSRF في `hx-headers` على `<body>`. كل طلب يمر بفحص الصلاحيات ويُسجَّل في سجل التدقيق.

## 8. فجوات ملحوظة (للتقرير لا للإصلاح التلقائي)

1. ~~**`--muted-foreground` و`--border` و`--input` غير معرّفة في `tokens.css`**~~ (سُدّت: معرّفة في `tokens.css` منذ 2026-12-06، و`--input` صار `#7b8794` بتباين 3:1): تُستعمل في `app.css` (النص الثانوي، حدود الشريط والبطاقات) وتأتي من قيم Basecoat الافتراضية المحايدة (`oklch` رمادي). هذا يخالف قاعدة «الألوان من tokens.css فقط» ويترك رمادياً غير مشتق من الهوية. الحل المقترح: تعريفهما في `tokens.css` بدرجات مشتقة من `--color-text` مع فحص التباين. (سُدّت 2026-12-06: عُرِّفت الثلاثة في `tokens.css` بقيم مشتقة من الهوية — `--muted-foreground #52606d`، `--border #cbd2d9`، `--input #cbd2d9`)
2. **تباين النص الثانوي غير موثّق**: لا قيمة معتمدة لـ `--muted-foreground` ولا حساب AA له. (سُدّت 2026-12-06: تباين 6.46:1 على الأبيض و 5.83:1 على tint — AA)
3. **`--color-warning #8a5a00`** نص بني كهرماني على `#fff6e0`؛ يلزم قياس تباينه (PRD 10.3 يطلب فحص ألوان الحالات). (سُدّت 2026-12-06: قياس التباين = 5.51:1 — AA، دون تغيير القيمة)
4. **درجة «متوسط» `#FFFF00` وشارة «عالي» `#FFC000`**: ألوان مفروضة من نموذج التقرير وتبدو صارخة بجانب هوية هادئة؛ القرار معتمد، لكن ينبغي حصرها في الشارة دون استعمال آخر (لا نقاط ولا أيقونات ولا خلفيات).
5. **نقطة تحول واحدة (900px)**: لا تصميم خاص لللوح (F3 يطلب سطح المكتب أولاً ثم اللوح)؛ الجداول العريضة تعتمد على التمرير الأفقي فقط. (سُدّت 2026-12-06: Kanban عمودان/عمود، جداول ثابتة الرأس والعمود الأول، و`uas-kpis` تكيفية أصلًا عبر auto-fit)
6. **طبقة التوافق القديمة** (آخر `app.css`): تعرّف `.auth-card` و`.cards` و`.kanban` و`.filters` و`.alert-*` و`.btn-danger` و`dl` العام وغيرها؛ تُحذف مع ترحيل كل قالب، ومخالفاتها محدّدة بـ `tests/design_baseline.json`. (تقدّم 2026-12-06: آخر قالبَي `.filters` هُجِّرا إلى `{% filters %}` وحُذفت قاعدتها — ثم 2026-12-07: 10 قوالب حسابات هُجِّرت من `.auth-card` إلى `card uas-narrow`، وقالبا التفاصيل إلى `uas-dl`، وحُذفت قواعد `.auth-card` و`.cards` و`.btn-danger` و`dl` العامة — لم يتبقّ من الطبقة سوى ما هو معرّف ومستخدم)
7. **Kanban** (`.kanban`) لا يتكيف: خمسة أعمدة ثابتة `minmax(11rem,1fr)` بلا سلوك في العرض الضيق. (سُدّت 2026-12-06: عمودان ≤900px وعمود واحد ≤640px في `app.css`)
8. ~~لا وضع داكن~~ (سُدّت): تعديل PRD 0.7 (2026-12-06) قبل الوضع الداكن عبر `data-theme="dark"` وقيم `--dark-*` في `tokens.css`؛ درجات الخطورة وقيم الفاتح بقيت ثابتة.

## 9. الحركة الموحدة للتفاعلات الدقيقة

- المدد والمنحنيات: `--motion-fast/base/slow/max` (150/200/300/400ms) و`--ease-out/in/spring` في `tokens.css` — لا مدد صلبة في المكونات.
- سلّم الطبقات: `--z-topbar 20 → --z-skip 70` — لا z-index خارج السلّم.
- كل حركة `transform`/`opacity` فقط، ومحوَّطة بـ`prefers-reduced-motion` (CSS) أو `reduceMotion` (JS).
- المرجع الكامل للتفاعلات الأحد عشر ودليل تعطيل كل منها وخطة التراجع: [`docs/microinteractions.md`](docs/microinteractions.md).

## 10. قواعد الإضافة

1. أضف القيمة إلى `tokens.css` أولاً (و`EXPECTED_TOKENS` في الاختبار إن كانت من PRD) ثم `docs/design-system.md`.
2. أضف المكوّن في `templates/components/` أو وسماً في `ui.py`، واعرضه في `templates/core/design_gallery.html` (`/design/`).
3. لا `style=` ولا hex ولا صنف غير معرّف ولا مورد خارجي ولا نص عربي خارج `{% translate %}`.
4. اختبر `ar` و`en` معاً، والتخطيط RTL/LTR بالخصائص المنطقية.
5. شغّل `python manage.py test tests.test_design_system`، ولا ترفع الحد في `design_baseline.json` لتبرير مخالفة جديدة.
