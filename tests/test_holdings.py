"""持仓与止盈止损判定测试（纯函数 + 临时目录，不碰真实数据）。"""

import json
import tempfile
import unittest
from pathlib import Path

from dragon_quant.holdings import (
    DEFAULT_SL_PCT,
    DEFAULT_TP_PCT,
    ACTION_BREAKEVEN,
    ACTION_HOLD,
    ACTION_PENDING,
    ACTION_STOP_LOSS,
    ACTION_TAKE_PROFIT,
    Holding,
    HoldingStore,
    evaluate_holding,
    suggest_quantity,
)


class TestThresholds(unittest.TestCase):
    def test_pct_based_prices(self):
        h = Holding(code="600000", qty=1000, cost=10.0,
                    take_profit_pct=8.0, stop_loss_pct=4.0)
        self.assertAlmostEqual(h.tp_price, 10.8)
        self.assertAlmostEqual(h.sl_price, 9.6)

    def test_absolute_price_overrides_pct(self):
        h = Holding(code="600000", qty=1000, cost=10.0, take_profit=12.5,
                    stop_loss=9.0, take_profit_pct=8.0, stop_loss_pct=4.0)
        self.assertAlmostEqual(h.tp_price, 12.5)
        self.assertAlmostEqual(h.sl_price, 9.0)

    def test_cost_amount(self):
        h = Holding(code="600000", qty=2000, cost=3.33)
        self.assertAlmostEqual(h.cost_amount, 6660.0)

    def test_default_pcts_applied(self):
        h = Holding(code="600000", qty=100, cost=10.0)
        self.assertAlmostEqual(h.take_profit_pct, DEFAULT_TP_PCT)
        self.assertAlmostEqual(h.stop_loss_pct, DEFAULT_SL_PCT)


class TestEvaluateHolding(unittest.TestCase):
    def _h(self, **kw):
        base = dict(code="002640", name="跨境通", qty=10000, cost=3.80,
                    buy_date="2026-09-10", take_profit_pct=8.0, stop_loss_pct=4.0)
        base.update(kw)
        return Holding(**base)

    def test_take_profit_triggered(self):
        e = evaluate_holding(self._h(), 3.80 * 1.09, today="2026-09-17")
        self.assertEqual(e.action, ACTION_TAKE_PROFIT)
        self.assertTrue(e.executable)
        self.assertGreater(e.pnl_amount, 0)

    def test_take_profit_exact_boundary(self):
        e = evaluate_holding(self._h(), 4.10, today="2026-09-17")
        self.assertEqual(e.action, ACTION_TAKE_PROFIT)

    def test_stop_loss_triggered(self):
        e = evaluate_holding(self._h(), 3.80 * 0.96, today="2026-09-17")
        self.assertEqual(e.action, ACTION_STOP_LOSS)
        self.assertTrue(e.executable)

    def test_hold_between_thresholds(self):
        e = evaluate_holding(self._h(), 3.90, today="2026-09-17")
        self.assertEqual(e.action, ACTION_HOLD)
        self.assertFalse(e.executable)

    def test_t_plus_1_blocks_same_day_exit(self):
        """当天买入触发止盈，也必须标注不可执行（A 股 T+1）。"""
        h = self._h(buy_date="2026-09-17")
        e = evaluate_holding(h, 4.50, today="2026-09-17")
        self.assertEqual(e.action, ACTION_TAKE_PROFIT)
        self.assertFalse(e.executable)
        self.assertTrue(any("T+1" in r for r in e.reasons))

    def test_next_day_is_executable(self):
        h = self._h(buy_date="2026-09-17")
        e = evaluate_holding(h, 4.50, today="2026-09-18")
        self.assertTrue(e.executable)

    def test_breakeven_prompt(self):
        h = self._h(peak_pct=6.5)
        e = evaluate_holding(h, 3.80 * 1.005, today="2026-09-17")
        self.assertEqual(e.action, ACTION_BREAKEVEN)
        self.assertTrue(any("上移止损" in r for r in e.reasons))

    def test_breakeven_not_before_peak(self):
        h = self._h(peak_pct=2.0)
        e = evaluate_holding(h, 3.80 * 1.005, today="2026-09-17")
        self.assertEqual(e.action, ACTION_HOLD)

    def test_missing_price_is_pending(self):
        e = evaluate_holding(self._h(), 0.0, today="2026-09-17")
        self.assertEqual(e.action, ACTION_PENDING)
        self.assertFalse(e.executable)

    def test_peak_tracked_upward(self):
        e = evaluate_holding(self._h(peak_pct=1.0), 3.80 * 1.05, today="2026-09-17")
        self.assertGreaterEqual(e.peak_pct, 5.0)

    def test_hold_days(self):
        e = evaluate_holding(self._h(buy_date="2026-09-10"), 3.85, today="2026-09-17")
        self.assertEqual(e.hold_days, 7)


class TestSuggestQuantity(unittest.TestCase):
    def test_respects_position_cap(self):
        q = suggest_quantity(3.85, 300_000, 20)
        self.assertEqual(q % 100, 0)
        self.assertLessEqual(q * 3.85, 300_000 * 0.20 + 1)

    def test_expensive_stock_floor(self):
        # 资金不够一手时返回 0
        self.assertEqual(suggest_quantity(88.0, 5_000, 20), 0)

    def test_zero_inputs(self):
        self.assertEqual(suggest_quantity(0, 300_000, 20), 0)
        self.assertEqual(suggest_quantity(10.0, 0, 20), 0)

    def test_rounds_down_to_lot(self):
        q = suggest_quantity(10.0, 100_000, 20)
        self.assertEqual(q, 2000)   # 20000 / 10 = 2000 股


class TestHoldingStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "holdings.json"
        self.store = HoldingStore(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_and_persist(self):
        h = self.store.add(code="002640", name="跨境通", qty=10000, cost=3.80)
        self.assertTrue(self.path.is_file())
        blob = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(len(blob["holdings"]), 1)
        again = HoldingStore(self.path)
        self.assertEqual(len(again.list()), 1)
        self.assertEqual(again.list()[0].id, h.id)

    def test_add_rejects_bad_qty(self):
        with self.assertRaises(ValueError):
            self.store.add(code="002640", qty=150, cost=3.8)

    def test_add_rejects_bad_cost(self):
        with self.assertRaises(ValueError):
            self.store.add(code="002640", qty=100, cost=0)

    def test_add_rejects_empty_code(self):
        with self.assertRaises(ValueError):
            self.store.add(code="  ", qty=100, cost=3.8)

    def test_update_and_remove(self):
        h = self.store.add(code="002640", qty=1000, cost=3.8)
        self.store.update(h.id, take_profit=4.5)
        self.assertAlmostEqual(self.store.get(h.id).tp_price, 4.5)
        self.assertTrue(self.store.remove(h.id))
        self.assertFalse(self.store.remove(h.id))
        self.assertEqual(self.store.list(), [])

    def test_update_unknown_raises(self):
        with self.assertRaises(KeyError):
            self.store.update("nope", take_profit=4.5)

    def test_update_rejects_bad_qty_without_mutating(self):
        """校验失败不得留下半改的内存对象（曾出现内存 150 / 磁盘 1000 的不一致）。"""
        h = self.store.add(code="002640", qty=1000, cost=3.8)
        with self.assertRaises(ValueError):
            self.store.update(h.id, qty=150)
        self.assertEqual(self.store.get(h.id).qty, 1000)
        disk = json.loads(self.path.read_text(encoding="utf-8"))["holdings"][0]["qty"]
        self.assertEqual(disk, 1000)

    def test_update_rejects_inverted_levels(self):
        h = self.store.add(code="002640", qty=1000, cost=10.0)
        with self.assertRaises(ValueError):
            self.store.update(h.id, take_profit=4.0, stop_loss=4.5)   # 止损 > 止盈
        with self.assertRaises(ValueError):
            self.store.update(h.id, stop_loss=10.0)                   # 止损 >= 成本
        with self.assertRaises(ValueError):
            self.store.update(h.id, take_profit=9.0)                  # 止盈 <= 成本
        # 失败后仍是合法旧值，且合法改动仍可用
        self.assertEqual(self.store.get(h.id).take_profit, 0.0)
        self.store.update(h.id, take_profit=11.0, stop_loss=9.0)
        self.assertAlmostEqual(self.store.get(h.id).tp_price, 11.0)

    def test_add_rejects_inverted_levels(self):
        with self.assertRaises(ValueError):
            self.store.add(code="x", qty=100, cost=10.0,
                           take_profit=9.0, stop_loss=11.0)
        with self.assertRaises(ValueError):
            self.store.add(code="x", qty=100, cost=10.0, stop_loss=10.0)
        with self.assertRaises(ValueError):
            self.store.add(code="x", qty=100, cost=10.0, take_profit=10.0)

    def test_settings_roundtrip(self):
        self.store.set_settings(capital=500_000, max_pos_pct=15)
        again = HoldingStore(self.path)
        self.assertAlmostEqual(again.settings()["capital"], 500_000)
        self.assertAlmostEqual(again.settings()["max_pos_pct"], 15)

    def test_touch_peak_only_increases(self):
        h = self.store.add(code="002640", qty=1000, cost=3.8)
        self.store.touch_peak(h.id, 5.0)
        self.store.touch_peak(h.id, 2.0)
        self.assertAlmostEqual(self.store.get(h.id).peak_pct, 5.0)

    def test_corrupt_file_does_not_crash(self):
        self.path.write_text("{ not json", encoding="utf-8")
        s = HoldingStore(self.path)
        self.assertEqual(s.list(), [])

    def test_clear(self):
        self.store.add(code="a", qty=100, cost=1)
        self.store.add(code="b", qty=100, cost=1)
        self.assertEqual(self.store.clear(), 2)
        self.assertEqual(self.store.list(), [])


if __name__ == "__main__":
    unittest.main()
