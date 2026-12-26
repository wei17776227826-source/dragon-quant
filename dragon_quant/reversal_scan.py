"""核心反抽选股 —— 把「挑战123456」的交易逻辑落成可执行筛选器。

## 规则来源（每条都能对应到原帖）

见 `tgb_challenge123456/挑战123456-交易逻辑总结.md`，核心是 2024-01-01 最后一帖的三条法则：

> 第一，**选择市场最核心标的（连板龙 or 趋势龙）**
> 第二，**到位置买（滚动做 T）**
> 第三，**到位置卖（集中兑现）**

以及 2018-05-27《零回撤（二）》的位置体系：
- 上升时 5→10→20→30 日线**逐级支撑**，**首次触碰**是最强买点；「10 日线 ≈ 60 分钟 30 线，30 日线 ≈ 10 周线」；
- 下跌时逐级反压，反弹**首碰 5/10/20 日线**是卖点，反抽到 10 周线基本结束；
- 「行情起步于底背离，结束于顶背离」；「我的价差主要就是做背离到修复的这一段」；
- 下跌趋势里「企稳」是卖点（背离修复后还有一轮下杀）。

## 实现口径（都是可计算的明确规则，不做主观解读）

| 维度 | 计算 |
|---|---|
| 核心强度 | 60 日涨幅分位（东财 `fid=f24` 强势池）+ 近 20 日涨停次数 + 最高连板 |
| 到位度 | 收盘价距 MA5/10/20/30 的百分比；**首次触碰**（今 bar 的最高/最低跨过均线，且前 5 日未碰） |
| 反抽空间 | 距 20 日高点回撤 8%~25% 最佳（<8% 没空间，>25% 趋势已坏） |
| 背离 | 底背离：最近低点比前低更低，但对应 DIF 更高（明确算法，可单测） |
| 量能 | 当日量 / 近 5 日均量 |

## 铁律

- **只读**：只输出筛选结果与"明日关注/观察/不建议"，不下单、不推送。
- 数据：同花顺近5日涨停池优先取候选；日K腾讯前复权优先，新浪/雪球/东财依次回落。
- 缓存：日K 按 `(code, 当日)` 缓存，池子结果缓存 300 秒；首次约 30~60s，之后秒开。
- **不猜**：MACD/均线不足 35 根的票直接剔除，不给分。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Optional

from dragon_quant import reversal_indicators as ri

# ── 参数（可调） ──
POOL_LIMIT = 40              # 默认从强势池里取多少只做日K计算（每只 1 请求）
POOL_SCAN = 300              # 从 60 日涨幅榜取多少名做初筛
MIN_BARS = 35                # 少于这么多根日K 不参与（算不出 MA30/MACD）
MA_WINDOWS = (5, 10, 20, 30)
TOUCH_TOL = 2.0              # 距均线 ±2% 视为"到位"
FIRST_TOUCH_LOOKBACK = 5     # 前 5 日未碰过 = 首次触碰
TOUCH_MAX_DIST = 6.0         # 「到位」必须是价格真在均线附近（±6%），
#                              否则宽振幅日（高低差 20%）会把 MA5/10/20/30 全部判成"穿过"
DRAWDOWN_BEST = (8.0, 25.0)  # 距 20 日高点回撤的最佳区间（%）
TTL_POOL = 300               # 池子缓存秒数
EXCLUDE_BJ = True            # 排除北交所（用户没有北交所交易权限）
# 北交所代码段：43/83/87/88（新三板转板后）与 920 开头（2024 起的新段）
BJ_PREFIXES = ("4", "8", "920")

SOURCE_RANK = {"name": "东方财富·60日涨幅榜",
               "url": "https://quote.eastmoney.com/center/gridlist.html#hs_a_board"}
SOURCE_KLINE = {"name": "腾讯/新浪/雪球/东财·日K(前复权)",
                "url": "https://gu.qq.com/"}
SOURCE_ZT = {"name": "东方财富·涨停池（近5日）",
             "url": "https://quote.eastmoney.com/ztb/detail#type=ztgc"}
SOURCE_ZT_THS = {"name": "同花顺·涨停池（近5日）",
                 "url": "https://data.10jqka.com.cn/market/longhu/"}
SOURCE_SINA = {"name": "新浪财经·当日涨幅榜",
               "url": "https://vip.stock.finance.sina.com.cn/mkt/#hs_a"}
ZT_DAYS = 5                  # 涨停池回退：合并最近几个交易日

# ── 实时/新闻（默认开启） ──
REALTIME_ENABLED = True
NEWS_ENABLED = True
NEWS_LIMIT = 5              # 每只票最多展示几条标题
NEWS_ANN_DAYS = 10          # 公司公告回看天数
NEWS_SEARCH_DAYS = 30       # 东财资讯搜索回看天数（今日 + 后续几天）
NEWS_POS = r"(利好|中标|合同|订单|回购|增持|获批|批准|增长|扭亏|预增|净利|分红|签约|合作|重组|并购|试点|补贴|扶持|量产|投产|突破|涨价)"
NEWS_NEG = r"(减持|质押|风险|警示|处罚|调查|诉讼|亏损|预亏|回落|下滑|终止|解除|退市|问询|失败|爆雷|立案)"
NEWS_NEUTRAL = r"(公告|提示|说明|回复|调研|投资者关系|纪要|监管工作函|年报|季报|半年报|摘要)"
_news_cache: dict[str, dict] = {}
_news_cache_lock = threading.Lock()
_news_stats = {"ok": 0, "empty": 0, "failed": 0, "skipped": 0, "disabled": False}
_live_quote_cache: dict[str, dict] = {}
_live_quote_ts: dict[str, float] = {}
_cache_lock = threading.Lock()
_kline_cache: dict = {}      # {(code, ymd): bars}
_pool_cache: dict = {"ts": 0.0, "data": None}


# ════════════════════════════════════════════════════════════
# 一、纯函数（全部可单测，不联网）
# ════════════════════════════════════════════════════════════

def ma(values: list[float], n: int) -> Optional[float]:
    """n 日均线（不足 n 根返回 None）。"""
    if not values or len(values) < n or n <= 0:
        return None
    return sum(values[-n:]) / n


def is_bj(code: str) -> bool:
    """是否北交所（用户无交易权限，必须排除）。

    北交所代码：`920xxx`（2024 年后新代码段），以及 `43x/83x/87x/88x` 老段（都以 4/8 开头）。
    """
    c = str(code or "").strip()
    if not c:
        return False
    return c.startswith("920") or c[0] in ("4", "8")


def partition_pool(rows: list[dict], exclude_bj: bool = EXCLUDE_BJ) -> tuple[list[dict], list[dict]]:
    """把强势池切成（保留, 被排除的北交所）。纯函数，便于单测。"""
    if not exclude_bj:
        return list(rows), []
    keep, dropped = [], []
    for r in rows:
        code = str(r.get("f12") or r.get("code") or "")
        (dropped if is_bj(code) else keep).append(r)
    return keep, dropped


def limit_pct(code: str, name: str = "") -> float:
    """涨停幅度（与 board_scan 同口径）：主板 10%、双创 20%、北交所 30%、主板 ST 5%。"""
    code, name = str(code or ""), str(name or "").upper()
    if code.startswith(("30", "68")):
        return 20.0
    if code.startswith(("8", "4", "9")):
        return 30.0
    if "ST" in name:
        return 5.0
    return 10.0


def daily_pcts(closes: list[float]) -> list[float]:
    """逐日涨跌幅（%），首日没有前收 → 0。"""
    out = [0.0]
    for i in range(1, len(closes)):
        prev = closes[i - 1]
        out.append((closes[i] - prev) / prev * 100 if prev else 0.0)
    return out


def count_limit_ups(closes: list[float], pcts_threshold: float, look=20) -> int:
    """近 look 日涨停次数。"""
    ps = daily_pcts(closes)[-look:]
    return sum(1 for p in ps if p >= pcts_threshold - 0.3)


def max_consecutive_limits(closes: list[float], pcts_threshold: float, look=20) -> int:
    """近 look 日最高连板数。"""
    ps = daily_pcts(closes)[-look:]
    best = cur = 0
    for p in ps:
        if p >= pcts_threshold - 0.3:
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


def ema(values: list[float], n: int) -> list[float]:
    """指数移动平均（首值取第一根，标准 EMA 递推）。"""
    if not values:
        return []
    k = 2 / (n + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def macd(closes: list[float], fast=12, slow=26, signal=9) -> dict:
    """MACD：返回 dif / dea / hist 三条序列。"""
    if len(closes) < slow + signal:
        return {"dif": [], "dea": [], "hist": []}
    ef, es = ema(closes, fast), ema(closes, slow)
    dif = [a - b for a, b in zip(ef, es)]
    dea = ema(dif, signal)
    hist = [(d - e) * 2 for d, e in zip(dif, dea)]
    return {"dif": dif, "dea": dea, "hist": hist}


def bottom_divergence(closes: list[float], window: int = 20) -> dict:
    """底背离（明确算法，可单测）：

    取最近 `window` 根里的**最低收盘**位置 i_low，和它之前 `window` 根里的最低收盘 i_prev；
    若 `close[i_low] < close[i_prev]` 而 `dif[i_low] > dif[i_prev]` → 底背离。
    """
    m = macd(closes)
    dif = m["dif"]
    if len(closes) < window * 2 + 1 or len(dif) != len(closes):
        return {"ok": False, "reason": "数据不足"}

    tail_start = len(closes) - window
    i_low = min(range(tail_start, len(closes)), key=lambda i: closes[i])
    prev_start = max(0, tail_start - window)
    i_prev = min(range(prev_start, tail_start), key=lambda i: closes[i])

    price_lower = closes[i_low] < closes[i_prev]
    dif_higher = dif[i_low] > dif[i_prev]
    return {
        "ok": bool(price_lower and dif_higher),
        "price_lower": price_lower,
        "dif_higher": dif_higher,
        "cur_dif": round(dif[-1], 3),
        "cur_dea": round(m["dea"][-1], 3),
        "hist_up": len(m["hist"]) >= 2 and m["hist"][-1] > m["hist"][-2],
        "i_low": i_low,
    }


def touch_support(bars: list[dict], closes: list[float], n: int,
                  tol: float = TOUCH_TOL, lookback: int = FIRST_TOUCH_LOOKBACK) -> dict:
    """判断当日是否"到位"（贴近/触及 MA-n），以及是否**首次**触碰。

    - `dist_pct`：收盘距均线百分比（负=均线下方）
    - `touched`：当日最低价 ≤ MA ≤ 当日最高价（真穿线）
    - `first_touch`：touched 且前 `lookback` 日都没有穿过该均线
    """
    m = ma(closes, n)
    if m is None or not bars:
        return {"ok": False}
    last = bars[-1]
    dist = (closes[-1] - m) / m * 100
    # ⚠️ 只在价格**真在均线附近**时才认 "穿过"，否则大振幅日会全部命中
    touched = last["low"] <= m <= last["high"] and abs(dist) <= TOUCH_MAX_DIST
    prev_touch = False
    for i in range(max(0, len(closes) - 1 - lookback), len(closes) - 1):
        mm = ma(closes[: i + 1], n)
        if mm is None:
            continue
        d_i = (closes[i] - mm) / mm * 100
        if bars[i]["low"] <= mm <= bars[i]["high"] and abs(d_i) <= TOUCH_MAX_DIST:
            prev_touch = True
            break
    return {
        "ok": abs(dist) <= tol or touched,
        "ma": round(m, 3),
        "dist_pct": round(dist, 2),
        "touched": touched,
        "first_touch": bool(touched and not prev_touch),
    }


def drawdown_from_high(bars: list[dict], look=20) -> dict:
    """距近 look 日高点的回撤。"""
    if not bars:
        return {"high": None, "drawdown_pct": None}
    seg = bars[-look:]
    high = max(b["high"] for b in seg)
    last = seg[-1]["close"]
    return {"high": round(high, 3),
            "drawdown_pct": round((high - last) / high * 100, 2) if high else None}


def volume_ratio(bars: list[dict], look=5) -> Optional[float]:
    """当日量 / 近 look 日均量。"""
    if len(bars) < look + 1:
        return None
    base = sum(b["vol"] for b in bars[-look - 1:-1]) / look
    return round(bars[-1]["vol"] / base, 2) if base else None


def _intraday_flags(price: Optional[float], prev_close: Optional[float],
                    low: Optional[float], high: Optional[float],
                    supports: dict, drawdown_pct: Optional[float]) -> dict:
    """今天实盘是否到了昨收口径的关键位置（纯函数，可单测）。

    `supports` 的 `ma` 是**前复权昨收价轴**；实时价是**不复权现价**。
    简化处理：东财实时价格与东财前复权日K在无除权时同源同尺度；
    腾讯/雪球回退源复权口径可能不同，导致计算值偏低 —— 因此 flags 里带
    `price_scale_low` 提示"若明显偏离请以前复权价核对"。
    """
    out: dict = {"near_support": False, "at_stop": False, "at_target": False,
                 "price_scale_low": False, "price": price, "low": low,
                 "high": high, "pct": None}
    if price is None or not prev_close or prev_close <= 0:
        out["error"] = "no_live_quote"
        return out
    out["pct"] = round((price / prev_close - 1) * 100, 2)

    def _num(v):
        return v if isinstance(v, (int, float)) else None

    axes: list[tuple[int, float]] = []
    for n in (5, 10, 20, 30):
        row = supports.get(n) or supports.get(str(n)) or {}
        v = row.get("ma")
        if isinstance(v, (int, float)):
            axes.append((n, float(v)))
    if axes:
        # 优先现价下方的最高级别均线；都不在下方时取最接近的那条
        below = [(n, v) for n, v in axes if v <= price * 1.02]
        cand = sorted(below, key=lambda x: -x[0]) or sorted(axes, key=lambda x: abs(price - x[1]))
        near_n, axis = cand[0]
        if abs(price - axis) / axis * 100 <= 2.0:
            out["near_support"] = True
            out["near_ma"] = near_n
            out["near_ma_price"] = round(axis, 2)
    if isinstance(drawdown_pct, (int, float)) and drawdown_pct < 6.0:
        out["at_target"] = True
    low_n = _num(low)
    if low_n is not None:
        # 止损按昨收口径的**计划买点轴或 MA30**判断，不能用最低级别均线：
        # 否则盘中碰一下 MA5 也会被误判成破位，覆盖当日买点稳定器。
        stop_axes: list[float] = []
        if axes:
            stop_axes.append(axes[0][1])          # 买点轴：现价下方最高级别均线
        ma30_row = supports.get(30) or supports.get("30") or {}
        ma30_v = ma30_row.get("ma")
        if isinstance(ma30_v, (int, float)):
            stop_axes.append(float(ma30_v))
        breached = any(low_n < axis * 0.98 for axis in stop_axes if axis)
        if breached:
            out["at_stop"] = True
            out["near_stop"] = True
            out["note"] = "当日低点已跌破买点轴或 MA30，按纪律先等企稳"
    if isinstance(price, (int, float)) and price <= 0:
        out["price_scale_low"] = True
    return out


def _global_mood() -> Optional[dict]:
    """外围情绪（120s 缓存）。外围挂了**绝不影响**选股结果，只返回 None。"""
    try:
        from dragon_quant import global_mood
        return global_mood.collect()
    except Exception:                               # noqa: BLE001
        return None


# ════════════════════════════════════════════════════════════
# 三B、实时行情 + 消息面（点刷新才拉，默认开启；失败不影响原有反抽）
# ════════════════════════════════════════════════════════════

def _parse_quote_json(data: Optional[dict]) -> dict:
    """解析东财 push2 批量行情（fltt=2）→ {code: quote}；纯函数可单测。"""
    out: dict[str, dict] = {}
    if not data:
        return out
    diff = (data.get("data") or {}).get("diff") or []
    if isinstance(diff, dict):
        diff = list(diff.values())
    for d in diff or []:
        try:
            code = str(d.get("f12") or "")
            if not code:
                continue
            out[code] = {
                "code": code,
                "name": str(d.get("f14") or ""),
                "time": (datetime.fromtimestamp(float(d["f124"])).strftime("%Y-%m-%d %H:%M:%S")
                         if isinstance(d.get("f124"), (int, float)) else None),
                "price": d.get("f2") if isinstance(d.get("f2"), (int, float)) else None,
                "pct": d.get("f3") if isinstance(d.get("f3"), (int, float)) else None,
                "amount": d.get("f6") if isinstance(d.get("f6"), (int, float)) else None,
                "high": d.get("f15") if isinstance(d.get("f15"), (int, float)) else None,
                "low": d.get("f16") if isinstance(d.get("f16"), (int, float)) else None,
                "open": d.get("f17") if isinstance(d.get("f17"), (int, float)) else None,
                "prev_close": d.get("f18") if isinstance(d.get("f18"), (int, float)) else None,
                "volume": d.get("f5") if isinstance(d.get("f5"), (int, float)) else None,
                "turnover": d.get("f8") if isinstance(d.get("f8"), (int, float)) else None,
                "source": "东财 push2",
                "phase": "live",
            }
        except Exception:
            continue
    return out


def _fetch_live_quotes(codes: list[str], force: bool = False,
                       ttl: float = 60.0) -> dict:
    """批量拉实时行情：腾讯优先，缺失时最后才回退东财 push2。"""
    if not REALTIME_ENABLED or not codes:
        return {}
    wanted = []
    now_ts = time.time()
    for c in codes:
        c = str(c)
        if not force and _live_quote_ts.get(c, 0.0) + ttl > now_ts and _live_quote_cache.get(c):
            continue
        wanted.append(c)
    if wanted:
        try:
            from dragon_quant.providers.tencent import TencentProvider
            for q in TencentProvider().batch_get_quotes(wanted):
                _live_quote_cache[q.code] = {
                    "code": q.code,
                    "name": q.name,
                    "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "price": q.price,
                    "pct": q.pct,
                    "amount": q.amount,
                    "high": q.high,
                    "low": q.low,
                    "open": q.open_px,
                    "prev_close": q.prev_close,
                    "volume": q.volume,
                    "turnover": q.turnover_rate,
                    "source": "腾讯行情",
                    "phase": "live",
                }
                _live_quote_ts[q.code] = now_ts
        except Exception:                           # noqa: BLE001
            pass

    # 只有腾讯完全没有返回时才碰东财，正常路径不再刷节点 502 告警。
    missing = [c for c in wanted if not _live_quote_cache.get(c)]
    if missing:
        try:
            from dragon_quant.providers.eastmoney import (
                BASE, HEADERS, _curl_request, _parse_jsonp, _get_ut_token, get_em,
            )
            secids = []
            for c in missing:
                prefix = "1." if str(c).startswith(("60", "68", "90", "50", "51", "52", "58")) else "0."
                secids.append(prefix + str(c))
            params = {
                "fltt": "2", "invt": "2",
                "secids": ",".join(secids),
                "fields": "f2,f3,f5,f6,f12,f14,f15,f16,f17,f18,f124",
                "ut": _get_ut_token(), "cb": "jQuery_dq_live",
            }
            url = f"{BASE}/api/qt/ulist.np/get?{urllib.parse.urlencode(params)}"
            headers = dict(HEADERS)
            headers["Referer"] = "https://quote.eastmoney.com/"
            cookie = get_em()
            if cookie:
                headers["Cookie"] = cookie
            raw = _curl_request(url, headers)
            payload = _parse_jsonp(raw or "") or {}
            quotes = _parse_quote_json(payload)
            for code, q in quotes.items():
                _live_quote_cache[code] = q
                _live_quote_ts[code] = now_ts
        except Exception:
            pass
    return {str(c): _live_quote_cache[str(c)] for c in codes
            if _live_quote_cache.get(str(c))}


def _parse_em_search_jsonp(raw: str) -> list[dict]:
    """解析东财搜索资讯 JSONP → 标题/摘要/日期/URL 列表（可单测）。"""
    if not raw:
        return []
    payload = None
    if isinstance(raw, dict):
        payload = raw
    else:
        m = re.search(r"\((\{.*\})\)", raw, re.DOTALL)
        try:
            payload = json.loads(m.group(1) if m else str(raw))
        except Exception:
            payload = None
    arts = (((payload or {}).get("result") or {}).get("cmsArticleWebOld")) or []
    out = []
    for a in arts:
        out.append({
            "title": str(a.get("title") or "").strip(),
            "content": str(a.get("content") or "").strip()[:220],
            "date": str(a.get("date") or "").strip(),
            "url": str(a.get("url") or "").strip(),
            "source": str(a.get("mediaName") or "东财资讯"),
        })
    return out


def _news_cache_key(kind: str, code: str, days: int, limit: int) -> str:
    return f"{kind}:{code}:{days}:{limit}"


def _fetch_stock_anns(code: str, days: int = NEWS_ANN_DAYS,
                      limit: int = NEWS_LIMIT) -> list[dict]:
    """东财公告接口，按单只票回看最近 N 天。失败返回空。"""
    try:
        from dragon_quant.providers.eastmoney import HEADERS
        url = ("https://np-anotice-stock.eastmoney.com/api/security/ann"
               "?sr=-1&page_size=" + str(limit) + "&page_index=1"
               "&ann_type=A&stock_list=" + urllib.parse.quote(code))
        req = urllib.request.Request(url, headers={
            "User-Agent": HEADERS["User-Agent"],
            "Referer": "https://data.eastmoney.com/",
            "Accept": "application/json",
        })
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        items = ((data or {}).get("data") or {}).get("list") or []
        out = []
        for a in items[:limit]:
            title = str(a.get("title_ch") or a.get("title") or "").strip()
            date = str(a.get("notice_date") or a.get("eiTime") or "")[:10]
            if not title:
                continue
            out.append({"kind": "公告", "title": title, "date": date,
                        "url": str(a.get("url") or ""), "source": "东财公告"})
        return out
    except Exception:
        return []


def _fetch_stock_search_news(code: str, name: str, days: int = NEWS_SEARCH_DAYS,
                             limit: int = NEWS_LIMIT) -> list[dict]:
    """东财搜索资讯（个股名 + 代码），能看到今天/未来几天事件。失败返回空。"""
    if not name:
        return []
    try:
        from dragon_quant.providers.eastmoney import HEADERS
        keyword = f"{code} {name}".strip()
        param = {
            "uid": "", "keyword": keyword, "type": ["cmsArticleWebOld"],
            "client": "web", "clientType": "web", "clientVersion": "curr",
            "param": {"cmsArticleWebOld": {
                "searchScope": "default", "sort": "default",
                "pageIndex": 1, "pageSize": limit,
                "preTag": "", "postTag": ""}},
        }
        url = ("https://search-api-web.eastmoney.com/search/jsonp?cb=jQuery_dq_news&param="
               + urllib.parse.quote(json.dumps(param, ensure_ascii=False)))
        req = urllib.request.Request(url, headers={
            "User-Agent": HEADERS["User-Agent"],
            "Referer": "https://so.eastmoney.com/",
            "Accept": "*/*",
        })
        with urllib.request.urlopen(req, timeout=8) as r:
            raw = r.read().decode("utf-8", "replace")
        return _parse_em_search_jsonp(raw)
    except Exception:
        return []


def _news_impact(items: list[dict], today_iso: str) -> dict:
    """消息面归类：近 N 日已发布 + 未来事件。**只标注，不猜测个股明天涨跌**。"""
    pos = neg = neutral = 0
    upcoming = []
    recent = []
    for it in items:
        title = it.get("title") or ""
        text = title + " " + (it.get("content") or "")
        if re.search(NEWS_POS, text):
            pos += 1
            tone = "positive"
        elif re.search(NEWS_NEG, text):
            neg += 1
            tone = "negative"
        elif re.search(NEWS_NEUTRAL, text):
            neutral += 1
            tone = "neutral"
        else:
            tone = "other"
        it = dict(it)
        it["tone"] = tone
        day = (it.get("date") or "")[:10]
        if day and day > today_iso:
            upcoming.append(it)
        else:
            recent.append(it)
    if upcoming:
        stance = "事件待验证"
        note = "存在未来几天的公告/事件窗口，先等事实落地再决定加减仓"
    elif pos > neg and pos:
        stance = "偏正面"
        note = "近期消息偏正面，可留意是否触发突破/回踩确认"
    elif neg > pos and neg:
        stance = "偏负面"
        note = "近期消息偏负面，严格止损，不摊平"
    elif neutral:
        stance = "中性"
        note = "近期以公告/说明为主，没有明确方向性刺激"
    else:
        stance = "无"
        note = "近窗口未取到明显消息，按技术面执行"
    return {"stance": stance, "note": note,
            "counts": {"positive": pos, "negative": neg, "neutral": neutral},
            "upcoming": upcoming[:3], "recent": recent[:NEWS_LIMIT],
            "ok": bool(items)}


def fetch_stock_news(code: str, name: str, limit: int = NEWS_LIMIT) -> dict:
    """公告 + 资讯合并。缓存 10 分钟；全部失败也返回 ok=False，不阻断反抽。"""
    key = _news_cache_key("stock", code, NEWS_SEARCH_DAYS, limit)
    with _news_cache_lock:
        cached = _news_cache.get(key)
    if cached and cached.get("expires", 0) > time.time():
        return cached
    try:
        anns = _fetch_stock_anns(code, days=NEWS_ANN_DAYS, limit=limit)
        search = _fetch_stock_search_news(code, name, days=NEWS_SEARCH_DAYS, limit=limit)
    except Exception:
        anns, search = [], []
    merged: dict[str, dict] = {}
    for it in (anns + search):
        k = (it.get("title") or "") + "|" + (it.get("date") or "")
        if k and k not in merged:
            merged[k] = it
    items = list(merged.values())[:limit * 2]
    today_iso = datetime.now().strftime("%Y-%m-%d")
    impact = _news_impact(items, today_iso)
    impact.update({"items": items, "anns": len(anns), "search": len(search),
                   "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())})
    with _news_cache_lock:
        _news_cache[key] = {**impact, "expires": time.time() + 600}
        _news_stats["ok" if impact.get("ok") else "empty"] += 1
    return impact


def build_plan(close: float, supports: dict, hit_ma: list[int], first_hit_ma: list[int],
               high20: Optional[float], verdict_key: str) -> dict:
    """按「到位置买 / 到位置卖」算出具体价位（纯函数，可单测）。"""
    if not close or close <= 0:
        return {"ok": False, "reason": "缺收盘价"}

    def _ma(n: int) -> Optional[float]:
        row = supports.get(n) or supports.get(str(n)) or {}
        v = row.get("ma")
        return float(v) if isinstance(v, (int, float)) else None

    levels = {n: _ma(n) for n in (30, 20, 10, 5)}
    if not any(levels.values()):
        return {"ok": False, "reason": "均线数据不足"}
    near = close * 1.02
    supports_below = [n for n in (30, 20, 10, 5)
                      if levels[n] is not None and levels[n] <= near]
    needs_pullback = not supports_below
    pool_n = supports_below or [n for n in (30, 20, 10, 5) if levels[n] is not None]
    first_ok = [n for n in pool_n if n in (first_hit_ma or [])]
    hit_ok = [n for n in pool_n if n in (hit_ma or [])]
    if first_ok:
        axis_n = first_ok[0]
    elif hit_ok:
        axis_n = hit_ok[0]
    elif needs_pullback:
        axis_n = min(pool_n, key=lambda n: levels[n] - close)
    else:
        axis_n = pool_n[0]
    axis = levels[axis_n]
    ma30 = levels[30]
    entry_low = round(axis * 0.98, 2)
    entry_high = round(axis * 1.02, 2)
    entry_mid = round(axis, 2)
    stop = round(axis * 0.97, 2)
    if stop >= entry_low:
        stop = round(entry_low * 0.97, 2)
    targets = {}
    if high20 and high20 > 0:
        t1 = round(float(high20) * 0.98, 2)
        t2 = round(float(high20) * 1.05, 2)
        if t1 > entry_high:
            targets["target1"] = t1
            targets["target2"] = t2
    rr = None
    risk = entry_mid - stop
    if targets.get("target1") and risk > 0:
        rr = round((targets["target1"] - entry_mid) / risk, 2)
    if needs_pullback:
        pos, pos_note = "0%", f"现价在所有均线上方，等回踩 MA{axis_n} 再看"
    elif verdict_key == "buy" and rr is not None and rr >= 2:
        pos, pos_note = "10%", "盈亏比≥2，按单票上限"
    elif verdict_key == "buy":
        pos, pos_note = "5%", "盈亏比不足 2，减半试仓"
    elif verdict_key == "watch":
        pos, pos_note = "0%", "没到位置，等回踩再买"
    else:
        pos, pos_note = "0%", "不参与"
    plan = {"ok": True, "entry_ma": axis_n, "entry_low": entry_low,
            "entry_high": entry_high, "entry_mid": entry_mid, "stop": stop,
            "stop_pct": round((stop - entry_mid) / entry_mid * 100, 2),
            "ma30": round(ma30, 2) if ma30 else None,
            "needs_pullback": needs_pullback, "position_pct": pos,
            "position_note": pos_note, "rr": rr, **targets}
    if targets.get("target1"):
        plan["target1_pct"] = round((targets["target1"] - entry_mid) / entry_mid * 100, 2)
    if targets.get("target2"):
        plan["target2_pct"] = round((targets["target2"] - entry_mid) / entry_mid * 100, 2)
    return plan


def gate_by_global(plan: dict, band: str, verdict_key: str,
                   drawdown_pct: Optional[float] = None) -> dict:
    """用外围情绪给今天的执行加闸门（纯函数，可单测）。"""
    p = dict(plan or {})
    band = str(band or "unknown")
    dd = drawdown_pct if isinstance(drawdown_pct, (int, float)) else 0.0
    if band in ("hot", "warm"):
        sell = "目标1 兑现一半，放量突破再看目标2"
    elif band in ("cool", "ice"):
        sell = "外围走弱：到目标1 全部兑现，不恋战"
    else:
        sell = "到目标1 集中兑现"
    if band == "unknown":
        action = "执行" if verdict_key == "buy" else ("等回踩" if verdict_key == "watch" else "不做")
        pos = (p.get("position_pct") or "0%") if verdict_key == "buy" else "0%"
        reason = "外围数据缺失，按 A 股自身位置判断"
    elif band in ("hot", "warm", "neutral"):
        if verdict_key == "buy":
            action, pos = "执行", "10%"
            reason = "外围偏暖，按计划做，不因热加仓" if band == "hot" else "外围正常，按计划做"
        elif verdict_key == "watch":
            action, pos, reason = "等回踩", "0%", "没到均线位置，等回踩"
        else:
            action, pos, reason = "不做", "0%", "条件不满足"
    elif band == "cool":
        if verdict_key == "buy":
            action, pos, reason = "小仓试", "5%", "外围偏冷：仓位减半，只做最核心的位置"
        elif verdict_key == "watch":
            action, pos, reason = "等回踩", "0%", "外围偏冷且没到位置，不参与"
        else:
            action, pos, reason = "不做", "0%", "外围偏冷，条件不满足"
    else:
        if verdict_key == "buy" and dd >= 12.0:
            action, pos, reason = "小仓试", "5%", f"外围冰：仅因回撤 {dd:.0f}% 够深，5% 试仓"
        elif verdict_key == "buy":
            action, pos, reason = "不做", "0%", f"外围冰且回撤仅 {dd:.0f}%（<12%），不参与"
        else:
            action, pos, reason = "不做", "0%", "外围冰：优先防守"
    p["today_action"] = action
    p["today_position"] = pos
    p["today_reason"] = reason
    p["sell_hint"] = sell
    p["global_band"] = band
    return p


def gate_by_news(plan: dict, news: Optional[dict]) -> dict:
    """用消息面给执行建议加第二道闸门（可单测）。"""
    p = dict(plan or {})
    if not p.get("ok"):
        return p
    n = news or {}
    counts = n.get("counts") or {}
    neg = int(counts.get("negative") or 0)
    pos = int(counts.get("positive") or 0)
    upcoming = n.get("upcoming") or []
    if neg > pos and neg:
        p["today_action"] = "不做" if p.get("today_action") in ("执行", "小仓试") else p.get("today_action")
        p["today_position"] = "0%"
        p["today_reason"] = ((p.get("today_reason") or "") + "；消息面偏负面，暂停追价").strip("；")
        p["news_gate"] = "blocked"
    elif upcoming:
        if p.get("today_action") in ("执行", "小仓试"):
            p["today_position"] = "0%"
            p["today_reason"] = ((p.get("today_reason") or "") + "；未来几天有公告/事件，等落地").strip("；")
            p["today_action"] = "等事件"
        p["news_gate"] = "wait_event"
    elif pos > neg and pos:
        p["news_gate"] = "positive"
        p["today_reason"] = ((p.get("today_reason") or "") + "；消息面偏正面，不因利好加仓").strip("；")
    elif n.get("ok"):
        p["news_gate"] = "neutral"
    else:
        p["news_gate"] = "no_data"
    return p


def rescale_plan(plan: dict, scale: float) -> dict:
    """把点位从「前复权价」换算回「现价口径」（纯函数）。"""
    if not plan or not plan.get("ok") or not scale or scale <= 0:
        return plan
    if abs(scale - 1) < 0.001:
        return plan
    out = dict(plan)
    for k in ("entry_low", "entry_high", "entry_mid", "stop", "target1", "target2", "ma30"):
        v = out.get(k)
        if isinstance(v, (int, float)):
            out[k] = round(v * scale, 2)
    out["price_scale"] = round(scale, 4)
    out["rescaled"] = True
    return out


def score_stock(code: str, name: str, bars: list[dict],
                rank_pct: Optional[float] = None,
                live_quote: Optional[dict] = None,
                news: Optional[dict] = None,
                score_result: Optional[dict] = None) -> Optional[dict]:
    """单只票的核心反抽评分（0~100）。数据不足返回 None。

    `score_result`：复用上次盘中已保存的买点结论，让结论不被盘中振幅反复翻动；
    传 None 时按收盘/临时盘面重新评分。
    """
    if len(bars) < MIN_BARS:
        return None
    closes = [b["close"] for b in bars]
    last = bars[-1]
    pct_lim = limit_pct(code, name)
    fived = (closes[-1] / closes[-6] - 1) * 100 if len(closes) >= 6 else None
    twentyd = (closes[-1] / closes[-21] - 1) * 100 if len(closes) >= 21 else None
    sixty = (closes[-1] / closes[-61] - 1) * 100 if len(closes) >= 61 else (rank_pct or 0.0)
    limits20 = count_limit_ups(closes, pct_lim, 20)
    max_board = max_consecutive_limits(closes, pct_lim, 20)
    dd = drawdown_from_high(bars, 20)
    div = bottom_divergence(closes, 20)
    vr = volume_ratio(bars, 5)
    supports = {}
    for n in MA_WINDOWS:
        supports[n] = touch_support(bars, closes, n)
    hit = [n for n in MA_WINDOWS if supports[n].get("ok")]
    first_hit = [n for n in hit if supports[n].get("first_touch")]
    prev_close = (live_quote or {}).get("prev_close") or (bars[-2]["close"] if len(bars) >= 2 else None)
    intraday = _intraday_flags(
        (live_quote or {}).get("price"), prev_close,
        (live_quote or {}).get("low"), (live_quote or {}).get("high"),
        {n: supports[n] for n in MA_WINDOWS}, dd["drawdown_pct"])
    s_core = 0.0
    s_core += min(20.0, max(0.0, (sixty or 0) / 5))
    s_core += min(12.0, limits20 * 2.5)
    s_core += min(8.0, max_board * 2.5)
    s_pos = 0.0
    if hit:
        best = min(hit, key=lambda n: abs(supports[n]["dist_pct"]))
        s_pos = 22.0 - min(12.0, abs(supports[best]["dist_pct"]) * 4)
        if first_hit:
            s_pos += 8.0
    else:
        near = min((abs(supports[n]["dist_pct"]), n) for n in (10, 20)
                   if supports[n].get("dist_pct") is not None)
        s_pos = max(0.0, 12.0 - near[0] * 1.5) if near else 0.0
    ddp = dd["drawdown_pct"]
    if ddp is None:
        s_space = 0.0
    elif DRAWDOWN_BEST[0] <= ddp <= DRAWDOWN_BEST[1]:
        s_space = 15.0
    elif ddp < DRAWDOWN_BEST[0]:
        s_space = max(0.0, 15.0 * (ddp / DRAWDOWN_BEST[0]))
    else:
        s_space = max(0.0, 15.0 - (ddp - DRAWDOWN_BEST[1]) * 1.2)
    s_div = 15.0 if div.get("ok") else (6.0 if div.get("hist_up") else 0.0)
    total = round(max(0.0, min(100.0, s_core + s_pos + s_space + s_div)), 1)
    today_pct = daily_pcts(closes)[-1]
    if intraday.get("pct") is not None:
        today_pct = intraday["pct"]
    limit_today = today_pct >= pct_lim - 0.3
    if limit_today:
        verdict, vkey = "不建议（当日涨停，等回踩）", "skip"
    elif total >= 75 and hit and (ddp or 0) >= DRAWDOWN_BEST[0]:
        verdict, vkey = "明日可关注", "buy"
    elif total >= 55:
        verdict, vkey = "观察等位置", "watch"
    else:
        verdict, vkey = "不建议", "skip"
    if score_result and score_result.get("score_date") == last.get("date") \
            and score_result.get("verdict_key") == "buy" and not limit_today \
            and intraday.get("at_stop") is not True:
        # 盘中振幅不改当日已保存的买点结论；只有当日破位/涨停才降级。
        verdict, vkey = str(score_result.get("verdict") or verdict), "buy"
        total = float(score_result.get("score") or total)
    tech = ri.tech_profile(bars, supports)
    return {
        "code": code, "name": name,
        "close": round(last["close"], 2),
        "pct": round(today_pct, 2),
        "limit_today": limit_today,
        "plan": build_plan(round(last["close"], 2), supports, hit, first_hit,
                           dd["high"], vkey),
        "sixty_pct": round(sixty, 1) if sixty is not None else None,
        "five_pct": round(fived, 1) if fived is not None else None,
        "twenty_pct": round(twentyd, 1) if twentyd is not None else None,
        "limits20": limits20, "max_board": max_board,
        "plan_basis": ("live" if (live_quote or {}).get("price") is not None else "prev_close"),
        "score": total,
        "score_parts": {"core": round(s_core, 1), "position": round(s_pos, 1),
                        "space": round(s_space, 1), "divergence": round(s_div, 1)},
        "score_result": (dict(score_result) if score_result else None),
        "supports": supports,
        "hit_ma": hit,
        "first_hit_ma": first_hit,
        "drawdown_pct": dd["drawdown_pct"],
        "verdict": verdict, "verdict_key": vkey,
        "target_ma": (max(first_hit or hit) if (first_hit or hit) else None),
        "stop_hint": "跌破 MA30 且不收回则趋势破坏",
        "tech": tech,
        "tech_flags": ri.tech_flags(tech, vkey),
    }


def rank_stocks(rows: list[dict], top: int = 20) -> list[dict]:
    """排序：结论优先级 → 评分降序 → 回撤更接近理想区间。"""
    order = {"buy": 0, "watch": 1, "skip": 2}

    def key(r):
        prio = order.get(r.get("verdict_key"), 3)
        dd = r.get("drawdown_pct") or 0
        dist = abs(dd - (DRAWDOWN_BEST[0] + DRAWDOWN_BEST[1]) / 2)
        return (prio, -(r.get("score") or 0), dist)

    return sorted(rows, key=key)[:top]


def drop_partial_bar(bars: list[dict], now: Optional[datetime] = None) -> list[dict]:
    """盘中剔除**当日未完成**的 K 线（昨收模式专用）。"""
    if not bars:
        return bars
    now = now or datetime.now()
    today_iso = now.strftime("%Y-%m-%d")
    if bars[-1].get("date") == today_iso and now.hour < 15:
        return bars[:-1]
    return bars


def _clist_rank(field: str = "f24", pz: int = 100) -> list[dict]:
    from dragon_quant.providers.eastmoney import (
        BASE, REFERERS, _fetch, _get_ut_token, get_em,
    )
    params = {
        "pn": "1", "pz": str(pz), "po": "1", "np": "1", "fltt": "2", "invt": "2",
        "fid": field,
        "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048",
        "fields": "f2,f3,f8,f12,f14,f21,f24,f100,f124",
        "ut": _get_ut_token(), "dect": "1", "wbp2u": "|0|0|0|web", "cb": "jQuery_dq",
    }
    url = f"{BASE}/api/qt/clist/get?{urllib.parse.urlencode(params)}"
    data = _fetch(url, REFERERS.get("ranking", "https://quote.eastmoney.com/"),
                  get_em(), endpoint="reversal_rank")
    if not data:
        raise RuntimeError("东财 60 日涨幅榜无响应")
    rows = ((data.get("data") or {}).get("diff")) or []
    if isinstance(rows, dict):
        rows = list(rows.values())
    return rows


def rows_from_zt(pool_entries: list[dict], quotes: dict) -> list[dict]:
    """涨停池条目 + 腾讯行情 → 与 clist 同构的行（纯函数）。"""
    rows = []
    for p in pool_entries or []:
        code = str(p.get("code") or "")
        if not code:
            continue
        q = quotes.get(code) or {}
        rows.append({
            "f12": code,
            "f14": q.get("name") or p.get("name") or "",
            "f2": q.get("price"),
            "f3": q.get("pct"),
            "f21": q.get("float_cap") if q.get("float_cap") is not None else (q.get("float_market_cap") or 0),
            "f24": None,
            "f100": p.get("hybk") or p.get("industry") or "",
            "f124": q.get("data_time"),
        })
    return rows


def rows_from_sina(sina_rows: list[dict]) -> list[dict]:
    """新浪涨幅榜 → 与 clist 同构的行（纯函数）。"""
    out = []
    for r in sina_rows or []:
        code = str(r.get("code") or "")
        if not code:
            continue
        out.append({
            "f12": code,
            "f14": r.get("name") or "",
            "f2": r.get("price"),
            "f3": r.get("pct"),
            "f21": (float(r.get("float_cap_yi") or 0) * 1e8),
            "f24": None,
            "f100": "",
            "f124": None,
        })
    return out


def _klines_from_em(code: str, limit: int) -> list[dict]:
    """东财 push2his 日K（前复权 `fqt=1`）。"""
    from dragon_quant.providers.eastmoney import (
        BASE_HIS, REFERERS, _fetch, _get_ut_token, _secid, get_em,
    )
    params = {
        "secid": _secid(code), "klt": "101", "fqt": "1",
        "lmt": str(limit), "end": "20500101",
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57",
        "ut": _get_ut_token(),
    }
    url = f"{BASE_HIS}/api/qt/stock/kline/get?{urllib.parse.urlencode(params)}"
    data = _fetch(url, REFERERS.get("kline", "https://quote.eastmoney.com/"),
                  get_em(), endpoint="reversal_kline")
    klines = ((data or {}).get("data") or {}).get("klines") or []
    bars = []
    for line in klines:
        p = str(line).split(",")
        if len(p) < 6:
            continue
        try:
            bars.append({"date": p[0], "open": float(p[1]), "close": float(p[2]),
                         "high": float(p[3]), "low": float(p[4]), "vol": float(p[5])})
        except ValueError:
            continue
    return bars


def _klines_from_tencent(code: str, limit: int) -> list[dict]:
    """腾讯 `ifzq` 前复权日K（`qfqday`）。会 501 限流，作为第一档。"""
    from dragon_quant.board_scan import _http_json
    prefix = "sh" if str(code).startswith(("6", "9")) else (
        "bj" if str(code).startswith(("4", "8")) else "sz")
    url = (f"https://ifzq.gtimg.cn/appstock/app/fqkline/get"
           f"?param={prefix}{code},day,,,{limit},qfq")
    data = _http_json(url, referer="https://gu.qq.com/", timeout=8)
    node = (data.get("data") or {}).get(f"{prefix}{code}") or {}
    rows = node.get("qfqday") or node.get("day") or []
    bars = []
    for line in rows:
        try:
            bars.append({"date": str(line[0]), "open": float(line[1]), "close": float(line[2]),
                         "high": float(line[3]), "low": float(line[4]),
                         "vol": float(line[5]) if len(line) > 5 else 0.0})
        except (ValueError, IndexError, TypeError):
            continue
    return bars


def _klines_from_sina(code: str, limit: int) -> list[dict]:
    """新浪日K；腾讯限流时作为第二档，不依赖 Cookie。"""
    from dragon_quant.board_scan import _http_get
    prefix = "sh" if str(code).startswith(("6", "9")) else "sz"
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "CN_MarketData.getKLineData?"
           + urllib.parse.urlencode({
               "symbol": f"{prefix}{code}", "scale": "240",
               "ma": "no", "datalen": str(limit),
           }))
    body = _http_get(url, referer="https://finance.sina.com.cn/",
                     encoding="utf-8", timeout=8)
    rows = json.loads(body)
    bars = []
    for line in rows if isinstance(rows, list) else []:
        try:
            bars.append({
                "date": str(line["day"]),
                "open": float(line["open"]),
                "close": float(line["close"]),
                "high": float(line["high"]),
                "low": float(line["low"]),
                "vol": float(line.get("volume") or 0),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return bars


def _klines_from_xueqiu(code: str, limit: int) -> list[dict]:
    """雪球日K（前复权，需 Cookie），当第三档。"""
    from dragon_quant.data import get_kline
    out = []
    for k in get_kline(code, days=limit) or []:
        try:
            day = __import__("time").strftime("%Y-%m-%d",
                                              __import__("time").localtime(float(k.timestamp) / 1000))
            out.append({"date": day, "open": float(k.open), "close": float(k.close),
                        "high": float(k.high), "low": float(k.low), "vol": float(k.volume or 0)})
        except (TypeError, ValueError, AttributeError):
            continue
    return out


def fetch_daily_bars(code: str, limit: int = 80) -> list[dict]:
    """日K（前复权优先）。腾讯 → 新浪 → 雪球 → 东财。"""
    errors = []
    for name, fn in (("腾讯", _klines_from_tencent),
                     ("新浪", _klines_from_sina),
                     ("雪球", _klines_from_xueqiu),
                     ("东财", _klines_from_em)):
        try:
            bars = fn(code, limit)
            if bars:
                return bars
            errors.append(f"{name}: 返回空")
        except Exception as exc:                    # noqa: BLE001
            errors.append(f"{name}: {type(exc).__name__}")
    raise RuntimeError(f"{code} 日K 全部失败（" + "；".join(errors) + "）")


def _parse_ths_limit_pool(data: dict) -> list[dict]:
    """同花顺涨停池原始 JSON → 统一中间行。"""
    out = []
    for row in ((data or {}).get("data") or {}).get("info") or []:
        code = str(row.get("code") or "")
        if not code:
            continue
        try:
            board_count = int(row.get("high_days_value") or 1)
        except (TypeError, ValueError):
            board_count = 1
        out.append({
            "code": code,
            "name": str(row.get("name") or ""),
            "pct": row.get("change_rate"),
            "latest": row.get("latest"),
            "concept": str(row.get("reason_type") or ""),
            "board_count": board_count,
            "first_seal": str(row.get("first_limit_up_time") or ""),
        })
    return out


def _fetch_ths_limit_pool(ymd: str) -> list[dict]:
    """同花顺单日涨停池（必要时翻页）。失败向上抛出，由池子降级链处理。"""
    from dragon_quant.board_scan import _http_get
    base = "https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool"
    out = []
    for page in range(1, 5):
        query = urllib.parse.urlencode({
            "page": str(page), "limit": "100",
            "field": "199112,10,9001,330323,330324",
            "filter": "HS,GEM2STAR", "order_field": "330324",
            "order_type": "0", "date": ymd,
        })
        data = json.loads(_http_get(
            f"{base}?{query}", referer="https://data.10jqka.com.cn/",
            encoding="utf-8", timeout=12,
        ))
        if data.get("status_code") not in (0, "0"):
            raise RuntimeError(str(data.get("status_msg") or "同花顺涨停池返回错误"))
        rows = _parse_ths_limit_pool(data)
        out.extend(rows)
        total = int((((data.get("data") or {}).get("page") or {}).get("total") or 0))
        if not rows or total <= len(out):
            break
    return out


def fetch_pool_ths(days: int = ZT_DAYS,
                   now: Optional[datetime] = None) -> list[dict]:
    """近 N 个交易日同花顺涨停池并集；腾讯批量行情补实时值与流通市值。"""
    from dragon_quant.providers.tencent import TencentProvider
    now = now or datetime.now()
    merged: dict[str, dict] = {}
    d = now
    nonempty_days = 0
    for _ in range(max(1, days) * 3):
        rows = _fetch_ths_limit_pool(d.strftime("%Y%m%d"))
        if rows:
            nonempty_days += 1
            for row in rows:
                merged.setdefault(row["code"], row)
        d -= timedelta(days=1)
        if nonempty_days >= days:
            break
    if not merged:
        return []

    quotes = {
        q.code: q for q in TencentProvider().batch_get_quotes(list(merged))
    }
    out = []
    for code, row in merged.items():
        q = quotes.get(code)
        concept = (row.get("concept") or "").split("+", 1)[0].strip()
        out.append({
            "code": code, "f12": code,
            "f14": (q.name if q else row.get("name")) or "",
            "name": (q.name if q else row.get("name")) or "",
            "price": (q.price if q else row.get("latest")),
            "pct": (q.pct if q else row.get("pct")),
            "f3": (q.pct if q else row.get("pct")),
            "float_market_cap": (q.float_market_cap if q else None),
            "f21": (q.float_market_cap if q else None),
            "f24": None, "f100": concept, "f124": None,
            "hybk": concept, "lbc": row.get("board_count"),
            "fbt": row.get("first_seal"),
        })
    return out


def fetch_pool_zt(days: int = ZT_DAYS) -> list[dict]:
    """近 N 日涨停池（东财），按日合并去重。失败返回空。"""
    from dragon_quant import peers
    from dragon_quant.providers.tencent import TencentProvider
    prov = TencentProvider()
    merged: dict[str, dict] = {}
    today = datetime.now()
    seen: set[str] = set()
    d = today
    for i in range(days):
        if d.strftime("%Y%m%d") in seen:
            break
        seen.add(d.strftime("%Y%m%d"))
        ymd = d.strftime("%Y%m%d")
        try:
            pool = peers._fetch_zt_pool(ymd) or []
        except Exception:
            pool = []
        if not pool:
            # 往回退一个自然日（跨月/跨年也要正确）
            d = d - timedelta(days=1)
            continue
        quotes = {q.code: q for q in prov.batch_get_quotes([p.get("code") for p in pool])}
        for p in pool:
            code = str(p.get("code") or "")
            if not code or code in merged:
                continue
            q = quotes.get(code)
            merged[code] = {
                "code": code,
                "f12": code,
                "f14": (q.name if q else str(p.get("n") or "")),
                "name": (q.name if q else str(p.get("n") or "")),
                "price": (q.price if q else None),
                "pct": (q.pct if q else None),
                "f3": (q.pct if q else None),
                "float_market_cap": (q.float_market_cap if q else None),
                "f21": (q.float_market_cap if q else None),
                "data_time": (q.data_time if hasattr(q, "data_time") else None),
                "hybk": p.get("hybk") or "",
                "lbc": p.get("lbc"),
                "fbt": p.get("fbt"),
            }
    return list(merged.values())


def fetch_pool_sina() -> list[dict]:
    """新浪当日涨幅榜（最后兜底）。失败返回空。"""
    from dragon_quant.board_scan import fetch_gainers_sina
    return rows_from_sina(fetch_gainers_sina(pages=1))


def fetch_pool() -> tuple[list[dict], str, Optional[str]]:
    """取强势池：同花顺近5日涨停池 → 新浪涨幅榜 → 东财双备份。"""
    errors = []
    try:
        rows = fetch_pool_ths()
        if rows:
            return rows, SOURCE_ZT_THS["name"], None
        errors.append("同花顺涨停池返回空")
    except Exception as exc:                        # noqa: BLE001
        errors.append(f"同花顺涨停池: {type(exc).__name__}")
    try:
        rows = fetch_pool_sina()
        if rows:
            return rows, SOURCE_SINA["name"], (
                "同花顺近5日涨停池不可用（" + "；".join(errors) + "），已回退到"
                "「新浪当日涨幅榜」：候选更集中在今天强势股")
    except Exception as exc:                        # noqa: BLE001
        errors.append(f"新浪涨幅榜: {type(exc).__name__}")
    try:
        rows = _clist_rank("f24", pz=POOL_SCAN)
        if rows:
            return rows, SOURCE_RANK["name"], (
                "同花顺涨停池与新浪涨幅榜不可用（" + "；".join(errors) + "），"
                "已回退到「东方财富60日涨幅榜」")
    except Exception as exc:                        # noqa: BLE001
        errors.append(f"东财60日榜: {type(exc).__name__}")
    try:
        rows = fetch_pool_zt()
        if rows:
            return rows, SOURCE_ZT["name"], (
                "同花顺、新浪与东财60日榜都不可用（" + "；".join(errors) + "），"
                "已回退到「东方财富近5日涨停池」")
    except Exception as exc:                        # noqa: BLE001
        errors.append(f"东财涨停池: {type(exc).__name__}")
    raise RuntimeError("强势池全部不可用（" + "；".join(errors) + "）")


def _saved_scores_path() -> Path:
    """当日买点结论缓存文件：<DQ_DATA_DIR>/reversal_scores_YYYY-MM-DD.json。"""
    from dragon_quant.storage.paths import DATA_DIR
    return Path(DATA_DIR) / ("reversal_scores_" + datetime.now().strftime("%Y-%m-%d") + ".json")


def _load_saved_scores() -> dict[str, dict]:
    """读当日保存的买点结论；文件损坏/不存在都返回空，不阻断扫描。"""
    try:
        p = _saved_scores_path()
        if not p.is_file():
            return {}
        blob = json.loads(p.read_text(encoding="utf-8"))
        return {str(k): dict(v) for k, v in (blob.get("rows") or {}).items() if isinstance(v, dict)}
    except Exception:
        return {}


def _save_buy_scores(rows: list[dict]) -> dict[str, dict]:
    """只保存明确的当日买点（buy），供实时刷新稳定结论。返回 saved_scores。"""
    out: dict[str, dict] = {}
    today = datetime.now().strftime("%Y-%m-%d")
    for r in rows:
        if r.get("verdict_key") != "buy":
            continue
        out[str(r.get("code"))] = {
            "code": r.get("code"), "name": r.get("name"),
            "score_date": r.get("bars_as_of") or r.get("intraday", {}).get("date") or today,
            "verdict": r.get("verdict"), "verdict_key": "buy",
            "score": r.get("score"), "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
    try:
        p = _saved_scores_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"rows": out, "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    return out


def reset_cache() -> None:
    """清空反抽相关进程内缓存（供测试与手动调试使用）。"""
    with _cache_lock:
        _kline_cache.clear()
        _pool_cache["ts"] = 0.0
        _pool_cache["data"] = None


def _cached_bars(code: str, ymd: str, force: bool) -> list[dict]:
    key = (code, ymd)
    with _cache_lock:
        if not force and key in _kline_cache:
            return _kline_cache[key]
    bars = fetch_daily_bars(code)
    with _cache_lock:
        _kline_cache[key] = bars
    return bars


def collect(force: bool = False, limit: int = POOL_LIMIT,
            now: Optional[datetime] = None,
            mode: str = "prev_close",
            saved_scores: Optional[dict[str, dict]] = None) -> dict:
    """跑一轮核心反抽筛选。

    `mode`：
    - `"prev_close"`（默认）：保持旧口径，只用昨日收盘日K；
    - `"live"`：点按钮刷新时，拉实时行情 + 消息面，把今日盘面临时并入计算，
      结合已发布与后续几天的公告/资讯给买卖建议；不落盘、不轮询。
    """
    now = now or datetime.now()
    mode = (mode or "prev_close").lower()
    if mode not in ("prev_close", "live"):
        mode = "prev_close"
    ymd = now.strftime("%Y%m%d")
    if saved_scores is None and mode == "live":
        saved_scores = _load_saved_scores()
    stamp = time.time()

    with _cache_lock:
        if (not force and _pool_cache["data"]
                and stamp - _pool_cache["ts"] < TTL_POOL):
            data = dict(_pool_cache["data"])
            data["cached"] = True
            return data

    error = None
    degraded = None
    pool_source = ""
    rows: list[dict] = []
    pool_n = 0
    excluded_bj = 0
    failed = 0
    intraday_attached = 0
    intraday_failed = 0
    intraday_skipped = 0
    exec_n = 0
    last_bar_date = ""
    try:
        pool, pool_source, degraded = fetch_pool()
        pool_n = len(pool)
        # 北交所没有交易权限 → 先从池子里剔掉，再取前 limit 只（否则白占名额）
        target_rows, dropped = partition_pool(pool, EXCLUDE_BJ)
        excluded_bj = len(dropped)
        targets = target_rows[:max(1, limit)]
        if mode == "live" and REALTIME_ENABLED:
            # 先批量拿实时行情，后面循环里才有数据可合成今日临时 bar
            _prefetch_codes = [str(x.get("f12") or "") for x in targets]
            _fetch_live_quotes(_prefetch_codes, force=True)
        for i, r in enumerate(targets, 1):
            code = str(r.get("f12") or "")
            name = str(r.get("f14") or "")
            if not code:
                continue
            try:
                bars = _cached_bars(code, ymd, force)
            except Exception:                   # noqa: BLE001
                failed += 1                     # 不要让"取数失败"静默变成空表
                continue
            if mode == "live":
                # 盘中实时刷新：不丢今日 bar，而是用实时快照临时合成今日 bar 参与计算
                live = _live_quote_cache.get(code)
                if live:
                    # 东财实时接口只给秒级时间戳（f124），没有日期字符串 → 自己算
                    if live.get("time") and len(str(live["time"])) >= 10:
                        live_day = str(live["time"])[:10]
                    elif live.get("time") and str(live.get("time")).isdigit():
                        live_day = datetime.fromtimestamp(float(live["time"])).strftime("%Y-%m-%d")
                    else:
                        live_day = now.strftime("%Y-%m-%d")
                    if live_day and live_day != bars[-1].get("date"):
                        ctx = {"phase": "live", "merged": True,
                               "source": live.get("source"), "price": live.get("price"),
                               "prev_close": live.get("prev_close"), "pct": live.get("pct"),
                               "low": live.get("low"), "high": live.get("high"),
                               "volume": live.get("volume")}
                        bars = bars + [{"date": live_day,
                                        "open": live.get("open") or live.get("price"),
                                        "close": live.get("price"),
                                        "high": max(x for x in (live.get("high"), live.get("price")) if x is not None),
                                        "low": min(x for x in (live.get("low"), live.get("price")) if x is not None),
                                        "vol": float(live.get("volume") or 0)}]
                        intraday_attached += 1
                    elif live_day == bars[-1].get("date"):
                        ctx = {"phase": "close", "merged": False,
                               "source": live.get("source"), "price": live.get("price"),
                               "prev_close": live.get("prev_close"), "pct": live.get("pct"),
                               "low": live.get("low"), "high": live.get("high"),
                               "volume": live.get("volume")}
                    else:
                        ctx = {"phase": "closed", "merged": False}
                else:
                    ctx = {"phase": "closed", "merged": False,
                           "note": "实时行情缺失，按昨收计算"}
            else:
                # 盘中：丢掉今日那根未完成的 bar，否则回撤/到位/量比会每秒跳变
                bars = drop_partial_bar(bars, now)
                ctx = {"phase": "closed", "merged": False}
            if bars:
                last_bar_date = bars[-1].get("date") or last_bar_date
            news = fetch_stock_news(code, name) if NEWS_ENABLED and mode == "live" else None
            if mode == "live" and not (news or {}).get("ok"):
                intraday_failed += 1
            sixty = r.get("f24")
            # 手动 live 刷新：只有上一轮盘中明确给出买点的票才复用结论，
            # 避免盘中振幅把“买点”反复改成“观察”；破位/涨停仍会降级。
            saved = (saved_scores or {}).get(code)
            if saved and bars:
                saved_day = str(saved.get("score_date") or "")
                last_day = str(bars[-1].get("date") or "")
                if saved_day and last_day and saved_day < last_day:
                    saved = None
            scored = score_stock(code, name, bars,
                                 rank_pct=sixty if isinstance(sixty, (int, float)) else None,
                                 live_quote=(live if mode == "live" else None),
                                 news=news, score_result=saved)
            if scored is None:
                continue
            scored["sector"] = r.get("f100") or ""
            scored["float_cap_yi"] = (round(r["f21"] / 1e8, 2)
                                      if isinstance(r.get("f21"), (int, float)) else None)
            scored["clist_pct"] = r.get("f3")
            # 点位口径：实时/盘中时用**实时现价**直接缩放昨收口径的均线计划，
            # 保证可挂单价格与当前市价一致；昨收模式仍按旧逻辑换算。
            base_close = (bars[-2]["close"] if ctx.get("merged") and len(bars) >= 2
                          else (bars[-1]["close"] if bars else None))
            # 注意：base_close 可能就是"进行中"的今日 bar 收盘，直接除会丢掉今日涨幅。
            # 所以若最后一根是今日，退一天用昨收。
            if bars and bars[-1].get("date") == now.strftime("%Y-%m-%d") and len(bars) >= 2:
                base_close = bars[-2]["close"]
            fq_close = base_close
            # 东财/腾讯盘中日K已含"进行中"的今日 bar：用实时行情核对它
            # （若不一致，用实时价更新当日 bar 收盘价，保证计算不滞后）。
            if mode == "live" and bars and bars[-1].get("date") == now.strftime("%Y-%m-%d") \
                    and ctx.get("price") and isinstance(bars[-1].get("close"), (int, float)):
                live_price = float(ctx["price"])
                if abs(live_price - float(bars[-1]["close"])) / max(float(bars[-1]["close"]), 1e-9) >= 0.005:
                    bars[-1]["close"] = live_price
                    bars[-1]["high"] = max(bars[-1]["high"], live_price)
                    bars[-1]["low"] = min(bars[-1]["low"], live_price)
            if mode == "live" and ctx.get("price") and fq_close:
                scale = float(ctx["price"]) / fq_close
                if abs(scale - 1) >= 0.001:
                    scored["plan"] = rescale_plan(scored.get("plan") or {}, scale)
                    # 缺口/摆动点是绝对价位，必须和 plan 一起换到现价口径
                    scored["tech"] = ri.rescale_tech(scored.get("tech"), scale)
                    scored["tech_flags"] = ri.tech_flags(scored.get("tech"),
                                                         scored.get("verdict_key"))
                scored["close"] = round(float(ctx["price"]), 2)
                scored["pct"] = round(float(ctx["pct"] or 0.0), 2)
            else:
                # 昨收模式：明确保持「上一交易日收盘」口径，不做现价换算，
                # 避免用户想看昨收口径时被盘中现价污染。
                scored["price_basis"] = "prev_close"
            scored["live_context"] = ctx
            rows.append(scored)
    except Exception as exc:                        # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"

    ranked = rank_stocks(rows, top=min(30, max(1, limit)))

    # ── 实时行情批量拉取 + 消息面闸门 ──
    if mode == "live" and REALTIME_ENABLED:
        codes = [r["code"] for r in ranked]
        quotes = _fetch_live_quotes(codes, force=True)
        now_iso = now.strftime("%Y-%m-%d")
        for r in ranked:
            q = quotes.get(r["code"]) or {}
            intraday = _intraday_flags(
                q.get("price"), q.get("prev_close") or r.get("close"),
                q.get("low"), q.get("high"), r.get("supports") or {},
                r.get("drawdown_pct"))
            r["intraday"] = intraday
            if q.get("price"):
                r["intraday"]["phase"] = "live"
                fq_close = float(r["close"])
                scale = float(q["price"]) / fq_close
                if abs(scale - 1) >= 0.001:
                    r["plan"] = rescale_plan(r.get("plan") or {}, scale)
                    r["tech"] = ri.rescale_tech(r.get("tech"), scale)
                    r["tech_flags"] = ri.tech_flags(r.get("tech"), r.get("verdict_key"))
                r["close"] = round(float(q["price"]), 2)
                r["pct"] = round(float(q["pct"] or 0.0), 2)
            r["news"] = r.get("news") or {}
            r["plan"] = gate_by_news(r.get("plan") or {}, r.get("news"))
            r["plan_basis"] = "live" if q.get("price") else "prev_close"

    # ── 外围情绪闸门：决定"今天能不能执行、几成仓、怎么卖" ──
    gm = _global_mood()
    band = (gm or {}).get("band") or "unknown"
    for r in ranked:
        r["plan"] = gate_by_global(r.get("plan") or {}, band, r["verdict_key"],
                                   r.get("drawdown_pct"))
        # 技术面闸门放在最后：RSI 超买 / MACD 死叉 / 头顶缺口压力 / 空头排列
        # 只降级不升级，且不会把仓位从 10% 提到更高。
        r["plan"] = ri.apply_tech_gate(r["plan"], r.get("tech"), r["verdict_key"])
        r["tech_flags"] = ri.tech_flags(r.get("tech"), r["verdict_key"])
        if (r["plan"].get("today_action") or "") in ("执行", "小仓试"):
            exec_n += 1

    exec_rows = [r for r in ranked
                 if (r.get("plan") or {}).get("today_action") in ("执行", "小仓试")]
    pos_cap = ("20%" if band in ("hot", "warm", "neutral", "unknown")
               else "10%")     # 冷/冰市：每日总仓位上限减半
    today = {
        "band": band,
        "label": (gm or {}).get("label") or "未知",
        "weighted_pct": (gm or {}).get("weighted_pct"),
        "actionable": exec_n,
        "codes": [f"{r['code']}{r['name']}" for r in exec_rows[:4]],
        "position_cap": pos_cap,
        "note": ("外围" + str((gm or {}).get("label") or "未知")
                 + "：今日可执行 " + str(exec_n) + " 只，总仓位上限 " + pos_cap
                 + ("；冷市只做最深回撤的核心票" if band in ("cool", "ice") else "")),
    }
    if error is None and failed and not rows:
        # 全失败（通常是东财瞬时 502）必须报出来，不能装作"今天没标的"
        error = f"日K 全部取数失败（{failed} 只），大概率是东财限流，稍后重试"
    elif error is None and failed:
        error = f"有 {failed} 只日K 取数失败（已跳过），结果可能不完整"
    intraday_meta = {"attached": intraday_attached, "failed": intraday_failed,
                     "skipped": intraday_skipped}
    fetched_at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    news_meta = {k: v for k, v in _news_stats.items() if k != "disabled"}
    counts = {
        "pool": pool_n, "checked": len(rows), "buy": sum(1 for r in rows if r.get("verdict_key") == "buy"),
        "watch": sum(1 for r in rows if r.get("verdict_key") == "watch"),
        "skip": sum(1 for r in rows if r.get("verdict_key") == "skip"),
        "failed": failed, "excluded_bj": excluded_bj,
    }
    pool_info = next(
        (src for src in (SOURCE_ZT_THS, SOURCE_SINA, SOURCE_RANK, SOURCE_ZT)
         if src["name"] == pool_source),
        SOURCE_ZT_THS,
    )
    result = {
        "ok": error is None,
        "error": error,
        "degraded": degraded,
        "pool_source": pool_source,
        "bars_as_of": last_bar_date,
        "intraday_trimmed": mode == "prev_close" and intraday_meta.get("skipped", 0) > 0,
        "mode": mode,
        "fetched_at": fetched_at,
        "counts": counts,
        "intraday_meta": intraday_meta,
        "news_meta": news_meta,
        "today": today,
        "rows": rows,
        "params": {"limit": limit, "mode": mode, "news_enabled": NEWS_ENABLED},
        "sources": {"pool": pool_info, "kline": SOURCE_KLINE},
        "note": ("prev_close 默认只用上一交易日收盘日K；live 为手动实时刷新："
                 "拉现价/高低量与个股公告+资讯，把今日盘面和后续事件并入执行闸门，"
                 "不轮询、不自动下单。"),
    }
    return result
