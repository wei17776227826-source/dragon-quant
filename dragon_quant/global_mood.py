"""外围市场情绪 —— 把美股/亚太/恒生指数合成「暖 → 冰」的温度，供各页签叠加判断。

## 为什么

A 股短线情绪与外围高度联动：
- **隔夜美股**（尤其纳指）决定次日科技/成长的开盘情绪；
- **亚太同时段**（日经、韩国 KOSPI）是 A 股盘中情绪的同步指标 —— 它们比 A 股早收盘，
  盘中就是"外围现在怎么样"的实时参照；
- **恒生** 是"中国资产在外盘的定价"，对 A 股权重股/中概情绪有直接指引。

## 口径（全部可核对）

| 指数 | 代码 | 源 | 权重 | 说明 |
|---|---|---|---|---|
| 纳斯达克 | `usIXIC` | 腾讯 `qt.gtimg.cn` | 30% | 科技/成长情绪主锚 |
| 道琼斯 | `usDJI` | 腾讯 | 15% | 传统权重 |
| 标普500 | `usINX` | 腾讯 | 15% | 大盘广度 |
| 日经225 | `b_NKY` | 新浪 `hq.sinajs.cn` | 15% | 亚太同时段 |
| 韩国KOSPI | `b_KOSPI` | 新浪 | 10% | 亚太同时段（半导体权重高） |
| 恒生指数 | `hkHSI` | 腾讯 | 15% | 中国资产外盘定价 |

温度 = 按权重加权平均涨跌幅（缺失的指数**剔除并按剩余权重归一化**，绝不补 0）：

| 加权涨跌 | 档位 |
|---|---|
| ≥ +1.0% | 热 |
| +0.3% ~ +1.0% | 偏暖 |
| −0.3% ~ +0.3% | 中性 |
| −1.0% ~ −0.3% | 偏冷 |
| < −1.0% | 冰 |

另外给一个 `consensus`（上涨家数 / 有效指数数），用来看"是全体同向还是分裂"。

> ⚠️ 美股那条是**隔夜收盘**（北京时间早上结束的上一交易日），字段自带时间戳，展示时必须标明，
> 不要让人误以为那是"现在"。亚太是**当日**数据。
"""

from __future__ import annotations

import threading
import time
import urllib.request
from typing import Optional

TTL_SECONDS = 120
SINA_REFERER = "https://finance.sina.com.cn/"
TENCENT_REFERER = "https://gu.qq.com/"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36")

# key / 展示名 / 区域 / 权重 / 数据源
INDICES: tuple[dict, ...] = (
    {"key": "usIXIC", "name": "纳斯达克", "region": "US", "weight": 0.30, "source": "tencent"},
    {"key": "usDJI", "name": "道琼斯", "region": "US", "weight": 0.15, "source": "tencent"},
    {"key": "usINX", "name": "标普500", "region": "US", "weight": 0.15, "source": "tencent"},
    {"key": "b_NKY", "name": "日经225", "region": "APAC", "weight": 0.15, "source": "sina"},
    {"key": "b_KOSPI", "name": "韩国KOSPI", "region": "APAC", "weight": 0.10, "source": "sina"},
    {"key": "hkHSI", "name": "恒生指数", "region": "CN", "weight": 0.15, "source": "tencent"},
)

BANDS: tuple[tuple[float, str, str], ...] = (
    (1.0, "hot", "热"),
    (0.3, "warm", "偏暖"),
    (-0.3, "neutral", "中性"),
    (-1.0, "cool", "偏冷"),
)

SOURCE_TENCENT = {"name": "腾讯·外盘行情", "url": "https://gu.qq.com/"}
SOURCE_SINA = {"name": "新浪·国际指数", "url": "https://finance.sina.com.cn/stock/global/"}

_cache: dict = {"ts": 0.0, "data": None}
_lock = threading.Lock()


# ════════════════════════════════════════════════════════════
# 一、纯函数
# ════════════════════════════════════════════════════════════

def band_of(weighted_pct: Optional[float]) -> dict:
    """加权涨跌幅 → 温度档。"""
    if weighted_pct is None:
        return {"band": "unknown", "label": "未知", "note": "外围数据取不到"}
    for threshold, key, label in BANDS:
        if weighted_pct >= threshold:
            return {"band": key, "label": label,
                    "note": f"外围加权 {weighted_pct:+.2f}%"}
    return {"band": "ice", "label": "冰",
            "note": f"外围加权 {weighted_pct:+.2f}%，风险偏好收缩"}


def composite(rows: list[dict]) -> dict:
    """按可用指数重算加权涨跌幅（缺失项剔除并归一化权重，不补 0）。"""
    usable = [r for r in rows if isinstance(r.get("pct"), (int, float))]
    if not usable:
        return {"weighted_pct": None, "coverage": 0.0,
                "up_count": 0, "total": 0}
    total_w = sum(r["weight"] for r in usable)
    weighted = sum(r["pct"] * r["weight"] for r in usable) / total_w if total_w else None
    return {
        "weighted_pct": round(weighted, 3) if weighted is not None else None,
        "coverage": round(total_w, 3),
        "up_count": sum(1 for r in usable if r["pct"] > 0),
        "total": len(usable),
    }


def parse_tencent_line(line: str) -> Optional[dict]:
    """腾讯 `v_usIXIC="1~名称~代码~现价~...~时间(30)~涨跌(31)~涨幅(32)"` 单行解析。"""
    if "=" not in line:
        return None
    key, _, val = line.partition("=")
    key = key.strip().removeprefix("v_")
    parts = val.strip().strip('";').split("~")
    if len(parts) < 33:
        return None
    try:
        return {
            "key": key,
            "name": parts[1],
            "price": float(parts[3]),
            "pct": float(parts[32]),
            "chg": float(parts[31]),
            "data_time": parts[30],
        }
    except (ValueError, IndexError):
        return None


def parse_sina_line(line: str) -> Optional[dict]:
    """新浪 `var hq_str_b_NKY="名称,现价,涨跌,涨幅,?,时间,日期,..."`。"""
    if "=" not in line:
        return None
    key, _, val = line.partition("=")
    key = key.replace("var hq_str_", "").strip()
    payload = val.strip().strip('";')
    parts = payload.split(",")
    if len(parts) < 4:
        return None
    try:
        pct = float(parts[3])
        price = float(parts[1])
        chg = float(parts[2])
    except ValueError:
        return None
    stamp = " ".join(x for x in (parts[6] if len(parts) > 6 else "",
                                 parts[5] if len(parts) > 5 else "") if x).strip()
    return {"key": key, "name": parts[0], "price": price, "pct": pct,
            "chg": chg, "data_time": stamp or (parts[7] if len(parts) > 7 else "")}


def merge(rows_meta: list[dict], parsed: dict) -> list[dict]:
    """把解析结果填进元数据（权重/区域），保持固定顺序。"""
    out = []
    for meta in rows_meta:
        item = parsed.get(meta["key"]) or {}
        out.append({**meta,
                    "price": item.get("price"),
                    "pct": item.get("pct"),
                    "chg": item.get("chg"),
                    "data_time": item.get("data_time") or "",
                    "ok": item.get("pct") is not None})
    return out


# ════════════════════════════════════════════════════════════
# 二、取数
# ════════════════════════════════════════════════════════════

def _get(url: str, referer: str, encoding: str = "gbk", timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": referer})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return raw.decode(encoding, "replace")


def fetch_tencent(keys: list[str]) -> dict:
    body = _get("https://qt.gtimg.cn/q=" + ",".join(keys), TENCENT_REFERER)
    out = {}
    for line in body.split(";"):
        parsed = parse_tencent_line(line)
        if parsed:
            out[parsed["key"]] = parsed
    return out


def fetch_sina(keys: list[str]) -> dict:
    body = _get("https://hq.sinajs.cn/list=" + ",".join(keys), SINA_REFERER)
    out = {}
    for line in body.splitlines():
        parsed = parse_sina_line(line)
        if parsed:
            out[parsed["key"]] = parsed
    return out


def collect(force: bool = False) -> dict:
    """拉一轮外围情绪（120 秒缓存，2 个请求）。"""
    stamp = time.time()
    with _lock:
        if not force and _cache["data"] and stamp - _cache["ts"] < TTL_SECONDS:
            data = dict(_cache["data"])
            data["cached"] = True
            return data

    errors = []
    parsed: dict = {}
    try:
        parsed.update(fetch_tencent([m["key"] for m in INDICES if m["source"] == "tencent"]))
    except Exception as exc:                        # noqa: BLE001
        errors.append(f"腾讯: {type(exc).__name__}")
    try:
        parsed.update(fetch_sina([m["key"] for m in INDICES if m["source"] == "sina"]))
    except Exception as exc:                        # noqa: BLE001
        errors.append(f"新浪: {type(exc).__name__}")

    rows = merge(list(INDICES), parsed)
    agg = composite(rows)
    band = band_of(agg["weighted_pct"])
    us_ok = [r for r in rows if r["region"] == "US" and r["ok"]]
    apac_ok = [r for r in rows if r["region"] in ("APAC", "CN") and r["ok"]]

    result = {
        "ok": bool([r for r in rows if r["ok"]]),
        "error": "；".join(errors) if errors and not [r for r in rows if r["ok"]] else None,
        "warnings": errors or None,
        "band": band["band"],
        "label": band["label"],
        "note": band["note"],
        "weighted_pct": agg["weighted_pct"],
        "coverage": agg["coverage"],
        "consensus": (round(agg["up_count"] / agg["total"], 2) if agg["total"] else None),
        "up_count": agg["up_count"],
        "total": agg["total"],
        "rows": rows,
        "us_avg_pct": (round(sum(r["pct"] for r in us_ok) / len(us_ok), 2) if us_ok else None),
        "apac_avg_pct": (round(sum(r["pct"] for r in apac_ok) / len(apac_ok), 2) if apac_ok else None),
        "as_of": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp)),
        "cached": False,
        "sources": {"tencent": SOURCE_TENCENT, "sina": SOURCE_SINA},
        "advice": _advice(band["band"]),
    }
    with _lock:
        _cache["ts"] = stamp
        _cache["data"] = result
    return result


def _advice(band: str) -> str:
    """给各页签叠加的仓位提示（只提示，不改硬逻辑）。"""
    return {
        "hot": "外围热：情绪顺风，但连板/追高更要小心一致性过热",
        "warm": "外围偏暖：可按计划做，仓位正常",
        "neutral": "外围绕平：按个股位置做，不满仓",
        "cool": "外围偏冷：仓位减半，只做最核心的位置",
        "ice": "外围冰：优先防守，不追高；持仓按纪律止盈止损",
        "unknown": "外围数据缺失：按 A 股自身温度判断",
    }.get(band, "")


def reset_cache() -> None:
    with _lock:
        _cache["ts"] = 0.0
        _cache["data"] = None


if __name__ == "__main__":                       # 手动体检
    import json
    import sys
    out = collect(force="--force" in sys.argv)
    print(json.dumps({k: v for k, v in out.items() if k != "rows"},
                     ensure_ascii=False, indent=2))
    for r in out["rows"]:
        print(f"  {r['name']:<10} {r['region']:<5} pct={r['pct']} 权重{r['weight']} "
              f"时间={r['data_time']}")
