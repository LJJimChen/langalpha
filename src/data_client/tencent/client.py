"""Tencent Finance (qt.gtimg.cn / ifzq.gtimg.cn) HTTP client.

Keyless and free: one batch call quotes US, HK and CN symbols together, and
the kline endpoint serves HK and CN daily bars.  US daily history is not
usable here — the upstream endpoint answers with the latest session only, so
the source declares no US daily capability.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_QUOTE_URL = "https://qt.gtimg.cn/q="
_DAILY_URL = "https://web.ifzq.gtimg.cn/appstock/app/{path}/get"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
        " (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Referer": "https://gu.qq.com/",
}

# Quotes arrive GBK-encoded as ``v_usXLK="200~...~157.23~...";``.
_QUOTE_CHUNK = 60
_TIMEOUT = httpx.Timeout(15.0, connect=5.0)

# Index families Tencent spells its own way (the caret spellings the protocol
# hands us, mapped to the codes its quote endpoint answers).
_CARET_CODES = {
    "^GSPC": "usINX",
    "^IXIC": "usIXIC",
    "^DJI": "usDJI",
    "^VIX": "usVIX",
    "^HSI": "hkHSI",
    "^HSCE": "hkHSCEI",
    "^HSCEI": "hkHSCEI",
}

_CN_PREFIXES = ("sh", "sz")


def tencent_code(symbol: str, is_index: bool = False) -> str | None:
    """Tencent's spelling of *symbol*, or None when it does not carry it.

    ``XLK`` → ``usXLK``, ``0700.HK`` → ``hk00700``, ``600519.SH`` → ``sh600519``,
    ``^GSPC`` → ``usINX``.  A MIC-suffixed listing (``SAP.XETR``) is refused:
    the free feed only covers the US, HK and mainland venues.
    """
    s = (symbol or "").strip().upper()
    if not s:
        return None
    if s.startswith("^"):
        return _CARET_CODES.get(s)
    if is_index:
        # Index baskets travel the chain caret-free (``GSPC``, ``HSI``).
        caret = _CARET_CODES.get(f"^{s}")
        if caret is not None:
            return caret
    if "." not in s:
        # A bare ticker is a US listing; a class share is dotted upstream.
        return f"us{s.replace('-', '.')}"
    stem, _, suffix = s.rpartition(".")
    if suffix in ("SH", "SS"):
        return f"sh{stem}"
    if suffix == "SZ":
        return f"sz{stem}"
    if suffix == "HK":
        try:
            return f"hk{int(stem):05d}"
        except ValueError:
            return None
    if suffix == "US":
        return f"us{stem.replace('-', '.')}"
    if len(suffix) == 1 and suffix.isalpha():
        # US class share spelled with a dot (BRK.B) rather than our dash.
        return f"us{s.replace('-', '.')}"
    return None


def fetch_quotes(codes: list[str]) -> dict[str, list[str]]:
    """Batch quote rows by Tencent code, in one request per chunk of 60.

    Each row is the vendor's ``~``-separated field list; ``fetch`` failures are
    logged and dropped so one bad chunk cannot lose the rest.
    """
    out: dict[str, list[str]] = {}
    for start in range(0, len(codes), _QUOTE_CHUNK):
        chunk = codes[start : start + _QUOTE_CHUNK]
        url = _QUOTE_URL + ",".join(chunk)
        try:
            response = httpx.get(url, headers=_HEADERS, timeout=_TIMEOUT)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning("tencent.quote.failed | codes=%s error=%s", ",".join(chunk), exc)
            continue
        text = response.content.decode("gbk", "ignore")
        for statement in text.split(";"):
            statement = statement.strip()
            if not statement.startswith("v_") or '="' not in statement:
                continue
            name, _, payload = statement[2:].partition('="')
            fields = payload.rstrip('"').split("~")
            if len(fields) > 4:
                out[name] = fields
    return out


def fetch_daily(code: str, count: int) -> list[list[str]]:
    """Daily rows ``[date, open, close, high, low, volume, ...]`` for *code*.

    ``qfq`` (forward-adjusted) keeps HK and CN series continuous across
    dividends and splits.  US codes answer with a single row, which the data
    source refuses rather than presenting as history.
    """
    path = "usfqkline" if code.startswith("us") else "fqkline"
    try:
        response = httpx.get(
            _DAILY_URL.format(path=path),
            params={"param": f"{code},day,,,{count},qfq"},
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        response.raise_for_status()
        payload: dict[str, Any] = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("tencent.daily.failed | code=%s error=%s", code, exc)
        return []
    node = (payload.get("data") or {}).get(code) or {}
    rows = node.get("qfqday") or node.get("day") or []
    return [row for row in rows if isinstance(row, list) and len(row) > 5]


def fetch_minute_kline(code: str, unit: str, count: int) -> list[list[str]]:
    """Minute rows ``[YYYYMMDDHHMM, open, close, high, low, volume, ...]``.

    ``unit`` is Tencent's own spelling (``m1`` … ``m60``).  Mainland venues only
    — HK and US codes answer ``param error``, which the data source meets by
    falling back to (or staying on) the current-session points.
    """
    try:
        response = httpx.get(
            "https://ifzq.gtimg.cn/appstock/app/kline/mkline",
            params={"param": f"{code},{unit},,{count}"},
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        response.raise_for_status()
        payload: dict[str, Any] = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("tencent.mkline.failed | code=%s unit=%s error=%s", code, unit, exc)
        return []
    node = (payload.get("data") or {}).get(code) or {}
    rows = node.get(unit) or []
    return [row for row in rows if isinstance(row, list) and len(row) > 5]


def fetch_minute_points(code: str) -> tuple[str, list[str]]:
    """Today's session points for *code* as ``(YYYYMMDD, ["HHMM price …"])``.

    The per-minute volume and amount fields are cumulative, so the caller
    differences them to get a bar's own volume.
    """
    try:
        response = httpx.get(
            "https://web.ifzq.gtimg.cn/appstock/app/minute/query",
            params={"code": code},
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        response.raise_for_status()
        payload: dict[str, Any] = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("tencent.minute.failed | code=%s error=%s", code, exc)
        return "", []
    node = (payload.get("data") or {}).get(code) or {}
    data = node.get("data") or {}
    points = data.get("data") or []
    date = str(data.get("date") or "")
    return date, [p for p in points if isinstance(p, str) and p]
