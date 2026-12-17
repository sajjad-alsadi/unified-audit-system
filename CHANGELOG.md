# سجل التغييرات (CHANGELOG)

تُوثَّق في هذا الملف كل التغييرات الجوهرية في المستودع، بأحدث التغييرات أولاً.

- الصيغة مبنية على [Keep a Changelog](https://keepachangelog.com/ar/1.1.0/).
- إصدارات الوثائق (v0.x) هي إصدارات وثيقة PRD؛ وسجل تعديلاتها المفصّل في القسم 0 من [`PRD-unified-audit-system-v0.7.md`](docs/PRD-unified-audit-system-v0.7.md).
- تصنيف المشروع «محدود التداول» (PRD 12.5 و12.6).

## [غير منشور]

### حواجز اتساق الواجهة — شبكة الأمان P0-أ (`tasks/plan-ui-reimagine.md`) — 2026-12-17

#### أُضيفت
- **سجل المسارات (G3)** `tests/ui/test_route_registry.py`: يعدّد كل مسار (195) ويفشل إن وُجد مسار قابل لـGET غير مصنَّف (`tests/ui/route_kinds.py`: page/auth_page/download/data/debug) أو تصنيف متقادم أو مسار POST فقط مصنَّف صفحة؛ مسارات POST فقط (99) تُكتشف تلقائياً بمزيّن `require_POST`.
- **مدقق القوالب (G1/G2)** `tests/ui/test_template_lint.py` + `tests/ui/lint.py` + خط أساس `tests/ui_baseline.json` (ratchet بنمط `design_baseline.json`؛ التحديث: `UPDATE_UI_BASELINE=1`): `translate … as` خارج `block`، قيم تعداد خام، `th` فارغ، `type=date` الأصلي (قوالب ونماذج)، `<form>` داخل `<td>`، `<h1>` خام، جدول بلا صنف، زر بلا `data-variant`. القواعد مثبَتة بقصاصات اصطناعية، والـratchet بطفرة (إضافة مخالفة مؤقتة تفشله).
- **باني بيانات اختبارية** `tests/ui/fixtures.py`: الأدوار الستة بـMFA وجهات وخطة ومهام وأوراق عمل وملاحظات وردود وتنبيهات ومراجعات دورية وRCM وتقارير واحتفاظ ومعاملات وعيّنات، بأسماء وهمية عامة وحتمية بحسب `seed` و`scale` (للاختبارات فقط، لا يُشحن).
- **خط الأساس الحالي** (مخالفات موجودة سلفاً لا تُصلَح هنا بل تُحصى): 179 زراً بلا variant، 20 `<form>` داخل `<td>`، 11 `th` فارغاً، 7 حقول تاريخ أصلية في القوالب و7 في النماذج، 14 `<h1>` خاماً، 6 جداول بلا صنف، 4 قيم تعداد خام، و3 متغيرات `translate-as` خارج `block` (تُسبّب شارة حالة المستخدم الفارغة في `admin_users.html`).
- 37 اختباراً جديداً في `tests/ui/`. لا تغيير في سلوك التطبيق.

### تحليل المعاملات الدورية (M8-04) — 2026-12-16

#### أُضيفت
- **تطبيق `apps/txn_analysis`**: استيراد ملفات المعاملات (csv/xlsx — بحدود 10MB/100k صف) بنمط **معاينة ← التزام** idempotent: قيد فريد (مهمة، بصمة الملف SHA-256) على الدفعة ومفتاح طبيعي فريد (مهمة، مرجع، وقت، مبلغ) على السجلات.
- **حماية PAN**: فحص Luhn قبل أي حفظ (الملف الحاوي رقم بطاقة كامل مرفوض) وتقنيع المتتاليات الرقمية في الوصف (أول 6/آخر 4) قبل التخزين.
- **قواعد أربع قابلة للإصدار** (`duplicate_reference`/`amount_threshold`/`outside_hours`/`sequence_gap`): القاعدة المعتمدة مجمّدة وأي تعديل يعني إصداراً جديداً؛ **الاعتماد يفعّل** بمعتمِد ≠ منشئ (تحقق خدمة + قيد قاعدة بيانات — D-16)؛ والقواعد الافتراضية الأربع تُشحن مسوداتٍ معطّلة بترحيل بيانات (D-17).
- **المخرج «استثناء مقترح» فقط** — لا ملاحظة آلية ولا إرسال لعميل التدقيق؛ التحويل ينشئ ملاحظة مسودة بتصنيف سبب جذري إلزامي من قائمة M7-01 وتمر بدورة حياة الملاحظات.
- **شاشات**: قائمة القواعد (إنشاء/اعتماد/تعطيل)، دفعات المعاملات، نموذج الاستيراد، تفاصيل الدفعة (الصفوف الفاشلة + الاستثناءات + زر التزام بتأكيد)، وتحويل الاستثناء — ورابط «استيراد معاملات» من تفاصيل المهمة.
- **أحداث تدقيق**: `txn_import_previewed`/`txn_import_committed`/`txn_rule_version_created`/`txn_rule_approved`/`txn_rule_disabled`/`txn_exemption_converted` — بلا صلاحيات جديدة (إعادة استخدام `finding.write`/`finding.approve`؛ الإجمالي 39).
- 39 اختباراً جديداً في `tests/test_txn_analysis.py` (التقنيع والتحليل والحدود، المعاينة/الالتزام والidempotency، دورة حياة القواعد والتجميد، شحن القواعد الأربع ومنطقها بتوقيت `Asia/Baghdad` وعطلة الجمعة-السبت، التحويل والتصنيف الإلزامي، الصلاحيات وعزل auditee) + i18n للمسارين + التوثيق: `docs/specs/txn-analysis.md` و`docs/specs/README.md`.

### مكتبة قوالب RCM (M8-01/02) — 2026-12-16

#### أُضيفت
- **تطبيق `apps/rcm`**: مكتبة قوالب مصفوفة المخاطر والضوابط — `RcmTemplate` ← `RcmTemplateVersion` (حالات `draft/under_review/reviewed/approved` بمسار مغلق، وتجميد كامل بعد الاعتماد — أي تعديل يعني إصداراً جديداً عبر `new_draft_from`) مع `RcmRisk`/`RcmControl`/`RcmTestProcedure` (قرار D-17).
- **فصل المهام**: مراجع ≠ منشئ (تحقق خدمة) ومعتمد ≠ منشئ (قيد قاعدة بيانات)؛ صلاحيات `rcm.author`/`rcm.review` (head+supervisor) و`rcm.approve` (head فقط) في `seed_roles`.
- **نسخ عميق إلى المهمة**: `EngagementRisk/EngagementControl/EngagementProcedure` بمراجع `source_*` وقيود فريدة (مرة واحدة لكل نسخة ومهمة)، و`FindingControlLink` لربط الملاحظات بالضوابط المنسوخة من نفس المهمة، وربط إجراءات برنامج العمل بإجراءات الاختبار المنسوخة (حقل `WorkProgramProcedure.rcm_procedure` بترحيله).
- **شاشات**: قائمة القوالب، تفاصيل النسخة بسير الحياة والنسخ، مصفوفة الرقابة للمهمة، وتقرير إخفاق الضوابط (تجميعات قراءة فقط)، مع رابط «مصفوفة الرقابة» من تفاصيل المهمة.
- 21 اختباراً جديداً في `tests/test_rcm.py` (سير الحياة، التجميد، فصل المهام، النسخ العميق واستقلاليته، الروابط والتجميعات، الصلاحيات على العروض) + i18n للمسارين + التوثيق: `docs/specs/rcm.md` و`docs/specs/README.md`.

### أداة العينات (M8-03) — 2026-12-16

#### أُضيفت
- **تطبيق `apps/sampling`**: أسلوبان (إحصائي وحكمي) — الاختيار القابل لإعادة الإنتاج بترتيب العناصر بمقدار `SHA-256(seed ‖ معرّف العنصر)` ثم أول n مع حفظ البذرة وإصدار الخوارزمية `v1` (مستقل عن إصدار Python — بلا `random.sample`).
- **قرار D-15**: قيم مستوى الثقة وهامش الخطأ وطريقة الحجم إدخال صريح إلزامي بلا افتراضيات مثبتة؛ الواجهة تقترح 95%/5% كنص إرشادي لا يُحفظ قبل اختيار المستخدم.
- **ملف المجتمع (csv/xlsx)**: حدود الحجم (10MB) والصفوف (100k) والتوقيع الرقمي والضغط الزائد، وفحص PAN/Luhn قبل أي حفظ — لا يُخزَّن سوى معرّفات العناصر المختارة بترتيبها وبصماتها، وقيد فريد (مهمة، بصمة الملف).
- **سجل إلحاقي غير قابل للتعديل** (رفض التعديل والحذف على مستوى النموذج والخدمة) + حدث تدقيق `sampling_executed` + زر «التحقق من إعادة الإنتاج»، وصلاحية `sampling.execute` (head+supervisor، auditor ضمن المهام المسندة — الإجمالي 39) ورابط «تنفيذ عينة» من تفاصيل المهمة.
- 28 اختباراً جديداً في `tests/test_sampling.py` (التحليل والحدود وPAN، حتمية الخوارزمية وإعادة الإنتاج، D-15، الإلحاقية، الصلاحيات وعزل auditee، أحداث التدقيق) + i18n للمسارين + التوثيق: `docs/specs/sampling.md` و`docs/specs/README.md`.

### حزمة التقرير الإداري (M7-03) — 2026-12-16

#### أُضيفت
- **نوع تقرير `management_pack`** («حزمة التقرير الإداري») عند الطلب في `ReportType` والكتالوج، وقيمة مستلم `internal_audit_head` («رئيس التدقيق الداخلي») في `RecipientEntity` مع ترحيل choices (قرار D-14).
- **خدمة `apps/reports/management_pack.py`**: PDF موحّد من مصادر الحساب القائمة بلا إعادة احتساب — الملخص التنفيذي، مؤشرات §4.7 مقابل حدود التحمل، الملاحظات الجوهرية المفتوحة بأعمارها، المتأخرات (تجاوزت `closure_due_date`)، الخطة السنوية (سنة الحزمة وY+1 — ربط لا نسخ)، ورسوم M7-02 الثلاثة بلوحة `PDF_PALETTE` في قالب `templates_pdf/reports/management_pack_pdf.html` بترويسة وتذييل «محدود التداول».
- **توليد وتوزيع بإجراء واحد بقيادة `report.distribute`** داخل معاملة واحدة: نسخة `ReportVersion` جديدة مرقّمة ببصمة SHA-256 (append-only — لا استبدال صامت) + تسجيل توزيع عبر `reports.distribution` الحالي (المستلم رئيس التدقيق الداخلي، كلمة المرور مشفَّرة تظهر مرة واحدة، حماية pikepdf عند التنزيل) + حدثا سجل التدقيق `management_pack_generated` و`report_distributed`.
- **شاشة `reports:management_pack`**: معاينة محتويات الحزمة + نموذج التوليد والتوزيع + سجل النسخ والتوزيعات، ورابط من لوحة المؤشرات لحامل `report.distribute`؛ ونوع الحزمة مستثنى من نموذج إنشاء التقارير العام (تُنشأ حصريًا من شاشتها).
- **توحيد تسميات المؤشرات**: `apps/reports/labels.py` (REGULATORY/PERFORMANCE) مشتركة بين لوحة المؤشرات والحزمة.
- 19 اختبارًا جديدًا في `tests/test_management_pack.py` (تطابق مؤشرات `compute_kpis`، الجوهرية والمتأخرات والخطط، لوحة PDF، التوليد append-only، الصلاحيات، حماية كلمة مرور التنزيل عبر pikepdf، اختبار PDF مشروط بتوفر WeasyPrint) + i18n للمسارين + التوثيق: `docs/specs/reporting.md` §3.4 و`docs/specs/README.md`.
### تصنيف الأسباب الجذرية ومؤشرات التكرار (M7-01) — 2026-12-16

#### أُضيفت
- **قائمة مرجعية `RootCauseCategory`** (`code`/`name_ar`/`name_en`/`is_active`) في `apps/findings` بذرًا بهجرة بيانات: أفراد (`individuals`)، إجراءات (`procedures`)، أنظمة (`systems`)، حوكمة (`governance`)، و«غير مصنف» (`unclassified` — للسجلات التاريخية فقط، بلا اختيار من الواجهة).
- **حقل `Finding.root_cause_category`** (FK/PROTECT) إلزاميًا عند الإنشاء والاستيراد (قرار D-12): رفض الإنشاء بلا تصنيف أو بـ«غير مصنف»؛ السجلات التاريخية أُسند إليها «غير مصنف» بهجرة دون تغيير نص `cause`، وتُصنَّف عند أول تعديل محفوظ عبر نموذج التحرير. يبقى `Finding.cause` نصاً حراً.
- **عمود `root_cause_category` إلزامي** في قالب استيراد الملاحظات `reports.importer` (يقبل رموز الفئات الأربع) مع تحقق الصفوف وإسناد القيمة عند الإنشاء والتحديث وتسجيلها في أحداث التدقيق.
- **مؤشرات التكرار بالاستعلام (قرار D-13)**: `apps/findings/services.py::repeat_counts` — لكل (الجهة المرتبطة، التصنيف): عدد مرات التكرار (`is_repeat=True`) ونسبة التكرار بالمعادلة الموثقة في `docs/specs/findings-recommendations.md` §7، مع إبقاء قيد منع سلاسل التكرار وعرض التصنيف في صفحة تفاصيل الملاحظة.
- 19 اختباراً جديدًا في `tests/test_root_cause_taxonomy.py` + التوثيق: `docs/specs/findings-recommendations.md` §7 و`docs/specs/README.md` والترجمات في `locale/en`.


### رسوم KPI بصيغة SVG بلوحتَي ألوان (M7-02) — 2026-12-16

#### أُضيفت
- **مولّد `apps/reports/charts.py`**: دوال نقية (`bar_chart`/`line_chart`) تعيد SVG نصياً بلوحة ألوان مُمرَّرة — لوحة الواجهة `UI_PALETTE` بقيم `var(--…)` من `tokens.css` (بلا `style=` ولا hex)، ولوحة PDF `PDF_PALETTE` بقيم قالب `templates_pdf` والخط `Noto Naskh Arabic`.
- **إتاحة وRTL**: كل رسم `role="img"` + `<title>/<desc>` بمعرّفات فريدة + `aria-labelledby` + جدول بديل من نفس البيانات + ترتيب من اليمين في RTL، والفترات الخالية بملاحظة «لا بيانات» وقيم `None` بـ«—».
- **تطابق الأرقام**: الرسم والجدول البديل والتصدير من `compute_kpis`/`compute_periodic_review_summary` نفسها؛ نقاط الرسم تحمل `data-value` يُختبَر تطابقه (اختبارات مخصصة).
- **دمج لوحة المؤشرات**: ثلاثة رسوم (مؤشرات الأداء النسبية، اتجاه الملاحظات عالية الخطورة، الاتجاه الشهري للقيود الدورية) مع جداولها البديلة في المسارين `ar/en`.
- 19 اختبارًا جديدًا في `tests/test_kpi_svg.py` (بنية الإتاحة، لوحتان بلا hex، تطابق الأرقام، RTL/LTR، فترات خالية وحدية، تهريب النصوص، اختبار PDF عربي مشروط بتوفر WeasyPrint) + التوثيق: `docs/specs/reporting.md` §5 و`docs/specs/README.md`.

### التقرير السنوي للتدقيق الداخلي والرأي المهني المستقل (M6-06 — PR 8) — 2026-12-16

#### أُضيفت
- **نوع تقرير `annual_internal_audit`** («التقرير السنوي للتدقيق الداخلي») في `ReportType` وكتالوج التقارير (دورية سنوية، مستلمه المدير المفوض، PDF) مع ترحيل choices.
- **نموذج `AnnualAuditOpinion`**: الرأي المهني المستقل — نص يدوي بالكامل لا يُولَّد آليًا (OneToOne مع التقرير: `body`/`prepared_by`/`approved_by`/`approved_at`)؛ الرأي المعتمد مُجمَّد بلا تعديل.
- **قيد الحالة (D-08):** لا يُعتمد التقرير السنوي (`under_review → approved`) دون رأي مهني مكتمل ومعتمد؛ فصل المهام **معتمد ≠ مُعِدّ** بقيد قاعدة بيانات وتحقق خدمة (اعتماد المالك الخيار ب — بلا صلاحيات جديدة: الكتابة عبر `report.create` والاعتماد عبر `report.approve`).
- **مؤشرات §4.7 كاملة** (`compute_kpis(year, quarter=None)`) والرأي المعتمد وخطة السنة التالية في القسم السنوي من قالب PDF — تُثبَّت بلقطة النسخة الصادرة الموقّعة `sha256` عبر `ReportVersion` (append-only).
- **خطة السنة التالية:** عرض علاقة `AnnualPlan` الفعّالة لسنة Y+1 في التفاصيل وPDF (ربط لا نسخ) مع «غير مرتبطة» عند الغياب.
- **مسارات وشاشة:** `reports:annual_opinion_write` (نموذج الرأي) و`reports:annual_opinion_approve` + قسم الرأي وخطة Y+1 في تفاصيل التقرير؛ أحداث سجل التدقيق `annual_opinion_saved`/`annual_opinion_approved`.
- 17 اختبارًا جديدًا في `tests/test_annual_report.py` + التوثيق: `docs/specs/reporting.md` §3.3 وكتالوج §3.1 و`docs/specs/README.md`.
### سير عمل الإتلاف وسجل الإتلاف الإلحاقي (M6-03b — PR 7) — 2026-12-16

#### أُضيفت
- **نماذج سير الإتلاف** في `apps/retention` (قرارات D-18..D-21 المعتمدة 2026-12-16): `DestructionRequest` (طلب دفعة كاملة لكل مهمة مع قيد جزئي يمنع طلبًا نشطًا ثانيًا وانتقالات حالة مقيدة)، `DestructionRequestItem` (لقطة بنود الطلب)، و`DestructionRecord` (سجل إتلاف دائم **إلحاق فقط** — يمنع التعديل والحذف على مستوى الكائن وعبر محفّز PostgreSQL `retention_destruction_record_append_only`).
- **خدمة `apps/retention/destruction.py`**: فصل المهام الثلاثي (الطالب ≠ المعتمد ≠ المنفّذ)؛ الطلب بمعاملة واحدة مع لقطة البنود المؤهلة؛ إعادة تحقق إجبارية قبل الاعتماد والتنفيذ (الفئة، الأهلية الزمنية، الحجوزات الرقابية المباشرة وغير المباشرة، الحالة، وجود البند)؛ التنفيذ ينشئ سجلًا لكل بند ثم يحذف صلبًا عبر queryset بترتيب الأبناء أولًا (تجاوز `delete()` الملغاة وPROTECT) بمعاملة واحدة تتراجع كاملة عند أي فشل، ثم يحذف الملفات الفيزيائية بعد إتمام المعاملة (`transaction.on_commit`) بـ `method="hard_delete_db_and_media"`؛ كل خطوة تُسجَّل في سجل التدقيق (`destruction.request/approve/reject/execute`).
- **صلاحية `retention.approve_destruction`** لـ `head` فقط (الإجمالي 35) في `seed_roles.py` ومصفوفة PRD 9.2 والصفوف الثابتة للاختبارات؛ باقي الأدوار بلا صلاحيات جديدة (D-18).
- **شاشات ومسارات (7)**: طلبات الإتلاف، السجل الإلحاقي، إنشاء الطلب من سجل الاحتفاظ لكل مهمة مؤهلة، وأفعال الاعتماد/الرفض (بسبب إلزامي)/التنفيذ — كلها محمية بـ `retention.review` إلا الاعتماد والرفض (head فقط)؛ روابط تنقل مشروطة بالصلاحية.
- 27 اختبارًا جديدًا في `tests/test_retention_destruction.py` (اللقطة، الأهلية، الحجوزات، فصل المهام، الاعتماد والرفض، التنفيذ والحذف الصلب والملفات الفيزيائية والتراجع الكامل، الإلحاقية، الشاشات والصلاحيات) + اختبار seed للمصفوفة.
- التوثيق: `docs/specs/retention.md` (أقسام 03b: نموذج البيانات، الخدمة، المسارات، مصفوفة الثلاثي، معايير القبول)، `docs/deployment.md` §3.7.1 (أثر الإتلاف على النسخ الاحتياطية — D-21)، `docs/specs/README.md`.

### سجل الاحتفاظ — قراءة فقط (M6-03a — PR 6) — 2026-12-16

#### أُضيفت
- **تطبيق `apps/retention`** بنموذج `RetentionCategory` تُبذر فئاته بترحيل بيانات وفق PRD §8.5 (قرارات D-04/D-05 المعتمدة 2026-12-16): `audit_log` دائم بلا إتلاف، `findings_responses` و`workpapers_evidence` 10 سنوات من إقفال المهمة، `reports` 10 سنوات من الصدور دون إتلاف (D15)، `destruction_register` دائم.
- **اكتشاف مرشحي الإتلاف قراءة فقط** `build_candidates`: من المهم المكتملة عبر سلاسل العلاقات (`WorkProgram → Procedure → Workpaper → EvidenceFile`، `Finding → Recommendation → FollowupRound`، `Finding → Response → Attachment`)، بلا أي حذف أو حذف تلقائي أو مسار حذف.
- **القاعدة المحافظة (§8.2):** لا يُقترح للإتلاف أي سجل داخل مهمة فيها ملاحظة ذات حجز رقابي فعّال (`regulatory_hold` بلا رفع) ولا أي سجل يرتبط بها؛ رفع الحجز يُعيد الأهلية.
- **صفحة `GET /retention/register/`** بصلاحية `retention.review` (head كاملًا؛ supervisor/auditor قراءة — دون صلاحية جديدة) تعرض الفئات والمدد والمرشحين مع تواريخ الأهلية والحجوزات الرقابية المستثناة، مع رابط تنقل وأيقونة `archive`.
- **صلاحية `retention.review`** في `seed_roles.py` ومصفوفة PRD 9.2 والصفوف الثابتة للاختبارات (test_seeds/test_role_matrix/test_rbac_and_audit).
- 20 اختبارًا جديدًا: `tests/test_retention_register.py` (الفئات، الصلاحيات، الحجز المباشر/غير المباشر/المرفوع، العلاقات التابعة، اختلاف الفئات، لا حذف تلقائي، العرض ar/en) و`tests/test_seeds.py` (منح retention.review للأدوار الثلاثة فقط).
- التوثيق: `docs/specs/retention.md` (جديدة، تشمل رسم العلاقات الإلزامي وقرارات 03b) و`docs/specs/README.md`.

### لوحة الصحة التشغيلية (M6-05 — PR 5) — 2026-12-15

#### أُضيفت
- **صفحة `GET /ops/health/`** قراءة فقط لدور `sysadmin`: تعرض حالة كل مكوِّن مراقبة (`OpsStatus`) مع وقت آخر مراقبة والمصدر والوصف القصير؛ غياب البيانات يُعرض `unknown` (غياب البيانات ≠ نجاح) والفشل لا يُعرض سليمًا.
- **عتبات القِدَم (D-10):** تجاوز عتبة المكوِّن (`ntp` ساعة، `backup`/`notifications_scan`/`clamav` 26 ساعة، `audit_chain` 8 أيام، `restore_test` 32 يومًا) يجعل الحالة المعروضة `unknown` مع وسم «قِدَم» حتى لو كانت الحالة المسجَّلة `ok` أو `failed`.
- **صلاحية `system.health_view`** في `seed_roles.py` لدور `sysadmin` فقط (D-11، مصفوفة PRD 9.2) — ضمن `ADMIN_PERMISSIONS` فلا تتسرب لأي دور آخر، والأمر يسحب أي منح خارج المصفوفة.
- رابط تنقل «الصحة التشغيلية» في قسم «الإدارة والرقابة» مشروط بالصلاحية، مع أيقونة `heart-pulse` وشارات `badge` جديدة (`success`/`warning`) بجانب `destructive` القائمة.
- 14 اختبارًا جديدًا: `tests/test_health_dashboard.py` (13 — الصلاحيات، غياب البيانات، الفشل، الشيخوخة، العرض ar/en، رابط التنقل) و`tests/test_seeds.py` (منح sysadmin فقط).
- التوثيق: `docs/specs/ops.md` §6، `docs/deployment.md` §3.12، `docs/specs/README.md`.

### التحقق من سلسلة التدقيق وسلامة الأدلة بعد الاستعادة (M6-04 — PR 4) — 2026-12-15

#### أُضيفت
- **أمر إدارة `verify_media_integrity`** في `apps/core`: مطابقة SHA-256 لكل ملف أدلة (`EvidenceFile`) ومرفق استجابة (`ResponseAttachment`) مع القيمة المخزنة في قاعدة البيانات بالبث (مقاطع 1MiB)، **بما فيها الصفوف الملغاة منطقيًا** (`is_deleted=True` — لا يوجد حذف فعلي للملفات في الشيفرة)، للقراءة فقط (لا كتابة على أي نموذج ولا أحداث تدقيق ولا إشعارات)، ويفشل برمز خروج 1 مع سرد المشاكل (المسار النسبي + معرّف الصف) عند أي ملف مفقود أو معدَّل.
- **تمديد `scripts/restore_test.sh`**: بعد نجاح استعادة psql تُنشأ شبكة Docker مؤقتة معزولة (`uas-restore-net-<pid>`) وترتبط بها حاوية القاعدة بـ alias `db`، ثم تُشغَّل صورة التطبيق (`RESTORE_WEB_IMAGE` أو الحلّ من `docker compose images -q web`) مع ربط الأدلة المستخرجة للقراءة فقط لتنفيذ `check_audit_chain` ثم `verify_media_integrity` على القاعدة المستعادة؛ تفصيل النجاح يصبح `chain=ok media=ok`، وإزالة الشبكة في cleanup.
- **حماية المساحة موثّقة** في `docs/deployment.md` §3.8: فحص df الحالي (الأرشيف + المجموع غير المضغوط مقابل المساحة الحرة قبل استخراج الأدلة) أصرم من قاعدة «ضعف حجم الأرشيف» في خارطة الطريق — وُثّق دون تكرار.
- **قاعدة أي نقص = فشل** موثّقة: فشل أي خطوة (تجزئة، استعادة، سلسلة، أدلة، مساحة) يُفشل الاختبار الكامل ويسجَّل سببه عبر `record_ops_status`.
- 12 اختبارًا جديدًا: `tests/test_verify_media_integrity.py` (نجاح العدّادات، عبث، ملف مفقود، مرفق معدَّل، تحقق الملغاة منطقيًا، للقراءة فقط) و`tests/test_restore_verification_wiring.py` (ربط السكربت والتوثيق).
- خطّتا `tasks/plan-backup-restore-chain-verification.md` و`tasks/todo-backup-restore-chain-verification.md`.

#### غُيِّرَت
- `docs/deployment.md` §3.8: خطوتا التحقق الجديدتان على النسخة المستعادة + قاعدة أي نقص = فشل.
### وحدة الحالة التشغيلية `ops` مع تغذية من السكربتات والفحوص (M6 — PR 2) — 2026-12-15

#### أُضيفت
- **تطبيق جديد `apps/ops`** مع نموذج `OpsStatus`: صف وحيد لكل مكوِّن مراقبة يحمل الحالة (سليم/فشل/غير معروف)، والمصدر، وصفاً قصيراً، ووقت آخر مراقبة. المكوِّنات: `backup`، `restore_test`، `audit_chain`، `ntp`، `notifications_scan`، و`clamav` (محجوز لـ PR 3).
- **أمر إدارة `record_ops_status`**: تسجيل من المضيف أو أي مصدر برفض صريح (`CommandError`) للمكوِّنات والحالات غير المعروفة دون أي كتابة.
- **خدمة `record_status`**: upsert الصف الوحيد داخل معاملة واحدة مع كتابة حدث تدقيق `ops_status_recorded` باسم `system`، ومعالم `audit=False` لتسجيل مكوِّن `audit_chain` دون تلويث السلسلة الذي يفحصه الفحص نفسه.
- **سكربت جديد `scripts/ntp_check.sh`**: يقرأ `chronyc tracking` ويسجل مزامنة الوقت كل 15 دقيقة وفق التوثيق الجديد في `docs/deployment.md` (§3.12).
- 18 اختبارًا جديدًا في `tests/test_ops_status.py`: الأمر والرفض الصريم وupsert الصف وحدث التدقيق وتسجيل المصادر المدمجة وتوصيل السكربتات.
- خِطّتا `tasks/plan-ops-status-feed.md` و`tasks/todo-ops-status-feed.md`.

#### غُيِّرَت
- **`check_audit_chain`**: يسجّل حالة `audit_chain` سليماً (`events=N`) أو فاشلاً (`reason=chain_broken ...`) بعد كل فحص، مع الحفاظ على رسالتي الخطأ المتميزتين (عدم تطابق prev_hash / entry_hash mismatch).
- **`notifications_scan`**: يسجّل نجاح المسح مع العدادات أو فشله مع نص الخطأ قبل إعادة رفع الاستثناء.
- **`scripts/backup.sh`**: يسجّل `ok` بعد إكمال النسخة و`failed` عبر مصيد الخروج عند الفشل.
- **`scripts/restore_test.sh`**: يسجّل من جانب الإنتاج نتيجة الاختبار المعزول مع RTO المقاس.
- **docs/deployment.md**: قسم جديد §3.12 للحالة التشغيلية وجدولة `ntp_check.sh`.
- **AGENTS.md** (§1): عدد التطبيقات المنفذة 14→15 بإضافة `ops`.
- **docs/specs/README.md**: صف الوحدة 15 من ⏳ إلى ✅ مرتبطاً بـ `ops.md`.

#### وُثِّقَت
- 12 نصَّ واجهة جديدًا في `locale/en/LC_MESSAGES/django.po` مع تجميعها (1634 مدخلة).
- مواصفة جديدة `docs/specs/ops.md` (v1.0): نطاق الوحدة، نموذج `OpsStatus`، عقد الأمر والخدمة، ومعايير القبول.

#### نتائج التحقق (2026-12-15)
- `python manage.py test tests.test_ops_status tests.test_auditlog_chain`: ناجحة باكملها باستثناء اختبار PostgreSQL المخصص للمحفِّز (متخطى على SQLite).
- مفرقات `check` و`makemigrations --check --dry-run` نظيفة، والحزمة الكاملة ناجحة.

### تنبيهات سعة التخزين 70%/85% مع فجوة إعادة التسلح ولوحة آخر فحص (M6-02 / PR 1 من M6) — 2026-12-15

#### أُضيفت
- **نموذج `StorageCapacityState`** في `apps/notifications/models.py`: صف فريد لكل مكوِّن (`component`، افتراضي `media` — جاهز لتغذية pgdata/النسخ الاحتياطي في PR 2) يوثِّق آخر قراءة (بايتات، نسبة، أوقات الفحص/النجاح) وآخر حالة (`ok`/`failed`) وآخر مستوى تنبيه (`none`/`70`/`85`) وآخر خطأ.
- **3 أحداث تنبيه جديدة**: `storage_capacity_warning` (تجاوز 70%) و`storage_capacity_critical` (تجاوز 85%) و`storage_capacity_check_failed` (فشل فحص السعة — عند الانتقال ok→failed فقط).
- **فحص دوري `scan_storage_capacity`** في `apps/notifications/scan.py` يعمل ضمن `run_scan` (يصل إليه cron عبر `notifications_scan` دون جدولة جديدة): قياس `shutil.disk_usage` على `MEDIA_ROOT`، وآلة حالة بعتبتَي 70%/85% مع **فجوة إعادة تسلح 5 نقاط مئوية (D-09)** — إعادة إطلاق تنبيه 70% بعد الهبوط إلى أقل من 65% وتنبيه 85% بعد الهبوط إلى أقل من 80%، والتصعيد 70→85 يُطلق الحرج فقط؛ فشل القراءة يُسجَّل `failed` مع تعهير القيم (بلا قيم مضلِّلة) وتنبيه فشل واحد لكل انتقال.
- **لوحة آخر فحص للسعة** في أعلى قائمة `/notifications/` لـ sysadmin فقط: النسبة والمستوى ووقت الفحص عند النجاح، و«فشل الفحص» دون قيم عند الفشل.
- **معامل `force=True`** لخدمة `notify()` يتجاوز قيد التفرّد لأحداث آلة الحالة التي يُسيطر على تكرارها بالانتقالات (تستثنى أحداث السعة من التفرّد `due_date=None` الدائم).
- 20 اختبارًا جديدًا في `tests/test_storage_capacity.py` تغطي العتبات وحدودها، والتصعيد، وإعادة التسلح (65/80)، ومنع التكرار، وفشل الفحص، واللوحة لـ sysadmin وغيره، والمسارين ar/en.
- خِطّتا `tasks/plan-storage-capacity-alerts.md` و`tasks/todo-storage-capacity-alerts.md`.

#### غُيِّرَت
- **docs/specs/notifications.md**: ترقية إلى v1.1 — قسم `storage_capacity_state` (§2.2)، وأحداث السعة الثلاثة في كاتالوج §3، وقواعد D-09، ولوحة آخر فحص في §4.
- **docs/specs/README.md**: توثيق توسعة v1.1 في صف الوحدة 12.
- **tasks/decisions-m6-m8.md**: إغلاق D-09 (فجوة إعادة التسلح = 5 نقاط مئوية — الخيار المقترح المُعتمد).

#### وُثِّقَت
- 11 نصَّ واجهة جديدًا في `locale/en/LC_MESSAGES/django.po` مع تجميعها (1622 مدخلة)، مُختبَرة على المسارين `ar`/`en`.

#### نتائج التحقق (2026-12-15)
- `python manage.py test tests.test_storage_capacity`: 20/20 ناجحة.
- الحزمة الكاملة و`check` و`makemigrations --check --dry-run`: راجع بند نتائج التحقق في PR.

### تحديث الوثائق المتقادمة: قائمة التطبيقات في AGENTS §1 وصفوف المواصفات المخططة (M0-01 / البند 0.9) — 2026-12-15

#### وُثِّقَت
- **AGENTS §1**: تحديث قائمة التطبيقات المنفذة من 10 إلى القائمة الكاملة الـ 14 المطابقة لـ `INSTALLED_APPS` في `config/settings.py` (`core`, `auditlog`, `accounts`, `universe`, `planning`, `engagements`, `tasks`, `workpapers`, `findings`, `responses`, `notifications`, `reports`, `periodic_review`, `settings_i18n`)، وحذف عبارة «لا تبحث عن `reports`/`notifications` (لم تُبنَ بعد)» المتقادمة.
- **docs/specs/README.md**: إضافة صف ⏳ «مخططة» لوحدة `ops` (الوحدة الجديدة الوحيدة في M6–M8 — PR 2 من M6) بعد الصف 14، مع ملاحظة أن مواصفتها تُكتب عند بدء مهمتها وفق المتطلبات المشتركة (§7 من خارطة الطريق) وأن بقية أعمال M6–M8 امتدادات على مواصفات الوحدات القائمة.
- خطتا `tasks/plan-update-stale-docs.md` و`tasks/todo-update-stale-docs.md`.

#### نتائج التحقق (2026-12-15)
- توثيق فقط (لا شيفرة ولا هجرات): `python manage.py check` و`makemigrations --check --dry-run` نظيفتان، وقائمة AGENTS §1 مطابقة حرفيًا لـ `INSTALLED_APPS`.

### تعديل PRD إلى v0.7: اعتماد D-02 وتفصيل D11 وتسجيل صلاحيات M6/M7 وعتبات التنبيه (M0-01 / البند 0.8) — 2026-12-15

#### غُيِّرَت
- **الوثيقة**: إعادة تسمية `docs/PRD-unified-audit-system-v0.6.md` إلى `PRD-unified-audit-system-v0.7.md` مع تحديث الترويسة («الحالة: v0.7») وجدول §0 («الإصدار: 0.7») وإضافة صف سجل التعديلات `0.8 — 2026-12-15`، وتحديث جميع مراجع اسم الملف في README وAGENTS وCLAUDE وPRODUCT وdocs وtasks.
- **فحص البرمجيات الخبيثة (D-02/D-03)**: قرار س11.1 الجديد في PRD — ClamAV عبر مقبس INSTREAM (لا اعتمادات Python جديدة) على مسارات الرفع غير الموثوقة الثلاثة (`workpapers.EvidenceFile` و`responses.ResponseAttachment` و`reports.ReportImportBatch.source_file`)، وحالات `pending_scan → clean|infected|scan_failed`، وعدم توافر الملف — بما فيه حزمة `engagement_bundle` والتصديرات — إلا في `clean`، و`legacy_unscanned` للملفات السابقة بقراءة بتحذير ثم فحص دفعي رجعي، ومهمة `scan_pending` دورية، وإلغاء صريح لقرار SEC-003 (توثيق فقط؛ التنفيذ في PR3 مشروط بموافقة تقنية المعلومات).
- **تفصيل D11**: قرار س8.5 الجديد — فئات سجل الاحتفاظ ومُدَّة الاحتفاظ ونقطة البدء والجهة الموافقة وسياسة الإتلاف بفصل مهام (الطالب ≠ المعتمد ≠ المنفِّذ) وفق POL-IS05؛ وتُعتمد القيم النهائية عند بدء M6-03a (D-04..D-07).
- **صلاحيات 9.2**: 8 صفوف جديدة بتوزيع مبدئي مع ملاحظة اعتماد التوزيع النهائي عند بدء كل مهمة: `system.health_view` (sysadmin فقط)، `retention.review`، `retention.approve_destruction` (head فقط)، `report.opinion_write` (head فقط)، `rcm.author`/`rcm.review`/`rcm.approve` (لا يعتمد المنشئ قالبَه)، `sampling.execute`.
- **تنبيهات السعة (قرار س11.2)**: تنبيه عند أول تجاوز 70% وتصعيد عند أول تجاوز 85%، وإعادة تسلح بفجوة هسترة تُعتمد في D-09، ومصدر القياس `shutil.disk_usage` على `MEDIA_ROOT` (وحدة الوسائط فقط؛ pgdata والنسخ الاحتياطي عبر تغذية الحالة PR 2)، والمستلمون دور `sysadmin`، وفشل القياس يُسجَّل تشغيليًا بلا قيمة مضلِّلة، وعتبات حداثة لكل مكوّن تُعتمد في D-10.
- **القرارات**: إغلاق D-02/D-03 في `tasks/decisions-m6-m8.md`.

#### وُثِّقَت
- خطتا `tasks/plan-prd-v0.7.md` و`tasks/todo-prd-v0.7.md`.

#### نتائج التحقق (2026-12-15)
- `python manage.py check` و`makemigrations --check --dry-run`: نظيفة (وثيقة فقط — لا كود ولا هجرات).
- `grep -rn "PRD-unified-audit-system-v0.6"`: صفر إشارات متبقية.
### مراجعة سطرية لـ apps/accounts/views.py وإحكام الخروج بـ POST فقط (M0-01 / البند 0.7) — 2026-12-15

#### أُصلحت
- **تحصين (منخفض)**: كان `logout_view` العرض المُغيِّر الوحيد بلا `@require_POST` — أي أن GET على `/logout/` كان يُنهي الجلسة دون توكن CSRF (خروج قسري عبر رابط/صورة خارجية). أُضيف `@require_POST`؛ كل القوالب تستخدم أصلاً نموذج POST مع `{% csrf_token %}` ولا يعتمد أي كود على GET. اختبار TDD جديد في `tests/test_logout_view.py`: GET → 405 (فشل أحمر: 302 ≠ 405) وPOST ينهي الجلسة.

#### وُثِّقَت
- **المراجعة السطرية الكاملة (799 سطراً)** في `tasks/review-accounts-views.md`: لا مخالفات لـ AGENTS §5 — كل العروض الحساسة بصلاحيات مسمّاة (`users.manage`/`mfa.reset`)، فصل مهام ثلاثي في طلبات الوصول، أقفال صفوف وذرّية في مسارات TOTP/الاسترداد/إعادة الضبط، تدقيق شامل. ملاحظتان غير مانعتين موثَّقتان بلا تغيير: عدّادات فشل الاسترداد في `mfa_recovery_codes` بلا قفل صف (سباق محدود الأثر على حساب المستخدم نفسه)، ومسافة بادئة تجميلية في `_apply_password_change`.

#### نتائج التحقق (2026-12-15)
- اختبار TDD: `tests/test_logout_view.py` فشل قبل الإصلاح (GET أعاد 302) ونجح بعده.
- `DEBUG=1 SECRET_KEY=test python manage.py test tests`: **Ran 1364 tests — OK (skipped=13)** — الإسقاطات المحلية فقط (اختبارات PostgreSQL دون `POSTGRES_*`).

### توثيق تحقق تشغيل اختبارات PostgreSQL التكاملية في CI (M0-01 / البند 0.6) — 2026-12-15

#### وُثِّقَت
- **التحقق من البند 0.6**: وظيفة `tests-postgres` قائمة في `.github/workflows/tests.yml` (خدمة `postgres:16-alpine` مثبّتة الdigest مع `UAS_TEST_POSTGRES_*`) وتُنفِّذ اختبارات التكامل في `tests/test_db_privileges.py` فعلياً — في تشغيل main الأخير (دمج PR #98): الأربعة تظهر `skipped` في وظيفة `tests` (sqlite، السلوك المتوقع بلا `UAS_TEST_POSTGRES_HOST`) وتظهر `ok` في `tests-postgres`، والمجموع **Ran 1362 tests — OK** بلا تخطٍّ لصنف التكامل. ملاحظة تصحيحية: القائمة ذكرت 3 اختبارات والعدد الفعلي 4 (`test_app_role_can_insert_but_not_update_or_delete`، `test_deploy_check_clean_for_limited_app_role`، `test_deploy_check_flags_superuser_runtime_account`، `test_append_only_trigger_blocks_even_the_owner`). لا تغيير في الشيفرة أو الworkflow — التوثيق والأدلة في `tasks/plan-verify-postgres-ci.md` و`tasks/todo-verify-postgres-ci.md`.

### تحصين سكربت اختبار الاستعادة: فحص مساحة قبل الاستخراج وذيل سجل الأدوار (M0-01 / البند 0.5) — 2026-12-14

#### غُيِّرَت
- **فحص مساحة قبل الاستخراج**: يُجمع الآن الحجم الكلي غير المضغوط لمدخلات أرشيف الأدلة من `media.sizes` ويُقارن مع المساحة المتاحة على نظام ملفات مجلد العمل (`df -Pk`) قبل أي كتابة؛ المطلوب = الحجم غير المضغوط + حجم الأرشيف، ويفشل اختبار الاستعادة مبكراً برسالة واضحة إن لم تكفِ المساحة بدل امتلاء القرص في منتصف الاختبار.
- **ذيل سجل إنشاء الأدوار**: مخرجات خطوة إنشاء أدوار الاستعادة (`RESTORE_OWNER`/`RESTORE_APP_USER`) تُسجَّل في `roles.log` وعند الفشل يُعرض آخر 20 سطراً على stderr قبل رسالة الفشل — بنفس نمط خطوة استعادة قاعدة البيانات، بدل إصبار المخرجات إلى `/dev/null`.

#### نتائج التحقق (2026-12-14)
- `sh -n scripts/restore_test.sh`: بنية سليمة، وتبقى POSIX sh بلا اعتماديات جديدة.
- محاكاة منطق حساب المساحة محلياً: اجتياز على قرص سعتها كافية، ورفض صحيح على قرص مُحرَّض على النفاد.
- التشغيل الفعلي يتطلب Docker ونسخة احتياطية إنتاجية — الفحص الميداني في الدورة الشهرية وفق `docs/deployment.md`.



### حارس ضبط علامة الاستيراد التاريخي للملاحظات (M0-01 / البند 0.4) — 2026-12-14

#### غُيِّرَت
- **حارس سلامة بيانات**: أصبح ضبط `Finding.historically_imported` عبر `save()` مرفوضاً (`ValidationError`) خارج سياق `allow_historical_import()` — إنشاء ملاحظة تحمل العلامة أو انتقالها من غير مستوردة إلى مستوردة يمرّان فقط داخل السياق، بينما يبقى تصفيرها مسموحاً في كل الأحوال. السياق مبني على `contextvars` لسلامة الخيوط، و`commit_batch` في `apps/reports/importer.py` يغلِّف معاملته به صراحةً ليكون مسار استيراد التقارير هو المنفِّذ الوحيد المصرَّح له. لا هجرة مخططات (لا تغيير على مستوى قاعدة البيانات).

#### نتائج التحقق (2026-12-14)
- اختبار TDD: أربعة اختبارات جديدة في `tests/test_findings_models.py` فشلت قبل التنفيذ (ImportError للسياق غير الموجود، ثم غياب الرفض) ونجحت بعد التنفيذ.
- `DEBUG=1 SECRET_KEY=test python manage.py test tests`: **Ran 1352 tests — OK (skipped=13)** — الإسقاطات المحلية فقط (اختبارات PostgreSQL دون `POSTGRES_*`).
- `manage.py check` و`check --deploy` و`makemigrations --check --dry-run`: نظيفة.



### هجرة تصحيح عزو اعتماد الملاحظات المستوردة سابقاً (M0-01 / البند 0.3) — 2026-12-14

#### أُصلحت
- **عزو اعتماد تاريخي خاطئ (P1 من مراجعة PR #91 — R7)**: قبل الإصلاح `8c6fa4b` كان منفِرّد الاستيراد يُسند اعتماد الملاحظات المستوردة المعتمدة إلى نفسه (`approved_by=committed_by`). أوقف PR #91 السلوك مستقبلاً لكنه لم يُصلح البيانات السابقة. أُضيفت هجرة بيانات `findings/0008_correct_imported_findings_approver` تفوّض على `apps/findings/import_attribution.py::correct_legacy_imported_approvals()` التي تُحدِّد الملاحظات المتأثرة من أحداث الاستيراد ذات `batch_id` (`report_import_finding_created`/`report_import_finding_updated`) بشروط متحفظة (المعتمد الحالي هو فاعل حدث الاستيراد نفسه + دليل زمني على أن الطابع جاء من الاستيراد لا من اعتماد لاحق)، ثم تضع `historically_imported=True` وتمحو `approved_by/approved_at` وتُسجّل حدث تدقيق `finding_import_approver_corrected` لكل ملاحظة مُصحَّحة. الاعتمادات المشروعة (معتمد مختلف، اعتماد لاحق بعد الاستيراد، مُعلَّمة تاريخياً مسبقاً، أو تغيّرت بعد الاستيراد) لا تُمس. القرار موثّق في `tasks/plan-import-approver-migration.md` (الخيار المقترح: الهجرة بدل الترك).

#### نتائج التحقق (2026-12-14)
- اختبار TDD: `tests/test_import_attribution.py` (10 اختبارات) فشل بلا التنفيذ (`ModuleNotFoundError`) ونجح بعده.
- الاختبارات المركزة (`test_import_attribution` + `test_reports_import` + `test_findings_models` + `test_seeds` + `test_role_matrix`): **Ran 130 tests — OK**.
- الجولة الكاملة: **Ran 1357 tests — OK (skipped=13)** (الإسقاطات المحلية فقط: اختبارات PostgreSQL بلا `POSTGRES_*`).
- `manage.py check` و`check --deploy` و`makemigrations --check --dry-run`: نظيفة.
### استبدال شرط role.code في engagement_bundle بصلاحيات مسمّاة (M0-01 / البند 0.2) — 2026-12-14

#### غُيِّرت
- **مطابقة AGENTS §5**: واجهة تصدير حزمة أوراق العمل (`engagement_bundle`) كانت تقرر الوصول بمقارنة `role.code` مع قائمة أدوار وبتمييز `head` لنطاق الحزمة — أصبح القرار بصلاحيتين مسمّاتين في مصفوفة `seed_roles.py`: `engagement.export_bundle` (لـ`head` و`supervisor` و`auditor`) و`engagement.bundle_full` (لـ`head` حصرًا — الحزمة الكاملة). السلوك الظاهري مطابق تمامًا: اختبارات IDOR في `tests/test_bundle_idor.py` نجحت بلا أي تعديل. حُدِّثت مصفوفة `PRD_9_2_MATRIX` في `tests/test_role_matrix.py` واختبار مصفوفة جديد في `tests/test_seeds.py` ومصفوفة `EXPECTED_MATRIX` في `tests/test_rbac_and_audit.py` ومصفوفة PRD 9.2 (صف «تصدير حزمة أوراق العمل والأدلة»).

#### نتائج التحقق (2026-12-14)
- اختبار TDD: مصفوفتا `PRD_9_2_MATRIX` واختبار `test_bundle_permissions_match_prd_9_2_matrix` فشلا قبل تعديل `seed_roles.py` (أحمر) ونجحا بعده، ومصفوفة `EXPECTED_MATRIX` في `tests/test_rbac_and_audit.py` كُشف عنها بالحزمة الكاملة وحُدِّثت.
- `DEBUG=1 SECRET_KEY=test python manage.py test tests`: **Ran 1348 tests — OK (skipped=13)** — الإسقاطات المحلية فقط (اختبارات PostgreSQL دون `POSTGRES_*`).
- `manage.py check` و`check --deploy` و`makemigrations --check --dry-run`: نظيفة.

 بدور sysadmin (M0-01 / قرار D-01) — 2026-12-13

#### أُصلحت
- **حالة قفل تهيئة حاجبة (P0)**: `seed_first_admin` كان ينشئ المدير الأول بدور `head`، وبعد أن سحب PR #91 صلاحيات الإدارة (`users.manage` و`mfa.reset` و`settings.edit`) من `head` إلى `sysadmin` أصبح المدير الأول في قاعدة جديدة عاجزًا عن إنشاء أي حساب آخر. أصبح الأمر ينشئ المدير الأول بدور `sysadmin` مع تحديث نص المساعدة ورسالة النجاح، وتوثيق [`docs/deployment.md`](docs/deployment.md) و`README.md`، وتسجيل إغلاق D-01 في `tasks/decisions-m6-m8.md`. اختباران في `tests/test_seeds.py`: بذرة المدير الأول بدور `sysadmin`، ومسار التهيئة كاملًا (قاعدة جديدة ← `seed_roles` ← `seed_first_admin` ← المدير الأول يملك `users.manage` ويُنشئ حسابًا بدور `sysadmin`).

#### نتائج التحقق (2026-12-14)
- اختبار TDD: تعديل `tests/test_seeds.py` فشل قبل الإصلاح (أحمر: `'head' != 'sysadmin'`) ونجح بعده.
- `DEBUG=1 SECRET_KEY=test python manage.py test tests`: **Ran 1347 tests — OK (skipped=13)** — الإسقاطات المحلية فقط (اختبارات PostgreSQL دون `POSTGRES_*`).
- `manage.py check` و`check --deploy` و`makemigrations --check --dry-run`: نظيفة.
## [غير منشور]

### إصلاح الملاحظات المتبقية على مراجعة PR #91 — الجولة الرابعة (2026-12-13)

#### أُصلحت
- **فصل المهام عند إنشاء الحساب (P1)**: `admin_user_create` لم يكن يشترط أن المنشئ هو المنفذ المسجل للطلب — أصبح يرفض داخل قفل `select_for_update()` ما لم يتحقق `request.user.id == request_row.executed_by_id` مع بقاء اختلاف مقدم/معتمد/منفّذ إلزاميًا، ولم يعد يُعيد كتابة `executed_by` أو `executed_at`، وحدث `user_created` يُسجَّل بفاعل المنفذ الفعلي. اختبار السيناريو الكامل A (يقدم) / B (يعتمد) / C (ينفذ) / D (يُرفض) مع ثبات `executed_by` = C (`tests/test_role_matrix.py::AccountCreationSoDTests`).
- **إعادة استخدام رمز إعادة الضبط بالتزامن (P1)**: التحقق النهائي من الرمز نُقل داخل `transaction.atomic()` مع `select_for_update()` وإعادة فحص `used_at`/`expires_at` داخل المعاملة، و`PasswordResetToken.consume` أصبح تحديثًا شرطيًا ينجح مرة واحدة فقط، وتغيير كلمة المرور وتاريخها وإبطال الجلسات وحدث التدقيق في معاملة واحدة. اختبار تزامن حقيقي بخيطين على PostgreSQL (`tests/test_password_reset_race.py`) يتخطى على SQLite بتصميمه وفق النمط القائم لاختبارات PostgreSQL (يُغطى في CI)، بينما يُغطى الاستخدام الأحادي التسلسلي على SQLite في `tests/test_password_reset.py`.
- **ذرية عدادات محاولات MFA (P2)**: `mfa_setup` وفرع الفشل في `login_totp` أصبحا يحسبان العداد ويقرران الحظر من الصف المقفل بـ `select_for_update()` داخل معاملة واحدة بدل الاعتماد على قيمة محمّلة قبل المعاملة. اختبارات حتمية (كائن مستخدم قديم مقابل قيمة قاعدة البيانات) واختبارات تزامن بخيطين على PostgreSQL (`tests/test_mfa_counter_race.py`).
- **حد سبب إعادة ضبط MFA على الخادم (P2)**: `admin_user_mfa_reset` يرفض السبب الفارغ والسبب الأطول من 500 حرف خادميًا دون الاعتماد على `maxlength`، بلا إعادة ضبط ولا حدث تدقيق عند الفشل، مع ترجمة عربية/إنجليزية. اختبار POST مباشر بـ 501 حرفًا (`tests/test_role_matrix.py`).
- **ذرية سجل التدقيق (P2)**: أربعة عشر استدعاء `record()` في `apps/accounts/views.py` كانت خارج معاملة العملية (تسجيل الدخول/قفل الحساب/الجلسات/الخروج/رموز الاسترداد/إقرار السياسة/إنشاء الرمز/طلب الوصول/الاعتماد) — نُقلت كلها داخل `transaction.atomic()` بحيث يتراجع التعديل عند فشل التسجيل؛ الاستثناء الوحيد الموثق `email_send_failed` في `forgot_password` (فشل خدمة بريد خارجية بعد إتمام معاملة إنشاء الرمز، ولا تعديل بيانات ضمنه). اختبارات rollback بخمسة مسارات (`tests/test_audit_atomicity.py::AuditRollbackTests`) وحارس AST يمنع عودة النمط (`AuditAtomicityGuardTests`).
- **استعادة الأدلة (P2)**: `scripts/restore_test.sh` يفحص أمان مسارات الأرشيف (مطلقة أو `..` → رفض الاستخراج)، ويستخرج فعلًا بـ `--no-same-owner`، ويطابق عدد الملفات المستخرجة مع مدخلات الأرشيف وحجم كل ملف مستخرج مع مدخل الأرشيف، ويفشل بوضوح عند فقد ملف أو اختلاف حجمه. تحقق موضعي على أرشيفات اصطناعية (سليم/مسارات خبيثة/ملف مقصوص) نجح كاملًا؛ التشغيل الفعلي الكامل يتطلب Docker/PostgreSQL ولم يُنفذ محليًا.

#### نتائج التحقق (2026-12-13)
- `manage.py check` و`check --deploy` و`makemigrations --check --dry-run`: نظيفة.
- `pip-audit -r requirements.txt`: لا ثغرات معروفة.
- CI (تشغيل GitHub Actions رقم 49139852180 على الالتزام `e79fed7`، فرع PR #91): **tests — success** (Ran 1345 tests — OK (skipped=8) على SQLite)، **tests-postgres — success** (Ran 1345 tests — OK على PostgreSQL، بما فيها اختبارات التزامن الثلاثة الجديدة شُغِّلت فعليًا ونجحت)، **image-scan (Trivy) — success**، **CodeQL — success**. اختبار استعادة الأدلة الكامل بـ Docker لم يُنفَّذ (لا Docker في بيئة التنفيذ) — تحقق موضعي فقط على أرشيفات اصطناعية.

### المعالجة الأمنية والهندسية الشاملة — الجولة الثالثة (2026-12-13)

#### أُصلحت
- **RBAC (R1)**: دور `head` كان يُمنَح جميع الصلاحيات بما فيها الإدارية (`users.manage`/`mfa.reset`/`settings.edit`) مخالفًا لمصفوفة PRD 9.2 — أصبحت مصفوفة `seed_roles` صريحة تُقصي الصلاحيات الإدارية الثلاث عن `head`، مع اختبار مصفوفة كاملة للأدوار الستة ضد PRD 9.2 (`tests/test_role_matrix.py`).
- **IDOR في تصدير حزمة المهمة (R2)**: `engagement_bundle` كان يجمع أوراق العمل والأدلة مباشرة من `Workpaper.objects` متجاوزًا نطاق الرؤية — أصبح يمر عبر `engagement_workpapers(request.user, engagement)` مع رفض الأدوار بلا وصول (viewer/sysadmin/auditee) وحارس 403 لغير head عند غياب أوراق مرئية، مع 10 اختبارات IDOR لكل الأدوار (`tests/test_bundle_idor.py`).
- **إعادة ضبط MFA (R3)**: المسار كان يتطلب `users.manage` بدل `mfa.reset` وبلا سبب موثق — أصبحت الصلاحية `mfa.reset` والسبب إلزاميًا (≤500 حرف) في حدث التدقيق داخل المعاملة نفسها، ونموذج الواجهة بحقل سبب مطلوب.
- **فصل المهام في إنشاء الحساب (R4)**: `admin_user_create` لم يكن يقفل صف الطلب ولا يمنع طالب الطلب من التنفيذ — أصبح يُقفل الصف بـ `select_for_update`، ويُمنع الطالب/المعتمِد من التنفيذ، مع فحص الازدواج داخل القفل (اختبارات `AccountCreationSoDTests`).
- **حظر TOTP في تفعيل MFA (R5)**: `mfa_setup` كان يرفع `totp_blocked_until` دون فحصه قبل التحقق فيُنجح الرمز الصحيح أثناء الحظر — أصبح الحظر مفحوصًا قبل التحقق بقفل الصف، مع اختبار المحاولة الرابعة برمز صحيح.
- **ذرية العملية والتدقيق (R6)**: خمسة مسارات كانت تسجّل حدث التدقيق بعد الخروج من `transaction.atomic()` فلا يتراجع العمل عند فشل التسجيل (تغيير كلمة المرور، التعطيل، فك القفل، إعادة ضبط MFA، إعادة ضبط كلمة المرور) — نُقل التسجيل داخل المعاملة في جميعها.
- **اختلاق هوية المعتمِد عند الاستيراد (R7)**: استيراد ملاحظة معتمدة كان يُنسب الاعتماد إلى منفّذ الترحيل (`approved_by=committed_by`) — أُضيف حقل `Finding.historically_imported` (هجرة إضافية غير مدمرة `0007`) مع قيد معدّل يقبل الاعتماد التاريخي، ويحفظ الاستيراد الاعتماد الحقيقي عند وجوده دون نسبه لأحد، مع أحداث تدقيق توثق `historically_imported` (اختبارات في `tests/test_reports_import.py`).
- **اختبار الاستعادة (R8/R10)**: `scripts/restore_test.sh` كان فيه سطر `-c` يتيم يفشل بصمت — صُحح بكتلة DO داخل heredoc مع `ON_ERROR_STOP=1` وفشل صريح، وأصبحت الأدلة تُستعاد فعلًا إلى مجلد مؤقت مع مطابقة عدد الملفات المستخرجة مع مدخلات الأرشيف وفحص الأحجام بدل الاكتفاء بـ `tar -tzf`.
- **أوامر cron التوثيقية (R9)**: `docs/deployment.md` كان يستخدم الخدمة `app` غير الموجودة (الصحيح `web`) وحساب `audit_app` بلا صلاحيات pg_dump — وُحّدت إلى `web` و`POSTGRES_USER=audit_admin`.
- **سلسلة توريد CI (المرحلة 8)**: ثُبّتت جميع GitHub Actions على SHA كامل مع تعليق الإصدار، وأُضيفت `permissions: contents: read` على مستوى workflow الاختبارات، مع الإبقاء على CodeQL وpip-audit وTrivy واختبارات SQLite/PostgreSQL دون تعطيل أي فحص.

#### قرارات موثقة (بدون تغيير مواصفة)
- منح الصلاحية يبقى على مستوى الدور وفق مواصفة الهوية §2.6 (لا صلاحيات فردية على مستوى مستخدم)؛ حدث التدقيق يوثق الدور والصلاحية والأثر الجماعي.
- تحويل تشفير النسخ الاحتياطية AES-256-CBC إلى AEAD مؤجل لقرار المالك (openssl enc لا يدعم GCM؛ خيار HMAC-SHA256 encrypt-then-MAC متاح دون اعتماديات) — لم تُغيَّر صيغة النسخ.
- OCR/ClamAV خارج النطاق وفق قرارات مالك موثقة؛ فحص الأدلة الحالي (SHA-256، Magic Bytes، PAN/Luhn، ZIP bomb) محفوظ كما هو.


### التفاعلات الدقيقة الأحد عشر (2026-12-12)

#### أُضيفت
- أحد عشر تفاعلاً دقيقاً هادئاً ومنضبطاً تخدم الوضوح والثقة والإنتاجية، منفّذة بCSS خالص وJS خالص وHTMX المحلي دون أي مكتبة أو CDN جديد، وبالسمتين فاتحة/داكنة وبعربية RTL: (01) سمة ثلاثية الحالة فاتح/داكن/تلقائي بسكربت ما قبل الرسم يمنع الوميض؛ (02) شريط تقدم لطلبات HTMX يظهر بعد 150ms، ورفع أدلة بنسبة وحجم وإلغاء، وستيبر لمراحل ورقة العمل، وعدّاد مهلة رد العميل (3 أيام عمل)، وأزرار بحالة تحميل؛ (03) هياكل عظمية بنفس أبعاد المحتوى تظهر بعد 300ms بلمعان RTL وتلاشٍ متقاطع ورسالة فشل مع إعادة محاولة؛ (04) تغذية الإدخال: قوة كلمة مرور وفق POL-IS02 المقروءة من إعدادات النظام، وعدّاد أحرف، ومربعات OTP بلصق واهتزاز محترم reduced-motion؛ (05) ارتداد مرن مقيَّد باللوحات الطويلة والنوافذ على اللمس فقط مع `overscroll-behavior:contain`؛ (06) سحب صفوف اللمس في قائمتي مهامي ومتابعة الملاحظات بعتبة حركة واتجاه RTL صحيح وبديل نقري دائم؛ (07) ضغط مطوّل 1.2 ثانية للتأكيد على الإجراءات غير القابلة للتراجع مع بديل Enter/Space وإعلان لقارئ الشاشة؛ (08) شريط عائم للإجراءات الجماعية عند التحديد مع عدّار `aria-live` وزر إلغاء وإغلاق بEsc ونقاط نهاية خادمية محمية (بدء تنفيذ جماعي وإسناد جماعي بصلاحيات الأدوار وCSRF وسجل تدقيق لكل عنصر وحد 100)؛ (09) جسيمات إنجاز خفيفة (12 جسيماً بألوان الهوية و≤900ms) في لحظات الإنجاز الفعلية فقط مع مفتاح إيقاف في إعدادات المستخدم؛ (10) تكديس تحديد متعدد برقاقات متراكبة بتدرج زمني 40ms وShift/Ctrl وتحديد الكل وسطي الحالة؛ (11) انتقال ناعم إلى الحالة الفارغة بحركة تلاشٍ وانزلاق وحالة مميزة لـ«لا نتائج للفلترة» بزر مسح الفلاتر.
- نافذة التأكيد (قرار مالك): توسيط كامل في منتصف الشاشة (معالجة تصفير Basecoat للهوامش)، تكبير إلى `30rem`، حاجب شفافيته 50% مع `backdrop-filter: blur(6px)` فيضبُب كل ما خلف النافذة.
- طبقة مشتركة: متغيرات الحركة `--motion-*` والمنحنيات `--ease-*` وسلّم الطبقات `--z-*` في `tokens.css`، ومساعدات JS موحدة.
- المرجع الكامل ودليل تعطيل كل تفاعل وخطة التراجع: [`docs/microinteractions.md`](docs/microinteractions.md)، والخطة المعتمدة في `tasks/plan-microinteractions.md`.

#### أُصلحت
- تصفير Basecoat `*{margin:0}` كان يُخرج نافذة التأكيد عن التمركز الرأسي — عولج بتمركز `position:fixed;inset:0;margin:auto`.

### إصلاح ازدواج زر «إلغاء» في نماذج الإنشاء والتعديل (2026-12-12)

#### أُصلحت
- نموذج «بند نشاط جديد في خطة» عرض زرّي «إلغاء» متطابقين متتاليين بنفس الوجهة — حُذف الزر المكرر وبقي زر outline وحيد، وأصلح النمط نفسه في نموذجي «تقييم مخاطر» و«تعديل التوصية» اللذين ورثاه، مع اختبار حارس (`tests.test_form_cancel_buttons`) يمنع عودة الازدواج في أي قالب.

### اتساق الأزرار والمسافات في الصفحات (2026-12-11)

#### أُصلحت
- الأزرار كانت جميعها بنمط primary الممتلئ بلون الهوية (Basecoat يجعل `.btn` الافتراضي primary واستدارته كبسولية)، ففقدت الصفحة هرميتها البصرية وشوشت الأزرار الثانوية على الإجراء الرئيسي: أُعيدت استدارة `.btn` إلى `--radius-sm` من سلم الهوية، وأصبح `.btn` بلا `data-variant` داخل `.uas-actions` و`.uas-tabs` و`.uas-filters` بنمط outline هادئ (سطح + حد ناعم)، بينما يُعلَّم الزر الرئيسي `data-variant="primary"` صراحة، ويبقى تمييز التبويب النشط عبر `aria-current`.
- زر «كيان جديد» في عالم التدقيق كان بصف مستقل تحت العنوان بعكس باقي الصفحات — نُقل إلى سطر العنوان عبر `page_header` مثل «خطة سنوية جديدة».
- صفحة التنبيهات: التبويبات وزر «تعليم الكل كمقروء» كانا في صفّين متباعدين — دُمجا في صف `.uas-actions` واحد، وزر «تعليم كمقروء» بصف الجدول صار `outline` بقياس `sm`.
- «تصدير XLSX» في لوحة مؤشرات التقارير كان `primary` خطأً — أصبح تابعًا للنمط الهادئ، و«إرسال لمراجعة الشعبة» في تفاصيل التقرير صُرّح بـ`primary` لاتساقه مع «اعتماد/إصدار التقرير».

### إصلاح اختفاء المستخدم بعد تعطيله من قسم الإدارة (2026-12-11)

#### أُصلحت
- زر «تعطيل» في إدارة المستخدمين كان يضبط `is_active=False` و`is_deleted=True` معًا، فاختفي المستخدم من قائمة الإدارة نهائيًا (القائمة تُرشِّح `is_deleted=False`) بلا أي مسار لإرجاعه — أصبح التعطيل `is_active=False` فقط، مع إجراء ومسار وزر «تفعيل» جديد (`admin_user_activate` بصلاحية `users.manage` وحدث تدقيق `user_activated`).
- أمر استعادة للسجلات المتأثرة بالخلل القديم: `python manage.py restore_deactivated_users` (عرض جاف افتراضيًا) و`--apply` للاستعادة الفعلية؛ شرطه صارم: `is_deleted=True` و`is_active=False` مع وجود حدث تدقيق `user_deactivated` للسجل نفسه، فلا يمس الحذف المنطقي الحقيقي؛ كل استعادة تُسجَّل بحدث `user_restored` وتُبلَّغ لمسؤولي القسم.

### إعادة تصميم الواجهة الكاملة UAS 2.0: اتساق بصري شامل ومسؤولية الشاشات (2026-12-07)

#### أُضيفت
- رموز تصميم جديدة في `tokens.css`: `--color-bg` (خلفية صفحة مميّزة عن البطاقات)، `--color-surface-2`، `--border-soft`، مقياس استدارة `--radius-sm/md/lg`، ظلال ناعمة `--shadow-sm/md`، حلقة تركيز `--ring`، وشارات ثنائية `--badge-neutral-*` — كلها مربوطة في الوضع الداكن، وموثّقة بتوازين التباين.
- إعادة كتابة `app.css`: ترويسة جانبية بأقسام (`uas-nav__section`) ومؤشر نشط وبطاقة مستخدم (`uas-nav__usercard` + `uas-avatar`)، بطاقات KPI بشارة أيقونة (`uas-kpi__top`/`uas-kpi__chip`/`uas-kpi__hint` وقيمة بأرقام جدولية)، جداول موحّدة داخل `.card > .uas-tablewrap` (رؤوس بسطح ثانٍ، حدود `--border-soft`، تمييز صف عند المرور)، شارات حالة ناعمة (خلفية مائلة + نقطة بدل الحشو الصلب)، أزرار وحقول بإطارات دائرية وحلقة تركيز، لوحة دخول ماركة بتدرّج لوني.
- استجابة كاملة: كل القياسات بوحدات rem (تكبير/تصغير المتصفح يعيد التوزيع تلقائيًا)؛ `@1100px` ترويسة مصغّرة تلقائية، `@900px` عمود واحد، `@640px` شريط سفلي ثابت بأهداف لمس ≥ 2.75rem وتحويل الجداول إلى بطاقات.
- معامل `crumb` اختياري في `components/page_header.html` (مسار علوي للقسم) — مُطبَّق على جميع صفحات النظام حسب أقسام القائمة.
- معامل `icon` في `components/kpi_card.html`، ومربوط ببطاقات كل لوحات الأدوار الستة ولوحة المؤشرات الربعية (`apps/reports/views.py` يمرر الأيقونة لكل مؤشر).
- أربع أيقونات Lucide جديدة في sprite: clock، ban، alert-triangle، calendar-x.
- لوحة التحكم: رسم بياني أعمدة (حركة الملاحظات المفتوحة حسب الشهر لكل الأدوار، وأحداث السجل خلال الأيام السبعة الأخيرة لمدير النظام) وبطاقة «تنبيهات وعناية» لكل دور (ملاحظات متأخرة الإغلاق، مواعيد استجابة، مهام متأخرة/قريبة، أوراق عمل بانتظار المراجعة أو مُرتجعة، أحداث فاشلة في السجل) مرتبة حسب الخطورة وبحد أقصى 5 تنبيهات.
- إزالة لقطات الشاشة من المستودع (tasks/screenshots/ ومعاينات mockups/*.png) بطلب المالك مع الإبقاء على صور الشعار في mockups/assets/.

#### أُصلحت
- أمن لوحة التحكم: تقييد نطاق عميل التدقيق في الرسم البياني والتنبيهات بالملاحظات المُرسَلة إليه فقط (`AUDITEE_FINDING_STATUSES` من `apps/findings/models.py`) — منع كشف عناوين ملاحظات مُعتمدة لم تُرسَل بعد؛ وإغلاق الفشل لعميل بلا كيان.
- إمكانية الوصول: تسميات التنقل تُخفى بصريًا مع بقاءها في شجرة الوصول عند العروض ≤1100px بدل `display:none`، وإخفاء الشعار الكامل عند الانطواء التلقائي للشريط الجانبي، وعرض اسم الدور بلغة الصفحة النشطة في بطاقة المستخدم.
- سمة `decoding="async alt="` المكسورة في صورة الشعار (`base.html` قبل الدخول و`base_auth.html`) → `decoding="async" alt="..."`، وعلامة `aria-hidden` على اللوحة الماركة.
- 19 قالبًا كانت جداولها غير ملفوفة بنمط البطاقة الموحّد (بطاقات مستقلة أو `uas-tablewrap` داخل بطاقة قائمة)، مع إضافة `<thead>` لصفوف الرؤوس العارية — إزالة تشوّه الحدود والتداخل بين الوحدات.
- ترجمات جديدة في `locale/en/LC_MESSAGES/django.po` (الرئيسية/Audit/System) مع تجميع `.mo`.
- استبدال `static/img/logo-full.png` بالأصل الشفاف RGBA (قرار المالك 2026-12-07) — إصلاح ظهور الصندوق الأبيض في الوضع الداكن والأسطح الملونة.


### المرحلتان 6 و7 من خطة الكمال: الترجمة والطباعة وتحميل الخطوط (2026-12-07)

#### أُضيفت
- المرحلة 6 (تحقق لا تغيير): فحص `django.po` عبر polib ومسح كل القوالب أظهر 0 سلسلة `msgstr` فارغة و0 سلسلة قوالب مفقودة من الكتالوج — الفراغات أُغلقت خلال المراحل 1–5 حيث أُضيفت كل سلسلة جديدة مع ترجمتها الإنجليزية.
- المرحلة 7 (طباعة): كتلة `@media print` في `app.css` — إخفاء الترويسة الجانبية والتذييل ورابط التخطي ونماذج الأوامر والأزرار وspinner، تخطيط عمود واحد بلا حشوات، منع قطع البطاقات عند حدود الصفحات، وألوان من متغيرات tokens حصرًا.
- المرحلة 7 (أداء): `rel="preload" as="font" crossorigin` لملفات Tajawal WOFF2 الستة في `components/_assets.html` قبل تحميل CSS لتقليل زمن ظهور النص المقلوب (FOUT/FOIT).
- اختبارات: `PrintAndPreloadTest` في `tests/test_ui_components.py` (preload الستة ملفات + وجود كتلة الطباعة وقواعدها).

### المرحلة 5 من خطة الكمال: لوحة المؤشرات حسب الدور (2026-12-07)

#### أُضيفت
- وحدة `apps/core/dashboard.py` مع `dashboard_context`: تفريع على `request.user.role.code` وبناء مؤشرات حقيقية من قاعدة البيانات لكل دور من الأدوار الستة:
  - **head**: نسبة تنفيذ الخطة السنوية (بنود الخطط الفعّالة المغطاة بمهام) مع شريط تقدّم، توزيع المهام حسب الحالة، الملاحظات الحرجة والعالية، والمتأخرة الإغلاق بلون الخطر.
  - **supervisor**: أوراق العمل بانتظار الاعتماد (بلون الخطر)، مهامي قيد المراجعة، ردود بانتظار مراجعة المدقق، استحقاقات 7 أيام، والمتأخرة.
  - **auditor**: مهامي النشطة والمحجوبة والمتأخرة، مجموع الساعات الفعلية، وأوراق معادة للتعديل بلون الخطر.
  - **auditee**: ملاحظات بانتظار الرد بلون الخطر، قيد المعالجة، المتأخرة الإغلاق، وجولات المتابعة الجارية — بنطاق كيان المستخدم.
  - **viewer**: ملخص عام (إجمالي المهام، المكتملة، الملاحظات المفتوحة والمغلقة) بلا روابط إدارة.
  - **sysadmin**: المستخدمون النشطون والموقوفون، أحداث التدقيق وحدَث الفاشلة في آخر 24 ساعة بلون الخطر.
- جزئيات `templates/core/dashboard/_<role>.html` الستة تعرض البطاقات عبر `components/kpi_card.html`، مع إبقاء تنبيه سياسة الاستخدام وعنوان الصفحة كما هما.
- إصلاح خلل بطاقة KPI في اللوحة السابقة (تمرير hint خاطئ للبطاقة الثانية).
- اختبارات تكامل `tests/test_role_dashboard.py` (6 اختبارات، دور لكل اختبار) تتحقق من ظهور بطاقات الدور وغياب بطاقات الأدوار الأخرى.
- 32 سلسلة ترجمة جديدة في `locale/en/LC_MESSAGES/django.po` مع إعادة التوليد (1346 مدخلًا).

### المرحلة 4 من خطة الكمال: توحيد ترويسات الصفحات وتوسيع فرز الأعمدة (2026-12-07)

#### أُضيفت
- مساعِد `apps.core.sorting.apply_sort` — فرز موحَّد وفق `?sort=&dir=` بقائمة حقول مسموحة (ضد الحقن).
- ترويسة صفحة موحَّدة: 40 قالبًا استبدلوا `<h1>` الخام بـ`components/page_header.html` (مع دعم العناوين المركّبة والشرطية). استثناءات موثّقة: صفحات الدخول، صفحات الأخطاء، وإنشاء مستخدم.
- فرز حقيقي للأعمدة في 7 قوائم جديدة: مهام التدقيق، الخطط السنوية، التقارير، النصوص الثابتة، التنبيهات، الأعمال الرقابية، إدارة المستخدمين (وصار الإجمالي 9 قوائم قابلة للفرز).
- ترقيم التنبيهات عبر `paginate` لحفظ معاملات الفرز في روابط الصفحات.
- اختبارات: `tests/test_list_sorting.py` (تكامل 5) + حرس الترويسات والفرز في `tests/test_ui_components.py`.

### المرحلة 3 من خطة الكمال: بطاقات الجوال لجميع قوائم النظام (2026-12-07)

#### أُضيفت
- صنف `uas-cards` و`data-label` على قوائم القوائم المتبقية (11 قالبًا و13 جدولًا): طلبات الصلاحية، إدارة المستخدمين، مهام التدقيق، التنبيهات، سجل الأعمال الرقابية، الخطط السنوية، التقارير الدورية (جدولاها)، النصوص الثابتة، ملاحظات جهتي، سجل تدقيق النظام، برنامج العمل — مع إبقاء خلية الإجراءات بلا data-label لتظهر بعرض كامل.
- استثناءات موثّقة: شجرة الكيانات (uas-tree)، جداول التفاصيل key-value، ومصفوفة صلاحيات الأدوار.
- اختبار `test_remaining_list_tables_use_cards` يقفُ على القوائم الأحد عشر.

### المرحلة 2 من خطة الكمال: إكمال طبقة الحقول ونمط الأوامر المدمج (2026-12-07)

#### أُضيفت
- **نمط `uas-command-form`**: صنف CSS لنماذج الأوامر قصيرة الحقول داخل صفحات التفاصيل — الحقول والزر في صف واحد مرن بدل العرض الرأسي. طُبّق على 18 نموذج أمر: `finding_detail` (الإرجاع/الإرسال/التمديد/التكرار/الجوهرية/التحمّل)، `engagement_detail` (10 نماذج: إعادة فتح/إلغاء/إسناد/توقيع/إنجاز وحجب وإعادة فتح وإلغاء مهمة واعتماد وإرجاع ورقة عمل)، `workpaper_detail` (مراجعة/إرجاع)، `plan_detail` (قرار الإدارة العليا)، و`_my_results` (إنجاز/حجب).
- **إكمال طبقة الحقول**: تحويل نماذج الإدخال متعددة الحقول المتبقية من `as_p` إلى `{% field %}`: تسجيل قرار مراجعة الرد (decision/comment)، إضافة توصية (4 حقول)، تسجيل جولة متابعة (3 حقول) في `finding_detail`؛ رد الإدارة (4 حقول) في `auditee_finding_detail`؛ إجراء برنامج العمل (2 حقل) في `work_program`.
- المعرض: بطاقة «نموذج أمر مدمج» مع مثال وشرح متى يُستخدم الصنف مقابل `{% field %}`.

#### اختبارات
- `FieldLayerCompletionTest` في `tests/test_ui_components.py`: 4 اختبارات تغطي الوسوم الجديدة في القوالب الخمسة، تغليف نماذج الأوامر الـ18، قواعد CSS، وبطاقة المعرض.

### المرحلة 1 من خطة الكمال: صفحات الأخطاء، وصولية الحقول، وautocomplete (2026-12-07)

#### أُضيفت
- **صفحات أخطاء مخصصة 403/404/500**: قوالب `core/403.html` و`core/404.html` (تتمدد على base.html بشريكتها الجانبية) و`core/_500.html` (صفحة مستقلة بلا سياق ولا context processors لضمان ظهورها حتى عند فشل قاعدة البيانات أو معالجات السياق)، مع معالجات `handler403/404/500` في `config/urls.py` تشير إلى `apps.core.views`، وبنية `uas-error` موحّدة (رمز الخطأ + عنوان + شرح + زر عودة للوحة).
- **وصولية طبقة الحقول**: وسم `{% field %}` يبني `aria-describedby` كاملًا بمعرّفات Django الأصلية (`_helptext`/`_hint`/`_error`) بحيث تُصاغ تلميحات وhelp_text وأخطاء كل حقل لقارئات الشاشة؛ قائمة الخطأ تحمل `id` و`role="alert"`؛ الحقل الإلزامي يعرض علامة `*` (`uas-required`، aria-hidden) بينما تنقل سمة `required` التلقائية الإلزامية لقارئات الشاشة؛ و`help_text` للنموذج يُرسم الآن بالمعرّف الأصلي `_helptext`.
- **autocomplete لنماذج الحسابات**: الدخول (`username`/`current-password`)، تغيير/تعيين كلمة المرور (`current-password` للقديمة، `new-password` للجديدة)، رمز الاسترداد (`one-time-code`)، نسيان كلمة المرور (`username`)، وحقول إنشاء المستخدم وطلب الوصول الإدارية (`off` مع `new-password` لكلمة المرور المؤقتة) — يمنع حفظ المتصفح لحقول خاطئة ويرفع جودة ملء النماذج.

#### اختبارات
- `tests/test_error_pages.py`: 9 اختبارات (صفحات 403/404/500 بالحالتين مجهول/مسجّل، ونِسَب autocomplete على مستوى النموذج والصفحة).
- تحديث `test_field_tag_renders_label_input_and_errors` ليغطي سلسلة aria الجديدة عبر الوسم لا الرسم المباشر.

### تحسينات الواجهة: ألوان الخطر في الوضع الداكن، بطاقات الجوال، وترقيم شجرة الكيانات (2026-12-07)

#### أُضيفت
- **ألوان الخطر في الوضع الداكن (فجوة 4)**: إعادة ربط `--risk-*` داخل `[data-theme="dark"]` بدرجات أهدأ (`--dark-risk-*`) بتباين محسوب ≥ 4.5:1 لكل درجات الخطر الخمس (PRD 4.2.2) — كانت الشارات تبقى بألوانها الفاتحة الصارخة في الداكن. قيم الوضع الفاتح تبقى بمثال PRD دون تغيير، مع اختبار تباين WCAG آلي يغطي الوضعين.
- **بطاقات الجوال للجداول الكثيفة**: صنف `uas-cards` يحوّل الجدول على الشاشات ≤ 640px إلى بطاقات مكدّسة عبر `data-label` على الخلايا (بدل التمرير الأفقي)؛ منفّذ في قائمتي «مهامي» و«متابعة الملاحظات». خلية الإجراءات بلا data-label تظهر كصف كامل العرض.
- **ترقيم «عالم التدقيق»**: قائمة الكيانات الشجرية تُرقَّم 25 صفًا عبر `apps.core.pagination.paginate` مع `components/pager.html`؛ شجرة كل صفحة تُبنى بعد الترقيم، والوالد الغائب عن الصفحة يظهر جذعًا (نفس سلوك الفلاتر). لا فرز أعمدة هنا لأن الترتيب الهرمي جوهري.

#### غُيّرت
- **شجرة الكيانات بلا أنماط مضمّنة**: إزاحة الشجرة عبر `data-depth` + محددات CSS (20px × العمق) بدل `style="padding-inline-start…"` — آخر `style=` موروث في القوالب، فصار عدد الأنماط المضمّنة صفرًا.
- المعرض: بطاقة «بطاقات الجوال»؛ التوثيق: `docs/design-system.md` (ألوان الخطر الداكنة، بطاقات الجوال، شجرة الكيانات، استثناءات الترقيم).

### تحسينات الواجهة: ترقيم «مهامي» مع تحديث جزئي، حالة انتظار للنماذج الطويلة، وإكمال طبقة الحقول (2026-12-07)

#### أُضيفت
- **ترقيم صفحة «مهامي»** (25 صفًا) عبر `apps.core.pagination.paginate`، وروابط الصفحات تُحدّث القائمة جزئيًا عبر HTMX مع `hx-push-url` ومؤشر تحميل — وكانت الفلاتر موصولة مسبقًا فيما يجعل الصفحة أول مستخدم فعلي للتحديث الجزئي. Kanban يبقى بلا ترقيم عن قصد.
- **معامل `hx_target` اختياري في `components/pager.html`**: بدونه تبقى الثماني قوائم المرقّمة بإعادة تحميل كاملة كما هي.
- **حالة انتظار موحّدة للنماذج الطويلة** في `app.js` + صنف `.uas-btn-spinner`: أي نموذج `enctype="multipart/form-data"` أو يحمل `data-loading` يُعطّل زر الإرسال ويُظهر حلقة دوّارة داخله عند الإرسال (تحترم reduced-motion)، ولا تُفعَّل قبل تأكيد `data-confirm` — تشمل رفع قوالب الاستيراد والمرفقات والأدلة.

#### غُيّرت
- **إكمال طبقة الحقول**: حُوّلت أبرز نماذج الإدخال المتبقية من `as_p` إلى `{% field %}`: رفع المرفقات (`response_detail`)، رفع الأدلة (`workpaper_detail`)، ونموذجا الإعدادات وإضافة الإجازة (`settings_page`). تبقى نماذج التأكيد المضمنة `as_p` كما هي.
- معرض المكونات `/design/`: بطاقة «حالة الانتظار»؛ تحديث `docs/design-system.md` (بندا الترقيم وحالة الانتظار).

### تحسينات الواجهة: تأكيد الإجراءات الحسّاسة، طبقة الحقول، وترحيل طبقة التوافق القديمة (2026-12-07)

#### أُضيفت
- **نافذة تأكيد موحّدة** `components/confirm.html` (dialog أصلي بلا تبعيات) تُضمَّن مرة في `base.html`، وتُفعَّل بسمة `data-confirm="رسالة"` على أي `<form method="post">` هدمٍ — مع Esc للإلغاء، حصر التركيز، وتكامل مع حماية الإرسال المزدوج في `app.js`.
- **تأكيد 17 إجراءًا هدميًا** كانت تتنفذ بلا أي تأكيد (حذف/إلغاء/سحب/أرشفة/رفض/تعطيل): حذف المرفقات، إلغاء الاستجابات، حذف الإجراءات، سحب الأعضاء، إلغاء المهام، أرشفة مستندات التدقيق، سحب الأدلة، رفض دفعات الترحيل، أرشفة الملاحظات والتوصيات، إلغاء جولات المتابعة، حذف الجهات، حذف بنود الخطة، تعطيل المستخدمين، وحذف الإجازات.
- **طبقة حقول موحّدة**: وسم `{% field f %}` + `components/field.html` (تسمية مرتبطة + مدخل + تلميح اختياري `.uas-hint` + قائمة أخطاء؛ الحقول المخفية تُرسم عارية). حُوّلت 11 نموذج إنشاء/تحرير من `{{ form.as_p }}` إليها، ويُبرَز الحقل الخاطئ بإطار الخطر عبر `:has()`.
- أصناف الهوية `.uas-narrow` (بطاقات ضيقة للحسابات) و`.uas-dl` (قوائم وصفية) في `app.css`.

#### غُيّرت
- **ترحيل طبقة التوافق القديمة**: 10 قوالب حسابات من `.auth-card` إلى `card uas-narrow`، النصوص `success`/`warning` العارية إلى `components/alert.html`، `dl` في `engagement_detail` و`plan_detail` إلى `.uas-dl`، و`.btn-danger` إلى `data-variant="destructive"` — وحُذفت القواعد القديمة الأربع من `app.css` (`undefined_class` صار 0 في الخط الأساسي).
- أزرار الإجراءات الهدمية في صفوف الجداول تستخدم `btn data-size="sm" data-variant="destructive"` بدل روابط linklike عارية.
- معرض المكونات `/design/`: بطاقة «تأكيد الإجراءات الحسّاسة» وحديث بطاقة النماذج لطبقة الحقول؛ تحديث `docs/design-system.md` و`DESIGN.md`.

### تحسينات الواجهة: ترقيم القوائم، شارات الحالة، فرز الأعمدة، وروابط العودة (2026-12-07)

#### أُضيفت
- **ترقيم صفحات القوائم غير المرقّمة** (25 صفًا) عبر مُساعد مشترك `apps/core/pagination.py` + مكوّن `pager` الموجود: مهام التدقيق، الخطط السنوية، التقارير الدورية، إصدارات النصوص، ومتابعة الملاحظات — مع حفظ معاملات الفلاتر/التبويبات في روابط الصفحات. استُثني `entity_list` لأنه قائمة شجرية.
- **وسم `{% sort_header "field" _("العنوان") %}`** في `apps/core/templatetags/ui.py`: رأس عمود قابل للفرز من الخادم مع `aria-sort` وسهم، يحافظ على بقية معاملات الاستعلام ويبدّل الاتجاه عند النقر. طُبّق على سجل التدقيق (فرز DB بقائمة بيضاء) ومتابعة الملاحظات (فرز Python: المهلة/الحالة/الجهة/الرقم).
- **توسيع `STATUS_VARIANTS`** لتغطية حالات المهام الفرعية، مهام التدقيق، التقارير، الاستيراد، وجولات المتابعة، مع تحويل كل عروض الحالات النصية العارية إلى `{% status_badge %}` في القوائم ورؤوس صفحات التفاصيل.
- **روابط عودة** أعلى `engagement_detail` و`plan_detail` إلى قائمتيهما (قاعدة العودة المتوقعة §9).

#### غُيّرت
- حلقات القوائم المرقّمة تمرّ على `page_obj.object_list`، وحالة الفراغ تُفحص عليها.
- `docs/design-system.md`: تحديث بند شارة الحالة (إلزامية) وبندان جديدان (فرز الأعمدة، ترقيم القوائم).

### تحسينات الواجهة: أخطاء النماذج، حالات فارغة موحّدة، ووصولية الجداول (2026-12-06)

#### أُضيفت
- **تنسيق أخطاء النماذج** في `static/css/app.css`: قائمة `ul.errorlist` بلون الخطر أسفل الحقل، وإبراز الحقل الخاطئ بإطار `--color-danger` عبر `:has()` — يعمل مع كل نماذج `{{ form.as_p }}` دون تعديل القوالب، وينعكس تلقائيًا على الداكن.
- **تنسيق مدخلات نماذج `as_p`** (`form p>input/select/textarea`) بنفس هوية `.field` — كانت بلا إطار مرئي قبل ذلك.
- **`<caption class="sr-only">`** لكل جداول القوائم الرئيسية (10 جداول) و**`scope="col"`** لكل رؤوس الجداول (284 خلية) — وصولية قارئات الشاشة.
- **تنبيه خطأ علوي** (`alert-error`) لنماذج كانت بلا ملخص أخطاء: `universe/entity_form.html` و`universe/assessment_form.html` و`planning/plan_form.html` و`planning/item_form.html`.
- **صنف `.sr-only`** في `app.css` للنصوص المخصصة لقارئات الشاشة.

#### غُيِّرت
- **حالات فارغة موحّدة**: مكوّن `components/empty_state.html` في 10 قوائم كانت تعرض `<p>` نصية (مهامي، سجل التدقيق، الأعمال الدورية، عالم التدقيق، مهام التدقيق، التقارير، النصوص الثابتة، متابعة الملاحظات، التنبيهات، ملاحظات جهتي).
- **ترحيل آخر قالبَي `.filters`** (`universe/entity_list.html` و`settings_i18n/settings_page.html`) إلى وسم `{% filters %}` وحذف قاعدة `.filters` القديمة من `app.css` — طبقة التوافق تقلّصت.
- **صور الشعارات**: `decoding="async"` لكل الشعارات و`loading="lazy"` لصور ما بعد الطية (الحالة الفارغة، لوحة الدخول الجانبية).

### تحسينات الواجهة: فلاتر موحّدة + HTMX، جداول ثابتة الرأس، ورموز مشتقة (2026-12-06)

#### أُضيفت
- **وسم `{% filters %}`** في `apps/core/templatetags/ui.py`: نموذج GET موحّد بصنف `uas-filters` مع وسائط `action_url` و `hx_get` + `hx_target` (تحديث جزئي عبر HTMX بمؤشر تحميل ودفع رابط `hx-push-url`).
- **جزئية `templates/tasks/_my_results.html`** لنتيجة قائمة «مهامي» (لوحة Kanban أو جدول)، مع فرع `HX-Request` في `apps/tasks/views.py::my_tasks` يُعيد الجزئية فقط — الفلاتر تُحدِّث النتائج دون إعادة تحميل كامل، وتبقى كل الطلبات مُسجَّلة في `audit_log` (B2/B7).
- **معدّلات الجداول** في `static/css/app.css`: `uas-tablewrap--sticky` (رأس ثابت داخل حد أقصى 70vh) و `uas-tablewrap--pin` (تثبيت العمود الأول على الشاشات ≤640px) — طُبِّقت على `auditlog/log_list.html` و`reports/report_list.html` و`tasks/my_list.html` و`periodic_review/review_list.html`.
- **استجابة Kanban:** عمودان عند ≤900px وعمود واحد عند ≤640px بدل خمسة أعمدة ثابتة.
- **رموز مشتقة** في `:root` بـ`tokens.css`: `--muted-foreground #52606d` (تباين 6.46:1 على الأبيض)، `--border #cbd2d9`، `--input #cbd2d9` — تُغلق الاعتماد على قيم Basecoat الافتراضية؛ والداكن يعيد ربطها من `--dark-*` كما سابقًا.
- **توثيق تباين التحذير:** `--color-warning #8a5a00` على `--color-warning-bg #fff6e0` = 5.51:1 (AA) دون تغيير القيمة.
- **عروض `/design/`** جديدة: فلاتر موحّدة وجدول ثابت الرأس.

#### غُيِّرت
- **نماذج الفلاتر** في `tasks/my_list.html` و`auditlog/log_list.html` و`periodic_review/review_list.html` تستخدم وسم `{% filters %}` بدل `<form class="filters">` اليدوي.
- **رسائل Django** في `base.html` تُعرض عبر مكوّن `components/toast.html` بدل التنبيهات المتراكمة، مع إبقاء تنبيهات الخطأ (`alert-error`) ثابتة حتى التنقل.

### آلية ترقيم إصدارات التطبيق — APP_VERSION (2026-12-06)

#### أُضيفت
- **`APP_VERSION = "0.1.0"`** في `config/settings.py` كمصدر الحقيقة الوحيد لإصدار التطبيق بصيغة `MAJOR.MINOR.PATCH` (SemVer) — يبدأ العدّ بـ `0.MINOR.PATCH` خلال التطوير ويُرفع إلى `1.0.0` عند الإطلاق في الإنتاج.
- **معالج سياق `apps.core.context_processors.app_version`** مسجّل في `TEMPLATES`، وتذييل الواجهة `templates/base.html` يعرض الإصدار (`· v0.1.0`) في المسارين ar/en بلا نصوص جديدة قابلة للترجمة.
- **توثيق الآلية** في `CONTRIBUTING.md` §6 «ترقيم إصدارات التطبيق»: متى يُرفع كل مكوّن، ووسم Git وصورة Docker بنفس الإصدار عند كل نشر لتكامل خطة التراجع في `docs/deployment.md` §4، وتحويل قسم `[غير منشور]` في CHANGELOG إلى إصدار مرقّم عند النشر.
- **3 اختبارات جديدة** في `tests/test_app_version.py`: مطابقة الصيغة SemVer، تعرّض الإصدار عبر معالج السياق، وظهوره في تذييل صفحة الدخول بالمسارين ar/en.
### تحسينات الواجهة: التغذية الراجعة + استجابة الجوال + الوضع الداكن (2026-12-06)

#### أُضيفت
- **مكوّنات تغذية راجعة** في `templates/components/`: `spinner.html` (مؤشر تحميل مع خيار `htmx=1` ليعمل كـ `htmx-indicator`)، و`toast.html` (تنبيه لحظي أسفل منتصف الشاشة يختفي بعد 5 ثوانٍ عبر `data-toast`، جاهز لمقايضات HTMX)، و`pager.html` (مكوّن ترقيم موحّد `page_obj` + `qs`) — كلها معروضة في `/design/`.
- **وضع داكن** وفق تعديل PRD 0.7: كتلة `[data-theme="dark"]` في `static/css/tokens.css` بقيم `--dark-*` تُعاد ربطها عبر `var()` دون مساس قيم الوضع الفاتح أو درجات الخطورة (PRD 4.2.2)؛ زر `#theme-toggle` في الشريط الجانبي مع `aria-label`، وسكربت ما قبل الرسم في `base.html` و`base_auth.html` يمنع الوميض ويقرأ `localStorage` (`uas-theme`) ثم `prefers-color-scheme`.
- **تنقّل الجوال** عند `max-width: 640px`: الشريط الجانبي يصبح شريطًا سفليًا ثابتًا مع `safe-area-inset-bottom` وتحشية للمحتوى والتذييل.
- **7 اختبارات جديدة** في `tests/test_ui_components.py` تغطي رسم المكوّنات الثلاثة وروابط الترقيم ومنطق العرض الشرطي.
- **i18n:** 5 مدخلات إنجليزية جديدة في `locale/en/LC_MESSAGES/django.po` (1280 مدخلًا) مع compile عبر `scripts/po_tools.py`.

#### غُيِّرَت
- **توحيد الترقيم:** استُبدلت كتل الترقيم اليدوية في `templates/auditlog/log_list.html` و`templates/notifications/notification_list.html` و`templates/periodic_review/review_list.html` بمكوّن `components/pager.html`.
- **منع الإرسال المزدوج** في `static/js/app.js`: تعطيل أزرار الإرسال عند إرسال نماذج POST (دون المساس بأزرار تُرسل قيمًا مسماة)، مع الإبقاء على سلوك طيّ الشريط الجانبي.
- **`static/css/app.css`:** أنماط المكوّنات الجديدة (`uas-spinner`، `uas-toast`، `uas-pager`، أصناف تبديل المظهر) وكتلة الجوال و`@keyframes uas-spin` داخل حارس `prefers-reduced-motion` — بلا أي hex خارج `tokens.css`.
- **أيقونات sprite:** إضافة `i-moon` و`i-sun` (Lucide رسمي) إلى `templates/components/_icons.html`.
- **PRD:** تعديل §10.3 في `docs/PRD-unified-audit-system-v0.7.md` (سجل التعديلات 0.7 بتاريخ 2026-12-06) — قبول وضعين فاتح/داكن مع تثبيت ألوان الوضع الفاتح ودرجات الخطورة؛ وتحديث `docs/design-system.md` و`AGENTS.md` و`DESIGN.md` لتوثيق الآلية والمكوّنات الجديدة.

### توحيد رقم إصدار وثيقة PRD (2026-12-06)

#### غُيِّرت
- **إعادة تسمية الوثيقة الحاكمة:** `docs/PRD-unified-audit-system-v0.4.md` أصبحت [`docs/PRD-unified-audit-system-v0.7.md`](docs/PRD-unified-audit-system-v0.7.md) ليعكس اسم الملف الإصدار الفعلي للوثيقة (v0.6 — جاهزة للاعتماد النهائي وفق القسم 0 وسجل إصداراتها)، بعد أن ظل الاسم جامدًا على v0.4 منذ النقل إلى `docs/` بينما ترقّت الوثيقة إلى v0.5 ثم v0.6.
- **تحديث كل الإشارات إليها** في `README.md` و`docs/README.md` و`AGENTS.md` و`CLAUDE.md` و`CHANGELOG.md` و`PRODUCT.md` ومواصفات الوحدات في `docs/specs/` وخطط/قوائم `tasks/`.
- **المرجع الحاكم في المواصفات:** «PRD v0.4» أصبح «PRD v0.6» في ترويسات `docs/specs/` (followup وnotifications وperiodic-review وreporting وsettings-i18n وsystem-audit-log)، وحالة الاعتماد في `README.md` و`docs/README.md` صارت v0.6.
- **سجل تاريخ الإصدارات (v0.1–v0.6)** في القسم 0 من PRD وفي مدخلات CHANGELOG التاريخية بقي كما هو دون تعديل كسجل تاريخي.

### استدامة ملفات `media/` في نشر Docker Compose (2026-12-06)

#### غُيِّرت
- **`docker-compose.yml`:** خدمة `web` تُركِّب وحدة تخزين دائمة `media` على `/app/media` — أدلة العمل والمرفقات المرفوعة (`EvidenceFile` و`ResponseAttachment`) كانت تُخزَّن سابقاً داخل طبقة الحاوية فتضيع عند كل `docker compose build && up -d`؛ الآن تبقى عبر تحديثات الإصدار وتدخل نطاق النسخ الاحتياطي وفق B14/POL-IS05.
- **توثيق النشر** `docs/deployment.md`: بند `web` في §3.3 ونطاق النسخ في §5 يوضحان الوحدة الدائمة الجديدة.

#### الأمان
- لا تغيير على آليات التحميل أو الصلاحيات: تنزيل الأدلة يبقى عبر `FileResponse` المصادَق عليه ومفحوص صلاحياً، ووحدة التخزين داخلية بلا منفذ مكشوف.

### اعتماد أيقونات Lucide الموحّدة (sprite + مكوّن استهلاك) (2026-12-06)

#### أُضيفت
- **sprite Lucide رسمي v0.548.0 (ISC)** في `templates/components/_icons.html` — 16 رمزًا بأسماء المكتبة الرسمية بلا تسميات مخصّصة، مع بيان المصدر والترخيص في `static/vendor/lucide/LICENSE-lucide.md` (تزويد محلي بلا npm/CDN — ملائم لبيئة air-gapped).
- **مكوّن استهلاك موحّد** `templates/components/icon.html` — نقطة الاستهلاك الوحيدة للأيقونات: `{% include "components/icon.html" with name="bell" %}`، مع علم `flip` اختياري للأيقونات الاتجاهية وصنف CSS `.uas-icon` في `static/css/app.css`.
- **انعكاس الأيقونات الاتجاهية في RTL** (بصري.10.1): قاعدة `[dir="rtl"] .uas-icon-flip` مطبَّقة على سهم طي الشريط الجانبي وأيقونة الخروج دون تغيير سلوك LTR.
- **حارس اختبار** `tests/test_icons.py` (4 اختبارات): رفض مرجع `#i-*` بلا رمز مقابل، تكرار معرّف رمز، استهلاك مباشر لـ`<use href="#i-">` خارج المكوّن، وتصيير فعلي للوحة المؤشرات يتحقق من تطابق المراجع المُصيَّرة مع الرموز المعرَّفة.
- **توثيق:** الخطة وقائمة التنفيذ في `tasks/plan-lucide-icons.md` و`tasks/todo-lucide-icons.md`، وتحديث جدول المكوّنات في `DESIGN.md`.

#### غُيِّرت
- **تفريق الأيقونات المكرّرة دلاليًا** في `templates/base.html` (17 مرجعًا): كل رابط تنقّل صار بأيقونة Lucide مميّزة (`i-layout-dashboard`، `i-building-2`، `i-calendar-days`، `i-clipboard-check`، `i-list-checks`، `i-file-search`، `i-calendar-sync`، `i-shield-check`، `i-users-round`، `i-sliders-horizontal`، `i-inbox`، `i-bell`، `i-user-round`، `i-globe`، `i-log-out`، `i-chevron-left`) بدل تشارك ثلاثة روابط `i-list` واثنين لكل من `i-shield` و`i-calendar` و`i-globe` — بلا أي تغيير في الألوان أو الأحجام (بصري.10.2).
- **الاختبارات:** 4 اختبارات جديدة — **الحزمة الكاملة 739/739 خضراء** (7 متخطَّاة معروف محليًا) مع `check` و`makemigrations --check` نظيفتين.

### تنفيذ وحدة settings-i18n — الإعدادات المركزية والترجمات والقوائم المرجعية (الوحدة 3 من خريطة PRD 4.1) (2026-12-06)

#### أُضيفت
- **تطبيق `apps.settings_i18n`** وفق المواصفة المعتمدة [`docs/specs/settings-i18n.md`](docs/specs/settings-i18n.md) (القرارات س1–س4 بموافقة المالك): نموذج **`SystemSettings` مفرد (singleton)** مكتوب الحقول (اسم الشركة، اسم القسم، نص تذييل التقارير «محدود التداول»، `updated_by`/`updated_at`) مع `load()` يُنشئ السجل بقيم افتراضية آمنة عند أول زيارة (قرار س1)، ونموذج **`OfficialHoliday`** (تاريخ فريد، اسم، `created_by`/`created_at`)، وثابت شيفرة **`WORKING_WEEKDAYS`** (الأحد–الخميس) بعرض مقروء فقط دون تحرير وفق §2.7 (قرار س4).
- **شاشة `/settings/`** بصلاحية `settings.edit` القائمة أصلًا (`sysadmin` في بذور الأدوار، و`head` يصل عبر منحه الشامل «الكل» على نمط صفحات الإدارة — بلا تعديل على `seed_roles.py`): نموذج تحرير بيانات المؤسسة، وبطاقة «أيام العمل الأسبوعية»، وجدول العطل الرسمية مع فلتر سنة ونموذج إضافة عطلة وزر حذف لكل صف (POST فقط)، ورسائل نجاح عبر `messages`، ورابط «الإعدادات» في شريط التنقل بشرط `settings.edit`.
- **أحداث سجل تدقيق ثلاثة** داخل `transaction.atomic` عبر `record()`: `settings_updated` (بمفاتيح الحقول دون قيم حساسة)، و`holiday_created` (التاريخ + الاسم)، و`holiday_deleted` (التاريخ) — مع إضافة رموزها إلى قاموس التسميات `apps/auditlog/labels.py` (83 رمزًا) وعرضها في `/audit-log/` (تكامل مع الوحدة 2).
- **التحقق:** رفض تاريخ عطلة مكرر برسالة تحقق (`OfficialHolidayForm.clean_date`) ورسالة «تعذر حفظ العطلة الرسمية.» عند الفشل، ورفض الإعدادات الفارغة.
- **ترحيل جديد** لتطبيق الوحدة فقط (`apps/settings_i18n/migrations/0001_initial.py`), وبرمجيات التقارير المركزية و`lookups` وخدمة حساب أيام العمل خارج نطاق v1.0 (قرارات س2/س3/س4) وبلا أي جداول ترجمات وفق §8.4.
- **16 اختبارًا جديدًا** في `tests/test_settings_views.py` (صلاحيات الأدوار الستة، الـsingleton والقيم الافتراضية، الحفظ والحدث، رفض الفراغ والتكرار، إضافة/حذف عطلة وأحداثها، رفض GET على إنشاء العطلة، فلتر السنة، المساران ar/en) — **الحزمة الكاملة 735/735 خضراء** مع 7 اختبارات متخطَّاة معروف محليًا، و`check` و`makemigrations --check` و`pip-audit` نظيفة.
- **i18n:** 24 مدخلًا إنجليزيًا جديدًا في `locale/en/LC_MESSAGES/django.po` بإلحاق يدوي إضافات-فقط (1280 مدخلًا) ثم compile عبر `scripts/po_tools.py`.
- **توثيق:** فهرس المواصفات الصف 3 → ✅ منفَّذة، وخطة وقائمة تنفيذ الوحدة في `tasks/`.

### تنفيذ وحدة system-audit-log — سجل تدقيق النظام (الوحدة 2 من خريطة PRD 4.1) (2026-12-06)

#### أُضيفت
- **شاشة `/audit-log/` قارِئة فقط** وفق المواصفة المعتمدة [`docs/specs/system-audit-log.md`](docs/specs/system-audit-log.md) (القرارات س1–س4 بموافقة المالك): قائمة أحداث `AuditEvent` بترتيب زمني تنازلي وترقيم 50/صف مع فلاتر (رمز الحدث من قائمة الأكواد الفعلية لا القاموس، المستخدم على `username_snapshot`، نوع الكائن، النتيجة، مدى التاريخ)، وصف تفاصيل يفكّك حقل `detail` (JSON) قراءةً (قرار س1).
- **قاموس تسميات عربية** في `apps/auditlog/labels.py` لأكواد الأحداث الثمانين القائمة في الشيفرة مع سقوط آمن `event_label(code)` إلى الرمز الخام لأي حدث جديد (قرار س4).
- **تصدير السجل المُصفَّى إلى Excel xlsx** (قرار س2): مسار `audit-log/export/` بصلاحية `auditlog.view` نفسها عبر `openpyxl` (ورقة RTL، بلا تخزين على القرص وبلا حدث تدقيق) — قراءة فقط دائمًا، والأرشفة 10 سنوات (POL-IS06) خارج نطاق v1.0 (قرار س3).
- **رابط «سجل التدقيق»** في شريط التنقل بشرط `auditlog.view` (head والكل، supervisor وsysadmin؛ وإقصاء auditor وviewer وauditee وفق PRD 9.2) — بلا صلاحيات جديدة ولا ترحيلات.
- **17 اختبارًا جديدًا** في `tests/test_auditlog_views.py` (صلاحيات الأدوار الستة، الفلاتر والترقيم على المسارين ar/en، صف التفاصيل، محتوى التصدير وفلاتره وصلاحياته، ثبات القراءة، سقوط التسميات) — **الحزمة الكاملة 719/719 خضراء** مع 7 اختبارات متخطَّاة معروف محليًا، و`check` و`makemigrations --check` و`pip-audit` نظيفة.
- **i18n:** 90 مدخلًا إنجليزيًا جديدًا في `locale/en/LC_MESSAGES/django.po` بإلحاق يدوي إضافات-فقط (1236 مدخلًا).
- **توثيق:** المواصفة الحالة ✅ معتمدة v1.0 والقرارات مُغلقة، وفهرس المواصفات صف 2 ✅ منفَّذة، وخطة وقائمة تنفيذ الوحدة في `tasks/`.

### لوحة مؤشرات سجل الأعمال الرقابية الدورية والتصدير — تحسين ق6 (إضافة v1.1) (2026-12-06)

#### أُضيفت
- **قسم «مؤشرات سجل الأعمال الرقابية الدورية» في `/reports/kpis/`** (قرار م1 — ضمن لوحة المؤشرات القائمة بفلاتر السنة/الربع نفسها): بطاقات (الإجمالي، مقبولة، أُعيدت لاستيفاء، مخالفة، نسبة المخالفات) وجداول توزيع حسب نوع المعاملة والشعبة والمدقق واتجاه شهري — كلها استعلامات تجميعية قراءة-فقط عبر `compute_periodic_review_summary` في `apps/reports/services.py` بلا جداول جديدة ولا أحداث تدقيق للقراءة (قرارات م2/ق6).
- **تصدير السجل إلى Excel xlsx** (قرارا م3/م4): مسار `periodic-review/export/` بصلاحية `dashboard.view` يُخرج السجل بعد تطبيق فلاتر القائمة نفسها عبر `openpyxl` (ورقة RTL، بلا تخزين على القرص)، وزر «تصدير Excel» في قائمة السجل يحمل الفلاتر الحالية.
- **10 اختبارات جديدة** في `tests/test_periodic_review_analytics.py` (حسابات الملخص وفلترة الربع، قسم اللوحة وحالته الفارغة، محتوى xlsx وترتيبه وفلاتره، صلاحيات التصدير لـviewer/sysadmin/auditee) — **الحزمة الكاملة 702/702 خضراء** مع 7 اختبارات متخطَّاة معروفة محليًا، و`check` و`makemigrations --check` و`pip-audit` نظيفة.
- **i18n:** 11 مدخلًا إنجليزيًا جديدًا في `locale/en/LC_MESSAGES/django.po` بإلحاق يدوي إضافات-فقط (1166 مدخلًا).
- **توثيق:** المواصفة `docs/specs/periodic-review.md` أُضيف لها قسم §8 وقرارات م1–م4 مُغلقة بموافقة المالك (✅ v1.1)، وفهرس المواصفات محدَّث.

### تنفيذ وحدة periodic-review — سجل الأعمال الرقابية الدورية (M5) (2026-12-06)

#### أُضيفت
- **تطبيق `apps/periodic_review`** وفق قرار PRD §3.1 والمواصفة المعتمدة `docs/specs/periodic-review.md` (القرارات ق1–ق6 بموافقة المالك): نموذج `PeriodicReview` الخفيف (نوع المعاملة من قائمة §3.3 الثابتة العشرة، والشعبة FK إلى `AuditableEntity`، والمدقق، وتاريخا العملية/التدقيق، والنتيجة: مقبولة/أُعيدت لاستيفاء/مخالفة، والملاحظات، والربط الاختياري بملاحظة قائمة عند المخالفة فقط — تحقق نموذج + CheckConstraint قاعدي)، بلا آلة حالات وبلا حذف.
- **شاشة `/periodic-review/`** بتصفية (النوع، الشعبة، المدقق، النتيجة، مدى تاريخ العملية) وترقيم ونموذجي إضافة/تعديل، ورابط «الأعمال الرقابية الدورية» في شريط التنقل، بمسارَي ar/en وفق نظام التصميم.
- **صلاحية `periodic_review.write`** في بذور الأدوار (supervisor + auditor، وhead يملك الكل)؛ والعرض لمن يملك `dashboard.view`؛ وإقصاء `auditee` و`sysadmin`.
- **أحداث سجل تدقيق append-only أربعة:** `periodic_review_created` و`periodic_review_updated` و`periodic_review_finding_linked` و`periodic_review_finding_unlinked` داخل نفس `transaction.atomic`.
- **12 اختبارًا جديدًا** في `tests/test_periodic_review.py` (القواعد النموذجية، الصلاحيات حسب الدور، الأحداث الأربعة، التصفية، المساران ar/en) وتحديث حارس مصفوفة RBAC — **الحزمة الكاملة 692/692 خضراء** مع 7 اختبارات متخطَّاة معروفة، و`makemigrations --check` نظيف، و`pip-audit` نظيف.
- **i18n:** 32 مدخلًا إنجليزيًا جديدًا في `locale/en/LC_MESSAGES/django.po` بإلحاق يدوي إضافات-فقط ثم الترجمة (1155 مدخلًا).

#### غُيِّرت
- **`docs/specs/README.md`:** صف الوحدة 14 (`periodic-review`) أصبح «✅ منفَّذة v1.0 — 692 اختبارًا ناجحًا (الإجمالي) — PR #30»، وتحديث README عدد الاختبارات وتطبيقات M5.

### تنفيذ وحدة reporting الكامل — التقارير ولوحات المؤشرات والتصدير (M4) (2026-12-06)

#### أُضيفت
- **تطبيق `apps/reports` منفّذًا بأكمله عبر سبع مراحل** فقا؋ لخطة `tasks/plan-reporting.md`: النماذج الخمسة والهجرة، ولوحة المؤشرات §4.7 (أربعة رقابية وفق حدود POL-RM02 + خمسة أداء ربع سنوية من D17/D18/D22)، وكتالوج §4.5 والإنشاء بترقيم تسلسلي سنوي، وتقرير تبادل الأدوار §4.21، والنصوص الثابتة بإصدارات D15، وتوليد PDF وفق نموذج §4.8 بمحرك WeasyPrint 70.0 وخط Noto Naskh Arabic مضمَّن مع دورة حالات §4.17 والعلامة المائية وبصمة SHA-256، وتوزيع D23 بمفتاح append-only وPDF محمي بكلمة مرور عبر pikepdf مشفّرة الحقل تُعرض لمدير القسم وحده وبلا إرسال بريدي، وترحيل Excel س13.10 بقوالب XLSX/CSV قياسية ومعاينة إلزامية والتزام idempotent مع أحداث التدقيق الثلاثة، وشاشات `/reports/` و`/reports/kpis/` و`/reports/import/` بمسارَي ar/en وفق نظام التصميم، وصلاحيات report.* في بذور الأدوار.
- **36 اختبارًا جديدًا** في `tests/test_reports.py` و`tests/test_reports_import.py` (المؤشرات وحدودها، دورة الحالات وبواباتها، توليد PDF ومطابقة القالب، SHA-256، التوزيع وتشفير كلمة المرور وخصوصيتها، الترحيل idempotent ورفض الملف الفاسد، السلاسلية والمساران ar/en) — **الحزمة الكاملة 680/680 خضراء** مع 7 اختبارات متخطّة معروفة، و`makemigrations --check` نظيف.
- **i18n:** 29 مدخلاً إنجليزياً جديداً في `locale/en/LC_MESSAGES/django.po` بإلحاق يدوي إضافات-فقط.
- **توثيق:** قسم متطلبات توليد PDF (مكتبات pango) في `docs/deployment.md` وثباتها في `Dockerfile` وملف CI.

#### غُيِّرت
- **`docs/specs/README.md`:** صف الوحدة 13 أصبح «✅ منفّذة v1.0 — 680 اختبارًا ناجحًا (الإجمالي) — PR #29»، وتحديث README عدد الاختبارات وتطبيقات M4.
- **إغلاق `tasks/plan-reporting.md` و`tasks/todo-reporting.md`:** جميع المراحل السبع مكتملة ونقطة التفتيش النهائية خضراء — الدمج بيد المالك عبر PR #29.

### اعتماد مواصفة وحدة reporting وإعداد خطة تنفيذها — M4 (2026-12-06)

#### أُضيفت
- **إغلاق القرارات ق1–ق5 بموافقة المالك** في `docs/specs/reporting.md` وتحديث حالتها إلى «✅ معتمدة v1.0»: كتالوج §4.5 كاملًا مع رأي مهني يدوي مُدار (ق1)، وتوليد PDF داخل الوحدة في M4 (ق2)، وكيان `ReportTextVersion` للنصوص الثابتة بإصدارات وتاريخ نفاذ D15 (ق3)، وترحيل Excel بمسار معاينة إلزامي لنطاق الملاحظات التاريخية وحالاتها وإغلاقاتها فقط (ق4)، وتوزيع D23 بتسجيل وتنزيل محمي بكلمة مرور مشفّرة الحقل دون إرفاق بريدي (ق5).
- **خطة التنفيذ `tasks/plan-reporting.md` وقائمة التنفيذ `tasks/todo-reporting.md`** — سبع مراحل: نموذج البيانات، لوحة المؤشرات §4.7، الكتالوج والتقارير التشغيلية وتبادل الأدوار §4.5/§4.21، توليد PDF وفق قالب §4.8 بمحرك WeasyPrint، التوزيع D23، ترحيل Excel س13.10، ثم الشاشات والصلاحيات والاختبارات والتوثيق — بانتظار موافقة المالك قبل بدء أي كود.

#### غُيِّرت
- **`docs/specs/README.md`:** صف الوحدة 13 أصبح «✅ معتمدة v1.0 — القرارات مغلقة، بانتظار الخطة والتنفيذ».

### مسودة مواصفة وحدة reporting — التقارير ولوحات المؤشرات والتصدير (M4) (2026-12-05)

#### أُضيفت
- **مسودة `docs/specs/reporting.md`** (بلا أي كود): نطاق الوحدة على نمط المواصفات المعتمدة — لوحة المؤشرات (4.7: أربعة رقابية بحدود POL-RM02 + خمسة أداء ربع سنوية)، وكتالوج التقارير الدورية والتشغيلية وتبادل الأدوار (4.5 و4.6 و4.21)، وتوليد PDF لتقرير نتائج التدقيق وفق النموذج المعتمد 4.8 (A4 أفقي، خط Noto Naskh Arabic مضمَّن ق4.7، علامة «مسودة»، SHA-256 للصادر غير القابل للتعديل، حالات 4.17)، وتصدير Excel + PDF (B8) بمحرك WeasyPrint دون إنترنت (B13)، وتوزيع التقارير (D23) مع PDF محمي بكلمة مرور مشفَّرة على مستوى الحقل تظهر لمدير القسم وحده (ق4.13/ق4.14/§12.8)، وترحيل بيانات Excel (س13.10) بمعاينة تحقق قبل الالتزام، وتطبيق جديد `apps/reports` بنماذج `PeriodicReport`/`ReportVersion`/`ReportDistribution`/`ReportTextVersion`/`ReportImportBatch`.
- **خمسة قرارات مفتوحة (ق1–ق5) بانتظار موافقة المالك:** نطاق الكتالوج وموضع الرأي المهني، وموضع توليد PDF (جدولته §15.1 في M2 دون تنفيذ)، ومصدر النصين الثابتين (كيان `ReportTextVersion` بإصدارات D15)، وآلية ونطاق ترحيل Excel، وآلية التوزيع مقابل B15 (تسجيل + تنزيل محمي بلا إرفاق بريدي).
- **تحديث `docs/specs/README.md`:** صف الوحدة 13 أصبح «✍️ مسودة مفتوحة القرارات — بانتظار موافقة المالك» مع رابط المواصفة.


### وحدة notifications — التنبيهات والمواعيد النهائية (M3) (2026-12-05)

#### أُضيفت
- **تطبيق `apps/notifications`:** نموذج `Notification` بمفتاح UUID وكتالوج ثمانية أحداث (بدء مهلة الرد، تذكيرها، تأخرها، تجاوز مُدى الإغلاق، الحرجة/تجاوز حد التحمّل، المهام المتأخرة، اقتراب موعد التدقيق، التنبيه الأمني B14) مع قيد تفرّد دوري (`event_code` + المستلم + الهدف + مفتاح الفترة `due_date`) يمنح التكرار الدوري المحدَّد (أسبوعي للمهام، ومراحل 30/60/90 للإغلاق) والحذف المنطقي فقط.
- **قناتان حسب مصفوفة المواصفة:** النظام + البريد الداخلي لثلاثة أحداث (بدء مهلة الرد وتذكيرها والحرجة/تجاوز التحمّل)، وبريد عام مترجم يتضمّن المرجع والرابط دون أي تفاصيل ملاحظات أو أدلة (B15)؛ وفشل إرسال البريد لا يُفشل الإجراء المصدر ويُعاد تجريبه في المسح الدوري (قرار ق2).
- **المحرّك الدوري (قرار ق1):** أمر الإدارة `notifications_scan` بخمس ماسحات منعكّسة (تذكير مهلة الرد قبل يوم، تأخر الرد للفريق مع استثناء عميل التدقيق، مُدى الإغلاق 30/60/90 من تاريخ الاستحقاق، المهام المتأخرة بتكرار أسبوعي، اقتراب موعد التدقيق خلال 30 يوماً — قرار ق5 بتنبيه واحد لكل دورة) مع توثيق الجدولة في `docs/deployment.md`.
- **الربط الفوري:** تنبيه عميل التدقيق عند الإرسال الرسمي للملاحظة، وتنبيه مديري الأقسام عند اعتماد ملاحظة حرجة أو وضع علامة تجاوز حد التحمّل، وتنبيهات أمنية للمديرين عن قفل الحساب وفتحه وإنشاء الحسابات وإعادة ضبط MFA وتعطيل الحساب وتنفيذ طلبات الوصول (B14). لا صلاحيات جديدة — الوصول بملكية التنبيه فقط (قرار ق3 و§3.1 من المواصفة).
- **شاشة التنبيهات:** قائمة بتصفية (غير المقروء/الكل) وتبويات بـ20 صفحة، وتعليم فردي وتعليم الكل، مع عدّاد في شريط التنقل عبر معالج سياق وأيقونة `i-bell` جديدة، وروابط مباشرة إلى هدف كل تنبيه (ملاحظة/مهمة/كيان/إدارة المستخدمين).
- **سجل التدقيق (قرار ق4):** حدثان `notification_read` و`notifications_all_read` لإجراءات المستخدم فقط دون توليد التنبيهات آلياً.
- **i18n:** 29 مدخلاً إنجليزياً جديداً في `locale/en/LC_MESSAGES/django.po` (الإجمالي في `.mo`: 922) بإلحاق يدوي مستقر إضافات-فقط.
- **34 اختباراً جديداً** في `tests/test_notifications.py` (النموذج/التفرّد/المسحات الخمس ومفاتيح الفترة/B15/فشل البريد وإعادة الإرسال/الخصوصية/404/سجل التدقيق/العربية والإنجليزية) — **الحزمة الكاملة 644/644 خضراء**، و`makemigrations --check` نظيف، وحارس نظام التصميم البصري والترجمة بلا مخالفات.

### وحدة followup — متابعة الملاحظات وإغلاقها (M3) (2026-12-05)

#### أُضيفت
- **نموذج `FollowupRound`:** جولات متابعة لكل توصية بأربع حالات معتمدة (قيد التنفيذ / منجز جزئياً / منجز / غير منجز — قرار ق2)، بترقيم تلقائي لكل توصية مع قيد UNIQUE شرطي على الجولات غير الملغاة، وثبات كامل بعد الإنشاء (`save()` يرفع `ValidationError`)، وملاحظات تقدم إلزامية عند «منجز» أو «غير منجز»، وإلغاء منطقي فقط عبر `cancel()` مع رفع `ValidationError` من `delete()`، وبوابة حالات صارمة: لا جولات إلا على ملاحظة مُرسلة لعميل التدقيق ولم تُغلق (§4.16).
- **حقول متابعة `Finding`:** `is_repeat` و`previous_finding` (علامة تكرار D17 بمرجع إلزامي متقابل في `clean()`: لا مرجع لملاحظة مسودة أو ملغاة أو متكررة أصلًا — لا سلاسل تكرار، ولا ذاتية، وتجميد الحقلين بعد الإغلاق) و`closure_due_date` المشتق آلياً = تاريخ الاعتماد + مدة الإغلاق المعيارية 30/60/90 حسب الخطورة (قرار ق1) مع إعادة الحساب عند تغيّر الخطورة، وخاصية `is_overdue`.
- **قيد الإغلاق (D17 — قرار ق4):** لا انتقال `قيد المعالجة ← مغلقة` إلا بجولة متابعة غير ملغاة لكل توصية غير ملغاة؛ مسار الإبقاء على الاعتراض (`تم الرد ← مغلقة` في مراجعة الردود) معفى بحكم تَحَسُّم الاعتراض.
- **شاشات المتابعة (قرار ق5):** صفحة «متابعة الملاحظات» بتبويبات (قيد المتابعة / متأخرة عن موعد الإغلاق / مغلقة / ملاحظات متكررة) مع عدّادات على كامل النطاق المرئي ومرشّح جهة، وتبويب «المتابعة» في تفاصيل الملاحظة (جولات كل توصية + تسجيل جولة + إلغاء + تعليم/رفع التكرار)، ورابط في الشريط الجانبي مصان بالصلاحية.
- **الواجهات والصلاحيات:** أربع واجهات كتابة بصلاحية `followup.update` (موجودة مسبقاً في مصفوفة 9.2: مدير القسم/مسؤول الشعبة/مدقق) مع حصر الفريق (`_can_write`) — المدقق عضو المهمة فقط (القرار 🔹)، وقراءة القائمة بصلاحية `reports.view_all`، مع رؤية أفقية عبر `visible_findings`.
- **سجل التدقيق:** أربعة أحداث جديدة `followup_round_created` و`followup_round_cancelled` و`finding_repeat_marked` و`finding_repeat_unmarked` عبر `_record`.
- **i18n:** 45 مدخلاً إنجليزياً جديداً في `locale/en/LC_MESSAGES/django.po` (الإجمالي في `.mo`: 893) بدمج مستقر إضافات-فقط، واختبارات عرض عربي/إنجليزي للقائمة.
- **63 اختباراً جديداً** في `tests/test_followup.py` (نماذج/قيود/ترقيم/ثبات/بوابات حالات/إغلاق D17/تكرار/تواريخ استحقاق/صلاحيات/عزل فريق/قائمة/تبويب/i18n) وتحديث اختبار دورة الحياة في `tests/test_responses_models.py` ليعكس قيد الإغلاق الجديد — **الحزمة الكاملة 610/610 خضراء**، و`makemigrations --check` نظيف، وحارس نظام التصميم البصري بلا مخالفات.

### وحدة auditee-response — ردود عميل التدقيق (M3) (2026-12-05)

#### أُضيفت
- **تطبيق `apps/responses`:** نموذج `ManagementResponse` بنسخ مرقّمة غير قابلة للتعديل (التصحيح بنسخة جديدة دون حذف السابقة) مرتبطة بالـ FK PROTECT إلى **الملاحظة مباشرة** مع خطة معالجة وتاريخ مستهدف ووقفة موافقة/اعتراض بمبرر إلزامي عند الاعتراض، وقيود CHECK، ولقطة مهلة الرد الفعلية والسبب عند التقديم (§2.1)، وإلغاء منطقي عبر `cancel()` مع رفع `ValidationError` من `delete()`، ونموذج `ResponseAttachment` مستقل (≤10MB بفحص الامتداد والتوقيع السحري، مسار UUID غير قابل للتخمين، بصمة SHA-256، وحجب أرقام البطاقات البنكية الكاملة في النص واسم الملف بخوارزمية Luhn — B5 وB11 و§11.1 و§12.4).
- **الانحراف المتعمّد عن حرفية PRD 7.3 (القرار ف1):** يربط 7.3 جدول `management_responses` بالتوصية، بينما مسار سلوك 4.2.1 وواجهة الوحدة يُجيبان عميل التدقيق عن الملاحظة وخطة معالجتها كاملة؛ لذا اعتُمد FK إلى الملاحظة مباشرة (والرد يظهر ضمن تفاصيلها مع توصياتها)، مع ظل الاستجابة في نسخ الرد الرقمية. اعتُمد هذا الانحراف صراحةً في القرار ف1 من مواصفة الوحدة [`docs/specs/auditee-response.md`](docs/specs/auditee-response.md) بموافقة المالك 2026-12-05، وتوثَّق هنا مرجعاً.
- **تمديد حالات الملاحظة (§4.16):** خمس حالات جديدة على `Finding` بمصفوفة انتقالات صارمة في `save()` (مرسلة لعميل التدقيق → بانتظار الرد → تم الرد (قيد مراجعة المدقق) → قيد المعالجة/مغلقة) مع ختم `sent_to_auditee_at` و`closed_at`، وحقلا `response_deadline`/`response_deadline_reason`، ومزامنة حالة التوصيات، وحقول `User.entity` FK لربط عميل التدقيق بكيانه (ف3) وصلاحية `finding.send_to_auditee` (ف2).
- **بوابة عميل التدقيق (§9.4):** صفحة «ملاحظات جهتي» بعزل أفقي صارم على مستوى الخادم (404 لغير كيان الملاحظة، 403 لفريق التدقيق)، وصفحة تفاصيل للعميل بنسخ الردود وتعليقات المدقق، وأول عرض يفتح نافذة الرد (SENT→AWAITING) مع حدث سجل `response_window_opened`، وعرض `response_cancel` لإلغاء الرد المنطقي من صاحبه حصراً قبل قرار المراجعة وقبل انقضاء المهلة مع إعادة الحالة وحدث `response_deleted`.
- **دورة المراجعة الثلاثية:** تقديم الرد بنسخة مرقّمة (حدث `response_submitted`) وقرار المدقق الثلاثي: قبول → «قيد المعالجة»، استيضاح بإلزام السبب → عودة «بانتظار الرد» بنسخة جديدة، إبقاء مع الاعتراض → إغلاق بختم `closed_at`، مع أحداث السجل `response_accepted` و`response_clarification_requested` و`response_objection_kept` وقسم «ردود إدارة الكيان» في تفاصيل الملاحظة، واستكمال `recipients` في حدث `finding_sent_to_auditee` (B7).
- **i18n:** 102 مدخلاً إنجليزياً لنصوص الوحدة (كود وقوالب) في `locale/en/LC_MESSAGES/django.po` (الإجمالي في `.mo`: 848) بدمج مستقر يحفظ ترتيب الكتالوغ (إضافات فقط)، مع اختبارَي تعريب برمجي وصفحي لبوابة العميل (F2).
- **98 اختباراً جديداً** في `tests/test_responses_models.py` (25) و`tests/test_responses_views.py` (21) و`tests/test_response_attachments.py` (18) و`tests/test_auditee_gate.py` (17) و`tests/test_findings_send_views.py` (15) واختبارَي التدويل — **الحزمة الكاملة 547/547 خضراء (صفر انحدار عن 449)**، و`makemigrations --check` نظيف، وحارس التصميم البصري وحارس نصوص القوالب بلا مخالفات، مع مراجعة جودة كاملة أغلقت ثلاث ملاحظات (فجوة إلغاء الرد §3.1-6، تسجيل فتح نافذة الرد B7، استكمال recipients).

### وحدة findings-recommendations — الملاحظات والتوصيات (M2) (2026-12-05)

#### أُضيف
- **تطبيق `apps/findings`:** نموذج `Finding` مرتبط إلزامياً بمهمة التدقيق بـPROTECT مع ورقة عمل اختيارية (قرار ف3)، والرقم المتسلسل التلقائي `<رقم المهمة>.<التسلسل>` بقيود UNIQUE لكل مهمة (ف2)، ودورة حياة حالتين (مسودة/معتمدة) بمصفوفة انتقالات صارمة مفروضة في `save()` (ف1)، ومنع الحذف النهائي — الإلغاء منطقي فقط (PRD 4.3).
- **مصفوفة الخطورة 4.2.2:** اشتقاق درجة الخطورة تلقائياً من الاحتمالية والأثر عبر مصفوفة 5×5 (25 خانة) دون حساب خارجها، وفئات الخطورة العشر (D13) مع مستوى الشهية المشتق، وعلامة «تجاوز حد التحمّل» (§4.6) بقرار مُسجَّل إلزامي.
- **الجوهرية (D20):** جوهرية تلقائية لدرجتي «حرج» و«عالٍ»، ووسم يدوي لدرجات أدنى يتطلب سبباً مُسجَّلاً والمعتمِد (`finding_materiality_overridden`).
- **المصدر الإلزامي (D19):** ثلاثة مصادر (تدقيق داخلي / تقرير جهة رقابية / المدقق الخارجي)، مع الحجز الرقابي التلقائي لمصدر رقابي أو تجاوز تحمّل (§8.2) ورفعه بقرار مدير القسم المُسجَّل (`tolerance.approve` لمدير القسم وحده) مع حقلي التتبع `regulatory_hold_lifted_by/at` وإعادة الحجز عند إعادة وسم التجاوز.
- **نموذج `Recommendation`:** توصيات مرتبطة بـPROTECT ترث الحالة والتصنيف ونطاق التداول من الملاحظة في `save()`، والإلغاء المنطقي من كاتب الملاحظة في المسودة فقط دون حذف نهائي، وقيد ف5 في `Finding.save()`: لا اعتماد دون توصية واحدة على الأقل غير ملغاة.
- **دورة الحياة والصلاحيات (§9.1–§9.3):** عروض إنشاء/تعديل/تقديم/اعتماد/إعادة/إلغاء بفصل صارم للمهام (لا أحد يعتمد عمله بنفسه، والإعادة لغير الكاتب بسبب إلزامي ف4 بنمط §9.6)، ورؤية أفقية عبر `visible_findings` حسب الدور، وحوار `finding.*` على كل العروض (B10)، وكتابة الملاحظات لفريق المهمة المُسند ضمن نطاقه حصراً.
- **تبويب «الملاحظات» في تفاصيل المهمة (§9.5):** جدول الملاحظات (الرقم المتسلسل، العنوان، النوع، درجة الخطورة بشارة المصفوفة، الجوهرية، الحجز الرقابي، الحالة، عدد التوصيات غير الملغاة، الكاتب) مع ملخص شارات الأعداد حسب الحالة والدرجة، وزر «ملاحظة جديدة» لمن يملك `finding.write` ضمن نطاقه في مهمة غير ختامية.
- **سجل التدقيق (B7):** أحداث `finding_created/updated/submitted/approved/returned/archived` و`recommendation_created/updated/archived` و`finding_materiality_overridden/finding_tolerance_breach_changed/finding_regulatory_hold_lifted` بالمُجرِّد وعنوان IP والتفاصيل.
- **i18n:** 130 مدخلاً إنجليزياً لنصوص الوحدة (كود وقوالب) في `locale/en/LC_MESSAGES/django.po` (الإجمالي في `.mo`: 747) بدمج مستقر يحفظ ترتيب الكتالوغ، مع تجميع `.mo` عبر `scripts/po_tools.py` واختبارَي تعريب الحالات وصفحة `/en/…` (F2).
- **74 اختباراً جديداً** في `tests/test_findings_models.py` (31) و`tests/test_findings_views.py` (41، يشمل تبويب الملاحظات عبر الأدوار B10) واختبارَي التدويل — **الحزمة الكاملة 449/449 خضراء (صفر انحدار عن 335)**، و`makemigrations --check` نظيف، وحارس التصميم البصري بلا مخالفات، مع مراجعة جودة كاملة بخمسة محاور (ف5 مُلتقَطة بطفرة).



### وحدة workpapers — أوراق العمل والأدلة (M2) (2026-12-05)

#### أُضيف
- **تطبيق `apps/workpapers`:** نموذج `Workpaper` مرتبط إلزامياً بـ`WorkProgramProcedure` بـPROTECT (§1)، والحالات الأربع (`draft/submitted_for_review/reviewed/returned_for_revision`) مع مصفوفة انتقالات صارمة بلا رجوع من الختامية مفروضة في `save()` (§2 و§4.12)، وقيود CHECK للأسباب الإلزامية واكتمال بيانات الاعتماد، ومنع الحذف النهائي — الإلغاء منطقي فقط (PRD 4.3).
- **نموذج `EvidenceFile`:** تخزين بمسار `evidence/<uuid ورقة العمل>/<uuid>.<امتداد>` غير قابل للتخمين (B5 و§4)، وبصمة SHA-256 والحجم والاسم الأصلي عند الرفع (8.2)، وإقرار PAN إلزامي (B11)، ووحدة فحص الأدلة: الامتداد والنوع المعلن وتوقيع المحتوى (magic bytes) للأنواع الثمانية المعتمدة (§4) وفحص PAN النصي (نمط + Luhn) لمحتوى `txt/csv` واسم الملف (§5)، وسقف 50MB (§11.1)، والسحب المنطقي قبل «مُراجَعة» من الرافع نفسه (§3).
- **دورة الحياة والرؤية:** إنشاء ورقة العمل كمسودة فقط لعضوية الفريق ذي `workpaper.execute` في حالة غير ختامية (§1–§3)، وتقديم/اعتماد/إعادة/استئناف/إلغاء بفصل صارم للمهام (لا أحد يعتمد عمله بنفسه، والمراجعة من ذي `workpaper.review` ضمن حدود الشعبة، وتسجيل المراجِع والتاريخ والوقت — §4.12)، ورؤية أفقية لأعضاء الفريق والرؤساء عبر `visible_workpapers` مع حارس `require_permission` على كل العروض (B10).
- **رفع الأدلة وتنزيلها:** تحذير إخفاء PAN الظاهر (§12.4) والإقرار الإلزامي، وتنزيل عبر مسار النظام مع فحص الرؤية لكل طلب (B10)، وأحداث `evidence_uploaded/withdrawn`، ورفض الرفع بعد مراجعة الورقة (§3 و§6).
- **تبويب «أوراق العمل» في تفاصيل المهمة (§7):** جدول إجراءات برنامج العمل مع أوراق كل إجراء (العنوان وشارة الحالة والمُعِد وعدد الأدلة) وأزرار الانتقال الظاهرة بنمط tasks، وملخص شارات الأعداد حسب الحالة (§9.5)، وشارات حالات أوراق العمل في `status_badge`، وصفحة تفاصيل ورقة العمل بالأدلة والبصمة المقطوعة.
- **سجل التدقيق (B7):** أحداث `workpaper_created/updated/submitted/reviewed/returned/archived/evidence_uploaded/evidence_withdrawn` بالمُجرِّد وعنوان IP والتفاصيل.
- **i18n:** 84 مدخلاً إنجليزياً لنصوص الوحدة وتبويبها في `locale/en/LC_MESSAGES/django.po` (الإجمالي في `.mo`: 617) بدمج مستقر يحفظ ترتيب الكاتالوغ، مع تجميع `.mo` عبر `scripts/po_tools.py` واختباري تعريب الحالات وصفحة `/en/…` (F2).
- **88 اختباراً جديداً** في `tests/test_workpapers_{models,evidence,views,evidence_views,engagement_tab}.py` واختبارا التعريب — **الحزمة 335/335**، و`makemigrations --check` نظيف، وحارس التصميم البصري بلا مخالفات.

### إصلاح صفحتي الأدوار وطلبات الصلاحية (2026-12-05)

#### أُصلح
- **`/admin/roles/`:** خطأ صياغة قالب (`Could not parse the remainder: ',' from 'role.code,'`) كان يمنع عرض مصفوفة الصلاحيات. صار الـview يبني `rows` (صلاحية + خلايا الدور/المنح) والقالب يعرضها بجدول صالح، مع ترتيب الأدوار وفق تسلسل PRD 9.2 وأسماء الأدوار والصلاحيات بحسب اللغة.
- **`/admin/access-requests/`:** القالب `templates/accounts/admin_access_requests.html` كان مفقوداً كلياً (500). أُنشئ القالب كاملاً: نموذج طلب جديد، وجدول الطلبات، وأزرار الاعتماد/الرفض/التنفيذ وفق الحالة، مع إخفاء القرار عن منشئ الطلب (فصل المهام واجهياً، والخادم يظل الفارض).

#### أُضيف
- **6 اختبارات** في `tests/test_admin_templates.py` تغطي الصفحتين بالعربية والإنكليزية، ودقة المصفوفة مقابل `RolePermission`، وظهور الأزرار حسب الحالة والمالك.
- **14 مدخلاً إنجليزياً** في كتالوج الترجمة (الإجمالي في `.mo`: 533)، وتوسيع `status_badge` بحالات طلبات الصلاحية الأربع.

#### تغيّر
- لا تغيير في منطق الصلاحيات أو الاعتماد أو التنفيذ على الخادم؛ التعديل في بناء سياق العرض والقوالب والترجمة.
- `tests/test_design_system.py`: توحيد مسارات الملفات إلى صيغة POSIX ليعمل الحد الأقصى للهوية البصرية على ويندوز كما على Linux، دون تحديث `design_baseline.json`.
- **التحقق:** الحزمة 247/247، و`manage.py check` بلا مشكلات، وتحقق HTTP فعلي للمسارات الأربعة (200).

### الهوية البصرية للواجهة — حزمة الأساس (تجربة Basecoat)

#### أُضيف
- **نظام تصميم محلي ضمن PRD 5.3 و10 دون تغيير المعمار:** مكتبة Basecoat UI 1.3.0 (CSS فقط، MIT) في `static/vendor/basecoat/`، وخط Tajawal 400/500/700 مستضاف محلياً (OFL)، وشعارات الساقي، و`static/css/tokens.css` مصدراً وحيداً للألوان (بما فيها درجات الخطر الخمس من PRD 4.2.2) و`static/css/app.css` للتخطيط والمكونات.
- **مكونات قوالب** في `templates/components/` ووسوم `ui` (`risk_badge`, `status_badge`)، وقالبا أساس جديدان (`base.html` بشريط جانبي قابل للطي، `base_auth.html` لصفحة الدخول)، ومعرض مكونات `/design/` في وضع DEBUG فقط.
- **حارس آلي:** `tests/test_design_system.py` يفحص مطابقة الألوان لـPRD، ومنع `style=` وhex والأصناف غير المعرّفة والروابط الخارجية والنص العربي الثابت وغياب الوراثة، بحد أقصى متناقص للقوالب القديمة في `tests/design_baseline.json`.
- **وثائق:** `docs/design-system.md`، وقسم الهوية البصرية في `AGENTS.md` (بند في تعريف الإنجاز) وقائمتا مراجعة `CONTRIBUTING.md` وقالب الـPR.

#### تغيّر
- رُحِّلت صفحات الدخول ولوحة المؤشرات والخطة السنوية إلى الهوية الجديدة، وتعمل باقي القوالب عبر طبقة توافق مؤقتة. حُذف `static/css/base.css` بعد دمج ما يلزم منه.
- لا تغيير في النماذج أو الصلاحيات أو سجل التدقيق. الوضع فاتح فقط (PRD س10.3).

### وحدة tasks — المهام الفرعية للفريق (M1)

#### أُضيف
- **تطبيق `apps/tasks`:** نموذج `Task` بمعرّف UUID غير قابل للتخمين (B10) مرتبط بمهمة التدقيق والمسؤول بـ PROTECT، وخمس حالات (`assigned/in_progress/blocked/done/cancelled`) مع مصفوفة انتقالات صارمة بلا خروج من الختامية، وقيود CHECK ثلاثة لأسباب الحجب والإلغاء الإلزامية وللساعات الفعلية عند الإنجاز (ق4–ق6)، ومنع الحذف النهائي إطلاقاً — الإلغاء حالة (ق8).
- **الإسناد والإدارة:** `task.assign` (head+supervisor) على الخادم عبر `require_permission`، والإدارة (إنشاء/تعديل/إلغاء/إعادة فتح) لمسؤول الشعبة المشرف على المهمة ومدير القسم حصراً، والإنشاء في أي حالة غير ختامية لمهمة التدقيق (ق2 وق3).
- **انتقالات الحالة من صاحب المهمة:** بدء/إنجاز بالساعات الفعلية الإلزامية/حجب بسبب إلزامي/استئناف، مع ختم `started_at/completed_at` وإعادة الفتح من «منجزة» بسببها الإلزامي (ق5)، ورفض أي انتقال لغير المُسنَد إليه (فصل المهام).
- **صفحة «مهامي»:** قائمة بفلاتر الحالة ومهمة التدقيق و«المتأخرة فقط» مع شارة «متأخرة» نصية (لا اعتماد على اللون وحده — 10.4)، ولوحة Kanban عرضية بخمسة أعمدة بأزرار انتقال دون سحب وإفلات (ق7)، ورابط «مهامي» في التنقل مشروط بـ `task.execute`.
- **قسم المهام الفرعية** في تفاصيل مهمة التدقيق للمشرفين وhead مع نماذج الأسباب الإلزامية.
- **سجل التدقيق (B7):** `task_created/task_updated/task_status_changed/task_cancelled/task_reopened/task_hours_recorded` بالمُجرِّي وعنوان IP والتفاصيل.
- **i18n:** 55 مدخلاً جديداً في الكتالوج الإنجليزي (`locale/en/LC_MESSAGES/django.po` — الإجمالي 509) مع تجميع `.mo` عبر `scripts/po_tools.py` واختبار ترجمة أسماء الحالات وصفحة «مهامي» بالإنكليزية (F2).
- **اختبارات:** 33 اختباراً جديداً للنماذج والقيود والصلاحيات ودورة الحياة والوصول الأفقي و«مهامي» وKanban — **الحزمة 234/234**، مع مراجعة جودة لنقطة التفتيش 3 (فحص طفرة يؤكد كشف الانحدار).

#### أُصلح
- **فجوة M0:** `static/css/base.css` كان مُشاراً إليه في `base.html` منذ M0 دون وجود؛ أُنشئ بمتغيرات الهوية البصرية (10.3) وأنماط الجداول والأزرار والشارات وKanban.
- **اختبار شارة التأخر:** تُثبيت تاريخ الاستحقاق «غير المتأخر» في الاختبار مستقبلياً حتى لا يفسده مرور الزمن.

### وحدة engagements — مهام التدقيق وبرامج العمل (M1)

#### أُضيف
- **تطبيق `apps/engagements`:** النماذج الخمسة (`Engagement` و`EngagementMember` و`IndependenceDeclaration` و`WorkProgram` و`WorkProgramProcedure`) بمعرّفات UUID غير قابلة للتخمين (B10) وحذف منطقي للمسودة فقط (س9.3)، والرقم `{sequence}-{quarter}-{year}` بتسلسل سنوي متصل فريد (س9.1) بقيود CHECK وUNIQUE على مستوى القاعدة.
- **دورة حياة صارمة:** انتقالات الحالة مقيدة بـ`STATUS_TRANSITIONS` دون رجوع من الختامية، وإعادة الفتح من `under_review` إلى `in_progress` بسببها إلزامياً (س9.8)، والإلغاء لمدير القسم حصراً (س9.7).
- **بوابة البدء مفروضة في `save()`:** لا بدء قبل اعتماد برنامج العمل واكتمال الفريق وإقرار استقلالية إلحاقي لكل عضو لا يُعدَّل بأثر رجعي (PRD 4.6 والميثاق سادساً).
- **الإنشاء المجدول من بند خطة فعّالة حصراً** (س9.2) مع وراثة النوع والأسلوب والساعات من البند، والغير مجدولة بتكليف من head بمرجع إلزامي وعلامة مميزة، وحارس يمنع حذف بند خطة له مهمة غير ملغاة (`plan_item_delete_blocked`).
- **برنامج العمل:** مسودة وإجراءات بتسلسل فريد داخل البرنامج ورفض الإضافة بعد الاعتماد، واعتماد head مع فصل المهام (لا يعتمد المنشئ برنامج مهمته — س9.9)، والتعديل بعد الاعتماد موثَّق بالسبب إلزامياً (س9.6).
- **الصلاحيات وفق PRD 9.2:** `engagement.create` (head+supervisor) و`engagement.view_all` (head+supervisor+auditor+viewer) مفروضة على الخادم بـ`require_permission` على كل العروض، مع فصل المهام في الاعتمادات.
- **سجل التدقيق (B7):** حدث لكل عملية إنشاء/تعديل/اعتماد/انتقال/إلغاء مع المُجرِّي وعنوان IP والتفاصيل.
- **i18n:** 136 مدخلاً جديداً في الكتالوج الإنجليزي (`locale/en/LC_MESSAGES/django.po` — الإجمالي 455) مع تجميع `.mo` واختبار ترجمة تسميات الوحدة (F2).
- **اختبارات:** 39 اختباراً جديداً للنماذج والقِيَد ودورة الحياة والواجهات وبرنامج العمل — **الحزمة 201/201**، مع مراجعة جودة لنقطة التفتيش 3 أشملت تصحيح تسمية حقل الإقرار إلى `no_conflict_confirmed` قبل شحن الهجرة الأولى.

### وحدة annual-plan — الخطة السنوية للتدقيق (M1)

#### أُضيف
- **تطبيق `apps/planning`:** الخطة السنوية بمعرّف سنة فريد (`UNIQUE year`) وأرشفة آلية للخطط الفعّالة السابقة عند فعالية خطة جديدة، وبنود النشاط التدقيقي باختصاصات PRD كاملة (التسلسل الفريد داخل الخطة، الربط الإلزامي بكيان من عالم التدقيق، المرجعية الإلزامية من الملحق 2 المزروعة بقيمه السبع، الأرباع والأنواع والأساليب، الساعات المخططة الاختيارية والمجاميع الآلية، الحذف المنطقي) (PRD 4.4 و4.9).
- **دورة حياة الخطة:** مسار صارم `draft ← internally_approved (head فقط) ← effective (بتسجيل قرار الإدارة العليا بتاريخه ومرجعه ومُدخله) ← archived` بلا رجوع من `effective`، والإنشاء مسودة فقط، وتسجيل القرار والأرشفة الآلية في معاملة ذرّية، مع أحداث سجل تدقيق لكل عمليات القسم 6 بالمعرّف والوقت وIP (الميثاق تاسعاً-1 وB7).
- **سجل تعديلات الملحق التشغيلي:** جدول إلحاقي فعلياً (رفض التحديث والحذف على مستوى الكائن وعلى مستوى ORM عبر `AppendOnlyQuerySet`)، سبب إلزامي ومرجع مناقشة إلزامي عند «إعادة ترتيب أولويات» فقط، استنتاج نوع التعديل آلياً (إعادة جدولة/إضافة/حذف/تعديل محتوى/إعادة ترتيب)، لقطات JSONB قبل/بعد، ورفض كامل لأي تعديل على خطة مؤرشفة (خطة 2026 والملحق التشغيلي رابعاً).
- **صلاحيات وفق PRD 9.2:** `plan.manage` (head/supervisor) و`plan.view` (head/supervisor/viewer؛ auditor مرفوض) مفروضة على الخادم عبر `require_permission`، مع فصل المهام: الاعتماد الداخلي وتسجيل القرار من صلاحية head وحدها (تنقلاً وبالطلب المباشر).
- **i18n كامل للوحدة:** 104 مدخلات جديدة في `locale/en/LC_MESSAGES/django.po` (الإجمالي 318) مع تجميع `.mo` والتواريخ `yyyy/mm/dd` وأرقام لاتينية (F2/F5).
- **اختبارات:** 52 اختباراً جديداً للوحدة (النماذج ودورة الحياة والبنود وسجل التعديلات والصلاحيات وi18n) — الحزمة 162/162، مع اختبار طفرة يثبت أن تعطيل حارس الإلحاقية يُفشل الحزمة.

#### أُصلح
- **ذرّية تسجيل قرار الإدارة العليا:** حفظ الخطة الفعّالة والأرشفة الآلية للخطط السابقة صارت في `transaction.atomic` واحدة (نتيجة مراجعة الجودة عند نقطة التفتيش 3).
- **إلحاقية سجل التعديلات على مستوى ORM:** كانت الحماية على مستوى الكائن فقط ويمكن تجاوزها بـ`queryset.update()/delete()`؛ أُضيف الحارس المجمَّع مع اختبارَي حارس.
- **هروب السطر الجديد في رسالة إعادة ضبط كلمة المرور:** كان المدخل مخزّناً بهروب مضاعف `\\n` فلا تطابق الترجمة وقت التشغيل أبداً؛ صُحّح إلى `\n` مع حذف مدخل قديم مكرر واختبار تحقق من مخرجات `gettext` الفعلية.

### وحدة audit-universe — عالم التدقيق وتقييم المخاطر (M1)

#### أُضيف
- **تطبيق `apps/universe`:** إدارة كيانات عالم التدقيق بأنواعها السبعة (قسم، فرع، مكتب، وكيل، مركز إصدار، نظام/تطبيق، مقدم خدمة) مع التسلسل الهرمي بأي عمق مع منع الحلقات، والرمز المولَّد آلياً `ENT-<تسلسل>`، والحذف المنطقي بحارس الارتباطات، والقائمة الشجرية مع التصفية والبحث (PRD 4.9).
- **مصفوفة الأولويات المعتمدة `MATRIX_2026`:** احتساب المستوى المتأصل وشهية المخاطر وأولوية التدقيق وتكراره آلياً من الأثر والاحتمال دون إدخال يدوي، مع مطابقة حرفية لمصفوفة PRD 9.2 مُختبرة بالاختبارات (PRD 4.9).
- **التركيبات غير المعرفة:** يقترح النظام أقرب أولوية بالمسافة في مستوى الخطر (الأثر أولاً)، ولا يُحفظ التقييم بلا سبب تجاوز، ولا يصير حالياً إلا باعتماد `supervisor`/`head` مع منع الاعتماد الذاتي (فصل المهام) (قرار س4.9 وس9.3).
- **نسخ التقييم التاريخية:** دلالة «التقييم الحالي» = المعرف بالمصفوفة أو المعتمد، وحفظ معايير تحديد الأولويات السبعة مع كل نسخة، وعدم قابلية تقييم محفوظ للتعديل أو الحذف، واحتساب `next_due_date` وفق التكرار (+12/+18 شهراً، ولا شيء لـ«عند الحاجة») (PRD 4.9 والملحق رابعاً).
- **صلاحيات وفق PRD 9.2:** `universe.manage` (head/supervisor) و`universe.view` (كل القسم عدا sysadmin/auditee) مفروضة على الخادم عبر `require_permission`، وأحداث سجل التدقيق للعمليات كلها (B7/B2).
- **i18n كامل للوحدة:** 89 مدخلاً جديداً في `locale/en/LC_MESSAGES/django.po` (الإجمالي 215) مع تجميع `.mo`، والتواريخ `yyyy/mm/dd` وأرقام لاتينية (F2/F5).
- **اختبارات:** 76 اختباراً جديداً للوحدة (المصفوفة والنماذج والواجهات والتقييمات والاعتماد والتاريخ) — الحزمة 110/110.

#### أُصلح
- **عرض التسميات المترجمة في اقتراح التركيبة غير المعرفة:** كان نموذج التقييم يعرض رموز القيم الخام (مثل `high`) بدل التسميات المترجمة؛ أصبح `assessment_create` يمرر dict بالتسميات من `RiskLevel/AuditPriority/RiskAppetite .label` مع اختبار تغطية (PRD F2).

### مهارات الوكالات (Agent Skills)

#### أُضيف
- **إضمال كتالوج المهارات الكامل في المستودع تحت `.vibe/skills/` (26 مهارة، نسخة مطابقة لمستودع addyosmani/agent-skills):** من الميتا `using-agent-skills` إلى مهارات التعريف والتخطيط والبناء والتحقق والمراجعة والإطلاق، مع ملفاتها المرجعية وأدواتها.
- **جدول توجيه إلزامي في AGENTS.md §3 (المرحلة ← المهارة):** التفعيل تلقائي عند بدء كل مهمة بلا تدخل يدوي — مواصفات في `docs/specs/`، خطة موافق عليها قبل أي مهمة غير بسيطة، تحصين لكل كود يمس المدخلات أو الأسرار، ومراجعة جودة قبل كل PR، مع تحديث CLAUDE.md وREADME.md.

### تنظيم المستودع

#### أُغيِّر
- **نقل ملف PRD إلى `docs/`:** أصبح [`docs/PRD-unified-audit-system-v0.7.md`](docs/PRD-unified-audit-system-v0.7.md) موضع الوثيقة الحاكمة بدلاً من جذر المستودع، وحُدِّثت كل الإشارات إليها (README وAGENTS وCLAUDE وCHANGELOG ومواصفة identity-access).
- **نقل `nginx.conf` إلى `deploy/nginx.conf`:** لجعل الجذر رموز إطلاق المشروع فقط، وحُدِّث مسار الربط في `docker-compose.yml`.

#### أُضيف
- **فهرس الوثائق `docs/README.md`:** يعرّف ببنية `docs/` وقواعد إضافة المواصفات وADR لاحقاً.

### تحصينات أمنية (مراجعة `security-and-hardening`)

#### أُصلح
- **فشل سريع بلا `SECRET_KEY` في الإنتاج (حرج):** كان يمكن أن يعمل الإنتاج بالمفتاح الافتراضي المعروف للعامة أو بقيمة فارغة، ما يتيح تزوير جلسات وتجاوز المصادقة؛ الآن يرفض `config/settings.py` التشغيل الإنتاجي دون مفتاح قوي فريد (PRD A6/B12).
- **عزل `django-admin`:** كان مسار مصادقة موازيًا بلا TOTP ولا قفل محاولات (يتعارض مع A2/A7)؛ أصبح متاحًا في وضع التطوير (DEBUG) فقط.
- **`client_ip()` لا يعتمد `X-Real-IP` تالفًا:** تُسقَط القيمة غير الصالحة كعنوان IP والعودة إلى `REMOTE_ADDR`، فلا تفشل كتابة سجل التدقيق بخطأ 500 (PRD A9).
- **إبطال الجلسة اليتيمة يُحوِّل إلى الدخول:** كانت `SessionPolicyMiddleware` تُخرج الجلسة ثم تخدم الرد الأصلي؛ الآن تُحوِّل صراحةً إلى صفحة الدخول.

#### أُضيف
- **حد معدل الدخول لكل IP:** عدّ أحداث `login_failed` من سجل التدقيق خلال النافذة الزمنية؛ تجاوز العتبة (20 فشلًا/15 دقيقة افتراضيًا، قابلان للضبط بـ`LOGIN_IP_MAX_FAILURES` و`LOGIN_IP_WINDOW_MINUTES`) يردّ ردًا عامًا دون فحص كلمة المرور ويقيّد حدث `login_throttled` — كبح رشّ كلمات المرور عبر الحسابات دون المساس بالقفل الفردي 3/30 دقيقة (PRD A7).
- **تثبيت التبعيات بدقة:** `requirements.txt` بنسخ `==` مثبتة من البيئة المجرَّبة (المباشرة والانتقالية) لإعادة بناء متطابقة بين CI وصورة Docker وبيئة بلا إنترنت (PRD 13.3).
- **تدقيق ثغرات آلي في CI:** خطوة `pip-audit` في سير عمل الاختبارات تفشل البناء عند وجود ثغرات معروفة في التبعيات المثبتة.
- اختبارات جديدة: 12 اختبارًا (حارس `SECRET_KEY`، عزل `django-admin`، حد الـIP الأربعة، `X-Real-IP` التالف، الجلسة اليتيمة) — الحزمة 61/61.

### إصلاحات مراجعة جودة M0

#### أُصلح
- **محقّق نطاق البريد الإلكتروني كان معكوساً (خلل حرج):** كان `email_domain_validator` في `apps/accounts/models.py` يرفض `@alsaqi.iq` ويقبل غيره بسبب `inverse_match=True`؛ أُعيد بناؤه بمطابقة موجبة `^[^@]+@alsaqi\.iq$` مهربة النقطة (PRD A20).
- **اختبار نطاق البريد كان فارغ المعنى:** `test_email_domain_enforced` كان ينجح بسبب خطأ كلمة المرور الفارغة لا بسبب فحص البريد؛ أُعيدت كتابته للتحقق من مفتاح الخطأ `'email'` مع حالات سالبة (`bad@gmail.com` و`user@alsaqi.iq.evil.com`) وموجبة (`user@alsaqi.iq`).
- **عنوان IP خلف الوكيل العكسي:** `client_ip()` كان يعيد `REMOTE_ADDR` حصراً فتُسجَّل كل العناوين بعنوان nginx في سجل التدقيق (PRD A9 وB14) ويصبح حد إعادة الضبط بالـIP دلوًا مشتركًا؛ أصبح يقرأ `X-Real-IP` فقط عندما يكون `REMOTE_ADDR` ضمن قائمة `TRUSTED_PROXIES` (متغير بيئة فارغ افتراضياً، وبيئة الإنتاج تضبطه في `docker-compose.yml` بشبكة الحاويات الثابتة).
- **رموز إعادة ضبط كلمة المرور تُجزَّأ بـ SHA-256 بدل Argon2** لأنها رموز عالية الإنتروبيا (`token_urlsafe(32)`)، فيتحقق التحقق بمطابقة مباشرة بدل حلقة Argon2 على كل الرموز الحية.
- **استيراد `Role` الناقص في `apps/accounts/views.py`** كان سيسبّب `NameError` عند فتح صفحة إدارة الأدوار؛ رُفع مع بقية استيرادات `admin_roles` إلى رأس الملف.
- دُمج غلاف `User.check_password_against` في مواضع استدعائه، والحزمة 49 اختباراً ناجحة.

#### أُضيف
- إعداد `TRUSTED_PROXIES` في `config/settings.py` مع اختبارات الحالات الثلاث (بلا قائمة / وكيل موثوق / ترويسة مُهملة من وكيل غير موثوق).
- ملفا التخطيط `tasks/plan.md` و`tasks/todo.md` وفق مهارة `planning-and-task-breakdown`.
### وثائق النشر والتشغيل

#### أُضيف
- `docs/deployment.md`: دليل آلية النشر والتشغيل — البيئات الثلاث (PRD 13.1)، التشغيل المحلي للتطوير بالأوامر المُجرَّبة (migrate وseed_roles وseed_first_admin وrunserver)، النشر في الإنتاج بـDocker Compose (إعداد `.env` و`FIELD_ENCRYPTION_KEY` وشهادة TLS والتهيئة الأولى وجدار الحماية)، تحديث الإصدار عبر إدارة التغيير مع النسخة الاحتياطية وخطة التراجع (PRD 13.3)، النسخ الاحتياطي والاستعادة وفق POL-IS06 (PRD D7/D8)، قائمة تحقق بعد النشر، واستكشاف الأخطاء الشائعة (NTP لـTOTP، `TRUSTED_PROXIES`، الشهادات).
- ربط الدليل من قسم «التشغيل والتطوير» في README مع أوامر التشغيل المحلي.

### كود M0 — الأساس الأمني (هيكل Django وتطبيق `identity-access`)

#### أُضيف
- هيكل مشروع Django وفق PRD 7.3: `config/` و`manage.py` و`requirements.txt`.
- تطبيق `apps/accounts` على مواصفة `identity-access` v1.1: نموذج المستخدم وسمة الشعبة وسجل كلمات المرور، TOTP إلزامي برمز الاسترداد، القفل بعد 3 محاولات فاشلة لمدة 30 دقيقة، سياسة كلمات المرور (12 رمزاً وتنوع الأحرف ومنع آخر 4)، رابط إعادة ضبط لمرة واحدة صالح 15 دقيقة بحد 3 طلبات في الساعة، تدوير الجلسة وجلسة واحدة نشطة، طلب الموافقة على الوصول الإداري، تنبيه سياسة الاستخدام الآمن، وأدوار RBAC الستة (PRD 6 و9).
- تطبيق `apps/auditlog` (سجل تدقيق للإضافة فقط) وتطبيق `apps/core` (الإعدادات والترجمات) وفق خريطة وحدات PRD 4.1.
- واجهة عربية RTL افتراضية وإنكليزية عبر `i18n_patterns` (المسار الجذري عربي و`/en/` إنكليزي)، واتجاه الصفحة يتبع `LANGUAGE_BIDI` في القالب الأساسي (PRD 5.1 F1 وF2).
- كتالوج الترجمة المركزية `locale/en/LC_MESSAGES/django.po` (126 مدخلاً) مع كتالوج مجمّع `django.mo`.
- سكربت `scripts/po_tools.py` (بايثون خالص) لتجميع كتالوجات gettext — بديل أدوات GNU gettext غير المتوفرة على الخادم المحجوب (PRD 13.1).
- حزمة اختبارات `tests/` (44 اختباراً) تغطي معايير قبول M0 في PRD 15.2: TOTP، القفل، سياسات كلمات المرور، إعادة الضبط لمرة واحدة، الجلسات، RBAC وسجل التدقيق، i18n/RTL، وفصل المهام.
- النشر: `Dockerfile` و`docker-compose.yml` (`web`/`db`/`proxy`/`worker`) و`nginx.conf` وفق PRD 13.1.
- سير عمل GitHub Actions (`.github/workflows/tests.yml`) يُشغّل `manage.py check` وحزمة الاختبارات على كل طلب دمج ودفع إلى `main`.

#### أُصلح
- اتجاه الصفحة (`dir`) في القالب الأساسي كان ثابتاً، فأصبح مشتقاً من سياق i18n.
- تسرب لغة الخيط بين الاختبارات كان يولّد روابط `/en/` في اختبارات لاحقة؛ أُضيف `deactivate_all()` بعد كل اختبار في `tests/base.py`.
- قراءة الإعدادات تُوحِّد عبر `django.conf.settings` لتعمل مع `override_settings` في الاختبارات.

## [2026-12-03] — سجل التغييرات وإغلاق القرارات وقبول مخاطرة PostgreSQL

### أُضيف
- هذا السجل (`CHANGELOG.md`) وإدراجه في خريطة وثائق README (PR #6).
- توثيق قبول مخاطرة غياب مورد واتفاقية دعم لـ PostgreSQL مقابل CBI 12.3.5 — قرار المالك **س12.9** في PRD v0.6 (PR #6).

### غُيِّر
- مواصفة `identity-access` إلى **v1.1 معتمدة من المالك**: اعتماد القرارات الثلاثة (رموز الاسترداد 8، حجب TOTP 15 دقيقة، تنبيه الاستخدام الآمن عند أول دخول وبعد كل تحديث) (PR #5).
- قرار **س10.4**: لا يتوفر الشعار بصيغة SVG، فتُعتمد نسخ PNG نهائياً؛ PRD إلى v0.5 (PR #5).

## [2026-12-03] — مواصفة وحدة `identity-access` (PR #3)

### أُضيف
- `docs/specs/identity-access.md` v1.0: نموذج البيانات، سلوك المصادقة الكامل (TOTP، القفل، السياسات، الجلسات)، الأدوار والصلاحيات، الشاشات S1–S11، نقاط النهاية، أحداث التدقيق، معايير القبول التنفيذية.
- تحديث صف الوحدة في فهرس المواصفات `docs/specs/README.md`.

## [2026-12-03] — نظافة المستودع وأفضل الممارسات (PR #4)

### أُضيف
- `.gitignore` (Python/Django/Docker، ومنع الأسرار وفق PRD 7.2 B9)، و`.editorconfig`، وقالب `.github/PULL_REQUEST_TEMPLATE.md` بالعربية.

### أُصلح
- خطآن مطبعيان في `AGENTS.md` و`README.md`.

## [2026-12-03] — حزمة وثائق المشروع (PR #2)

### أُضيف
- `README.md`: وصف المشروع وخارطة المراحل M0–M5 وترتيب الوحدات وخريطة الوثائق.
- `AGENTS.md`: العقد التشغيلي لوكلاء AI — القواعد العشر غير القابلة للتفاوض وسلوكيات المهارات وتعريف الإنجاز.
- `CLAUDE.md`: نقطة دخول Claude Code المحيلة إلى AGENTS.md.
- `CONTRIBUTING.md`: سياسة الفروع ورسائل الـcommits وسير الـPR وقائمة المراجعة قبل الدمج.
- `.vibe/skills/using-agent-skills/SKILL.md`: المهارة الميتا لاكتشاف مهارات سير العمل وتطبيقها.
- `docs/specs/README.md`: فهرس وحدات النظام الـ13 بمعرّفاتها وحالاتها.

## [2026-12-03] — وثيقة متطلبات المنتج PRD v0.4 (PR #1)

### أُضيف
- الوثيقة الحاكمة الكاملة (الأقسام 0–16): الرؤية والأهداف، النطاق، خريطة الوحدات الـ13، دورة العمل ودرجة الخطر، الأدوار الستة والمصفوفة، الهوية البصرية، الامتثال (CBI وPOL-IS02/03/05/06 وPOL-RM02 والميثاق وSES)، البنية التحتية، خارطة الطريق M0–M5، ومعايير قبول M0.

### سجل إصدارات الوثيقة (من PRD 0)
- **v0.1 (2026-11-23):** المسودة الأولى بعد جمع المتطلبات.
- **v0.2 (2026-11-25):** قرارات المالك والمطابقة مع السياسات وضوابط الصمود ونموذج التقرير.
- **v0.3 (2026-11-29):** خطة 2026 وملحقها التشغيلي، ودليل SES، وبنية القسم V3.0.
- **v0.4 (2026-11-30):** حسم نتائج المراجعة الشاملة (س4.16–س4.21، D19–D23، س6.3–س6.6، وسواها).
- **v0.5 (2026-11-30):** اعتماد قرارات `identity-access` وتعديل س10.4.
- **v0.6 (2026-12-03):** قبول مخاطرة دعم PostgreSQL (س12.9).
