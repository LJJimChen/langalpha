"""East Money (东方财富) public quote and kline HTTP client — free, keyless.

Mainland listings only: the kline endpoint serves daily and minute bars for
A-share stocks, funds and indices, and the quote endpoint answers the whole
mainland basket in one batch call.  Everything here is an unofficial JSON
endpoint — the feed is stable in practice but its shape is not a contract, so
every caller treats a parse failure as a soft miss and lets the chain move on.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_QUOTE_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get"
_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
        " (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Referer": "https://quote.eastmoney.com/",
}

# Quotes arrive as decimal numbers under ``fltt=2`` (without it the feed sends
# integers in minor units and every price needs dividing by 100).
_QUOTE_FIELDS = "f12,f13,f14,f2,f3,f4,f5,f6,f15,f16,f17,f18,f124"
_KLINE_FIELDS = {
    "fields1": "f1,f2,f3,f4,f5,f6",
    "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
}
_TIMEOUT = httpx.Timeout(15.0, connect=5.0)

# Our interval names → East Money's ``klt`` widths, in minutes; 101 is daily.
_KLT: dict[str, int] = {
    "1min": 1,
    "5min": 5,
    "15min": 15,
    "30min": 30,
    "1hour": 60,
    "1day": 101,
}


def eastmoney_secid(symbol: str, is_index: bool = False) -> str | None:
    """East Money's ``secid`` (``market.code``) for a mainland listing, else None.

    ``600519.SH`` → ``1.600519``, ``000858.SZ`` → ``0.000858``,
    ``920300.BJ`` → ``0.920300``.  The market prefix follows the venue, not the
    asset class, so a Shanghai index (``000001.SS``) and a Shenzhen index
    (``399001.SZ``) map the same way as a stock.  Anything not on a mainland
    venue is refused: this feed carries no other tape.
    """
    s = (symbol or "").strip().upper()
    if not s or "." not in s:
        return None
    stem, _, suffix = s.rpartition(".")
    if not stem.isdigit():
        return None
    if suffix in ("SH", "SS"):
        return f"1.{stem}"
    if suffix in ("SZ", "BJ"):
        return f"0.{stem}"
    return None


def fetch_quotes(secids: list[str]) -> dict[str, dict[str, Any]]:
    """Batch quote rows by secid, in one request.

    Each row is the vendor's own field map (``f2`` latest price, ``f3`` change
    percent, ``f4`` change, ``f5`` volume in 手, ``f6`` amount, ``f15``/``f16``
    high/low, ``f17`` open, ``f18`` previous close, ``f124`` quote stamp).
    Failures are logged and dropped so one bad batch cannot lose the rest.
    """
    if not secids:
        return {}
    params = {
        "fltt": "2",
        "invt": "2",
        "fields": _QUOTE_FIELDS,
        "secids": ",".join(secids),
    }
    try:
        response = httpx.get(_QUOTE_URL, params=params, headers=_HEADERS, timeout=_TIMEOUT)
        response.raise_for_status()
        payload: Any = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("eastmoney.quote.failed | secids=%s error=%s", ",".join(secids), exc)
        return {}
    rows = ((payload or {}).get("data") or {}).get("diff") or []
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        market, code = row.get("f13"), row.get("f12")
        if code is None:
            continue
        out[f"{market}.{code}"] = row
    return out


def fetch_kline(
    secid: str, klt: int, beg: str, end: str, *, adjusted: bool = True
) -> list[list[str]]:
    """Kline rows ``[stamp, open, close, high, low, volume, …]`` for *secid*.

    ``beg``/``end`` are ``YYYYMMDD``.  ``adjusted`` asks for 前复权 (qfq), the
    treatment every other mainland daily source in the chain serves, so a
    series stays continuous across dividends and splits when the chain moves
    between them.  Volume arrives in 手 (100 shares); the caller scales it.
    """
    params = {
        "secid": secid,
        "klt": klt,
        "fqt": 1 if adjusted else 0,
        "beg": beg,
        "end": end,
        **_KLINE_FIELDS,
    }
    try:
        response = httpx.get(_KLINE_URL, params=params, headers=_HEADERS, timeout=_TIMEOUT)
        response.raise_for_status()
        payload: Any = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("eastmoney.kline.failed | secid=%s klt=%s error=%s", secid, klt, exc)
        return []
    node = (payload or {}).get("data") or {}
    rows = node.get("klines") or []
    return [row.split(",") for row in rows if isinstance(row, str) and "," in row]
