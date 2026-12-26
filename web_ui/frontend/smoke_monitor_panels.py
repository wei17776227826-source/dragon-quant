"""「盘中监测」两个新面板的冒烟测试：竞价买入决策 + 我的持仓（Playwright → 127.0.0.1:8798）。

为什么是 8798：那是**隔离数据目录**（%TEMP%\\dq_holdings_test）下的测试后端，
可以随便增删持仓，不会污染用户真实数据。

覆盖：
  A. 竞价买入决策面板：2026-09-17 的 3 条 avoid 决策 / 风险提示 / 资金设置读写 / 刷新
  B. 我的持仓面板：空态 → 本地校验（100 股整数倍）→ 新增 → 止盈百分比换算 →
     编辑成绝对价 → 删除 → 清空全部（必须输入确认词）
  C. 实时流：真实 SSE（非交易时段应优雅降级）+ 合成 tick 帧（auction/holdings/
     holdings_summary 三个新字段的渲染与合并）
  D. 无 console error / pageerror / 失败请求；窄屏无横向溢出

用法: python smoke_monitor_panels.py
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover
    pass

BASE = "http://127.0.0.1:8798"
TOKEN = "t"
SHOT_DIR = Path(__file__).resolve().parent / "smoke-shots"

# 合成 SSE 帧里用的持仓（id 会在运行时替换成真实 REST id）
SYNTH_FRAME = {
    "running": True,
    "trade_date": "2026-09-17",
    "config": {"trade_date": "2026-09-17", "interval_seconds": 300},
    "started_at": 1789000000.0,
    "elapsed_s": 123.0,
    "ticks": 7,
    "errors": [],
    "signal_count": 0,
    "signals": [],
    "generation": 3,
    "tick": {
        "ts": 1789000123.0,
        "phase": "auction",
        "phase_label": "集合竞价",
        "next_poll_seconds": 5,
        "market": {
            "temperature": 62.5,
            "status": "偏热",
            "average_pct": 0.83,
            "index_pcts": {"sh000001": 0.42},
            "error": "",
        },
        "rows": [],
        "signals": [],
        "errors": [],
        "auction": [
            {
                "code": "002640",
                "name": "跨境通",
                "verdict": "buy",
                "label": "可买",
                "open_pct": 1.75,
                "price": 3.49,
                "prev_close": 3.43,
                "limit_up": 3.77,
                "buy_low": 3.50,
                "buy_high": 3.60,
                "confidence": 78.0,
                "suggest_qty": 10000,
                "budget": 60000.0,
                "reasons": ["温和高开 +1.75%，在 3% 以内", "竞价量能充沛"],
                "blocks": [],
            },
            {
                "code": "000868",
                "name": "安凯客车",
                "verdict": "watch",
                "label": "观察",
                "open_pct": 4.20,
                "price": 3.85,
                "prev_close": 3.69,
                "limit_up": 4.06,
                "buy_low": 3.72,
                "buy_high": 3.76,
                "confidence": 55.0,
                "suggest_qty": 10000,
                "budget": 60000.0,
                "reasons": ["高开幅度尚可"],
                "blocks": ["高开 +4.20% 偏高，只给观察区间"],
            },
        ],
        "holdings": [
            {
                "id": "__ID_TP__",
                "code": "002640",
                "name": "跨境通",
                "qty": 10000,
                "cost": 3.8,
                "price": 4.15,
                "pct": 9.21,
                "pnl_amount": 3500.0,
                "tp_price": 4.1,
                "sl_price": 3.65,
                "action": "止盈",
                "executable": False,
                "reasons": ["现价 4.15 ≥ 止盈价 4.10（浮盈 +9.21%）", "T+1：2026-09-18 买入，今日不可卖"],
                "hold_days": 1,
                "peak_pct": 9.21,
            },
            {
                "id": "__ID_HOLD__",
                "code": "000868",
                "name": "安凯客车",
                "qty": 2000,
                "cost": 4.0,
                "price": 4.02,
                "pct": 0.5,
                "pnl_amount": 40.0,
                "tp_price": 4.32,
                "sl_price": 3.84,
                "action": "持有",
                "executable": False,
                "reasons": ["距止盈 +7.5% / 距止损 -4.5%"],
                "hold_days": 1,
                "peak_pct": 0.5,
            },
        ],
        "holdings_summary": {
            "count": 2,
            "market_value": 49540.0,
            "cost_amount": 46000.0,
            "pnl_amount": 3540.0,
            "pnl_pct": 7.7,
            "alerts": 1,
        },
    },
}


def api(path: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + path,
        data=data,
        method=method,
        headers={"X-DQ-Token": TOKEN, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8")
        return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw[:200]}


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []
        self.console: list[str] = []
        self.pageerrors: list[str] = []
        self.failed: list[str] = []

    def check(self, name: str, ok, detail: str = "") -> bool:
        ok = bool(ok)
        self.rows.append((name, ok, detail))
        print(f"  [{'OK ' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
        return ok

    def dump(self) -> int:
        bad = [r for r in self.rows if not r[1]]
        print("\n" + "=" * 78)
        print(f"断言 {len(self.rows)} 项：通过 {len(self.rows) - len(bad)}，失败 {len(bad)}")
        for name, _ok, detail in bad:
            print(f"  x {name} {detail}")
        for title, items in (
            ("console error", self.console),
            ("pageerror", self.pageerrors),
            ("失败请求", self.failed),
        ):
            if items:
                print(f"\n{title}（{len(items)}）:")
                for line in items[:30]:
                    print("  ·", line[:300])
        return 1 if (bad or self.console or self.pageerrors or self.failed) else 0


def attach_listeners(page, rep: Report) -> None:
    page.on(
        "console",
        lambda m: rep.console.append(m.text)
        if m.type == "error" and "favicon" not in m.text
        else None,
    )
    page.on("pageerror", lambda e: rep.pageerrors.append(str(e)))
    page.on(
        "requestfailed",
        lambda r: rep.failed.append(f"{r.method} {r.url} :: {r.failure}")
        if ("/api/" in r.url or "/assets/" in r.url)
        and "monitor/stream" not in r.url
        and not r.url.split("?")[0].endswith("/stream")
        else None,
    )


TOKEN_INIT = f"""
(() => {{
  const t = "{TOKEN}";
  const set = () => {{ try {{ sessionStorage.setItem("dq_token", t); return true; }}
                        catch (e) {{ return false; }} }};
  if (!set()) {{
    let n = 0;
    const iv = setInterval(() => {{ if (set() || ++n > 50) clearInterval(iv); }}, 10);
  }}
}})();
"""


def visible_panel(page):
    return page.locator("div[role='tabpanel']:visible").first


def wait_for_text(page, needle: str, timeout_ms: int = 30000) -> bool:
    """等页面（可见区域）出现某段文字。竞价决策要现拉腾讯行情，实测要 6~7 秒。"""
    try:
        page.wait_for_function(
            "t => document.body.innerText.includes(t)", arg=needle, timeout=timeout_ms
        )
        return True
    except Exception:
        return False


def main() -> int:  # noqa: C901
    from playwright.sync_api import sync_playwright

    rep = Report()
    SHOT_DIR.mkdir(exist_ok=True)

    print("\n== 0. 测试后端状态（%TEMP%\\dq_holdings_test）==")
    st, before = api("/api/holdings")
    print(f"  GET /api/holdings → {st} count={before.get('count')} settings={before.get('settings')}")
    print(f"  path={before.get('path')}")
    leftovers = list(before.get("holdings") or [])
    for h in leftovers:
        print(f"  清理上一轮遗留持仓：{h.get('code')} {h.get('qty')} 股 id={h.get('id')}")
        api(f"/api/holdings/{h['id']}", "DELETE")
    st, after_clean = api("/api/holdings")
    rep.check("起点：隔离库已清空", after_clean.get("count") == 0, f"count={after_clean.get('count')}")

    st, auction = api("/api/auction")
    rep.check(
        "GET /api/auction 默认取最近扫榜日 2026-09-17 且 3 条决策",
        st == 200 and auction.get("date") == "2026-09-17" and auction.get("count") == 3,
        f"{st} date={auction.get('date')} count={auction.get('count')}",
    )
    rep.check(
        "3 条决策此刻都是 avoid（盘后竞价已封涨停，属正确表现）",
        all(d.get("verdict") == "avoid" for d in auction.get("decisions") or []),
        str([d.get("verdict") for d in auction.get("decisions") or []]),
    )

    with sync_playwright() as p:
        browser = p.chromium.launch()

        # ════════════════════════════════════════════════════════
        # 1. 真实后端：两个面板渲染 + 竞价决策 + 持仓 CRUD
        # ════════════════════════════════════════════════════════
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        attach_listeners(page, rep)
        page.add_init_script(TOKEN_INIT)
        page.goto(BASE + "/?tab=monitor", wait_until="domcontentloaded")
        page.wait_for_timeout(2500)
        # /api/auction 要现拉腾讯行情（实测 6~7 秒），等决策落表再做断言
        waited = wait_for_text(page, "3 只候选", 40000)
        rep.check("A：竞价决策在合理时间内返回（≤40s）", waited)
        page.wait_for_timeout(500)

        panel = visible_panel(page)
        body = panel.inner_text()
        rep.check("盘中监测页：竞价买入决策面板已渲染", "竞价买入决策" in body)
        rep.check("盘中监测页：我的持仓面板已渲染", "我的持仓" in body)
        rep.check(
            "A：风险提示（追高口径）显著展示",
            "风险提示" in body and "追高" in body and "T+1 胜率低于等回调低吸" in body,
        )
        rep.check("A：提示 9:15–9:25 实时刷新", "9:15–9:25" in body and "实时流" in body)
        rep.check(
            "A：决策日期 = 2026年9月17日 且 3 只候选",
            "2026年9月17日" in body and "3 只候选" in body,
        )
        rep.check("A：出现「不参与」结论徽章", "不参与" in body)
        rep.check(
            "A：展示否决原因（竞价已封涨停）",
            "竞价已封涨停" in body and "否决" in body,
        )
        rep.check(
            "A：竞价涨幅列有 +10.05% 这类真实值",
            any(s in body for s in ("+9.91%", "+10.03%", "+10.05%")),
        )
        rep.check("B：空态提示可见", "还没有持仓记录" in body)
        rep.check(
            "B：汇总条（总市值/总成本/总浮盈/触发提醒）在",
            all(s in body for s in ("总市值", "总成本", "总浮盈", "触发提醒")),
        )
        rep.check(
            "B：无实时流时如实标注，不编造数字",
            "无实时流" in body and "监测未运行" in body,
        )
        page.screenshot(path=str(SHOT_DIR / "monitor-panels-1440.png"), full_page=True)

        # ── A：资金设置读写 ──────────────────────────────────────
        st, hold0 = api("/api/holdings")
        cap0 = hold0["settings"]["capital"]
        pct0 = hold0["settings"]["max_pos_pct"]
        cap_in = page.get_by_label("总资金").first
        pct_in = page.get_by_label("单票上限").first
        rep.check(
            "A：总资金/单票上限输入框与后端 settings 一致",
            cap_in.input_value() == str(int(cap0)) or float(cap_in.input_value()) == float(cap0),
            f"UI={cap_in.input_value()} API={cap0}",
        )
        cap_in.fill("300000")
        pct_in.fill("20")
        page.get_by_role("button", name="保存资金设置").click()
        page.wait_for_timeout(2500)
        st, hold1 = api("/api/holdings")
        rep.check(
            "A：保存资金设置 → POST /api/holdings/settings 生效",
            hold1["settings"]["capital"] == 300000.0 and hold1["settings"]["max_pos_pct"] == 20.0,
            str(hold1["settings"]),
        )
        body = visible_panel(page).inner_text()
        rep.check("A：保存后有中文成功提示", "已保存：总资金" in body)

        # ── B：本地校验（100 股整数倍）──────────────────────────
        page.get_by_label("代码").first.fill("002640")
        page.get_by_label("股数").first.fill("150")
        page.get_by_label("成本价").first.fill("3.80")
        page.get_by_role("button", name="记录买入").click()
        page.wait_for_timeout(1200)
        body = visible_panel(page).inner_text()
        st, hold2 = api("/api/holdings")
        rep.check(
            "B：150 股被本地拦下（100 的整数倍）且未落库",
            "股数必须是 100 的整数倍" in body and hold2.get("count") == 0,
            f"count={hold2.get('count')}",
        )

        # ── B：新增一笔（8%/4% 默认）────────────────────────────
        page.get_by_label("股数").first.fill("10000")
        page.get_by_label("名称").first.fill("跨境通")
        page.get_by_role("button", name="记录买入").click()
        page.wait_for_timeout(2500)
        st, hold3 = api("/api/holdings")
        rows3 = hold3.get("holdings") or []
        rep.check(
            "B：新增成功（HTTP 201，落库 1 笔）",
            st == 200 and len(rows3) == 1,
            f"{st} count={hold3.get('count')}",
        )
        if rows3:
            h = rows3[0]
            rep.check(
                "B：后端换算 8%/4% → 止盈 4.10 / 止损 3.65",
                abs(h["tp_price"] - 4.10) < 0.001 and abs(h["sl_price"] - 3.65) < 0.001,
                f"tp={h['tp_price']} sl={h['sl_price']}",
            )
            rep.check(
                "B：今日买入 → sellable_today=false（T+1）",
                h["sellable_today"] is False,
                f"buy_date={h['buy_date']}",
            )
        body = visible_panel(page).inner_text()
        rep.check(
            "B：表格显示止盈 4.10 / 止损 3.65",
            "4.10" in body and "3.65" in body,
        )
        rep.check("B：行内出现「T+1 明日可卖」徽章", "T+1 明日可卖" in body)
        rep.check("B：显示百分比取值方式（+8.0% / -4.0%）", "+8.0%" in body and "-4.0%" in body)
        rep.check("B：成本额 = 10000 × 3.80 = 38,000", "38,000" in body)
        rep.check("B：新增后有中文成功提示", "已记录 002640" in body)
        page.screenshot(path=str(SHOT_DIR / "monitor-holdings-added-1440.png"), full_page=True)

        # ── B：编辑 → 止盈改成绝对价 ────────────────────────────
        page.get_by_label("编辑 002640").first.click()
        page.wait_for_timeout(900)
        rep.check("B：编辑弹窗已打开", "编辑持仓" in page.inner_text("body"))
        dialog = page.get_by_role("dialog")
        # 新增表单里也有「止盈价（绝对）」，必须限定在弹窗内操作
        dialog.get_by_label("止盈价（绝对）").fill("4.50")
        dialog.get_by_role("button", name="保存修改").click()
        page.wait_for_timeout(2500)
        st, hold4 = api("/api/holdings")
        h4 = (hold4.get("holdings") or [{}])[0]
        rep.check(
            "B：PATCH 止盈绝对价 4.50 → tp_price=4.50",
            abs(float(h4.get("tp_price", 0)) - 4.5) < 0.001 and abs(float(h4.get("take_profit", 0)) - 4.5) < 0.001,
            f"take_profit={h4.get('take_profit')} tp_price={h4.get('tp_price')}",
        )
        body = visible_panel(page).inner_text()
        rep.check("B：表格更新为止盈 4.50 且标注「绝对价」", "4.50" in body and "绝对价" in body)

        # ── B：删除（二次确认）─────────────────────────────────
        page.get_by_label("删除 002640").first.click()
        page.wait_for_timeout(800)
        rep.check("B：删除确认弹窗已打开", "确认删除持仓" in page.inner_text("body"))
        page.get_by_role("button", name="确认删除").click()
        page.wait_for_timeout(2500)
        st, hold5 = api("/api/holdings")
        rep.check("B：删除后后端 count=0 且表格回到空态", hold5.get("count") == 0, f"count={hold5.get('count')}")
        body = visible_panel(page).inner_text()
        rep.check("B：删除后有中文提示且行已消失", "已删除 002640" in body and "还没有持仓记录" in body)

        # ── B：清空全部必须输入确认词 ──────────────────────────
        api("/api/holdings", "POST", {"code": "002640", "name": "跨境通", "qty": 10000, "cost": 3.8})
        page.get_by_role("button", name="刷新").first.click()
        page.wait_for_timeout(1800)
        page.get_by_role("button", name="清空全部").click()
        page.wait_for_timeout(700)
        confirm_btn = page.get_by_role("button", name="确认清空全部")
        rep.check("B：清空弹窗打开且未输入确认词时按钮禁用", confirm_btn.is_disabled())
        word_box = page.locator("input[placeholder='清空持仓']").first
        word_box.fill("清空")
        page.wait_for_timeout(300)
        rep.check("B：输入错误确认词仍禁用", confirm_btn.is_disabled())
        word_box.fill("清空持仓")
        page.wait_for_timeout(300)
        rep.check("B：输入正确确认词后按钮可用", confirm_btn.is_enabled())
        confirm_btn.click()
        page.wait_for_timeout(2500)
        st, hold6 = api("/api/holdings")
        rep.check("B：清空全部 → 后端 count=0", hold6.get("count") == 0, f"count={hold6.get('count')}")
        rep.check("B：清空后有中文提示", "已清空全部持仓" in visible_panel(page).inner_text())

        # ── C：真实 SSE（非交易时段优雅降级）───────────────────
        st, mstart = api("/api/monitor/start", "POST", {"trade_date": "20260917", "interval_seconds": 300})
        rep.check("C：POST /api/monitor/start 成功", st == 200 and mstart.get("running") is True, str(st))
        page.wait_for_timeout(4000)
        st, mstat = api("/api/monitor/status")
        tick = mstat.get("tick") or {}
        print(
            f"  实际 tick：phase={tick.get('phase')} auction={len(tick.get('auction') or [])} "
            f"holdings={len(tick.get('holdings') or [])} summary={tick.get('holdings_summary')}"
        )
        body = visible_panel(page).inner_text()
        rep.check("C：页面反映监测运行中", "运行中" in body)
        rep.check(
            "C：非交易时段 tick.holdings 为空 → 面板如实显示「无实时流」",
            "无实时流" in body,
            f"phase={tick.get('phase')}",
        )
        api("/api/monitor/stop", "POST", {})
        page.wait_for_timeout(1500)

        page.screenshot(path=str(SHOT_DIR / "monitor-final-1440.png"), full_page=True)
        ctx.close()

        # ════════════════════════════════════════════════════════
        # 2. 合成 SSE 帧：验证 tick.auction / tick.holdings / holdings_summary 渲染
        # ════════════════════════════════════════════════════════
        print("\n== C2. 合成 tick 帧（竞价阶段实时渲染）==")
        st, a = api("/api/holdings", "POST", {"code": "002640", "name": "跨境通", "qty": 10000, "cost": 3.8})
        id_tp = (a.get("holding") or {}).get("id", "")
        st, b = api("/api/holdings", "POST", {"code": "000868", "name": "安凯客车", "qty": 2000, "cost": 4.0})
        id_hold = (b.get("holding") or {}).get("id", "")
        rep.check("C2：准备两笔持仓（供实时合并）", bool(id_tp and id_hold), f"{id_tp} {id_hold}")

        frame = json.loads(json.dumps(SYNTH_FRAME).replace("__ID_TP__", id_tp).replace("__ID_HOLD__", id_hold))

        ctx2 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page2 = ctx2.new_page()
        attach_listeners(page2, rep)
        page2.add_init_script(TOKEN_INIT)
        page2.add_init_script(
            """
            (() => {
              const payload = %s;
              class FakeEventSource {
                constructor(url) {
                  this.url = url; this.listeners = {}; this.onerror = null; this._pumped = false;
                  FakeEventSource.last = this;
                  setTimeout(() => FakeEventSource.pump(this), 400);
                }
                addEventListener(type, fn) {
                  (this.listeners[type] = this.listeners[type] || []).push(fn);
                  if (type === "tick") setTimeout(() => FakeEventSource.pump(this), 300);
                }
                removeEventListener() {}
                close() {}
                static pump(es) {
                  if (es._pumped) return;
                  es._pumped = true;
                  const ev = new MessageEvent("tick", { data: JSON.stringify(payload) });
                  for (const fn of es.listeners["tick"] || []) fn(ev);
                }
              }
              window.EventSource = FakeEventSource;
            })();
            """
            % json.dumps(frame, ensure_ascii=False)
        )
        page2.goto(BASE + "/?tab=monitor", wait_until="domcontentloaded")
        page2.wait_for_timeout(3500)
        body2 = visible_panel(page2).inner_text()
        rep.check("C2：竞价实时徽章出现", "竞价实时" in body2)
        rep.check("C2：实时决策条数 = 2", "2 只候选" in body2, body2[:0])
        rep.check(
            "C2：实时帧里的「可买」+ 买入区间 3.50 ~ 3.60 已渲染",
            "可买" in body2 and "3.50 ~ 3.60" in body2,
        )
        rep.check("C2：实时建议股数 10,000 股", "10,000 股" in body2)
        rep.check(
            "C2：实时「观察」+ 降级原因（只给观察区间）已渲染",
            "观察" in body2 and "降级" in body2 and "只给观察区间" in body2,
        )
        rep.check(
            "C2：持仓汇总条用实时值（总市值 49,540 / 总浮盈 3,540 / 提醒 1 只）",
            "49,540" in body2 and "3,540" in body2 and "1 只" in body2 and "实时判定" in body2,
        )
        rep.check("C2：持仓行现价 4.15 覆盖 REST（无现价）", "4.15" in body2)
        rep.check(
            "C2：止盈行显示 +9.21% 与金额 3,500",
            "+9.21%" in body2 and "3,500" in body2,
        )
        rep.check("C2：触价但 T+1 → 标「待明日执行（T+1）」", "待明日执行（T+1）" in body2)
        rep.check("C2：另一行显示 持有 动作", "持有" in body2 and "4.02" in body2)

        # 排序：可买必须排在观察之前（后端 buy 优先 + 前端稳定分组）
        auction_rows = visible_panel(page2).locator("table").first.locator("tbody tr")
        row_texts = auction_rows.all_inner_texts()
        rep.check(
            "C2：决策表顺序 = 可买 → 观察",
            len(row_texts) >= 2 and "可买" in row_texts[0] and "观察" in row_texts[1],
            str([t.replace("\n", " ")[:40] for t in row_texts]),
        )
        rep.check("C2：可买行展示支持理由", "温和高开" in body2)
        page2.screenshot(path=str(SHOT_DIR / "monitor-live-frame-1440.png"), full_page=True)

        # 窄屏无横向溢出
        ctx3 = browser.new_context(viewport={"width": 390, "height": 844})
        page3 = ctx3.new_page()
        attach_listeners(page3, rep)
        page3.add_init_script(TOKEN_INIT)
        page3.goto(BASE + "/?tab=monitor", wait_until="domcontentloaded")
        page3.wait_for_timeout(3000)
        overflow = page3.evaluate(
            "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        rep.check(f"窄屏 390px 无横向溢出（{overflow}px）", overflow <= 2)
        page3.screenshot(path=str(SHOT_DIR / "monitor-panels-390.png"), full_page=True)

        # ════════════════════════════════════════════════════════
        # 3. 回归：9 个页签都还能渲染（本次改动碰了 DataTable / utils / api.ts）
        # ════════════════════════════════════════════════════════
        print("\n== D. 9 个页签回归 ==")
        ctx4 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page4 = ctx4.new_page()
        attach_listeners(page4, rep)
        page4.add_init_script(TOKEN_INIT)
        page4.goto(BASE + "/", wait_until="domcontentloaded")
        page4.wait_for_timeout(2500)
        labels = [
            "扫榜",
            "龙头回测",
            "数据查询",
            "盘中监测",
            "量价分析",
            "日志",
            "存储",
            "黑名单",
            "Cookie",
        ]
        for name in labels:
            page4.get_by_role("tab", name=name, exact=True).first.click()
            page4.wait_for_timeout(2000)
            txt = visible_panel(page4).inner_text().strip()
            tables = visible_panel(page4).locator("table").count()
            rep.check(
                f"D：页签「{name}」渲染正常",
                len(txt) > 30 and tables >= 0,
                f"{len(txt)} 字 / {tables} 表",
            )
        ctx4.close()

        browser.close()

    # ════════════════════════════════════════════════════════════
    # 3. 收尾：隔离库必须留空
    # ════════════════════════════════════════════════════════════
    st, final = api("/api/holdings")
    for h in list(final.get("holdings") or []):
        print(f"  收尾删除：{h.get('code')} id={h.get('id')}")
        api(f"/api/holdings/{h['id']}", "DELETE")
    st, end = api("/api/holdings")
    rep.check("收尾：隔离库 count=0（无测试残留）", end.get("count") == 0, f"count={end.get('count')}")
    st, cleared_guard = api("/api/holdings/clear", "POST", {})
    rep.check(
        "契约：clear 不带 confirm → 400 中文原因",
        st == 400 and "confirm" in str(cleared_guard.get("error", "")),
        f"{st} {cleared_guard}",
    )
    st, bogus = api("/api/holdings/not-exist-id", "DELETE")
    rep.check("契约：DELETE 不存在的 id → 404", st == 404, f"{st} {bogus}")

    # 后端新增的风控校验（AGENTS.md「止盈/止损与成本的关系会被拦」）
    st, inverted = api(
        "/api/holdings",
        "POST",
        {"code": "002640", "qty": 1000, "cost": 3.80, "take_profit": 4.00, "stop_loss": 4.20},
    )
    rep.check(
        "契约：止损 ≥ 止盈 → 400 中文原因",
        st == 400 and "止盈" in str(inverted.get("error", "")),
        f"{st} {inverted}",
    )
    st, mk = api("/api/holdings", "POST", {"code": "002640", "qty": 10000, "cost": 3.80})
    hid = (mk.get("holding") or {}).get("id", "")
    st_bad, err = api(f"/api/holdings/{hid}", "PATCH", {"qty": 150})
    st_get, after_bad = api("/api/holdings")
    qty_after = ((after_bad.get("holdings") or [{}])[0]).get("qty")
    rep.check(
        "契约：非法 PATCH（150 股）被拒且不留下脏对象",
        st_bad == 400 and qty_after == 10000,
        f"PATCH={st_bad} 内存 qty={qty_after} err={err}",
    )
    st, sett = api("/api/holdings/settings", "POST", {"capital": 0, "max_pos_pct": 0})
    rep.check(
        "契约：settings 传 0 被忽略（不会把总资金改成 0）",
        st == 200 and sett["settings"]["capital"] > 0,
        str(sett.get("settings")),
    )

    for h in list(api("/api/holdings")[1].get("holdings") or []):
        api(f"/api/holdings/{h['id']}", "DELETE")
    st, end2 = api("/api/holdings")
    rep.check("收尾：契约探针后隔离库仍为 count=0", end2.get("count") == 0, f"count={end2.get('count')}")

    return rep.dump()


if __name__ == "__main__":
    sys.exit(main())
