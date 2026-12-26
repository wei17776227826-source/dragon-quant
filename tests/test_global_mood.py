"""外围情绪（`dragon_quant.global_mood`）单测。"""
import unittest

from dragon_quant import global_mood as gm


class TestBand(unittest.TestCase):

    def test_bands(self):
        self.assertEqual(gm.band_of(1.5)["band"], "hot")
        self.assertEqual(gm.band_of(1.0)["band"], "hot")
        self.assertEqual(gm.band_of(0.5)["band"], "warm")
        self.assertEqual(gm.band_of(0.3)["band"], "warm")
        self.assertEqual(gm.band_of(0.0)["band"], "neutral")
        self.assertEqual(gm.band_of(-0.29)["band"], "neutral")
        self.assertEqual(gm.band_of(-0.5)["band"], "cool")
        self.assertEqual(gm.band_of(-1.0)["band"], "cool")
        self.assertEqual(gm.band_of(-1.01)["band"], "ice")

    def test_unknown(self):
        self.assertEqual(gm.band_of(None)["band"], "unknown")


class TestComposite(unittest.TestCase):
    """缺失指数必须剔除并归一化权重，绝不补 0。"""

    def _rows(self):
        return [
            {"key": "usIXIC", "pct": 2.0, "weight": 0.30},
            {"key": "usDJI", "pct": 1.0, "weight": 0.15},
            {"key": "b_NKY", "pct": -1.0, "weight": 0.15},
            {"key": "hkHSI", "pct": None, "weight": 0.15},   # 缺数据
        ]

    def test_weighted_average_renormalised(self):
        out = gm.composite(self._rows())
        # 只用有效三项：0.30+0.15+0.15 = 0.6
        expected = (2.0 * 0.30 + 1.0 * 0.15 + (-1.0) * 0.15) / 0.6
        self.assertAlmostEqual(out["weighted_pct"], round(expected, 3), places=3)
        self.assertAlmostEqual(out["coverage"], 0.6, places=3)
        self.assertEqual(out["total"], 3)

    def test_missing_index_not_treated_as_zero(self):
        """若把缺失项当 0，加权会明显变小；这里验证没有当 0。"""
        out = gm.composite(self._rows())
        naive = (2.0 * 0.30 + 1.0 * 0.15 + (-1.0) * 0.15) / 0.75
        self.assertGreater(out["weighted_pct"], naive)

    def test_up_count(self):
        out = gm.composite(self._rows())
        self.assertEqual(out["up_count"], 2)

    def test_all_missing(self):
        out = gm.composite([{"key": "x", "pct": None, "weight": 0.5}])
        self.assertIsNone(out["weighted_pct"])
        self.assertEqual(out["total"], 0)


class TestParsers(unittest.TestCase):

    def test_parse_tencent(self):
        line = ('v_usIXIC="100~纳斯达克~IXIC~24129.50~24000.00~24150.00~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~'
                '2026-11-27 14:15:59~543.70~2.31~0~0"')
        out = gm.parse_tencent_line(line)
        self.assertIsNotNone(out)
        self.assertEqual(out["key"], "usIXIC")
        self.assertEqual(out["name"], "纳斯达克")
        self.assertAlmostEqual(out["price"], 24129.50)
        self.assertAlmostEqual(out["pct"], 2.31)
        self.assertEqual(out["data_time"], "2026-11-27 14:15:59")

    def test_parse_tencent_garbage(self):
        self.assertIsNone(gm.parse_tencent_line("v_usIXIC=\"1~2~3\""))

    def test_parse_sina(self):
        line = ('var hq_str_b_KOSPI="韩国KOSPI指数,5221.1700,305.49,6.21,2:27 AM,14:27:00,'
                '2026-11-30,14:32:40,5012.8700,4915.6800,5221.1700,5012.8700,0";')
        out = gm.parse_sina_line(line)
        self.assertIsNotNone(out)
        self.assertEqual(out["key"], "b_KOSPI")
        self.assertEqual(out["name"], "韩国KOSPI指数")
        self.assertAlmostEqual(out["pct"], 6.21)
        self.assertIn("2026-11-30", out["data_time"])

    def test_parse_sina_empty(self):
        self.assertIsNone(gm.parse_sina_line('var hq_str_int_kospi="";'))


class TestMerge(unittest.TestCase):

    def test_order_and_flags(self):
        parsed = {"usIXIC": {"key": "usIXIC", "name": "纳斯达克", "price": 100.0,
                             "pct": 1.2, "chg": 1.0, "data_time": "t"}}
        rows = gm.merge(list(gm.INDICES), parsed)
        self.assertEqual([r["key"] for r in rows], [m["key"] for m in gm.INDICES])
        us = next(r for r in rows if r["key"] == "usIXIC")
        jp = next(r for r in rows if r["key"] == "b_NKY")
        self.assertTrue(us["ok"])
        self.assertFalse(jp["ok"])          # 没数据 → ok=False，pct=None
        self.assertIsNone(jp["pct"])


class TestWeights(unittest.TestCase):

    def test_weights_sum_to_one(self):
        self.assertAlmostEqual(sum(m["weight"] for m in gm.INDICES), 1.0, places=6)

    def test_sources_valid(self):
        for m in gm.INDICES:
            self.assertIn(m["source"], ("tencent", "sina"))


class TestAdvice(unittest.TestCase):

    def test_all_bands_have_advice(self):
        for band in ("hot", "warm", "neutral", "cool", "ice", "unknown"):
            self.assertTrue(gm._advice(band))

    def test_ice_is_defensive(self):
        self.assertIn("防守", gm._advice("ice"))


if __name__ == "__main__":
    unittest.main()
