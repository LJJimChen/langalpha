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
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

import httpx

from market_protocol.calendar_holidays import (
    extra_holidays_for_year,
    parse_sse_closed_holidays,
)
from market_protocol.calendars import (
    calendar_range,
    refresh_rule_calendars_for_next_year,
    register_calendar_holidays,
)
from src.server.database.calendar_holidays import (
    list_active_scheduled_automations,
    list_calendar_maintenance_automations,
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


def _utc_now(now: datetime | None = None) -> datetime:
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def target_calendar_year(now: datetime | None = None) -> int:
    """The calendar year the yearly maintenance targets.

    From Dec 25 onward it is next year; otherwise it is the current year,
    which catches a schedule published late across New Year.
    """
    local_date = _utc_now(now).astimezone(SSE_TIMEZONE).date()
    if local_date.month == 12 and local_date.day >= 25:
        return local_date.year + 1
    return local_date.year


async def refresh_calendar_horizons(now: datetime | None = None) -> tuple[str, ...]:
    """Rebuild XNYS/XHKG when the next-year horizon advances."""
    refreshed = refresh_rule_calendars_for_next_year()
    if refreshed:
        rescheduled = await reconcile_future_scheduled_automations(now)
        logger.info(
            "calendar_horizons.refreshed | calendars=%s rescheduled=%s",
            ",".join(refreshed),
            rescheduled,
        )
    return refreshed


async def calendar_status(now: datetime | None = None) -> dict[str, Any]:
    """Verification status for the target year's A-share, HK and US calendars."""
    now_utc = _utc_now(now)
    year = target_calendar_year(now_utc)
    xshg_dates = extra_holidays_for_year(SSE_CALENDAR_ID, year)
    xshg_last = calendar_range(SSE_CALENDAR_ID)[1]
    xhkg_last = calendar_range("XHKG")[1]
    xnys_last = calendar_range("XNYS")[1]
    calendars = {
        "XSHG": {
            "label": "A股",
            "complete": bool(xshg_dates) and xshg_last.year >= year,
            "last_session": xshg_last.isoformat(),
            "verified_holidays": len(xshg_dates),
        },
        "XHKG": {
            "label": "港股",
            "complete": xhkg_last.year >= year,
            "last_session": xhkg_last.isoformat(),
        },
        "XNYS": {
            "label": "美股",
            "complete": xnys_last.year >= year,
            "last_session": xnys_last.isoformat(),
        },
    }
    return {
        "target_year": year,
        "complete": all(item["complete"] for item in calendars.values()),
        "calendars": calendars,
    }


async def sync_all_market_calendars(now: datetime | None = None) -> dict[str, Any]:
    """Refresh horizons and A-share holidays, then report coverage."""
    errors: list[str] = []
    for label, call in (
        ("horizons", refresh_calendar_horizons(now)),
        ("xshg", sync_once(now)),
        (
            "maintenance",
            ensure_calendar_maintenance_automations(now),
        ),
    ):
        try:
            await call
        except Exception as exc:
            errors.append(f"{label}: {exc}")
            logger.warning("calendar_sync.%s.failed", label, exc_info=True)
    status = await calendar_status(now)
    if errors:
        status["errors"] = errors
    return status


async def ensure_calendar_maintenance_automations(
    now: datetime | None = None,
) -> int:
    """Activate the yearly maintenance thread once per target year."""
    from src.server.database import automation as auto_db
    from src.server.services.automations.lifecycle import resume_automation

    now_utc = _utc_now(now)
    target_year = target_calendar_year(now_utc)
    activated = 0
    for row in await list_calendar_maintenance_automations():
        metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        if metadata.get("last_target_year") == target_year:
            continue
        automation_id = str(row["automation_id"])
        user_id = row["user_id"]
        if row["status"] != "active":
            try:
                await resume_automation(automation_id, user_id)
            except Exception:
                logger.warning(
                    "calendar_maintenance.resume_failed | automation_id=%s status=%s",
                    automation_id,
                    row["status"],
                    exc_info=True,
                )
                continue
        metadata = {**metadata, "last_target_year": target_year}
        await auto_db.update_automation(
            automation_id, user_id, metadata=metadata
        )
        activated += 1
        logger.info(
            "calendar_maintenance.activated | automation_id=%s target_year=%s",
            automation_id,
            target_year,
        )
    return activated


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
    now_utc = _utc_now(now)
    target_year = target_calendar_year(now_utc)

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
            for label, call in (
                ("horizons", refresh_calendar_horizons),
                ("holidays", sync_once),
                ("maintenance", ensure_calendar_maintenance_automations),
            ):
                try:
                    await call()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.warning(
                        "calendar_holidays.%s.failed", label, exc_info=True
                    )
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=SYNC_INTERVAL_S)
            except TimeoutError:
                pass
