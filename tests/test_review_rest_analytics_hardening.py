"""ن-45: معرّفات UUID غير صالحة لا تعطي 500، وأرقام نسخ المصفوفة لا تتصادم، وواجهة لإضافة إجراءات الاختبار،
وثبات العينات لا يُتجاوز عبر QuerySet (PRD M8-01/03، D-15، D-17)."""

from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.engagements.models import EngagementMember
from apps.rcm import services
from apps.rcm.models import RcmTemplateVersion, RcmTestProcedure
from apps.sampling.models import SamplingItem, SamplingRun

from tests.test_rcm import RcmBaseCase
from tests.test_reports import _login_client
from tests.test_sampling import SamplingBaseCase


class RcmInvalidUuidTests(RcmBaseCase):
    def setUp(self):
        super().setUp()
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        _login_client(self.client, "rcm_sup")

    def test_link_views_with_bad_ids_redirect_with_message(self):
        for name, data in (
            ("rcm:link_work_procedure", {"work_procedure": "x", "rcm_procedure": "y"}),
            ("rcm:link_finding", {"finding": "bad", "control": "bad"}),
        ):
            with self.subTest(view=name):
                response = self.client.post(reverse(name, args=[self.engagement.pk]), data)
                self.assertEqual(response.status_code, 302)

    def test_version_edit_with_bad_child_ids_is_404_not_500(self):
        for data in (
            {"kind": "control", "risk_id": "not-a-uuid", "sequence": "1", "title_ar": "ض"},
            {"kind": "procedure", "control_id": "not-a-uuid", "sequence": "1", "description": "إ"},
        ):
            with self.subTest(kind=data["kind"]):
                response = self.client.post(reverse("rcm:version_edit", args=[self.version.pk]), data)
                self.assertEqual(response.status_code, 404)


class RcmVersionNumberTests(RcmBaseCase):
    def test_second_draft_from_same_approved_version_gets_next_free_number(self):
        self._approve()
        first = services.new_draft_from(self.version, self.supervisor)
        second = services.new_draft_from(self.version, self.supervisor)
        self.assertEqual((first.version_no, second.version_no), (2, 3))
        self.assertEqual(RcmTemplateVersion.objects.filter(template=self.template).count(), 3)


class RcmProcedureUiTests(RcmBaseCase):
    def test_draft_page_offers_procedure_form_that_adds_procedure(self):
        risk = services.add_risk(self.supervisor, self.version, 1, "خطر")
        control = services.add_control(self.supervisor, risk, 1, "ضابط")
        _login_client(self.client, "rcm_sup")
        page = self.client.get(reverse("rcm:version_detail", args=[self.version.pk]))
        # النموذج خارج خلية الجدول بقائمة ضوابط الخطر (حارس form_in_cell).
        self.assertContains(page, 'name="control_id"')
        self.assertContains(page, '<option value="%s">' % control.pk)
        response = self.client.post(
            reverse("rcm:version_edit", args=[self.version.pk]),
            {"kind": "procedure", "control_id": str(control.pk), "sequence": "1", "description": "اختبار العينة"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(RcmTestProcedure.objects.filter(control=control, description="اختبار العينة").exists())


class SamplingAppendOnlyQuerySetTests(SamplingBaseCase):
    def test_queryset_update_and_delete_are_refused(self):
        self._post_run()
        run = SamplingRun.objects.get()
        with self.assertRaises(ValidationError):
            SamplingRun.objects.filter(pk=run.pk).update(sample_size=1)
        with self.assertRaises(ValidationError):
            SamplingRun.objects.filter(pk=run.pk).delete()
        with self.assertRaises(ValidationError):
            SamplingItem.objects.filter(run=run).update(item_ref="X")
        with self.assertRaises(ValidationError):
            SamplingItem.objects.filter(run=run).delete()
        item = SamplingItem.objects.filter(run=run).first()
        with self.assertRaises(ValidationError):
            item.delete()
        item.item_ref = "changed"
        with self.assertRaises(ValidationError):
            item.save()
        self.assertEqual(SamplingRun.objects.get().sample_size, run.sample_size)
