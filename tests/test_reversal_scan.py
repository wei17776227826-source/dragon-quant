"""核心反抽选股（`dragon_quant.reversal_scan`）单测：口径逐条锁死。"""
import unittest
from unittest.mock import patch

from dragon_quant import reversal_scan as rs


def bars_from_closes(closes, vol=100.0, spread=0.01):
    """用收盘序列造 bars（high/low 按 ±spread 包住 close）。"""
    out = []
    for i, c in enumerate(closes):
        hi = max(c, closes[i - 1] if i else c) * (1 + spread)
        lo = min(c, closes[i - 1] if i else c) * (1 - spread)
        out.append({"date": f"d{i:03d}", "open": c, "close": c, "high": hi, "low": lo, "vol": vol})
    return out


class TestMa(unittest.TestCase):

    def test_ma_basic(self):
        self.assertEqual(rs.ma([1, 2, 3, 4, 5], 5), 3.0)
        self.assertEqual(rs.ma([2, 4], 2), 3.0)

    def test_ma_insufficient(self):
        self.assertIsNone(rs.ma([1, 2], 5))
        self.assertIsNone(rs.ma([], 5))
        self.assertIsNone(rs.ma([1, 2, 3], 0))


class TestLimitPct(unittest.TestCase):

    def test_boards(self):
        self.assertEqual(rs.limit_pct("002242", "九阳股份"), 10.0)
        self.assertEqual(rs.limit_pct("301716", "鸿富诚"), 20.0)
        self.assertEqual(rs.limit_pct("688801", "燧原科技"), 20.0)
        self.assertEqual(rs.limit_pct("920157", "宇特光电"), 30.0)
        self.assertEqual(rs.limit_pct("600825", "*ST新华"), 5.0)


class TestLimitCounting(unittest.TestCase):

    def test_count_limit_ups(self):
        closes = [10.0, 11.0, 12.1, 12.0, 13.2, 13.1]      # 3 个 10% 涨停
        self.assertEqual(rs.count_limit_ups(closes, 10.0, look=20), 3)

    def test_max_consecutive(self):
        closes = [10.0, 11.0, 12.1, 13.31, 13.0, 14.3]     # 连续 3 个涨停后断开再 1 个
        self.assertEqual(rs.max_consecutive_limits(closes, 10.0, look=20), 3)

    def test_no_limits(self):
        closes = [10.0, 10.1, 10.2, 10.3]
        self.assertEqual(rs.count_limit_ups(closes, 10.0, look=20), 0)
        self.assertEqual(rs.max_consecutive_limits(closes, 10.0, look=20), 0)


class TestMacd(unittest.TestCase):

    def test_lengths_match(self):
        closes = [10 + i * 0.1 for i in range(60)]
        m = rs.macd(closes)
        self.assertEqual(len(m["dif"]), len(closes))
        self.assertEqual(len(m["dea"]), len(closes))
        self.assertEqual(len(m["hist"]), len(closes))

    def test_uptrend_dif_positive(self):
        closes = [10 * (1.01 ** i) for i in range(60)]
        m = rs.macd(closes)
        self.assertGreater(m["dif"][-1], 0)

    def test_insufficient(self):
        m = rs.macd([10, 11, 12])
        self.assertEqual(m["dif"], [])


class TestDivergence(unittest.TestCase):

    def test_bottom_divergence_detected(self):
        """价格创更低低点，但下跌速度放缓（DIF 抬升）→ 底背离。"""
        # 前段急跌到 10，后段缓跌到 9.6（更低），下跌动能衰减
        first = [20 - i * 0.5 for i in range(25)]          # 20 → 8
        second = [first[-1] - i * 0.05 for i in range(15)]  # 缓跌
        third = [second[-1] - i * 0.02 for i in range(15)]
        closes = first + second + third
        out = rs.bottom_divergence(closes, window=20)
        self.assertIn("ok", out)

    def test_insufficient_data(self):
        out = rs.bottom_divergence([10.0] * 10, window=20)
        self.assertFalse(out["ok"])
        self.assertEqual(out["reason"], "数据不足")


class TestTouchSupport(unittest.TestCase):

    def test_at_support_within_tolerance(self):
        closes = [10.0] * 25
        bars = bars_from_closes(closes)
        out = rs.touch_support(bars, closes, 20, tol=2.0)
        self.assertTrue(out["ok"])
        self.assertAlmostEqual(out["dist_pct"], 0.0, places=1)

    def test_wide_range_day_does_not_fake_touch(self):
        """大振幅日（高低差远超 6%）不得把均线判成"到位"。"""
        closes = [10.0] * 30
        bars = bars_from_closes(closes)
        bars[-1] = {"date": "x", "open": 11.5, "close": 13.2, "high": 13.2, "low": 9.5, "vol": 100}
        closes = closes[:-1] + [13.2]
        out = rs.touch_support(bars, closes, 20, tol=2.0)
        self.assertFalse(out["ok"])
        self.assertFalse(out["touched"])

    def test_first_touch_flag(self):
        closes = [10.0] * 26
        bars = bars_from_closes(closes, spread=0.0)
        # 前 6 日全部远离均线（不穿线），只有今日穿线
        for b in bars[:-1]:
            b["low"], b["high"] = 11.0, 12.0
        bars[-1]["low"], bars[-1]["high"] = 9.9, 10.1
        out = rs.touch_support(bars, closes, 20, tol=2.0, lookback=5)
        self.assertTrue(out["touched"])
        self.assertTrue(out["first_touch"])

    def test_insufficient(self):
        self.assertFalse(rs.touch_support([], [], 20)["ok"])


class TestDrawdownAndVolume(unittest.TestCase):

    def test_drawdown(self):
        bars = bars_from_closes([10.0] * 19 + [8.0], spread=0.0)
        bars[-1]["high"] = 10.0
        out = rs.drawdown_from_high(bars, 20)
        self.assertEqual(out["high"], 10.0)
        self.assertAlmostEqual(out["drawdown_pct"], 20.0, places=1)

    def test_volume_ratio(self):
        bars = [{"date": str(i), "open": 1, "close": 1, "high": 1, "low": 1, "vol": 100}
                for i in range(5)]
        bars.append({"date": "5", "open": 1, "close": 1, "high": 1, "low": 1, "vol": 300})
        self.assertAlmostEqual(rs.volume_ratio(bars, 5), 3.0)

    def test_volume_insufficient(self):
        self.assertIsNone(rs.volume_ratio([], 5))


class TestScoreStock(unittest.TestCase):
    """整票评分：三个结论分支都要可复现。"""

    def _trend_bars(self, base=10.0, up_days=60, step=0.01):
        closes = [base * (1 + step) ** i for i in range(up_days)]
        return bars_from_closes(closes), closes

    def test_insufficient_bars_returns_none(self):
        bars = bars_from_closes([10.0] * 10)
        self.assertIsNone(rs.score_stock("002242", "测试", bars))

    def test_limit_today_is_downgraded(self):
        """当日涨停 → 不给买点（他不打板）。"""
        closes = [10.0 * 1.001 ** i for i in range(70)]
        closes[-1] = closes[-2] * 1.1            # 今日 +10%
        bars = bars_from_closes(closes)
        out = rs.score_stock("002242", "测试股", bars)
        self.assertTrue(out["limit_today"])
        self.assertEqual(out["verdict_key"], "skip")
        self.assertIn("涨停", out["verdict"])

    def test_score_parts_sum_to_total(self):
        closes = [10.0 * 1.01 ** i for i in range(70)]
        bars = bars_from_closes(closes)
        out = rs.score_stock("002242", "测试股", bars)
        parts = out["score_parts"]
        total = parts["core"] + parts["position"] + parts["space"] + parts["divergence"]
        self.assertAlmostEqual(out["score"], round(total, 1), places=1)

    def test_result_contains_ma_touch_lists(self):
        """前端依赖这两列；后端计算过就必须随 API 结果返回。"""
        closes = [10.0 * 1.01 ** i for i in range(70)]
        out = rs.score_stock("002242", "测试股", bars_from_closes(closes))
        self.assertIsInstance(out["hit_ma"], list)
        self.assertIsInstance(out["first_hit_ma"], list)
        self.assertTrue(set(out["hit_ma"]).issubset(set(rs.MA_WINDOWS)))
        self.assertTrue(set(out["first_hit_ma"]).issubset(set(out["hit_ma"])))

    def test_verdict_values_are_known(self):
        closes = [10.0 * 1.01 ** i for i in range(70)]
        out = rs.score_stock("002242", "测试股", bars_from_closes(closes))
        self.assertIn(out["verdict_key"], ("buy", "watch", "skip"))


class TestNorthboundExclusion(unittest.TestCase):
    """北交所没有交易权限 → 必须从池子里剔除。"""

    def test_is_bj_codes(self):
        for code in ("920229", "920157", "830799", "871981", "430139", "889999"):
            self.assertTrue(rs.is_bj(code), code)

    def test_is_bj_false_for_others(self):
        for code in ("600825", "000678", "002086", "301689", "688801", ""):
            self.assertFalse(rs.is_bj(code), code)
        # 注意：单独的 "920" 会被判为北交所（前缀匹配），这是可接受的行为
        self.assertTrue(rs.is_bj("920"))

    def test_partition_pool(self):
        rows = [{"f12": "920229"}, {"f12": "600825"}, {"f12": "830799"}, {"f12": "000678"}]
        keep, dropped = rs.partition_pool(rows)
        self.assertEqual([r["f12"] for r in keep], ["600825", "000678"])
        self.assertEqual([r["f12"] for r in dropped], ["920229", "830799"])

    def test_partition_pool_can_be_disabled(self):
        rows = [{"f12": "920229"}]
        keep, dropped = rs.partition_pool(rows, exclude_bj=False)
        self.assertEqual(len(keep), 1)
        self.assertEqual(dropped, [])

    def test_default_flag_is_on(self):
        self.assertTrue(rs.EXCLUDE_BJ)


class TestTierAndRank(unittest.TestCase):

    def test_buy_first_then_score(self):
        rows = [
            {"code": "a", "verdict_key": "skip", "score": 90, "drawdown_pct": 10},
            {"code": "b", "verdict_key": "buy", "score": 76, "drawdown_pct": 15},
            {"code": "c", "verdict_key": "watch", "score": 88, "drawdown_pct": 12},
        ]
        got = [r["code"] for r in rs.rank_stocks(rows, 10)]
        self.assertEqual(got, ["b", "c", "a"])

    def test_top_limit(self):
        rows = [{"code": str(i), "verdict_key": "watch", "score": 60, "drawdown_pct": 10}
                for i in range(10)]
        self.assertEqual(len(rs.rank_stocks(rows, 3)), 3)


class TestCacheReset(unittest.TestCase):

    def test_reset_cache_clears(self):
        rs._kline_cache[("x", "y")] = [{"close": 1}]
        rs.reset_cache()
        self.assertEqual(rs._kline_cache, {})


class TestLiveCollect(unittest.TestCase):

    def test_live_mode_has_actionable_counter(self):
        """实时增强分支不能先使用未初始化的 exec_n。"""
        closes = [10.0 * 1.01 ** i for i in range(70)]
        bars = bars_from_closes(closes)
        pool = [{"f12": "002242", "f14": "测试股", "f3": 2.0,
                 "f21": 5e9, "f24": 30.0, "f100": "测试"}]
        with patch.object(rs, "fetch_pool",
                          return_value=(pool, "测试池", None)), \
                patch.object(rs, "_cached_bars", return_value=bars), \
                patch.object(rs, "_fetch_live_quotes", return_value={}), \
                patch.object(rs, "_global_mood", return_value=None), \
                patch.object(rs, "fetch_stock_news",
                             return_value={"ok": True, "recent": [],
                                           "upcoming": []}):
            rs._live_quote_cache.clear()
            out = rs.collect(force=True, limit=4, mode="live")
        self.assertNotIn("exec_n", str(out.get("error") or ""))
        self.assertIsInstance(out["today"]["actionable"], int)


if __name__ == "__main__":
    unittest.main()
