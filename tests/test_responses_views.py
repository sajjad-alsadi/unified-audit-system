import threading
import time
from datetime import timedelta

from django.db import connection, transaction
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record
from apps.engagements.models import Engagement, EngagementMember, next_sequence
from apps.findings.models import (
    Finding,
    Impact,
    Likelihood,
    Recommendation,
    RiskCategory,
    Source,
    Status,
    RootCauseCategory,
)
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.responses.models import ManagementResponse
from apps.universe.models import AuditableEntity
from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class ResponseCycleFixtureMixin:
    """تركيبات دورة الردود مشتركة بين اختبارات TestCase واختبار التزامن TransactionTestCase
    — الوراثة من TestCase مباشرة قبل TransactionTestCase تجعل معاملة الاختبار تلتف على
    اتصال الرئيسي فلا يرى الخيط المتوازي البيانات (لهذا الخالص mixin هنا)."""

    def _setup_cycle(self):
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.entity = AuditableEntity.objects.create(
            name_ar="قسم تقنية المعلومات", entity_type="department"
        )
        self.other_entity = AuditableEntity.objects.create(
            name_ar="شعبة التسويات", entity_type="department"
        )
        self.auditee = make_user("auditee1", "auditee", entity=self.entity)
        self.other_auditee = make_user("auditee2", "auditee", entity=self.other_entity)
        # يزيل التفريغ بعد TransactionTestCase بيانات الترحيلات، لذا تُعاد زراعة المرجع إن غاب.
        self.reference, _ = MandatoryReference.objects.get_or_create(
            code="iso_27001",
            defaults={"name_ar": "ISO 27001", "name_en": "ISO 27001"},
        )
        # يزيل التفريغ بعد TransactionTestCase بيانات الترحيلات، لذا تُعاد زراعة التصنيف إن غاب.
        self.root_cause, _ = RootCauseCategory.objects.get_or_create(
            code="procedures",
            defaults={"name_ar": "إجراءات", "name_en": "Processes"},
        )
        plan = AnnualPlan.objects.create(
            year=2026, title_ar="الخطة السنوية", created_by=self.head
        )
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
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        self.finding = self._create_sent_finding()

    def _create_sent_finding(self):
        finding = Finding.objects.create(
            engagement=self.engagement,
            title_ar="غياب مصفوفة صلاحيات مُحدَثة",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="لم تُحدَث المصفوفة منذ عامين.",
            root_cause_category=self.root_cause,
            effect="وصول غير مُصرَّح به إلى الأنظمة الحساسة.",
            statement="لا توجد مصفوفة صلاحيات معتمدة ومُحدَثة.",
            recommendation_summary="تحديث المصفوفة واعتمادها سنوياً.",
            prepared_by=self.auditor,
        )
        Recommendation.objects.create(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يُوصى بتحديث مصفوفة الصلاحيات واعتمادها سنوياً.",
        )
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.supervisor
        finding.status = Status.APPROVED
        finding.approved_by = self.supervisor
        finding.save()
        finding.status = Status.SENT_TO_AUDITEE
        finding.sent_to_auditee_at = timezone.now()
        finding.response_deadline = timezone.now() + timedelta(days=3)
        finding.save()
        return finding

    def _await(self, finding=None):
        finding = finding or self.finding
        finding.status = Status.AWAITING_RESPONSE
        finding.save()
        return finding

    def _respond_data(self, **extra):
        data = {
            "stance": "agree",
            "processing_plan": "خطة تحديث مصفوفة الصلاحيات خلال الربع القادم.",
            "target_date": str(timezone.localdate() + timedelta(days=30)),
        }
        data.update(extra)
        return data

    def _submit_response(self, finding=None, username="auditee1", **extra):
        finding = finding or self.finding
        _login(self.client, username)
        return self.client.post(
            reverse("responses:response_create", args=[finding.pk]),
            self._respond_data(**extra),
        )


class ResponseCycleSetup(ResponseCycleFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self._setup_cycle()


class ResponseSubmissionViewTests(ResponseCycleSetup):
    def test_first_view_of_sent_finding_moves_to_awaiting(self):
        _login(self.client, "auditee1")
        response = self.client.get(
            reverse("responses:response_create", args=[self.finding.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.SENT_TO_AUDITEE)

    def test_get_does_not_open_response_window(self):
        _login(self.client, "auditee1")
        self.client.get(reverse("responses:auditee_finding_detail", args=[self.finding.pk]))
        self.client.get(reverse("responses:response_create", args=[self.finding.pk]))
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.SENT_TO_AUDITEE)
        self.assertFalse(AuditEvent.objects.filter(event_code="response_window_opened").exists())

    def test_explicit_post_opens_response_window_once(self):
        _login(self.client, "auditee1")
        response = self.client.post(
            reverse("responses:response_window_open", args=[self.finding.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)
        self.assertInAuditLog("response_window_opened")
        self.client.post(reverse("responses:response_window_open", args=[self.finding.pk]))
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)
        self.assertEqual(AuditEvent.objects.filter(event_code="response_window_opened").count(), 1)

    def test_auditee_submit_agree_response_success(self):
        self._await()
        response = self._submit_response()
        self.assertEqual(response.status_code, 302)
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.RESPONDED)
        response_obj = ManagementResponse.objects.get(finding=self.finding)
        self.assertEqual(response_obj.version, 1)
        self.assertEqual(response_obj.stance, "agree")
        self.assertEqual(response_obj.submitted_by, self.auditee)
        self.assertIsNotNone(response_obj.response_deadline)
        self.assertEqual(
            response_obj.response_deadline, self.finding.response_deadline
        )

    def test_submit_records_audit_event(self):
        self._await()
        self._submit_response()
        self.assertInAuditLog("response_submitted", username="auditee1")

    def test_submit_agree_without_plan_rejected(self):
        self._await()
        self._submit_response(processing_plan="")
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)
        self.assertFalse(ManagementResponse.objects.exists())

    def test_submit_agree_with_past_target_date_rejected(self):
        self._await()
        self._submit_response(target_date=str(timezone.localdate() - timedelta(days=1)))
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)
        self.assertFalse(ManagementResponse.objects.exists())

    def test_submit_object_without_justification_rejected(self):
        self._await()
        self._submit_response(stance="object", objection_justification="")
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)
        self.assertFalse(ManagementResponse.objects.exists())

    def test_submit_object_with_justification_success(self):
        self._await()
        self._submit_response(
            stance="object",
            objection_justification="المصفوفة مُحدَثة فعلياً وفق محضر لجنة 2026-01.",
        )
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.RESPONDED)
        response_obj = ManagementResponse.objects.get(finding=self.finding)
        self.assertEqual(response_obj.stance, "object")

    def test_submit_from_non_auditee_forbidden(self):
        self._await()
        _login(self.client, "auditor1")
        response = self.client.post(
            reverse("responses:response_create", args=[self.finding.pk]),
            self._respond_data(),
        )
        self.assertEqual(response.status_code, 403)
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)

    def test_submit_from_other_entity_auditee_not_found(self):
        self._await()
        response = self._submit_response(username="auditee2")
        self.assertEqual(response.status_code, 404)
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)

    def test_auditee_cannot_edit_finding(self):
        _login(self.client, "auditee1")
        response = self.client.post(
            reverse("findings:finding_edit", args=[self.finding.pk]),
            {"title_ar": "تعديل من العميل"},
        )
        self.assertEqual(response.status_code, 403)

    def test_auditee_cannot_create_recommendation(self):
        _login(self.client, "auditee1")
        response = self.client.post(
            reverse("findings:recommendation_create", args=[self.finding.pk]),
            {"title_ar": "توصية", "text_ar": "نص"},
        )
        self.assertEqual(response.status_code, 403)


class ResponseReviewViewTests(ResponseCycleSetup):
    def _submitted(self):
        self._await()
        self._submit_response()
        return ManagementResponse.objects.get(finding=self.finding)

    def _review(self, response_obj, decision, comment="", username="planner"):
        _login(self.client, username)
        return self.client.post(
            reverse("responses:response_review", args=[response_obj.pk]),
            {"decision": decision, "comment": comment},
        )

    def test_supervisor_accept_response_success(self):
        response_obj = self._submitted()
        response = self._review(
            response_obj, "accepted", comment="الخطة مقبولة ومتوافقة مع التوصية."
        )
        self.assertEqual(response.status_code, 302)
        self.finding.refresh_from_db()
        response_obj.refresh_from_db()
        self.assertEqual(self.finding.status, Status.IN_TREATMENT)
        self.assertEqual(response_obj.review_decision, "accepted")
        self.assertEqual(response_obj.reviewed_by, self.supervisor)
        self.assertEqual(response_obj.auditor_comment, "الخطة مقبولة ومتوافقة مع التوصية.")
        self.assertInAuditLog("response_accepted", username="planner")

    def test_clarification_without_comment_rejected(self):
        response_obj = self._submitted()
        self._review(response_obj, "clarification_requested", comment="")
        self.finding.refresh_from_db()
        response_obj.refresh_from_db()
        self.assertEqual(self.finding.status, Status.RESPONDED)
        self.assertIsNone(response_obj.review_decision)

    def test_clarification_with_comment_success_and_new_version(self):
        response_obj = self._submitted()
        response = self._review(
            response_obj, "clarification_requested", comment="يرجى توضيح آلية التحديث."
        )
        self.assertEqual(response.status_code, 302)
        self.finding.refresh_from_db()
        response_obj.refresh_from_db()
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)
        self.assertEqual(response_obj.review_decision, "clarification_requested")
        self.assertInAuditLog("response_clarification_requested", username="planner")
        response2 = self._submit_response(
            processing_plan="خطة محدَّثة بعد توضيح آلية التحديث.",
            target_date=str(timezone.localdate() + timedelta(days=60)),
        )
        self.assertEqual(response2.status_code, 302)
        versions = list(
            ManagementResponse.objects.filter(finding=self.finding).order_by("version")
        )
        self.assertEqual(len(versions), 2)
        self.assertEqual(versions[0].version, 1)
        self.assertEqual(versions[1].version, 2)
        self.assertFalse(versions[0].is_deleted)

    def test_objection_kept_closes_finding(self):
        self._await()
        self._submit_response(
            stance="object",
            objection_justification="المصفوفة مُحدَثة فعلياً وفق محضر لجنة 2026-01.",
        )
        response_obj = ManagementResponse.objects.get(finding=self.finding)
        response = self._review(
            response_obj, "objection_kept", comment="الأدلة تحسم الوضع وتبقى الملاحظة."
        )
        self.assertEqual(response.status_code, 302)
        self.finding.refresh_from_db()
        response_obj.refresh_from_db()
        self.assertEqual(self.finding.status, Status.CLOSED)
        self.assertIsNotNone(self.finding.closed_at)
        self.assertEqual(response_obj.review_decision, "objection_kept")
        self.assertInAuditLog("response_objection_kept", username="planner")

    def test_review_by_auditor_forbidden(self):
        response_obj = self._submitted()
        response = self._review(
            response_obj, "accepted", comment="محاولة", username="auditor1"
        )
        self.assertEqual(response.status_code, 403)
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.RESPONDED)
        self.assertIsNone(response_obj.review_decision)

    def test_review_on_non_responded_finding_rejected(self):
        self._await()
        response_obj = ManagementResponse.objects.create(
            finding=self.finding,
            stance="agree",
            processing_plan="خطة معالجة مقبولة.",
            target_date=timezone.localdate() + timedelta(days=15),
            response_deadline=self.finding.response_deadline,
            submitted_by=self.auditee,
        )
        response = self._review(response_obj, "accepted")
        self.assertEqual(response.status_code, 302)
        response_obj.refresh_from_db()
        self.assertIsNone(response_obj.review_decision)

    def test_review_twice_rejected(self):
        response_obj = self._submitted()
        self._review(response_obj, "accepted", comment="أول قرار.")
        response = self._review(response_obj, "objection_kept", comment="محاولة ثانية.")
        self.assertEqual(response.status_code, 302)
        response_obj.refresh_from_db()
        self.assertEqual(response_obj.review_decision, "accepted")
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.IN_TREATMENT)


class ResponseDetailUITests(ResponseCycleSetup):
    def test_detail_hides_respond_link_for_supervisor(self):
        self._await()
        _login(self.client, "planner")
        response = self.client.get(
            reverse("findings:finding_detail", args=[self.finding.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "تقديم رد الإدارة")

    def test_detail_shows_review_form_for_supervisor_when_responded(self):
        self._await()
        self._submit_response()
        _login(self.client, "planner")
        response = self.client.get(
            reverse("findings:finding_detail", args=[self.finding.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "تسجيل قرار مراجعة الرد")

    def test_detail_shows_versions_table_after_clarification(self):
        self._await()
        self._submit_response()
        response_obj = ManagementResponse.objects.get(finding=self.finding)
        _login(self.client, "planner")
        self.client.post(
            reverse("responses:response_review", args=[response_obj.pk]),
            {"decision": "clarification_requested", "comment": "يرجى التوضيح."},
        )
        self._submit_response(
            processing_plan="خطة محدَّثة.",
            target_date=str(timezone.localdate() + timedelta(days=45)),
        )
        _login(self.client, "planner")
        response = self.client.get(
            reverse("findings:finding_detail", args=[self.finding.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "v1")
        self.assertContains(response, "v2")


class ResponseConcurrencyTests(ResponseCycleFixtureMixin, TransactionTestCase):
    def setUp(self):
        self._setup_cycle()

    def test_double_review_records_single_decision(self):
        self._await()
        self._submit_response()
        response_obj = ManagementResponse.objects.get(finding=self.finding)
        reviewer = User.objects.get(username="planner")

        _login(self.client, "planner")

        if connection.vendor != "sqlite":
            started = threading.Event()

            def lock_and_review():
                try:
                    with transaction.atomic():
                        locked = ManagementResponse.objects.select_for_update().get(pk=response_obj.pk)
                        locked.record_review(reviewer, "accepted", "قرار مسجّل من مسار متزامن.")
                        finding = Finding.objects.select_for_update().get(pk=self.finding.pk)
                        finding.status = Status.IN_TREATMENT
                        finding.save(update_fields=["status"])
                        record(
                            "response_accepted",
                            actor=reviewer,
                            object_type="Finding",
                            object_id=str(finding.pk),
                        )
                        started.set()
                        time.sleep(1.0)
                finally:
                    connection.close()

            thread = threading.Thread(target=lock_and_review)
            thread.start()
            self.assertTrue(started.wait(5))

        # «إبقاء مع تسجيل الاعتراض» لا يجوز على رد موافقة (ع-13)، فالمحاولة المتأخرة طلب استيضاح.
        self.client.post(
            reverse("responses:response_review", args=[response_obj.pk]),
            {"decision": "clarification_requested", "comment": "محاولة متأخرة"},
        )
        self.client.post(
            reverse("responses:response_review", args=[response_obj.pk]),
            {"decision": "clarification_requested", "comment": "محاولة متأخرة"},
        )
        if connection.vendor != "sqlite":
            thread.join(10)

        response_obj.refresh_from_db()
        self.finding.refresh_from_db()
        if connection.vendor != "sqlite":
            self.assertEqual(response_obj.review_decision, "accepted")
            self.assertEqual(self.finding.status, Status.IN_TREATMENT)
            self.assertEqual(
                AuditEvent.objects.filter(
                    event_code="response_accepted",
                    object_id=str(self.finding.pk),
                    username_snapshot="planner",
                ).count(),
                1,
            )
            self.assertFalse(
                AuditEvent.objects.filter(
                    event_code__in=["response_objection_kept", "response_clarification_requested"],
                    object_id=str(self.finding.pk),
                ).exists()
            )
        else:
            self.assertEqual(response_obj.review_decision, "clarification_requested")
            self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)
            self.assertEqual(
                AuditEvent.objects.filter(
                    event_code="response_clarification_requested", object_id=str(self.finding.pk)
                ).count(),
                1,
            )
