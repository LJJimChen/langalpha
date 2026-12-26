"""Sina Finance market data source — free, keyless.

Daily bars for US listings only.  FMP's free plan refuses ETF symbols, so this
source keeps US ETF and restricted-symbol daily history readable.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from src.data_client.base import IntervalNotSupported
from src.data_client.normalize import symbol_timezone

from .client import fetch_daily, sina_symbol

logger = logging.getLogger(__name__)

_ET = ZoneInfo("America/New_York")


def _number(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


class SinaDataSource:
    """Market data source backed by Sina's US daily history."""

    async def get_intraday(
        self,
        symbol: str,
        interval: str,
        from_date: str | None = None,
        to_date: str | None = None,
        is_index: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        raise IntervalNotSupported("Sina is a daily-bars source only")

    async def get_daily(
        self,
        symbol: str,
        from_date: str | None = None,
        to_date: str | None = None,
        is_index: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        api_symbol = sina_symbol(symbol)
        if api_symbol is None:
            return []
        rows = await asyncio.to_thread(fetch_daily, api_symbol)
        tz = symbol_timezone(symbol)
        bars: list[dict[str, Any]] = []
        for row in rows:
            session = row["d"]
            if from_date and session < from_date:
                continue
            if to_date and session > to_date:
                continue
            open_, high, low, close = (
                _number(row.get("o")),
                _number(row.get("h")),
                _number(row.get("l")),
                _number(row.get("c")),
            )
            if None in (open_, high, low, close):
                continue
            try:
                time_ms = int(
                    datetime.strptime(session, "%Y-%m-%d").replace(tzinfo=tz).timestamp() * 1000
                )
            except ValueError:
                continue
            volume = _number(row.get("v")) or 0.0
            bars.append(
                {
                    "time": time_ms,
                    "open": open_,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": int(volume),
                }
            )
        bars.sort(key=lambda bar: bar["time"])
        return bars

    async def get_snapshots(
        self,
        symbols: list[str],
        asset_type: str = "stocks",
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        # Quotes are another provider's job; an empty answer is a soft miss.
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
            "serverTime": datetime.now(_ET).isoformat(),
            "exchanges": None,
        }

    async def close(self) -> None:
        pass
