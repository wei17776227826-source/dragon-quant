"""scorers.leadership — 领涨性 (25%)。

txt："龙头通常是板块里连板数量最多、涨幅最大的股票，对小弟在空间上有领涨优势"。
两个子因子：连板最多 BOARD_W + 5日涨幅最大 PCT_W（权重见 registry，30/70）。
评分器只消费当日数据：board_count / fived_pct 由 Phase C 写入 Candidate。

## 两个样本口径

1. **首选：全市场同行业涨停股**（`dragon_quant.peers`，由编排层放进缓存）。
   `s_pct` 要算「5 日涨幅在板块内的分位」。旧实现取**入选候选池**，
   但候选池每天只有 top-N（约 5 只），按行业分组后中位仅 1 只
   → `desc_rank_score` 在 n<2 时返回 0 → 该子分**恒为 0**，
   `leadership` 退化成 `s_board × BOARD_W`，硬门槛 40 在 98.5% 样本上不触发。
   实测「有 peer 可排名（n≥2）」的比例：候选池口径 **4/50 = 8%**
   → 全市场口径 **350/551 = 64%**。

2. **兜底：候选池**（涨停池取不到时，如超出东财约 15 个交易日的历史深度）。
   此时无法给出可信分位，`s_pct` 取中性分 `PCT_NEUTRAL` 并在 details 里
   以 `degraded=True` / `peer_source="candidate"` 如实暴露，不再静默给 0。

> ⚠️ **口径修复 ≠ 预测力提升**。第三轮实测：即使在全市场 peer 池里，
> 「板块内 5 日涨幅分位」与可执行收益仍无稳健关系（rho≈0，
> 见 `review/评分有效性分析-第三轮-修正与尾部.md`）。这里的价值是
> 「不再恒为 0、并如实给出分位与样本量」，不是「变得能预测」。
"""

from __future__ import annotations

from typing import Optional

from dragon_quant.cache.data_cache import DataCache
from dragon_quant.models.types import Candidate, ScoreResult
from dragon_quant.scorers import registry as R
from dragon_quant.scorers.base import clip, desc_rank_score

DIM = "leadership"
WEIGHT = R.DIM_WEIGHTS[DIM]


def score(code: str, cache: DataCache, primary_sector: str = "",
          candidate_pool: Optional[list[Candidate]] = None,
          **kwargs) -> ScoreResult:
    self_cand = _find_candidate(code, candidate_pool)
    board_count = self_cand.board_count if self_cand else 0
    fived_pct = self_cand.fived_pct if self_cand else 0.0

    peers = _market_peers(cache)
    if peers:
        peer_source = "market"
        pct_sample = _market_fived_sample(peers, primary_sector, code, fived_pct)
        board_max = _market_board_max(peers, primary_sector, board_count)
    else:
        peer_source = "candidate"
        # 候选池兜底：样本太小，分位不可信（见模块 docstring）
        pct_sample = _peer_fived(primary_sector, candidate_pool)
        board_max = _candidate_board_max(primary_sector, candidate_pool,
                                         board_count)

    # ── 连板最多 BOARD_W：与板块内最高连板对比 ──
    s_board = clip(100.0 - (board_max - board_count) * R.BOARD_DECAY)

    # ── 5日涨幅最大 PCT_W ──
    if peer_source == "candidate":
        if fived_pct not in pct_sample:
            pct_sample = pct_sample + [fived_pct]
    n_pct = len(pct_sample)
    degraded = n_pct < 2
    if degraded:
        # 无法排名 → 中性分，不再平白给 0（原实现 n<2 返回 0 = 惩罚）
        s_pct, rank = R.PCT_NEUTRAL, None
    else:
        s_pct, rank, _ = desc_rank_score(fived_pct, pct_sample)

    total = clip(s_board * R.BOARD_W + s_pct * R.PCT_W)
    gap = board_max - board_count
    return ScoreResult(
        dim=DIM, score=round(total, 2), weight=WEIGHT,
        details={
            "s_board": round(s_board, 2), "board_count": board_count,
            "b_max": board_max,
            "s_pct": round(s_pct, 2), "fived_pct": round(fived_pct, 2),
            "pct_rank": rank, "pct_n": n_pct, "degraded": degraded,
            "peer_source": peer_source,
            # ── s_board 新增校验：BOARD_DECAY 线性扣分是否与实际落差一致 ──
            # `is_board_max` 是该子分唯一真正想表达的语义（是否板高龙头）；
            # `board_gap` 是原始落差，便于回测里检验 10 分/板 的斜率是否合理。
            "is_board_max": gap <= 0,
            "board_gap": gap,
        },
    )


def _market_peers(cache) -> list:
    """读编排层注入的全市场 peer 池；没有则返回空（评分器不发请求）。"""
    if not R.USE_MARKET_PEERS:
        return []
    from dragon_quant.peers import PEER_POOL_KEY

    peers = cache.get(PEER_POOL_KEY) if cache else None
    return list(peers) if peers else []


def _market_fived_sample(peers, sector, code, self_fived) -> list[float]:
    """全市场同行业涨停股的 5 日涨幅样本（含自身，去重）。"""
    from dragon_quant.peers import peers_in_sector

    same = peers_in_sector(peers, sector, exclude_code=code)
    vals = [p.fived_pct for p in same if p.fived_pct is not None]
    vals.append(self_fived)
    return vals


def _market_board_max(peers, sector, self_board) -> int:
    from dragon_quant.peers import peers_in_sector

    same = peers_in_sector(peers, sector, exclude_code="")
    return max([self_board] + [p.board_count for p in same])


def _find_candidate(code, pool) -> Optional[Candidate]:
    for c in (pool or []):
        if c.code == code:
            return c
    return None


def _candidate_board_max(sector, pool, self_board) -> int:
    peers = [c.board_count for c in (pool or []) if _same_sector(c, sector)]
    return max([self_board] + peers) if peers else self_board


def _peer_fived(sector, pool) -> list[float]:
    return [c.fived_pct for c in (pool or []) if _same_sector(c, sector)]


def _same_sector(cand: Candidate, sector: str) -> bool:
    if not sector:
        return True
    return cand.primary_sector == sector or sector in (cand.concepts or [])
