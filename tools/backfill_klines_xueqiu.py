"""用雪球补齐 pool_history 里缺失的日K（雪球当前可用，腾讯被 501 限流）。

输出与 tools/fetch_pool_history.py 的 klines.json 同构，
并把实际使用的源记进 klines_meta.json（比分两位数来源混用不留痕要好）。
"""
import json
import os
import sys
import time

sys.path.insert(0, r"C:\Client\dragon-quant\dragon-quant")

from dragon_quant.providers.xueqiu import XueqiuProvider

OUT = r"C:\Client\dragon-quant\data\pool_history"
KL = os.path.join(OUT, "klines.json")
META = os.path.join(OUT, "klines_meta.json")

pool = json.load(open(os.path.join(OUT, "pool_rows.json"), encoding="utf-8"))
codes = sorted({r["code"] for r in pool if r["code"]})
have = json.load(open(KL, encoding="utf-8")) if os.path.exists(KL) else {}
meta = json.load(open(META, encoding="utf-8")) if os.path.exists(META) else {}

todo = [c for c in codes if not have.get(c)]
print(f"共 {len(codes)} 只，已有 {len(have)}，待补 {len(todo)}", flush=True)
if not todo:
    print("无需补拉")
    raise SystemExit(0)

xq = XueqiuProvider()
ok = fail = 0
failed = []
t0 = time.time()
for i, code in enumerate(todo, 1):
    try:
        bars = xq.get_kline(code, days=100)
        rows = []
        for b in bars:
            ts = b.timestamp / 1000 if b.timestamp > 10 ** 11 else b.timestamp
            rows.append({
                "date": time.strftime("%Y-%m-%d", time.localtime(ts)),
                "open": float(b.open), "close": float(b.close),
                "high": float(b.high), "low": float(b.low),
                "volume": float(b.volume),
            })
        if rows:
            have[code] = rows
            meta[code] = "xueqiu"
            ok += 1
        else:
            fail += 1
            failed.append(code)
    except Exception as e:  # noqa: BLE001
        fail += 1
        failed.append(code)
        if len(failed) <= 10:
            print(f"  ⚠️ {code} {type(e).__name__}: {e}", flush=True)
    if i % 100 == 0:
        json.dump(have, open(KL, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(meta, open(META, "w", encoding="utf-8"), ensure_ascii=False)
        el = time.time() - t0
        print(f"  [{i}/{len(todo)}] 成功 {ok} 失败 {fail}  "
              f"({i/el:.1f} 只/秒, 已 {el/60:.1f} 分钟)", flush=True)
    time.sleep(0.35)

json.dump(have, open(KL, "w", encoding="utf-8"), ensure_ascii=False)
json.dump(meta, open(META, "w", encoding="utf-8"), ensure_ascii=False)
el = time.time() - t0
print(f"\n完成：成功 {ok} 失败 {fail}，耗时 {el/60:.1f} 分钟")
print(f"日K 覆盖 {len(have)}/{len(codes)} 只")
if failed:
    print(f"失败样例: {failed[:15]}")
