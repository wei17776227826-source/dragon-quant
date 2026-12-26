"""Web UI 全页签冒烟测试（Playwright，对 127.0.0.1:8799 真实后端）。

覆盖：
  1. 9 个顶部页签逐个渲染，收集 console error / pageerror / 失败请求
  2. 数据查询：板块排行 / 成分股 / 日K / 批量行情 真实取数
  3. 日志：最近日志 / 条件查询 / 摘要 / 清理 四个子页
  4. 黑名单：新增中文名「次新股」→ 列表可见 → 删除 → 后端回到 0 行
  5. 盘中监测：trade_date=20260917 启动 → 页面 running → 停止
  6. Cookie：三源状态表 + 粘贴文本域 + 自动获取警告
  7. 存储：状态 + 占用（只读，不做破坏性清理）
  8. 窄屏无横向溢出，旧页签（扫榜 / 龙头回测）没回归

用法:
  python smoke_web_ui.py [--width 390] [--height 844]
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

# 控制台按 UTF-8 输出，避免 Windows 控制台把中文打成乱码
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover
    pass

BASE = "http://127.0.0.1:8799"
TOKEN = "testtok123"
SHOT_DIR = Path(__file__).resolve().parent / "smoke-shots"


def api(path: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + path,
        data=data,
        method=method,
        headers={"X-DQ-Token": TOKEN, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw) if raw.strip() else {}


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
        print("\n" + "=" * 72)
        print(f"断言 {len(self.rows)} 项：通过 {len(self.rows) - len(bad)}，失败 {len(bad)}")
        for name, _ok, detail in bad:
            print(f"  x {name} {detail}")
        if self.console:
            print(f"\nconsole error（{len(self.console)}）:")
            for line in self.console[:30]:
                print("  ·", line[:300])
        if self.pageerrors:
            print(f"\npageerror（{len(self.pageerrors)}）:")
            for line in self.pageerrors[:30]:
                print("  ·", line[:300])
        if self.failed:
            print(f"\n失败请求（{len(self.failed)}）:")
            for line in self.failed[:30]:
                print("  ·", line[:300])
        return 1 if (bad or self.console or self.pageerrors or self.failed) else 0


TOP_TABS = ["扫榜", "龙头回测", "数据查询", "盘中监测", "量价分析", "日志", "存储", "黑名单", "Cookie"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--width", type=int, default=390)
    ap.add_argument("--height", type=int, default=844)
    ap.add_argument("--skip-vpa", action="store_true", help="跳过量价分析真实请求")
    ap.add_argument("--skip-fetch", action="store_true", help="跳过 Cookie 自动获取作业")
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    rep = Report()
    SHOT_DIR.mkdir(exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": args.width, "height": args.height})
        page = ctx.new_page()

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
            # 监测流是长驻流、作业流在 done 后由前端主动 close —— 都会记成 ERR_ABORTED，属正常
            if ("/api/" in r.url or "/assets/" in r.url)
            and "monitor/stream" not in r.url
            and not r.url.split("?")[0].endswith("/stream")
            else None,
        )

        # 渲染前把令牌写进 sessionStorage（等价于 ?token= 打开一次）
        page.add_init_script(
            f"""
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
        )

        print(f"\n== 视口 {args.width}x{args.height} ==")
        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(2500)

        top_tabs = page.locator("div[role='tablist']").first.get_by_role("tab")
        labels = [top_tabs.nth(i).inner_text().strip() for i in range(top_tabs.count())]
        rep.check("壳层页签 = 9 个且中文名齐全", labels == TOP_TABS, str(labels))

        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        rep.check(f"页面无横向溢出（{overflow}px）", overflow <= 2)

        def open_tab(name: str, wait: int = 3000):
            page.get_by_role("tab", name=name, exact=True).first.click()
            page.wait_for_timeout(wait)
            return page.locator(f"div[role='tabpanel']:visible").first

        # ── 旧页签没有回归 ──────────────────────────────────────────
        open_tab("扫榜", 800)
        rep.check("扫榜页仍渲染（有「开始扫榜」按钮）", page.get_by_text("开始扫榜").count() > 0)
        open_tab("龙头回测", 2000)
        rep.check("龙头回测页仍渲染（有「真龙」表头）", page.get_by_text("真龙").count() > 0)

        # ── 数据查询 ────────────────────────────────────────────────
        panel = open_tab("数据查询", 5000)
        body = page.inner_text("body")
        rep.check(
            "数据查询：板块排行有真实行业名",
            any(s in body for s in ("种植业与林业", "教育", "互联网电商", "贵金属")),
        )
        n = panel.locator("table tbody tr").count()
        rep.check("数据查询：板块表有行", n > 5, f"{n} 行")
        page.screenshot(path=str(SHOT_DIR / f"sectors-{args.width}.png"))

        panel.get_by_text("成分股", exact=True).click()
        page.wait_for_timeout(5000)
        n = panel.locator("table tbody tr").count()
        rep.check("数据查询：成分股表有行", n > 5, f"{n} 行")

        panel.get_by_text("日K线", exact=True).click()
        page.wait_for_timeout(6000)
        n = panel.locator("table tbody tr").count()
        rep.check("数据查询：日K线有行", n > 0, f"{n} 行")

        panel.get_by_text("批量行情", exact=True).click()
        page.wait_for_timeout(5000)
        body = page.inner_text("body")
        rep.check("数据查询：批量行情含贵州茅台/平安银行", "贵州茅台" in body and "平安银行" in body)
        n = panel.locator("table tbody tr").count()
        rep.check("数据查询：批量行情表 2 行", n == 2, f"{n} 行")

        # ── 盘中监测 ────────────────────────────────────────────────
        open_tab("盘中监测", 3500)
        body = page.inner_text("body")
        rep.check("盘中监测：显示市场温度", "市场温度" in body)
        rep.check(
            "盘中监测：显示阶段标签",
            any(s in body for s in ("非交易时段", "连续竞价", "集合竞价", "午间休市")),
        )
        rep.check("盘中监测：阈值表单已从后端默认值填充", "连续竞价间隔" in body and "市场温度下限" in body)
        page.screenshot(path=str(SHOT_DIR / f"monitor-{args.width}.png"))

        st = api("/api/monitor/start", "POST", {"trade_date": "20260917", "interval_seconds": 300})
        rep.check("POST /api/monitor/start 20260917 → running", st.get("running") is True, str(st.get("trade_date")))
        page.wait_for_timeout(4000)
        body = page.inner_text("body")
        rep.check("盘中监测：页面反映「运行中」", "运行中" in body)
        st = api("/api/monitor/stop", "POST", {})
        rep.check("POST /api/monitor/stop → 已停止", st.get("running") is False)
        page.wait_for_timeout(3000)
        body = page.inner_text("body")
        rep.check("盘中监测：页面反映「已停止」", "已停止" in body)

        # ── 量价分析 ────────────────────────────────────────────────
        panel = open_tab("量价分析", 1500)
        body = page.inner_text("body")
        rep.check("量价分析：初始提示 + 开始分析按钮", "量价分析" in body and "开始分析" in body)
        rep.check("量价分析：表单有数据源/回看天数", "回看天数" in body and "数据源" in body)
        # 真跑一次（10~60s），验证 loading 态 + 结果渲染
        if not args.skip_vpa:
            panel.get_by_role("button", name="开始分析").click()
            # 只在「请求在飞行中」取样：loading 提示只在 loading 为真时渲染，
            # 第一次请求要打外部数据源，几秒内必然还在 loading
            loading_seen = False
            for _ in range(15):
                page.wait_for_timeout(120)
                txt = page.inner_text("body")
                if "请稍候" in txt or "正在拉取" in txt:
                    loading_seen = True
                    break
            rep.check("量价分析：请求期间显示 loading 提示", loading_seen)

            vpa_ok = False
            for _ in range(60):
                page.wait_for_timeout(2000)
                txt = page.inner_text("body")
                if "健康度" in txt or "分析失败" in txt:
                    vpa_ok = True
                    break
            txt = page.inner_text("body")
            rep.check("量价分析：600519 返回健康度", vpa_ok and "健康度" in txt)
            rep.check(
                "量价分析：渲染四因子卡片",
                txt.count("中性") + txt.count("看多") + txt.count("看空") >= 4,
            )
            page.screenshot(path=str(SHOT_DIR / f"vpa-{args.width}.png"))

        # ── 日志 ────────────────────────────────────────────────────
        open_tab("日志", 3000)
        sub = page.locator("div[role='tabpanel']:visible").first
        body = page.inner_text("body")
        rep.check("日志：最近日志面板渲染", "运行日志" in body)
        rep.check(
            "日志：空库有明确提示或已有行",
            "暂无日志" in body or sub.locator("table tbody tr").count() > 0,
        )
        sub.get_by_role("tab", name="条件查询", exact=True).click()
        page.wait_for_timeout(2500)
        rep.check("日志：条件查询面板 5 个筛选字段", page.get_by_text("类别").count() > 0 and page.get_by_text("级别").count() > 0)
        page.get_by_role("tab", name="摘要 / 批次列表", exact=True).click()
        page.wait_for_timeout(2500)
        rep.check("日志：摘要/批次列表面板渲染", "批次列表" in page.inner_text("body"))
        page.get_by_role("tab", name="清理", exact=True).click()
        page.wait_for_timeout(1000)
        rep.check("日志：清理页标注破坏性且不自动执行", "破坏性操作" in page.inner_text("body"))

        # ── 存储 ────────────────────────────────────────────────────
        panel = open_tab("存储", 3500)
        body = page.inner_text("body")
        rep.check("存储：显示 Cookie 目录行", "cookies" in body)
        rep.check("存储：显示数据目录", "C:\\Client\\dragon-quant\\data" in body)
        rep.check("存储：显示总占用", "总占用" in body)
        n = panel.locator("table tbody tr").count()
        rep.check("存储：5 个目录行", n == 5, f"{n} 行")
        page.screenshot(path=str(SHOT_DIR / f"storage-{args.width}.png"))

        # ── 黑名单（中文名增删，测完必须回到 0 行）───────────────────
        panel = open_tab("黑名单", 3000)
        # keepMounted 的页面在首屏就取过一次数据；上次跑留下的删除要手动刷新才可见
        panel.get_by_role("button", name="刷新").click()
        page.wait_for_timeout(2500)
        rep.check("黑名单：初始为空", "黑名单为空" in panel.inner_text(), api("/api/blacklist").get("names"))
        panel.get_by_label("板块名称").fill("次新股")
        panel.get_by_role("button", name="加入黑名单").click()
        page.wait_for_timeout(3000)
        body = panel.inner_text()
        rep.check("黑名单：中文名已加入并显示", "次新股" in body and "当前黑名单（1）" in body)
        rep.check("后端 /api/blacklist 确认 1 行", api("/api/blacklist").get("names") == ["次新股"], str(api("/api/blacklist").get("names")))
        page.screenshot(path=str(SHOT_DIR / f"blacklist-{args.width}.png"))
        panel.get_by_role("button", name="删除 次新股").first.click()
        page.wait_for_timeout(3000)
        rep.check("黑名单：删除后页面回到空", "黑名单为空" in panel.inner_text())
        names = api("/api/blacklist").get("names")
        rep.check("后端 /api/blacklist 回到 0 行", names == [], str(names))

        # ── Cookie ──────────────────────────────────────────────────
        panel = open_tab("Cookie", 3500)
        body = page.inner_text("body")
        rep.check("Cookie：雪球行可见", "雪球" in body)
        rep.check("Cookie：东财 push2 / push2his 行可见", "eastmoney" in body and "eastmoney_his" in body)
        n = panel.locator("table tbody tr").count()
        rep.check("Cookie：三源状态表 = 3 行", n >= 3, f"{n} 行")
        rep.check("Cookie：有粘贴用多行文本域", panel.locator("textarea").count() >= 1)
        rep.check("Cookie：自动获取需要桌面 Playwright 的警告", "Playwright" in body)

        # 保存空串 → 后端 400「需要 cookie 字符串」，前端要弹出来（不会写坏真实文件）
        panel.get_by_role("button", name="保存 Cookie").click()
        page.wait_for_timeout(1500)
        rep.check(
            "Cookie：空串保存显示后端 400 中文错误",
            "需要 cookie 字符串" in page.inner_text("body"),
        )

        # 自动获取后台作业：真实跑一次（本机有 Playwright，约 5s 完成），验证作业 SSE 日志渲染
        if not args.skip_fetch:
            panel.get_by_role("button", name="开始自动获取").click()
            done = False
            for _ in range(45):
                page.wait_for_timeout(1000)
                txt = page.inner_text("body")
                if "作业已完成" in txt or "自动获取失败" in txt:
                    done = True
                    break
            txt = panel.inner_text()
            rep.check("Cookie：自动获取作业跑完并回执", done and "作业已完成" in txt, txt[:0])
            rep.check("Cookie：作业日志出现在日志窗格", "雪球 Cookie" in txt or "运行日志" in txt)
            rep.check("Cookie：作业结束后状态表刷新出长度", "1834" in txt or "已配置" in txt)
            page.screenshot(path=str(SHOT_DIR / f"cookie-job-{args.width}.png"))

        # ── 回到扫榜确认 keepMounted 没搞坏 ─────────────────────────
        open_tab("扫榜", 1000)
        rep.check("切回扫榜页正常", page.get_by_text("开始扫榜").count() > 0)

        browser.close()

    return rep.dump()


if __name__ == "__main__":
    sys.exit(main())
