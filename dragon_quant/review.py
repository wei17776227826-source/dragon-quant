"""
Review 模块 — 龙头回测验证

对 dragons 表中的入选龙头进行回测：
1. 寻找入选日后第一次断板日的日K最低价作为买入价
2. 计算买入后收益窗口内的最大收益
3. 计算从买入日到最大收益出现日之间的最大回撤

用法：
    python -m dragon_quant review [--date 20260519] [--top 5] [--force]
"""

import sys
from datetime import datetime, timedelta
from typing import Optional

from dragon_quant.providers.xueqiu import XueqiuProvider
from dragon_quant.storage import db
from dragon_quant.utils.trading import (
    build_trade_calendar,
    kbar_to_dict,
    find_entry_day,
)


def review_dragon(code: str, trade_date: str, provider: Optional[XueqiuProvider] = None,
                  *, exit_mode: str = "peak", hold_days: int = 2,
                  entry_price: str = "open") -> dict:
    """对单只龙头进行回测，返回结果 dict。

    ⚠️ **两种口径差别巨大，别混用**：
    - `exit_mode="peak"`（默认，历史口径）：买入日**最低价**买入 → 买入后第 2~5 个
      交易日里**最高价那天**卖出。这是**理论最优**，实盘拿不到：你不知道当天最低点
      在哪，也不知道哪天的最高点是窗口内最高。历史数据显示它比可执行口径**虚高约
      13 个百分点**（+12.88% vs -0.72%），**不能当预期收益**。
    - `exit_mode="open_to_open"` / `"open_to_close"`：**可执行口径** —— 第一个可买日
      开盘买入，持有 `hold_days` 个交易日后按开盘/收盘卖出，规则唯一、事前可执行。

    两种口径的买入**时点**是一样的（入选后第一个 `high != low` 的非一字板日），
    差别只在价格与卖出规则。

    Args:
        code: 股票代码
        trade_date: 入选日（YYYY-MM-DD）
        provider: 复用外部 provider（批量回测时传入，避免重复建连）
        exit_mode: peak | open_to_open | open_to_close
        hold_days: 可执行口径下持有的交易日数（默认 3）
        entry_price: 可执行口径下的买入价口径：open（默认）| close

    Returns:
        与历史字段兼容的 dict；可执行口径额外带 `exit_mode` / `exec_*` 字段。
    """
    if provider is None:
        provider = XueqiuProvider()

    try:
        klines_raw = provider.get_kline(code, days=20, fq_type="normal")
    except Exception as e:
        return {
            "buy_date": None, "buy_price": None,
            "sell_date": None, "sell_price": None,
            "max_return_5d": None, "max_drawdown_5d": None,
            "max_return_hold_days": None,
            "status": "error", "error": f"K线拉取失败: {e}",
        }

    if not klines_raw:
        return {
            "buy_date": None, "buy_price": None,
            "sell_date": None, "sell_price": None,
            "max_return_5d": None, "max_drawdown_5d": None,
            "max_return_hold_days": None,
            "status": "error", "error": "无K线数据",
        }

    klines = [kbar_to_dict(k) for k in klines_raw]

    # 1. 找买入日（两种口径一致）
    entry_k = find_entry_day(klines, trade_date)
    if not entry_k:
        return {
            "buy_date": None, "buy_price": None,
            "sell_date": None, "sell_price": None,
            "max_return_5d": None, "max_drawdown_5d": None,
            "max_return_hold_days": None,
            "status": "no_entry",
        }

    buy_date = entry_k["date"]
    buy_price = entry_k["low"]  # 断板日最低价作为买入价

    if exit_mode != "peak":
        return _review_executable(code, klines, trade_date, entry_k,
                                  exit_mode, hold_days, entry_price)

    # 2. 构建交易日历，找买入后 5 日
    # A 股 T+1：买入当天不能卖，最少持有 2 天 → 跳过买入日及次日
    end_date = (datetime.strptime(buy_date, "%Y-%m-%d") + timedelta(days=15)).strftime("%Y-%m-%d")
    calendar = build_trade_calendar(buy_date, end_date)

    # 买入后第 2 个交易日开始算收益（跳过买入日 + T+1 日）
    after_buy = sorted([d for d in calendar if d > buy_date])
    future_dates = after_buy[1:5]  # 第 2~5 个交易日，共 4 天
    if not future_dates:
        return {
            "buy_date": buy_date, "buy_price": buy_price,
            "sell_date": buy_date, "sell_price": buy_price,
            "max_return_5d": 0, "max_drawdown_5d": 0,
            "max_return_hold_days": 0,
            "status": "completed",
        }

    # 3. 从已拉取的日K中筛选买入后的 K 线
    future_klines = [k for k in klines if k["date"] in future_dates]

    if not future_klines:
        return {
            "buy_date": buy_date, "buy_price": buy_price,
            "sell_date": buy_date, "sell_price": buy_price,
            "max_return_5d": 0, "max_drawdown_5d": 0,
            "max_return_hold_days": 0,
            "status": "completed",
        }

    # 找最大收益出现日 → 持有交易日数
    peak_k = max(future_klines, key=lambda k: k["high"])
    max_high = peak_k["high"]
    peak_date = peak_k["date"]
    hold_days = sum(1 for d in calendar if buy_date < d <= peak_date)

    # 最大回撤改为只统计“买入日至最大收益出现日”窗口
    drawdown_klines = [k for k in klines if buy_date <= k["date"] <= peak_date]
    min_low = min(k["low"] for k in drawdown_klines) if drawdown_klines else buy_price

    max_return = round((max_high - buy_price) / buy_price * 100, 2)
    max_drawdown = round((min_low - buy_price) / buy_price * 100, 2)

    return {
        "buy_date": buy_date,
        "buy_price": buy_price,
        "sell_date": peak_date,
        "sell_price": max_high,
        "max_return_5d": max_return,
        "max_drawdown_5d": max_drawdown,
        "max_return_hold_days": hold_days,
        "status": "completed",
    }


def _review_executable(code: str, klines: list[dict], trade_date: str,
                       entry_k: dict, exit_mode: str, hold_days: int,
                       entry_price: str) -> dict:
    """可执行口径回测：第一个可买日按开盘/收盘买入，持有 N 个交易日后卖出。

    规则唯一、事前可执行，不依赖"事后挑最优时点"。也顺带算该窗口的真实最大回撤
    （买入后到卖出日之间的最低价），便于看风险。
    """
    r = executable_return(klines, trade_date, exit_mode=exit_mode,
                          hold_days=hold_days, entry_price=entry_price)
    if r.get("status") == "error":
        r.setdefault("exit_mode", exit_mode)
    return r


def executable_return(klines: list[dict], trade_date: str, *,
                      exit_mode: str = "open_to_open", hold_days: int = 2,
                      entry_price: str = "open") -> dict:
    """**可执行口径的核心实现（纯函数，不发请求）**。

    买入：入选日之后第一个 `high != low` 的交易日（一字板买不进 → 自动顺延），
          价格取该日 `entry_price`（open/close）；
    卖出：买入后第 `hold_days` 个交易日，按 `exit_mode`（open_to_open/open_to_close）成交。

    与 `peak` 口径的买入**时点相同**，只有价格与卖出规则不同 —— 所以两者的差异
    纯粹来自"事后最优 vs 事前可执行"，可直接对比。

    klines 需按日期升序、日期为 `YYYY-MM-DD`。
    """
    dates = [k["date"] for k in klines]
    after_idx = [i for i, d in enumerate(dates) if d > trade_date]
    if not after_idx:
        return {"status": "no_entry", "exit_mode": exit_mode}

    i = next((k for k in after_idx if klines[k]["high"] != klines[k]["low"]), None)
    if i is None:
        return {"status": "no_entry", "exit_mode": exit_mode}

    b = klines[i]
    buy_px = float(b["open"] if entry_price == "open" else b["close"])
    if buy_px <= 0:
        return {"status": "error", "error": "买入价无效", "exit_mode": exit_mode}

    j = i + hold_days
    if j >= len(klines):
        return {"status": "no_exit_yet", "buy_date": b["date"],
                "buy_price": round(buy_px, 2), "exit_mode": exit_mode,
                "error": "持有期未走完"}

    s = klines[j]
    sell_px = float(s["open"] if exit_mode == "open_to_open" else s["close"])
    if sell_px <= 0:
        return {"status": "error", "error": "卖出价无效", "exit_mode": exit_mode}

    min_low = min(k["low"] for k in klines[i:j + 1])
    return {
        "buy_date": b["date"],
        "buy_price": round(buy_px, 2),
        "sell_date": s["date"],
        "sell_price": round(sell_px, 2),
        "max_return_5d": round((sell_px / buy_px - 1) * 100, 2),
        "max_drawdown_5d": round((min_low / buy_px - 1) * 100, 2),
        "max_return_hold_days": hold_days,
        "status": "completed",
        "exit_mode": exit_mode,
        "entry_price": entry_price,
        "is_executable": True,
    }


def peak_return(klines: list[dict], trade_date: str) -> dict:
    """**理论口径的核心实现（纯函数）**：最低价买入 → 窗口内最高价卖出。

    保留它只为**与可执行口径对照**，说明历史数字虚高多少。
    不要把它当预期收益（见 `review_dragon` 文档）。
    """
    dates = [k["date"] for k in klines]
    after_idx = [i for i, d in enumerate(dates) if d > trade_date]
    if not after_idx:
        return {"status": "no_entry"}
    i = next((k for k in after_idx if klines[k]["high"] != klines[k]["low"]), None)
    if i is None:
        return {"status": "no_entry"}

    buy_px = float(klines[i]["low"])
    if buy_px <= 0:
        return {"status": "error", "error": "买入价无效"}

    fwd = klines[i + 1:i + 5]          # 第 2~5 个交易日
    if not fwd:
        return {"status": "completed", "buy_date": klines[i]["date"],
                "buy_price": round(buy_px, 2), "sell_date": klines[i]["date"],
                "sell_price": round(buy_px, 2), "max_return_5d": 0.0,
                "max_drawdown_5d": 0.0, "max_return_hold_days": 0,
                "exit_mode": "peak"}

    peak = max(fwd, key=lambda k: k["high"])
    window = klines[i:dates.index(peak["date"]) + 1]
    min_low = min(k["low"] for k in window)
    return {
        "buy_date": klines[i]["date"], "buy_price": round(buy_px, 2),
        "sell_date": peak["date"], "sell_price": round(peak["high"], 2),
        "max_return_5d": round((peak["high"] / buy_px - 1) * 100, 2),
        "max_drawdown_5d": round((min_low / buy_px - 1) * 100, 2),
        "max_return_hold_days": dates.index(peak["date"]) - i,
        "status": "completed", "exit_mode": "peak", "is_executable": False,
    }


def _run_vpa(code: str, name: str, trade_date: str, verbose: bool = True) -> None:
    """对单只个股做量价分析并打印 + 入库（异常隔离，不影响回测主流程）。"""
    try:
        import json
        from dragon_quant.vpa import analyze
        from dragon_quant.vpa.report import render_block
        from dragon_quant._version import __version__

        report = analyze(code)
        if verbose:
            print(render_block(report))

        if not report.fallback:
            factors = [
                {"name": f.name, "title": f.title, "signal": f.signal,
                 "score": f.score, "note": f.note,
                 "evidence": f.evidence, "details": f.details}
                for f in report.factors
            ]
            db.upsert_vpa(
                trade_date=trade_date, code=code, name=name,
                source=report.source, health_score=report.health_score,
                signal=report.signal, summary=report.summary,
                factors_json=json.dumps(factors, ensure_ascii=False),
                version=__version__,
            )
    except Exception as ex:
        if verbose:
            print(f"   量价: ⚠️ 分析失败: {ex}", file=sys.stderr)


def run_review(trade_date: Optional[str] = None,
               top_n: Optional[int] = None,
               force: bool = False,
               verbose: bool = True,
               source: str = "v2",
               exit_mode: str = "peak",
               hold_days: int = 2,
               entry_price: str = "open") -> list[dict]:
    """批量执行龙头回测。

    Args:
        exit_mode: `peak`（默认，理论最优，**不可实现**）|
                   `open_to_open` | `open_to_close`（可执行口径）
        hold_days: 可执行口径下持有的交易日数（默认 2）
        entry_price: 可执行口径下买入价：open（默认）| close

    ⚠️ `exit_mode="peak"` 的收益是**事后最优**（买在最低、卖在窗口最高），
    实测比可执行口径虚高约 13 个百分点，**不能当预期收益**。
    看真实可行性请用 `--exit open_to_open --hold 2`。

    📌 默认持有期为什么是 2 日：第三轮实测（真龙子集 vs 同日全市场涨停股，逐日配对）
    1 日 alpha ≈ 0（−0.01%）、2 日 −0.46%、**3 日 −3.00%** —— 尾部的超额在第 3 日
    已被回吐。持有 1~2 日能把「再涨停」的尾部优势留在窗口内。
    """
    if force:
        entries = db.get_pending_dragons(trade_date=trade_date, top_n=top_n,
                                         review_status=None, source=source)
    else:
        entries = db.get_pending_dragons(trade_date=trade_date, top_n=top_n,
                                         source=source)

    # 未指定日期时，自动筛选 5~20 交易日内入选的票
    if not trade_date and entries:
        today_str = datetime.now().strftime("%Y-%m-%d")
        lookback_start = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
        calendar = build_trade_calendar(lookback_start, today_str)
        if not calendar:
            if verbose:
                print("⚠️ 雪球 K 线获取失败，无法构建交易日历，回测中止。请检查雪球 Cookie 或稍后重试。")
            return []
        trading_days = sorted(calendar, reverse=True)  # 从近到远

        cutoff_upper = trading_days[5] if len(trading_days) > 5 else None   # 5 交易日前
        cutoff_lower = trading_days[19] if len(trading_days) > 19 else None  # 19 交易日前

        filtered = []
        skipped = 0
        for e in entries:
            td_ = e["trade_date"]
            if cutoff_lower is not None and td_ < cutoff_lower:
                skipped += 1
                continue
            if cutoff_upper is not None and td_ > cutoff_upper:
                skipped += 1
                continue
            filtered.append(e)

        if verbose and skipped:
            print(f"🔍 自动筛选：跳过 {skipped} 条（不在 5~20 交易日窗口）")
        entries = filtered

    if not entries:
        if verbose:
            print("✅ 没有待回测的龙头记录")
        return []

    if verbose:
        print(f"🐉 龙头回测 [{source}] — 共 {len(entries)} 条待处理\n")

    provider = XueqiuProvider()
    results = []

    for i, e in enumerate(entries):
        code = e["code"]
        name = e.get("name", "")
        td = e["trade_date"]

        if verbose:
            print(f"[{i+1}/{len(entries)}] {code} {name} (入选 {td}) ...", end=" ", flush=True)

        r = review_dragon(code, td, provider=provider,
                          exit_mode=exit_mode, hold_days=hold_days,
                          entry_price=entry_price)

        if verbose:
            if r["status"] == "completed":
                hold = r.get("max_return_hold_days", "?")
                sell = ""
                if r.get("sell_date") and r.get("sell_price") is not None:
                    sell = f"  卖出 {r['sell_date']} @ {r['sell_price']:.2f}"
                print(f"买入 {r['buy_date']} @ {r['buy_price']:.2f}  "
                      f"收益 {r['max_return_5d']:+.1f}%({hold}d)  回撤 {r['max_drawdown_5d']:+.1f}%{sell}")
            elif r["status"] == "no_entry":
                print("无可介入日 ❌")
            else:
                print(f"错误: {r.get('error', '?')}")

        # 量价分析（独立模块，异常隔离，不影响回测主流程）
        _run_vpa(code, name, td, verbose=verbose)

        # 写入 DB
        try:
            db.update_dragon_review(
                trade_date=td, code=code,
                buy_date=r.get("buy_date"),
                buy_price=r.get("buy_price"),
                sell_date=r.get("sell_date"),
                sell_price=r.get("sell_price"),
                max_return_5d=r.get("max_return_5d"),
                max_drawdown_5d=r.get("max_drawdown_5d"),
                max_return_hold_days=r.get("max_return_hold_days"),
                review_status=r["status"],
                source=source,
            )
        except Exception as ex:
            if verbose:
                print(f"  ⚠️ 写入失败: {ex}", file=sys.stderr)

        results.append({**e, **r})

    if results and all(r.get("status") == "error" for r in results):
        if verbose:
            print("\n⚠️ 本次回测全部失败，多为雪球 K 线获取失败。请检查雪球 Cookie 或稍后重试。")

    if verbose:
        print(f"\n{'═'*56}")
        print(f"📊 回测完成: completed={sum(1 for r in results if r['status']=='completed')}")
        print(f"   no_entry={sum(1 for r in results if r['status']=='no_entry')}")
        print(f"   error={sum(1 for r in results if r['status']=='error')}")
        tail = tail_summary(results)
        if tail["n"]:
            print(f"\n🎯 尾部命中率（策略的收益来源，均值指标看不到）")
            print(f"   样本 n={tail['n']}  均值={tail['mean']:+.2f}%  "
                  f"中位={tail['median']:+.2f}%  胜率={tail['win_rate']:.1f}%")
            for t in TAIL_THRESHOLDS:
                print(f"   涨幅 ≥{t:>4}%: {tail['hits'][t]:.1f}%")
            if exit_mode == "peak":
                print("   ⚠️ peak 口径是事后最优，上述命中率不代表可实现收益")

    return results


# ────────────────────────────────────────────
# 汇总指标
# ────────────────────────────────────────────

# 尾部命中率阈值。第三轮实测：这个策略的平均收益并不占优，
# 但「再涨停」概率是同池非真龙的 2.4~3.9 倍 —— 收益来自尾部而非均值，
# 只看均值/胜率会看不见策略真正的优势（详见 review/评分有效性分析-第三轮-*.md）。
TAIL_THRESHOLDS = (3.0, 5.0, 9.8)


def tail_summary(results: list[dict],
                 thresholds: tuple[float, ...] = TAIL_THRESHOLDS) -> dict:
    """从回测结果汇总尾部命中率。

    只统计 `status == "completed"` 且收益为数值的记录 —— 失败/无可介入日不参与，
    否则会把「取不到数据」当成「没涨」。
    """
    rets = [r["max_return_5d"] for r in (results or [])
            if r.get("status") == "completed"
            and isinstance(r.get("max_return_5d"), (int, float))]
    if not rets:
        return {"n": 0, "mean": 0.0, "median": 0.0, "win_rate": 0.0,
                "hits": {t: 0.0 for t in thresholds}}
    n = len(rets)
    ordered = sorted(rets)
    mid = ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2
    return {
        "n": n,
        "mean": sum(rets) / n,
        "median": mid,
        "win_rate": sum(1 for x in rets if x > 0) / n * 100,
        "hits": {t: sum(1 for x in rets if x >= t) / n * 100
                 for t in thresholds},
    }
