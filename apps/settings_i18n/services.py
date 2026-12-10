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


def _working_days_in_window(start_date, end_date, holidays):
    count = 0
    current = start_date
    while current < end_date:
        current += timedelta(days=1)
        if is_working_day(current, holidays):
            count += 1
    return count


def recompute_open_response_deadlines(*, affected_date, added):
    from apps.findings.models import Finding, Status

    today = timezone.localdate()
    holidays = set(OfficialHoliday.objects.values_list("date", flat=True))
    if added:
        reference_holidays = holidays - {affected_date}
    else:
        reference_holidays = holidays | {affected_date}
    changed = []
    open_findings = Finding.objects.filter(
        status__in=[Status.SENT_TO_AUDITEE, Status.AWAITING_RESPONSE],
        response_deadline__isnull=False,
    ).select_related("engagement")
    for finding in open_findings:
        deadline = finding.response_deadline
        deadline_date = timezone.localdate(deadline)
        if deadline_date <= today:
            continue
        remaining = _working_days_in_window(today, deadline_date, reference_holidays)
        new_deadline_date = add_working_days(today, remaining)
        if new_deadline_date <= deadline_date:
            continue
        finding.response_deadline = datetime.combine(new_deadline_date, timezone.localtime(deadline).timetz())
        finding.save(update_fields=["response_deadline"])
        changed.append((finding, deadline))
    return changed
