"""CNBC market data source — global index snapshots.

Only ``get_snapshots`` answers; history belongs to the sources that carry it
(baostock/tencent/sina/twelvedata).  The capability filter in config.yaml
routes only index snapshots here, and every other call answers empty (a soft
miss the chain moves past).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from .client import cnbc_symbol, fetch_quotes

logger = logging.getLogger(__name__)

_ET = ZoneInfo("America/New_York")


def _num(value: Any) -> float | None:
    """``"2,725.256"`` / ``"-1.72%"`` → float, or None."""
    if value is None:
        return None
    text = str(value).strip().replace(",", "").rstrip("%")
    if not text:
        return None
    try:
        f = float(text)
    except ValueError:
        return None
    return f if f == f else None


def _as_of(value: str | None) -> int | None:
    """CNBC's ``last_time`` (``YYYY-MM-DD``, sometimes with ``HH:MM``) as ms."""
    text = (value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return int(
                datetime.strptime(text, fmt).replace(tzinfo=_ET).timestamp() * 1000
            )
        except ValueError:
            continue
    return None


class CnbcDataSource:
    """Market data source backed by CNBC's public quote endpoint."""

    async def get_snapshots(
        self,
        symbols: list[str],
        asset_type: str = "stocks",
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        is_index = asset_type == "indices"
        prepared: list[tuple[str, str]] = []
        for symbol in symbols:
            api_symbol = cnbc_symbol(symbol, is_index=is_index)
            if api_symbol is not None:
                prepared.append((symbol, api_symbol))
        if not prepared:
            return []
        quotes = await asyncio.to_thread(fetch_quotes, [api for _, api in prepared])
        out: list[dict[str, Any]] = []
        for symbol, api_symbol in prepared:
            row = quotes.get(api_symbol)
            if not row:
                continue
            price = _num(row.get("last"))
            if price is None or price <= 0:
                continue
            out.append(
                {
                    "symbol": symbol,
                    "name": row.get("name"),
                    "price": price,
                    "change": _num(row.get("change")),
                    "change_percent": _num(row.get("change_pct")),
                    "previous_close": _num(row.get("previous_day_closing")),
                    "open": _num(row.get("open")),
                    "high": _num(row.get("high")),
                    "low": _num(row.get("low")),
                    "volume": int(_num(row.get("volume")) or 0),
                    # curmktstatus reads REG_MKT while sessions are closed, so
                    # it is not trustworthy enough to publish.
                    "market_status": None,
                    "early_trading_change_percent": None,
                    "late_trading_change_percent": None,
                    "as_of": _as_of(row.get("last_time")),
                    "regular_only": True,
                }
            )
        return out

    async def get_daily(
        self,
        symbol: str,
        from_date: str | None = None,
        to_date: str | None = None,
        is_index: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return []

    async def get_intraday(
        self,
        symbol: str,
        interval: str,
        from_date: str | None = None,
        to_date: str | None = None,
        is_index: bool = False,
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
            "serverTime": datetime.now(_ET).isoformat(),
            "exchanges": None,
        }

    async def close(self) -> None:
        pass
