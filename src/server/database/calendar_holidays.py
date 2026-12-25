"""Database reads and writes for fetched exchange holiday schedules."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from psycopg.rows import dict_row

from src.server.database.pool import get_db_connection


async def load_saved_calendar_holidays() -> dict[str, tuple[str, ...]]:
    """Every saved closure date by calendar id, across all fetched years."""
    async with get_db_connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT calendar_id, holiday_dates FROM market_calendar_holidays "
                "ORDER BY calendar_id, year"
            )
            rows = await cur.fetchall()
    grouped: dict[str, set[str]] = {}
    for calendar_id, dates in rows:
        grouped.setdefault(calendar_id, set()).update(dates or ())
    return {
        calendar_id: tuple(sorted(dates)) for calendar_id, dates in grouped.items()
    }


async def save_calendar_holidays(
    calendar_id: str, year: int, holiday_dates: Sequence[str], source: str
) -> None:
    """Insert or replace one calendar's verified schedule for a year."""
    async with get_db_connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO market_calendar_holidays
                    (calendar_id, year, holiday_dates, source, fetched_at)
                VALUES (%s, %s, %s::text[], %s, now())
                ON CONFLICT (calendar_id, year) DO UPDATE
                SET holiday_dates = EXCLUDED.holiday_dates,
                    source = EXCLUDED.source,
                    fetched_at = now()
                """,
                (calendar_id, year, list(holiday_dates), source),
            )


async def list_active_scheduled_automations() -> list[dict[str, Any]]:
    """Active non-cron/once automations with a future or pending time."""
    async with get_db_connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT automation_id, trigger_type, trigger_config, timezone, next_run_at
                FROM automations
                WHERE status = 'active'
                  AND trigger_type NOT IN ('cron', 'once')
                  AND next_run_at IS NOT NULL
                """
            )
            return list(await cur.fetchall())


async def list_calendar_maintenance_automations() -> list[dict[str, Any]]:
    """The automations marked as the yearly calendar-maintenance thread."""
    async with get_db_connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT automation_id, user_id, status, metadata
                FROM automations
                WHERE metadata->>'calendar_maintenance' = 'true'
                """
            )
            return list(await cur.fetchall())


async def pause_calendar_maintenance_automation(automation_id: str) -> bool:
    """Pause a calendar-maintenance automation after its sync is complete."""
    async with get_db_connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                UPDATE automations
                SET status = 'paused', next_run_at = NULL
                WHERE automation_id = %s
                  AND status = 'active'
                  AND metadata->>'calendar_maintenance' = 'true'
                """,
                (automation_id,),
            )
            return cur.rowcount > 0


async def replace_active_automation_next_run(
    automation_id: Any,
    expected: datetime,
    next_run_at: datetime,
) -> bool:
    """Move a future run only if the row still holds the value just checked."""
    async with get_db_connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                UPDATE automations
                SET next_run_at = %s
                WHERE automation_id = %s
                  AND status = 'active'
                  AND next_run_at IS NOT DISTINCT FROM %s
                """,
                (next_run_at, automation_id, expected),
            )
            return cur.rowcount > 0
