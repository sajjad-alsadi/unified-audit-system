"""كل صف من جدول «التقارير القائمة عند تشغيل الميزة» (docs/specs/correspondence.md §12.3) من قاعدة إصدار سابق إلى إصداره أو تصحيحه.

تُرجع القاعدة إلى هجرات الإصدار السابق بأسمائها، وتُكتب بياناته بنماذجها التاريخية وحدها، ثم تُرقّى إلى الأخير ويُكمل المستخدمون
من الصفحات. ثلاثة حدود: قبل السجل (0.25.1)، وقبل المرحلة 5أ (0.27.0)، وقبل 5ب (0.30.0). الترقية مرة واحدة لكل حد،
وكل اختبار في معاملة تُرجَع. وعلى PostgreSQL تعمل محفِّزات كل إصدار أثناء الكتابة والترقية.
"""
import hashlib
import tempfile
import uuid
from io import StringIO
from unittest import mock

from django.apps import apps as current_apps
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User, UserSession
from apps.correspondence.entries import awaiting_signed_copy
from apps.correspondence.gaps import missing_letters
from apps.correspondence.models import Direction, Entry, EntryFile, GapDismissal, RegisterCounter
from apps.correspondence.numbering import set_opening_number
from apps.reports.models import PeriodicReport, ReportCorrection, ReportState
from apps.reports.pdf import snapshot_sha256
from tests.base import enable_mfa
from tests.test_correspondence_archive import DECEMBER
from tests.test_correspondence_outgoing import IP
from tests.test_correspondence_reports import ReportTestCase, fake_pdf, text_of
from tests.test_correspondence_views import PageMixin
from tests.test_report_period_meeting import FORM, MEETING_NEEDED, NEW, NO_MEETING, PERIOD_NEEDED, DetailsTestCase
from tests.test_report_preparers import PreparersTestCase
from tests.test_report_template_v2 import FORM_MARK, OLD_ANNUAL, OLD_SNAPSHOT, FormTestCase

# آخر هجرة في الإصدار لكل تطبيق تغيّر بعده؛ وما لم يُذكر لم يتغير منذ 0.25.1
BEFORE_REGISTER = [  # 0.25.1
    ("accounts", "0012_user_permission"),
    ("findings", "0009_rootcausecategory_finding_root_cause_category"),
    ("notifications", "0008_workflow_events"),
    ("reports", "0007_report_immutability_triggers"),
    ("correspondence", None),
]
BEFORE_FORM = [  # 0.27.0
    ("accounts", "0013_user_head_title"),
    ("findings", "0010_correct_unlikely_negligible"),
    ("notifications", "0009_correspondence_events"),
    ("reports", "0010_report_submitted_by"),
    ("correspondence", "0003_register_protection"),
]
BEFORE_CORRECTIONS = [  # 0.30.0
    ("accounts", "0013_user_head_title"),
    ("findings", "0010_correct_unlikely_negligible"),
    ("notifications", "0010_correspondence_deadline_events"),
    ("reports", "0014_report_template_family"),
    ("correspondence", "0009_commissions"),
]

FROZEN, LIVE = "عنوان عند الاعتماد", "عنوان بعد التعديل"
MEETING_ONLY = {name: FORM[name] for name in NO_MEETING}
TITLES = {"director": "مدير قسم الرقابة والتدقيق الداخلي", "deputy": "معاون مدير قسم الرقابة والتدقيق الداخلي"}
LEGACY_CONTENT = {**OLD_SNAPSHOT, "findings": [{**OLD_SNAPSHOT["findings"][0], "title": FROZEN}]}
# اعتُمد من الواجهة الإنكليزية قبل 0.31.0، فحُفظت قيمه بها
ANNUAL_CONTENT = {**OLD_ANNUAL, "next_year_plan": {**OLD_ANNUAL["next_year_plan"], "get_status_display": "Effective"}}
FORM_CONTENT = {
    "schema": 2,
    "app_version": "0.30.0",
    "header": {"company": "شركة تجريبية", "department": "قسم الرقابة والتدقيق الداخلي", "division": "شعبة تجريبية"},
    "footer": "تذييل",
    "engagement": {"number": "1-4-2026", "is_unscheduled": True, "title_ar": "مهمة", "client": "جهة", "scope": "نطاق"},
    "period": {"from": "2026-09-01", "to": "2026-09-30"},
    "texts": {"introduction": "مقدمة", "clarifications": "1- إيضاح"},
    "matrix": {"impacts": ["ضئيل"], "rows": [{"likelihood": "نادر", "cells": [{"severity": "low", "label": "منخفض"}]}]},
    "findings": [
        {"number": "1.1", "title": FROZEN, "type": "operating_deficiency", "type_label": "قصور", "severity": "high", "severity_label": "عالي",
         "statement": "الواقع", "effect": "أثر", "recommendation": "توصية"},
    ],
    "preparers": ["مُعِدّ عند الاعتماد"],
    "approver": {"name": "معتمد الأصل", "title": "مدير القسم"},
}


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


class Release:
    """بيانات تجريبية كما يتركها الإصدار السابق، بنماذجه التاريخية. لكل تقرير مهمته."""

    def __init__(self, targets):
        self.apps = MigrationExecutor(connection).loader.project_state([target for target in targets if target[1]]).apps
        self.has_register = self.has("correspondence")
        self.users, self.sequence = {}, 0

    def has(self, app, name=None, field=None):
        try:
            model = self.apps.get_model(app, name) if name else self.apps.get_app_config(app)
        except LookupError:
            return False
        return field is None or field in {column.name for column in model._meta.fields}

    def add(self, label, **fields):
        return self.apps.get_model(label).objects.create(**fields)

    def add_people(self):
        for username, role, extra in (
            ("director", "head", {"head_title": "director"}),
            ("deputy", "head", {"head_title": "deputy"}),
            ("division_head", "supervisor", {"division": "it_payment_systems"}),
            ("member_auditor", "auditor", {"division": "it_payment_systems"}),
            ("viewer", "viewer", {}),
        ):
            if not self.has("accounts", "User", "head_title"):
                extra.pop("head_title", None)
            role, _created = self.apps.get_model("accounts.Role").objects.get_or_create(code=role, defaults={"name_ar": role, "name_en": role})
            self.users[username] = self.add(
                "accounts.User", username=username, email=f"{username}@example.test", full_name=username, password="!", role=role, **extra
            )
        self.entity = self.add("universe.AuditableEntity", name_ar="جهة", entity_type="department")
        self.cause, _created = self.apps.get_model("findings.RootCauseCategory").objects.get_or_create(code="procedures")

    def add_engagement(self, status):
        self.sequence += 1
        director, auditor = self.users["director"], self.users["member_auditor"]
        engagement = self.add(
            "engagements.Engagement", engagement_year=2026, sequence=self.sequence, engagement_number=f"{self.sequence}-4-2026", quarter="q4",
            is_unscheduled=True, commission_ref="تكليف", division="it_payment_systems", title_ar="مهمة", linked_entity=self.entity,
            engagement_type="technical", audit_method="desk", lead_supervisor=director, status=status, started_at=DECEMBER,
        )
        self.add("engagements.EngagementMember", engagement=engagement, user=auditor, role_in_team="member")
        self.add(
            "findings.Finding", engagement=engagement, finding_number="F-001", title_ar=LIVE, finding_type="operating_deficiency",
            likelihood="likely", impact="high", severity="high", is_material=True, source="internal_audit", risk_category="concentration",
            cause="سبب", root_cause_category=self.cause, effect="أثر", statement="الواقع", recommendation_summary="توصية", status="approved",
            prepared_by=auditor, approved_by=self.users["division_head"], approved_at=DECEMBER,
        )
        return engagement

    def add_report(self, state, content=None, form=False, status="reporting", **fields):
        """تقرير في حالته، ومعه ما كان إصداره يكتبه له حتى تلك الحالة: قيده ورقمه، ونسخه بملفاتها، ونسخته الموقّعة."""
        annual = fields.get("report_type") == "annual_internal_audit"
        director, auditor = self.users["director"], self.users["member_auditor"]
        if state != "draft":
            fields |= {"submitted_by": auditor} if self.has("reports", "PeriodicReport", "submitted_by") else {}
        if state not in ("draft", "under_review"):
            fields |= {"reviewed_by": self.users["division_head"], "approved_by": director}
            if self.has_register:
                fields |= {"approved_at": DECEMBER, "approved_issuer": 1}
            if self.has("reports", "PeriodicReport", "template_family") and not annual:
                fields["template_family"] = "v2" if form else "legacy"
        if content:
            fields |= {"approved_content": content, "approved_content_sha256": snapshot_sha256(content)}
        released = state in ("issued", "corrected")
        report = self.add("reports.PeriodicReport", **{
            "report_type": "engagement_results", "engagement": None if annual else self.add_engagement(status), "period_year": 2026,
            "report_number": 70 + self.apps.get_model("reports.PeriodicReport").objects.count(),
            "state": "approved" if released else state, "created_by": auditor, **fields,
        })
        if annual:
            self.add(
                "reports.AnnualAuditOpinion", report=report, body="رأي", prepared_by=auditor, last_edited_by=auditor, approved_by=director,
                approved_at=DECEMBER,
            )
        if state != "draft" and self.has("reports", "ReportPreparer"):
            self.add("reports.ReportPreparer", report=report, user=auditor, position=1)
        if released:
            self.issue(report)
        if state == "corrected":
            self.add_version(report, 2)
            report.state = "corrected"
            report.save()
        return report.pk

    def issue(self, report):
        if self.has_register:
            number = self.take_number()
            report.official_reference, report.official_dated_on = f"4/1/{number}", DECEMBER.date()
        report.state, report.issued_at = "issued", DECEMBER
        report.save()
        version = self.add_version(report, 1)
        if self.has_register:
            director, body = self.users["director"], pdf_body()
            entry = self.add(
                "correspondence.Entry", direction="outgoing", kind="report", status="approved", year=2026, number=number, dated_on=DECEMBER.date(),
                issuer=1, subject="تقرير", addressee="السيد المدير المفوض", report=report, engagement=report.engagement,
                created_by=report.created_by, reviewed_by=report.reviewed_by, approved_by=director, approved_at=DECEMBER, signatory=director,
            )
            self.add(
                "correspondence.EntryFile", entry=entry, role="signed", file=ContentFile(body, name="signed.pdf"), original_filename="signed.pdf",
                size_bytes=len(body), sha256=hashlib.sha256(body).hexdigest(), match_attested=True, uploaded_by=director, report_version=version,
            )

    def take_number(self):
        """يُفتتح السجل عند 39 بأول رقم."""
        counters = self.apps.get_model("correspondence.RegisterCounter").objects
        for direction in ("outgoing", "incoming"):
            counters.get_or_create(year=2026, direction=direction, defaults={"opening_number": 39, "last_number": 39})
        counter = counters.get(direction="outgoing")
        counter.last_number += 1
        counter.save()
        return counter.last_number

    def add_version(self, report, number):
        body = pdf_body()
        return self.add(
            "reports.ReportVersion", report=report, version_no=number, file=ContentFile(body, name=f"v{number}.pdf"), is_watermarked=False,
            sha256=hashlib.sha256(body).hexdigest(), content_sha256="c" * 64, correction_reason="" if number == 1 else "تصويب سابق",
            created_by=self.users["director"],
        )


def plain(html):
    """بلا وسوم ولا محارف اتجاه، فيتصل الاسم بمنصبه في السطر التالي."""
    return text_of(html).translate(dict.fromkeys(map(ord, "\u2066\u2069\u200b")))


def pdf_body():
    return b"%PDF-1.4 " + uuid.uuid4().hex.encode()


# ما لا تغيّره ترقية: أعمدته كما كانت، وبايتات ملفاته
KEPT = ("reports.PeriodicReport", "reports.ReportVersion", "reports.AnnualAuditOpinion", "reports.ReportPreparer")
KEPT += ("correspondence.Entry", "correspondence.EntryFile", "correspondence.RegisterCounter")


def rows_of(apps, labels, fields=None):
    found = {}
    for label in labels:
        model = apps.get_model(label)
        names = fields[label] if fields else [field.attname for field in model._meta.concrete_fields]
        found[label] = {row["id"]: row for row in model.objects.values(*names)}
    return found


def file_bytes(rows):
    names = [row["file"] for table in rows.values() for row in table.values() if "file" in row]
    return {name: default_storage.open(name).read() for name in names}


class UpgradedRelease:
    """الصفوف نفسها عند كل حد؛ والصنف الفرعي يحدد هجراته وما يُكتب عندها."""

    before = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        clock = mock.patch("django.utils.timezone.now", return_value=DECEMBER)
        cls.clock = clock.start()
        cls.addClassCleanup(clock.stop)
        media = tempfile.TemporaryDirectory()
        cls.addClassCleanup(media.cleanup)
        cls.enterClassContext(override_settings(MEDIA_ROOT=media.name))
        cls.addClassCleanup(call_command, "flush", verbosity=0, interactive=False)
        cls.addClassCleanup(migrate)  # قبل التفريغ، ولو فشلت التهيئة
        migrate(cls.before)
        release = Release(cls.before)
        release.add_people()
        cls.reports = cls.add_reports(release)
        labels = [label for label in KEPT if release.has(*label.split("."))]
        cls.rows, cls.numbered = rows_of(release.apps, labels), release.has_register
        cls.files = file_bytes(cls.rows)
        migrate()
        cls.operate()

    @classmethod
    def operate(cls):
        """ما يفعله المشغّل بعد الترقية (docs/deployment.md)."""
        call_command("seed_roles", verbosity=0)
        for user in User.objects.all():
            enable_mfa(user)

    @classmethod
    def add_reports(cls, release):
        completed = {"status": "completed"}
        return {
            "draft": release.add_report("draft"),
            "under_review": release.add_report("under_review"),
            "approved_with_snapshot": release.add_report("approved", LEGACY_CONTENT),
            "approved_without_snapshot": release.add_report("approved"),
            "issued": release.add_report("issued", LEGACY_CONTENT),
            "corrected": release.add_report("corrected", LEGACY_CONTENT),
            "completed": release.add_report("issued", LEGACY_CONTENT, **completed),
            "annual": release.add_report("approved", ANNUAL_CONTENT, report_type="annual_internal_audit"),
            "annual_issued": release.add_report("issued", ANNUAL_CONTENT, report_type="annual_internal_audit"),
        }

    def _fixture_teardown(self):
        """البيانات لاختبارات الصنف كلها، وتُفرَّغ بعده."""

    def setUp(self):
        self.enterContext(transaction.atomic())
        self.addCleanup(transaction.set_rollback, True)
        self.rendered = []
        self.enterContext(mock.patch("apps.reports.pdf.html_to_pdf", side_effect=fake_pdf(self.rendered)))
        self.director, self.deputy, self.division_head, self.member_auditor = (
            User.objects.get(username=name) for name in ("director", "deputy", "division_head", "member_auditor")
        )

    def as_user(self, user):
        client = PageMixin.as_user(self, user)
        UserSession.objects.filter(user=user).update(last_seen_at=DECEMBER)  # قيمته الابتدائية من الساعة الحقيقية
        return client

    now, go, entry_of, version_of = ReportTestCase.now, ReportTestCase.go, ReportTestCase.entry_of, ReportTestCase.version_of
    post, submit = PreparersTestCase.post, PreparersTestCase.submit
    edit, form_page = DetailsTestCase.edit, DetailsTestCase.form_page
    assertForm, assertOld = FormTestCase.assertForm, FormTestCase.assertOld

    def report(self, name):
        return PeriodicReport.objects.get(pk=self.reports[name])

    def last_number(self):
        return RegisterCounter.objects.get(year=2026, direction="outgoing").last_number

    def assertRefused(self, name, report, actor, message):
        before = self.now(report).state
        self.assertContains(self.post(name, report, actor), message["ar"])
        self.assertEqual(self.now(report).state, before)

    def issue(self, report, assertTemplate):
        """يصدر برقم السجل التالي، ويُطبع الرقم بقالبه."""
        number = self.last_number() + 1
        self.post("report_issue", report, self.director)
        report = self.now(report)
        self.assertEqual((report.state, report.official_reference), (ReportState.ISSUED, f"4/1/{number}"))
        self.assertEqual((self.entry_of(report).number, self.last_number()), (number, number))
        assertTemplate(self.rendered[-1])
        self.assertIn(f"4/1/{number}", text_of(self.rendered[-1]))
        self.assertEqual(report.corrections.count(), 0)

    def correct_twice(self, report, assertTemplate, printed=()):
        """يقدّم أحدهما ويعتمد الآخر ثم العكس: نسختان بالمحتوى الحالي وباسم معتمد كل منهما، والرقم والقيد والنسخ السابقة كما كانت."""
        before = self.now(report)
        register = (Entry.objects.count(), EntryFile.objects.count(), self.last_number())
        kept = list(report.versions.order_by("version_no").values())
        for submitter, approver in ((self.director, self.deputy), (self.deputy, self.director)):
            with self.subTest(approver=approver.username):
                version_no = report.versions.count() + 1
                self.go("report_correct", report, submitter, reason="تصويب جدول")
                correction = report.corrections.get(status="pending")
                approve = reverse("reports:correction_approve", args=[correction.pk])
                self.as_user(submitter).post(approve)
                self.assertEqual(report.versions.count(), version_no - 1)  # لا يصدر قبل اعتماد غيره
                self.as_user(approver).post(approve)
                version = self.version_of(report, version_no)
                correction.refresh_from_db()
                self.assertEqual((correction.status, correction.version), ("approved", version))
                assertTemplate(self.rendered[-1])
                text = plain(self.rendered[-1])
                for words in (before.display_number, approver.username + TITLES[approver.username], *printed):
                    self.assertIn(words, text)
                if before.engagement_id:
                    self.assertIn(LIVE, text)
                after = self.now(report)
                self.assertEqual(after.state, ReportState.CORRECTED)
                self.assertEqual((after.official_reference, after.issued_at), (before.official_reference, before.issued_at))
                self.assertEqual((Entry.objects.count(), EntryFile.objects.count(), self.last_number()), register)
        self.assertEqual(list(report.versions.order_by("version_no").values())[: len(kept)], kept)

    def test_nothing_issued_changes(self):
        """الأعمدة السابقة كلها وبصماتها، وبايتات النسخ الصادرة والموقّعة، ولا طلب تصحيح لما صُحّح من قبل."""
        columns = {label: list(next(iter(rows.values()))) for label, rows in self.rows.items() if rows}
        after = rows_of(current_apps, columns, columns)
        for label in columns:
            with self.subTest(label):
                self.assertEqual({pk: after[label][pk] for pk in self.rows[label]}, self.rows[label])
        self.assertEqual({name: default_storage.open(name).read() for name in self.files}, self.files)
        self.assertGreaterEqual(len(self.files), 5)
        call_command("verify_media_integrity", stdout=StringIO())
        self.assertFalse(ReportCorrection.objects.exists())

    def test_draft(self):
        """فترته واجتماعه مطلوبان كأي تقرير جديد، وقالبه الجديد."""
        report = self.report("draft")
        self.assertRefused("report_submit_review", report, self.member_auditor, PERIOD_NEEDED)
        self.edit(report, self.member_auditor, {**FORM, **{name: "" for name in NO_MEETING}})
        self.submit(report)
        self.post("report_review", report, self.division_head)
        self.assertRefused("report_approve", report, self.director, MEETING_NEEDED)
        self.edit(report, self.member_auditor, FORM)
        self.post("report_approve", report, self.director)  # الاجتماع خارج المحتوى المراجَع، فلا تُعاد مراجعته
        self.issue(report, self.assertForm)

    def test_under_review(self):
        """يكملهما المراجع أو المُعدّ، وتُعاد مراجعته لأن الفترة من المحتوى المراجَع؛ والمطبوع مُعدّه منشئه."""
        for actor in (self.division_head, self.member_auditor):
            with self.subTest(actor=actor.username):
                report, point = self.report("under_review"), transaction.savepoint()
                self.assertEqual(list(report.preparers.values_list("user", "position")), [(self.member_auditor.pk, 1)])
                self.assertRefused("report_approve", report, self.director, PERIOD_NEEDED)
                self.edit(report, actor, {**FORM, **{name: "" for name in NO_MEETING}})
                self.post("report_review", report, self.division_head)
                self.assertRefused("report_approve", report, self.director, MEETING_NEEDED)
                self.edit(report, actor, FORM)
                self.post("report_approve", report, self.director)
                self.issue(report, self.assertForm)
                self.assertIn("2026/09/01", self.rendered[-1])
                self.assertIn(">\u2066member_auditor\u2069<", self.rendered[-1])
                transaction.savepoint_rollback(point)

    def issue_approved(self, name):
        """لا يُطلب منه إلا الاجتماع، وقالبه القديم."""
        report = self.report(name)
        self.assertRefused("report_issue", report, self.director, MEETING_NEEDED)
        self.assertNotContains(self.form_page(report, self.director), 'name="covers_from"')
        self.edit(report, self.director, MEETING_ONLY)
        self.issue(report, self.assertOld)
        self.assertIsNone(self.now(report).covers_from)
        return report

    def test_approved_with_snapshot(self):
        """يُطبع ما اعتُمد لا ما عُدّل بعده، ثم يُصحَّح."""
        report = self.issue_approved("approved_with_snapshot")
        self.assertIn(FROZEN, self.rendered[-1])
        self.assertNotIn(LIVE, self.rendered[-1])
        self.assertEqual(self.version_of(report, 1).content_sha256, report.approved_content_sha256)
        self.correct_twice(report, self.assertOld)

    def test_approved_without_snapshot(self):
        self.issue_approved("approved_without_snapshot")
        self.assertIn(LIVE, self.rendered[-1])

    def test_issued_or_corrected(self):
        """بلا فترة ولا اجتماع، وبرقمه: من السجل، أو القديم لما صدر قبله بلا قيد."""
        for name in ("issued", "corrected"):
            with self.subTest(name):
                report = self.report(name)
                self.assertEqual(report.display_number.startswith("4/1/"), self.numbered)
                self.assertEqual(Entry.objects.filter(report=report).exists(), self.numbered)
                self.correct_twice(report, self.assertOld)
                report = self.now(report)
                self.assertEqual((report.covers_from, report.discussion_held_on), (None, None))
                self.assertEqual(Entry.objects.filter(report=report).exists(), self.numbered)
                if self.numbered:  # نسخته الموقّعة القديمة باقية، والتصحيح ينتظر نسخته
                    self.assertTrue(awaiting_signed_copy(self.entry_of(report)))

    def test_annual(self):
        """خارج نموذج نتائج التدقيق: لا فترة ولا اجتماع. ويصدر من لقطته، ولو حُفظت قيمها بالإنكليزية، ويُصحَّح بالقيم الحالية."""
        report = self.report("annual")
        self.assertEqual(report.template_family, "")
        self.issue(report, self.assertAnnual)
        self.assertIn("Effective", self.rendered[-1])
        self.correct_twice(report, self.assertAnnual)
        self.correct_twice(self.report("annual_issued"), self.assertAnnual)

    def assertAnnual(self, html):
        self.assertIn("التقرير السنوي للتدقيق الداخلي", html)
        self.assertNotIn(FORM_MARK, html)

    def test_end_letter_gaps(self):
        """المهام المنتهية قبل الترقية خارج قائمة كتب الانتهاء؛ والتي صدر تقريرها ولم تُنجَز تدخلها."""
        listed = {gap.engagement.pk for gap in missing_letters(self.director) if gap.kind == "end"}
        self.assertEqual(listed, {self.report(name).engagement_id for name in self.in_progress})
        self.assertEqual(
            list(GapDismissal.objects.filter(kind="end").values_list("engagement", "by")), [(self.report("completed").engagement_id, None)]
        )

    in_progress = ("issued", "corrected")


class BeforeRegisterTests(UpgradedRelease, TransactionTestCase):
    before = BEFORE_REGISTER

    @classmethod
    def operate(cls):
        super().operate()
        for username in TITLES:
            User.objects.filter(username=username).update(head_title=username)
        set_opening_number(Direction.OUTGOING, 39, actor=User.objects.get(username="director"), ip=IP)


class BeforeFormTests(UpgradedRelease, TransactionTestCase):
    """0.27.0: ومنه ما صدر من السجل بالقالب القديم قبل 0.28.0 ثم صُحّح مرتين (المعيار 19)."""

    before = BEFORE_FORM


class BeforeCorrectionsTests(UpgradedRelease, TransactionTestCase):
    before = BEFORE_CORRECTIONS
    in_progress = ("issued", "corrected", "form_issued", "form_corrected")

    @classmethod
    def add_reports(cls, release):
        complete = {"form": True, **NEW}
        return {
            **super().add_reports(release),
            "form_under_review": release.add_report("under_review", reviewed_by=release.users["division_head"], **NEW),
            "form_approved": release.add_report("approved", FORM_CONTENT, **complete),
            "form_issued": release.add_report("issued", FORM_CONTENT, **complete),
            "form_corrected": release.add_report("corrected", FORM_CONTENT, **complete),
        }

    def test_complete_reports_continue_with_the_new_form(self):
        """ما كُتبت فترته واجتماعه في 0.30.0 لا يُطلب منه شيء، وما اعتُمد منه يصدر من لقطته."""
        for name in ("form_under_review", "form_approved"):
            with self.subTest(name):
                report = self.report(name)
                if report.state == ReportState.UNDER_REVIEW:
                    self.post("report_approve", report, self.director)
                self.issue(report, self.assertForm)
                self.assertIn(LIVE if name == "form_under_review" else FROZEN, self.rendered[-1])

    def test_issued_with_the_new_form_is_corrected_with_it(self):
        """رقم النسخة بعد ما صُحّح قبل الترقية، ومن يعتمد التصحيح مكان معتمد الأصل؛ والمُعدّون والفترة كما اعتُمدا."""
        for name in ("form_approved", "form_issued", "form_corrected"):
            with self.subTest(name):
                report = self.report(name)
                if report.state == ReportState.APPROVED:
                    self.issue(report, self.assertForm)
                self.correct_twice(report, self.assertForm, ("مُعِدّ عند الاعتماد", "2026/09/01"))
                self.assertIn(f"نسخة مصحّحة {report.versions.count()}", plain(self.rendered[-1]))
                self.assertNotIn("معتمد الأصل", self.rendered[-1])
