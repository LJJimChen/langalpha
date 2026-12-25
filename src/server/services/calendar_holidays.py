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
import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import date, datetime, timezone
from typing import Any, ClassVar
from urllib.parse import urlparse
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
MAX_HOLIDAYS_FOR_YEAR = 40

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
    xhkg_complete = xhkg_last.year >= year
    xnys_complete = xnys_last.year >= year
    xshg_complete = bool(xshg_dates) and xshg_last.year >= year
    calendars: dict[str, Any] = {
        "XSHG": {
            "label": "A股",
            "complete": xshg_complete,
            "last_session": xshg_last.isoformat(),
            "verified_holidays": len(xshg_dates),
        },
        "XHKG": {
            "label": "港股",
            "complete": xhkg_complete,
            "last_session": xhkg_last.isoformat(),
        },
        "XNYS": {
            "label": "美股",
            "complete": xnys_complete,
            "last_session": xnys_last.isoformat(),
        },
    }
    if not xshg_complete:
        calendars["XSHG"]["reason"] = (
            f"no verified XSHG holidays for {year} (last session {xshg_last.isoformat()})"
        )
    if not xhkg_complete:
        calendars["XHKG"]["reason"] = (
            f"calendar horizon ends at {xhkg_last.isoformat()}, does not cover {year}"
        )
    if not xnys_complete:
        calendars["XNYS"]["reason"] = (
            f"calendar horizon ends at {xnys_last.isoformat()}, does not cover {year}"
        )
    return {
        "target_year": year,
        "complete": all(item["complete"] for item in calendars.values()),
        "calendars": calendars,
    }


async def sync_all_market_calendars(
    now: datetime | None = None,
    *,
    holiday_dates: Sequence[str] | None = None,
    source_url: str | None = None,
) -> dict[str, Any]:
    """Refresh horizons and A-share holidays, then report coverage.

    When *holiday_dates* is supplied (agent fallback after the official page
    changed or became unreachable), it is validated and saved instead of
    fetching the page.
    """
    errors: list[str] = []
    try:
        await refresh_calendar_horizons(now)
    except Exception as exc:
        errors.append(f"horizons: {exc}")
        logger.warning("calendar_sync.horizons.failed", exc_info=True)

    try:
        if holiday_dates is not None:
            result = await submit_xshg_holidays(
                holiday_dates, source_url or "", now=now
            )
        else:
            result = await _sync_xshg_once(now)
        if result.get("reason"):
            errors.append(f"xshg: {result['reason']}")
    except Exception as exc:
        errors.append(f"xshg: {exc}")
        logger.warning("calendar_sync.xshg.failed", exc_info=True)

    try:
        await ensure_calendar_maintenance_automations(now)
    except Exception as exc:
        errors.append(f"maintenance: {exc}")
        logger.warning("calendar_sync.maintenance.failed", exc_info=True)

    status = await calendar_status(now)
    if holiday_dates is not None and not any(
        error.startswith("xshg:") for error in errors
    ):
        status["fallback_submission"] = "applied"
    if errors:
        status["errors"] = errors
        xshg_reason = next(
            (error.split("xshg: ", 1)[1] for error in errors if error.startswith("xshg: ")),
            None,
        )
        if xshg_reason and isinstance(status.get("calendars"), dict):
            xshg = status["calendars"].get("XSHG")
            if isinstance(xshg, dict):
                xshg["reason"] = xshg_reason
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


def _page_title(html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    if not match:
        return ""
    return re.sub(r"\s+", " ", match.group(1)).strip()[:160]


def _describe_fetch_error(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        response = exc.response
        reason = response.reason_phrase or ""
        return (
            f"HTTP {response.status_code} {reason} from {response.request.url}"
        ).strip()
    return f"{type(exc).__name__}: {exc}"


def _parse_submitted_dates(
    holiday_dates: Sequence[str], year: int
) -> tuple[str, ...]:
    if isinstance(holiday_dates, str):
        raise ValueError("holiday_dates must be a list of YYYY-MM-DD dates")
    parsed: set[date] = set()
    for raw in holiday_dates:
        if not isinstance(raw, str):
            raise ValueError("each holiday date must be a YYYY-MM-DD string")
        try:
            day = date.fromisoformat(raw.strip())
        except ValueError as exc:
            raise ValueError(f"invalid holiday date {raw!r}") from exc
        if day.year != year:
            raise ValueError(
                f"holiday date {day.isoformat()} is not in target year {year}"
            )
        if day.weekday() >= 5:
            continue  # official announcements include weekend closures; omit them
        parsed.add(day)
    ordered = tuple(day.isoformat() for day in sorted(parsed))
    if len(ordered) < MIN_HOLIDAYS_FOR_YEAR:
        raise ValueError(
            f"expected at least {MIN_HOLIDAYS_FOR_YEAR} weekday closure dates "
            f"for {year}, got {len(ordered)}"
        )
    if len(ordered) > MAX_HOLIDAYS_FOR_YEAR:
        raise ValueError(
            f"refusing {len(ordered)} weekday closure dates for {year}: "
            f"more than {MAX_HOLIDAYS_FOR_YEAR} looks implausible"
        )
    return ordered


def _official_sse_source(source_url: str) -> str:
    url = (source_url or "").strip()
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not (
        host == "sse.com.cn" or host.endswith(".sse.com.cn")
    ):
        raise ValueError(
            "source_url must be an official http(s) sse.com.cn announcement URL"
        )
    return url


async def submit_xshg_holidays(
    holiday_dates: Sequence[str],
    source_url: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate and persist fallback SSE weekday closures supplied by the agent."""
    now_utc = _utc_now(now)
    target_year = target_calendar_year(now_utc)
    source = _official_sse_source(source_url)
    ordered = _parse_submitted_dates(holiday_dates, target_year)
    await save_calendar_holidays(SSE_CALENDAR_ID, target_year, ordered, source)
    register_calendar_holidays(SSE_CALENDAR_ID, ordered)
    rescheduled = await reconcile_future_scheduled_automations(now_utc)
    logger.info(
        "calendar_holidays.submitted | calendar_id=%s year=%s holidays=%s "
        "source=%s rescheduled=%s",
        SSE_CALENDAR_ID,
        target_year,
        len(ordered),
        source,
        rescheduled,
    )
    return {
        "changed": True,
        "year": target_year,
        "holidays": len(ordered),
        "source": source,
        "reason": None,
    }


async def _sync_xshg_once(
    now: datetime | None = None,
    *,
    fetch_html: Callable[[], Awaitable[str]] = _fetch_sse_closed_html,
) -> dict[str, Any]:
    """Fetch and store SSE closures; return details about what happened."""
    now_utc = _utc_now(now)
    target_year = target_calendar_year(now_utc)

    if extra_holidays_for_year(SSE_CALENDAR_ID, target_year):
        return {"changed": False, "year": target_year, "reason": None}

    try:
        html = await fetch_html()
    except Exception as exc:
        reason = _describe_fetch_error(exc)
        logger.warning(
            "calendar_holidays.fetch.failed | calendar_id=%s year=%s url=%s reason=%s",
            SSE_CALENDAR_ID,
            target_year,
            SSE_CLOSED_URL,
            reason,
        )
        return {"changed": False, "year": target_year, "reason": reason}

    holiday_dates = parse_sse_closed_holidays(html, target_year)
    if len(holiday_dates) < MIN_HOLIDAYS_FOR_YEAR:
        title = _page_title(html)
        reason = (
            f"SSE page for {target_year} yielded {len(holiday_dates)} verified "
            f"weekday closure dates (need at least {MIN_HOLIDAYS_FOR_YEAR}); "
            f"url={SSE_CLOSED_URL} title={title!r}; URL or page format may have changed"
        )
        logger.warning(
            "calendar_holidays.fetch.unavailable | calendar_id=%s year=%s parsed=%s",
            SSE_CALENDAR_ID,
            target_year,
            len(holiday_dates),
        )
        return {"changed": False, "year": target_year, "reason": reason}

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
    return {
        "changed": True,
        "year": target_year,
        "holidays": len(holiday_dates),
        "source": SSE_CLOSED_URL,
        "reason": None,
    }


async def sync_once(
    now: datetime | None = None,
    *,
    fetch_html: Callable[[], Awaitable[str]] = _fetch_sse_closed_html,
) -> bool:
    """Fetch and install the target year's SSE closures if they are missing."""
    result = await _sync_xshg_once(now, fetch_html=fetch_html)
    return bool(result["changed"])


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
