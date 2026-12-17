"""Sina Finance US daily-bars client — free, keyless.

Sina publishes a US listing's whole daily history behind a JSONP endpoint.
It is used here only for daily bars: quotes and intraday stay with the other
providers.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_DAILY_URL = (
    "https://stock.finance.sina.com.cn/usstock/api/jsonp_v2.php/"
    "var%20_{symbol}=/US_MinKService.getDailyK"
)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
        " (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Referer": "https://finance.sina.com.cn",
}

_TIMEOUT = httpx.Timeout(40.0, connect=5.0)

# ``/*<script>...</script>*/\nvar _XLK=([{...}]);`` — the callback name carries
# the ticker, class-share dot included, so it cannot be a \w+.
_JSONP_RE = re.compile(r"var\s+_[^=]+=\s*\((.*)\)\s*;?\s*$", re.S)


def sina_symbol(symbol: str) -> str | None:
    """Sina's spelling of a US *symbol*, or None for anything not on that venue.

    ``XLK`` → ``XLK``, ``BRK-B`` → ``BRK.B``.  A caret index, a venue suffix or
    a MIC-suffixed listing is refused: Sina's US endpoint only knows US tapes.
    """
    s = (symbol or "").strip().upper()
    if not s or s.startswith("^"):
        return None
    if "." in s:
        stem, _, suffix = s.rpartition(".")
        if suffix == "US":
            return stem.replace("-", ".")
        if len(suffix) == 1 and suffix.isalpha():
            # A US class share written with a dot, not a venue suffix.
            return s.replace("-", ".")
        return None
    return s.replace("-", ".")


def fetch_daily(symbol: str) -> list[dict[str, Any]]:
    """Sina's daily rows for a US *symbol* (oldest first), [] on any failure."""
    url = _DAILY_URL.format(symbol=symbol)
    try:
        response = httpx.get(
            url, params={"symbol": symbol, "___qn": "3"}, headers=_HEADERS, timeout=_TIMEOUT
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("sina.daily.failed | symbol=%s error=%s", symbol, exc)
        return []
    match = _JSONP_RE.search(response.text)
    if not match:
        logger.warning("sina.daily.unparsed | symbol=%s", symbol)
        return []
    payload = match.group(1).strip()
    if payload == "null":
        return []
    try:
        rows = json.loads(payload)
    except ValueError as exc:
        logger.warning("sina.daily.unparsed | symbol=%s error=%s", symbol, exc)
        return []
    return [row for row in rows if isinstance(row, dict) and row.get("d")]
