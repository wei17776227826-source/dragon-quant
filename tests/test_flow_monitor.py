"""资金流向监控（`dragon_quant.flow_monitor`）的单测：只测纯函数，不发网络请求。"""
import unittest
from unittest.mock import patch

from dragon_quant import flow_monitor as fm


class TestLimitPct(unittest.TestCase):
    def test_boards(self):
        self.assertEqual(fm.limit_pct("600519", "贵州茅台"), 10.0)
        self.assertEqual(fm.limit_pct("300750", "宁德时代"), 20.0)
        self.assertEqual(fm.limit_pct("688981", "中芯国际"), 20.0)
        self.assertEqual(fm.limit_pct("830799", "艾融软件"), 30.0)
        self.assertEqual(fm.limit_pct("600519", "ST茅台"), 5.0)


class TestFmtTime(unittest.TestCase):
    def test_hhmmss(self):
        self.assertEqual(fm.fmt_time(92500), "09:25:00")
        self.assertEqual(fm.fmt_time(93000), "09:30:00")
        self.assertEqual(fm.fmt_time(0), "")


class TestPushAlertDedup(unittest.TestCase):
    def test_same_key_only_once(self):
        eng = fm.Engine.__new__(fm.Engine)
        eng.alerts = []
        eng.alerted_keys = set()
        with patch.object(fm, "CONFIG", {"webhook_url": ""}), \
                patch("builtins.open", side_effect=OSError):
            eng.push_alert("20261225", "封板", "甲 封板", "2板", "zt:000001")
            eng.push_alert("20261225", "封板", "甲 封板", "2板", "zt:000001")
            eng.push_alert("20261228", "封板", "甲 封板", "2板", "zt:000001")
        self.assertEqual(len(eng.alerts), 2)


if __name__ == "__main__":
    unittest.main()
