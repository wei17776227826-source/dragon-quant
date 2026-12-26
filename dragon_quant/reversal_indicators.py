"""核心反抽的技术指标补充层（纯函数，全部可单测，不联网）。

把 stock-analysis 技能里的指标口径搬进扫榜，但**日K 一律按「从旧到新」**排列
（技能脚本里的 `historical` 是新→旧，这里不能照抄下标方向）。

提供：
- RSI(14)：Wilder 平滑，与常见行情软件一致
- MACD 状态：金叉/死叉在第几天、DIF 在零轴上/下、红绿柱放大还是收缩
- 均线排列：多头/空头/缠绕（MA5/10/20/30）
- 缺口：向上缺口（支撑）/向下缺口（压力），并标记**是否已回补**
- 摆动高低点：左右各 2 根的枢轴高/低，作为压力/支撑
- 技术面画像 `tech_profile()` + 提示 `tech_flags()` + 执行闸门 `apply_tech_gate()`

铁律：
- 只做**降级**，不做升级 —— 技术面提示不能让一只「观察」变成「可买」。
- 数据不足一律返回 None/空，不猜。
"""

from __future__ import annotations

from typing import Optional

# ── 参数 ──
RSI_PERIOD = 14
MACD_FAST, MACD_SLOW, MACD_SIGNAL = 12, 26, 9
GAP_LOOKBACK = 90          # 回看多少根日K找缺口
GAP_MIN_PCT = 0.15        # 小于这个比例的跳空当成噪声，不叫缺口
SWING_LOOKBACK = 60       # 摆动高低点回看
SWING_K = 2               # 左右各 2 根确认
RSI_OVERBOUGHT = 80.0
RSI_OVERSOLD = 20.0
GAP_PRESSURE_NEAR = 6.0   # 上方缺口距现价 6% 内视为「头顶压力」


def rsi_series(closes: list[float], period: int = RSI_PERIOD) -> list[Optional[float]]:
    """RSI 序列（Wilder 平滑）。不足 period+1 根时整列 None。"""
    n = len(closes)
    out: list[Optional[float]] = [None] * n
    if n < period + 1 or period <= 0:
        return out
    gains, losses = [], []
    for i in range(1, n):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    avg_g = sum(gains[:period]) / period
    avg_l = sum(losses[:period]) / period
    if avg_g == 0 and avg_l == 0:
        out[period] = 50.0                     # 横盘无涨无跌，RSI 中性
    else:
        out[period] = 100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l)
    for i in range(period, len(gains)):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
        if avg_g == 0 and avg_l == 0:
            out[i + 1] = 50.0
        else:
            out[i + 1] = 100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l)
    return out


def rsi_value(closes: list[float], period: int = RSI_PERIOD) -> Optional[float]:
    """最新 RSI；不足数据返回 None。"""
    s = rsi_series(closes, period)
    v = s[-1] if s else None
    return round(v, 1) if isinstance(v, (int, float)) else None


def _ema(values: list[float], n: int) -> list[float]:
    k = 2 / (n + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def macd_state(closes: list[float]) -> dict:
    """MACD 状态：交叉发生在几天前、DIF 零轴上下、红绿柱放大/收缩。"""
    empty = {"ok": False, "dif": None, "dea": None, "hist": None,
             "cross": None, "cross_days": None, "above_zero": None,
             "hist_expanding": None, "note": "数据不足"}
    if len(closes) < MACD_SLOW + MACD_SIGNAL:
        return empty
    ef, es = _ema(closes, MACD_FAST), _ema(closes, MACD_SLOW)
    dif = [a - b for a, b in zip(ef, es)]
    dea = _ema(dif, MACD_SIGNAL)
    hist = [(d - e) * 2 for d, e in zip(dif, dea)]

    cross, cross_days = None, None
    for i in range(len(hist) - 1, 0, -1):
        prev, cur = hist[i - 1], hist[i]
        if prev == 0:
            continue
        if (prev < 0 < cur) or (prev > 0 > cur):
            cross = "golden" if cur > 0 else "dead"
            cross_days = len(hist) - 1 - i
            break
    expanding = None
    if len(hist) >= 2:
        expanding = abs(hist[-1]) > abs(hist[-2]) and (hist[-1] > 0) == (hist[-2] > 0)
    return {
        "ok": True,
        "dif": round(dif[-1], 3), "dea": round(dea[-1], 3), "hist": round(hist[-1], 3),
        "cross": cross, "cross_days": cross_days,
        "above_zero": dif[-1] > 0,
        "hist_expanding": bool(expanding),
        "note": ("金叉后第 %s 天" % cross_days if cross == "golden"
                 else "死叉后第 %s 天" % cross_days if cross == "dead" else "无近期交叉"),
    }


def ma_alignment(supports: dict) -> dict:
    """均线排列：多头/空头/缠绕。只认 MA5/10/20/30 全部可得的情况。"""
    def _v(n: int) -> Optional[float]:
        row = supports.get(n) or supports.get(str(n)) or {}
        v = row.get("ma")
        return float(v) if isinstance(v, (int, float)) else None

    vals = [_v(n) for n in (5, 10, 20, 30)]
    if any(v is None for v in vals):
        return {"state": "unknown", "label": "均线不足", "note": "均线数据不足，不判断排列"}
    a, b, c, d = vals                                     # MA5, MA10, MA20, MA30
    if a > b > c > d:
        return {"state": "bull", "label": "多头排列", "note": "MA5>MA10>MA20>MA30，趋势向上"}
    if a < b < c < d:
        return {"state": "bear", "label": "空头排列", "note": "MA5<MA10<MA20<MA30，趋势向下"}
    return {"state": "tangled", "label": "均线缠绕", "note": "均线互相缠绕，方向不明，等选择"}


def detect_gaps(bars: list[dict], look: int = GAP_LOOKBACK,
                min_pct: float = GAP_MIN_PCT) -> dict:
    """找缺口（bars 从旧到新），并判断之后**是否已回补**。

    - 向上缺口：今日最低 > 昨日最高 → 区间 [昨日最高, 今日最低]，回踩时是支撑
    - 向下缺口：今日最高 < 昨日最低 → 区间 [今日最高, 昨日最低]，反弹时是压力
    - 回补判定：向上缺口之后任一根最低 ≤ 缺口下沿；向下缺口之后任一根最高 ≥ 缺口上沿
    """
    empty = {"up": [], "down": [], "up_open": [], "down_open": [], "note": "K线不足"}
    if len(bars) < 3:
        return empty
    seg = bars[-look:] if look and len(bars) > look else bars
    up, down = [], []
    for i in range(1, len(seg)):
        prev, cur = seg[i - 1], seg[i]
        try:
            ph, pl = float(prev["high"]), float(prev["low"])
            ch, cl = float(cur["high"]), float(cur["low"])
        except (KeyError, TypeError, ValueError):
            continue
        if ph <= 0:
            continue
        if cl > ph:                                        # 向上跳空
            pct = (cl - ph) / ph * 100
            if pct < min_pct:
                continue
            filled = any(float(b["low"]) <= ph for b in seg[i + 1:])
            up.append({"date": cur.get("date"), "prev_date": prev.get("date"),
                       "bottom": round(ph, 2), "top": round(cl, 2),
                       "pct": round(pct, 2), "filled": bool(filled)})
        elif ch < pl:                                      # 向下跳空
            pct = (pl - ch) / pl * 100
            if pct < min_pct:
                continue
            filled = any(float(b["high"]) >= pl for b in seg[i + 1:])
            down.append({"date": cur.get("date"), "prev_date": prev.get("date"),
                         "bottom": round(ch, 2), "top": round(pl, 2),
                         "pct": round(pct, 2), "filled": bool(filled)})
    close = float(seg[-1]["close"])
    up_open = [g for g in up if not g["filled"] and g["bottom"] <= close * 1.02]
    down_open = [g for g in down if not g["filled"] and g["top"] >= close * 0.98]
    up_open.sort(key=lambda g: -g["bottom"])               # 最近的支撑缺口优先
    down_open.sort(key=lambda g: g["top"])                 # 最近的头顶压力缺口优先
    return {"up": up[-5:], "down": down[-5:],
            "up_open": up_open[:3], "down_open": down_open[:3], "note": ""}


def swing_levels(bars: list[dict], look: int = SWING_LOOKBACK, k: int = SWING_K) -> dict:
    """摆动高低点（左右各 k 根的枢轴），返回现价下方的支撑、上方的压力（各 3 个）。"""
    if len(bars) < 2 * k + 3:
        return {"supports": [], "resistances": []}
    seg = bars[-look:] if look and len(bars) > look else bars
    highs = [float(b["high"]) for b in seg]
    lows = [float(b["low"]) for b in seg]
    close = float(seg[-1]["close"])
    sup, res = [], []
    for i in range(k, len(seg) - k):
        lo_win = lows[i - k: i + k + 1]
        hi_win = highs[i - k: i + k + 1]
        # 等高 K 线（横盘）不是枢轴，必须窗口内**唯一**的极值
        if lows[i] < close and lows[i] == min(lo_win) and lo_win.count(lows[i]) == 1:
            sup.append({"price": round(lows[i], 2), "date": seg[i].get("date")})
        if highs[i] > close and highs[i] == max(hi_win) and hi_win.count(highs[i]) == 1:
            res.append({"price": round(highs[i], 2), "date": seg[i].get("date")})
    sup.sort(key=lambda x: close - x["price"])             # 离现价最近的在下
    res.sort(key=lambda x: x["price"] - close)
    return {"supports": sup[:3], "resistances": res[:3]}


def tech_profile(bars: list[dict], supports: dict,
                 period: int = RSI_PERIOD) -> Optional[dict]:
    """把上面几个指标汇总成一只票的技术面画像。K线不足返回 None。"""
    if not bars or len(bars) < 35:
        return None
    closes = [float(b["close"]) for b in bars]
    gaps = detect_gaps(bars)
    swings = swing_levels(bars)
    macd = macd_state(closes)
    rsi = rsi_value(closes, period)
    mstate = ma_alignment(supports or {})
    close = closes[-1]
    nearest_up = None
    if gaps["down_open"]:
        g = gaps["down_open"][0]
        nearest_up = {"top": g["top"], "bottom": g["bottom"],
                      "dist_pct": round((g["top"] - close) / close * 100, 2)}
    nearest_down = None
    if gaps["up_open"]:
        g = gaps["up_open"][0]
        nearest_down = {"top": g["top"], "bottom": g["bottom"],
                        "dist_pct": round((close - g["top"]) / close * 100, 2)}
    return {
        "rsi": rsi,
        "rsi_state": ("超买" if rsi is not None and rsi >= RSI_OVERBOUGHT
                      else "超卖" if rsi is not None and rsi <= RSI_OVERSOLD
                      else "正常" if rsi is not None else "数据不足"),
        "macd": macd,
        "ma_alignment": mstate,
        "gaps": gaps,
        "swing": swings,
        "gap_support": nearest_down,
        "gap_resistance": nearest_up,
        "close": round(close, 2),
    }


def rescale_tech(profile: Optional[dict], scale: float) -> Optional[dict]:
    """把画像里的**价格类**字段从前复权价轴换到现价口径（纯函数）。

    RSI / MACD / 均线排列都是比值或不带价格，不需要换算；
    缺口（bottom/top）和摆动点（price）是绝对价位，除权因子不一致时必须跟着缩放，
    否则会和 `rescale_plan` 之后的可挂单价位对不上。
    """
    if not profile or not scale or scale <= 0 or abs(scale - 1) < 0.001:
        return profile
    out = dict(profile)

    def _px(v):
        return round(float(v) * scale, 2) if isinstance(v, (int, float)) else v

    def _scale_level(level):
        if not isinstance(level, dict):
            return level
        d = dict(level)
        for k in ("top", "bottom", "price"):
            if k in d:
                d[k] = _px(d[k])
        return d

    for key in ("gap_support", "gap_resistance"):
        out[key] = _scale_level(out.get(key))
    gaps = dict(out.get("gaps") or {})
    for key in ("up", "down", "up_open", "down_open"):
        gaps[key] = [_scale_level(g) for g in (gaps.get(key) or [])]
    out["gaps"] = gaps
    sw = dict(out.get("swing") or {})
    for key in ("supports", "resistances"):
        sw[key] = [_scale_level(x) for x in (sw.get(key) or [])]
    out["swing"] = sw
    out["price_scale"] = round(scale, 4)
    out["rescaled"] = True
    return out


def tech_flags(profile: Optional[dict], verdict_key: str = "watch") -> list[dict]:
    """把画像翻成人能读的提示；level = warn / info。纯函数，便于测试。"""
    if not profile:
        return []
    out: list[dict] = []
    rsi = profile.get("rsi")
    if isinstance(rsi, (int, float)):
        if rsi >= RSI_OVERBOUGHT:
            out.append({"level": "warn", "text": f"RSI {rsi} 超买，追高风险大"})
        elif rsi <= RSI_OVERSOLD:
            out.append({"level": "info", "text": f"RSI {rsi} 超卖，可能有反抽"})
        elif rsi >= 70:
            out.append({"level": "info", "text": f"RSI {rsi} 偏高，注意乖离"})
    macd = profile.get("macd") or {}
    if macd.get("cross") == "dead" and (macd.get("cross_days") or 99) <= 3:
        out.append({"level": "warn", "text": f"MACD 死叉第 {macd['cross_days']} 天，动能转弱"})
    elif macd.get("cross") == "golden" and (macd.get("cross_days") or 99) <= 3:
        out.append({"level": "info", "text": f"MACD 金叉第 {macd['cross_days']} 天"})
    if macd.get("hist_expanding") and (macd.get("hist") or 0) < 0:
        out.append({"level": "warn", "text": "绿柱放大，下跌动能仍在增强"})
    ma = profile.get("ma_alignment") or {}
    if ma.get("state") == "bear":
        out.append({"level": "warn", "text": "均线空头排列，反抽按反弹对待"})
    gr = profile.get("gap_resistance")
    if gr and gr.get("dist_pct") is not None and gr["dist_pct"] <= GAP_PRESSURE_NEAR:
        out.append({"level": "warn",
                    "text": f"上方 {gr['top']} 有向下缺口压力（距现价 {gr['dist_pct']}%）"})
    gs = profile.get("gap_support")
    if gs and gs.get("dist_pct") is not None and gs["dist_pct"] <= 3.0:
        out.append({"level": "info",
                    "text": f"脚下 {gs['bottom']}~{gs['top']} 向上缺口支撑"})
    if verdict_key == "buy" and (ma.get("state") == "tangled"):
        out.append({"level": "info", "text": "均线缠绕，买点需等方向选择"})
    return out


def apply_tech_gate(plan: dict, profile: Optional[dict],
                    verdict_key: str = "watch") -> dict:
    """技术面闸门：只降级、不升级。写回 today_action / today_position / tech_gate。"""
    p = dict(plan or {})
    if not p.get("ok") or not profile:
        return p
    rsi = profile.get("rsi")
    macd = profile.get("macd") or {}
    ma = profile.get("ma_alignment") or {}
    # 向下缺口压力位同时写进计划，方便前端显示「头顶压力」
    gr = profile.get("gap_resistance")
    if gr and gr.get("top"):
        p["gap_resistance"] = gr["top"]
        p["gap_resistance_pct"] = gr.get("dist_pct")
    gs = profile.get("gap_support")
    if gs and gs.get("bottom"):
        p["gap_support"] = gs["bottom"]

    action = p.get("today_action")
    reasons: list[str] = []
    gate = "ok"
    if action in ("执行", "小仓试"):
        if isinstance(rsi, (int, float)) and rsi >= RSI_OVERBOUGHT:
            action, gate = "等回踩", "overbought"
            reasons.append(f"RSI {rsi} 超买，等回踩再看")
        elif (macd.get("cross") == "dead" and (macd.get("cross_days") or 99) <= 3
              and macd.get("hist_expanding")):
            action, gate = "小仓试" if action == "执行" else action, "dead_cross"
            reasons.append("MACD 刚死叉且绿柱放大，最多小仓")
        elif gs is None and gr and (gr.get("dist_pct") or 99) <= 1.5:
            action, gate = "等回踩", "gap_pressure"
            reasons.append(f"头顶缺口压力 {gr['top']} 就在眼前，等突破/回落")
        elif ma.get("state") == "bear":
            action, gate = ("小仓试" if action == "执行" else action), "bear_ma"
            reasons.append("均线空头排列，只当反弹做")
    p["tech_gate"] = gate
    if reasons:
        p["today_action"] = action
        if action in ("等回踩", "等事件", "不做"):
            p["today_position"] = "0%"
        p["today_reason"] = "；".join(x for x in [p.get("today_reason"), *reasons] if x)
    return p
