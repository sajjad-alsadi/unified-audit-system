from unittest import mock

import csv
import hashlib
import io

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.sampling.models import SamplingItem, SamplingMethod, SamplingRun
from apps.sampling.services import (
    parse_population,
    select_sample,
    selection_hash,
)
from tests.base import make_user
from tests.test_reports import _login_client


def _csv_file(refs, name="community.csv"):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["item_ref"])
    for ref in refs:
        writer.writerow([ref])
    return SimpleUploadedFile(name, buffer.getvalue().encode("utf-8"), "text/csv")


class SamplingBaseCase(TestCase):
    def setUp(self):
        call_command("seed_roles", stdout=io.StringIO())
        self.head = make_user("smp_head", role_code="head")
        self.supervisor = make_user("smp_sup", role_code="supervisor")
        self.auditor = make_user("smp_aud", role_code="auditor")
        self.viewer = make_user("smp_view", role_code="viewer")
        self._make_engagement()

    def _make_engagement(self):
        from apps.engagements.models import Engagement, next_sequence
        from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
        from apps.universe.models import AuditableEntity

        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة", created_by=self.head)
        plan.status = "internally_approved"
        plan.internal_approved_at = timezone.now()
        plan.internal_approved_by = self.head
        plan.save()
        plan.external_decision_date = timezone.localdate()
        plan.external_decision_ref = "قرار"
        plan.external_decision_recorded_by = self.head
        plan.external_decision_recorded_at = timezone.now()
        plan.status = "effective"
        plan.save()
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق عينات",
            quarter="q1",
            linked_entity=AuditableEntity.objects.create(name_ar="قسم", entity_type="department"),
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=MandatoryReference.objects.get(code="iso_27001"),
            planned_hours=40,
            created_by=self.head,
            updated_by=self.head,
        )
        self.engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q1",
            plan_item=item,
            division="it_audit",
            title_ar="مهمة العينات",
            linked_entity=item.linked_entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=40,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )

    def _post_run(self, method="statistical", refs=None, sample_size="3", **extra):
        if refs is None:
            refs = [f"TX-{i:04d}" for i in range(1, 11)]
        data = {
            "method": method,
            "community_file": _csv_file(refs),
            "population_source": "نظام المبيعات — كشف نوفمبر",
            "sample_size": sample_size,
        }
        if method == "statistical":
            data.update(
                {
                    # م-47: الحجم 3 من 10 لا يسند ثقة 95% وهامش 5%؛ هذه القيم يسندها (الحد الأدنى 2)
                    "confidence_level": "80",
                    "margin_of_error": "50",
                    "size_method": "fixed",
                }
            )
        data.update(extra)
        _login_client(self.client, "smp_head")
        return self.client.post(
            reverse("sampling:run_create", args=[self.engagement.pk]), data, format="multipart"
        )


class PopulationParsingTests(SamplingBaseCase):
    def test_parses_csv_item_refs(self):
        refs = parse_population(_csv_file(["A-1", "A-2", "A-3"]))
        self.assertEqual(refs, ["A-1", "A-2", "A-3"])

    def test_parses_first_column_when_header_unknown(self):
        content = b"ID\nA-1\nA-2\n"
        refs = parse_population(SimpleUploadedFile("c.csv", content, "text/csv"))
        self.assertEqual(refs, ["A-1", "A-2"])

    def test_parses_arabic_excel_csv(self):
        """cp1256 (الافتراضي في Excel العربي): العنوان والمعرّفات العربية تُقرأ كما في UTF-8."""
        text = "الاسم,معرف العنصر\nأحمد,فاتورة-1\nسارة,فاتورة-2\n"
        for encoding in ("utf-8-sig", "cp1256", "utf-16"):
            with self.subTest(encoding=encoding):
                refs = parse_population(SimpleUploadedFile("c.csv", text.encode(encoding), "text/csv"))
                self.assertEqual(refs, ["فاتورة-1", "فاتورة-2"])

    def test_keeps_reading_carriage_return_lines(self):
        refs = parse_population(SimpleUploadedFile("c.csv", b"item_ref\rA-1\rA-2\r", "text/csv"))
        self.assertEqual(refs, ["A-1", "A-2"])

    def test_rejects_pan_in_cp1256_file(self):
        content = "معرف العنصر\n4111111111111111\n".encode("cp1256")
        with self.assertRaises(ValidationError) as caught:
            parse_population(SimpleUploadedFile("c.csv", content, "text/csv"))
        self.assertIn("PAN", str(caught.exception))

    def test_unparsable_csv_is_a_validation_error(self):
        content = b"item_ref\n" + b"A" * 200_000 + b"\n"
        with self.assertRaises(ValidationError):
            parse_population(SimpleUploadedFile("c.csv", content, "text/csv"))

    def test_rejects_empty_file(self):
        with self.assertRaises(ValidationError):
            parse_population(_csv_file([]))

    def test_rejects_duplicate_refs(self):
        with self.assertRaises(ValidationError):
            parse_population(_csv_file(["A-1", "A-1"]))

    def test_rejects_row_without_ref(self):
        content = b"item_ref\nA-1\n   \n"
        with self.assertRaises(ValidationError):
            parse_population(SimpleUploadedFile("c.csv", content, "text/csv"))

    def test_rejects_disallowed_extension(self):
        with self.assertRaises(ValidationError):
            parse_population(SimpleUploadedFile("c.exe", b"MZ", "application/octet-stream"))

    def test_rejects_oversize_file(self):
        big = b"item_ref\n" + b"A-1\n" * 3 + b"B" * (11 * 1024 * 1024)
        with self.assertRaises(ValidationError):
            parse_population(SimpleUploadedFile("c.csv", big, "text/csv"))

    def test_rejects_pan_in_community_file(self):
        content = "item_ref\n4111111111111111\n".encode()
        with self.assertRaises(ValidationError) as caught:
            parse_population(SimpleUploadedFile("c.csv", content, "text/csv"))
        self.assertIn("PAN", str(caught.exception))


class SelectionAlgorithmTests(SamplingBaseCase):
    def test_selection_hash_is_sha256_of_seed_plus_ref(self):
        digest = selection_hash("abc", "TX-1")
        self.assertEqual(digest, hashlib.sha256(b"abcTX-1").hexdigest())

    def test_same_seed_same_population_same_sample(self):
        refs = [f"TX-{i:04d}" for i in range(1, 101)]
        first = select_sample("seed-1", refs, 10)
        second = select_sample("seed-1", refs, 10)
        self.assertEqual(first, second)

    def test_different_seed_changes_sample(self):
        refs = [f"TX-{i:04d}" for i in range(1, 101)]
        first = select_sample("seed-1", refs, 10)
        second = select_sample("seed-2", refs, 10)
        self.assertNotEqual([ref for ref, _ in first], [ref for ref, _ in second])

    def test_returns_first_n_in_hash_order(self):
        refs = ["B", "A", "C"]
        chosen = select_sample("s", refs, 2)
        expected = sorted(refs, key=lambda ref: (selection_hash("s", ref), ref))[:2]
        self.assertEqual([ref for ref, _ in chosen], expected)

    def test_rejects_size_beyond_population(self):
        with self.assertRaises(ValidationError):
            select_sample("s", ["A-1"], 2)

    def test_rejects_missing_seed(self):
        with self.assertRaises(ValidationError):
            select_sample("", ["A-1"], 1)


class ExecuteRunTests(SamplingBaseCase):
    def test_statistical_run_persists_selection_and_seed(self):
        response = self._post_run()
        self.assertEqual(response.status_code, 302)
        run = SamplingRun.objects.get()
        self.assertEqual(run.method, SamplingMethod.STATISTICAL)
        self.assertEqual(run.population_count, 10)
        self.assertEqual(run.sample_size, 3)
        self.assertEqual(len(run.seed), 32)
        self.assertEqual(run.algorithm_version, "v1")
        self.assertEqual(run.items.count(), 3)
        refs = [item.item_ref for item in run.items.order_by("selection_order")]
        expected = [ref for ref, _ in select_sample(run.seed, [f"TX-{i:04d}" for i in range(1, 11)], 3)]
        self.assertEqual(refs, expected)
        for item in run.items.all():
            self.assertEqual(item.selection_hash, selection_hash(run.seed, item.item_ref))

    @mock.patch("apps.sampling.services.secrets.token_hex", return_value="ab" * 16)
    def test_run_is_reproducible_from_stored_seed(self, _mocked):
        self._post_run()
        run = SamplingRun.objects.get()
        refs = [item.item_ref for item in run.items.order_by("selection_order")]
        again = [ref for ref, _ in select_sample(run.seed, [f"TX-{i:04d}" for i in range(1, 11)], 3)]
        self.assertEqual(refs, again)

    def test_statistical_requires_explicit_statistics_d15(self):
        response = self._post_run(confidence_level="", margin_of_error="", size_method="")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(SamplingRun.objects.exists())

    def test_judgmental_run_takes_whole_file_without_seed(self):
        response = self._post_run(method="judgmental", refs=["J-1", "J-2", "J-3", "J-4"], sample_size="9")
        self.assertEqual(response.status_code, 302)
        run = SamplingRun.objects.get()
        self.assertEqual(run.method, SamplingMethod.JUDGMENTAL)
        self.assertEqual(run.seed, "")
        self.assertEqual(run.sample_size, 4)
        self.assertEqual(run.items.count(), 4)

    def test_run_is_immutable_and_append_only(self):
        self._post_run()
        run = SamplingRun.objects.get()
        with self.assertRaises(ValidationError):
            run.sample_size = 99
            run.save()
        with self.assertRaises(ValidationError):
            run.delete()

    def test_unique_community_file_per_engagement(self):
        self._post_run()
        self._post_run()
        self.assertEqual(SamplingRun.objects.count(), 1)

    def test_audit_event_recorded(self):
        from apps.auditlog.models import AuditEvent

        self._post_run()
        self.assertTrue(
            AuditEvent.objects.filter(event_code="sampling_executed").exists()
        )


class SamplingViewTests(SamplingBaseCase):
    def test_create_requires_sampling_execute(self):
        _login_client(self.client, "smp_view")
        response = self.client.get(
            reverse("sampling:run_create", args=[self.engagement.pk])
        )
        self.assertEqual(response.status_code, 403)

    def test_head_supervisor_auditor_can_execute(self):
        from apps.engagements.models import EngagementMember

        # تنفيذ العينة لفريق المهمة ضمن النطاق (ع-07)
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        for username in ("smp_head", "smp_sup", "smp_aud"):
            _login_client(self.client, username)
            response = self.client.get(
                reverse("sampling:run_create", args=[self.engagement.pk])
            )
            self.assertEqual(response.status_code, 200, username)

    def test_detail_visible_to_execute_holders(self):
        from apps.engagements.models import EngagementMember

        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)  # ع-07: النطاق
        self._post_run()
        run = SamplingRun.objects.get()
        _login_client(self.client, "smp_aud")
        response = self.client.get(reverse("sampling:run_detail", args=[run.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "TX-")

    def test_detail_denied_to_viewer(self):
        self._post_run()
        run = SamplingRun.objects.get()
        _login_client(self.client, "smp_view")
        response = self.client.get(reverse("sampling:run_detail", args=[run.pk]))
        self.assertEqual(response.status_code, 403)

    def test_run_list_renders_for_authorized_roles(self):
        # انحدار: القالب كان يستدعي مساراً غير موجود (reports:kpis) فتعيد الصفحة 500 لكل من يملك الصلاحية
        for username in ("smp_head", "smp_sup", "smp_aud"):
            _login_client(self.client, username)
            self.assertEqual(self.client.get(reverse("sampling:run_list")).status_code, 200, f"{username} بلا بيانات")
        self._post_run()
        _login_client(self.client, "smp_head")
        response = self.client.get(reverse("sampling:run_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("reports:kpi_dashboard"))

    def test_auditee_isolated_from_sampling(self):
        make_user("smp_auditee", role_code="auditee")
        self._post_run()
        run = SamplingRun.objects.get()
        _login_client(self.client, "smp_auditee")
        for url in (
            reverse("sampling:run_list"),
            reverse("sampling:run_detail", args=[run.pk]),
        ):
            response = self.client.get(url)
            self.assertIn(response.status_code, (302, 403), url)
        _login_client(self.client, "smp_auditee")
        response = self.client.get(reverse("sampling:run_create", args=[self.engagement.pk]))
        self.assertIn(response.status_code, (302, 403))

    def test_reproduce_reports_match(self):
        self._post_run()
        run = SamplingRun.objects.get()
        _login_client(self.client, "smp_head")
        # م-46: التحقق يعيد الاختيار من ملف المجتمع الأصلي لا من العينة المخزّنة
        response = self.client.post(
            reverse("sampling:run_reproduce", args=[run.pk]),
            {"community_file": _csv_file([f"TX-{i:04d}" for i in range(1, 11)])},
            follow=True,
        )
        messages_text = " ".join(str(m) for m in response.context["messages"])
        self.assertIn("نفس العينة", messages_text)

    def test_engagement_page_links_to_sampling(self):
        _login_client(self.client, "smp_head")
        response = self.client.get(
            reverse("engagements:engagement_detail", args=[self.engagement.pk])
        )
        self.assertContains(response, reverse("sampling:run_create", args=[self.engagement.pk]))
