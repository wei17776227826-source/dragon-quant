"""Cookie 粘贴解析（`dragon_quant.providers.cookie.parse_cookie_paste`）。

这份解析原本住在已删除的桌面版 `gui.py` 里，H5 的 `POST /api/cookie/set` 直接用同一份实现。
搬家的同时收紧了行为：**解析失败不再静默降级**（以前 gui 模块一旦不可导入，
ImportError 会被 `except` 吃掉，表格粘贴被悄悄拼成一行且不报错）。
"""
import inspect
import unittest

from dragon_quant.providers.cookie import parse_cookie_paste


class TestParseCookiePaste(unittest.TestCase):

    def test_header_string(self):
        raw = "xq_a_token=abc; xq_is_login=1; u=123"
        self.assertEqual(parse_cookie_paste(raw), raw)

    def test_browser_table_keeps_xueqiu_drops_baidu(self):
        raw = (
            "xq_a_token\tabc\t.xueqiu.com\t/\n"
            "u\t4400\t.xueqiu.com\t/\n"
            "xq_is_login\t1\t.xueqiu.com\t/\n"
            "BAIDUID\txxx\t.baidu.com\t/\n"
        )
        got = parse_cookie_paste(raw)
        self.assertIn("xq_a_token=abc", got)
        self.assertIn("u=4400", got)
        self.assertIn("xq_is_login=1", got)
        self.assertNotIn("BAIDUID", got)

    def test_empty(self):
        self.assertEqual(parse_cookie_paste(""), "")
        self.assertEqual(parse_cookie_paste("   "), "")

    def test_browser_table_keeps_eastmoney_drops_baidu(self):
        raw = (
            "qgqp_b_id\tabc\t.eastmoney.com\t/\n"
            "st_pvi\txyz\t.eastmoney.com\t/\n"
            "BAIDUID\txxx\t.baidu.com\t/\n"
            "xq_a_token\tskip\t.xueqiu.com\t/\n"
        )
        got = parse_cookie_paste(raw, source="eastmoney")
        self.assertIn("qgqp_b_id=abc", got)
        self.assertIn("st_pvi=xyz", got)
        self.assertNotIn("BAIDUID", got)
        self.assertNotIn("xq_a_token", got)

    def test_duplicate_names_are_deduped(self):
        raw = (
            "u\t1\t.xueqiu.com\t/\n"
            "u\t2\t.xueqiu.com\t/\n"
        )
        self.assertEqual(parse_cookie_paste(raw), "u=1")


class TestNoDesktopDependency(unittest.TestCase):
    """H5 不得再依赖已删除的桌面模块（回归护栏：别把 gui 导入写回来）。"""

    def test_api_does_not_import_gui(self):
        from web_ui import api
        self.assertNotIn("dragon_quant.gui", inspect.getsource(api))
        self.assertNotIn("dragon_quant import gui", inspect.getsource(api))

    def test_gui_module_is_gone(self):
        with self.assertRaises(ImportError):
            __import__("dragon_quant.gui")


if __name__ == "__main__":
    unittest.main()
