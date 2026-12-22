"""تسجيل الوارد وتعديله وإغلاقه وإعادة فتحه وملفاته (docs/specs/correspondence.md §8.1 و§8.2 و§9 و§10).

كل إجراء يبدأ من `visible_entries` فالقيد خارج النطاق 404، ويقفل صفوفه كلها قبل أول `record`
بترتيب: المهمة، ثم القيد، ثم العدّاد. وتُعاد قراءة القيد بعد قفله، فالصلاحية تُفحص على حالته الآن.
"""
import hashlib
import json
import os

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.correspondence import files
from apps.correspondence.access import can_edit_record, visible_entries, visible_files
from apps.correspondence.common import (
    clean_reason,
    clean_text,
    field_changes,
    locked_engagement,
    record,
    validate_entry,
)
from apps.correspondence.models import (
    Circulation,
    Classification,
    Direction,
    Entry,
    EntryFile,
    FileRole,
    FileWithdrawal,
    Kind,
    PartyType,
    Status,
)
from apps.correspondence.numbering import grant_number, today
from apps.universe.models import AuditableEntity

KEEPING_REASON = "للحفظ والعلم"  # سبب الإغلاق الجاهز (§8.2)؛ يُحفظ بالعربية كبقية بيانات القيد

TEXT_FIELDS = ("party_unit", "their_number", "subject", "notes", "no_file_reason")
EDITABLE_FIELDS = ("party_type", "party_entity", "party_name", *TEXT_FIELDS, "their_date", "received_on", "received_via")
FIXED_PARTIES = (PartyType.SHRINE, PartyType.CENTRAL_BANK)


def register_incoming(data: dict, uploads: list, *, actor, ip, pan_attestation) -> Entry:
    """يسجّل وارداً ويمنحه رقمه مع ملفاته، أو لا يحفظ شيئاً."""
    if not actor.has_permission("correspondence.register"):
        raise PermissionDenied
    on = today()
    with files.discard_on_failure(), transaction.atomic():
        engagement = locked_engagement(actor, data.get("engagement"), field="engagement")
        entry = Entry(
            direction=Direction.INCOMING,
            kind=Kind.INCOMING,
            status=Status.REGISTERED,
            created_by=actor,
            engagement=engagement,
            classification=data["classification"],
            circulation_scope=data["circulation_scope"],
        )
        _apply(entry, data, on)
        if not uploads and not entry.no_file_reason:
            raise ValidationError({"no_file_reason": _("أرفق ملفاً، أو اذكر سبب غيابه ومكان الأصل.")})
        entry.number = grant_number(Direction.INCOMING, on)
        entry.year, entry.dated_on = on.year, on
        entry.save()
        for uploaded in uploads:
            try:
                _store(entry, uploaded, actor=actor, ip=ip, pan_attestation=pan_attestation)
            except ValidationError as error:
                raise ValidationError({"files": [f"{uploaded.name}: {message}" for message in error.messages]}) from error
        with transaction.atomic():
            record(
                "incoming_registered",
                entry,
                actor,
                ip,
                free_text={"party_type": entry.party_type},
                received_on=entry.received_on.isoformat(),
                received_via=entry.received_via,
                classification=entry.classification,
                circulation_scope=entry.circulation_scope,
                engagement_id=str(engagement.pk) if engagement else None,
                files=len(uploads),
            )
    return entry


def update_incoming(entry_id, data: dict, *, actor, ip) -> Entry:
    """يعدّل بيانات القيد. التصنيف والمهمة لهما `reclassify` و`link_engagement` بصلاحيتيهما."""
    with transaction.atomic():
        entry = _locked_entry(actor, entry_id)
        _require_edit(actor, entry)
        old = {field: getattr(entry, field) for field in EDITABLE_FIELDS}
        _apply(entry, data, today())
        if not entry.no_file_reason and not files.active_files(entry).exists():
            raise ValidationError({"no_file_reason": _("لا ملف في هذا القيد؛ اذكر سبب غيابه ومكان الأصل.")})
        changes = field_changes(entry, old)
        if changes:
            entry.save()
            _record_changes(entry, changes, actor, ip)
    return entry


def close_incoming(entry_id, reason: str, *, actor, ip) -> Entry:
    reason = clean_reason(reason, _("سبب الإغلاق إلزامي."))
    with transaction.atomic():
        entry = _locked_entry(actor, entry_id)
        if not actor.has_permission("correspondence.refer"):
            raise PermissionDenied
        if entry.status != Status.REGISTERED:
            raise ValidationError(_("هذا القيد مغلق."))
        entry.status = Status.CLOSED
        entry.closed_by, entry.closed_at, entry.close_reason = actor, timezone.now(), reason
        entry.reopened_at = None
        entry.save()
        record("incoming_closed", entry, actor, ip, free_text={"reason": reason})
    return entry


def reopen(entry_id, reason: str, *, actor, ip) -> Entry:
    """يعيد فتح المغلق برقمه نفسه؛ ويبقى تعديله للمدير ومعاونه (`can_edit_record`)."""
    reason = clean_reason(reason, _("سبب إعادة الفتح إلزامي."))
    with transaction.atomic():
        entry = _locked_entry(actor, entry_id)
        if not actor.has_permission("correspondence.approve"):
            raise PermissionDenied
        if entry.status != Status.CLOSED:
            raise ValidationError(_("هذا القيد غير مغلق."))
        entry.status = Status.REGISTERED
        entry.reopened_at = timezone.now()
        entry.save()
        record("entry_reopened", entry, actor, ip, free_text={"reason": reason})
    return entry


def reclassify(entry_id, classification, circulation_scope, *, actor, ip) -> Entry:
    """الرفع للمُسجِّل أو المدير ومعاونه ولو كان القيد مغلقاً، والخفض للمدير ومعاونه."""
    if classification not in Classification.values or circulation_scope not in Circulation.values:
        raise ValidationError(_("التصنيف أو نطاق التداول غير صحيح."))
    with transaction.atomic():
        entry = _locked_entry(actor, entry_id)
        old = entry.classification, entry.circulation_scope
        if not actor.has_permission("correspondence.approve") and (
            entry.created_by_id != actor.pk or _is_lower(entry, classification, circulation_scope)
        ):
            raise PermissionDenied
        if old != (classification, circulation_scope):
            entry.classification, entry.circulation_scope = classification, circulation_scope
            entry.save()
            record(
                "entry_reclassified",
                entry,
                actor,
                ip,
                old_classification=old[0],
                new_classification=classification,
                old_circulation_scope=old[1],
                new_circulation_scope=circulation_scope,
            )
    return entry


def link_engagement(entry_id, engagement_id, *, actor, ip) -> Entry:
    """يربط القيد بمهمة في نطاق المستخدم، أو يفك الربط بـNone. تغيير ربط قائم أو قيد سبق إغلاقه للمدير ومعاونه."""
    get_object_or_404(visible_entries(actor), pk=entry_id)  # 404 قبل أي رسالة عن المهمة؛ يُعاد بعد القفل
    with transaction.atomic():
        engagement = locked_engagement(actor, engagement_id)
        entry = _locked_entry(actor, entry_id)
        first_link = entry.engagement_id is None and not entry.was_closed
        if not actor.has_permission("correspondence.refer" if first_link else "correspondence.approve"):
            raise PermissionDenied
        old_id = entry.engagement_id
        if engagement != entry.engagement:
            entry.engagement = engagement
            entry.save()
            record(
                "entry_linked",
                entry,
                actor,
                ip,
                old_engagement=str(old_id) if old_id else None,
                new_engagement=str(engagement.pk) if engagement else None,
            )
    return entry


def add_file(entry_id, upload, *, actor, ip, pan_attestation) -> EntryFile:
    with files.discard_on_failure(), transaction.atomic():
        entry = _locked_entry(actor, entry_id)
        _require_edit(actor, entry)
        return _store(entry, upload, actor=actor, ip=ip, pan_attestation=pan_attestation)


def withdraw_file(file_id, reason, *, actor, ip, no_file_reason="") -> FileWithdrawal:
    """يسحب ملفاً مرفوعاً بالخطأ؛ وسحب آخر ملف يوجب سبب غيابه."""
    reason = clean_reason(reason, _("سبب سحب الملف إلزامي."))
    with transaction.atomic():
        entry = _locked_entry(actor, get_object_or_404(visible_files(actor), pk=file_id).entry_id)
        # يُقرأ بعد القفل: قد يكون سُحب، أو تغيّر تصنيف قيده، أثناء الانتظار
        entry_file = get_object_or_404(visible_files(actor), pk=file_id)
        entry_file.entry = entry
        if not can_withdraw(actor, entry_file):
            raise PermissionDenied
        changes = {}
        if not files.active_files(entry).exclude(pk=entry_file.pk).exists():
            missing = clean_reason(no_file_reason, _("هذا آخر ملف في القيد؛ اذكر سبب غياب الملف ومكان الأصل."))
            if missing != entry.no_file_reason:
                changes["no_file_reason"] = [entry.no_file_reason, missing]
                entry.no_file_reason = missing
                entry.save()
        withdrawal = files.withdraw(entry_file, reason, actor=actor, ip=ip)
        if changes:
            _record_changes(entry, changes, actor, ip)
    return withdrawal


def can_withdraw(user, entry_file) -> bool:
    """الرافع قبل أول إغلاق، والمدير ومعاونه في كل حال (§9)."""
    entry = entry_file.entry
    own_upload = entry_file.uploaded_by_id == user.pk and not entry.was_closed
    return entry.direction == Direction.INCOMING and (own_upload or user.has_permission("correspondence.approve"))


def allowed_actions(user, entry) -> dict:
    """ما يُعرض من إجراءات في صفحة القيد؛ والخدمات أعلاه تعيد الفحص على الصف المقفل."""
    approve = user.has_permission("correspondence.approve")
    refer = user.has_permission("correspondence.refer")
    is_incoming, is_open = entry.direction == Direction.INCOMING, entry.status == Status.REGISTERED
    edit = can_edit_record(user, entry)
    return {
        "edit": edit,
        "add_file": edit and files.uploads_open(),
        "close": is_incoming and is_open and refer,
        "reopen": is_incoming and entry.status == Status.CLOSED and approve,
        "reclassify": is_incoming and (approve or entry.created_by_id == user.pk),
        "link": is_incoming and (approve or refer and not entry.was_closed and entry.engagement_id is None),
    }


def raisable(values, current):
    """من المستوى الحالي فأشد: ما يجوز لمن لا يملك الخفض."""
    return values[values.index(current) :]


def letter_key(data) -> str:
    """بصمة ما يُقارن في المكرر (الجهة ورقم كتابهم وتاريخه)، ليخص تأكيد «ليس مكرراً» الكتاب الذي حُذّر منه وحده."""
    entity, name = _party(data)
    number = clean_text(data.get("their_number"), digits=True)
    compared = [data.get("party_type"), entity and entity.pk, name.casefold(), number.casefold(), data.get("their_date")]
    return hashlib.sha256(json.dumps(compared, default=str).encode()).hexdigest()


def possible_duplicates(user, data):
    """قيود سابقة بالجهة ورقم كتابهم وتاريخه نفسها، ضمن ما يراه المستخدم وحده كي لا يكشف التحذير غيرها.

    الكتاب بلا رقم لا يُقارن: تطابق الجهة وحدها ليس تكراراً.
    """
    number = clean_text(data.get("their_number"), digits=True)
    if not number or data.get("party_type") not in PartyType.values:
        return Entry.objects.none()
    entity, name = _party(data)
    return visible_entries(user).filter(
        direction=Direction.INCOMING,
        party_type=data["party_type"],
        party_entity=entity,
        **({} if entity else {"party_name__iexact": name}),
        their_number__iexact=number,
        their_date=data.get("their_date"),
    )


def _locked_entry(user, entry_id):
    return get_object_or_404(
        visible_entries(user).filter(direction=Direction.INCOMING).select_for_update(of=("self",)), pk=entry_id
    )


def _require_edit(user, entry):
    if not can_edit_record(user, entry):
        raise PermissionDenied


def _is_lower(entry, classification, circulation_scope):
    levels, scopes = Classification.values, Circulation.values  # مرتبة من الأوسع إلى الأشد
    return levels.index(classification) < levels.index(entry.classification) or scopes.index(
        circulation_scope
    ) < scopes.index(entry.circulation_scope)


def _store(entry, uploaded, *, actor, ip, pan_attestation):
    is_pdf = os.path.splitext(uploaded.name)[1].lower() in files.PDF_EXTENSIONS
    return files.store_file(
        entry,
        uploaded,
        role=FileRole.ORIGINAL if is_pdf else FileRole.ATTACHMENT,
        actor=actor,
        ip=ip,
        pan_attestation=pan_attestation,
    )


def _apply(entry, data, on):
    """يضع بيانات النموذج على القيد بعد فحصها؛ الأخطاء كلها معاً وباسم حقلها."""
    errors = {}
    current_entity = entry.party_entity_id
    for field in TEXT_FIELDS:
        setattr(entry, field, clean_text(data.get(field, getattr(entry, field)), digits=field == "their_number"))
    entry.their_date, entry.received_on = data.get("their_date"), data.get("received_on")
    entry.received_via, entry.party_type = data.get("received_via") or "", data.get("party_type") or ""
    entry.party_entity, entry.party_name = _party(data)
    entity = entry.party_entity
    if entry.party_type == PartyType.INTERNAL:
        # كيان عُطّل بعد التسجيل لا يمنع تعديل بقية بيانات قيده
        usable = AuditableEntity.objects.filter(is_active=True, is_deleted=False)
        if entity is None or (entity.pk != current_entity and not usable.filter(pk=entity.pk).exists()):
            errors["party_entity"] = _("اختر الجهة الداخلية من القائمة.")
    elif entry.party_type == PartyType.EXTERNAL and not entry.party_name:
        errors["party_name"] = _("اكتب اسم الجهة الخارجية.")
    if not entry.party_type:
        errors["party_type"] = _("اختر نوع الجهة.")
    if not entry.received_via:
        errors["received_via"] = _("اختر طريقة الوصول.")
    if entry.received_on is None:
        errors["received_on"] = _("تاريخ الاستلام إلزامي.")
    elif entry.received_on > on:
        errors["received_on"] = _("تاريخ الاستلام لا يكون في المستقبل.")
    validate_entry(entry, (*TEXT_FIELDS, "party_name"), errors, exclude=["party_entity"])


def _party(data):
    """(الكيان، الاسم) بحسب نوع الجهة؛ ما كُتب في حقل لا يخص النوع يُهمل."""
    party_type = data.get("party_type")
    if party_type == PartyType.INTERNAL:
        entity = data.get("party_entity")
        return entity, entity.name_ar if entity else ""
    if party_type in FIXED_PARTIES:
        with translation.override("ar"):  # الاسم الرسمي عربي مهما كانت لغة الواجهة
            return None, str(PartyType(party_type).label)
    return None, clean_text(data.get("party_name"))


def _record_changes(entry, changes, actor, ip):
    with transaction.atomic():
        record("incoming_updated", entry, actor, ip, free_text={"changes": changes}, changed_fields=sorted(changes))
