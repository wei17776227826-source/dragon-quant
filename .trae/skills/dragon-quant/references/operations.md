# 操作、界面、构建与排障

## 1. CLI 全命令（`cli.py`，651 行）

默认命令（无参数）就是 `scan`（`cli.py:411`）。`scan_v2` 是**隐藏兼容别名**：在 `parse_args` 前把 `argv[0]` 改写为 `scan`（`cli.py:624-625`），行为完全等同。

```bash
python -m dragon_quant -v            # dragon-quant 0.4.2
python -m dragon_quant -h
```

### scan
```bash
python -m dragon_quant                                     # 默认 = scan
python -m dragon_quant scan --top 25 --candidates 5 --workers 2
python -m dragon_quant scan --force                        # 跳时段拦截 + DB 结果缓存
python -m dragon_quant scan --no-cache                     # 强制重拉所有数据源
python -m dragon_quant scan --date 20260519 --top 5        # 查历史记录（不扫描）
```
| 选项 | 默认 | 说明 |
|---|---|---|
| `--top` | 25 | 最终输出候选股数量（`ranking` 仍返回全部） |
| `--candidates` | 5 | 每板块取前 N（当前候选=全部涨停股，参数仅记录） |
| `--workers` | 2 | 并发线程数 |
| `--force` | off | 跳交易时段拦截 + DB 结果缓存；**仍复用** provider 磁盘缓存 |
| `--no-cache` | off | 跳过 provider 按交易日磁盘缓存（`refresh_provider_cache`） |
| `--date` | — | `YYYYMMDD`，只查历史不扫描 |

### logs（默认 `--source v2`）
```bash
python -m dragon_quant logs tail -n 20
python -m dragon_quant logs --source v2 query --date 20260519 --level error
python -m dragon_quant logs --source v1 query --category phase     # 查历史 v1
python -m dragon_quant logs clear --days 7
python -m dragon_quant logs list
python -m dragon_quant logs summary [--date 20260519]
```
`query` 支持 `--category`（如 `phase` / `api` / `scorer:drive`）、`--level`、`--code`、`--tail`（默认 200）。

### data（原子查询）
```bash
python -m dragon_quant data sector [--asc]
python -m dragon_quant data components --sector 881167
python -m dragon_quant data kline   --code 600172 --source xueqiu --days 20
python -m dragon_quant data minute  --code 600172 --source xueqiu
python -m dragon_quant data quote   --code 600172 --source tencent
python -m dragon_quant data batch-quote --codes 600172,000001 --source tencent
python -m dragon_quant data cookie-status
python -m dragon_quant data cookie-fetch [--source all|eastmoney|xueqiu]
python -m dragon_quant data cookie-set --source xq --cookie "xq_a_token=...; ..."
```
> `data.py` 暴露等价 Python API：`get_sector_ranking / get_sector_components / get_sector_5min_kline / get_kline / get_minute_kline / get_quote / batch_get_quotes / cookie_status / fetch_cookies`。provider **懒加载单例**（`data.py:60`）。

### review
```bash
python -m dragon_quant review                       # 自动筛 5~20 交易日内的 pending 票
python -m dragon_quant review --date 20260519 --top 5
python -m dragon_quant review --force               # 无视 review_status 全部重算
python -m dragon_quant review --ui                  # 回测后起 Web UI
python -m dragon_quant review --ui-only [--port 8765] [--no-browser]
python -m dragon_quant review --source v1           # 历史旧表
```
**口径参数（重要）**：
```bash
python -m dragon_quant review --exit peak                      # 默认口径：理论最优（不可实现）
python -m dragon_quant review --exit open_to_open --hold 2     # 可执行：持有2日开盘卖（默认 hold=2）
python -m dragon_quant review --exit open_to_close --hold 1 --entry close
```
> ⚠️ **`peak` 口径的收益不能当预期收益**：它买在当天**最低价**、卖在窗口内**最高价**，两个价格都
> 事后才知道。实测同批 53 笔：`peak` +12.88%/胜率 92.5% vs 可执行 −0.72%/37.7%，
> **虚高约 13.6pp**；且 `peak` 口径 69 笔里"最差"只有 −0.16% —— 它本质在度量**波动率**，
> **恒为正、与选股能力无关**。看真实可行性必须用 `--exit open_to_open/close`。
> 两个口径的**买入时点相同**（入选后第一个非一字板日，一字板自动顺延），差异只在价格与卖出规则。
>
> 📌 **持有期默认 2 日**（2026-09 由 3 改）。⚠️ 但注意满样本（60 个交易日 / 3864 行）实测
> 真龙的 alpha 在 −0.30% ~ +0.59% 之间随持有期摆动，**并没有稳定为正的持有期** ——
> 不要把 2 日当成"最优持有期"，它只是**尾部优势尚未明显回吐**的一个折中。
>
> 🎯 **回测结束会打印尾部命中率**（`review.tail_summary()`，涨幅 ≥3%/≥5%/≥9.8% 的比例）。
> ⚠️ 它**不代表策略靠尾部赚钱** —— 满样本下真龙与非真龙的尾部命中率差距只有 3~6pp。
> 它只是让均值/胜率之外的信息可见。
> ⚠️ 另一处易混：**回测口径会因一字板顺延而系统性跳过最强的票**，与"次日竞价无条件买"
> 的真实情形不可比。

### vpa / storage / blacklist / web
```bash
python -m dragon_quant vpa --code 600519 [--source xueqiu] [--days 60] [--no-save]
python -m dragon_quant storage status
python -m dragon_quant storage size
python -m dragon_quant storage clear --cache --days 7
python -m dragon_quant storage clear --all
python -m dragon_quant blacklist list
python -m dragon_quant blacklist add "次新股"
python -m dragon_quant blacklist remove "次新股"
python -m dragon_quant web [--lan] [--port 8765] [--token X] [--no-browser]   # H5 网页版
```
Windows 双击：`打开网页版.bat`（H5 + 局域网）—— **桌面 Tk 版已删除，这是唯一图形入口**。

### H5 网页版接口速查（41 条路由）
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` · `/api/config` | 版本 / 是否需令牌 / 数据目录 / 局域网地址；静态选项 |
| POST | `/api/scan` | 起扫榜作业 → `202 {job_id}`；并发第二次 → **409** |
| POST | `/api/review` | 起回测作业 → `202 {job_id}` |
| GET | `/api/jobs` · `/api/jobs/{id}` | 作业列表 / 快照（可带 `log_since` 取增量日志） |
| GET | `/api/jobs/{id}/stream` | **SSE**：`log`(带写入时刻 phase) / `progress` / `done` |
| GET | `/api/auction` | **9:25 竞价买入决策**：可买/观察/不参与 + 价格区间 + 建议股数；默认取最近有真龙的交易日 |
| GET | `/api/holdings` · POST `/api/holdings` | 我的持仓列表（含换算后止盈止损价）/ 新增 |
| PATCH/DELETE | `/api/holdings/{id}` | 改（止盈止损/股数/成本）/ 删 |
| POST | `/api/holdings/settings` · `/api/holdings/clear` | 总资金与单票上限 / 清空（需 `confirm=true`） |
| GET | `/api/monitor/{status,config,signals}` | 监测状态 / 阈值默认值 / 当日信号（读 Save 文件） |
| POST | `/api/monitor/{start,stop}` | 启停监测（`start` 缺日期/温度反了/已运行 → 400） |
| GET | `/api/monitor/stream` | **SSE 长驻**：`tick` 推完整状态（含 `auction`/`holdings`/`holdings_summary`），无 `done` |
| GET | `/api/sectors` · `/api/sectors/{code}/components` | 板块榜（`asc` 与 `order` 都认）/ 成分股 |
| GET | `/api/kline/{code}` · `/api/minute/{code}` · `/api/quote/{code}` · `/api/quotes?codes=` | 行情 |
| GET | `/api/dragons` · `/api/review/summary` | 龙头 / 回测汇总 |
| GET | `/api/logs/{tail,query,summary,list}` · POST `/api/logs/clear` | 日志查询与清理（无 `days` 需 `confirm`） |
| GET | `/api/storage/{status,size}` · POST `/api/storage/clear` | 存储状态与清理（`all`/无 `days` 的 `logs` 需 `confirm`） |
| GET/POST/DELETE | `/api/blacklist` · `/api/blacklist/{name}` | 黑名单（**name 会 URL 解码**，中文可用） |
| GET | `/api/vpa/{code}` · `/api/cookie/status` | 量价 / Cookie 状态 |
| POST | `/api/cookie/{set,fetch}` | 粘贴 Cookie / 后台作业自动获取（需一台能弹浏览器的机器 + Playwright） |

鉴权：`X-DQ-Token: <令牌>` 头，或 `?token=<令牌>`；静态资源不需要令牌。
**回环地址（`127.0.0.1`/`::1`）免令牌** —— 启动器自动打开的 localhost 地址不带 token，若也强制校验会导致本机页面上每个接口 401（用户只看到"自动获取失败"，极难定位）。局域网请求仍必须带令牌。
`/api/health` 返回 `auth_required`（服务是否开了鉴权）、`token_required`（**对当前这一侧**是否还需要令牌）、`loopback_exempt`；前端据此决定是否显示"缺少令牌"警告，**不要只看 `auth_required`**。

### 盘中监测在 H5 里的语义
- 跑在**网页服务进程内**的守护线程（`web_ui/jobs.py::MonitorRunner`），由
  `/api/monitor/start|stop` 驱动；复用 `dragon_quant/monitor.py`（该模块无界面/无线程/不写盘）。
- 新增两块能力（见下）：**9:25 竞价买入决策** 与 **我的持仓止盈止损**；两者随
  `tick.auction` / `tick.holdings` / `tick.holdings_summary` 经 SSE 下发。
- 轮询节奏由 `MonitorConfig` 决定：集合竞价 `auction_interval_seconds`、连续竞价
  `interval_seconds`、freeze/lunch 最多 60s、其他时段 60s。**非交易时段不发行情请求**。
- 信号落盘由 `MonitorRunner._write_signals` 补上（monitor.py 只返回信号），
  路径 `DQ_SAVE_DIR/buy_signals_YYYY.M.D.txt`，**文件名必须不补零**（`2026.9.17`），
  与 `Save/` 里的历史信号文件逐字一致，否则同一交易日会分裂成两个文件。
- Cookie 只能**手动粘贴**（`/api/cookie/set`
  复用 `providers/cookie.py::parse_cookie_paste` 解析）；自动获取走后台作业，需要能弹浏览器的机器。

### 9:25 竞价买入决策（`monitor.evaluate_auction_buy`）
纯函数，对**最近一次扫榜**出的真龙给「可买/观察/不参与 + 买入价格区间 + 建议股数 + 置信度」。

| 竞价涨幅 | 结论 | 价格区间 |
|---|---|---|
| ≤ `AUCTION_BUY_MAX_PCT`(3%) | 可买 | 竞价价 ~ 竞价价×1.02 |
| 3% ~ `AUCTION_WATCH_MAX_PCT`(5%) | 观察（降级） | 竞价价 ~ 竞价价×1.01 |
| >5% / 一字板 / 低开超 3% | 不参与 | 不给 |
| 连板 ≥ `HIGH_BOARD_DOWNGRADE`(4) | 降级为观察 | 给但置信度 ×0.8 |
| 市场温度越界 / 板块走弱 | 不参与（硬否决） | 不给 |

> ⚠️ **口径提醒（写进代码注释了）**：开盘买入属**追高**。实测样本：次日开盘买入 T+1
> 均值 −0.32%、胜率 42.9%（n=7，最好 +9.12% 最差 −7.18%）；而项目回测的「等第一个非
> 一字板日、最低价买入」为 +12.88%、胜率 73.6%（n=53）。所以默认偏保守。
> `/api/auction` 的日期默认取 `_latest_dragon_date()`（最近一个有真龙的交易日），
> **不能**用 `now()` —— 跨零点后会查空（真实踩过）。

### 我的持仓（`dragon_quant/holdings.py`）
- 落 `<DQ_DATA_DIR>/holdings.json`，**原子写**（tmp + `os.replace`），**不改 SQLite 表结构**
  （`dragons_*` 列名/约束属历史兼容铁律）。
- 止盈止损：绝对价优先，否则按百分比（默认 +8% / −4%）。动作：`止盈 / 止损 / 保本 / 持有 / 待行情`。
- **A 股 T+1**：当天买入即便触价也只标 `executable=False`（明日可执行），不发"今天能卖"的假信号。
- 保本提示：浮盈曾达 +5% 后回落到 +1% 以内 → 建议把止损上移到成本（靠 `peak_pct` 跟踪）。
- 建议股数 `suggest_quantity()`：按总资金 × 单票上限折算，100 股整数倍，不够一手返回 0。
- 测试：`tests/test_holdings.py`（含 T+1、保本、损坏文件自愈、参数校验、**先校验后落值**、**倒挂止盈止损拦截**）+ `tests/test_auction_buy.py`（分档/否决/批量排序/**板块否决**）。
- **卖出信号留痕**：触发的止盈/止损/保本 → `Save/sell_signals_YYYY.M.D.txt`（与买入信号分开文件，命名同样**不补零**）；每代码每日只写一次防刷屏，字段含 `可执行` / `T+1待明日`、成本、止盈止损价、理由。
- **风控校验**（先校验后落值，失败不残留半改对象）：股数必须 100 整数倍；成本 > 0；**止损 ≥ 止盈 / 止损 ≥ 成本 / 止盈 ≤ 成本** 全部拒绝 —— 倒挂会导致一开仓就同时触价。
- ⚠️ **不要同时跑两个监测实例**（两个网页版进程）：都会轮询腾讯/同花顺且写 `buy_signals_*.txt` 的同一文件，互相干扰且放大限流风险。
唯一的 console script 是 `dragon-quant`（`pyproject.toml [project.scripts]`）；`dragon-quant-gui` 已随桌面版移除。
`python -m web_ui.server [--port 8765] [--no-browser] [--source v2]` 可独立起 Web UI（`web_ui/server.py:299`）。

---

## 2. 数据目录（`storage/paths.py`）

`DQ_DATA_DIR` 覆盖，否则按平台：Windows `%APPDATA%\dragon-quant`；macOS `~/Library/Application Support/dragon-quant`；Linux `$XDG_DATA_HOME|~/.local/share/dragon-quant`。

```
<DATA_DIR>/
├── dragon.db        SQLite（WAL）
├── h5_token.txt     H5 访问令牌（server 与 launcher 共用）
├── cookies/         xueqiu / eastmoney / eastmoney_his
├── cache/           内存持久化 JSON + provider/<trade_date>/ 交易日缓存
├── logs/            结构化日志
├── results/         scan_report_v2_<ts>.txt
└── shared/          子进程共享缓存快照
```

> **本机存在两份库**：`C:\Client\dragon-quant\data\dragon.db`（工作区，约 3.3 MB，网页版/脚本用）与 `%APPDATA%\dragon-quant\dragon.db`（约 0.6 MB）。**分析前先确认读的是哪一份。**
> 数据目录默认构造时会**立即 mkdir**（`paths.py:44`）。

**Save 目录**（`DQ_SAVE_DIR`，默认 `Path.cwd().parent / "Save"`）——扫榜快照由 H5 写，CLI 不写：
- `YYYY-MM-DD.html`（同日第 N 个则 `YYYY-MM-DD-N.html`，如 `2026-10-12.html` / `2026-10-12-2.html`，
  **不覆盖**，每次扫榜留一份）：扫榜完成后把**本轮结果**渲染成自包含 HTML 报告
  （`dragon_quant/report_html.py::render_scan_html`，由 `web_ui/jobs.py::save_scan_snapshot` 调用）。
  深色主题结果表（代码/名称/综合分/真龙/连板/五维/板块/否决原因，含"只看真龙"与点表头排序）＋ 底部 `<details>` 折叠的
  本轮日志与五维详细报告。**旧版是日志全文 `.txt`**（不补零的 `2026.9.17.txt`），历史 `.txt` 存档保留不动、只是不再新增。
- `buy_signals_YYYY.M.D.txt`：盘中买入信号，TSV 追加（`web_ui/jobs.py::_write_signals`，行 = `created_at \t code \t name \t action \t price \t pct% \t reason`）。

> ℹ️ 报告**不再按分钟去重**：每次扫榜都写一份新文件（同日 `-2`、`-3` …），旧报告不会被覆盖。
> ⚠️ 存盘目录默认 `Path.cwd().parent / "Save"`，只有 `打开网页版.bat` 里 `cd /d "%~dp0"` + 设 `DQ_SAVE_DIR` 才保证落在 `C:\Client\dragon-quant\Save`。
> ⚠️ 报告的样式与脚本是**内联**的，不带任何外链 —— `Save/` 是用 `file://` 双击打开的，引 CDN 或相对路径会直接失效。

---

## 3. 桌面界面（已删除）

> **桌面 Tk 版（原 `gui.py`，1266 行 / 7 个页签）已于 2026-10 整体删除**：`gui.py`、`打开界面.bat`、
> `dragon-quant gui` 子命令、`dragon-quant-gui` 入口点、`packaging/`（PyInstaller 桌面打包）全部移除，
> 唯一图形界面是 **H5 网页版**（见 §4）。备份只在仓库外 `C:\Client\dq-desktop-backup`，**仅供查阅，不要搬回仓库**。
>
> 删除时迁移/收口的几处（改 H5 时别再依赖旧路径）：
> - `parse_cookie_paste()` → `dragon_quant/providers/cookie.py`（H5 `POST /api/cookie/set` 用；**解析失败不再静默降级**，会返回 400）。
> - 扫榜快照落盘 → `report_html.render_scan_html()` + `web_ui/jobs.py::save_scan_snapshot`（`Save/YYYY-MM-DD[-N].html`）。
> - 买/卖信号落盘 → `web_ui/jobs.py::_write_signals`（文件名仍**不补零**：`buy_signals_2026.9.17.txt`）。
> - 历史包袱一并消失：`gui.py:16-19` 里把 `DQ_DATA_DIR` 抢设成 `D:\OUT_A\dragon-quant\data` 的硬编码、桌面版 `_run` 换全局 stdout 导致的日志串线，都不再存在。


## 4. Web UI（`web_ui/`，仓库根目录，与 `dragon_quant/` 平级）

- `web_ui/server.py`（306 行，**纯 stdlib `http.server`**）：`ReviewHandler` 路由 `GET /api/dragons`（→ `db.query_dragons`）、`GET /api/summary`（→ `db.get_review_summary`）、其他 `/api/*` → JSON 404、其余 → `dist/` 静态文件 + SPA fallback 到 `index.html`；有 `resolve()`+`parents` 路径穿越防护（`:61-75`）。
- `start_server(port=8765, open_browser=True, default_source="v2")`（`:271`）：**只绑 127.0.0.1**（`:279`），`serve_forever()` 跑在**调用者线程**上。
- **默认端口 8765**（`server.py:271,302`、`cli.py review --port`）。
- 前端源码 `web_ui/frontend/`（Vite + React + TS + Mantine），产物 `web_ui/dist/`（**已入库随包分发**）。
- **日期显示一律中文**：Mantine v7 的日期控件默认英文，靠 `main.tsx` 里的
  `import "dayjs/locale/zh-cn"` + `dayjs.locale("zh-cn")` + `<DatesProvider settings={{locale:"zh-cn", firstDayOfWeek:1}}>`
  中文化（月份 `9月 2026`、星期 `一…日`、aria-label `31 八月 2026`）。
  **新增 `@mantine/dates` 控件会被这个 Provider 自动覆盖，不要再单独设 locale。**
  展示层用 `utils.ts` 的 `fmtCnDate`（`2026年9月17日`）/ `fmtCnDateTime`；
  **提交给后端的日期仍必须是 ISO `YYYY-MM-DD`**（`valueFormat` 只影响显示文本，`onChange` 仍给 Date 对象）。
  > 坑：`DatePickerInput` 在 Mantine 7 里渲染成 **`<button>`** 而非 `<input>`，
  > 写选择器或自动化测试时用 `button.mantine-DatePickerInput-input`。
- **运行期不需要 Node**（`dist/` 已构建；`pyproject.toml` 把它作为 package-data）。只有改前端才需要：
  ```bash
  cd web_ui/frontend && npm run build      # = tsc --noEmit && vite build → 输出到 ../dist
  ```
  Vite dev 代理 `/api → http://127.0.0.1:8765`（`frontend/vite.config.ts:12-16`）。
- 服务用 **`ThreadingHTTPServer`**（多线程，否则扫榜会把整站卡死）+ 令牌鉴权（回环免令牌，见上）；`review --ui` 启动的那个跑在**调用者进程的 daemon 线程**上，随进程退出而结束。`dist/index.html` 缺失时返回构建提示但状态码是 **200**。
- ⚠️ `web_ui` 是**顶层绝对导入**（`cli.py:277`、`web_ui/launcher.py`）→ 需要仓库根在 `sys.path` 上（从仓库根运行，或安装了包含 `web_ui` 的包）。

---

## 5. 构建与打包

```bash
# 前端（仅改 UI 时需要）
cd web_ui/frontend && npm install && npm run build   # → web_ui/dist/

# 可执行文件（Windows）
packaging\build_exe.bat          # 用 packaging/DragonQuant.spec (PyInstaller)
# 产物：dist/DragonQuant/
```
- `pyproject.toml`：包发现含 `dragon_quant*` + `web_ui*`；`requires-python >=3.8`；**唯一运行时依赖 `playwright>=1.30`**（其余纯标准库）。
- `packaging/DragonQuant.spec` 收集 `web_ui` 子模块 + `web_ui/dist`。
- 发布脚本 `publish.sh` / `encrypt_token.sh`（Token 加密为 `publish_token.enc`）。

---

## 6. 排障手册

| 症状 | 真实原因 / 处理 |
|---|---|
| `scan` 立刻返回 `{"error": "未收盘"}` | **不是 bug**：工作日 9:00–15:00 的前置拦截（`orchestrator.py:323`）。要盘中跑加 `--force` |
| `scan` 秒回、结果和上次一样 | **命中 DB 结果缓存**（`:339-363`）。要真扫：`--force`；连数据源也要重拉：`--no-cache` |
| 复盘时"数据没更新" | 检查 `DQ_DATA_DIR` 指向哪份库；再看 `cache/provider/<trade_date>/` 是否命中 |
| 个股日K/分时为空、多维度退化为中性分 | **雪球 Cookie 失效**（最常见）。`data cookie-status` → `data cookie-fetch` / `data cookie-set --source xq` |
| 板块榜为空 / 领跌榜全是正值 | 同花顺侧：确认 `field=zdf`；可能触发 403 频控（退避已内置），等几分钟 |
| 某维恒为同一中性分 | 多半是 **Phase D 没预填该 cache 键**（`absorption` 50 / `anti_drop` 65 / 缺数据 60）。先查 cache 键，再怀疑算法 |
| `create_providers()` 实例化就崩 | 基类新方法误用了 `@abstractmethod`（铁律 8） |
| `logs query` 查不到今天的日志 | 默认 `--source v2`；历史记录要显式 `--source v1` |
| 网页版读的库和 CLI 不一样 | 核对 `打开网页版.bat` 注入的 `DQ_DATA_DIR`：未设时落到 `%APPDATA%\dragon-quant`（那里**也有一份 `dragon.db`**），与工作区 `data\dragon.db` 内容不同 |
| `Save/` 里的文件出现在奇怪的位置 | `DQ_SAVE_DIR` 未设时回落 `Path.cwd().parent / "Save"` —— 与启动目录强相关 |
| 回测结果全是 `completed` 但收益 0 | 交易日历取数失败 → `future_dates=[]` → **静默写 0**（`review.py:95-102`）。查雪球 Cookie |
| `review --force` 仍没重算某些票 | `--force` 只解除 `review_status` 过滤，**不解** 5~20 交易日窗口（`review.py:198-225`） |
| Web UI 页面空白 | `web_ui/dist/` 是否在；该服务是单线程 + 无鉴权 + 只绑 127.0.0.1 |
| 测试报 `WinError 32`（test.db 删不掉） | **既有环境问题**（Windows 文件锁），不是回归 |

---

## 7. 本地验证基线（改完代码自查）

```powershell
$py = "C:\Client\dragon-quant\dragon-quant\.venv\Scripts\python.exe"
$env:DQ_DATA_DIR = "C:\Client\dragon-quant\data"
# workdir = C:\Client\dragon-quant\dragon-quant

& $py -m unittest discover -s tests -t . -v     # 期望：约 332 例 / 仅 1 既有 error（Windows test.db 文件锁）
& $py -m dragon_quant -v                        # 0.4.2
& $py -m dragon_quant data cookie-status        # Cookie 体检
& $py -m dragon_quant logs summary              # DB 可读性
```

> 单文件跑法：`& $py -m unittest tests.test_scorers -v`。
> 仓库里**没有 pytest**，也**没有** dev-requirements；别引入新测试框架（会与既有 `unittest` 风格和 CI 假设冲突）。
