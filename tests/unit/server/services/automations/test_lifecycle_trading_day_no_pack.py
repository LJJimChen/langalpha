"""A trading-day automation is refused while finance's pack is not running."""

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

_AUTO_DB = "src.server.services.automations.lifecycle.auto_db"
_NOT_HERE = "trigger_type 'trading_day' is not available on this server"
CONFIG = {"calendar": "XNYS", "period": "month", "ordinal": -1, "time": "16:00"}


@pytest.fixture(autouse=True)
def _home(monkeypatch):
    monkeypatch.setattr(lifecycle, "_home", AsyncMock(return_value=HOME))


def _create_data():
    return AutomationCreate(
        name="Month-end",
        trigger_type="trading_day",
        trigger_config=CONFIG,
        timezone="America/New_York",
        workspace_id=HOME,
        instruction="Go.",
    )


def _row(**overrides):
    return _make_automation_row(
        trigger_type="trading_day",
        cron_expression=None,
        trigger_config=CONFIG,
        next_run_at=None,
        **overrides,
    )


@pytest.mark.asyncio
@patch(_AUTO_DB)
async def test_create_is_refused_with_no_pack(mock_auto_db, without_finance):
    with pytest.raises(AutomationRefusal, match=_NOT_HERE) as refused:
        await create_automation(USER_ID, _create_data())

    assert refused.value.field == "trigger_type"
    mock_auto_db.create_automation.assert_not_called()


@pytest.mark.asyncio
@patch(_AUTO_DB)
async def test_an_edit_to_the_trigger_is_refused_with_no_pack(mock_auto_db, without_finance):
    mock_auto_db.get_automation = AsyncMock(return_value=_row())

    with pytest.raises(AutomationRefusal, match=_NOT_HERE) as refused:
        await update_automation(AUTO_ID, USER_ID, {"trigger_config": CONFIG})

    assert refused.value.field == "trigger_type"
    mock_auto_db.update_automation.assert_not_called()


@pytest.mark.asyncio
@patch(_AUTO_DB)
async def test_a_row_left_from_before_is_still_edited_otherwise(mock_auto_db, without_finance):
    row = _row()
    mock_auto_db.get_automation = AsyncMock(return_value=row)
    mock_auto_db.update_automation = AsyncMock(return_value=row)

    await update_automation(AUTO_ID, USER_ID, {"name": "Renamed"})

    assert mock_auto_db.update_automation.await_count == 1


@pytest.mark.asyncio
@patch(_AUTO_DB)
async def test_a_paused_row_is_not_resumed_with_no_pack(mock_auto_db, without_finance):
    mock_auto_db.get_automation = AsyncMock(return_value=_row(status="paused"))

    with pytest.raises(AutomationRefusal, match=_NOT_HERE):
        await resume_automation(AUTO_ID, USER_ID)

    mock_auto_db.update_automation.assert_not_called()
