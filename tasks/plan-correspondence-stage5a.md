# خطة قالب التقرير المطابق (المهام 23 و23ب و24، الإصدار 0.28.0)

> **للمنفّذ:** superpowers:subagent-driven-development؛ منفّذ لكل مهمة ثم مراجع مستقل.

**الهدف:** يصدر تقرير نتائج التدقيق بالقالب الذي اعتمد المالك شكله (2026-12-23)، بفترته واجتماع مناقشته، ولا يتغير أي تقرير اعتُمد أو صدر قبله.

**المواصفة:** `docs/specs/correspondence.md` §12.2 و§12.3، وPRD 4.8. **المرجع البصري:** النموذج المعتمد من المالك (خارج المستودع، ببيانات تجريبية؛ النسخة الثانية الأقرب إلى النموذج، اعتمدها المالك 2026-12-23).

**الترتيب:** تُقدَّم هذه المهام على المرحلتين 3 و4 بطلب المالك. يبقى من المرحلة 5: اعتماد التصحيح (25) وكتاب الانتهاء (26) وبقية اختبارات الانتقال (27)، وتنزاح أرقام الإصدارات التالية (تُحدَّث §15).

## قيود عامة

- القالب ملف مستقل: تغييره لا يمس الكتب ولا التقرير السنوي ولا حزمة الإدارة.
- الخط Noto Naskh Arabic (قرار س4.7). `#00CED1` للعناوين، وألوان الخطر كما في PRD 4.2.2. A4 أفقي.
- لا يدخل المستودع من نماذج المالك إلا الشعار وخلفيته. لا اسم ولا توقيع ولا ختم.
- كل أصل محلي؛ جالب الموارد يبقى مقصوراً على مجلدات محددة ولا يُفتح لغيرها.
- نص المستخدم يُهرَّب دائماً. كل نص واجهة في الكتالوج، والمساران `ar` و`en`.
- «السبب» و«فئة الخطر» لا يُطبعان ويبقيان في النظام.
- حدث تدقيق داخل المعاملة لكل كتابة، وترتيب القفل: المهمة ← التقرير ← القيد ← العدّاد.
- `_locked_for_issue` القائم يُعمَّم باسم `_locked_with_engagement`، ويستعمله الإرسال والاعتماد والإصدار والتصحيح وتعديل البيانات. الحالة والصلاحية وفصل المهام تُفحص على الصف المقفل.

## نقاط يجب أن تصمد

1. ملاحظة أطول من صفحة: تنقسم، ويتكرر رقمها وعنوانها، ولا يضيع نص.
2. تقرير بلا ملاحظات: «لا ملاحظات» والتوقيع معها.
3. عنوان أو نص فيه أرقام ولاتينية: يظهر بترتيبه الصحيح.
4. تقرير اعتُمد قبل الترقية: يصدر ويُصحَّح بالقالب القديم وباني لقطته القديم؛ وملفات PDF الصادرة وبصماتها لا تُمس.
5. حضور الاجتماع أسماء أشخاص: لا يُطبع ولا يظهر في سجل التدقيق.

## المهمة 23: الفترة والاجتماع

**الملفات:** `apps/reports/models.py`، هجرة جديدة، `apps/reports/views.py` و`urls.py` (مسار `report_details_edit`)، `apps/reports/actions.py`، `templates/reports/report_detail.html` و`report_details_form.html`، `apps/auditlog/labels.py`، `tests/test_report_period_meeting.py`، المواصفات والترجمة.

**الواجهات:** `PeriodicReport.covers_from`, `covers_to`, `discussion_held_on` (`DateField(null=True)`)، `discussion_attendees` (`TextField(blank=True, max_length=2000)`)، وقيد قاعدة: الفترة كلها أو لا شيء، و`covers_from <= covers_to`. الموانع في `actions.refusal(action, user, report)`، والإجراء الجديد `edit_details`.

**متى يُطلب، لنوع «نتائج التدقيق» وحده:**

| التقرير | الفترة | الاجتماع | من يعدّل |
|---|---|---|---|
| مسودة أو قيد المراجعة | قبل الإرسال، ويُعاد فحصها عند الاعتماد | قبل الاعتماد: نص الإيضاحات المعتمد يقرر انعقاده | مُعدّ له `report.create`، أو حامل `report.review` أثناء المراجعة |
| معتمد قبل الترقية | لا تُطلب | قبل الإصدار | حامل `report.issue`، والاجتماع وحده |
| معتمد بعد الترقية أو صادر أو مصحَّح | لا تعديل | لا تعديل | لا أحد |

**تغيير الفترة بعد تأكيد المراجعة يمسح المراجع** داخل المعاملة نفسها ويُسجَّل `review_cleared`، كما تفعل الإعادة إلى المسودة. تغيير الاجتماع لا يمسحها، لأنه خارج اللقطة.

**الخصوصية:** أسماء الحضور يراها مُعدّو التقرير الحاليون (لا من خرج من الفريق) وحاملو `report.review` أو `report.approve`، وحامل `report.issue` لتقرير معتمد قبل الترقية ما دام اجتماعه غير مكتمل أو لم يصدر. من يعدّل يرى، ومن لا يرى لا يعدّل: `actions.may_see_attendees(user, report)` يحكم الاثنين. غيرهم يرى «سُجّل الاجتماع» وتاريخه. الحدث يذكر أن الحضور تغيّر، بلا أسماء.

- [x] اختبارات فاشلة:
  - `test_submit_refused_without_period`، `test_approve_refused_without_period_or_meeting`، والمانع ظاهر بدل الزر.
  - `test_report_under_review_at_upgrade`: مراجعه مثبَّت وبلا فترة ولا اجتماع، فلا يُعتمد حتى يكتملا وتُعاد المراجعة.
  - `test_period_change_clears_review`، `test_meeting_change_keeps_review`.
  - `test_period_order_refused` في النموذج والقاعدة، `test_meeting_in_the_future_refused`، `test_blank_attendees_refused`.
  - `test_who_may_edit_in_each_state`: GET وPOST مباشران لكل صف في الجدول.
  - `test_approved_before_upgrade_needs_meeting_only`، والبصمة لا تتغير.
  - `test_attendees_hidden_from_viewer_unrelated_auditor_and_auditee`، ولا أثر لهم في اللقطة وPDF والتنبيهات وسجل التدقيق.
  - `test_issue_only_holder_sees_and_edits_legacy_meeting_only`: صلاحية ممنوحة مباشرة، GET وPOST وإعادة عرض النموذج عند الخطأ.
  - `test_audit_failure_rolls_back_details`.
  - PostgreSQL باتصالين: `test_period_edit_against_approve`، `test_meeting_edit_against_issue`.
- [x] التنفيذ، ثم الاختبارات خضراء.
- [x] commit: «أضف فترة التقرير واجتماع مناقشة الملاحظات».

## المهمة 23ب: أكثر من مُعدّ للتقرير

طلب المالك (2026-12-23): قد يعمل على التقرير أكثر من مدقق، وتُسحب الأسماء من جدول «فريق المهمة».

**القاعدة:** المُعدّون = أعضاء `EngagementMember` بدور «عضو فريق» + منشئ التقرير. «مسؤول الشعبة المشرف» ليس منهم لأنه المراجع. التقارير بلا مهمة (الأنواع الأخرى): منشئها وحده. لا قائمة تُحرَّر في صفحة التقرير؛ التعديل من فريق المهمة.

**الملفات:** `apps/reports/models.py`، هجرة، `apps/reports/actions.py` و`views.py`، `templates/reports/report_detail.html`، `tests/test_report_preparers.py`، `docs/specs/reporting.md` والترجمة.

**الواجهات:** `ReportPreparer(report, user, position)`، فريد على (`report`, `user`):
- عند كل إرسال تُعاد كتابة `position` بترتيب `assigned_at` ثم المعرّف، والمنشئ أولاً إن كان خارج الفريق. `position` رقم = يُطبع اسمه الآن.
- من خرج من الفريق يبقى صفه و`position` فارغ: لا يُطبع اسمه، **ويبقى ممنوعاً** من المراجعة والاعتماد. لا يُحذف صف.
- ما كان قيد المراجعة عند الترقية: تكتب الهجرة له صفاً واحداً لمنشئه (`position=1`)، فيُطبع وحده وتبقى قاعدة تلك الدورة كما كانت. الإرجاع ثم الإرسال يطبّق القاعدة الجديدة كاملة.
- `report.preparer_ids() -> set[UUID]` = كل الصفوف + `created_by`؛ وفي الحدث نصوص مرتبة، ويقرؤه `reviewer_problem` و`approver_problem` ومنع مُرسِل التقرير (0.27.0).

**لا طريق مسدود:** عند الإرسال يُفحص وجود مراجع ومعتمد مختلفين، نشطين، مؤهلين (`report.review`؛ و`report.approve` مع صفة المُصدِر)، وليسا من المُعدّين، والمراجع ليس المُرسِل. مجموعة المنع عند الإرسال = المنشئ + كل صفوف `ReportPreparer` السابقة + أعضاء الفريق الآن، وتُحسب بالدالة نفسها في الصفحة ثم تحت القفل قبل كتابة الصفوف. وعند المراجعة = المثبَّت. إن لم يوجدا رُفض الإرسال، والرسالة تفرّق بين نقص يُحل بتعديل فريق المهمة، ونقص يحتاج مراجعاً أو معتمداً مستقلاً يوفّره مدير النظام. لا تجاوز لفصل المهام. وعند المراجعة: من تأكيده يستهلك المعتمد الوحيد يُرفض بالرسالة نفسها. دالة واحدة `actions.path_problem(report, submitter, reviewer=None)`.

- [x] اختبارات فاشلة:
  - `test_every_team_member_is_a_preparer_and_supervisor_is_not`.
  - `test_no_preparer_reviews_or_approves`: في الصفحة والنموذج والخدمة على الصف المقفل.
  - `test_member_removed_after_submit_still_cannot_review_or_approve`.
  - `test_removed_member_stays_barred_after_return_and_resubmit`، واسمه لا يُطبع.
  - `test_order_is_assignment_order_and_frozen_at_submit`: حذف وإعادة إسناد بين الإرسال والاعتماد.
  - `test_creator_outside_the_team_is_a_preparer`، `test_other_types_without_engagement`.
  - `test_under_review_before_upgrade_prints_creator_only`: راجعه عضو فريق قبل الترقية، فلا يظهر اسمه تحت «إعداد»، ويُعتمد.
  - `test_submit_refused_when_no_independent_path`: مدير وحيد عضو في الفريق، وفريق لا يترك مراجعاً. و`test_manager_and_deputy_path_accepted`، `test_only_approver_cannot_consume_himself_as_reviewer`.
  - `test_only_approver_added_to_team_before_resubmit_is_refused`، `test_message_when_team_change_cannot_help`.
  - `test_submit_event_lists_preparers`: معرّفات تُحفظ وتُسترجع من السجل.
  - PostgreSQL باتصالين: `test_team_change_against_submit`.
- [x] التنفيذ، ثم الاختبارات خضراء.
- [x] commit: «احسب كل فريق المهمة مُعدّين للتقرير».

## المهمة 24: القالب المطابق

**الملفات:** `templates_pdf/reports/engagement_results_v2_pdf.html`، `templates_pdf/reports/annual_internal_audit_pdf.html` (نسخة من الحالي بلا تغيير)، `deploy/pdf_assets/logo.png` و`logo-watermark.png` (خلفية شفافة، بلا حواف مربعة ظاهرة ولا النقطة الشاردة في ملف النموذج)، `apps/reports/pdf.py`، `apps/reports/models.py`، هجرة، `tests/test_report_template_v2.py`، `docs/PRD…` 4.8 (شعار واحد)، المواصفات.

**الواجهات:**
- `PeriodicReport.template_family`: `"legacy"` أو `"v2"` أو فارغ. يُثبَّت قبل بناء لقطة الاعتماد في المعاملة نفسها. لا يتغير بعد كتابته: حارس في `save()`، وفي محفِّز `reports/0009` على PostgreSQL.
- الهجرة بالنماذج التاريخية تكتب `legacy` لكل تقرير نتائج معتمد أو صادر أو مصحَّح، ولا تمس لقطة ولا بصمة ولا ملفاً. تُختبر مع محفِّزات 0.27.0 مفعّلة.
- `pdf.rendering_for(report) -> (template, build_snapshot)` مصدر الاختيار الوحيد. الباني الحالي يبقى كما هو (`schema: 1`)، وباني القالب الجديد دالة مستقلة (`schema: 2`). اختلاف مخطط اللقطة عن العائلة يرفض الإصدار.

| الحالة | المحتوى | القالب والمخطط |
|---|---|---|
| معتمد قبل الترقية بلقطة | لقطته بعد فحص بصمتها | القديم، 1 |
| معتمد قبل الترقية بلا لقطة | البيانات عند الإصدار، كما اليوم | القديم، 1 |
| تصحيح ما صدر بالقديم | البيانات الحالية، كما اليوم | القديم، 1 |
| اعتماد جديد ثم إصداره | لقطة الاعتماد | الجديد، 2 |
| تصحيح ما صدر بالجديد | الملاحظات والنصوص حالية؛ والمُعدّون والمعتمد ومنصبه والفترة من لقطة الاعتماد | الجديد، 2 |
| السنوي | مساره الحالي | قالبه المستقل، 1 |
| معاينة مسودة (عائلة فارغة) | حالي؛ المُعدّون من الفريق والمنشئ الآن؛ المعتمد والرقم وما نقص فارغ «—» | الجديد، بعلامة «مسودة» |
| معاينة قيد المراجعة (عائلة فارغة) | حالي؛ المُعدّون المثبَّتون؛ المعتمد فارغ | الجديد، بعلامة «مسودة» |

- المعاينة لا تعدّل التقرير ولا عائلته ولا لقطته ولا صفوف المُعدّين، وتسجّل `report_pdf_viewed` كما اليوم.
- البناء من البيانات الحية عند الإصدار للعائلة القديمة وحدها. إصدار `v2` بلا لقطة، أو بلقطة مختلة البصمة أو المخطط، يُرفض قبل حجز الرقم ويُسجَّل `report_issue_blocked`.
- تصحيح ما صدر بالجديد يفحص أولاً وجود لقطة الاعتماد ومخططها وبصمتها. الاختلال يرفض التصحيح ويُسجَّل `report_issue_blocked` بسببه، ولا نسخة جديدة. لا يسري هذا على القديم.

- اللقطة `schema: 2`: المصفوفة خلاياها ودرجاتها، ورقم المهمة `engagement_number`، ومجدولة أو غير مجدولة، والشعبة، والعميل، والفترة، والنطاق، ونوع كل ملاحظة، وأسماء المُعدّين بترتيب `position`، واسم المعتمد ومنصبه. بلا السبب ولا فئة الخطر ولا أي بيانات عن الاجتماع.
- المصفوفة تُقرأ من `RISK_SEVERITY_MATRIX` التي يحسب بها `compute_severity`، وتجميد خلاياها في اللقطة هو ما يحفظ التقرير القديم. جدول إصدارات للمصفوفة خارج النطاق: لا شاشة تغيّرها، وتغييرها إصدار للنظام. اللقطة تحمل `app_version`، وPRD 4.8 يُوثَّق فيه أن نفاذ المصفوفة يتبع إصدار النظام.
- «أنواع الملاحظات» جزء من نص الإيضاحات المُدار كما في النموذج. سطر يبدأ بـ«1-» أو «أ.» يُطبع بمسافة بادئة معلّقة.
- الشكل كالنموذج: حدود سوداء، عناوين بيضاء على `#00CED1`، «من/إلى» في صفين، عناوين الأقسام داخل صناديقها، المصفوفة بصف «(الأثر)» والسهم، التذييل `Page X of Y`، توقيع بلا خطوط.

**الطباعة، مجرَّبة على WeasyPrint المثبَّت** (`proto3.py` و`proto3-long.py` في مساحة العمل):
- الترويسة العامة `position: running()` مع `element()`، والإطار `position: fixed`.
- كل ملاحظة جدول مستقل ترويسته `thead` فتتكرر. القصيرة `break-inside: avoid` بتقسيم النموذج.
- الطويلة تُطبع صفوفاً بعرض الصفحة: نص، أثر، توصية. السبب: `rowspan` يقطع الحدود عند الانقسام، والصفوف الكاملة لا تقطعها. الاختيار بدالة واحدة `is_long(finding)` تقدّر عدد الأسطر (فواصل الأسطر + الطول على عرض العمود، ومعها العنوان) بحد متحفظ: عند الشك تُطبع طويلة. بلا قياس ولا توليد مرتين.
- التوقيع كتلة لا تنقسم، وأسماء المُعدّين تلتف: ثمانية في صفين.

**الأصول:** جالب الموارد يقبل مجلدين بعد `resolve()`: ‏`PDF_FONTS_DIR` و`deploy/pdf_assets`. اللاتينية من `Tajawal` ‏400 و700 (رخصة OFL، موجود في `static/fonts`)، ونسختاه في `deploy/fonts` بـ`unicode-range` للحروف اللاتينية والأرقام في التذييل. لا يظهر خط نظام في `pdffonts`.

- [ ] اختبارات فاشلة:
  - `test_v2_prints_every_section_of_the_form` من نص PDF.
  - `test_cause_and_risk_category_not_printed`.
  - `test_matrix_matches_compute_severity`: كل خلية مطبوعة تساوي ما يحسبه النظام.
  - `test_legacy_and_annual_html_unchanged`: ‏HTML مطابق حرفياً لما قبل التغيير بعد تثبيت كل مدخلات العرض.
  - `test_migration_keeps_issued_files_hashes_and_numbers`.
  - `test_each_row_of_the_rendering_table`: كل صف، وتصحيح القديم مرتين، وتصحيح ما صدر قبل السجل بلا قيد جديد.
  - `test_snapshot_schema_and_family_mismatch_refused`.
  - `test_family_fixed_at_approval_and_kept_by_correction`، ورفض `update()` المباشر على PostgreSQL.
  - `test_correction_keeps_signatures`: تغيّر اسم المعتمد وصفته وتعطيل حسابه وتغيّر الفريق بين الإصدار والتصحيح.
  - `test_matrix_change_does_not_alter_old_snapshot`.
  - PostgreSQL باتصالين: `test_two_corrections_get_distinct_versions`.
  - `test_deputy_approval_prints_deputy_title`.
  - `test_all_preparers_printed`: مُعدّ واحد، وثلاثة، وثمانية بلا كسر صف التوقيع.
  - `test_long_finding_repeats_header`، `test_signature_stays_with_last_finding`، `test_no_findings`.
  - `test_hostile_title_is_escaped`، `test_fetcher_refuses_other_directories`: اجتياز المسار، والرابط الرمزي الخارج، والشبكة.
  - `test_no_system_font_embedded`.
  - `test_long_text_not_lost`: علامات في أول النص ووسطه وآخره موجودة كلها، لكل من النص والأثر والتوصية.
  - `test_short_layout_never_splits`: نص قصير بأسطر كثيرة، وفقرات متباعدة، وعنوان بطوله الأقصى، ونص مختلط.
  - `test_correction_refused_on_approval_snapshot_hash_mismatch`، `test_v2_correction_refused_without_approval_snapshot`.
  - `test_preview_of_incomplete_draft`، `test_preview_after_return_uses_current_team`: بيانات التقرير ثابتة وحدث `report_pdf_viewed` مسجَّل.
  - `test_v2_issue_refused_without_approval_snapshot`: ولا يُستهلك رقم.
  - `test_draft_watermark`: «مسودة» مع الشعار الخلفي وكلاهما مقروء.
- [ ] التنفيذ من النموذج المعتمد، ثم الاختبارات خضراء.
- [ ] **مقارنة بصرية تُعرض على المالك** (المعيار 8): PDF صادر، ومسودة، وتقرير بملاحظة طويلة وثمانية مُعدّين، وتقرير بلا ملاحظات، وتقرير اعتمده المعاون. تُفحص الصفحات صوراً لا نصاً فقط.
- [ ] commit: «أصدر تقرير نتائج التدقيق بالقالب المطابق للنموذج».

## التسليم

- [ ] صفوف §12.3 التي تخص القالب والفترة والاجتماع والرقم، كل صف اختبار.
- [ ] الحزمة كاملة مع المتصفح وعلى PostgreSQL، و`check` و`makemigrations --check --dry-run` و`check --deploy` و`pip-audit`. وتوليد PDF داخل صورة Docker النهائية إن أتاحته البيئة، وإلا يُذكر أنه لم يُجرَّب ويُدرج في خطوات يوم التشغيل.
- [ ] `tasks/todo-correspondence-stage5a.md`، والمساران `ar` و`en`.
- [ ] 0.28.0 وCHANGELOG وتحديث §15، ثم مراجعة نهائية ودفع.
