"""م-39 و م-40 و ن-16: المؤشرات تطابق مسمياتها وتُحسب بحدود الفترة المختارة وبعدد محدود من الاستعلامات."""
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.findings.models import Finding, Severity, Status
from apps.reports import services
from apps.reports.services import _aware
from tests.test_reports import ReportsBase


class KpiBase(ReportsBase):
    _number = 0

    def _f(self, opened, closed=None, status=None, **fields):
        KpiBase._number += 1
        if status is None:
            status = Status.CLOSED if closed else Status.IN_TREATMENT
        finding = self._make_finding(finding_number=KpiBase._number, status=status, opened=opened, closed=closed)
        if fields:
            Finding.objects.filter(pk=finding.pk).update(**fields)
        return finding

    def _perf(self, year, quarter=None):
        return {kpi["key"]: kpi for kpi in services.compute_kpis(year=year, quarter=quarter)["performance"]}

    def _reg(self, year, quarter=None):
        return {kpi["key"]: kpi for kpi in services.compute_kpis(year=year, quarter=quarter)["regulatory"]}


class ClosureRateTests(KpiBase):
    def test_denominator_is_open_at_start_plus_opened_during_period(self):
        # أُغلقت في سنة سابقة: لا تدخل مقام 2026.
        self._f(_aware(2024, 5, 1), _aware(2025, 3, 1))
        # مفتوحة منذ 2025 ولا تزال.
        self._f(_aware(2025, 6, 1))
        # فُتحت وأُغلقت خلال 2026.
        self._f(_aware(2026, 2, 1), _aware(2026, 4, 1))
        closure = self._perf(2026)["closure_rate"]
        self.assertEqual((closure["numerator"], closure["denominator"], closure["value"]), (1, 2, 50))

    def test_upper_bound_excludes_first_instant_of_next_year(self):
        self._f(_aware(2026, 3, 1), _aware(2027, 1, 1))
        closure = self._perf(2026)["closure_rate"]
        self.assertEqual(closure["numerator"], 0)
        avg = self._perf(2026)["avg_closure_days"]
        self.assertEqual(avg["numerator"], 0)


class KpiSemanticsTests(KpiBase):
    def test_draft_findings_are_not_counted_as_open(self):
        self._f(_aware(2026, 3, 1), status=Status.DRAFT, is_material=True)
        self.assertEqual(self._reg(2026)["material_open"]["value"], 0)
        self.assertEqual(self._perf(2026)["closure_rate"]["denominator"], 0)

    def test_regulatory_kpis_are_measured_at_end_of_selected_period(self):
        # جوهرية فُتحت في 2025 وأُغلقت في 2026: مفتوحة بنهاية 2025، لا في 2026.
        self._f(_aware(2025, 6, 1), _aware(2026, 5, 1), is_material=True)
        # جوهرية فُتحت في نوفمبر 2026: لا تخص 2025.
        self._f(_aware(2026, 11, 1), is_material=True)
        self.assertEqual(self._reg(2025)["material_open"]["value"], 1)
        self.assertEqual(self._reg(2026)["material_open"]["value"], 1)
        self.assertEqual(self._reg(2026, "q1")["material_open"]["value"], 1)
        self.assertEqual(self._reg(2026, "q2")["material_open"]["value"], 0)

    def test_quarter_scopes_closure_rate(self):
        self._f(_aware(2026, 1, 10), _aware(2026, 5, 10))
        self.assertEqual(self._perf(2026, "q1")["closure_rate"]["numerator"], 0)
        self.assertEqual(self._perf(2026, "q2")["closure_rate"]["numerator"], 1)
        self.assertEqual(self._perf(2026, "q3")["closure_rate"]["denominator"], 0)

    def test_high_severity_trend_counts_open_high_and_critical_at_quarter_end(self):
        # حرجة مفتوحة منذ 2025: تُعدّ في كل ربع.
        self._f(_aware(2025, 6, 1), severity=Severity.CRITICAL)
        # عالية فُتحت في فبراير وأُغلقت في مايو: تُعدّ في الربع الأول فقط.
        self._f(_aware(2026, 2, 1), _aware(2026, 5, 1), severity=Severity.HIGH)
        # متوسطة: لا تُعدّ.
        self._f(_aware(2026, 2, 1), severity=Severity.MEDIUM, is_material=False)
        series = self._perf(2026)["high_severity_trend"]["series"]
        self.assertEqual([point["count"] for point in series], [2, 1, 1, 1])


class KpiQueryBudgetTests(KpiBase):
    def test_compute_kpis_uses_bounded_queries(self):
        for month in range(1, 13):
            self._f(_aware(2026, month, 1), severity=Severity.HIGH, is_material=True)
        with CaptureQueriesContext(connection) as ctx:
            services.compute_kpis(year=2026, quarter="q2")
        self.assertLessEqual(len(ctx.captured_queries), 6)

    def test_periodic_summary_uses_bounded_queries(self):
        with CaptureQueriesContext(connection) as ctx:
            services.compute_periodic_review_summary(2026)
        self.assertLessEqual(len(ctx.captured_queries), 6)
