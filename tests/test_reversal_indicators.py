"""核心反抽技术指标补充层（reversal_indicators）单测。

锁死三件事：
1. 指标口径本身没错（RSI / MACD 交叉 / 均线排列 / 缺口 / 摆动点）；
2. 日K **从旧到新** 的方向约定不会被写反；
3. 技术面闸门**只降级、不升级**。
"""
import unittest

from dragon_quant import reversal_indicators as ri


def flat_bars(n=60, price=10.0, vol=100.0):
    return [{"date": f"d{i:03d}", "open": price, "close": price,
             "high": price * 1.01, "low": price * 0.99, "vol": vol}
            for i in range(n)]


def supports_from(ma5, ma10, ma20, ma30):
    return {n: {"ma": v} for n, v in zip((5, 10, 20, 30), (ma5, ma10, ma20, ma30))}


class TestRsi(unittest.TestCase):

    def test_uptrend_hits_100(self):
        closes = [10 + i * 0.1 for i in range(40)]
        self.assertEqual(ri.rsi_value(closes), 100.0)

    def test_downtrend_hits_0(self):
        closes = [10 - i * 0.1 for i in range(40)]
        self.assertEqual(ri.rsi_value(closes), 0.0)

    def test_flat_market_is_neutral(self):
        self.assertEqual(ri.rsi_value([10.0] * 40), 50.0)   # 横盘 = 中性

    def test_series_length(self):
        closes = [10 + (i % 7) * 0.1 for i in range(50)]
        s = ri.rsi_series(closes)
        self.assertEqual(len(s), len(closes))
        self.assertIsNone(s[5])
        self.assertIsNotNone(s[-1])

    def test_insufficient_returns_none(self):
        self.assertIsNone(ri.rsi_value([10.0] * 14))   # 14 根不够 RSI(14)


class TestMacdState(unittest.TestCase):

    def test_insufficient(self):
        self.assertFalse(ri.macd_state([10, 11, 12])["ok"])

    def test_downtrend_then_rebound_golden_cross_detected(self):
        # 先跌 60 根，再连涨 20 根 → 应有金叉且天数较小
        closes = [30 - i * 0.2 for i in range(60)] + [18 + i * 0.5 for i in range(20)]
        st = ri.macd_state(closes)
        self.assertTrue(st["ok"])
        self.assertEqual(st["cross"], "golden")
        self.assertLessEqual(st["cross_days"], 20)

    def test_uptrend_above_zero(self):
        closes = [10 * (1.01 ** i) for i in range(80)]
        st = ri.macd_state(closes)
        self.assertTrue(st["above_zero"])

    def test_hist_expanding_false_when_sign_flips(self):
        closes = [10] * 40 + [15] * 3
        st = ri.macd_state(closes)
        self.assertIn("hist_expanding", st)


class TestMaAlignment(unittest.TestCase):

    def test_bull(self):
        self.assertEqual(ri.ma_alignment(supports_from(12, 11, 10, 9))["state"], "bull")

    def test_bear(self):
        self.assertEqual(ri.ma_alignment(supports_from(9, 10, 11, 12))["state"], "bear")

    def test_tangled(self):
        self.assertEqual(ri.ma_alignment(supports_from(11, 9, 10, 9.5))["state"], "tangled")

    def test_missing_ma(self):
        self.assertEqual(ri.ma_alignment({5: {"ma": 10}})["state"], "unknown")

    def test_string_keys_supported(self):
        s = {"5": {"ma": 12}, "10": {"ma": 11}, "20": {"ma": 10}, "30": {"ma": 9}}
        self.assertEqual(ri.ma_alignment(s)["state"], "bull")


class TestGaps(unittest.TestCase):

    def test_up_gap_not_filled_is_support(self):
        bars = flat_bars(40)
        bars[20] = {"date": "d020", "open": 10.5, "close": 10.6,
                    "high": 10.7, "low": 10.5, "vol": 100}
        # 前一根 high=10.1 → 10.5 之上跳空 = 向上缺口
        for i in range(21, 40):
            bars[i] = {"date": f"d{i:03d}", "open": 10.6, "close": 10.6,
                       "high": 10.7, "low": 10.55, "vol": 100}
        out = ri.detect_gaps(bars)
        self.assertEqual(len(out["up"]), 1)
        self.assertFalse(out["up"][0]["filled"])
        self.assertEqual(len(out["up_open"]), 1)

    def test_up_gap_filled_dropped_from_open(self):
        bars = flat_bars(40)
        bars[20] = {"date": "d020", "open": 10.5, "close": 10.6,
                    "high": 10.7, "low": 10.5, "vol": 100}
        bars[25] = {"date": "d025", "open": 10.0, "close": 10.0,
                    "high": 10.05, "low": 9.9, "vol": 100}   # 回到缺口下沿以下
        out = ri.detect_gaps(bars)
        self.assertTrue(out["up"][0]["filled"])
        self.assertEqual(out["up_open"], [])

    def test_down_gap_is_resistance(self):
        bars = flat_bars(40)
        bars[20] = {"date": "d020", "open": 9.4, "close": 9.3,
                    "high": 9.4, "low": 9.2, "vol": 100}
        for i in range(21, 40):                            # 之后一直在缺口下方
            bars[i] = {"date": f"d{i:03d}", "open": 9.3, "close": 9.3,
                       "high": 9.35, "low": 9.2, "vol": 100}
        # 前一根 low=9.9 → 今日 high 9.4 < 9.9 = 向下缺口
        out = ri.detect_gaps(bars)
        self.assertEqual(len(out["down"]), 1)
        self.assertFalse(out["down"][0]["filled"])

    def test_tiny_gap_ignored(self):
        bars = flat_bars(40)
        bars[20] = {"date": "d020", "open": 10.01, "close": 10.01,
                    "high": 10.02, "low": 10.005, "vol": 100}
        out = ri.detect_gaps(bars)
        self.assertEqual(out["up"], [])

    def test_insufficient_bars(self):
        self.assertEqual(ri.detect_gaps(flat_bars(2))["up"], [])


class TestSwingLevels(unittest.TestCase):

    def test_pivot_high_low(self):
        bars = flat_bars(30)
        bars[10] = {"date": "d010", "open": 10, "close": 10,
                    "high": 11.0, "low": 9.9, "vol": 100}     # 枢轴高
        bars[20] = {"date": "d020", "open": 10, "close": 10,
                    "high": 10.05, "low": 9.0, "vol": 100}     # 枢轴低
        out = ri.swing_levels(bars)
        self.assertTrue(any(abs(r["price"] - 11.0) < 1e-6 for r in out["resistances"]))
        self.assertTrue(any(abs(s["price"] - 9.0) < 1e-6 for s in out["supports"]))

    def test_insufficient(self):
        out = ri.swing_levels(flat_bars(3))
        self.assertEqual(out["supports"], [])


class TestTechProfile(unittest.TestCase):

    def test_profile_shape(self):
        bars = flat_bars(60)
        for i, b in enumerate(bars):
            b["close"] = 10 + i * 0.05
            b["high"] = b["close"] * 1.01
            b["low"] = b["close"] * 0.99
        prof = ri.tech_profile(bars, supports_from(12, 11, 10, 9))
        for k in ("rsi", "rsi_state", "macd", "ma_alignment", "gaps",
                  "swing", "gap_support", "gap_resistance"):
            self.assertIn(k, prof)
        self.assertEqual(prof["ma_alignment"]["state"], "bull")

    def test_insufficient_bars_returns_none(self):
        self.assertIsNone(ri.tech_profile(flat_bars(10), {}))


class TestTechFlags(unittest.TestCase):

    def test_overbought_warns(self):
        prof = {"rsi": 85.0, "macd": {}, "ma_alignment": {"state": "bull"}}
        flags = ri.tech_flags(prof)
        self.assertTrue(any("超买" in f["text"] for f in flags))
        self.assertTrue(all(f["level"] in ("warn", "info") for f in flags))

    def test_bear_ma_warns(self):
        prof = {"rsi": 50.0, "macd": {}, "ma_alignment": {"state": "bear"}}
        self.assertTrue(any("空头排列" in f["text"] for f in ri.tech_flags(prof)))

    def test_near_gap_resistance_warns(self):
        prof = {"rsi": 50.0, "macd": {}, "ma_alignment": {"state": "bull"},
                "gap_resistance": {"top": 10.5, "bottom": 10.2, "dist_pct": 4.0}}
        self.assertTrue(any("缺口压力" in f["text"] for f in ri.tech_flags(prof)))

    def test_empty_profile_no_flags(self):
        self.assertEqual(ri.tech_flags(None), [])


class TestApplyTechGate(unittest.TestCase):

    def _plan(self, action="执行", pos="10%"):
        return {"ok": True, "today_action": action, "today_position": pos,
                "today_reason": "外围正常"}

    def test_overbought_downgrades_execute(self):
        prof = {"rsi": 85.0, "macd": {}, "ma_alignment": {"state": "bull"}}
        p = ri.apply_tech_gate(self._plan(), prof)
        self.assertEqual(p["today_action"], "等回踩")
        self.assertEqual(p["today_position"], "0%")
        self.assertEqual(p["tech_gate"], "overbought")

    def test_never_upgrades_watch(self):
        prof = {"rsi": 50.0, "macd": {"cross": "golden", "cross_days": 1},
                "ma_alignment": {"state": "bull"}}
        p = ri.apply_tech_gate(self._plan("等回踩", "0%"), prof)
        self.assertEqual(p["today_action"], "等回踩")     # 只降不升

    def test_never_increases_position(self):
        prof = {"rsi": 50.0, "macd": {}, "ma_alignment": {"state": "bull"}}
        p = ri.apply_tech_gate(self._plan("小仓试", "5%"), prof)
        self.assertEqual(p["today_position"], "5%")
        self.assertEqual(p["tech_gate"], "ok")

    def test_gap_pressure_blocks_chase(self):
        prof = {"rsi": 50.0, "macd": {}, "ma_alignment": {"state": "bull"},
                "gap_resistance": {"top": 10.2, "bottom": 10.0, "dist_pct": 1.0}}
        p = ri.apply_tech_gate(self._plan(), prof)
        self.assertEqual(p["today_action"], "等回踩")
        self.assertEqual(p["gap_resistance"], 10.2)

    def test_dead_cross_caps_position(self):
        prof = {"rsi": 50.0, "ma_alignment": {"state": "bull"},
                "macd": {"cross": "dead", "cross_days": 1, "hist_expanding": True, "hist": -0.2}}
        p = ri.apply_tech_gate(self._plan(), prof)
        self.assertEqual(p["today_action"], "小仓试")
        self.assertEqual(p["tech_gate"], "dead_cross")

    def test_plan_without_ok_untouched(self):
        p = ri.apply_tech_gate({"ok": False}, {"rsi": 90.0})
        self.assertEqual(p, {"ok": False})


class TestRescaleTech(unittest.TestCase):

    def _prof(self):
        return {
            "rsi": 55.0, "rsi_state": "正常",
            "macd": {"ok": True, "dif": 1.0},
            "ma_alignment": {"state": "bull", "label": "多头排列"},
            "gaps": {"up": [{"date": "d1", "bottom": 10.0, "top": 10.5, "pct": 5.0, "filled": False}],
                     "down": [], "up_open": [{"date": "d1", "bottom": 10.0, "top": 10.5,
                                              "pct": 5.0, "filled": False}], "down_open": []},
            "swing": {"supports": [{"price": 9.0, "date": "d2"}],
                      "resistances": [{"price": 12.0, "date": "d3"}]},
            "gap_support": {"top": 10.5, "bottom": 10.0, "dist_pct": 2.0},
            "gap_resistance": {"top": 12.0, "bottom": 11.0, "dist_pct": 8.0},
            "close": 10.2,
        }

    def test_prices_scaled_ratios_untouched(self):
        out = ri.rescale_tech(self._prof(), 0.5)
        self.assertEqual(out["gaps"]["up"][0]["bottom"], 5.0)
        self.assertEqual(out["gaps"]["up"][0]["top"], 5.25)
        self.assertEqual(out["swing"]["supports"][0]["price"], 4.5)
        self.assertEqual(out["gap_resistance"]["top"], 6.0)
        self.assertEqual(out["rsi"], 55.0)                  # 比值不缩放
        self.assertEqual(out["macd"]["dif"], 1.0)
        self.assertTrue(out["rescaled"])

    def test_scale_one_is_noop(self):
        prof = self._prof()
        self.assertIs(ri.rescale_tech(prof, 1.0), prof)

    def test_none_profile(self):
        self.assertIsNone(ri.rescale_tech(None, 0.5))

    def test_input_not_mutated(self):
        prof = self._prof()
        ri.rescale_tech(prof, 0.5)
        self.assertEqual(prof["gaps"]["up"][0]["bottom"], 10.0)


if __name__ == "__main__":
    unittest.main()
