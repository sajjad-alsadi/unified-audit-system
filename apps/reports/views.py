from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.permissions import require_permission
from apps.planning.models import Quarter
from apps.reports.models import PeriodicReport
from apps.reports.services import compute_kpis

REGULATORY_LABELS = {
    "regulatory_unprocessed": _("ملاحظات الجهة الرقابية غير المعالجة"),
    "material_open": _("الملاحظات الجوهرية المفتوحة"),
    "aml_material_open": _("قصور AML/CFT الجوهري"),
    "aml_minor_open": _("ضعف التوثيق غير الجوهري (AML/CFT)"),
}

REGULATORY_HINTS = {
    "regulatory_unprocessed": _("الحد: صفر"),
    "material_open": _("الحد: 3 حالات، وعمر أي منها ≤ 30 يوماً"),
    "aml_material_open": _("غير مقبول"),
    "aml_minor_open": _("الحد: 3 حالات خلال 30 يوماً"),
}

PERFORMANCE_LABELS = {
    "closure_rate": _("نسبة إغلاق الملاحظات"),
    "avg_closure_days": _("متوسط مدة الإغلاق"),
    "repeat_rate": _("تكرار الملاحظات"),
    "plan_compliance": _("الالتزام بالخطة"),
    "high_severity_trend": _("ملاحظات عالية الخطورة — الاتجاه الربعي"),
}


def _regulatory_cards(regulatory):
    cards = []
    for kpi in regulatory:
        hint = REGULATORY_HINTS[kpi["key"]]
        if "extra" in kpi:
            hint = f"{hint} — {kpi['extra']} يوماً"
        cards.append(
            {
                "label": REGULATORY_LABELS[kpi["key"]],
                "value": kpi["value"],
                "hint": hint,
                "tone": None if kpi["ok"] else "danger",
            }
        )
    return cards


def _performance_cards(performance):
    cards = []
    for kpi in performance:
        key = kpi["key"]
        label = PERFORMANCE_LABELS[key]
        if key == "high_severity_trend":
            series_text = " · ".join(f"{entry['quarter'].upper()}: {entry['count']}" for entry in kpi["series"])
            cards.append(
                {
                    "label": label,
                    "value": series_text,
                    "hint": _("الهدف: اتجاه تنازلي"),
                    "tone": None if kpi["ok"] else "danger",
                }
            )
            continue
        value = kpi["value"]
        if value is None:
            display = "—"
        elif key in {"closure_rate", "repeat_rate", "plan_compliance"}:
            display = f"{value}%"
        else:
            display = f"{value} يوماً"
        numerator = kpi.get("numerator")
        denominator = kpi.get("denominator")
        hint = ""
        if numerator is not None and denominator is not None:
            hint = f"{numerator} / {denominator}"
        cards.append(
            {
                "label": label,
                "value": display,
                "hint": hint,
                "tone": None if kpi["ok"] else "danger",
            }
        )
    return cards


@login_required
@require_permission("reports.view_all")
def kpi_dashboard(request):
    year = request.GET.get("year")
    try:
        year = int(year)
    except (TypeError, ValueError):
        year = timezone.localdate().year
    quarter = request.GET.get("quarter")
    if quarter not in Quarter.values:
        quarter = None
    kpis = compute_kpis(year=year, quarter=quarter)
    return render(
        request,
        "reports/kpi_dashboard.html",
        {
            "kpis": kpis,
            "regulatory_cards": _regulatory_cards(kpis["regulatory"]),
            "performance_cards": _performance_cards(kpis["performance"]),
            "selected_year": year,
            "selected_quarter": quarter,
            "year_options": range(timezone.localdate().year - 2, timezone.localdate().year + 2),
            "quarter_options": Quarter.choices,
        },
    )


@login_required
@require_permission("reports.view_all")
def report_list(request):
    reports = PeriodicReport.objects.select_related("engagement").order_by("-period_year", "-report_number")
    return render(
        request,
        "reports/report_list.html",
        {"reports": reports},
    )
