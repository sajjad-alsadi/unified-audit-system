# خطة متابعة الوارد (المهام 19–22، الإصدار 0.30.0)

> **للمنفّذ:** superpowers:subagent-driven-development؛ منفّذ لكل مهمة ثم مراجع مستقل. تُبنى على المرحلة 3 (`plan-correspondence-stage3.md`).

**الهدف:** يُحال الوارد إلى موظف بمهلة، ويُنبَّه قبلها وبعدها، ويُغلق حين يصدر رده النهائي، ويصير تكليفاً لمهمة غير مجدولة دون أن يتسرب السري منه.

**البنية:** `Referral` صفوف لا تتغير، و`Entry.current_referral` يشير إلى القائمة منها، فمنه الرؤية والمهلة. الردود والتكليف علاقات صريحة في جهة السجل.

**المواصفة:** `docs/specs/correspondence.md` §8.1–§8.3 و§5.1 و§10 و§14.

## قيود عامة

- ترتيب القفل: المهمة ← الوارد ← كتاب البدء ← بقية الكتب بترتيب إنشائها ← العدّاد ← ثم أول `record`. كل حالة وصلاحية تُفحص بعد القفل. القيد يُقرأ أولاً بلا قفل لمعرفة مهمته ووارده وتوابعه، ثم تُقفل بالترتيب، ثم تُعاد قراءة العلاقات؛ فإن تغيّرت رُفض برسالة «أعد المحاولة»، على نمط `_locked_letter`. يسري هذا على `reclassify` و`link_engagement` والتقديم والاعتماد والنسخة الموقّعة.
- الرؤية من `visible_entries` وحدها. قوائم الاختيار من النطاق نفسه، والرفض واحد لما لا يُرى ولما لا وجود له.
- لا يُكتب في حدث أو تنبيه توجيه الإحالة ولا موضوع القيد ولا جهته ولا نص المرجع.
- الحماية في `EntryQuerySet.update` و`save` والمحفِّز معاً. تعيد كل هجرة تعريف نسخة 0005 من المحفِّز وقيد الحالة، وعكسها يعيد السابقة. `Referral` بمحفِّز الإضافة فقط وسحب `TRUNCATE` كما في 0003.
- تطابق العلاقات يفحصه النموذج، ومحفِّز `INSERT OR UPDATE` على القيد، مرقّماً كان أم لا: الإحالة القائمة إحالة القيد نفسه؛ والرد إلى وارد؛ و`closed_by_reply` رد نهائي على الوارد نفسه وحالته «صادر»، فيُحفظ الرد قبل إغلاق وارده؛ والتكليف وارد له مهمة غير مجدولة. لكل منها اختبار SQL مباشر.
- الهجرات 0007–0009 وهجرة أنواع التنبيهات: أول ما يُعكس منها يفحص بيانات المرحلة كلها ويرفض قبل أي تغيير.
- نص الواجهة في الكتالوج، والمساران `ar` و`en`.

## قرارات هذه الخطة

1. الإحالة لحساب فعّال يرى السجل: للمدير ومعاونه أي حساب مؤهل، ولمسؤول الشعبة أعضاء شعبته ومنهم هو.
2. المُحال إليه الأخير يبقى يرى القيد بعد إغلاقه، ما بقي في الشعبة التي كان فيها عند الإحالة. من نُقل تسقط رؤيته ولو بقي دوره. من سبقه تسقط رؤيته، إلا بصفة أخرى.
3. تغيير المهلة أو التوجيه إحالة جديدة، ولو للموظف نفسه، فيبقى تاريخها وينبَّه من جديد (§14).
4. الرد لا يغيّر محتوى الكتاب (§5.1)، فتعيينه لا يمسح مراجعة. ويتجمد مع الترقيم.
5. الرد لا يقل تصنيفه عن تصنيف الوارد إن كان «سري للغاية». رفع الوارد إليها يرفع ردوده معه، بالدالة نفسها التي ترفع كتاب الإلغاء مع كتاب البدء.
6. اختيار وارد للتكليف وترك المرجع فارغاً يملؤه الخادم عند الحفظ. لا سكربت.
7. للمدير ومعاونه فك ربط الوارد المكلِّف أو تغييره كأي وارد (§10). وفكه يعالج المرجع كما يعالجه رفع التصنيف، لأن رفعاً لاحقاً لا يصل بعده إلى المهمة.
8. خفض تصنيف الوارد لاحقاً لا يعيد المرجع القديم إلى المهمة.

## نقاط يجب أن تصمد

1. الموظف المُحال إليه عُطّل أو نُقل: لا يرى القيد ولا يُنبَّه، ويبقى القيد محالاً ظاهراً لمن أحاله ليعيد إحالته.
2. الوارد أُغلق يدوياً قبل صدور رده: يصدر الرد بلا خطأ، ولا يتغير سبب إغلاقه.
3. مسودة حرّرها أحد ثم رُفع تصنيف واردها: يتغير المرجع وحده ويبقى تحريره.
4. مسح يومي فات يوماً: التجاوز ينبّه في المسح التالي، مرة واحدة.
5. مهلة اليوم نفسه: مقبولة، وليست متأخرة حتى الغد.

## المهمة 19: الإحالة والمهلة

**الملفات:** إنشاء `apps/correspondence/referrals.py`، هجرة `0007`، `tests/test_correspondence_referrals.py`. تعديل `models.py`، `access.py`، `incoming.py`، `entries.py`، `forms.py`، `views.py`، `urls.py`، قوالب القائمة وصفحة القيد، `labels.py`، `test_correspondence_postgres.py`.

**النموذج:** `Status.REFERRED = "referred"`. `Referral(AppendOnlyModel)`: `entry`، `assignee`، `instructions` (≤ 1000، اختياري)، `due_on` (اختياري)، `division` (شعبة المُحال إليه لحظتها)، `referred_by`، `referred_at`. و`Entry.current_referral` للوارد وحده، بقيد قاعدة: «محال» يستلزمه.

الانتقالات: `registered → referred, closed`؛ `referred → closed`؛ `closed → registered, referred`.

**الواجهات:**

```python
def refer(entry_id, *, assignee, instructions, due_on, seen_referral_id, actor, ip) -> Referral
def assignable(user) -> QuerySet[User]
Entry.is_overdue -> bool                     # محال ومهلته قبل اليوم
EntryQuerySet.referred_to(user), .overdue(on)
```

- `refer` بـ`correspondence.refer` على «مسجّل» أو «محال». `seen_referral_id` الإحالة التي رآها، فلا تُلغى إحالة لم يرها.
- `visible_entries`: `current_referral__assignee=user` مع `current_referral__division=user.division` صفة تكفي وحدها ولو كان «سري للغاية».
- `can_edit_record`: المُسجِّل حتى أول إحالة أو إغلاق، ثم المدير ومعاونه. وسحب الملف كذلك.
- `access.is_current_assignee(user, entry)`، ومقابلها في الاستعلام `referred_to(user)`: الهوية والشعبة معاً. منها الرؤية والإغلاق وعدّ «المحال إليّ» والتنبيه، فلا يكفي أن يرى القيد بصفة أخرى.
- `close_incoming`: حامل `.refer` أو `is_current_assignee`. ويفرّغ `closed_by_reply` من إغلاق سابق متى أُضيف في المهمة 20.
- `reopen`: يعود «محالاً» إن كانت له إحالة، وإلا «مسجّلاً».
- تبويب «المحال إليّ» بعدد غير المغلق، ومرشّح «متأخر»، وسجل الإحالات في صفحة القيد.

- [ ] اختبارات فاشلة: `test_refer_shows_entry_to_assignee_only`، `test_reassignment_drops_previous_access` (15) في القائمة والصفحة والتنزيل والتنبيه القديم، `test_previous_registrar_keeps_access`، `test_supervisor_refers_within_division_only`، `test_auditor_cannot_refer`، `test_ineligible_or_inactive_assignee_refused`، `test_past_due_date_refused` و`test_due_today_is_not_overdue`، `test_registrar_cannot_edit_after_referral`، `test_assignee_closes_with_reason`، `test_reopen_returns_to_referred`، `test_stale_referral_refused`، `test_referred_entry_of_last_year_stays_current` (23)، `test_top_secret_visible_to_assignee` (9)، `test_moved_assignee_loses_access` بالدور والصلاحية نفسيهما، و`test_moved_assignee_who_registered_cannot_close`، `test_instructions_not_in_audit_detail`. وعلى PostgreSQL: SQL مباشر، وإحالتان معاً، وإحالة مع إغلاق.
- [ ] التنفيذ ثم الاختبارات خضراء، ثم commit: «أضف إحالة الوارد ومهلته».

## المهمة 20: الرد

**الملفات:** هجرة `0008`، `tests/test_correspondence_replies.py`. تعديل `models.py`، `outgoing.py`، `entries.py`، `forms.py`، `views.py`، قوالب صفحة القيد.

**النموذج:** `Entry.reply_to` (إلى `Entry`، PROTECT)، `Entry.closes_transaction` (`True`)، `Entry.closed_by_reply` (إلى `Entry`). قيود: الرد لكتاب صادر غير التقرير؛ `closed_by_reply` لوارد وحده. الأولان في `FROZEN_FIELDS`، والثالث في حقول إغلاق الوارد. وأن يكون `reply_to` وارداً يفحصه النموذج والمحفِّز.

**الواجهات:** `create_ready` و`create_general` تقبلان `reply_to` و`closes_transaction`. وتغييرهما بعد الإنشاء بخدمة مستقلة: `set_reply(entry_id, incoming_id, closes, *, seen_reply, actor, ip)`، لأن `update_draft` يمسح المراجعة. و`outgoing.replyable(user)` الوارد المرئي غير المغلق.

- `seen_reply` (الوارد والعلامة) يُرسل أيضاً مع التقديم والمراجعة والاعتماد، فلا يُعتمد كتاب تغيّر ما سيغلقه بعد فتح الصفحة. وتظهر العلامة لمن يعتمد إن كان يرى الوارد. القيمة المرسلة بصمة HMAC بمفتاح الخادم ومعها معرّف الرد، لا معرّف الوارد؛ ومن حُجب عنه الوارد لا يظهر له هو ولا العلامة.

- زر «رد» في صفحة الوارد لمن يعدّ صادراً ويراه: يفتح الكتاب العام وفيه الوارد و«إلى» والمهمة إن كانت في نطاقه.
- `attach_signed` الأول يقفل الوارد قبل الكتاب. إن كان الرد نهائياً والوارد غير مغلق أغلقه بسبب محايد «صدر رد نهائي» و`closed_by_reply`، بحدثه. عدد الرد يُعرض لمن يراه وحده. الرد الجزئي لا يغلقه.
- اعتماد الرد ورفع تصنيفه يتبعان القرار 5. ربط رد بوارد «سري للغاية» يرفع المسودة، وخفضها دونه مرفوض.
- السلسلة المترابطة في صفحة القيد (وارد، ردوده، كتاب البدء وإلغاؤه): كل حلقة من `visible_entries`، ولا أثر للمحجوبة.

- [ ] اختبارات فاشلة: `test_final_reply_closes_on_signed_copy` و`test_partial_reply_keeps_open` (7)، `test_approval_alone_does_not_close`، `test_second_signed_copy_does_nothing`، `test_manually_closed_stays_as_closed`، `test_hidden_incoming_cannot_be_replied`، `test_reply_inherits_top_secret` ورفع الوارد بعد اعتماد رده (البصمة ثابتة)، `test_chain_hides_invisible_entries`، `test_close_reason_hides_top_secret_reply` ومنه رفع الرد بعد الإغلاق، `test_reply_changed_since_page_opened_refused`، `test_hidden_incoming_absent_from_html_and_htmx`، `test_manual_close_after_reopen_clears_reply`، `test_setting_reply_keeps_review`. وعلى PostgreSQL باتصالين: رد يصدر مع إغلاق يدوي، ومع إعادة إحالة، ومع رفع التصنيف، وتغيير الوارد المردود عليه مع رفع تصنيفه.
- [ ] التنفيذ ثم الاختبارات خضراء، ثم commit: «اربط الرد بوارده وأغلقه عند صدوره».

## المهمة 21: الربط بالتكليف

**الملفات:** إنشاء `apps/correspondence/commissions.py`، هجرة `0009`، `tests/test_correspondence_commissions.py`. تعديل `services.py`، `entries.py`، `engagement_letters.py`، `apps/engagements/{forms,views}.py`، قالب نموذج المهمة.

**النموذج:** الرابط هو `Entry.engagement` القائم، بلا جدول ثانٍ. `Entry.is_commission` للوارد، وفريد لكل مهمة. و`Entry.commission_source` (إلى الوارد) يُكتب عند ترقيم كتاب يحمل المرجع، ويتجمد معه.

**موضع المرجع بنيوي:** نص المسودة يحفظ الحقل `{مرجع_التكليف}` كما هو ولا يحفظ قيمته، في الإنشاء و«أعد الملء». تُحسب القيمة من المهمة عند العرض والمعاينة والبصمة، وتثبت في النص والملف عند الترقيم. فتغيّر المرجع يصل إلى كل مسودة بلا بحث في النص. يظهر الحقل باسمه في شاشة التحرير مع شرحه. يُستبدل فقط في كتاب عليه `defers_commission_ref`، ويكتبها الإنشاء و«أعد الملء» من هذا الإصدار، فمسودات ما قبله تُقرأ كما هي. وأقواس القيم المعبّأة تُهرَّب بالتضعيف (`{{` و`}}`) في نص المسودة المحفوظ، وتعود كما وردت بمرور واحد عند العرض والمعاينة والترقيم، فلا تلتبس قيمة بحقل ولا يتغير حرف في الكتاب. يسري ذلك على «إلى» والموضوع والنص.

**الواجهات:**

```python
def commission_choices(user) -> QuerySet[Entry]        # وارد مرئي، غير مؤرشف، بلا مهمة
def commission_text(entry) -> str
def link_commission(engagement, entry_id, *, actor) -> Entry   # داخل معاملة إنشاء المهمة، قبل أول حدث؛ يعيد القيد
def record_commission(entry, *, actor, ip) -> None              # بعد حفظ كل الصفوف
def clear_reference(engagement, incoming) -> Cleared            # مشترك بين رفع التصنيف وفك الربط
```

- النص: «{رقمهم} في {yyyy/mm/dd}»، أو رقمهم وحده بلا تاريخ، أو «وارد 18/2026» بلا رقم. ولـ«سري للغاية»: «تكليف محفوظ في سجل البريد».
- `engagement_create` لغير المجدولة: يُختار الوارد أو يُكتب المرجع أو كلاهما، ولا يُقبل غيابهما. إن اختير وارد بلا نص حُفظت المهمة أولاً بالعبارة المحايدة، لأن المرجع إلزامي في النموذج والقاعدة، ثم يُقفل الوارد ويُشتق المرجع من صفه المقفل ويُربط، ثم الأحداث. حدث `engagement_created` يحمل `related_entry_id` بدل النص متى وُجد ارتباط، ولو كُتب النص يدوياً.
- كتاب البدء والإلغاء لا تتغير مهمتهما بـ`link_engagement`، كقيد التقرير.
- فك ربط الوارد المكلِّف يطبّق 1 و3 وحدهما، لأن المرقّم يبقى متتبَّعاً بمصدره.
- عند رفع الوارد المكلِّف إلى «سري للغاية»، في المعاملة نفسها:
  1. `commission_ref` للمهمة يصبح العبارة المحايدة.
  2. كل مسودة تحمل الحقل تعرض العبارة المحايدة من نفسها.
  3. ما كان قيد الاعتماد يعود إلى مسودة وتُمسح مراجعته، ولا يُسجَّل من رفع التصنيف مشاركاً، لأنه لم يكتب.
  4. المرقّم الذي `commission_source` فيه هو هذا الوارد يُرفع تصنيفه، ولو تغيّر ربط أي منهما بعده، وملفه وبصمته كما هما. تعرض الرسالة لمن رفع أرقام الكتب المتأثرة (مثل 4/1/41) التي كان يراها وحدها.
- حدث الاستبدال يذكر وقوعه وعدده، بلا النص القديم.

- [ ] اختبارات فاشلة: `test_text_for_each_case`، `test_linked_entry_leaves_choices`، `test_manual_text_still_works`، `test_neither_choice_nor_text_refused`، `test_top_secret_text_is_neutral_everywhere` (صفحة المهمة، المسودة، الحدث)، `test_raise_replaces_in_engagement_and_drafts` (14)، `test_raise_returns_pending_and_clears_review`، `test_raise_restricts_approved_letters_and_keeps_hash` (21)، `test_message_names_only_visible_letters`، `test_edited_draft_keeps_edits_and_loses_reference`، `test_numbered_letter_follows_its_source_after_relink`، `test_numbering_freezes_reference_text`، `test_title_containing_field_text_is_printed_literally` في الأجزاء الثلاثة، بتطابق حرفي بعد المعاينة وبعد الترقيم، `test_older_draft_is_unchanged`، `test_unlink_clears_reference_too`، `test_created_event_has_no_text`، `test_failure_creates_no_engagement`، `test_lowering_does_not_restore`. وعلى PostgreSQL باتصالين: مهمتان لوارد واحد، ورفع التصنيف مع إنشاء المهمة، ورفع التصنيف مع إنشاء كتاب البدء ومع اعتماده.
- [ ] التنفيذ ثم الاختبارات خضراء، ثم commit: «اربط المهمة غير المجدولة بواردها المكلِّف».

## المهمة 22: التنبيهات والتسليم

**الملفات:** تعديل `apps/notifications/{models,service,scan,views,context_processors}.py` وقالب القائمة، مع هجرة، `tests/test_correspondence_notifications.py`، الوثائق.

| التنبيه | متى | إلى |
|---|---|---|
| `correspondence_referred` | عند الإحالة | المُحال إليه |
| `correspondence_due` | المهلة غداً | المُحال إليه الآن |
| `correspondence_overdue` | المهلة قبل اليوم والقيد محال | المُحال إليه الآن ومن أحاله |

`scan_correspondence_due(today)` ضمن `run_scan`. مفتاح الحدوث معرّف الإحالة، ومهلتها جزء ثابت منها. لكل إحالة مستحقة يقفل المسح صف القيد ويعيد فحص أنها القائمة وأن القيد «محال»، ثم ينبّه. كل مستلم يمر بـ`visible_entries`، ويُشترط للمُحال إليه `is_current_assignee` أيضاً، والإسكات يسري. من أحال إلى نفسه لا ينبَّه بالإحالة، وينبَّه بالمهلة مرة واحدة.

قائمة التنبيهات وعدّادها يحذفان كل تنبيه بريد لا يرى صاحبه قيده الآن، باستعلام واحد للدفعة. ويظهر عدد القيد مع عنوان التنبيه، بلا موضوع ولا جهة.

- [ ] اختبارات فاشلة: `test_reminder_and_overdue_once_each` (7)، `test_new_referral_same_date_notifies_again`، `test_missed_scan_day`، `test_closed_and_reassigned_not_notified`، `test_last_year_entry_overdue` (23)، `test_muted_and_ineligible_recipients` ومنه من تغيّر دوره وبقي في شعبته، `test_no_subject_in_notice`، `test_old_notice_disappears_after_reassignment` من القائمة والعدّاد (15). وعلى PostgreSQL باتصالين: المسح مع الإغلاق، ومع إعادة الإحالة.
- [ ] التنفيذ ثم الاختبارات خضراء.
- [ ] التسليم: PRD (سجل التعديلات)، المواصفة §15، دليل النشر، `CHANGELOG.md`، `APP_VERSION = 0.30.0`، اللقطات. ثم التحقق كالمهمة 18، ومنه ترقية من قاعدة 0.29.0.
- [ ] commit: «نبّه إلى مهل الوارد وسلّم 0.30.0».

## الأحداث

| الإجراء | الحدث | ما يحمله |
|---|---|---|
| إحالة | `incoming_referred` | المُحال إليه، والمهلة، والسابق |
| إغلاق برد | `incoming_closed` | معرّف الرد |
| تعيين رد أو تغييره | `outgoing_reply_set` | معرّف الوارد، والعلامة |
| ربط تكليف | `entry_commission_linked` | المهمة |
| استبدال المرجع | `entry_reclassified` | عدد المسودات والكتب، بلا نص |

حدث يذكر قيداً آخر تُحجب تفاصيله عمن لا يرى القيدين معاً الآن: يوسَّع `access.hidden_event_ids` ليقرأ `related_entry_id` من أي حدث مهما كان كائنه، ومنه `engagement_created` الذي يحمل الوارد المكلِّف بهذا المفتاح نفسه، فيسري على الصفحة والنافذة وتصدير Excel. يُختبر في الاتجاهين، ولمن يرى المهمة دون واردها.

## تغطية المعايير

7، 9 (المُحال إليه)، 14، 15، 21، 23 (التنبيه).
