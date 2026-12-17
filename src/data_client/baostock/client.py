"""baostock client — keyless A-share daily and minute bars.

baostock talks over a single global socket per process, so every query here is
serialised behind one lock and run in a worker thread.  It covers Shanghai and
Shenzhen listings (stocks, ETFs and indices) and nothing else.
"""

from __future__ import annotations

import io
import logging
import threading
from contextlib import redirect_stdout
from typing import Any

logger = logging.getLogger(__name__)

# One socket per process: concurrent queries would interleave on it.
_LOCK = threading.Lock()
_LOGGED_IN = False


def baostock_code(symbol: str) -> str | None:
    """``600519.SH`` → ``sh.600519``; None for anything off the mainland venues."""
    s = (symbol or "").strip().upper()
    if not s or s.startswith("^") or "." not in s:
        return None
    stem, _, suffix = s.rpartition(".")
    if suffix in ("SH", "SS"):
        return f"sh.{stem}"
    if suffix == "SZ":
        return f"sz.{stem}"
    return None


def _login(bs: Any) -> None:
    global _LOGGED_IN
    with redirect_stdout(io.StringIO()):  # the SDK prints "login success!"
        result = bs.login()
    if result.error_code != "0":
        raise RuntimeError(f"baostock login failed: {result.error_msg}")
    _LOGGED_IN = True


def _query(
    code: str,
    fields: str,
    start_date: str,
    end_date: str,
    frequency: str,
    adjustflag: str,
) -> list[list[str]]:
    """Run one history query, logging in lazily and re-logging in once."""
    global _LOGGED_IN
    import baostock as bs

    with _LOCK:
        if not _LOGGED_IN:
            _login(bs)
        for attempt in (0, 1):
            result = bs.query_history_k_data_plus(
                code,
                fields,
                start_date=start_date,
                end_date=end_date,
                frequency=frequency,
                adjustflag=adjustflag,
            )
            if result.error_code == "0":
                rows: list[list[str]] = []
                while result.next():
                    rows.append(result.get_row_data())
                return rows
            if attempt == 0:
                # A dropped session answers like an error; one re-login fixes it.
                _LOGGED_IN = False
                _login(bs)
        logger.warning(
            "baostock.query.failed | code=%s freq=%s error=%s", code, frequency, result.error_msg
        )
        return []


def fetch_daily(
    code: str, start_date: str, end_date: str, *, is_index: bool
) -> list[list[str]]:
    """Daily rows ``[date, open, high, low, close, volume]``, oldest first.

    Equities and ETFs are forward-adjusted (``2``) so the series is continuous
    across dividends; an index is unadjusted (``3``), as it has nothing to
    adjust for.
    """
    rows = _query(
        code,
        "date,open,high,low,close,volume",
        start_date,
        end_date,
        "d",
        "3" if is_index else "2",
    )
    rows.sort(key=lambda row: row[0])
    return rows


def fetch_intraday(
    code: str, start_date: str, end_date: str, frequency: str
) -> list[list[str]]:
    """Minute rows ``[date, time, open, high, low, close, volume]``."""
    rows = _query(
        code,
        "date,time,open,high,low,close,volume",
        start_date,
        end_date,
        frequency,
        "3",
    )
    rows.sort(key=lambda row: row[1])
    return rows
