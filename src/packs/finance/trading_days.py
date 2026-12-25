"""Trading-day schedules: every session, or the first, last or nth of a period.

An automation can run on a chosen market calendar at a wall time on every
trading day, on the selected trading day of each week, month, quarter or
year, or on a chosen month's selected trading day each year, e.g. the last
US trading day of each month at 16:00 New York time.
"""

from __future__ import annotations

import re
from calendar import monthrange
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from market_protocol.calendars import default_calendar_ids, get_calendar, sessions_between
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Period = Literal["day", "week", "month", "quarter", "year", "month_of_year"]

_ORDINAL_LIMITS = {
    "day": 1,
    "week": 7,
    "month": 31,
    "quarter": 92,
    "year": 366,
    "month_of_year": 31,
}
_PERIOD_SEARCH_LIMIT = {
    "day": 31,
    "week": 8,
    "month": 12,
    "quarter": 8,
    "year": 5,
    "month_of_year": 5,
}
_TIME = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")


class TradingDayTriggerConfig(BaseModel):
    """Configuration stored in trigger_config for trading-day automations."""

    model_config = ConfigDict(extra="forbid")

    calendar: str = Field(..., description="Market calendar id, e.g. 'XNYS' or 'XSHG'")
    period: Period = Field(
        ...,
        description=(
            "'day' (every trading day), 'week', 'month', 'quarter', 'year', or "
            "'month_of_year' (a chosen month's trading day each year)"
        ),
    )
    month: int | None = Field(
        default=None,
        ge=1,
        le=12,
        description="Month number 1-12; required for 'month_of_year' and not allowed otherwise",
    )
    ordinal: int = Field(
        ...,
        description=(
            "Trading day within the period: positive counts from the start, "
            "negative from the end (-1 is the last trading day); use 1 for a day trigger"
        ),
    )
    time: str = Field(..., description="Wall time on the automation's clock, HH:MM (24-hour)")

    @field_validator("calendar")
    @classmethod
    def _known_calendar(cls, value: str) -> str:
        if value not in default_calendar_ids():
            raise ValueError(f"unknown market calendar {value!r}")
        return value

    @field_validator("time")
    @classmethod
    def _wall_time(cls, value: str) -> str:
        if not _TIME.fullmatch(value):
            raise ValueError("time must be HH:MM in 24-hour form, e.g. 09:30")
        return value

    @field_validator("ordinal")
    @classmethod
    def _nonzero_ordinal(cls, value: int) -> int:
        if value == 0:
            raise ValueError(
                "ordinal cannot be 0; use a positive number from the start of the "
                "period or a negative one from the end (-1 for the last trading day)"
            )
        return value

    @model_validator(mode="after")
    def _month_matches_period(self) -> "TradingDayTriggerConfig":
        if self.period == "month_of_year":
            if self.month is None:
                raise ValueError("month is required when period is 'month_of_year'")
        elif self.month is not None:
            raise ValueError("month is only allowed when period is 'month_of_year'")
        return self

    @model_validator(mode="after")
    def _ordinal_fits_period(self) -> "TradingDayTriggerConfig":
        limit = _ORDINAL_LIMITS[self.period]
        if abs(self.ordinal) > limit:
            raise ValueError(
                f"ordinal {self.ordinal} is out of range for a {self.period} trigger: "
                f"use at most {limit} in either direction"
            )
        return self


def _period_bounds(period: Period, day: date, month: int | None = None) -> tuple[date, date]:
    if period == "day":
        return day, day
    if period == "week":
        first = day - timedelta(days=day.weekday())
        return first, first + timedelta(days=6)
    if period in ("month", "month_of_year"):
        target_month = month if period == "month_of_year" else day.month
        if target_month is None:
            raise ValueError("month is required for a month_of_year trigger")
        first = date(day.year, target_month, 1)
        return first, first.replace(day=monthrange(first.year, first.month)[1])
    if period == "quarter":
        month = ((day.month - 1) // 3) * 3 + 1
        first = date(day.year, month, 1)
        last_month = month + 2
        return first, date(day.year, last_month, monthrange(day.year, last_month)[1])
    first = date(day.year, 1, 1)
    return first, date(day.year, 12, 31)


def _next_period(period: Period, first: date) -> date:
    if period == "day":
        return first + timedelta(days=1)
    if period == "week":
        return first + timedelta(days=7)
    if period == "month_of_year":
        return date(first.year + 1, 1, 1)
    months = {"month": 1, "quarter": 3, "year": 12}[period]
    total = first.year * 12 + (first.month - 1) + months
    year, month = divmod(total, 12)
    return date(year, month + 1, 1)


def next_trading_day_run(
    trigger_config: Any,
    after: datetime,
    timezone_name: str,
) -> datetime:
    """The next trading-day firing strictly after ``after``, in UTC.

    The trading session is chosen on the market calendar; its date combined
    with the automation's wall time is read on the automation's timezone,
    which may be a different clock from the exchange's.
    """
    config = TradingDayTriggerConfig.model_validate(trigger_config or {})
    try:
        automation_tz = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown IANA timezone {timezone_name!r}") from exc
    after_utc = after if after.tzinfo else after.replace(tzinfo=timezone.utc)
    after_utc = after_utc.astimezone(timezone.utc)

    calendar = get_calendar(config.calendar)
    hour, minute = (int(part) for part in config.time.split(":"))
    wall = dt_time(hour, minute)

    # Start a couple of days early so a calendar date earlier than ``after``'s
    # date in the exchange's timezone can still be considered.
    anchor = after_utc.astimezone(calendar.tz).date() - timedelta(days=2)
    first, last = _period_bounds(config.period, anchor, config.month)
    periods = _PERIOD_SEARCH_LIMIT[config.period]

    for _ in range(periods + 1):
        sessions = sessions_between(config.calendar, first, last)
        count = abs(config.ordinal)
        if len(sessions) >= count:
            day = sessions[config.ordinal - 1] if config.ordinal > 0 else sessions[config.ordinal]
            candidate = datetime.combine(day, wall, tzinfo=automation_tz).astimezone(timezone.utc)
            if candidate > after_utc:
                return candidate
        first = _next_period(config.period, first)
        first, last = _period_bounds(config.period, first, config.month)

    raise ValueError(
        f"no trading day matched ordinal {config.ordinal} for a {config.period} "
        f"trigger on calendar {config.calendar!r}"
    )


def automation_next_run(
    trigger_type: str,
    trigger_config: Any,
    after: datetime,
    timezone: str,
) -> datetime | None:
    """Price triggers fire on the feed; trading-day triggers are scheduled."""
    if trigger_type != "trading_day":
        return None
    return next_trading_day_run(trigger_config, after, timezone)


automation_next_run.scheduled_trigger_types = ("trading_day",)  # type: ignore[attr-defined]

AUTOMATION_GUIDE = """\
## Trading-day schedules

Set `trigger_type` to `trading_day` and put the schedule in `trigger_config`:

```json
{
  "name": "Month-end close",
  "trigger_type": "trading_day",
  "trigger_config": {
    "calendar": "XNYS",
    "period": "month",
    "ordinal": -1,
    "time": "16:00"
  },
  "timezone": "America/New_York",
  "instruction": "Summarize the month's market action.",
  "workspace_id": "home"
}
```

- `calendar`: a market calendar id: `XNYS`, `XHKG`, `XSHG`, `XLON`, `XTKS`,
  `XTSE`, `XASX`, `XPAR`, `XETR`, `XAMS`, `XMIL`, `XMAD`, `XSWX`, `XKRX`,
  `XTAI`, `XSES`, `XBOM`, `GLBX`, `ALWAYS_24_7` or `WEEKDAYS_24_5`.
- `period`: `day` (every trading day on the calendar), `week`, `month`,
  `quarter`, `year`, or `month_of_year` (the selected trading day of a chosen
  month each year).
- `month`: the month number `1`-`12`; required when `period` is
  `month_of_year` and not allowed otherwise.
- `ordinal`: which trading day of the period. Use `1` for `day`; for a longer
  period, positive counts from the start (`1` is the first trading day, at most
  7/31/92/366 for week/month/quarter/year, and 31 for `month_of_year`) and
  negative counts from the end (`-1` is the last trading day). It cannot be 0.
- `time`: wall time on the automation's `timezone`, `HH:MM` (24-hour),
  e.g. `09:30` or `16:00`. The market calendar chooses the trading day; the
  wall time is read on the automation's zone, which may differ from the
  exchange's.

`state.next_run_at` holds the next scheduled run. Changing `trigger_config` or
`timezone` reschedules an active automation.
"""
