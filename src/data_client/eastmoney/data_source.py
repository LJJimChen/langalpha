"""East Money (东方财富) market data source — free, keyless, mainland listings.

Daily and minute bars arrive 前复权 (qfq), the same treatment every other
mainland daily source in the chain serves, so a series stays continuous when
the chain falls between them.  Real-time quotes cover stocks, funds and
indices in one batch call.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from src.data_client.base import IntervalNotSupported
from src.data_client.normalize import symbol_timezone

from .client import eastmoney_secid, fetch_kline, fetch_quotes

logger = logging.getLogger(__name__)

_SHANGHAI = ZoneInfo("Asia/Shanghai")

# Our interval names → East Money's klt widths. 4-hour and seconds bars have no
# klt, so the chain skips this source for them.
_KLT_MAP: dict[str, int] = {
    "1min": 1,
    "5min": 5,
    "15min": 15,
    "30min": 30,
    "1hour": 60,
}

_DEFAULT_LOOKBACK_DAYS = 730
# Minute history is capped by the feed at ~1023 bars per request; ask for the
# window the caller named and let the upstream clamp it.
_DEFAULT_INTRADAY_DAYS = 10

# The feed reports mainland volume in 手 (100 shares); the protocol's volume is
# a share count like every other vendor's.
_CN_VOLUME_UNIT = 100


def _number(value: Any) -> float | None:
    """Float or None — a dash or a null never reaches a snapshot."""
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
    """East Money's minute stamp ``2026-12-08 10:30`` as Unix ms."""
    try:
        return int(
            datetime.strptime(stamp, "%Y-%m-%d %H:%M").replace(tzinfo=tz).timestamp() * 1000
        )
    except ValueError:
        return None


class EastmoneyDataSource:
    """Market data source backed by East Money's public feed (mainland only)."""

    async def get_intraday(
        self,
        symbol: str,
        interval: str,
        from_date: str | None = None,
        to_date: str | None = None,
        is_index: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        klt = _KLT_MAP.get(interval)
        if klt is None:
            raise IntervalNotSupported(f"East Money has no '{interval}' bars")
        secid = eastmoney_secid(symbol, is_index=is_index)
        if secid is None:
            return []
        end = to_date or datetime.now(_SHANGHAI).date().isoformat()
        start = from_date or (
            datetime.strptime(end, "%Y-%m-%d").date() - timedelta(days=_DEFAULT_INTRADAY_DAYS)
        ).isoformat()
        rows = await asyncio.to_thread(
            fetch_kline, secid, klt, start.replace("-", ""), end.replace("-", "")
        )
        tz = symbol_timezone(symbol)
        bars: list[dict[str, Any]] = []
        for row in rows:
            if len(row) < 6:
                continue
            session = row[0][:10]
            if (from_date and session < from_date) or (to_date and session > to_date):
                continue
            time_ms = _bar_ms(row[0], tz)
            open_, close, high, low = (_number(v) for v in row[1:5])
            if time_ms is None or None in (open_, close, high, low):
                continue
            volume = (_number(row[5]) or 0.0) * _CN_VOLUME_UNIT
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

    async def get_daily(
        self,
        symbol: str,
        from_date: str | None = None,
        to_date: str | None = None,
        is_index: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        secid = eastmoney_secid(symbol, is_index=is_index)
        if secid is None:
            return []
        end = to_date or datetime.now(_SHANGHAI).date().isoformat()
        start = from_date or (
            datetime.strptime(end, "%Y-%m-%d").date() - timedelta(days=_DEFAULT_LOOKBACK_DAYS)
        ).isoformat()
        rows = await asyncio.to_thread(
            fetch_kline, secid, 101, start.replace("-", ""), end.replace("-", "")
        )
        tz = symbol_timezone(symbol)
        bars: list[dict[str, Any]] = []
        for row in rows:
            if len(row) < 6:
                continue
            session = row[0]
            if (from_date and session < from_date) or (to_date and session > to_date):
                continue
            time_ms = _session_ms(session, tz)
            open_, close, high, low = (_number(v) for v in row[1:5])
            if time_ms is None or None in (open_, close, high, low):
                continue
            volume = (_number(row[5]) or 0.0) * _CN_VOLUME_UNIT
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
            secid = eastmoney_secid(symbol, is_index=is_index)
            if secid is not None:
                prepared.append((symbol, secid))
        if not prepared:
            return []
        quotes = await asyncio.to_thread(fetch_quotes, [secid for _, secid in prepared])
        out: list[dict[str, Any]] = []
        for symbol, secid in prepared:
            row = quotes.get(secid)
            if not row:
                continue
            snap = _snapshot(symbol, row)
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
            "serverTime": datetime.now(_SHANGHAI).isoformat(),
            "exchanges": None,
        }

    async def close(self) -> None:
        pass


def _snapshot(symbol: str, row: dict[str, Any]) -> dict[str, Any] | None:
    """One quote row in the unified snapshot shape; None when it has no price."""
    price = _number(row.get("f2"))
    if price is None or price <= 0:
        return None
    previous = _number(row.get("f18"))
    change = _number(row.get("f4"))
    change_percent = _number(row.get("f3"))
    if change_percent is None and previous:
        change_percent = (price - previous) / previous * 100
    if change is None and previous is not None:
        change = price - previous
    volume = _number(row.get("f5"))
    stamp = _number(row.get("f124"))
    return {
        "symbol": symbol,
        "name": (row.get("f14") or None),
        "price": price,
        "change": change,
        "change_percent": change_percent,
        "previous_close": previous,
        "open": _number(row.get("f17")),
        "high": _number(row.get("f15")),
        "low": _number(row.get("f16")),
        # 手 (100 shares) → shares, as the protocol counts them.
        "volume": int(volume * _CN_VOLUME_UNIT) if volume is not None else 0,
        "market_status": None,
        "early_trading_change_percent": None,
        "late_trading_change_percent": None,
        "as_of": int(stamp * 1000) if stamp is not None else None,
        # The quote is the regular session's print; the feed carries no
        # extended hours.
        "regular_only": True,
    }
