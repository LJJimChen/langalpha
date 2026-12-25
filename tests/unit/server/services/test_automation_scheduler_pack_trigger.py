"""A clock-scheduled pack trigger is claimed, rescheduled and dispatched."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest

from src.server.services.automation_scheduler import AutomationScheduler
from tests.unit.server.services.test_automation_scheduler import (
    _MOD,
    _make_automation,
    _quiet_sweep,
)


@pytest.fixture(autouse=True)
def _reset_scheduler():
    AutomationScheduler._instance = None
    yield
    AutomationScheduler._instance = None


@pytest.mark.asyncio
@pytest.mark.pack("finance")
@patch(f"{_MOD}.automation_next_run")
@patch(f"{_MOD}.exec_db")
@patch(f"{_MOD}.auto_db")
@patch(f"{_MOD}.AutomationExecutor")
async def test_poll_reschedules_a_claimed_trading_day_row(
    mock_executor_cls, mock_auto_db, mock_exec_db, mock_next_run
):
    mock_executor = AsyncMock()
    mock_executor_cls.get_instance.return_value = mock_executor
    next_run = datetime(2030, 10, 31, 21, 0, tzinfo=timezone.utc)
    mock_next_run.return_value = next_run
    config = {"calendar": "XNYS", "period": "month", "ordinal": -1, "time": "16:00"}
    automation = _make_automation(
        trigger_type="trading_day",
        cron_expression=None,
        trigger_config=config,
        timezone_name="America/New_York",
    )
    mock_auto_db.claim_due_automations = AsyncMock(return_value=[automation])
    mock_auto_db.update_automation_next_run = AsyncMock()
    _quiet_sweep(mock_exec_db)

    scheduler = AutomationScheduler()
    await scheduler._poll_once()
    await asyncio.gather(*scheduler._running_tasks, scheduler._sweep_task)

    mock_next_run.assert_called_once()
    args = mock_next_run.call_args.args
    assert args[0] == "trading_day"
    assert args[1] == config
    assert args[3] == "America/New_York"
    mock_auto_db.update_automation_next_run.assert_awaited_once_with(
        automation["automation_id"], next_run
    )
    claim_kwargs = mock_auto_db.claim_due_automations.await_args.kwargs
    assert "trading_day" in claim_kwargs["trigger_types"]
    assert "price" not in claim_kwargs["trigger_types"]
    mock_executor.execute.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.pack("finance")
@patch(f"{_MOD}.automation_next_run")
@patch(f"{_MOD}.exec_db")
@patch(f"{_MOD}.auto_db")
@patch(f"{_MOD}.AutomationExecutor")
async def test_a_failed_pack_reschedule_still_dispatches_the_claimed_row(
    mock_executor_cls, mock_auto_db, mock_exec_db, mock_next_run
):
    mock_executor = AsyncMock()
    mock_executor_cls.get_instance.return_value = mock_executor
    mock_next_run.side_effect = ValueError("bad config")
    automation = _make_automation(
        trigger_type="trading_day",
        cron_expression=None,
        trigger_config={"calendar": "NOPE"},
        timezone_name="UTC",
    )
    mock_auto_db.claim_due_automations = AsyncMock(return_value=[automation])
    mock_auto_db.update_automation_next_run = AsyncMock()
    _quiet_sweep(mock_exec_db)

    scheduler = AutomationScheduler()
    await scheduler._poll_once()
    await asyncio.gather(*scheduler._running_tasks, scheduler._sweep_task)

    mock_auto_db.update_automation_next_run.assert_not_awaited()
    mock_executor.execute.assert_awaited_once()
