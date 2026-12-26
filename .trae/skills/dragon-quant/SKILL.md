---
name: dragon-quant
description: dragon-quant（龙头战法量化筛选系统）的完整作业手册：项目布局、CLI/orchestrator Phase A→F 调用链、五维「识别真龙」评分体系与 registry 调参、同花顺/雪球/腾讯/东财四数据源反爬铁律、SQLite *_v1/*_v2 分表与 5 日去重、回测/监控/WebUI、运行与测试环境、以及破坏即出 bug 的不变式。凡在本仓库改代码、加数据源、调权重、动表结构、跑测试或排查评分/数据异常时使用。
whenToUse: 需要理解、修改、测试或排查 dragon-quant 项目（仓库在工作区 C:\Client\dragon-quant 下的 dragon-quant\ 子目录）时加载；纯查询类只读操作可只读本 skill 的「不变式」与「陷阱」两节。
---

# dragon-quant 作业手册

> 本文是**我（agent）在本仓库干活时唯一需要先读的操作手册**。
> `README.md` = 对外说明；`AGENTS.md` = 团队操作手册；`CODEMAP.md` = 导航/语义层；`.trae/skills/codemap/` = 生成 CODEMAP 的 skill。
> 本文件不替代它们，而是把「我实际动手时必须知道的东西」压缩成一份可执行清单。

---

## 0. 四条铁律（先记住，再往下看）

1. **先出方案再动手**：`AGENTS.md` 明令——任何**代码修改或破坏性操作**前，先输出技术方案（改动范围、涉及文件、风险点），等用户确认后再执行。纯查询（读文件、查库、搜代码）不受限。
2. **文档同步（强制）**：涉及功能/命令/接口/数据源/表结构的提交，**必须在同一 commit 内同步更新 `AGENTS.md` 与 `README.md`**；纯文档或纯内部重构可豁免。
3. **`*_v1` 是历史数据，只能读不能写**：主流程固定 v2。任何"顺手把 v1 也改一下"的举动都会破坏历史数据兼容。
4. **绝不在真实数据目录上做破坏性验证**：`DQ_DATA_DIR` 默认指向 `C:\Client\dragon-quant\data`，那是**用户的真实库**。做"清理/删除/重置"类验证时**必须另起临时目录**（如 `$env:DQ_DATA_DIR = "$env:TEMP\dq_test_data"`），并在验证后确认真实库行数未变。
   > 已出过事故：验证 H5 的清理接口时，`POST /api/logs/clear` / `POST /api/storage/clear` 把真实的 `scan_logs_v2` **1856 行历史日志清空了**（`StorageManager.clear_logs(days=None)` 与 `clear_all()` 都走 `delete_all_scan_logs` 清空整表）。
   > 同理：**不要在服务运行时并发跑 `unittest`**（它会把 `data/logs` 清空、撞 `data/dragon.db` 的 WAL），也不要在真实库上跑 `data cookie-fetch`（会真写 `<DATA_DIR>/cookies/xueqiu`，覆盖用户 Cookie）。
   > 现在 H5 侧已加护栏：`storage/clear all`、`logs/clear`（无 days）必须带 `confirm=true`，否则 400。
5. **界面只有网页版（H5）**：桌面 Tk 版已于 2026-10 删除（`gui.py` / `打开界面.bat` / `dragon-quant gui` 子命令 / `dragon-quant-gui` 入口点 / `packaging/` 桌面打包），**不得以任何形式恢复**；备份只在仓库外 `C:\Client\dq-desktop-backup`。新功能与修复只改 `web_ui/`（前端 `frontend/` + `api.py`/`jobs.py`/`server.py`/`launcher.py`）与 `dragon_quant/` 逻辑层，H5 与 CLI 共用同一套逻辑。

---

## 1. 环境与运行（这一步不做对，后面全错）

### 1.1 路径布局 —— 仓库在**嵌套子目录**里

工作区 `C:\Client\dragon-quant\` 只是外壳，代码在**子目录**中：

| 用途 | 绝对路径 |
|---|---|
| **仓库根 / git 根**（含 `.git`） | `C:\Client\dragon-quant\dragon-quant` |
| **工作区根 / DSH 项目根**（`.git` 已移除） | `C:\Client\dragon-quant` |
| 源码包 | `…\dragon-quant\dragon_quant\` |
| Web UI 包（`web_ui`，与 `dragon_quant` 平级） | `…\dragon-quant\web_ui\` |
| 虚拟环境 | `…\dragon-quant\.venv`（Python 3.12.14，`pip install -e .` 已装） |
| **运行期数据目录**（`DQ_DATA_DIR`） | `C:\Client\dragon-quant\data`（含 `dragon.db`） |
| **扫榜输出**（`DQ_SAVE_DIR`） | `C:\Client\dragon-quant\Save\` |
| 本 skill（DSH 加载路径） | `C:\Client\dragon-quant\.dsh\skills\dragon-quant\` |
| 仓库内镜像（团队可见） | `…\dragon-quant\.trae\skills\dragon-quant\` |

> ⚠️ **skill 发现机制（实测确认）**：host 取**会话工作区根**，往上找最近的 `.git` 作为项目根，再读 `<项目根>/.dsh/skills`。
> 本工作区根没有 `.git` → 项目根 = `C:\Client\dragon-quant`。所以 skill **只认工作区根的 `.dsh/skills/`**；放进仓库子目录的 `.dsh/skills/` 实测 **0 candidates**（不被发现）。若将来给工作区根加 `.git`，项目根仍是工作区根，结论不变。
> 运行命令时把工具调用的 `workdir` 设为**仓库根**（见 1.2），不要依赖进程 cwd 找包。

> ⚠️ **两份数据库**：`Paths` 未设 `DQ_DATA_DIR` 时落到 `%APPDATA%\dragon-quant`（该目录**也存在一份 `dragon.db`**）。网页版启动脚本 `打开网页版.bat` 通过注入 `DQ_DATA_DIR`/`DQ_SAVE_DIR` 指向工作区那份。**分析数据前先确认读的是哪个库**，两份内容不同。

### 1.2 必须用的 venv —— `PATH` 上没有可用的 python

```
C:\Client\dragon-quant\dragon-quant\.venv\Scripts\python.exe
```
- `PATH` 上的 `python.exe` 是 Microsoft Store 存根，**不可用**。
- `git` **不在 PATH**（`.git` 存在，但 shell 里直接调 `git` 会 CommandNotFound）。
- **测试无 pytest**：`.venv` 里没有 pytest，测试是 `unittest` 写的（218 例）。用 unittest 跑，别去 pip 装东西。
- 跑命令时 **`workdir` 用仓库根** `C:\Client\dragon-quant\dragon-quant`（`dragon_quant` 与 `web_ui` 是顶层包，靠 editable install 的 `.pth` 解析到仓库根）。

### 1.3 标准命令

```powershell
$py = "C:\Client\dragon-quant\dragon-quant\.venv\Scripts\python.exe"
$env:DQ_DATA_DIR = "C:\Client\dragon-quant\data"   # 对齐网页版运行的数据
# workdir 必须是 C:\Client\dragon-quant\dragon-quant

& $py -m dragon_quant -v                 # dragon-quant 0.4.2
& $py -m dragon_quant -h
& $py -m dragon_quant scan --top 25      # 默认命令就是 scan
& $py -m dragon_quant data cookie-status # 动手前先看 Cookie 是否活着
& $py -m dragon_quant logs summary --date 20260917
```

跑测试（218 例，约 22s）：
```powershell
& $py -m unittest discover -s tests -t . -v
```

> **已知基线**：218 例中 **217 通过、1 error**，是 `tests/test_storage.py` teardown 在 Windows 上删临时 `test.db` 撞文件锁（`WinError 32`），**既有环境问题，不是回归**。判断回归请比对"是否只有这 1 例"。

### 1.4 Cookie 现状

- **同花顺不需要 Cookie**（curl + GBK 直取）。
- **雪球 Cookie 是扫榜的硬依赖**（个股日K/分时）。失效表现：返回空/403 → 先查 `data cookie-status`。
- Cookie 文件在 `DQ_DATA_DIR/cookies/`：`xueqiu` / `eastmoney` / `eastmoney_his`。

---

## 2. 代码地图（改哪里）

```
dragon_quant/
├── __main__.py / __init__.py    入口（python -m dragon_quant）
├── _version.py                  __version__ = "0.4.2"
├── cli.py                 651行 argparse CLI：scan/logs/data/blacklist/review/vpa/storage/web
├── orchestrator.py        828行 主流程 scan()：Phase A→F
├── data.py                240行 原子数据查询 API（provider 懒加载单例）
├── rate_limit.py          133行 RateLimiter：按 provider 串行
├── review.py              294行 龙头回测 run_review()
├── monitor.py             444行 盘中买入监测 IntradayBuyMonitor
├── providers/             base(74) ths(489) eastmoney(498) xueqiu(208) tencent(192) browser(231) cookie(274)
├── scorers/               base(89) registry(92) drive(278) leadership(71) anti_drop(179)
│                          liquidity(97) absorption(266) aggregator(74)
├── storage/               db(1414) manager(121) paths(45)
├── cache/data_cache.py    324行 内存 + 交易日磁盘双缓存
├── logging/               logger(168) reporter(185) query(97)
├── vpa/                   engine(111) + factors/{vol_amount,trend_verify,breakout,divergence}
├── utils/trading.py       75行 交易日历/涨停判定/买入日定位
└── models/types.py        93行 KBar/StockInfo/Quote/SectorPerformance/Candidate/ScoreResult
web_ui/                    server(HTTP门面/SSE/令牌) + api(路由表) + jobs(作业模型)
                           + launcher(网页版启动器) + frontend/(Vite+React+TS) + dist/(已入库)
tests/                     16 个 unittest 文件，218 例
packaging/                 DragonQuant.spec + build_exe.bat（PyInstaller）
```

### 任务导航表

| 想做什么 | 主改文件 | 关联 / 注意 |
|---|---|---|
| 调权重/门槛/阈值 | `scorers/registry.py` | 常量**必须**集中于此，算法文件只引用 |
| 改某一维算法 | `scorers/{drive,leadership,anti_drop,liquidity,absorption}.py` | 共享工具在 `scorers/base.py` |
| 改门槛/聚合规则 | `scorers/aggregator.py` | `_HARD_DIMS` 决定哪几维设门槛 |
| 改候选筛选/排序 | `orchestrator.py` Phase A/B/C | 候选 = 领涨行业当日**全部**涨停股 |
| 改 Phase D 预填数据 | `orchestrator.py` Phase D | **同步** `scorers` 的 cache 键读写 |
| 加/改数据源 | `providers/base.py` + 具体 provider | 新方法用**默认 `NotImplementedError`** |
| 改板块数据源 | `providers/ths.py` URL 常量段 | 排行字段铁律 `zdf`；`/thshy/` 详情页 |
| 改表结构/入库 | `storage/db.py` | `_tables()`/`_create_versioned_tables`；别改表名 |
| 加 CLI 命令 | `cli.py`（parser + dispatch + `_cmd_*`） | 同步 README/AGENTS |
| 改回测 | `review.py` | 写回 8 个 review 列 |
| 改盘中买入策略 | `monitor.py`（阈值在 `MonitorConfig`） | H5 开关在 `POST /api/monitor/start|stop` |
| 改网页界面（唯一图形界面） | `web_ui/frontend/src/` | 改完必须 `npm run build` → `web_ui/dist/`；后端看 `api.py`/`jobs.py` |
| 改 H5 网页界面 | `web_ui/{server,api,jobs,launcher}.py` + `web_ui/frontend/` | 见 §7.5；改前端后必须 `npm run build` |
| 改回测 Web UI | `web_ui/frontend/` → `npm run build` → `web_ui/dist/` | 运行期**不需要 Node** |
| 生成代码地图 | `.trae/skills/codemap/` | 结构大改后刷新 `CODEMAP.md` |

---

## 3. 主流程：scan 的 Phase A→F

入口：`cli.py:57 _cmd_scan` → `orchestrator.scan()`（`orchestrator.py:286`），`source` 硬编码 `"v2"`（`:318`）。

**Phase 0 — 两道前置闸门（`:321`）**
1. **交易时段拦截**：工作日 9:00–15:00 直接返回 `{"error": "未收盘"}`，不做任何请求；`--force` 才放行。
2. **DB 结果缓存（三步）**：先按今天查 `get_latest_scan_by_date(today, top_n)`；未命中则用雪球分时 K 确定最近交易日再查；命中且 `raw_output` 非空 → 直接打印缓存返回，不扫。

| Phase | 做什么 | 关键位置 |
|---|---|---|
| **A 板块排行** | 同花顺行业涨跌幅榜，黑名单过滤后取领涨 **Top5** + 领跌 **Top20** | `:403-442`；`_sector_ok` `:415` |
| **B 候选筛选** | 每领涨行业拉**全部**成分股 → 过滤 ST/双创(30,68)/北交所(8,92) → 取当日涨停(pct≥9.9) | `:447-524`；`_is_valid_candidate` `:132` |
| **C 连板+排序** | 用日K算连板天数与 5 日涨幅 → 写 `Candidate.board_count` / `fived_pct` → 按(连板,概念数)降序 | `:526-549`；`:149` `:165` |
| **D 并发预填** | RateLimiter 并发拉：板块10日5分K + 领涨板块当日1分K + 大盘(000001)1分K + 全候选1分K + 腾讯批量行情 | `:551-592` |
| **E 打分** | 注入 `__meta__:*` → 对候选池**全部**个股调 `aggregator.evaluate` | `:594-633`；`_score_one` `:194` |
| **F 输出+持久化** | 排序 → 自然语言报告 → `report_text` 写盘 → SQLite `*_v2` → 5 日去重 | `:635-819` |

总耗时约 40–80s（受网络/并发/候选数影响）。

**输出产物**
- `RESULTS_DIR/scan_report_v2_<YYYYMMDD_HHMMSS>.txt`（UTF-8，emoji 必须 utf-8）
- `scan_id = f"{source}_{timestamp[:8]}_{top_n}"`，如 **`v2_20260519_25`**
- DB：`scans_v2` / `scan_stocks_v2` / `scan_logs_v2` / `dragons_v2`

> ⚠️ `scan_id` 是 `v2_YYYYMMDD_topN`，**`scan_id[:8]` 不是日期**（`"v2_202605"`）。日期要从 `scan_date` 列取。

**provider 磁盘缓存**（`orchestrator.py:101 _cached_fetch`）
- 落盘位置：`DQ_DATA_DIR/cache/provider/<trade_date>/<key>__<namespace>.json`（namespace 扫榜用 `v2`）。
- 命中即**不进 limiter 队列**，所以重复 scan 很快。
- 空结果/None **不落盘**（`_cache_worth_writing` `:92`），避免把 403 空响应冻结进缓存。
- `--force` 只跳过交易时段拦截 + DB 结果缓存，**仍复用** provider 磁盘缓存；要强制重拉用 `--no-cache`（`refresh_provider_cache`）。
- 盘中 `--force` 闯入时 `volatile=True`：只写内存不落盘，防止盘中数据污染收盘后复用（`:389`）。

---

## 4. 五维「识别真龙」评分体系

**门槛 + 加权两段式**（`scorers/aggregator.py`）：四大特征任一 < 门槛 → `is_true_dragon=False` 一票否决；`absorption` **不否决**，仅加权贡献。通过者按 `composite` 降序赋 `rank`。

| 维度 | 键/权重 | 门槛 | 子因子（权重） | 数据来源（cache 键） |
|---|---|---|---|---|
| 带动性 | `drive` 30% | 40 | 封板最早 .40 / 带动板块 .35 / 板块共鸣 .25 | `kline:1min:{code}`、`kline:1min:sector:*`、`sector:components:*`、`quotes:batch` |
| 领涨性 | `leadership` 25% | 40 | 连板最多 .50 / 5日涨幅分位 .50 | `Candidate.board_count` / `.fived_pct`（Phase C 写入） |
| 抗跌性 | `anti_drop` 15% | 35 | 大盘基准 .60 / 板块基准 .40，各自 横盘稳住 .6 + 率先起飞 .4 | `kline:1min:{code}`、`kline:1min:000001`、`kline:1min:sector:*` |
| 流动性 | `liquidity` 20% | 35 | 换手充沛度 .50 / 封板质量 .50 | `quotes:batch`、`kline:1min:{code}`、`sector:components:*` |
| 资金承接 | `absorption` 10% | **无** | 事件三维 强度 .40 / 广度 .20 / 持续 .40 | `kline:5min:sector:*`（10 交易日） |

**兜底语义（改算法前必读）**
- 单维抛异常 → `aggregator.evaluate` 捕 `Exception`，该维记 **50 分中性**并写 `details["error"]`，**不影响其他维**（`aggregator.py:46`）。
- 各维缺数据时多为**中性分兜底**而非 0：`absorption` 50（`ABS_NEUTRAL`）、`anti_drop` 65（`ANTIDROP_NEUTRAL`）；`leadership` 样本 <2 时置 `degraded`。
- 因此**"某维恒为中性分"通常意味着 Phase D 没预填对应 cache 键**，而不是算法坏了——先查 cache 键，再查算法。
- `desc_rank_score`（`base.py:69`）：`(1 − r/n) × 100`，**n≤1 返回 0**（单样本无相对优势）。
- 归一化涨幅曲线 `gain_curve`（`base.py:50`）直接取 **`KBar.pct`**，不用首分钟价当昨收（历史 bug）。

> 详细算法（脉冲因果检测、跳水段识别、虹吸事件判定）见 `references/scoring.md`。

---

## 5. 数据源与反爬铁律

| 源 | 用途 | 认证 | 关键约束 |
|---|---|---|---|
| **同花顺 ths** | 行业排行 / 成分股 / 板块1分K / 历史5分K | **无需** | curl + GBK；`field=zdf` 铁律；403 退避 |
| **雪球 xueqiu** | 个股日K / 当日1分K | **需 Cookie** | Referer `https://xueqiu.com/S/{SH\|SZ}{code}` |
| **腾讯 tencent** | 批量行情 + 收盘盘口 | **零认证** | 封单取 `f[10]`（手） |
| **东财 eastmoney** | 备用链路，默认不参与扫描 | Cookie（2 个域） | DoH 多 CDN 轮询，全失败 fail-fast |

**五条铁律（破坏即出 bug）**
1. **板块排行必须 `field=zdf`（涨跌幅）**。旧 `tradezdf` 是资金流字段，**无视 order/page**，永远返回固定 50 行资金流入板块 —— 这曾导致"领跌榜全是正值"的 bug。见 `ths.py:43`。
2. **单页 DOM 非严格有序**：必须抓多页（`RANKING_MAX_PAGES=3`）后**本地**按 pct 排序（`ths.py:292`）。
3. **封单单位**：封单强度 = `Quote.bid1_volume ÷ Quote.volume`，二者同为腾讯 gtimg「**手**」，**禁与雪球成交量(股)混用**（否则 100 倍误差）。
4. **粒度**：当日盘中时序对比**一律 1 分K**（个股/板块/大盘对齐）；资金承接回看用**5 分K 历史**。`base.py` 的 `MIN_BUCKET_MS=60_000` / `FIVE_BUCKET_MS=300_000`。
5. **周期性码与 innerCode**：板块历史5分K 用 `/v6/line/48_{inner}/30/last1000.js`（**30=5分**）；行业板块 `clid` 即 code 本身（881xxx），已硬编码短路避免详情页抖动（`ths.py:374`）。

**限流**：`RateLimiter` 按 **provider 名**分组串行（`rate_limit.py:103` `_key` 只返回 provider，endpoint 不参与分组）+ 随机延迟；不同 provider 自由并发。扫榜用 `provider_delays={"eastmoney": (1.5,2.5), "ths": (0.3,0.6)}`。

> 详细 URL/解析/退避细节见 `references/data-sources.md`。

---

## 6. 存储层（SQLite）

**扁平模块，没有 DB 类**：`storage/db.py` 是 ~40 个函数 + 全局 `_lock`；`storage/__init__.py` **是空的**，只能 `from dragon_quant.storage import db`。
`init_db()` 在**模块导入时**执行（`db.py:1414`）。

**固定 10 张表**（`_ensure_schema` 永远把 `_v1` 和 `_v2` **都建出来**，`db.py:80`）：

| 表 | 用途 |
|---|---|
| `scans_v1/v2` | 每轮扫描元信息（含 `raw_output` 完整 JSON） |
| `scan_stocks_v1/v2` | 每轮全部评分结果（`UNIQUE(scan_id, code)`） |
| `dragons_v1/v2` | 入选龙头物化（`UNIQUE(trade_date, code)`） |
| `scan_logs_v1/v2` | 结构化日志 |
| `vpa_analysis` | 量价分析（**无版本**，`UNIQUE(trade_date, code)`） |
| `sector_blacklist` | 板块黑名单（**无版本**，`name` 主键） |

**版本路由**：`_normalize_source(source="v2")`（`:23`）→ `_tables(source)`（`:31`）→ 表名 `f"{stem}_{source}"`。**没有任何 SQL 硬编码 `_v1`/`_v2`**，默认值字面量全是 `"v2"`。

**候选池评分者版本列的真名是 `version`**（包版本号 `0.4.2`，`orchestrator.py:809` 传 `__version__`），`save_dragons` 对它是**直接覆写** `version=excluded.version`（`db.py:560`）。

> 🚩 **文档纠错**：`CODEMAP.md:49` 写的「同 `(trade_date, code)` 多次写入 `scorer_version` 并集去重」**在代码中不存在** —— 全仓库无 `scorer_version` 标识符，无并集/合并逻辑，schema 里也没有该列（`tests/test_storage.py:308` 还显式断言该列不在表里）。真实存在的是**表级隔离**：同 `(trade_date, code)` 在 v1/v2 落在不同物理表。以代码为准。

**5 日去重**（真实存在，但**实现重复在两处**，修改时必须同步）：
- 生产路径：`orchestrator.py:772-783`，带「跨日」守卫 `last_date < scan_date_fmt`；新 rank 更优则覆写，否则跳过。
- 库内路径：`db.py:676-684`（`rebuild_dragons_for_date`），**缺**同一条守卫。
- `trade_days_between(a,b)` = 含 b 不含 a（`utils/trading.py:31`）。

**必须保留、不可重命名**（历史数据兼容）：`_tables` 的 4 个表干、`source` 列与 `'v2'` 默认值、`dragons` 的 `UNIQUE(trade_date, code)`、review 的 8 个列名、`scan_id` 命名法、`VALID_SOURCES = {"v1","v2"}`。

> 完整 schema、索引、迁移与全部公开函数签名见 `references/storage.md`。

---

## 7. 回测 / 监控 / Web UI

**回测 `review.py`**
- `review_dragon(code, trade_date)` → `run_review(trade_date, top_n, force, source="v2")`。
- 算法：从 `dragons_v2` 取 `review_status='pending'` → 找入选后**第一个非一字板日**（`high != low`）→ **该日最低价**买入 → 收益窗口取**买入后第 2~5 个交易日**（跳过买入日与 T+1，A股 T+1）→ 最高价日 = `sell_date`/`sell_price`，算 `max_return_5d` / `max_return_hold_days` → 回撤窗口限定「买入日→峰值日」算 `max_drawdown_5d` → **回写 8 个 review 列**（`db.update_dragon_review`）。
- 未指定 `--date` 时自动筛「入选 5~20 交易日内」的 pending 票。
- 回测会**顺带跑 vpa 分析**并入库（异常隔离，失败不影响回测）。

**盘中买入 `monitor.py`**
- `IntradayBuyMonitor(MonitorConfig(...))`，`MonitorConfig` 是阈值唯一来源：`interval_seconds=300`、`auction_interval_seconds=5`、`market_temp_min/max=35/85`、`sector_min_pct=-0.5`、`max_buy_pct=7.0`、`min_volume_ratio=1.0`、`auction_min_pct/max_pct=0.5/5.0`、`rearm_seconds=600`。
- 时段 `market_phase()`：`auction`(9:15-9:25) / `freeze`(9:25-9:30) / `continuous`(9:30-11:30, 13:00-15:00) / `lunch` / `closed`。
- 目标 = 指定 `trade_date` 的 `dragons_v2` 中 `is_true_dragon is True` 的票。
- **市场温度是指数代理**（`sh000001/sz399001/sz399006/sh000300` 均值），**不是全市场涨跌家数**。
- 信号写入 `DQ_SAVE_DIR/buy_signals_YYYY.M.D.txt`；**不自动下单**。

**桌面 Tk 版已于 2026-10 删除（原 `gui.py` 1266 行 / 7 个页签 / `打开界面.bat`）**
- **不得恢复**：唯一图形界面是 H5。整套桌面文件（含 `packaging/` 的 PyInstaller 打包、`dragon-quant-gui` 入口点）已删除，备份只在仓库外 `C:\Client\dq-desktop-backup`（仅供查阅）。
- 原桌面版独有的「买点非阻塞弹窗」没有等价物：H5 是**页面内提示 + SSE `tick`**，功能等价、交互不同。
- 原桌面版把 `parse_cookie_paste()` 借给了 H5 —— 现已迁到 `dragon_quant/providers/cookie.py`（纯文本函数，不依赖 Tk），H5 从那里导入。

**Web UI / H5（网页版）**
- 入口：`python -m dragon_quant web [--lan] [--port] [--token] [--no-browser]`；Windows 双击 `打开网页版.bat`（= `web --lan`）。
- `web_ui/server.py` 用 stdlib **`ThreadingHTTPServer`**（**必须多线程** —— 扫榜 40~80s，单线程会把整站卡死）托管 `web_ui/dist/`，默认端口 **8765**。
- 分层：`server.py`(HTTP 门面/静态/SSE/令牌) → `api.py`(JSON 路由表，45 条) → `jobs.py`(后台作业 + 日志缓冲 + 阶段识别 + **盘中监测运行器**) → 业务模块；`launcher.py` 管局域网地址/令牌持久化/单实例。
- 长任务走**作业模型**：`POST /api/scan`、`/api/review`、`/api/cookie/fetch` 立即返回 `job_id`，前端订阅 `GET /api/jobs/{id}/stream`（**SSE**）拿日志与阶段；并发 scan 返回 **409**。
- **盘中监测**跑在网页进程内的守护线程里（`jobs.py::MonitorRunner`），由 `/api/monitor/start|stop` 驱动，`/api/monitor/stream` 用 SSE 推 `tick`（长驻流，**无 done 事件**）。信号落盘文件名必须**不补零**（`buy_signals_2026.9.17.txt`），与 `Save/` 里的历史信号文件逐字一致。
- **阶段识别**：`jobs.py` 从 stdout 的 `Phase X` 行识别（`orchestrator.scan()` **没有** progress 形参，别去加）。**阶段必须与日志行在写入时一起快照** —— 等读取时再取 `job.phase` 会串阶段（真实踩过）。
- **令牌**：`--lan` 绑 `0.0.0.0` 时启用，接受 `X-DQ-Token` 头或 `?token=`；持久化在 `<DQ_DATA_DIR>/h5_token.txt`，server 与 launcher **必须同一路径**，否则重启后手机书签失效。
- 运行期**不需要 Node**；只改前端时才 `web_ui/frontend/` 里 `npm run build`（`dist/` 已入库；Vite `base` 必须是相对 `./`）。
- **扫榜落盘**：作业结束后 `jobs.save_scan_snapshot(job, result)` 把本轮结果渲染成 `<Save>/YYYY-MM-DD.html`（同日第 N 个为 `YYYY-MM-DD-N.html`，不覆盖），内容 = `report_html.render_scan_html()` 的「结果表 + 折叠的本轮日志」；路径回传为 `result.saved_path`，前端在结果摘要里显示。落盘失败只打 stderr，**不把作业判成 error**。
- **唯一图形界面是 H5**（桌面 Tk 版已删）；H5 与 CLI 共用同一套逻辑层（`dragon_quant/`）与数据库，**不要为界面另起一套业务代码**。

---

## 8. 关键不变式（破坏即出 bug）

1. **评分器是纯 cache 消费者**：`score()` 只 `cache.get`，**绝不发网络请求**。需要新数据必须先在 orchestrator **Phase D 预填**对应键。
2. **主流程固定五维**：`scan` 与其隐藏别名 `scan_v2` 都走当前 `scorers/`；旧四维代码已删除。
3. **RateLimiter 按 provider 串行**防封；同花顺排行有 403 频控，须保留退避重试 + 页间延迟。
4. **封单单位铁律**：`bid1_volume ÷ volume`，同为腾讯「手」，禁与雪球（股）混用。
5. **粒度铁律**：当日时序对比一律 1 分K；资金承接回看用 5 分K 历史。
6. **板块排行字段铁律**：`field=zdf`；单页无序须本地排序。
7. **v2 表兼容**：新扫描固定写 `*_v2`，`scan_id` 保持 `v2_YYYYMMDD_topN`；`*_v1` 仅显式 `--source v1` 查询。
8. **provider 基类新方法用默认 `NotImplementedError`**（**不是** `@abstractmethod`），否则 `create_providers()` 实例化 4 个 provider 时立即崩 —— `ths` 的个股方法就是靠这个保持"未实现"。
9. **DI 顺序**：`orchestrator` 里 Phase B 先 `limiter.wait_all()` 再 `cache.get`，Phase D 同理 —— 打分前必须确保并发加载已落缓存。
10. **报告文件必须 UTF-8**：Windows 默认 GBK 写不了 emoji。

---

## 9. 高频陷阱（踩过的坑）

**存储层**
- `storage/db.py` **没有类**；`storage/__init__.py` 空。
- `_lock` **非重入**且**只加在写操作**上（读者无锁）→ 在 `_lock` 里包 `rebuild_dragons_for_date` 会**死锁**（它内部又调 `save_dragons`）。
- **列顺序即 API**：读者按 `r[0]..r[n]` **位置**解包。往 SELECT 里加列而不更新解包字典 → 静默错位。
- 外键 `scan_stocks.scan_id → scans.id` **是开启的**（`PRAGMA foreign_keys=ON`）→ 删父表前必须先删子表。
- `scan_id` 用 `INSERT OR REPLACE`：**同 source/date/top_n 重跑会整轮覆写**，不是追加。
- 生产写 **ISO 日期**（`YYYY-MM-DD`），`tests` 里塞 `YYYYMMDD`；5 日去重的 `last_date < scan_date_fmt` 是**字符串比较** —— 混用格式会静默失效。
- `is_true_dragon` 是**三态**（1/0/NULL），读者用 `bool(x) if x is not None else None` 保留 NULL。
- `query_dragons` 的 `sort_by` 不在白名单会**静默回落**到 `composite_score`。

**流程层**
- 收盘前跑 scan 会被拦截并返回 `{"error": "未收盘"}`——**这不是 bug**，要 `--force`。
- 重复 scan 秒回是**命中 DB 缓存**，不是没执行；要真扫加 `--force`（仍有 provider 磁盘缓存）或 `--no-cache`。
- 雪球 Cookie 失效 → 个股 K 线为空 → 大量维度退化为中性分；**先查 Cookie 再查算法**。

**环境层**
- `.venv` 无 pytest；`PATH` 无 python/git；必须在仓库根执行。
- `tests/test_storage.py` 有 1 例 Windows 临时文件锁 error，属既有基线。
- **改/新增 `.bat` 必须写成 `CRLF` 换行 + 纯 ASCII 内容（或 GBK 编码）**：cmd.exe 在 **LF-only** 批处理上会把多行**粘成一行**执行，报一串"`'xxx' 不是内部或外部命令`"；UTF-8 无 BOM 的中文会被按 OEM 代码页读成乱码，乱码里的 `?`/引号还会进一步破坏解析。所以：**批处理只留 ASCII，中文交给 Python 打印**（`web_ui/launcher.py` 已负责打印中文提示）。
  > 实测对照：`打开网页版.bat` 现在是 CRLF 能跑；早期 LF+UTF-8 版本用户双击直接报错。

---

## 10. 提交前自检

- [ ] 改动前已向用户输出技术方案并获批（铁律 1）
- [ ] 涉功能/命令/接口/数据源/表结构 → 已同步 `AGENTS.md` + `README.md`（铁律 2）
- [ ] `*_v1` 未被写入；表名/列名/`scan_id` 命名法未改（铁律 3）
- [ ] 新阈值写进了 `scorers/registry.py` 或 `MonitorConfig`，没有散落在算法里
- [ ] 评分器仍是纯 cache 消费者；需要的新数据已在 Phase D 预填
- [ ] provider 新增方法是默认 `NotImplementedError`
- [ ] 结构/调用链/数据流大改 → 用 `.trae/skills/codemap/` 刷新 `CODEMAP.md`
- [ ] 跑过 `unittest discover`，结果与基线一致（218 例 / 217 过 / 1 既有 error）

---

## 11. 参考资料

按需加载，不要一次全读：

| 文件 | 内容 |
|---|---|
| `references/scoring.md` | 五维算法细节：drive 脉冲因果、anti_drop 跳水段、absorption 虹吸事件、liquidity 封板质量、全部阈值语义 |
| `references/data-sources.md` | 四数据源 URL、解析格式、反爬与退避、字段单位、innerCode 体系 |
| `references/storage.md` | 完整 schema（列/约束/索引）、全部公开函数签名、锁与迁移细节 |
| `references/operations.md` | CLI 全命令、Web UI 路由、构建打包、数据目录与清理、故障排查手册 |
