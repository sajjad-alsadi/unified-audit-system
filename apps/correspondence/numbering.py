"""رقم الافتتاح ومنح أرقام السجل السنوية (docs/specs/correspondence.md §4 و§4.1).

ترتيب القفل: المهمة، ثم التقرير، ثم القيد، ثم العدّاد، ثم أول `record`.
ومن يقفل العدّادين معاً يقفلهما بترتيب `Direction`: الصادر ثم الوارد.
"""
from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.transaction import TransactionManagementError
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import HeadTitle
from apps.auditlog.service import record
from apps.correspondence.models import Direction, Entry, RegisterCounter


def today() -> date:
    """تاريخ اليوم بتوقيت بغداد (TIME_ZONE)، ومنه سنة القيد."""
    return timezone.localdate()


def may_set_opening(user) -> bool:
    return user.has_permission("correspondence.approve") and user.head_title == HeadTitle.DIRECTOR


def opening_required(direction: str) -> bool:
    """هل ينتظر الاتجاه رقم افتتاحه؟ الصفر افتتاح صالح، والافتتاح مرة واحدة لا لكل سنة."""
    return not RegisterCounter.objects.filter(direction=direction, opening_number__isnull=False).exists()


def grant_problem(direction: str) -> str | None:
    """سبب امتناع منح رقم في هذا الاتجاه الآن، أو None."""
    if opening_required(direction):
        return _("لا يُمنح رقم قبل أن يضبط مدير القسم رقم افتتاح هذا السجل.")
    return None


def opening_state(direction: str):
    """(رقم افتتاح السنة الجارية أو None، سبب امتناع تغييره أو None) لصفحة الافتتاح."""
    year = today().year
    counter = RegisterCounter.objects.filter(year=year, direction=direction).first()
    counter = counter or RegisterCounter(year=year, direction=direction)
    return counter.opening_number, _opening_problem(counter)


def _opening_problem(counter):
    of_direction = {"direction": counter.direction}
    if RegisterCounter.objects.filter(**of_direction, opening_number__isnull=False).exclude(year=counter.year).exists():
        return _("افتُتح هذا السجل في سنة سابقة؛ تبدأ السنوات التالية من 1 تلقائياً.")
    granted = counter.last_number != (counter.opening_number or 0)
    if granted or Entry.objects.filter(**of_direction, year=counter.year, number__isnull=False).exists():
        return _("مُنح رقم في هذا السجل، فلا يتغير رقم افتتاحه.")
    return None


def _locked_counter(direction, year):
    # get_or_create ينشئ الصف داخل نقطة حفظ، فتزامن طلبين على سنة جديدة يعطي صفاً واحداً
    RegisterCounter.objects.get_or_create(year=year, direction=direction)
    return RegisterCounter.objects.select_for_update().get(year=year, direction=direction)


def set_opening_number(direction: str, value: int, *, actor, ip) -> RegisterCounter:
    return set_opening_numbers({direction: value}, actor=actor, ip=ip)[0]


def set_opening_numbers(values: dict, *, actor, ip) -> list[RegisterCounter]:
    """يضبط لكل اتجاه في `values` آخر رقم مستعمل في السجل الورقي أو يصححه، ما لم يُمنح منه رقم؛ كلها أو لا شيء."""
    if actor.head_title != HeadTitle.DIRECTOR:
        raise PermissionDenied(_("رقم الافتتاح يضبطه مدير القسم وحده."))
    values = {Direction(direction): value for direction, value in values.items()}
    if any(value < 0 for value in values.values()):
        raise ValidationError(_("رقم الافتتاح لا يكون سالباً."))
    with transaction.atomic():
        year = today().year
        counters = [_locked_counter(direction, year) for direction in Direction if direction in values]
        problems = {counter.direction: problem for counter in counters if (problem := _opening_problem(counter))}
        if problems:
            raise ValidationError(problems)
        old_numbers = [counter.opening_number for counter in counters]
        for counter in counters:
            counter.opening_number = counter.last_number = values[counter.direction]
            counter.opened_by, counter.opened_at = actor, timezone.now()
            counter.save()
        for counter, old_number in zip(counters, old_numbers, strict=True):
            record(
                "register_opening_set",
                actor=actor,
                ip=ip,
                object_type="RegisterCounter",
                object_id=counter.pk,
                direction=counter.direction,
                year=year,
                old_number=old_number,
                new_number=counter.opening_number,
            )
    return counters


def grant_number(direction: str, on: date) -> int:
    """الرقم التالي لسنة `on`. يُستدعى داخل معاملة وبعد قفل القيد، ولا يسجّل حدثاً: يسجّله المستدعي بعد كل الأقفال."""
    if not transaction.get_connection().in_atomic_block:
        raise TransactionManagementError("grant_number must run inside transaction.atomic()")
    if problem := grant_problem(direction):
        raise ValidationError(problem)
    counter = _locked_counter(direction, on.year)
    counter.last_number += 1
    counter.save(update_fields=["last_number"])
    return counter.last_number
