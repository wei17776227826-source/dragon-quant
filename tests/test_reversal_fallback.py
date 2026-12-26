"""补测：强势池三级回落 + 盘中剔除未完成 bar。"""
import unittest
from datetime import datetime
from unittest.mock import patch

from dragon_quant import reversal_scan as rs


class TestRowsFromZt(unittest.TestCase):
    """涨停池 → clist 同构行的转换。"""

    def test_maps_quotes(self):
        pool = [{"code": "601091", "name": "沈鼓集团", "sector": "专用设备"},
                {"code": "002086", "name": "东方海洋"}]
        quotes = {"601091": {"name": "沈鼓集团", "pct": 6.87, "float_cap": 1.5e10}}
        rows = rs.rows_from_zt(pool, quotes)
        self.assertEqual(len(rows), 2)
        a = rows[0]
        self.assertEqual(a["f12"], "601091")
        self.assertAlmostEqual(a["f3"], 6.87)
        self.assertAlmostEqual(a["f21"], 1.5e10)
        self.assertIsNone(a["f24"])          # 60日涨幅留空，由日K算
        # 没行情的票也保留（代码/名称仍在），只是 pct/市值空
        b = rows[1]
        self.assertEqual(b["f12"], "002086")
        self.assertIsNone(b["f3"])

    def test_skips_empty_code(self):
        self.assertEqual(rs.rows_from_zt([{"name": "无代码"}], {}), [])


class TestRowsFromSina(unittest.TestCase):

    def test_maps_and_converts_cap(self):
        sina = [{"code": "688489", "name": "三态", "pct": 18.657, "float_cap_yi": 12.5}]
        rows = rs.rows_from_sina(sina)
        self.assertEqual(rows[0]["f12"], "688489")
        self.assertAlmostEqual(rows[0]["f21"], 12.5e8)    # 亿元 → 元
        self.assertIsNone(rows[0]["f24"])

    def test_drops_missing_code(self):
        self.assertEqual(rs.rows_from_sina([{"name": "x", "pct": 1.0}]), [])


class TestDropPartialBar(unittest.TestCase):
    """盘中必须剔除当日未完成 bar，否则回撤/量比每秒跳变。"""

    def _bars(self, dates):
        return [{"date": d, "open": 1.0, "close": 1.0, "high": 1.0, "low": 1.0, "vol": 1.0}
                for d in dates]

    def test_drops_today_before_close(self):
        now = datetime(2026, 12, 1, 9, 30)
        bars = self._bars(["2026-11-27", "2026-11-30", "2026-12-01"])
        out = rs.drop_partial_bar(bars, now)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[-1]["date"], "2026-11-30")

    def test_keeps_today_after_close(self):
        now = datetime(2026, 12, 1, 15, 5)
        bars = self._bars(["2026-11-28", "2026-12-01"])
        out = rs.drop_partial_bar(bars, now)
        self.assertEqual(len(out), 2)

    def test_keeps_when_last_bar_is_previous_day(self):
        now = datetime(2026, 12, 1, 9, 30)
        bars = self._bars(["2026-11-27", "2026-11-30"])
        out = rs.drop_partial_bar(bars, now)
        self.assertEqual(len(out), 2)

    def test_empty(self):
        self.assertEqual(rs.drop_partial_bar([], datetime(2026, 12, 1, 9, 30)), [])


class TestDailyBarsFallback(unittest.TestCase):

    def test_tencent_first(self):
        bars = [{"date": "2026-12-15", "close": 10.0}]
        with patch.object(rs, "_klines_from_tencent", return_value=bars), \
                patch.object(rs, "_klines_from_sina") as sina, \
                patch.object(rs, "_klines_from_xueqiu") as xueqiu, \
                patch.object(rs, "_klines_from_em") as eastmoney:
            self.assertEqual(rs.fetch_daily_bars("002708", 80), bars)
            sina.assert_not_called()
            xueqiu.assert_not_called()
            eastmoney.assert_not_called()

    def test_tencent_failure_falls_back_to_sina_before_xueqiu(self):
        bars = [{"date": "2026-12-15", "close": 10.0}]
        with patch.object(rs, "_klines_from_tencent",
                          side_effect=RuntimeError("501")), \
                patch.object(rs, "_klines_from_sina", return_value=bars), \
                patch.object(rs, "_klines_from_xueqiu") as xueqiu, \
                patch.object(rs, "_klines_from_em") as eastmoney:
            self.assertEqual(rs.fetch_daily_bars("002708", 80), bars)
            xueqiu.assert_not_called()
            eastmoney.assert_not_called()


class TestThsLimitPool(unittest.TestCase):

    def test_parse_rows(self):
        raw = {"status_code": 0, "data": {"info": [{
            "code": "002708", "name": "光洋股份", "change_rate": 9.99,
            "latest": 30.0, "reason_type": "机器人+汽车零部件",
            "high_days_value": 2, "first_limit_up_time": "1797212372",
        }]}}
        rows = rs._parse_ths_limit_pool(raw)
        self.assertEqual(rows[0]["code"], "002708")
        self.assertEqual(rows[0]["concept"], "机器人+汽车零部件")
        self.assertEqual(rows[0]["board_count"], 2)


class TestFetchPoolFallback(unittest.TestCase):
    """默认先走同花顺/新浪，避免每次先撞东财风控。"""

    def test_ths_primary_no_note(self):
        row = {"f12": "002708", "f14": "光洋股份"}
        with patch.object(rs, "fetch_pool_ths", return_value=[row]), \
                patch.object(rs, "fetch_pool_sina") as sina, \
                patch.object(rs, "_clist_rank") as eastmoney:
            rows, source, note = rs.fetch_pool()
            self.assertEqual(rows, [row])
            self.assertIn("同花顺", source)
            self.assertIsNone(note)
            sina.assert_not_called()
            eastmoney.assert_not_called()

    def test_falls_back_to_sina(self):
        row = {"f12": "688489", "f14": "三态"}
        with patch.object(rs, "fetch_pool_ths",
                          side_effect=RuntimeError("x")), \
                patch.object(rs, "fetch_pool_sina", return_value=[row]), \
                patch.object(rs, "_clist_rank") as eastmoney:
            rows, source, note = rs.fetch_pool()
            self.assertEqual(rows[0]["f12"], "688489")
            self.assertIn("新浪", source)
            self.assertIn("同花顺", note)
            eastmoney.assert_not_called()

    def test_falls_back_to_eastmoney_rank_last(self):
        row = {"f12": "601091", "f14": "沈鼓集团"}
        with patch.object(rs, "fetch_pool_ths",
                          side_effect=RuntimeError("x")), \
                patch.object(rs, "fetch_pool_sina",
                             side_effect=RuntimeError("x")), \
                patch.object(rs, "_clist_rank", return_value=[row]), \
                patch.object(rs, "fetch_pool_zt") as em_zt:
            rows, source, note = rs.fetch_pool()
            self.assertEqual(rows[0]["f12"], "601091")
            self.assertIn("60日涨幅榜", source)
            self.assertIn("已回退", note)
            em_zt.assert_not_called()

    def test_all_fail_raises_with_reason(self):
        with patch.object(rs, "fetch_pool_ths",
                          side_effect=RuntimeError("x")), \
                patch.object(rs, "fetch_pool_sina",
                             side_effect=RuntimeError("x")), \
                patch.object(rs, "_clist_rank",
                             side_effect=RuntimeError("x")), \
                patch.object(rs, "fetch_pool_zt",
                             side_effect=RuntimeError("x")):
            with self.assertRaises(RuntimeError) as ctx:
                rs.fetch_pool()
            self.assertIn("全部不可用", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
