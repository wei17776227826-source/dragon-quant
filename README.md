# dragon-quant 🐉

**龙头战法量化筛选系统** — A 股涨停板龙头识别工具

基于同花顺、雪球、腾讯三大公开数据源，对涨停候选股进行多维量化评分，自动识别市场龙头；同时提供日志查询、SQLite 持久化、龙头回测、Web UI（H5，唯一的图形界面）可视化与盘中买入信号监测能力。

当前主流程使用**五维「识别真龙」评分体系**：带动性 30% / 领涨性 25% / 抗跌性 15% / 流动性 20% / 资金承接 10%，采用**门槛 + 加权两段式聚合**（四大特征任一低于门槛即一票否决，资金承接不否决仅加权贡献）。设计哲学：龙头不是预判出来的，是「识别」出来的。详见仓库内《评分器Refactor.md》。

> 为兼容历史数据，SQLite 物理表继续沿用 `*_v2`（如 `dragons_v2` / `scans_v2`），`scan_v2` 命令保留为隐藏兼容别名，行为等同 `scan`。旧 `*_v1` 表不再由主流程写入，仅可通过显式 `--source v1` 查询历史记录。

> 板块口径采用同花顺**行业板块**（`thshy`/`hyzjl`，约 90 个真实行业，code 为 881xxx）。

## 📊 龙头回测成绩单（历史样本）

> 入选后第一个非一字板日以最低价买入；最大收益按收益观察窗口统计，最大回撤按「买入日至最大收益出现日」窗口统计。卖出日记录最大收益出现日，卖出价记录该日最高价（理论最优卖点）。

| 排名 | 代码 | 名称 | 入选日 | 综合分 | 买入日 | 买入价 | 卖出日 | 卖出价 | 最大收益% | 最大回撤% |
|------|------|------|--------|--------|--------|--------|--------|--------|-----------|-----------|
| 1 | 002552 | 宝鼎科技 | 2026-05-22 | 77.8 | 2026-05-25 | 41.02 | — | — | +51.37 | +0.00 |
| 2 | 000636 | 风华高科 | 2026-05-22 | 83.0 | 2026-05-26 | 40.18 | — | — | +50.72 | +0.00 |
| 3 | 600172 | 黄河旋风 | 2026-05-22 | 75.1 | 2026-05-25 | 11.16 | — | — | +43.91 | +0.00 |
| 4 | 000725 | 京东方Ａ | 2026-05-21 | 77.5 | 2026-05-22 | 4.47 | — | — | +36.24 | +0.00 |
| 5 | 603989 | 艾华集团 | 2026-05-22 | 81.1 | 2026-05-25 | 29.00 | — | — | +32.48 | +0.00 |
| 6 | 002579 | 中京电子 | 2026-05-26 | 62.2 | 2026-05-27 | 15.99 | — | — | +29.83 | +0.00 |
| 7 | 002585 | 双星新材 | 2026-05-22 | 72.4 | 2026-05-25 | 9.62 | — | — | +22.66 | +0.00 |
| 8 | 002975 | 博杰股份 | 2026-05-25 | 79.4 | 2026-05-26 | 125.00 | — | — | +21.55 | -5.60 |
| 9 | 600707 | 彩虹股份 | 2026-05-21 | 82.8 | 2026-05-22 | 10.57 | — | — | +21.38 | +0.00 |
| 10 | 002952 | 亚世光电 | 2026-05-21 | 78.5 | 2026-05-22 | 28.80 | — | — | +17.15 | +0.00 |

## 安装

```bash
pip install dragon-quant
# 或从源码
git clone https://github.com/gitBingxu/dragon-quant.git
cd dragon-quant && pip install -e .

# Playwright（雪球 Cookie 自动获取所需）
playwright install chromium
```

## 快速开始

```bash
# 查看 Linux 风格帮助提示
dragon-quant -h
dragon-quant scan -h

# 五维「识别真龙」扫榜 — 找 top5 龙头
dragon-quant scan --top 5

# 强制执行（跳过交易时段拦截 + DB 缓存）
dragon-quant scan --force

# 龙头回测 + Web UI
dragon-quant review --ui
# 查看龙头回测面板（默认读取 dragons_v2）
dragon-quant review --ui-only
```

## 网页版（H5）— 手机也能看

扫榜 / 回测 / 数据查询 / 日志 / 存储 / 黑名单 / 盘中监测都在网页版（**H5 是唯一的图形界面**，桌面 Tk 版已删除），
**同一局域网内的手机、平板直接打开链接即可**：

```bash
# 仅本机浏览器访问
dragon-quant web

# 局域网可访问（自动生成访问令牌，并复用上次的令牌）
dragon-quant web --lan

# 指定端口与令牌
dragon-quant web --lan --port 8765 --token mysecret
```

Windows 用户也可以直接双击仓库根目录的 **`打开网页版.bat`**（等价于 `web --lan`）。

启动后终端会打印两个地址：

```
🐉 Web UI 已启动 → http://localhost:8765/?source=v2
📱 手机/平板（同一局域网）→ http://192.168.x.x:8765/?token=xxxxx
```

手机连同一个 Wi-Fi，把第二个地址照抄进浏览器即可；建议存成书签。

- 令牌保存在 `<数据目录>/h5_token.txt`，**重启服务不会变**，所以书签长期有效。
- 扫榜是长任务，页面会**实时滚动日志**并显示当前阶段（板块排行 → 候选筛选 → 连板高度 → 并发加载 → 五维打分 → 输出）。
- 页面上的「本机地址 / 局域网地址」在顶部状态区可直接看到，方便转发。

> ⚠️ **安全提醒**：局域网地址里带着令牌，**令牌等同于你数据库的读取与操作权限**，不要发到群里或公开场合。当前版本没有 HTTPS、也没有多用户隔离，**请勿直接暴露到公网**（需要外网访问请自行套一层带鉴权的反向代理或内网穿透工具）。

### 前置条件

板块数据用**同花顺**，**无需 Cookie**（curl + GBK 直取）。个股扫榜默认用雪球 Cookie；东财可在网页版 Cookie 页或命令行单独配置：

```bash
# 查看状态
dragon-quant data cookie-status

# 手动设置雪球 Cookie（推荐）
python3 -m dragon_quant.providers.cookie set --source xq --cookie 'xq_a_token=...; xq_is_login=1; u=...'

# 自动获取（需要 playwright）
dragon-quant data cookie-fetch          # 默认仅刷新雪球
dragon-quant data cookie-fetch --source eastmoney   # 东财 push2 + push2his

# 手动设置东财 Cookie（浏览器 DevTools 复制后）
dragon-quant data cookie-set --source em --cookie 'qgqp_b_id=...; ...'
dragon-quant data cookie-set --source em_his --cookie 'qgqp_b_id=...; ...'
```

Cookie 文件位置：`~/Library/Application Support/dragon-quant/cookies/{xueqiu,eastmoney}`

## CLI 命令大全

### `scan` — 扫榜

```bash
dragon-quant scan [--top 25] [--candidates 5] [--workers 2] [--force]
```

> 网页版扫榜页有两个页签：**扫榜结果**（候选股五维评分表）与 **市场指标**（指数 / 两市成交额 / 涨停情绪 / VIX 恐慌指数）。
> 市场指标的数据来自公开接口，页面上可直接点开原始来源核对：指数与成交额走腾讯 `qt.gtimg.cn`（零认证、带行情时间），
> 涨停家数走东财涨停池，VIX 走新浪 `hq.sinajs.cn`。后端 60 秒缓存、前端只做手动刷新；某项源失败只让那一张卡片降级。
> 涨跌家数（AD Ratio）与 TRIN **暂未接入** —— 板块口径会重叠、全市场逐股需 50+ 次请求，宁可少一个指标也不报假数。

> 所有策略页签都会叠加 **外围市场情绪**：纳指30%+道指15%+标普15%+日经15%+韩国KOSPI10%+恒生15% 的加权涨跌幅，分「热/偏暖/中性/偏冷/冰」五档，
> 悬停可看每个指数的涨跌与数据时间（美股是隔夜收盘）。外围只做仓位提示，不改变选股评分。

> 扫榜页第四个页签是 **核心反抽**：按淘股吧「挑战123456」的口径选股——
> 核心标的（60日涨幅+涨停次数+连板）→ 到均线位置（MA5/10/20/30 首次触碰）→
> 反抽空间（距20日高点回撤 8~25%）→ 底背离，给出「明日可关注/观察等位置/不建议」。
> **当日涨停的不给买点**（他不打板，等回踩）。只读展示，不构成投资建议。
> 默认优先走同花顺近5日涨停池与腾讯/新浪日K，东财和雪球仅作后置回退，避免行情源风控时反复报错。

> 扫榜页第三个页签是 **首板打板**：按「首板触板」策略选股（前置排除 ST/科创板 → 流通市值档 →
> 低位/放量/触板前成交额/时间档 五条件 → 炸板回封的通道B），并给出温度档与仓位纪律提示。
> **只读**：只列候选与条件判定，不推送、不下单。规则细节与数据口径见 `dragon_quant/board_scan.py`。

> 扫榜完成后会自动把本轮结果渲染成 **HTML 报告**保存到 `Save/YYYY-MM-DD.html`（如 `2026-10-12.html`）；同一天多次扫榜时按当天序号追加后缀，如 `2026-10-12-2.html`、`2026-10-12-3.html`（**互不覆盖**，每次扫榜都留一份）。报告是**自包含**的单文件（内联样式与脚本，双击即可离线打开），内容为扫榜结果表（代码/名称/综合分/真龙/连板/五维/板块/否决原因，支持只看真龙与点表头排序）＋ 底部可折叠的本轮日志与五维详细报告。**H5 与 CLI 共用同一套目录、命名规则与渲染器。**保存目录由 `DQ_SAVE_DIR` 指定，默认与数据目录同级。旧版 `.txt` 存档用的是不补零的 `2026.9.17.txt`，属历史存档、保留不动。

| 参数 | 默认 | 说明 |
|---|---|---|
| `--top` | 25 | 最终输出的候选股数量 |
| `--candidates` | 5 | 兼容参数；当前五维路径按每个领涨行业当日全部涨停股入池 |
| `--workers` | 2 | 并发线程数 |
| `--force` | - | 跳过交易时段拦截与 DB 缓存 |

`scan` 走五维「识别真龙」体系。输出包含：板块排行（领涨/领跌明细）、候选股列表、评分表格、自然语言详细报告，并自动持久化到 `~/Library/Application Support/dragon-quant/` 的 `*_v2` 表。`scan_v2` 仍可用于旧脚本兼容，但帮助文档不再展示。

### `blacklist` — 概念板块黑名单

拉取领涨/领跌板块时按子串过滤（行业板块切换后默认种子为空，按需维护）。

```bash
dragon-quant blacklist list
dragon-quant blacklist add "次新股"
dragon-quant blacklist remove "次新股"
```

### `review` — 龙头回测

```bash
dragon-quant review                       # 自动筛 5~20 交易日内 pending 票全回测
dragon-quant review --date 20260519 --top 5
dragon-quant review --date 20260519
dragon-quant review --force --date 20260519
dragon-quant review --ui                  # 回测后启动 Web UI（默认展示 dragons_v2）
dragon-quant review --ui-only --port 8765 # 仅看结果（默认 dragons_v2）

# 可执行口径（规则唯一、事前可执行；默认持有 2 日）
dragon-quant review --exit open_to_open --hold 2
dragon-quant review --exit open_to_close --hold 1 --entry close
```

`review` 默认读取/写回 `dragons_v2`；`--source v1` 仅用于查询和回测历史旧表。回测流程：从对应 `dragons_*` 表读 pending 龙头 → 找入选后第一个非一字板日（`high != low`）以最低价买入 → 算 `max_return_5d` / `max_return_hold_days` → 按买入日至峰值窗口算 `max_drawdown_5d` → 写回对应 DB 表。回测时对每只 pending 个股追加一段**量价分析**，结论写入独立的 `vpa_analysis` 表。

口径选项：`--exit {peak,open_to_open,open_to_close}`（默认 `peak`）· `--hold N`（默认 **2**）· `--entry {open,close}`。

> ⚠️ `peak` 是**理论最优、不可实现**（买当天最低、卖窗口最高），比可执行口径虚高约 13pp，
> 不能当预期收益。看真实可行性请用 `--exit open_to_open --hold 2`。
>
> 📌 回测结束会额外打印**尾部命中率**（涨幅 ≥3%/≥5%/≥9.8% 的比例），让均值之外的信息可见。
> 但它**不代表策略靠尾部赚钱** —— 扩样本后真龙与非真龙的尾部命中率差距只有 3~6pp。

### 盘中买入 — 实时监测（网页版）

网页版「盘中买入」页提供实时监测开关，默认关闭；只有手动打开开关后才会请求腾讯行情。输入 `YYYYMMDD` 后，系统只读取该日 `dragons_v2` 中 `is_true_dragon=1` 的股票：

- 集合竞价 `09:15-09:25` 每 5 秒检查。
- 连续竞价 `09:30-11:30`、`13:00-15:00` 按设置的秒数检查，默认 300 秒。
- 市场温度基于上证、深证、创业板、沪深300指数的实时涨跌幅生成，冰点/过热时暂停买入提示。
- 板块强度按同花顺行业排行与个股入库板块概念匹配。
- 达到策略条件后在页面上提示，并将信号追加写入 `Save/buy_signals_YYYY.M.D.txt`。
- 当前只产生买入观察信号，不自动下单；涨停或接近涨停不追价。

### `vpa` — 量价分析

```bash
dragon-quant vpa --code 600519 [--source xueqiu] [--days 60] [--no-save]
```

独立于评分体系的量价健康度验证模块，基于「多空博弈 + 量能验证」，内置 4 个插件式因子：量额灵敏度 / 趋势量价验证 / 突破放量验证 / 量价背离。输出健康度（0-100）+ 偏多/中性/偏空信号 + 判断依据，定位「验证器」而非买卖指令。

### `data` — 原子数据查询

```bash
dragon-quant data sector [--asc]                       # 行业板块涨/跌幅榜
dragon-quant data components --sector 881167           # 行业成分股（同花顺 6 位代码）
dragon-quant data kline --code 600172 [--days 20]      # 个股日 K
dragon-quant data minute --code 600172                 # 个股 1 分 K（分时）
dragon-quant data quote --code 600172                  # 实时行情
dragon-quant data batch-quote --codes 600172,000001    # 批量行情
dragon-quant data cookie-status                        # Cookie 状态
```

### `logs` / `storage` — 日志与数据管理

```bash
dragon-quant logs tail [-n 20]
dragon-quant logs --source v2 query [--date 20260513] [--category scorer:drive] [--level error] [--code 600172]
dragon-quant logs --source v2 summary
dragon-quant logs clear --days 7

dragon-quant storage status      # 存储状态
dragon-quant storage size        # 磁盘占用
dragon-quant storage clear --all # 清理全部
```

## Programmatic API

```python
import dragon_quant

result = dragon_quant.scan(top_n=5, candidates_n=5, workers=2)

# 返回 dict：
# {
#   "timestamp": "...", "elapsed_s": 38.2,
#   "sectors": {"up": [...], "down": [...]},
#   "ranking": [
#     {"code": "...", "name": "...", "concepts": [...], "board_count": 3,
#      "composite_score": 73.5,
#      "is_true_dragon": true, "reject_reason": null,
#      "dimensions": {"drive": {...}, "leadership": {...}, "anti_drop": {...},
#                     "liquidity": {...}, "absorption": {...}}}
#   ],
#   "report_text": "..."
# }
```

原子数据查询：

```python
from dragon_quant.data import (
    get_sector_ranking, get_sector_components,
    get_kline, get_minute_kline, get_quote, batch_get_quotes,
    cookie_status, fetch_cookies,
)

sectors = get_sector_ranking(asc=False)        # 行业涨幅榜
stocks = get_sector_components("881167")       # 行业成分股
kline = get_kline("600172", days=30)
quote = get_quote("600172")
```

## 评分体系

### 五维「识别真龙」

| 维度 | 权重 | 门槛 | 衡量（仅当日盘面，资金承接回看10日）|
|------|------|------|------|
| 带动性 | 30% | 40 | 封板最早 + 带动板块（脉冲-跟随因果检测）+ 板块共鸣 |
| 领涨性 | 25% | 40 | 连板最多(**30%**) + 5日涨幅在**全市场同行业涨停股**中的分位(**70%**) |
| 抗跌性 | 15% | 35 | 大盘 + 板块**双基准**横盘稳住 + 率先起飞 |
| 流动性 | 20% | 35 | 换手充沛度 + 封板质量（封单/开板次数，一字不罚）|
| 资金承接 | 10% | — | 跨板块虹吸（出逃规模越大 + 拉升越高 → 分越高）|

聚合：四大特征任一 < 门槛 → 一票否决（非真龙）；通过者按综合分降序排名。资金承接不否决，仅加权贡献。阈值/权重集中在 `scorers/registry.py`，便于回测调参。

> **领涨性的 peer 池**（`dragon_quant/peers.py`）：5 日涨幅分位取「当日全市场同行业涨停股」。
> 旧口径取入选候选池（每天约 5 只），按行业分组后中位只有 1 只 → 分位无法计算而恒为 0，
> 该子分等于白扣。改造后「有 peer 可排名」的样本 8% → **19%**（概念分组）/ **48%**（行业分组），
> 无法排名时给中性分而非 0。
>
> ⚠️ **但要说清楚：这是口径修复，实测它没有带来选股能力。**
> 在 60 个交易日 / 3864 行的满样本上，`s_pct` 与 `s_board` 对可执行收益的相关系数
> **|rho| ≤ 0.024、p 全部 > 0.13**；真龙子集相对同日全市场涨停股的超额收益在
> −0.30% ~ +0.59% 之间随持有期摆动。**唯一稳定显著的是原始 5 日涨幅，但符号为负**
> （"涨得多的后续更差"，与 `s_pct` 的设计意图相反）。
> 详见 `review/评分有效性分析-第三轮-修正与尾部.md` §7。
> ⚠️ **其余四个维度（带动/抗跌/流动/承接）从未用同样严格的方法验证过。**

> **持有期**：回测可执行口径默认 **2 日**（`--hold 2`）。回测结束会打印尾部命中率
> （涨幅 ≥3%/≥5%/≥9.8% 比例），供观察分布的右尾 —— 但**不要据此认为策略靠尾部赚钱**：
> 满样本下真龙与非真龙的尾部命中率差距只有 3~6pp。

## 数据源

| 数据源 | 用途 | Cookie |
|---|---|---|
| 同花顺 | 行业板块排行 / 成分股 / 板块当日1分K / 历史5分K | 无需 |
| 雪球 | 个股日 K / 当日 1 分 K（扫榜默认） | 需要 |
| 腾讯 | 批量实时行情 + 收盘盘口（买一封单量）| 无需 |
| 东财 | 个股日 K / 分时 / 行情（`--source eastmoney` 可选）；板块备用 | 建议配置，无 Cookie 会先直连 |

> 扫榜主流程仍是同花顺 + 雪球 + 腾讯。东财个股接口可在网页版「数据查询」或 `dragon-quant data kline --source eastmoney` 使用。封单数据走腾讯 gtimg 收盘盘口（盘后仍保留收盘瞬间状态）。

## 目录结构

```
dragon_quant/
├── cli.py                # CLI（scan/logs/data/review/vpa/storage/blacklist）
├── orchestrator.py       # 编排器（Phase A→F，固定五维评分）
├── data.py               # 原子数据查询 API
├── rate_limit.py         # 并发限流器
├── providers/            # 数据源适配（ths/eastmoney/xueqiu/tencent/browser/cookie）
├── scorers/           # 五维评分器 + registry + aggregator
├── vpa/                  # 量价分析（插件式因子）
├── cache/                # 内存+本地双缓存
├── logging/              # ScanLogger + ReportBuilder + query
├── storage/              # paths / db（SQLite）/ manager
├── utils/trading.py     # 交易日历工具
├── peers.py              # 全市场同行业涨停 peer 池（领涨性分位的样本来源）
├── review.py             # 龙头回测
├── monitor.py            # 盘中买入信号计算（无界面依赖，H5 开关驱动）
├── flow_monitor.py       # 资金流向监控：播报命中→题材扩散→天花板池（盘中监测页顶部面板）
├── web_ui/               # 回测 Web UI（Vite+React+TS / stdlib HTTPServer）
└── models/types.py      # 数据模型
```

## 设计原则

1. **Provider 抽象**：所有数据源实现 `StockProvider` 接口，评分器只依赖接口，可无缝切换/新增数据源。
2. **评分器是 cache 消费者**：统一签名 `score(code, cache, **kwargs) -> ScoreResult`，只读缓存不发请求；编排器 Phase A→D 预填，Phase E 打分。
3. **并发与限流**：`RateLimiter` 按 provider 串行排队 + 随机延迟，不同 provider 并发。
4. **结构化日志**：`ScanLogger` 全链路打点，支持按类别/级别/代码查询。
5. **历史兼容**：主流程固定写 `*_v2` 表；旧 `*_v1` 表保留显式查询能力，不参与新扫描。

## 持久化

SQLite 表分为三类：

- 当前主流程：`scans_v2` / `scan_stocks_v2` / `scan_logs_v2` / `dragons_v2`
- 历史旧表：`scans_v1` / `scan_stocks_v1` / `scan_logs_v1` / `dragons_v1`（仅显式 `--source v1` 查询）
- 共享表：`vpa_analysis` / `sector_blacklist`

运行时不创建旧无后缀 `scans` / `scan_stocks` / `scan_logs` / `dragons` 表；新扫描固定写 `source="v2"` 和 `*_v2` 表，以兼容已存在的 v2 历史数据。

`dragons_v2` 表关键字段：
- `source`：固定为 `v2`；旧 `dragons_v1` 仅用于历史记录。
- `version`：入库时的包版本号。
- review 字段：`buy_date` / `buy_price` / `sell_date` / `sell_price` / `max_return_5d` / `max_drawdown_5d` / `max_return_hold_days` / `review_status`，按 source 独立维护。

`scan_stocks_v2` 填充 `dim_liquidity` / `is_true_dragon` / `reject_reason` 等五维识别字段。

## License

MIT
