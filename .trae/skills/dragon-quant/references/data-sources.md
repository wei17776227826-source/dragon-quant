# 数据源与反爬详解

> 四个 provider：`ths`(同花顺) / `xueqiu`(雪球) / `tencent`(腾讯) / `eastmoney`(东财)。
> 抽象接口 `providers/base.py:11 StockProvider`；工厂 `providers/__init__.py:14 create_providers(logger=None)` 一次实例化全部 4 个。

## 0. 基类契约（加方法必读）

```python
class StockProvider(ABC):
    @property @abstractmethod  def name(self) -> str: ...
    # 抽象方法（必须实现，否则实例化即崩）
    @abstractmethod get_sector_ranking(asc=False) -> list[SectorPerformance]
    @abstractmethod get_sector_components(sector_code, page=1, all_pages=False, page_size=50) -> list[StockInfo]
    @abstractmethod get_sector_5min_kline(sector_code, bars=100) -> list[KBar]
    @abstractmethod get_kline(code, days=20) -> list[KBar]
    @abstractmethod get_5min_kline(code, bars=96) -> list[KBar]
    @abstractmethod get_quote(code) -> Optional[Quote]
    # 普通方法（默认 NotImplementedError，仅 ths 覆写）
    def get_sector_1min_kline(sector_code, bars=240)  -> raise NotImplementedError
    def get_sector_5min_kline_history(sector_code, days=10) -> raise NotImplementedError
```

> 🚩 **铁律 8**：给基类加新方法时用**默认 `raise NotImplementedError`**，**不要**用 `@abstractmethod` —— 否则 `create_providers()` 会连 `TencentProvider`/`XueqiuProvider` 一起实例化失败，整个系统起不来。`get_sector_1min_kline` / `get_sector_5min_kline_history` 就是靠这个让只有 `ths` 实现。

三个 provider 的个股方法**故意**抛 `NotImplementedError`：`ths.get_kline`（`ths.py:482`）、`ths.get_5min_kline`（`:485`）、`ths.get_quote`（`:488`）、`tencent.get_sector_ranking`（`tencent.py:212`）。

---

## 1. 同花顺 `ths`（板块主数据源，**无需 Cookie**）

`ths.py` 429→489 行。基址：`Q_BASE=http://q.10jqka.com.cn`、`D_BASE=https://d.10jqka.com.cn`、`DATA_BASE=http://data.10jqka.com.cn`。UA = macOS Chrome **120**，`CURL_TIMEOUT=12`。

### 1.1 行业板块排行 —— `get_sector_ranking(asc)`（`:263`）

```
RANKING_URL = http://data.10jqka.com.cn/funds/hyzjl/field/zdf/order/desc/page/{page}/
RANKING_MAX_PAGES = 3          # 约 90 个行业，每页 50，3 页足够（末页不足自然停止）
```
- 实现方式：**`curl` 子进程 + GBK 解码**（`_curl(url, referer, gbk=True)`，`:67`），不走 requests/Playwright，因此**不需要 Cookie**、无 JS 反爬。
- **铁律（字段）**：必须 `field=zdf`（涨跌幅）。旧 `tradezdf` 是**资金流**字段，**无视 `order`/`page`**，永远固定返回 50 行资金流入板块 —— 曾导致"领跌榜全是正值"的 bug。见代码注释 `:39-41`。
- **铁律（排序）**：单页 DOM **非严格有序**，必须抓多页 → 按 `code` 去重（`:284`）→ **本地** `rows.sort(key=pct, reverse=not asc)`（`:292`）。
- **403 频控退避**（`:274-285`）：每页最多 3 次尝试，失败退避 `0.8s × (attempt+1)`（0.8 / 1.6 / 2.4s），页间固定 `sleep(0.5)`。重试后仍空 → `continue`（视为末页或持续限流）。
- 解析 `_parse_ranking_html`（`:295`）：`<tbody>` → `<tr>` → `<td>`；`td[1]` 内含 `detail/code/(\d+)/` 取 code + 去标签取 name；`td[3]` 取 `pct`（去掉 `%`）。

### 1.2 板块成分股 —— `get_sector_components(code, all_pages)`（`:326`）

```
DETAIL_URL = http://q.10jqka.com.cn/thshy/detail/code/{code}/                       # 第 1 页完整 HTML
PAGE_URL   = http://q.10jqka.com.cn/thshy/detail/order/desc/page/{page}/code/{code}/ # 非 ajax 翻页
```
- 解析 `_parse_components_html`（`:99`）：`td[1]=代码 td[2]=名称 td[3]=现价 td[4]=涨跌幅%`；code 必须 `\d{6}` 才收。
- 翻页：`all_pages=True` 时抓 **page 2..5**（`:345`，前 5 页 ≈ 50+ 只）；任一页空 → `break`（末页或 302 跳登录）；某页 `< 10` 只 → `break`。
- 扫榜 Phase B 用 `all_pages=True` 取**每领涨行业当日全部涨停股**（不截断）。

### 1.3 板块当日 1 分K / 历史 5 分K

```
TIME_URL = https://d.10jqka.com.cn/v6/time/48_{inner}/last.js              # JSONP，当日分时
LINE_URL = https://d.10jqka.com.cn/v6/line/48_{inner}/30/last1000.js       # JSONP，周期码 30 = 5分钟
```
- **innerCode 体系**（`_get_inner_code`，`:365`）：行情接口用 `innerCode`，而 URL 用 6 位 `code`。
  - 行业板块（`881xxx`）的 `clid` **就是 code 本身** → 代码里**硬编码短路** `re.fullmatch(r"881\d{3}", code)`（`:374`），避免详情页偶发异常导致"innerCode 解析失败"→ 资金承接降级。
  - 概念板块（`885xxx`）需解析详情页 `<input id="clid" value="...">`。
  - 结果存进程内缓存 `_INNER_CACHE`（`:57`）。
- **当日 1 分K** `_parse_1min`（`:190`）：分时行 `HHMM,点位,分钟成交额,均价,分钟成交量`；单点 → `open=high=low=close=点位`；`pct` 相对 `node["pre"]`（昨收）。**不聚合**。
- **历史 5 分K** `get_sector_5min_kline_history(code, days=10)`（`:442`）：走 `/v6/line/`，行格式 `YYYYMMDDHHMM,开,高,低,收,量,额,...`（**真实 OHLC**，11 段，**无昨收**）→ `_parse_line_5min`（`:222`）用**前一根 close** 推 `pct`/`chg`（首根为 0）。取最近 `days` 个交易日。
- ⚠️ 另有 `get_sector_5min_kline`（`:388`）走 `/v6/time/` 的**1 分聚合成 5 分**（`_aggregate_5min`，`:131`，每 5 个分钟点一桶，时间戳取桶末分钟）。**扫榜不使用它** —— 扫榜的 5 分K 走真实 OHLC 的历史接口。

> 区分：`/v6/time/` = 当日分时（1 分原始）；`/v6/line/` = 历史 K 线（周期码 30 = 5 分）。**别混用**。

---

## 2. 雪球 `xueqiu`（个股，**需 Cookie**）

`xueqiu.py` 208 行。`BASE = https://stock.xueqiu.com`。请求头按标的设 **Referer**：`https://xueqiu.com/S/{SH|SZ}{code}`（`:50`），否则 `https://xueqiu.com/`。

| 方法 | 行 | 接口 |
|---|---|---|
| `get_kline(code, days=20, fq_type="after")` | `:110` | `/v5/stock/chart/kline.json?symbol=…&period=day&type={fq_type}&count={max(days*4,300)}&indicator=kline&begin=…` |
| `get_5min_kline(code, bars=96)` | `:123` | 5 分K |
| `get_5min_kline_for(code, target_ts, …)` | `:136` | 指定时点 5 分K |
| `get_minute_kline(code)` | `:160` | **当日 1 分K（分时）** —— 扫榜个股盘中时序的主数据 |
| `get_quote(code)` | `:204` | `quote.json` |
| `get_sector_*` | `:193-207` | **未实现/占位**（板块一律走同花顺） |

> ⚠️ **复权口径**：`get_kline` 默认 `fq_type="after"`（**后复权**），而 `review.py:52` 显式传 **`fq_type="normal"`（不复权）**。回测窗口内如有除权除息日，收益会被扭曲 —— 改回测时要意识到这个差异。
> ⚠️ `pankou.json` 盘后返回空体，**已弃用**；封单改用腾讯 gtimg 收盘盘口。
> Cookie 失效表现：返回空或 403 → 先 `data cookie-status` 再谈算法。

---

## 3. 腾讯 `tencent`（**零认证**）

`tencent.py` 192→221 行。`GTIMG = https://qt.gtimg.cn`，`MINUTE = https://web.ifzq.gtimg.cn/appstock/app/minute/query`。
UA = macOS Chrome **147**；`urllib.request`，**timeout=10s**；`Referer: https://finance.qq.com/`。

- **批量行情**：`GET {GTIMG}/q=sh600519,sz300750`；code → 前缀规则（`_gtimg_codes`，`:30`）：已带 `sh/sz/bj` 原样；`6`/`9` 开头 → `sh`，其余 → `sz`。响应 **GBK** 解码。
- **解析** `_parse_gtimg_quote`（`:66`）：按 `~` 分割，要求 `len(fields) >= 52`。
- **收盘盘口字段（封单用）**：

| 字段 | 含义 | 单位 |
|---|---|---|
| `f[9]` | 买一价 → `Quote.bid1_price` | 元 |
| **`f[10]`** | **买一量 → `Quote.bid1_volume`** | **手** |
| `f[20]` | 卖一量 → `Quote.ask1_volume` | 手 |
| `f[36]` | 成交量 → `Quote.volume` | **手**（与 f[10] **同源同单位**） |
| **`f[63]`** | **5 日涨幅 —— peer 池的 `fived_pct`** | **%**（与日K复算**完全一致**） |
| `f[62]` / `f[69]` | 3 日 / 10 日涨幅 | % |
| `f[30]` | 行情时间戳 `YYYYMMDDHHMMSS` | — |

> 🚩 **单位铁律**：封单强度 = `bid1_volume ÷ volume`（手/手）。**禁与雪球成交量（股）混用**，否则差 100 倍。
> `tencent.get_sector_ranking` 抛 `NotImplementedError`（`:212`）—— 板块只走同花顺。
>
> 💡 **`f[63]` 是 peer 池的关键**：它让"全市场 60 只涨停股的 5 日涨幅"只需 **1 个请求**
> （`peers._fetch_fived`，每批 60 只）。实测与按 qfq 日K 复算的结果逐只吻合
> （33.96/25.64/10.04… 与腾讯官方 5 日涨幅差 <0.005pp，90/90 只）。
> ⚠️ 它返回的是**当前最新快照**，不是历史某日的值 —— 补历史必须用日K。

---

## 4. 东财 `eastmoney`（备用链路，**默认不参与扫描**）

`eastmoney.py` 498 行。`curl` + **DoH 多 CDN 节点轮询**，全部节点失败则 **fail-fast**。依赖本地 Cookie，且**分域**：

| Cookie 文件 | 域 | 用途 |
|---|---|---|
| `cookies/eastmoney` | push2 | 行情 / 板块 |
| `cookies/eastmoney_his` | push2his | 个股 / 板块 K 线 |

UA = Chrome **148**。可选个股源：`scan --source eastmoney` / `data kline --source eastmoney`。

---

## 5. Cookie 管理（`providers/cookie.py`，274 行）

| 函数 | 用途 |
|---|---|
| `get_xq()` / `get_em()` / `get_em_his()` | 读取 |
| `set_xq(cookie)` / `set_em(...)` / `set_em_his(...)` | 手动写入 |
| `fetch_xq()` / `fetch_em()` / `fetch_em_his()` | Playwright 自动获取 |

CLI：`data cookie-status` · `data cookie-fetch [--source all|eastmoney|xueqiu]` · `data cookie-set --source {em,em_his,xq} --cookie "..."` · `providers.cookie` 模块自带子命令。
文件位置：`DQ_DATA_DIR/cookies/{xueqiu,eastmoney,eastmoney_his}`。

> `fetch_cookies(source="all")` **只刷雪球**（主流程已切同花顺，无需东财 Cookie）；要东财必须显式 `source="eastmoney"`（`data.py:229-233`）。
> 刷新后 `data.py` 会重置 provider 单例（`_providers = None`，`:236-238`）。

---

## 6. 限流与并发（`rate_limit.py`，133 行）

```
同一 provider（按 provider 名分组）→ 串行排队 + 随机延迟（防封 IP）
不同 provider 之间                  → 自由并发
```
- **分组键只取 provider**（`_key` `:103` **只返回 provider，endpoint 不参与**）→ 同一 provider 的所有 endpoint 共用一条串行队列。
- `_SerialQueue`（`:34`）：每 key 一个 `queue.Queue` + 单消费者循环；`_maybe_consume` 保证同时只有一个消费循环在跑。
- 延迟 `DelaySpec` 可以是 `float` 或 `(min, max)` 元组 → `random.uniform`（`:23`），随机化请求节奏。
- 扫榜构造（`orchestrator.py:380`）：`RateLimiter(max_workers=workers, provider_delays={"eastmoney": (1.5, 2.5), "ths": (0.3, 0.6)})`，`workers` 默认 **2**。
- 用法：`limiter.submit(provider, endpoint, fn)` → `limiter.wait_all()`。
- ⚠️ `wait_all` **吞异常**：失败任务在结果列表里是 `None` 并往 stderr 打一行，**不抛**（`:121-128`）。

**UA 版本速查**（大面积失效时更新版本号即可）：同花顺 120 / 雪球·腾讯 147 / 东财 148。

---

## 7. provider 磁盘缓存（`orchestrator.py:101 _cached_fetch`）

- 路径：`DQ_DATA_DIR/cache/provider/<trade_date>/<safe_key>__<namespace>.json`（`data_cache.py:267`；key 内 `:` → `_`；namespace 扫榜传 `"v2"`）。
- 命中 → **直接返回，不进 limiter 队列**（省时间也省配额）。
- 空结果/`None`/空 list **不落盘**（`_cache_worth_writing` `:92`）→ 避免把 403 空响应冻结进缓存。
- 落盘用**原子写**（`tmp` + `os.replace`，`data_cache.py:287-290`）。
- 读回时会**反序列化回 dataclass**（`_TYPE_REGISTRY` 按前缀长度降序匹配，`data_cache.py:33`，解决 `kline:1min:sector:` 与 `kline:1min:` 的前缀重叠）。
- 相关 CLI：`--force`（跳时段拦截 + DB 结果缓存，**仍复用**磁盘缓存）/ `--no-cache`（`refresh_provider_cache`，强制重拉）。
- 盘中 `--force` 时 `volatile=True`：**只写内存不落盘**，防止盘中波动数据污染收盘后复用（`orchestrator.py:389`）。

---

## 8. 涨停池接口（**主流程已用于 peer 池** + 分析/回填）

按历史日期取**当日全市场涨停股**，**一次请求 = 一天**（比"枚举 5000 只日K"便宜一万倍），
且直接提供**封板时刻 / 炸板次数 / 封单资金 / 连板数 / 行业** ——
这弥补了「**个股历史 1 分K 不可得**」（雪球/东财都只给当日）导致评分无法回溯的问题。

> ✅ **主流程用途（2026-09 起）**：`dragon_quant/peers.py` 用东财涨停池构造
> **全市场同行业涨停 peer 池**，作为 `leadership.s_pct` 的样本来源
> （旧口径取候选池，中位只有 1 只 → 分位恒为 0）。编排层在 Phase E 前拉取并放进缓存
> `__meta__:market_peers`，**评分器仍只读缓存、不发请求**。

```
东财   https://push2ex.eastmoney.com/getTopicZTPool
         ?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt
         &Pageindex=0&pagesize=100&sort=fbt:asc&date=YYYYMMDD
  pool[]: c(code) n(name) zdp(涨幅) lbc(连板数) fbt(首封时刻，如 92500=09:25)
          lbt(最后封板) zbc(炸板次数) fund(封单资金) hybk(行业板块)
          zttj={days,ct}(连板统计) ltsz(流通市值) hs(换手) amount p(收盘价×1000)
  ⚠️ 只保留**最近约 15 个交易日**，更早一律返回空 pool

同花顺 http://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool
         ?page=1&limit=100&field=199112,10,9001,330323,330324
         &filter=HS,GEM2STAR&order_field=330324&order_type=0&date=YYYYMMDD
  info[]: code name first_limit_up_time last_limit_up_time change_rate reason_type
          high_days_value(连板数) latest(最新价) is_again_limit change_tag
  ✅ 历史深（实测 2026-01 都有数据）—— **要长历史只能用这家**
```

**注意事项（实测踩过）**
- 东财返回的 `qdate` **恒为最新交易日**，但**数据确实按 `date` 返回** —— 别被 `qdate` 误导。
  用同花顺的 `first_limit_up_time` 逐日校验过（时间戳落在各自当天）。
- 同花顺 `limit` 上限约 **100**（传 300 报 `limitmust be less than or eq...`），需分页。
- 两家可交叉验证：同一天 `total` 一致（如 09-17 都是 47 只）。
- 🔴 **两家字段名不同，别混用**：同花顺连板是 `high_days_value`（不是 `high_days`）、
  最新价是 `latest`、`reason_type` 是**纯字符串**（如 `风电铸件+风电轴承+半年报增长`，
  不是 JSON）、`first_limit_up_time` 是 **Unix 秒**；东财 `fbt` 是 `hhmmss` 整数。
- 🔴 **东财 `hybk` 是申万二级行业名被截断到 4 字**（`汽车零部`←`汽车零部件`、
  `工程咨询`←`工程咨询服务Ⅱ`、`房地产服`←`房地产服务`）。与同花顺行业名**是两套分类法**，
  完全相等只有 42% / 前缀 66% / 子串 68%，剩 31 个是分类法真实差异，**无法 100% 对齐**。
  `peers.match_sector()` 的规则：标签长度 ≥4 时比前缀；**短于 4 字只接受完全相等**
  （否则 `电力` 会匹到 `电力设备`）。未命中即该票无 peer，如实给中性分。
- ⚠️ **字段缺失**：没有成交手数 → 无法复算 `liquidity` 的封单强度（`bid1_volume/volume`）；
  也没有分钟级价格路径 → `drive.lead`、`anti_drop`、`absorption` 仍无法回溯。
  可回溯的只有：`drive.early_seal`、`drive.voice`、`leadership.*`、`liquidity.turnover`。

**实测数据深度**（2026-09-18，决定"能回溯多久"）
| 数据 | 硬上限 |
|---|---|
| 雪球个股 1 分K（`period=1d`） | **仅当日**（`period=5d` 只给最近 5 个交易日） |
| 雪球个股 5 分K | **约 541 根 / 15 天**（`count` 给 4000 也一样，截断在固定日期） |
| 东财个股 1 分K | **仅当日 240 根**（要 6000 也只得 240） |
| 东财个股 5 分K | **约 42 天** |
| 同花顺板块 5 分K（`last1000.js`） | **1000 根 / 约 20 交易日**（`days=30` 也只给 1000） |
| 东财涨停池 | **仅最近约 15 个交易日** ❌ |
| 同花顺涨停池 | **按日期可取任意历史** ✅（要长历史只能用这家） |
| 腾讯日K `fqkline/get` | **可指定起止日期**，一次可取数百根，但**逐只拉会被限流**（见下） |

### 批量拉历史数据：`tools/fetch_pool_history.py`

做因子有效性分析需要几十个交易日样本，靠这个脚本（断点续跑 + 自动错峰）：

```bash
python tools/fetch_pool_history.py --pool-only --days 60   # 只拉涨停池（很快）
python tools/fetch_pool_history.py --klines --loop         # 拉日K，被限流自动冷却续拉
python tools/fetch_pool_history.py --status                # 只看进度，不发请求
```

产物在 `<DQ_DATA_DIR>/pool_history/`：`pool_rows.json` + `klines.json`。

> 🔴 **限流实测（2026-09-18）**：腾讯日K **每约 6 分钟可用窗口后整段返回 501**，
> 300s 冷却即可恢复，如此循环 —— 不是永久封禁，但**必须熔断 + 冷却**，硬重试毫无意义。
> 东财 push2/push2his 密集请求后同样 `RemoteDisconnected`。
> 另：**`web.ifzq.gtimg.cn` 的 `fqkline/get` 已 501**，要用 `ifzq.gtimg.cn`（无 `web.`）才通。
>
> 💡 **只要 5 日涨幅就别逐只拉日K** —— 用 `peers._fetch_fived()`（`qt.gtimg.cn` 批量行情
> `f[63]`，60 只/请求，实测与日K复算差 <0.01pp）。日K 只在需要**前向收益**时才必须。
