"""Trading-day trigger config and next-run calculation (finance pack)."""

from datetime import datetime

import pytest
from pydantic import ValidationError

from src.packs.finance.trading_days import TradingDayTriggerConfig, next_trading_day_run


def _run(config: dict, after: str, timezone_name: str = "America/New_York") -> str:
    result = next_trading_day_run(
        config,
        datetime.fromisoformat(after),
        timezone_name,
    )
    return result.isoformat()


def test_last_trading_day_of_month_skips_holidays_and_weekends():
    # November 2026: Thanksgiving is closed; the last session is Monday the 30th.
    assert (
        _run(
            {"calendar": "XNYS", "period": "month", "ordinal": -1, "time": "16:00"},
            "2026-11-10T00:00:00+00:00",
        )
        == "2026-11-30T21:00:00+00:00"
    )


def test_first_and_second_trading_day_of_month():
    config = {"calendar": "XNYS", "period": "month", "ordinal": 1, "time": "09:30"}
    # January 1 2027 is closed and the 2nd-3rd are a weekend; the first session
    # of January is Monday the 4th.
    assert _run(config, "2026-12-10T00:00:00+00:00") == "2027-01-04T14:30:00+00:00"
    config["ordinal"] = 2
    assert _run(config, "2026-12-10T00:00:00+00:00") == "2027-01-05T14:30:00+00:00"


def test_last_trading_day_of_week_skips_christmas():
    # Week of Dec 21 2026: Christmas Friday the 25th is closed, so Thursday the
    # 24th is the last session.
    assert (
        _run(
            {"calendar": "XNYS", "period": "week", "ordinal": -1, "time": "16:00"},
            "2026-12-20T00:00:00+00:00",
        )
        == "2026-12-24T21:00:00+00:00"
    )


def test_first_trading_day_of_next_week_after_christmas():
    assert (
        _run(
            {"calendar": "XNYS", "period": "week", "ordinal": 1, "time": "09:30"},
            "2026-12-24T00:00:00+00:00",
        )
        == "2026-12-28T14:30:00+00:00"
    )


def test_last_trading_day_of_quarter_and_year():
    assert (
        _run(
            {"calendar": "XNYS", "period": "quarter", "ordinal": -1, "time": "16:00"},
            "2026-10-15T00:00:00+00:00",
        )
        == "2026-12-31T21:00:00+00:00"
    )
    assert (
        _run(
            {"calendar": "XNYS", "period": "year", "ordinal": -1, "time": "16:00"},
            "2026-11-10T00:00:00+00:00",
        )
        == "2026-12-31T21:00:00+00:00"
    )


def test_second_to_last_trading_day_of_month():
    assert (
        _run(
            {"calendar": "XNYS", "period": "month", "ordinal": -2, "time": "16:00"},
            "2026-12-10T00:00:00+00:00",
        )
        == "2026-12-30T21:00:00+00:00"
    )


def test_next_run_is_strictly_after_the_given_instant():
    # The Dec 31 16:00 New York run is the exact instant given, so the next one
    # is the last session of January 2027 (Friday the 29th).
    assert (
        _run(
            {"calendar": "XNYS", "period": "month", "ordinal": -1, "time": "16:00"},
            "2026-12-31T21:00:00+00:00",
        )
        == "2027-01-29T21:00:00+00:00"
    )


def test_wall_time_is_read_on_the_automation_timezone_not_the_exchange_clock():
    # Tokyo 09:00 is 00:00 UTC (no DST); the session date still comes from the
    # chosen market calendar.
    assert (
        _run(
            {"calendar": "XNYS", "period": "month", "ordinal": -1, "time": "09:00"},
            "2026-12-10T00:00:00+00:00",
            "Asia/Tokyo",
        )
        == "2026-12-31T00:00:00+00:00"
    )
    # Once that Tokyo instant has passed, the same schedule moves to next month.
    assert (
        _run(
            {"calendar": "XNYS", "period": "month", "ordinal": -1, "time": "09:00"},
            "2026-12-31T05:00:00+00:00",
            "Asia/Tokyo",
        )
        == "2027-01-29T00:00:00+00:00"
    )


def test_dst_is_applied_to_the_automation_timezone():
    # New York is EDT in July (UTC-4) and EST in December (UTC-5).
    assert (
        _run(
            {"calendar": "XNYS", "period": "month", "ordinal": -1, "time": "09:00"},
            "2026-07-02T00:00:00+00:00",
        )
        == "2026-07-31T13:00:00+00:00"
    )


def test_other_market_calendar_selects_its_own_session_date():
    # Shanghai's last trading day is Dec 31; 09:00 New York is 14:00 UTC (EST).
    assert (
        _run(
            {"calendar": "XSHG", "period": "month", "ordinal": -1, "time": "09:00"},
            "2026-12-10T00:00:00+00:00",
        )
        == "2026-12-31T14:00:00+00:00"
    )


def test_every_trading_day_runs_on_the_same_session_before_its_wall_time():
    assert (
        _run(
            {"calendar": "XNYS", "period": "day", "ordinal": 1, "time": "09:30"},
            "2026-12-24T12:00:00+00:00",
        )
        == "2026-12-24T14:30:00+00:00"
    )


def test_every_trading_day_skips_closed_days_after_the_wall_time():
    # Thursday Dec 24 2026 after the close: Friday is Christmas, then the
    # weekend, so the next session is Monday Dec 28 at 09:30 New York.
    assert (
        _run(
            {"calendar": "XNYS", "period": "day", "ordinal": 1, "time": "09:30"},
            "2026-12-24T22:00:00+00:00",
        )
        == "2026-12-28T14:30:00+00:00"
    )


def test_no_matching_ordinal_raises_a_clear_error():
    with pytest.raises(ValueError, match="no trading day matched ordinal 7"):
        _run(
            {"calendar": "XNYS", "period": "week", "ordinal": 7, "time": "09:00"},
            "2026-12-10T00:00:00+00:00",
        )


def test_specific_month_nth_trading_day_each_year():
    config = {
        "calendar": "XNYS",
        "period": "month_of_year",
        "month": 3,
        "ordinal": 3,
        "time": "09:30",
    }
    # The third session of March 2027 is Wednesday the 3rd (EST, UTC-5).
    assert _run(config, "2026-12-10T00:00:00+00:00") == "2027-03-03T14:30:00+00:00"
    # Once that run passes, the same selected month moves to the next year.
    assert _run(config, "2027-03-03T14:30:00+00:00") == "2028-03-03T14:30:00+00:00"


def test_specific_month_can_select_its_last_trading_day():
    assert (
        _run(
            {
                "calendar": "XNYS",
                "period": "month_of_year",
                "month": 12,
                "ordinal": -1,
                "time": "16:00",
            },
            "2026-11-10T00:00:00+00:00",
        )
        == "2026-12-31T21:00:00+00:00"
    )


def test_unknown_timezone_is_refused():
    with pytest.raises(ValueError, match="unknown IANA timezone"):
        _run(
            {"calendar": "XNYS", "period": "month", "ordinal": -1, "time": "09:00"},
            "2026-12-10T00:00:00+00:00",
            "Mars/Olympus",
        )


@pytest.mark.parametrize(
    "config",
    [
        {"calendar": "XNYS", "period": "month", "ordinal": 1, "time": "09:00", "extra": 1},
        {"calendar": "NOPE", "period": "month", "ordinal": 1, "time": "09:00"},
        {"calendar": "XNYS", "period": "hour", "ordinal": 1, "time": "09:00"},
        {"calendar": "XNYS", "period": "day", "ordinal": 2, "time": "09:30"},
        {"calendar": "XNYS", "period": "month", "ordinal": 0, "time": "09:00"},
        {"calendar": "XNYS", "period": "week", "ordinal": 8, "time": "09:00"},
        {"calendar": "XNYS", "period": "month", "ordinal": -32, "time": "09:00"},
        {"calendar": "XNYS", "period": "quarter", "ordinal": 93, "time": "09:00"},
        {"calendar": "XNYS", "period": "year", "ordinal": 367, "time": "09:00"},
        {"calendar": "XNYS", "period": "month_of_year", "ordinal": 1, "time": "09:00"},
        {
            "calendar": "XNYS",
            "period": "month_of_year",
            "month": 13,
            "ordinal": 1,
            "time": "09:00",
        },
        {
            "calendar": "XNYS",
            "period": "month_of_year",
            "month": 0,
            "ordinal": 1,
            "time": "09:00",
        },
        {
            "calendar": "XNYS",
            "period": "month_of_year",
            "month": 3,
            "ordinal": 32,
            "time": "09:00",
        },
        {"calendar": "XNYS", "period": "month", "month": 3, "ordinal": 1, "time": "09:00"},
        {"calendar": "XNYS", "period": "month", "ordinal": 1, "time": "9:00"},
        {"calendar": "XNYS", "period": "month", "ordinal": 1, "time": "24:00"},
        {"calendar": "XNYS", "period": "month", "ordinal": 1, "time": "09:60"},
        {"calendar": "XNYS", "period": "month", "ordinal": 1},
    ],
)
def test_invalid_configs_are_refused(config):
    with pytest.raises(ValidationError):
        TradingDayTriggerConfig.model_validate(config)


def test_config_accepts_bounds_and_negative_ordinals():
    expected = {
        ("day", 1),
        ("week", 7),
        ("month", -31),
        ("quarter", 92),
        ("year", -366),
        ("month_of_year", -31),
    }
    for period, ordinal in expected:
        data = {"calendar": "XNYS", "period": period, "ordinal": ordinal, "time": "23:59"}
        if period == "month_of_year":
            data["month"] = 3
        config = TradingDayTriggerConfig.model_validate(data)
        assert (config.period, config.ordinal) == (period, ordinal)
