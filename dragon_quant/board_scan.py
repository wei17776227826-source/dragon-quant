"""首板打板策略（通道A 触板 + 通道B 炸板回封）—— 供 H5「扫榜 · 首板打板」页签。

## 规则来源

用户提供的策略截图（2026-11），要点逐条落地在本模块：

**选股池**：全市场「首板触板」事件（当日最高价触及涨停价，封住/炸板都算，且昨日未涨停）。
**扫描时段**：09:30-11:30、13:00-14:35。
**温度（仅提示，不自动停手）**：昨日涨停家数 ≥80 最高档；60~79 中性；<60 谨慎。不因热加仓。

**前置排除**：*ST / ST / 退市整理股、科创板 688/689 一律不打。

**通道A（触板瞬间五条件）**
1. 市值：主档 **流通市值 ≤50 亿**；50~70 亿一票否决；副档 ≥70 亿（仓位减半）。
2. 低位：近 5 日涨幅 ≤0 **或** 距 20 日高点 ≥8% 空间。
3. 触板 bar 不放巨量：触板那一分钟的量 ≤ 触板前每分钟均量 × 3。
4. 触板前累计成交额 ≤ 1 亿。
5. 时间：≤10:30 稳健档；13:00-14:30 精选档（最高优先）；>14:30 禁打。

**通道B（炸板回封）**：浅破板 ≤3% + 累计换手 <3%（3~8% 小仓、≥8% 否决）+ 回封 ≤14:00；不看市值。
另有 S1c 观察档（浅破板 + 换手<3% + 回封 ≤10:30）：**只观察不实打**。

**仓位**：每日 ≤2 只、单票 ≤10%、副档减半；优先级 精选 > 稳健 > 副档 > B。

## 两层执行（性能与诚实度的折中）

- `mode="fast"`：涨幅榜（2 页）+ 今日/昨日涨停池 + 5 日涨幅批量（腾讯 f63），
  能算的条件当场算；**③④ 与通道B 依赖分时，标 "待深度校验"**，绝不假装通过。
- `mode="deep"`：对 fast 排序后的前 N 只，逐只拉**当日分时**（触板时刻/触板bar量/触板前累计额/
  炸板深度/回封时间）与**日K**（20 日高点），补齐全部条件。

实测成本（2026-11-19 盘中）：5 日涨幅批量 0.20s / 单只分时 0.19s / 单只日K 0.16s。

> ⚠️ 只读：输出候选与条件判定，**不推送买入、不下单**。
"""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from typing import Optional

WINDOWS: tuple[tuple[int, int], ...] = ((9 * 60 + 30, 11 * 60 + 30), (13 * 60, 14 * 60 + 35))
TOP_N = 60
THETA = 0.003                 # 板上换手率阈值 0.3%
TTL_FAST = 25                 # 实时层缓存（秒）：与前端 30s 刷新对齐，少打东财
TTL_DEEP = 60                 # 深度层缓存（秒）
GAINER_PAGES = 2
CAP_MAIN = 50.0               # 主档：流通市值 ≤50 亿
CAP_SUB = 70.0                # 副档：≥70 亿；50~70 一票否决
PRE_AMOUNT_LIMIT = 1e8        # 触板前累计成交额 ≤1 亿
VOL_RATIO_LIMIT = 3.0         # 触板 bar ≤ 前均量 3 倍
B_SHALLOW_DROP = 3.0          # 通道B：浅破板 ≤3%
B_TURNOVER_OK = 3.0           # 通道B：累计换手 <3% 正常
B_TURNOVER_VETO = 8.0         # 通道B：≥8% 否决
B_REFILL_DEADLINE = "14:00"
DEEP_LIMIT = 8                # 深度校验默认只跑前 8 只
# 为什么是 8：东财 push2his 的分时/日K 每只 2 个请求，走 DoH+curl 约 2s/请求，
# 20 只实测 46s（HTTP 会挂太久）；8 只约 18s，可接受。要更多用 ?deep_limit= 调。

SOURCE_GAINERS = {"name": "东方财富·涨幅榜",
                  "url": "https://quote.eastmoney.com/center/gridlist.html#hs_a_board"}
SOURCE_POOL = {"name": "东方财富·涨停池",
               "url": "https://quote.eastmoney.com/ztb/detail#type=ztgc"}
SOURCE_MINUTE = {"name": "腾讯·分时",
                 "url": "https://gu.qq.com/sh000001/gp"}
SOURCE_KLINE = {"name": "腾讯·日K", "url": "https://gu.qq.com/sh000001/gp"}

_FIELDS = "f2,f3,f8,f12,f14,f15,f17,f18,f20,f21,f100,f124"
_cache: dict = {"fast": (0.0, None), "deep": (0.0, None)}
_cache_lock = threading.Lock()
# 深度富化的**当日缓存**：{(code, ymd): {...}}。
# 打板候选一天内反复刷新，同一只票没必要反复拉分时/日K（东财每只 2 个请求、约 5s），
# 首次慢、之后直接命中 —— 这是让"30 秒刷新"可行的关键。
_enrich: dict = {}
_enrich_lock = threading.Lock()


# ════════════════════════════════════════════════════════════
# 一、纯函数
# ════════════════════════════════════════════════════════════

def _round_price(x: float) -> float:
    """A 股价格四舍五入到分。不能用内置 round（银行家舍入：round(4.015,2)=4.01，实际涨停价 4.02）。"""
    return math.floor(x * 100 + 0.5) / 100


def limit_ratio(code: str, name: str = "") -> float:
    """涨停幅度：主板 10% / 创业板·科创板 20% / 北交所 30% / 主板 ST 5%。"""
    code, name = str(code or ""), str(name or "").upper()
    if code.startswith(("30", "68")):
        return 0.20
    if code.startswith(("8", "4", "9")):
        return 0.30
    if "ST" in name:
        return 0.05
    return 0.10


def limit_price(prev_close: float, code: str, name: str = "") -> float:
    return _round_price(float(prev_close) * (1 + limit_ratio(code, name)))


def excluded(code: str, name: str) -> Optional[str]:
    """前置排除：ST/*ST/退市整理、科创板 688/689。返回排除原因，None 表示保留。"""
    nm = str(name or "").upper()
    if "ST" in nm:
        return "ST/*ST"
    if "退" in str(name or ""):
        return "退市整理"
    if str(code or "").startswith(("688", "689")):
        return "科创板(688/689)"
    return None


def cap_tier(float_cap_yi: Optional[float]) -> dict:
    """市值档：≤50 亿主档 / 50~70 一票否决 / ≥70 副档（仓位减半）。"""
    if float_cap_yi is None:
        return {"tier": "unknown", "label": "未知", "position_factor": 0.0}
    v = float(float_cap_yi)
    if v <= CAP_MAIN:
        return {"tier": "main", "label": "主档", "position_factor": 1.0}
    if v < CAP_SUB:
        return {"tier": "veto", "label": "50-70亿·否决", "position_factor": 0.0}
    return {"tier": "sub", "label": "副档·减半", "position_factor": 0.5}


def time_tier(touch_hhmm: Optional[str]) -> dict:
    """触板时间档：≤10:30 稳健 / 13:00-14:30 精选 / >14:30 禁打 / 其余灰色。"""
    if not touch_hhmm or not str(touch_hhmm).strip("-"):
        return {"tier": "unknown", "label": "时间未知", "priority": 99}
    s = str(touch_hhmm).replace(":", "")[:4]
    if len(s) != 4 or not s.isdigit():
        return {"tier": "unknown", "label": "时间未知", "priority": 99}
    hh, mm = int(s[:2]), int(s[2:])
    mins = hh * 60 + mm
    if mins > 14 * 60 + 30:
        return {"tier": "forbidden", "label": "禁打(>14:30)", "priority": 99}
    if mins <= 10 * 60 + 30:
        return {"tier": "steady", "label": "稳健档(≤10:30)", "priority": 2}
    if 13 * 60 <= mins <= 14 * 60 + 30:
        return {"tier": "prime", "label": "精选档(13:00-14:30)", "priority": 1}
    return {"tier": "gray", "label": "灰色时段(10:30-13:00)", "priority": 5}


def low_position_ok(fived_pct: Optional[float],
                    high20: Optional[float], price: Optional[float]) -> dict:
    """条件② 低位：近 5 日涨幅 ≤0 **或** 距 20 日高点 ≥8% 空间。"""
    if fived_pct is not None and fived_pct <= 0:
        return {"ok": True, "why": f"近5日 {fived_pct:+.2f}% ≤ 0"}
    if high20 and price and high20 > 0:
        gap = (float(high20) - float(price)) / float(high20) * 100
        if gap >= 8.0:
            return {"ok": True, "why": f"距20日高点 {gap:.1f}% ≥ 8%"}
        return {"ok": False, "why": f"5日 {fived_pct if fived_pct is not None else '?'}%、"
                                    f"距20日高点仅 {gap:.1f}%"}
    if fived_pct is not None:
        return {"ok": False, "why": f"近5日 {fived_pct:+.2f}% > 0，且缺20日高点"}
    return {"ok": None, "why": "数据不足"}


def touch_fill(sealed: bool, turnover: Optional[float], theta: float = THETA) -> dict:
    """诚实成交：炸板必成交；封死票看换手率是否 ≥ θ。"""
    if not sealed:
        return {"tradable": True, "reason": "炸板，可成交"}
    if turnover is None:
        return {"tradable": None, "reason": "换手缺失"}
    try:
        tv = float(turnover)
    except (TypeError, ValueError):
        return {"tradable": None, "reason": "换手异常"}
    if tv >= theta * 100:
        return {"tradable": True, "reason": f"封死但换手 {tv:.2f}% ≥ 0.3%"}
    return {"tradable": False, "reason": f"封死且换手 {tv:.2f}% < 0.3%"}


def temperature_band(prev_limit_up: Optional[int]) -> dict:
    if prev_limit_up is None:
        return {"band": "unknown", "label": "未知", "note": "昨日涨停家数取不到"}
    if prev_limit_up >= 80:
        return {"band": "hot", "label": "最高档",
                "note": "昨日涨停≥80 家：历史溢价最高档（约 +2.2%/笔），不因热加仓"}
    if prev_limit_up >= 60:
        return {"band": "warm", "label": "中性", "note": "昨日涨停 60~79 家：中性"}
    return {"band": "cold", "label": "谨慎",
            "note": "昨日涨停<60 家：历史净≈+0.35%，谨慎、减仓"}


def in_scan_window(now: Optional[datetime] = None) -> dict:
    now = now or datetime.now()
    mins = now.hour * 60 + now.minute
    weekend = now.weekday() >= 5
    inside = (not weekend) and any(a <= mins <= b for a, b in WINDOWS)
    return {"inside": inside, "now": now.strftime("%H:%M"),
            "windows": ["09:30-11:30", "13:00-14:35"], "is_trading_day": not weekend}


def parse_minute_bars(node: dict) -> list[dict]:
    """腾讯分时（`HHMM 价 累计量(手) 累计额(元)`）→ 每分钟增量列表。"""
    raw = ((node or {}).get("data") or {}).get("data") or []
    out: list[dict] = []
    prev_vol = 0.0
    prev_amt = 0.0
    for line in raw:
        parts = str(line).split()
        if len(parts) < 4:
            continue
        hhmm, price, cum_vol, cum_amt = parts[0], parts[1], parts[2], parts[3]
        try:
            out.append({
                "hhmm": hhmm,
                "price": float(price),
                "vol": max(0.0, float(cum_vol) - prev_vol),      # 手
                "amount": max(0.0, float(cum_amt) - prev_amt),    # 元
                "cum_vol": float(cum_vol),
                "cum_amount": float(cum_amt),
            })
        except (TypeError, ValueError):
            continue
        prev_vol, prev_amt = out[-1]["cum_vol"], out[-1]["cum_amount"]
    return out


def analyse_touch(bars: list[dict], limit_px: float,
                  seal_threshold: float = 0.005, min_pre_bars: int = 10) -> dict:
    """从当日分时里提取触板/炸板/回封特征。

    返回：first_touch / touch_bar_vol / pre_avg_vol / vol_ratio / pre_cum_amount /
    max_drop_pct(炸板深度) / refill_time / broke / note

    ⚠️ **触板过早（前序 bar < `min_pre_bars`）时不给 vol_ratio**：
    开盘就封的票前面只有 1~2 根 bar，算出来的"前均量"极小，量比会爆成几千几万
    （实测出现过 110106 这种荒谬值），必须返回 None 让上层标"无法校验"。
    """
    if not bars:
        return {"first_touch": None, "reason": "无分时数据"}
    idx = next((i for i, b in enumerate(bars) if b["price"] >= limit_px - seal_threshold), None)
    if idx is None:
        return {"first_touch": None, "reason": "当日未触及涨停价"}

    touch_bar = bars[idx]
    pre = bars[:idx]
    pre_avg = (sum(b["vol"] for b in pre) / len(pre)) if pre else 0.0
    pre_amt = pre[-1]["cum_amount"] if pre else 0.0
    vol_ratio = round(touch_bar["vol"] / pre_avg, 2) if (pre_avg > 0 and len(pre) >= min_pre_bars) else None
    note = ""
    if idx == 0:
        note = "开盘即触板（一字/竞价封），③④ 不适用"
    elif len(pre) < min_pre_bars:
        note = f"触板过早（前序仅 {len(pre)} 分钟），③ 无法校验"

    # 触板之后：是否炸板、最深回撤、回封时刻
    after = bars[idx + 1:]
    depth = bars[idx:]
    min_price = min((b["price"] for b in depth), default=limit_px)
    max_drop_pct = (limit_px - min_price) / limit_px * 100 if limit_px else 0.0
    refill = None
    broke = False
    for b in after:
        if b["price"] < limit_px - seal_threshold:
            broke = True
        elif broke and b["price"] >= limit_px - seal_threshold:
            refill = b["hhmm"]
            break

    return {
        "first_touch": f"{touch_bar['hhmm'][:2]}:{touch_bar['hhmm'][2:]}",
        "touch_bar_vol": touch_bar["vol"],
        "pre_avg_vol": round(pre_avg, 2),
        "vol_ratio": vol_ratio,
        "pre_cum_amount": pre_amt,
        "max_drop_pct": round(max_drop_pct, 2),
        "refill_time": (f"{refill[:2]}:{refill[2:]}" if refill else None),
        "broke": broke,
        "note": note,
    }


def high20_from_klines(klines: list) -> Optional[float]:
    """日K → 近 20 日最高价（klines 形如 [date, open, close, high, low, vol]）。"""
    highs = []
    for k in (klines or [])[-20:]:
        try:
            highs.append(float(k[3]))
        except (IndexError, TypeError, ValueError):
            continue
    return max(highs) if highs else None


def build_tier(cap: dict, ttime: dict, channel: str) -> dict:
    """优先级：精选 > 稳健 > 副档 > B（数字越小越优先）。"""
    if channel == "B":
        return {"tier": "B", "priority": 4, "label": "通道B·回封"}
    if ttime.get("tier") == "prime":
        return {"tier": "prime", "priority": 1, "label": "精选档"}
    if ttime.get("tier") == "steady":
        return {"tier": "steady", "priority": 2, "label": "稳健档"}
    if cap.get("tier") == "sub":
        return {"tier": "sub", "priority": 3, "label": "副档"}
    return {"tier": "other", "priority": 9, "label": "其他"}


def rank_rows(rows: list[dict], top_n: int = TOP_N) -> list[dict]:
    """排序：优先级 → 封住优先 → 触板时间早 → 涨幅高。"""
    def key(r: dict):
        prio = (r.get("tier") or {}).get("priority", 9)
        sealed = 0 if r.get("sealed") else 1
        t = str(r.get("first_touch") or r.get("first_seal") or "9999")
        pct = r.get("pct")
        return (prio, sealed, t, -(pct if isinstance(pct, (int, float)) else -999))
    return sorted(rows, key=key)[:top_n]


# ════════════════════════════════════════════════════════════
# 二、取数
# ════════════════════════════════════════════════════════════

def _http_get(url: str, referer: Optional[str] = None, encoding: str = "utf-8",
              timeout: int = 15) -> str:
    ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36")
    headers = {"User-Agent": ua}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    try:
        return raw.decode(encoding)
    except UnicodeDecodeError:
        return raw.decode(encoding, "replace")


def _http_json(url: str, referer: Optional[str] = None, timeout: int = 15) -> dict:
    ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36")
    headers = {"User-Agent": ua}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _clist_page(pn: int, pz: int = 100) -> list[dict]:
    from dragon_quant.providers.eastmoney import (
        BASE, REFERERS, _fetch, _get_ut_token, get_em,
    )
    params = {
        "pn": str(pn), "pz": str(pz), "po": "1", "np": "1",
        "fltt": "2", "invt": "2", "fid": "f3",
        "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048",
        "fields": _FIELDS,
        "ut": _get_ut_token(), "dect": "1", "wbp2u": "|0|0|0|web", "cb": "jQuery_dq",
    }
    url = f"{BASE}/api/qt/clist/get?{urllib.parse.urlencode(params)}"
    data = _fetch(url, REFERERS.get("ranking", "https://quote.eastmoney.com/"),
                  get_em(), endpoint="board_gainers")
    if not data:
        raise RuntimeError("东财涨幅榜无响应（可能被 WAF 限流）")
    rows = (data.get("data") or {}).get("diff") or []
    if isinstance(rows, dict):
        rows = list(rows.values())
    return rows


SOURCE_GAINERS_SINA = {
    "name": "新浪财经·涨幅榜",
    "url": "https://vip.stock.finance.sina.com.cn/mkt/#hs_a",
}
_SINA_RANK = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
              "Market_Center.getHQNodeData?page={page}&num=100&sort=changepercent&asc=0"
              "&node=hs_a&symbol=&_s_r_a=page")


def _norm_em(r: dict) -> Optional[dict]:
    """东财 clist 行 → 统一行（现价/最高/昨收/换手/流通市值亿元）。"""
    code = str(r.get("f12") or "")
    name = str(r.get("f14") or "")
    prev_close, high, last = r.get("f18"), r.get("f15"), r.get("f2")
    if not code or not isinstance(prev_close, (int, float)) or prev_close <= 0:
        return None
    if not isinstance(high, (int, float)) or not isinstance(last, (int, float)):
        return None
    cap = r.get("f21")
    return {
        "code": code, "name": name, "sector": r.get("f100") or "",
        "price": float(last), "prev_close": float(prev_close), "high": float(high),
        "pct": r.get("f3"), "turnover": r.get("f8"),
        "float_cap_yi": round(cap / 1e8, 2) if isinstance(cap, (int, float)) and cap else None,
    }


def _norm_sina(r: dict) -> Optional[dict]:
    """新浪行情中心行 → 统一行。

    字段：`settlement`=昨收、`high`、`trade`=现价、`changepercent`、`turnoverratio`=换手%、
    `nmc`=流通市值（**万元**）、`ticktime`=行情时间。
    """
    code = str(r.get("code") or r.get("symbol") or "")[-6:]
    name = str(r.get("name") or "")
    try:
        prev_close = float(r.get("settlement"))
        high = float(r.get("high"))
        last = float(r.get("trade"))
    except (TypeError, ValueError):
        return None
    if not code or prev_close <= 0:
        return None
    try:
        nmc = float(r.get("nmc"))
        cap_yi = round(nmc / 1e4, 2)          # 万元 → 亿元
    except (TypeError, ValueError):
        cap_yi = None
    return {
        "code": code, "name": name, "sector": "",
        "price": last, "prev_close": prev_close, "high": high,
        "pct": r.get("changepercent"), "turnover": r.get("turnoverratio"),
        "float_cap_yi": cap_yi,
    }


def fetch_gainers_sina(pages: int = GAINER_PAGES) -> list[dict]:
    """新浪涨幅榜（东财被 WAF 封时用）：不依赖 Cookie、实测 0.3s/页。"""
    out: list[dict] = []
    for page in range(1, pages + 1):
        body = _http_get(_SINA_RANK.format(page=page),
                         referer="https://vip.stock.finance.sina.com.cn/mkt/",
                         encoding="gbk")
        rows = json.loads(body)
        if not isinstance(rows, list):
            break
        for r in rows:
            norm = _norm_sina(r)
            if norm:
                out.append(norm)
        if len(rows) < 100:
            break
    return out


def fetch_gainers() -> tuple[list[dict], str]:
    """涨幅榜（统一行）+ 数据源名：**东财优先，失败自动切新浪**。"""
    try:
        raw: list[dict] = _clist_page(1)
        if len(raw) >= 100:
            try:
                raw = raw + _clist_page(2)
            except Exception:
                pass
        rows = [x for x in (_norm_em(r) for r in raw) if x]
        if rows:
            return rows, SOURCE_GAINERS.get("name", "东方财富")
    except Exception:
        pass
    rows = fetch_gainers_sina()
    if rows:
        return rows, SOURCE_GAINERS_SINA["name"]
    raise RuntimeError("东财与新浪涨幅榜都不可用")


def bars_from_klines(klines: list) -> list[dict]:
    """KBar 列表（雪球/东财）→ analyse_touch 需要的 bar 结构。

    KBar 的 volume/amount 是**每分钟**增量，这里补出累计额（analyse_touch 取触板前累计额用）。
    """
    out: list[dict] = []
    running = 0.0
    for k in klines or []:
        try:
            hhmm = time.strftime("%H%M", time.localtime(float(k.timestamp) / 1000))
            amount = float(getattr(k, "amount", 0) or 0)
            running += amount
            out.append({
                "hhmm": hhmm,
                "price": float(getattr(k, "close", 0) or 0),
                "vol": float(getattr(k, "volume", 0) or 0),
                "amount": amount,
                "cum_vol": 0.0,
                "cum_amount": running,
            })
        except (TypeError, ValueError, AttributeError):
            continue
    return out


def klines_to_rows(klines: list) -> list:
    """KBar 列表 → `[date, open, close, high, low, vol]`（给 high20_from_klines 复用）。"""
    rows = []
    for k in klines or []:
        try:
            day = time.strftime("%Y-%m-%d", time.localtime(float(k.timestamp) / 1000))
            rows.append([day, k.open, k.close, k.high, k.low, k.volume])
        except (TypeError, ValueError, AttributeError):
            continue
    return rows


def _em_secid(code: str) -> str:
    from dragon_quant.providers.eastmoney import _secid
    return _secid(code)


def fetch_minute(code: str) -> list[dict]:
    """当日分时（东财 `trends2`，**不复权**，与涨幅榜同口径）。

    ⚠️ 不能退回腾讯/雪球：
    - 腾讯 `web.ifzq.gtimg.cn` 分时会整段 **501**（限流）；
    - 雪球分时是**复权价**（实测 002420 雪球 6.42 / 东财现价 4.02），拿它跟东财算出的
      涨停价比等于永远"未触板"，会得出完全错误的选股结果。
    """
    from dragon_quant.providers.eastmoney import (
        BASE_HIS, REFERERS, _fetch, _get_ut_token, get_em,
    )
    params = {
        "secid": _em_secid(code), "ndays": "1", "iscr": "0",
        "fields1": "f1,f2,f3,f4,f5",
        "fields2": "f51,f52,f53,f54,f55,f56,f57",
        "ut": _get_ut_token(),
    }
    url = f"{BASE_HIS}/api/qt/stock/trends2/get?{urllib.parse.urlencode(params)}"
    data = _fetch(url, REFERERS.get("kline", "https://quote.eastmoney.com/"),
                  get_em(), endpoint="board_minute")
    trends = ((data or {}).get("data") or {}).get("trends") or []
    bars: list[dict] = []
    running = 0.0
    for line in trends:
        parts = str(line).split(",")
        if len(parts) < 7:
            continue
        try:
            hhmm = parts[0].split(" ")[-1].replace(":", "")[:4]
            amount = float(parts[6])
            running += amount
            bars.append({"hhmm": hhmm, "price": float(parts[2]), "vol": float(parts[5]),
                         "amount": amount, "cum_vol": 0.0, "cum_amount": running})
        except (ValueError, IndexError):
            continue
    return bars


def fetch_daily_klines(code: str, days: int = 30) -> list:
    """日K（东财 `kline`，`fqt=0` **不复权**，与现价同口径）→ `[date, open, close, high, low, vol]`。"""
    from dragon_quant.providers.eastmoney import (
        BASE_HIS, REFERERS, _fetch, _get_ut_token, get_em,
    )
    params = {
        "secid": _em_secid(code), "klt": "101", "fqt": "0",
        "lmt": str(int(days)), "end": "20500101",
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57",
        "ut": _get_ut_token(),
    }
    url = f"{BASE_HIS}/api/qt/stock/kline/get?{urllib.parse.urlencode(params)}"
    data = _fetch(url, REFERERS.get("kline", "https://quote.eastmoney.com/"),
                  get_em(), endpoint="board_kline")
    klines = ((data or {}).get("data") or {}).get("klines") or []
    rows = []
    for line in klines:
        parts = str(line).split(",")
        if len(parts) < 6:
            continue
        try:
            rows.append([parts[0], float(parts[1]), float(parts[2]),
                         float(parts[3]), float(parts[4]), float(parts[5])])
        except ValueError:
            continue
    return rows


def _pool_for(iso: str) -> list[dict]:
    from dragon_quant.peers import _fetch_zt_pool
    return _fetch_zt_pool(iso)


def fetch_prev_pool(now: datetime) -> dict:
    """昨日（往前最多 5 天）涨停池：真首板判定 + 温度。"""
    for back in range(1, 6):
        iso = (now.date() - timedelta(days=back)).isoformat()
        try:
            pool = _pool_for(iso)
        except Exception:
            continue
        if pool:
            return {"date": iso, "pool": pool, "count": len(pool)}
    return {"date": "", "pool": [], "count": 0}


def _fived_batch(codes: list[str]) -> dict:
    try:
        from dragon_quant.peers import _fetch_fived
        return _fetch_fived(codes) if codes else {}
    except Exception:
        return {}


# ════════════════════════════════════════════════════════════
# 三、聚合
# ════════════════════════════════════════════════════════════

def _finalize(rows: list[dict], prev: dict) -> list[dict]:
    """统一补：5 日涨幅 / 前置排除 / 市值档 / 时间档 / 诚实成交 / 优先级。"""
    fived = _fived_batch([x["code"] for x in rows]) if rows else {}
    prev_codes = {str(p.get("code")) for p in prev.get("pool") or []}
    for x in rows:
        x["fived_pct"] = fived.get(x["code"])
        x["in_yesterday_pool"] = x["code"] in prev_codes
        x["exclude"] = excluded(x["code"], x["name"])
        x["cap"] = cap_tier(x["float_cap_yi"])
        x["ttime"] = time_tier(x["first_touch"])
        x["fill"] = touch_fill(x["sealed"], x["turnover"])
        x["tier"] = build_tier(x["cap"], x["ttime"], "A")
    return rows


def _rows_from_gainers(norm_rows: list[dict], today: dict) -> list[dict]:
    """统一行 → 触板行（只要最高价触及涨停价，封住/炸板都留）。"""
    parsed = []
    for r in norm_rows:
        code, name = r["code"], r["name"]
        lp = limit_price(r["prev_close"], code, name)
        if r["high"] < lp - 0.005:
            continue
        pool_row = today.get(code) or {}
        first_seal = str(pool_row.get("first_seal") or "")
        touch_hhmm = f"{first_seal[:2]}:{first_seal[2:4]}" if len(first_seal) == 6 else None
        parsed.append({
            "code": code, "name": name, "sector": r.get("sector") or "",
            "price": round(float(r["price"]), 2),
            "prev_close": round(float(r["prev_close"]), 2),
            "high": round(float(r["high"]), 2), "limit_price": lp,
            "pct": r.get("pct"), "turnover": r.get("turnover"),
            "float_cap_yi": r.get("float_cap_yi"),
            "sealed": r["price"] >= lp - 0.005,
            "first_seal": first_seal, "first_touch": touch_hhmm,
            "is_st": "ST" in name.upper(), "is_20cm": code.startswith(("30", "68")),
            "is_bj": code.startswith(("8", "4", "9")),
        })
    return parsed


def _rows_from_pool(today: dict) -> list[dict]:
    """降级：东财涨幅榜被限流时，用**今日涨停池 + 腾讯批量行情**兜底。

    ⚠️ 只有「封住」的股（涨停池里没有炸板股），所以列表会偏保守、缺炸板候选。
    """
    from dragon_quant.providers.tencent import _fetch_gtimg, _parse_gtimg_quote

    codes = [str(p.get("code")) for p in (today or {}).values() if p.get("code")]
    if not codes:
        return []
    quotes = {}
    for i in range(0, len(codes), 60):
        text = _fetch_gtimg(codes[i:i + 60])
        if not text:
            continue
        for line in text.split(";"):
            q = _parse_gtimg_quote(line)
            if q:
                quotes[q.code] = q

    rows = []
    for code, pool_row in (today or {}).items():
        q = quotes.get(code)
        if q is None or not q.prev_close:
            continue
        lp = limit_price(q.prev_close, code, q.name)
        sealed = q.price >= lp - 0.005
        if not sealed:
            continue                                 # 池里的股理论上都封住，异常则跳过
        first_seal = str(pool_row.get("first_seal") or "")
        rows.append({
            "code": code, "name": q.name, "sector": pool_row.get("sector") or "",
            "price": round(float(q.price), 2), "prev_close": round(float(q.prev_close), 2),
            "high": round(float(q.high or q.price), 2), "limit_price": lp,
            "pct": q.pct, "turnover": q.turnover_rate,
            "float_cap_yi": round(q.float_market_cap / 1e8, 2) if q.float_market_cap else None,
            "sealed": True, "first_seal": first_seal,
            "first_touch": (f"{first_seal[:2]}:{first_seal[2:4]}" if len(first_seal) == 6 else None),
            "is_st": "ST" in str(q.name).upper(),
            "is_20cm": code.startswith(("30", "68")),
            "is_bj": code.startswith(("8", "4", "9")),
        })
    return rows


def _base_rows(now: datetime) -> dict:
    """实时层：涨幅榜 → 触板。源顺序：东财 → 新浪 → （都挂了）涨停池+腾讯。"""
    prev = fetch_prev_pool(now)
    today = {str(p.get("code")): p for p in _pool_for(now.date().isoformat())}
    try:
        raw, source = fetch_gainers()
        rows = _finalize(_rows_from_gainers(raw, today), prev)
        return {"raw_count": len(raw), "rows": rows, "prev": prev,
                "degraded": None, "source": source}
    except Exception as exc:                        # noqa: BLE001
        rows = _finalize(_rows_from_pool(today), prev)
        if not rows:
            raise
        return {"raw_count": len(today), "rows": rows, "prev": prev,
                "degraded": f"东财与新浪涨幅榜都不可用（{type(exc).__name__}），"
                            f"已降级为「涨停池+腾讯行情」：仅含封住的股，缺炸板候选",
                "source": "东财涨停池+腾讯行情"}


def apply_channel(x: dict) -> None:
    """判定通道 A / B（B = 炸板后浅破板且回封）。原地写 `channel` / `tier` / `b_note`。"""
    channel = "A"
    if x.get("broke") or not x.get("sealed"):
        drop = x.get("max_drop_pct")
        turnover_now = x.get("turnover")
        refill = x.get("refill_time")
        if (drop is not None and drop <= B_SHALLOW_DROP
                and turnover_now is not None and float(turnover_now) < B_TURNOVER_VETO
                and refill and refill <= B_REFILL_DEADLINE):
            channel = "B"
            x["b_note"] = f"浅破板 {drop:.1f}% / 换手 {turnover_now}% / 回封 {refill}"
            if refill <= "10:30" and float(turnover_now) < B_TURNOVER_OK:
                x["b_note"] += " · S1c 观察档（只观察不实打）"
        else:
            if x.get("sealed") and x.get("broke"):
                x["b_note"] = f"封住但曾炸板（回封 {refill or '—'}），通道B条件未全满足"
            elif not x.get("sealed"):
                x["b_note"] = "炸板且不满足通道B回封条件"
    x["channel"] = channel
    x["tier"] = build_tier(x.get("cap") or {}, x.get("ttime") or {}, channel)


def _global_mood() -> Optional[dict]:
    """外围情绪（120s 缓存）。外围挂了绝不影响打板结果，只返回 None。"""
    try:
        from dragon_quant import global_mood
        return global_mood.collect()
    except Exception:                               # noqa: BLE001
        return None


def collect(mode: str = "fast", force: bool = False,
            now: Optional[datetime] = None, deep_limit: int = DEEP_LIMIT) -> dict:
    """跑一轮（fast=实时快照；deep=再逐只校验 ③④ 与通道B）。"""
    now = now or datetime.now()
    stamp = time.time()
    mode = "deep" if str(mode).lower() == "deep" else "fast"
    ttl = TTL_DEEP if mode == "deep" else TTL_FAST
    with _cache_lock:
        ts, data = _cache[mode]
        if not force and data and stamp - ts < ttl:
            cached = dict(data)
            cached["cached"] = True
            return cached

    window = in_scan_window(now)
    degraded = None
    try:
        base = _base_rows(now)
        rows, error = base["rows"], None
        prev = base["prev"]
        degraded = base.get("degraded")
    except Exception as exc:                        # noqa: BLE001
        rows, error, prev = [], f"{type(exc).__name__}: {exc}", {"pool": [], "count": 0}

    # 首板 + 排除 + 通道判定（通道A 需要 ②③④；通道B 需要分时）
    cands = []
    for x in rows:
        if x["exclude"]:
            continue
        if x["cap"]["tier"] == "veto":
            continue
        if x["in_yesterday_pool"]:                   # 昨日已涨停 → 不是首板
            continue
        cands.append(x)

    # 深度校验（当日缓存：同一只票一天只拉一次分时/日K）
    deep_done = 0
    ymd = now.strftime("%Y%m%d")
    if mode == "deep" and cands:
        target = rank_rows(cands, deep_limit)
        for x in target:
            key = (x["code"], ymd)
            with _enrich_lock:
                cached = _enrich.get(key)
            if cached is not None:
                x.update(cached)
                if not cached.get("deep_error"):
                    deep_done += 1
                x["ttime"] = time_tier(x["first_touch"])
                x["low"] = low_position_ok(x.get("fived_pct"), x.get("high20"), x["price"])
                x["check_vol"] = (None if x.get("vol_ratio") is None
                                  else x["vol_ratio"] <= VOL_RATIO_LIMIT)
                x["check_pre_amount"] = (None if x.get("pre_cum_amount") is None
                                         else x["pre_cum_amount"] <= PRE_AMOUNT_LIMIT)
                apply_channel(x)
                continue

            deep_error = None
            try:
                bars = fetch_minute(x["code"])
            except Exception as exc:                # noqa: BLE001
                bars, deep_error = [], f"分时取数失败：{type(exc).__name__}"
            info = analyse_touch(bars, x["limit_price"]) if bars else {"reason": deep_error}
            if not bars and deep_error is None:
                deep_error = info.get("reason") or "无分时数据"
            # ② 低位：补 20 日高点
            high20 = None
            try:
                high20 = high20_from_klines(fetch_daily_klines(x["code"]))
            except Exception as exc:                # noqa: BLE001
                deep_error = deep_error or f"日K取数失败：{type(exc).__name__}"

            enriched = {
                "first_touch": info.get("first_touch") or x["first_touch"],
                "vol_ratio": info.get("vol_ratio"),
                "pre_cum_amount": info.get("pre_cum_amount"),
                "max_drop_pct": info.get("max_drop_pct"),
                "refill_time": info.get("refill_time"),
                "broke": info.get("broke"),
                "note": info.get("note") or "",
                "high20": high20,
                "deep_error": deep_error,
            }
            x.update(enriched)
            with _enrich_lock:
                _enrich[key] = enriched
            x["ttime"] = time_tier(x["first_touch"])
            x["low"] = low_position_ok(x.get("fived_pct"), high20, x["price"])
            # ③ 放量 / ④ 触板前累计额
            vr = x.get("vol_ratio")
            x["check_vol"] = (None if vr is None else vr <= VOL_RATIO_LIMIT)
            pa = x.get("pre_cum_amount")
            x["check_pre_amount"] = (None if pa is None else pa <= PRE_AMOUNT_LIMIT)
            apply_channel(x)
            if x.get("deep_error") is None:
                deep_done += 1
    # 通道/优先级对所有候选都算一遍（深度未覆盖的行也会得到 A 通道与默认优先级，
    # 避免 `channel` 为 None 让前端显示空）
    for x in cands:
        apply_channel(x)
    ranked = rank_rows(cands, TOP_N)

    def _pass(x: dict) -> bool:
        """A 通道全条件通过（未校验的条件不算通过）。"""
        if x.get("channel") == "B":
            return True
        checks = [x.get("low", {}).get("ok") if isinstance(x.get("low"), dict) else None,
                  x.get("check_vol"), x.get("check_pre_amount"),
                  x["ttime"]["tier"] in ("steady", "prime")]
        return all(c is True for c in checks)

    for x in ranked:
        x["a_all_pass"] = _pass(x)
        x["pending"] = [k for k, v in (("③放量", x.get("check_vol")),
                                       ("④触板前额", x.get("check_pre_amount")),
                                       ("②20日高点", (x.get("low") or {}).get("ok")))
                        if v is None]

    result = {
        "ok": error is None,
        "error": error,
        "degraded": degraded,
        "mode": mode,
        "window": window,
        "temperature": {**temperature_band(prev.get("count")),
                        "prev_limit_up": prev.get("count"),
                        "prev_date": prev.get("date")},
        "counts": {
            "gainers": base["raw_count"] if error is None else 0,
            "touched": len(rows),
            "excluded": len([r for r in rows if r["exclude"]]),
            "candidates": len(cands),
            "shown": len(ranked),
            "deep_checked": deep_done,
        },
        "rows": ranked,
        "deep_limit": deep_limit,
        "params": {"cap_main": CAP_MAIN, "cap_sub": CAP_SUB,
                   "pre_amount_limit": PRE_AMOUNT_LIMIT, "vol_ratio_limit": VOL_RATIO_LIMIT,
                   "b_shallow_drop": B_SHALLOW_DROP, "b_refill_deadline": B_REFILL_DEADLINE,
                   "theta": THETA},
        "as_of": now.strftime("%Y-%m-%d %H:%M:%S"),
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp)),
        "cached": False,
        "global": _global_mood(),
        "gainers_source": (base.get("source") if error is None else ""),
        "sources": {"gainers": (SOURCE_GAINERS_SINA
                                if error is None and "新浪" in str(base.get("source"))
                                else SOURCE_GAINERS),
                    "pool": SOURCE_POOL,
                    "minute": SOURCE_MINUTE, "kline": SOURCE_KLINE},
    }
    with _cache_lock:
        _cache[mode] = (stamp, result)
    return result


def reset_cache() -> None:
    with _cache_lock:
        _cache["fast"] = (0.0, None)
        _cache["deep"] = (0.0, None)


if __name__ == "__main__":                     # 手动体检
    import sys
    mode = "deep" if "--deep" in sys.argv else "fast"
    out = collect(mode=mode, force=True)
    print(json.dumps({k: v for k, v in out.items() if k != "rows"},
                     ensure_ascii=False, indent=2))
    for r in out["rows"][:15]:
        print(f"  {r['code']} {r['name'][:6]:<7} {'封住' if r['sealed'] else '炸板'} "
              f"市值{r['float_cap_yi']}亿 {r['cap']['label']} "
              f"{r['ttime']['label']} {'A全过' if r['a_all_pass'] else '待校验'}")
