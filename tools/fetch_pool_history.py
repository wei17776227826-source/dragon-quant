"""拉取「全市场涨停池」的历史日K，供评分有效性分析使用。

## 为什么需要它

分析 `leadership` 之类的因子需要**几十个交易日**的样本，而：
- 东财涨停池只保留最近约 15 个交易日 → 更长历史必须用**同花顺涨停池**（见 `--pool-only`）
- 个股历史日K 没有批量接口，只能逐只拉 → **会被限流**（实测约 300 次后整段 501）

所以这个脚本的设计目标是**可断点续跑 + 自动错峰**：随时中断都不丢进度，
被限流就冷却重试，可以挂着跑很久。

## 用法

```bash
# 只拉涨停池（1 请求 = 1 天，很快），不拉日K
python tools/fetch_pool_history.py --pool-only --days 60

# 拉日K（断点续跑；--loop 会在被限流时自动长时间冷却后继续，直到拉满）
python tools/fetch_pool_history.py --klines --loop

# 只看进度，不发任何请求
python tools/fetch_pool_history.py --status
```

产物（放在 `--out` 指定目录，默认 `<DQ_DATA_DIR>/pool_history`）：
- `pool_rows.json`   涨停池明细（date/code/name/concept/sector/board_count/first_seal/close…）
- `klines.json`      个股日K `{code: [{date,open,close,high,low,volume}]}`

> ⚠️ 拿 5 日涨幅**不要**逐只拉日K —— 用 `peers._fetch_fived()`（腾讯批量行情 `f[63]`，
> 每 60 只 1 请求，实测与日K复算一致到 0.01pp）。日K 只在需要**前向收益**时才必须。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/147.0 Safari/537.36")

ZT_URL = ("https://push2ex.eastmoney.com/getTopicZTPool?"
          "ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt"
          "&Pageindex=0&pagesize=300&sort=fbt:asc&date={date}")
# ⚠️ 东财涨停池只有最近约 15 个交易日，更长历史必须用同花顺
THS_URL = ("http://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool?"
           "page=1&limit=100&field=199112,10,9001,330323,330324"
           "&filter=HS,GEM2STAR&order_field=330324&order_type=0&date={date}")
# ⚠️ web.ifzq.gtimg.cn 的 fqkline/get 已返回 501，必须用无 web. 前缀的主机
KL_URL = ("https://ifzq.gtimg.cn/appstock/app/fqkline/get?"
          "param={pre}{code},day,{frm},{to},320,qfq")

# 熔断：连续失败这么多次就认为被限流，整体冷却
BREAK_AFTER = 12
COOLDOWN_S = 300


def http(url: str, referer: str, tries: int = 3, timeout: int = 30) -> bytes:
    last = None
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Referer": referer})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001 — 网络异常一律重试
            last = e
            time.sleep(1.2 * (k + 1))
    raise last  # type: ignore[misc]


# ────────────────────────────────────────────
# 涨停池
# ────────────────────────────────────────────

def _hhmmss(v) -> str:
    """同花顺 first_limit_up_time 是 Unix 秒；东财 fbt 是 hhmmss 整数。"""
    if v in (None, "", 0):
        return ""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return str(v)
    if n > 10 ** 8:
        return dt.datetime.fromtimestamp(n).strftime("%H%M%S")
    return str(n).zfill(6)


def _concept_of(rt) -> str:
    if isinstance(rt, str) and rt:
        try:
            rt = json.loads(rt)
        except Exception:  # noqa: BLE001 — 纯字符串是常态
            return rt
    if isinstance(rt, dict):
        return rt.get("concept", "") or rt.get("reason", "") or ""
    return ""


def fetch_pool_day(iso: str) -> list[dict]:
    """同花顺为主源（历史深），东财补行业/封单（仅近 15 日）。"""
    ymd = iso.replace("-", "")
    try:
        d = json.loads(http(THS_URL.format(date=ymd),
                            "http://data.10jqka.com.cn/limit_up/").decode("utf-8"))
        ths = ((d or {}).get("data") or {}).get("info") or []
    except Exception:  # noqa: BLE001
        ths = []
    em: dict[str, dict] = {}
    try:
        d = json.loads(http(ZT_URL.format(date=ymd),
                            "https://quote.eastmoney.com/").decode("utf-8"))
        for r in ((d or {}).get("data") or {}).get("pool") or []:
            em[r.get("c", "")] = r
    except Exception:  # noqa: BLE001 — 超出 15 日就会失败，属预期
        pass

    codes = {r.get("code", "") for r in ths} | set(em)
    codes.discard("")
    out = []
    for c in sorted(codes):
        t = next((x for x in ths if x.get("code") == c), None) or {}
        e = em.get(c) or {}
        bc = t.get("high_days_value")
        if not isinstance(bc, int) or bc < 1:
            bc = e.get("lbc", 1) or 1
        px = t.get("latest") or ((e.get("p") or 0) / 1000.0) or 0.0
        out.append({
            "date": iso, "code": c, "name": t.get("name") or e.get("n", ""),
            "sector": e.get("hybk", ""), "concept": _concept_of(t.get("reason_type")),
            "pct": t.get("change_rate") if t else e.get("zdp"),
            "board_count": bc, "first_seal": _hhmmss(
                t.get("first_limit_up_time") if t else e.get("fbt")),
            "last_seal": _hhmmss(t.get("last_limit_up_time") if t else e.get("lbt")),
            "turnover": e.get("hs"), "seal_fund": e.get("fund"),
            "broken_times": e.get("zbc", 0), "close": float(px),
        })
    return out


def cmd_pool(args, out_dir: str) -> list[dict]:
    path = os.path.join(out_dir, "pool_rows.json")
    if args.reuse and os.path.exists(path):
        rows = json.load(open(path, encoding="utf-8"))
        got = sorted({r["date"] for r in rows})
        print(f"复用已有涨停池 {len(rows)} 行 / {len(got)} 天"
              f"（{got[0]} ~ {got[-1]}）")
        return rows

    end = dt.date.fromisoformat(args.end) if args.end else dt.date(2026, 9, 17)
    days, d = [], end
    while len(days) < args.days:
        if d.weekday() < 5:
            days.append(d)
        d -= dt.timedelta(days=1)
    days.reverse()
    print(f"拉取涨停池：{len(days)} 个工作日（目标 {args.days} 个有效交易日）")

    rows, got = [], []
    for i, day in enumerate(days, 1):
        iso = day.isoformat()
        try:
            day_rows = fetch_pool_day(iso)
        except Exception as e:  # noqa: BLE001
            print(f"  [{i}] {iso} 失败 {type(e).__name__}")
            continue
        if not day_rows:
            continue
        got.append(iso)
        rows += day_rows
        if i % 5 == 0:
            json.dump(rows, open(path, "w", encoding="utf-8"), ensure_ascii=False)
            print(f"  [{i}/{len(days)}] {iso} {len(day_rows):3d} 只 "
                  f"→ {len(rows)} 行 / {len(got)} 天")
        if len(got) >= args.days:
            break
        time.sleep(args.sleep)
    json.dump(rows, open(path, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"涨停池完成：{len(got)} 天 / {len(rows)} 行"
          + (f"（{got[0]} ~ {got[-1]}）" if got else ""))
    return rows


# ────────────────────────────────────────────
# 日K
# ────────────────────────────────────────────

def fetch_kl(code: str, frm: str, to: str) -> list[dict]:
    pre = "sh" if code[0] in "69" else "sz"
    d = json.loads(http(KL_URL.format(pre=pre, code=code, frm=frm, to=to),
                        "https://gu.qq.com/").decode("utf-8"))
    node = (d.get("data") or {}).get(f"{pre}{code}") or {}
    out = []
    for row in (node.get("qfqday") or node.get("day") or []):
        try:
            out.append({"date": row[0], "open": float(row[1]),
                        "close": float(row[2]), "high": float(row[3]),
                        "low": float(row[4]), "volume": float(row[5])})
        except (IndexError, ValueError):
            continue
    return out


def cmd_klines(args, out_dir: str, rows: list[dict]) -> dict:
    path = os.path.join(out_dir, "klines.json")
    have: dict[str, list] = {}
    if os.path.exists(path):
        have = json.load(open(path, encoding="utf-8"))
    codes = sorted({r["code"] for r in rows if r["code"]})
    dates = sorted({r["date"] for r in rows})
    frm, to = dates[0], dates[-1]

    rounds = 0
    while True:
        todo = [c for c in codes if not have.get(c)]
        print(f"\n待拉 {len(todo)}/{len(codes)} 只（已有 {len(have)}）")
        if not todo:
            break
        consec = 0
        for i, code in enumerate(todo, 1):
            try:
                bars = fetch_kl(code, frm, to)
                if bars:
                    have[code] = bars
                    consec = 0
                else:
                    consec += 1
            except Exception:  # noqa: BLE001
                consec += 1
            if consec >= BREAK_AFTER:
                print(f"  🧊 连续 {consec} 次失败 → 判定限流，冷却 "
                      f"{COOLDOWN_S}s（已得 {len(have)} 只）")
                json.dump(have, open(path, "w", encoding="utf-8"),
                          ensure_ascii=False)
                time.sleep(COOLDOWN_S)
                consec = 0
                if not args.loop:
                    break
            if i % 50 == 0:
                print(f"  [{i}/{len(todo)}] 已得 {len(have)} 只")
                json.dump(have, open(path, "w", encoding="utf-8"),
                          ensure_ascii=False)
            time.sleep(args.sleep)
        json.dump(have, open(path, "w", encoding="utf-8"), ensure_ascii=False)
        rounds += 1
        if not args.loop or rounds >= args.max_rounds:
            break
        if any(not have.get(c) for c in codes):
            print(f"  本轮未拉满，{COOLDOWN_S}s 后进入第 {rounds+1} 轮"
                  f"（--loop）")
            time.sleep(COOLDOWN_S)

    left = [c for c in codes if not have.get(c)]
    print(f"\n日K：{len(have)}/{len(codes)} 只，仍缺 {len(left)}")
    if left:
        print(f"  缺样例: {left[:12]}")
    return have


def main() -> int:
    ap = argparse.ArgumentParser(description="拉取涨停池历史 + 个股日K（断点续跑）")
    ap.add_argument("--days", type=int, default=60, help="目标交易日数（默认 60）")
    ap.add_argument("--end", default="", help="结束日 YYYY-MM-DD（默认 2026-09-17）")
    ap.add_argument("--out", default="", help="输出目录（默认 <DQ_DATA_DIR>/pool_history）")
    ap.add_argument("--pool-only", action="store_true", help="只拉涨停池")
    ap.add_argument("--klines", action="store_true", help="拉日K（需已有涨停池）")
    ap.add_argument("--reuse", action="store_true", help="复用已有涨停池，不重拉")
    ap.add_argument("--loop", action="store_true",
                    help="被限流时自动长时间冷却后继续，直到拉满")
    ap.add_argument("--max-rounds", type=int, default=8, help="--loop 的最大轮数")
    ap.add_argument("--sleep", type=float, default=0.22, help="每请求间隔秒")
    ap.add_argument("--status", action="store_true", help="只看进度，不发请求")
    args = ap.parse_args()

    if args.out:
        out_dir = args.out
    else:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from dragon_quant.storage import paths
        base = paths.data_dir() if callable(getattr(paths, "data_dir", None)) else None
        out_dir = os.path.join(str(base or "."), "pool_history")
    os.makedirs(out_dir, exist_ok=True)

    pool_path = os.path.join(out_dir, "pool_rows.json")
    kl_path = os.path.join(out_dir, "klines.json")
    if args.status:
        if os.path.exists(pool_path):
            rows = json.load(open(pool_path, encoding="utf-8"))
            ds = sorted({r["date"] for r in rows})
            print(f"涨停池: {len(rows)} 行 / {len(ds)} 天（{ds[0]} ~ {ds[-1]}）")
            codes = {r["code"] for r in rows}
        else:
            print("涨停池: 尚未拉取")
            codes = set()
        if os.path.exists(kl_path):
            have = json.load(open(kl_path, encoding="utf-8"))
            miss = len(codes - set(have))
            print(f"日K:   {len(have)}/{len(codes)} 只，缺 {miss}")
        else:
            print("日K:   尚未拉取")
        print(f"目录: {out_dir}")
        return 0

    rows: list[dict] = []
    if os.path.exists(pool_path):
        rows = json.load(open(pool_path, encoding="utf-8"))
    if not args.klines:
        rows = cmd_pool(args, out_dir)
    elif not rows:
        print("缺少涨停池，请先跑 --pool-only")
        return 1

    if args.klines and rows:
        cmd_klines(args, out_dir, rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
