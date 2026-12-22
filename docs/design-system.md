# نظام التصميم والهوية البصرية (Design System)

**المرجعية:** PRD القسم 5 (واجهة قوالب Django + HTMX) والقسم 10 (الهوية البصرية). هذا الملف يطبّقهما ولا يغيّرهما. أي انحراف يستلزم قراراً معتمداً في سجل تعديلات PRD.

> **قاعدة واحدة:** لا تكتب تنسيقاً جديداً. استخدم المكوّن أو الصنف الموجود. إن لم يوجد ما يكفي فأضفه هنا وفي `tokens.css` أو `app.css` **أولاً**، ثم استخدمه.

## 1. الأسس

| البند | القرار | المصدر |
|---|---|---|
| الإطار | Django templates + HTMX + [Basecoat UI](https://basecoatui.com) 1.3.0 (CSS محلي، MIT، نمط shadcn بلا React) | PRD 5.3 |
| الألوان والخط | `static/css/tokens.css` هو المصدر الوحيد. لا hex خارجه | PRD 10.2 |
| الخط | Tajawal 400/500/700 مستضاف محلياً (WOFF2) ثم Tahoma | PRD 10 |
| الوضع | فاتح + داكن عبر `data-theme="dark"` على `<html>` (قيم `--dark-*` في `tokens.css` ثم إعادة ربط `var()`). اختيار المستخدم في `localStorage` بمفتاح `uas-theme`. ألوان الوضع الفاتح ودرجات الخطورة ثابتة على قيم PRD | PRD س10.3 (تعديل 0.7) |
| الاتجاه | RTL افتراضي، LTR للإنكليزية، بخصائص منطقية (`inline-start`/`margin-inline`) | F1 |
| لا إنترنت | لا CDN ولا خطوط ولا سكربتات خارجية | F4 |
| الأرقام والتواريخ | أرقام لاتينية، التاريخ `yyyy/mm/dd` | F5 |

## 2. الألوان (من `tokens.css`)

`--color-primary #127d8e` · `--color-primary-strong #0e6573` · `--color-accent #5bc2d1` (خلفيات/شارات، **لا نصاً على الأبيض**) · `--color-panel-accent` (الكلمة المميزة وأيقونات المزايا على لوحة الدخول: يرث `--color-accent` في الفاتح و`--primary-foreground` في الداكن لتباين ≥ 3:1 على تدرج اللوحة) · `--color-panel-hairline rgb(255 255 255 / .45)` (حد حبّاب مبدّل اللغة على تدرج اللوحة، قيمة واحدة تُورَّث في الداكن) · `--color-tint #e8f6f8` (لا نص صغير بلون العلامة الأساسي عليه) · `--color-text #1f2933` · `--color-surface #ffffff`.

**رموز مشتقة (2026-12-06):** `--muted-foreground #52606d` (نص ثانوي، تباين 6.46:1 على الأبيض و 5.83:1 على tint) · `--border #cbd2d9` (حدود زخرفية، غير نصية) و `--input #7b8794` (إطار الحقول، 3.66:1 على الأبيض — WCAG 1.4.11؛ وفي الداكن `--dark-input #5b7f8a`). **تباين التحذير:** `--color-warning #8a5a00` على `--color-warning-bg #fff6e0` = **5.51:1** (AA).

**رموز الطبقات والارتفاع (قيم [ق] من PRD 10 — عودة بقرار مالك 2026-12-08):** `--color-bg #f4f7f8` (خلفية الصفحة من سلم الرمادي) · `--color-surface-2 #f8fafb` (سطح ثانٍ لرؤوس الجداول وشارات الحالة) · `--border-soft #dde3e8` (حدود البطاقات والجداول من سلم الرمادي) · `--shadow-sm` (`0 1px 2px rgba(15,40,48,.06)` بطبقة واحدة، [ق]) و`--shadow-md` (ظلال ناعمة للنوافذ) · `--ring` (حلقة تركيز الحقول) · `--badge-neutral-bg`/`--badge-neutral-text` (الشارات الثنائية). **مقياس الاستدارة:** `--radius-sm .5rem` · `--radius-md .75rem` · `--radius-lg 0.75rem` (البطاقات والحاويات الكبيرة، [ق]). **عرض الترويسة:** `--sidebar-width 16rem`. كل القيم أرقامها مرتبطة في الوضع الداكن عبر `--dark-*`.

**درجات الخطر (PRD 4.2.2):** حرج `#EE0000` · عالي `#FFC000` · متوسط `#FFFF00` · منخفض `#92D050` · منخفض جداً `#00B050`. النص أبيض على الحرج فقط، وغامق على البقية. لا تستعمل هذه الألوان إلا عبر `{% risk_badge %}`.

## 3. المكونات (استخدمها كما هي)

| الحاجة | الاستخدام |
|---|---|
| هيكل الصفحة | `{% extends "base.html" %}` (ما قبل الدخول: `base_auth.html` للصفحة المقسومة) |
| عنوان الصفحة + زر رئيسي + مسار علوي | `{% include "components/page_header.html" with title=... crumb=... action_url=... action_label=... %}` — `crumb` اختياري ويعرض القسم (`uas-head__crumb`) |
| بطاقة مؤشر | `components/kpi_card.html` (`label`, `value`, `icon` (اسم أيقونة من sprite)، `hint`, `percent`, `tone="danger"`) — الأيقونة داخل شارة `uas-kpi__chip` |
| لوحة المؤشرات حسب الدور | `apps/core/dashboard.py` (`dashboard_context`) يفرّع على `request.user.role.code` (head/supervisor/auditor/auditee/viewer/sysadmin، والافتراضي viewer) ويرجع قيمًا حقيقية من قاعدة البيانات؛ جزئيات `templates/core/dashboard/_<role>.html` تعرض البطاقات عبر `kpi_card` داخل `.uas-kpis`. البطاقات الحرجة تحمل `tone=danger` شرطيًا عند وجود قيمة |
| تنبيه | `components/alert.html` (`tone`: info/success/warning/error) |
| حالة فارغة | `components/empty_state.html` (`text`) |
| درجة الخطر | `{% load ui %}{% risk_badge "critical" %}` (critical/high/medium/low/very_low) |
| شارة حالة | `{% status_badge obj.status obj.get_status_display %}` — إلزامية في القوائم ورؤوس التفاصيل (لا نص عاري)، وتُضاف الحالات الجديدة في `apps/core/templatetags/ui.py` |
| جدول | `<div class="card"><section class="uas-tablewrap"><table class="table">…` |
| جدول عريض | `uas-tablewrap--sticky` (رأس ثابت داخل 70vh) و `uas-tablewrap--pin` (تثبيت العمود الأول عند ≤640px) |
| فلاتر | `{% load ui %}{% filters action_url=... %}…{% endfilters %}` — واختياريًا `hx_get=` + `hx_target=` لتحديث جزئي HTMX |
| حالة فارغة | `components/empty_state.html` — إلزامية في كل قوائم القوائم (لا `<p>` نصية) |
| أخطاء النماذج | تلقائية: `ul.errorlist` يُنسَّق بلون الخطر والحقل بإطاره عبر `:has()` — لا كودًا في القوالب، مع تنبيه `alert-error` أعلى النموذج |
| وصولية الحقول | وسم `{% field %}` يبني `aria-describedby` بمعرّفات Django الأصلية (`_helptext`/`_hint`/`_error`)، وقائمة الخطأ تحمل `id` + `role="alert"`، والحقل الإلزامي بعلامة `*` (`uas-required` + سمة `required` التلقائية) |
| صفحات الأخطاء | `templates/core/403.html` و`404.html` (تتمددان على base) و`_500.html` (مستقلة بلا سياق) — مسجّلة في `config/urls.py` عبر `handler403/404/500`، ببنية `uas-error` وزر عودة للوحة |
| autocomplete | نماذج المصادقة تحمل قِيَم `autocomplete` الصحيحة: `username`/`current-password` للدخول، `new-password` لكلمات المرور الجديدة، `one-time-code` لرموز TOTP/الاسترداد، و`off` لحقول الإدارة |
| نموذج أمر مدمج | `<form class="uas-command-form">` لنماذج الأوامر قصيرة الحقول في صفحات التفاصيل (إرجاع/اعتماد/إنجاز…) — الحقول والزر في صف مرن؛ نماذج الإدخال الكاملة تبقى على `{% field %}` |
| تأكيد الإجراءات | `data-confirm="رسالة"` على `<form method="post">` هدمي — يفتح نافذة `components/confirm.html` (dialog أصلي) قبل الإرسال، وزر الإجراء الهدمي بـ`data-variant="destructive"` |
| وصولية الجداول | `<th scope="col">` + `<caption class="sr-only">` لكل جدول قائمة |
| بطاقات الجوال | صنف `uas-cards` على `<table>` + `data-label="{% translate … %}"` على كل `<td>` — على الشاشات ≤ 640px يتحول الجدول إلى بطاقات مكدّسة، وخلية بلا data-label تظهر كصف كامل العرض (منفّذ في جميع قوائم النظام: مهامي، متابعة الملاحظات، مهام التدقيق، الخطط، التقارير، المستخدمون، طلبات الصلاحية، التنبيهات، الأعمال الرقابية، سجل التدقيق، ملاحظات جهتي، النصوص الثابتة، برنامج العمل) |
| درجات الخطر | `{% risk_badge level %}` — ألوان `--risk-*` من tokens.css؛ في الوضع الداكن تُعاد ربطها بدرجات أهدأ (`--dark-risk-*`) بتباين ≥ 4.5:1، وقيم الفاتح بمثال PRD 4.2.2 مقفلة |
| شجرة الكيانات | `<table class="table uas-tree">` مع `data-depth="{{ depth }}"` على خلية الاسم — الإزاحة الشجرية عبر محددات CSS (20px × العمق)، لا أنماط مضمّنة |
| فرز الأعمدة | `{% sort_header "field" h_label %}` — قائمة بيضاء في الـ view عبر `apps.core.sorting.apply_sort`، مع `aria-sort` وحفظ الفلاتر في الرابط (منفّذ في سجل التدقيق، متابعة الملاحظات، مهام التدقيق، الخطط، التقارير، النصوص الثابتة، التنبيهات، الأعمال الرقابية، إدارة المستخدمين) |
| ترويسة الصفحة | `{% translate "…" as page_title %}` + `{% include "components/page_header.html" with title=page_title %}` في أعلى كل صفحة مستوى (بلا `<h1>` خام) — العنوان المركّب عبر `{% with %}` و`add`، والعنوان الشرطي عبر تعيين `as page_title` داخل `{% if %}`. استثناءات: صفحات الدخول والبطاتات، صفحات الأخطاء، وإنشاء مستخدم (بطاقة ضيقة) |
| ترقيم القوائم | إلزامي عبر `apps.core.pagination.paginate` (25 صفًا) + `components/pager.html` — استثناء: Kanban `مهامي` (لوحة كاملة). القائمة الشجرية `entity_list` تُرقَّم على مستوى الصفحة (الوالد الغائب عن الصفحة يظهر جذعًا، كما مع الفلاتر). المعامل `hx_target` (اختياري) يجعل روابط الصفحات تحديثًا جزئيًا HTMX بدل إعادة تحميل كاملة (نموذج: مهامي) |
| بطاقة | `<div class="card"><header><h2>…</h2></header><section>…</section></div>` |
| أزرار | `class="btn"` مع `data-variant` **صريح دائماً** من أربع درجات فقط: `primary` (الإجراء الرئيسي، واحد في الشاشة)، `outline` (الثانوي المحايد: سطح + حد ناعم)، `ghost`، `destructive` (إلزامي للإجراءات الهدّامة)؛ و`data-size="sm"` للمدمج. الزر بلا `data-variant` يظهر **محايداً** (كـ`outline`) لا رئيسياً، فلا يصير رئيسياً بالنسيان؛ ويفشل المدقق (`button_without_variant`) و`tests/ui/test_button_system.py` لأي زر بلا درجة أو بدرجة خارج الأربع (`secondary` و`link` مُلغاتان). لا قواعد سياقية لمظهر الزر (حُذفت قواعد `.uas-actions/.uas-tabs/.uas-filters`)؛ الأزرار التي ينشئها `app.js` تصرّح بدرجتها. الاستدارة `--radius-sm` (لا كبسولًا). التبويب النشط يتميز بـ`aria-current="true"` (تعبئة tint وحد primary) |
| حقول | نموذج إنشاء/تحرير: `{% load ui %}{{ form.non_field_errors }}{% for f in form %}{% field f %}{% endfor %}` بدل `{{ form.as_p }}` (`hint="..."` اختياري). عناصر مفردة: `class="field"` + `label.label` + `input.input` / `select.select` |
| عرض الحقول | الحقل لا يمتد بعرض الصفحة: `--field-w` (32rem) للنص والاختيار والملف، و`--field-w-sm` (12rem) للرقم والتاريخ والوقت، و`--field-w-wide` (48rem) لـ`textarea`؛ يُحاذى بداية السطر (يمين في RTL). الحقول المباشرة داخل `.field` كتلية فيهبط أي تلميح مضمَّن بعدها إلى سطر جديد. القاعدة العامة تغلّف سلسلة `:not()` بـ`:where()` كي لا تغلب قواعد النوع. يحرسه فحص المتصفح `field_too_wide` (الفلاتر وخلايا الجداول وOTP والحوارات مستثناة) و`tests/ui/test_field_width.py` |
| ارتفاع التحكم | الزر والحقل والاختيار بارتفاع واحد: `--control-h` (40px) افتراضياً، و`--control-h-sm` (32px) للأزرار `data-size="sm"`، و`--touch-min` (44px) أدنى ارتفاع على الجوال (≤640px). يشمل `.uas-main` و`.uas-auth__box`؛ خلايا الجداول مستثناة (لـ`cell-control` في P1-ج) وصناديق OTP لها ارتفاعها. يحرسه فحص المتصفح `control_height_off_scale` (السلّم 32/40/44) | **الأزرار داخل خلايا الجداول `data-size="sm"` (32px) إلزاماً** كي لا يتضخّم الصف؛ يحرسه المدقق `table_button_not_compact` (ratchet عند 0).
| مواضع الأزرار | قاعدة Q8: في النموذج **الرئيسي أول المجموعة عند بداية السطر** (يمين في RTL) ثم الإلغاء (`outline`)، والهدّام منفصل لا يجاور الرئيسي (فراغ ≥16px)، والإلغاء والرجوع **لا يكونان `primary`**. يحرسها فحصا المتصفح `primary_not_first` و`destructive_next_to_primary` (صفر في المصفوفة). مكوّن `components/form_actions.html` (الرئيسي ثم الإلغاء) بُني مع هيكل النموذج (P1-د). **زر رئيسي واحد ظاهر في الشاشة** (`multiple_primary_buttons` = 0 في المصفوفة). **رأس الصفحة** (`page_actions`): الرئيسي، ثم `outline`، ثم قائمة «المزيد»، ثم الهدّام آخراً. **`.uas-menu`** (`details` بزر `summary`) لروابط «المزيد» أو لنموذج يحتاج سبباً؛ تُغلق بالنقر خارجها أو بفتح غيرها، وتُحاذى ببداية الزر إن خرجت عن مساحة العمل. **`.uas-rowactions`** لأزرار الصف: كلها `data-size="sm"`، والعادي `outline` والحذف/السحب/الإلغاء `destructive`، بلا `linklike` ولا `primary` خارج نموذج مطويّ. يحرسها `tests/ui/test_action_placement.py` و`tests/ui/browser/test_action_menus.py` |
| مجموعات البيانات والنماذج المطويّة | `.uas-facts` يرتّب بطاقات `dl.uas-dl` (الأولى بعرض كامل والبقية متجاورة ≥1024px) لسجل تتجاوز حقوله عشرة. `.uas-disclose` صف أزرار `details > summary.btn` ينفتح النموذج تحته، وبـ`name` مشترك يُغلق أحدها الآخر |
| عنصر يستبدله التنقل | كل معرّف في `hx-select-oob` على `body` يحوي روابط يحمل `hx-select="#main"` بنفسه (`#uas-crumbs` و`#uas-notif`)، وإلا أُدرجت الصفحة كاملة داخل `#main` |
| رابط الرجوع | `{% page_trail as trail %}` في الهياكل ← `components/back_link.html` (`.uas-back`) فوق العنوان، والآباء أنفسهم في `#uas-crumbs`. الخريطة في `apps/core/trail.py` وحدها ومقيَّدة بصلاحية القارئ؛ **لا رابط رجوع يدوي في قالب**. الصفحة الداخلية الجديدة تُضاف إلى الخريطة وإلا فشل `tests/ui/test_page_trail.py` |
| أعمدة الجداول | الجدول **يملأ بطاقته** (`width:100%`) بلا فراغ، ويمتص فائضه **عمود مرن واحد**: أول `col-text`؛ وبقية الأعمدة بحجم محتواها بلا التفاف: `col-id`/`col-date`/`col-num`/`col-status`/`col-actions` وكل `col-text` بعد الأول (`width:1%;white-space:nowrap`). العمود النصي الطويل الآخر يُصنَّف `col-long` فيلتف (حدّه 40ch ويكسر النص اللاتيني الطويل). كل `th` و`td` يحمل صنفه؛ أي رأس يحوي «تاريخ» ← `col-date`؛ رأس الإجراءات الفارغ يحمل `sr-only`. **تمرير احتياطي** للجدول الأعرض من حاويته: عمود الإجراءات لاصق في النهاية وظلال حواف CSS فقط (`.uas-tablewrap` مرجع التموضع). تعيد البطاقات على الجوال (`uas-cards`) الالتفاف وتلغي اللصق. وسم `{% sort_header "f" label cls="col-date" %}` يقبل الصنف. يحرسه فحوص `table_stretched_columns` (أي عمود غير المرن لا يتجاوز ضعف محتواه ونص رأسه) و`table_cut` و`table_actions_hidden` و`tests/ui/test_column_system.py` |
| المرشحات وعناصر الخلايا | `.uas-filters` شبكة `repeat(auto-fill,minmax(12rem,1fr))` منتظمة (لا التفاف صف عشوائي) وحقولها بإطار مرئي كالحقول (`select` وتاريخ ونص)، والأزرار في خلايا الشبكة. عنصر التحكم داخل الخلية (`cell-control`): `--control-h-sm` (32px) بإطار، عرضه 100% بحد أقصى 14rem وأدنى 6rem ويُقصّ نصه بنقاط، فلا يحدد عرض العمود. يحرسهما فحص `control_without_border` (حقل بلا إطار مرئي) |
| الهياكل الخمسة | الصفحة ترث `layouts/<النوع>.html` وتملأ **فتحات** فقط؛ الهيكل يملك الرأس والإيقاع. مشتركة: `page_title` (إلزامية؛ `title` تبقى لعنوان التبويب) `page_crumb` `page_subtitle` `page_actions` (الرئيسي أولاً عند بداية السطر ثم الثانوي) — الفتحة الفارغة عنصر فارغ يخفيه `:empty`. **list:** `toolbar` ← `results`. **detail:** `page_meta` (شريط الحالة والأدوات) ← `detail_main` + `detail_side` (عمود `--aside-w` يظهر فقط إن امتلأ ≥1024px). **form:** `form_notice` ← `form_body` ← `form_actions` داخل `<form method=post data-dirty-guard>` من الهيكل (مع csrf وتنبيه الأخطاء) وشريط `uas-formbar` لاصق أسفل الشاشة؛ `form_attrs` لـenctype. **كل نموذج صفحة وارث لـ`layouts/form.html` يحمل `data-dirty-guard` بلا استثناء** (يحرسه `tests/ui/test_dirty_guard_forms.py` وقائمة استثنائه فارغة بقرار المالك)، فتُحفظ السمة صراحةً حيث تُعرَّف سمات أخرى في `form_attrs` (`data-char-count` و`enctype` و`action`). **dashboard:** `dashboard_filters` ← `kpis` ← `panels`. **admin:** `admin_nav` (قائمة أقسام جانبية بمراسٍ، `--nav-w`) + `admin_body`؛ الرأس والقائمة والمتن داخل غلاف مركزي واحد `uas-admin-shell` (عرضه بعرض الحقل، ويشمل القائمة ≥1024px) وبطاقاته قياسية (رأس + متن). المرحَّل الآن: `settings_i18n/settings_page` (admin) · `engagements/engagement_form` (form) · `auditlog/log_list` (list) · `engagements/engagement_detail` (detail) · `core/dashboard` (dashboard) · **قوائم P4-ب1 (12):** مهام التدقيق، الخطة السنوية، متابعة الملاحظات، الأعمال الدورية، مهامي، عالم التدقيق، العينات، دفعات المعاملات، التقارير الدورية، ملاحظات جهتي، سجل الإتلاف، تقرير إخفاق الضوابط · **P4-ب2 (6):** التنبيهات، قواعد تحليل المعاملات، قوالب RCM، النصوص الثابتة، طلبات الإتلاف، سجل الاحتفاظ (نماذج الصفوف وبطاقات الإنشاء في `results` كما هي) · **نماذج P4-ج1 (11):** إنشاء مستخدم، الملاحظة، التوصية، قيد العمل الدوري، بند النشاط، الخطة، تقييم المخاطر، الكيان، المهمة الفرعية، ورقة العمل، رد الإدارة (سمات `<form>` عبر `form_attrs` كما كانت: الحارس وعدّاد الأحرف حيث وُجدا فقط) · **نماذج P4-ج2 (4):** إنشاء تقرير، تنفيذ عينة، استيراد معاملات، الرأي المهني السنوي (حقول يدوية؛ نموذجا الرفع يحفظان `enctype` و`action` و`accept`/`required` حرفياً عبر `form_attrs`، ولا حارس افتراضي لها) · **تفاصيل P4-د1 (6):** حدث التدقيق، سجل الكائن، سجل العينة، دفعة المعاملات، كيان التدقيق، كلمة مرور التوزيع (أزرار الإجراءات في `page_actions`، رابط العودة وسطر الكائن في `page_meta`، المتن في `detail_main`؛ نماذج الإجراءات وبواباتها حرفية) · **إدارة وأخرى P4-هـ (6):** المستخدمون، الأدوار والصلاحيات، طلبات الصلاحية، الصحة التشغيلية، نتائج البحث (list: الجداول العريضة في `results` لأن غلاف الإدارة بعرض الحقل) والملف الشخصي (admin: مرساتا القسمين ورابطا الأمان في `admin_nav`)؛ 403/404 مستثناتان من الهياكل عمداً (`ARCHETYPE_EXEMPT`) · **تقارير وتحليل P4-و (5):** لوحة المؤشرات وحزمة التقرير الإداري (dashboard: مرشح الفترة وعنوان المجموعة الأولى في `dashboard_filters` خارج شبكة `kpis`، وبقية المجموعات في `panels`)، لوحة الترحيل من Excel وتقرير تبادل الأدوار (list)، ودفعة الترحيل (detail: الحالة في `page_meta` ونموذجا الالتزام والرفض حرفيان) · **تفاصيل P4-د2-أ (6):** التقرير الدوري، ورقة العمل، نسخة قالب RCM، برنامج العمل، الخطة السنوية، مصفوفة الرقابة للمهمة (أزرار الانتقال بين الحالات في `page_actions`، ونماذج الإجراءات المرتبطة بالمُعِد أو بحالة الكائن حرفية في `detail_main`؛ متغيرات `{% ... as %}` محصورة بفتحتها فتُقيَّم في الفتحة التي تستعملها، ويحرس ذلك `tests/ui/test_detail_migration_d2.py`) · **تفاصيل P4-د2-ب (3):** الملاحظة، رد الإدارة، ملاحظة عميل التدقيق (نماذج الإجراءات وبواباتها حرفية في `detail_main`؛ عزل `auditee` يفرضه الـview لا القالب ويحرسه اختبار العزل). **بذلك لا قالب صفحة يرث `base.html` مباشرة** (عدّاد `page_without_archetype` = 0) عدا صفحتي الخطأ 403/404 المستثناتين عمداً ومعرض المطوّرين (إنشاء/تصدير في `page_actions` ملفوفة بـ`.uas-actions` حين فيها `uas-end`، وتبديل العرض والمرشحات في `toolbar`)؛ البقية على خط الأساس `page_without_archetype` في `tests/ui_baseline.json` تنقص مع P4. يحرسها `tests/ui/test_archetypes.py` |
| حقل التاريخ المحلي (P2-أ) | يعرض ويقبل **`yyyy/mm/dd` بأرقام لاتينية دائماً** (PRD F5) بدل `type="date"` الأصلي الذي يعرض `mm/dd/yyyy`. في النماذج: `apps.core.widgets.UasDateInput()`؛ في القوالب اليدوية (المرشحات): `{% date_input "from" value=request.GET.from %}` (يقبل `id` و`required` و`css_class`) — السمات من الأداة وحدها. **الخادم هو الضابط:** `config/formats` يغلق `DATE_INPUT_FORMATS` على `yyyy/mm/dd` وISO (إعدادات Django الافتراضية تقبل `mm/dd/yyyy` الأمريكية الملتبسة)، و`apps.core.parsing.parse_ui_date` تحوّل الأرقام الهندية/الفارسية وترفض ما سواهما (فشل مغلق) وتُستعمل في reports ومرشحات `from`/`to`. القناع وزر التقويم (`showPicker()` لحقل `type=date` مخفي يكتب القيمة بصيغتنا) تحسين تدريجي في `app.js` عبر `data-date`؛ بدونه يعمل الحقل النصي. عرض الحقل `--field-w-sm` + زر `--control-h`. يحرسه `tests/test_ui_dates.py` ورحلة J-F في `tests/ui/browser/test_dates.py` وratchets `native_date_input`/`native_date_widget` عند 0 |
| تشريح المصادقة (P2-ب/ج) | كل صفحات المصادقة (دخول، TOTP، استرداد، نسيت/إعادة ضبط/رابط غير صالح، تفعيل MFA، رموز الاسترداد، تغيير إلزامي) ترث **`layouts/auth.html`** على `base_auth`: بطاقة `header` (`auth_eyebrow` شارة/اسم النظام، `auth_title`، `auth_lead`) + `section` (`auth_body`، `auth_links`، `auth_foot`)؛ الفتحة الفارغة عنصر فارغ يخفيه `:empty`. صفحتا البوابة (التفعيل والتغيير الإلزامي) على إطار الدخول فلا تظهر لهما قائمة تنقل. `password_change` داخل الواجهة على `layouts/form.html`. **مربعات OTP:** `components/otp_input.html` مشترك بين الدخول والتفعيل. **التفعيل بخطوتين** (`ol.uas-steps`): «الخطوة 1 من 2» QR + **مفتاح الإعداد النصي** (`totp.format_setup_key`: السر نفسه المشفَّر في QR بمجموعات من أربعة، بزر نسخ)، و«الخطوة 2 من 2» مربعات OTP. **رموز الاسترداد:** نسخ (Clipboard API في السياق الآمن وإلا تحديد النص)، طباعة، وخانة «حفظتُها» تفعّل رابط المتابعة (عرضي فقط؛ بدون JS يعمل الرابط)؛ **لا تنزيل ملف** (قرار المالك). تحرسها `tests/ui/test_auth_layout.py` و`tests/test_mfa_setup_ui.py` ورحلة J-E في `tests/ui/browser/test_mfa_journey.py` وقاعدة `auth_page_off_auth_layout` |
| مؤشر تحميل | `components/spinner.html` (`text`، `htmx=1` ليُخفى تلقائيًا كـ `htmx-indicator`) |
| حالة الانتظار | تلقائية في `app.js`: أي نموذج `enctype="multipart/form-data"` أو يحمل `data-loading` — عند الإرسال يُعطَّل زر الإرسال ويُضاف `.uas-btn-spinner` داخله (حلقة دوّارة بلون الزر، تحترم reduced-motion). لا تُفعَّل قبل تأكيد `data-confirm` |
| تنبيه لحظي | `components/toast.html` (`text`، `variant`: info/success/warning/error) — يُعلَن عبر `#uas-live` وله زر إغلاق؛ غير الخطأ يختفي بعد 8 ثوانٍ ويتوقف العدّ عند المرور أو التركيز |
| مُدخل الرمز (OTP) | `.uas-otp` في صفحة TOTP: 6 مربعات `.uas-otp__box` تحمل `data-otp-box` داخل حاوية `dir="ltr"` + `data-otp` (مخفية حتى تفعيل `app.js`)، وحقل خفي `name="code"` يُزامَن إليه الرمز المُدمج — تقدّم تلقائي، لصق، أسهم، Backspace، وبديل `<noscript>` بحقل نص واحد |
| ترقيم الصفحات | `components/pager.html` (`page_obj`، `qs` اختياري لسلسلة الاستعلام) — بدل الترقيم اليدوي |
| تبديل المظهر | زر `#theme-toggle` في `base.html` مع `static/js/app.js` (يضبط `data-theme` والكلاس `dark` ويحفظ الاختيار) |
| طباعة | `@media print` في نهاية `app.css`: إخفاء الترويسة الجانبية والتذييل وأزرار الأوامر وspinner، عمود واحد بلا حشوات، منع قطع البطاقات `break-inside:avoid`، وألوان من المتغيرات فقط (لا hex) |
| preload الخطوط | `components/_assets.html` يحمل ملفات Tajawal الستة بـ`rel="preload" as="font" type="font/woff2" crossorigin` قبل ملفات CSS لتقليل FOIT |
| القائمة الجانبية | **سجل واحد** `apps/core/navigation.py` (`NavItem`: مفتاح/تسمية/مسار/أيقونة/مجموعة/صلاحية مسمّاة/أولوية جوال)؛ تُبنى كسولاً في معالج السياق `nav_state` وتُصفّى على الخادم، ويمنع lint `nav_hardcoded_link` كتابة روابطها يدوياً. المجموعات `uas-nav__group` بزر `uas-nav__section` (`aria-expanded` + عدّاد عند الطي؛ تفضيل عرض محلي فقط، والمجموعة الحاوية للصفحة الحالية تُفتح دائماً). أيقونة فريدة لكل عنصر (اختبار). بطاقة المستخدم `uas-nav__usercard` — مخفية في الوضع المصغّر (`is-mini`) |
| شريط الجوال (≤640px) | أربعة عناصر بأعلى أولوية `mobile` مسموحة للدور + زر `uas-nav__more` يفتح ورقة سفلية `uas-sheet` (`<dialog>` أصلي) فيها الفائض والملف الشخصي والخروج؛ أهداف لمس ≥44px وتسميات ظاهرة بسطرين بلا تمرير أفقي. التنبيهات عبر الجرس العلوي فقط |
| استجابة الشاشات | كل القياسات بوحدات rem فتكبّر/تصغّر مع تكبير المتصفح تلقائيًا؛ نقاط التوقف: `@1100px` وضع مصغّر تلقائي للترويسة، `@900px` عمود واحد وإخفاء لوحة الدخول الماركة، `@640px` شريط سفلي ثابت + تحويل `uas-cards` إلى بطاقات، والشاشات الكبيرة KPIs بأربعة أعمدة |

**المرجع المرئي:** شغّل المشروع بـ `DEBUG=1` وافتح `/design/` لرؤية كل المكونات. ما لا تجده هناك لا تخترعه.

## 4. ممنوع (يفحصه `tests/test_design_system.py`)

1. `style="..."` داخل القوالب.
2. لون hex في القوالب أو `app.css`.
3. صنف CSS في قالب غير معرّف في `tokens.css`/`app.css`/Basecoat.
4. روابط أو خطوط أو سكربتات خارجية (F4). استثناء معتمد بقرار المالك (2026-12-10): رابط تنقّل واحد إلى الموقع الرسمي للشركة `https://alsaqi.iq` في تذييل الصفحات (تذييل التطبيق وتذييل صفحات ما قبل الدخول) — رابط لا مورد محمَّل، ومُدرج في `EXTERNAL_URL_ALLOWLIST` داخل `tests/test_design_system.py`.
5. نص عربي ثابت خارج `{% translate %}` (F2).
6. قالب صفحة لا يرث من `base.html`/`base_auth.html`.
7. تغيير ألوان الهوية أو درجات الخطر عن قيم PRD.
8. قيمة مسافة رقمية خارج سلّم `--space-*` في `tokens.css` أو قيمة ترحيل موثقة — المواصفة الملزمة: [`docs/spacing-system.md`](docs/spacing-system.md) (يفحصها `tests/test_spacing_rules.py`: العناصر المخفية بـ display لا opacity، وزر «تصدير XLSX/Excel» في القوائم بالصنف `uas-end` أعلى يسار النتائج).

## 5. القوالب القديمة

طبقة التوافق القديمة صُفّرت تقريبًا (حُذفت قواعد `.auth-card` و`.cards` و`.btn-danger` و`dl` العامة بعد ترحيل قوالب الحسابات وصفحتَي التفاصيل إلى `uas-narrow`/`uas-dl`). ما تبقّى يعمل عبر طبقة توافق في آخر `app.css` ("توافق الصفحات القديمة"). مخالفاتها مسجّلة في `tests/design_baseline.json` كحد أقصى لا يجوز أن يزيد. عند ترحيل قالب أو تنظيفه: شغّل `UPDATE_DESIGN_BASELINE=1 python manage.py test tests.test_design_system` وأرفق الملف المحدّث في الـPR. ترحيل أي صفحة = استبدال أصنافها القديمة بالمكونات أعلاه.

## 6. التفاعل (HTMX)

الاستجابات الجزئية تُرسَم بنفس المكونات. رمز CSRF مضبوط على `<body>` عبر `hx-headers`. كل طلب HTMX يمر بفحص الصلاحيات ويُسجَّل في `audit_log` كأي طلب آخر (B2/B7).

### التصفية الحية (P3-د)

- نماذج `{% filters %}` (إن مُرِّر `hx_target`): القوائم المنسدلة والخانات تُطبَّق عند `change` (200ms)، **والحقول النصية بعد 300ms من آخر كتابة** عبر `UAS.init("live-filters")` الذي يستدعي `submit` النموذج (لا `eval`). التاريخ لا يُرسَل إلا فارغاً أو مكتملاً، والتركيب (IME) لا يُرسَل أثناءه، و`hx-sync="this:replace"` يُلغي الطلب الأقدم. Enter وزر «تطبيق» فوريان ولا يُحذفان.

### تبويب التفاصيل (P4-أ)

- `components/tabs.html` تبويب **تنقّل خادمي**: `<nav class="uas-tabnav">` بقائمة روابط (غير `.uas-tabs` القائم لمجموعة أزرار نمط العرض)، والنشط `aria-current="page"`. كل تبويب صفحة حقيقية بالمعامل `?tab=` (يعمل بلا JS، ويمر بالتعزيز، ويحفظ زر الرجوع والرابط). لا `role=tab` لأنه ليس تبويباً مختصراً داخل الصفحة.
- يوضع في فتحة `detail_tabs` من `layouts/detail.html`؛ القالب يمرّر `tabs=[{key,label,url,active}]` و`label` (اسم المنطقة). الـview يحمّل محتوى التبويب النشط وحده.
- **المعامل غير موثوق:** قائمة بيضاء تحدّها صلاحيات الدور؛ ما عداها يسقط إلى التبويب الافتراضي دون حساب بيانات التبويب المرفوض. رابط العودة بعد إجراء: `apps.engagements.tabs.tab_url(pk, tab)`.
- **تفاصيل المهمة: سبعة تبويبات بترتيب PRD س5.2 بند 3** (`overview` و`tasks` و`program` و`workpapers` و**`evidence`** و`findings` و**`report`**). «الأدلة» بمبدّل مصدر فرعي `?src=workpapers|responses` (قائمة بيضاء، أول المتاح للدور افتراضياً) على مجموعة الأزرار `.uas-tabs` وجدول واحد بالترقيم القائم؛ «التقرير» بصلاحية `reports.view_all`. كلاهما قراءة فقط ويجمع ما يراه المستخدم أصلاً (`visible_workpapers` وفق `visible_findings`)، ويحرسهما `tests/test_engagement_evidence_report_tabs.py`.

### لوحة الأوامر والاختصارات (P3-ج)

- `Ctrl/⌘+K` (أو زر `#palette-open` في الشريط العلوي) يفتح `<dialog id="uas-palette">`: **عناصرها تُبنى على الخادم من `nav_state` نفسها** (نفس عناصر القائمة المصفّاة بالصلاحيات + الملف الشخصي)، فلا فلترة صلاحيات على العميل؛ ويحرس ذلك اختبار «اللوحة = القائمة» لكل دور. العميل يصفّي النص ويتنقل بالأسهم و`Enter` (ينقر الرابط نفسه فيمر بالتعزيز وحارس البيانات)، وتظهر خانة «بحث في النظام عن…» فقط لمن يملك `dashboard.view`.
- `/` ينقل التركيز إلى البحث الشامل، و`?` يفتح `#uas-shortcuts`. لا اختصار أثناء الكتابة في حقل ولا فوق نافذة مفتوحة. «آخر ما زرته» محذوف عمداً (تخزين محلي لعناوين كائنات).
- بنية الوصول: `role=combobox` على الحقل و`listbox/option` للقائمة، و`aria-activedescendant` يتبع العنصر النشط.

### التنقل المعزَّز (`hx-boost`، P3-ب)

- **الآلية:** على `<body>` للمصادَقين: الروابط ونماذج **GET** تُجلَب بـXHR ويُستبدل `#main` وحده (والفتات `#uas-crumbs` عبر `hx-select-oob`)؛ **الخادم يعيد الصفحة كاملة كما كان** — لا قوالب جزئية ولا مسارات جديدة. العروض التي تعيد جزء نتائج للمرشحات تستعمل `apps/core/htmx.is_partial_request(request)` (طلب HTMX **غير** معزَّز).
- **ضوابط أمنية:** `meta htmx-config`: `historyCacheSize=0` (لا لقطات صفحات في `localStorage`)، `refreshOnHistoryMiss`، `allowEval=false`، `selfRequestsOnly`، `allowScriptTags=false`؛ ويُمحى المفتاح القديم `htmx-history-cache` عند التحميل.
- **يبقى تنقلاً أصلياً:** نماذج **POST** (حالة/CSRF/رفع/تأكيد)، `a[download]`، تبديل اللغة (`a[lang]`)، وكل رابط مسار من نوع `download` (يجب `hx-boost="false"`؛ يحرسه ratchet `download_link_boosted`). وأي استجابة ليست «صدفة» ناجحة (4xx/5xx، تنزيل، صفحة دخول) تتحول تلقائياً إلى تنقل كامل إلى العنوان نفسه.
- **سجل التهيئة:** أي سلوك مرتبط بعناصر داخل `#main` يُسجَّل بـ`UAS.init(name, selector, fn)` في `app.js` (يعمل عند التحميل وبعد كل `htmx:afterSettle` مرة لكل عنصر). المستمعات على `document`/`window` تُسجَّل مرة واحدة بتفويض الأحداث. **ممنوع `<script>` داخل `#main`** (لا يُنفَّذ بعد التبديل).
- **بعد التبديل:** `aria-current` للقائمة من `data-nav-key` على `#main`، إعلان العنوان في `#uas-live`، ونقل التركيز إلى `h1`. حارس البيانات `data-dirty-guard` يعترض `htmx:confirm` بتحذير المغادرة نفسه. انتهاء الجلسة أثناء التنقل يعيد إلى الدخول مع حفظ الوجهة.

### نوافذ الإدخال والتعديل

تُفتح النافذة فوق القائمة أو التبويب من رابط حقيقي يحمل `data-editor` و`aria-haspopup="dialog"` و`hx-boost="false"`. اختر `small` للنموذج القصير، و`medium` للنموذج المعتاد، و`wide` للنماذج ذات الأعمدة. تضيق الأعمدة إلى واحد على الجوال. أضف `data-repeat` فقط للإنشاء الذي يقبل التكرار. يظل الرابط المباشر صالحًا عند غياب JavaScript. لنموذج مضمن أضف `data-inline-editor` بمعرّف النموذج الاحتياطي، وأبقِ رابط التحسين مخفيًا حتى تهيئة الواجهة.

استخدم `render_editor` في عرض النموذج، و`saved(request, redirect(...))` في فرع النجاح فقط بعد الحفظ وتسجيل التدقيق. تطلب الواجهة الجزء بترويسة `X-UAS-Editor: 1` وتحترم `HX-Redirect` عند انتهاء الجلسة. الترويسات تحدد العرض فقط. تُفرض صلاحيات العرض والإرسال حتى لو طلب المستخدم الجزء مباشرةً. يضبط `layouts/form.html` وجهة POST صراحةً. يجب أن يحتوي الجزء على عنوان ونموذج واحد وزر إلغاء، وأن تكون معرّفات الحقول فريدة حتى مع النماذج خلف النافذة.

عند فشل التحقق يعرض الخادم القيم والأخطاء نفسها. عند النجاح تُجلب صفحة العمل بعنوانها الحالي وتُحدّث منطقة المحتوى ويعود التركيز إلى زر الفتح إن بقي. لحماية مسودة مستقلة في الخلفية ضع `data-editor-preserve` ومعرّفًا ثابتًا على حاويتها. تُحفظ فقط إذا استمر الخادم بعرضها. الإغلاق وEsc وإلغاء تشترك في تحذير تجاهل التعديلات. في تحويل استثناء معاملة يظل طلب فتح التصنيف POST بعد تأكيد الضغط المطوّل.

## 7. أصول الهوية

`static/img/logo-full.png` (أفقي، PNG شفاف RGBA منذ 2026-12-07) و`logo-icon.png` (أيقونة، الشريط المطوي) و`favicon.png`. لا يُعاد تلوين الشعار ولا يُشوَّه.

**استثناء معتمد (2026-12-07):** أيقونة `logo-icon.png` في لوحة `base_auth.html` تُعرض بيضاء عبر `filter: brightness(0) invert(1)` — قرار المالك صراحةً بعد نقد صفحة الدخول، لحين توفير نسخة بيضاء رسمية (`logo-icon-white.png`)؛ يُستبدل الفلتر بالأصل الجديد فور توفره ولا يُنسَخ النمط إلى مواضع أخرى.

## 8. إضافة مكوّن أو قيمة جديدة

1. أضف القيمة إلى `tokens.css` (وإلى `EXPECTED_TOKENS` في الاختبار إن كانت من PRD).
2. أضف المكوّن في `templates/components/` أو وسماً في `ui.py`.
3. اعرضه في `templates/core/design_gallery.html`.
4. وثّقه في الجدول أعلاه، وسجّله في `CHANGELOG.md`.

## 9. التفاعلات الدقيقة (2026-12-12)

أحد عشر تفاعلاً هادئاً (سمة ثلاثية الحالة، مؤشرات تقدم، هياكل عظمية، تغذية إدخال، ارتداد مرن مقيَّد، سحب صفوف لمسي، ضغط مطوّل للتأكيد، شريط إجراءات جماعية عائم، جسيمات إنجاز اختيارية، تكديس تحديد، انتقال حالة فارغة) منفّذة بCSS/JS خالصين فوق الطبقة القائمة، بلا أي لون أو خط جديد خارج الهوية، وبحركة `transform`/`opacity` فقط على متغيرات `--motion-*`/`--ease-*` وسلّم `--z-*`. المرجع الكامل وموضع كل تفاعل وطريقة تعطيله وخطة التراجع: [`microinteractions.md`](microinteractions.md)، والاختبارات في `tests/test_ui_microinteractions.py`.

## 10. حواجز اتساق الواجهة (`tests/ui`، 2026-12-17)

حواجز آلية تعمل ضمن الحزمة الحالية (`python manage.py test tests`) وتمنع الانحدار؛ خطة الحواجز الكاملة في `tasks/plan-ui-reimagine.md` §1.3.

| الحاجز | الملف | ما يفعله |
|---|---|---|
| G3 سجل المسارات | `tests/ui/test_route_registry.py` + `route_kinds.py` | كل مسار قابل لـGET يجب أن يُصنَّف (`page/auth_page/download/data/debug`)؛ مسار جديد غير مصنَّف يُفشل الاختبار |
| G1/G2 مدقق القوالب | `tests/ui/test_template_lint.py` + `lint.py` + `tests/ui_baseline.json` | ratchet: لا زيادة في المخالفات، وعند الانخفاض يُحدَّث الحد بـ`UPDATE_UI_BASELINE=1` |
| بيانات الفحص | `tests/ui/fixtures.py` | `build_demo_dataset(seed, scale)` بأسماء وهمية للأدوار الستة وكل الحالات |

عند إضافة مسار: أضفه إلى `route_kinds.py`. عند ترحيل قالب: شغّل `UPDATE_UI_BASELINE=1 python manage.py test tests.ui.test_template_lint` وارفق نقصان الحد في الـPR. لا يُرفع الحد لتبرير مخالفة جديدة.



### حواجز المتصفح (P0-ب)

| الحاجز | الملف | ما يفعله |
|---|---|---|
| G4 فاحص الصفحة | `tests/ui/browser/audit.js` + `audit.py` | تراكب، اقتطاع، فيض، عناصر ثابتة وعائمة في RTL، أهداف لمس، تحكمات، أزرار، جداول، axe |
| G4 مصفوفة التغطية | `tests/ui/matrix.py` + `browser/test_matrix.py` + `tests/ui_browser_baseline.json` | كل صفحة × أعلى دور × 4 أنماط؛ ratchet بـ`UPDATE_UI_BROWSER_BASELINE=1` يشمل رمز استجابة الصفحة غير المتاحة (المقارنة في `matrix.compare_with_baseline` مثبَتة بـ`tests/ui/test_matrix_compare.py`) |
| G5 الرحلة | `tests/ui/browser/test_journey.py` + `test_cache_headers.py` | الدخول ← العمل ← الخمول ← الخروج؛ العيوب المعروفة `expectedFailure` |

التشغيل المحلي (يتطلب `pip install -r requirements-dev.txt` و`playwright install chromium`): `python manage.py test tests.ui`. التشخيص الجزئي: `UI_MATRIX_ONLY=engagements,findings UI_MATRIX_VARIANTS=desktop-ar UI_MATRIX_VERBOSE=1 python manage.py test tests.ui.browser.test_matrix`. بدون Playwright تُتخطى اختبارات المتصفح بسبب صريح؛ في وظيفة CI `ui-audit` تُفرض (`UI_BROWSER_REQUIRED=1`).
