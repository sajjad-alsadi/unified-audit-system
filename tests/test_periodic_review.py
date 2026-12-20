from datetime import date

from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import next_sequence
from apps.findings.models import Finding, RootCauseCategory
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import RiskCategory
from apps.findings.models import Source
from apps.periodic_review.models import PeriodicReview
from apps.periodic_review.models import Result
from apps.periodic_review.models import TransactionType
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.universe.models import AuditableEntity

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


class PeriodicReviewSetup(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.sysadmin = make_user("sysroot", "sysadmin")
        self.entity = AuditableEntity.objects.create(
            name_ar="شعبة التسويات", entity_type="department"
        )
        self.auditee = make_user("client1", "auditee", entity=self.entity)
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(
            year=2026, title_ar="الخطة السنوية", created_by=self.head
        )
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق التسويات",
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
            title_ar="مهمة تدقيق التسويات",
            linked_entity=self.entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        self.finding = self.create_finding()

    def create_finding(self, **overrides):
        params = dict(
            engagement=self.engagement,
            title_ar="غياب مطابقة أرصدة دورية",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="لم تُنفَّذ المطابقة في موعدها.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="عدم اكتشاف الفروقات في حينها.",
            statement="توجد فروقات غير مُسوَّاة بين أرصدة الصناديق والبنوك.",
            recommendation_summary="تنفيذ المطابقة دوريًا وتوثيقها.",
            prepared_by=self.auditor,
        )
        params.update(overrides)
        return Finding.objects.create(**params)

    def create_review(self, **overrides):
        params = dict(
            transaction_type=TransactionType.BALANCE_RECONCILIATION,
            entity=self.entity,
            auditor=self.auditor,
            transaction_date=date(2026, 11, 30),
            review_date=date(2026, 12, 1),
            result=Result.ACCEPTED,
            notes="",
            created_by=self.auditor,
        )
        params.update(overrides)
        return PeriodicReview.objects.create(**params)

    def create_payload(self, **overrides):
        params = {
            "transaction_type": TransactionType.BALANCE_RECONCILIATION,
            "entity": str(self.entity.pk),
            "auditor": str(self.auditor.pk),
            "transaction_date": "2026-11-30",
            "review_date": "2026-12-01",
            "result": Result.ACCEPTED,
            "notes": "مطابقة نوفمبر سليمة.",
            "finding": "",
        }
        params.update(overrides)
        return params


class PeriodicReviewModelTests(PeriodicReviewSetup):
    def test_create_entry_with_all_results(self):
        for result in [Result.ACCEPTED, Result.RETURNED_FOR_COMPLETION, Result.VIOLATION]:
            review = self.create_review(result=result)
            review.refresh_from_db()
            self.assertEqual(review.result, result)

    def test_link_finding_allowed_only_for_violation(self):
        review = self.create_review(result=Result.VIOLATION, finding=self.finding)
        review.refresh_from_db()
        self.assertEqual(review.finding, self.finding)
        with self.assertRaises(ValidationError):
            self.create_review(result=Result.ACCEPTED, finding=self.finding)
        with self.assertRaises(ValidationError):
            self.create_review(result=Result.RETURNED_FOR_COMPLETION, finding=self.finding)

    def test_list_renders_arabic_and_english(self):
        self.create_review()
        _login(self.client, self.auditor.username)
        response = self.client.get("/periodic-review/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "سجل الأعمال الرقابية الدورية")
        self.assertContains(response, "مطابقة أرصدة الصناديق والبنوك وتسويات أنظمة الدفع")
        response_en = self.client.get("/en/periodic-review/")
        self.assertEqual(response_en.status_code, 200)
        self.assertContains(response_en, "Periodic review register")
        self.assertContains(
            response_en,
            "Cash and bank balance reconciliation and payment system settlements",
        )


class PeriodicReviewPermissionTests(PeriodicReviewSetup):
    def test_list_requires_dashboard_view(self):
        self.create_review()
        _login(self.client, self.auditor.username)
        self.assertEqual(self.client.get(reverse("periodic_review:list")).status_code, 200)
        _login(self.client, self.viewer.username)
        self.assertEqual(self.client.get(reverse("periodic_review:list")).status_code, 200)
        _login(self.client, self.sysadmin.username)
        self.assertEqual(self.client.get(reverse("periodic_review:list")).status_code, 403)
        _login(self.client, self.auditee.username)
        self.assertEqual(self.client.get(reverse("periodic_review:list")).status_code, 403)

    def test_write_requires_periodic_review_write(self):
        _login(self.client, self.viewer.username)
        self.assertEqual(self.client.get(reverse("periodic_review:create")).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("periodic_review:create"), self.create_payload()).status_code,
            403,
        )
        _login(self.client, self.sysadmin.username)
        self.assertEqual(
            self.client.post(reverse("periodic_review:create"), self.create_payload()).status_code,
            403,
        )


class PeriodicReviewViewTests(PeriodicReviewSetup):
    def test_new_work_types_and_export_event(self):
        _login(self.client, self.auditor.username)
        for kind in ("policy", "contract", "other"):
            payload = self.create_payload(transaction_type=kind, title="Example", reference="001")
            self.assertEqual(self.client.post(reverse("periodic_review:create"), payload).status_code, 302)
            self.assertEqual(PeriodicReview.objects.get(transaction_type=kind).reference, "001")
        payload["title"] = " "
        self.assertEqual(self.client.post(reverse("periodic_review:create"), payload).status_code, 200)
        self.assertContains(self.client.get(reverse("periodic_review:list"), {"type": "other"}), "Example")
        self.client.get(reverse("periodic_review:export"), {"type": "other"})
        self.assertInAuditLog("periodic_review_exported", username=self.auditor.username)

    def test_create_by_auditor_records_event(self):
        _login(self.client, self.auditor.username)
        response = self.client.post(reverse("periodic_review:create"), self.create_payload())
        self.assertRedirects(response, reverse("periodic_review:list"))
        self.assertEqual(PeriodicReview.objects.count(), 1)
        review = PeriodicReview.objects.get()
        self.assertEqual(review.created_by, self.auditor)
        self.assertInAuditLog("periodic_review_created", username=self.auditor.username)

    def test_create_with_finding_and_accepted_result_is_rejected(self):
        _login(self.client, self.auditor.username)
        payload = self.create_payload(result=Result.ACCEPTED, finding=str(self.finding.pk))
        response = self.client.post(reverse("periodic_review:create"), payload)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "يرجى تصحيح الأخطاء أدناه.")
        self.assertEqual(PeriodicReview.objects.count(), 0)

    def test_create_violation_with_finding_succeeds(self):
        _login(self.client, self.auditor.username)
        payload = self.create_payload(result=Result.VIOLATION, finding=str(self.finding.pk))
        response = self.client.post(reverse("periodic_review:create"), payload)
        self.assertRedirects(response, reverse("periodic_review:list"))
        review = PeriodicReview.objects.get()
        self.assertEqual(review.finding, self.finding)
        self.assertInAuditLog("periodic_review_created", username=self.auditor.username)

    def test_edit_records_updated_and_link_events(self):
        review = self.create_review()
        _login(self.client, self.supervisor.username)
        payload = self.create_payload(
            transaction_type=TransactionType.RECEIPTS,
            result=Result.VIOLATION,
            finding=str(self.finding.pk),
        )
        response = self.client.post(reverse("periodic_review:edit", args=[review.pk]), payload)
        self.assertRedirects(response, reverse("periodic_review:list"))
        review.refresh_from_db()
        self.assertEqual(review.transaction_type, TransactionType.RECEIPTS)
        self.assertEqual(review.finding, self.finding)
        self.assertInAuditLog("periodic_review_updated", username=self.supervisor.username)
        self.assertInAuditLog("periodic_review_finding_linked", username=self.supervisor.username)

    def test_unlink_records_event(self):
        review = self.create_review(result=Result.VIOLATION, finding=self.finding)
        _login(self.client, self.supervisor.username)
        payload = self.create_payload(result=Result.VIOLATION, finding="")
        response = self.client.post(reverse("periodic_review:edit", args=[review.pk]), payload)
        self.assertRedirects(response, reverse("periodic_review:list"))
        review.refresh_from_db()
        self.assertIsNone(review.finding)
        self.assertInAuditLog("periodic_review_finding_unlinked", username=self.supervisor.username)

    def test_list_filters(self):
        self.create_review(transaction_type=TransactionType.RECEIPTS)
        self.create_review(
            transaction_type=TransactionType.LOAN_LAUNCH,
            result=Result.VIOLATION,
            finding=self.finding,
        )
        _login(self.client, self.auditor.username)
        response = self.client.get(reverse("periodic_review:list"), {"result": Result.VIOLATION})
        rows = list(response.context["page_obj"].object_list)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].transaction_type, TransactionType.LOAN_LAUNCH)
        response = self.client.get(reverse("periodic_review:list"), {"type": TransactionType.RECEIPTS})
        rows = list(response.context["page_obj"].object_list)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].result, Result.ACCEPTED)
        response = self.client.get(
            reverse("periodic_review:list"),
            {"from": "2026-11-01", "to": "2026-11-30"},
        )
        self.assertEqual(len(response.context["page_obj"].object_list), 2)

    def test_list_is_read_only_for_viewer(self):
        self.create_review()
        _login(self.client, self.viewer.username)
        response = self.client.get(reverse("periodic_review:list"))
        self.assertNotContains(response, "إضافة قيد")
        self.assertNotContains(response, "/edit/")
