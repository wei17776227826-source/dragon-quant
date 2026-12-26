"""买卖点位（build_plan）单测。

重点锁死两条被实测纠正过的规则：
1. 买点轴必须是**现价下方的支撑**（MA 高于现价 → 只能"等回踩"，不能给买点）；
2. 止损固定 **−3%**，不许跟着远处的 MA30 跑到 −20%。
"""
import unittest

from dragon_quant import reversal_scan as rs


def sup(ma5=None, ma10=None, ma20=None, ma30=None, as_str=False):
    """构造 supports；as_str=True 时用字符串 key（两种调用方都要支持）。"""
    data = {5: ma5, 10: ma10, 20: ma20, 30: ma30}
    out = {}
    for n, v in data.items():
        if v is not None:
            out[str(n) if as_str else n] = {"ma": v}
    return out


class TestEntryAxis(unittest.TestCase):

    def test_picks_highest_level_support(self):
        """现价 11，MA30=11.0 在下方 → 用 MA30（最高级别）。"""
        plan = rs.build_plan(11.0, sup(ma5=10.5, ma10=10.8, ma20=10.9, ma30=11.0),
                             hit_ma=[20, 30], first_hit_ma=[20, 30], high20=13.0,
                             verdict_key="buy")
        self.assertEqual(plan["entry_ma"], 30)
        self.assertFalse(plan["needs_pullback"])
        self.assertAlmostEqual(plan["entry_mid"], 11.0)
        self.assertAlmostEqual(plan["entry_low"], 10.78)
        self.assertAlmostEqual(plan["entry_high"], 11.22)

    def test_ignores_ma_above_price(self):
        """现价 115、MA30=124.5 在头顶 → 必须选下方支撑，不能把买点放在现价之上。"""
        plan = rs.build_plan(115.0, sup(ma5=110.0, ma10=112.0, ma20=118.0, ma30=124.5),
                             hit_ma=[30], first_hit_ma=[30], high20=140.0, verdict_key="buy")
        self.assertFalse(plan["needs_pullback"])
        self.assertNotEqual(plan["entry_ma"], 30)          # 不能选头顶那条
        self.assertLessEqual(plan["entry_high"], 115.0 * 1.02 + 1e-6)

    def test_all_ma_above_price_marks_needs_pullback(self):
        """所有均线都在现价上方 → 只能等回踩，仓位 0%。"""
        plan = rs.build_plan(10.0, sup(ma5=11.0, ma10=12.0, ma20=13.0, ma30=14.0),
                             hit_ma=[], first_hit_ma=[], high20=18.0, verdict_key="buy")
        self.assertTrue(plan["needs_pullback"])
        self.assertEqual(plan["position_pct"], "0%")
        self.assertIn("等回踩", plan["position_note"])
        self.assertGreater(plan["entry_mid"], 10.0)        # 买点确实在上方（明天要等它跌下来）

    def test_accepts_string_keys(self):
        plan = rs.build_plan(10.0, sup(ma20=10.0, ma30=10.0, as_str=True),
                             hit_ma=[20], first_hit_ma=[20], high20=12.0, verdict_key="buy")
        self.assertTrue(plan["ok"])
        # 只有 MA20 首次触碰过 → 用它（"已触碰"优先于"级别更高"）
        self.assertEqual(plan["entry_ma"], 20)


class TestStop(unittest.TestCase):

    def test_stop_is_fixed_3pct_regardless_of_distant_ma30(self):
        """MA30 远在下方（−70%）时，止损仍是 ≈−3%，不能跟着跑。"""
        plan = rs.build_plan(10.0, sup(ma5=9.9, ma10=9.5, ma20=8.0, ma30=3.0),
                             hit_ma=[5], first_hit_ma=[5], high20=13.0, verdict_key="buy")
        self.assertGreater(plan["stop_pct"], -3.1)      # 四舍五入到分会有 ±0.03 的差
        self.assertLess(plan["stop_pct"], -2.9)
        self.assertLess(plan["stop"], plan["entry_low"])

    def test_stop_below_entry(self):
        plan = rs.build_plan(10.0, sup(ma20=9.8, ma30=10.0), hit_ma=[20],
                             first_hit_ma=[20], high20=12.0, verdict_key="buy")
        self.assertLess(plan["stop"], plan["entry_low"])


class TestTargets(unittest.TestCase):

    def test_targets_from_high20(self):
        plan = rs.build_plan(10.0, sup(ma5=9.1, ma10=9.4, ma20=9.9, ma30=10.0),
                             hit_ma=[30], first_hit_ma=[30], high20=12.0, verdict_key="buy")
        self.assertAlmostEqual(plan["target1"], 11.76)      # 12 × 0.98
        self.assertAlmostEqual(plan["target2"], 12.6)       # 12 × 1.05
        self.assertGreater(plan["target1"], plan["entry_high"])

    def test_no_target_when_high20_too_close(self):
        plan = rs.build_plan(10.0, sup(ma20=10.0, ma30=10.0), hit_ma=[20],
                             first_hit_ma=[20], high20=10.1, verdict_key="buy")
        self.assertNotIn("target1", plan)
        self.assertIsNone(plan["rr"])


class TestRrAndPosition(unittest.TestCase):

    def test_rr_computed(self):
        plan = rs.build_plan(10.0, sup(ma5=9.1, ma10=9.4, ma20=9.9, ma30=10.0),
                             hit_ma=[30], first_hit_ma=[30], high20=12.0, verdict_key="buy")
        risk = plan["entry_mid"] - plan["stop"]
        expect = (plan["target1"] - plan["entry_mid"]) / risk
        self.assertAlmostEqual(plan["rr"], round(expect, 2), places=2)

    def test_position_by_verdict(self):
        buy = rs.build_plan(10.0, sup(ma30=10.0), hit_ma=[30], first_hit_ma=[30],
                            high20=13.0, verdict_key="buy")
        watch = rs.build_plan(10.0, sup(ma30=10.0), hit_ma=[30], first_hit_ma=[30],
                              high20=13.0, verdict_key="watch")
        skip = rs.build_plan(10.0, sup(ma30=10.0), hit_ma=[30], first_hit_ma=[30],
                             high20=13.0, verdict_key="skip")
        self.assertEqual(buy["position_pct"], "10%")
        self.assertEqual(watch["position_pct"], "0%")
        self.assertEqual(skip["position_pct"], "0%")
        self.assertIn("等回踩", watch["position_note"])

    def test_low_rr_halves_position(self):
        plan = rs.build_plan(10.0, sup(ma30=10.0), hit_ma=[30], first_hit_ma=[30],
                             high20=10.6, verdict_key="buy")
        self.assertLess(plan["rr"], 2)
        self.assertEqual(plan["position_pct"], "5%")


class TestEdgeCases(unittest.TestCase):

    def test_missing_inputs(self):
        self.assertFalse(rs.build_plan(0, sup(ma20=10.0), [20], [20], 12.0, "buy")["ok"])
        self.assertFalse(rs.build_plan(10.0, {}, [], [], 12.0, "buy")["ok"])

    def test_prices_rounded_two_decimals(self):
        plan = rs.build_plan(10.0, sup(ma20=10.0), hit_ma=[20], first_hit_ma=[20],
                             high20=12.34, verdict_key="buy")
        for k in ("entry_low", "entry_high", "entry_mid", "stop", "target1", "target2"):
            self.assertEqual(round(plan[k], 2), plan[k], k)


if __name__ == "__main__":
    unittest.main()
