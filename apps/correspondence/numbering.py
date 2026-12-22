"""رقم الافتتاح ومنح أرقام السجل السنوية (docs/specs/correspondence.md §4 و§4.1).

ترتيب القفل: المهمة، ثم التقرير، ثم القيد، ثم العدّاد، ثم أول `record`.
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


def opening_required(direction: str) -> bool:
    """هل ينتظر الاتجاه رقم افتتاحه؟ الصفر افتتاح صالح، والافتتاح مرة واحدة لا لكل سنة."""
    return not RegisterCounter.objects.filter(direction=direction, opening_number__isnull=False).exists()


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
    """يضبط آخر رقم مستعمل في السجل الورقي أو يصححه، ما لم يُمنح رقم في الاتجاه."""
    direction = Direction(direction)
    if actor.head_title != HeadTitle.DIRECTOR:
        raise PermissionDenied(_("رقم الافتتاح يضبطه مدير القسم وحده."))
    if value < 0:
        raise ValidationError(_("رقم الافتتاح لا يكون سالباً."))
    with transaction.atomic():
        year = today().year
        counter = _locked_counter(direction, year)
        problem = _opening_problem(counter)
        if problem:
            raise ValidationError(problem)
        old_number = counter.opening_number
        counter.opening_number = counter.last_number = value
        counter.opened_by = actor
        counter.opened_at = timezone.now()
        counter.save()
        record(
            "register_opening_set",
            actor=actor,
            ip=ip,
            object_type="RegisterCounter",
            object_id=counter.pk,
            direction=direction.value,
            year=year,
            old_number=old_number,
            new_number=value,
        )
    return counter


def grant_number(direction: str, on: date) -> int:
    """الرقم التالي لسنة `on`. يُستدعى داخل معاملة وبعد قفل القيد، ولا يسجّل حدثاً: يسجّله المستدعي بعد كل الأقفال."""
    if not transaction.get_connection().in_atomic_block:
        raise TransactionManagementError("grant_number must run inside transaction.atomic()")
    if opening_required(direction):
        raise ValidationError(_("لا يُمنح رقم قبل أن يضبط مدير القسم رقم افتتاح هذا السجل."))
    counter = _locked_counter(direction, on.year)
    counter.last_number += 1
    counter.save(update_fields=["last_number"])
    return counter.last_number
