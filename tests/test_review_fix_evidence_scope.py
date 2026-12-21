"""ع-07: لا كتابة في مهمة خارج نطاق المستخدم أو مكتملة أو محذوفة في العينات ومصفوفة المخاطر
والضوابط (تحليل المعاملات في test_review_fix_evidence_txn)، والقوائم مقصورة على النطاق، وفك الربط يتحقق من مهمة الرابط (PRD 9.1، 9.3)."""

from django.urls import reverse

from apps.engagements.models import Engagement, EngagementMember, EngagementStatus, next_sequence
from apps.rcm import services as rcm_services
from apps.rcm.models import EngagementControl, EngagementRisk, FindingControlLink
from apps.sampling.models import SamplingRun

from tests.test_rcm import RcmBaseCase
from tests.test_reports import _login_client
from tests.test_sampling import SamplingBaseCase, _csv_file


def _complete(engagement):
    Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.COMPLETED)


def _soft_delete(engagement):
    Engagement.objects.filter(pk=engagement.pk).update(is_deleted=True)


class SamplingScopeTests(SamplingBaseCase):
    def _run_data(self):
        return {
            "method": "judgmental",
            "community_file": _csv_file([f"TX-{i}" for i in range(1, 6)]),
            "population_source": "كشف",
            "sample_size": "5",
        }

    def _post(self, username):
        _login_client(self.client, username)
        return self.client.post(reverse("sampling:run_create", args=[self.engagement.pk]), self._run_data())

    def test_outsider_auditor_cannot_run_sample(self):
        response = self._post("smp_aud")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(SamplingRun.objects.exists())
        self.assertEqual(self.client.get(reverse("sampling:run_create", args=[self.engagement.pk])).status_code, 403)

    def test_member_cannot_run_sample_on_completed_engagement(self):
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        _complete(self.engagement)
        self.assertEqual(self._post("smp_aud").status_code, 403)
        self.assertFalse(SamplingRun.objects.exists())

    def test_deleted_engagement_is_not_found(self):
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        _soft_delete(self.engagement)
        self.assertEqual(self._post("smp_aud").status_code, 404)
        self.assertFalse(SamplingRun.objects.exists())

    def test_member_can_run_sample(self):
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        self.assertEqual(self._post("smp_aud").status_code, 302)
        self.assertEqual(SamplingRun.objects.count(), 1)

    def test_list_and_detail_hidden_from_outsider(self):
        self._post("smp_head")
        run = SamplingRun.objects.get()
        _login_client(self.client, "smp_aud")
        self.assertNotContains(self.client.get(reverse("sampling:run_list")), self.engagement.title_ar)
        self.assertEqual(self.client.get(reverse("sampling:run_detail", args=[run.pk])).status_code, 404)


class RcmScopeTests(RcmBaseCase):
    def setUp(self):
        super().setUp()
        self._approve()

    def _copy(self, username):
        _login_client(self.client, username)
        return self.client.post(
            reverse("rcm:copy_to_engagement", args=[self.version.pk]), {"engagement": self.engagement.pk}
        )

    def test_outsider_cannot_copy_matrix(self):
        self.assertEqual(self._copy("rcm_sup").status_code, 403)
        self.assertFalse(EngagementRisk.objects.exists())

    def test_member_cannot_copy_to_completed_engagement(self):
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        _complete(self.engagement)
        self.assertEqual(self._copy("rcm_sup").status_code, 403)
        self.assertFalse(EngagementRisk.objects.exists())

    def test_deleted_engagement_copy_rejected(self):
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        _soft_delete(self.engagement)
        self._copy("rcm_sup")
        self.assertFalse(EngagementRisk.objects.exists())

    def test_version_page_lists_only_writable_engagements(self):
        _login_client(self.client, "rcm_sup")
        response = self.client.get(reverse("rcm:version_detail", args=[self.version.pk]))
        self.assertEqual(list(response.context["engagements"]), [])

    def _copied_control(self):
        rcm_services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        return EngagementControl.objects.get(engagement=self.engagement)

    def test_outsider_cannot_link_finding(self):
        control = self._copied_control()
        finding = self._make_finding()
        _login_client(self.client, "rcm_aud")
        response = self.client.post(
            reverse("rcm:link_finding", args=[self.engagement.pk]), {"finding": finding.pk, "control": control.pk}
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(FindingControlLink.objects.exists())

    def test_outsider_cannot_unlink_finding(self):
        control = self._copied_control()
        link = rcm_services.link_finding(self.head, self._make_finding(), control)
        _login_client(self.client, "rcm_aud")
        response = self.client.post(reverse("rcm:unlink_finding", args=[self.engagement.pk]), {"link": link.pk})
        self.assertEqual(response.status_code, 403)
        self.assertTrue(FindingControlLink.objects.filter(pk=link.pk).exists())

    def test_unlink_rejects_link_from_another_engagement(self):
        control = self._copied_control()
        link = rcm_services.link_finding(self.head, self._make_finding(), control)
        other = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q1",
            plan_item=self.engagement.plan_item,
            division="it_audit",
            title_ar="مهمة أخرى",
            linked_entity=self.engagement.linked_entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=40,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=other, user=self.auditor)
        _login_client(self.client, "rcm_aud")
        response = self.client.post(reverse("rcm:unlink_finding", args=[other.pk]), {"link": link.pk})
        self.assertEqual(response.status_code, 404)
        self.assertTrue(FindingControlLink.objects.filter(pk=link.pk).exists())

    def test_member_can_unlink_in_own_engagement(self):
        control = self._copied_control()
        link = rcm_services.link_finding(self.head, self._make_finding(), control)
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        _login_client(self.client, "rcm_aud")
        response = self.client.post(reverse("rcm:unlink_finding", args=[self.engagement.pk]), {"link": link.pk})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(FindingControlLink.objects.filter(pk=link.pk).exists())
