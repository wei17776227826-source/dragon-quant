"""34 条 /api 路由的契约体检（对 127.0.0.1:8799 真实后端，只读 + 可回滚的写）。

目的：把前端用到的每个端点都真打一遍，记录**实际**响应形状，
并和任务书里的契约逐条比对，把差异打印出来（差异不会被静默绕过）。

写操作只有三类，且都会复原：
  * 黑名单 add → delete
  * 存储 clear cache（cache 是可再生数据）
  * Cookie 自动获取作业（POST 后不等待）
其余全部只读。

用法: python probe_api_contract.py
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover
    pass

BASE = "http://127.0.0.1:8799"
TOKEN = "testtok123"

RESULTS: list[tuple[str, str, str]] = []   # (route, status, 摘要)
MISMATCH: list[str] = []


def call(path: str, method: str = "GET", body: dict | None = None, timeout: int = 90):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + path,
        data=data,
        method=method,
        headers={"X-DQ-Token": TOKEN, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw[:200]}


def rec(route: str, status: int, note: str) -> None:
    RESULTS.append((route, str(status), note))
    print(f"  {status:>3}  {route}\n       {note}")


def keys(d: dict, n: int = 12) -> str:
    return "{" + ", ".join(list(d)[:n]) + "}"


def shape(v) -> str:
    if isinstance(v, dict):
        return f"dict{keys(v)}"
    if isinstance(v, list):
        first = v[0] if v else None
        if isinstance(first, dict):
            return f"list[{len(v)}] of dict{keys(first, 8)}"
        return f"list[{len(v)}] of {type(first).__name__}"
    return f"{type(v).__name__}={v!r}"[:120]


def diff(msg: str) -> None:
    MISMATCH.append(msg)
    print(f"       !! 契约差异: {msg}")


def main() -> int:  # noqa: C901
    print("\n== A. 数据查询 ==")

    st, b = call("/api/sectors?asc=0&limit=3")
    rec("GET /api/sectors?asc=0&limit=3", st, shape(b.get("sectors")))
    names_desc = [s["name"] for s in b.get("sectors", [])]
    st2, b2 = call("/api/sectors?asc=1&limit=3")
    names_asc = [s["name"] for s in b2.get("sectors", [])]
    rec("GET /api/sectors?asc=1&limit=3", st2, shape(b2.get("sectors")))
    if names_desc == names_asc:
        diff(
            "`asc` 查询参数被后端忽略（web_ui/api.py:api_sectors 读的是 `order=asc|desc`）；"
            "asc=0 与 asc=1 返回同一份涨幅榜。前端两个参数都发以兼容。"
        )
    st3, b3 = call("/api/sectors?order=asc&limit=3")
    rec("GET /api/sectors?order=asc&limit=3", st3, str([s["name"] for s in b3.get("sectors", [])]))

    st, b = call("/api/sectors/881101/components?all=1")
    rec("GET /api/sectors/881101/components?all=1", st, f"count={b.get('count')} {shape(b.get('components'))}")

    st, b = call("/api/kline/600519?days=20&source=xueqiu")
    rec("GET /api/kline/600519?days=20&source=xueqiu", st, f"count={b.get('count')} {shape(b.get('bars'))}")
    bar = (b.get("bars") or [{}])[-1]
    if bar:
        print(f"       最后一根: time={bar.get('time')} close={bar.get('close')} pct={bar.get('pct')}")

    st, b = call("/api/minute/600519?source=xueqiu")
    rec("GET /api/minute/600519?source=xueqiu", st, f"count={b.get('count')} {shape(b.get('bars'))}")

    st, b = call("/api/quote/600519?source=tencent")
    rec("GET /api/quote/600519?source=tencent", st, shape(b.get("quote")))

    st, b = call("/api/quotes?codes=600519,000001&source=tencent")
    rec("GET /api/quotes?codes=600519,000001&source=tencent", st, f"count={b.get('count')} {shape(b.get('quotes'))}")

    st, b = call("/api/quotes?codes=" + ",".join(f"60{i:04d}" for i in range(201)))
    rec("GET /api/quotes (201 个代码，应 400)", st, str(b))

    print("\n== B. 盘中监测 ==")

    st, b = call("/api/monitor/config")
    rec("GET /api/monitor/config", st, shape(b.get("defaults")))
    spec_defaults = {
        "interval_seconds": 300, "auction_interval_seconds": 5, "market_temp_min": 35.0,
        "market_temp_max": 85.0, "sector_min_pct": -0.5, "max_buy_pct": 7.0,
        "min_volume_ratio": 1.0, "auction_min_pct": 0.5, "auction_max_pct": 5.0,
        "rearm_seconds": 600,
    }
    got = b.get("defaults", {})
    if got != spec_defaults:
        diff(f"monitor/config defaults 与任务书不一致: {got}")

    st, b = call("/api/monitor/status")
    rec("GET /api/monitor/status", st, f"running={b.get('running')} tick={shape(b.get('tick'))}")
    tick = b.get("tick") or {}
    for k in ("ts", "phase", "phase_label", "next_poll_seconds", "market", "rows", "signals", "errors"):
        if k not in tick:
            diff(f"monitor status.tick 缺字段 {k}")
    st, b = call("/api/monitor/start", "POST", {"trade_date": "bogus"})
    rec("POST /api/monitor/start 坏日期（应 400）", st, str(b))
    if st != 400 or "trade_date" not in str(b.get("error", "")):
        diff(f"monitor/start 坏日期没返回 400 + 中文说明: {st} {b}")
    st, b = call("/api/monitor/start", "POST",
                 {"trade_date": "20260917", "market_temp_min": 90, "market_temp_max": 10})
    rec("POST /api/monitor/start 温度上下限反转（应 400）", st, str(b))
    st, b = call("/api/monitor/start", "POST", {"trade_date": "20260917", "interval_seconds": 300})
    rec("POST /api/monitor/start 20260917", st, f"running={b.get('running')} trade_date={b.get('trade_date')}")
    st, b = call("/api/monitor/start", "POST", {"trade_date": "20260917"})
    rec("POST /api/monitor/start 重复启动（应 400）", st, str(b))
    if st != 400 or "已在运行" not in str(b.get("error", "")):
        diff(f"monitor/start 重复启动没返回 400「监测已在运行，请先停止」: {st} {b}")
    st, b = call("/api/monitor/stop", "POST")
    rec("POST /api/monitor/stop", st, f"running={b.get('running')}")

    st, b = call("/api/monitor/signals?date=20260917")
    rec("GET /api/monitor/signals?date=20260917", st, f"date={b.get('date')} count={b.get('count')} {shape(b.get('signals'))}")
    st, b = call("/api/monitor/signals?date=2026-09-17")
    rec("GET /api/monitor/signals?date=2026-09-17", st, f"count={b.get('count')} path={b.get('path')}")

    print("\n== C. 量价分析 ==")
    st, b = call("/api/vpa/600519?source=xueqiu&days=60")
    rec("GET /api/vpa/600519?source=xueqiu&days=60", st,
        f"health={b.get('health_score')} signal={b.get('signal')} factors={len(b.get('factors') or [])} fallback={b.get('fallback')}")
    f0 = (b.get("factors") or [{}])[0]
    if f0 and not {"name", "title", "signal", "score", "note", "evidence", "details"} <= set(f0):
        diff(f"vpa factor 字段与契约不一致: {sorted(f0)}")

    print("\n== D. 日志 ==")
    st, b = call("/api/logs/tail?lines=5&source=v2")
    rec("GET /api/logs/tail?lines=5&source=v2", st, shape(b.get("logs")))
    logs = b.get("logs") or []
    if logs and not isinstance(logs[0], dict):
        diff(f"logs/tail 返回的不是对象数组: {type(logs[0])}")
    elif logs:
        print(f"       首条字段: {sorted(logs[0])}")

    st, b = call("/api/logs/query?date=20260917&category=phase&level=error&code=600519&tail=200&source=v2")
    rec("GET /api/logs/query（全条件）", st, f"count={b.get('count')} {shape(b.get('logs'))}")
    st, b = call("/api/logs/query?tail=5&source=v2")
    rec("GET /api/logs/query?tail=5", st, f"count={b.get('count')}")
    st, b = call("/api/logs/summary?date=20260917&source=v2")
    rec("GET /api/logs/summary?date=20260917", st, shape(b.get("summary")))
    st, b = call("/api/logs/list?source=v2")
    rec("GET /api/logs/list?source=v2", st, shape(b.get("folders")))
    st, b = call("/api/logs/clear", "POST", {"days": 0, "source": "v2"})
    rec("POST /api/logs/clear days=0（空库，无副作用）", st, str(b.get("result")))

    print("\n== E. 存储 ==")
    st, b = call("/api/storage/status")
    s = b.get("status", {})
    rec("GET /api/storage/status", st, shape(s))
    for d in ("cookies", "cache", "logs", "results", "shared"):
        if d not in s:
            diff(f"storage/status 缺目录 {d}")
        elif not {"path", "exists", "files", "bytes", "size"} <= set(s[d]):
            diff(f"storage/status.{d} 字段与契约不一致: {sorted(s[d])}")
    st, b = call("/api/storage/size")
    z = b.get("size", {})
    rec("GET /api/storage/size", st, shape(z))
    if "total" in z and isinstance(z["total"], str) and "total_bytes" in z:
        diff(
            "storage/size 的 `total` 是人类可读字符串（如 \"3.0K\"），字节数在 `total_bytes`；"
            "任务书写的是 {\"total\": 数字, \"by_dir\": {...}}，字段语义有出入。"
        )
    st, b = call("/api/storage/clear", "POST", {"target": "cache"})
    rec("POST /api/storage/clear target=cache", st, json.dumps(b.get("cleared"), ensure_ascii=False)[:160])
    st, b = call("/api/storage/clear", "POST", {"target": "bogus"})
    rec("POST /api/storage/clear 非法 target（应 400）", st, str(b))

    print("\n== F. 黑名单（含中文名，测完复原）==")
    st, b = call("/api/blacklist")
    rec("GET /api/blacklist", st, f"names={b.get('names')}（测前）")
    before = list(b.get("names") or [])
    st, b = call("/api/blacklist", "POST", {"name": "次新股"})
    rec("POST /api/blacklist {name: 次新股}", st, f"ok={b.get('ok')} names={b.get('names')}")
    st, b = call("/api/blacklist", "POST", {"name": ""})
    rec("POST /api/blacklist 空名（应 400）", st, str(b))
    enc = urllib.parse.quote("次新股")
    st, b = call(f"/api/blacklist/{enc}", "DELETE")
    rec(f"DELETE /api/blacklist/{enc}", st, f"ok={b.get('ok')} names={b.get('names')}")
    st, b = call("/api/blacklist/" + urllib.parse.quote("不存在的板块"), "DELETE")
    rec("DELETE /api/blacklist/不存在的板块", st, str(b)[:120])
    st, b = call("/api/blacklist")
    if list(b.get("names") or []) != before:
        diff(f"黑名单未复原！before={before} after={b.get('names')}")
    rec("GET /api/blacklist（复原校验）", st, f"names={b.get('names')}")

    print("\n== G. Cookie ==")
    st, b = call("/api/cookie/status")
    rec("GET /api/cookie/status", st, json.dumps(b.get("cookies"), ensure_ascii=False))
    st, b = call("/api/cookie/set", "POST", {"source": "xq", "cookie": ""})
    rec("POST /api/cookie/set 空串（应 400）", st, str(b))
    if st != 400 or b.get("error") != "需要 cookie 字符串":
        diff(f"cookie/set 空串错误文案与契约不一致: {st} {b}")
    st, b = call("/api/cookie/fetch", "POST", {"source": "bogus"})
    rec("POST /api/cookie/fetch 非法 source（应 400）", st, str(b))

    print("\n== H. 其它（前端也在用的）==")
    st, b = call("/api/health")
    rec("GET /api/health", st, shape(b))
    st, b = call("/api/config")
    rec("GET /api/config", st, shape(b))
    st, b = call("/api/jobs")
    rec("GET /api/jobs", st, f"{len(b.get('jobs', []))} 个作业")
    st, b = call("/api/review/summary?source=v2")
    rec("GET /api/review/summary?source=v2", st, shape(b.get("summary")))
    st, b = call("/api/dragons?source=v2&sort_by=composite_score&sort_dir=desc")
    rows = b.get("data") if isinstance(b, dict) else b
    rec("GET /api/dragons?source=v2", st, shape(rows))

    print("\n" + "=" * 78)
    print(f"共体检 {len(RESULTS)} 条调用")
    print(f"契约差异 {len(MISMATCH)} 条:")
    for m in MISMATCH:
        print(f"  - {m}")
    return 0 if not MISMATCH else 2


if __name__ == "__main__":
    sys.exit(main())
