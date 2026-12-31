"""
web_ui/api.py — H5 的 JSON API 层

把项目已有的非 GUI 逻辑（orchestrator / data / review / db / vpa / StorageManager）
用统一的 JSON 路由暴露出去。**这里只做参数校验与结果整形，不放业务算法。**

路由约定：
    _ROUTES: {"METHOD /path/{param}": handler}
    handler(api, params, query, body) -> dict | (dict, status)
    handler 抛 ApiError → 对应状态码；抛其他异常 → 500

长任务（扫榜/回测）走 web_ui/jobs.py 的作业模型，立即返回 job_id。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import unquote

from dragon_quant._version import __version__
from web_ui.jobs import JOBS, MONITOR, Job, save_scan_snapshot


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# 回环地址白名单：来自这些地址的请求**免令牌**（本机浏览器打开页面时地址里通常
# 不带 token，强制校验会让页面上每个接口都 401）。server.py 与 api.py 共用这一份。
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1")


# ════════════════════════════════════════════════════════════
# 路由表
# ════════════════════════════════════════════════════════════

_ROUTES: dict[str, Callable[..., Any]] = {}


def route(spec: str):
    """注册路由，spec 形如 'GET /api/health'。"""
    def deco(fn):
        _ROUTES[spec] = fn
        return fn
    return deco


def _match(method: str, path: str):
    """返回 (handler, params) 或 (None, None)。支持 /{name} 单段占位。"""
    for spec, fn in _ROUTES.items():
        m, _, pattern = spec.partition(" ")
        if m != method:
            continue
        if pattern == path:
            return fn, {}
        # 占位匹配
        p_segs = pattern.strip("/").split("/")
        a_segs = path.strip("/").split("/")
        if len(p_segs) != len(a_segs):
            continue
        params = {}
        ok = True
        for ps, as_ in zip(p_segs, a_segs):
            if ps.startswith("{") and ps.endswith("}"):
                # 路径段可能带百分号编码（中文板块名如「次新股」必经此路）
                params[ps[1:-1]] = unquote(as_)
            elif ps != as_:
                ok = False
                break
        if ok:
            return fn, params
    return None, None


# ════════════════════════════════════════════════════════════
# 参数助手
# ════════════════════════════════════════════════════════════

def _q(query: dict, name: str) -> Optional[str]:
    v = query.get(name)
    if isinstance(v, list):
        v = v[0] if v else None
    return v.strip() if isinstance(v, str) and v.strip() else None


def _q_int(query: dict, name: str, default: Optional[int] = None) -> Optional[int]:
    v = _q(query, name)
    if v is None:
        return default
    try:
        return int(v)
    except ValueError:
        raise ApiError(f"参数 {name} 必须是整数，收到 {v!r}")


def _b(body: dict, name: str, default=False) -> bool:
    v = body.get(name, default)
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        return v.strip().lower() in {"1", "true", "yes", "on"}
    return default


def _b_int(body: dict, name: str, default: int, lo: int, hi: int) -> int:
    v = body.get(name, default)
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ApiError(f"参数 {name} 必须是整数，收到 {v!r}")
    if not (lo <= n <= hi):
        raise ApiError(f"参数 {name} 必须在 {lo}~{hi} 之间，收到 {n}")
    return n


def _ymd(raw: Optional[str]) -> Optional[str]:
    """YYYYMMDD / YYYY-MM-DD → YYYY-MM-DD。"""
    if not raw:
        return None
    d = raw.strip().replace("/", "-")
    if len(d) == 8 and d.isdigit():
        return f"{d[:4]}-{d[4:6]}-{d[6:8]}"
    if len(d) == 10 and d[4] == "-" and d[7] == "-":
        return d
    raise ApiError(f"日期格式应为 YYYYMMDD，收到 {raw!r}")


# ════════════════════════════════════════════════════════════
# 元信息
# ════════════════════════════════════════════════════════════

@route("GET /api/health")
def api_health(api: "Api", params, query, body) -> dict:
    from dragon_quant.storage.paths import DATA_DIR
    # 回环地址（本机浏览器）免令牌：把这个"对当前客户端是否还需要令牌"的结论
    # 直接告诉前端，避免前端只看 auth_required 就误报"缺少令牌"。
    client_host = _q(query, "_client_host") or ""
    required = api.token_required_for(client_host)
    return {
        "ok": True,
        "version": __version__,
        "auth_required": bool(api.token),
        "token_required": required,
        "loopback_exempt": bool(api.token) and not required,
        "data_dir": str(DATA_DIR),
        "lan_url": api.lan_url,
        "server_time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


@route("GET /api/config")
def api_config(api: "Api", params, query, body) -> dict:
    """前端可用的静态选项（版本体系、默认参数等）。"""
    return {
        "version": __version__,
        "sources": ["v2", "v1"],
        "default_source": "v2",
        "scan_defaults": {"top": 25, "candidates": 5, "workers": 2},
    }


# ════════════════════════════════════════════════════════════
# 作业
# ════════════════════════════════════════════════════════════

def _job_or_404(job_id: str) -> Job:
    job = JOBS.get(job_id)
    if job is None:
        raise ApiError(f"作业不存在或已被清理: {job_id}", 404)
    return job


@route("GET /api/jobs")
def api_jobs(api: "Api", params, query, body) -> dict:
    return {"jobs": JOBS.list()}


@route("GET /api/jobs/{job_id}")
def api_job(api: "Api", params, query, body) -> dict:
    job = _job_or_404(params["job_id"])
    snap = job.snapshot()
    since = _q_int(query, "log_since", 0) or 0
    snap["logs"] = job.logs(since)
    snap["log_cursor"] = job.log_cursor()
    return snap


# ════════════════════════════════════════════════════════════
# 扫榜
# ════════════════════════════════════════════════════════════

def _run_scan(job: Job) -> dict:
    """作业体：调 orchestrator.scan。

    注意：scan() **没有** progress 回调形参，阶段名由 jobs.JobManager 从
    stdout 的 "Phase X" 行里解析，所以这里不传任何额外参数。
    """
    from dragon_quant.orchestrator import scan as orchestrate_scan

    p = job.params
    result = orchestrate_scan(
        top_n=p["top"],
        candidates_n=p["candidates"],
        workers=p["workers"],
        verbose=True,
        force=p["force"],
        scorers="v2",
        refresh_provider_cache=p["no_cache"],
    )
    # 扫榜结束把本轮结果渲染成 HTML 落一份到 Save/。
    # 盘中被拦（{"error": "未收盘"}）时**同样落盘**（报告里会写明原因）。
    saved = save_scan_snapshot(job, result)
    if isinstance(result, dict) and saved:
        result["saved_path"] = saved
    return result


@route("POST /api/scan")
def api_scan(api: "Api", params, query, body) -> tuple:
    p = {
        "top": _b_int(body, "top", 25, 1, 200),
        "candidates": _b_int(body, "candidates", 5, 1, 50),
        "workers": _b_int(body, "workers", 2, 1, 16),
        "force": _b(body, "force", False),
        "no_cache": _b(body, "no_cache", False),
    }
    job, err = JOBS.submit("scan", p, _run_scan, exclusive=True)
    if err:
        raise ApiError(err, 409)
    assert job is not None
    return {"job_id": job.id, "status": job.status}, 202


# ════════════════════════════════════════════════════════════
# 数据查询
# ════════════════════════════════════════════════════════════

@route("GET /api/sectors")
def api_sectors(api: "Api", params, query, body) -> dict:
    from dragon_quant.data import get_sector_ranking
    # 同时支持 `asc=1/0` 与 `order=asc/desc`：两个都认，asc 优先。
    # （原实现只读 order，导致 `?asc=1` 被静默忽略、两个方向返回同一份榜）
    asc_raw = _q(query, "asc")
    if asc_raw is not None:
        asc = asc_raw.lower() not in {"0", "false", "no", "off", "desc"}
    else:
        asc = (_q(query, "order") or "desc") == "asc"
    limit = _q_int(query, "limit", 50) or 50
    rows = get_sector_ranking(asc=asc)[:limit]
    return {"asc": asc, "count": len(rows),
            "sectors": [{"code": s.code, "name": s.name, "pct": s.pct} for s in rows]}


@route("GET /api/sectors/{code}/components")
def api_components(api: "Api", params, query, body) -> dict:
    from dragon_quant.data import get_sector_components
    all_pages = (_q(query, "all") or "1") not in {"0", "false"}
    rows = get_sector_components(params["code"], all_pages=all_pages)
    return {"sector": params["code"], "count": len(rows),
            "components": [{"code": s.code, "name": s.name, "pct": s.pct,
                            "price": s.price} for s in rows]}


@route("GET /api/indicators")
def api_indicators(api: "Api", params, query, body) -> dict:
    """市场指标（扫榜页「市场指标」页签）：指数 / 成交额 / 涨停情绪 / VIX。

    - 后端 60 秒进程缓存；`?force=1` 强制重拉。
    - 每张卡片独立降级：某项数据源挂了，只有那张卡片 `ok=false`，接口整体仍 200。
    - 非交易日返回**最近交易日**数据，`as_of` 是行情自带的时间戳（不伪造"今天"）。
    """
    from dragon_quant import indicators
    force = (_q(query, "force") or "").lower() not in {"", "0", "false", "no"}
    return {"indicators": indicators.collect(force=force)}


@route("GET /api/board")
def api_board(api: "Api", params, query, body) -> dict:
    """首板打板候选（扫榜页「首板打板」页签）。

    - `mode=fast`（默认）：涨幅榜+涨停池+5 日涨幅，秒级返回；③④ 与通道B 标 `pending`。
    - `mode=deep`：再对前 N 只逐只拉分时/日K，校验 ③④ 与通道B（约 7~20s）。
    - `force=1` 跳过缓存（fast 25s / deep 60s）。
    - **只读**：只返回候选与条件判定，不推送买入、不下单。
    """
    from dragon_quant import board_scan
    mode = (_q(query, "mode") or "fast").lower()
    force = (_q(query, "force") or "").lower() not in {"", "0", "false", "no"}
    limit = _q_int(query, "deep_limit", 0) or board_scan.DEEP_LIMIT
    return {"board": board_scan.collect(mode=mode, force=force, deep_limit=max(1, min(limit, 60)))}


@route("GET /api/global")
def api_global(api: "Api", params, query, body) -> dict:
    """外围市场情绪（美股/日经/韩国KOSPI/恒生 → 暖~冰）。

    `force=1` 跳缓存（默认 120 秒）。同时会把结果嵌进 `/api/reversal` 与 `/api/board`，
    供两个策略页签叠加判断。**只提示，不改硬逻辑。**
    """
    from dragon_quant import global_mood
    force = (_q(query, "force") or "").lower() not in {"", "0", "false", "no"}
    return {"global": global_mood.collect(force=force)}


@route("GET /api/reversal")
def api_reversal(api: "Api", params, query, body) -> dict:
    """核心反抽筛选（扫榜页「核心反抽」页签）。

    按「挑战123456」的口径：核心强度 40 + 到位度 30 + 反抽空间 15 + 底背离 15，
    给出「明日可关注 / 观察等位置 / 不建议」。`limit` 控制算多少只日K（默认 40），
    `force=1` 跳缓存。**只读**：不推送、不下单。
    """
    from dragon_quant import reversal_scan
    force = (_q(query, "force") or "").lower() not in {"", "0", "false", "no"}
    limit = _q_int(query, "limit", 0) or reversal_scan.POOL_LIMIT
    mode = (_q(query, "mode") or "prev_close").lower()
    if mode not in {"prev_close", "live"}:
        mode = "prev_close"
    return {"reversal": reversal_scan.collect(
        force=force, limit=max(4, min(limit, 120)), mode=mode)}


def _kbar(k) -> dict:
    return {"time": k.timestamp, "open": k.open, "high": k.high, "low": k.low,
            "close": k.close, "volume": k.volume, "pct": k.pct,
            "turnover": k.turnover, "amount": k.amount}


@route("GET /api/kline/{code}")
def api_kline(api: "Api", params, query, body) -> dict:
    from dragon_quant.data import get_kline
    days = _q_int(query, "days", 20) or 20
    src = _q(query, "source") or "xueqiu"
    rows = get_kline(params["code"], source=src, days=days)
    return {"code": params["code"], "source": src, "count": len(rows),
            "bars": [_kbar(k) for k in rows]}


@route("GET /api/minute/{code}")
def api_minute(api: "Api", params, query, body) -> dict:
    from dragon_quant.data import get_minute_kline
    src = _q(query, "source") or "xueqiu"
    rows = get_minute_kline(params["code"], source=src)
    return {"code": params["code"], "source": src, "count": len(rows),
            "bars": [_kbar(k) for k in rows]}


def _quote(q) -> Optional[dict]:
    if q is None:
        return None
    return {
        "code": q.code, "name": q.name, "price": q.price, "prev_close": q.prev_close,
        "open_px": q.open_px, "high": q.high, "low": q.low, "pct": q.pct,
        "turnover_rate": q.turnover_rate, "volume": q.volume, "amount": q.amount,
        "market_cap": q.market_cap, "volume_ratio": q.volume_ratio, "pe": q.pe,
        "limit_up": q.limit_up, "limit_down": q.limit_down, "avg_price": q.avg_price,
        "bid1_price": q.bid1_price, "bid1_volume": q.bid1_volume,
        "ask1_volume": q.ask1_volume,
    }


@route("GET /api/quote/{code}")
def api_quote(api: "Api", params, query, body) -> dict:
    from dragon_quant.data import get_quote
    src = _q(query, "source") or "tencent"
    q = get_quote(params["code"], source=src)
    if q is None:
        raise ApiError(f"未取到行情: {params['code']}", 404)
    return {"quote": _quote(q)}


@route("GET /api/quotes")
def api_quotes(api: "Api", params, query, body) -> dict:
    from dragon_quant.data import batch_get_quotes
    codes = _q(query, "codes") or ""
    lst = [c.strip() for c in codes.split(",") if c.strip()]
    if not lst:
        raise ApiError("需要 codes 参数，逗号分隔")
    if len(lst) > 200:
        raise ApiError("codes 最多 200 个")
    src = _q(query, "source") or "tencent"
    rows = [x for x in batch_get_quotes(lst, source=src) if x]
    return {"count": len(rows), "quotes": [_quote(x) for x in rows]}


@route("GET /api/cookie/status")
def api_cookie_status(api: "Api", params, query, body) -> dict:
    from dragon_quant.data import cookie_status
    return {"cookies": cookie_status()}


# ════════════════════════════════════════════════════════════
# 回测
# ════════════════════════════════════════════════════════════

def _run_review(job: Job) -> dict:
    from dragon_quant.review import run_review
    p = job.params
    rows = run_review(trade_date=p["date"], top_n=p["top"], force=p["force"],
                      verbose=True, source=p["source"],
                      exit_mode=p.get("exit_mode", "peak"),
                      hold_days=int(p.get("hold_days", 2)),
                      entry_price=p.get("entry_price", "open"))
    completed = sum(1 for r in rows if r.get("status") == "completed")
    return {"count": len(rows), "completed": completed, "results": rows,
            "exit_mode": p.get("exit_mode", "peak"),
            "is_executable": p.get("exit_mode", "peak") != "peak"}


@route("POST /api/review")
def api_review(api: "Api", params, query, body) -> tuple:
    exit_mode = (body.get("exit_mode") or "peak").strip()
    if exit_mode not in ("peak", "open_to_open", "open_to_close"):
        raise ApiError("exit_mode 只能是 peak / open_to_open / open_to_close")
    p = {
        "date": _ymd(body.get("date") or None),
        "top": _b_int(body, "top", 0, 0, 200) or None,
        "force": _b(body, "force", False),
        "source": (body.get("source") or "v2"),
        "exit_mode": exit_mode,
        "hold_days": _b_int(body, "hold_days", 2, 1, 10),
        "entry_price": (body.get("entry_price") or "open"),
    }
    if p["source"] not in {"v1", "v2"}:
        raise ApiError("source 只能是 v1 或 v2")
    if p["entry_price"] not in {"open", "close"}:
        raise ApiError("entry_price 只能是 open 或 close")
    job, err = JOBS.submit("review", p, _run_review, exclusive=False)
    if err:
        raise ApiError(err, 409)
    assert job is not None
    return {"job_id": job.id, "status": job.status}, 202


@route("GET /api/review/summary")
def api_review_summary(api: "Api", params, query, body) -> dict:
    from dragon_quant.storage import db
    src = _q(query, "source") or "v2"
    return {"summary": db.get_review_summary(source=src)}


@route("GET /api/dragons")
def api_dragons(api: "Api", params, query, body) -> dict:
    """龙头查询（H5 版）。

    注意：过滤键名必须是 `db.query_dragons` **认识**的名字，否则会被静默忽略
    （query_dragons 用 .get() 取键，写错不报错、直接返回全表）。
    SQL 层不支持的过滤（is_true_dragon / board_count / 版本号）在 Python 端后置。
    """
    from dragon_quant.storage import db
    src = _q(query, "source") or "v2"
    rows = db.query_dragons(filters=_dragon_filters(query),
                            sort_by=_q(query, "sort_by") or "composite_score",
                            sort_dir=_q(query, "sort_dir") or "desc", source=src)
    rows = _post_filter_dragons(rows, query)
    # 同时给 dragons / data 两个键：旧前端读 data，新前端读 dragons
    return {"count": len(rows), "dragons": rows, "data": rows}


def _num(query: dict, name: str) -> Optional[float]:
    v = _q(query, name)
    if v is None:
        return None
    try:
        return float(v)
    except ValueError:
        raise ApiError(f"参数 {name} 必须是数字，收到 {v!r}")


def _dragon_filters(query: dict) -> dict:
    """把 HTTP 查询参数翻译成 db.query_dragons 的 filters 契约。

    受支持的 filter key（见 db.query_dragons 文档）：
        code_like / name_like / date_from / date_to /
        score_min / score_max / return_min / return_max /
        drawdown_min / drawdown_max / status(list) / version_min / version_max
    """
    f: dict = {}

    code = _q(query, "code")
    if code:
        f["code_like"] = code
    name = _q(query, "name")
    if name:
        f["name_like"] = name

    # date 是单日精确过滤 → 落成一天的区间；date_from/date_to 直接透传
    date = _q(query, "date")
    if date:
        d = _ymd(date)
        f["date_from"] = d
        f["date_to"] = d
    else:
        dfrom = _q(query, "date_from")
        if dfrom:
            f["date_from"] = _ymd(dfrom)
        dto = _q(query, "date_to")
        if dto:
            f["date_to"] = _ymd(dto)

    for key in ("score_min", "score_max", "return_min", "return_max",
                "drawdown_min", "drawdown_max"):
        n = _num(query, key)
        if n is not None:
            f[key] = n

    # review_status 支持单个或逗号分隔多个，db 侧要求 list
    rs = _q(query, "review_status") or _q(query, "status")
    if rs:
        f["status"] = [s.strip() for s in rs.split(",") if s.strip()]

    for key in ("version_min", "version_max"):
        v = _q(query, key)
        if v:
            f[key] = v
    return f


def _post_filter_dragons(rows: list, query: dict) -> list:
    """query_dragons 的 SQL 覆盖不到的过滤条件，在这里补。"""
    td = _q(query, "true_dragon")
    if td is not None:
        want = td.lower() not in {"0", "false", "no", "off"}
        rows = [r for r in rows if bool(r.get("is_true_dragon")) is want]

    bmin = _num(query, "board_min")
    if bmin is not None:
        rows = [r for r in rows if (r.get("board_count") or 0) >= bmin]
    bmax = _num(query, "board_max")
    if bmax is not None:
        rows = [r for r in rows if (r.get("board_count") or 0) <= bmax]

    pmin = _num(query, "pct_min")
    if pmin is not None:
        rows = [r for r in rows if (r.get("pct") or 0) >= pmin]
    pmax = _num(query, "pct_max")
    if pmax is not None:
        rows = [r for r in rows if (r.get("pct") or 0) <= pmax]
    return rows


# ════════════════════════════════════════════════════════════
# 日志 / 存储 / 黑名单
# ════════════════════════════════════════════════════════════

@route("GET /api/logs/tail")
def api_logs_tail(api: "Api", params, query, body) -> dict:
    from dragon_quant.logging.query import tail_logs
    n = _q_int(query, "lines", 50) or 50
    src = _q(query, "source") or "v2"
    return {"logs": tail_logs(lines=n, source=src)}


@route("GET /api/logs/query")
def api_logs_query(api: "Api", params, query, body) -> dict:
    from dragon_quant.logging.query import query_logs
    entries = query_logs(
        date=_ymd(_q(query, "date")),
        category=_q(query, "category"),
        level=_q(query, "level"),
        code=_q(query, "code"),
        tail=_q_int(query, "tail", 200) or 200,
        source=_q(query, "source") or "v2",
    )
    return {"count": len(entries), "logs": entries}


@route("GET /api/logs/summary")
def api_logs_summary(api: "Api", params, query, body) -> dict:
    from dragon_quant.logging.query import log_summary
    return {"summary": log_summary(date=_ymd(_q(query, "date")),
                                   source=_q(query, "source") or "v2")}


@route("GET /api/logs/list")
def api_logs_list(api: "Api", params, query, body) -> dict:
    from dragon_quant.logging.query import list_logs
    return {"folders": list_logs(source=_q(query, "source") or "v2")}


@route("GET /api/storage/status")
def api_storage_status(api: "Api", params, query, body) -> dict:
    from dragon_quant.storage.manager import StorageManager
    return {"status": StorageManager().status()}


@route("GET /api/storage/size")
def api_storage_size(api: "Api", params, query, body) -> dict:
    from dragon_quant.storage.manager import StorageManager
    return {"size": StorageManager().size()}


@route("GET /api/blacklist")
def api_blacklist(api: "Api", params, query, body) -> dict:
    from dragon_quant.storage import db
    return {"names": db.get_sector_blacklist()}


@route("POST /api/blacklist")
def api_blacklist_add(api: "Api", params, query, body) -> dict:
    from dragon_quant.storage import db
    name = (body.get("name") or "").strip()
    if not name:
        raise ApiError("需要 name")
    db.add_sector_blacklist(name)
    return {"ok": True, "name": name, "names": db.get_sector_blacklist()}


@route("DELETE /api/blacklist/{name}")
def api_blacklist_remove(api: "Api", params, query, body) -> dict:
    from dragon_quant.storage import db
    name = params["name"]
    db.remove_sector_blacklist(name)
    return {"ok": True, "name": name, "names": db.get_sector_blacklist()}


# ════════════════════════════════════════════════════════════
# 量价分析
# ════════════════════════════════════════════════════════════

@route("GET /api/vpa/{code}")
def api_vpa(api: "Api", params, query, body) -> dict:
    from dragon_quant.vpa import analyze
    from dragon_quant.vpa.report import render
    src = _q(query, "source") or "xueqiu"
    days = _q_int(query, "days", 60) or 60
    report = analyze(params["code"], source=src, days=days)
    return {
        "code": report.code, "source": report.source,
        "health_score": report.health_score, "signal": report.signal,
        "summary": report.summary, "fallback": report.fallback,
        "factors": [{"name": f.name, "title": f.title, "signal": f.signal,
                     "score": f.score, "note": f.note, "evidence": f.evidence,
                     "details": f.details} for f in report.factors],
        "report_text": render(report),
    }


# ════════════════════════════════════════════════════════════
# 盘中买入监测
# ════════════════════════════════════════════════════════════

@route("GET /api/monitor/status")
def api_monitor_status(api: "Api", params, query, body) -> dict:
    return MONITOR.status()


@route("GET /api/monitor/config")
def api_monitor_config(api: "Api", params, query, body) -> dict:
    """默认阈值（前端表单初值）——取自 MonitorConfig 的 dataclass 默认值。"""
    from dragon_quant.monitor import MonitorConfig
    import dataclasses
    defaults = {}
    for f in dataclasses.fields(MonitorConfig):
        if f.name == "trade_date":
            continue
        if f.default is not dataclasses.MISSING:
            defaults[f.name] = f.default
    return {"defaults": defaults}


@route("POST /api/monitor/start")
def api_monitor_start(api: "Api", params, query, body) -> tuple:
    try:
        return MONITOR.start(body or {}), 200
    except ValueError as e:
        raise ApiError(str(e), 400)


@route("POST /api/monitor/stop")
def api_monitor_stop(api: "Api", params, query, body) -> dict:
    return MONITOR.stop()


@route("GET /api/monitor/signals")
def api_monitor_signals(api: "Api", params, query, body) -> dict:
    """当日买入信号：优先读 Save 里的落盘文件，便于服务重启后回看。"""
    from dragon_quant.storage.paths import DATA_DIR
    from datetime import datetime
    date = _ymd(_q(query, "date")) or datetime.now().strftime("%Y-%m-%d")
    # 文件名沿用不补零写法（2026.9.17，不是 2026.09.17），与历史信号文件逐字一致
    try:
        d = datetime.strptime(date[:10], "%Y-%m-%d")
        stem = f"{d.year}.{d.month}.{d.day}"
    except ValueError:
        stem = date.replace("-", ".")
    path = Path(os.environ.get("DQ_SAVE_DIR") or (Path(DATA_DIR).parent / "Save")) / \
        f"buy_signals_{stem}.txt"
    rows = []
    try:
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                parts = line.split("\t")
                if len(parts) >= 7:
                    rows.append({"created_at": parts[0], "code": parts[1],
                                 "name": parts[2], "action": parts[3],
                                 "price": parts[4], "pct": parts[5],
                                 "reason": parts[6]})
    except Exception as e:
        raise ApiError(f"读取信号文件失败: {e}", 500)
    rows.reverse()   # 最新在前
    return {"date": date, "path": str(path), "count": len(rows), "signals": rows}


@route("GET /api/flow/state")
def api_flow_state(api: "Api", params, query, body) -> dict:
    """盘中资金流向快照：播报命中 → 题材扩散 → 天花板池 + 竞价强弱 + 告警流。

    采集引擎在进程内后台线程刷新（见 dragon_quant/flow_monitor.py），
    本接口只读内存快照，不阻塞 HTTP。
    """
    from dragon_quant.flow_monitor import collect
    return collect()


@route("GET /api/flow/theme")
def api_flow_theme(api: "Api", params, query, body) -> dict:
    """题材全部成分股按涨幅降序 + 核心反抽模型盈亏比。query: theme=题材名"""
    from dragon_quant.flow_monitor import theme_detail
    theme = (query.get("theme") or [""])[0] if isinstance(query.get("theme"), list) else query.get("theme", "")
    if not theme:
        raise ApiError("缺少 theme 参数", 400)
    return theme_detail(theme)



@route("GET /api/monitor/ma-touch")
def api_ma_touch(api: "Api", params, query, body) -> dict:
    """均线贴近扫描：贴近 MA5/10/20/30、未大破位、有承接的主板股。
    query: ma=5|10|20|30, force=1 强制刷新。首次扫描建缓存约1-2分钟，
    building=True 时前端轮询。"""
    from dragon_quant.ma_touch import scan
    q = lambda k: (query.get(k) or [""])[0] if isinstance(query.get(k), list) else query.get(k, "")
    try:
        ma = int(q("ma") or 5)
    except ValueError:
        ma = 5
    return scan(ma, force=q("force") == "1", hot=q("hot") == "1")


# ════════════════════════════════════════════════════════════
# Cookie
# ════════════════════════════════════════════════════════════

@route("POST /api/cookie/set")
def api_cookie_set(api: "Api", params, query, body) -> dict:
    """手动粘贴 Cookie（浏览器里没法弹 Playwright 登录窗，所以只提供粘贴）。

    source: xq=雪球 / em=东财push2 / em_his=东财push2his
    """
    from dragon_quant.providers import cookie as ck
    src = (body.get("source") or "xq").strip()
    raw = (body.get("cookie") or "").strip()
    if not raw:
        raise ApiError("需要 cookie 字符串")
    if src not in {"xq", "em", "em_his"}:
        raise ApiError("source 只能是 xq / em / em_his")
    # 解析复用 `providers/cookie.py` 的同一份实现（浏览器表格 / Header 串两种形态都认）。
    # ⚠️ 这里**不再吞异常**：以前 gui.py 删除后 ImportError 会被 `except` 吃掉，
    # 悄悄退化成 `" ".join(raw.split())`，粘表格会解析错却不报错。
    value = ck.parse_cookie_paste(raw, "xueqiu" if src == "xq" else "eastmoney")
    if not value:
        raise ApiError("cookie 解析结果为空，请检查粘贴内容是否包含 name/value")
    {"xq": ck.set_xq, "em": ck.set_em, "em_his": ck.set_em_his}[src](value)
    from dragon_quant.data import cookie_status
    return {"ok": True, "source": src, "length": len(value),
            "cookies": cookie_status()}


@route("POST /api/cookie/fetch")
def api_cookie_fetch(api: "Api", params, query, body) -> tuple:
    """自动获取 Cookie（需要 Playwright + 桌面环境，无头服务器上多半会失败）。

    做成后台作业：它会打开真实浏览器、可能等待用户登录，不能阻塞 HTTP。
    """
    src = (body.get("source") or "all").strip()
    if src not in {"all", "xueqiu", "eastmoney"}:
        raise ApiError("source 只能是 all / xueqiu / eastmoney")

    def _job(job: "Job") -> dict:
        from dragon_quant.data import fetch_cookies
        return fetch_cookies(source=src)

    job, err = JOBS.submit("cookie_fetch", {"source": src}, _job, exclusive=False)
    if err:
        raise ApiError(err, 409)
    assert job is not None
    return {"job_id": job.id, "status": job.status}, 202


# ════════════════════════════════════════════════════════════
# 存储清理 / 日志清理（破坏性操作，H5 也开放但需显式 action）
# ════════════════════════════════════════════════════════════

@route("POST /api/storage/clear")
def api_storage_clear(api: "Api", params, query, body) -> dict:
    """清理本地数据。**破坏性**，因此全部要求显式确认。

    注意 `StorageManager.clear_logs(days=None)` 会走 `delete_all_scan_logs`
    **清空整张 scan_logs 表**（不是"清理旧日志"），而 `clear_all()` 内部就会
    调到它。所以这两条路径都强制要求 `confirm`，避免一次误点/REST 探测就把
    历史日志抹掉（真出过事）。
    """
    from dragon_quant.storage.manager import StorageManager
    mgr = StorageManager()
    target = (body.get("target") or "").strip()
    days = body.get("days")
    days = int(days) if days not in (None, "", 0) else None
    confirm = _b(body, "confirm", False)

    if target == "all":
        if not confirm:
            raise ApiError("clear all 会清空缓存/结果/日志（含 scan_logs 全表），"
                           "需显式 confirm=true", 400)
        return {"cleared": mgr.clear_all()}
    if target == "cache":
        return {"cleared": {"cache": mgr.clear_cache()}}
    if target == "results":
        return {"cleared": {"results": mgr.clear_results(days=days)}}
    if target == "logs":
        if days is None and not confirm:
            raise ApiError("未指定 days 时 clear logs 会清空整张日志表，"
                           "请给出 days 或显式 confirm=true", 400)
        return {"cleared": {"logs": mgr.clear_logs(days=days)}}
    raise ApiError("target 只能是 all / cache / results / logs")


@route("POST /api/logs/clear")
def api_logs_clear(api: "Api", params, query, body) -> dict:
    """清除旧日志。`days` 缺省会被当成"清空整表"，所以缺省时必须显式确认。"""
    from dragon_quant.logging.query import clear_logs
    raw_days = body.get("days")
    days = int(raw_days) if raw_days not in (None, "", 0) else None
    if days is None and not _b(body, "confirm", False):
        raise ApiError("未指定 days 会清空全部日志，需显式 confirm=true 或给出 days", 400)
    src = (body.get("source") or "v2")
    return {"result": clear_logs(days=days if days is not None else 7, source=src)}


# ════════════════════════════════════════════════════════════
# 我的持仓（记录 + 止盈止损）
# ════════════════════════════════════════════════════════════

def _holding_view(h) -> dict:
    d = h.to_dict()
    d["tp_price"] = h.tp_price
    d["sl_price"] = h.sl_price
    d["cost_amount"] = h.cost_amount
    d["sellable_today"] = h.sellable_today
    return d


@route("GET /api/holdings")
def api_holdings_list(api: "Api", params, query, body) -> dict:
    from dragon_quant.holdings import store
    st = store()
    rows = st.list()
    cost = sum(h.cost_amount for h in rows)
    return {
        "count": len(rows),
        "holdings": [_holding_view(h) for h in rows],
        "settings": st.settings(),
        "cost_amount": round(cost, 2),
        "path": str(st.path),
    }


@route("POST /api/holdings")
def api_holdings_add(api: "Api", params, query, body) -> tuple:
    """新增一笔持仓。qty 必须是 100 的整数倍；止盈止损可给绝对价或百分比。"""
    from dragon_quant.holdings import store
    try:
        h = store().add(
            code=str(body.get("code") or ""),
            name=str(body.get("name") or ""),
            qty=int(body.get("qty") or 0),
            cost=float(body.get("cost") or 0),
            buy_date=str(body.get("buy_date") or ""),
            take_profit=float(body.get("take_profit") or 0),
            stop_loss=float(body.get("stop_loss") or 0),
            take_profit_pct=(float(body["take_profit_pct"])
                             if body.get("take_profit_pct") not in (None, "") else None),
            stop_loss_pct=(float(body["stop_loss_pct"])
                           if body.get("stop_loss_pct") not in (None, "") else None),
            note=str(body.get("note") or ""),
        )
    except (ValueError, TypeError) as e:
        raise ApiError(str(e), 400)
    return {"ok": True, "holding": _holding_view(h)}, 201


@route("PATCH /api/holdings/{holding_id}")
def api_holdings_update(api: "Api", params, query, body) -> dict:
    from dragon_quant.holdings import store
    fields = {}
    for k in ("name", "qty", "cost", "buy_date", "take_profit", "stop_loss",
              "take_profit_pct", "stop_loss_pct", "note"):
        if k in body and body[k] not in (None, ""):
            fields[k] = body[k]
    if "qty" in fields:
        fields["qty"] = int(fields["qty"])
    for k in ("cost", "take_profit", "stop_loss", "take_profit_pct", "stop_loss_pct"):
        if k in fields:
            fields[k] = float(fields[k])
    try:
        h = store().update(params["holding_id"], **fields)
    except KeyError as e:
        raise ApiError(str(e), 404)
    except (ValueError, TypeError) as e:
        raise ApiError(str(e), 400)
    return {"ok": True, "holding": _holding_view(h)}


@route("DELETE /api/holdings/{holding_id}")
def api_holdings_remove(api: "Api", params, query, body) -> dict:
    from dragon_quant.holdings import store
    ok = store().remove(params["holding_id"])
    if not ok:
        raise ApiError(f"持仓不存在: {params['holding_id']}", 404)
    return {"ok": True}


@route("POST /api/holdings/clear")
def api_holdings_clear(api: "Api", params, query, body) -> dict:
    """清空持仓（危险，需 confirm）。"""
    from dragon_quant.holdings import store
    if not _b(body, "confirm", False):
        raise ApiError("清空全部持仓需显式 confirm=true", 400)
    return {"ok": True, "removed": store().clear()}


@route("POST /api/holdings/settings")
def api_holdings_settings(api: "Api", params, query, body) -> dict:
    """总资金与单票上限（用于算建议股数）。"""
    from dragon_quant.holdings import store
    cap = body.get("capital")
    pct = body.get("max_pos_pct")
    st = store().set_settings(
        capital=float(cap) if cap not in (None, "") else None,
        max_pos_pct=float(pct) if pct not in (None, "") else None,
    )
    return {"ok": True, "settings": st}


def _latest_dragon_date() -> Optional[str]:
    """最近一个有真龙入库的交易日。

    竞价决策的语义是「**上一次**扫榜出的票」，不是字面上的"昨天"：
    跨零点后"今天"已经是新的一天，按 now() 直接查会查空（真实踩过）。
    优先用雪球分时K定位最近交易日，失败则回退到库里最新 trade_date。
    """
    from datetime import datetime
    try:
        from dragon_quant.orchestrator import _get_trade_date
        d = _get_trade_date()
        if d:
            return d
    except Exception:
        pass
    try:
        from dragon_quant.storage import db
        rows = db.query_dragons(filters={}, sort_by="trade_date", sort_dir="desc", source="v2")
        if rows:
            return rows[0].get("trade_date")
    except Exception:
        pass
    return datetime.now().strftime("%Y-%m-%d")


@route("GET /api/auction")
def api_auction(api: "Api", params, query, body) -> dict:
    """9:25 竞价买入决策：对**最近一次扫榜**出的真龙给「能不能买 + 价格区间 + 建议股数」。

    实时值也挂在 `/api/monitor/stream` 的 `tick.auction`（仅竞价阶段有内容）；
    这个接口按需即时算一次，方便任意时刻手动问「现在这价能不能买」。
    """
    from dragon_quant.holdings import store as holding_store
    from dragon_quant.monitor import MonitorConfig, decide_auction_batch, market_phase
    from dragon_quant.providers import create_providers
    from datetime import datetime

    date = _ymd(_q(query, "date")) or _latest_dragon_date()
    from dragon_quant.storage import db
    targets = [t for t in db.get_dragons(date, source="v2")
               if t.get("is_true_dragon") is True]
    st = holding_store().settings()
    base = {"date": date, "phase": market_phase(datetime.now()),
            "settings": st, "count": 0, "decisions": []}
    if not targets:
        base["note"] = f"{date} 没有已入库的真龙，先扫榜"
        return base

    providers = create_providers()
    tx = providers["tencent"]
    quotes = {}
    try:
        for q in tx.batch_get_quotes([str(t["code"]) for t in targets]):
            quotes[str(q.code)] = q
    except Exception as e:
        raise ApiError(f"拉取行情失败: {e}", 502)

    # 板块榜：让「板块走弱」能真正否决（不传的话该维度形同虚设）
    sectors = []
    try:
        sectors = providers["ths"].get_sector_ranking(asc=False)
    except Exception:
        pass

    decisions = decide_auction_batch(
        targets, quotes,
        capital=float(st.get("capital") or 300_000.0),
        max_pos_pct=float(st.get("max_pos_pct") or 20.0),
        sector_ok_by_code=_sector_ok_map(targets, sectors),
    )
    base["count"] = len(decisions)
    base["decisions"] = [d.as_dict() for d in decisions]
    base["sector_checked"] = bool(sectors)
    base["disclaimer"] = ("开盘买入属追高口径，实测 T+1 胜率低于等回调低吸，"
                          "仅作参考，务必自行控制仓位。")
    return base


def _sector_ok_map(targets: list, sectors: list) -> dict:
    """按每只票的所属板块算出「板块是否走弱」。复用 monitor 的判定口径。

    板块名匹配：候选票的 concepts 里任一命中板块榜名称（完全相等或互为子串），
    与 `IntradayBuyMonitor._sector_snapshot` 保持一致。
    """
    if not sectors:
        return {}
    import dataclasses

    from dragon_quant.monitor import MonitorConfig

    # 从声明里取默认阈值（MonitorConfig 的 trade_date 是必填，不能直接实例化）
    default_threshold = -0.5
    for f in dataclasses.fields(MonitorConfig):
        if f.name == "sector_min_pct" and f.default is not dataclasses.MISSING:
            default_threshold = float(f.default)
    threshold = default_threshold
    out: dict[str, bool] = {}
    for t in targets:
        code = str(t.get("code") or "")
        names = [str(c) for c in (t.get("concepts") or []) if c]
        pct = None
        for s in sectors:
            sname = getattr(s, "name", "") or ""
            if not sname:
                continue
            if any(n == sname or n in sname or sname in n for n in names):
                pct = float(getattr(s, "pct", 0) or 0)
                break
        # 匹配不到板块时不否决（避免误杀）
        out[code] = True if pct is None else pct >= threshold
    return out


# ════════════════════════════════════════════════════════════
# 分发
# ════════════════════════════════════════════════════════════

class Api:
    """把路由表 + 鉴权 + 错误封装绑到一个对象上，供 HTTP handler 调用。"""

    def __init__(self, token: Optional[str] = None, lan_url: str = ""):
        self.token = token or None
        self.lan_url = lan_url

    def check_token(self, supplied: Optional[str]) -> bool:
        if not self.token:
            return True
        return supplied == self.token

    def token_required_for(self, client_host: str) -> bool:
        """该客户端是否必须带令牌。

        回环地址（本机浏览器）免令牌，与 `ReviewHandler._is_loopback` 保持一致；
        局域网客户端仍需令牌。两边共用同一份 host 白名单常量。
        """
        if not self.token:
            return False
        return (client_host or "").strip() not in LOOPBACK_HOSTS

    def dispatch(self, method: str, path: str, query: dict,
                 body: dict) -> tuple[dict, int]:
        fn, params = _match(method, path)
        if fn is None:
            return {"error": "not found", "path": path}, 404
        try:
            out = fn(self, params, query, body)
        except ApiError as e:
            return {"error": str(e)}, e.status
        except Exception as e:  # 业务异常统一转 500，避免把栈打成 HTML
            return {"error": f"{type(e).__name__}: {e}"}, 500
        if isinstance(out, tuple):
            return out[0], out[1]
        return out, 200


def dumps(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
