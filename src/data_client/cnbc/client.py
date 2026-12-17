"""CNBC client — keyless global index quotes.

CNBC's public quote endpoint needs no key and fills in the global index basket
the other sources leave without a quote.  It has no batching, so an index basket
is one request per symbol.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_BASE_URL = "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"

_TIMEOUT = httpx.Timeout(15.0, connect=5.0)

# The indices this deployment's baskets carry, in CNBC's spelling.  Nothing
# else is claimed: equities stay with tencent/baostock/sina/twelvedata.
_INDEX_SYMBOLS = {
    "^GSPC": ".SPX",
    "^IXIC": ".IXIC",
    "^DJI": ".DJI",
    "^RUT": ".RUT",
    "^VIX": ".VIX",
    "^HSI": ".HSI",
    "^N225": ".N225",
    "^FTSE": ".FTSE",
    "^GDAXI": ".GDAXI",
    "^FCHI": ".FCHI",
    "^STOXX50E": ".STOXX50",
}


def cnbc_symbol(symbol: str, is_index: bool = False) -> str | None:
    """CNBC's spelling of *symbol*, or None when it is out of scope.

    Only the index basket above is claimed — CNBC's equity coverage is never
    used here, so a bare ticker can never be mistaken for an index.
    """
    s = (symbol or "").strip().upper()
    if not s:
        return None
    if s.startswith("^"):
        return _INDEX_SYMBOLS.get(s)
    if is_index:
        return _INDEX_SYMBOLS.get(f"^{s}")
    return None


def fetch_quote(symbol: str) -> dict[str, Any] | None:
    """One quote row, or None when CNBC does not know the symbol."""
    try:
        response = httpx.get(
            _BASE_URL,
            params={
                "symbols": symbol,
                "requestMethod": "itv",
                "noform": "1",
                "partnerId": "2",
                "fund": "1",
                "exthrs": "1",
                "output": "json",
            },
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError(f"CNBC quote request failed: {exc}") from exc
    quotes = (payload.get("FormattedQuoteResult") or {}).get("FormattedQuote") or []
    if not quotes:
        return None
    row = quotes[0]
    return row if isinstance(row, dict) and row.get("code") == 0 else None


def fetch_quotes(symbols: list[str]) -> dict[str, dict[str, Any]]:
    """Quote rows keyed by CNBC symbol. No batching endpoint: one call each."""
    out: dict[str, dict[str, Any]] = {}
    for symbol in symbols:
        try:
            row = fetch_quote(symbol)
        except RuntimeError as exc:
            logger.warning("cnbc.quote.failed | symbol=%s error=%s", symbol, exc)
            continue
        if row:
            out[symbol] = row
    return out
