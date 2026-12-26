# AGENTS.md — dragon-quant

> 龙头战法量化筛选系统 · AI Agent 操作手册

---

## 这是什么

一套纯 Python 3 的 A 股龙头筛选系统。从当日涨停榜出发，评估涨停股的龙头质量并加权排名输出；同时支持日志查询、SQLite 持久化、龙头回测、Web UI（H5，唯一的图形界面）可视化与盘中买入信号监测。

系统当前使用**五维「识别真龙」评分体系**，由 `scan` 命令触发：

- **五维「识别真龙」**：带动性 30% / 领涨性 25% / 抗跌性 15% / 流动性 20% / 资金承接 10%，**门槛+加权两段式聚合**（四大特征任一低于门槛即一票否决，资金承接不否决仅加权贡献）。详见《评分器Refactor.md》。

> 为兼容历史数据，SQLite 物理表继续沿用 `*_v2`（如 `dragons_v2` / `scans_v2`），`scan_id` 继续使用 `v2_YYYYMMDD_topN`。`scan_v2` 命令保留为隐藏兼容别名，行为等同 `scan`；旧 `*_v1` 表不再由主流程写入，仅可通过显式 `--source v1` 查询历史记录。

数据源：同花顺（板块数据）+ 雪球（个股 K 线/分时，扫榜默认）+ 腾讯（批量行情/收盘盘口）+ 东财（个股可选 `--source eastmoney`）。不依赖任何付费行情接口。

> **板块口径已切换为「行业板块」**（同花顺 `thshy`/`hyzjl`，约 90 个真实行业，code 为 881xxx），不再用概念板块（`gn`/`gnzjl`）。

---

## 快速使用

```bash
cd ~/repo/dragon-quant

# 查看 Linux 风格帮助提示
python -m dragon_quant -h
python -m dragon_quant scan -h

# 批量扫描（五维「识别真龙」评分器）
python -m dragon_quant
python -m dragon_quant scan --top 25 --candidates 5 --workers 2

# 强制执行（跳过交易时段拦截 + DB 缓存）
python -m dragon_quant scan --force

# 概念板块黑名单管理（拉取领涨/领跌板块时过滤）
python -m dragon_quant blacklist list
python -m dragon_quant blacklist add "次新股"
python -m dragon_quant blacklist remove "次新股"

# 持久化数据管理
python -m dragon_quant storage status        # 查看存储状态
python -m dragon_quant storage size          # 磁盘占用
python -m dragon_quant storage clear --all   # 清理全部

# 回测 / 查看 UI（默认读取 dragons_v2）
python -m dragon_quant review --date 20260519
python -m dragon_quant review --ui-only
```

### 网页版（H5）

**图形界面只有网页版（H5）** —— 桌面 Tk 版已于 2026-10 删除，不得恢复（见文末「必须遵守的约束」）。**手机/平板在同一局域网即可打开**：

```bash
python -m dragon_quant web                # 仅本机浏览器访问
python -m dragon_quant web --lan          # 局域网可访问（自动生成并复用令牌）
python -m dragon_quant web --lan --port 8765 --token mysecret
python -m dragon_quant web --no-browser
```

Windows 下双击 `打开网页版.bat` 等价于 `web --lan`。

- 服务实现：`web_ui/server.py`（stdlib `ThreadingHTTPServer`，**必须多线程**，否则扫榜 40~80s 会把整站卡死）。
- JSON 接口：`web_ui/api.py`，45 条 `/api/*` 路由；长任务（扫榜/回测/Cookie 自动获取）走 `web_ui/jobs.py` 的**作业模型**，立即返回 `job_id`。
- 实时进度：`GET /api/jobs/{id}/stream` 用 **SSE** 推日志与阶段；每条 `log` 事件都携带**写入时刻**的 `phase`（阶段不能等读取时再取，否则会串阶段）。
- 盘中监测：`web_ui/jobs.py::MonitorRunner` 在网页进程内起守护线程跑 `monitor.py`，由 `/api/monitor/start|stop` 驱动，`/api/monitor/stream`（SSE 长驻）推盘面；信号写入 `Save/buy_signals_YYYY.M.D.txt`（**不补零**，如 `2026.9.17`，与历史文件逐字一致）。
- 扫榜落盘：一轮扫榜作业结束后，把**本轮结果渲染成 HTML 报告**写入 `<DQ_SAVE_DIR>/YYYY-MM-DD.html`（同日第 N 个为 `YYYY-MM-DD-N.html`，如 `2026-10-12-2.html`，**不覆盖**）—— 统一走 `report_html.render_scan_html()` 渲染器与 `storage.paths` 的 `get_save_dir()` / `scan_snapshot_path()`；路径随结果回传为 `result.saved_path`，前端在结果摘要里显示。落盘失败只打 stderr，**不会**把已跑完的作业判成 error。
- **鉴权**：`--lan`（绑 `0.0.0.0`）时启用令牌，接受 `X-DQ-Token` 头或 `?token=`；令牌持久化在 `<DQ_DATA_DIR>/h5_token.txt`，重启复用，手机上存的链接不会失效。
  - **本机回环地址（`127.0.0.1`/`::1`）免令牌**：启动器自动打开的 localhost 地址不带 token，若也强制校验会导致本机页面上每个接口 401（用户只看到"自动获取失败"，很难定位）。局域网请求仍必须带令牌。
  - `/api/health` 会返回 `token_required`（**对当前这一侧**是否还需要令牌）与 `loopback_exempt`，前端据此决定是否显示"缺少令牌"警告 —— 不要只看 `auth_required`。
- Cookie：H5 下**只能手动粘贴**（浏览器里没法弹 Playwright 登录窗），复用 `dragon_quant/providers/cookie.py::parse_cookie_paste` 解析；自动获取是可失败的后台作业（需要一台能弹浏览器的机器）。
- **图形界面只有网页版（H5）**：桌面 Tk 版（`gui.py` / `打开界面.bat` / `dragon-quant gui` / `dragon-quant-gui` 入口点 / PyInstaller 打包）已于 2026-10 删除，**不得恢复**。

> ⚠️ 局域网地址含令牌，等同于数据权限，不要外发。当前实现无 HTTPS、无多用户隔离，**不要直接暴露到公网**。

> 网页版（H5）扫榜完成后会自动保存本轮结果到 `Save/YYYY-MM-DD.html`（同日第 N 个为 `YYYY-MM-DD-N.html`，如 `2026-10-12-2.html`）；目录/命名规则与渲染器都收口在 `storage.paths` 与 `report_html`，内容口径是"扫榜结果表 + 折叠的本轮日志"。旧版 `.txt` 存档用的是不补零的 `2026.9.17.txt`，属历史存档、保留不动。

### 前置条件

板块数据用**同花顺**，**无需 Cookie**（curl + GBK 直取，无 Playwright/反爬）。个股数据依赖雪球，需配雪球 Cookie：

```bash
# 查看状态
python -c "from dragon_quant.providers.cookie import get_xq; print(f'雪球: {bool(get_xq())}')"

# 手动设置雪球 Cookie（推荐）
python -m dragon_quant.providers.cookie set --cookie "xq_a_token=...; xq_is_login=1; u=..." --source xq

# 自动获取（需要 playwright）
python -m dragon_quant.providers.cookie fetch --source xq
```

Cookie 文件位置：
- 雪球：`cookies/xueqiu`（扫榜个股默认）
- 东财 push2：`cookies/eastmoney`（行情/板块）
- 东财 push2his：`cookies/eastmoney_his`（个股/板块 K 线）

---

## 架构总览

```
dragon_quant/
├── __init__.py / __main__.py    # 入口
├── cli.py                       # argparse CLI（scan/logs/data/review/vpa/storage/blacklist；scan_v2 为隐藏兼容别名）
├── orchestrator.py              # 编排主流程 (Phase A→F)，固定五维评分
├── data.py                      # 原子数据查询 API
├── rate_limit.py                # 分组并发调度器
│
├── providers/                   # 数据源适配层
│   ├── base.py                  # StockProvider ABC + 板块 K 线方法
│   ├── ths.py                   # 同花顺 — 行业排行(curl)/成分股(HTML)/板块1分K/历史5分K
│   ├── eastmoney.py             # 东财 — 个股日K/分时/行情（可选）+ 板块备用
│   ├── xueqiu.py                # 雪球 — 个股日K/分时，需 Cookie
│   ├── tencent.py               # 腾讯 — 零认证，批量行情 + 收盘盘口(bid1)
│   ├── browser.py               # Playwright 浏览器会话（Cookie 获取/页面渲染）
│   └── cookie.py                # Cookie 管理 + CLI
│
├── scorers/                  # 五维「识别真龙」评分器
│   ├── base.py                  # DragonVerdict + 1分K对齐/归一化涨幅/排名分位工具
│   ├── registry.py              # 全部权重/门槛/阈值常量（集中调参）
│   ├── drive.py                 # 带动性 30%（封板最早/带动板块脉冲检测/板块共鸣）
│   ├── leadership.py            # 领涨性 25%（连板最多/5日涨幅板块内分位）
│   ├── anti_drop.py             # 抗跌性 15%（大盘+板块双基准横盘稳住/率先起飞）
│   ├── liquidity.py             # 流动性 20%（换手充沛度/封板质量，一字不罚）
│   ├── absorption.py            # 资金承接 10%（跨板块虹吸，回看10交易日）
│   └── aggregator.py            # 门槛+加权聚合 → DragonVerdict
│
├── vpa/                         # 量价分析（独立模块，插件式因子 FACTORS）
│   ├── engine.py / types.py / report.py
│   └── factors/                 # vol_amount / trend_verify / breakout / divergence
│
├── cache/data_cache.py          # 内存+本地双重缓存
├── logging/                     # 结构化日志 + 自然语言报告
│   ├── logger.py                # ScanLogger
│   └── reporter.py              # ReportBuilder（五维报告）
├── storage/                     # 统一持久化
│   ├── paths.py / manager.py
│   └── db.py                    # SQLite（主流程读写 *_v2，兼容查询 *_v1）
├── utils/trading.py            # 交易日历 + 涨停判断 + 买入日定位
├── peers.py                     # 全市场同行业涨停 peer 池（leadership.s_pct 的样本来源）
├── review.py                    # 龙头回测验证
├── monitor.py                   # 盘中买入信号 + 9:25 竞价买入决策（行情轮询/市场温度/板块强度，无界面依赖）
├── flow_monitor.py              # 盘中资金流向：播报命中→题材扩散→天花板池 + 竞价强弱 + 告警（/api/flow/state，DQ_FLOW_WEBHOOK 推送）
├── holdings.py                  # 我的持仓记录 + 止盈止损判定（holdings.json；T+1 约束）
├── report_html.py               # 扫榜结果 HTML 报告渲染器（Save/*.html）
├── indicators.py                # 市场指标聚合（指数/成交额/涨停情绪/VIX，60s 缓存）
├── board_scan.py                # 首板打板选股（通道A 触板五条件 + 通道B 炸板回封）
├── reversal_scan.py             # 核心反抽选股（60日涨幅池 + 均线到位 + 底背离，挑战123456 口径）
├── reversal_indicators.py       # 核心反抽技术指标层（RSI/MACD 状态/均线排列/缺口/摆动点，纯函数，只降级不升级）
├── global_mood.py               # 外围市场情绪（美股/日经/KOSPI/恒生 → 暖~冰，120s 缓存）
├── web_ui/                      # H5 网页入口（Vite+React+TS+Mantine / stdlib ThreadingHTTPServer）
│   ├── server.py                #   HTTP 门面：静态托管 + /api 分发 + SSE + 令牌鉴权
│   ├── api.py                   #   JSON 路由表（45 条 /api/*）
│   ├── jobs.py                  #   后台作业模型（扫榜/回测/Cookie）+ 日志缓冲 + 阶段识别 + 盘中监测运行器
│   ├── launcher.py              #   网页版启动器（局域网地址/令牌持久化/单实例）
│   ├── frontend/                #   前端源码（npm run build → dist/）
│   └── dist/                    #   构建产物（已入库随包分发）
└── models/types.py             # dataclass 数据模型
```

---

## 执行流程

编排器 `orchestrator.scan()` 分 6 个阶段：

| Phase | 做什么 |
|-------|--------|
| **A** 板块排行 | 同花顺·行业板块涨跌幅榜，领涨 Top5 + 领跌 Top20，过滤 DB 黑名单 |
| **B** 候选筛选 | 每领涨行业取当日所有涨停股(pct≥9.9)，过滤 ST+双创+北交所 |
| **C** 连板+排序 | 雪球日K 算连板天数，写 `Candidate.fived_pct`，按(连板,概念数)降序，候选池全部评分 |
| **D** 并发加载 | 板块历史10日5分K + 板块当日1分K + 大盘1分K + 全候选1分K + 腾讯批量行情 |
| **E** 打分 | `_score_one` 调 `scorers.aggregator.evaluate()`，五维门槛+加权 → DragonVerdict |
| **F** 输出+持久化 | 排序 + 五维报告 + SQLite `*_v2` + 5日去重 |

总耗时约 40-80 秒（取决于网络、并发数、v2 拉取量更大）。

---

## 数据模型

核心类型全部在 `models/types.py`：

- **KBar** — 一根 K 线（timestamp, OHLCV, 涨跌幅, 换手率, 成交额）
- **StockInfo** — 股票基本信息 + 当日快照（含 `five_day_return`）
- **Quote** — 实时行情快照（现价/涨跌幅/换手率/市值/PE/量比…）+ **收盘盘口 `bid1_price`/`bid1_volume`/`ask1_volume`**（gtimg f[9]/f[10]/f[20]，单位手）
- **SectorPerformance** — 板块行情（代码/名称/涨跌幅/振幅）
- **Candidate** — 候选股（code, concepts, board_count, **fived_pct**, primary_sector, score）
- **MarketPeer** — 当日全市场一只涨停股（code, sector, board_count, **fived_pct**, first_seal…），
  `leadership.s_pct` 的 peer 池元素；放在 `models/types.py` 是为了让 `cache.data_cache`
  的类型注册表能直接引用（`peers.py` 需要 `DataCache`，模块级互导会成环）
- **ScoreResult** — 单维度评分结果（dim, score 0-100, weight, details）
- **DragonVerdict**（`scorers/base.py`）— 五维聚合产物（is_true_dragon, composite, rank, dims, reject_reason）

---

## 并发模型

`RateLimiter` 核心规则：
```
同一 provider（按 provider 名分组）→ 串行排队 + 随机延迟（防封 IP）
不同 provider 之间 → 自由并发
```
用法：`limiter.submit("ths", "ths", fn)` 之后 `limiter.wait_all()`。

---

## 反爬要点

### 同花顺（板块主数据源，无需 Cookie）
- **行业排行**：`data.10jqka.com.cn/funds/hyzjl/field/zdf/order/desc/page/{p}/`，curl + GBK 直取。
  - **铁律**：字段必须用 `zdf`（涨跌幅）。旧 `tradezdf` 是资金流字段，**无视 order/page**，永远返回固定 50 行资金流入板块（曾导致领跌榜全是正值的 bug）。
  - 单页 DOM **非严格有序**，必须抓多页后本地按 pct 排序。网关有 **403 频控**，已加退避重试 + 页间延迟。
- **成分股**：`q.10jqka.com.cn/thshy/detail/code/{881xxx}/`（GBK HTML 表格，列 td[1]=code/td[2]=name/td[4]=涨跌幅），翻页走非 ajax `/thshy/detail/order/desc/page/{p}/code/{code}/`。
- **板块当日1分K**：`d.10jqka.com.cn/v6/time/48_{inner}/last.js`（JSONP，原始1分，不聚合）。
- **板块历史5分K**：`d.10jqka.com.cn/v6/line/48_{inner}/30/last1000.js`（JSONP，**周期码 30=5分**，真实 OHLC）。
- innerCode：行业板块 `clid` 即 code 本身（881xxx）；概念板块为 885xxx 映射；统一解析详情页 `<input id="clid">`，进程内缓存。

### 雪球（个股，需 Cookie）
- `minute.json`（当日1分K）/ `kline.json`（日K）/ `quote.json`。Referer：`https://xueqiu.com/S/{SH/SZ}{code}`。
- 注意：`pankou.json` 盘后返回空体，**已弃用**，封单改用腾讯 gtimg 收盘盘口。

### 腾讯（零认证）
- `qt.gtimg.cn/q=` 批量行情（GBK）。封单量取 `f[10]`（买一量，手），与成交量 `f[36]`（手）同源同单位。

### 东财（保留备用，默认不参与扫描）
- `curl` + DoH 多 CDN 节点轮询，全节点失败 fail-fast。依赖本地 Cookie（push2/push2his 分域）。
- 🛠 **请求层三条约束**（2026-12 实测后加的，东财会**整段 502 / 节点轮着挂**）：
  1. **粘住上次成功的节点**（`_GOOD_NODE`，落盘 `DQ_DATA_DIR/em_good_node.json`）：
     东财解析出 ~12 个 CDN 节点，通常只有一两个可用；每次从第一个试要 **11s+**，
     记住后常态 **0.3~0.4s**，服务重启也不用重试（落盘加载）。
  2. **单次最多试 `MAX_NODE_TRIES=4` 个**：全挂时不再把 12 个试完（一次请求卡 12s，
     核心反抽 40 只票会变成 7 分钟，看起来就是页面卡死）。
  3. **熔断器**（`BREAKER_THRESHOLD=2` / `BREAKER_COOLDOWN=180s`）：连续 2 次全节点失败后
     **直接短路**（`_fetch` 立刻抛 `EastMoneyAllNodesDown`，不碰网络），让上层瞬间走
     新浪/腾讯/雪球回落；冷却后半开探路一次，成功即复位。`breaker_state()` / `reset_breaker()`
     可查可复位。
  4. **降噪**：默认只打前 2 条节点失败 + 1 条汇总；`DQ_EM_VERBOSE=1` 才逐条打印。
     之前一次失败刷 12 行「切换下一节点」，把真正的错误（数据降级）完全淹没。
  > 实测（2026-12-07）：东财某段时间全节点 502，改完后 clist 首次 11.5s → 后续 0.4s；
  > 且 `fetch_pool()` / `fetch_daily_bars()` 的降级链分别 1.5s / 0.5s 就能拿到数据。
  > 测试：`tests/test_eastmoney_breaker.py`（12 例，含"限次只试 4 个""好节点排最前"
  > "熔断期不碰网络""stderr ≤3 行""DQ_EM_VERBOSE 逐条""落盘往返"）。

当前 Chrome UA：同花顺 120 / 雪球·腾讯 147 / 东财 148。大面积失效时更新版本号即可。

---

## SQLite 表结构（`storage/db.py`）

| 表 | 用途 | 关键点 |
|----|------|--------|
| `scans_v2` | 每轮扫描元信息 | 含 `raw_output` 完整结果 JSON；`scan` 固定读写 v2 |
| `scan_stocks_v2` | 每轮全部评分结果 | scan_id 关联；填充 `dim_liquidity` / `is_true_dragon` / `reject_reason` |
| `dragons_v2` | 入选龙头（最终物化）| `UNIQUE(trade_date, code)`；`version`=包版本号；review 的买入/卖出日期价格与收益字段写回此表 |
| `scan_logs_v2` | 结构化日志 | `logs` 默认查询 v2 |
| `*_v1` | 历史旧表 | 不再由主流程写入，仅显式 `--source v1` 查询 |
| `vpa_analysis` | 量价分析 | 独立表，不复用 dragons |
| `sector_blacklist` | 概念板块黑名单 | 行业切换后默认种子为空 |

### v2 物理分表兼容
- 新扫描的缓存、扫描明细、日志、龙头物化全部读写 `*_v2` 表。
- `scan_id` 继续使用 `v2_YYYYMMDD_topN` 格式；不要假设 `scan_id[:8]` 是日期。
- 5 日去重只看 `dragons_v2`，兼容历史 v2 数据。
- 运行时不创建旧无后缀 `scans` / `scan_stocks` / `scan_logs` / `dragons` 表；`source` 仍是版本路由字段，默认 `v2`。

---

## 开发注意事项

### 龙头回测
```bash
python -m dragon_quant review                        # 自动筛 5~20 交易日内 pending 票全回测
python -m dragon_quant review --date 20260519 --top 5
python -m dragon_quant review --date 20260519
python -m dragon_quant review --ui                    # 回测后启动 Web UI，默认展示 v2
python -m dragon_quant review --ui-only               # 仅看结果
```
回测逻辑：默认从 `dragons_v2` 读 pending → 找入选后第一个非一字板日（`high != low`）最低价买入 → 算 `max_return_5d` / `max_return_hold_days` → 按买入日至峰值窗口算 `max_drawdown_5d` → 将峰值日写为 `sell_date`、峰值日最高价写为 `sell_price` → 写回 `dragons_v2`。`--source v1` 仅用于历史旧表。

> ⚠️ **`peak` 口径的收益是「理论最优」，不可实现，不能当预期收益。**
> 它买在**当天最低价**、卖在**窗口内最高价** —— 两个价格都是事后才知道的。实测同一批 53 笔：
> `peak` 口径 +12.88% / 胜率 92.5%，而可执行的「次日开盘买→3日开盘卖」只有 −0.72% / 37.7%，
> **虚高约 13.6 个百分点**。且 `peak` 口径的"最差"仅 −0.16%（69 笔几乎全正）——
> 因为它本质在度量**波动率**而非选股能力。

### 回测口径（新增，2026-09）
```bash
dragon-quant review --exit open_to_open --hold 2     # 可执行：持有2日开盘卖（默认）
dragon-quant review --exit open_to_close --hold 2    # 可执行：持有2日收盘卖
dragon-quant review --exit peak                      # 默认口径，理论最优（勿当预期）
```
- `--exit {peak,open_to_open,open_to_close}` · `--hold N`（**默认 2**）· `--entry {open,close}`
- Web UI 的 `POST /api/review` 同样支持 `exit_mode` / `hold_days` / `entry_price`。
- 核心是 `review.py` 的两个**纯函数**（不发请求、可单测）：
  `executable_return(klines, trade_date, ...)` 与 `peak_return(klines, trade_date)`。
- **两个口径的买入时点完全相同**（入选后第一个 `high != low` 的非一字板日，一字板自动顺延），
  差异纯粹来自价格与卖出规则 —— 所以对比干净、无混淆变量。
- `peak` 结果带 `is_executable=False` 标记，便于上层区分。
- **`tail_summary()`** 汇总尾部命中率（≥3%/≥5%/≥9.8%），`run_review` 结束时会打印。
  ⚠️ 它**不是**为了证明"策略靠尾部赚钱" —— 扩样本后真龙与非真龙的尾部命中率差距
  只有 3~6pp（见下一节）。它只是让均值/胜率之外的信息可见。
- 测试：`tests/test_review_modes.py`（17 例：一字板顺延、持有期未走完、两种卖出价、
  回撤窗口、peak≥executable、尾部命中率、默认持有期 2 日）。

### ⚠️ 评分有效性的已知问题（2026-09 分析）
详见 `review/评分有效性分析-*.md` 三份报告（**第三轮修正了第二轮的结论，以第三轮为准**）。要点：
1. ~~**`leadership` 的 `s_pct` 在实盘里大面积降级**~~ → **已修（2026-09）**。
   原 peer 池取**入选候选池**，每天只有 top-N（约 5 只），按行业分组后中位仅 1 只
   → `desc_rank_score` 在 n<2 时返回 0 → `leadership` 退化成 `s_board×W`，
   硬门槛 40 在 98.5% 样本上不触发，**25% 权重的维度实际不提供信息**。
   现改为「当日全市场同行业涨停股」（`dragon_quant/peers.py`），
   「有 peer 可排名（n≥2）」的样本占比 **8% → 19%**（同花顺概念分组）/
   行业分组 **48%**，且 n<2 时返回中性分而非 0。
2. **`s_board`（连板子分）无预测力**（受控样本 rho=+0.008, p=0.956）。
   ⚠️ 第二轮曾据此说「`s_pct` 显著、`s_board` 无效」，**该依据已作废**：第三轮在更大更
   干净的样本上测得 `s_pct` 同样无预测力（rho≈0, p=0.92）。现行 30/70 权重改动
   （原 50/50）的理由只是 **`corr(fived_pct, board_count)=+0.72`，等权等于把同一信息
   计两遍**，不是「提升有效性」。
3. **`peak` 回测口径不能当预期收益**（见上）。
4. ⚠️ **连板方向的坑**：全池回归会得出「连板越多收益越差」，但那是 **regime 混淆**
   （涨停家数少=弱市）。**做特征分析必须先按日去均值**。
5. 🔴 **不要用「限定 peer≥N」筛选可信样本** —— 组规模与行情日强相关（"同行业涨停股≥5只"
   只在 4 天发生过），会引入样本内生性。第二轮正是在这里翻车：该子集只有 2 天的 14 个
   观测撑起了 rho=+0.456，leave-one-day-out 一去掉某天就跳到 +0.574。
6. ⚠️ **逐日去均值后不能再对去均值结果求全局均值**（恒等于 0，同义反复）。判断选股能力要用
   **`alpha = 标的均值 − 同日全池均值`**（逐日配对）。

### 📌 leadership 维度在满样本上不提供选股信息（第三轮最终结论）
**先扩样本再下结论** —— 本文档关于这一维度曾两度给出方向相反的结论，根源都是样本太小。

最终测量：**同花顺涨停池 60 个交易日 / 3864 有效行**（日K 1841/1853 只，
腾讯 969 + 雪球 872 补齐；两源在 190 只重叠代码上 5/10 日涨幅差 **0.0000pp**，复权口径一致）。
分组用同花顺原生 `reason_type` 概念（3762 行 / 59 天），逐日去均值 + 置换检验：

| 持有 | `s_pct` | `s_board` | 连板数 | 5日涨幅 |
|------|---------|-----------|--------|---------|
| 1 日 | +0.003 (p=0.87) | −0.017 (p=0.30) | +0.017 (p=0.30) | +0.001 (p=0.97) |
| 2 日 | −0.023 (p=0.16) | −0.016 (p=0.33) | −0.011 (p=0.49) | −0.049 (**p=0.002**) |
| 3 日 | −0.024 (p=0.15) | −0.015 (p=0.35) | −0.025 (p=0.13) | −0.064 (**p=0.000**) |

- **`s_pct` 与 `s_board` 全部不显著（|rho| ≤ 0.024）。**
- ⚠️ **唯一稳定显著的是原始 5 日涨幅，但符号为负** —— "涨得多的后续更差"（弱均值回归），
  与 `s_pct` 的设计意图**方向相反**。要用这个信息就该**反向**用。
- ⚠️ **东财行业分组会给出 `s_pct` 1 日 +0.126 (p=0.000) —— 那是伪影**：
  它只覆盖 14 天（东财涨停池历史深度限制），「前半样本天数=0」所以无法做分半验证，
  符号还随持有期翻转（1 日 +0.126 → 9 日 −0.097）。**不要采信。**

真龙子集（每日主板按连板降序 top5，300 行）vs 同日全市场涨停股：

| 持有 | alpha | 胜率差 | ≥3% | ≥5% | ≥9.8% |
|------|-------|--------|-----|-----|-------|
| 1 日 | +0.59% | +6pp | 30% vs 24% | 23% vs 16% | 12% vs 8% |
| 2 日 | +0.27% | +3pp | 30% vs 26% | 22% vs 19% | 13% vs 10% |
| 3 日 | **−0.30%** | +6pp | 31% vs 27% | 23% vs 21% | 15% vs 12% |

- **真龙没有稳定超额**：alpha 在 −0.30%~+0.59% 之间摆动、方向随持有期改变；
  尾部命中率差距只有 3~6pp。**不足以支撑一个 25% 权重的维度。**
- ⚠️ **整个涨停池在样本窗口内是亏的**（全池 1 日 −0.65% ~ 3 日 −1.26%）。
- 🚩 **本文档一度写过「策略优势在尾部、再涨停概率 2.4~3.9 倍」——那是 40 行/8 天的伪影，
  满样本下只有 1.3 倍。** 同类错误还有第二轮的 rho=+0.456、第三轮早期的 `fp` rho=−0.149：
  **都是小样本 + 少数交易日驱动**。详见 `review/评分有效性分析-第三轮-*.md` §7。
- 🔴 **其余四个维度（带动/抗跌/流动/承接）从未用同样严格的方法验证过**，很可能有同样的问题。

### 全市场 peer 池（`dragon_quant/peers.py`）
`leadership.s_pct` 的样本来源，由编排层在 Phase E 前拉取并放进缓存
（`__meta__:market_peers`），评分器仍只读 `cache.get()`，**不发请求**。
```
东财涨停池 getTopicZTPool         1 请求 = 1 天，含行业 hybk/连板/封单/首封时刻
腾讯 gtimg 批量行情 f[63]         每 60 只 1 请求，= 5 日涨幅（与日K一致到 0.01pp）
```
- **行业名对齐**：`hybk` 是**申万二级名被截断到 4 字**（`汽车零部`←`汽车零部件`、
  `工程咨询`←`工程咨询服务Ⅱ`）。与同花顺行业名是**两套分类法**，完全相等 42% /
  前缀 66% / 子串 68%，剩 31 个是分类法真实差异，**无法 100% 对齐**。
  故用 `match_sector()`：标签长度 ≥4 时比前缀；**短于 4 字则只接受完全相等**
  （否则 `电力` 会匹到 `电力设备`）。未命中 → 该票无 peer → 如实给中性分。
- ⚠️ **东财涨停池只有最近约 15 个交易日**；更早的历史必须用**同花顺涨停池**
  （`dataapi/limit_up/limit_up_pool?date=`，实测 2026-01 都有数据，`limit` 上限约 100）。
  两者字段不同：同花顺 `high_days_value`=连板、`latest`=最新价、`reason_type`=概念（纯字符串）、
  `first_limit_up_time` 是 **Unix 秒**；东财 `fbt` 是 `hhmmss` 整数。
- 取不到 peer 池时**降级回候选池口径**（`peer_source="candidate"`），不阻断扫榜。
- **覆盖率净收益**（同一口径对比，别混着比）：按概念分组 **8%→19%**，按行业分组 **48%**。
  （早期版本报的「8%→64%」是把概念口径的现状和行业口径的改造混着比了。）
- ⚠️ **腾讯 `web.ifzq.gtimg.cn` 的 `fqkline/get` 端点已返回 501**（2026-09 实测），
  改用 `ifzq.gtimg.cn`（无 `web.` 前缀）仍可用且给 `qfqday`。但**批量拉历史日K会被限流**：
  实测每约 6 分钟可用窗口后整段 501，300s 冷却后恢复，如此循环。
  → 要批量补日K **优先用雪球**（`xueqiu.get_kline`，实测 1.7 只/秒、零失败、
  与腾讯日K在 190 只重叠代码上 5/10 日涨幅差 **0.0000pp**，复权口径一致）；
  只跑涨停池与 5 日涨幅则根本不需要日K。
- 🛠 **工具**：`tools/fetch_pool_history.py`（拉 60 天涨停池 + 日K，断点续跑/自动错峰，
  `--status` 看进度）、`tools/backfill_klines_xueqiu.py`（用雪球补缺的日K）。
  产物在 `<DQ_DATA_DIR>/pool_history/`。

### 抖音博主策略统计（`tools/douyin_scrape.py`，与主流程无关）
个人研究用的独立工具，**不进包、不影响扫榜**，两个模式：
```bash
python tools/douyin_scrape.py crawl   --account "<主页链接或 sec_uid>" --headful --limit 200
python tools/douyin_scrape.py analyze --input <产物目录 或 文字稿目录> --out strategy_report.html
```
- `crawl`：Playwright **持久化登录态**（独立目录，**不动** `DQ_DATA_DIR/cookies/`），
  首次在弹窗里扫码；抓作品清单 → `videos.json`（id/title/url/publish_time/likes）。
- `analyze`：读 `videos.json` 或你导出的文字稿（`.txt/.md`，支持 UTF-8 BOM），
  按 `STRATEGY_RULES`（16 个维度：趋势/突破/回调/反转/区间/均线/指标/量价/形态/仓位/风控/周期/宏观/纪律/杠杆/资金）
  做关键词统计 → `summary.json` + 自包含 `report.html`。
- **抓取机制（实测 2026-11）**：作品列表走**拦截 `/aweme/v1/web/aweme/post/` 响应**（JSON 里有
  `desc`/`create_time`/`statistics`），比扒 DOM 稳得多 —— DOM 卡片上那个"标题"位置其实是**点赞数**。
  **匿名只给第一页 20 条**：`has_more` 仍是 1，但第 2 页永不返回，必须登录；
  `crawl` 会主动等你在窗口里扫码（`--login-wait` 秒内有效），登录后按 cursor 继续翻页。
- **已知边界**：视频内容是**音频**，本工具不做语音识别 —— 要统计"他说的话"，
  得先用抖音自带"视频转文字"/剪映/飞书妙记导出文字稿再 `analyze`。
  `crawl` 只统计**作品文案**，结论必须标注口径（文案 ≠ 原话）。
- 测试：`tests/test_douyin_strategy.py`（33 例，纯函数，不碰网络）。

### 涨停池接口（分析用，非主流程）
按历史日期取全市场涨停股，**一次请求 = 一天**（比 5000 次日K枚举便宜一万倍），
且直接提供**封板时刻/炸板次数/封单资金/连板数/行业** —— 弥补了"历史 1 分K 不可得"：
```
东财  https://push2ex.eastmoney.com/getTopicZTPool?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt&Pageindex=0&pagesize=100&sort=fbt:asc&date=YYYYMMDD
      → pool[]: c(code) n(name) zdp(涨幅) lbc(连板) fbt(首封时刻) lbt zbc(炸板次数) fund(封单) hybk(行业) zttj(连板统计)
同花顺 http://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool?page=1&limit=100&field=199112,10,9001,330323,330324&filter=HS,GEM2STAR&order_field=330324&order_type=0&date=YYYYMMDD
      → info[]: code name first_limit_up_time last_limit_up_time change_rate reason_type
```
> 注意：东财返回的 `qdate` 字段恒为最新日，**但数据确实按 `date` 返回**（用同花顺的
> `first_limit_up_time` 逐日校验过，时间戳落在各自当天）。同花顺 `limit` 上限约 100，需分页。

### 盘中买入监测
H5「盘中买入」页用开关控制后台守护线程（`POST /api/monitor/start|stop`），默认关闭；只有打开开关才开始轮询。集合竞价每 5 秒、连续竞价默认每 300 秒读取腾讯行情，目标仅为指定 `trade_date` 的 `dragons_v2` 真龙。信号在页面上提示（SSE `tick`），并追加到 `Save/buy_signals_YYYY.M.D.txt`；不自动下单。市场温度为指数代理，不是全市场涨跌家数。

### 市场指标页签（扫榜页 · `GET /api/indicators`）
扫榜页顶部拆成三个页签：**扫榜结果**（原有内容）、**市场指标**（大盘级参考，判断今天该不该做）、**首板打板**（打板选股）。

| 卡片 | 字段 | 数据源（事实网址） |
|---|---|---|
| 指数 | 上证/深证/创业板 点位、涨跌幅、成交额、行情时间 | 腾讯 `https://qt.gtimg.cn/q=sh000001,sz399001,sz399006`（零认证） |
| 两市成交额 | 上证 + 深证合计（**创业板是深市子集，不计入**） | 同上 |
| 涨停情绪 | 涨停家数、连板家数(≥2)、最高板、最早封板 | 东财涨停池 `https://push2ex.eastmoney.com/getTopicZTPool`（复用 `peers._fetch_zt_pool`） |
| VIX | 现值、涨跌、数据日期 | 新浪 `https://hq.sinajs.cn/list=znb_VIX`（需 `Referer: finance.sina.com.cn`） |

- 实现：`dragon_quant/indicators.py` → `collect(force=False)`；纯函数 `parse_index_line` / `parse_vix_line` /
  `summarize_limit_pool` / `ad_ratio` / `trin` / `pcr` 可单测（`tests/test_indicators.py`，16 例）。
- **缓存 60 秒**（`TTL_SECONDS`），`GET /api/indicators?force=1` 强制重拉；前端只做手动刷新。
- **每张卡片独立降级**：某个源挂了只有那张卡显示错误，接口整体仍 200。
- 非交易日返回**最近交易日**数据，`as_of` 取行情自带时间戳（腾讯 [30] 字段），**不伪造"今天"**。
- ⚠️ **涨跌家数（AD Ratio）与 TRIN 故意没做**，理由已实测：东财板块的 `f104/f105/f106` 是**板块内**涨跌家数，
  而行业板块 496 个、概念 554 个且**互相重叠**（求和只有 1380 人次，A 股约 5400 只）；指数接口这些字段返回 `"-"`；
  全市场逐股要 54 页请求（必被 WAF 限流）。**宁可少一个指标，也不报假数。**
- 前端：`ScanPage.tsx` 用 `<Tabs>` 包住原内容（`keepMounted={false}`），第二个页签是
  `MarketIndicatorsPanel.tsx`；`api.ts` 的 `fetchIndicators(force?)`。改前端后必须 `npm run build`。

### 首板打板页签（扫榜页 · `GET /api/board`）
第三个页签，按用户给的策略做**首板触板选股**（通道A 触板 + 通道B 炸板回封）。
实现全在 `dragon_quant/board_scan.py`，**只读**：只输出候选与条件判定，不推送买入、不下单。

| 规则 | 落地 |
|---|---|
| 选股池 | 全市场当日**触板**（最高≥涨停价，封住/炸板都算）+ **昨日未涨停**（真首板） |
| 前置排除 | `*ST`/`ST`/退市整理、**科创板 688/689**；创业板 300/301 与北交所保留但打标签 |
| ①市值 | **流通市值**（东财 `f21`）≤50 亿主档、50~70 亿**一票否决**、≥70 亿副档（仓位减半） |
| ②低位 | 近 5 日涨幅 ≤0 **或** 距 20 日高点 ≥8%（20 日高点用日K `fqt=0` 不复权） |
| ③放量 | 触板那一分钟量 ≤ 触板前每分钟均量 ×3 |
| ④触板前额 | 触板前累计成交额 ≤1 亿 |
| ⑤时间 | ≤10:30 稳健、13:00-14:30 **精选（最高优先）**、>14:30 禁打、10:30-13:00 灰色 |
| 通道B | 浅破板 ≤3% + 累计换手 <3%（3~8% 小仓、≥8% 否决）+ 回封 ≤14:00；不满足则留在 A 展示 |
| S1c | 浅破板 + 换手<3% + 回封 ≤10:30 → 标「观察档，只观察不实打」 |
| 仓位 | 每日 ≤2 只、单票 ≤10%、副档减半；优先级 精选 > 稳健 > 副档 > B（只显示建议，不强制） |
| 温度 | 昨日涨停家数 ≥80 最高档 / 60~79 中性 / <60 谨慎；**仅提示，不自动停手** |
| 时段 | 09:30-11:30、13:00-14:35；窗外 `window.inside=false` |

- **两层执行**：`mode=fast`（默认，秒级：涨幅榜 2 页 + 涨停池 + 5 日涨幅批量）只算 ①②⑤，
  ③④ 与通道B 标 `pending`（**绝不算通过**）；`mode=deep` 再对前 `deep_limit`（默认 8）只
  逐只拉分时/日K 补齐。深度结果按 `(code, 当日)` 缓存，**首次 ~38s、之后 ~5s**。
- **数据口径铁律**：分时与日K必须用**东财 `push2his`**（`trends2` / `kline?fqt=0`，不复权），
  与涨幅榜（现价/昨收）同源同价。三条已实测的坑：
  1. **腾讯 `web.ifzq.gtimg.cn` 的分时/日K 会整段 501**（限流），不能当主链路；
  2. **雪球日K是复权价**（实测 603078：雪球 145.16 vs 实际 24.4），拿它算「距 20 日高点」会得出完全错误的低位判断；
  3. **雪球分时不是复权价**（实测 002420 雪球 6.42 = 东财 6.42），可用，但为了与涨幅榜严格同源，仍优先东财。
- **数据源三级回落**（涨幅榜）：**东财 clist → 新浪行情中心 → 涨停池+腾讯行情**。
  1. 东财 `clist`：主源，字段最全（`f21` 流通市值）；
  2. **新浪 `Market_Center.getHQNodeData`**（`node=hs_a&sort=changepercent&asc=0`，GBK）：
     东财被 WAF 封时的备份源，实测 **0.33s/页、不依赖 Cookie**，字段齐
     （`settlement`=昨收 / `high` / `trade`=现价 / `changepercent` / `turnoverratio` /
     `nmc`=流通市值**万元**）；`gainers_source` 字段会显示实际用了哪个源；
  3. 两者都挂 → 退回「今日涨停池 + 腾讯批量行情」，`degraded` 字段说明，
     前端橙色告警（**只有封住的股，缺炸板候选**）。
  > ⚠️ **「⛔ 东财所有 CDN 节点均空响应」有两种原因，先查 Cookie、再怀疑 IP 封禁**：
  > 1. **Cookie 失效 / 未登录（最常见）**：`python -m dragon_quant data cookie-status` 看东财是否为 true。
  >    从浏览器（`quote.eastmoney.com` 的 F12 → Network → 请求头 `Cookie:`）复制整串，
  >    **同一份 `.eastmoney.com` Cookie 同时写给 `em` 与 `em_his` 两个域**：
  >    `data cookie-set --source em --cookie "..."` + `--source em_his --cookie "..."`（或 H5 Cookie 页粘贴）。
  >    实测 2026-11-19 14:45：**换新 Cookie 后 clist 立即恢复 200 条，同一出口 IP 未变** ——
  >    所以「全节点空响应」**首先**应归因于 Cookie 失效，而不是 IP 封禁。
  > 2. **真·IP 封禁**：换新 Cookie 后仍全空（且 `cookie-status` 为 true）→ 等 30~60 分钟或换出口 IP。
  > 无论哪种，**新浪备份源都能顶住**，页面不会空表。
- 一字板/开盘即触板的票：③ 无法校验（前序分钟不足 10 根，量比会爆成几千几万，故返回 `None`），
  ④ 记 0 —— 行内 `note` 会写明"开盘即触板"。
- 前端：`BoardPanel.tsx`（第三个 `<Tabs.Tab value="board">`）；`api.ts` 的 `fetchBoard(mode, force)`。
- 测试：`tests/test_board_scan.py`（31 例：涨停价四舍五入/各板块幅度/排除/市值档/时间档/
  低位/诚实成交/温度/时段/分时解析与差分/触板分析/20日高点/优先级排序）。

### 核心反抽页签（扫榜页 · `GET /api/reversal`）
第四个页签，把淘股吧博主「挑战123456」（userID=2497199）的交易逻辑落成**可执行筛选器**。
语料与结论见 `tgb_challenge123456/挑战123456-交易逻辑总结.md`（21 篇主帖、1.2 万字，逐条带原帖链接）。

**他的三条法则（2024-01-01 最后一帖原文）**：选市场最核心标的（连板龙 or 趋势龙）→ **到位置买**（滚动做 T）→ **到位置卖**（集中兑现）。
位置体系来自 2018-05《零回撤（二）》：上升时 5→10→20→30 日线逐级支撑、**首次触碰**最强；
下跌时逐级反压、反弹首碰 5/10/20 日线是卖点；「价差主要来自**背离到修复**这一段」。

| 维度 | 权重 | 计算（全部可从日K算出） |
|---|---|---|
| 核心强度 | 40 | 60 日涨幅（东财 `fid=f24` 强势池）+ 近 20 日涨停次数 + 最高连板 |
| 到位度 | 30 | 收盘距 MA5/10/20/30 的百分比；**首次触碰**（当日最低≤MA≤最高，且前 5 日未碰）+8 分 |
| 反抽空间 | 15 | 距近 20 日高点回撤 **8%~25% 最佳**（<8% 没空间，>25% 趋势已坏） |
| 底背离 | 15 | 最近 20 日低点比前 20 日低点更低、但对应 DIF 更高（明确算法，可单测） |

- 结论：`明日可关注`（≥75 分 **且** 到位 **且** 回撤≥8%）/ `观察等位置`（≥55）/ `不建议`。
- 🚫 **排除北交所**（`EXCLUDE_BJ=True`）：`920xxx` 与 `43x/83x/87x/88x`（4/8 开头）统一剔除，
  因为**用户没有北交所交易权限**。剔除发生在取前 `limit` 只**之前**，否则北交所会白占名额；
  剔除数量回传为 `counts.excluded_bj`，前端显示「已排除北交所 N」。
  ⚠️ 注意：`首板打板` 页签目前仍**保留**北交所并打「北交」标签（那边是打板生态，用户可自行忽略）；
  如果也要硬排除，改 `board_scan.py` 的 `excluded()` 加一条即可。
- ⚠️ **失败必须可见**：日K 取数失败会累加 `counts.failed`；全失败时把 `error` 置成
  「日K 全部取数失败，大概率东财限流」，**绝不让"取数失败"静默变成"今天没标的"**
  （实测踩过：东财瞬时 502 导致 89 只全跳过、页面空表却显示 ok）。
- ⚠️ **当日涨停或接近涨停的一律降级**为「不建议（当日涨停，等回踩）」—— 他明确不打板
  （「这几年唯一亏钱的一个月就是去打板了」「95% 以上的散户不适合去打板」），明天该等回踩而不是追。
- ⚠️ **「到位」必须价格真在均线附近**：`touched` 额外要求 `|dist| ≤ TOUCH_MAX_DIST(6%)`，
  否则振幅 20% 的大阳/大阴日会把 MA5/10/20/30 全判成"穿过"（实测踩过）。
- 数据：个股日K优先腾讯 `ifzq` 前复权，失败依次切新浪、雪球、东财 `fqt=1`；
  复权口径不对会让均线位置整体偏移，与 `board_scan` 里用 `fqt=0` 是不同用途，别混。
- **强势池四级回落**（`fetch_pool()`）：**同花顺近 5 日涨停池 → 新浪当日涨幅榜 →
  东财 60 日涨幅榜 → 东财近 5 日涨停池**。
  1. 同花顺 `limit_up_pool` 合并最近多个非空交易日的涨停池并集 + 腾讯批量行情补
     现价/流通市值；不依赖东财、无 Cookie，且天然覆盖近期情绪核心；
  2. 新浪当日涨幅榜 → 同花顺不可用时只反映今天强势；
  3. 东财 `clist` → 前两档都不可用时再回退，保留原 60 日强势口径；
  4. 东财 `push2ex` → 最后兜底。
  实时刷新批量行情同样改为腾讯优先，只有腾讯缺失的代码才回退东财，正常路径不再刷
  节点 502 日志。雪球只作为日K第三档，腾讯/新浪正常时不会触发雪球400。
  回落时 `degraded` 字段写明原因与口径变化，前端显示**橙色告警（不是红色报错）**，
  `pool_source` 显示实际来源。⚠️ **主源返回空列表也要回落**，不能当成"今天就这些标的"
  （实测 2026-12-01 09:25 东财 clist 整个域 `data=None`，两档回落都验证过）。
- ⚠️ **盘中必须剔除今日未完成的 K 线**（`drop_partial_bar`）：东财日K 在盘中会返回当天那根
  进行中的 bar（收盘价=现价、量只有半天），拿它算均线/回撤/量比会**每秒跳变**，
  "到位/回撤"全部失真。规则：最后一根日期==今天且 `now.hour < 15` → 丢掉最后一根，
  一律按**上一交易日收盘**计算（`bars_as_of` + `intraday_trimmed` 回传，前端显示「基准 2026-11-30（盘中·用昨收）」）。
  实测 09:35 与前一晚收盘结果逐项一致（沈鼓集团 81.8 / 回撤 19.5% / 量比 1.26）。
- 性能：只对池子前 `limit`（默认 40）只拉日K，日K 按 `(code, 当日)` 缓存、结果缓存 300 秒；
  **首次约 60~70s，之后 0.0s**（页面显示「缓存」）。
- **买卖点位**（`build_plan()`，纯函数）：每行直接给可挂单的价格，不用自己换算。

  | 项 | 规则 |
  |---|---|
  | 买点轴 | 只在**现价下方/贴近**（`ma ≤ close×1.02`）的均线里选：优先**已首次触碰**的，其次已触及的，再按**级别高→低**（MA30=10 周线最强） |
  | 买点区间 | 轴 ±2% |
  | 止损 | 轴 × 0.97（**固定 −3%**） |
  | 目标1 / 目标2 | 20 日高点 × 0.98（到前高集中兑现）/ × 1.05（放量突破才看） |
  | 盈亏比 | (目标1 − 买点) / (买点 − 止损)；≥2 给 10% 仓位，<2 减半 5%，未到位置 0% |
  | 等回踩 | 所有均线都在现价上方 → `needs_pullback=True`，仓位 0%，标记「等回踩」 |

  ⚠️ **两条实测踩过并纠正的坑**：
  1. **买点轴不能无脑优先 MA30**：曾经的实现会出现"买点区间 122–127 而现价 115"（MA30 在头顶），
     荒谬且不可能成交。现在只从**现价下方的支撑**里选，全在头顶就标"等回踩"。
  2. **止损不能跟着远处的 MA30 跑**：曾有票算出止损 −22%（MA30 在半山腰）。现在固定 −3%：
     跌破买的那条均线就认错，短线纪律。
  3. 🔴 **点位必须换算成「不复权现价口径」**（`rescale_plan()`）：均线/回撤/评分用**前复权**序列
     是对的（消除除权缺口），但**可挂单价格不能是复权价**。实测 002086 东方海洋现价 **4.54**、
     而腾讯/雪球前复权序列最新一根是 **18.73**（因子陈旧），直接输出会给出 18.22–18.96 这种
     **实盘里不存在的买点**。换算基准必须是**上一交易日不复权收盘**：
     `现价 ÷ (1 + 今日涨幅%/100) ÷ 复权收盘`。
     ⚠️ 千万别用「现价」当基准 —— 那会把**今天盘中的涨跌**乘进计划（实测把 18.50 的买点算成了 18.01）。
- 📐 **技术面列**（`reversal_indicators.py`，纯函数，**不参与 100 分打分**）：把原来的 60 日涨幅/连板/均线/背离之外
  的常规技术指标补齐，作为**第三道执行闸门**（顺序：消息面 → 外围 → 技术面）。

  | 指标 | 口径 | 用途 |
  |---|---|---|
  | RSI(14) | **Wilder 平滑**（与行情软件一致），横盘=50 | ≥80 超买 → 执行降为「等回踩」；≤20 只标注 |
  | MACD | 12/26/9，金叉/死叉**发生在几天前** + DIF 零轴上下 + 红绿柱是否放大 | 死叉≤3 天且绿柱放大 → 最多「小仓试」 |
  | 均线排列 | MA5/10/20/30 严格多头 → bull，严格空头 → bear，其余 tangled | bear →「执行」降为「小仓试」 |
  | 缺口 | 回看 90 根日K，跳空 ≥0.15% 才算；**逐根判断之后是否已回补** | 未回补向下缺口=头顶压力；距现价 ≤1.5% → 不追 |
  | 摆动高低点 | 左右各 2 根的**唯一**极值（等高横盘不算枢轴） | 补充支撑/压力，悬停展示 |

  ⚠️ **铁律：只降级、不升级**。技术面再好也不能把「观察等位置」变成「明日可关注」，也不能把仓位调高 ——
  这样加了指标也不会把原有买点结论搅乱。反过来，RSI 超买/MACD 死叉/头顶缺口压力/空头排列会**下调**
  `today_action` 并写 `plan.tech_gate`（ok / overbought / dead_cross / gap_pressure / bear_ma）与
  `plan.gap_resistance` / `plan.gap_support`（同 `rescale_plan` 一起换算成现价口径）。
  ⚠️ **价格要换算**：缺口上下沿 / 摆动点都是**绝对价位**，实时模式里必须跟 `rescale_plan` 一起走
  `rescale_tech(profile, scale)` 换到现价口径，否则除权票会和可挂单价位对不上；RSI/MACD 是比值/差值，不换算。
  ⚠️ **日K 方向**：`reversal_indicators` 一律按**从旧到新**（与本项目一致）。stock-analysis 技能脚本里的
  `historical` 是**新→旧**，指标口径可以借，下标方向不能照抄（否则 RSI/缺口全算反）。
  实测交叉校验：600519 的摆动支撑 1450.10 / 1430.00 / 1420.00 与技能脚本输出**完全一致**。

- 🔀 **外围情绪作为执行闸门**（`gate_by_global()`，纯函数）：把「美股/日经/韩国KOSPI/恒生」的
  温度**真正接进执行判断**，而不只是显示一个徽标。输出的 `today/actionable` 与每行 `today_action`
  就是"今天到底能不能做"：

  | 外围 | 明日可关注 | 观察等位置 | 其他 |
  |---|---|---|---|
  | 热 / 偏暖 | **执行**，10%（**不因热加仓**） | 等回踩 | 不做 |
  | 中性 | 执行，10% | 等回踩 | 不做 |
  | 偏冷 | **小仓试 5%** | 等回踩 | 不做 |
  | 冰 | 小仓试 5%，**且要求回撤 ≥12%**，否则不做 | 不做 | 不做 |
  | 未知 | 按个股原仓位（不凭空改判） | 等回踩 | 不做 |

  - **卖出侧也随外围调整**：冷/冰 → 「到目标1 全部兑现，不恋战」；热/暖 → 「目标1 兑现一半，放量突破再看目标2」。
  - **总仓位上限**：热/暖/中性 20%，偏冷/冰 10%（每日 ≤2 只 × 单票 ≤10% 的框架内再收紧）。
  - 顶部徽标「今日可执行 N 只 · 仓位上限 X%」，悬停列可执行名单。
  - ⚠️ 这套是**闸门不是评分**：外围不会改变个股分数与"明日可关注"的判定，只决定**今天做不做、几成仓、怎么卖**。
    所以你会看到「明日可关注」但「今日执行=不做」的组合（外围冰 + 回撤不够深），这是刻意的。
- 只读：只输出筛选结果与「明日关注/观察/不建议」+ 点位参考 + 今日执行状态，不推送、不下单。
- 前端：`ReversalPanel.tsx`（第四个 `<Tabs.Tab value="reversal">`）；`api.ts` 的 `fetchReversal(force, limit)`。
- 测试：`tests/test_reversal_scan.py`（30 例）+ `tests/test_reversal_fallback.py`（13 例：
  涨停池/新浪行的转换、盘中剔 bar 的四种情形、**三级回落**（主源异常/主源返回空/全部失败/主源正常））
  + `tests/test_reversal_plan.py`（13 例：买点轴选支撑/忽略头顶均线/全在头顶→等回踩/字符串 key 兼容/
  **止损固定 −3%**/目标与盈亏比/仓位分档/边界）
  + `tests/test_reversal_gate.py`（16 例：热/暖/中性执行但不加仓、冷市减半、**冰市要求回撤≥12%**、
  未知档回落个股仓位、卖出提示随外围切换、不改入参、空 plan 容错）
  + `tests/test_reversal_indicators.py`（33 例：RSI 涨/跌/横盘/数据不足、MACD 金叉识别与零轴、
  均线三态与字符串 key、向上/向下缺口与**回补判定**、微小跳空过滤、等高 K 线不算枢轴、
  `tech_profile` 字段完整性、**技术闸门只降不升**（超买降级/不升级观察/不提高仓位/缺口压力/死叉限仓/空 plan 容错））。

### 外围市场情绪（`GET /api/global`，叠加在所有策略页签）
把**美股 + 亚太 + 恒生**合成一个「暖 → 冰」的温度，用来判断当天该不该出手。

| 指数 | 代码 | 源 | 权重 | 为什么选它 |
|---|---|---|---|---|
| 纳斯达克 | `usIXIC` | 腾讯 `qt.gtimg.cn` | 30% | 科技/成长情绪主锚 |
| 道琼斯 | `usDJI` | 腾讯 | 15% | 传统权重 |
| 标普500 | `usINX` | 腾讯 | 15% | 大盘广度 |
| 日经225 | `b_NKY` | 新浪 `hq.sinajs.cn` | 15% | **亚太同时段**，A 股盘中情绪的同步参照 |
| 韩国KOSPI | `b_KOSPI` | 新浪 | 10% | 亚太同时段（半导体权重高） |
| 恒生指数 | `hkHSI` | 腾讯 | 15% | 中国资产的外盘定价 |

- 温度 = **按权重加权平均涨跌幅**；缺失的指数**剔除并按剩余权重归一化，绝不补 0**（`coverage` 显示覆盖了多少权重）。
- 档位：≥+1.0% 热 / +0.3~1.0 偏暖 / −0.3~+0.3 中性 / −1.0~−0.3 偏冷 / <−1.0 **冰**。
- 另给 `consensus`（上涨家数/有效指数数）判断"全体同向还是分裂"。
- ⚠️ **美股是隔夜收盘**（字段 `data_time` 自带时间戳，如 `2026-11-27 14:15:59`），
  日经/KOSPI 是**当日 14:30 收盘**，恒生当日收盘 —— 展示时必须标明，别让人误读成"实时"。
- **只提示不改硬逻辑**：`advice` 按档位给仓位建议（冰→优先防守；热→警惕一致性过热），
  但不参与 `reversal_scan` / `board_scan` 的评分与筛选。
- 接入：`/api/global` 单独可查；同时**嵌入** `/api/reversal` 与 `/api/board` 的 `global` 字段
  （各页签顶部一个徽标，悬停看每个指数涨跌与时间）。外围挂了只让徽标显示「未知」，
  **绝不影响选股结果**（`_global_mood()` 全包在 try 里，失败返回 None）。
- 缓存 120 秒，2 个请求（1 腾讯 + 1 新浪）。
- 前端：`GlobalMoodBadge.tsx`（徽标 + `GlobalRows` 小表）；市场指标页多一张「外围情绪」卡。
- 测试：`tests/test_global_mood.py`（15 例：档位边界/缺失指数归一化（**不补 0**）/
  上涨家数/腾讯行解析/新浪行解析/顺序与 ok 标记/权重和为 1/建议文案）。

### 竞价买入决策（9:25）与我的持仓
- **竞价决策**：`monitor.evaluate_auction_buy()`（纯函数）在 9:15–9:25 对上一次扫榜出的真龙给「可买 / 观察 / 不参与 + 买入价格区间 + 建议股数 + 置信度」。
  分档：竞价涨幅 ≤`AUCTION_BUY_MAX_PCT`(3%) → 可买（区间到 +2%）；3%~`AUCTION_WATCH_MAX_PCT`(5%) → 观察（区间收到 +1%）；>5% 或一字板或低开超 3% → 不参与。连板 ≥4 降级为观察，市场温度越界/板块走弱直接否决。
  > ⚠️ **口径提醒**：开盘买入属**追高**，实测次日开盘买入 T+1 胜率约 43%、均值 −0.32%（样本 7），而项目回测的「等回调、最低价买入」为 +12.88% / 胜率 73.6%（53 笔）。所以默认偏保守，高开越多越不给买点。
- **/api/auction 的日期语义**：默认取**最近一个有真龙入库的交易日**（跨零点后按"今天"查会查空）——用 `_latest_dragon_date()`。
- **我的持仓**：`dragon_quant/holdings.py`，落 `<DQ_DATA_DIR>/holdings.json`（原子写，**不动 SQLite 表结构**）。支持百分比或绝对价止盈止损（默认 +8% / −4%），判定动作 `止盈/止损/保本/持有/待行情`。
  > **A 股 T+1**：当天买入即便触价也只标 `executable=False`（明日可执行），绝不发"今天能卖"的假信号。
  > 保本提示：浮盈曾达 +5% 后回落到 +1% 以内 → 建议把止损上移到成本。
- 接口：`GET/POST /api/holdings`、`PATCH/DELETE /api/holdings/{id}`、`POST /api/holdings/{clear,settings}`、`GET /api/auction`；实时判定随 `/api/monitor/stream` 的 `tick.holdings` / `tick.holdings_summary` / `tick.auction` 下发。
- **风控校验**：止盈/止损与成本的关系会被拦（止损 ≥ 止盈、止损 ≥ 成本、止盈 ≤ 成本都报 400），避免"一开仓就同时触价"。校验是**先校验后落值**，失败不会留下半改的内存对象。
- **卖出信号留痕**：触发的止盈/止损/保本会追加到 `Save/sell_signals_YYYY.M.D.txt`（与买入信号分开文件；命名同样**不补零**），每个代码每日只写一次防刷屏，并标注 `可执行` / `T+1待明日`。
- ⚠️ **不要同时跑两个盘中监测实例**（例如两个网页版进程）：都会轮询腾讯/同花顺且写 `Save/buy_signals_*.txt` 的同一文件，互相干扰并放大被限流的风险。

### Web UI 前端构建
源码 `web_ui/frontend/`（Vite+React+TS+Mantine），产物 `web_ui/dist/`（已入库随包分发）。运行期仅靠 Python stdlib 托管，**不需要 Node**；改前端时才需 `npm run build`。

**日期一律中文显示**：Mantine v7 日期控件默认英文，中文化依赖 `main.tsx` 的 `dayjs/locale/zh-cn` + `dayjs.locale("zh-cn")` + `<DatesProvider settings={{locale:"zh-cn", firstDayOfWeek:1}}>`；展示用 `utils.ts` 的 `fmtCnDate`/`fmtCnDateTime`，但**提交给后端的日期仍是 ISO `YYYY-MM-DD`**（`valueFormat` 只改显示）。注意 `DatePickerInput` 在 Mantine 7 渲染为 `<button>`，选择器要用 `button.mantine-DatePickerInput-input`。

### 评分器接口约定
评分器统一签名，是 **cache 消费者**（只读 `cache.get(key)`，不发请求）：
```python
def score(code: str, cache: DataCache, **kwargs) -> ScoreResult
```
- `scorers/aggregator.evaluate()` 统一调度五维 + 门槛聚合，产出 `DragonVerdict`。
- cache 键：`kline:1min:{code}` / `kline:1min:000001`（大盘）/ `kline:1min:sector:{s}` / `kline:5min:sector:{s}`（10日历史）/ `quotes:batch`（含盘口）/ `sector:components:{s}`。
- 阈值/权重集中在 `scorers/registry.py`，便于回测调参。

### 必须遵守的约束
- **运行时依赖**：`playwright` 为必选（Cookie 自动获取 + 浏览器辅助）；其余仅用 Python 3 标准库。
- **跨平台**：数据目录用 `DQ_DATA_DIR` 覆盖，默认按平台存。
- **线程安全**：DataCache 操作持 `threading.Lock`；DB 每次操作独立连接 + WAL。
- **历史兼容**：旧 `*_v1` 表可显式查询；新扫描固定使用 `scorers/` 与 `*_v2` 表，不再保留旧四维评分代码。
- **界面只有网页版（H5）**：桌面 Tk 版已于 2026-10 删除（`gui.py` / `打开界面.bat` / `dragon-quant gui` 子命令 / `dragon-quant-gui` 入口点 / `packaging/` 桌面打包），**不得以任何形式恢复**（备份在仓库外的 `C:\Client\dq-desktop-backup`，仅供查阅）。新功能与修复只改 `web_ui/`（前端 `frontend/` + api/jobs/server/launcher）与 `dragon_quant/` 逻辑层；H5 与 CLI 共用同一套逻辑，**不要为界面另起一套业务代码**。

### AI Agent 协作规范
> **任何代码修改或破坏性操作前，先输出技术方案（改动范围、涉及文件、风险点），等待用户确认后再执行。** 纯查询类操作（读文件、查数据库、搜索代码）不受此限。

> ⚠️ **验证破坏性功能必须另起数据目录**：`DQ_DATA_DIR` 默认是用户的真实库。测试「清理/删除/重置」类接口时，先 `$env:DQ_DATA_DIR = "$env:TEMP\dq_test_data"`（本机还要设 `DQ_SAVE_DIR`），验证完再确认真实库行数未变。
> 同理：不要在服务运行时并发跑 `unittest`（会清空 `data/logs`、撞 `data/dragon.db` 的 WAL）；不要在真实库上跑 `data cookie-fetch`（会真写并覆盖 `cookies/xueqiu`）。
> H5 侧已加护栏：`POST /api/storage/clear {target:"all"}` 与 `POST /api/logs/clear`（不带 `days`）都必须显式 `confirm=true`，否则返回 400 —— 因为 `StorageManager.clear_logs(days=None)` / `clear_all()` 会 `delete_all_scan_logs` **清空整张日志表**。

### Cookie 失效处理
板块数据用同花顺（无需 Cookie）。个股依赖雪球 Cookie（有效期几天到数周），返回空/403 先查雪球 Cookie 状态。

### Git 规范
- 仓库：`gitBingxu/dragon-quant`；main 合入需 CODEOWNERS 审批。
- Commit 风格：中文 + emoji 前缀（见 git log）。
- **文档同步（强制）**：每次提交涉及功能/命令/接口/数据源/表结构变更时，**必须在同一 commit 内同步更新 `AGENTS.md` 与 `README.md`**，保证文档与代码一致；纯文档或纯内部重构可酌情豁免。
- **代码地图（codemap）**：模块结构/调用链/数据流有较大调整后，用 `/codemap` skill（`.trae/skills/codemap/`）生成或刷新 `CODEMAP.md`（执行路径、任务导航、不变式），供 agent 与人快速导航。
- **项目作业手册（dragon-quant skill）**：`.trae/skills/dragon-quant/`（团队可见、随仓库分发）是面向 AI agent 的项目作业手册，含环境与运行方式、代码地图与任务导航、Phase A→F 调用链、五维评分、四数据源反爬铁律、存储层 schema/API/陷阱、回测/监控/WebUI、不变式与排障手册，另有 `references/` 四份细节文档。**改代码前先读它**；模块结构/调用链/数据流有大调整时同步更新。
  > DSH（DeepSeek Harness）加载的是**工作区根**的 `.dsh/skills/dragon-quant/`（host 以工作区根为项目根解析 skill 根；仓库子目录里的 `.dsh/skills/` 不会被发现）。两份内容需保持一致。

---

## 当前状态

### ✅ 已完成
- 五维「识别真龙」评分器 `scorers/`（带动/领涨/抗跌/流动/资金承接 + 门槛加权聚合），由 `scan` 命令触发
- 4 个 Provider（同花顺/东财/雪球/腾讯）含完整反爬；同花顺**行业板块**数据源（排行 curl+多页+本地排序+403退避、成分股、当日1分K、历史5分K）
- 封单数据走腾讯 gtimg 收盘盘口（`Quote.bid1_volume`）
- DB 概念板块黑名单表 + CLI `blacklist` 管理
- v2 物理分表（`scans_v2` / `scan_stocks_v2` / `scan_logs_v2` / `dragons_v2`）+ `review --source v1` 历史兼容 / Web UI source 切换
- 量价分析 `vpa/`、结构化日志 `logging/`、统一持久化 `storage/`、交易日历 `utils/trading.py`、龙头回测 `review.py`、Web UI
- 盘中买入监测 `monitor.py` + `web_ui/jobs.py::MonitorRunner`：默认关闭开关、竞价 5 秒、连续竞价默认 5 分钟、页面提示与信号文件
- 全量单测覆盖 `tests/test_scorers.py`、`tests/test_storage.py` 等核心路径

### ⚠️ 待完成/观察
- 同花顺数据网关 403 频控：高频访问会临时封 IP（已加退避重试，正常每日一两次扫描不触发）
- 东财历史 K 线 CDN 节点稳定性（保留备用链路）

### 📝 已知修复
- 同花顺排行字段 `tradezdf`→`zdf`，修复领跌榜全为正值的 bug
- v2 领涨性涨幅分位样本由「成分股」改为「候选池」，杜绝未拉日K成分股的 0 值污染
  （**2026-09 再改为「全市场同行业涨停股」，见 `peers.py`** —— 候选池口径下中位只有 1 只，
  分位恒为 0，等于白扣分）
- v2 归一化涨幅曲线改用 `KBar.pct`，避免用首分钟价误当昨收
- v2 资金承接强度改为正向口径（出逃规模越大 + 拉升越高 → 分越高）
- `leadership.s_pct` 在 n<2（无法排名）时由返回 0 改为返回中性分 `PCT_NEUTRAL=50`
  —— 原实现对「同行业只有自己」的票平白扣 25 分（权重 0.25 × 100）
