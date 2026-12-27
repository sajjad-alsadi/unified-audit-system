"""ما تشترك فيه خدمات القيود: قفل المهمة والقيد، وفحص النص والسبب، وحدث القيد (docs/specs/correspondence.md §9 و§10)."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils.text import Truncator
from django.utils.translation import gettext as _

from apps.auditlog import service as auditlog
from apps.core.parsing import normalize_digits
from apps.correspondence.access import linkable_engagements, visible_entries
from apps.correspondence.models import Classification, Entry, Status
from apps.workpapers.evidence import contains_pan

MAX_REASON_LENGTH = 1000


def locked_engagement(user, engagement, field=None):
    """المهمة مقفلة إن كانت في نطاق المستخدم؛ والرفض نفسه لما هو خارجه ولما لا وجود له."""
    if engagement is None:
        return None
    message = _("المهمة غير موجودة أو خارج نطاقك.")
    try:
        locked = (
            linkable_engagements(user).select_for_update(of=("self",)).filter(pk=getattr(engagement, "pk", engagement)).first()
        )
    except ValidationError:  # معرّف ليس UUID
        locked = None
    if locked is None:
        raise ValidationError({field: message} if field else message)
    return locked


def locked_entry(user, entry_id, **filters):
    """القيد المرئي مقفلاً وبحالته الآن، أو 404."""
    return get_object_or_404(visible_entries(user).filter(**filters).select_for_update(of=("self",)), pk=entry_id)


def locked_letters(*conditions, **filters):
    """قيود غير محذوفة مقفلة بترتيب إنشائها."""
    rows = Entry.objects.select_for_update(of=("self",)).filter(*conditions, is_deleted=False, **filters)
    return list(rows.order_by("created_at", "pk"))


def archived_message():
    return _("هذا القيد مؤرشف، فهو للقراءة فقط. يعيد فتحه مدير القسم أو معاونه بسبب.")


def refuse_archived(entry):
    """يُستدعى على الصف المقفل قبل كل تغيير، فصفحة فُتحت قبل منتصف ليل رأس السنة تُرفض بسبب واضح."""
    if entry.is_archived:
        raise ValidationError(archived_message())


def changed_links_message():
    """ما قُرئ بلا قفل لمعرفة ما يُقفل قبل القيد تغيّر قبل قفله. ولا يُسمّى ما تغيّر: قد لا يراه الفاعل."""
    return _("تغيّرت ارتباطات القيد أثناء الإجراء؛ أعد المحاولة.")


def is_preparer(user, entry) -> bool:
    """من سجّل القيد أو أنشأه، أو شارك في إعداد محتواه؛ والوارد لا مشاركين له."""
    return entry.created_by_id == user.pk or entry.participants.filter(user=user).exists()


def reset_to_draft(entry):
    """يعيد الكتاب المقفل إلى مسودة ويمسح مراجعته في الذاكرة؛ يحفظه المستدعي."""
    entry.status = Status.DRAFT
    entry.review_requested_from = entry.reviewed_by = entry.reviewed_at = None
    entry.review_fingerprint = ""


def entry_label(entry) -> str:
    """القيد في قائمة اختيار: رقمه وموضوعه."""
    return f"{entry.reference} · {Truncator(entry.printed_subject).chars(80)}"


def card_number_message():
    return _("النص يحتوي رقم بطاقة كاملاً؛ احذفه أو قنّعه.")


def card_number_errors(entry, text_fields) -> dict:
    """{الحقل: الرسالة} لكل نص فيه رقم بطاقة كامل، كما هو الآن على القيد."""
    return {field: card_number_message() for field in text_fields if contains_pan(getattr(entry, field))}


def validate_entry(entry, text_fields, errors, exclude=()):
    """يضيف إلى `errors` نصاً فيه رقم بطاقة وقيمة لا يقبلها حقلها، ويرفعها كلها معاً باسم حقلها."""
    errors.update(card_number_errors(entry, text_fields))
    try:
        entry.clean_fields(exclude=["created_by", "engagement", *exclude, *errors])
    except ValidationError as error:
        errors.update(error.message_dict)
    if errors:
        raise ValidationError(errors)


def clean_text(value, digits=False):
    value = (value or "").strip()
    return normalize_digits(value) if digits else value


def clean_reason(value, required):
    value = clean_text(value)
    if not value:
        raise ValidationError(required)
    if len(value) > MAX_REASON_LENGTH:
        raise ValidationError(_("السبب أطول من 1000 حرف."))
    if contains_pan(value):
        raise ValidationError(card_number_message())
    return value


def field_changes(entry, old):
    """{الحقل: [القديم، الجديد]} لما تغيّر عن `old`، بقيم تصلح لحدث التدقيق."""
    return {
        field: [_plain(value), _plain(getattr(entry, field))]
        for field, value in old.items()
        if value != getattr(entry, field)
    }


def _plain(value):
    return value if value is None or isinstance(value, str) else str(getattr(value, "pk", value))


def record(event_code, entry, actor, ip, free_text=None, **detail):
    """حدث على قيد، ويعيده ليكون مفتاح تنبيهه. `free_text` ما قد يحمل الموضوع أو الجهة، فلا يُكتب لقيد «سري للغاية»."""
    if entry.classification != Classification.TOP_SECRET:
        detail.update(free_text or {})
    with transaction.atomic():
        return auditlog.record(
            event_code,
            actor=actor,
            ip=ip,
            object_type="Entry",
            object_id=entry.pk,
            entry_reference=entry.reference,
            **detail,
        )
