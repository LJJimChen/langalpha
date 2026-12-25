"""The yearly SSE calendar sync and its automation rescheduling."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

import src.packs as packs
from src.server.services import calendar_holidays


SSE_2028_SAMPLE = """
<strong>2028年休市安排</strong>
<table><tbody>
  <tr><td>元旦：</td><td>1月1日（星期六）至1月3日（星期一）休市，
    1月4日（星期二）起照常开市。</td></tr>
</tbody></table>
"""


def test_the_last_week_of_the_year_targets_next_year(monkeypatch):
    monkeypatch.setattr(
        calendar_holidays,
        "extra_holidays_for_year",
        lambda calendar_id, year: (),
    )
    monkeypatch.setattr(calendar_holidays, "MIN_HOLIDAYS_FOR_YEAR", 1)
    save = AsyncMock()
    register = MagicMock()
    reconcile = AsyncMock(return_value=2)
    monkeypatch.setattr(calendar_holidays, "save_calendar_holidays", save)
    monkeypatch.setattr(calendar_holidays, "register_calendar_holidays", register)
    monkeypatch.setattr(
        calendar_holidays, "reconcile_future_scheduled_automations", reconcile
    )

    async def fetch() -> str:
        return SSE_2028_SAMPLE

    now = datetime(2027, 12, 26, 16, 0, tzinfo=timezone.utc)
    assert asyncio.run(calendar_holidays.sync_once(now, fetch_html=fetch)) is True
    save.assert_awaited_once_with(
        "XSHG", 2028, ("2028-01-03",), calendar_holidays.SSE_CLOSED_URL
    )
    register.assert_called_once_with("XSHG", ("2028-01-03",))
    reconcile.assert_awaited_once_with(now)


def test_a_known_year_skips_the_network(monkeypatch):
    monkeypatch.setattr(
        calendar_holidays,
        "extra_holidays_for_year",
        lambda calendar_id, year: ("2028-01-03",),
    )

    async def fail() -> str:
        raise AssertionError("network should not be requested")

    now = datetime(2027, 12, 26, 16, 0, tzinfo=timezone.utc)
    assert asyncio.run(calendar_holidays.sync_once(now, fetch_html=fail)) is False


def test_early_january_targets_the_current_year(monkeypatch):
    seen: list[int] = []

    def known(calendar_id: str, year: int):
        seen.append(year)
        return ()

    monkeypatch.setattr(calendar_holidays, "extra_holidays_for_year", known)
    monkeypatch.setattr(calendar_holidays, "MIN_HOLIDAYS_FOR_YEAR", 1)
    save = AsyncMock()
    monkeypatch.setattr(calendar_holidays, "save_calendar_holidays", save)
    monkeypatch.setattr(calendar_holidays, "register_calendar_holidays", MagicMock())
    monkeypatch.setattr(
        calendar_holidays, "reconcile_future_scheduled_automations", AsyncMock()
    )

    async def fetch() -> str:
        return SSE_2028_SAMPLE

    # Shanghai is already Jan 3 2028, so the target is 2028, not 2029.
    now = datetime(2028, 1, 2, 16, 0, tzinfo=timezone.utc)
    assert asyncio.run(calendar_holidays.sync_once(now, fetch_html=fetch)) is True
    assert seen == [2028]
    assert save.await_args.args[1] == 2028


def test_a_short_or_unavailable_schedule_is_not_saved(monkeypatch):
    monkeypatch.setattr(
        calendar_holidays,
        "extra_holidays_for_year",
        lambda calendar_id, year: (),
    )
    save = AsyncMock()
    monkeypatch.setattr(calendar_holidays, "save_calendar_holidays", save)

    async def fetch() -> str:
        return "<strong>2028年休市安排</strong><table></table>"

    now = datetime(2027, 12, 26, 16, 0, tzinfo=timezone.utc)
    assert asyncio.run(calendar_holidays.sync_once(now, fetch_html=fetch)) is False
    save.assert_not_awaited()


def test_future_scheduled_runs_move_but_past_runs_are_left_alone(monkeypatch):
    old = datetime(2027, 1, 1, 1, 0, tzinfo=timezone.utc)
    past = datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc)
    new = datetime(2027, 1, 4, 1, 0, tzinfo=timezone.utc)
    rows = [
        {
            "automation_id": "a",
            "trigger_type": "trading_day",
            "trigger_config": {"calendar": "XSHG"},
            "timezone": "Asia/Shanghai",
            "next_run_at": old,
        },
        {
            "automation_id": "b",
            "trigger_type": "trading_day",
            "trigger_config": {"calendar": "XSHG"},
            "timezone": "Asia/Shanghai",
            "next_run_at": past,
        },
    ]
    replace = AsyncMock(return_value=True)
    monkeypatch.setattr(
        calendar_holidays, "list_active_scheduled_automations", AsyncMock(return_value=rows)
    )
    monkeypatch.setattr(
        calendar_holidays, "replace_active_automation_next_run", replace
    )
    monkeypatch.setattr(packs, "automation_scheduled", lambda trigger: trigger == "trading_day")
    monkeypatch.setattr(packs, "automation_next_run", lambda *args: new)

    moved = asyncio.run(
        calendar_holidays.reconcile_future_scheduled_automations(
            datetime(2026, 12, 26, 16, 0, tzinfo=timezone.utc)
        )
    )
    assert moved == 1
    replace.assert_awaited_once_with("a", old, new)


@pytest.mark.parametrize("year", [2028, 2029])
def test_saved_years_are_loaded_for_future_years(monkeypatch, year):
    register = MagicMock()
    monkeypatch.setattr(
        calendar_holidays,
        "load_saved_calendar_holidays",
        AsyncMock(return_value={"XSHG": (f"{year}-01-03",)}),
    )
    monkeypatch.setattr(calendar_holidays, "register_calendar_holidays", register)

    assert asyncio.run(calendar_holidays.install_saved_calendar_holidays()) == 1
    register.assert_called_once_with("XSHG", (f"{year}-01-03",))
