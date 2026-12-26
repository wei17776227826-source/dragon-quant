# storage/db.py 详解

> 行号对应当前代码（`db.py` = 1414 行）。改此文件前务必读完本页。

## 1. 形态：不是类，是扁平模块

- **没有 DB 类**。`db.py` = 常量 + ~40 个模块级函数。
- `storage/__init__.py` **是空的**（0 字节）→ 只能 `from dragon_quant.storage import db`。
- `db.py:18` `_lock = threading.Lock()` —— **单把全局锁，非重入（不是 RLock）**。
- `db.py:20` `VALID_SOURCES = {"v1", "v2"}`。
- `db.py:1414` `init_db()` 在**模块导入时**执行（会碰磁盘/SQLite）。
- `_connect()` `:71`：每次操作新建连接 → `PRAGMA journal_mode=WAL`（`:73`）+ `PRAGMA foreign_keys=ON`（`:74`），`finally` 里关闭。无连接池、无 `row_factory`（读者按位置解包）。

## 2. 版本路由

```
_normalize_source(source)   :23  →  lower/strip，非法抛 ValueError；(source or "v2") 使 None/"" 落到 v2
_tables(source)             :31  →  {"scans": f"scans_{s}", "scan_stocks": ..., "scan_logs": ..., "dragons": ...}
_create_versioned_tables    :99  →  建表 + 索引
_ensure_schema              :78  →  for source in sorted(VALID_SOURCES)  :80   ← v1 与 v2 都会被建出来
```

- **没有任何 SQL 硬编码 `_v1` / `_v2`**，全部经 `_tables()`。
- 所有公开函数默认参数**字面量都是 `source: str = "v2"`**，没有一处默认 v1。
- `_ensure_schema()` 被**每一个**公开函数调用（**包括只读函数**，如 `:332 :356 :377 :400 :429 :454`），内部 `executescript` + `commit`（`:84`）。
  → ⚠️ **不要假设存在跨越多个 db 调用的事务**；`executescript` 会先隐式提交。

## 3. 表结构

### 无版本表（`BASE_SCHEMA` `:41-64`）

**`vpa_analysis`**（`:42-55`）
```
id INTEGER PRIMARY KEY AUTOINCREMENT, trade_date TEXT NOT NULL, code TEXT NOT NULL,
name TEXT, source TEXT, health_score REAL, signal TEXT, summary TEXT,
factors_json TEXT, version TEXT DEFAULT '',
created_at TEXT DEFAULT (datetime('now','localtime')),
UNIQUE(trade_date, code)
```
> 注意：这里的 `source` 是 **provider 名字符串**（`xueqiu`/`eastmoney`），**不是** v1/v2 路由字段。

**`sector_blacklist`**（`:60-63`）：`name TEXT PRIMARY KEY, created_at TEXT DEFAULT (datetime('now','localtime'))`
`_BLACKLIST_SEED = []`（`:68`）—— 空种子，`_seed_blacklist`（`:204-211`）是 no-op（行业口径切换后不再预置概念）。

### 版本表（`_create_versioned_tables`，对 `s in {v1,v2}` 各建一套）

**`scans_{s}`**（`:104-114`）
```
id TEXT PRIMARY KEY, scan_date TEXT NOT NULL, elapsed_s REAL, top_n INTEGER,
candidates_n INTEGER, workers INTEGER, raw_output TEXT,
source TEXT DEFAULT 'v2', created_at TEXT DEFAULT (datetime('now','localtime'))
```

**`scan_stocks_{s}`**（`:116-143`）
```
id INTEGER PRIMARY KEY AUTOINCREMENT,
scan_id TEXT NOT NULL REFERENCES scans_{s}(id),        ← 真外键
code TEXT NOT NULL, name TEXT, rank INTEGER, composite_score REAL, board_count INTEGER,
concepts_json TEXT,
dim_drive REAL, dim_anti_drop REAL, dim_leadership REAL, dim_absorption REAL, dim_liquidity REAL,
is_true_dragon INTEGER, reject_reason TEXT, report_text TEXT,
open_px REAL, close_px REAL, high_px REAL, low_px REAL, pct REAL,
turnover_rate REAL, amount REAL, market_cap REAL,
source TEXT DEFAULT 'v2',
UNIQUE(scan_id, code)
```

**`dragons_{s}`**（`:148-180`）—— 主物化表
```
id INTEGER PRIMARY KEY AUTOINCREMENT,
trade_date TEXT NOT NULL, code TEXT NOT NULL, name TEXT, scan_id TEXT, rank INTEGER,
composite_score REAL, board_count INTEGER,
open_px REAL, close_px REAL, high_px REAL, low_px REAL, pct REAL,
turnover_rate REAL, amount REAL, market_cap REAL,
concepts_json TEXT, report_text TEXT, is_true_dragon INTEGER,
version TEXT DEFAULT '', created_at TEXT DEFAULT (datetime('now','localtime')),
buy_date TEXT, buy_price REAL, sell_date TEXT, sell_price REAL,
max_return_5d REAL, max_drawdown_5d REAL, max_return_hold_days INTEGER,
review_status TEXT DEFAULT 'pending', source TEXT DEFAULT 'v2',
UNIQUE(trade_date, code)                                ← 核心约束：每 code 每天一行
```
> 实测 live 列顺序：`id, trade_date, code, name, scan_id, rank, composite_score, board_count, open_px, close_px, high_px, low_px, pct, turnover_rate, amount, market_cap, concepts_json, report_text, is_true_dragon, version, created_at, buy_date, buy_price, max_return_5d, max_drawdown_5d, max_return_hold_days, review_status, source, sell_date, sell_price`

**`scan_logs_{s}`**（`:186-196`）：`id INTEGER PK AUTOINCREMENT, scan_id TEXT NOT NULL`（**故意无外键**）`, ts REAL, category TEXT, level TEXT, message TEXT, code TEXT, data_json TEXT, source TEXT DEFAULT 'v2'`

**运行时不创建**裸表 `scans` / `scan_stocks` / `scan_logs` / `dragons`（`tests/test_storage.py:301-304` 断言）。无 `scorer_version` 列，无 `_v3`。

### 索引（20 个，全部 `CREATE INDEX IF NOT EXISTS`）
`:57 idx_vpa_date` · `:58 idx_vpa_code` · 每 source：`:145 idx_{scan_stocks_s}_code` · `:146 idx_{scan_stocks_s}_scan` · `:182 idx_{dragons_s}_date` · `:183 idx_{dragons_s}_code` · `:184 idx_{dragons_s}_review ON (review_status, trade_date)` · `:197-200 idx_{scan_logs_s}_{scan,category,level,code}`

## 4. 迁移

- **无迁移框架**、无 `user_version`、无 migrations 表。
- 唯一的 ALTER 逻辑：`_ensure_dragon_columns` `:87-96` —— `PRAGMA table_info` 查一次（`:90`），然后幂等 `ADD COLUMN`：`is_true_dragon INTEGER`（`:92`）、`sell_date TEXT`（`:94`）、`sell_price REAL`（`:96`）。**历史上只加过这 3 列。**

## 5. 公开 API（签名；`…` = 结尾带 `source: str = "v2"`）

**scans**
| 函数 | 行 | 说明 |
|---|---|---|
| `save_scan(scan_id, scan_date, elapsed_s, top_n, candidates_n, workers, stocks: list[dict], raw_output: str = None, source="v2")` | `:264` | 🔒 锁 |
| `list_scans(limit=50, …)` | `:329` | 字典序排序 |
| `get_latest_scan_by_date(scan_date, top_n, …)` | `:352` | |
| `get_scan(scan_id, …)` | `:374` | |
| `get_scans_by_date(scan_date, …)` | `:396` | |
| `delete_scans_by_date_topn(scan_date, top_n, …) -> int` | `:420` | 🔒 |
| `has_scan(scan_id, …) -> bool` | `:1207` | |

**scan_stocks**：`list_scan_stock_contributions_by_date(scan_date, …)` `:450` · `get_scan_stocks(scan_id, …)` `:1175`

**dragons**
| 函数 | 行 |
|---|---|
| `save_dragons(trade_date, dragons, version="", source="v2")` | `:498` 🔒 |
| `get_dragon_meta(trade_date, code, …)` | `:569` |
| `delete_pending_dragons_not_in(trade_date, keep_codes, …) -> int` | `:587` 🔒 |
| `rebuild_dragons_for_date(trade_date, *, version, calendar, apply_5day_gate=True, keep_completed=True, source="v2") -> dict` | `:615` ⚠️**未加锁** |
| `get_dragons(trade_date, …)` | `:735` |
| `get_last_entry(code, …)` / `get_last_entry_with_rank(code, …)` | `:776` / `:793` |
| `get_pending_dragons(trade_date=None, top_n=None, review_status="pending", source="v2")` | `:810` |
| `query_dragons(filters=None, sort_by="composite_score", sort_dir="desc", source="v2")` | `:1000` |
| `get_review_summary(source="v2")` | `:1121` |

**review 回写**：`update_dragon_review(trade_date, code, buy_date=None, buy_price=None, sell_date=None, sell_price=None, max_return_5d=None, max_drawdown_5d=None, max_return_hold_days=None, review_status="completed", source="v2")` `:874` 🔒

**logs**：`save_scan_logs(scan_id, entries, …)` `:1219` 🔒 · `get_scan_logs(scan_id=None, category=None, level=None, code=None, tail=200, …)` `:1251` · `list_scan_log_folders(…)` `:1303` · `log_summary(scan_id=None, …)` `:1325` · `count_scan_logs(scan_id, …)` `:1371` · `delete_old_scan_logs(cutoff_ts, …)` `:1384` 🔒 · `delete_all_scan_logs(…)` `:1400` 🔒

**blacklist**：`get_sector_blacklist() -> list[str]` `:225` 🔒 · `add_sector_blacklist(name)` `:237` 🔒 · `remove_sector_blacklist(name)` `:251` 🔒

**vpa**：`upsert_vpa(trade_date, code, name="", source="", health_score=None, signal="", summary="", factors_json=None, version="")` `:913` 🔒（**无任何读取方**）

> 加锁集合（**只有写**）：`215, 227, 239, 253, 268, 426, 504, 589, 885, 922, 1220, 1385, 1401`。**所有只读函数无锁。**

## 6. `save_dragons` 写路径（最重要）

`db.py:498-566`，`_lock` 在 `:504`。

- 行构造 `:512-535`；`rank` 缺省回落 `s.get("rank", i+1)`（`:519`）。
- `is_true_dragon` **三态**：`1 if is_true_dragon else 0 if key in s else None`（`:532`）。
- 20 列 INSERT `:538-542`，冲突 `ON CONFLICT(trade_date, code) DO UPDATE SET`（`:543`）。
- **COALESCE 保护**（`:549-556`）：`open_px/close_px/high_px/low_px/pct/turnover_rate/amount/market_cap` —— 行情缺失时**不覆盖**已有好值。
- **无条件覆写**（`:544-561`）：`name, scan_id, rank, composite_score, board_count, concepts_json, report_text, is_true_dragon, version, source`。
- **不在 SET 列表**（因此**永不覆写**）：全部 review 列 + `created_at`。
- `version=excluded.version`（`:560`）是**直接覆写** —— **没有并集/合并且去重**。

> 🚩 关于 `scorer_version`：全仓库**不存在**该标识符。`tests/test_storage.py:308` 断言它不在 `table_info(dragons_v1)`；`:312-318` 断言 `save_dragons(..., scorer_version="v2")` 抛 `TypeError`。
> `CODEMAP.md:49` 的「同 (trade_date, code) 多次写入 `scorer_version` 并集去重（v1 在前）」**是错误的**，勿照做。
> 真实存在的是**表级隔离**：同 `(trade_date, code)` 在 v1 与 v2 各占一张物理表，互不覆盖（`tests/test_storage.py:320-337`）。

## 7. 5 日去重（真实，但实现重复两处）

| 位置 | 逻辑 | 跨日守卫 |
|---|---|---|
| `orchestrator.py:772-783`（**生产路径**） | `last_date < scan_date_fmt and trade_days_between(last_date, scan_date_fmt, calendar) < 5` → 新 rank 更小则覆写，否则跳过 | ✅ 有 |
| `db.py:676-684`（`rebuild_dragons_for_date`） | `trade_days_between(last_date, trade_date, calendar) < 5` | ❌ **缺** |

- `trade_days_between(a, b, calendar)` = `sum(1 for d in calendar if a < d <= b)` → **含 b 不含 a**（`utils/trading.py:31`）。
- `db.py` 版靠 `get_dragon_meta`（`:706-716`）保留同日已有行（`kept`/`gate_kept_existing`）来弥补。
- `save_dragons` 的**唯一生产调用方**是 `orchestrator.py:809`。`rebuild_dragons_for_date`（`:615-733`）**无生产调用方**（仅测试）。
- `keep_completed` 是 **no-op**（`:718-720` 直接 `pass`），因为 `delete_pending_dragons_not_in` 只动 `review_status='pending'`（`:597 :606`）。

> ⚠️ **改去重逻辑必须同时改两处**，否则生产路径与重建路径行为分叉。

## 8. 陷阱清单

1. **`_lock` 非重入** → 在 `_lock` 内调用未加锁的 `rebuild_dragons_for_date`（`:615`，内部又调 `save_dragons` `:723` + `delete_pending_dragons_not_in` `:724`）会**死锁**。
2. **锁是进程内**的，不跨进程；GUI 与 CLI 同时跑会互相看到半写状态。
3. **列顺序即 API**：读者按 `r[0]..r[26]` **位置**解包（`:753-771 :850-869 :1087-1106`）。往 SELECT 加列而不改解包字典 → **静默错位**。
4. **外键真的开启**（`:74`）：`scan_stocks.scan_id → scans.id`。删父表前必须删子表 —— `delete_scans_by_date_topn` 先删 `scan_stocks`（`:441`）再删 `scans`（`:443`）；而 `save_scan` 是**先** `INSERT OR REPLACE` 父（`:276`）**再**删子（`:281`），顺序脆弱。
5. **`INSERT OR REPLACE` on `scans`（TEXT PK）** → 同一 `scan_id` 重跑会**整轮覆写**；`scan_id` 不是执行唯一标识。
6. **`scan_id` 格式**：`f"{source}_{timestamp[:8]}_{top_n}"`（`orchestrator.py:708`），如 `v2_20260519_25` → **`scan_id[:8]` 不是日期**（是 `"v2_202605"`）。`list_scan_log_folders`（`:1311`）与 `list_scans`（`:337`）按**字典序**排序。
7. **日期格式冲突**：生产写 ISO `YYYY-MM-DD`（`orchestrator.py:736 :809`），测试里塞裸 `YYYYMMDD`。去重守卫与 `trade_days_between` 都是**字符串比较** → 混格式会**静默失效**。
8. `_ensure_schema` **在只读调用里也跑 + commit**（`:84`）→ 不要依赖跨调用事务。
9. `sqlite3.connect` **没有 `timeout=`**（`:72`）→ 用默认 5s；并发写会 `database is locked`。
10. `is_true_dragon` 三态，读者用 `bool(x) if x is not None else None` 保留 NULL（`:766 :864 :1101`）。
11. `version` 过滤在 **Python 侧**（`_version_in_range` `:973-997`，调用点 `:1108-1115`）：一旦设了 `version_min/max`，`version` 为空或不可解析的行会被**排除**。
12. `query_dragons`：`sort_by` 不在 `ALLOWED`（`:1076-1081`）或等于 `"source"` → **静默回落**到 `composite_score`（`:1082`）；`NULLS LAST` 需 SQLite ≥ 3.30。
13. `log_summary` 取 `tail=99999` 且 `ORDER BY ts DESC`（`:1327 :1286`）→ `phases` 字典（`:1341`）里留的是窗口内**最旧**的那条 phase 消息。
14. `save_scan_logs` / `save_scan` 是 **DELETE-then-INSERT + 末尾单次 commit**（`:324 :1246`）→ 中途崩溃会留下空壳轮次。
15. **死代码**：`keep_completed`（`:718-720`）、`_BLACKLIST_SEED`（`:68`）、`upsert_vpa` 无读者、`:13` 导入的 `Path` 未用。

## 9. 不可重命名（历史数据兼容）

- `_tables`（`:35-38`）里的 4 个表干名
- `source` 列 + `'v2'` 默认值
- `dragons` 的 `UNIQUE(trade_date, code)`
- review 的 **8 个列名**：`buy_date, buy_price, sell_date, sell_price, max_return_5d, max_drawdown_5d, max_return_hold_days, review_status`
- `scan_id` 命名法 `v2_YYYYMMDD_topN`
- `VALID_SOURCES = {"v1","v2"}`（CLI 暴露 `--source v1/v2`，`cli.py:565`）

> `dragons_{s}` 只按 `trade_date` 定键（每 code 每天一行），而 `scans` 用 `scan_id` 区分轮次 —— 这个形状差异正是 `rebuild_dragons_for_date` 存在的理由：把"多轮并集"归约回单行。最佳贡献选取：`rank` 升序 → `composite_score` 降序 → `scans.created_at` 降序（`:639-663`）。
