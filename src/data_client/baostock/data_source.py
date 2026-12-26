"""baostock market data source — keyless A-share daily and minute bars.

Quotes are another provider's job: baostock publishes history only, so the
snapshot capability answers empty (a soft miss the chain moves past).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from src.data_client.base import IntervalNotSupported

from .client import baostock_code, fetch_daily, fetch_intraday

logger = logging.getLogger(__name__)

_SHANGHAI = ZoneInfo("Asia/Shanghai")

# Our interval names → baostock frequencies. 1min and 4hour have no baostock
# width, so the chain skips this source for them.
_INTERVAL_MAP: dict[str, str] = {
    "5min": "5",
    "15min": "15",
    "30min": "30",
    "1hour": "60",
}

_DEFAULT_LOOKBACK_DAYS = 730


def _number(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _session_ms(session: str, tz: ZoneInfo) -> int | None:
    try:
        return int(
            datetime.strptime(session, "%Y-%m-%d").replace(tzinfo=tz).timestamp() * 1000
        )
    except ValueError:
        return None


def _bar_ms(stamp: str, tz: ZoneInfo) -> int | None:
    """baostock's minute stamp ``20261208150000000`` (µs padding) as Unix ms."""
    text = (stamp or "")[:14]
    try:
        return int(datetime.strptime(text, "%Y%m%d%H%M%S").replace(tzinfo=tz).timestamp() * 1000)
    except ValueError:
        return None


class BaostockDataSource:
    """Market data source backed by baostock (mainland China only)."""

    async def get_intraday(
        self,
        symbol: str,
        interval: str,
        from_date: str | None = None,
        to_date: str | None = None,
        is_index: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        frequency = _INTERVAL_MAP.get(interval)
        if frequency is None:
            raise IntervalNotSupported(f"baostock has no '{interval}' bars")
        code = baostock_code(symbol)
        if code is None:
            return []
        end = to_date or datetime.now(_SHANGHAI).date().isoformat()
        start = from_date or end
        rows = await asyncio.to_thread(fetch_intraday, code, start, end, frequency)
        bars: list[dict[str, Any]] = []
        for row in rows:
            time_ms = _bar_ms(row[1], _SHANGHAI)
            open_, high, low, close = (_number(v) for v in row[2:6])
            if time_ms is None or None in (open_, high, low, close):
                continue
            bars.append(
                {
                    "time": time_ms,
                    "open": open_,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": int(_number(row[6]) or 0),
                }
            )
        bars.sort(key=lambda bar: bar["time"])
        return bars

    async def get_daily(
        self,
        symbol: str,
        from_date: str | None = None,
        to_date: str | None = None,
        is_index: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        code = baostock_code(symbol)
        if code is None:
            return []
        end = to_date or datetime.now(_SHANGHAI).date().isoformat()
        start = from_date or (
            datetime.strptime(end, "%Y-%m-%d").date() - timedelta(days=_DEFAULT_LOOKBACK_DAYS)
        ).isoformat()
        rows = await asyncio.to_thread(fetch_daily, code, start, end, is_index=is_index)
        bars: list[dict[str, Any]] = []
        for row in rows:
            time_ms = _session_ms(row[0], _SHANGHAI)
            open_, high, low, close = (_number(v) for v in row[1:5])
            if time_ms is None or None in (open_, high, low, close):
                continue
            bars.append(
                {
                    "time": time_ms,
                    "open": open_,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": int(_number(row[5]) or 0),
                }
            )
        return bars

    async def get_snapshots(
        self,
        symbols: list[str],
        asset_type: str = "stocks",
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return []

    async def get_market_status(
        self,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        from src.packs.finance.market_hours import current_market_phase

        phase = current_market_phase()
        return {
            "market": (
                "open"
                if phase == "open"
                else ("extended-hours" if phase in ("pre", "post") else "closed")
            ),
            "afterHours": phase == "post",
            "earlyHours": phase == "pre",
            "serverTime": datetime.now(_SHANGHAI).isoformat(),
            "exchanges": None,
        }

    async def close(self) -> None:
        pass
