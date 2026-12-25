"""Lifecycle handling of finance's clock-scheduled trading-day trigger."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest

from src.server.models.automation import AutomationCreate
from src.server.services.automations import lifecycle
from src.server.services.automations.lifecycle import (
    AutomationRefusal,
    create_automation,
    resume_automation,
    update_automation,
)
from tests.unit.server.services.automations.test_lifecycle_price import (
    AUTO_ID,
    HOME,
    USER_ID,
    _make_automation_row,
)

pytestmark = pytest.mark.pack("finance")

_AUTO_DB = "src.server.services.automations.lifecycle.auto_db"

CONFIG = {"calendar": "XNYS", "period": "month", "ordinal": -1, "time": "16:00"}
# 2026-12-10 12:00 UTC: December's last New York session is the 31st, 16:00 EST.
EXPECTED_NEXT_RUN = datetime(2026, 12, 31, 21, 0, tzinfo=timezone.utc)


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 10, 12, 0, tzinfo=tz)


@pytest.fixture(autouse=True)
def _home(monkeypatch):
    monkeypatch.setattr(lifecycle, "_home", AsyncMock(return_value=HOME))


@pytest.fixture
def frozen_now(monkeypatch):
    monkeypatch.setattr(lifecycle, "datetime", _FrozenDateTime)


def _create_data(**overrides) -> AutomationCreate:
    data = {
        "name": "Month-end close",
        "trigger_type": "trading_day",
        "trigger_config": CONFIG,
        "timezone": "America/New_York",
        "workspace_id": HOME,
        "instruction": "Summarize the month's market action.",
    }
    data.update(overrides)
    return AutomationCreate(**data)


@pytest.mark.asyncio
@patch(_AUTO_DB)
async def test_create_schedules_the_first_trading_day_run(mock_auto_db, frozen_now):
    expected = _make_automation_row(
        trigger_type="trading_day",
        cron_expression=None,
        trigger_config=CONFIG,
        next_run_at=EXPECTED_NEXT_RUN,
    )
    mock_auto_db.create_automation = AsyncMock(return_value=expected)

    result = await create_automation(USER_ID, _create_data())

    assert result["trigger_type"] == "trading_day"
    call_kwargs = mock_auto_db.create_automation.call_args.kwargs
    assert call_kwargs["trigger_type"] == "trading_day"
    assert call_kwargs["trigger_config"] == CONFIG
    assert call_kwargs["next_run_at"] == EXPECTED_NEXT_RUN


@pytest.mark.asyncio
@patch(_AUTO_DB)
async def test_create_every_trading_day_schedules_the_next_session(mock_auto_db, frozen_now):
    config = {**CONFIG, "period": "day", "ordinal": 1, "time": "09:30"}
    expected_run = datetime(2026, 12, 10, 14, 30, tzinfo=timezone.utc)
    mock_auto_db.create_automation = AsyncMock(
        return_value=_make_automation_row(
            trigger_type="trading_day",
            cron_expression=None,
            trigger_config=config,
            next_run_at=expected_run,
        )
    )

    await create_automation(USER_ID, _create_data(trigger_config=config))

    assert mock_auto_db.create_automation.call_args.kwargs["next_run_at"] == expected_run


@pytest.mark.asyncio
@patch(_AUTO_DB)
async def test_create_refuses_invalid_trading_day_config(mock_auto_db, frozen_now):
    invalid = {**CONFIG, "ordinal": 0}

    with pytest.raises(AutomationRefusal, match="Invalid trading_day trigger config") as refused:
        await create_automation(USER_ID, _create_data(trigger_config=invalid))

    assert refused.value.field == "trigger_config"
    mock_auto_db.create_automation.assert_not_called()


@pytest.mark.asyncio
@patch(_AUTO_DB)
async def test_update_config_reschedules_an_active_row(mock_auto_db, frozen_now):
    current = _make_automation_row(
        trigger_type="trading_day",
        cron_expression=None,
        trigger_config=CONFIG,
        next_run_at=datetime(2026, 11, 30, 21, 0, tzinfo=timezone.utc),
        status="active",
    )
    updated = {**current, "trigger_config": {**CONFIG, "ordinal": 1}, "next_run_at": EXPECTED_NEXT_RUN}
    mock_auto_db.get_automation = AsyncMock(return_value=current)
    mock_auto_db.update_automation = AsyncMock(return_value=updated)

    await update_automation(
        AUTO_ID,
        USER_ID,
        {"trigger_config": {**CONFIG, "ordinal": 1}},
    )

    kwargs = mock_auto_db.update_automation.call_args.kwargs
    assert kwargs["trigger_config"] == {**CONFIG, "ordinal": 1}
    assert "next_run_at" in kwargs


@pytest.mark.asyncio
@patch(_AUTO_DB)
async def test_update_timezone_reschedules_an_active_row(mock_auto_db, frozen_now):
    current = _make_automation_row(
        trigger_type="trading_day",
        cron_expression=None,
        trigger_config=CONFIG,
        next_run_at=datetime(2026, 11, 30, 21, 0, tzinfo=timezone.utc),
        status="active",
        timezone="America/New_York",
    )
    mock_auto_db.get_automation = AsyncMock(return_value=current)
    mock_auto_db.update_automation = AsyncMock(return_value=current)

    await update_automation(AUTO_ID, USER_ID, {"timezone": "Asia/Tokyo"})

    kwargs = mock_auto_db.update_automation.call_args.kwargs
    # Dec 31 16:00 Tokyo is 07:00 UTC.
    assert kwargs["next_run_at"] == datetime(2026, 12, 31, 7, 0, tzinfo=timezone.utc)


@pytest.mark.asyncio
@patch(_AUTO_DB)
async def test_update_on_paused_row_validates_but_does_not_schedule(mock_auto_db, frozen_now):
    current = _make_automation_row(
        trigger_type="trading_day",
        cron_expression=None,
        trigger_config=CONFIG,
        next_run_at=None,
        status="paused",
    )
    mock_auto_db.get_automation = AsyncMock(return_value=current)
    mock_auto_db.update_automation = AsyncMock(return_value=current)

    await update_automation(
        AUTO_ID,
        USER_ID,
        {"trigger_config": {**CONFIG, "ordinal": 1}},
    )

    kwargs = mock_auto_db.update_automation.call_args.kwargs
    assert "next_run_at" not in kwargs

    with pytest.raises(AutomationRefusal, match="Invalid trading_day trigger config") as refused:
        await update_automation(
            AUTO_ID,
            USER_ID,
            {"trigger_config": {**CONFIG, "calendar": "NOPE"}},
        )
    assert refused.value.field == "trigger_config"
    assert mock_auto_db.update_automation.await_count == 1


@pytest.mark.asyncio
@patch(_AUTO_DB)
async def test_resume_reschedules_a_paused_trading_day_row(mock_auto_db, frozen_now):
    paused = _make_automation_row(
        trigger_type="trading_day",
        cron_expression=None,
        trigger_config=CONFIG,
        next_run_at=None,
        status="paused",
        timezone="America/New_York",
    )
    mock_auto_db.get_automation = AsyncMock(return_value=paused)
    mock_auto_db.update_automation = AsyncMock(return_value=paused)

    await resume_automation(AUTO_ID, USER_ID)

    kwargs = mock_auto_db.update_automation.call_args.kwargs
    assert kwargs["status"] == "active"
    assert kwargs["next_run_at"] == EXPECTED_NEXT_RUN


@pytest.mark.asyncio
@patch(_AUTO_DB)
async def test_resume_refuses_a_row_with_invalid_config(mock_auto_db, frozen_now):
    paused = _make_automation_row(
        trigger_type="trading_day",
        cron_expression=None,
        trigger_config={**CONFIG, "ordinal": 0},
        next_run_at=None,
        status="paused",
    )
    mock_auto_db.get_automation = AsyncMock(return_value=paused)

    with pytest.raises(AutomationRefusal, match="Invalid trading_day trigger config"):
        await resume_automation(AUTO_ID, USER_ID)

    mock_auto_db.update_automation.assert_not_called()
