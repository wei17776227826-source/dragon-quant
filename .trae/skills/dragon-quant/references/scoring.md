# 五维「识别真龙」评分算法详解

> 全部阈值定义在 `scorers/registry.py`（92 行）。**改算法前先确认常量在 registry 里而不是硬编码在算法文件里** —— 这是本项目的强制约定。
> 聚合入口：`scorers/aggregator.py:30 evaluate()`。

## 0. 聚合：门槛 + 加权两段式

```python
# aggregator.py
_SCORERS = {drive, leadership, anti_drop, liquidity, absorption}   # :19
_HARD_DIMS = ("drive", "leadership", "anti_drop", "liquidity")     # :27  ← absorption 不在其中

# Step 1 硬门槛：任一 < floor → 一票否决
# Step 2 加权   ：composite = Σ dim.score × DIM_WEIGHTS[dim]
```

| 维度 | `DIM_WEIGHTS` | `DIM_FLOORS` |
|---|---|---|
| `drive` 带动性 | **0.30** | 40.0 |
| `leadership` 领涨性 | **0.25** | 40.0 |
| `anti_drop` 抗跌性 | **0.15** | 35.0 |
| `liquidity` 流动性 | **0.20** | 35.0 |
| `absorption` 资金承接 | **0.10** | **无门槛** |

- 被否决者 `reject_reason = f"{dim}={score:.1f} < floor {floor:.0f}"`（**只记第一个**卡住的维，按 `_HARD_DIMS` 顺序）。
- `rank_verdicts()`（`:68`）：仅对 `is_true_dragon=True` 者按 `composite` 降序赋 `rank`；被否决者 `rank=None`。
- **异常兜底**（`:46-49`）：单维抛异常 → 该维 `ScoreResult(score=50.0, details={"error": ...})`，**不影响其他维**。
  → 排查时：若某维 `details` 里出现 `error`，是算法炸了；若某维**恒为某个中性常数**，更可能是 Phase D 没预填 cache 键。

---

## 1. 带动性 `drive`（30%）

> 文案："它一涨停整个板块的小弟全都跟风高潮 / 谁最先涨停并稳定封死，同时看同板块是否跟随拉升"。**仅当日盘面。**

`drive.py:36` → `s = clip(s_early×.40 + s_lead×.35 + s_voice×.25)`

| 常量 | 值 | 含义 |
|---|---|---|
| `EARLY_W` / `LEAD_W` / `VOICE_W` | .40 / .35 / .25 | 三子因子权重 |
| `LIMIT_UP_PCT` | 9.9 | 涨停判定阈值（%） |

### ① 封板最早 `s_early`（`drive.py:47`）
- 取**同板块当日涨停股池**（`sector:components` ∩ `quotes:batch` 中 `pct ≥ 9.9`，并补入本股）。
- 对池内每只票用其 1 分K 求**首次封死涨停的分钟** `_first_seal_minute`（`bar.close ≥ limit_up − eps`，`eps = limit_up×0.001`，`:84`）。
- 按封板时点升序排名 → `s = (1 − rank/n) × 100`（越早越高）。
- 池内只有自己 → **100 分**（`:75`）。
- **本股未封板或无 1 分K → 0 分**（`:61-66`，`details.sealed=False`）。
- 依赖 `Quote.limit_up > 0` 才能定位涨停价。

### ② 带动板块 `s_lead`（`drive.py:99`，脉冲-跟随因果检测）
- 轴对齐：`gain_curve` 取归一化涨幅 `g = pct/100`（前向填充）。
- **识别个股拉升脉冲**（`:111-123`）：滑窗 `THRUST_WIN=3` 分钟内 `Δg ≥ THRUST_PCT/100 = 3%`；且与上一个脉冲间隔 > 3 分钟；**开盘跳空 `g[0] ≥ 3%` 也算一个脉冲**。
- 对每个脉冲起点 `t0`：板块跟随振幅 `dh_b = max(g_b[t0+1..t0+LEAD_FOLLOW_BARS]) − g_b[t0]`，`LEAD_FOLLOW_BARS=3`。
- **因果判定**：`dh_b ≥ SECTOR_FOLLOW_PCT/100 = 0.3%` **且板块未抢跑**（`g_b[t0] − min(前3分钟 g_b) < 0.3%`）→ `n_lead += 1`；跟随达标但**抢跑**了 → 记 `n_follow += 1`。
- 另检测"板块先拉、个股随后跟"的被动跟随 `_detect_follow_events`（`:190`）→ 累加进 `n_follow`。
- **打分**（`:151-157`）：
  - `n_lead == 0` → **0 分**（纯跟风票，`follow` 不再扣分，`suspect_follower=True`）。
  - 否则 `base = LEAD_BASE(70) + (n_lead−1) × LEAD_STEP(10)`，`penalty = min(n_follow × FOLLOW_PENALTY(20), 100)`，`s = clip(base − penalty)`。
- **整体领先 bonus**（`:159-162`）：时滞互相关 `_corr_bonus` > `CORR_TH=0.5` 且 `n_lead ≥ 1` → `+ CORR_BONUS=10`。
- 缺个股或板块 1 分K → **中性 40 分** + `degraded=True`（`:101`）。

### ③ 板块共鸣 `s_voice`（`drive.py` 第三子因子）
- 板块内**涨停家数占比**（满分 `VOICE_FULL=0.10`，子权重 `VOICE_LIMIT_W=0.6`）
  + **强势家数占比**（涨幅 > `FOLLOW_PCT=3.0%`，满分 `FOLLOW_FULL=0.30`，子权重 `VOICE_STRONG_W=0.4`）。

---

## 2. 领涨性 `leadership`（25%）

> 文案："龙头通常是板块里连板最多、涨幅最大的股票"。

`s = clip(s_board×.30 + s_pct×.70)`

| 常量 | 值 |
|---|---|
| `BOARD_W` / `PCT_W` | **.30 / .70**（原 .50/.50） |
| `BOARD_DECAY` | 10.0 —— 每比板块最高连板少 1 板扣 10 分 |
| `PCT_NEUTRAL` | **50.0** —— 无法排名（n<2）时 `s_pct` 的中性分 |
| `USE_MARKET_PEERS` | True —— 是否用全市场 peer 池（False = 退回旧候选池口径） |

- **连板最多**：`b_max = max(自身, 同行业 peer 的 board_count)` → `s_board = clip(100 − (b_max − board_count) × 10)`。
  details 另带新校验字段 `is_board_max`（是否板高龙头）与 `board_gap`（原始落差）。
- **5日涨幅分位**：样本取 **当日全市场同行业涨停股**（`dragon_quant/peers.py`，编排层放进缓存
  `__meta__:market_peers`），用 `desc_rank_score` = `(1 − r/n) × 100`。
  - 取不到 peer 池时**降级回候选池口径**，`details.peer_source` 标 `"candidate"`。
  - `n < 2` → `degraded=True` 且 `s_pct = PCT_NEUTRAL`（**不再返回 0**）。
- `board_count` / `fived_pct` **由 orchestrator Phase C 写入** `Candidate`，评分器自己不算。

> ✅ **2026-09 已修**：原 peer 池取「候选池」（每天 top-N 约 5 只），按行业分组后**中位仅 1 只**，
> 于是 `s_pct` 大面积降级为 0，`leadership` 退化为 `s_board×W`（`s_board` 中位 100）→ 恒等于 50，
> 硬门槛 40 在 **98.5% 样本上不触发** → 该维度在实盘里不提供信息。
> 改用「当日全市场同行业涨停股」后，「有 peer 可排名（n≥2）」的样本 **8% → 19%**（概念分组）
> / 行业分组 **48%**（同一口径对比，别把概念口径的现状和行业口径的改造混着比）。
>
> 🔴 **三轮实测的最终结论（满样本 60 个交易日 / 3864 行）：`s_pct` 与 `s_board` 都无预测力。**
>
> | 持有 | `s_pct` | `s_board` | 连板数 | 5日涨幅 |
> |------|---------|-----------|--------|---------|
> | 1 日 | +0.003 (p=0.87) | −0.017 (p=0.30) | +0.017 (p=0.30) | +0.001 (p=0.97) |
> | 2 日 | −0.023 (p=0.16) | −0.016 (p=0.33) | −0.011 (p=0.49) | −0.049 (**p=0.002**) |
> | 3 日 | −0.024 (p=0.15) | −0.015 (p=0.35) | −0.025 (p=0.13) | −0.064 (**p=0.000**) |
>
> - ⚠️ **唯一稳定显著的是原始 5 日涨幅，但符号为负**（弱均值回归），
>   与 `s_pct` 的设计意图**方向相反** —— 要用就该**反向**用。
> - ⚠️ 现行 .30/.70 权重的理由只是 `corr(fived_pct, board_count)=+0.72`（等权 = 同一信息计两遍），
>   **不是**「提升有效性」。
>
> 🚩 **踩过的坑（同一份数据上给过三个相反方向）**：
> - 第二轮报的「`s_pct` 去 beta rho=+0.456 显著」→ **伪影**：那是「限定 peer≥5」引入的样本内生性
>   （"同行业涨停股≥5只"只在 4 天发生过，2 天的 14 个观测撑起整个正号）。
> - 第三轮早期报的「策略优势在尾部、再涨停 2.4~3.9 倍」→ **伪影**：40 行/8 天，满样本只有 1.3 倍。
> - 东财行业分组给出的 `s_pct` 1 日 +0.126 (p=0.000) → **伪影**：只覆盖 14 天，
>   「前半样本天数=0」无法分半验证，符号还随持有期翻转（1 日 +0.126 → 9 日 −0.097）。
>
> 🔴 **红线**：**样本 < 约 1000 行 / 50 个交易日时，不要下因子有效性结论。**
> 判断选股能力要用 **`alpha = 标的均值 − 同日全池均值`**（逐日配对）；
> **逐日去均值后再求全局均值恒等于 0，是同义反复**。
> 完整分析与复现脚本见 `review/评分有效性分析-第三轮-修正与尾部.md` §7。

---

## 3. 抗跌性 `anti_drop`（15%）

> 文案："大盘跳水时它能横盘稳住，大盘一旦企稳它第一个起飞"。**双基准**。

`anti_drop.py:39` → `total = clip(s_market×.60 + s_sector×.40)`

| 常量 | 值 |
|---|---|
| `MARKET_W` / `SECTOR_W` | .6 / .4（大盘 000001 基准 / 板块基准） |
| `HOLD_W` / `REBOUND_W` | .6 / .4（单基准内部：横盘稳住 / 率先起飞） |
| `DIP_TH` / `DIP_WIN` | −0.5% / 3 分钟（跳水段判定） |
| `REBOUND_LEAD_BARS` | 3 |
| `REBOUND_LEAD_W` / `REBOUND_AMP_W` | .6 / .4 |
| `ANTIDROP_NEUTRAL` | **65.0**（无跳水段时的中性分） |

- 个股 1 分K 缺失 → **直接中性 65 分**（`:29-31`）。
- **跳水段识别** `_dip_segments`（`:107`）：滑窗 3 分钟内基准净跌幅 `< −0.5%` 的连续分钟合并为段 `[a, b]`，`b` = 段内最低点。
- **横盘稳住** `s_hold`（`:60-86`）：每个跳水段按**基准跌幅加权**平均：
  `d_x = g_x[a] − g_x[b] > 0`（基准跌幅），`d_s = g_s[a] − g_s[b]`（个股同期跌幅）
  → `ratio = d_s / d_x`，`s_hold_seg = clip((1 − ratio) × 100)`（个股跌得比基准少 → 分高；跟跌一样多 → 0）
  → 加权 `s_hold = Σ(s_hold_seg × d_x) / Σ d_x`。
- **率先起飞** `_rebound`（`:145`）：取**最深**跳水段的底 `b`：
  - 早见底：在 `[b−3, b+3]` 窗口找个股最低点 `tb_s` → `lead = clip(b − tb_s, 0, 3)`（个股更早见底 = 领先）
  - 反弹幅度：`b` 后 3 根内回升幅度比 `amp = clip(up_s / up_x, 0, 2)`
  - `s_rebound = clip((lead/3)×100×.6 + (amp/2)×100×.4)`
- **无跳水段** → 该基准记 `{"no_dip": True}` 并返回中性 65（`:57-58`）。
- **两个基准都 degraded** → 总分取中性 65（`:36-37`）。
- **无数据不是 0 分而是 65 分** —— 排查"抗跌分总是 65"时先看是否真的没有跳水段。

---

## 4. 流动性 `liquidity`（20%）

> 文案："没有换手、全是一字板顶板的装死走不远"。

`s = clip(s_turnover×.50 + s_seal×.50)`（`liquidity.py:63`）

| 常量 | 值 |
|---|---|
| `TURNOVER_W` / `SEAL_W` | .5 / .5 |
| `TO_ABS_W` / `TO_REL_W` | .5 / .5（换手绝对分 / 板块内相对分） |
| `TURNOVER_FULL` | 15.0%（换手绝对分满分阈值） |
| `SEAL_STRENGTH_W` / `SEAL_STABLE_W` | .5 / .5（封单强度 / 封板稳定性） |
| `SEAL_STRENGTH_REF` | **0.3**（`bid1_volume / volume` 满分阈值） |

- **换手充沛度**：`s_to_abs = clip(turnover_rate / 15 × 100)`；`s_to_rel` = 板块成分股换手降序分位。
- **封单强度** = `Quote.bid1_volume ÷ Quote.volume`（`liquidity.py:44`）→ `clip(strength / 0.3 × 100)`。
  - **单位铁律**：两者同为腾讯 gtimg「**手**」（`f[10]` / `f[36]`），**禁与雪球成交量(股)混用**（会差 100 倍）。
  - 已涨停但无盘口 → 近似 **60 分** + `degraded`；未涨停 → 0 分。
- **封板稳定性** `_count_open`（`:84`）：统计当日 1 分K 中"触及涨停价后回落"的次数（容差 `limit_up×0.001`）：`0 次 → 100`，`≤2 次 → 60`，否则 **20**。1 分K 缺失 → 中性 **60** + `degraded`。
- **不设一字板惩罚**（设计决定，别"优化"掉）。

---

## 5. 资金承接 `absorption`（10%，**不否决**）

> 补充盘面证据：市场调整时其他板块资金是否被**虹吸**到目标板块。回看 **10 个交易日**。

| 常量 | 值 | 含义 |
|---|---|---|
| `ABS_WINDOW` | 6 | 滑动窗口（5分K 根数 = 30 分钟） |
| `ABS_TARGET_MIN_UP` | 0.003 | 目标板块窗口涨幅下限 |
| `ABS_TARGET_MIN_YANG` | 4 | 目标板块窗口最少阳线数 |
| `ABS_DROP_TH` | −0.003 | 其他板块"跳水"阈值 |
| `ABS_MIN_AFFECTED` | 2 | 最少受影响板块数 |
| `ABS_MAX_DRAWDOWN_RATIO` | 0.3 | 目标板块窗口回撤比例上限 |
| `ABS_MAX_TIME_DIFF_MS` | 600_000 | 跳水→拉升最大时间差（10 分钟） |
| `ABS_MAX_TRADE_DAYS` | 10 | 回看交易日数 |
| `ABS_INTENSITY_W` / `ABS_BREADTH_W` / `ABS_SUSTAIN_W` | .40 / .20 / .40 | 事件三维 |
| `ABS_INT_TARGET_REF` / `ABS_INT_FLIGHT_REF` | 2.0 / 5.0 | 拉升 / 出逃规模满分参考 |
| `ABS_MULTI_BONUS_STEP` / `_CAP` | 5 / 15 | 多事件加分 |
| `ABS_BUCKET_MS` | 300_000 | 5 分钟 bucket |
| `ABS_NEUTRAL` | **50.0** | 无信号/数据不足中性分 |

**事件判定**（`absorption.py:71 _detect_events`，全部条件须同时满足）：
1. 目标板块 6 根窗口涨幅 `> 0.3%`；
2. 窗口内**阳线 ≥ 4** 根；
3. 至少 **2 个**其他板块同期或**前一根**窗口跌幅 `< −0.3%`（"出逃"）；
4. 目标板块窗口回撤比 `≤ 0.3`；
5. 存在"跳水根"且**跳水时点 ≤ 目标板块首次拉升根**，且**同一自然日**内、时差 `≤ 10 分钟`。

**事件打分**（`:170 _score_event`）：
```
intensity = [min(target_pct/2.0, 1)×100]×.5  +  [min(|均跌%|×出逃数/5.0, 1)×100]×.5   ← 正向口径
breadth   = min(出逃数 / max(sector_universe, 10), 1) × 100
sustain   = (1 − drawdown_ratio) × 100
score     = intensity×.40 + breadth×.20 + sustain×.40
```
**最终分** = `min(best_event_score + min((事件数−1)×5, 15), 100)`；无事件 → `ABS_NEUTRAL=50`。

**回退语义**（`_fallback`，`:64`，都返回 50 + `fallback_reason`）：
`未指定主板块` / `目标板块5分K不足`（`< ABS_WINDOW`）/ `无其他板块5分K数据` / `暂无显著跨板块资金虹吸信号`。

> 🚩 **口径纠错**：v2 的强度是**正向**口径（出逃规模越大 **且** 拉升越高 → 分越高）。历史 bug 是反向的，已在 AGENTS.md 记录。

---

## 6. 共享工具（`scorers/base.py`）

| 函数 | 行 | 语义 |
|---|---|---|
| `clip(x, lo=0, hi=100)` | `:29` | 截断到 [0,100] |
| `align_1min(bars)` | `:33` | 按 `ts // 60_000` 索引 |
| `common_minute_axis(*lists)` | `:38` | 多序列 1分K 的**公共分钟轴**（并集，升序） |
| `gain_curve(bars, axis)` | `:50` | 归一化涨幅 `g = KBar.pct / 100`，按轴对齐 + 前向填充，轴起点前填 `None` |
| `desc_rank_score(value, sample)` | `:69` | `(1 − r/n) × 100`；**n ≤ 1 → 0** |
| `pre_close_of(bars)` | `:83` | 首根 `open`（≈昨收），无数据 → 0 |

**两条历史修复（别回退）**
1. `gain_curve` **必须用 `KBar.pct`**，不能用"首分钟价当昨收"（高开股量级会被压缩）。
2. `leadership` 的涨幅分位样本**必须取涨停股**（全市场同行业优先，降级才用候选池），
   不能用成分股（`StockInfo.five_day_return` 只有当日拉过日K的票是真实值，其余默认 0 会污染分位）。
3. **新增 cache 键 `__meta__:market_peers` 的预填位置**：`orchestrator._load_market_peers()`，
   在 Phase E 打分之前；取不到就降级，**不得让 peer 池失败导致整轮扫榜失败**。
4. `_market_board_max` 用 `exclude_code=""`（要含自身算板块最高连板），
   而 `_market_fived_sample` 用 `exclude_code=code` 后**手动 append 自身**（避免重复计自身）。

## 7. 调参速查流程

1. 想改权重/门槛 → 只动 `scorers/registry.py` 的 `DIM_WEIGHTS` / `DIM_FLOORS`。
2. 想改某维内部阈值 → 同样只动 registry（算法文件只引用 `R.XXX`）。
3. 改完跑 `tests/test_scorers.py`（含各维与聚合的断言）。
4. **同步**：若权重/门槛语义变化影响对外说明 → 更新 `AGENTS.md` + `README.md`（铁律 2）。
5. 若引入了新的 cache 键 → 必须同时改 `orchestrator.py` Phase D 预填（铁律：评分器不发网络请求）。
