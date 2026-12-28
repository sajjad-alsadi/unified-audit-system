# نظام تصميم منصة التدقيق الموحّدة

**الوثيقة الحاكمة لتصميم الواجهة.** كل شاشة أو مكوّن أو تعديل بصري يبدأ من هنا.

لغة واجهة لمنصة تدقيق داخلي، عربية أولاً ومن اليمين إلى اليسار، تخدم مدققاً يعمل ساعات على سجلات حساسة. ثلاث صفات تحكم كل قرار: **موثوق، واضح، منضبط**. الجمال هنا من الدقة، لا من الزخرفة.

## المرجعية

1. **PRD، القسمان 5 و10.** قرارات المالك: الهوية والألوان المعتمدة. تسبق هذا الملف.
2. **هذا المجلد.** يحكم كل قرار تصميم لا يحسمه PRD.
3. **الأدلة التنفيذية** تشرح كيف يُطبَّق في الكود، ولا تضع قاعدة تخالفه: [`docs/design-system.md`](../docs/design-system.md) للقوالب والوسوم والحواجز، و[`docs/spacing-system.md`](../docs/spacing-system.md) للمسافات، و[`docs/microinteractions.md`](../docs/microinteractions.md) للحركة.

القيم في `static/css/tokens.css` وحده، والأنماط في `static/css/app.css`. إن خالف الكود هذا الملف فأبلغ المالك باسم القاعدة، ولا تعدّل أحدهما صامتاً.

## إضافة شاشة أو مكوّن

1. اختر أقرب شاشة من جدول «الشاشات» وافتح لقطتها.
2. ابنِها من المكونات في «فهرس المكونات». اقرأ README المكوّن وانسخ ترميزه.
3. إن لم يكفِ الموجود فأضف القيمة إلى `tokens.css`، ثم المكوّن إلى `templates/components/`، ثم مجلداً هنا فيه `README.md` و`preview.html`، ثم سطراً في الفهرس، ثم عرضاً في `/design/`.
4. راجعها بالعربية والإنكليزية، في الوضعين، وعند 1280px و390px.
5. شغّل `python manage.py test tests.test_design_source tests.test_design_system tests.test_spacing_rules`.
6. إن غيّرت شكل شاشة مرجعية فحدّث اللقطات في الـPR نفسه:

```bash
UPDATE_DESIGN_SCREENS=1 python manage.py test tests.ui.browser.test_design_screens
```

المعاينات تفتح في المتصفح مباشرة من المستودع وتقرأ أنماط التطبيق نفسها، فلا نسخة ثانية تتقادم. السلوك الذي يبنيه `app.js` وHTMX موصوف في README المكوّن ولا يعمل في المعاينة.

## المبادئ

1. **السجل أولاً.** أظهر الحالة والمسؤول والاستحقاق في كل قائمة وكل صفحة تفاصيل. المستخدم لا يفتح السجل ليعرف أين وصل.
2. **لون العلامة لا يعني خطراً.** `color-primary` للفعل والموضع. الخطر في RiskBadge، والحالة في StatusBadge، ولا يتبادلان الأدوار.
3. **اللون لا يتكلم وحده.** كل درجة وحالة ومهلة مكتوبة بالكلام.
4. **فعل رئيسي واحد في الشاشة.** ما عداه محايد، والهدّام بعيد عنه.
5. **ما لا رجعة فيه يُبطَّأ.** الاعتماد والإصدار والسحب بالضغط المطوّل، مع ذكر العاقبة.
6. **بلا إنترنت.** كل خط وأيقونة وأنماط ملف محلي. لا CDN ولا مورد خارجي.

## أساسيات المحتوى

العربية هي المصدر، والإنكليزية ترجمة كاملة لها. خاطب المستخدم بصيغة الأمر المهذبة المباشرة، بلا تحية ولا علامة تعجب ولا إيموجي.

| الموضع | اكتب | لا تكتب |
|---|---|---|
| عنوان الصفحة | متابعة الملاحظات | مرحباً بك في متابعة الملاحظات |
| زر | اعتماد التقرير | موافق |
| نجاح | تم الحفظ | رائع! تم الحفظ بنجاح |
| خطأ حقل | أدخل بريدًا إلكترونيًا صالحًا. | قيمة غير صحيحة |
| فراغ | لم تُنشئ أي خطة سنوية بعد. | لا توجد بيانات |
| عاقبة | إصدار التقرير يرسله للمدير المفوض ويُسجَّل في سجل التدقيق ولا يمكن التراجع عنه. | هل أنت متأكد؟ |
| فشل شبكة | تعذّر تحميل النتائج. تحقق من الاتصال بالخادم. | حدث خطأ ما |

- سمِّ الأشياء كما في القائمة: مهمة، ملاحظة، ورقة عمل، دليل، توصية، رد الإدارة، عالم التدقيق. لا تستعمل مرادفين لشيء واحد.
- الأرقام لاتينية في كل مكان، والتاريخ `yyyy/mm/dd`. اعزل كل رقم وتاريخ ورمز لاتيني داخل نص عربي بـ`<bdi>`.
- طابق العدد والمعدود: عنصر واحد، عنصران، 5 عناصر، 11 عنصراً.
- لا تكشف الرسالة وجود حساب، ولا تعرض رمزاً داخلياً أو نص استثناء.
- الجملة الكاملة بنقطة. العنوان والزر والتسمية بلا نقطة.

## اللون

سطوح محايدة مائلة إلى الأزرق المخضر، ولون علامة واحد يُصرف بقلّة.

- **السطوح:** الصفحة `color-bg`، والبطاقة `card`، ورأس الجدول `color-surface-2`، والمحدد والمرور `color-tint`. حدّ البطاقة `border-soft`.
- **النص:** `color-text` للأساسي، و`muted-foreground` للثانوي، و`color-primary-strong` للروابط والموضع الحالي. العناوين بـ`color-text`. ثلاثة أدوار لا أكثر.
- **العلامة:** `color-primary` لسطح الزر الرئيسي وحلقة التركيز. اكتب النص الملوّن بـ`color-primary-strong`، خصوصاً فوق `color-tint`.
- **`color-accent`** سطح ونقطة. لا تكتب به على الأبيض؛ تباينه 2.08:1. النص فوقه `color-on-accent`.
- **الدلالة:** `color-danger` و`color-warning` و`color-success`، كل منها مع خلفيته `-bg`.
- **الخطر:** `risk-*` خمس درجات مقفلة على نموذج التقرير المعتمد. لا تظهر إلا في RiskBadge.

**الوضع الداكن** خيار المستخدم لا انعكاس للفاتح: أسطح مزرقّة قاتمة، وعلامة أفتح، ونص الزر الرئيسي يصير داكناً، ودرجات خطر أهدأ. يُفعَّل بـ`data-theme="dark"` على `<html>`. استعمل الرموز بأسمائها ولا تكتب قيمة ست عشرية في قالب.

كل أزواج النص المسموحة أعلاه تحقق 4.5:1 في الوضعين.

## الخط

Tajawal وحده، بأوزان 400 و500 و700، من ملفات محلية. بديله Tahoma.

- `page-title` مرة في الصفحة، ثم `card-title` لكل بطاقة، ثم `body` و`table-cell`. الترتيب بالحجم والوزن، لا باللون.
| النمط | المقاس | الوزن | الموضع |
|---|---|---|---|
| `auth-title` | 1.75rem | 700 | عنوان بطاقة المصادقة |
| `page-title` | 1.625rem، و1.35rem على الجوال | 700 | عنوان الصفحة `h1` |
| `kpi-value` | 2rem | 700 | رقم المؤشر |
| `card-title` | 1.05rem | 700 | عنوان البطاقة `h2` |
| `body` | 1rem | 400 | نص الصفحة والتنبيهات |
| `table-cell` | 0.9rem | 400 | خلايا الجداول والتلميح |
| `field-label` | 0.9rem | 500 | تسمية الحقل |
| `badge-label` | 0.78rem | 700 | شارة الحالة ورأس العمود |
| `nav-section` | 0.75rem | 700 | مجموعة القائمة الجانبية |

- 700 للعنوان والقيمة والشارة، و500 للتسمية والزر، و400 لما عداها.
- لا تباعد بين الحروف العربية، ولا مائل، ولا نص أصغر من 0.75rem على سطح المكتب.
- الأرقام في الأعمدة والعدّادات `tabular-nums`.

## التخطيط والمسافات

- السلّم من `space-1` إلى `space-9`، ولا قيمة خارجه. بين كتل الصفحة `space-5`، وحشو البطاقة `space-5` وبين عنوانها ومحتواها `space-4`، وبين الأزرار `space-2`.
- الفراغ داخل المجموعة أصغر من الفراغ بينها وبين جارتها.
- استعمل الخصائص المنطقية (`inline-start` و`margin-inline`) حصراً، ليعمل التخطيط في الاتجاهين.
- نقاط التحول: 1100px يُطوى الشريط، 1024px يظهر العمود الجانبي، 900px عمود واحد، 640px تنقل سفلي وجداول بطاقات.
- الطبقات من `--z-topbar` إلى `--z-skip` في `tokens.css`، ولا `z-index` خارجها.
- الكثافة مقصودة. لا توسّع الجداول لتبدو أهدأ.

## الشكل والعمق

- `radius-sm` للأزرار و`radius-md` للحقول والتنبيهات، وهما متساويان كي يتطابق الزر والحقل المتجاوران. `radius-lg` للبطاقات والنوافذ. الكبسولة لشارة الحالة والرقاقة فقط.
- العمق من الحدّ أولاً. `shadow-sm` للبطاقة، و`shadow-md` لما يطفو. لا ظل ملوّناً ولا توهج.
- التدرّج في موضع واحد: لوحة الدخول.
- لا بطاقة داخل بطاقة. البنود المتكررة صفوف بفواصل `border-soft`.
- الأدوات المتجاورة في المجموعة الواحدة تتقاسم سطحاً واحداً (SegmentedLinks)، لا أزراراً متفرقة.
- الشعار المجسّم هو الزخرفة الوحيدة، ومكانه الغلاف ولوحة الدخول. لا تكرره داخل صفحات العمل.

## الحالات

كل عنصر تفاعلي يُصمَّم بحالاته كلها قبل اعتماده.

| الحالة | الأثر |
|---|---|
| مرور | الرئيسي إلى `color-primary-strong`، والمحايد إلى `color-tint` |
| تركيز | الزر: حلقة 2px بإزاحة 2px. الحقل: حدّ `color-primary` وهالة `ring` بعرض 3px |
| ضغط | نزول 1px |
| معطّل | الزر بشفافية 65%، والحقل على `badge-neutral-bg` مع سبب مكتوب |
| انتظار | الزر معطّل وفيه حلقة وفعل جارٍ |
| خطأ | حدّ `color-danger` ونص تحت الحقل يقول كيف يُصلَح |
| فراغ | EmptyState، لا جدول بلا صفوف |

## السلوك

- **الانتظار:** شريط علوي بعد 150ms، وهيكل بأبعاد المحتوى بعد 300ms. عند الفشل رسالة وزر إعادة، لا هيكل دائم.
- **الأخطاء:** تحت الحقل، ومعها تنبيه أعلى النموذج. لا تحقق مع كل ضغطة إلا في رمز المصادقة وقوة كلمة المرور.
- **النماذج:** تحذير قبل مغادرة تعديل غير محفوظ. لا حفظ تلقائياً، فلا توحِ به.
- **المهلة:** الخادم يحسبها، والعدّاد عرض فقط. قبل 24 ساعة تحذير، وبعد التجاوز «متأخرة».
- **الجماعي:** حتى 100 عنصر، والخادم يفحص صلاحية كل عنصر ويسجله وحده.
- **اللمس:** السحب على صفوف القوائم فقط، وله دائماً بديل بالنقر.
- **الفراغ:** «لا شيء بعد» غير «لا نتائج للمرشحات»، ولكل منهما إجراؤه.
- **المصادقة:** كل الرسائل داخل النموذج، بلا تنبيه لحظي.

## محاذاة Tajawal

حروف Tajawal أعلى من مركز سطرها، فتبدو طافية داخل الأزرار والشارات والحقول. المكونات تعوّض ذلك بحشو علوي بين `.14em` و`.22em` من مقاس النص. عند بناء عنصر جديد بارتفاع ثابت أضف التعويض نفسه، ولا توسّط بالعين.

## الشاشات

ابدأ أي صفحة من أقرب شاشة قائمة لا من صفحة فارغة. اللقطات من التطبيق نفسه ببيانات تجريبية.

| نوع الصفحة | الهيكل | المرجع |
|---|---|---|
| لوحة | `layouts/dashboard.html` | [فاتح](screens/dashboard-light.png) · [داكن](screens/dashboard-dark.png) · [جوال](screens/mobile-dashboard.png) |
| قائمة | `layouts/list.html` | [فاتح](screens/list-light.png) · [داكن](screens/list-dark.png) · [إنكليزي](screens/list-english.png) · [جوال](screens/mobile-list.png) |
| قائمة بإجراءات صفوف | `layouts/list.html` | [مهامي](screens/list-row-actions.png) · [الأعمال الرقابية](screens/list-periodic.png) · [السلف](screens/list-advances.png) |
| قائمة بتبويبات سجلات | `layouts/list.html` | سجل البريد: [فاتح](screens/register-light.png) · [داكن](screens/register-dark.png) · [إنكليزي](screens/register-english.png) · [جوال](screens/mobile-register.png) · [النواقص](screens/register-gaps.png) |
| لوحة أعمدة | `layouts/list.html` | [مهامي](screens/kanban.png) |
| تفاصيل بتبويبات | `layouts/detail.html` | [مهمة تدقيق](screens/detail-engagement.png) |
| تفاصيل ببطاقات | `layouts/detail.html` | [ملاحظة](screens/detail-finding.png) · [جوال داكن](screens/mobile-detail-dark.png) · [كتاب وارد](screens/detail-incoming.png) · [قالب كتاب](screens/detail-template.png) |
| تفاصيل بمسار حالات | `layouts/detail.html` | [كتاب صادر](screens/detail-outgoing.png) |
| نموذج في نافذة | `layouts/form.html` | [تعديل مهمة](screens/dialog-form.png) |
| نموذج في صفحة | `layouts/form.html` | [تعديل ملاحظة](screens/form-page.png) · [تسجيل وارد](screens/form-incoming.png) |
| مصادقة | `layouts/auth.html` | [فاتح](screens/login-light.png) · [داكن](screens/login-dark.png) |

![لوحة المؤشرات](screens/dashboard-light.png)

![قائمة المتابعة في الوضع الداكن](screens/list-dark.png)

## الحركة

الحركة تفسر تغيراً ولا تزيّن. حرّك `transform` و`opacity` فقط.

| المتغير | القيمة | الاستعمال |
|---|---|---|
| `--motion-fast` | 150ms | المرور والضغط |
| `--motion-base` | 200ms | دخول النافذة وتبديل المظهر |
| `--motion-slow` | 300ms | الحالة الفارغة والهياكل |
| `--motion-max` | 400ms | شريط التقدّم |
| `--ease-out` | `cubic-bezier(0, 0, .2, 1)` | الدخول |
| `--ease-in` | `cubic-bezier(.4, 0, 1, 1)` | الخروج |

الخروج أقصر من الدخول. عنصر متحرك أو اثنان في الشاشة. كل حركة تتوقف مع `prefers-reduced-motion`.

## الأيقونات

مجموعة واحدة من Lucide بخط 1.8 وحجم 1.15rem، بلون النص المجاور عبر `currentColor`.

- في التطبيق: `{% include "components/icon.html" with name="bell" %}` من ملف رموز محلي.
- الأيقونات الاتجاهية (`chevron-left` و`log-out`) تنعكس في العربية بـ`flip="1"`.
- لكل عنصر تنقل أيقونة واحدة لا تتكرر. زر الأيقونة وحدها يحمل `aria-label`.
- لا إيموجي ولا مجموعة ثانية ولا أيقونة ممتلئة.

## الشعار

- الملفات في `static/img/`: `logo-full.png` و`logo-icon.png` و`favicon.png` و`logo-3d.svg`.
- `logo-full.png` في رأس الشريط الجانبي (9.5rem) وصفحة الدخول (11rem)، و`logo-icon.png` في الشريط المطوي والحالة الفارغة.
- لا تعِد تلوينه ولا تمطّه. اترك حوله فراغاً لا يقل عن `space-4`.
- `logo-3d.svg` ظل مجسّم خلف نص لوحة الدخول وحدها.
- لونه `#008696`، وليس `color-primary`. لا تطابق بينهما ولا تضع الشعار على سطح بلون العلامة.

## إمكانية الوصول

- حلقة تركيز ظاهرة 2px بلون `color-primary` وإزاحة 2px. لا تزلها.
- هدف اللمس `touch-min` عند 640px فأقل، وبين الأهداف `space-2`.
- كل جدول بـ`caption` و`scope`، وكل مخطط بجدول مقابل، وكل حقل بتسمية ظاهرة.
- النوافذ `<dialog>` أصلية: Esc يغلق، والتركيز يعود إلى زر الفتح.
- كل نافذة: رأس ثابت، ومتن يتمرّر وحده، وتذييل ثابت. على الجوال تلتصق بأسفل الشاشة.

## فهرس المكونات

### الهيكل والتنقل

| المكوّن | الغرض | المعاينة |
|---|---|---|
| [AppShell](components/AppShell/README.md) | إطار التطبيق: شريط علوي، وشريط جانبي عند بداية السطر، ومساحة عمل بحد 80rem. | [فتح](components/AppShell/preview.html) |
| [PageHeader](components/PageHeader/README.md) | رأس الصفحة: رابط الرجوع أو المسار، ثم العنوان الوحيد `h1`، ثم سطر توضيحي، والإجراءات في النهاية. | [فتح](components/PageHeader/preview.html) |
| [TabNav](components/TabNav/README.md) | تبويبات صفحة التفاصيل، وكل تبويب رابط حقيقي بالمعامل `?tab=`. | [فتح](components/TabNav/preview.html) |
| [SegmentedLinks](components/SegmentedLinks/README.md) | مجموعة أزرار مدمجة لتبديل الفترة أو طريقة العرض في الصفحة نفسها. | [فتح](components/SegmentedLinks/preview.html) |
| [Pager](components/Pager/README.md) | ترقيم الصفحات للقوائم، 25 صفاً في الصفحة. | [فتح](components/Pager/preview.html) |
| [CommandPalette](components/CommandPalette/README.md) | لوحة انتقال سريع بـCtrl+K أو ⌘+K. | [فتح](components/CommandPalette/preview.html) |
| [ActionMenu](components/ActionMenu/README.md) | لوحة تنفتح من زر، بعنصر `details` أصلي وصنف `uas-menu`. | [فتح](components/ActionMenu/preview.html) |

### البيانات

| المكوّن | الغرض | المعاينة |
|---|---|---|
| [DataTable](components/DataTable/README.md) | جدول القوائم: يملأ البطاقة ويمتص فائضه عمود نصي واحد. | [فتح](components/DataTable/preview.html) |
| [MobileCards](components/MobileCards/README.md) | هيئة الجوال لـDataTable: كل صف بطاقة، وكل خلية سطر بتسميتها. | [فتح](components/MobileCards/preview.html) |
| [RowActions](components/RowActions/README.md) | مجموعة أزرار آخر الصف، داخل `col-actions`. | [فتح](components/RowActions/preview.html) |
| [BulkToolbar](components/BulkToolbar/README.md) | شريط عائم أسفل الشاشة يظهر عند تحديد صفوف ويحمل إجراءاتها الجماعية. | [فتح](components/BulkToolbar/preview.html) |
| [FilterBar](components/FilterBar/README.md) | مرشحات القائمة في شبكة منتظمة فوق النتائج. | [فتح](components/FilterBar/preview.html) |
| [DefinitionList](components/DefinitionList/README.md) | أزواج تسمية وقيمة لبيانات السجل في صفحة التفاصيل. | [فتح](components/DefinitionList/preview.html) |
| [FactGroups](components/FactGroups/README.md) | بيانات سجل كثير الحقول، مقسومة إلى بطاقات بعناوين بدل قائمة واحدة طويلة. | [فتح](components/FactGroups/preview.html) |
| [KpiCard](components/KpiCard/README.md) | بطاقة مؤشر: تسمية ورقم، ومعهما شريط أو تلميح عند الحاجة. | [فتح](components/KpiCard/preview.html) |
| [BarChart](components/BarChart/README.md) | مخطط أعمدة لسلسلة زمنية واحدة، مبني بـCSS وبلا مكتبة. | [فتح](components/BarChart/preview.html) |
| [AttentionList](components/AttentionList/README.md) | قائمة ما يحتاج إلى تدخل: نوع التنبيه، ثم السجل، ثم التاريخ. | [فتح](components/AttentionList/preview.html) |
| [KanbanBoard](components/KanbanBoard/README.md) | لوحة مهام المدقق، بعمود لكل حالة، بديلاً عن الجدول في «مهامي». | [فتح](components/KanbanBoard/preview.html) |

### الحالة والخطر

| المكوّن | الغرض | المعاينة |
|---|---|---|
| [StatusBadge](components/StatusBadge/README.md) | شارة حالة السجل: كبسولة هادئة بنقطة ونص. | [فتح](components/StatusBadge/preview.html) |
| [RiskBadge](components/RiskBadge/README.md) | شارة درجة الخطر، بخمس درجات مقفلة على نموذج التقرير المعتمد. | [فتح](components/RiskBadge/preview.html) |
| [Stepper](components/Stepper/README.md) | موضع السجل في دورة اعتماده: مسودة، ثم مقدَّمة للمراجعة، ثم مُراجَعة. | [فتح](components/Stepper/preview.html) |
| [Deadline](components/Deadline/README.md) | المتبقي على مهلة الرد، بجانب التاريخ الكامل دائماً. | [فتح](components/Deadline/preview.html) |

### الإدخال

| المكوّن | الغرض | المعاينة |
|---|---|---|
| [Button](components/Button/README.md) | زر الإجراء بأربع درجات فقط: `primary` و`outline` و`ghost` و`destructive`. | [فتح](components/Button/preview.html) |
| [Field](components/Field/README.md) | حقل نموذج: تسمية فوق المدخل، وتلميح ثم خطأ تحته. | [فتح](components/Field/preview.html) |
| [FormSection](components/FormSection/README.md) | مجموعة حقول بعنوان داخل نموذج طويل، بطاقة `fieldset` بعمودين. | [فتح](components/FormSection/preview.html) |
| [DateInput](components/DateInput/README.md) | حقل تاريخ يعرض ويقبل `yyyy/mm/dd` بأرقام لاتينية. | [فتح](components/DateInput/preview.html) |
| [PasswordField](components/PasswordField/README.md) | حقل كلمة مرور بزر إظهار، ومقياس قوة وشروط عند الإنشاء. | [فتح](components/PasswordField/preview.html) |
| [OtpInput](components/OtpInput/README.md) | ستة مربعات لرمز المصادقة الثنائية، من اليسار إلى اليمين دائماً. | [فتح](components/OtpInput/preview.html) |
| [FormActions](components/FormActions/README.md) | شريط إجراءات النموذج، لاصق أسفل الشاشة. | [فتح](components/FormActions/preview.html) |
| [CommandForm](components/CommandForm/README.md) | أمر قصير بحقل أو حقلين داخل صفحة التفاصيل: إنجاز، إرجاع، اعتماد. | [فتح](components/CommandForm/preview.html) |
| [Disclosure](components/Disclosure/README.md) | أزرار إضافة تفتح نموذجها تحتها، بلا مغادرة الصفحة ولا نافذة. | [فتح](components/Disclosure/preview.html) |

### النوافذ

| المكوّن | الغرض | المعاينة |
|---|---|---|
| [EditorDialog](components/EditorDialog/README.md) | نافذة إدخال أو تعديل تُفتح فوق القائمة دون مغادرتها. | [فتح](components/EditorDialog/preview.html) |
| [ViewDialog](components/ViewDialog/README.md) | نافذة قراءة بلا نموذج: حدث تدقيق، أو سجل تغييرات، أو كلمة مرور توزيع. | [فتح](components/ViewDialog/preview.html) |
| [ConfirmDialog](components/ConfirmDialog/README.md) | نافذة تسأل قبل إرسال نموذج حسّاس، وزرّها يسمّي الإجراء. | [فتح](components/ConfirmDialog/preview.html) |
| [PreviewDialog](components/PreviewDialog/README.md) | نافذة تعرض دليلاً أو مرفقاً داخل النظام، مع التنزيل والإغلاق. | [فتح](components/PreviewDialog/preview.html) |
| [HoldConfirm](components/HoldConfirm/README.md) | تأكيد بالضغط المطوّل 1.2 ثانية لإجراء رسمي لا رجعة فيه: اعتماد، إصدار، سحب دليل، تعطيل مستخدم. | [فتح](components/HoldConfirm/preview.html) |

### التغذية الراجعة

| المكوّن | الغرض | المعاينة |
|---|---|---|
| [Alert](components/Alert/README.md) | رسالة ثابتة داخل الصفحة بأربع نبرات: `info` و`success` و`warning` و`error`. | [فتح](components/Alert/preview.html) |
| [Toast](components/Toast/README.md) | تنبيه لحظي لنتيجة إجراء اكتمل، أسفل وسط الشاشة. | [فتح](components/Toast/preview.html) |
| [EmptyState](components/EmptyState/README.md) | الحالة الفارغة لكل قائمة: تقول لماذا هي فارغة وما الخطوة التالية. | [فتح](components/EmptyState/preview.html) |
| [Skeleton](components/Skeleton/README.md) | هيكل تحميل بأبعاد المحتوى القادم، يظهر بعد 300ms من بدء الطلب. | [فتح](components/Skeleton/preview.html) |
| [Spinner](components/Spinner/README.md) | حلقة انتظار مع نص يسمّي العملية. | [فتح](components/Spinner/preview.html) |
| [ErrorPage](components/ErrorPage/README.md) | صفحة خطأ كاملة: الرمز، ثم ما حدث، ثم طريق واحد للخروج. | [فتح](components/ErrorPage/preview.html) |

### شاشات كاملة

| المكوّن | الغرض | المعاينة |
|---|---|---|
| [LoginPage](components/LoginPage/README.md) | صفحة الدخول: النموذج عند بداية السطر، ولوحة العلامة والشعار المجسّم في الجهة الأخرى. | [فتح](components/LoginPage/preview.html) |
| [FollowUpScreen](components/FollowUpScreen/README.md) | شاشة القائمة كاملة: متابعة الملاحظات كما يراها المدقق. | [فتح](components/FollowUpScreen/preview.html) |
| [FindingScreen](components/FindingScreen/README.md) | شاشة التفاصيل كاملة: ملاحظة تنتظر رد الجهة. | [فتح](components/FindingScreen/preview.html) |
| [MobileScreen](components/MobileScreen/README.md) | شاشة القائمة نفسها عند 390px، بلا ترميز منفصل. | [فتح](components/MobileScreen/preview.html) |

الأيقونات في [`icons.md`](icons.md).
