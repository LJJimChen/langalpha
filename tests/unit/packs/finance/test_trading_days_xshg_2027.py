"""Trading-day schedules around the SSE 2027 New Year closure."""

from datetime import datetime

import pytest

from src.packs.finance.trading_days import next_trading_day_run

AFTER = datetime.fromisoformat("2026-12-25T16:00:00+00:00")


def _next(period: str, ordinal: int, time: str = "09:00") -> str:
    return next_trading_day_run(
        {
            "calendar": "XSHG",
            "period": period,
            "ordinal": ordinal,
            "time": time,
        },
        AFTER,
        "Asia/Shanghai",
    ).isoformat()


def test_weekly_last_session_skips_the_new_year_closure():
    assert _next("week", -1) == "2026-12-31T01:00:00+00:00"


def test_monthly_first_session_is_the_reopening_day():
    assert _next("month", 1) == "2027-01-04T01:00:00+00:00"


def test_quarterly_second_session_skips_the_closure():
    assert _next("quarter", 2) == "2027-01-05T01:00:00+00:00"


@pytest.mark.parametrize(
    ("after", "expected"),
    [
        ("2026-12-31T08:00:00+00:00", "2027-01-04T01:00:00+00:00"),
        ("2027-01-04T01:00:00+00:00", "2027-01-05T01:00:00+00:00"),
    ],
)
def test_every_trading_day_crosses_the_holiday_and_the_next_session(after: str, expected: str):
    result = next_trading_day_run(
        {
            "calendar": "XSHG",
            "period": "day",
            "ordinal": 1,
            "time": "09:00",
        },
        datetime.fromisoformat(after),
        "Asia/Shanghai",
    )
    assert result.isoformat() == expected
