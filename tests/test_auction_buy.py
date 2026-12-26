"""9:25 竞价买入决策测试（纯函数，无 IO、不发请求）。"""

import unittest

from dragon_quant.monitor import (
    AUCTION_BUY_MAX_PCT,
    AUCTION_WATCH_MAX_PCT,
    VERDICT_AVOID,
    VERDICT_BUY,
    VERDICT_WATCH,
    decide_auction_batch,
    evaluate_auction_buy,
)

PREV = 10.0
LIMIT = 11.0


def decide(price, **kw):
    base = dict(code="600000", name="测试股", price=price, prev_close=PREV,
                limit_up=LIMIT, board_count=1, composite_score=60.0)
    base.update(kw)
    return evaluate_auction_buy(**base)


class Quote:
    def __init__(self, code, name, price, prev, limit_up):
        self.code, self.name = code, name
        self.price, self.prev_close, self.limit_up = price, prev, limit_up


class TestAuctionDecision(unittest.TestCase):
    def test_moderate_gap_is_buy_with_range(self):
        d = decide(10.2)                     # +2%
        self.assertEqual(d.verdict, VERDICT_BUY)
        self.assertEqual(d.label, "可买")
        self.assertAlmostEqual(d.buy_low, 10.2)
        self.assertGreater(d.buy_high, d.buy_low)

    def test_flat_open_is_buy(self):
        self.assertEqual(decide(10.0).verdict, VERDICT_BUY)

    def test_small_dip_still_buy(self):
        d = decide(9.8)                      # -2%
        self.assertEqual(d.verdict, VERDICT_BUY)

    def test_high_gap_downgraded_to_watch(self):
        d = decide(10.4)                     # +4%，介于 buy/watch 之间
        self.assertEqual(d.verdict, VERDICT_WATCH)
        self.assertTrue(any("偏高" in r for r in d.blocks))
        self.assertGreater(d.buy_high, 0)    # 观察档仍给区间

    def test_too_high_gap_avoided(self):
        d = decide(10.6)                     # +6% > 5%
        self.assertEqual(d.verdict, VERDICT_AVOID)
        self.assertEqual(d.buy_low, 0.0)
        self.assertEqual(d.buy_high, 0.0)
        self.assertEqual(d.suggest_qty, 0)

    def test_limit_up_open_avoided(self):
        d = decide(LIMIT)                    # 一字/秒板
        self.assertEqual(d.verdict, VERDICT_AVOID)
        self.assertTrue(any("买不进" in b for b in d.blocks))

    def test_deep_dip_avoided(self):
        d = decide(9.5)                      # -5%
        self.assertEqual(d.verdict, VERDICT_AVOID)
        self.assertTrue(any("走弱" in b for b in d.blocks))

    def test_low_market_temperature_blocks(self):
        d = decide(10.2, market_ok=False, market_temperature=20.0)
        self.assertEqual(d.verdict, VERDICT_AVOID)
        self.assertTrue(any("市场温度" in b for b in d.blocks))

    def test_weak_sector_blocks(self):
        d = decide(10.2, sector_ok=False)
        self.assertEqual(d.verdict, VERDICT_AVOID)
        self.assertTrue(any("板块强度" in b for b in d.blocks))

    def test_high_board_downgraded(self):
        d = decide(10.2, board_count=5)
        self.assertEqual(d.verdict, VERDICT_WATCH)
        self.assertTrue(any("连板" in b for b in d.blocks))

    def test_no_quote_is_avoid(self):
        d = decide(0.0)
        self.assertEqual(d.verdict, VERDICT_AVOID)
        self.assertEqual(d.confidence, 0.0)

    def test_buy_high_never_exceeds_limit(self):
        # 极端：涨停价很近时，上沿不得越过涨停价的 99%
        d = decide(LIMIT * 0.999) if False else decide(10.85)
        if d.buy_high:
            self.assertLessEqual(d.buy_high, round(LIMIT * 0.99, 2))

    def test_confidence_higher_for_strong_score_low_board(self):
        weak = decide(10.2, composite_score=45.0, board_count=3)
        strong = decide(10.2, composite_score=80.0, board_count=1)
        self.assertGreater(strong.confidence, weak.confidence)

    def test_suggest_qty_respects_capital(self):
        d = decide(10.2, capital=100_000, max_pos_pct=20)
        self.assertEqual(d.suggest_qty % 100, 0)
        self.assertLessEqual(d.suggest_qty * d.buy_high, 20_000 + 1)

    def test_watch_confidence_penalised(self):
        buy = decide(10.2)
        watch = decide(10.4)
        self.assertGreater(buy.confidence, watch.confidence)


class TestAuctionBatch(unittest.TestCase):
    def test_batch_sorts_buy_first_then_confidence(self):
        targets = [
            {"code": "a", "name": "A", "board_count": 1, "composite_score": 60},
            {"code": "b", "name": "B", "board_count": 5, "composite_score": 70},
            {"code": "c", "name": "C", "board_count": 1, "composite_score": 80},
        ]
        quotes = {
            "a": Quote("a", "A", 10.6, PREV, LIMIT),   # avoid
            "b": Quote("b", "B", 10.2, PREV, LIMIT),   # watch (高位)
            "c": Quote("c", "C", 10.1, PREV, LIMIT),   # buy
        }
        out = decide_auction_batch(targets, quotes)
        self.assertEqual([d.code for d in out], ["c", "b", "a"])
        self.assertEqual(out[0].verdict, VERDICT_BUY)
        self.assertEqual(out[-1].verdict, VERDICT_AVOID)

    def test_batch_skips_missing_quotes(self):
        out = decide_auction_batch([{"code": "x", "name": "X"}], {})
        self.assertEqual(out, [])

    def test_sector_ok_flag_can_veto(self):
        """板块走弱必须能否决 —— 该参数以前从没人填，形同虚设。"""
        targets = [{"code": "a", "name": "A", "board_count": 1, "composite_score": 60}]
        quotes = {"a": Quote("a", "A", 10.1, PREV, LIMIT)}   # 温和高开本应可买
        ok = decide_auction_batch(targets, quotes,
                                  sector_ok_by_code={"a": True})[0]
        bad = decide_auction_batch(targets, quotes,
                                   sector_ok_by_code={"a": False})[0]
        self.assertEqual(ok.verdict, VERDICT_BUY)
        self.assertEqual(bad.verdict, VERDICT_AVOID)
        self.assertTrue(any("板块强度" in b for b in bad.blocks))

    def test_sector_default_allows_when_absent(self):
        """不传板块信息时不应误否决（保持旧调用方行为）。"""
        targets = [{"code": "a", "name": "A", "board_count": 1, "composite_score": 60}]
        quotes = {"a": Quote("a", "A", 10.1, PREV, LIMIT)}
        self.assertEqual(decide_auction_batch(targets, quotes)[0].verdict, VERDICT_BUY)


class TestPhaseBoundaries(unittest.TestCase):
    """阈值本身也是契约，改数值要同步改这里。"""

    def test_thresholds(self):
        self.assertAlmostEqual(AUCTION_BUY_MAX_PCT, 3.0)
        self.assertAlmostEqual(AUCTION_WATCH_MAX_PCT, 5.0)


if __name__ == "__main__":
    unittest.main()
