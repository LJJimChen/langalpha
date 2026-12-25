"""The calendar-maintenance agent tool's status and auto-pause contract."""

from unittest.mock import AsyncMock

from src.server.database import calendar_holidays as calendar_db
from src.server.services import calendar_holidays as calendar_service
from src.tools.market_data.calendar_tool import sync_market_calendars


def _tool_coro():
    return getattr(sync_market_calendars, "coroutine", None) or sync_market_calendars.func


def test_complete_sync_pauses_the_calling_maintenance_automation(monkeypatch):
    status = {
        "target_year": 2027,
        "complete": True,
        "calendars": {"XSHG": {"complete": True}},
    }
    monkeypatch.setattr(
        calendar_service,
        "sync_all_market_calendars",
        AsyncMock(return_value=status),
    )
    pause = AsyncMock(return_value=True)
    monkeypatch.setattr(
        calendar_db, "pause_calendar_maintenance_automation", pause
    )

    import asyncio
    import json

    result = json.loads(
        asyncio.run(
            _tool_coro()({"metadata": {"automation_id": "automation-1"}})
        )
    )
    assert result["complete"] is True
    assert result["automation_paused"] is True
    pause.assert_awaited_once_with("automation-1")


def test_fallback_dates_and_source_are_forwarded(monkeypatch):
    status = {
        "target_year": 2028,
        "complete": True,
        "calendars": {"XSHG": {"complete": True}},
    }
    sync = AsyncMock(return_value=status)
    monkeypatch.setattr(calendar_service, "sync_all_market_calendars", sync)
    pause = AsyncMock(return_value=True)
    monkeypatch.setattr(
        calendar_db, "pause_calendar_maintenance_automation", pause
    )

    import asyncio
    import json

    result = json.loads(
        asyncio.run(
            _tool_coro()(
                {"metadata": {}},
                holiday_dates=["2028-01-03"],
                source_url="https://www.sse.com.cn/a.shtml",
            )
        )
    )
    assert result["complete"] is True
    assert result["automation_paused"] is False
    sync.assert_awaited_once_with(
        holiday_dates=["2028-01-03"],
        source_url="https://www.sse.com.cn/a.shtml",
    )
    pause.assert_not_awaited()


def test_incomplete_sync_does_not_pause_the_automation(monkeypatch):
    status = {
        "target_year": 2028,
        "complete": False,
        "calendars": {"XSHG": {"complete": False}},
    }
    monkeypatch.setattr(
        calendar_service,
        "sync_all_market_calendars",
        AsyncMock(return_value=status),
    )
    pause = AsyncMock(return_value=True)
    monkeypatch.setattr(
        calendar_db, "pause_calendar_maintenance_automation", pause
    )

    import asyncio
    import json

    result = json.loads(
        asyncio.run(
            _tool_coro()({"metadata": {"automation_id": "automation-1"}})
        )
    )
    assert result["complete"] is False
    assert result["automation_paused"] is False
    pause.assert_not_awaited()
