"""抖音策略统计工具（`tools/douyin_scrape.py`）的纯函数测试。

只测不依赖抖音/浏览器的部分：分类词典命中、代表句、聚合统计、HTML 报告、样本读取。
抓取（`crawl`）需要登录态，不在单测范围内。
"""
import json
import tempfile
import unittest
from pathlib import Path

from tools.douyin_scrape import (
    STRATEGY_RULES,
    _aweme_to_doc,
    _clean_card_title,
    _doc_body,
    aggregate,
    classify,
    hashtags_of,
    load_docs,
    normalize_text,
    render_html,
    snippets,
    split_clauses,
    top_terms,
)


class TestNormalizeAndSplit(unittest.TestCase):

    def test_normalize_collapses_whitespace(self):
        self.assertEqual(normalize_text("  突破\u3000关键位  \t再看 "), "突破 关键位 再看")
        self.assertEqual(normalize_text(""), "")
        self.assertEqual(normalize_text(None), "")

    def test_split_clauses_handles_cn_and_en_punctuation(self):
        clauses = split_clauses("第一句。第二句！第三句？abc. def")
        self.assertEqual(clauses[:3], ["第一句", "第二句", "第三句"])
        self.assertTrue(any("abc" in c for c in clauses))


class TestClassify(unittest.TestCase):

    def test_hits_expected_categories(self):
        text = "日线顺势做多，突破后回踩不破就加仓，止损放在前低"
        hits = classify(text)
        self.assertIn("trend", hits)
        self.assertIn("breakout", hits)
        self.assertIn("position", hits)
        self.assertIn("risk", hits)

    def test_keyword_match_is_case_insensitive(self):
        self.assertIn("indicator", classify("看 macd 金叉再进"))
        self.assertIn("ma", classify("EMA 排列多头"))

    def test_empty_text_hits_nothing(self):
        self.assertEqual(classify(""), {})
        self.assertEqual(classify("   "), {})

    def test_every_rule_key_is_unique(self):
        keys = [r.key for r in STRATEGY_RULES]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(all(r.keywords for r in STRATEGY_RULES))


class TestSnippets(unittest.TestCase):

    def test_returns_clause_containing_keyword(self):
        text = "先说点废话。突破颈线才算有效突破。后面还有一句。"
        got = snippets(text, ["突破"], limit=2)
        self.assertTrue(got)
        self.assertIn("突破", got[0])

    def test_truncates_long_clause(self):
        long_clause = "突破" + "啊" * 200
        got = snippets(long_clause, ["突破"], limit=1)
        self.assertLessEqual(len(got[0]), 120)
        self.assertTrue(got[0].endswith("…"))

    def test_no_match_returns_empty(self):
        self.assertEqual(snippets("完全无关的一句话", ["网格"]), [])


class TestAggregate(unittest.TestCase):

    def _docs(self):
        return [
            {"id": "v1", "title": "突破后回踩买入法", "text": "突破颈线买入，回踩不破加仓，止损放前低",
             "publish_time": "2026-09-01", "source": "caption"},
            {"id": "v2", "title": "仓位管理", "text": "永远半仓，分批建仓，亏钱不要扛单",
             "publish_time": "2026-10-01", "source": "caption"},
            {"id": "t1", "title": "文字稿", "text": "我只看美元指数和非农数据做黄金",
             "source": "transcript"},
        ]

    def test_counts_and_ranking(self):
        summary = aggregate(self._docs())
        self.assertEqual(summary["doc_count"], 3)
        self.assertEqual(summary["sources"], {"caption": 2, "transcript": 1})
        self.assertEqual(summary["time_range"], ["2026-09-01", "2026-10-01"])
        self.assertGreater(summary["char_count"], 0)

        cats = {c["key"]: c for c in summary["categories"]}
        self.assertIn("breakout", cats)
        self.assertIn("macro", cats)
        self.assertIn("position", cats)
        # 突破 + 回踩 + 加仓 + 止损 → position 与 risk 都至少覆盖 1 条
        self.assertEqual(cats["macro"]["doc_hits"], 1)
        self.assertIn("美元指数", cats["macro"]["keywords"])
        # 排序：命中多的在前
        mentions = [c["mentions"] for c in summary["categories"]]
        self.assertEqual(mentions, sorted(mentions, reverse=True))
        # 占比合计接近 100%
        self.assertAlmostEqual(sum(c["share"] for c in summary["categories"]), 100.0, delta=1.5)

    def test_snippets_are_collected(self):
        summary = aggregate(self._docs())
        cats = {c["key"]: c for c in summary["categories"]}
        self.assertTrue(any("突破" in s for s in cats["breakout"]["snippets"]))

    def test_empty_input_is_safe(self):
        summary = aggregate([])
        self.assertEqual(summary["doc_count"], 0)
        self.assertEqual(summary["categories"], [])
        self.assertEqual(summary["total_mentions"], 0)

    def test_ignores_non_dict_items(self):
        summary = aggregate([{"id": "a", "text": "突破"}, "垃圾", None])
        self.assertEqual(summary["doc_count"], 1)


class TestRenderHtml(unittest.TestCase):

    def test_renders_categories_and_is_self_contained(self):
        summary = aggregate([
            {"id": "v1", "title": "突破买入", "text": "突破颈线买入，止损放前低"},
        ])
        html = render_html(summary, "测试报告")
        self.assertIn("测试报告", html)
        self.assertIn("突破/追强势", html)
        self.assertIn("风控止损", html)
        self.assertIn("<style>", html)
        for bad in ("http://", "https://", "<script src", "<link "):
            self.assertNotIn(bad, html)

    def test_escapes_html_in_content(self):
        summary = aggregate([
            {"id": "x", "title": "<b>坏标题</b>", "text": "突破 <script>alert(1)</script>"},
        ])
        html = render_html(summary)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_empty_summary_shows_placeholder(self):
        html = render_html(aggregate([]))
        self.assertIn("没有匹配到任何策略关键词", html)


class TestDocBody(unittest.TestCase):

    def test_identical_title_and_text_counted_once(self):
        """抓取时 title 与 text 是同一条文案，不能算两遍。"""
        doc = {"id": "a", "title": "反弹 反转", "text": "反弹 反转"}
        self.assertEqual(_doc_body(doc), "反弹 反转")
        summary = aggregate([doc])
        self.assertEqual(summary["char_count"], len("反弹 反转"))

    def test_different_title_and_text_both_kept(self):
        doc = {"id": "a", "title": "反弹", "text": "反弹 反转 底部"}
        self.assertEqual(_doc_body(doc), "反弹 反弹 反转 底部")


class TestHashtagsAndTerms(unittest.TestCase):

    def test_hashtags_extracted_and_generic_ones_dropped(self):
        got = hashtags_of("反弹 反转 #交易心得 #股民日常 #宽广度 #trin")
        self.assertIn("宽广度", got)
        self.assertIn("trin", got)
        self.assertNotIn("交易心得", got)      # 活动/泛标签进停用词
        self.assertNotIn("股民日常", got)

    def test_top_terms_ranked_and_filtered(self):
        texts = ["反弹 反转 交易心得 宽广度", "反弹 宽广度 trin", "交易心得 股民日常"]
        ranked = top_terms(texts, limit=10)
        keys = [k for k, _ in ranked]
        self.assertIn("反弹", keys)
        self.assertIn("宽广度", keys)
        self.assertNotIn("交易心得", keys)     # 停用词
        self.assertNotIn("股民日常", keys)
        self.assertEqual(dict(ranked)["宽广度"], 2)
        self.assertEqual(dict(ranked)["反弹"], 2)

    def test_aggregate_exposes_hashtags_and_terms(self):
        summary = aggregate([
            {"id": "v1", "title": "反弹 #宽广度 #交易心得", "text": "反弹 宽广度 trin"},
            {"id": "v2", "title": "底部 #宽广度", "text": "底部 反弹"},
        ])
        tags = dict(summary["hashtags"])
        self.assertEqual(tags["宽广度"], 2)
        self.assertNotIn("交易心得", tags)
        terms = dict(summary["top_terms"])
        self.assertGreaterEqual(terms["反弹"], 2)

    def test_render_includes_new_sections(self):
        html = render_html(aggregate([{"id": "a", "title": "#宽广度", "text": "宽广度 trin"}]))
        self.assertIn("他的高频话题标签", html)
        self.assertIn("高频词", html)
        self.assertIn("宽广度", html)


class TestAwemeNormalisation(unittest.TestCase):
    """抖音接口 JSON → doc 的纯函数（不联网）。"""

    def test_maps_fields(self):
        doc = _aweme_to_doc({
            "aweme_id": 7705615891414047360,
            "desc": "反弹 反转 底部中继 #交易心得",
            "create_time": 1789387910,
            "statistics": {"digg_count": 12000, "comment_count": 88},
        })
        self.assertEqual(doc["id"], "7705615891414047360")
        self.assertEqual(doc["url"], "https://www.douyin.com/video/7705615891414047360")
        self.assertEqual(doc["likes"], 12000)
        self.assertEqual(doc["comments"], 88)
        self.assertTrue(doc["publish_time"].startswith("20"))
        self.assertEqual(doc["source"], "caption")
        self.assertIn("反弹", doc["text"])

    def test_missing_id_is_ignored(self):
        self.assertIsNone(_aweme_to_doc({"desc": "x"}))
        self.assertIsNone(_aweme_to_doc("not a dict"))

    def test_card_title_that_is_like_count_is_dropped(self):
        self.assertEqual(_clean_card_title("2.4万"), "")
        self.assertEqual(_clean_card_title("4.3万 "), "")
        self.assertEqual(_clean_card_title("123"), "")
        self.assertEqual(_clean_card_title("反弹反转"), "反弹反转")


class TestLoadDocs(unittest.TestCase):

    def test_reads_videos_json_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "videos.json"
            p.write_text(json.dumps([{"id": "a", "title": "t", "text": "突破"}]),
                         encoding="utf-8")
            docs = load_docs(p)
            self.assertEqual(len(docs), 1)
            self.assertEqual(docs[0]["id"], "a")

    def test_reads_json_with_videos_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "videos.json"
            p.write_text(json.dumps({"videos": [{"id": "b", "text": "网格"}]}),
                         encoding="utf-8")
            self.assertEqual(len(load_docs(p)), 1)

    def test_reads_dir_mixing_json_and_transcripts(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "videos.json").write_text(json.dumps([{"id": "a", "text": "突破"}]),
                                           encoding="utf-8")
            (d / "第1期.txt").write_text("止损很重要", encoding="utf-8")
            (d / "notes.md").write_text("# 笔记\n仓位半仓", encoding="utf-8")
            docs = load_docs(d)
            self.assertEqual(len(docs), 3)
            self.assertTrue(any(x.get("source") == "transcript" for x in docs))

    def test_broken_json_is_skipped_not_raised(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "bad.json").write_text("{not json", encoding="utf-8")
            (d / "ok.txt").write_text("突破", encoding="utf-8")
            self.assertEqual(len(load_docs(d)), 1)

    def test_reads_utf8_bom_files(self):
        """Windows 工具常写 UTF-8 BOM（PowerShell 5.1 / 记事本），必须能读。"""
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "videos.json").write_bytes(
                b"\xef\xbb\xbf" + json.dumps([{"id": "bom", "text": "突破"}]).encode("utf-8"))
            (d / "稿.txt").write_bytes(b"\xef\xbb\xbf" + "止损放前低".encode("utf-8"))
            docs = load_docs(d)
            self.assertEqual(len(docs), 2)
            self.assertTrue(all("\ufeff" not in str(x.get("text") or "") for x in docs))
            self.assertTrue(any(x["id"] == "bom" for x in docs))

    def test_skips_own_summary_json_and_dedupes(self):
        """crawl 产出的 summary.json 里也有 docs，不能被当成新样本重复统计。"""
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            doc = {"id": "v1", "title": "突破", "text": "突破颈线"}
            (d / "videos.json").write_text(json.dumps([doc]), encoding="utf-8")
            (d / "summary.json").write_text(
                json.dumps({"doc_count": 1, "docs": [doc], "categories": []}), encoding="utf-8")
            self.assertEqual(len(load_docs(d)), 1)

    def test_skips_browser_profile_dir(self):
        """抓取产物目录里有 `_browser/`（Chromium 登录态），不能把里面的 json 当样本。"""
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "videos.json").write_text(json.dumps([{"id": "v1", "text": "突破"}]),
                                           encoding="utf-8")
            prof = d / "_browser" / "Default"
            prof.mkdir(parents=True)
            (prof / "prefs.json").write_text(json.dumps([{"id": "junk", "text": "垃圾"}],
                                                        ensure_ascii=False), encoding="utf-8")
            self.assertEqual(len(load_docs(d)), 1)

    def test_dedupes_same_id_across_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            doc = {"id": "same", "text": "突破"}
            (d / "a.json").write_text(json.dumps([doc]), encoding="utf-8")
            (d / "b.json").write_text(json.dumps([doc]), encoding="utf-8")
            self.assertEqual(len(load_docs(d)), 1)


if __name__ == "__main__":
    unittest.main()
