"""扫榜 HTML 报告渲染器（`dragon_quant.report_html`）。

这是 Save 目录落盘的内容来源（H5 扫榜作业专用），所以单独锁住口径：
列齐全、真龙/候选计数、配色分档、HTML 转义、空结果与错误兜底、自包含无外链。
"""
import unittest
from datetime import datetime

from dragon_quant.report_html import render_scan_html


def _row(**over):
    row = {
        "code": "002531", "name": "天顺风能", "concepts": ["风电设备", "新能源"],
        "board_count": 1, "primary_sector": "881280", "primary_sector_name": "风电设备",
        "composite_score": 75.4,
        "dimensions": {
            "drive": {"score": 79.9}, "leadership": {"score": 65.0},
            "anti_drop": {"score": 72.6}, "liquidity": {"score": 71.3},
            "absorption": {"score": 100.0},
        },
        "is_true_dragon": True, "reject_reason": None,
    }
    row.update(over)
    return row


def _result(ranking=None, **over):
    data = {
        "timestamp": "20261012_150512", "source": "v2", "elapsed_s": 41.2,
        "params": {"top_n": 25, "candidates_n": 5, "workers": 2},
        "ranking": ranking if ranking is not None else [_row()],
        "report_text": "🐉 五维详细报告正文",
    }
    data.update(over)
    return data


class TestRenderScanHtml(unittest.TestCase):

    def test_columns_match_h5_result_table(self):
        text = render_scan_html(_result(), ["Phase A"])
        for col in ("代码", "名称", "综合分", "真龙", "连板",
                    "带动", "领涨", "抗跌", "流动", "承接", "板块", "否决原因"):
            self.assertIn(f">{col}<", text)
        # 12 个表头（5 基础 + 5 维度 + 板块 + 否决原因），空结果的 colspan 与之一致
        self.assertEqual(text.count("</th>"), 12)

    def test_counts_and_row_values(self):
        ranking = [
            _row(),
            _row(code="600831", name="广电网络", composite_score=68.1,
                 board_count=1, is_true_dragon=True),
            _row(code="001330", name="博纳影业", composite_score=58.9,
                 board_count=2, is_true_dragon=False,
                 reject_reason="drive=35.0 < floor 40"),
        ]
        text = render_scan_html(_result(ranking=ranking), [])
        self.assertIn("2 真龙", text)
        self.assertIn("候选 3 只", text)
        self.assertIn(">002531<", text)
        self.assertIn(">600831<", text)
        self.assertIn(">001330<", text)
        self.assertIn("drive=35.0 &lt; floor 40", text)   # 否决原因已转义
        self.assertIn("广电网络", text)
        self.assertIn("风电设备 · 新能源", text)           # 概念最多取 2 个
        # 真龙/非真龙标记与筛选用的 data 属性
        self.assertEqual(text.count('data-dragon="1"'), 2)
        self.assertEqual(text.count('data-dragon="0"'), 1)
        self.assertIn('class="badge-dragon"', text)
        self.assertIn('class="badge-no"', text)

    def test_composite_score_color_tiers(self):
        ranking = [
            _row(code="000001", composite_score=85.0),
            _row(code="000002", composite_score=65.0),
            _row(code="000003", composite_score=42.0),
        ]
        text = render_scan_html(_result(ranking=ranking), [])
        self.assertIn('class="score hi">85.0<', text)
        self.assertIn('class="score mid">65.0<', text)
        self.assertIn('class="score">42.0<', text)

    def test_missing_values_render_as_dash(self):
        row = _row(code="000001", name="缺数据", board_count=None,
                   composite_score=None, is_true_dragon=None,
                   dimensions={"drive": {"score": None}}, reject_reason=None)
        text = render_scan_html(_result(ranking=[row]), [])
        self.assertIn("—", text)
        self.assertIn('data-dragon="0"', text)      # None 不算真龙，但显示 —
        self.assertNotIn("None", text)

    def test_escapes_html_in_names_and_reasons(self):
        row = _row(name='<img src=x onerror="alert(1)">',
                   reject_reason='<script>alert("x")</script>')
        text = render_scan_html(_result(ranking=[row]), ["<b>日志</b>"])
        self.assertNotIn("<img src=x", text)
        self.assertNotIn("<script>alert", text)
        self.assertNotIn("<b>日志</b>", text)
        self.assertIn("&lt;img src=x", text)
        self.assertIn("&lt;b&gt;日志&lt;/b&gt;", text)

    def test_empty_ranking_renders_placeholder(self):
        text = render_scan_html(_result(ranking=[]), [])
        self.assertIn("本轮没有评分结果", text)
        self.assertIn('colspan="12"', text)      # 占位行覆盖全部 12 列
        self.assertIn("0 真龙", text)
        self.assertIn("候选 0 只", text)

    def test_error_result_is_shown(self):
        text = render_scan_html({"error": "未收盘"}, ["⛔ 未收盘"])
        self.assertIn("未收盘", text)
        self.assertIn('class="err"', text)

    def test_tolerates_garbage_result(self):
        for payload in (None, {}, "boom", [1, 2], {"ranking": "nope"}):
            text = render_scan_html(payload)
            self.assertIn("<!DOCTYPE html>", text)
            self.assertIn("本轮没有评分结果", text)

    def test_self_contained_no_external_resources(self):
        text = render_scan_html(_result(), ["Phase A"])
        for bad in ("http://", "https://", "<link ", "<img ", "<script src"):
            self.assertNotIn(bad, text)
        self.assertIn("<style>", text)
        self.assertIn("只看真龙", text)

    def test_log_and_report_folded_and_not_duplicated(self):
        log = ["📊 Phase A — 板块排行", "📋 完整详细报告", "🐉 五维详细报告正文"]
        text = render_scan_html(_result(), log)
        self.assertIn("<details>", text)
        self.assertIn("Phase A", text)
        # report_text 已在日志里 → 不再重复贴一遍
        self.assertEqual(text.count("五维详细报告正文"), 1)

    def test_report_text_added_when_absent_from_log(self):
        text = render_scan_html(_result(), ["📊 Phase A — 板块排行"])
        self.assertIn("五维详细报告正文", text)

    def test_no_log_section_without_any_content(self):
        text = render_scan_html({"ranking": []}, [])
        self.assertNotIn("<details>", text)

    def test_timestamp_is_human_readable(self):
        text = render_scan_html(_result(), [])
        self.assertIn("2026-10-12 15:05:12", text)

    def test_generated_time_is_injectable(self):
        text = render_scan_html(_result(), [], now=datetime(2026, 10, 12, 16, 0, 0))
        self.assertIn("生成于 2026-10-12 16:00:00", text)


if __name__ == "__main__":
    unittest.main()
