"""The SSE 2027 holiday closures are in the calendar, not projected weekdays."""

from datetime import date

from market_protocol import calendars
from market_protocol.calendar_holidays import (
    XSHG_EXTRA_HOLIDAYS,
    parse_sse_closed_holidays,
)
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


def test_rule_calendars_cover_the_next_year():
    next_year = calendars._utc_today().year + 1
    assert calendar_range("XNYS")[1].year >= next_year
    assert calendar_range("XHKG")[1].year >= next_year


def test_rule_calendars_rebuild_when_the_year_advances(monkeypatch):
    monkeypatch.setattr(calendars, "_utc_today", lambda: date(2027, 12, 26))
    refreshed = calendars.refresh_rule_calendars_for_next_year()
    assert set(refreshed) <= {"XNYS", "XHKG"}
    assert calendar_range("XNYS")[1].year >= 2028
    assert calendar_range("XHKG")[1].year >= 2028


def test_parser_reads_ranges_single_days_and_skips_extra_weekends():
    html = """
    <strong>2028年休市安排</strong>
    <table><tbody>
      <tr><td>元旦：</td><td>1月1日（星期六）至1月3日（星期一）休市，
        1月4日（星期二）起照常开市。</td></tr>
      <tr><td>春节：</td><td>1月24日（星期一）至1月30日（星期日）休市，
        1月31日（星期一）起照常开市。另外，1月22日（星期六）为周末休市。</td></tr>
      <tr><td>端午节：</td><td>5月31日（星期三）休市，6月1日（星期四）起照常开市。</td></tr>
    </tbody></table>
    """
    assert parse_sse_closed_holidays(html, 2028) == (
        "2028-01-03",
        "2028-01-24",
        "2028-01-25",
        "2028-01-26",
        "2028-01-27",
        "2028-01-28",
        "2028-05-31",
    )
    assert parse_sse_closed_holidays(html, 2029) == ()
