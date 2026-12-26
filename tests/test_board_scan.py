"""首板打板策略（`dragon_quant.board_scan`）的单测：规则口径逐条锁死。"""
import unittest

from dragon_quant import board_scan as bs


class TestLimitPrice(unittest.TestCase):
    """涨停价必须四舍五入到分，且按板块取幅度。"""

    def test_main_board_rounds_half_up(self):
        # 实测：002418 康盛股份 昨收 3.65 → 涨停价 4.02（内置 round 会给 4.01）
        self.assertEqual(bs.limit_price(3.65, "002418", "康盛股份"), 4.02)

    def test_ratios_by_board(self):
        self.assertAlmostEqual(bs.limit_ratio("002418", "康盛股份"), 0.10)
        self.assertAlmostEqual(bs.limit_ratio("300750", "宁德时代"), 0.20)
        self.assertAlmostEqual(bs.limit_ratio("688691", "灿芯股份"), 0.20)
        self.assertAlmostEqual(bs.limit_ratio("920178", "锐翔智能"), 0.30)
        self.assertAlmostEqual(bs.limit_ratio("000838", "*ST发展"), 0.05)
        # 创业板 ST 仍是 20%（实测 *ST 创业板按 20%）
        self.assertAlmostEqual(bs.limit_ratio("301030", "*ST仕净"), 0.20)


class TestExclusions(unittest.TestCase):

    def test_st_excluded(self):
        self.assertEqual(bs.excluded("000838", "*ST发展"), "ST/*ST")
        self.assertEqual(bs.excluded("600156", "ST华升"), "ST/*ST")

    def test_kcb_excluded(self):
        self.assertEqual(bs.excluded("688691", "灿芯股份"), "科创板(688/689)")
        self.assertEqual(bs.excluded("689009", "九号公司"), "科创板(688/689)")

    def test_chinext_and_bj_kept(self):
        self.assertIsNone(bs.excluded("301348", "蓝箭电子"))     # 创业板保留
        self.assertIsNone(bs.excluded("920178", "锐翔智能"))     # 北交所保留
        self.assertIsNone(bs.excluded("002418", "康盛股份"))


class TestCapTier(unittest.TestCase):

    def test_main(self):
        self.assertEqual(bs.cap_tier(42.18)["tier"], "main")
        self.assertEqual(bs.cap_tier(50.0)["tier"], "main")

    def test_veto_band(self):
        self.assertEqual(bs.cap_tier(50.01)["tier"], "veto")
        self.assertEqual(bs.cap_tier(69.99)["tier"], "veto")

    def test_sub(self):
        self.assertEqual(bs.cap_tier(70.0)["tier"], "sub")
        self.assertEqual(bs.cap_tier(70.0)["position_factor"], 0.5)

    def test_unknown(self):
        self.assertEqual(bs.cap_tier(None)["tier"], "unknown")


class TestTimeTier(unittest.TestCase):

    def test_tiers(self):
        self.assertEqual(bs.time_tier("09:25")["tier"], "steady")
        self.assertEqual(bs.time_tier("10:30")["tier"], "steady")
        self.assertEqual(bs.time_tier("13:00")["tier"], "prime")
        self.assertEqual(bs.time_tier("14:30")["tier"], "prime")
        self.assertEqual(bs.time_tier("14:31")["tier"], "forbidden")
        self.assertEqual(bs.time_tier("11:00")["tier"], "gray")
        self.assertEqual(bs.time_tier(None)["tier"], "unknown")

    def test_priority_order(self):
        self.assertLess(bs.time_tier("13:30")["priority"], bs.time_tier("09:40")["priority"])


class TestLowPosition(unittest.TestCase):

    def test_fived_negative_passes(self):
        self.assertTrue(bs.low_position_ok(-3.0, None, 10.0)["ok"])

    def test_gap_8pct_passes(self):
        # 现价 10，20 日高点 11 → gap 9.1% ≥ 8%
        self.assertTrue(bs.low_position_ok(5.0, 11.0, 10.0)["ok"])

    def test_both_fail(self):
        r = bs.low_position_ok(13.0, 10.8, 10.0)
        self.assertFalse(r["ok"])
        self.assertIn("距20日高点", r["why"])

    def test_unknown(self):
        self.assertIsNone(bs.low_position_ok(None, None, 10.0)["ok"])


class TestFill(unittest.TestCase):

    def test_broken_always_tradable(self):
        self.assertTrue(bs.touch_fill(False, 0.1)["tradable"])

    def test_sealed_needs_turnover_theta(self):
        self.assertTrue(bs.touch_fill(True, 0.5)["tradable"])
        self.assertFalse(bs.touch_fill(True, 0.1)["tradable"])
        self.assertIsNone(bs.touch_fill(True, None)["tradable"])


class TestTemperature(unittest.TestCase):

    def test_bands(self):
        self.assertEqual(bs.temperature_band(85)["band"], "hot")
        self.assertEqual(bs.temperature_band(80)["band"], "hot")
        self.assertEqual(bs.temperature_band(60)["band"], "warm")
        self.assertEqual(bs.temperature_band(59)["band"], "cold")
        self.assertEqual(bs.temperature_band(41)["band"], "cold")
        self.assertEqual(bs.temperature_band(None)["band"], "unknown")


class TestWindow(unittest.TestCase):

    def test_inside_windows(self):
        from datetime import datetime
        self.assertTrue(bs.in_scan_window(datetime(2026, 11, 19, 10, 0))["inside"])
        self.assertTrue(bs.in_scan_window(datetime(2026, 11, 19, 14, 0))["inside"])
        self.assertFalse(bs.in_scan_window(datetime(2026, 11, 19, 12, 0))["inside"])
        self.assertFalse(bs.in_scan_window(datetime(2026, 11, 19, 14, 40))["inside"])

    def test_weekend_closed(self):
        from datetime import datetime
        self.assertFalse(bs.in_scan_window(datetime(2026, 11, 21, 10, 0))["inside"])  # 周六


class TestMinuteParse(unittest.TestCase):
    """腾讯分时是「累计量/累计额」，必须差分成每分钟。"""

    def test_parse_and_diff(self):
        node = {"data": {"data": [
            "0930 3.62 8407 3043334.00",
            "0931 3.66 33062 12018224.00",
            "0932 3.64 44643 16239471.00",
        ]}}
        bars = bs.parse_minute_bars(node)
        self.assertEqual(len(bars), 3)
        self.assertAlmostEqual(bars[0]["vol"], 8407)
        self.assertAlmostEqual(bars[1]["vol"], 33062 - 8407)
        self.assertAlmostEqual(bars[2]["amount"], 16239471 - 12018224)
        self.assertEqual(bars[1]["hhmm"], "0931")

    def test_garbage_ignored(self):
        self.assertEqual(bs.parse_minute_bars({"data": {"data": ["bad"]}}), [])
        self.assertEqual(bs.parse_minute_bars({}), [])


class TestAnalyseTouch(unittest.TestCase):
    """触板/炸板/回封/量比样本不足（一字板）的处理。"""

    def _bars(self, seq):
        return [{"hhmm": h, "price": p, "vol": v, "amount": a,
                 "cum_vol": 0.0, "cum_amount": a} for h, p, v, a in seq]

    def test_sealed_first_touch_and_vol_ratio_none_when_too_early(self):
        bars = self._bars([
            ("0930", 10.0, 5000, 5e6), ("0931", 10.0, 4000, 9e6),
            ("0932", 11.0, 8000, 1.7e7), ("0933", 11.0, 100, 1.71e7),
        ])
        info = bs.analyse_touch(bars, 11.0)
        self.assertEqual(info["first_touch"], "09:32")
        self.assertIsNone(info["vol_ratio"])          # 前序仅 2 根 < 10 根 → 不猜
        self.assertIn("触板过早", info["note"])
        self.assertFalse(info["broke"])

    def test_one_word_board_no_vol_ratio(self):
        bars = self._bars([("0930", 11.0, 500000, 5.5e7), ("0931", 11.0, 0, 5.5e7)])
        info = bs.analyse_touch(bars, 11.0)
        self.assertEqual(info["first_touch"], "09:30")
        self.assertIsNone(info["vol_ratio"])
        self.assertIn("开盘即触板", info["note"])

    def test_vol_ratio_computed_with_enough_bars(self):
        seq = [(f"09{m:02d}", 10.0, 1000, 1e6 * (m + 1)) for m in range(30, 50)]
        seq.append(("0950", 11.0, 2000, 2.5e7))
        info = bs.analyse_touch(self._bars(seq), 11.0)
        self.assertEqual(info["first_touch"], "09:50")
        self.assertAlmostEqual(info["vol_ratio"], 2.0)

    def test_broke_and_refill(self):
        seq = [("1000", 11.0, 1000, 1e6), ("1001", 10.8, 500, 1.5e6),
               ("1002", 10.9, 400, 1.9e6), ("1003", 11.0, 300, 2.2e6)]
        info = bs.analyse_touch(self._bars(seq), 11.0)
        self.assertTrue(info["broke"])
        self.assertEqual(info["refill_time"], "10:03")
        self.assertGreater(info["max_drop_pct"], 1.0)

    def test_no_touch(self):
        info = bs.analyse_touch(self._bars([("0930", 10.0, 100, 1e6)]), 11.0)
        self.assertIsNone(info["first_touch"])
        self.assertIn("未触及", info["reason"])


class TestHigh20(unittest.TestCase):

    def test_high_from_recent_20(self):
        klines = [["d", "1", "1", str(10 + i), "1", "1"] for i in range(25)]
        self.assertAlmostEqual(bs.high20_from_klines(klines), 34.0)   # 只取最后 20 根

    def test_empty(self):
        self.assertIsNone(bs.high20_from_klines([]))


class TestSinaNormalise(unittest.TestCase):
    """新浪行情中心行 → 统一行（东财被封时的备份源）。"""

    def test_maps_fields_and_units(self):
        row = {"code": "688691", "symbol": "sh688691", "name": "灿芯股份",
               "trade": "63.770", "high": "63.770", "settlement": "53.140",
               "changepercent": 20.004, "turnoverratio": 23.94386, "nmc": 465297.87}
        norm = bs._norm_sina(row)
        self.assertEqual(norm["code"], "688691")
        self.assertEqual(norm["name"], "灿芯股份")
        self.assertAlmostEqual(norm["price"], 63.77)
        self.assertAlmostEqual(norm["prev_close"], 53.14)
        self.assertAlmostEqual(norm["high"], 63.77)
        # nmc 是万元 → 亿元
        self.assertAlmostEqual(norm["float_cap_yi"], 46.53, places=2)

    def test_rejects_bad_numeric(self):
        self.assertIsNone(bs._norm_sina({"code": "1", "settlement": "x", "high": "1", "trade": "1"}))
        self.assertIsNone(bs._norm_sina({"code": "1", "settlement": "0", "high": "1", "trade": "1"}))

    def test_limit_price_from_sina_row_matches(self):
        """用新浪的昨收算出的涨停价，应与东财口径一致（灿芯 53.14×1.2=63.77）。"""
        norm = bs._norm_sina({"code": "688691", "name": "灿芯股份", "trade": "63.77",
                              "high": "63.77", "settlement": "53.14", "nmc": 465297.87})
        self.assertEqual(bs.limit_price(norm["prev_close"], norm["code"], norm["name"]), 63.77)


class TestTierAndRank(unittest.TestCase):

    def test_build_tier_priority(self):
        cap_main = bs.cap_tier(40)
        cap_sub = bs.cap_tier(90)
        self.assertEqual(bs.build_tier(cap_main, bs.time_tier("13:10"), "A")["tier"], "prime")
        self.assertEqual(bs.build_tier(cap_main, bs.time_tier("09:40"), "A")["tier"], "steady")
        self.assertEqual(bs.build_tier(cap_sub, bs.time_tier("10:40"), "A")["tier"], "sub")
        self.assertEqual(bs.build_tier(cap_main, bs.time_tier("09:40"), "B")["tier"], "B")

    def test_rank_prefers_prime_then_sealed(self):
        rows = [
            {"code": "a", "tier": {"priority": 4}, "sealed": True, "first_touch": "09:31", "pct": 10},
            {"code": "b", "tier": {"priority": 1}, "sealed": True, "first_touch": "13:10", "pct": 10},
            {"code": "c", "tier": {"priority": 2}, "sealed": False, "first_touch": "09:32", "pct": 9.5},
            {"code": "d", "tier": {"priority": 2}, "sealed": True, "first_touch": "09:29", "pct": 10},
        ]
        got = [r["code"] for r in bs.rank_rows(rows, 10)]
        self.assertEqual(got[0], "b")            # 精选档最优先
        self.assertEqual(got[1], "d")            # 稳健档里封住且更早
        self.assertEqual(got[2], "c")
        self.assertEqual(got[3], "a")


if __name__ == "__main__":
    unittest.main()
