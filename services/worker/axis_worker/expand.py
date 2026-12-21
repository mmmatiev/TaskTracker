"""Calendar dates for a series window. The worker has no other state."""

from datetime import date, timedelta


def _day(value):
    if isinstance(value, date):
        return value
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("date")
    return parsed


def expand_dates(
    frequency,
    start_date,
    end_date,
    from_date,
    until_date,
    weekdays=None,
    month_day=None,
    skip_dates=(),
):
    """Inclusive series end, half-open window, at most 31 days. Missing month days are skipped."""
    start_date = _day(start_date)
    from_date = _day(from_date)
    until_date = _day(until_date)
    end_date = None if end_date is None else _day(end_date)
    span = (until_date - from_date).days
    if span < 1 or span > 31:
        raise ValueError("window")
    if frequency == "weekly":
        if not weekdays or len(set(weekdays)) != len(list(weekdays)):
            raise ValueError("weekdays")
        if any(
            not isinstance(day, int) or isinstance(day, bool) or day < 1 or day > 7
            for day in weekdays
        ):
            raise ValueError("weekdays")
    elif frequency == "monthly":
        if (
            isinstance(month_day, bool)
            or not isinstance(month_day, int)
            or not 1 <= month_day <= 31
        ):
            raise ValueError("month_day")
    elif frequency != "daily":
        raise ValueError("frequency")
    skips = {_day(item) for item in skip_dates}
    found = []
    day = from_date
    while day < until_date:
        matched = False
        if frequency == "daily":
            matched = True
        elif frequency == "weekly":
            matched = day.isoweekday() in weekdays
        else:
            matched = day.day == month_day
        if (
            matched
            and day >= start_date
            and (end_date is None or day <= end_date)
            and day not in skips
        ):
            found.append(day)
        day += timedelta(days=1)
    return found
