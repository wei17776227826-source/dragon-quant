"""Save 目录落盘：共享的目录/命名规则 + H5 扫榜快照。

覆盖三件事：
1. `get_save_dir` 的环境变量优先级与回退基准；
2. `scan_snapshot_path` 的命名（日期**不补零**、同日第二次带 `_HHMM`、扩展名 .html）；
3. `web_ui.jobs.save_scan_snapshot` 的 HTML 内容口径与失败行为。
"""
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from dragon_quant.storage.paths import DATA_DIR, get_save_dir, scan_snapshot_path
from web_ui.jobs import MAX_LOG_LINES, Job, save_scan_snapshot


class TestGetSaveDir(unittest.TestCase):

    def test_env_wins_over_fallback(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict(os.environ, {"DQ_SAVE_DIR": tmp}, clear=False):
            self.assertEqual(get_save_dir(Path("C:/whatever")), Path(tmp))

    def test_fallback_base_and_default(self):
        # 空串视为未设置：回退到 <base>/Save；不传 base 时按 DATA_DIR.parent
        with patch.dict(os.environ, {"DQ_SAVE_DIR": ""}, clear=False):
            self.assertEqual(get_save_dir(Path("C:/base")), Path("C:/base") / "Save")
            self.assertEqual(get_save_dir(), DATA_DIR.parent / "Save")


class TestScanSnapshotPath(unittest.TestCase):

    def test_iso_date_zero_padded(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = scan_snapshot_path(Path(tmp), datetime(2026, 10, 8, 21, 15))
            self.assertEqual(p.name, "2026-10-08.html")

    def test_first_write_then_same_day_counter_suffix(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            p1 = scan_snapshot_path(d, datetime(2026, 9, 17, 12, 51))
            self.assertEqual(p1.name, "2026-09-17.html")
            p1.write_text("first", encoding="utf-8")

            p2 = scan_snapshot_path(d, datetime(2026, 9, 17, 19, 58))
            self.assertEqual(p2.name, "2026-09-17-2.html")

            # 第三次、第四次继续往后排，且**不覆盖**已有报告
            p2.write_text("second", encoding="utf-8")
            p3 = scan_snapshot_path(d, datetime(2026, 9, 17, 20, 30))
            self.assertEqual(p3.name, "2026-09-17-3.html")
            p3.write_text("third", encoding="utf-8")
            self.assertEqual(scan_snapshot_path(d, datetime(2026, 9, 17, 21, 0)).name,
                             "2026-09-17-4.html")
            self.assertEqual((d / "2026-09-17.html").read_text(encoding="utf-8"), "first")
            self.assertEqual((d / "2026-09-17-2.html").read_text(encoding="utf-8"), "second")

    def test_legacy_txt_and_other_days_are_ignored(self):
        """历史 .txt 存档与别的日期都不该影响今天的序号。"""
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "2026-09-17.txt").write_text("legacy", encoding="utf-8")
            (d / "2026.9.17.txt").write_text("legacy", encoding="utf-8")
            (d / "2026-09-16.html").write_text("yesterday", encoding="utf-8")
            p = scan_snapshot_path(d, datetime(2026, 9, 17, 12, 51))
            self.assertEqual(p.name, "2026-09-17.html")


class TestSaveScanSnapshot(unittest.TestCase):

    @staticmethod
    def _job(lines, phase="扫描"):
        job = Job("scan", {})
        job.set_phase(phase, "阶段说明")
        for line in lines:
            job.append_line(line)
        return job

    @staticmethod
    def _result(**over):
        row = {
            "code": "002531", "name": "天顺风能", "concepts": ["风电设备"],
            "board_count": 1, "primary_sector": "881280",
            "primary_sector_name": "风电设备",
            "composite_score": 75.4,
            "dimensions": {
                "drive": {"score": 79.9}, "leadership": {"score": 65.0},
                "anti_drop": {"score": 72.6}, "liquidity": {"score": 71.3},
                "absorption": {"score": 100.0},
            },
            "is_true_dragon": True, "reject_reason": None,
        }
        data = {"timestamp": "20261008_211500", "source": "v2", "elapsed_s": 41.2,
                "params": {"top_n": 25, "candidates_n": 5, "workers": 2},
                "ranking": [row], "report_text": "🐉 五维详细报告正文"}
        data.update(over)
        return data

    def test_writes_html_result_table(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict(os.environ, {"DQ_SAVE_DIR": tmp}, clear=False):
            job = self._job(["📊 Phase A — 板块排行", "🐉 龙头战法扫描完成 (14s)"])
            saved = save_scan_snapshot(job, self._result(), datetime(2026, 10, 8, 21, 15))

            self.assertIsNotNone(saved)
            self.assertEqual(Path(saved).name, "2026-10-08.html")
            text = Path(saved).read_text(encoding="utf-8")
            # 结果表：列名与数据
            self.assertIn("<table id=\"result\">", text)
            for col in ("代码", "名称", "综合分", "真龙", "连板",
                        "带动", "领涨", "抗跌", "流动", "承接", "板块", "否决原因"):
                self.assertIn(f">{col}<", text)
            self.assertIn("002531", text)
            self.assertIn("天顺风能", text)
            self.assertIn("75.4", text)
            self.assertIn("1 真龙", text)
            self.assertIn("候选 1 只", text)
            # 日志与详细报告都在折叠区里
            self.assertIn("Phase A", text)
            self.assertIn("五维详细报告正文", text)
            # 自包含：不得引用任何外部资源
            self.assertNotIn("http://", text)
            self.assertNotIn("https://", text)
            self.assertNotIn("<script src", text)

    def test_second_scan_same_day_gets_counter_suffix(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict(os.environ, {"DQ_SAVE_DIR": tmp}, clear=False):
            job = self._job(["a"])
            first = save_scan_snapshot(job, self._result(), datetime(2026, 10, 8, 21, 12))
            second = save_scan_snapshot(job, self._result(), datetime(2026, 10, 8, 21, 15))
            third = save_scan_snapshot(job, self._result(), datetime(2026, 10, 8, 21, 20))

            self.assertEqual(Path(first).name, "2026-10-08.html")
            self.assertEqual(Path(second).name, "2026-10-08-2.html")
            self.assertEqual(Path(third).name, "2026-10-08-3.html")
            self.assertEqual(len(list(Path(tmp).glob("*.html"))), 3)   # 互不覆盖

    def test_blocked_scan_still_saves_with_error(self):
        """盘中被拦（{"error": "未收盘"}）也要落盘，并把原因写进报告。"""
        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict(os.environ, {"DQ_SAVE_DIR": tmp}, clear=False):
            job = self._job(["⛔ 未收盘"])
            saved = save_scan_snapshot(job, {"error": "未收盘"}, datetime(2026, 10, 8, 21, 15))
            text = Path(saved).read_text(encoding="utf-8")

            self.assertIn("未收盘", text)
            self.assertIn("本轮没有评分结果", text)

    def test_missing_result_still_renders(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict(os.environ, {"DQ_SAVE_DIR": tmp}, clear=False):
            job = self._job(["a"])
            saved = save_scan_snapshot(job, None, datetime(2026, 10, 8, 21, 15))
            self.assertIsNotNone(saved)

    def test_truncated_buffer_is_noted(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict(os.environ, {"DQ_SAVE_DIR": tmp}, clear=False):
            job = self._job([f"line {i}" for i in range(MAX_LOG_LINES + 5)])
            saved = save_scan_snapshot(job, self._result(), datetime(2026, 10, 8, 21, 15))
            text = Path(saved).read_text(encoding="utf-8")

            self.assertIn("超出日志缓冲上限", text)
            self.assertIn(f"line {MAX_LOG_LINES + 4}", text)
            self.assertNotIn("line 0", text)

    def test_failure_returns_none_without_raising(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "blocker"
            blocker.write_text("x", encoding="utf-8")   # 同名文件占位 → mkdir 必失败
            with patch.dict(os.environ, {"DQ_SAVE_DIR": str(blocker)}, clear=False):
                self.assertIsNone(save_scan_snapshot(self._job(["a"]), self._result()))


if __name__ == "__main__":
    unittest.main()
