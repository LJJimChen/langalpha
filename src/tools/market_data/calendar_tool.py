"""Agent tool for the yearly market-calendar maintenance thread."""

from __future__ import annotations

import json
from typing import List, Optional

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool


@tool
async def sync_market_calendars(
    config: RunnableConfig,
    holiday_dates: Optional[List[str]] = None,
    source_url: Optional[str] = None,
) -> str:
    """Check and fill the target year's trading calendars for A-shares, Hong Kong and the US.

    Calls the server's verified calendar sync first. If the official SSE page
    cannot be fetched or parsed, the agent may fetch the SSE announcement and
    pass holiday_dates (YYYY-MM-DD weekday closures) with source_url for
    validation and saving. When all three calendars cover the target year,
    pauses the calling calendar-maintenance automation.

    Args:
        holiday_dates: Optional fallback list of weekday SSE closure dates (YYYY-MM-DD).
        source_url: Official sse.com.cn URL for the fallback holiday_dates.

    Returns:
        JSON status with target_year, complete, errors and per-calendar reasons,
        plus automation_paused when this run was an automation.
    """
    from src.server.database.calendar_holidays import (
        pause_calendar_maintenance_automation,
    )
    from src.server.services.calendar_holidays import sync_all_market_calendars

    status = await sync_all_market_calendars(
        holiday_dates=holiday_dates,
        source_url=source_url,
    )
    metadata = (config or {}).get("metadata") or {}
    automation_id = metadata.get("automation_id")
    paused = False
    if status.get("complete") and automation_id:
        paused = await pause_calendar_maintenance_automation(str(automation_id))
    status["automation_paused"] = paused
    return json.dumps(status, ensure_ascii=False, sort_keys=True)
