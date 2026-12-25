"""Fetch the next year's exchange holiday schedule and refresh calendar data.

The SSE publishes its next-year closure schedule late in December. A worker
checks for a missing current or next year, reads the official page, saves the
verified weekdays, rebuilds the in-process XSHG calendar, and moves future
pack-scheduled automation runs that the old projected calendar had placed on
a holiday. The saved rows let other workers and restarts start with the same
verified closures.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import ClassVar
from zoneinfo import ZoneInfo

import httpx

from market_protocol.calendar_holidays import (
    extra_holidays_for_year,
    parse_sse_closed_holidays,
)
from market_protocol.calendars import register_calendar_holidays
from src.server.database.calendar_holidays import (
    list_active_scheduled_automations,
    load_saved_calendar_holidays,
    replace_active_automation_next_run,
    save_calendar_holidays,
)

logger = logging.getLogger(__name__)

SSE_CALENDAR_ID = "XSHG"
SSE_CLOSED_URL = "https://www.sse.com.cn/disclosure/dealinstruc/closed/"
SSE_TIMEZONE = ZoneInfo("Asia/Shanghai")
SYNC_INTERVAL_S = 6 * 3600
FETCH_TIMEOUT_S = 15.0
MIN_HOLIDAYS_FOR_YEAR = 8

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
}


async def install_saved_calendar_holidays() -> int:
    """Load persisted holiday closures into this worker's calendar registry."""
    saved = await load_saved_calendar_holidays()
    installed = 0
    for calendar_id, dates in saved.items():
        try:
            register_calendar_holidays(calendar_id, dates)
        except ValueError:
            logger.warning("calendar_holidays.saved.unknown_calendar | calendar_id=%s", calendar_id)
            continue
        installed += 1
    return installed


async def reconcile_future_scheduled_automations(
    now: datetime | None = None,
) -> int:
    """Move future pack-triggered runs whose computed time changed after a calendar update.

    A past due run is left for the scheduler, so a restart never skips a run
    that was missed while offline.
    """
    from src.packs import automation_next_run, automation_scheduled

    now_utc = (now or datetime.now(timezone.utc))
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    now_utc = now_utc.astimezone(timezone.utc)
    changed = 0
    for row in await list_active_scheduled_automations():
        trigger_type = row["trigger_type"]
        if not automation_scheduled(trigger_type):
            continue
        expected = row["next_run_at"]
        if expected is None or expected <= now_utc:
            continue
        try:
            computed = automation_next_run(
                trigger_type,
                row["trigger_config"],
                now_utc,
                row["timezone"] or "UTC",
            )
        except Exception:
            logger.warning(
                "calendar_holidays.reschedule.failed | automation_id=%s trigger_type=%s",
                row["automation_id"],
                trigger_type,
                exc_info=True,
            )
            continue
        if computed is None or computed == expected:
            continue
        if await replace_active_automation_next_run(
            row["automation_id"], expected, computed
        ):
            changed += 1
            logger.info(
                "calendar_holidays.rescheduled | automation_id=%s old=%s new=%s",
                row["automation_id"],
                expected.isoformat(),
                computed.isoformat(),
            )
    return changed


async def _fetch_sse_closed_html() -> str:
    async with httpx.AsyncClient(
        timeout=FETCH_TIMEOUT_S, follow_redirects=True, headers=_HEADERS
    ) as client:
        response = await client.get(SSE_CLOSED_URL)
        response.raise_for_status()
        return response.text


async def sync_once(
    now: datetime | None = None,
    *,
    fetch_html: Callable[[], Awaitable[str]] = _fetch_sse_closed_html,
) -> bool:
    """Fetch and install the target year's SSE closures if they are missing."""
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    local_date = now_utc.astimezone(SSE_TIMEZONE).date()
    # The last week of the year targets next year's schedule; earlier (and
    # early January) targets this year's, catching an announcement that came
    # after the last calendar sync.
    if local_date.month == 12 and local_date.day >= 25:
        target_year = local_date.year + 1
    else:
        target_year = local_date.year

    if extra_holidays_for_year(SSE_CALENDAR_ID, target_year):
        return False

    html = await fetch_html()
    holiday_dates = parse_sse_closed_holidays(html, target_year)
    if len(holiday_dates) < MIN_HOLIDAYS_FOR_YEAR:
        logger.warning(
            "calendar_holidays.fetch.unavailable | calendar_id=%s year=%s parsed=%s",
            SSE_CALENDAR_ID,
            target_year,
            len(holiday_dates),
        )
        return False

    await save_calendar_holidays(
        SSE_CALENDAR_ID, target_year, holiday_dates, SSE_CLOSED_URL
    )
    register_calendar_holidays(SSE_CALENDAR_ID, holiday_dates)
    rescheduled = await reconcile_future_scheduled_automations(now_utc)
    logger.info(
        "calendar_holidays.updated | calendar_id=%s year=%s holidays=%s rescheduled=%s",
        SSE_CALENDAR_ID,
        target_year,
        len(holiday_dates),
        rescheduled,
    )
    return True


class CalendarHolidaySyncer:
    """Per-worker loop that checks once at startup and then periodically."""

    _instance: ClassVar["CalendarHolidaySyncer | None"] = None

    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    @classmethod
    def get_instance(cls) -> "CalendarHolidaySyncer":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        cls._instance = None

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(self._loop(), name="calendar-holiday-syncer")
        logger.info("[CalendarHolidaySyncer] started")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stop.set()
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await sync_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("calendar_holidays.sync.failed", exc_info=True)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=SYNC_INTERVAL_S)
            except TimeoutError:
                pass
