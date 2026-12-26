"""盘中买入监测的核心逻辑测试。"""
import unittest
from datetime import datetime
from unittest.mock import MagicMock

from dragon_quant.models.types import Quote, SectorPerformance
from dragon_quant.monitor import IntradayBuyMonitor, MonitorConfig, market_phase


def _quote(code: str, price: float, prev_close: float, *, pct: float,
           open_px: float, avg_price: float, volume_ratio: float = 1.5,
           limit_up: float = 11.0) -> Quote:
    return Quote(
        code=code,
        name=code,
        price=price,
        prev_close=prev_close,
        open_px=open_px,
        high=price,
        low=open_px,
        pct=pct,
        chg=price - prev_close,
        turnover_rate=5.0,
        amplitude=3.0,
        volume=1e6,
        amount=1e7,
        market_cap=1e10,
        float_market_cap=8e9,
        volume_ratio=volume_ratio,
        pe=20.0,
        limit_up=limit_up,
        limit_down=prev_close * 0.9,
        avg_price=avg_price,
    )


class _FakeQuoteProvider:
    def __init__(self, market: dict[str, Quote], stocks: dict[str, Quote]):
        self.market = market
        self.stocks = stocks
        self.get_quote_calls: list[str] = []

    def get_quote(self, code: str):
        self.get_quote_calls.append(code)
        return self.market.get(code)

    def batch_get_quotes(self, codes: list[str]):
        return [self.stocks[c] for c in codes if c in self.stocks]


class _FakeSectorProvider:
    def __init__(self, sectors: list[SectorPerformance]):
        self.sectors = sectors

    def get_sector_ranking(self, asc: bool = False):
        return list(self.sectors)


def _market(pct: float = 1.0) -> dict[str, Quote]:
    return {
        code: _quote(code, 100 + pct, 100, pct=pct, open_px=100, avg_price=100)
        for code in IntradayBuyMonitor.INDEX_CODES
    }


class TestMarketPhase(unittest.TestCase):
    def test_auction_and_continuous_phases(self):
        self.assertEqual(market_phase(datetime(2026, 9, 17, 9, 20)), "auction")
        self.assertEqual(market_phase(datetime(2026, 9, 17, 9, 27)), "freeze")
        self.assertEqual(market_phase(datetime(2026, 9, 17, 10, 0)), "continuous")
        self.assertEqual(market_phase(datetime(2026, 9, 17, 12, 0)), "lunch")
        self.assertEqual(market_phase(datetime(2026, 9, 17, 15, 30)), "closed")


class TestIntradayBuyMonitor(unittest.TestCase):
    def _monitor(self, stock_quote, *, market_pct=1.0, sector_pct=2.0,
                 now_fn=None):
        provider = _FakeQuoteProvider(
            _market(market_pct),
            {stock_quote.code: stock_quote},
        )
        sectors = _FakeSectorProvider([
            SectorPerformance(code="881001", name="机器人", pct=sector_pct, amplitude=1.0)
        ])
        monitor = IntradayBuyMonitor(
            MonitorConfig(trade_date="20260917"),
            quote_provider=provider,
            sector_provider=sectors,
            targets=[{
                "code": stock_quote.code,
                "name": "目标股",
                "concepts": ["机器人"],
                "is_true_dragon": True,
            }],
            now_fn=now_fn,
        )
        return monitor, provider

    def test_continuous_breakout_emits_buy_signal_and_deduplicates(self):
        quote = _quote("000001", 10.5, 10.0, pct=5.0, open_px=10.2,
                       avg_price=10.35, volume_ratio=1.5)
        monitor, _ = self._monitor(quote)
        now = datetime(2026, 9, 17, 10, 0)

        first = monitor.poll_once(now)
        second = monitor.poll_once(now)

        self.assertEqual(len(first.signals), 1)
        self.assertEqual(first.signals[0]["signal_type"], "buy")
        self.assertEqual(first.signals[0]["action"], "买入观察")
        self.assertEqual(len(second.signals), 0)

    def test_cold_market_blocks_buy_signal(self):
        quote = _quote("000001", 10.5, 10.0, pct=5.0, open_px=10.2,
                       avg_price=10.35, volume_ratio=1.5)
        monitor, _ = self._monitor(quote, market_pct=-3.0)

        tick = monitor.poll_once(datetime(2026, 9, 17, 10, 0))

        self.assertEqual(len(tick.signals), 0)
        self.assertIn("市场温度", tick.rows[0]["status"])

    def test_auction_gap_emits_watch_signal(self):
        quote = _quote("000001", 10.2, 10.0, pct=2.0, open_px=10.2,
                       avg_price=10.2, volume_ratio=1.0)
        monitor, _ = self._monitor(quote)

        tick = monitor.poll_once(datetime(2026, 9, 17, 9, 20))

        self.assertEqual(len(tick.signals), 1)
        self.assertEqual(tick.signals[0]["signal_type"], "auction_watch")
        self.assertEqual(tick.signals[0]["action"], "竞价观察")

    def test_no_signal_and_no_quote_request_outside_market_hours(self):
        quote = _quote("000001", 10.5, 10.0, pct=5.0, open_px=10.2,
                       avg_price=10.35)
        monitor, provider = self._monitor(quote)

        tick = monitor.poll_once(datetime(2026, 9, 17, 8, 30))

        self.assertEqual(tick.phase, "closed")
        self.assertEqual(tick.signals, [])
        self.assertEqual(provider.get_quote_calls, [])

    def test_load_targets_keeps_only_true_dragons(self):
        monitor = IntradayBuyMonitor(
            MonitorConfig(trade_date="20260917"),
            targets=[
                {"code": "A", "is_true_dragon": True},
                {"code": "B", "is_true_dragon": False},
            ],
        )
        self.assertEqual([r["code"] for r in monitor.load_targets()], ["A"])


if __name__ == "__main__":
    unittest.main()
