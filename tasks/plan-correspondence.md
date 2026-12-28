# خطة تنفيذ سجل البريد الصادر والوارد (`correspondence`)

> **للمنفّذ الآلي:** مهارات المستودع الإلزامية (AGENTS §3): `incremental-implementation` و`test-driven-development`، و`security-and-hardening` حيث ذُكرت. تُنفَّذ مهمة بعد مهمة بالطريقة التي يختارها المالك (superpowers:subagent-driven-development أو superpowers:executing-plans إن توفرتا، وهما اختياريتان). الخطوات بصيغة `- [ ]`، ومتابعتها في [`todo-correspondence.md`](todo-correspondence.md).
> **الحالة:** وافق عليها المالك في 2026-12-22، والتنفيذ جارٍ.

**الهدف:** سجل واحد للصادر والوارد بترقيم رسمي، وكتب تُنشأ من المهام، وتقارير تأخذ رقمها من السجل، دون أن يؤثر تعديل قالب في بقية النظام.

**البنية:** تطبيق جديد `apps/correspondence` فيه جدول قيود واحد للاتجاهين وعدّاد مقفل لكل (سنة، اتجاه). يعرف المهام والتقارير، وهما يستدعيان `apps/correspondence/services.py` وحده. كل مرحلة طلب دمج مستقل يعمل النظام كاملاً بعده.

**التقنية:** Django 5.2.20، PostgreSQL 16، HTMX، WeasyPrint. لا اعتمادية جديدة.

**المواصفة:** [`docs/specs/correspondence.md`](../docs/specs/correspondence.md) (معتمدة v1.0). تُقرأ مع هذه الخطة، والإشارة `§` إليها.

## كيف قُسّمت الخطة

المراحل الست تسليمات مستقلة. **المرحلتان 1 و2 مفصّلتان هنا بخطواتهما.** والمراحل 3–6 محددة بمهامها وواجهاتها وقراراتها واختبارات قبولها، وتُفصَّل خطوات كل منها في `tasks/plan-correspondence-stage<N>.md` عند بدئها وتُعرض على المالك. السبب: خطواتها تعتمد على كود المرحلة 2 بعد مراجعته، فتفصيلها الآن تخمين.

| المرحلة | الناتج للمستخدم | الإصدار | المهام |
|---|---|---|---|
| 1 | درجة خطر صحيحة لـ«غير محتمل × ضئيل» | 0.26.0 | 1 |
| 2 | السجل، والصادر الجاهز، والملفات، والأرشيف، ورقم التقرير من السجل | 0.27.0 | 2–12 |
| 5أ | قالب التقرير المطابق، والاجتماع والفترة ([`plan-correspondence-stage5a.md`](plan-correspondence-stage5a.md)) | 0.28.0 | 23، 23ب، 24 |
| 3 | الورقة الرسمية، والقوالب، ومسودة البدء، والكتاب العام وكتاب الإلغاء، والنواقص | 0.29.0 | 13–18 |
| 4 | الإحالة والمهلة والتنبيهات، والربط بالرد وبالتكليف | 0.30.0 | 19–22 |
| 5ب | اعتماد التصحيح، وكتاب الانتهاء | 0.31.0 | 25–27 |
| 6 | كشف السجل PDF | 0.32.0 | 28 |

**تعديل الترتيب (2026-12-23):** قُدّم 5أ على المرحلتين 3 و4 بطلب المالك، فانزاحت الإصدارات بعده.

كل مرحلة فيها ترحيل ترفع MINOR (سياسة الإصدار §2)، والمرحلة 6 ميزة جديدة. إن سبقها دمج آخر يُؤخذ الرقم التالي.

## قيود عامة

- PRD تسبق، ثم `AGENTS.md`، ثم المواصفة. عند التعارض: توقف واسأل المالك.
- صيغة الصادر `4/<رمز المُصدِر 1–6>/<الرقم>`، والوارد `<الرقم>/<السنة>`، ويُعرضان معزولَي الاتجاه ومعهما التاريخ `yyyy/mm/dd` بتوقيت `Asia/Baghdad`.
- **ترتيب القفل:** المهمة، ثم التقرير، ثم القيد (عدة قيود بترتيب `pk`)، ثم العدّاد، **ثم أول `record`**. السبب: `record` يأخذ قفل سلسلة التدقيق حتى نهاية المعاملة (`apps/auditlog/service.py:97`)، فمن سجّل حدثاً ثم طلب العدّاد قد يتجمّد مع من فعل العكس. لا يُطلب قفل صف بعد أول `record` في المعاملة، ومنه ما تستدعيه الخدمات المتداخلة. تُعاد قراءة الحالة بعد القفل.
- كل إجراء يكتب حدثه بـ`apps.auditlog.service.record` داخل المعاملة نفسها، ولكل رمز حدث تسمية في `apps/auditlog/labels.py` (يحرسه `tests/test_auditlog_labels_coverage.py`).
- لا يحوي حدث التدقيق ولا التنبيه موضوع قيد «سري للغاية» ولا اسم جهته.
- القيد خارج النطاق يعيد 404. الشاشات والخدمات تفحص الصلاحيات المسمّاة، لا رموز الأدوار.
- الواجهة من `design-system/README.md` و`{% load ui %}`، بلا `style=` ولا hex ولا نص ثابت. كل مسار GET جديد يُصنَّف في `tests/ui/route_kinds.py`، ولكل صفحة أب في `apps/core/trail.py`.
- الترجمة يدوياً في `locale/en/LC_MESSAGES/django.po` ثم `python scripts/po_tools.py compile locale/en/LC_MESSAGES/django.po`. ويُختبر مسارا `ar` و`en`.
- لا اسم ولا توقيع ولا ختم من نماذج المالك في المستودع أو في أي أداة.
- أثناء العمل: الوحدة المتأثرة. **قبل كل commit:** الحزمة كاملة خضراء، و`check`، و`makemigrations --check --dry-run` (CONSTRAINTS). تُشغَّل الحزمة أجزاءً متوازية. وقبل تسليم المرحلة تُشغَّل على PostgreSQL أيضاً.
- المحفِّزات والتزامن على PostgreSQL:

  ```bash
  export DEBUG=1 SECRET_KEY=test POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=5433 POSTGRES_DB=audit_system POSTGRES_USER=audit_app POSTGRES_PASSWORD=audit_test
  ```

## حالات يُركَّز عليها في المراجعة

حالات تقتضيها المواصفة ولا تذكرها معاييرها، وأُضيف اختبار كل منها إلى مهمتها:

1. صفحة تعديل مفتوحة أُرسلت بعد أن اعتمد غيرُه الكتاب: يُرفض الحفظ برسالة، ولا يعود المعتمد إلى مسودة (المهمة 7).
2. الموقّع عُطّل حسابه أو تغيّرت صفته بين التقديم والاعتماد: يُرفض الاعتماد بسبب واضح ولا يُستهلك رقم (المهمة 7).
3. ملف مفقود من التخزين أو لا يطابق بصمته: رسالة وحدث تدقيق، لا خطأ 500 ولا عرض للملف (المهمتان 5 و6).
4. رقم أو بحث بأرقام عربية («٤/١/٤٠») أو بصيغة العدد الكاملة: يُفهم كاللاتيني (المهمة 6).
5. تحذير «وارد مكرر» حين يكون القيد السابق خارج نطاق المُسجِّل: لا يظهر، لأنه يكشف وجوده (المهمة 6).

## خريطة الملفات (المرحلة 2)

| الملف | المسؤولية |
|---|---|
| `apps/correspondence/models.py` | `Entry`، `EntryParticipant`، `EntryFile`، `FileWithdrawal`، `RegisterCounter` وقيودها |
| `numbering.py` | الافتتاح ومنح الرقم، ولا شيء غيرهما |
| `access.py` | نطاق القراءة الوحيد، والمهام المتاحة للربط |
| `files.py` | حفظ الملف وتحقق بصمته وسحبه، وتنظيف التخزين عند فشل المعاملة |
| `outgoing.py` | دورة الصادر: مسودة، تقديم، مراجعة، إعادة، اعتماد، إلغاء، نسخة موقّعة |
| `incoming.py` | تسجيل الوارد وتعديله وإغلاقه وإعادة فتحه |
| `services.py` | واجهة بقية الوحدات فقط |
| `forms.py`، `views.py`، `urls.py` | الشاشات |
| `migrations/0001_initial.py`، `0002_immutability_triggers.py` | المخطط والمحفِّزات |
| `templates/correspondence/` | `entry_list.html`، `_entry_results.html`، `entry_detail.html`، `incoming_form.html`، `ready_form.html`، `opening_form.html` |
| `apps/accounts/eligibility.py` | أهلية الأدوار لصلاحيات السجل، ونطاق قراءته، مركزياً في طبقة الصلاحيات |

---

# المرحلة 1 — درجة الخطر (0.26.0)

### المهمة 1: تصحيح المصفوفة وإعادة حسبة القائم

**الملفات:** تعديل `apps/findings/models.py` (الخلية `Likelihood.UNLIKELY` × `Impact.NEGLIGIBLE` وحدها، لا `Impact.MINOR` فوقها)، `apps/auditlog/labels.py`، `config/settings.py`، `CHANGELOG.md`. إنشاء `apps/findings/severity_correction.py` و`apps/findings/migrations/0010_correct_unlikely_negligible.py` و`tests/test_severity_matrix.py`.

**ينتج:** `recalculate_unlikely_negligible(finding_model) -> list[str]` يعيد أرقام الملاحظات المصحَّحة.

- [ ] **1. اختبار فاشل:** المصفوفة كاملة مقابل PRD 4.2.2، لا الخلية وحدها:

  ```python
  PRD_422 = {"confirmed": "critical critical high medium medium", "likely": "critical high high medium low",
             "possible": "high high medium medium low", "unlikely": "medium medium medium low very_low",
             "rare": "medium low low very_low very_low"}
  # test_matrix_matches_prd: الأثر بالترتيب severe high medium minor negligible
  # test_open_findings_are_recalculated: مفتوحة low ← very_low، وحدث "finding_severity_corrected" لكل منها
  # test_closed_deleted_and_other_cells_are_untouched
  # test_closure_days_and_materiality_do_not_change: 90 يوماً، is_material كما كان
  # test_second_run_changes_nothing: يعيد [] ولا يكتب حدثاً
  ```

  الحالة القديمة تُصنع بـ`Finding.objects.filter(pk=…).update(severity="low")`.
- [ ] **2.** `python manage.py test tests.test_severity_matrix` ← يفشل: `low != very_low`.
- [ ] **3.** صحّح الخلية. الدالة ترشّح `likelihood="unlikely", impact="negligible", severity="low", is_deleted=False` عدا `status="closed"`، وتحدّث الدرجة وحدها بـ`update`، وتكتب حدثاً باسم `system` فيه رقم الملاحظة والدرجتان. الترحيل يستدعيها بالنموذج التاريخي على نمط `0008`، ويعتمد على `("auditlog", "0007_enforce_app_role_restrictions")`، ويطبع الأرقام. التراجع بلا أثر.
- [ ] **4.** الاختبار نفسه، ثم `tests.test_findings_models tests.test_followup tests.test_review_rest_workflow_findings` ← نجاح.
- [ ] **5.** الإصدار 0.26.0 وقسم CHANGELOG، ثم `python scripts/release_policy.py bump-check --base origin/main`.
- [ ] **6.** commit: «صحّح درجة خطر «غير محتمل × ضئيل» وأعد حسبة الملاحظات المفتوحة (PRD 4.2.2)».

---

# المرحلة 2 — السجل (0.27.0)

### المهمة 2: صفة المدير والمعاون، وأهلية صلاحيات السجل

تمس `apps/accounts/`، فمهارة `security-and-hardening` إلزامية.

**الملفات:** إنشاء `apps/accounts/eligibility.py`، `apps/accounts/migrations/0013_user_head_title.py`، `tests/test_correspondence_permissions.py`. تعديل `apps/accounts/models.py`، `views.py`، `urls.py`، `forms.py`، `templates/accounts/admin_users.html`، `seed_roles.py`، `tests/test_seeds.py`، `tests/base.py`.

**ينتج:**

- `HeadTitle(TextChoices)`: `UNSET = ""`، `DIRECTOR = "director"`، `DEPUTY = "deputy"`، والحقل `User.head_title`.
- `eligible_roles(code: str) -> frozenset[str] | None`، و`None` تعني بلا قيد. `.approve` و`.templates_manage` لـ`head` (تُعرَّف الثانية هنا من الآن وتُزرع في المرحلة 3)؛ و`.review` لـ`head` و`supervisor` (§5.2: المراجع معاون أو مسؤول شعبة)؛ والبقية لـ`head` و`supervisor` و`auditor`.
- `register_scope(user) -> "all" | "division" | "member" | None` بحسب الدور في طبقة الصلاحيات، و`None` لمن لا يملك `correspondence.view`. **النطاق مستقل عن الصلاحيات الممنوحة:** مدقق مُنح `.refer` يحيل ما يراه، ولا يتسع ما يراه.
- المسار `accounts:admin_user_head_title` (POST، `users.manage`).
- الصلاحيات الست: `correspondence.view`، `.register`، `.refer`، `.prepare`، `.review`، `.approve`. السابعة `.templates_manage` تُضاف مع شاشتها في المرحلة 3.
- `make_user(..., role_code="head")` يعطي `head_title="director"` ما لم يُمرَّر غيره.

- [ ] **1. اختبارات فاشلة:**

  ```python
  # test_matrix: head الست؛ supervisor بلا approve؛ auditor: view, register, prepare؛ البقية لا شيء
  # test_direct_grant_is_inert_for_ineligible: UserPermission لـviewer وsysadmin وauditee ← has_permission False
  # test_approve_grant_is_inert_for_supervisor / test_review_grant_is_inert_for_auditor
  # test_refer_grant_does_not_widen_auditor_scope: register_scope يبقى "member"
  # test_superuser_without_eligible_role_is_denied
  # test_users_with_permission_q_skips_ineligible
  # test_grant_request_refused_for_ineligible_role: عند إنشاء الطلب وعند تنفيذه
  # test_title_is_set_and_audited: "user_head_title_changed" فيه القيمتان
  # test_title_refused_for_other_roles / test_title_requires_users_manage (403)
  # test_role_change_clears_title
  # test_existing_heads_start_unset
  ```
- [ ] **2.** شغّلها ← تفشل بـ`ImportError`.
- [ ] **3.** نفّذ. الأهلية تُطبَّق في ثلاثة مواضع مركزية: `User.has_permission` (قبل استثناء `is_superuser`) و`User._permission_codes`، و`users_with_permission_q`، وطلب المنح (`AccessRequestForm.clean` و`_execute_access_request`).
- [ ] **4.** شغّلها مع `tests.test_seeds tests.test_role_matrix` ← نجاح.
- [ ] **5.** commit: «أضف صفة مدير القسم ومعاونه وأهلية صلاحيات سجل البريد (PRD 9.2)».

### المهمة 3: النماذج والترقيم

**الملفات:** إنشاء `apps/correspondence/{__init__,apps,models,numbering}.py` و`migrations/0001_initial.py` و`tests/test_correspondence_numbering.py`. تعديل `config/settings.py` (`INSTALLED_APPS`) و`AGENTS.md` §1 (20 تطبيقاً) و`tests/base.py`.

**ينتج:**

```python
class Direction: OUTGOING="outgoing"; INCOMING="incoming"
class Kind: READY="ready"; REPORT="report"; INCOMING="incoming"          # المرحلتان 3 و5 تضيفان start, general, end
class Status: DRAFT, PENDING, APPROVED, ISSUED, CANCELLED                # صادر
              REGISTERED, CLOSED                                         # وارد؛ المرحلة 4 تضيف referred
class Issuer(IntegerChoices): DIRECTOR=1, DEPUTY=2, FINANCIAL=3, CONTROL=4, SETTLEMENTS=5, IT=6
ISSUER_DIVISION: dict[int, Division]                                     # 3–6 بترتيب Division
class PartyType: INTERNAL="internal", EXTERNAL="external", SHRINE="abbas_shrine", CENTRAL_BANK="central_bank"
class Classification: PUBLIC="public", RESTRICTED="restricted", SECRET="secret", TOP_SECRET="top_secret"
class Circulation: PUBLIC="public", INTERNAL="internal", LIMITED="limited_distribution"
class FileRole: ORIGINAL="original", ATTACHMENT="attachment", SIGNED="signed"
```

`Entry` (مفتاح UUID، والمفاتيح الأجنبية `PROTECT`):

| المجموعة | الحقول |
|---|---|
| السجل | `direction`، `kind`، `status`، `year` و`number` (فارغان حتى المنح)، `dated_on` |
| الصادر | `issuer`، `addressee`، `subject`، `signatory`، `signatory_name`، `signatory_title` |
| الدورة | `created_by`، `submitted_by/at`، `review_requested_from`، `reviewed_by/at`، `review_fingerprint`، `return_reason`، `approved_by/at`، `cancelled_by/at/reason` |
| الوارد | `party_type`، `party_entity`، `party_name`، `party_unit`، `their_number`، `their_date`، `received_on`، `received_via`، `notes`، `no_file_reason`، `closed_by/at`، `close_reason` |
| الربط والتصنيف | `engagement`، `report`، `classification`، `circulation_scope`، `reopened_at` |
| عام | `is_deleted`، `created_at`، `updated_at` |

الخصائص: `Entry.reference -> str` (`4/1/40` أو `18/2026` أو `""`)، و`Entry.safe_name -> str` (`4-1-40-2026`).
القيود: فريد (`year`, `direction`, `number`)؛ وفريد مشروط على `report` حين `kind="report"` (فيبقى للتقرير أن يرتبط بكتاب انتهائه وبكتب عامة)؛ والرقم والسنة و`dated_on` معاً أو لا شيء؛ والحالة ضمن حالات اتجاهها؛ وكل حالة عدا `draft` و`pending` توجب رقماً، وهاتان توجبان خلوّه.
`EntryParticipant(entry, user)` فريد. `EntryFile(entry, role, file, original_filename, content_type, size_bytes, sha256, match_attested, report_version, uploaded_by, uploaded_at)`، وأصل فعّال واحد للصادر الجاهز. `FileWithdrawal(file واحد لواحد, by, at, reason)`. `RegisterCounter(year, direction, last_number, opening_number, opened_by, opened_at)` فريد (`year`, `direction`).
الحماية في النموذج: `delete()` يُرفض على القيد والملف والسحب ومجموعاتها، و`EntryFile` و`FileWithdrawal` إضافة فقط، وما أخذ رقماً يرفض `save()` تغيير رقمه وتاريخه ومحتوى صادره، والعودة به إلى `draft` أو `pending`. تضيف المهمة 11 مثلها في القاعدة.

```python
# numbering.py
def today() -> date                                                      # localdate بتوقيت بغداد
def opening_required(direction: str) -> bool
def set_opening_number(direction: str, value: int, *, actor, ip) -> RegisterCounter
def grant_number(direction: str, on: date) -> int                        # داخل معاملة، والقيد مقفل قبلها
# tests/base.py
def open_register() -> None                                              # يفتتح الاتجاهين عند 0
```

- [ ] **1. اختبارات فاشلة:**

  ```python
  # test_opening_39_gives_40 / test_opening_zero_gives_1 / test_negative_opening_refused
  # test_grant_without_opening_is_refused: ValidationError
  # test_opening_correctable_until_first_grant: 39←41 يعطي 42، وحدث "register_opening_set" فيه القيمتان، ثم يُرفض
  # test_directions_are_independent
  # test_opening_by_director_only: المعاون وغير محدد الصفة ← رفض
  # test_opening_refused_in_later_years
  # test_next_year_starts_at_1_without_opening: افتتاح 2026 ثم grant_number(…, date(2027,1,1)) == 1
  # test_year_starts_at_1_even_if_previous_year_had_no_grant
  # test_failed_transaction_does_not_consume_number
  # test_references: "4/1/40"، "18/2026"، "4-1-40-2026"
  # test_grant_outside_atomic_is_refused
  # test_models_refuse_delete_and_change_after_number
  # test_report_links: قيد تقرير، وكتاب انتهاء، وكتاب عام للتقرير نفسه ← مقبول؛ وقيد تقرير ثانٍ ← IntegrityError
  # test_registered_without_number_or_date_refused
  ```
- [ ] **2.** ← تفشل: لا وحدة باسم `apps.correspondence`.
- [ ] **3.** نفّذ. إنشاء صف العدّاد بـ`get_or_create` داخل نقطة حفظ ثم `select_for_update`. الافتتاح مطلوب في اتجاه ليس له أي صف `opening_number is not None` في أي سنة، والصفر افتتاح صالح. عدّاد السنوات اللاحقة يُنشأ آلياً بـ`last_number=0` و`opening_number=None`، ولا يقبل افتتاحاً. الافتتاح لمن صفته «مدير القسم» وحده (§4). «لم يُمنح رقم» تعني `last_number == opening_number` ولا قيد مرقّماً في الاتجاه والسنة، ويُفحص بعد القفل.
- [ ] **4.** ← نجاح، ثم `makemigrations --check --dry-run`.
- [ ] **5.** commit: «أضف نماذج سجل البريد وترقيمه السنوي».

### المهمة 4: نطاق القراءة و«سري للغاية»

**الملفات:** إنشاء `apps/correspondence/access.py` و`tests/test_correspondence_access.py`.

**ينتج:**

```python
def visible_entries(user) -> QuerySet[Entry]          # تستعمله كل شاشة ورابط وتنزيل وتنبيه وكشف
def linkable_engagements(user) -> QuerySet[Engagement]
def can_edit_record(user, entry) -> bool              # المُعدّ أو المُسجِّل، ثم المدير أو معاونه بعد الإغلاق
```

يعتمد على `register_scope(user)` من المهمة 2 وحده: `all` يرى الكل، و`division` نطاق الشعبة، و`member` نطاق العضوية (§10).

- [ ] **1. اختبارات فاشلة، جدولية:** لكل من (مدير، معاون، مسؤول شعبة المهمة، مسؤول شعبة أخرى، مدقق عضو، مدقق غير عضو، مُعدّ، مراجع مطلوب، موقّع بالرمز 4، `viewer`) مقابل قيد «سري» وقيد «سري للغاية» مرتبطين بمهمة:

  ```python
  # test_granted_refer_does_not_reveal_division_entries: مدقق مُنح .refer
  # test_secret_scope: يراه الكل عدا مسؤول الشعبة الأخرى والمدقق غير العضو وviewer
  # test_top_secret_scope: المدير والمعاون والمُعدّ والمراجع المطلوب والموقّع فقط
  # test_supervisor_sees_entries_prepared_by_division_members
  # test_deleted_drafts_are_hidden / test_no_duplicate_rows_for_multi_membership
  # test_linkable_engagements_follow_the_same_scope
  # test_report_entry_without_engagement_visible_to_preparer_and_division_head
  ```
- [ ] **2.** ← تفشل بـ`ImportError`.
- [ ] **3.** نفّذ بشروط `Q` واستعلام فرعي `Exists` للعضوية، بلا `distinct` على الجدول كله.
- [ ] **4.** ← نجاح. **5.** commit: «عرّف نطاق رؤية سجل البريد وتقييد «سري للغاية»».

### المهمة 5: الملفات

`security-and-hardening` إلزامية.

**الملفات:** إنشاء `apps/correspondence/files.py` و`tests/test_correspondence_files.py`. تعديل `apps/core/management/commands/verify_media_integrity.py` و`config/settings.py`. مسارات التنزيل والمعاينة والسحب في المهمة 6.

**ينتج:**

```python
def uploads_open() -> bool
def store_file(entry, uploaded, *, role, actor, ip, pan_attestation, match_attested=False, report_version=None) -> EntryFile
def active_files(entry, role=None) -> QuerySet[EntryFile]                # غير المسحوبة
def read_verified(entry_file) -> bytes                                   # FileIntegrityError عند الفقد أو الاختلاف
def withdraw(entry_file, reason, *, actor, ip) -> FileWithdrawal          # أولية: تستدعيها outgoing وincoming وحدهما
def discard_on_failure() -> ContextManager[list[str]]                    # يحيط بالمعاملة الخارجية
```

- `store_file` تضيف اسم كل ملف كتبته إلى قائمة السياق، فإن تراجعت المعاملة الخارجية حُذفت ملفاتها كلها وحدها. استدعاؤها خارج السياق مرفوض.
- المعاينة والتنزيل من البايتات التي طوبقت بصمتها: `preview_response(ContentFile(data), name, size)`. المكوّن القائم يقبله بلا تعديل، فلا يُقرأ الملف من القرص مرتين.
- الفحص بـ`validate_upload(None, uploaded, pan_attestation)`، ومعاملها الأول غير مستعمل.

إعداد `CORRESPONDENCE_UPLOADS_UNTIL` (تاريخ ISO من البيئة): بعده أو عند غيابه في الإنتاج يُرفض الرفع برسالة، وفي التطوير لا حد. هذا تنفيذ موعد مراجعة الاستثناء الانتقالي (§9).

- [ ] **1. اختبارات فاشلة:**

  ```python
  # test_rules_are_the_evidence_rules: نوع ممنوع، 50MB+1، توقيع خاطئ، رقم بطاقة، بلا إقرار ← رفض بلا صف ولا ملف
  # test_original_must_be_pdf / test_signed_accepts_pdf_and_images_only
  # test_audit_failure_leaves_no_row_and_no_file            (المعيار 17)
  # test_second_file_failure_removes_the_first / test_last_event_failure_removes_all / test_earlier_files_untouched
  # test_missing_or_altered_file_raises_file_integrity_error
  # test_withdraw_requires_reason_and_keeps_bytes: المسحوب للمدير ومعاونه وحدهما
  # test_uploads_stop_after_the_exception_date
  # test_verify_media_integrity_covers_register_files
  ```
- [ ] **2.** ← تفشل. **3.** نفّذ على `validate_upload` و`preview_response` القائمين، وحذف الملف اليتيم على نمط `workpapers/views.py:_discard_stored_file`. اسم التخزين `correspondence/<entry>/<uuid><ext>`.
- [ ] **4.** ← نجاح، مع `tests.test_verify_media_integrity`. **5.** commit: «أضف ملفات سجل البريد بقواعد الأدلة نفسها (B11)».

### المهمة 6: الوارد وشاشة السجل

**الملفات:** إنشاء `incoming.py`، `forms.py`، `views.py`، `urls.py`، قوالب القائمة والتفاصيل والوارد والافتتاح، و`tests/test_correspondence_incoming.py` و`tests/test_correspondence_views.py`. تعديل `config/urls.py` (`correspondence/`)، `apps/core/navigation.py`، `apps/core/trail.py`، `templates/components/_icons.html` و`design-system/icons.md` (أيقونة Lucide `mail`)، `apps/core/templatetags/ui.py` (`registered`)، `tests/ui/route_kinds.py`.

**ينتج:**

```python
def register_incoming(data: dict, uploads: list, *, actor, ip, pan_attestation) -> Entry
def update_incoming(entry_id, data: dict, *, actor, ip) -> Entry
def close_incoming(entry_id, reason: str, *, actor, ip) -> Entry          # السبب إلزامي؛ «للحفظ والعلم» خيار جاهز
def reopen(entry_id, reason: str, *, actor, ip) -> Entry
def reclassify(entry_id, classification, circulation_scope, *, actor, ip) -> Entry
def link_engagement(entry_id, engagement_id | None, *, actor, ip) -> Entry
def add_file(entry_id, upload, *, actor, ip, pan_attestation) -> EntryFile  # ومنه نسخة مقنَّعة لاحقة
def withdraw_file(file_id, reason, *, actor, ip, no_file_reason="") -> FileWithdrawal
def possible_duplicates(user, data) -> QuerySet[Entry]                    # ضمن visible_entries(user)
```

الأسماء: `entry_list`، `entry_detail`، `incoming_create`، `incoming_edit`، `incoming_close`، `entry_reopen`، `entry_reclassify`، `entry_link`، `opening`، `file_upload`، `file_download`، `file_preview`، `file_withdraw`.

- [ ] **1. اختبارات فاشلة:**

  ```python
  # test_register_gives_number_and_event: opening 17 ← "18/2026"
  # test_withdrawing_last_file_requires_no_file_reason
  # test_file_or_reason_is_required / test_future_received_date_refused
  # test_party_rules: داخلي يوجب كياناً، خارجي يوجب نصاً، والأخيرتان يُملأ اسمهما
  # test_edit_by_registrar_until_closed_then_by_head_only / test_number_never_changes
  # test_close_requires_reason_and_refer_permission / test_reopen_by_head_only
  # test_raise_classification_by_registrar / test_lowering_by_head_only
  # test_link_only_to_engagement_in_scope: معرّف خارج النطاق في POST ← رفض
  # test_relink_or_unlink_by_head_only
  # test_duplicate_warning_does_not_reveal_invisible_entry
  # test_search_accepts_full_reference_and_arabic_digits: "٤/١/٤٠" و"18/2026" و"18"
  # test_list_filters: النوع، الحالة، الفترة، نوع الجهة، المُصدِر، بانتظار النسخة الموقّعة
  # test_opening_page_shown_to_director_until_first_number
  # test_out_of_scope_download_and_preview_are_404 / test_view_and_download_are_audited   (المعيار 6)
  # test_preview_and_download_serve_the_verified_bytes
  # test_missing_or_altered_file_shows_message: حدث "correspondence_file_integrity_failed" وعودة إلى القيد
  # test_ar_and_en_routes / test_out_of_scope_is_404_and_absent_from_list_and_count
  # test_subject_with_card_number_is_refused
  ```
- [ ] **2.** ← تفشل. **3.** نفّذ. القائمة على `layouts/list.html` والتفاصيل على `layouts/detail.html` والنماذج بـ`render_editor`/`saved`. عنصر القائمة في «العمليات» بصلاحية `correspondence.view`. تظهر «لم يُفحص» مع كل ملف، وشريط تنبيه للمدير ومعاونه قبل انتهاء موعد الرفع بثلاثين يوماً. ترتيب `register_incoming`: قفل المهمة إن وُجدت، ثم `grant_number`، ثم إنشاء القيد، ثم الملفات وأحداثها.
- [ ] **4.** ← نجاح، مع `tests.ui` كاملة و`tests.test_icons tests.test_design_system tests.test_design_source`.
- [ ] **5.** commit: «أضف تسجيل الوارد وشاشة سجل البريد».

### المهمة 7: دورة الصادر الجاهز

**الملفات:** إنشاء `apps/correspondence/outgoing.py` و`tests/test_correspondence_outgoing.py`.

**ينتج:**

```python
def create_ready(data: dict, upload, *, actor, ip, pan_attestation) -> Entry
def update_draft(entry_id, data: dict, *, actor, ip, upload=None, pan_attestation=False) -> Entry
def add_attachment(entry_id, upload, *, actor, ip, pan_attestation) -> EntryFile   # مسودة أو قيد الاعتماد
def delete_draft(entry_id, *, actor, ip) -> None
def submit(entry_id, *, actor, ip, reviewer=None) -> Entry
def review(entry_id, *, actor, ip) -> Entry
def return_to_draft(entry_id, reason, *, actor, ip) -> Entry
def approve(entry_id, *, actor, ip) -> Entry
def cancel(entry_id, reason, *, actor, ip) -> Entry
def attach_signed(entry_id, upload, *, actor, ip, pan_attestation, match_attested, report_version_id=None) -> EntryFile
def awaiting_signed_copy(entry) -> bool
def withdraw_file(file_id, reason, *, actor, ip) -> FileWithdrawal
def content_fingerprint(entry) -> str
def signatories(issuer: int) -> QuerySet[User]
def eligible_reviewers(entry) -> QuerySet[User]                           # معاون أو مسؤول شعبة، يملك review، ولم يشارك
def approval_problem(entry, user) -> str | None                           # نص مترجم، أو None إن جاز
```

قرارات §5.2 كما ستُنفَّذ: المشاركة تُسجَّل عند كل تغيير محتوى. إن كان **المعتمد** مشاركاً وصفته «مدير» لزمت مراجعة صالحة من غيره؛ وإن كان «معاوناً» رُفض؛ وإن لم يشارك جاز. ومن صفته غير محددة لا يعتمد. وعند التقديم يُلزم اختيار مراجع إن كان المدير مشاركاً.

أهلية المراجع تُفحص عند اختياره وتُعاد عند تنفيذ المراجعة: المدير الآخر و`head` بلا صفة مرفوضان.

كل تغيير في محتوى مسودة أو كتاب قيد الاعتماد، **ومنه سحب ملف**، يمر بمسار واحد `_content_changed(entry, actor)`: يسجل المشارك، ويمسح المراجعة، ويعيده إلى مسودة.

**النسخة الموقّعة لتقرير** تحمل رقم نسخة التقرير التي طُبعت، من النموذج الذي فتحه المستخدم (`report_version_id` إلزامي لقيد التقرير). يُرفض المعرّف إن لم تكن النسخة لتقرير القيد نفسه أو كانت بعلامة مائية (`is_watermarked`). تُحفظ باسم نسختها ولو صدر تصحيح أثناء التوقيع، و`awaiting_signed_copy` لا تنتهي إلا بنسخة موقّعة فعّالة **للنسخة الأخيرة**.

- [ ] **1. اختبارات فاشلة:**

  ```python
  # test_approval_table: كل صفوف §5.2 + صفة غير محددة + مسؤول شعبة برمز شعبته (المعياران 5 و11)
  # test_approve_grants_number_and_today: "4/1/40"، وتجميد اسم الموقّع ومنصبه
  # test_reviewer_must_be_deputy_or_supervisor: مدير آخر، وhead بلا صفة، ومن تغيّرت صفته بعد الطلب ← رفض
  # test_change_after_review_invalidates: إلى، الموضوع، المُصدِر، الموقّع، مرفق، الملف (المعيار 13)
  # test_participants_survive_return_and_edit
  # test_stale_edit_after_approval_is_refused: الحالة تبقى approved والرقم كما هو
  # test_signatory_deactivated_or_retitled_blocks_approval_without_number
  # test_submit_without_available_signatory_is_refused
  # test_division_letter_signatory_is_division_supervisor
  # test_altered_file_blocks_approval
  # test_swapping_original_and_attachment_changes_fingerprint / test_withdrawing_attachment_invalidates_review
  # test_original_of_approved_and_last_signed_of_issued_cannot_be_withdrawn
  # test_signed_copy_issues_and_requires_attestation / test_newer_signed_copy_keeps_previous
  # test_cancelled_number_is_never_granted_again
  # test_cancel_keeps_number_requires_reason / test_issued_and_report_entries_cannot_be_cancelled
  # test_signed_upload_on_cancelled_is_refused
  # test_draft_delete_is_logical / test_approved_cannot_be_deleted
  # test_audit_failure_rolls_back_number_and_status                      (المعيار 17)
  ```
- [ ] **2.** ← تفشل. **3.** نفّذ. البصمة SHA-256 على JSON مرتّب المفاتيح من: `addressee`، `subject`، `issuer`، `signatory_id`، و`original` (بصمة واحدة)، و`attachments` (قائمة بصمات مستقلة مرتّبة)، من غير المسحوب. `approve`: قفل المهمة إن وُجدت، ثم القيد، ثم الفحوص، ثم `on = today()`، ثم `grant_number(OUTGOING, on)`.
- [ ] **4.** ← نجاح. **5.** commit: «أضف دورة اعتماد الصادر الجاهز وترقيمه (PRD 9.3)».

### المهمة 8: شاشات الصادر وتنبيهاته

**الملفات:** إنشاء `templates/correspondence/ready_form.html` و`tests/test_correspondence_outgoing_views.py`. تعديل `views.py`، `urls.py`، `entry_detail.html`، `apps/notifications/models.py`، `service.py`، وترحيل `notifications/0009`.

**ينتج:** المسارات `ready_create`، `ready_edit`، `draft_delete`، `submit`، `review`، `return`، `approve`، `cancel`، `signed_upload`. والحدثان `Event.CORRESPONDENCE_PENDING` و`Event.CORRESPONDENCE_DECIDED` (بلا بريد)، و`notify_correspondence_pending(entry, …)` و`notify_correspondence_decided(entry, …)`.

- [ ] **1. اختبارات فاشلة:** الإجراء الظاهر في الصفحة هو ما يقبله الخادم لكل دور وحالة؛ POST من غير المخوَّل يُرفض ولو أخفي الزر؛ المنتظِر يُنبَّه (المراجع المطلوب، أو من يعيد له `approval_problem` القيمة `None`)، والمُعدّ يُنبَّه عند الإعادة والاعتماد، ولا يُنبَّه المنفِّذ؛ التنبيه بلا موضوع؛ بعد الاعتماد يظهر العدد والتاريخ بوضوح لتدوينهما على الورق؛ رابط إلى قيد خارج النطاق يعيد 404؛ المسارات `ar` و`en`.
- [ ] **2.** ← تفشل. **3.** نفّذ، والاعتماد بمكوّن التأكيد القائم. **4.** ← نجاح مع `tests.test_notifications_workflow`.
- [ ] **5.** commit: «أضف شاشات الصادر الجاهز وتنبيهاته».

### المهمة 9: الأرشيف السنوي

**الملفات:** تعديل `models.py` (`EntryQuerySet`)، `views.py`، `entry_list.html`، `incoming.py`، `outgoing.py`. إنشاء `tests/test_correspondence_archive.py`.

**ينتج:** `EntryQuerySet.current(year)`، `.open_from_previous(year)`، `.archived(year)`، والخاصية `Entry.is_archived`، والدالة `rearchive(entry_id, *, actor, ip)`.

- `current(year)`: قيود السنة الجارية، **وكل مسودة أو كتاب قيد الاعتماد** أياً كان تاريخ إنشائه، لأن سنته فارغة حتى الاعتماد.
- المؤرشف: سنته أقل من الجارية، ومكتمل (وارد مغلق، أو صادر «ملغى»، أو «صادر» لا ينتظر نسخة موقّعة)، و`reopened_at` فارغ.
- إعادة الفتح تضبط `reopened_at` ولا تغيّر رقماً ولا نصاً. الوارد يعود «مسجّلاً». والصادر، ومنه الملغى، تبقى حالته ويُفتح للربط والتصنيف، ولرفع نسخة موقّعة إن كان «صادراً». الملغى لا يقبل نسخة موقّعة ولو أُعيد فتحه، فلا يعود نافذاً.
- يعود إلى الأرشيف بإغلاق الوارد، أو برفع نسخة موقّعة، أو بـ`rearchive`. و`rearchive` ترفض ما دامت `awaiting_signed_copy`.

- [ ] **1. اختبارات فاشلة** بتثبيت `django.utils.timezone.now`:

  ```python
  # test_year_boundary_baghdad: 2026-12-31 20:59Z يكمل تسلسل 2026، و21:00Z يأخذ 1 لسنة 2027، للاتجاهين (المعيار 22)
  # test_december_draft_is_listed_in_january_then_takes_new_year_number
  # test_received_in_december_registered_in_january_keeps_received_date
  # test_closed_goes_to_archive_open_stays_visible                       (المعيار 23)
  # test_archived_is_read_only: تعديل، رفع، سحب، ربط ← رفض
  # test_raising_classification_of_archived_is_allowed
  # test_reopen_requires_reason_and_head / test_reopened_returns_after_completion
  # test_reopened_cancelled_stays_cancelled_with_its_number / test_reopened_cancelled_refuses_signed_copy
  # test_corrected_report_cannot_be_rearchived_before_its_signed_copy   (يُضاف مع المهمة 10)
  # test_archive_scope_matches_visible_entries
  ```
- [ ] **2.** ← تفشل. **3.** نفّذ، كله محسوب من `today().year` بلا مهمة مجدولة. **4.** ← نجاح.
- [ ] **5.** commit: «أضف أرشيف السنوات إلى سجل البريد».

### المهمة 10: رقم التقرير من السجل

**الملفات:** إنشاء `apps/correspondence/services.py`، `apps/reports/migrations/0008_official_reference.py`، `tests/test_correspondence_reports.py`. تعديل `apps/reports/models.py`، `views.py` (`report_approve`، `_issue_with_version`، `report_correct`، اسم الملف 816)، `pdf.py` (`_context_from_snapshot`، 271)، `templates_pdf/reports/engagement_results_pdf.html:117`، `templates/reports/report_list.html:63`، `report_detail.html`، `apps/notifications/service.py:62,275`، `apps/core/views.py:126`، واختبارات التقارير التي تُصدر (تضيف `open_register()` في `setUp`).

الرمز يُجمَّد في `report_approve` من صفة المعتمد لحظتها، ويُرفض الاعتماد إن كانت صفته غير محددة. ما اعتُمد قبل الترقية بلا رمز يُجمَّد رمزه عند أول إصدار من صفة معتمده الحالية، ويُرفض برسالة إن لم تُضبط (تعالجه خطوات يوم التشغيل في المهمة 12).

**ينتج:**

```python
# services.py — الواجهة الوحيدة لبقية الوحدات
def issue_report_entry(report, *, actor, ip) -> Entry                     # داخل معاملة الإصدار
def report_corrected(report, version, *, actor, ip) -> None               # لا أثر لتقرير بلا قيد
# PeriodicReport
official_reference: CharField(32, blank)   official_dated_on: DateField(null)   # يُكتبان مرة واحدة
approved_issuer: PositiveSmallIntegerField(null)                          # 1 أو 2، يُجمَّد عند الاعتماد
display_number: str                        # الرسمي، ثم القديم لما صدر قبل الميزة، وإلا الداخلي
has_internal_number: bool                  # للتسمية «رقم داخلي»
```

- [ ] **1. اختبارات فاشلة:**

  ```python
  # test_issue_takes_next_outgoing_number: قيد report حالته approved، إلى المدير المفوض، و"4/1/40" في الملف
  # test_deputy_approval_gives_4_2 / test_unset_title_blocks_report_approval
  # test_title_change_or_deactivation_between_approval_and_issue_keeps_issuer
  # test_report_approved_before_upgrade_uses_current_title_or_is_refused
  # test_missing_opening_blocks_issue / test_pdf_failure_consumes_no_number
  # test_correction_keeps_reference_and_awaits_new_signed_copy: النسخة الموقّعة الأولى باقية وموسومة بنسختها
  # test_signed_copy_of_v1_uploaded_after_v2_does_not_complete_v2
  # test_version_of_another_report_or_watermarked_is_refused: ولا ينتهي الانتظار
  # test_correction_of_archived_report_returns_it_to_open
  # test_reference_is_write_once
  # test_legacy_issued_report_keeps_number_without_entry_even_when_corrected
  # test_frozen_snapshot_hash_is_unchanged_by_the_number
  # test_number_everywhere: القائمة، التفاصيل، البحث، التنبيه، والملفان 4-1-40-2026.pdf للأصل و4-1-40-2026-v2.pdf للتصحيح
  # test_unissued_report_labelled_internal / test_management_pack_takes_no_number
  ```
- [ ] **2.** ← تفشل. **3.** نفّذ: قفل المهمة ثم التقرير، ثم `issue_report_entry` قبل توليد PDF، ويُمرَّر الرقم خارج اللقطة كما يُمرَّر `version_no`.
- [ ] **4.** ← نجاح، ثم `python manage.py test tests -p "test_*report*.py"`.
- [ ] **5.** commit: «امنح التقرير رقمه من سجل الصادر عند الإصدار (س4.4، D5)».

### المهمة 11: الحماية في القاعدة والتزامن والاحتفاظ

**الملفات:** إنشاء `apps/correspondence/migrations/0002_immutability_triggers.py`، `apps/reports/migrations/0009_official_reference_trigger.py`، `tests/test_correspondence_postgres.py`، `tests/test_correspondence_retention.py`.

المحفِّزات على نمط `reports/0007`، وشرطها **وجود الرقم في الصف القديم لا حالته**: لا يُحذف، ولا يتغير رقمه وسنته واتجاهه وتاريخه، ولا يعود إلى `draft` أو `pending`، ولا يتغير محتوى الصادر وموقّعه. و`EntryFile` و`FileWithdrawal` بلا `UPDATE` ولا `DELETE`. و`official_reference` و`official_dated_on` و`approved_issuer` لا تتغير بعد كتابتها.

`TRUNCATE` يُمنع بسحب الصلاحية من دور التطبيق (`POSTGRES_APP_USER`) على نمط `auditlog/0007`، لا بمحفِّز، لأن اختبارات `TransactionTestCase` تفرّغ الجداول به.

- [ ] **1. اختبارات فاشلة على PostgreSQL** (`skipUnless(connection.vendor == "postgresql")`، على نمط `tests/test_advance_concurrency.py`):

  ```python
  # test_raw_sql_cannot_change_or_delete: لكل ما سبق ← DatabaseError؛ وتغيير التصنيف والحالة الأمامية مسموح
  # test_status_back_then_content_is_refused_at_the_first_step
  # test_app_role_cannot_truncate: بدور مقيّد
  # test_multi_file_registration_against_other_registration: بـrecord الحقيقية وبلا جمود
  # test_two_letters_get_consecutive_numbers / test_same_letter_twice_gets_one_number   (المعياران 2 و12)
  # test_letter_and_report_issue_together: رقمان متتاليان بلا جمود
  # test_first_two_entries_of_the_year / test_opening_correction_against_first_grant
  ```

  والاحتفاظ على أي قاعدة: `test_engagement_destruction_keeps_register_files`، و`test_entry_of_destroyed_or_deleted_engagement_still_opens`.
- [ ] **2.** ← تفشل. **3.** نفّذ. **4.** ← نجاح على PostgreSQL وعلى SQLite (تُتخطى الخاصة).
- [ ] **5.** commit: «احمِ قيود السجل المعتمدة بمحفِّزات واختبر التزامن».

### المهمة 12: الوثائق والتسليم

- [ ] **1.** PRD، وسجل تعديلاتها: 4.1 (الوحدة)، 3.2 (توضيح)، س4.4 وD5 وكل تكرار لهما، 9.2 (الصفوف الست)، 9.3 (الاستثناء)، س11.1 (المسار الرابع والاستثناء وموعده)، D11. وصف في `docs/specs/README.md`.
- [ ] **2.** `docs/deployment.md` — **خطوات يوم التشغيل بترتيبها:** (أ) `seed_roles`؛ (ب) ضبط `CORRESPONDENCE_UPLOADS_UNTIL` على ستة أشهر من التشغيل؛ (ج) مدير التطبيق يضبط صفتَي المدير والمعاون؛ (د) **إيقاف منح الأرقام في السجل الورقي للاتجاهين**؛ (هـ) المدير يُدخل آخر رقمي الصادر والوارد بعد التحقق منهما على الورق؛ (و) مطابقة أول رقم يمنحه النظام مع المتوقع. ويُذكر أن اعتماد التقارير وإصدارها واعتماد الكتب متوقف حتى تتم (ج) و(هـ)، وأن التقارير «المعتمدة» غير الصادرة تُصدر قبل الترقية أو تُراجَع صفة معتمديها.
- [ ] **3.** الترجمة وتجميعها، ولقطة شاشة السجل في `design-system/screens/` بأمرها القائم.
- [ ] **4.** تشغيل فعلي على خادم محلي ومتصفح: تسجيل وارد بملف ومعاينته، وصادر جاهز حتى «صادر»، وإصدار تقرير، والأرشيف، بالفاتح والداكن والجوال و`/en/`.
- [ ] **5.** 0.27.0 وCHANGELOG، والحزمة كاملة على SQLite وعلى PostgreSQL، و`check --deploy` بإعدادات إنتاج، و`pip-audit`، وقائمة AGENTS §4 بنداً بنداً.
- [ ] **6.** commit: «وثّق سجل البريد وأصدر 0.27.0».

---

# المراحل 3–6 (تُفصَّل خطواتها عند بدئها)

### المرحلة 3 — الكتب والقوالب (0.29.0)

| # | المهمة | الواجهة والقرار | الإثبات |
|---|---|---|---|
| 13 | الورقة الرسمية وPDF الكتاب | صورة الورقة الفارغة من نموذج المالك إلى `apps/correspondence/letterhead/`. `render_letter_pdf(entry, *, draft: bool) -> bytes` بـ`apps.reports.pdf.html_to_pdf` نفسه، والصورة `data:` | صفحة ثانية بالورقة نفسها، والتوقيع لا ينفصل، و**مقارنة بصرية يقبلها المالك** |
| 14 | القوالب ونسخها | `LetterTemplate`، `TemplateVersion`؛ `fill(text, values) -> str` استبدال بقائمة مغلقة؛ `activate(version_id, …)` يرفض من عدّلها؛ زرع النصوص الأربعة من §7.2 بترحيل؛ صلاحية `.templates_manage` وصفها في PRD 9.2؛ معاينة النسخة شرط لتفعيلها ويبطلها أي تعديل؛ نسخة فعّالة واحدة لكل قالب؛ المؤرشفة تُستنسخ؛ المفعَّلة والمؤرشفة لا تُعدَّل ولا تُحذف، في النموذج وفي PostgreSQL | المعايير 3 و5، وحقل مجهول أو ناقص يُسمّى في الرفض، وتفعيل بلا معاينة ← رفض، ومنح `.templates_manage` لمسؤول شعبة أو مدقق لا يعمل |
| 15 | الكتاب المحرَّر | حقل `body` وحقل `template_version` يدخلان البصمة؛ `create_general(…)`؛ PDF مجمّد ببصمة عند الاعتماد؛ فحص أرقام البطاقات (B11) على الموضوع والنص بعد التعبئة عند الحفظ وعند الاعتماد | الاعتماد لا يغيّر كتاباً سابقاً، وفشل PDF لا يستهلك رقماً |
| 16 | مسودة البدء وتبويب «المراسلات» | `services.create_start_draft(engagement_id, *, actor, ip) -> Entry \| None` يُستدعى بعد نجاح معاملة البدء، والفشل يُسجَّل ويُحذَّر منه وله زر «إعادة المحاولة»؛ يُعاد فحص حالة المهمة تحت قفلها فلا يُنشأ كتاب بدء لمهمة ملغاة؛ قيد فريد لكتاب بدء فعّال واحد؛ `services.engagement_letters(user, engagement)` | المعايير 1 و4 و18 |
| 17 | إلغاء المهمة | `services.engagement_cancelled(engagement_id, …)`؛ غرض داخلي `purpose="cancellation"`؛ سبب الإلغاء لا يُنسخ؛ فشل حذف المسودة لا يُبقيها قابلة للاعتماد، لأن الاعتماد يفحص حالة المهمة، ولها زر إعادة محاولة | المعيار 10، وسباق الإلغاء مع إنشاء الكتاب واعتماده على PostgreSQL |
| 18 | قائمة النواقص والتسليم | `missing_letters(user) -> list[MissingLetter]` بنوعي بدء وإلغاء؛ `GapDismissal` بسبب؛ تاريخ تشغيل يحدد ما يدخلها؛ الحساب من الواقع لا من نطاق المستخدم | المعيار 20، والتسليم كالمهمة 12 |

### المرحلة 4 — متابعة الوارد (0.30.0)

| # | المهمة | الواجهة والقرار | الإثبات |
|---|---|---|---|
| 19 | الإحالة والمهلة | `Referral` (تاريخ الإحالات محفوظ)؛ `refer(entry_id, assignee, …, instructions, due_on)`؛ الحالة `referred`؛ تبويب «المحال إليّ»؛ مسؤول الشعبة إلى أعضاء شعبته فقط. تُعدَّل `can_edit_record` (ينتهي حق المُسجِّل بالإحالة) و`close_incoming` (يُغلق المُحال إليه ولو بلا `.refer`) و`visible_entries` و`reopen` (يعود «محالاً» إن كانت له إحالة قائمة) | المعيار 15، والمُسجِّل بعد الإحالة، وإغلاق مدقق مُحال إليه، وسقوط رؤية السابق مع بقاء أثره، وإعادة فتح ما أُحيل |
| 20 | الرد | `Entry.reply_to` و`closes_transaction` (الافتراضي نعم)؛ يُغلق الوارد عند «صادر»؛ يرث «سري للغاية»؛ المشار إليه لا يُلغى قبل ما يشير إليه | المعيار 7 |
| 21 | الربط بالتكليف | `services.commission_choices(user)` و`services.link_commission(engagement, entry_id, …)`؛ علاقة صريحة بين الوارد والكتب التي تحمل مرجعه؛ استبدال المرجع عند رفع التصنيف داخل المعاملة؛ حدث `engagement_created` يحفظ معرّف القيد لا نص المرجع، لأن الحدث لا يُنظَّف لاحقاً | المعايير 9 و14 و21 |
| 22 | التنبيهات والتسليم | `scan_correspondence_due(today)` ضمن `run_scan`؛ مفتاح الحدوث = معرّف الإحالة + المهلة | المعياران 7 و23 |

### المرحلة 5 — التقرير (5أ: المهمتان 23 و24 في 0.28.0؛ 5ب: المهام 25–27 في 0.31.0)

| # | المهمة | الواجهة والقرار | الإثبات |
|---|---|---|---|
| 23 | الفترة والاجتماع | حقول `covers_from/to` و`discussion_held_on` و`discussion_attendees`؛ الإلزام بحسب §12.3 | رفض التقديم والإصدار دونها |
| 24 | القالب المطابق | الشعار وخلفيته من نموذج المالك؛ `engagement_results_v2_pdf.html`؛ نسخة مستقلة للسنوي؛ `template_family` على التقرير يُثبَّت عند أول لقطة اعتماد أو إصدار، ويقرأ منه التصحيح؛ `schema` يصف شكل اللقطة ولا يختار القالب؛ ما اعتُمد أو صدر قبل المرحلة يُرحَّل إلى العائلة القديمة؛ PRD 4.8 | المعيار 8: **مقارنة بصرية يقبلها المالك** |
| 25 | اعتماد التصحيح | `ReportCorrection` (قُدِّم، اعتُمد أو رُفض) بلقطتها ومعتمدها؛ مقدِّم التصحيح لا يعتمده؛ الأصل سارٍ حتى الاعتماد؛ PRD 9.3 وس4.4 | المعيار 19 |
| 26 | كتاب الانتهاء | `services.create_end_draft(report_id, …)` عند إصدار أول تقرير أصلي للمهمة؛ كتاب انتهاء فعّال واحد لكل مهمة، وتنبيه عند إصدار تقرير أصلي ثانٍ؛ يُعاد فحص كتاب البدء عند التقديم والاعتماد؛ فراغ ظاهر يمنع التقديم إن غاب كتاب البدء؛ بند «انتهاء» في النواقص بـ`is_issued` | المعياران 1 و18 |
| 27 | الانتقال والتسليم | كل صف في §12.3 اختبار مستقل، ومنه تقرير صدر بين 2 و5 ثم صُحّح مرتين | المعيار 19 |

### المرحلة 6 — الكشف (0.32.0)

| # | المهمة | الواجهة والقرار | الإثبات |
|---|---|---|---|
| 28 | كشف السجل PDF | `render_register_pdf(user, *, direction, date_from, date_to) -> bytes` على `visible_entries` وحدها؛ لا يُحفظ ولا يُرقّم؛ حدث لكل توليد | المعياران 6 و9 |

## تغطية معايير القبول

| المرحلة | المعايير |
|---|---|
| 2 | 2، 5 (الاعتماد)، 6، 9 (السجل)، 11، 12 (عدا المهمة)، 13، 16، 17، 22، 23 (عدا التنبيه) |
| 3 | 1 (البدء)، 3، 4، 5 (القوالب)، 10، 12 (المهمة)، 18، 20 |
| 4 | 7، 9 (المُحال إليه)، 14، 15، 21، 23 (التنبيه) |
| 5 | 1 (الانتهاء)، 8، 18 (الانتهاء)، 19 |
| 6 | 6 و9 (الكشف) |
| كل مرحلة | 24 |

## قرارات اتخذتها الخطة وتقبل التصحيح

1. **اعتماد التقارير وإصدارها يتوقف يوم تشغيل المرحلة 2** حتى تُضبط صفتا المدير والمعاون ويُدخل آخر رقم صادر. البديل رقم قد يتكرر مع السجل الورقي.
2. **موعد مراجعة رفع الملفات قبل فحص الفيروسات** يُنفَّذ آلياً: تاريخ في إعدادات الخادم، يظهر تنبيه قبله بثلاثين يوماً، ويتوقف الرفع بعده ما لم يُجدَّد.
3. **مسؤول الشعبة يرى قيود السجل ضمن نطاقه، ومنها قيد التقرير،** ورؤية ملف التقرير تبقى بصلاحيات التقارير.
4. **المراجعة لمن طُلبت منه بالاسم،** لا لكل من يملك صلاحيتها.
5. **مراجعة كتاب المدير لا تُمنح لمدقق** ولو بطلب وصول، لأن §5.2 يحصرها في المعاون ومسؤول الشعبة. جملة §10 العامة عن الأهلية تُصحَّح بهذا مع المرحلة 2.
6. **القيد الملغى المؤرشف يُعاد فتحه لبياناته الإدارية فقط** (الربط والتصنيف)، ويبقى ملغى.
