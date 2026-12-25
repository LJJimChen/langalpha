"""The yearly SSE calendar sync and its automation rescheduling."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import httpx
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


def test_calendar_status_requires_all_three_markets(monkeypatch):
    last = {
        "XSHG": datetime(2027, 12, 31, tzinfo=timezone.utc).date(),
        "XHKG": datetime(2027, 12, 29, tzinfo=timezone.utc).date(),
        "XNYS": datetime(2027, 12, 31, tzinfo=timezone.utc).date(),
    }
    monkeypatch.setattr(
        calendar_holidays,
        "extra_holidays_for_year",
        lambda calendar_id, year: ("2027-01-01",) if calendar_id == "XSHG" else (),
    )
    monkeypatch.setattr(
        calendar_holidays,
        "calendar_range",
        lambda calendar_id: (
            datetime(2000, 1, 1, tzinfo=timezone.utc).date(),
            last[calendar_id],
        ),
    )
    now = datetime(2026, 12, 26, 16, 0, tzinfo=timezone.utc)
    status = asyncio.run(calendar_holidays.calendar_status(now))
    assert status["target_year"] == 2027
    assert status["complete"] is True
    assert set(status["calendars"]) == {"XSHG", "XHKG", "XNYS"}

    last["XNYS"] = datetime(2026, 12, 31, tzinfo=timezone.utc).date()
    status = asyncio.run(calendar_holidays.calendar_status(now))
    assert status["complete"] is False
    assert status["calendars"]["XNYS"]["complete"] is False


def test_maintenance_automation_activates_once_per_target_year(monkeypatch):
    from src.server.database import automation as auto_db
    from src.server.services.automations import lifecycle

    rows = [
        {
            "automation_id": "aid",
            "user_id": "uid",
            "status": "paused",
            "metadata": {"calendar_maintenance": True},
        }
    ]
    resume = AsyncMock()
    update = AsyncMock()
    monkeypatch.setattr(
        calendar_holidays,
        "list_calendar_maintenance_automations",
        AsyncMock(side_effect=lambda: rows),
    )
    monkeypatch.setattr(lifecycle, "resume_automation", resume)
    monkeypatch.setattr(auto_db, "update_automation", update)

    now = datetime(2026, 12, 26, 16, 0, tzinfo=timezone.utc)
    assert asyncio.run(calendar_holidays.ensure_calendar_maintenance_automations(now)) == 1
    resume.assert_awaited_once_with("aid", "uid")
    update.assert_awaited_once_with(
        "aid",
        "uid",
        metadata={"calendar_maintenance": True, "last_target_year": 2027},
    )

    rows[0]["metadata"] = {"calendar_maintenance": True, "last_target_year": 2027}
    rows[0]["status"] = "active"
    assert asyncio.run(calendar_holidays.ensure_calendar_maintenance_automations(now)) == 0


def test_sync_all_reports_errors_and_still_returns_status(monkeypatch):
    monkeypatch.setattr(
        calendar_holidays,
        "refresh_calendar_horizons",
        AsyncMock(side_effect=RuntimeError("horizon failed")),
    )
    monkeypatch.setattr(
        calendar_holidays,
        "_sync_xshg_once",
        AsyncMock(side_effect=RuntimeError("SSE down")),
    )
    monkeypatch.setattr(
        calendar_holidays,
        "ensure_calendar_maintenance_automations",
        AsyncMock(return_value=0),
    )
    monkeypatch.setattr(
        calendar_holidays,
        "calendar_status",
        AsyncMock(
            return_value={
                "target_year": 2027,
                "complete": False,
                "calendars": {"XSHG": {"complete": False}},
            }
        ),
    )
    status = asyncio.run(calendar_holidays.sync_all_market_calendars())
    assert status["complete"] is False
    assert len(status["errors"]) == 2
    assert "horizon failed" in status["errors"][0]
    assert "SSE down" in status["errors"][1]


def test_a_broken_or_reformatted_sse_page_reports_a_reason(monkeypatch):
    monkeypatch.setattr(calendar_holidays, "extra_holidays_for_year", lambda cid, year: ())
    save = AsyncMock()
    monkeypatch.setattr(calendar_holidays, "save_calendar_holidays", save)

    async def format_changed() -> str:
        return "<title>休市安排</title><strong>2028年休市安排</strong><table></table>"

    result = asyncio.run(
        calendar_holidays._sync_xshg_once(
            datetime(2027, 12, 26, 16, 0, tzinfo=timezone.utc),
            fetch_html=format_changed,
        )
    )
    assert result["changed"] is False
    assert "yielded 0" in result["reason"]
    assert "page format may have changed" in result["reason"]
    assert "休市安排" in result["reason"]
    save.assert_not_awaited()

    async def not_found() -> str:
        request = httpx.Request("GET", calendar_holidays.SSE_CLOSED_URL)
        response = httpx.Response(404, request=request)
        response.raise_for_status()
        return ""

    result = asyncio.run(
        calendar_holidays._sync_xshg_once(
            datetime(2027, 12, 26, 16, 0, tzinfo=timezone.utc),
            fetch_html=not_found,
        )
    )
    assert result["changed"] is False
    assert "404" in result["reason"]
    assert calendar_holidays.SSE_CLOSED_URL in result["reason"]
    save.assert_not_awaited()


def test_fallback_submission_is_validated_saved_and_updates_calendar(monkeypatch):
    save = AsyncMock()
    register = MagicMock()
    reconcile = AsyncMock(return_value=0)
    monkeypatch.setattr(calendar_holidays, "save_calendar_holidays", save)
    monkeypatch.setattr(calendar_holidays, "register_calendar_holidays", register)
    monkeypatch.setattr(
        calendar_holidays, "reconcile_future_scheduled_automations", reconcile
    )
    now = datetime(2027, 12, 26, 16, 0, tzinfo=timezone.utc)
    dates = [
        "2028-01-03",
        "2028-01-04",
        "2028-01-05",
        "2028-01-06",
        "2028-01-07",
        "2028-01-08",  # weekend from an announcement range: ignored
        "2028-01-10",
        "2028-01-11",
        "2028-01-12",
    ]
    source = "https://www.sse.com.cn/disclosure/announcement/general/c/c_test.shtml"
    result = asyncio.run(
        calendar_holidays.submit_xshg_holidays(dates, source, now=now)
    )
    expected = tuple(d for d in dates if d != "2028-01-08")
    assert result["changed"] is True
    assert result["holidays"] == 8
    save.assert_awaited_once_with("XSHG", 2028, expected, source)
    register.assert_called_once_with("XSHG", expected)
    reconcile.assert_awaited_once_with(now)

    with pytest.raises(ValueError, match="sse.com.cn"):
        asyncio.run(
            calendar_holidays.submit_xshg_holidays(
                dates, "https://example.com/holidays", now=now
            )
        )
    with pytest.raises(ValueError, match="at least"):
        asyncio.run(
            calendar_holidays.submit_xshg_holidays(
                dates[:3], source, now=now
            )
        )
    with pytest.raises(ValueError, match="not in target year"):
        asyncio.run(
            calendar_holidays.submit_xshg_holidays(
                dates[:-1] + ["2029-01-03"], source, now=now
            )
        )


def test_sync_all_surfaces_xshg_reason_in_errors_and_calendar(monkeypatch):
    monkeypatch.setattr(
        calendar_holidays, "refresh_calendar_horizons", AsyncMock(return_value=())
    )
    monkeypatch.setattr(
        calendar_holidays,
        "_sync_xshg_once",
        AsyncMock(
            return_value={
                "changed": False,
                "year": 2028,
                "reason": "SSE page format may have changed",
            }
        ),
    )
    monkeypatch.setattr(
        calendar_holidays,
        "ensure_calendar_maintenance_automations",
        AsyncMock(return_value=0),
    )
    monkeypatch.setattr(
        calendar_holidays,
        "calendar_status",
        AsyncMock(
            return_value={
                "target_year": 2028,
                "complete": False,
                "calendars": {"XSHG": {"complete": False}},
            }
        ),
    )
    status = asyncio.run(calendar_holidays.sync_all_market_calendars())
    assert status["complete"] is False
    assert status["errors"] == ["xshg: SSE page format may have changed"]
    assert status["calendars"]["XSHG"]["reason"] == "SSE page format may have changed"
