"""peers — 全市场「同行业涨停股」peer 池（leadership.s_pct 的样本来源）。

## 为什么需要它

`leadership.s_pct` 要算「5 日涨幅在板块内的分位」。原实现取**入选候选池**
（`leadership.py` 里有意为之，为避开成分股 0 值污染），但候选池每天只有 top-N（约 5 只），
按行业分组后中位仅 1 只 → `desc_rank_score` 在 n<2 时返回 0 → 该子分**恒为 0**，
`leadership` 退化成 `s_board × 0.5`，硬门槛 40 在 98.5% 样本上不触发。

实测（`review/评分有效性分析-第三轮-修正与尾部.md`）：
现有口径下「有 peer 可排名（n≥2）」的样本只占 **4/50 = 8%**；
换成全市场同行业涨停股后升到 **350/551 = 64%**。

> ⚠️ **口径修复 ≠ 预测力提升**。第三轮实测：即使在改造后的 peer 池里，
> 按 5 日涨幅排出的分位与可执行收益仍无稳健关系（rho≈0）。改造的价值是
> 「让这个子分不再恒为 0、并如实给出分位」，不是「让它变得能预测」。

## 行业名对齐

涨停池的行业字段是**申万二级名被截断到 4 字**（`汽车零部` ← `汽车零部件`、
`工程咨询` ← `工程咨询服务Ⅱ`），而本项目的 `primary_sector` 是同花顺行业名。
两套分类法**无法 100% 对齐**（实测完全相等 42% / 前缀 66% / 子串 68%，
剩 31 个是分类法本身的差异，不是截断造成的）。

因此采用 **前缀优先 + 子串兜底** 的宽松匹配，未命中则该票没有 peer（如实降级为中性分），
而不是硬套映射表。
"""

from __future__ import annotations

import dataclasses
from typing import Iterable, Optional

from dragon_quant.cache.data_cache import DataCache
from dragon_quant.models.types import MarketPeer

__all__ = [
    "MarketPeer", "PEER_POOL_KEY", "PEER_POOL_NS", "BATCH", "MIN_NAME",
    "match_sector", "peers_in_sector", "fived_sample",
    "build_market_peers", "load_or_build", "to_json_obj",
]

# 缓存键：供 scorer 以「只读 cache」的方式消费（评分器不发请求）
PEER_POOL_KEY = "__meta__:market_peers"
# 交易日磁盘缓存命名空间，避免跨日串用
PEER_POOL_NS = "market_peers"
# 腾讯批量行情每批代码数（实测 60 稳定）
BATCH = 60
# 行业名匹配的最短长度
MIN_NAME = 2
# 涨停池标签的截断长度（实测 96 个取值里 68 个恰好 4 字；`汽车零部`/`工程咨询` 均由此而来）
TRUNC_LEN = 4


def match_sector(peer_label: str, sector_name: str) -> bool:
    """涨停池行业标签 vs 本项目行业名：前缀优先 + 子串兜底。

    三类真实情形（实测）：
      - 完全相等：`半导体` == `半导体`
      - 池标签被截断到 4 字：`汽车零部` ← `汽车零部件`、`工程咨询` ← `工程咨询服务Ⅱ`
      - 两套分类法都有但名字不同：东财 `油服工程` vs 同花顺无对应 → 如实不匹配

    规则：
      1. 任一为空 → 不匹配。
      2. **标签短于 `TRUNC_LEN`(4)** → 可能是完整真名（`电力`/`水泥`/`半导体`），
         此时前缀匹配会误伤（`电力` 会匹到 `电力设备`），故**只接受完全相等**。
      3. 标签长度 ≥ 4 → 取两侧较短长度比前缀（等价于方向无关的截断匹配）。

    已知近似：若两个不同行业的完整名都以同一 4 字开头（如 `房地产开` 同时对应
    `房地产开发` 与 `房地产服务` —— 后者真名只有 5 字、截断后是 `房地产服`），
    会把它们归为同一组。这是分类法差异下的可接受近似；测得 68/96 个标签恰好 4 字，
    其中绝大多数是唯一前缀。
    """
    a = (peer_label or "").strip()
    b = (sector_name or "").strip()
    if not a or not b:
        return False
    if len(a) < TRUNC_LEN or len(b) < MIN_NAME:
        return a == b
    n = min(len(a), len(b))
    return a[:n] == b[:n]


def peers_in_sector(pool: Iterable[MarketPeer], sector_name: str,
                    exclude_code: str = "") -> list[MarketPeer]:
    return [p for p in pool
            if p.code != exclude_code and match_sector(p.sector, sector_name)]


def fived_sample(pool: Iterable[MarketPeer], sector_name: str,
                 self_code: str, self_fived: float) -> tuple[list[float], int]:
    """返回 (样本, 池内同行业总数)。

    样本 = 同行业 peer 里有真实 5 日涨幅的 + 自身（去重自身）。
    """
    peers = peers_in_sector(pool, sector_name)
    vals = [p.fived_pct for p in peers if p.fived_pct is not None]
    if self_fived is not None and self_code not in {p.code for p in peers}:
        vals.append(self_fived)
    return vals, len(peers) + (0 if self_code in {p.code for p in peers} else 1)


# ────────────────────────────────────────────
# 构建（编排层调用；scorer 只读缓存）
# ────────────────────────────────────────────

def build_market_peers(trade_date: str, codes_hint: Optional[list[str]] = None,
                       logger=None) -> list[MarketPeer]:
    """拉取 `trade_date` 当日的全市场涨停股 + 5 日涨幅。

    数据来源：
      - 东财涨停池 `getTopicZTPool`（1 请求 = 1 天，只有最近约 15 个交易日有数据）
      - 腾讯 gtimg 批量行情 f[63] = 5 日涨幅（每 60 只 1 请求，实测与日K一致到 0.01pp）

    失败时返回 `[]`（调用方降级回候选池口径），不抛异常 —— peer 池只是口径增强，
    不该让整轮扫榜失败。
    """
    try:
        rows = _fetch_zt_pool(trade_date, logger=logger)
    except Exception as e:
        print(f"  ⚠️ 涨停池获取失败，peer 池降级: {e}", flush=True)
        return []
    if not rows:
        return []

    code2fived = _fetch_fived([r["code"] for r in rows], logger=logger)
    peers = []
    for r in rows:
        peers.append(MarketPeer(
            code=r["code"], name=r.get("name", ""), sector=r.get("sector", ""),
            board_count=int(r.get("board_count") or 1),
            fived_pct=code2fived.get(r["code"]),
            first_seal=str(r.get("first_seal") or ""),
            turnover=r.get("turnover"), seal_fund=r.get("seal_fund"),
        ))
    hit = sum(1 for p in peers if p.fived_pct is not None)
    print(f"  📊 全市场 peer 池：{len(peers)} 只涨停股，"
          f"其中 {hit} 只有 5 日涨幅", flush=True)
    return peers


def _fetch_zt_pool(trade_date: str, logger=None) -> list[dict]:
    """东财涨停池。trade_date 为 ISO `YYYY-MM-DD`。"""
    import json
    import urllib.request

    ymd = trade_date.replace("-", "")
    url = ("https://push2ex.eastmoney.com/getTopicZTPool?"
           "ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt"
           f"&Pageindex=0&pagesize=300&sort=fbt:asc&date={ymd}")
    req = urllib.request.Request(url, headers={
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0 Safari/537.36"),
        "Referer": "https://quote.eastmoney.com/",
    })
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    pool = ((data or {}).get("data") or {}).get("pool") or []
    out = []
    for r in pool:
        code = r.get("c") or ""
        if not code:
            continue
        out.append({
            "code": code, "name": r.get("n", ""), "sector": r.get("hybk", ""),
            "board_count": r.get("lbc", 1),
            "first_seal": str(r.get("fbt", "")).zfill(6),
            "turnover": r.get("hs"), "seal_fund": r.get("fund"),
        })
    return out


def _fetch_fived(codes: list[str], logger=None) -> dict[str, float]:
    """腾讯批量行情取 5 日涨幅（f[63]）。分批，单批失败不影响其它批次。"""
    import urllib.request

    from dragon_quant.providers.tencent import _gtimg_codes

    out: dict[str, float] = {}
    for i in range(0, len(codes), BATCH):
        batch = codes[i:i + BATCH]
        url = "https://qt.gtimg.cn/q=" + _gtimg_codes(batch)
        req = urllib.request.Request(url, headers={
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/147.0 Safari/537.36"),
            "Referer": "https://gu.qq.com/",
        })
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("gbk")
        except Exception as e:
            print(f"  ⚠️ 腾讯 5 日涨幅批次 {i//BATCH} 失败: {e}", flush=True)
            continue
        for line in raw.strip().split(";"):
            if "=" not in line:
                continue
            f = line.split("=", 1)[1].strip().strip('"').split("~")
            if len(f) < 64:
                continue
            try:
                out[f[2]] = float(f[63])
            except (ValueError, IndexError):
                continue
    return out


def load_or_build(cache: DataCache, trade_date: str, logger=None,
                  allow_fetch: bool = True) -> list[MarketPeer]:
    """先读缓存，未命中再构建并写盘（按交易日命名空间）。"""
    if not trade_date:
        return []
    cached = cache.load_for_trade_date(PEER_POOL_KEY, trade_date,
                                       namespace=PEER_POOL_NS)
    if cached:
        return cached
    if not allow_fetch:
        return []
    peers = build_market_peers(trade_date, logger=logger)
    if peers:
        cache.set_for_trade_date(PEER_POOL_KEY, peers, trade_date,
                                 namespace=PEER_POOL_NS)
    return peers


def to_json_obj(peers: list[MarketPeer]) -> list[dict]:
    return [dataclasses.asdict(p) for p in peers]
