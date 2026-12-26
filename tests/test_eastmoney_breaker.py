"""东财请求层：粘节点 / 限次 / 熔断 / 降噪 的单测（全部 monkeypatch，不联网）。"""
import contextlib
import io
import unittest
from unittest import mock

from dragon_quant.providers import eastmoney as em


class TestBreaker(unittest.TestCase):

    def setUp(self):
        em.reset_breaker()

    def tearDown(self):
        em.reset_breaker()

    def test_initial_closed(self):
        st = em.breaker_state()
        self.assertFalse(st["open"])
        self.assertEqual(st["fails"], 0)

    def test_opens_after_threshold(self):
        em._breaker_fail("push2")
        self.assertFalse(em.breaker_state()["open"])      # 1 次还不够
        em._breaker_fail("push2")
        st = em.breaker_state()
        self.assertTrue(st["open"])
        self.assertGreater(st["remaining"], 0)

    def test_success_resets(self):
        em._breaker_fail("push2")
        em._breaker_fail("push2")
        em._breaker_success()
        st = em.breaker_state()
        self.assertFalse(st["open"])
        self.assertEqual(st["fails"], 0)

    def test_half_open_after_cooldown(self):
        em._breaker_fail("push2")
        em._breaker_fail("push2")
        with em._BREAKER_LOCK:
            em._BREAKER["opened_at"] -= em.BREAKER_COOLDOWN + 1
        # 冷却到期后第一次探测会复位（由 _breaker_open 负责）
        self.assertFalse(em._breaker_open())
        st = em.breaker_state()
        self.assertFalse(st["open"])
        self.assertEqual(st["fails"], 0)


class TestFetchShortCircuit(unittest.TestCase):
    """熔断期必须**立刻**抛错，不能再花 10s 试节点。"""

    def setUp(self):
        em.reset_breaker()

    def tearDown(self):
        em.reset_breaker()

    def test_open_breaker_skips_network(self):
        em._breaker_fail("x")
        em._breaker_fail("x")
        with mock.patch.object(em, "_curl_request") as called:
            with self.assertRaises(em.EastMoneyAllNodesDown):
                em._fetch("https://push2.eastmoney.com/api/qt/clist/get?a=1",
                          "https://quote.eastmoney.com/", "k=v")
            called.assert_not_called()

    def test_success_path_resets_breaker(self):
        em._breaker_fail("x")
        with mock.patch.object(em, "_curl_request", return_value='jQuery_dq({"ok":1})'):
            out = em._fetch("https://push2.eastmoney.com/api/qt/clist/get?a=1",
                            "https://quote.eastmoney.com/", "k=v")
        self.assertIsNotNone(out)
        self.assertEqual(em.breaker_state()["fails"], 0)


class TestNodeLoop(unittest.TestCase):
    """节点轮询：限次、粘节点、降噪。"""

    def setUp(self):
        em.reset_breaker()
        em._GOOD_NODE.clear()

    def tearDown(self):
        em.reset_breaker()
        em._GOOD_NODE.clear()

    def _ips(self, n=10):
        return [f"10.0.0.{i}" for i in range(1, n + 1)]

    def test_caps_attempts(self):
        calls = []

        def fake_once(url, headers, resolve_ip=None):
            calls.append(resolve_ip)
            return ""                                   # 全部空响应

        with mock.patch.object(em, "_resolve_ips", return_value=self._ips()):
            with mock.patch.object(em, "_curl_once", side_effect=fake_once):
                with self.assertRaises(em.EastMoneyAllNodesDown):
                    with contextlib.redirect_stderr(io.StringIO()):
                        em._curl_request("https://push2.eastmoney.com/x",
                                         {"Referer": "r"})
        self.assertEqual(len(calls), em.MAX_NODE_TRIES)   # 10 个节点只试 4 个

    def test_sticky_good_node_first(self):
        # 好节点放在前 MAX_NODE_TRIES 个之内（限次是刻意的，第 7 个节点根本不会被试到）
        good = "10.0.0.2"
        calls = []

        def fake_once(url, headers, resolve_ip=None):
            calls.append(resolve_ip)
            return 'jQuery_dq({"ok":1})' if resolve_ip == good else ""

        with mock.patch.object(em, "_resolve_ips", return_value=self._ips()):
            with mock.patch.object(em, "_curl_once", side_effect=fake_once):
                with contextlib.redirect_stderr(io.StringIO()):
                    em._curl_request("https://push2.eastmoney.com/x", {"Referer": "r"})
        self.assertEqual(em._GOOD_NODE.get("push2.eastmoney.com"), good)

        # 第二轮：好节点应排在最前，一次命中
        calls.clear()
        with mock.patch.object(em, "_resolve_ips", return_value=self._ips()):
            with mock.patch.object(em, "_curl_once", side_effect=fake_once):
                em._curl_request("https://push2.eastmoney.com/x", {"Referer": "r"})
        self.assertEqual(calls, [good])

    def test_noise_is_capped(self):
        """10 个节点全挂时，stderr 不能刷 10 行（之前刷 12 行淹没真正的错误）。"""
        buf = io.StringIO()
        with mock.patch.object(em, "_resolve_ips", return_value=self._ips()):
            with mock.patch.object(em, "_curl_once", return_value=""):
                with contextlib.redirect_stderr(buf):
                    with self.assertRaises(em.EastMoneyAllNodesDown):
                        em._curl_request("https://push2.eastmoney.com/x", {"Referer": "r"})
        lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
        self.assertLessEqual(len(lines), 3, f"stderr 行数过多: {lines}")

    def test_verbose_env_prints_all(self):
        buf = io.StringIO()
        with mock.patch.dict("os.environ", {"DQ_EM_VERBOSE": "1"}):
            with mock.patch.object(em, "_resolve_ips", return_value=self._ips(4)):
                with mock.patch.object(em, "_curl_once", return_value=""):
                    with contextlib.redirect_stderr(buf):
                        with self.assertRaises(em.EastMoneyAllNodesDown):
                            em._curl_request("https://push2.eastmoney.com/x", {"Referer": "r"})
        lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 4)                 # 逐条打印


class TestGoodNodePersistence(unittest.TestCase):

    def setUp(self):
        em._GOOD_NODE.clear()

    def tearDown(self):
        em._GOOD_NODE.clear()

    def test_file_roundtrip(self):
        em._GOOD_NODE["push2.eastmoney.com"] = "1.2.3.4"
        em._save_good_nodes()
        em._GOOD_NODE.clear()
        em._GOOD_NODE.update(em._load_good_nodes())
        self.assertEqual(em._GOOD_NODE.get("push2.eastmoney.com"), "1.2.3.4")

    def test_missing_file_is_safe(self):
        with mock.patch.object(em, "_good_node_file", return_value=None):
            self.assertEqual(em._load_good_nodes(), {})
            em._save_good_nodes()                        # 不应抛异常


if __name__ == "__main__":
    unittest.main()
