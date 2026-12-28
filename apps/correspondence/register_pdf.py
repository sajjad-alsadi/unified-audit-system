"""كشف السجل PDF (docs/specs/correspondence.md §13): قراءة فقط، بلا رقم ولا ملف محفوظ. وحدث توليده يسجّله العرض قبل إرساله."""
import logging

from django.core.exceptions import ValidationError
from django.db.models import Exists, OuterRef
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.correspondence.access import linkable_engagements, visible_entries
from apps.correspondence.letters import LetterPdfError, render_on_paper
from apps.correspondence.models import Direction

logger = logging.getLogger(__name__)

TEMPLATE = "correspondence/register_pdf.html"
BOTH = "both"
MAX_ROWS = 2000
# نص الكتاب وملاحظات الوارد وأسبابه لا تُطبع، فلا تُقرأ لألفي قيد
UNPRINTED = ("body", "notes", "no_file_reason", "return_reason", "cancelled_reason", "close_reason", "reopen_reason")


def render_register_pdf(user, *, direction, date_from, date_to) -> tuple[bytes, int]:
    """(الملف، عدد قيوده) لما يراه المستخدم من المرقّم في الفترة بطرفيها، ومنه المؤرشف والملغى. و`direction` اتجاه أو `BOTH`.

    عربي دائماً. وما زاد على `MAX_ROWS` يُرفض، ويُعدّ من المرئي وحده. وكل خطأ في التوليد يصل `LetterPdfError`.
    """
    entries = _entries(user, direction, date_from, date_to)
    if len(entries) > MAX_ROWS:
        raise ValidationError(
            _("في هذه الفترة أكثر من %(limit)s قيد، وهو حد الكشف الواحد. ضيّق الفترة أو اختر اتجاهاً واحداً.") % {"limit": MAX_ROWS}
        )
    try:
        with translation.override("ar"):
            return render_on_paper(TEMPLATE, _context(user, entries, direction, date_from, date_to)), len(entries)
    except Exception as exc:
        logger.exception("register PDF generation failed")
        raise LetterPdfError("register PDF generation failed") from exc


def _entries(user, direction, date_from, date_to):
    """صفوف الكشف بقراءة واحدة، وزيادة صف واحد تكفي لمعرفة تجاوز الحد. ولا مسودة: لا تاريخ لما لا رقم له (قيد في القاعدة)."""
    entries = visible_entries(user).filter(dated_on__range=(date_from, date_to))
    if direction != BOTH:
        entries = entries.filter(direction=direction)
    in_scope = linkable_engagements(user).filter(pk=OuterRef("engagement_id"))
    entries = entries.annotate(shows_engagement=Exists(in_scope)).select_related("engagement").defer(*UNPRINTED)
    return list(entries.order_by("year", "number")[: MAX_ROWS + 1])


def _context(user, entries, direction, date_from, date_to):
    from apps.reports.pdf import printable_text  # هنا لا في الأعلى كما في `letters`

    rows = {value: [] for value in Direction if direction in (BOTH, value)}
    for entry in entries:
        rows[entry.direction].append({
            "reference": entry.reference,
            "dated_on": entry.dated_on,
            "party": printable_text(entry.party_display),
            "subject": printable_text(entry.printed_subject),
            "engagement": entry.engagement.engagement_number if entry.shows_engagement else "",
            "status": entry.get_status_display(),
        })
    return {
        "registers": [(value.label, rows[value]) for value in rows],
        "direction": direction,
        "date_from": date_from,
        "date_to": date_to,
        "count": len(entries),
        "generated_by": printable_text(user.full_name),
        "generated_at": timezone.localtime(),
    }
