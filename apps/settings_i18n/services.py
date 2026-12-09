from datetime import datetime, timedelta

from django.utils import timezone

from apps.settings_i18n.models import WORKING_WEEKDAYS, OfficialHoliday

WORKING_WEEKDAY_NUMBERS = frozenset(value for value, _ in WORKING_WEEKDAYS)


def is_working_day(day, holidays=None):
    if holidays is None:
        holidays = set(OfficialHoliday.objects.values_list("date", flat=True))
    sunday_zero_weekday = (day.weekday() + 1) % 7
    return sunday_zero_weekday in WORKING_WEEKDAY_NUMBERS and day not in holidays


def add_working_days(start_date, days):
    holidays = set(OfficialHoliday.objects.values_list("date", flat=True))
    current = start_date
    remaining = days
    while remaining > 0:
        current += timedelta(days=1)
        if is_working_day(current, holidays):
            remaining -= 1
    return current


def working_deadline(now, days):
    local_now = timezone.localtime(now)
    deadline_date = add_working_days(local_now.date(), days)
    return datetime.combine(deadline_date, local_now.timetz())
