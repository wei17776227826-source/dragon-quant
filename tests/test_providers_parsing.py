"""
tests for provider pure functions:
  xueqiu:     _symbol, _parse_kline
  tencent:    _gtimg_codes, _parse_gtimg_quote
  eastmoney:  _secid, _parse_kline_items, _parse_quote, _parse_jsonp
"""
import time
import unittest
from dragon_quant.providers.xueqiu import _symbol, _parse_kline
from dragon_quant.providers.tencent import _gtimg_codes, _parse_gtimg_quote
from dragon_quant.providers.eastmoney import (
    _secid, _parse_kline_items, _parse_quote, _parse_jsonp,
)


class TestXueqiuSymbol(unittest.TestCase):

    def test_shanghai(self):
        self.assertEqual(_symbol("600519"), "SH600519")

    def test_shenzhen(self):
        self.assertEqual(_symbol("000001"), "SZ000001")

    def test_small_board(self):
        self.assertEqual(_symbol("002031"), "SZ002031")

    def test_star_board(self):
        self.assertEqual(_symbol("688981"), "SH688981")


class TestXueqiuParseKline(unittest.TestCase):

    def test_valid(self):
        items = [[1700000000000, 1000000, 10.0, 11.0, 9.5, 10.5, 0.5, 5.0, 3.2, 10000000]]
        result = _parse_kline(items)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].timestamp, 1700000000000)
        self.assertEqual(result[0].pct, 5.0)
        self.assertEqual(result[0].turnover, 3.2)

    def test_invalid_skipped(self):
        items = [[1700000000000, 1000000, 10.0, "bad", 9.5, 10.5, 0.5, 5.0, 3.2, 10000000]]
        result = _parse_kline(items)
        self.assertEqual(len(result), 0)

    def test_short_item_skipped(self):
        items = [[1700000000000, 1000000, 10.0]]  # 只有3个元素
        result = _parse_kline(items)
        self.assertEqual(len(result), 0)

    def test_multiple_items(self):
        items = [
            [1700000000000, 1e6, 10, 11, 9, 10.5, 0.5, 5.0, 3, 1e7],
            [1700100000000, 2e6, 11, 12, 10, 11.5, 0.5, 4.5, 4, 2e7],
        ]
        result = _parse_kline(items)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].timestamp, 1700000000000)
        self.assertEqual(result[1].timestamp, 1700100000000)


class TestGtimgCodes(unittest.TestCase):

    def test_shanghai(self):
        self.assertEqual(_gtimg_codes(["600519"]), "sh600519")

    def test_shenzhen(self):
        self.assertEqual(_gtimg_codes(["000001"]), "sz000001")

    def test_mixed(self):
        result = _gtimg_codes(["600519", "000001", "002031"])
        self.assertEqual(result, "sh600519,sz000001,sz002031")

    def test_star_board(self):
        result = _gtimg_codes(["688981"])
        self.assertEqual(result, "sh688981")

    def test_prefixed_index(self):
        result = _gtimg_codes(["sh000001", "sz399006"])
        self.assertEqual(result, "sh000001,sz399006")


class TestParseGtimgQuote(unittest.TestCase):

    def test_valid_line(self):
        fields = ["0"] * 52
        fields[1] = "茅台"
        fields[2] = "600519"
        fields[3] = "1800.0"
        fields[4] = "1790.0"
        fields[5] = "1795.0"
        fields[31] = "10.5"
        fields[32] = "0.56"
        fields[33] = "1810.0"
        fields[34] = "1785.0"
        fields[36] = "1000000"
        fields[37] = "1800000000"
        fields[38] = "0.5"
        fields[39] = "35.5"
        fields[43] = "1.4"
        fields[44] = "20.0"
        fields[45] = "22.0"
        fields[47] = "1970.0"
        fields[48] = "1610.0"
        fields[49] = "0.8"
        fields[51] = "1798.0"
        line = "~".join(fields)
        q = _parse_gtimg_quote(line)
        self.assertIsNotNone(q)
        self.assertEqual(q.code, "600519")
        self.assertEqual(q.price, 1800.0)

    def test_short_line(self):
        q = _parse_gtimg_quote("~0~")
        self.assertIsNone(q)

    def test_bad_float(self):
        fields = ["0"] * 52
        fields[3] = "bad"
        line = "~".join(fields)
        q = _parse_gtimg_quote(line)
        self.assertIsNone(q)


class TestEastMoneySecid(unittest.TestCase):

    def test_shanghai(self):
        self.assertEqual(_secid("600519"), "1.600519")

    def test_star(self):
        self.assertEqual(_secid("688981"), "1.688981")

    def test_shenzhen(self):
        self.assertEqual(_secid("000001"), "0.000001")

    def test_chinext(self):
        self.assertEqual(_secid("300750"), "0.300750")

    def test_bse(self):
        self.assertEqual(_secid("830799"), "0.830799")
        self.assertEqual(_secid("920001"), "0.920001")


class TestEastMoneyParseKline(unittest.TestCase):

    def test_daily_bar(self):
        items = ["2026-08-20,10.0,10.5,11.0,9.5,1000,1000000,5.0,5.0,0.5,2.1"]
        result = _parse_kline_items(items)
        self.assertEqual(len(result), 1)
        expected_ts = int(time.mktime(time.strptime("2026-08-20", "%Y-%m-%d"))) * 1000
        self.assertEqual(result[0].timestamp, expected_ts)
        self.assertEqual(result[0].open, 10.0)
        self.assertEqual(result[0].close, 10.5)
        self.assertEqual(result[0].pct, 5.0)
        self.assertEqual(result[0].volume, 1000.0)

    def test_minute_bar_and_volume_mult(self):
        items = ["2026-08-20 09:35,10.0,10.5,11.0,9.5,1000,1000000,5.0,5.0,0.5,2.1"]
        result = _parse_kline_items(items, volume_mult=100.0)
        self.assertEqual(len(result), 1)
        expected_ts = int(time.mktime(time.strptime("2026-08-20 09:35", "%Y-%m-%d %H:%M"))) * 1000
        self.assertEqual(result[0].timestamp, expected_ts)
        self.assertEqual(result[0].volume, 100000.0)

    def test_short_line_skipped(self):
        self.assertEqual(_parse_kline_items(["2026-08-20,10.0"]), [])


class TestEastMoneyParseQuote(unittest.TestCase):

    def test_valid(self):
        q = _parse_quote({
            "f57": "600519", "f58": "贵州茅台",
            "f43": 1800.0, "f60": 1790.0, "f46": 1795.0,
            "f44": 1810.0, "f45": 1785.0,
            "f170": 0.56, "f169": 10.0,
            "f168": 0.5, "f171": 1.4,
            "f47": 10000, "f48": 1800000000,
            "f116": 2e12, "f117": 2e12,
            "f50": 1.2, "f167": 20.0,
            "f51": 1970.0, "f52": 1610.0,
        }, "600519")
        self.assertIsNotNone(q)
        self.assertEqual(q.code, "600519")
        self.assertEqual(q.name, "贵州茅台")
        self.assertEqual(q.price, 1800.0)
        self.assertAlmostEqual(q.avg_price, 1800.0)

    def test_empty(self):
        self.assertIsNone(_parse_quote({}, "600519"))
        self.assertIsNone(_parse_quote(None, "600519"))


class TestEastMoneyParseJsonp(unittest.TestCase):

    def test_jsonp(self):
        data = _parse_jsonp('jQuery_dq({"rc":0,"data":{"f57":"600519"}});')
        self.assertEqual(data["rc"], 0)
        self.assertEqual(data["data"]["f57"], "600519")

    def test_bare_json(self):
        data = _parse_jsonp('{"rc":0,"data":{}}')
        self.assertEqual(data["rc"], 0)

    def test_invalid(self):
        self.assertIsNone(_parse_jsonp("not json"))


if __name__ == "__main__":
    unittest.main()
