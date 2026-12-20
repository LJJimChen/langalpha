"""East Money's mainland feed: secid spelling and the rows it answers."""

from __future__ import annotations

import pytest

from src.data_client.base import IntervalNotSupported
from src.data_client.eastmoney import data_source as eastmoney
from src.data_client.eastmoney.client import eastmoney_secid


class TestSecid:
    @pytest.mark.parametrize(
        ("symbol", "secid"),
        [
            ("600519.SH", "1.600519"),
            ("600519.SS", "1.600519"),
            ("000858.SZ", "0.000858"),
            ("920300.BJ", "0.920300"),  # Beijing listings ride the same feed
            ("000001.SS", "1.000001"),  # an index maps by venue, like a stock
            ("399001.SZ", "0.399001"),
        ],
    )
    def test_mainland_listings(self, symbol, secid):
        assert eastmoney_secid(symbol) == secid

    @pytest.mark.parametrize("symbol", ["AAPL", "0700.HK", "SAP.XETR", "^GSPC", "GC=F", ""])
    def test_anything_else_is_refused(self, symbol):
        assert eastmoney_secid(symbol) is None


class TestDaily:
    @pytest.mark.asyncio
    async def test_qfq_rows_become_bars_with_share_volume(self, monkeypatch):
        rows = [
            ["2026-12-16", "1400.0", "1420.0", "1430.0", "1390.0", "12345", "0", "0", "0", "0", "0"],
            ["2026-12-17", "1420.0", "1450.0", "1460.0", "1410.0", "23456", "0", "0", "0", "0", "0"],
        ]
        monkeypatch.setattr(eastmoney, "fetch_kline", lambda *a, **k: rows)
        bars = await eastmoney.EastmoneyDataSource().get_daily(
            "600519.SS", from_date="2026-12-16", to_date="2026-12-17"
        )
        assert [b["close"] for b in bars] == [1420.0, 1450.0]
        assert bars[0]["volume"] == 1234500  # 手 → shares
        assert bars == sorted(bars, key=lambda b: b["time"])

    @pytest.mark.asyncio
    async def test_bounds_clip_the_window(self, monkeypatch):
        rows = [
            ["2026-12-16", "1", "2", "3", "1", "1", "0", "0", "0", "0", "0"],
            ["2026-12-18", "1", "2", "3", "1", "1", "0", "0", "0", "0", "0"],
        ]
        monkeypatch.setattr(eastmoney, "fetch_kline", lambda *a, **k: rows)
        bars = await eastmoney.EastmoneyDataSource().get_daily(
            "600519.SS", from_date="2026-12-17", to_date="2026-12-31"
        )
        assert [b["time"] for b in bars] == [bars[0]["time"]]
        assert len(bars) == 1


class TestIntraday:
    @pytest.mark.asyncio
    async def test_minute_rows_parse_the_stamp(self, monkeypatch):
        rows = [
            ["2026-12-18 10:30", "1490.0", "1497.9", "1498.0", "1486.6", "2764", "0", "0", "0", "0", "0"],
        ]
        monkeypatch.setattr(eastmoney, "fetch_kline", lambda *a, **k: rows)
        bars = await eastmoney.EastmoneyDataSource().get_intraday(
            "600519.SS", "5min", from_date="2026-12-18", to_date="2026-12-18"
        )
        assert len(bars) == 1
        assert bars[0]["volume"] == 276400

    @pytest.mark.asyncio
    async def test_an_interval_without_a_klt_is_refused(self):
        with pytest.raises(IntervalNotSupported):
            await eastmoney.EastmoneyDataSource().get_intraday("600519.SS", "4hour")


class TestSnapshots:
    @pytest.mark.asyncio
    async def test_quote_rows_become_the_unified_shape(self, monkeypatch):
        quote = {
            "f12": "600519", "f13": 1, "f14": "贵州茅台", "f2": 1516.44, "f3": 2.02,
            "f4": 30.0, "f5": 33470, "f6": 0, "f15": 1522.0, "f16": 1486.6,
            "f17": 1490.0, "f18": 1486.44, "f124": 1797581513,
        }
        monkeypatch.setattr(eastmoney, "fetch_quotes", lambda secids: {"1.600519": quote})
        rows = await eastmoney.EastmoneyDataSource().get_snapshots(["600519.SS", "AAPL"])
        assert len(rows) == 1  # the US symbol is refused, not queried
        row = rows[0]
        assert row["price"] == 1516.44
        assert row["volume"] == 3347000
        assert row["name"] == "贵州茅台"
        assert row["as_of"] == 1797581513000

    @pytest.mark.asyncio
    async def test_a_priceless_row_is_dropped(self, monkeypatch):
        monkeypatch.setattr(eastmoney, "fetch_quotes", lambda secids: {"1.600519": {"f2": "-"}})
        assert await eastmoney.EastmoneyDataSource().get_snapshots(["600519.SS"]) == []
