import shutil
import tempfile
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.engagements.models import (
    Engagement,
    EngagementMember,
    EngagementStatus,
    WorkProgram,
    WorkProgramProcedure,
    next_sequence,
)
from apps.findings.models import (
    Finding,
    FollowupRound,
    FollowupRoundStatus,
    Impact,
    Likelihood,
    Recommendation,
    RiskCategory,
    Source,
    Status,
    RootCauseCategory,
)
from apps.findings.models import FindingType
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.responses.models import ManagementResponse, ResponseAttachment, Stance
from apps.retention.models import RetentionCategory
from apps.retention.service import add_years, build_candidates
from apps.reports.models import PeriodicReport, ReportType, ReportVersion
from apps.universe.models import AuditableEntity
from apps.workpapers.models import EvidenceFile, Workpaper

from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now

TEN_YEARS = timedelta(days=365 * 10)

_MEDIA_ROOT = tempfile.mkdtemp(prefix="retention-media-")


def _login(client, user):
    client.post(reverse("accounts:login"), {"username": user.username, "password": TEST_PASSWORD})
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


@override_settings(MEDIA_ROOT=_MEDIA_ROOT)
class RetentionSetup(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(shutil.rmtree, _MEDIA_ROOT, ignore_errors=True)
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.sysadmin = make_user("sysadmin1", "sysadmin")
        self.auditee = make_user("client1", "auditee")
        self.entity = AuditableEntity.objects.create(
            name_ar="قسم تقنية المعلومات", entity_type="department"
        )
        self.reference = MandatoryReference.objects.get(code="iso_27001")

    def make_engagement(self):
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=self.entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            planned_hours=120,
            created_by=self.head,
            updated_by=self.head,
        )
        return Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=item,
            division="financial_audit",
            title_ar="مهمة تدقيق حوكمة تقنية المعلومات",
            linked_entity=self.entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )

    def populate(self, engagement, with_response_chain=True):
        EngagementMember.objects.create(engagement=engagement, user=self.auditor)
        EngagementMember.objects.create(engagement=engagement, user=self.supervisor)
        program = WorkProgram.objects.create(engagement=engagement, created_by=self.supervisor)
        procedure = WorkProgramProcedure.objects.create(
            work_program=program, sequence=1, description="مراجعة مصفوفة الصلاحيات"
        )
        workpaper = Workpaper.objects.create(
            procedure=procedure,
            title_ar="ورقة عمل مراجعة الصلاحيات",
            prepared_by=self.auditor,
        )
        evidence = EvidenceFile.objects.create(
            workpaper=workpaper,
            file=SimpleUploadedFile("ev.pdf", b"%PDF-1.4 retention-test", "application/pdf"),
            original_filename="ev.pdf",
            content_type="application/pdf",
            size_bytes=22,
            sha256="a" * 64,
            pan_attestation=True,
            uploaded_by=self.auditor,
        )
        finding = Finding.objects.create(
            engagement=engagement,
            title_ar="غياب مصفوفة صلاحيات مُحدَّثة",
            finding_type=FindingType.DESIGN_DEFICIENCY,
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="لم تُحدَّث المصفوفة منذ عامين.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="وصول غير مُصرَّح به إلى الأنظمة الحساسة.",
            statement="لا توجد مصفوفة صلاحيات معتمدة ومُحدَّثة.",
            recommendation_summary="تحديث المصفوفة واعتمادها سنويًا.",
            prepared_by=self.auditor,
        )
        recommendation = Recommendation.objects.create(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يوصى بتحديث مصفوفة الصلاحيات واعتمادها سنويًا.",
        )
        response_obj = None
        attachment = None
        followup = None
        if with_response_chain:
            Finding.objects.filter(pk=finding.pk).update(status=Status.AWAITING_RESPONSE)
            finding.refresh_from_db()
            response_obj = ManagementResponse.objects.create(
                finding=finding,
                stance=Stance.OBJECT,
                objection_justification="لدينا مصفوفة مسبقة قيد الاعتماد.",
                response_deadline=timezone.now() + timedelta(days=7),
                submitted_by=self.auditee,
            )
            attachment = ResponseAttachment.objects.create(
                response=response_obj,
                file=SimpleUploadedFile("att.pdf", b"%PDF-1.4 attachment", "application/pdf"),
                original_name="att.pdf",
                content_type="application/pdf",
                size_bytes=19,
                uploaded_by=self.auditee,
            )
            followup = FollowupRound.objects.create(
                recommendation=recommendation,
                status=FollowupRoundStatus.IN_PROGRESS,
                created_by=self.head,
            )
        return {
            "workpaper": workpaper,
            "evidence": evidence,
            "finding": finding,
            "recommendation": recommendation,
            "response": response_obj,
            "attachment": attachment,
            "followup": followup,
        }

    def complete(self, engagement, closed_at):
        Engagement.objects.filter(pk=engagement.pk).update(
            status=EngagementStatus.COMPLETED,
            started_at=closed_at - timedelta(days=30),
            completed_at=closed_at,
        )
        engagement.refresh_from_db()

    def make_issued_report(self, engagement, issued_at):
        report = PeriodicReport.objects.create(
            report_type=ReportType.ENGAGEMENT_RESULTS,
            engagement=engagement,
            period_year=2026,
            report_number=1,
            created_by=self.head,
            issued_at=issued_at,
        )
        ReportVersion.objects.create(
            report=report,
            file=SimpleUploadedFile("report.pdf", b"%PDF-1.4 report", "application/pdf"),
            created_by=self.head,
        )
        return report


class RetentionCategorySeedTests(RetentionSetup):
    def test_five_categories_seeded_per_prd_8_5(self):
        by_code = {cat.code: cat for cat in RetentionCategory.objects.all()}
        self.assertEqual(
            set(by_code),
            {"audit_log", "findings_responses", "workpapers_evidence", "reports", "destruction_register"},
        )
        self.assertIsNone(by_code["audit_log"].retention_years)
        self.assertFalse(by_code["audit_log"].destruction_allowed)
        self.assertEqual(by_code["findings_responses"].retention_years, 10)
        self.assertEqual(by_code["findings_responses"].start_event, "engagement_closed")
        self.assertTrue(by_code["findings_responses"].destruction_allowed)
        self.assertEqual(by_code["workpapers_evidence"].retention_years, 10)
        self.assertEqual(by_code["workpapers_evidence"].start_event, "engagement_closed")
        self.assertTrue(by_code["workpapers_evidence"].destruction_allowed)
        self.assertEqual(by_code["reports"].retention_years, 10)
        self.assertEqual(by_code["reports"].start_event, "report_issued")
        self.assertFalse(by_code["reports"].destruction_allowed)
        self.assertIsNone(by_code["destruction_register"].retention_years)
        self.assertFalse(by_code["destruction_register"].destruction_allowed)


class RetentionPermissionTests(RetentionSetup):
    def test_head_supervisor_auditor_can_view(self):
        for user in (self.head, self.supervisor, self.auditor):
            with self.subTest(role=user.role.code):
                _login(self.client, user)
                response = self.client.get(reverse("retention:register"))
                self.assertEqual(response.status_code, 200)

    def test_other_roles_denied(self):
        for user in (self.viewer, self.sysadmin, self.auditee):
            with self.subTest(role=user.role.code):
                _login(self.client, user)
                response = self.client.get(reverse("retention:register"))
                self.assertEqual(response.status_code, 403)

    def test_anonymous_redirects_to_login(self):
        response = self.client.get(reverse("retention:register"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_page_renders_in_english(self):
        _login(self.client, self.head)
        response = self.client.get(reverse("retention:register"), HTTP_ACCEPT_LANGUAGE="en")
        self.assertEqual(response.status_code, 200)


class RetentionCandidateDiscoveryTests(RetentionSetup):
    def test_eligible_completed_engagement_yields_candidates(self):
        engagement = self.make_engagement()
        items = self.populate(engagement)
        closed_at = timezone.now() - TEN_YEARS - timedelta(days=30)
        self.complete(engagement, closed_at)
        data = build_candidates()
        codes = {row["category_code"] for row in data["candidates"]}
        self.assertLessEqual(codes, {"findings_responses", "workpapers_evidence"})
        self.assertIn("findings_responses", codes)
        self.assertIn("workpapers_evidence", codes)
        finding_rows = [r for r in data["candidates"] if r["object_id"] == str(items["finding"].pk)]
        self.assertEqual(len(finding_rows), 1)
        self.assertEqual(finding_rows[0]["engagement_number"], engagement.engagement_number)
        # سنوات تقويمية لا 3650 يوماً (م-28)
        expected_eligible = add_years(closed_at, 10)
        self.assertEqual(finding_rows[0]["eligible_at"], expected_eligible)

    def test_not_yet_eligible_engagement_excluded(self):
        engagement = self.make_engagement()
        self.populate(engagement)
        self.complete(engagement, timezone.now() - TEN_YEARS + timedelta(days=30))
        data = build_candidates()
        self.assertEqual(
            [r for r in data["candidates"] if r["engagement_number"] == engagement.engagement_number],
            [],
        )

    def test_direct_regulatory_hold_blocks_finding_records(self):
        engagement = self.make_engagement()
        items = self.populate(engagement)
        Finding.objects.filter(pk=items["finding"].pk).update(regulatory_hold=True)
        self.complete(engagement, timezone.now() - TEN_YEARS - timedelta(days=30))
        data = build_candidates()
        self.assertEqual(
            [r for r in data["candidates"] if r["engagement_number"] == engagement.engagement_number],
            [],
        )
        self.assertIn(engagement.engagement_number, [h["engagement_number"] for h in data["holds"]])

    def test_indirect_hold_blocks_workpapers_and_evidence(self):
        engagement = self.make_engagement()
        items = self.populate(engagement)
        Finding.objects.filter(pk=items["finding"].pk).update(regulatory_hold=True)
        self.complete(engagement, timezone.now() - TEN_YEARS - timedelta(days=30))
        data = build_candidates()
        engagement_rows = [r for r in data["candidates"] if r["engagement_number"] == engagement.engagement_number]
        self.assertNotIn("workpapers_evidence", {r["category_code"] for r in engagement_rows})
        self.assertEqual(engagement_rows, [])

    def test_lifted_hold_restores_eligibility(self):
        engagement = self.make_engagement()
        items = self.populate(engagement)
        Finding.objects.filter(pk=items["finding"].pk).update(
            regulatory_hold=True,
            regulatory_hold_lifted_at=timezone.now() - timedelta(days=1),
        )
        self.complete(engagement, timezone.now() - TEN_YEARS - timedelta(days=30))
        data = build_candidates()
        codes = {r["category_code"] for r in data["candidates"]}
        self.assertIn("findings_responses", codes)
        self.assertEqual(data["holds"], [])

    def test_categories_differ_reports_never_candidates(self):
        engagement = self.make_engagement()
        self.populate(engagement)
        closed_at = timezone.now() - TEN_YEARS - timedelta(days=30)
        self.complete(engagement, closed_at)
        self.make_issued_report(engagement, closed_at + timedelta(days=5))
        data = build_candidates()
        codes = {row["category_code"] for row in data["candidates"]}
        self.assertNotIn("reports", codes)
        self.assertNotIn("audit_log", codes)
        self.assertNotIn("destruction_register", codes)

    def test_soft_deleted_items_included(self):
        # الإلغاء المنطقي لا يُسقط مدة الاحتفاظ؛ يُدرج البند ليُتلف مع دفعته فلا يمنع حذف آبائه (م-29)
        engagement = self.make_engagement()
        items = self.populate(engagement)
        Finding.objects.filter(pk=items["finding"].pk).update(is_deleted=True)
        self.complete(engagement, timezone.now() - TEN_YEARS - timedelta(days=30))
        data = build_candidates()
        self.assertEqual(
            len([r for r in data["candidates"] if r["object_id"] == str(items["finding"].pk)]),
            1,
        )

    def test_non_completed_engagement_never_candidates(self):
        engagement = self.make_engagement()
        self.populate(engagement)
        data = build_candidates()
        self.assertEqual(data["candidates"], [])
        self.assertEqual(data["holds"], [])


class RetentionNoAutoDeleteTests(RetentionSetup):
    def test_discovery_is_read_only(self):
        engagement = self.make_engagement()
        self.populate(engagement)
        self.complete(engagement, timezone.now() - TEN_YEARS - timedelta(days=30))
        counts = {
            Finding: Finding.objects.count(),
            Recommendation: Recommendation.objects.count(),
            Workpaper: Workpaper.objects.count(),
            EvidenceFile: EvidenceFile.objects.count(),
            ManagementResponse: ManagementResponse.objects.count(),
            ResponseAttachment: ResponseAttachment.objects.count(),
        }
        build_candidates()
        build_candidates()
        for model, count in counts.items():
            self.assertEqual(model.objects.count(), count, model.__name__)

    def test_url_surface_is_read_only_plus_workflow(self):
        """03a: عرض فقط؛ 03b: أفعال سير الإتلاف (POST) — لا نقطة حذف مباشرة إطلاقًا."""
        from apps.retention.urls import urlpatterns

        names = [p.name for p in urlpatterns]
        self.assertEqual(
            names,
            ["register", "requests", "request_create", "request_approve", "request_reject", "request_execute", "records"],
        )
        self.assertFalse(any("delete" in name for name in names))


class RetentionViewTests(RetentionSetup):
    def test_page_lists_categories_and_candidates(self):
        engagement = self.make_engagement()
        self.populate(engagement)
        self.complete(engagement, timezone.now() - TEN_YEARS - timedelta(days=30))
        _login(self.client, self.head)
        response = self.client.get(reverse("retention:register"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, engagement.engagement_number)
        self.assertContains(response, "الملاحظات والردود")
        self.assertContains(response, "أوراق العمل والأدلة والمرفقات")

    def test_page_shows_holds_section(self):
        engagement = self.make_engagement()
        items = self.populate(engagement)
        Finding.objects.filter(pk=items["finding"].pk).update(regulatory_hold=True)
        self.complete(engagement, timezone.now() - TEN_YEARS - timedelta(days=30))
        _login(self.client, self.head)
        response = self.client.get(reverse("retention:register"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, engagement.engagement_number)

    def test_held_engagement_number_is_isolated_and_page_date_is_shown(self):
        engagement = self.make_engagement()
        items = self.populate(engagement)
        Finding.objects.filter(pk=items["finding"].pk).update(regulatory_hold=True)
        self.complete(engagement, timezone.now() - TEN_YEARS - timedelta(days=30))
        _login(self.client, self.head)
        for prefix, updated in (("", "آخر تحديث: "), ("/en", "Last updated: ")):
            with self.subTest(prefix=prefix):
                response = self.client.get(prefix + reverse("retention:register"))
                self.assertContains(response, f"<bdi>{engagement.engagement_number}</bdi> — {engagement.title_ar}")
                self.assertRegex(response.content.decode(), rf"{updated}[^<{{]*\d{{4}}")
                self.assertNotContains(response, "{{")

    def test_nav_link_visible_for_head(self):
        _login(self.client, self.head)
        response = self.client.get(reverse("core:dashboard"))
        self.assertContains(response, "/retention/register/")
