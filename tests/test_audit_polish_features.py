import hashlib
import io
import shutil
import tempfile
import uuid
import zipfile
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory
from django.test import SimpleTestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils import translation

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.context_processors import password_expiry
from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.core.parsing import clean_date_range
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.engagements.models import next_sequence
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.universe.models import AuditableEntity
from apps.workpapers.models import EvidenceFile
from apps.workpapers.models import Workpaper

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class CleanDateRangeTests(SimpleTestCase):
    def setUp(self):
        self.rf = RequestFactory()

    def test_valid_range(self):
        request = self.rf.get("/", {"from": "2026-01-01", "to": "2026-01-31"})
        date_from, date_to, error = clean_date_range(request)
        self.assertEqual(date_from, date(2026, 1, 1))
        self.assertEqual(date_to, date(2026, 1, 31))
        self.assertIsNone(error)

    def test_empty_params(self):
        date_from, date_to, error = clean_date_range(self.rf.get("/"))
        self.assertIsNone(date_from)
        self.assertIsNone(date_to)
        self.assertIsNone(error)

    def test_invalid_date_returns_error_not_exception(self):
        request = self.rf.get("/", {"from": "31/02/2026", "to": "not-a-date"})
        date_from, date_to, error = clean_date_range(request)
        self.assertIsNone(date_from)
        self.assertIsNone(date_to)
        self.assertIn("المرشِّح", error)


class RecoveryCodesLockoutTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.user = make_user("reclock", "auditor")
        enable_mfa(self.user)
        _login(self.client, "reclock")

    def _post_wrong_password(self):
        return self.client.post(
            reverse("accounts:mfa_recovery_codes"),
            {"current_password": "Wrong-Pass-123!"},
        )

    def test_blocked_after_three_failed_attempts(self):
        for _ in range(3):
            self._post_wrong_password()
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.recovery_blocked_until)
        self.assertGreater(self.user.recovery_blocked_until, timezone.now())
        self.assertTrue(AuditEvent.objects.filter(event_code="recovery_codes_blocked", username_snapshot="reclock").exists())

    def test_fourth_attempt_receives_block_message(self):
        for _ in range(3):
            self._post_wrong_password()
        response = self._post_wrong_password()
        self.assertContains(response, "تم تجاوز الحد المسموح للمحاولات")

    def test_correct_password_resets_counter(self):
        self._post_wrong_password()
        # التوليد يطلب رمز TOTP مع كلمة المرور (ن-07)؛ يُمسح آخر رمز مستعمل عند الدخول ليُقبل رمز الخطوة نفسها
        User.objects.filter(pk=self.user.pk).update(totp_last_timestep=None)
        self.client.post(
            reverse("accounts:mfa_recovery_codes"),
            {"current_password": TEST_PASSWORD, "code": totp_now(self.user)},
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.recovery_failed_count, 0)
        self.assertIsNone(self.user.recovery_blocked_until)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="bundle-test-"))
class EngagementBundleTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(shutil.rmtree, self._media_root(), ignore_errors=True)
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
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
        content = b"bundle evidence content"
        self.evidence = EvidenceFile.objects.create(
            workpaper=self.workpaper,
            file=SimpleUploadedFile("proof.txt", content, "text/plain"),
            original_filename="proof.txt",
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

    def _bundle_response(self):
        _login(self.client, "chief")
        return self.client.get(reverse("engagements:engagement_bundle", args=[self.engagement.pk]))

    def test_bundle_contains_index_and_evidence(self):
        translation.activate("ar")
        response = self._bundle_response()
        self.assertEqual(response.status_code, 200)
        payload = b"".join(response.streaming_content) if response.streaming else response.content
        archive = zipfile.ZipFile(io.BytesIO(payload))
        names = archive.namelist()
        self.assertIn("index.csv", names)
        self.assertIn(f"{self.workpaper.pk}/{self.evidence.pk}-proof.txt", names)
        index_text = archive.read("index.csv").decode("utf-8-sig")
        self.assertIn("ورقة العمل", index_text)
        self.assertIn("proof.txt", index_text)
        self.assertIn(hashlib.sha256(b"bundle evidence content").hexdigest(), index_text)

    def test_bundle_member_names_are_sanitized(self):
        malicious = EvidenceFile.objects.create(
            workpaper=self.workpaper,
            file=SimpleUploadedFile("evil.txt", b"x", "text/plain"),
            original_filename="../../payslips/secret.txt",
            content_type="text/plain",
            size_bytes=1,
            sha256=hashlib.sha256(b"x").hexdigest(),
            pan_attestation=True,
            uploaded_by=self.auditor,
        )
        response = self._bundle_response()
        payload = b"".join(response.streaming_content) if response.streaming else response.content
        names = zipfile.ZipFile(io.BytesIO(payload)).namelist()
        for name in names:
            self.assertFalse(name.startswith("/"), name)
            self.assertNotIn("..", name, name)
        self.assertIn(f"{self.workpaper.pk}/{malicious.pk}-secret.txt", names)

    def test_bundle_index_neutralizes_formula_leading_cells(self):
        self.workpaper.title_ar = "=SUM(A1:A9)"
        self.workpaper.save(update_fields=["title_ar"])
        response = self._bundle_response()
        payload = b"".join(response.streaming_content) if response.streaming else response.content
        index_text = zipfile.ZipFile(io.BytesIO(payload)).read("index.csv").decode("utf-8-sig")
        self.assertIn("'=SUM(A1:A9)", index_text)
        self.assertNotIn("\n=SUM", index_text)

    def test_bundle_export_is_audited(self):
        self._bundle_response()
        self.assertTrue(
            AuditEvent.objects.filter(
                event_code="engagement_bundle_exported",
                object_type="Engagement",
                object_id=str(self.engagement.id),
            ).exists()
        )

    def test_bundle_requires_view_all_permission(self):
        make_user("client1", "auditee")
        _login(self.client, "client1")
        response = self.client.get(reverse("engagements:engagement_bundle", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 403)


class ObjectHistoryTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.viewer = make_user("watcher", "viewer")
        self.event = AuditEvent.objects.create(
            id=uuid.uuid4(),
            event_code="plan_item_created",
            username_snapshot="auditor1",
            ip_address="10.0.0.8",
            object_type="PlanItem",
            object_id="42",
            result=AuditEvent.RESULT_SUCCESS,
            detail={},
        )

    def test_history_lists_matching_events(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("auditlog:object_history", args=["PlanItem", "42"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "سجل تغييرات الكائن")
        self.assertContains(response, "auditor1")

    def test_other_objects_have_empty_state(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("auditlog:object_history", args=["PlanItem", "999"]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "auditor1")

    def test_requires_auditlog_view_permission(self):
        _login(self.client, "watcher")
        response = self.client.get(reverse("auditlog:object_history", args=["PlanItem", "42"]))
        self.assertEqual(response.status_code, 403)


class GlobalSearchTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.auditor = make_user("auditor1", "auditor")
        self.entity = AuditableEntity.objects.create(
            name_ar="قسم تقنية المعلومات", name_en="IT Department", code="IT", entity_type="department"
        )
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
            lead_supervisor=self.head,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)

    def test_engagement_results_are_grouped(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("core:search"), {"q": "حوكمة"})
        self.assertEqual(response.status_code, 200)
        groups = response.context["groups"]
        self.assertTrue(groups)
        self.assertEqual(groups[0]["title"], "مهام التدقيق")
        self.assertIn(self.engagement, groups[0]["rows"])

    def test_entity_results_have_entity_kind(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("core:search"), {"q": "المعلومات"})
        self.assertEqual(response.status_code, 200)
        groups = response.context["groups"]
        entity_group = next(g for g in groups if g["kind"] == "entity")
        self.assertIn(self.entity, entity_group["rows"])

    def test_task_results_for_assignee(self):
        from apps.tasks.models import Task

        Task.objects.create(
            engagement=self.engagement,
            title_ar="إعداد مصفوفة الصلاحيات",
            assignee=self.auditor,
            assigned_by=self.head,
            due_date=date(2026, 3, 1),
        )
        _login(self.client, "auditor1")
        response = self.client.get(reverse("core:search"), {"q": "مصفوفة"})
        self.assertEqual(response.status_code, 200)
        groups = response.context["groups"]
        self.assertEqual([g["kind"] for g in groups], ["task"])
        self.assertIn("مصفوفة", str(groups[0]["rows"][0].title_ar))

    def test_plan_results_by_year(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("core:search"), {"q": "2026"})
        self.assertEqual(response.status_code, 200)
        groups = response.context["groups"]
        self.assertEqual(groups[0]["kind"], "engagement")
        kinds = [g["kind"] for g in groups]
        self.assertIn("plan", kinds)

    def test_plan_year_search_accepts_arabic_digits_and_survives_any_number(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("core:search"), {"q": "٢٠٢٦"})
        self.assertIn("plan", [g["kind"] for g in response.context["groups"]])
        for query in ("9" * 5000, "9" * 30, "9999999999", "999999999", "²", "0"):
            with self.subTest(query[:12]):
                response = self.client.get(reverse("core:search"), {"q": query})
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("plan", [g["kind"] for g in response.context["groups"]])

    def test_report_results_by_number(self):
        from apps.reports.models import PeriodicReport

        report = PeriodicReport.objects.create(
            report_type="quarterly",
            engagement=self.engagement,
            period_year=2026,
            period_quarter="q2",
            report_number=3,
            created_by=self.head,
        )
        _login(self.client, "chief")
        response = self.client.get(reverse("core:search"), {"q": "3"})
        self.assertEqual(response.status_code, 200)
        groups = response.context["groups"]
        report_group = next(g for g in groups if g["kind"] == "report")
        self.assertIn(report, report_group["rows"])

    def test_empty_query_has_no_groups(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("core:search"), {"q": "  "})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["groups"], [])

    def test_no_results_renders_empty_state(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("core:search"), {"q": "كلمة-غير-موجودة-إطلاقًا"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["groups"], [])
        self.assertContains(response, "لا توجد نتائج مطابقة.")


class PasswordExpiryProcessorTests(SimpleTestCase):
    def setUp(self):
        self.rf = RequestFactory()

    def _request_for(self, user):
        request = self.rf.get("/")
        request.user = user
        return request

    def _user_with_password_age(self, days):
        user = User(username="expiry_user", email="expiry_user@alsaqi.iq", full_name="expiry_user")
        user.set_password(TEST_PASSWORD)
        user.password_changed_at = timezone.now() - timezone.timedelta(days=days)
        return user

    def test_warning_within_seven_days(self):
        data = password_expiry(self._request_for(self._user_with_password_age(85)))
        self.assertEqual(data["password_expiry_days_left"], 5)

    def test_no_warning_when_far_from_expiry(self):
        data = password_expiry(self._request_for(self._user_with_password_age(10)))
        self.assertEqual(data, {})

    def test_no_warning_when_expired(self):
        data = password_expiry(self._request_for(self._user_with_password_age(95)))
        self.assertEqual(data["password_expiry_days_left"], -5)

    def test_anonymous_user_gets_nothing(self):
        from django.contrib.auth.models import AnonymousUser

        request = self.rf.get("/")
        request.user = AnonymousUser()
        self.assertEqual(password_expiry(request), {})
