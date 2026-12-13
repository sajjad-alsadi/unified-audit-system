import hashlib
import io
import shutil
import tempfile
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.engagements.models import (
    Engagement,
    EngagementMember,
    WorkProgram,
    WorkProgramProcedure,
    next_sequence,
)
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.universe.models import AuditableEntity
from apps.workpapers.models import EvidenceFile, Workpaper

from tests.base import BaseUserTestCase
from tests.base import make_user
from tests.test_rbac_and_audit import _login


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="bundle-idor-"))
class EngagementBundleIdorTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(shutil.rmtree, self._media_root(), ignore_errors=True)
        SeedRoles().handle()
        self.head = make_user("idor_chief", "head")
        self.supervisor = make_user("idor_planner", "supervisor")
        self.other_supervisor = make_user("idor_planner2", "supervisor")
        self.auditor = make_user("idor_auditor", "auditor")
        self.outsider_auditor = make_user("idor_auditor2", "auditor")
        self.viewer = make_user("idor_viewer", "viewer")
        self.sysadmin = make_user("idor_sysadmin", "sysadmin")
        self.auditee = make_user("idor_auditee", "auditee")
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")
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
        self.engagement = Engagement.objects.create(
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
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        procedure = WorkProgramProcedure.objects.create(
            work_program=program,
            sequence=1,
            description="مراجعة مصفوفة الصلاحيات",
        )
        self.workpaper = Workpaper.objects.create(
            procedure=procedure,
            title_ar="اختبار عناصر التحكم في الوصول",
            prepared_by=self.auditor,
            created_by=self.auditor,
        )
        content = b"secret evidence payload"
        self.evidence = EvidenceFile.objects.create(
            workpaper=self.workpaper,
            file=SimpleUploadedFile("secret-proof.txt", content, "text/plain"),
            original_filename="secret-proof.txt",
            content_type="text/plain",
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            pan_attestation=True,
            uploaded_by=self.auditor,
        )

    @staticmethod
    def _media_root():
        from django.conf import settings

        return settings.MEDIA_ROOT

    def _bundle(self, username):
        _login(self.client, username)
        return self.client.get(reverse("engagements:engagement_bundle", args=[self.engagement.pk]))

    def _payload(self, response):
        data = b"".join(response.streaming_content) if response.streaming else response.content
        return zipfile.ZipFile(io.BytesIO(data))

    def test_viewer_is_denied(self):
        response = self._bundle("idor_viewer")
        self.assertEqual(response.status_code, 403)

    def test_sysadmin_is_denied(self):
        response = self._bundle("idor_sysadmin")
        self.assertEqual(response.status_code, 403)

    def test_auditee_is_denied(self):
        response = self._bundle("idor_auditee")
        self.assertEqual(response.status_code, 403)

    def test_assigned_auditor_sees_evidence(self):
        response = self._bundle("idor_auditor")
        self.assertEqual(response.status_code, 200)
        names = self._payload(response).namelist()
        self.assertIn(f"{self.workpaper.pk}/{self.evidence.pk}-secret-proof.txt", names)

    def test_outsider_auditor_is_denied(self):
        response = self._bundle("idor_auditor2")
        self.assertEqual(response.status_code, 403)

    def test_supervisor_of_other_division_is_denied(self):
        response = self._bundle("idor_planner2")
        self.assertEqual(response.status_code, 403)

    def test_head_exports_full_bundle(self):
        response = self._bundle("idor_chief")
        self.assertEqual(response.status_code, 200)
        names = self._payload(response).namelist()
        self.assertIn(f"{self.workpaper.pk}/{self.evidence.pk}-secret-proof.txt", names)

    def test_deleted_evidence_excluded(self):
        self.evidence.is_deleted = True
        self.evidence.save(update_fields=["is_deleted"])
        response = self._bundle("idor_chief")
        self.assertEqual(response.status_code, 200)
        names = self._payload(response).namelist()
        self.assertNotIn(f"{self.workpaper.pk}/{self.evidence.pk}-secret-proof.txt", names)
        self.assertEqual(names, ["index.csv"])

    def test_deleted_workpaper_excluded(self):
        self.workpaper.is_deleted = True
        self.workpaper.save(update_fields=["is_deleted"])
        response = self._bundle("idor_chief")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._payload(response).namelist(), ["index.csv"])
