"""Exchange holiday closures published after ``exchange_calendars`` data cut.

``exchange_calendars`` 4.13.x hardcodes Shanghai (XSHG) holidays only through
2026. The SSE published its 2027 closures on 2026-12-23:
https://www.sse.com.cn/disclosure/announcement/general/c/c_20261223_10841920.shtml

Only weekdays are listed; weekends are already closed by the exchange weekmask.
These dates extend the package's XSHG holiday list, so those years are verified
rather than projected by weekday arithmetic. New years can be merged at runtime
from the persisted sync (see ``src.server.services.calendar_holidays``).
"""

from __future__ import annotations

import html as html_lib
import re
from collections.abc import Iterable
from datetime import date, timedelta

XSHG_EXTRA_HOLIDAYS: tuple[str, ...] = (
    # New Year: Jan 1-3, reopen Jan 4
    "2027-01-01",
    # Spring Festival: Feb 5-13, reopen Feb 15
    "2027-02-05",
    "2027-02-08",
    "2027-02-09",
    "2027-02-10",
    "2027-02-11",
    "2027-02-12",
    # Qingming: Apr 3-5, reopen Apr 6
    "2027-04-05",
    # Labour Day: May 1-5, reopen May 6
    "2027-05-03",
    "2027-05-04",
    "2027-05-05",
    # Dragon Boat: Jun 9, reopen Jun 10
    "2027-06-09",
    # Mid-Autumn: Sep 15, reopen Sep 16
    "2027-09-15",
    # National Day: Oct 1-7, reopen Oct 8
    "2027-10-01",
    "2027-10-04",
    "2027-10-05",
    "2027-10-06",
    "2027-10-07",
)

_EXTRA_HOLIDAYS: dict[str, set[str]] = {"XSHG": set(XSHG_EXTRA_HOLIDAYS)}


def extra_holidays(calendar_id: str) -> tuple[str, ...]:
    """Verified extra closure dates for *calendar_id*, sorted as ISO dates."""
    return tuple(sorted(_EXTRA_HOLIDAYS.get(calendar_id, ())))


def extra_holidays_for_year(calendar_id: str, year: int) -> tuple[str, ...]:
    """The verified extra closures for one calendar and year."""
    prefix = f"{year:04d}-"
    return tuple(d for d in extra_holidays(calendar_id) if d.startswith(prefix))


def merge_extra_holidays(calendar_id: str, holiday_dates: Iterable[str]) -> bool:
    """Add closure dates for *calendar_id*; return whether the set changed."""
    normalized: set[str] = set()
    for value in holiday_dates:
        normalized.add(date.fromisoformat(value).isoformat())
    if not normalized:
        return False
    bucket = _EXTRA_HOLIDAYS.setdefault(calendar_id, set())
    before = len(bucket)
    bucket.update(normalized)
    return len(bucket) != before


def parse_sse_closed_holidays(html: str, year: int) -> tuple[str, ...]:
    """Read the weekday closure dates for *year* from SSE's closed-days page."""
    heading = re.search(rf"{year}\s*年休市安排", html)
    if not heading:
        return ()
    table_start = html.find("<table", heading.end())
    if table_start == -1:
        return ()
    table_end = html.find("</table>", table_start)
    if table_end == -1:
        return ()

    table = html[table_start:table_end]
    dates: set[date] = set()
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.S | re.I):
        text = html_lib.unescape(re.sub(r"<[^>]+>", " ", row))
        text = re.sub(r"\s+", "", text)
        if "休市" not in text:
            continue
        # Extra weekend closures in the announcement are already closed by the
        # weekmask; parse only the main holiday range before "另外".
        closure = text.split("另外", 1)[0]
        range_match = re.search(
            r"(\d{1,2})月(\d{1,2})日[^。]*?至\s*(\d{1,2})月(\d{1,2})日[^。]*?休市",
            closure,
        )
        if range_match:
            start_month, start_day, end_month, end_day = map(int, range_match.groups())
            try:
                start = date(year, start_month, start_day)
                end = date(year, end_month, end_day)
            except ValueError:
                continue
        else:
            one_match = re.search(r"(\d{1,2})月(\d{1,2})日[^。]*?休市", closure)
            if not one_match:
                continue
            month, day = map(int, one_match.groups())
            try:
                start = end = date(year, month, day)
            except ValueError:
                continue
        if end < start:
            continue
        current = start
        while current <= end:
            if current.weekday() < 5:
                dates.add(current)
            current += timedelta(days=1)
    return tuple(d.isoformat() for d in sorted(dates))
