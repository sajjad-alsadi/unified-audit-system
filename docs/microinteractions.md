# التفاعلات الدقيقة (Microinteractions) — المرجع والتشغيل والتعطيل

> تاريخ الاعتماد: 2026-12-12 · الفرع: `vibe/ui-microinteractions-5ca5da` · الخطة: `tasks/plan-microinteractions.md` · نظام التصميم السلوكي: `design-system/unified-audit-system/MASTER.md`.
> قاعدة حاكمة: لا حركة تُضعف ضوابط الرقابة — التحقق والصلاحيات وCSRF وسجل التدقيق في الخادم دائماً، والواجهة إرشادية فقط.

## 0. الطبقة المشتركة

| الأصل | الموضع |
|---|---|
| مدد الحركة `--motion-fast/base/slow/max` (150/200/300/400ms) ومنحنيات `--ease-out/in/spring` | `static/css/tokens.css` |
| سلّم الطبقات `--z-topbar 20 → --z-skip 70` | `static/css/tokens.css` |
| مساعدات `reduceMotion()` و`debounce()` | `static/js/app.js` |

كل حركة في التفاعلات أدناه: `transform`/`opacity` فقط، محوَّطة بـ`prefers-reduced-motion: no-preference` أو بفحص `reduceMotion` في JS، والخروج أقصر من الدخول.

## 1. التفاعلات الأحد عشر — الموضع وطريقة التعطيل

| # | التفاعل | الموضع | التعطيل |
|---|---|---|---|
| 01 | السمة ثلاثية الحالة (فاتح/داكن/تلقائي) | زر `#theme-toggle` في `base.html` + سكربت ما قبل الرسم في `base.html` و`base_auth.html` + `app.js` | احذف زر التبديل؛ يبقى السكربت يتبع النظام. لتعطيل الانتقال: احذف قاعدة `.uas-theme-anim` |
| 02 | شريط تقدم HTMX + رفع الأدلة + ستيبر + عدّاد مهلة + أزرار تحميل | `.uas-progress` في `base.html`؛ `data-upload-progress` في `workpaper_detail.html`؛ `.uas-stepper`؛ `.uas-deadline` في صفحتي الردود؛ `data-loading`/`data-loading-label` على الأزرار | احذف العنصر/الوسم من القالب؛ كل واحد مستقل. شريط التقدم: احذف مستمعَي `htmx:beforeRequest/afterRequest` في `app.js` |
| 03 | الهياكل العظمية | `templates/components/skeleton.html` مضمّنة في القوائم الجزئية الأربع | احذف سطر `{% include ... skeleton.html %}` من القالب الجزئي |
| 04 | تغذية الإدخال (قوة كلمة المرور، عدّاد الأحرف، OTP، اهتزاز الخطأ) | `data-pw-*` على body في قالبَي المصادقة؛ `data-char-count` في نماذج الملاحظة/التوصية/الرد؛ `.uas-otp` في `base_auth` | احذف الوسم/السمة من القالب. سياسة كلمة المرور تُقرأ من `AUTH_PASSWORD_VALIDATORS` (POL-IS02) ولا تتأثر |
| 05 | الارتداد المرن المقيَّد | `overscroll-behavior:contain` على `.uas-tablewrap--sticky` و`.uas-confirm` + وحدة `uas-elastic` في `app.js` (لمس فقط) | احذف قاعدة CSS وسطر `document.querySelectorAll(".uas-tablewrap--sticky,.uas-confirm")` |
| 06 | السحب على صفوف القوائم | `data-swipe` على صفوف `مهامي` و`متابعة الملاحظات` + وحدة SWIPE في `app.js` + قاعدة CSS عند ≤640px | احذف `data-swipe` من الصفوف؛ الوحدة لا تجد هدفاً فتتوقف. لمس فقط؛ البدائل النقرية دائمة الظهور |
| 07 | الضغط المطوّل للتأكيد | `data-hold-confirm` على نماذج الإجراءات عالية الأثر (سحب دليل، إلغاء ملاحظة، تعطيل مستخدم، إعادة ضبط MFA، اعتماد/إصدار تقرير) + وحدة في `app.js` | احذف سمة `data-hold-confirm` من النموذج — يعود سلوك الإرسال المباشر مع نافذة التأكيد |
| 08 | الشريط العائم للإجراءات الجماعية | `data-bulk-toolbar` في `_my_results.html` و`engagement_detail.html` + نقاط النهاية `tasks:task_bulk_start` و`tasks:task_bulk_assign` | احذف النموذج وخانتي التحديد من القالب؛ نقاط النهاية تبقى محمية بصلاحياتها. لتعطيل الحركة: مغطاة بـreduced-motion تلقائياً |
| 09 | تغذية الجسيمات | وحدة `celebrate()` في `app.js` + وسم `celebrate` في رسائل المشاهد + مفتاح `#particles-toggle` في إعدادات المستخدم | أطفئ المفتاح من صفحة الإعدادات (محفوظ في `localStorage` بمفتاح `uas-particles=off`) أو احذف نداء `celebrate` |
| 10 | تكديس التحديد المتعدد | خانات `name="ids"` + رقاقات `.uas-chip` + وحدة التحديد في `app.js` | جزء لا يتجزأ من 08 — يُعطَّل معه. Shift/Ctrl/التحديد الكل وسطي الحالة مدمجة في الوحدة نفسها |
| 11 | انتقال الحالة الفارغة | `components/empty_state.html` بـ`variant="filtered"` و`clear_url` + حركة `.uas-empty-in` | احذف `variant="filtered"`/`clear_url` لتبقى الحالة ساكنة؛ الحركة محوَّطة بـreduced-motion |

## 2. الأمن والرقابة (ما لم يتغير)

- CSRF: كل نموذج جماعي يحمل `{% csrf_token %}` وكل طلب HTMX يمر برموز body القائمة. مُثبت باختبار `enforce_csrf_checks` (403).
- الصلاحيات: الإسناد الجماعي `task.assign` + إدارة المهمة لكل عنصر؛ بدء التنفيذ الجماعي `task.execute` + ملكية المهمة لكل عنصر. مُثبت باختبارات 403.
- سجل التدقيق: حدث لكل عنصر (`task_status_changed` / `task_updated`) — لا حدث جماعي واحد. مُثبت بعدّ الأحداث قبل/بعد.
- الحد الأقصى: 100 عنصر في الطلب (خادمياً وواجهوياً) مع رسالة مترجمة.
- MFA وPAN وسياسة كلمة المرور لم تُمس. لا بيانات حساسة في `localStorage` — فقط السمة (`uas-theme`) وطي القائمة (`uas-nav`) وتفضيل الجسيمات (`uas-particles`).

## 3. الانحرافات الموثقة عن توصيات المهارة

| القاعدة | الانحراف والسبب |
|---|---|
| السحب يكشف إجراءات (إسناد/حالة/فتح) | السحب يفتح رابط الصف فقط؛ الإسناد وتغيير الحالة يبقيان أزراراً دائمة الظهور على البطاقة اللمسية — تجنّباً لمضاعفة نماذج POST وأسطح CSRF، والبدائل النقرية/اللوحية قائمة أصلاً |
| virtualize-lists ≥50 عنصراً | الترقيم الخادمي القائم (25 صف/صفحة) بقي كما هو — HTMX والترقيم يلبيان الهدف دون تمرير افتراضي |
| قائمة Pre-Delivery Checklist للجوال | استُبدلت بقائمة تحقق مخصصة لمكتب/لوح (اختبار العروض 375/768/1024/1440) — النظام مكتبي أولاً |
| خطوتا `--stack react-native` و`--domain react` | حُذفيا من سير عمل المهارة — خاصتان بمنصات غير معتمدة |
| الجسيمات | جسيم واحد فقط في لحظات الإنجاز الفعلية، ≤12 جسيماً و≤900ms، معطّل اختيارياً — التزاما بقيد excessive-motion في بيئة رقابية |

## 4. خطة التراجع (Rollback)

النشر في الإنتاج يتولاه قسم تقنية المعلومات وفق إدارة التغيير. التراجع بأحد المستويين:

1. **تراجع كامل**: `git revert` لcommits الدفعات على `main` (دفعة مستقلة لكل تفاعل أو اثنين — يعاد بناء الاعتماد بالترتيب المعاكس: 7 ← 6 ← 5 ← 4 ← 3 ← 2 ← 1 ← الطبقة المشتركة) ثم إعادة النشر. لا هجرات قاعدة بيانات في أي دفعة، فالتراجع بلا خطوة بيانات.
2. **تراجع جزئي (بلا نشر)**: تعطيل أي تفاعل وفق جدول العمود «التعطيل» أعلاه — كل تفاعل مستقل وحذف وسم/سمة/تضمين من القالب يعيد السلوك السابق دون مساس بالبقية، وبلا مساس بالتحقق الخادمي.

## 5. الاختبارات

`tests/test_ui_microinteractions.py` (62 اختباراً معرَّفاً، تُنفَّذ 72 لأن فئة التحصين `BulkActionsHardeningTests` ترث اختبارات `BulkActionsViewTests` وتعيد تشغيلها — عدّ متحقق بـ `manage.py test tests.test_ui_microinteractions`): Theme/EmptyState/Progress/Skeleton/InputFeedback/HoldToConfirm/Particle/FloatingToolbar/BulkActions/Elastic/Swipe + حزام سلوك JS بلا اعتماديات `tests/js/app.test.js` (17 فحصاً: OTP والشريط والتحديد والسمة، يُشغَّل عبر `JsBehaviorTests` ويُتخطى إن غاب Node) + حارس الهوية `tests.test_design_system.py` (لا hex خارج tokens، لا نص غير مترجم، لا صنف غير معرف).
