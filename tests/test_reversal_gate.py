"""外围情绪闸门（gate_by_global）单测：今天能不能做、几成仓、怎么卖。"""
import unittest

from dragon_quant import reversal_scan as rs


def plan(pos="10%"):
    return {"ok": True, "entry_low": 10.0, "entry_high": 10.4, "position_pct": pos}


class TestHotWarmNeutral(unittest.TestCase):
    """热/暖/中性：按计划做，但**不因热加仓**。"""

    def test_hot_buy_executes_at_10_without_adding(self):
        out = rs.gate_by_global(plan(), "hot", "buy", 15.0)
        self.assertEqual(out["today_action"], "执行")
        self.assertEqual(out["today_position"], "10%")
        self.assertIn("不因热加仓", out["today_reason"])

    def test_hot_watch_waits(self):
        out = rs.gate_by_global(plan(), "hot", "watch", 15.0)
        self.assertEqual(out["today_action"], "等回踩")
        self.assertEqual(out["today_position"], "0%")

    def test_warm_buy_executes(self):
        self.assertEqual(rs.gate_by_global(plan(), "warm", "buy", 10.0)["today_action"], "执行")

    def test_neutral_buy_executes(self):
        self.assertEqual(rs.gate_by_global(plan(), "neutral", "buy", 10.0)["today_action"], "执行")

    def test_skip_never_executes(self):
        for band in ("hot", "warm", "neutral", "cool", "ice", "unknown"):
            self.assertEqual(rs.gate_by_global(plan(), band, "skip", 20.0)["today_action"], "不做")


class TestCoolIce(unittest.TestCase):
    """冷/冰：降仓位、提门槛。"""

    def test_cool_halves_position(self):
        out = rs.gate_by_global(plan(), "cool", "buy", 15.0)
        self.assertEqual(out["today_action"], "小仓试")
        self.assertEqual(out["today_position"], "5%")

    def test_cool_watch_does_nothing(self):
        out = rs.gate_by_global(plan(), "cool", "watch", 15.0)
        self.assertEqual(out["today_action"], "等回踩")

    def test_ice_requires_deep_drawdown(self):
        deep = rs.gate_by_global(plan(), "ice", "buy", 15.0)
        shallow = rs.gate_by_global(plan(), "ice", "buy", 9.0)
        self.assertEqual(deep["today_action"], "小仓试")
        self.assertEqual(shallow["today_action"], "不做")
        self.assertIn("12%", shallow["today_reason"])

    def test_ice_watch_does_nothing(self):
        self.assertEqual(rs.gate_by_global(plan(), "ice", "watch", 30.0)["today_action"], "不做")


class TestSellHint(unittest.TestCase):
    """卖出侧也随外围调整。"""

    def test_cold_says_take_all_at_target1(self):
        out = rs.gate_by_global(plan(), "ice", "buy", 15.0)
        self.assertIn("全部兑现", out["sell_hint"])

    def test_hot_says_take_half(self):
        out = rs.gate_by_global(plan(), "hot", "buy", 15.0)
        self.assertIn("一半", out["sell_hint"])


class TestUnknown(unittest.TestCase):
    """外围数据缺失时回落到个股原仓位，不能凭空改判。"""

    def test_unknown_keeps_plan_position(self):
        out = rs.gate_by_global(plan("10%"), "unknown", "buy", 10.0)
        self.assertEqual(out["today_action"], "执行")
        self.assertEqual(out["today_position"], "10%")
        self.assertIn("缺失", out["today_reason"])

    def test_missing_band_treated_as_unknown(self):
        out = rs.gate_by_global(plan(), None, "buy", 10.0)
        self.assertEqual(out["global_band"], "unknown")


class TestFields(unittest.TestCase):
    def test_writes_all_fields(self):
        out = rs.gate_by_global(plan(), "warm", "buy", 10.0)
        for k in ("today_action", "today_position", "today_reason", "sell_hint", "global_band"):
            self.assertIn(k, out)

    def test_input_not_mutated(self):
        src = plan()
        rs.gate_by_global(src, "ice", "buy", 15.0)
        self.assertNotIn("today_action", src)

    def test_empty_plan_ok(self):
        out = rs.gate_by_global({}, "hot", "buy", 10.0)
        self.assertIn("today_action", out)


if __name__ == "__main__":
    unittest.main()
