"""Twelve Data market data source — US quotes/bars.

Registered only when ``TWELVE_DATA_API_KEY`` is set.  It fills the one gap the
keyless sources cannot: US intraday bars.  Indices are not claimed — the free
plan answers 404 for them.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from src.data_client.base import IntervalNotSupported

from .client import _INTERVAL_MAP, fetch_quotes, fetch_time_series, td_symbol

logger = logging.getLogger(__name__)

_ET = ZoneInfo("America/New_York")
_UTC = timezone.utc

_DEFAULT_DAILY_BARS = 730


def _number(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _ms(value: str, *, exchange_local: bool = False) -> int | None:
    """A Twelve Data stamp as Unix ms.

    Intraday stamps come back in UTC (the request asks for it), but a daily bar
    arrives as the bare session date, which is the exchange's own calendar day —
    read as UTC midnight it would land on the *previous* day in New York, and the
    cache's window cut would drop the first bar of every range.
    """
    text = (value or "").strip()
    tz = _ET if exchange_local else _UTC
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return int(datetime.strptime(text, fmt).replace(tzinfo=tz).timestamp() * 1000)
        except ValueError:
            continue
    return None


class TwelveDataSource:
    """Market data source backed by Twelve Data."""

    async def get_intraday(
        self,
        symbol: str,
        interval: str,
        from_date: str | None = None,
        to_date: str | None = None,
        is_index: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        api_interval = _INTERVAL_MAP.get(interval)
        if api_interval is None:
            raise IntervalNotSupported(f"Twelve Data has no '{interval}' bars")
        api_symbol = td_symbol(symbol, is_index=is_index)
        if api_symbol is None:
            return []
        rows = await asyncio.to_thread(
            fetch_time_series,
            api_symbol,
            api_interval,
            start_date=from_date,
            end_date=to_date,
        )
        return self._bars(rows, from_date, to_date)

    async def get_daily(
        self,
        symbol: str,
        from_date: str | None = None,
        to_date: str | None = None,
        is_index: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        api_symbol = td_symbol(symbol, is_index=is_index)
        if api_symbol is None:
            return []
        rows = await asyncio.to_thread(
            fetch_time_series,
            api_symbol,
            "1day",
            outputsize=_DEFAULT_DAILY_BARS,
            start_date=from_date,
            end_date=to_date,
        )
        return self._bars(rows, from_date, to_date, exchange_local=True)

    @staticmethod
    def _bars(
        rows: list[dict[str, Any]],
        from_date: str | None,
        to_date: str | None,
        *,
        exchange_local: bool = False,
    ) -> list[dict[str, Any]]:
        bars: list[dict[str, Any]] = []
        for row in rows:
            time_ms = _ms(row.get("datetime", ""), exchange_local=exchange_local)
            open_, high, low, close = (
                _number(row.get("open")),
                _number(row.get("high")),
                _number(row.get("low")),
                _number(row.get("close")),
            )
            if time_ms is None or None in (open_, high, low, close):
                continue
            session = row.get("datetime", "")[:10]
            if from_date and session < from_date:
                continue
            if to_date and session > to_date:
                continue
            bars.append(
                {
                    "time": time_ms,
                    "open": open_,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": int(_number(row.get("volume")) or 0),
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
        is_index = asset_type == "indices"
        prepared: list[tuple[str, str]] = []
        for symbol in symbols:
            api_symbol = td_symbol(symbol, is_index=is_index)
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
            price = _number(row.get("close"))
            if price is None or price <= 0:
                continue
            previous = _number(row.get("previous_close"))
            out.append(
                {
                    "symbol": symbol,
                    "name": row.get("name"),
                    "price": price,
                    "change": _number(row.get("change")),
                    "change_percent": _number(row.get("percent_change")),
                    "previous_close": previous,
                    "open": _number(row.get("open")),
                    "high": _number(row.get("high")),
                    "low": _number(row.get("low")),
                    "volume": int(_number(row.get("volume")) or 0),
                    "market_status": None,
                    "early_trading_change_percent": None,
                    "late_trading_change_percent": None,
                    "as_of": _ms(row.get("datetime", ""), exchange_local=True),
                    "regular_only": True,
                }
            )
        return out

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
