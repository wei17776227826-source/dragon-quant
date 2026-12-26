"""市场指标聚合 —— 供 H5「扫榜 · 市场指标」页签。

## 为什么独立成模块

扫榜页原本只回答"哪些票是真龙"，但判断**今天该不该做**需要另一套东西：
指数的量价、涨停家数代表的情绪、波动率（VIX）。这些是**大盘级**数据，
和候选股评分无关，所以不塞进 `scorers/`，单独一个轻量模块：

    collect() → {indices, limit_up, vix, breadth, as_of, fetched_at, cached}

## 数据源（都是公开接口，UI 上会显示来源链接与拉取时间）

| 卡片 | 来源 | 说明 |
|---|---|---|
| 指数/成交额 | 腾讯 `qt.gtimg.cn/q=sh000001,sz399001,sz399006` | 零认证；带行情时间戳，非交易日自动显示最近交易日 |
| 涨停情绪 | 东财 `push2ex.eastmoney.com/getTopicZTPool` | 复用 `peers._fetch_zt_pool`（扫榜本来就在用） |
| VIX | 新浪 `hq.sinajs.cn/list=znb_VIX` | 需 `Referer: finance.sina.com.cn`；带日期 |

> ⚠️ **涨跌家数（AD Ratio）v1 不做，理由已实测**：东财板块的 `f104/f105/f106` 是
> **板块内**涨跌家数，而行业板块有 496 个、概念 554 个且**互相重叠**，求和只能得到 1380 个
> 股票人次（A 股约 5400 只）——口径错误；指数接口的这些字段实测返回 `"-"`；
> 全市场逐股要 54 页请求（必被 WAF 限流）。**宁可少一个指标，也不报假数。**

## 铁律

- **每个卡片独立 try/except**：东财被限流不能让整页报错。
- **60 秒进程缓存**（`TTL_SECONDS`）：指标是"看盘参考"，没必要每次点击都打接口。
- 纯函数（`parse_*` / `ad_ratio` / `trin`）不发请求，便于单测。
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.request
from typing import Optional

TTL_SECONDS = 60          # 进程缓存时间
HTTP_TIMEOUT = 12
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36")

INDEX_CODES: tuple[tuple[str, str], ...] = (
    ("sh000001", "上证指数"),
    ("sz399001", "深证成指"),
    ("sz399006", "创业板指"),
)

SOURCE_TENCENT = {
    "name": "腾讯财经",
    "url": "https://qt.gtimg.cn/q=sh000001,sz399001,sz399006",
}
SOURCE_LIMIT = {
    "name": "东方财富·涨停池",
    "url": "https://quote.eastmoney.com/ztb/detail#type=ztgc",
}
SOURCE_VIX = {
    "name": "新浪财经",
    "url": "https://finance.sina.com.cn/futuremarket/gjzs.shtml",
}

_cache: dict = {"ts": 0.0, "data": None}
_cache_lock = threading.Lock()


# ════════════════════════════════════════════════════════════
# 一、HTTP（小工具，失败抛异常交给上层隔离）
# ════════════════════════════════════════════════════════════

def _http_get(url: str, referer: Optional[str] = None,
              encoding: str = "utf-8") -> str:
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        raw = resp.read()
    try:
        return raw.decode(encoding)
    except UnicodeDecodeError:
        return raw.decode(encoding, "replace")


# ════════════════════════════════════════════════════════════
# 二、纯解析/计算（可单测，不发请求）
# ════════════════════════════════════════════════════════════

_GTIMG_LINE = re.compile(r'v_([a-zA-Z0-9_$]+)="([^"]*)"')


def _f(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_index_ts(raw: str) -> str:
    """腾讯行情时间戳 → `YYYY-MM-DD HH:MM:SS`。

    指数给的是 `20261113161427`（14 位）；美股给的是 `2026-09-14 09:30:00`。
    解析不了就原样返回，绝不编时间。
    """
    s = str(raw or "").strip()
    if re.fullmatch(r"\d{14}", s):
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}:{s[12:14]}"
    return s


def parse_index_line(line: str) -> Optional[dict]:
    """解析一条腾讯指数行情（`~` 分隔）。

    字段位置已实测锁定：1=名称 3=点位 4=昨收 30=行情时间 31=涨跌 32=涨跌幅
    33=最高 34=最低 36=成交量(手) 37=成交额(**万元**)
    """
    fields = (line or "").split("~")
    if len(fields) < 38:
        return None
    price = _f(fields[3])
    if price <= 0:
        return None
    return {
        "code": fields[2],
        "name": fields[1],
        "price": round(price, 2),
        "prev_close": round(_f(fields[4]), 2),
        "chg": round(_f(fields[31]), 2),
        "pct": round(_f(fields[32]), 2),
        "high": round(_f(fields[33]), 2),
        "low": round(_f(fields[34]), 2),
        "volume": _f(fields[36]),
        "amount_yi": round(_f(fields[37]) / 1e4, 1),   # 万元 → 亿元
        "data_time": parse_index_ts(fields[30]),
    }


def parse_gtimg_payload(text: str) -> list[dict]:
    """腾讯批量行情文本 → 指数列表（只保留能解析的行）。"""
    out = []
    for _, body in _GTIMG_LINE.findall(text or ""):
        item = parse_index_line(body)
        if item:
            out.append(item)
    return out


def parse_vix_line(text: str) -> Optional[dict]:
    """解析新浪 `znb_VIX`。

    实测格式：`VIX恐慌指数,19.2900,0.60,3.21,,,2026-11-14,05:15:01,18.78,18.69,20.92,17.64,0`
    位置：0=名称 1=现值 2=涨跌 3=涨跌幅(%) 6=日期 7=时间
    """
    m = re.search(r'znb_VIX="([^"]*)"', text or "")
    if not m:
        return None
    fields = m.group(1).split(",")
    if len(fields) < 8:
        return None
    value = _f(fields[1])
    if value <= 0:
        return None
    return {
        "name": fields[0] or "VIX",
        "value": round(value, 2),
        "chg": round(_f(fields[2]), 2),
        "pct": round(_f(fields[3]), 2),
        "data_time": f"{fields[6]} {fields[7]}".strip(),
    }


def summarize_limit_pool(rows: Optional[list[dict]]) -> dict:
    """涨停池 → 家数 / 连板家数(≥2) / 最高板 / 最早封板时间。"""
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    boards = [int(r.get("board_count") or 1) for r in rows]
    earliest = ""
    for r in rows:
        t = str(r.get("first_seal") or "")
        if re.fullmatch(r"\d{6}", t) and (not earliest or t < earliest):
            earliest = t
    return {
        "count": len(rows),
        "multi_board": sum(1 for b in boards if b >= 2),
        "max_board": max(boards) if boards else 0,
        "earliest_seal": (f"{earliest[0:2]}:{earliest[2:4]}" if earliest else ""),
    }


def ad_ratio(up: int, down: int) -> Optional[float]:
    """涨跌比（AD Ratio）= 上涨家数 / 下跌家数；下跌为 0 返回 None（别造无穷大）。"""
    if not down:
        return None
    return round(up / down, 2)


def trin(up: int, down: int, amount_up: float, amount_down: float) -> Optional[float]:
    """TRIN(Arms) = (涨家数/跌家数) ÷ (涨成交额/跌成交额)。

    ⚠️ 需要**逐股**涨跌与成交额；本项目没有可靠的轻量源（见模块 docstring），
    所以 `collect()` 不算它，函数留着给以后接全市场数据用（有单测）。
    """
    if not down or not amount_down or amount_up <= 0:
        return None
    return round((up / down) / (amount_up / amount_down), 2)


def pcr(call_volume: float, put_volume: float) -> Optional[float]:
    """期权 PCR = 认沽成交量 / 认购成交量（先留着，v1 未接入）。"""
    if not call_volume:
        return None
    return round(put_volume / call_volume, 2)


# ════════════════════════════════════════════════════════════
# 三、取数（每个卡片单独隔离）
# ════════════════════════════════════════════════════════════

def fetch_indices() -> dict:
    """三大指数 + 两市成交额（腾讯，零认证）。"""
    codes = ",".join(c for c, _ in INDEX_CODES)
    text = _http_get(f"https://qt.gtimg.cn/q={codes}", encoding="gbk")
    items = parse_gtimg_payload(text)
    if not items:
        raise RuntimeError("腾讯指数返回为空")
    # 按 INDEX_CODES 顺序排，保证卡片顺序稳定（腾讯只回裸代码，得先映射回去）
    order = {full[2:]: i for i, (full, _) in enumerate(INDEX_CODES)}
    items.sort(key=lambda x: order.get(x["code"], 99))
    # ⚠️ 两市成交额 = 上证指数 + 深证成指。**创业板指是深市子集**，
    # 三个直接相加会把深市算两遍（实测 16556 亿 被算成 20910 亿）。
    total = round(sum(i["amount_yi"] for i in items if i["code"] in ("000001", "399001")), 1)
    return {
        "items": items,
        "amount_total_yi": total,
        "data_time": items[0]["data_time"],
        "source": SOURCE_TENCENT,
    }


def fetch_vix() -> dict:
    """VIX 恐慌指数（新浪 znb_VIX，需 Referer）。"""
    text = _http_get("https://hq.sinajs.cn/list=znb_VIX",
                     referer="https://finance.sina.com.cn/", encoding="gbk")
    item = parse_vix_line(text)
    if not item:
        raise RuntimeError("新浪 VIX 返回为空")
    item["source"] = SOURCE_VIX
    return item


def fetch_limit_pool(ymd: Optional[str] = None) -> dict:
    """涨停家数/连板结构（东财 push2ex，复用 peers 的取数实现）。"""
    from datetime import datetime

    from dragon_quant.peers import _fetch_zt_pool

    ymd = ymd or datetime.now().strftime("%Y%m%d")
    iso = f"{ymd[0:4]}-{ymd[4:6]}-{ymd[6:8]}"
    rows = _fetch_zt_pool(iso)
    summary = summarize_limit_pool(rows)
    summary["date"] = iso
    summary["source"] = SOURCE_LIMIT
    return summary


# ════════════════════════════════════════════════════════════
# 四、聚合（带缓存 + 单卡片降级）
# ════════════════════════════════════════════════════════════

def _safe(label: str, fn, *args, **kwargs) -> dict:
    """跑一个取数函数；异常转成 `{"ok": False, "error": ...}`，不影响其它卡片。"""
    try:
        data = fn(*args, **kwargs)
        return {"ok": True, **data}
    except Exception as exc:                        # noqa: BLE001 —— 故意兜住所有网络异常
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def collect(force: bool = False, now: Optional[float] = None) -> dict:
    """聚合四张卡片的指标（60 秒缓存；`force=True` 跳过缓存）。"""
    now = time.time() if now is None else now
    with _cache_lock:
        if not force and _cache["data"] and now - _cache["ts"] < TTL_SECONDS:
            cached = dict(_cache["data"])
            cached["cached"] = True
            return cached

    indices = _safe("indices", fetch_indices)
    as_of = ""
    ymd = None
    if indices.get("ok"):
        as_of = indices.get("data_time") or ""
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", as_of)
        if m:
            ymd = f"{m.group(1)}{m.group(2)}{m.group(3)}"

    result = {
        "indices": indices,
        "vix": _safe("vix", fetch_vix),
        "limit_up": _safe("limit_up", fetch_limit_pool, ymd),
        "as_of": as_of,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "cached": False,
    }

    with _cache_lock:
        _cache["ts"] = now
        _cache["data"] = result
    return result


def reset_cache() -> None:
    """清缓存（单测与"强制刷新"用）。"""
    with _cache_lock:
        _cache["ts"] = 0.0
        _cache["data"] = None


def dumps(data: dict) -> str:
    """给 CLI 调试用：稳定输出 JSON。"""
    return json.dumps(data, ensure_ascii=False, indent=2)


if __name__ == "__main__":                          # 手动体检：python -m dragon_quant.indicators
    import sys
    print(dumps(collect(force="--force" in sys.argv)))
