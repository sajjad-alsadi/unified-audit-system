"""مولّد رسوم KPI بصيغة SVG (M7-02).

دوال نقية تعيد SVG نصياً بلوحة ألوان مُمرَّرة: لوحة الواجهة بقيم
`var(--…)` من `tokens.css` (بلا hex ولا `style=`)، ولوحة PDF بقيم قالب
`templates_pdf` المستقل. الناتج SafeString (م-42): كل نص أو رقم مُدخل يمر عبر `_esc`،
فيُدرج الرسم في قالبي الواجهة وPDF دون تهريب مزدوج. كل رسم يحقن `data-value` لأرقامه لضمان تطابقها
مع الجدول البديل والتصدير (نفس دالة الحساب)، ويحقن `data-value="none"`
للنقاط غائبة القيمة.
"""

from html import escape

from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _

WIDTH = 480
HEIGHT = 260
MARGIN = {"top": 28, "right": 20, "bottom": 44, "left": 20}

UI_PALETTE = {
    "text": "var(--color-text)",
    "muted": "var(--muted-foreground)",
    "grid": "var(--border-soft)",
    "series": "var(--color-primary)",
    "series_alt": "var(--color-accent)",
    "background": "var(--color-surface)",
    "font": "var(--font-sans)",
}

PDF_PALETTE = {
    "text": "#1f2933",
    "muted": "#52606d",
    "grid": "#9fb3c8",
    "series": "#127d8e",
    "series_alt": "#5bc2d1",
    "background": "#ffffff",
    "font": "'Noto Naskh Arabic', serif",
}


def _esc(value):
    return escape(str(value), quote=True)


def _fmt(value):
    if value is None:
        return "—"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _open(chart_id, title, description, palette):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'width="{WIDTH}" height="{HEIGHT}" role="img" '
        f'aria-labelledby="{_esc(chart_id)}-t {_esc(chart_id)}-d" '
        f'font-family="{_esc(palette["font"])}">'
        f'<title id="{_esc(chart_id)}-t">{_esc(title)}</title>'
        f'<desc id="{_esc(chart_id)}-d">{_esc(description)}</desc>'
        f'<rect x="0" y="0" width="{WIDTH}" height="{HEIGHT}" fill="{palette["background"]}"/>'
    )


def _x_positions(count, rtl):
    """مراكز الفئات؛ أول عنصر من اليمين في RTL ومن اليسار في LTR."""
    inner_left = MARGIN["left"]
    inner_right = WIDTH - MARGIN["right"]
    usable = inner_right - inner_left
    step = usable / count if count else 0
    centers = [inner_left + step * (index + 0.5) for index in range(count)]
    return list(reversed(centers)) if rtl else centers


def bar_chart(*, chart_id, title, description, items, palette, rtl=True, value_suffix=""):
    """أعمدة لسلسلة [(تسمية، قيمة)]؛ القيم رقمية أو None (تُعرض «—»)."""
    parts = [_open(chart_id, title, description, palette)]
    if not items:
        parts.append(
            f'<text x="{WIDTH / 2}" y="{HEIGHT / 2}" text-anchor="middle" '
            f'fill="{palette["muted"]}" font-size="13">{_esc(empty_note())}</text>'
        )
        parts.append("</svg>")
        return mark_safe("".join(parts))  # noqa: S308 — كل نص مُدخل يمر عبر _esc
    values = [value for _, value in items if value is not None]
    max_value = max(values, default=0)
    plot_top = MARGIN["top"]
    plot_bottom = HEIGHT - MARGIN["bottom"]
    plot_height = plot_bottom - plot_top
    baseline_y = plot_bottom
    parts.append(
        f'<line x1="{MARGIN["left"]}" y1="{baseline_y}" x2="{WIDTH - MARGIN["right"]}" '
        f'y2="{baseline_y}" stroke="{palette["grid"]}" stroke-width="1"/>'
    )
    centers = _x_positions(len(items), rtl)
    bar_width = min(56.0, (WIDTH - MARGIN["left"] - MARGIN["right"]) / max(len(items), 1) * 0.6)
    for (label, value), center in zip(items, centers):
        if value is None:
            parts.append(
                f'<text x="{center}" y="{plot_top + 12}" text-anchor="middle" '
                f'fill="{palette["muted"]}" font-size="12">—</text>'
            )
        else:
            bar_height = (value / max_value * plot_height) if max_value else 0
            bar_height = max(bar_height, 2) if value else 0
            parts.append(
                f'<rect x="{center - bar_width / 2}" y="{baseline_y - bar_height}" '
                f'width="{bar_width}" height="{bar_height}" fill="{palette["series"]}" '
                f'data-value="{_esc(value)}"/>'
            )
            label_y = baseline_y - bar_height - 6
            if label_y < plot_top + 10:
                label_y = plot_top + 10
            parts.append(
                f'<text x="{center}" y="{label_y}" text-anchor="middle" '
                f'fill="{palette["text"]}" font-size="12">'
                f'{_esc(_fmt(value) + value_suffix)}</text>'
            )
        parts.append(
            f'<text x="{center}" y="{baseline_y + 16}" text-anchor="middle" '
            f'fill="{palette["muted"]}" font-size="11">{_esc(_truncate(label))}</text>'
        )
    parts.append("</svg>")
    return mark_safe("".join(parts))  # noqa: S308 — كل نص مُدخل يمر عبر _esc


def line_chart(*, chart_id, title, description, points, palette, rtl=True, value_suffix=""):
    """خط لسلسلة [(تسمية، قيمة)]؛ None يقطع الخط (فجوة) ويُعلَّم data-value="none"."""
    parts = [_open(chart_id, title, description, palette)]
    if not points:
        parts.append(
            f'<text x="{WIDTH / 2}" y="{HEIGHT / 2}" text-anchor="middle" '
            f'fill="{palette["muted"]}" font-size="13">{_esc(empty_note())}</text>'
        )
        parts.append("</svg>")
        return mark_safe("".join(parts))  # noqa: S308 — كل نص مُدخل يمر عبر _esc
    values = [value for _, value in points if value is not None]
    max_value = max(values, default=0)
    plot_top = MARGIN["top"] + 8
    plot_bottom = HEIGHT - MARGIN["bottom"]
    plot_height = plot_bottom - plot_top
    baseline_y = plot_bottom
    parts.append(
        f'<line x1="{MARGIN["left"]}" y1="{baseline_y}" x2="{WIDTH - MARGIN["right"]}" '
        f'y2="{baseline_y}" stroke="{palette["grid"]}" stroke-width="1"/>'
    )
    centers = _x_positions(len(points), rtl)
    coords = []
    for (label, value), center in zip(points, centers):
        if value is None:
            coords.append(None)
            parts.append(
                f'<circle cx="{center}" cy="{plot_top + 6}" r="3" fill="none" '
                f'stroke="{palette["muted"]}" stroke-dasharray="2 2" data-value="none"/>'
            )
            parts.append(
                f'<text x="{center}" y="{plot_top + 24}" text-anchor="middle" '
                f'fill="{palette["muted"]}" font-size="11">—</text>'
            )
        else:
            y = baseline_y - (value / max_value * plot_height if max_value else 0)
            coords.append((center, y))
            parts.append(
                f'<circle cx="{center}" cy="{y}" r="4" fill="{palette["series"]}" '
                f'data-value="{_esc(value)}"/>'
            )
            parts.append(
                f'<text x="{center}" y="{y - 8}" text-anchor="middle" '
                f'fill="{palette["text"]}" font-size="12">'
                f'{_esc(_fmt(value) + value_suffix)}</text>'
            )
        parts.append(
            f'<text x="{center}" y="{baseline_y + 16}" text-anchor="middle" '
            f'fill="{palette["muted"]}" font-size="11">{_esc(_truncate(label))}</text>'
        )
    segments = []
    run = []
    for coord in coords:
        if coord is None:
            if len(run) > 1:
                segments.append(run)
            run = []
        else:
            run.append(coord)
    if len(run) > 1:
        segments.append(run)
    for segment in segments:
        points_attr = " ".join(f"{x},{y}" for x, y in segment)
        parts.append(
            f'<polyline points="{points_attr}" fill="none" stroke="{palette["series"]}" '
            'stroke-width="2"/>'
        )
    parts.append("</svg>")
    return mark_safe("".join(parts))  # noqa: S308 — كل نص مُدخل يمر عبر _esc


def _truncate(label, limit=16):
    text = str(label)
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def empty_note():
    return _("لا بيانات ضمن الفترة المحددة.")
