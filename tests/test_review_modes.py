"""review 口径的单元测试（纯函数，不发请求）。

守住三件事：
  1. peak 与 executable 的买入**时点相同**（差异只来自价格/卖出规则）
  2. 一字板必须顺延（买不进）
  3. 持有期未走完时不能假装完成
"""

import unittest

from dragon_quant.review import executable_return, peak_return, tail_summary


def bar(d, o, h, l, c, pct=0.0):
    return {"date": d, "open": o, "high": h, "low": l, "close": c, "pct": pct}


# 入选日 T；次日一字板（买不进）；第 2 个交易日才是可买日
KLINES = [
    bar("2026-01-01", 10.0, 11.0, 10.0, 11.0, 10.0),   # 入选日
    bar("2026-01-02", 12.1, 12.1, 12.1, 12.1, 10.0),   # 一字板 → 跳过
    bar("2026-01-05", 12.0, 13.0, 11.5, 12.5, 3.3),    # 第一个可买日
    bar("2026-01-06", 12.6, 14.0, 12.4, 13.8, 10.0),
    bar("2026-01-07", 13.9, 14.2, 13.0, 13.2, -4.3),
    bar("2026-01-08", 13.3, 13.5, 12.0, 12.8, -3.0),
]
T = "2026-01-01"


class TestEntryTiming(unittest.TestCase):
    def test_both_modes_skip_one_word_board(self):
        """两个口径的买入日都必须是 2026-01-05（跳过一字板）。"""
        p = peak_return(KLINES, T)
        e = executable_return(KLINES, T, exit_mode="open_to_open", hold_days=1)
        self.assertEqual(p["buy_date"], "2026-01-05")
        self.assertEqual(e["buy_date"], "2026-01-05")

    def test_no_tradable_day_returns_no_entry(self):
        ks = [bar("2026-01-01", 10, 11, 10, 11),
              bar("2026-01-02", 12, 12, 12, 12),   # 一字板
              bar("2026-01-03", 13, 13, 13, 13)]   # 还是一字板
        self.assertEqual(executable_return(ks, T)["status"], "no_entry")
        self.assertEqual(peak_return(ks, T)["status"], "no_entry")

    def test_hold_not_elapsed(self):
        ks = KLINES[:3]          # 只有可买日，没有后续
        self.assertEqual(executable_return(ks, T, hold_days=1)["status"], "no_exit_yet")


class TestExecutableModes(unittest.TestCase):
    def test_open_to_open_uses_open_prices(self):
        r = executable_return(KLINES, T, exit_mode="open_to_open", hold_days=1)
        self.assertAlmostEqual(r["buy_price"], 12.0)     # 01-05 开盘
        self.assertAlmostEqual(r["sell_price"], 12.6)    # 01-06 开盘
        self.assertAlmostEqual(r["max_return_5d"], 5.0)

    def test_open_to_close_uses_close_price(self):
        r = executable_return(KLINES, T, exit_mode="open_to_close", hold_days=1)
        self.assertAlmostEqual(r["sell_price"], 13.8)    # 01-06 收盘
        self.assertAlmostEqual(r["max_return_5d"], 15.0)

    def test_close_entry(self):
        r = executable_return(KLINES, T, exit_mode="open_to_open",
                              hold_days=1, entry_price="close")
        self.assertAlmostEqual(r["buy_price"], 12.5)     # 01-05 收盘

    def test_drawdown_covers_window(self):
        r = executable_return(KLINES, T, exit_mode="open_to_close", hold_days=3)
        # 窗口 01-05~01-08 最低 11.5，买入 12.0
        self.assertAlmostEqual(r["max_drawdown_5d"],
                               round((11.5 / 12.0 - 1) * 100, 2))

    def test_hold_days_respected(self):
        for h in (1, 2, 3):
            r = executable_return(KLINES, T, exit_mode="open_to_open", hold_days=h)
            if r["status"] == "completed":
                self.assertEqual(r["max_return_hold_days"], h)


class TestPeakMode(unittest.TestCase):
    def test_peak_picks_highest_high_in_window(self):
        r = peak_return(KLINES, T)
        self.assertAlmostEqual(r["buy_price"], 11.5)     # 01-05 最低
        self.assertAlmostEqual(r["sell_price"], 14.2)    # 窗口内最高
        self.assertFalse(r["is_executable"])

    def test_peak_marked_not_executable(self):
        """peak 口径必须带 is_executable=False，避免被当预期收益。"""
        self.assertFalse(peak_return(KLINES, T)["is_executable"])
        self.assertTrue(executable_return(KLINES, T)["is_executable"])


class TestPeakVsExecutableGap(unittest.TestCase):
    def test_peak_is_never_worse_than_executable(self):
        """理论最优口径必然 ≥ 可执行口径（这是它虚高的根源）。"""
        p = peak_return(KLINES, T)["max_return_5d"]
        e = executable_return(KLINES, T, exit_mode="open_to_close",
                              hold_days=1)["max_return_5d"]
        self.assertGreaterEqual(p, e)


class TestTailSummary(unittest.TestCase):
    """尾部命中率 —— 策略的收益来源，只看均值/胜率会看不见。"""

    def _mk(self, rets):
        return [{"status": "completed", "max_return_5d": r} for r in rets]

    def test_hits_and_stats(self):
        s = tail_summary(self._mk([10.0, 5.0, 3.0, 1.0, -2.0]))
        self.assertEqual(s["n"], 5)
        self.assertAlmostEqual(s["mean"], 17.0 / 5)
        self.assertAlmostEqual(s["median"], 3.0)
        self.assertAlmostEqual(s["win_rate"], 80.0)
        self.assertAlmostEqual(s["hits"][3.0], 60.0)    # 10/5/3
        self.assertAlmostEqual(s["hits"][5.0], 40.0)    # 10/5
        self.assertAlmostEqual(s["hits"][9.8], 20.0)    # 10

    def test_even_count_median(self):
        s = tail_summary(self._mk([1.0, 2.0, 3.0, 4.0]))
        self.assertAlmostEqual(s["median"], 2.5)

    def test_skips_non_completed_and_none(self):
        """失败/无可介入日不能算成「没涨」。"""
        rows = [{"status": "completed", "max_return_5d": 10.0},
                {"status": "no_entry", "max_return_5d": None},
                {"status": "error"},
                {"status": "completed", "max_return_5d": None}]
        s = tail_summary(rows)
        self.assertEqual(s["n"], 1)
        self.assertAlmostEqual(s["hits"][3.0], 100.0)

    def test_empty(self):
        s = tail_summary([])
        self.assertEqual(s["n"], 0)
        self.assertEqual(s["hits"][9.8], 0.0)


class TestHoldDaysDefault(unittest.TestCase):
    """默认持有期 2 日（第三轮实测第 3 日 alpha 转负）。"""

    def test_executable_return_default_is_two(self):
        import inspect
        sig = inspect.signature(executable_return)
        self.assertEqual(sig.parameters["hold_days"].default, 2)

    def test_review_dragon_default_is_two(self):
        import inspect

        from dragon_quant.review import review_dragon, run_review
        self.assertEqual(
            inspect.signature(review_dragon).parameters["hold_days"].default, 2)
        self.assertEqual(
            inspect.signature(run_review).parameters["hold_days"].default, 2)


if __name__ == "__main__":
    unittest.main()
