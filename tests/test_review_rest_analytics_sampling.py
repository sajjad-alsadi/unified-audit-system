"""م-46، م-47: التحقق من إعادة الإنتاج يعيد الاختيار من المجتمع نفسه، ومعاملات العينة الإحصائية تُلزم حجماً أدنى (PRD M8-03، D-15)."""

import io
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.sampling import services
from apps.sampling.models import SamplingItem, SamplingMethod, SamplingRun
from apps.workpapers.evidence import compute_sha256

from tests.test_reports import _login_client
from tests.test_sampling import SamplingBaseCase, _csv_file


def _refs(count, prefix="TX"):
    return [f"{prefix}-{i:04d}" for i in range(1, count + 1)]


def _messages(response):
    return " ".join(str(m) for m in response.context["messages"])


class StatisticalRunCase(SamplingBaseCase):
    def _post_statistical(self, refs, sample_size, confidence="95", margin="5", size_method="cochran"):
        _login_client(self.client, "smp_head")
        return self.client.post(
            reverse("sampling:run_create", args=[self.engagement.pk]),
            {
                "method": "statistical",
                "community_file": _csv_file(refs),
                "population_source": "كشف",
                "sample_size": str(sample_size),
                "confidence_level": confidence,
                "margin_of_error": margin,
                "size_method": size_method,
            },
        )


class ReproduceFromPopulationTests(StatisticalRunCase):
    """م-46: زر إعادة الإنتاج يعيد الاختيار من ملف المجتمع المرفوع بالبذرة المخزّنة لا من العينة المخزّنة."""

    def setUp(self):
        super().setUp()
        self.refs = _refs(100)
        self._post_statistical(self.refs, 80)
        self.run = SamplingRun.objects.get()

    def _reproduce(self, file=None):
        _login_client(self.client, "smp_head")
        data = {} if file is None else {"community_file": file}
        return self.client.post(reverse("sampling:run_reproduce", args=[self.run.pk]), data, follow=True)

    def test_reproduce_requires_population_file(self):
        text = _messages(self._reproduce())
        self.assertNotIn("نفس العينة", text)
        self.assertIn("ملف المجتمع مطلوب", text)

    def test_same_population_reproduces_the_sample(self):
        self.assertIn("نفس العينة", _messages(self._reproduce(_csv_file(self.refs))))

    def test_different_population_file_is_rejected(self):
        text = _messages(self._reproduce(_csv_file(self.refs[:-1] + ["TX-9999"])))
        self.assertNotIn("نفس العينة", text)
        self.assertIn("بصمة", text)

    def test_stored_sample_not_derived_from_population_is_detected(self):
        """عينة متسقة داخلياً (بصمات صحيحة) لكنها ليست أول n من المجتمع بالبذرة: الفحص القديم كان ينجح."""
        refs = _refs(50, prefix="P")
        population = _csv_file(refs, name="p.csv")
        seed = "cd" * 16
        # أول خمسة في الملف مرتبة بالبصمة: متسقة مع البذرة لكنها ليست اختيار الخوارزمية من المجتمع كله
        convenient = sorted(refs[:5], key=lambda ref: (services.selection_hash(seed, ref), ref))
        run = SamplingRun.objects.create(
            engagement=self.engagement,
            method=SamplingMethod.STATISTICAL,
            population_source="كشف",
            population_count=len(refs),
            sample_size=5,
            seed=seed,
            confidence_level=Decimal("80"),
            margin_of_error=Decimal("50"),
            size_method="cochran",
            community_filename="p.csv",
            community_sha256=compute_sha256(population),
            executed_by=self.head,
        )
        SamplingItem.objects.bulk_create(
            [
                SamplingItem(run=run, item_ref=ref, selection_order=order, selection_hash=services.selection_hash(seed, ref))
                for order, ref in enumerate(convenient, start=1)
            ]
        )
        self.assertNotEqual([r for r, _h in services.select_sample(seed, refs, 5)], convenient)
        _login_client(self.client, "smp_head")
        response = self.client.post(
            reverse("sampling:run_reproduce", args=[run.pk]), {"community_file": _csv_file(refs, name="p.csv")}, follow=True
        )
        text = _messages(response)
        self.assertNotIn("نفس العينة", text)
        self.assertIn("يلزم مراجعة", text)

    def test_detail_page_offers_population_upload_for_reproduction(self):
        _login_client(self.client, "smp_head")
        response = self.client.get(reverse("sampling:run_detail", args=[self.run.pk]))
        self.assertContains(response, 'enctype="multipart/form-data"')
        self.assertContains(response, 'name="community_file"')


class MinimumSampleSizeTests(StatisticalRunCase):
    """م-47: الحجم الأدنى يُحسب من المعاملات المُدخلة ويُرفض الأصغر، والمعاملات تُفحص في مداها."""

    def test_cochran_minimum_with_finite_population_correction(self):
        # n0 = 1.96² × 0.25 / 0.05² ≈ 384.16؛ مع تصحيح المجتمع المحدود N=100 ← 80
        self.assertEqual(services.minimum_sample_size("cochran", Decimal("95"), Decimal("5"), 100), 80)
        self.assertEqual(services.minimum_sample_size("cochran", Decimal("95"), Decimal("5"), 100_000), 383)

    def test_attribute_minimum_zero_expected_deviation(self):
        # جداول العينات الخصائص بانحراف متوقع صفر: 95% ومعدل انحراف مقبول 5% ← 59
        self.assertEqual(services.minimum_sample_size("attribute", Decimal("95"), Decimal("5"), 1000), 59)
        self.assertEqual(services.minimum_sample_size("attribute", Decimal("95"), Decimal("5"), 30), 30)

    def test_fixed_size_still_has_to_support_the_stated_parameters(self):
        self.assertEqual(services.minimum_sample_size("fixed", Decimal("95"), Decimal("5"), 100), 80)

    def test_sample_of_three_for_95_5_is_refused(self):
        response = self._post_statistical(_refs(100), 3, size_method="fixed")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(SamplingRun.objects.exists())

    def test_sample_below_minimum_is_refused_with_the_minimum(self):
        response = self._post_statistical(_refs(100), 79)
        self.assertFalse(SamplingRun.objects.exists())
        response = self.client.get(response["Location"])
        self.assertIn("80", _messages(response))

    def test_sample_at_minimum_is_accepted(self):
        self._post_statistical(_refs(100), 80)
        run = SamplingRun.objects.get()
        self.assertEqual(run.sample_size, 80)

    def test_attribute_sample_below_table_size_is_refused(self):
        self._post_statistical(_refs(200), 58, size_method="attribute")
        self.assertFalse(SamplingRun.objects.exists())
        self._post_statistical(_refs(200), 59, size_method="attribute")
        self.assertEqual(SamplingRun.objects.count(), 1)

    def test_confidence_level_out_of_range_is_refused(self):
        for value in ("500", "100", "0", "-95", "49.99", "nan", "inf", "95.123", "abc"):
            with self.subTest(value=value):
                self._post_statistical(_refs(20), 20, confidence=value)
                self.assertFalse(SamplingRun.objects.exists())

    def test_margin_out_of_range_is_refused(self):
        for value in ("0", "-5", "50.01", "nan", "5.555"):
            with self.subTest(value=value):
                self._post_statistical(_refs(20), 20, margin=value)
                self.assertFalse(SamplingRun.objects.exists())

    def test_unknown_size_method_is_refused(self):
        self._post_statistical(_refs(20), 20, size_method="magic")
        self.assertFalse(SamplingRun.objects.exists())

    def test_service_refuses_small_sample_directly(self):
        with self.assertRaises(ValidationError):
            services.execute_run(
                self.head,
                self.engagement,
                method="statistical",
                population_file=_csv_file(_refs(100)),
                sample_size=3,
                population_source="كشف",
                confidence_level="95",
                margin_of_error="5",
                size_method="cochran",
            )
        self.assertFalse(SamplingRun.objects.exists())

    def test_audit_event_records_parameters_and_minimum(self):
        from apps.auditlog.models import AuditEvent

        self._post_statistical(_refs(100), 80)
        event = AuditEvent.objects.get(event_code="sampling_executed")
        self.assertEqual(event.detail["minimum_sample_size"], 80)
        self.assertEqual(event.detail["confidence_level"], "95")
        self.assertEqual(event.detail["margin_of_error"], "5")
        self.assertEqual(event.detail["size_method"], "cochran")


class AllRunsVisibleTests(StatisticalRunCase):
    """م-47: كل تشغيلات المهمة ظاهرة من صفحة العينة كي لا يُخفى تشغيل سابق أعيد بملف معدّل."""

    def test_detail_shows_count_of_runs_in_engagement_with_link(self):
        self._post_statistical(_refs(30), 30)
        self._post_statistical(_refs(31), 31)
        run = SamplingRun.objects.order_by("executed_at").first()
        _login_client(self.client, "smp_head")
        response = self.client.get(reverse("sampling:run_detail", args=[run.pk]))
        self.assertEqual(response.context["engagement_run_count"], 2)
        self.assertContains(response, reverse("sampling:run_list") + f"?engagement={self.engagement.pk}")
