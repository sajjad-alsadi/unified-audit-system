"""تنبيهات التقارير والخطة السنوية (tasks/plan-notifications-coverage.md §3 السطور 17–23).

17 تقديم للمراجعة (المعتمِدون) · 18 إرجاع للمسودة (المعدّ) · 19 اعتماد (المعدّ + مدير القسم) · 20 إصدار/تصحيح (فريق التدقيق)
21 توزيع (مدير القسم) · 22 اعتماد الخطة (عام لكل الفعّالين عدا عميل التدقيق) · 23 تعديل الملحق التشغيلي (مدير القسم + المشرفون).
لا يُنبَّه المنفِّذ ولا غير الفعّال؛ والتنبيه داخل معاملة الإجراء فيفشل بفشله.
"""
from io import BytesIO
from unittest import mock

import pikepdf
from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.notifications.models import Event, Notification
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.reports.models import PeriodicReport, ReportState, ReportType, ReportVersion
from apps.universe.models import AuditableEntity
from tests.base import BaseUserTestCase, make_user, open_register
from tests.test_tasks_views import _login
from tests.test_planning_changes import _item_post_data


class ReportNotificationTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        open_register()
        self.head = make_user("chief", "head")
        self.head2 = make_user("chief2", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.sysadmin = make_user("sysadmin1", "sysadmin")
        self.auditee = make_user("auditee1", "auditee")
        self.report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY, period_year=2026, report_number=1, created_by=self.auditor
        )

    def _recipients(self, event):
        return sorted(n.recipient.username for n in Notification.objects.filter(event_code=event))

    def _state(self, state):
        # الاعتماد يتطلب مراجعة شعبة سابقة من غير المُعِدّ (ع-02، ن-11).
        reviewed_by = self.supervisor if state != ReportState.DRAFT else None
        PeriodicReport.objects.filter(pk=self.report.pk).update(state=state, reviewed_by=reviewed_by)
        if state == ReportState.APPROVED:  # الإصدار يأخذ رمز المُصدِر من صفة المعتمد
            PeriodicReport.objects.filter(pk=self.report.pk).update(approved_by=self.head)

    def test_submit_for_review_notifies_the_approvers_not_the_actor(self):
        # المُعِدّ يقدّم تقريره للمراجعة (ن-11): التقديم بصلاحية الإنشاء لا المراجعة.
        _login(self.client, "auditor1")
        response = self.client.post(reverse("reports:report_submit_review", args=[self.report.pk]))
        self.assertEqual(response.status_code, 302)
        self.report.refresh_from_db()
        self.assertEqual(self.report.state, ReportState.UNDER_REVIEW)
        self.assertEqual(self._recipients(Event.REPORT_SUBMITTED), ["chief", "chief2"])
        note = Notification.objects.filter(event_code=Event.REPORT_SUBMITTED).first()
        self.assertEqual((note.target_type, note.target_id), ("report", str(self.report.pk)))

    def test_return_to_draft_notifies_the_author(self):
        self._state(ReportState.UNDER_REVIEW)
        _login(self.client, "planner")
        self.client.post(reverse("reports:report_return_draft", args=[self.report.pk]))
        self.assertEqual(self._recipients(Event.REPORT_RETURNED), ["auditor1"])

    def test_approve_notifies_the_author_and_other_heads_not_the_actor(self):
        self._state(ReportState.UNDER_REVIEW)
        _login(self.client, "chief")
        self.client.post(reverse("reports:report_approve", args=[self.report.pk]))
        self.report.refresh_from_db()
        self.assertEqual(self.report.state, ReportState.APPROVED)
        self.assertEqual(self._recipients(Event.REPORT_APPROVED), ["auditor1", "chief2"])

    def test_issue_and_correct_notify_the_whole_audit_team_but_not_auditee_or_sysadmin(self):
        self._state(ReportState.APPROVED)
        _login(self.client, "chief")

        def version(report, user, watermarked, snapshot, correction_reason=""):
            number = report.versions.count() + 1
            row = ReportVersion(report=report, version_no=number, is_watermarked=watermarked, created_by=user, correction_reason=correction_reason)
            return ReportVersion.objects.bulk_create([row])[0]

        # يُفترض وجود قالب PDF للنوع (م-43 يمنع إصدار نوع بلا قالب)، والنسخة نفسها بلا ملف.
        with mock.patch("apps.reports.views.pdf_service.has_pdf_template", return_value=True), mock.patch(
            "apps.reports.views.pdf_service.generate_report_version", side_effect=version
        ):
            self.client.post(reverse("reports:report_issue", args=[self.report.pk]))
            self.assertEqual(self._recipients(Event.REPORT_ISSUED), ["auditor1", "chief2", "planner", "watcher"])
            self.client.post(reverse("reports:report_correct", args=[self.report.pk]), {"reason": "تصحيح رقم في الجدول"})
            self.assertEqual(Notification.objects.filter(event_code=Event.REPORT_ISSUED).count(), 4, "التقديم ليس إصداراً")
            _login(self.client, "chief2")
            self.client.post(reverse("reports:correction_approve", args=[self.report.corrections.get().pk]))
        self.assertEqual(Notification.objects.filter(event_code=Event.REPORT_ISSUED).count(), 8, "التصحيح تنبيه مميَّز")

    def test_distribution_notifies_other_heads_only(self):
        from apps.reports import distribution as distribution_service
        from apps.reports.models import RecipientEntity

        pdf = pikepdf.new()
        pdf.add_blank_page(page_size=(72, 72))
        buffer = BytesIO()
        pdf.save(buffer)
        version = ReportVersion(report=self.report, version_no=1, created_by=self.head)
        version.file.save("v1.pdf", BytesIO(buffer.getvalue()), save=True)
        _login(self.client, "chief")
        self.client.post(
            reverse("reports:report_distribute", args=[self.report.pk]),
            {"recipient_entity": RecipientEntity.COMPLIANCE, "channel": "تسليم مباشر", "distributed_on": "2026-01-01"},
        )
        self.assertEqual(self._recipients(Event.REPORT_DISTRIBUTED), ["chief2"])

    def test_notification_failure_rolls_back_the_report_transition(self):
        self._state(ReportState.UNDER_REVIEW)
        _login(self.client, "chief")
        with mock.patch("apps.notifications.service.notify", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("reports:report_approve", args=[self.report.pk]))
        self.report.refresh_from_db()
        self.assertEqual(self.report.state, ReportState.UNDER_REVIEW)


class PlanNotificationTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.supervisor2 = make_user("planner2", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.sysadmin = make_user("sysadmin1", "sysadmin")
        self.auditee = make_user("auditee1", "auditee")
        self.gone = make_user("gone", "auditor")
        self.gone.is_active = False
        self.gone.save()
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        self.plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=self.supervisor)
        self.item = PlanItem.objects.create(
            annual_plan=self.plan, sequence=1, activity_name="نشاط", quarter="q1", linked_entity=self.entity,
            audit_type="technical", audit_method="desk", mandatory_reference=self.reference, created_by=self.supervisor,
        )

    def _recipients(self, event):
        return sorted(n.recipient.username for n in Notification.objects.filter(event_code=event))

    def test_internal_approval_is_broadcast_to_all_active_users_except_auditee_and_actor(self):
        _login(self.client, "chief")
        self.client.post(reverse("planning:plan_internal_approve", args=[self.plan.pk]))
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, "internally_approved")
        self.assertEqual(self._recipients(Event.PLAN_APPROVED), ["auditor1", "planner", "planner2", "sysadmin1"])

    def test_recording_the_decision_notifies_again_as_a_distinct_occurrence(self):
        _login(self.client, "chief")
        self.client.post(reverse("planning:plan_internal_approve", args=[self.plan.pk]))
        self.client.post(
            reverse("planning:plan_record_decision", args=[self.plan.pk]),
            {"external_decision_date": "2026-02-01", "external_decision_ref": "قرار 1"},
        )
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, "effective")
        self.assertEqual(Notification.objects.filter(event_code=Event.PLAN_APPROVED, recipient=self.auditor).count(), 2)

    def test_plan_approval_failure_rolls_back(self):
        _login(self.client, "chief")
        with mock.patch("apps.notifications.service.notify", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("planning:plan_internal_approve", args=[self.plan.pk]))
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, "draft")

    def test_operational_appendix_change_notifies_head_and_other_supervisors(self):
        self.plan.status = "internally_approved"
        self.plan.internal_approved_at = timezone.now()
        self.plan.internal_approved_by = self.head
        self.plan.save()
        _login(self.client, "planner")
        data = _item_post_data(self.entity, self.reference, sequence="1")
        data["activity_name"] = "نشاط معدَّل"
        data["change-change_reason"] = "تحديث النطاق بحسب الملحق التشغيلي"
        response = self.client.post(reverse("planning:item_edit", args=[self.plan.pk, self.item.pk]), data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._recipients(Event.PLAN_CHANGED), ["chief", "planner2"])
