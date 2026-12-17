"""Twelve Data client — US quotes and intraday/daily bars.

Free plan: 800 credits/day, 8 per minute, no card.  The key is read from
``TWELVE_DATA_API_KEY``; without it the provider never registers, so this file
costs nothing until a key is supplied.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_BASE_URL = "https://api.twelvedata.com"

_TIMEOUT = httpx.Timeout(20.0, connect=5.0)

# Indices are deliberately not claimed: on the free plan every index symbol
# answers 404 ("available starting with the Pro plan"), and the bare names are
# US-listed *ETFs* (``DAX`` is the Global X DAX ETF, not the German index), so
# mapping them here would silently return the wrong instrument.  Index quotes
# stay with tencent (GSPC/IXIC/DJI/HSI/000001/VIX) and FMP.

# Our interval names → Twelve Data intervals.
_INTERVAL_MAP = {
    "1min": "1min",
    "5min": "5min",
    "15min": "15min",
    "30min": "30min",
    "1hour": "1h",
}


def api_key() -> str | None:
    return os.getenv("TWELVE_DATA_API_KEY") or None


def td_symbol(symbol: str, is_index: bool = False) -> str | None:
    """Twelve Data's spelling of *symbol*, or None when it is out of scope.

    Only US listings are claimed. Indices are out of scope (free plan answers
    404, and bare index names resolve to unrelated US-listed ETFs), and
    HK/mainland names stay with the free keyless sources.
    """
    s = (symbol or "").strip().upper()
    if not s or is_index or s.startswith("^"):
        return None
    if "." in s:
        stem, _, suffix = s.rpartition(".")
        if suffix == "US":
            return stem.replace("-", ".")
        return None
    return s.replace("-", ".")


def _get(path: str, params: dict[str, Any]) -> dict[str, Any]:
    key = api_key()
    if not key:
        raise RuntimeError("TWELVE_DATA_API_KEY is not set")
    try:
        response = httpx.get(
            f"{_BASE_URL}/{path}", params={**params, "apikey": key}, timeout=_TIMEOUT
        )
    except httpx.HTTPError as exc:
        # Never echo the URL: it carries the API key, and this backend is
        # unauthenticated behind the SSO proxy.
        raise RuntimeError(f"Twelve Data unreachable ({type(exc).__name__})") from exc
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError(f"Twelve Data returned HTTP {response.status_code}") from None
    if isinstance(payload, dict) and payload.get("status") == "error":
        message = str(payload.get("message") or "")
        # An empty date range (a session that has not opened yet) is not a
        # failure — answer with no bars rather than cascading down the chain.
        if payload.get("code") == 400 and "No data" in message:
            return {"values": []}
        raise RuntimeError(f"Twelve Data error {payload.get('code')}: {message}")
    if response.status_code >= 400:
        raise RuntimeError(f"Twelve Data returned HTTP {response.status_code}")
    return payload


def fetch_time_series(
    symbol: str,
    interval: str,
    *,
    outputsize: int = 5000,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict[str, Any]]:
    """Bars oldest first, each with a UTC ``datetime`` string."""
    params: dict[str, Any] = {
        "symbol": symbol,
        "interval": interval,
        "outputsize": min(outputsize, 5000),
        "timezone": "UTC",
        "order": "ASC",
    }
    if start_date:
        params["start_date"] = start_date
    if end_date:
        params["end_date"] = end_date
    payload = _get("time_series", params)
    values = payload.get("values") or []
    return [row for row in values if isinstance(row, dict) and row.get("datetime")]


def fetch_quotes(symbols: list[str]) -> dict[str, dict[str, Any]]:
    """Quote rows keyed by Twelve Data symbol."""
    if not symbols:
        return {}
    payload = _get("quote", {"symbol": ",".join(symbols)})
    if isinstance(payload, dict) and "symbol" in payload:
        payload = {payload["symbol"]: payload}
    return {
        row.get("symbol", ""): row
        for row in payload.values()
        if isinstance(row, dict) and row.get("symbol")
    }
