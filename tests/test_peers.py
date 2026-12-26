"""tests for dragon_quant.peers — 全市场同行业涨停 peer 池。

覆盖：行业名截断对齐、peer 抽样、缓存键一致性、涨停池解析。
"""
import json
import unittest
from unittest import mock

from dragon_quant import peers
from dragon_quant.cache.data_cache import _resolve_type
from dragon_quant.models.types import MarketPeer


class TestSectorMatch(unittest.TestCase):
    """行业名对齐：池标签是申万二级名被截断到 4 字。"""

    def test_exact(self):
        self.assertTrue(peers.match_sector("半导体", "半导体"))
        self.assertTrue(peers.match_sector("家居用品", "家居用品"))

    def test_truncated_label_matches_full_name(self):
        # 实测真实取值：`汽车零部` ← `汽车零部件`，`工程咨询` ← `工程咨询服务Ⅱ`
        self.assertTrue(peers.match_sector("汽车零部", "汽车零部件"))
        self.assertTrue(peers.match_sector("工程咨询", "工程咨询服务Ⅱ"))
        self.assertTrue(peers.match_sector("房地产开", "房地产开发"))
        self.assertTrue(peers.match_sector("房地产服", "房地产服务"))
        self.assertTrue(peers.match_sector("互联网电", "互联网电商"))

    def test_short_label_is_not_prefix_matched(self):
        """`电力` 是真名（非截断），不能匹到 `电力设备`。"""
        self.assertFalse(peers.match_sector("电力", "电力设备"))
        self.assertFalse(peers.match_sector("水泥", "水泥建材"))
        self.assertTrue(peers.match_sector("电力", "电力"))

    def test_different_taxonomy_does_not_match(self):
        # 两套分类法都有但名字不同 —— 如实不匹配，不硬套映射表
        self.assertFalse(peers.match_sector("油服工程", "石油石化"))
        self.assertFalse(peers.match_sector("汽车零部", "汽车服务"))

    def test_empty(self):
        self.assertFalse(peers.match_sector("", "半导体"))
        self.assertFalse(peers.match_sector("半导体", ""))
        self.assertFalse(peers.match_sector("", ""))


class TestPeerSampling(unittest.TestCase):

    def setUp(self):
        self.pool = [
            MarketPeer("600001", "甲", "汽车零部", 3, 40.0),
            MarketPeer("600002", "乙", "汽车零部", 1, 15.0),
            MarketPeer("600003", "丙", "汽车零部", 2, 30.0),
            MarketPeer("600004", "丁", "半导体", 9, 99.0),
            MarketPeer("600005", "戊", "汽车零部", 1, None),  # 无 5 日涨幅
        ]

    def test_peers_in_sector_excludes_self_and_other_sectors(self):
        got = peers.peers_in_sector(self.pool, "汽车零部件", exclude_code="600001")
        self.assertEqual({p.code for p in got}, {"600002", "600003", "600005"})

    def test_fived_sample_skips_none_and_includes_self(self):
        vals, total = peers.fived_sample(self.pool, "汽车零部件", "600001", 40.0)
        self.assertEqual(sorted(vals), [15.0, 30.0, 40.0])
        self.assertEqual(total, 4)      # 含自身，不含 OTHER 板块

    def test_fived_sample_no_peers(self):
        vals, total = peers.fived_sample(self.pool, "银行", "600001", 40.0)
        self.assertEqual(vals, [40.0])
        self.assertEqual(total, 1)


class TestCacheRegistration(unittest.TestCase):
    """缓存键字面量必须与 peers.PEER_POOL_KEY 一致（data_cache 不能导入 peers）。"""

    def test_key_matches_registry(self):
        cls, is_list = _resolve_type(peers.PEER_POOL_KEY)
        self.assertIs(cls, MarketPeer)
        self.assertTrue(is_list)

    def test_json_roundtrip(self):
        p = MarketPeer("600001", "甲", "半导体", 2, 12.5, "092500", 3.1, 1e8)
        back = MarketPeer(**json.loads(json.dumps(
            peers.to_json_obj([p]), ensure_ascii=False))[0])
        self.assertEqual(back, p)


class TestFetchZtPool(unittest.TestCase):

    def test_parse_and_zfill_first_seal(self):
        payload = {"data": {"pool": [
            {"c": "600001", "n": "甲", "hybk": "半导体", "lbc": 2,
             "fbt": 92500, "hs": 3.5, "fund": 12345},
            {"c": "", "n": "缺代码"},
        ]}}
        raw = json.dumps(payload).encode("utf-8")
        with mock.patch("urllib.request.urlopen") as m:
            m.return_value.__enter__.return_value.read.return_value = raw
            rows = peers._fetch_zt_pool("2026-09-17")
        self.assertEqual(len(rows), 1)          # 空代码被丢弃
        self.assertEqual(rows[0]["code"], "600001")
        self.assertEqual(rows[0]["first_seal"], "092500")   # 92500 → 09:25:00
        self.assertEqual(rows[0]["board_count"], 2)

    def test_parse_fived_from_batch_quote(self):
        # 字段 63 = 5 日涨幅；用真实字段位构造一行
        fields = [""] * 70
        fields[1], fields[2], fields[63] = "甲", "600001", "12.34"
        raw = ("v_sh600001=\"" + "~".join(fields) + "\";").encode("gbk")
        with mock.patch("urllib.request.urlopen") as m:
            m.return_value.__enter__.return_value.read.return_value = raw
            got = peers._fetch_fived(["600001"])
        self.assertEqual(got, {"600001": 12.34})

    def test_build_returns_empty_on_pool_failure(self):
        with mock.patch.object(peers, "_fetch_zt_pool",
                               side_effect=RuntimeError("boom")):
            self.assertEqual(peers.build_market_peers("2026-09-17"), [])

    def test_build_returns_empty_when_pool_empty(self):
        with mock.patch.object(peers, "_fetch_zt_pool", return_value=[]):
            self.assertEqual(peers.build_market_peers("2026-09-17"), [])


if __name__ == "__main__":
    unittest.main()
