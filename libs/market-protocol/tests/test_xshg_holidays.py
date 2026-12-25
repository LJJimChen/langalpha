"""The SSE 2027 holiday closures are in the calendar, not projected weekdays."""

from datetime import date

from market_protocol.calendar_holidays import XSHG_EXTRA_HOLIDAYS
from market_protocol.calendars import calendar_range, get_calendar, sessions_between


def test_the_2027_schedule_is_inside_the_published_range():
    assert calendar_range("XSHG")[1] >= date(2027, 12, 31)


def test_every_published_2027_closure_is_a_closed_day():
    cal = get_calendar("XSHG")
    for iso_day in XSHG_EXTRA_HOLIDAYS:
        assert not cal.is_trading_day(date.fromisoformat(iso_day)), iso_day


def test_2027_closures_skip_to_their_reopening_sessions():
    assert sessions_between("XSHG", date(2027, 1, 1), date(2027, 1, 5)) == (
        date(2027, 1, 4),
        date(2027, 1, 5),
    )
    assert sessions_between("XSHG", date(2027, 2, 5), date(2027, 2, 15)) == (
        date(2027, 2, 15),
    )
    assert sessions_between("XSHG", date(2027, 4, 5), date(2027, 4, 6)) == (
        date(2027, 4, 6),
    )
    assert sessions_between("XSHG", date(2027, 5, 3), date(2027, 5, 6)) == (
        date(2027, 5, 6),
    )
    assert sessions_between("XSHG", date(2027, 6, 9), date(2027, 6, 10)) == (
        date(2027, 6, 10),
    )
    assert sessions_between("XSHG", date(2027, 9, 15), date(2027, 9, 16)) == (
        date(2027, 9, 16),
    )
    assert sessions_between("XSHG", date(2027, 10, 1), date(2027, 10, 8)) == (
        date(2027, 10, 8),
    )
