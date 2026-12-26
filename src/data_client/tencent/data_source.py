"""Tencent Finance market data source — free, keyless.

Snapshot quotes cover the US, HK and mainland venues in one batch request.
Daily bars cover HK and mainland listings; the US kline endpoint only returns
the current session, so that capability is left out of the provider chain.
Minute bars cover the mainland (``mkline``, several days at 1–60 minutes) and
Hong Kong's current session at 1 minute.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from src.data_client.base import IntervalNotSupported
from src.data_client.normalize import symbol_timezone

from .client import (
    fetch_daily,
    fetch_minute_kline,
    fetch_minute_points,
    fetch_quotes,
    tencent_code,
)

logger = logging.getLogger(__name__)

_ET = ZoneInfo("America/New_York")

# Mainland quotes report volume in 手 (100 shares); the protocol's volume is a
# share count like every other vendor's.
_CN_PREFIXES = ("sh", "sz")

_DEFAULT_BARS = 320
_MAX_BARS = 640

# Our interval names → Tencent's mkline units.
_INTERVAL_UNITS = {
    "1min": "m1",
    "5min": "m5",
    "15min": "m15",
    "30min": "m30",
    "1hour": "m60",
}


def _number(value: Any) -> float | None:
    """Float or None — NaN never reaches a snapshot."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _print_time(raw: str, tz: ZoneInfo) -> int | None:
    """Tencent's print stamp as Unix ms (``2026-12-07 16:00:01``, ``2026/12/08``
    and the mainland's ``20261208161447`` all appear)."""
    text = (raw or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y%m%d%H%M%S"):
        try:
            return int(datetime.strptime(text, fmt).replace(tzinfo=tz).timestamp() * 1000)
        except ValueError:
            continue
    return None


def _snapshot(symbol: str, code: str, fields: list[str]) -> dict[str, Any] | None:
    """One quote row in the unified snapshot shape; None when it has no price."""
    price = _number(fields[3]) if len(fields) > 3 else None
    if price is None or price <= 0:
        return None
    previous = _number(fields[4]) if len(fields) > 4 else None
    change = _number(fields[31]) if len(fields) > 31 else None
    change_percent = _number(fields[32]) if len(fields) > 32 else None
    if change_percent is None and previous:
        change_percent = (price - previous) / previous * 100
    if change is None and previous is not None:
        change = price - previous
    volume = _number(fields[6]) if len(fields) > 6 else None
    if volume is not None and code.startswith(_CN_PREFIXES):
        volume *= 100
    tz = symbol_timezone(symbol)
    return {
        "symbol": symbol,
        "name": (fields[1] or None) if len(fields) > 1 else None,
        "price": price,
        "change": change,
        "change_percent": change_percent,
        "previous_close": previous,
        "open": _number(fields[5]) if len(fields) > 5 else None,
        "high": _number(fields[33]) if len(fields) > 33 else None,
        "low": _number(fields[34]) if len(fields) > 34 else None,
        "volume": int(volume) if volume is not None else 0,
        "market_status": None,
        "early_trading_change_percent": None,
        "late_trading_change_percent": None,
        "as_of": _print_time(fields[30], tz) if len(fields) > 30 else None,
        # The quote is the regular session's print; extended hours are not
        # carried by this feed.
        "regular_only": True,
    }


def _bar_count(from_date: str | None, to_date: str | None) -> int:
    """How many rows to ask for so the window is covered."""
    if not from_date:
        return _DEFAULT_BARS
    try:
        start = datetime.strptime(from_date, "%Y-%m-%d").date()
        end = (
            datetime.strptime(to_date, "%Y-%m-%d").date()
            if to_date
            else datetime.now(_ET).date()
        )
    except ValueError:
        return _DEFAULT_BARS
    # Weekends and holidays sit inside the window, so ask for calendar days.
    return max(20, min(_MAX_BARS, (end - start).days + 10))


class TencentDataSource:
    """Market data source backed by Tencent's public quote feed."""

    async def get_intraday(
        self,
        symbol: str,
        interval: str,
        from_date: str | None = None,
        to_date: str | None = None,
        is_index: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        code = tencent_code(symbol, is_index=is_index)
        if code is None:
            return []
        prefix = code[:2]
        if prefix not in (*_CN_PREFIXES, "hk"):
            return []  # this feed carries no usable US minute history
        tz = symbol_timezone(symbol)

        if prefix in _CN_PREFIXES:
            unit = _INTERVAL_UNITS.get(interval)
            if unit is None:
                raise IntervalNotSupported(f"Tencent has no '{interval}' bars")
            rows = await asyncio.to_thread(
                fetch_minute_kline, code, unit, _bar_count(from_date, to_date)
            )
            bars: list[dict[str, Any]] = []
            for row in rows:
                stamp = str(row[0])
                if len(stamp) < 12:
                    continue
                session = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
                if (from_date and session < from_date) or (to_date and session > to_date):
                    continue
                try:
                    time_ms = int(
                        datetime.strptime(stamp[:12], "%Y%m%d%H%M")
                        .replace(tzinfo=tz)
                        .timestamp()
                        * 1000
                    )
                except ValueError:
                    continue
                open_, close, high, low = (_number(v) for v in row[1:5])
                if None in (open_, close, high, low):
                    continue
                volume = _number(row[5]) or 0.0
                if prefix in _CN_PREFIXES:
                    volume *= 100  # 手 → shares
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

        # Hong Kong: this feed carries today's session points only, at 1 minute.
        if interval != "1min":
            raise IntervalNotSupported("Tencent serves today's 1-minute points for HK only")
        date, points = await asyncio.to_thread(fetch_minute_points, code)
        if len(date) != 8:
            return []
        session = f"{date[:4]}-{date[4:6]}-{date[6:8]}"
        if (from_date and session < from_date) or (to_date and session > to_date):
            return []
        bars = []
        previous = 0.0
        for point in points:
            parts = point.split()
            if len(parts) < 3:
                continue
            price = _number(parts[1])
            cumulative = _number(parts[2])
            if price is None or price <= 0 or cumulative is None:
                continue
            try:
                time_ms = int(
                    datetime.strptime(f"{session} {parts[0]}", "%Y-%m-%d %H%M")
                    .replace(tzinfo=tz)
                    .timestamp()
                    * 1000
                )
            except ValueError:
                continue
            volume = max(0.0, cumulative - previous)  # the feed reports it cumulatively
            previous = cumulative
            bars.append(
                {
                    "time": time_ms,
                    "open": price,
                    "high": price,
                    "low": price,
                    "close": price,
                    "volume": int(volume),
                }
            )
        return bars

    async def get_daily(
        self,
        symbol: str,
        from_date: str | None = None,
        to_date: str | None = None,
        is_index: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        code = tencent_code(symbol, is_index=is_index)
        if code is None or code.startswith("us"):
            return []
        rows = await asyncio.to_thread(fetch_daily, code, _bar_count(from_date, to_date))
        tz = symbol_timezone(symbol)
        bars: list[dict[str, Any]] = []
        for row in rows:
            session = row[0]
            if from_date and session < from_date:
                continue
            if to_date and session > to_date:
                continue
            try:
                time_ms = int(
                    datetime.strptime(session, "%Y-%m-%d").replace(tzinfo=tz).timestamp() * 1000
                )
            except ValueError:
                continue
            open_, close, high, low = (_number(v) for v in row[1:5])
            if None in (open_, close, high, low):
                continue
            volume = _number(row[5]) or 0.0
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
        is_index = asset_type == "indices"
        prepared: list[tuple[str, str]] = []
        for symbol in symbols:
            code = tencent_code(symbol, is_index=is_index)
            if code is not None:
                prepared.append((symbol, code))
        if not prepared:
            return []
        quotes = await asyncio.to_thread(fetch_quotes, [code for _, code in prepared])
        out: list[dict[str, Any]] = []
        for symbol, code in prepared:
            fields = quotes.get(code)
            if not fields:
                continue
            snap = _snapshot(symbol, code, fields)
            if snap is not None:
                out.append(snap)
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
