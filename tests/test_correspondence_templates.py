"""قوالب الكتب ونسخها: التعبئة، والتعديل، والمعاينة، والتفعيل، والإهمال (docs/specs/correspondence.md §7 و§14)."""
import importlib
import re
import uuid
from pathlib import Path
from unittest import mock

from django.apps import apps as django_apps
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.http import Http404
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone, translation

from apps.accounts.models import Permission, User, UserPermission
from apps.auditlog.models import AuditEvent
from apps.correspondence import template_versions as versions
from apps.correspondence.letters import LetterPdfError
from apps.correspondence.models import MAX_BODY_LENGTH, LetterTemplate, TemplateEditor, TemplateKey, TemplateStatus, TemplateVersion
from apps.correspondence.templating import FIELDS, REQUIRED, SAMPLE_VALUES, available_fields, engagement_values, fill, problems
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.universe.models import AuditableEntity, EntityType
from tests.base import assert_rows_locked_before_first_event, make_user
from tests.test_correspondence_access import AccessTestCase
from tests.test_correspondence_files import TEST_CARD
from tests.test_correspondence_views import PageMixin

IP = "10.0.0.5"
SPEC = Path(__file__).resolve().parents[1] / "docs" / "specs" / "correspondence.md"
START, END = TemplateKey.START_SCHEDULED, TemplateKey.END_SCHEDULED
START_UNSCHEDULED, END_UNSCHEDULED = TemplateKey.START_UNSCHEDULED, TemplateKey.END_UNSCHEDULED
TEXTS = {"addressee": "{المخاطَب}", "subject": "تدقيق أعمال {صفة_الجهة}.", "body": "المهمة برقم ({رقم_المهمة})."}
PDF = b"%PDF-1.7 sample"
SEEN = ("edit_draft", "activate", "discard")
migration = importlib.import_module("apps.correspondence.migrations.0004_letter_templates")


def spec_section(number):
    text = SPEC.read_text(encoding="utf-8")
    return re.search(rf"^### {re.escape(number)} .*?(?=^##)", text, re.M | re.S)[0]


def spec_letter(title):
    """(إلى، الموضوع، النص) من اقتباس القالب في المواصفة، بلا التحية والخاتمة لأنهما من الورقة."""
    quoted = re.search(rf"^\*\*{title}\*\*.*?\n\n((?:> .*\n)+)", spec_section("7.2"), re.M)[1]
    lines = [line[2:] for line in quoted.splitlines()]
    assert (lines[2], lines[-1]) == ("تحية طيبة..", "مع التقدير..")
    return lines[0].removeprefix("إلى/ "), lines[1].removeprefix("م/ "), "\n".join(lines[3:-1])


class SeedTests(AccessTestCase):
    def seeded(self, key):
        version = TemplateVersion.objects.get(template__key=key)
        return version.addressee, version.subject, version.body

    def test_seeded_texts_match_the_spec(self):
        start, end = spec_letter("بدء — مجدولة"), spec_letter("انتهاء — مجدولة")
        self.assertEqual(self.seeded(START), start)
        self.assertEqual(self.seeded(END), end)
        commission = "استناداً إلى التكليف ذي المرجع ({مرجع_التكليف})، "
        for key, base, old, new in (
            (START_UNSCHEDULED, start, start[2].split("نود إعلامكم")[0], f"{commission}وإشارة إلى المهمة غير المجدولة برقم ({{رقم_المهمة}})، "),
            (END_UNSCHEDULED, end, end[2].split("وبالإشارة إلى كتابنا")[0], commission),
        ):
            with self.subTest(key=key):
                self.assertIn(new.rstrip(), spec_section("7.2"))
                self.assertEqual(self.seeded(key), (*base[:2], base[2].replace(old, new, 1)))

    def test_four_templates_with_one_active_version_and_no_person(self):
        self.assertCountEqual(LetterTemplate.objects.values_list("key", flat=True), TemplateKey.values)
        for version in TemplateVersion.objects.all():
            self.assertEqual((version.version_no, version.status), (1, TemplateStatus.ACTIVE))
            self.assertEqual((version.created_by, version.activated_by), (None, None))
            self.assertIsNotNone(version.activated_at)
            self.assertFalse(version.editors.exists())
            self.assertNotIn("الدخلي", version.body)

    def test_seeded_texts_are_valid(self):
        for version in TemplateVersion.objects.select_related("template"):
            with self.subTest(key=version.template.key):
                self.assertEqual(problems(version.template.key, versions.texts_of(version)), [])

    def test_reverse_is_refused_once_a_version_was_made(self):
        migration.refuse_if_used(django_apps, None)
        versions.start_draft(LetterTemplate.objects.get(key=START).pk, actor=self.director, ip=IP)
        with self.assertRaisesRegex(RuntimeError, "0004"):
            migration.refuse_if_used(django_apps, None)


class FieldTests(SimpleTestCase):
    def test_fields_and_required_ones_are_those_of_the_spec(self):
        section = spec_section("7.3")
        rows = " ".join(line.split("|")[1] for line in section.splitlines() if line.startswith("| {"))
        self.assertEqual(set(FIELDS), set(re.findall(r"\{([^}]+)\}", rows)))
        start, end = {"رقم_المهمة"}, set(re.findall(r"\{([^}]+)\}", section.split("الانتهاء ")[1].split("\n")[0]))
        self.assertEqual(REQUIRED, {START: start, START_UNSCHEDULED: start | {"مرجع_التكليف"}, END: end, END_UNSCHEDULED: end})
        self.assertEqual(len(end), 5)

    def test_every_field_has_a_sample_value(self):
        self.assertEqual(set(SAMPLE_VALUES), set(FIELDS))

    def test_fill_does_not_expand_values(self):
        values = {"اسم_الجهة": "{رقم_المهمة} <b>{{ 7|add:1 }}</b> \\1 2026", "رقم_المهمة": "2/4/26"}
        self.assertEqual(
            fill("{اسم_الجهة} — {رقم_المهمة}", values), "{رقم_المهمة} <b>{{ 7|add:1 }}</b> \\1 2026 — 2/4/26"
        )

    def test_fill_refuses_a_field_without_a_value(self):
        """كتاب رسمي فيه اسم حقل بدل قيمته أسوأ من كتاب لم يُنشأ."""
        with self.assertRaises(KeyError):
            fill("{عدد_التقرير}", {"رقم_المهمة": "2/4/26"})


class ProblemTests(SimpleTestCase):
    def assertProblem(self, expected, key=START, **texts):
        found = problems(key, {**TEXTS, **texts})
        self.assertEqual(len(found), 1, found)
        self.assertIn(expected, str(found[0]))

    def test_unknown_field_named_in_refusal(self):
        for body in ("{رقم_المهمة} {المدير}", "{رقم_المهمة} {المدير} {المدير}"):
            self.assertProblem("{المدير}", body=body)
        for name in ("", "رقم المهمة", "رقم_المهمة|upper"):
            with self.subTest(name=name):
                self.assertProblem(f"{{{name}}}", body=f"{{رقم_المهمة}} {{{name}}}")

    def test_brace_without_a_name_says_what_is_wrong(self):
        for text in ("{ ثم نص", "نص }", "{{رقم_المهمة}}"):
            with self.subTest(text=text):
                self.assertProblem("قوس بلا اسم حقل", body=f"{{رقم_المهمة}} {text}")
        for text in ("{}", "{ }"):
            with self.subTest(text=text):
                self.assertProblem("قوسان {} بلا اسم حقل", body=f"{{رقم_المهمة}} {text}")

    def test_unclosed_brace_refused(self):
        for broken in ("({اسم_الجهة)، ثم", "(اسم_الجهة})، ثم", "{اسم_الجهة\n}"):
            with self.subTest(text=broken):
                found = problems(START, {**TEXTS, "body": "{رقم_المهمة} " + broken})
                self.assertIn("اسم_الجهة", str(found[0]))
        self.assertProblem("المخاطَب", addressee="{المخاطَب")

    def test_required_field_missing_refused(self):
        self.assertProblem("{رقم_المهمة}", body="بلا رقم")
        self.assertProblem("{مرجع_التكليف}", key=START_UNSCHEDULED)
        for name in REQUIRED[END]:
            texts = {**TEXTS, "body": " ".join(f"{{{other}}}" for other in REQUIRED[END] if other != name)}
            with self.subTest(name=name):
                self.assertProblem(f"{{{name}}}", key=END, **texts)

    def test_required_field_counts_in_any_part(self):
        self.assertEqual(problems(START, {**TEXTS, "subject": "المهمة {رقم_المهمة}", "body": "نص"}), [])

    def test_field_without_a_source_refused(self):
        """مرجع التكليف لغير المجدولة وحدها، وسنة الخطة للمجدولة، وأعداد السجل لكتاب الانتهاء."""
        register = ("عدد_كتاب_البدء", "تاريخ_كتاب_البدء", "عدد_التقرير", "تاريخ_التقرير")
        for key, names in (
            (START, ("مرجع_التكليف", *register)),
            (START_UNSCHEDULED, ("سنة_الخطة", *register)),
            (END, ("مرجع_التكليف",)),
            (END_UNSCHEDULED, ("سنة_الخطة",)),
        ):
            self.assertEqual(set(FIELDS) - set(available_fields(key)), set(names))
            whole = " ".join(f"{{{name}}}" for name in REQUIRED[key])
            for name in names:
                with self.subTest(key=key, name=name):
                    self.assertProblem(f"{{{name}}}", key=key, body=f"{whole} {{{name}}}")


class EngagementValuesTests(AccessTestCase):
    def test_fill_values_for_each_entity_type(self):
        expected = {
            "department": ("السيد مدير جهة المحترم", "قسمكم", "قسمكم الموقر"),
            "branch": ("جهة المحترمون", "فرعكم", "فرعكم الموقر"),
            "office": ("جهة المحترمون", "مكتبكم", "مكتبكم الموقر"),
            "agent": ("جهة المحترمون", "جهتكم", "جهتكم الموقرة"),
            "issuance_center": ("جهة المحترمون", "مركزكم", "مركزكم الموقر"),
            "system_app": ("جهة المحترمون", "جهتكم", "جهتكم الموقرة"),
            "service_provider": ("جهة المحترمون", "جهتكم", "جهتكم الموقرة"),
        }
        self.assertEqual(set(expected), set(EntityType.values))
        for entity_type, words in expected.items():
            AuditableEntity.objects.filter(pk=self.entity.pk).update(entity_type=entity_type)
            engagement = type(self.engagement).objects.get(pk=self.engagement.pk)
            for language in ("ar", "en"):
                with self.subTest(entity_type=entity_type, language=language), translation.override(language):
                    values = engagement_values(engagement)
                    self.assertEqual((values["المخاطَب"], values["صفة_الجهة"], values["صفة_الجهة_الموقرة"]), words)

    def test_engagement_number_format(self):
        engagement = self.make_engagement(self.engagement.division, sequence=2, engagement_year=2026, quarter="q4")
        self.assertEqual(engagement.engagement_number, "2-4-2026")
        self.assertEqual(engagement_values(engagement)["رقم_المهمة"], "2/4/26")

    def test_values_cover_exactly_the_fields_of_the_start_letter(self):
        plan = AnnualPlan.objects.create(year=2025, title_ar="خطة")
        reference = MandatoryReference.objects.create(code="REF", name_ar="مرجع", name_en="Reference")
        item = PlanItem.objects.create(
            annual_plan=plan, sequence=1, quarter="q4", activity_name="نشاط", linked_entity=self.entity,
            audit_type="technical", audit_method="desk", mandatory_reference=reference,
        )
        scheduled = self.make_engagement(self.engagement.division, is_unscheduled=False, plan_item=item, commission_ref="")
        for key, engagement in ((START, scheduled), (START_UNSCHEDULED, self.engagement)):
            with self.subTest(key=key):
                values = engagement_values(engagement)
                self.assertEqual(set(values), set(available_fields(key)))
                self.assertEqual((values["اسم_الجهة"], values["عنوان_المهمة"]), ("جهة", "مهمة"))
                for text in versions.texts_of(TemplateVersion.objects.get(template__key=key)).values():
                    self.assertNotIn("{", fill(text, values))
        self.assertEqual(engagement_values(scheduled)["سنة_الخطة"], "2025")  # سنة الخطة لا سنة المهمة
        self.assertEqual(engagement_values(self.engagement)["مرجع_التكليف"], "تكليف")


class TemplateTestCase(AccessTestCase):
    def setUp(self):
        super().setUp()
        self.template = LetterTemplate.objects.get(key=START)
        self.active = self.template.versions.get()
        patcher = mock.patch.object(versions, "render_letter_pdf", return_value=PDF)
        self.render = patcher.start()
        self.addCleanup(patcher.stop)

    def fresh(self, version):
        return TemplateVersion.objects.get(pk=version.pk)

    def seen(self, version):
        return versions.content_fingerprint(self.fresh(version))

    def call(self, name, target, *args, actor=None, **kwargs):
        actor = User.objects.get(pk=(actor or self.director).pk)  # كما في كل طلب، فلا تبقى صلاحية مخبأة
        if name in SEEN:
            kwargs.setdefault("seen_fingerprint", self.seen(target))
        return getattr(versions, name)(target.pk, *args, actor=actor, ip=IP, **kwargs)

    def draft(self, actor=None):
        return self.call("start_draft", self.template, actor=actor)

    def edit(self, version, actor=None, **texts):
        return self.call("edit_draft", version, {**versions.texts_of(self.fresh(version)), **texts}, actor=actor)

    def activated(self, **texts):
        """نسخة كتبها المدير وفعّلها معاونه."""
        version = self.edit(self.draft(), **texts)
        self.call("preview", version)
        return self.call("activate", version, actor=self.deputy)

    def assertRefused(self, *args, **kwargs):
        before = list(TemplateVersion.objects.order_by("pk").values())
        events = AuditEvent.objects.count()
        with self.assertRaises(ValidationError) as caught:
            self.call(*args, **kwargs)
        self.assertEqual(list(TemplateVersion.objects.order_by("pk").values()), before)
        self.assertEqual(AuditEvent.objects.count(), events)
        return caught.exception


class DraftTests(TemplateTestCase):
    def test_draft_copies_the_active_version(self):
        draft = self.draft()
        self.assertEqual((draft.version_no, draft.status, draft.created_by), (2, TemplateStatus.DRAFT, self.director))
        self.assertEqual(versions.texts_of(draft), versions.texts_of(self.active))
        self.assertEqual((draft.previewed_at, draft.activated_by, draft.activated_at), (None, None, None))

    def test_archived_version_can_be_cloned(self):
        self.activated(subject="موضوع ثانٍ")
        draft = self.draft_from(self.active)
        self.assertEqual((draft.version_no, draft.subject), (3, self.active.subject))

    def draft_from(self, source, actor=None):
        return self.call("start_draft", self.template, source.pk, actor=actor)

    def test_source_is_an_activated_version_of_the_same_template(self):
        """نسخة أُهملت لم يعتمدها أحد: استنساخها يُسقط من كتبها من المنع فيفعّل نصه."""
        discarded = self.call("discard", self.edit(self.draft(), subject="موضوع"))
        other = TemplateVersion.objects.get(template__key=END)
        for source in (discarded, other):
            self.assertRefused("start_draft", self.template, source.pk)
        self.assertRefused("start_draft", self.template, uuid.uuid4())

    def test_one_draft_per_template(self):
        self.draft()
        self.assertRefused("start_draft", self.template)
        other = LetterTemplate.objects.get(key=END)
        self.assertEqual(self.call("start_draft", other).version_no, 2)

    def test_edit_saves_texts_and_the_editor_once(self):
        draft = self.draft(self.deputy)
        for subject in ("أول", "ثانٍ"):
            self.edit(draft, subject=subject)
        self.assertEqual(self.fresh(draft).subject, "ثانٍ")
        self.assertCountEqual(draft.editors.values_list("user", flat=True), [self.director.pk, self.deputy.pk])

    def test_edit_ignores_the_line_ends_of_the_browser(self):
        draft = self.draft()
        self.edit(draft, body=draft.body.replace("\n", "\r\n"))
        self.assertEqual(self.fresh(draft).body, draft.body)
        self.assertEqual(AuditEvent.objects.get(event_code="letter_template_edited").detail["fields"], [])

    def test_edit_refuses_bad_texts_and_names_the_field(self):
        draft = self.draft()
        for texts, field in (
            ({"subject": "  "}, "subject"),
            ({"addressee": ""}, "addressee"),
            ({"body": ""}, "body"),
            ({"addressee": "\u200b"}, "addressee"),
            ({"subject": "\u2060 \u200f"}, "subject"),
            ({"subject": "س" * 501}, "subject"),
            ({"body": "{رقم_المهمة}" + "س" * 10000}, "body"),
        ):
            with self.subTest(texts=field):
                error = self.assertRefused("edit_draft", draft, {**TEXTS, **texts})
                self.assertIn(field, error.message_dict)
        self.assertIn("{المدير}", " ".join(self.assertRefused("edit_draft", draft, {**TEXTS, "subject": "{المدير}"}).messages))

    def test_card_number_refused(self):
        draft = self.draft()
        for field in versions.TEXT_FIELDS:
            with self.subTest(field=field):
                error = self.assertRefused("edit_draft", draft, {**TEXTS, field: f"{{رقم_المهمة}} {TEST_CARD}"})
                self.assertIn(field, error.message_dict)

    def test_stale_page_changes_nothing(self):
        draft = self.draft()
        seen = self.seen(draft)
        self.edit(draft, subject="غيّره آخر")
        self.call("preview", draft)
        for name, args in (("edit_draft", [TEXTS]), ("activate", []), ("discard", [])):
            for fingerprint in (seen, ""):
                with self.subTest(name=name, fingerprint=fingerprint):
                    error = self.assertRefused(name, draft, *args, actor=self.deputy, seen_fingerprint=fingerprint)
                    self.assertEqual(error.code, versions.STALE)

    def test_discard_opens_a_new_draft(self):
        """كلاهما عدّل المسودة فلا يفعّلها أحد؛ تُهمل ويبدأ غيرها، ولا يحمل المنع إلى الجديدة."""
        both = self.edit(self.edit(self.draft(), subject="أول"), actor=self.deputy, subject="ثانٍ")
        self.call("preview", both)
        for actor in (self.director, self.deputy):
            self.assertRefused("activate", both, actor=actor)
        self.assertEqual(self.call("discard", both).status, TemplateStatus.DISCARDED)
        draft = self.draft(self.deputy)
        self.assertEqual((draft.version_no, draft.subject), (3, self.active.subject))
        self.call("preview", draft)
        self.assertEqual(self.call("activate", draft).status, TemplateStatus.ACTIVE)


class ActivationTests(TemplateTestCase):
    def test_editor_cannot_activate(self):
        draft = self.edit(self.draft(self.deputy), subject="موضوع")
        self.call("preview", draft)
        for actor in (self.director, self.deputy):
            with self.subTest(actor=actor.username):
                self.assertRefused("activate", draft, actor=actor)

    def test_message_says_who_is_needed(self):
        """مدير واحد لا ينفعه أن يهمل المسودة ويبدأ غيرها: يلزمه حساب آخر."""
        draft = self.draft()
        self.call("preview", draft)
        self.assertIn("فيفعّلها غيرك", self.assertRefused("activate", draft).messages[0])
        both = self.edit(draft, actor=self.deputy, subject="ثانٍ")
        self.call("preview", both)
        self.assertIn("أهملها وابدأ", self.assertRefused("activate", both).messages[0])
        for change in ({"is_active": False}, {"is_active": True, "is_deleted": True}):
            User.objects.filter(pk=self.deputy.pk).update(**change)
            with self.subTest(change):
                message = self.assertRefused("activate", both).messages[0]
                self.assertIn("حساب مدير آخر", message)
                self.assertNotIn("أهملها", message)

    def test_clone_counts_as_editing(self):
        draft = self.draft()
        self.call("preview", draft, actor=self.deputy)
        self.assertRefused("activate", draft)
        self.assertEqual(self.call("activate", draft, actor=self.deputy).activated_by, self.deputy)

    def test_activation_needs_a_preview(self):
        self.assertRefused("activate", self.draft(), actor=self.deputy)

    def test_any_edit_voids_preview(self):
        draft = self.draft()
        original = draft.subject
        for steps in (["نص آخر"], [original], ["نص آخر", original]):
            with self.subTest(steps=steps):
                self.call("preview", draft)
                self.assertIsNotNone(self.fresh(draft).previewed_at)
                for subject in steps:
                    self.edit(draft, subject=subject)
                self.assertIsNone(self.fresh(draft).previewed_at)
                self.assertRefused("activate", draft, actor=self.deputy)

    def test_activation_archives_previous(self):
        new = self.activated(subject="موضوع ثانٍ")
        self.assertEqual(self.fresh(self.active).status, TemplateStatus.ARCHIVED)
        self.assertEqual((new.status, new.activated_by), (TemplateStatus.ACTIVE, self.deputy))
        self.assertIsNotNone(new.activated_at)
        self.assertEqual(TemplateVersion.objects.filter(status=TemplateStatus.ACTIVE).count(), 4)

    def test_only_a_draft_changes(self):
        archived, active = self.active, self.activated()
        discarded = self.call("discard", self.draft())
        for version in (archived, active, discarded):
            for name, args in (("edit_draft", [TEXTS]), ("activate", []), ("discard", [])):
                with self.subTest(status=self.fresh(version).status, name=name):
                    self.assertRefused(name, version, *args, actor=self.deputy)

    def test_text_is_checked_again_at_activation(self):
        """نص حُفظ قبل أن يتغير ما يُقبل من الحقول لا يُفعَّل."""
        draft = self.draft()
        self.call("preview", draft)
        TemplateVersion.objects.filter(pk=draft.pk).update(body="بلا رقم المهمة")
        self.assertRefused("activate", draft, actor=self.deputy)


class PreviewTests(TemplateTestCase):
    def test_draft_preview_is_recorded_from_the_saved_text(self):
        draft = self.edit(self.draft(), subject="تدقيق {اسم_الجهة}")
        self.assertEqual(self.call("preview", draft, actor=self.deputy), PDF)
        self.assertIsNotNone(self.fresh(draft).previewed_at)
        (content,), options = self.render.call_args
        self.assertEqual(content.subject, f"تدقيق {SAMPLE_VALUES['اسم_الجهة']}")
        self.assertNotIn("{", content.addressee + content.subject + content.body)
        self.assertTrue(options["draft"])
        self.assertEqual((content.reference, content.dated_on), ("", None))

    def test_other_versions_are_previewed_without_changing(self):
        self.activated()
        for version in TemplateVersion.objects.filter(template=self.template):
            before = TemplateVersion.objects.filter(pk=version.pk).values().get()
            self.assertEqual(self.call("preview", version), PDF)
            self.assertEqual(TemplateVersion.objects.filter(pk=version.pk).values().get(), before)

    def test_failed_pdf_leaves_the_draft_unpreviewed(self):
        draft = self.draft()
        self.render.side_effect = LetterPdfError
        with self.assertRaises(LetterPdfError):
            self.call("preview", draft)
        self.assertIsNone(self.fresh(draft).previewed_at)
        self.assertFalse(AuditEvent.objects.filter(event_code="letter_template_previewed").exists())


class RealPreviewTests(AccessTestCase):
    def test_seeded_templates_render(self):
        for version in TemplateVersion.objects.all():
            with self.subTest(template=str(version.template)):
                self.assertTrue(versions.preview(version.pk, actor=self.director, ip=IP).startswith(b"%PDF"))


class ImmutabilityTests(TemplateTestCase):
    def frozen(self):
        archived, active = self.active, self.activated(subject="موضوع ثانٍ")
        return [self.fresh(version) for version in (archived, active, self.call("discard", self.draft()))]

    def test_active_and_archived_are_immutable(self):
        changes = {
            "addressee": "غيرها", "subject": "غيره", "body": "غيره", "version_no": 9, "previewed_at": timezone.now(),
            "activated_at": timezone.now(), "activated_by": self.signatory, "created_by": self.signatory,
            "template": LetterTemplate.objects.get(key=END), "status": TemplateStatus.DRAFT,
        }
        for version in self.frozen():
            for field, value in changes.items():
                with self.subTest(status=version.status, field=field):
                    changed = self.fresh(version)
                    setattr(changed, field, value)
                    with self.assertRaises(ValidationError):
                        changed.save()
                    with self.assertRaises(ValidationError):
                        TemplateVersion.objects.filter(pk=version.pk).update(**{field: value})
            for delete in (version.delete, TemplateVersion.objects.filter(pk=version.pk).delete):
                with self.subTest(status=version.status), self.assertRaises(ValidationError):
                    delete()

    def test_status_moves_only_from_active_to_archived(self):
        for version in self.frozen():
            for status in TemplateStatus.values:
                if status == version.status or (version.status, status) == ("active", "archived"):
                    continue
                with self.subTest(old=version.status, new=status), self.assertRaises(ValidationError):
                    changed = self.fresh(version)
                    changed.status = status
                    changed.save()

    def test_database_allows_one_active_and_one_draft(self):
        self.draft()
        for number, status in enumerate(("active", "draft"), 5):
            with self.subTest(status=status), self.assertRaises(IntegrityError), transaction.atomic():
                TemplateVersion.objects.create(template=self.template, version_no=number, status=status, **TEXTS)
        for status in ("archived", "discarded"):
            with self.subTest(status=status), self.assertRaises(IntegrityError), transaction.atomic():
                TemplateVersion.objects.create(template=self.template, version_no=1, status=status, **TEXTS)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TemplateEditor.objects.create(version=TemplateVersion.objects.get(status="draft"), user=self.director)


    def test_editors_are_append_only(self):
        """عليهم يقوم منع من عدّل النسخة من تفعيلها."""
        draft = self.draft()
        row = draft.editors.get()
        row.user = self.deputy
        for action in (
            row.save, row.delete, draft.editors.all().delete, TemplateEditor.objects.all().delete,
            lambda: draft.editors.update(user=self.deputy), lambda: TemplateEditor.objects.bulk_update([row], ["user"]),
        ):
            with self.assertRaises(ValidationError), transaction.atomic():
                action()
        self.assertEqual([editor.user for editor in draft.editors.all()], [self.director])


class AuditTests(TemplateTestCase):
    def actions(self):
        """(الحدث، الإجراء) لكل صف في جدول الأحداث، بترتيب يصلح تنفيذه."""
        self.kept = {}
        yield "letter_template_created", lambda: self.kept.setdefault("draft", self.draft())
        yield "letter_template_edited", lambda: self.edit(self.kept["draft"], subject="كلمة سرية في القالب")
        yield "letter_template_previewed", lambda: self.call("preview", self.kept["draft"])
        yield "letter_template_activated", lambda: self.call("activate", self.kept["draft"], actor=self.deputy)
        other = self.draft()
        yield "letter_template_discarded", lambda: self.call("discard", other)

    def state(self):
        return [list(model.objects.order_by("pk").values()) for model in (TemplateVersion, TemplateEditor, AuditEvent)]

    def test_every_action_is_recorded_without_text(self):
        for code, action in self.actions():
            action()
            event = AuditEvent.objects.filter(event_code=code).latest("created_at")
            with self.subTest(code=code):
                self.assertEqual((event.object_type, event.ip_address), ("TemplateVersion", IP))
                self.assertEqual(event.detail["template"], START)
                self.assertEqual(event.detail["version_no"], TemplateVersion.objects.get(pk=event.object_id).version_no)
                self.assertNotIn("كلمة سرية", str(event.detail))
        self.assertEqual(AuditEvent.objects.get(event_code="letter_template_edited").detail["fields"], ["subject"])
        self.assertEqual(AuditEvent.objects.get(event_code="letter_template_activated").detail["archived_version_no"], 1)

    def test_audit_failure_rolls_back_every_action(self):
        for code, action in self.actions():
            before = self.state()
            with self.subTest(code=code):
                with mock.patch.object(versions.auditlog, "record", side_effect=RuntimeError), self.assertRaises(RuntimeError):
                    action()
                self.assertEqual(self.state(), before)
            action()

    def test_audit_failure_rolls_back_activation(self):
        draft = self.draft()
        self.call("preview", draft)
        with mock.patch.object(versions.auditlog, "record", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.call("activate", draft, actor=self.deputy)
        self.assertEqual([self.fresh(v).status for v in (self.active, draft)], ["active", "draft"])

    def test_rows_are_locked_and_saved_before_the_event(self):
        for code, action in self.actions():
            with self.subTest(code=code), CaptureQueriesContext(connection) as captured:
                action()
            assert_rows_locked_before_first_event(self, captured)

    def test_pdf_is_rendered_before_the_event(self):
        draft, order = self.draft(), []
        real = versions.auditlog.record
        self.render.side_effect = lambda *a, **k: order.append("pdf") or PDF
        with mock.patch.object(versions.auditlog, "record", side_effect=lambda *a, **k: order.append("event") or real(*a, **k)):
            self.call("preview", draft)
        self.assertEqual(order, ["pdf", "event"])


class PermissionTests(PageMixin, TemplateTestCase):
    GET_ROUTES = ("template_detail", "template_edit", "template_preview")
    POST_ROUTES = ("template_clone", "template_edit", "template_activate", "template_discard")

    def outsiders(self):
        code = Permission.objects.get(code="correspondence.templates_manage")
        for user in self.users.values():
            if user in (self.director, self.deputy):
                continue
            UserPermission.objects.get_or_create(user=user, permission=code)
            yield User.objects.get(pk=user.pk)

    def test_personal_grant_does_not_work_for_supervisor_or_auditor(self):
        draft = self.draft()
        self.call("preview", draft)
        before = list(TemplateVersion.objects.order_by("pk").values())
        for user in self.outsiders():
            with self.subTest(user=user.username):
                self.assertEqual(self.get(user, "template_list").status_code, 403)
                for name in self.GET_ROUTES:
                    self.assertEqual(self.get(user, name, draft.pk).status_code, 403, name)
                for name in self.POST_ROUTES:
                    data = {**TEXTS, "seen_fingerprint": self.seen(draft)}
                    self.assertEqual(self.post(user, name, draft.pk, data=data).status_code, 403, name)
        self.assertEqual(list(TemplateVersion.objects.order_by("pk").values()), before)

    def test_services_check_the_permission_themselves(self):
        draft = self.draft()
        for user in self.outsiders():
            for name, args in (("start_draft", []), ("edit_draft", [TEXTS]), ("preview", []), ("activate", []), ("discard", [])):
                target = self.template if name == "start_draft" else draft
                with self.subTest(user=user.username, name=name), self.assertRaises(PermissionDenied):
                    self.call(name, target, *args, actor=user)

    def test_anonymous_is_sent_to_login(self):
        self.assertEqual(self.client.get(reverse("correspondence:template_list")).status_code, 302)
        self.assertEqual(self.client.post(reverse("correspondence:template_activate", args=[self.active.pk])).status_code, 302)

    def test_unknown_version_is_404(self):
        for name in self.GET_ROUTES:
            self.assertEqual(self.get(self.director, name, uuid.uuid4()).status_code, 404, name)
        for name in self.POST_ROUTES:
            self.assertEqual(self.post(self.director, name, uuid.uuid4()).status_code, 404, name)
        with self.assertRaises(Http404):
            versions.preview(uuid.uuid4(), actor=self.director, ip=IP)

    def test_state_changing_routes_refuse_get(self):
        for name in ("template_clone", "template_activate", "template_discard"):
            self.assertEqual(self.get(self.director, name, self.active.pk).status_code, 405, name)


class ScreenTests(PageMixin, TemplateTestCase):
    def page(self, user, name, *args, **extra):
        response = self.get(user, name, *args, **extra)
        self.assertEqual(response.status_code, 200)
        return response

    def told(self, response):
        return " ".join(str(message) for message in response.context["messages"])

    def test_register_links_to_templates_for_managers_only(self):
        url = reverse("correspondence:template_list")
        self.assertContains(self.page(self.director, "entry_list"), url)
        self.assertNotContains(self.page(self.preparer, "entry_list"), url)

    def test_list_shows_each_template_with_its_active_version_and_draft(self):
        draft = self.draft()
        response = self.page(self.director, "template_list")
        for template in LetterTemplate.objects.all():
            self.assertContains(response, template.get_key_display())
        for version in (*TemplateVersion.objects.filter(status="active"), draft):
            self.assertContains(response, reverse("correspondence:template_detail", args=[version.pk]))

    def test_list_query_count_is_constant(self):
        def count():
            with CaptureQueriesContext(connection) as captured:
                self.page(self.director, "template_list")
            return len(captured)

        count()
        before = count()
        self.activated()
        self.draft()
        self.assertEqual(count(), before)

    def test_line_breaks_count_as_the_browser_counts_them(self):
        """المتصفح يعدّ السطر الجديد حرفاً ويرسله حرفين."""
        draft = self.draft()
        body = TEXTS["body"] + "\nسطر" * 50
        body += "س" * (MAX_BODY_LENGTH - len(body))
        data = {**TEXTS, "body": body.replace("\n", "\r\n"), "seen_fingerprint": self.seen(draft)}
        self.assertEqual(self.post(self.director, "template_edit", draft.pk, data=data).status_code, 302)
        self.assertEqual(self.fresh(draft).body, body)

    def test_full_cycle_from_the_screens(self):
        response = self.post(self.director, "template_clone", self.active.pk)
        draft = TemplateVersion.objects.get(status="draft")
        self.assertRedirects(response, reverse("correspondence:template_detail", args=[draft.pk]), fetch_redirect_response=False)
        data = {**TEXTS, "seen_fingerprint": self.seen(draft)}
        self.assertEqual(self.post(self.director, "template_edit", draft.pk, data=data).status_code, 302)
        response = self.get(self.deputy, "template_preview", draft.pk)
        self.assertEqual((response.status_code, response["Content-Type"]), (200, "application/pdf"))
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(b"".join(response), PDF)
        response = self.post(self.deputy, "template_activate", draft.pk, data={"seen_fingerprint": self.seen(draft)}, follow=True)
        self.assertContains(response, "فُعّلت النسخة")
        self.assertEqual((self.fresh(draft).status, self.fresh(draft).body), ("active", TEXTS["body"]))

    def test_page_offers_exactly_what_the_services_accept(self):
        draft = self.draft()

        def offered(user, version):
            html = self.page(user, "template_detail", version.pk).content.decode()
            return {name for name in ("clone", "edit", "activate", "discard")
                    if reverse(f"correspondence:template_{name}", args=[version.pk]) in html}

        self.assertEqual(offered(self.deputy, draft), {"edit", "discard"})
        self.call("preview", draft)
        self.assertEqual(offered(self.deputy, draft), {"edit", "activate", "discard"})
        self.assertEqual(offered(self.director, draft), {"edit", "discard"})
        self.assertEqual(offered(self.director, self.active), set())  # للقالب مسودة قائمة
        self.call("activate", draft, actor=self.deputy)
        self.assertEqual(offered(self.director, draft), {"clone"})
        self.assertEqual(offered(self.director, self.active), {"clone"})
        self.assertEqual(offered(self.director, self.call("discard", self.draft())), set())

    def test_second_editor_is_warned(self):
        draft = self.draft()
        warning = "فلن يستطيع أي منكما تفعيلها"
        self.assertNotContains(self.page(self.director, "template_edit", draft.pk), warning)
        self.assertContains(self.page(self.deputy, "template_edit", draft.pk), warning)
        self.edit(draft, actor=self.deputy)
        self.assertContains(self.page(self.director, "template_detail", draft.pk), "أهملها وابدأ مسودة جديدة")

    def test_refused_edit_keeps_what_was_typed(self):
        draft = self.draft()
        data = {**TEXTS, "body": "نص كتبته بلا رقم", "seen_fingerprint": self.seen(draft)}
        response = self.post(self.director, "template_edit", draft.pk, data=data)
        self.assertContains(response, "نص كتبته بلا رقم")
        self.assertContains(response, "{رقم_المهمة}")
        self.assertEqual(self.fresh(draft).body, self.active.body)

    def test_stale_edit_shows_the_current_text_then_saves(self):
        draft = self.draft()
        data = {**TEXTS, "subject": "ما كتبه المدير", "seen_fingerprint": self.seen(draft)}
        self.edit(draft, actor=self.deputy, subject="ما حفظه المعاون")
        response = self.post(self.director, "template_edit", draft.pk, data=data)
        self.assertContains(response, "ما كتبه المدير")
        self.assertContains(response, "ما حفظه المعاون")
        data["seen_fingerprint"] = re.search(r'name="seen_fingerprint" value="(\w+)"', response.content.decode())[1]
        self.assertEqual(self.post(self.director, "template_edit", draft.pk, data=data).status_code, 302)
        self.assertEqual(self.fresh(draft).subject, "ما كتبه المدير")

    def test_stale_activation_returns_to_the_page_with_a_message(self):
        draft = self.draft()
        seen = self.seen(draft)
        self.edit(draft, subject="تغيّر")
        self.call("preview", draft)
        response = self.post(self.deputy, "template_activate", draft.pk, data={"seen_fingerprint": seen}, follow=True)
        self.assertIn("تغيّرت النسخة بعد فتح الصفحة", self.told(response))
        self.assertEqual(self.fresh(draft).status, "draft")

    def test_edit_page_of_a_version_that_is_no_draft_redirects(self):
        response = self.get(self.director, "template_edit", self.active.pk)
        self.assertRedirects(response, reverse("correspondence:template_detail", args=[self.active.pk]), fetch_redirect_response=False)

    def test_failed_preview_returns_with_a_message(self):
        self.render.side_effect = LetterPdfError
        response = self.get(self.director, "template_preview", self.active.pk, follow=True)
        self.assertRedirects(response, reverse("correspondence:template_detail", args=[self.active.pk]))
        self.assertIn("تعذر توليد ملف المعاينة", self.told(response))

    def test_text_is_escaped_and_never_run_as_a_template(self):
        draft = self.edit(self.draft(), body='{رقم_المهمة} <script>alert(1)</script> % 7')
        for name in ("template_detail", "template_edit"):
            response = self.page(self.director, name, draft.pk)
            self.assertNotContains(response, "<script>alert(1)")
            self.assertContains(response, "&lt;script&gt;alert(1)")

    def test_screens_in_english(self):
        draft = self.draft()
        client = self.as_user(self.director)
        for name, args in (("template_list", []), ("template_detail", [draft.pk]), ("template_edit", [draft.pk])):
            with translation.override("en"):
                url = reverse(f"correspondence:{name}", args=args)
            self.assertTrue(url.startswith("/en/"))
            html = client.get(url).content.decode()
            main = html[html.index('id="main"'):html.index("</main>")]
            for text in versions.texts_of(draft).values():  # نص القالب عربي دائماً
                for line in text.splitlines():
                    main = main.replace(line, "")
            main = re.sub(r"\{[^}]*\}", "", main)
            with self.subTest(page=name):
                self.assertNotRegex(main, r"[\u0621-\u064a]{2,}")
