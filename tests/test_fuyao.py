"""扶摇混合接入单测：解析/推导/覆盖/未配置不发请求（不碰网络）。"""
import os
import unittest
from unittest import mock

from dragon_quant.models.types import Quote
from dragon_quant.providers import fuyao

SAMPLE = {
    "code": 0, "message": "success",
    "data": {"timestamp": 1784275991000, "total": 1, "item": [{
        "thscode": "600519.SH", "ticker": "600519", "volume": 3098875,
        "turnover": 3937375200, "last_price": 1277.8, "price_change": 21.8,
        "price_change_ratio_pct": 1.735669, "open_price": 1252.08,
        "high_price": 1282, "low_price": 1250.21, "prev_price": 1256,
    }]},
}


class TestFuyao(unittest.TestCase):
    def test_thscode(self):
        self.assertEqual(fuyao.thscode("603486"), "603486.SH")
        self.assertEqual(fuyao.thscode("002212"), "002212.SZ")
        self.assertEqual(fuyao.thscode("sz002212"), "002212.SZ")

    def test_parse_snapshot_derives_fields(self):
        r = fuyao.parse_snapshot(SAMPLE)["600519"]
        self.assertEqual(r["price"], 1277.8)
        self.assertEqual(r["volume"], 30988.75)          # 股 -> 手
        self.assertAlmostEqual(r["avg_price"], 3937375200 / 3098875)
        self.assertAlmostEqual(r["amplitude"], (1282 - 1250.21) / 1256 * 100)

    def test_parse_snapshot_error_code_raises(self):
        with self.assertRaises(RuntimeError):
            fuyao.parse_snapshot({"code": 4001, "message": "rate_limited"})

    def test_overlay_keeps_tencent_only_fields(self):
        q = Quote(code="600519", name="贵州茅台", price=1, prev_close=1, open_px=1,
                  high=1, low=1, pct=0, chg=0, turnover_rate=0.5, amplitude=0,
                  volume=1, amount=1, market_cap=9e11, float_market_cap=9e11,
                  volume_ratio=1.3, pe=25.0, limit_up=1381.6, limit_down=1130.4,
                  avg_price=1, bid1_price=1277.8, bid1_volume=1234.0)
        fuyao.overlay_quote(q, fuyao.parse_snapshot(SAMPLE)["600519"])
        self.assertEqual(q.price, 1277.8)                # 价格层被扶摇覆盖
        self.assertEqual(q.name, "贵州茅台")              # 腾讯独有字段保留
        self.assertEqual(q.volume_ratio, 1.3)
        self.assertEqual(q.bid1_volume, 1234.0)          # 封单量保留

    def test_unconfigured_overlay_is_noop(self):
        q = Quote(code="600519", name="贵州茅台", price=1, prev_close=1, open_px=1,
                  high=1, low=1, pct=0, chg=0, turnover_rate=0, amplitude=0,
                  volume=1, amount=1, market_cap=0, float_market_cap=0,
                  volume_ratio=0, pe=0, limit_up=0, limit_down=0, avg_price=1)
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(fuyao, "_env_file_key", return_value=""):
            self.assertFalse(fuyao.configured())
            self.assertEqual(fuyao.overlay_quotes([q]), [q])
            with self.assertRaises(RuntimeError):
                fuyao.fetch_snapshot(["600519"])


if __name__ == "__main__":
    unittest.main()
