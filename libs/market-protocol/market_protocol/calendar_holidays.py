"""Exchange holiday closures published after ``exchange_calendars`` data cut.

``exchange_calendars`` 4.13.x hardcodes Shanghai (XSHG) holidays only through
2026. The SSE published its 2027 closures on 2026-12-23:
https://www.sse.com.cn/disclosure/announcement/general/c/c_20261223_10841920.shtml

Only weekdays are listed; weekends are already closed by the exchange weekmask.
These dates extend the package's XSHG holiday list, so 2027 is verified rather
than projected by weekday arithmetic.
"""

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
