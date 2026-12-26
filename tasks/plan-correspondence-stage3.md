# خطة الكتب (المهام 13–18، الإصدار 0.29.0)

> **للمنفّذ:** superpowers:subagent-driven-development؛ منفّذ لكل مهمة ثم مراجع مستقل.

**الهدف:** يُكتب كتاب القسم ويُعتمد ويُرقَّم داخل النظام على ورقته الرسمية. بدء المهمة ينشئ مسودة كتابها، وإلغاؤها يعالجه، ولا يخفى كتاب ناقص.

**البنية:** الكتاب المحرَّر نوع من `Entry` يمر بدورة الصادر القائمة نفسها (`outgoing.py`)، ويزيد عليها نصاً بدل الملف. عند الاعتماد يولَّد PDF مرة واحدة ويُحفظ ملفَ «أصل» ببصمته، فيُقرأ بعدها كأي ملف.

**المواصفة:** `docs/specs/correspondence.md` §5 و§6.1 و§6.3 و§6.4 و§7 و§11 و§14. **المرجع البصري:** نموذج الورقة التجريبي (خارج المستودع، ببيانات تجريبية).

## قيود عامة

- الورقة A4 طولي بصورة المالك الفارغة وحدها. لا يدخل المستودع اسم ولا توقيع ولا ختم من نماذجه.
- الخط Noto Naskh Arabic. الصورة تُضمَّن `data:`، وجالب الموارد لا يتوسع.
- نص الكتاب عربي دائماً ولو كانت الواجهة إنكليزية. نص الواجهة كله في الكتالوج، والمساران `ar` و`en`.
- نص المستخدم والقالب يُهرَّب دائماً ولا يمر بمحرك قوالب Django.
- ترتيب القفل: المهمة ← كتاب البدء ← كتاب الإلغاء ← العدّاد ← ثم أول `record`. كل حالة تُفحص بعد القفل. توليد PDF قبل أول `record`، لأنه بطيء والحدث يقفل سلسلة التدقيق.
- `with files.discard_on_failure(), transaction.atomic():` بهذا الترتيب لكل ما يحفظ ملفاً، فلا يبقى ملف إن فشل `COMMIT`. وتُحوَّل الأخطاء إلى رسائل خارج المعاملة.
- `engagements` لا تستورد من البريد إلا `apps/correspondence/services.py`.
- أي فشل في كتاب لا يمنع بدء مهمة ولا إلغاءها.
- لا رسالة ولا زر ولا نقص يكشف كتاباً محجوباً. الرفض العام واحد: «لا يلزم إنشاء كتاب لهذه المهمة الآن.»

## قرارات هذه الخطة

1. «تحية طيبة..» و«مع التقدير..» وسطرا «إلى/» و«م/» من الورقة لا من نص القالب، فيبقى شكلها ثابتاً ولا تتكرر.
2. المسودة التلقائية بلا مشاركين، ومن ضغط «بدء المهمة» هو مُنشئها لا كاتبها (§5.2). «أعد الملء من القالب» تغيير محتوى، فصاحبه مشارك.
3. مسودة واحدة لكل قالب في كل وقت. إن عدّلها المدير ومعاونه كلاهما فلا يفعّلها أحد، لذلك تُحذّر الشاشة المعدِّل الثاني، ويمكن إهمال المسودة والبدء من جديد.
4. إنشاء النسخة، ولو استنساخاً بلا تغيير، يُعدّ تعديلاً لها.
5. بدل تاريخ التشغيل في الخطة الأم: يكتب الترحيل للمهام **المكتملة** صف استثناء واحداً لبند البدء، بلا فاعل. لا تاريخ محفوظاً للإلغاء، ولا حاجة إليه: ما أُلغي قبل الترقية لا كتاب بدء له، فلا بند له. و«مكتملة» حالة نهائية، فلا يحجب الاستثناء نقصاً لاحقاً.
6. نص كتاب الإلغاء ثابت في الكود، يعدّله المُعدّ قبل التقديم: «إشارةً إلى كتابنا ذي العدد ({عدد}) بتاريخ ({تاريخ})، نود إعلامكم بإلغاء المهمة التدقيقية ذات الرقم ({رقم_المهمة}).» وموضوعه «إلغاء مهمة تدقيقية.». تذكّر الصفحة المُعدّ بأن يضيف السبب بصياغته إن رأى ذلك.
7. كتاب البدء وكتاب الإلغاء لا تتغير مهمتهما بعد الإنشاء.
8. كتاب الإلغاء يحمل عدد كتاب البدء ومخاطَبه، فلا يقل تصنيفه عنه: رفع تصنيف البدء يرفعه معه في المعاملة نفسها، وخفضه دونه مرفوض. والملف المجمّد لا يتغير.

## نقاط يجب أن تصمد

1. نص من صفحتين أو فقرة أخيرة أطول من صفحة: لا يضيع نص، ومع التوقيع سطران على الأقل من النص.
2. اسم جهة أو مرجع فيه `{` أو `<` أو رقم لاتيني: يُطبع كما هو، ولا يُستبدل مرتين.
3. قالب فُعّلت له نسخة جديدة وثمة مسودات قائمة: تبقى على نسختها، وزر «أعد الملء» ينقلها.
4. لا مدير بصفة محددة: تُنشأ مسودة البدء بلا موقّع، وتظهر علّتها، ويُرفض تقديمها.
5. انتهت مدة رفع الملفات (§9): الكتاب المحرَّر يُعتمد، لأن ملفه مولَّد لا مرفوع.

## المهمة 13: الورقة الرسمية

**الملفات:** إنشاء `apps/correspondence/letters.py`، `apps/correspondence/letterhead/paper.png` (≤ 60KB)، `templates_pdf/correspondence/letter_pdf.html`، `tests/test_correspondence_letter_pdf.py`.

**الواجهات:**

```python
@dataclass(frozen=True)
class LetterContent:
    addressee: str; subject: str; body: str
    signatory_name: str; signatory_title: str
    reference: str = ""; dated_on: date | None = None

def render_letter_pdf(content: LetterContent, *, draft: bool) -> bytes
class LetterPdfError(Exception)   # يلفّ كل خطأ توليد، ويُسجَّل أصله في السجل
```

التوليد بـ`apps.reports.pdf.html_to_pdf` كما هو. الورقة والخطان يُفحص وجودهما وصلاحيتهما قبله، فالمولّد يتجاهل المورد المفقود بصمت.

الفقرات: كل سطر غير فارغ من `body` فقرة. `draft=True` يضع علامة «مسودة». العدد والتاريخ واسم القسم على كل صفحة.

- [x] اختبارات فاشلة: `test_text_and_number_on_the_page`، `test_draft_mark_only_in_drafts`، `test_second_page_repeats_paper_and_number`، `test_signature_keeps_two_lines_of_text` (نص طويل، وفقرة أخيرة أطول من صفحة)، `test_user_markup_is_escaped`، `test_arabic_under_english_interface`، `test_generation_error_is_wrapped`، `test_missing_or_damaged_paper_or_font_refused`، `test_no_template_shared_with_reports` في الاتجاهين، `test_paper_is_the_only_owner_asset`.
- [x] التنفيذ ثم الاختبارات خضراء.
- [x] مقارنة بصرية بالنموذج الذي قبله المالك؛ وأي فرق ظاهر يُعرض عليه قبل إغلاق المهمة. عُرضت الفروق (شرطات وأقواس أخف، ونص أعلى 1–3 ملم) واعتمد المالك الشكل في 2026/12/26.
- [x] commit: «أضف الورقة الرسمية وتوليد PDF الكتاب».

## المهمة 14: القوالب ونسخها

**الملفات:** إنشاء `apps/correspondence/templating.py` (الحقول والتعبئة)، `apps/correspondence/template_versions.py` (الخدمات)، هجرة `0004` (الجداول والزرع والمحفِّز)، شاشات `templates/correspondence/template_{list,detail,form}.html`، `tests/test_correspondence_templates.py`. تعديل `models.py`، `views.py`، `urls.py`، `forms.py`، `seed_roles.py`، `tests/test_seeds.py`، `auditlog/labels.py`، `core/trail.py`، `test_correspondence_postgres.py`.

**النماذج:**

- `LetterTemplate(key unique)`: `start_scheduled`، `start_unscheduled`، `end_scheduled`، `end_unscheduled`. صفه هو القفل لكل عمل على نسخه.
- `TemplateVersion(template, version_no, status, addressee, subject, body, created_by null, created_at, previewed_at null, activated_by null, activated_at)`. الحالات `draft`، `active`، `archived`، `discarded`. قيود: `version_no` فريد لكل قالب، وفعّالة واحدة، ومسودة واحدة.
- `TemplateEditor(version, user)` فريد.
- النسخة غير المسودة لا يتغير منها إلا `active → archived`، ولا تُحذف: في النموذج وبمحفِّز PostgreSQL.

**الواجهات:**

```python
# templating.py
FIELDS: dict[str, LazyString]             # القائمة المغلقة في §7.3 مع وصفها
REQUIRED: dict[str, frozenset[str]]       # لكل قالب، §7.3
def problems(key: str, texts: Mapping[str, str]) -> list[str]   # مجهول، قوس ناقص، حقل إلزامي غائب، حقل لا مصدر له في هذا القالب
def fill(text: str, values: Mapping[str, str]) -> str           # مرور واحد
def engagement_values(engagement) -> dict[str, str]
SAMPLE_VALUES: dict[str, str]
# template_versions.py — كلها (…, *, actor, ip) وبصلاحية correspondence.templates_manage
def start_draft(template_id, source_version_id=None) -> TemplateVersion
def edit_draft(version_id, texts, *, seen_fingerprint) -> TemplateVersion
def preview(version_id) -> bytes          # يكتب previewed_at للمسودة، بحدث
def activate(version_id, *, seen_fingerprint) -> TemplateVersion
def discard(version_id, *, seen_fingerprint) -> TemplateVersion
```

كل خدمة تقفل صف القالب ثم تعيد قراءة النسخة. كل تعديل يمسح `previewed_at`، ولو أعاد النص كما كان. `activate` يرفض من عدّل النسخة وما لم يُعاين، ويؤرشف السابقة في المعاملة نفسها. أهلية الصلاحية موجودة في `eligibility.py`؛ يكفي زرعها.

الزرع: النصوص الأربعة من §7.2 بنسخة 1 فعّالة، `created_by` و`activated_by` فارغان، و«الداخلي» مصحَّحة. الأحداث تحمل أسماء الحقول المتغيرة لا النص.

- [x] اختبارات فاشلة:
  - `test_seeded_texts_match_the_spec`، `test_fill_values_for_each_entity_type` (الأنواع السبعة)، `test_fill_does_not_expand_values`، `test_engagement_number_format`: `2-4-2026` ← `2/4/26`.
  - `test_unknown_field_named_in_refusal`، `test_unclosed_brace_refused`، `test_required_field_missing_refused`، `test_card_number_refused`.
  - `test_editor_cannot_activate`، `test_clone_counts_as_editing`، `test_any_edit_voids_preview` (ومنه التعديل ثم الإرجاع)، `test_activation_archives_previous`، `test_discard_opens_a_new_draft`.
  - `test_active_and_archived_are_immutable` في النموذج، ومثله بـSQL مباشر على PostgreSQL.
  - `test_personal_grant_does_not_work_for_supervisor_or_auditor`، وGET وPOST لكل مسار.
  - `test_audit_failure_rolls_back_activation`.
  - PostgreSQL باتصالين: تفعيل مع تعديل، وتفعيلان معاً، وإهمال مع تعديل.
- [x] التنفيذ ثم الاختبارات خضراء، ثم commit: «أضف قوالب الكتب ونسخها وتفعيلها».

## المهمة 15: الكتاب المحرَّر

**الملفات:** هجرة `0005` (الحقول والقيود وتحديث محفِّز القيد)، `tests/test_correspondence_composed.py`، `templates/correspondence/letter_form.html`. تعديل `models.py`، `outgoing.py`، `letters.py`، `files.py`، `entries.py`، `forms.py`، `views.py`، `urls.py`، قوالب صفحة القيد والقائمة، `test_correspondence_postgres.py`.

**النموذج:** `Kind.START`، `Kind.GENERAL`. حقول `Entry`: `body` (≤ 10000 حرف)، `template_version` (PROTECT)، `purpose` (`""` أو `cancellation`)، `refers_to` (إلى `Entry`، PROTECT). كلها في `FROZEN_FIELDS` ومحفِّزها بأسماء أعمدتها. و`engagement_id` يتجمد بعد الترقيم لكتاب البدء ولكتاب الإلغاء (بـ`purpose`، لا لكل كتاب عام) كما للتقرير. الحماية في مواضعها الثلاثة معاً: `EntryQuerySet.update` و`save` والمحفِّز. الصفوف القائمة تأخذ نصاً وغرضاً فارغين وعلاقات `NULL`. والتراجع يعيد دالة 0003 قبل إسقاط الأعمدة، ويُرفض برسالة إن وُجد كتاب محرَّر. وترحيلا 0004 و0006 يرفضان مثله إن وُجدت نسخة قالب غير المزروعة أو إغلاق له فاعل. وتراجع 0006، وهو الأول تنفيذاً، يفحص الموانع الثلاثة كلها قبل أي تغيير، فلا يقف الرجوع في منتصفه. بعد الاستعمال لا رجوع إلا باستعادة القاعدة وملفاتها معاً من نسخة احتياطية.

قيود القاعدة: كتاب البدء له مهمة؛ الغرض لكتاب عام وحده وله مهمة و`refers_to`؛ كتاب بدء فعّال واحد لكل مهمة، وكتاب إلغاء فعّال واحد (المحذوف والملغى لا يُحسبان)؛ المحرَّر المرقّم نصه غير فارغ.

**الواجهات:**

```python
COMPOSED_KINDS = [Kind.START, Kind.GENERAL]
LETTER_KINDS = [Kind.READY, *COMPOSED_KINDS]
def create_general(data, *, actor, ip) -> Entry
def preview_letter(entry_id, *, actor, ip) -> bytes      # من المحفوظ، بعلامة «مسودة»، وبحدث
files.store_generated(entry, content: bytes, *, filename, actor) -> EntryFile   # بلا حدث؛ يكتبه المستدعي بعد حفظ القيد
```

- `preview_letter` لمسودة أو قيد اعتماد فقط. المرقّم يُعرض من ملفه المجمّد عبر `files.read_verified`.
- `create_general` يسجّل المنشئ مشاركاً في معاملة الإنشاء. وحدها المسودات التي ينشئها النظام بلا مشارك.
- `content_fields(entry)` بحسب النوع بدل الثابت `CONTENT_FIELDS`، فيدخل `body` و`template_version_id` في كشف التغيير ومسح المراجعة. وحدث التعديل يذكر أن النص تغيّر، بلا نصه.
- `update_draft` يقبل `body`، ولا يقبل للمحرَّر ملف أصل. مُصدِر كتابي البدء والإلغاء يبقى 1.
- `ready_edit` لـ`Kind.READY` وحده؛ وللمحرَّر مسار `letter_edit`. زر التعديل يختار بحسب النوع.
- فحص واحد للبطاقات على «إلى» والموضوع والنص بعد التعبئة، يُستدعى عند الإنشاء التلقائي واليدوي والتعديل وإعادة الملء والتقديم والاعتماد.
- `content_fingerprint` للمحرَّر: `body` ومعرّف نسخة القالب بدل الأصل. بصمة الصادر الجاهز لا تتغير بايتاً، فمراجعة قائمة وقت الترقية تبقى صالحة.
- `_content_problem` للمحرَّر: نص فارغ أو فيه رقم بطاقة، أو موقّع لا يصلح.
- `approve`، ويُقسم `_grant` إلى منح في الذاكرة وحفظ:
  1. قفل المهمة ثم القيد، والفحوص، وسلامة المرفقات.
  2. الرقم والتاريخ والموقّع والمعتمد في الذاكرة.
  3. للمحرَّر: توليد PDF ثم `store_generated`، قبل حفظ الرقم لأن محفِّز الملفات يرفض أصلاً لكتاب مرقّم. والمحفِّز لا يتغير.
  4. حفظ القيد، ثم حدث الملف، ثم حدث الاعتماد، ثم التنبيه.

  الصادر الجاهز يتخطى الثالثة، وسلوكه لا يتغير. فشل التوليد رفض برسالة، بلا رقم.
- `store_generated` لا يخضع لمدة الرفع ولا لإقرار البطاقات، وملفه لا يحمل عبارة «لم يُفحص».
- `submit` و`approve` و`cancel` تقفل المهمة أولاً (`lock_engagement=True`). `cancel` يرفض كتاباً يشير إليه كتاب مرقّم لم يُلغَ (§5.1).
- `link_engagement` يرفض كتابي البدء والإلغاء.
- القائمة: «+ كتاب صادر» يفتح اختيار «كتاب عام» أو «صادر جاهز».

- [ ] اختبارات فاشلة:
  - `test_general_letter_full_cycle`: إنشاء، تعديل، تقديم، اعتماد، PDF بالرقم والتاريخ، نسخة موقّعة.
  - `test_approved_pdf_bytes_never_change`: بعد تعديل القالب وتفعيله وتبديل صورة الورقة (المعيار 3).
  - `test_preview_refused_after_approval`، ولو تغيّرت الورقة أو تلف الملف.
  - `test_pdf_failure_uses_no_number_and_leaves_no_file` (2)، `test_audit_failure_leaves_no_file` (17)، و`test_commit_failure_leaves_no_file` بقيد مؤجَّل على PostgreSQL.
  - `test_body_change_clears_review` (13)، `test_ready_fingerprint_unchanged_by_upgrade`: قيمة مثبَّتة محسوبة من 0.28.0.
  - `test_director_needs_review_of_own_text` و`test_deputy_cannot_approve_own_text`، بلا أي تعديل بعد الإنشاء (5)، `test_supervisor_cannot_approve_own_division_letter` (11).
  - `test_card_number_refused_at_every_step`، ومنه رقم لا يكتمل إلا بعد التعبئة.
  - `test_ready_editor_refuses_composed_and_reverse`: GET وPOST.
  - `test_pending_and_decided_notices_for_new_kinds`، ولا موضوع في تنبيه السري للغاية.
  - `test_approves_after_upload_deadline`، `test_referred_letter_not_cancelled_first`.
  - `test_out_of_scope_404`: صفحة وتعديل ومعاينة (6). `test_top_secret_body_never_in_audit_detail`.
  - PostgreSQL: SQL مباشر و`QuerySet.update()` على الحقول الجديدة، وترقية ثم تراجع ببيانات 0.28.0 (يعود) وببيانات جديدة (يُرفض، ويبقى المخطط وسجل الهجرات والبيانات كما كانت)، واعتماد الكتاب نفسه مرتين يعطي رقماً واحداً.
- [ ] التنفيذ ثم الاختبارات خضراء، ثم commit: «أضف الكتاب المحرَّر واعتماده بملف مجمّد».

## المهمة 16: مسودة البدء وتبويب «المراسلات»

**الملفات:** إنشاء `apps/correspondence/engagement_letters.py`، `templates/engagements/_letters_tab.html`، `tests/test_correspondence_engagement_letters.py`. تعديل `services.py` (يعيد تصدير ما يلي)، `apps/engagements/views.py` (`engagement_start`، `engagement_detail`)، `outgoing.py`، `urls.py`.

**الواجهات:**

```python
def create_start_draft(engagement_id, *, actor, ip) -> Entry | None        # None: موجود أو لا يلزم
def request_letter(engagement_id, kind, *, actor, ip) -> Entry             # الزر، ورفض عام واحد
def refill(entry_id, *, seen_fingerprint, actor, ip) -> Entry              # outgoing.py، لمسودة البدء
def engagement_letters(user, engagement) -> LettersTab | None              # None لمن لا يملك correspondence.view
```

- `request_letter` يشترط `correspondence.prepare` والمهمة في نطاقه، ولكتاب الإلغاء أن يرى كتاب البدء نفسه، بعد القفل. وإلا أخذ من مُنشئ المسودة حق رؤية عدد كتاب محجوب ومخاطَبه. الشرط نفسه يحكم الزر والنقص.
- `create_start_draft` يقفل المهمة ويعيد قراءة حالتها: بدأت (`started_at`) ولم تُلغَ ولم تُحذف. القالب بحسب `is_unscheduled`. تصنيف الكتاب ونطاق تداوله من المهمة.
- `engagement_start` يستدعيه بعد نجاح معاملة البدء، ويلتقط أي خطأ: يُسجَّل في سجل الخادم ويُعرض تحذير، والمهمة تبقى قد بدأت. لا يُستدعى عند إعادة الفتح. رسالة النجاح فيها رابط المسودة.
- `submit` و`approve` لكتاب البدء يرفضان مهمة لم تبدأ أو أُلغيت أو حُذفت.
- بيانات المهمة تتجمد عند بدئها (`engagement_edit`)، فلا يُعاد فحص النص المعبّأ عند الاعتماد.

- [ ] اختبارات فاشلة:
  - `test_scheduled_and_unscheduled_text` (1)، `test_reopen_creates_nothing`، `test_repeat_creates_nothing`.
  - `test_broken_template_does_not_stop_start` و`test_any_error_does_not_stop_start` (4)، ثم الزر ينشئه (18).
  - `test_director_who_started_approves_directly`، `test_refill_makes_participant`.
  - `test_existing_draft_keeps_its_version_until_refill`، `test_no_director_leaves_visible_problem`.
  - `test_hidden_letter_gives_generic_refusal` و`test_tab_shows_no_trace_of_hidden_letter` (9 و20).
  - `test_tab_absent_for_viewer`، وGET وPOST خارج النطاق 404.
  - `test_hidden_start_letter_blocks_manual_cancellation_letter`: مسؤول شعبة ومدقق يريان المهمة، ولا صف يُنشأ.
  - PostgreSQL باتصالين: إنشاءان معاً يعطيان كتاباً واحداً.
- [ ] التنفيذ ثم الاختبارات خضراء، ثم commit: «أنشئ مسودة كتاب البدء مع بدء المهمة وأضف تبويب المراسلات».

## المهمة 17: إلغاء المهمة

**الملفات:** تعديل `engagement_letters.py`، `services.py`، `apps/engagements/views.py` (`engagement_cancel`)، `outgoing.py`، والتبويب والاختبارات نفسها.

**الواجهات:** `engagement_cancelled(engagement_id, *, actor, ip) -> CancelOutcome` بقيم `NOTHING`، `DRAFT_DELETED`، `LETTER_DRAFTED`.

- تُستدعى بعد نجاح معاملة الإلغاء، بمعاملة مستقلة، وتكرارها آمن. وهي نفسها ما يستدعيه زر «أعد المحاولة» للمدير ومعاونه.
- غير المرقّم، مسودة أو قيد الاعتماد، يُحذف منطقياً بحدثه. المرقّم غير الملغى تُفتح له مسودة إلغاء: «إلى» منه، والتصنيف والتداول منه، و`refers_to` إليه.
- ما دام كتاب الإلغاء غير معتمد، تعرض صفحة المهمة تنبيهاً بإكماله ورابط مسودته، لمن يرى كتاب البدء والمسودة معاً. من حُجب عنه أحدهما لا يظهر له شيء.
- سبب إلغاء المهمة لا يُنسخ إلى الكتاب ولا إلى حدثه.
- تقديم كتاب الإلغاء واعتماده يشترطان أن المهمة ملغاة وأن كتاب البدء ما زال قائماً.
- إن فشل حذف المسودة فالاعتماد مرفوض بحالة المهمة، ويعرض التبويب لمن يرى الكتاب تنبيهاً، ومعه «أعد المحاولة» لمن يملكه. و`delete_draft` العادي لا يتوسع. وإن فشل إنشاء كتاب الإلغاء ظهر زره.
- `reclassify` يطبّق القرار 8 بترتيب القفل.

- [ ] اختبارات فاشلة: `test_notice_until_cancellation_letter_approved` ومحجوب عمن لا يرى أحد الكتابين (ومنه مسودة إلغاء رُفع تصنيفها وحدها)، `test_draft_deleted_without_number` و`test_approved_opens_filled_letter` (10)، `test_never_started_does_nothing`، `test_reason_not_copied`، `test_failure_does_not_stop_cancellation`، `test_retry_deletes_draft_and_pending`، `test_raising_start_letter_raises_cancellation` (مسودة ومرقّماً، والبصمة ثابتة)، `test_cancellation_not_lowered_below_start_letter`، `test_start_letter_refused_after_cancellation`، `test_cancellation_refused_when_start_letter_cancelled`، `test_top_secret_start_letter_gives_top_secret_cancellation`. وعلى PostgreSQL باتصالين (12): الإلغاء مع إنشاء كتاب البدء، ومع تقديمه، ومع اعتماده، وإعادة المحاولة مع المعالجة التلقائية، واعتماد كتاب الإلغاء مع إلغاء كتاب البدء.
- [ ] التنفيذ ثم الاختبارات خضراء، ثم commit: «عالج كتاب البدء عند إلغاء مهمته».

## المهمة 18: قائمة النواقص والتسليم

**الملفات:** إنشاء `apps/correspondence/gaps.py`، هجرة `0006`، `templates/correspondence/gap_list.html`، `tests/test_correspondence_gaps.py`. تعديل `views.py`، `urls.py`، التبويبات، الوثائق.

**الواجهات:**

```python
class GapDismissal(AppendOnlyModel)   # engagement، kind (start|cancellation)، reason، by، at؛ فريد (engagement، kind)؛ by فارغ لاستثناء الترحيل وحده
def missing_letters(user) -> list[MissingLetter]        # engagement، kind، draft: Entry | None
def dismiss_gap(engagement_id, kind, reason, *, actor, ip) -> GapDismissal   # correspondence.approve
```

- يراها من نطاقه «الكل» أو شعبته (مهام شعبته وحدها)، لا المدقق.
- الشرط من §6.4 محسوب من كل الكتب. وما له كتاب قائم، ولو مسودة، لا يراه المستخدم يُحذف بنده عنه كله.
- البند ذو المسودة يعرض رابطها بدل زر الإنشاء.
- سبب الإغلاق في صفه لا في حدث التدقيق، لأن الحدث يقرؤه من لا يرى الكتاب.
- الترحيل كما في القرار 5. والمهام الجارية تدخل القائمة وزرها يخدمها (§6.1).

- [ ] اختبارات فاشلة: `test_each_condition`، `test_failed_draft_appears_and_retry_does_not_repeat` (18)، `test_hidden_letter_shows_no_gap` (20)، `test_supervisor_sees_own_division_only`، `test_auditor_has_no_list`، `test_dismissal_needs_reason_and_approver`، `test_upgrade_with_planned_running_completed_and_cancelled` ثم انتقال الجارية بعدها، `test_query_count_is_constant`.
- [ ] التنفيذ ثم الاختبارات خضراء.
- [ ] التسليم: PRD (9.2 صف القوالب، وسجل التعديلات)، المواصفة §15، دليل النشر (الهجرات، وحد التراجع الآمن والاستعادة)، `CHANGELOG.md`، `APP_VERSION = 0.29.0`، لقطات `design-system/screens/` لما تغيّر.
- [ ] التحقق: الحزمة على SQLite بالمتصفح وعلى PostgreSQL، `check`، `check --deploy`، `makemigrations --check`، `release_policy.py`، `pip-audit`، وتجربة ترقية من قاعدة 0.28.0 فيها كتب قيد الاعتماد.
- [ ] commit: «أضف قائمة نواقص الكتب وسلّم 0.29.0».

## الأحداث والتنبيهات

كلها في `auditlog/labels.py`، وفشل تسجيل أي منها يُرجع إجراءه (اختبار لكل صف). ما لم يُذكر يبقى على أحداث دورة الصادر وتنبيهاتها.

| الإجراء | الحدث | ما يحمله |
|---|---|---|
| إنشاء محرَّر، تلقائياً أو يدوياً | `outgoing_created` | النوع، والغرض، ونسخة القالب، وهل أنشأه النظام |
| تعديل النص، إعادة الملء | `outgoing_updated` | أسماء الحقول، بلا النص |
| معاينة كتاب | `letter_previewed` | — |
| حفظ الملف المولَّد | `letter_file_generated` | البصمة والحجم |
| حذف مسودة لإلغاء مهمتها | `outgoing_draft_deleted` | السبب رمزاً: `engagement_cancelled` |
| رفع التصنيف تبعاً لكتاب البدء | حدث إعادة التصنيف القائم | أنه تابع |
| نسخة قالب: إنشاء، تعديل، معاينة، تفعيل، إهمال | `letter_template_*` | القالب، ورقم النسخة، وأسماء الحقول |
| إغلاق نقص | `letter_gap_dismissed` | المهمة والنوع، بلا السبب |

الإعادة والاعتماد ينبّهان المُنشئ كما اليوم، ولو كان بلا مشاركة. لا تنبيه بإنشاء المسودة التلقائية، فرسالة البدء تحمل رابطها.

## تغطية المعايير

1 (البدء)، 3، 4 (البدء)، 5 (القوالب)، 10، 12 (المهمة)، 17، 18 (البدء)، 20.
