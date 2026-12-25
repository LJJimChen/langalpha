"""Agent tool for the yearly market-calendar maintenance thread."""

from __future__ import annotations

import json

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool


@tool
async def sync_market_calendars(config: RunnableConfig) -> str:
    """Check and fill the target year's trading calendars for A-shares, Hong Kong and the US.

    Checks XSHG's official closures plus the XHKG and XNYS horizons, fetches
    any missing data, and pauses the calling calendar-maintenance automation
    once all three calendars cover the target year.

    Returns:
        JSON status with target_year, complete, per-calendar last_session and
        coverage, plus automation_paused when this run was an automation.
    """
    from src.server.database.calendar_holidays import (
        pause_calendar_maintenance_automation,
    )
    from src.server.services.calendar_holidays import sync_all_market_calendars

    status = await sync_all_market_calendars()
    metadata = (config or {}).get("metadata") or {}
    automation_id = metadata.get("automation_id")
    paused = False
    if status.get("complete") and automation_id:
        paused = await pause_calendar_maintenance_automation(str(automation_id))
    status["automation_paused"] = paused
    return json.dumps(status, ensure_ascii=False, sort_keys=True)
