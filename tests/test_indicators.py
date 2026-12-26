"""市场指标模块（`dragon_quant.indicators`）的单测。

只测纯函数与聚合逻辑：不发真实网络请求（取数函数用 monkeypatch 替换）。
"""
import unittest
from unittest.mock import patch

from dragon_quant import indicators as ind


def _gtimg_line(code="000001", name="上证指数", price="3634.35", prev="3655.83",
                ts="20261113161427", chg="-21.48", pct="-0.59",
                high="3669.44", low="3623.84", vol="472293657", amount_wan="77061417") -> str:
    """拼一条 88 字段的腾讯指数行情（下标与真实返回一致）。"""
    f = [""] * 88
    f[0], f[1], f[2], f[3], f[4], f[5] = "1", name, code, price, prev, "3658.72"
    f[30], f[31], f[32], f[33], f[34] = ts, chg, pct, high, low
    f[36], f[37] = vol, amount_wan
    return "~".join(f)


class TestParseIndex(unittest.TestCase):

    def test_parse_index_ts(self):
        self.assertEqual(ind.parse_index_ts("20261113161427"), "2026-11-13 16:14:27")
        self.assertEqual(ind.parse_index_ts("2026-09-14 09:30:00"), "2026-09-14 09:30:00")
        self.assertEqual(ind.parse_index_ts(""), "")

    def test_parse_index_line(self):
        item = ind.parse_index_line(_gtimg_line())
        self.assertEqual(item["code"], "000001")
        self.assertEqual(item["name"], "上证指数")
        self.assertEqual(item["price"], 3634.35)
        self.assertEqual(item["pct"], -0.59)
        self.assertEqual(item["data_time"], "2026-11-13 16:14:27")
        # 腾讯给的是「万元」，要换算成「亿元」
        self.assertAlmostEqual(item["amount_yi"], 7706.1, places=1)

    def test_parse_index_line_rejects_bad_input(self):
        self.assertIsNone(ind.parse_index_line("太短~的~行"))
        self.assertIsNone(ind.parse_index_line(_gtimg_line(price="0")))

    def test_parse_gtimg_payload_multiple(self):
        text = (f'v_sh000001="{_gtimg_line()}";\n'
                f'v_sz399001="{_gtimg_line(code="399001", name="深证成指", price="10968.79")}";\n')
        items = ind.parse_gtimg_payload(text)
        self.assertEqual([i["name"] for i in items], ["上证指数", "深证成指"])


class TestParseVix(unittest.TestCase):

    def test_parse_real_sina_line(self):
        raw = ('var hq_str_znb_VIX="VIX恐慌指数,19.2900,0.60,3.21,,,2026-11-14,05:15:01,'
               '18.7800,18.6900,20.9200,17.6400,0";\n')
        item = ind.parse_vix_line(raw)
        self.assertEqual(item["value"], 19.29)
        self.assertEqual(item["chg"], 0.6)
        self.assertEqual(item["pct"], 3.21)
        self.assertEqual(item["data_time"], "2026-11-14 05:15:01")

    def test_parse_vix_empty(self):
        self.assertIsNone(ind.parse_vix_line('var hq_str_znb_VIX="";'))
        self.assertIsNone(ind.parse_vix_line("完全无关"))


class TestLimitPool(unittest.TestCase):

    def test_summarize(self):
        rows = [
            {"code": "a", "board_count": 4, "first_seal": "092500"},
            {"code": "b", "board_count": 2, "first_seal": "101000"},
            {"code": "c", "board_count": 1, "first_seal": "134500"},
            {"code": "d", "board_count": 1, "first_seal": "093000"},
        ]
        s = ind.summarize_limit_pool(rows)
        self.assertEqual(s["count"], 4)
        self.assertEqual(s["multi_board"], 2)      # 4 板 + 2 板
        self.assertEqual(s["max_board"], 4)
        self.assertEqual(s["earliest_seal"], "09:25")

    def test_summarize_empty(self):
        s = ind.summarize_limit_pool([])
        self.assertEqual(s, {"count": 0, "multi_board": 0, "max_board": 0,
                             "earliest_seal": ""})
        self.assertEqual(ind.summarize_limit_pool(None)["count"], 0)


class TestMath(unittest.TestCase):

    def test_ad_ratio(self):
        self.assertEqual(ind.ad_ratio(100, 50), 2.0)
        self.assertIsNone(ind.ad_ratio(100, 0))    # 别造无穷大

    def test_trin(self):
        # (100/50) / (200/100) = 2 / 2 = 1.0
        self.assertEqual(ind.trin(100, 50, 200, 100), 1.0)
        self.assertIsNone(ind.trin(100, 0, 200, 100))
        self.assertIsNone(ind.trin(100, 50, 0, 100))

    def test_pcr(self):
        self.assertEqual(ind.pcr(100, 80), 0.8)
        self.assertIsNone(ind.pcr(0, 80))


class TestCollect(unittest.TestCase):
    """聚合：缓存命中、单卡降级、日期透传。"""

    def setUp(self):
        ind.reset_cache()

    def tearDown(self):
        ind.reset_cache()

    def _fake_indices(self):
        return {
            "items": [
                {"code": "000001", "name": "上证指数", "price": 3634.35, "pct": -0.59,
                 "amount_yi": 7706.1, "data_time": "2026-11-13 16:14:27"},
                {"code": "399001", "name": "深证成指", "price": 10968.79, "pct": -2.05,
                 "amount_yi": 8850.5, "data_time": "2026-11-13 16:14:51"},
            ],
            "amount_total_yi": 16556.6,
            "data_time": "2026-11-13 16:14:27",
            "source": ind.SOURCE_TENCENT,
        }

    def test_happy_path_and_cache(self):
        with patch.object(ind, "fetch_indices", return_value=self._fake_indices()) as fi, \
             patch.object(ind, "fetch_vix", return_value={"value": 19.29, "pct": 3.21}) as fv, \
             patch.object(ind, "fetch_limit_pool",
                          return_value={"count": 37, "multi_board": 7, "max_board": 4}) as fl:
            first = ind.collect()
            self.assertTrue(first["indices"]["ok"])
            self.assertFalse(first["cached"])
            self.assertEqual(first["as_of"], "2026-11-13 16:14:27")

            second = ind.collect()          # 60s 内 → 命中缓存
            self.assertTrue(second["cached"])
            self.assertEqual(fi.call_count, 1)
            self.assertEqual(fv.call_count, 1)
            self.assertEqual(fl.call_count, 1)

    def test_limit_pool_gets_trade_date_from_index(self):
        with patch.object(ind, "fetch_indices", return_value=self._fake_indices()), \
             patch.object(ind, "fetch_vix", return_value={"value": 19.29}), \
             patch.object(ind, "fetch_limit_pool", return_value={"count": 1}) as fl:
            ind.collect()
        self.assertEqual(fl.call_args[0][0], "20261113")

    def test_one_card_failure_does_not_break_others(self):
        def boom():
            raise RuntimeError("新浪挂了")

        with patch.object(ind, "fetch_indices", return_value=self._fake_indices()), \
             patch.object(ind, "fetch_vix", side_effect=boom), \
             patch.object(ind, "fetch_limit_pool", return_value={"count": 5}):
            data = ind.collect()
        self.assertTrue(data["indices"]["ok"])
        self.assertTrue(data["limit_up"]["ok"])
        self.assertFalse(data["vix"]["ok"])
        self.assertIn("新浪挂了", data["vix"]["error"])

    def test_force_bypasses_cache(self):
        with patch.object(ind, "fetch_indices", return_value=self._fake_indices()) as fi, \
             patch.object(ind, "fetch_vix", return_value={}), \
             patch.object(ind, "fetch_limit_pool", return_value={}):
            ind.collect()
            ind.collect(force=True)
        self.assertEqual(fi.call_count, 2)

    def test_indices_failure_leaves_as_of_empty(self):
        with patch.object(ind, "fetch_indices", side_effect=RuntimeError("腾讯挂了")), \
             patch.object(ind, "fetch_vix", return_value={}), \
             patch.object(ind, "fetch_limit_pool", return_value={}) as fl:
            data = ind.collect()
        self.assertFalse(data["indices"]["ok"])
        self.assertEqual(data["as_of"], "")
        self.assertIsNone(fl.call_args[0][0])      # 没有日期就不传，交给上游用今天


if __name__ == "__main__":
    unittest.main()
