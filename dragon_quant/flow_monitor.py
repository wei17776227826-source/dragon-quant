#!/usr/bin/env python3
"""
盘中实时监控引擎 — 播报命中 → 题材扩散 → 天花板池，含竞价监控与告警推送。

数据源（公开接口，仅供个人研究）:
  - 新浪行情中心: 全市场涨幅榜快照（异动扫描）
  - 东方财富 push2ex: 涨停池 / 炸板池（连板数、封板资金、首封时间、炸板次数、行业）
  - 东方财富 datacenter F10: 个股核心题材（主导题材归因，本地缓存）
  - 腾讯行情: 昨日涨停股竞价/开盘报价

由 web/monitor_api.py 以单例方式启动后台采集线程，前端经 /api/monitor/state 读取。
告警 Webhook 通过环境变量 DQ_FLOW_WEBHOOK 配置（飞书/企业微信/Telegram 机器人）。
无第三方依赖（仅标准库）。
"""
import json, os, re, sys, threading, time, urllib.parse, urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from dragon_quant.storage.paths import DATA_DIR as _DQ_DATA_DIR
    DATA_DIR = os.path.join(str(_DQ_DATA_DIR), "flow_monitor")
except Exception:  # 独立运行/单测时兜底
    DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "flow_monitor")
os.makedirs(DATA_DIR, exist_ok=True)
THEME_CACHE_FILE = os.path.join(DATA_DIR, "theme_cache.json")
EVENTS_FILE = os.path.join(DATA_DIR, "events.jsonl")
ALERTS_FILE = os.path.join(DATA_DIR, "alerts.jsonl")

CONFIG = {
    "webhook_url": os.environ.get("DQ_FLOW_WEBHOOK", ""),
    "theme_alert_count": int(os.environ.get("DQ_FLOW_THEME_ALERT_COUNT", "5")),
    "auction_alert_pct": float(os.environ.get("DQ_FLOW_AUCTION_ALERT_PCT", "5.0")),
}

POLL_SECONDS = 20          # 盘中轮询周期；非交易时段自动降频
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
           "Referer": "https://finance.sina.com.cn/"}

# 非题材类标签黑名单（通道/指数/风格类不算题材扩散）
THEME_BLOCK = re.compile(
    r"股通|融资融券|转融券|MSCI|富时|标普|沪深300|上证50|中证|深成|创业板指|"
    r"央国企|国企改革|地方国资|股权激励|员工持股|回购|增持|减持|破净|低价股|"
    r"小盘|大盘|中盘|绩优|预盈|预亏|高股息|央企|国资|参股|借壳|重组|ST|"
    r"AH股|B股|次新|新股|百元股|千金|茅指数|宁组合|权重|龙头|行业龙头")

# 直连行情接口，不走系统代理：代理软件（如 Clash）未启动时，
# urllib 会读环境变量里的代理地址并报 WinError 10061 连接被拒绝。
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def http_get(url, encoding="utf-8", timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with _DIRECT_OPENER.open(req, timeout=timeout) as r:
            return r.read().decode(encoding, "ignore")
    except Exception:
        # 直连失败再走系统代理兜底（部分网络环境必须经代理出网）
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode(encoding, "ignore")

def limit_pct(code, name):
    """涨跌幅限制(%)：科创/创业20，北交所30，ST 5，主板10"""
    if "ST" in name.upper():
        return 5.0
    if code.startswith(("688", "300", "301")):
        return 20.0
    if code.startswith(("8", "4", "920")):
        return 30.0
    return 10.0

def secucode(code):
    if code.startswith(("6", "9")):
        return code + ".SH"
    if code.startswith(("8", "4")):
        return code + ".BJ"
    return code + ".SZ"

# ---------------- 数据源 ----------------

def fetch_spot_top(pages=3, num=100):
    """新浪全市场涨幅榜前 pages*num 只"""
    rows = []
    for p in range(1, pages + 1):
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
               f"Market_Center.getHQNodeData?page={p}&num={num}&sort=changepercent"
               "&asc=0&node=hs_a&symbol=&_s_r_a=page")
        data = json.loads(http_get(url, "gbk"))
        if not data:
            break
        rows.extend(data)
    out = []
    for r in rows:
        try:
            out.append({
                "code": r["code"], "name": r["name"],
                "price": float(r["trade"]), "pct": float(r["changepercent"]),
                "amount": float(r["amount"]), "volume": float(r["volume"]),
                "ticktime": r.get("ticktime", ""),
                "mktcap": float(r.get("nmc") or 0) * 1e4,  # 流通市值(元)
            })
        except (KeyError, ValueError, TypeError):
            continue
    return out

def fetch_pool(kind, date):
    """东财涨停池(kind=ZT)/炸板池(ZB)/跌停池(DT)"""
    url = (f"https://push2ex.eastmoney.com/getTopic{kind}Pool"
           "?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt"
           f"&Pageindex=0&pagesize=500&sort=fbt:asc&date={date}")
    data = json.loads(http_get(url)).get("data") or {}
    # qdate 为最新交易日；请求日期晚于 qdate 时返回的是 qdate 的池子
    qdate = str(data.get("qdate") or date)
    return min(date, qdate), data.get("pool") or []

_tencent_down_until = 0.0   # 腾讯超时后熔断截止时间，避免每轮都等超时+加重限流


def fetch_tencent(codes):
    """腾讯行情批量报价（竞价时段为虚拟开盘价口径），返回 {code: {...}}"""
    global _tencent_down_until
    out = {}
    if time.time() < _tencent_down_until:
        codes_tencent = []
    else:
        codes_tencent = codes
    for i in range(0, len(codes_tencent), 60):
        batch = codes_tencent[i:i + 60]
        q = ",".join(("sh" if c.startswith(("6", "9")) else
                      "bj" if c.startswith(("8", "4")) else "sz") + c for c in batch)
        try:
            text = http_get(f"https://qt.gtimg.cn/q={q}", "gbk", timeout=6)
        except Exception as e:
            print(f"[tencent] 获取失败: {e}（熔断5分钟走新浪兜底）", file=sys.stderr)
            _tencent_down_until = time.time() + 300
            break
        for line in text.strip().splitlines():
            m = re.match(r'v_\w+="([^"]*)"', line)
            if not m:
                continue
            f = m.group(1).split("~")
            if len(f) < 38:
                continue
            try:
                out[f[2]] = {"name": f[1], "price": float(f[3]),
                             "prev_close": float(f[4]), "open": float(f[5]),
                             "pct": float(f[32]), "amount": float(f[37]) * 1e4,
                             "time": f[30]}
            except (ValueError, IndexError):
                continue
    # 腾讯接口不可用时用新浪逐股报价兜底（字段: 名称,今开,昨收,现价,最高,最低,买一,卖一,量,额,...）
    missing = [c for c in codes if c not in out]
    for i in range(0, len(missing), 60):
        batch = missing[i:i + 60]
        q = ",".join(("sh" if c.startswith(("6", "9")) else
                      "bj" if c.startswith(("8", "4")) else "sz") + c for c in batch)
        try:
            text = http_get(f"https://hq.sinajs.cn/list={q}", "gbk")
        except Exception as e:
            print(f"[sina_hq] 获取失败: {e}", file=sys.stderr)
            continue
        for line in text.strip().splitlines():
            m = re.match(r'var hq_str_\w{2}(\d+)="([^"]*)"', line)
            if not m:
                continue
            f = m.group(2).split(",")
            if len(f) < 10:
                continue
            try:
                price, prev = float(f[3]), float(f[2])
                out[m.group(1)] = {
                    "name": f[0], "price": price, "prev_close": prev,
                    "open": float(f[1]),
                    "pct": round((price / prev - 1) * 100, 2) if prev else 0,
                    "amount": float(f[9]), "time": f[31] if len(f) > 31 else "",
                }
            except (ValueError, IndexError):
                continue
    # 扶摇混合接入：配置了 Key 时用扶摇快照覆盖价格层（现价/涨跌幅/开高低/成交额），
    # 名称等扶摇没有的字段保留腾讯/新浪；未配置或扶摇不可用（限流/日限额）自动跳过
    try:
        from dragon_quant.providers import fuyao
        if fuyao.configured() and out:
            for code, snap in fuyao.fetch_snapshot(list(out)).items():
                row = out.get(code)
                if row and snap.get("price"):
                    row.update({"price": snap["price"], "pct": snap["pct"],
                                "open": snap["open_px"] or row.get("open", 0),
                                "amount": snap["amount"] or row.get("amount", 0),
                                "high": snap["high"], "low": snap["low"]})
    except Exception as e:
        print(f"[fuyao] 快照失败，走腾讯/新浪报价: {e}", file=sys.stderr)
    return out

def load_theme_cache():
    try:
        with open(THEME_CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

THEME_CACHE = load_theme_cache()
THEME_LOCK = threading.Lock()

def fetch_themes(code):
    """个股核心题材（F10），过滤通道/风格类标签，本地缓存"""
    with THEME_LOCK:
        if code in THEME_CACHE:
            return THEME_CACHE[code]
    themes = []
    try:
        q = urllib.parse.urlencode({
            "reportName": "RPT_F10_CORETHEME_BOARDTYPE",
            "columns": "SECUCODE,BOARD_NAME,IS_PRECISE",
            "filter": f'(SECUCODE="{secucode(code)}")',
            "pageNumber": 1, "pageSize": 50, "source": "HSF10", "client": "PC"})
        data = json.loads(http_get(
            "https://datacenter.eastmoney.com/securities/api/data/v1/get?" + q))
        for row in (data.get("result") or {}).get("data") or []:
            name = row.get("BOARD_NAME") or ""
            if row.get("IS_PRECISE") == "1" and name and not THEME_BLOCK.search(name):
                themes.append(name)
    except Exception as e:
        print(f"[theme] {code} 获取失败: {e}", file=sys.stderr)
    with THEME_LOCK:
        THEME_CACHE[code] = themes
        try:
            with open(THEME_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(THEME_CACHE, f, ensure_ascii=False)
        except Exception:
            pass
    return themes

# ---------------- 信号引擎 ----------------

class Engine:
    def __init__(self):
        self.state = {"status": "starting"}
        self.prev_amount = {}   # code -> 上一轮累计成交额（算每拍占比）
        self.lock = threading.Lock()
        self.prev_zt, self.prev_zb = None, None   # 上一轮封板/炸板代码集（告警差分）
        self.prev_theme_count = {}
        self.alerts = []          # 最近告警（新→旧）
        self.alerted_keys = set() # 当日去重
        self.auction_freeze = None  # 9:25 竞价定格快照

    def push_alert(self, trade_date, kind, title, detail, dedupe_key):
        key = f"{trade_date}:{dedupe_key}"
        if key in self.alerted_keys:
            return
        self.alerted_keys.add(key)
        alert = {"ts": datetime.now().strftime("%H:%M:%S"), "kind": kind,
                 "title": title, "detail": detail}
        self.alerts.insert(0, alert)
        self.alerts = self.alerts[:50]
        try:
            with open(ALERTS_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps({"date": trade_date, **alert}, ensure_ascii=False) + "\n")
        except Exception:
            pass
        url = CONFIG.get("webhook_url")
        if url:
            threading.Thread(target=self._send_webhook, args=(url, alert), daemon=True).start()

    @staticmethod
    def _send_webhook(url, alert):
        """兼容飞书/企业微信 text 格式；Telegram 需在 URL 中带 chat_id 时改用其格式"""
        text = f"【{alert['kind']}】{alert['title']}\n{alert['detail']}（{alert['ts']}）"
        if "api.telegram.org" in url:
            payload = {"text": text}
        else:
            payload = {"msgtype": "text", "text": {"content": text}}
        try:
            req = urllib.request.Request(
                url, data=json.dumps(payload, ensure_ascii=False).encode(),
                headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10).read()
        except Exception as e:
            print(f"[webhook] 推送失败: {e}", file=sys.stderr)

    def build(self):
        now = datetime.now()
        # 涨停池日期：今天无数据（周末/盘前）则回退找最近交易日
        zt, trade_date = [], now.strftime("%Y%m%d")
        for back in range(0, 8):
            d = (now - timedelta(days=back)).strftime("%Y%m%d")
            eff, zt = fetch_pool("ZT", d)
            if zt:
                trade_date = eff
                break
        _, zb = fetch_pool("ZB", trade_date)
        spot = fetch_spot_top()
        # 剔除科创板(688)与创业板(300/301)：用户无权限买入
        _excl = ("688", "300", "301")
        zt = [r for r in zt if not str(r.get("c", "")).startswith(_excl)]
        zb = [r for r in zb if not str(r.get("c", "")).startswith(_excl)]
        spot = [x for x in spot if not x["code"].startswith(_excl)]
        spot_by_code = {s["code"]: s for s in spot}

        # ---- 右栏：天花板池（连板梯队）----
        ceiling = []
        for r in zt:
            ceiling.append({
                "code": r["c"], "name": r["n"], "lbc": r.get("lbc", 1),
                "fund_yi": round((r.get("fund") or 0) / 1e8, 2),
                "amount_yi": round((r.get("amount") or 0) / 1e8, 2),
                "first_time": fmt_time(r.get("fbt")), "last_time": fmt_time(r.get("lbt")),
                "zbc": r.get("zbc", 0), "industry": r.get("hybk", ""),
                "pct": round(r.get("zdp") or 0, 2),
                "seal_ratio": round((r.get("fund") or 0) / r["ltsz"] * 100, 2) if r.get("ltsz") else None,
            })
        ceiling.sort(key=lambda x: (-x["lbc"], -x["fund_yi"]))

        # ---- 左栏：播报命中 ----
        hits, seen = [], set()
        def add_hit(code, name, pct, amount, ticktime, kind, extra=""):
            if code in seen:
                return
            seen.add(code)
            lp = limit_pct(code, name)
            progress = max(0, min(100, round(pct / lp * 100))) if lp else 0
            prev = self.prev_amount.get(code)
            tick_share = None
            if prev is not None and amount and amount > prev:
                tick_share = round((amount - prev) / amount * 100, 3)
            hits.append({
                "code": code, "name": name, "pct": round(pct, 2),
                "progress": progress, "kind": kind, "extra": extra,
                "amount_yi": round(amount / 1e8, 2) if amount else None,
                "tick_share": tick_share, "time": ticktime,
            })
        for r in sorted(zt, key=lambda x: x.get("lbt") or 0, reverse=True):
            s = spot_by_code.get(r["c"], {})
            add_hit(r["c"], r["n"], r.get("zdp") or 0, r.get("amount") or 0,
                    fmt_time(r.get("lbt")), "封板",
                    f"{r.get('lbc',1)}板" if (r.get("lbc") or 1) > 1 else "首板")
        for r in zb:
            add_hit(r["c"], r["n"], r.get("zdp") or 0, r.get("amount") or 0,
                    fmt_time(r.get("fbt")), "炸板", f"炸{r.get('zbc',0)}次")
        for s in spot:  # 接近涨停但未封（进度>=75）且成交额过亿
            lp = limit_pct(s["code"], s["name"])
            if s["pct"] / lp * 100 >= 75 and s["amount"] >= 1e8:
                add_hit(s["code"], s["name"], s["pct"], s["amount"],
                        s["ticktime"], "冲板", "")
        hits = hits[:18]
        for s in spot:
            self.prev_amount[s["code"]] = s["amount"]

        # ---- 中栏：题材扩散（命中+涨停个股的主导题材聚类）----
        universe = {}
        for h in hits:
            universe[h["code"]] = h["name"]
        for c in ceiling:
            universe[c["code"]] = c["name"]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as ex:
            stock_themes = dict(zip(universe, ex.map(fetch_themes, universe)))
        pct_by_code = {h["code"]: h["pct"] for h in hits}
        pct_by_code.update({c["code"]: c.get("pct") for c in ceiling})
        theme_members = {}
        for code, themes in stock_themes.items():
            for t in themes:
                theme_members.setdefault(t, []).append(code)
        ranked = sorted(theme_members.items(), key=lambda kv: -len(kv[1]))
        # 主导题材 = 该股所属题材中扩散家数最高者（并列取F10顺序靠前）
        main_theme = {}
        for code, themes in stock_themes.items():
            if themes:
                main_theme[code] = max(themes, key=lambda t: len(theme_members[t]))
        # 只保留真正有成员以其为主导题材的题材，避免全是泛概念
        diffusion = []
        for t, members in ranked:
            mains = [c for c in members if main_theme.get(c) == t]
            if mains:
                diffusion.append({
                    "theme": t, "count": len(members),
                    "main_count": len(mains),
                    "members": [{"code": c, "name": universe.get(c, c),
                                 "main": main_theme.get(c) == t,
                                 "pct": pct_by_code.get(c)}
                                for c in members],
                })
            if len(diffusion) >= 16:
                break
        diffusion.sort(key=lambda x: (-x["main_count"], -x["count"]))
        for i, d in enumerate(diffusion):
            d["rank"] = f"T{i+1}"
        theme_rank = {d["theme"]: d["rank"] for d in diffusion}
        for h in hits:
            h["theme"] = main_theme.get(h["code"], "")
            h["theme_rank"] = theme_rank.get(h["theme"], "")
        for c in ceiling:
            c["theme"] = main_theme.get(c["code"], "")
            c["theme_rank"] = theme_rank.get(c["theme"], "")

        # ---- 竞价监控：昨日涨停股今日竞价/开盘强弱 ----
        auction = self.build_auction(now, trade_date)

        # ---- 告警差分：新封板 / 新炸板 / 题材扩散跃升 / 竞价异动 ----
        zt_codes, zb_codes = {r["c"] for r in zt}, {r["c"] for r in zb}
        if self.prev_zt is not None:
            name_of = {r["c"]: r["n"] for r in zt + zb}
            for code in zt_codes - self.prev_zt:
                lbc = next((r.get("lbc", 1) for r in zt if r["c"] == code), 1)
                theme = main_theme.get(code, "")
                themes = "、".join((stock_themes.get(code) or fetch_themes(code))[:3])
                if not theme and themes:
                    theme = themes.split("、")[0]
                # 同题材跟涨股：扩散成员中未封板、涨幅靠前者
                followers = []
                for d in diffusion:
                    if d["theme"] == theme:
                        followers = sorted(
                            [m for m in d["members"]
                             if m["code"] != code and m.get("pct") is not None
                             and m["pct"] < 9.5],
                            key=lambda m: -m["pct"])[:5]
                        break
                follow_txt = "、".join(
                    f"{m['name']}{m['code']} {m['pct']:+.2f}%" for m in followers)
                self.push_alert(trade_date, "封板",
                                f"{name_of.get(code, code)} {code} 封板",
                                f"{lbc}连板" if lbc > 1 else "首板封板"
                                + (f" · 主导题材 {theme}" if theme else "")
                                + (f" · 题材 {themes}" if themes else "")
                                + (f" · 同题材跟涨 {follow_txt}" if follow_txt else ""),
                                f"seal:{code}:{lbc}")
            for code in zb_codes - self.prev_zb:
                theme = main_theme.get(code, "")
                themes = "、".join((stock_themes.get(code) or fetch_themes(code))[:3])
                if not theme and themes:
                    theme = themes.split("、")[0]
                self.push_alert(trade_date, "炸板",
                                f"{name_of.get(code, code)} {code} 炸板",
                                "触及涨停后打开"
                                + (f" · 主导题材 {theme}" if theme else "")
                                + (f" · 题材 {themes}" if themes else ""),
                                f"bomb:{code}")
            for d in diffusion:
                prev_n = self.prev_theme_count.get(d["theme"], 0)
                if d["count"] >= CONFIG["theme_alert_count"] and d["count"] > prev_n:
                    self.push_alert(trade_date, "题材扩散",
                                    f"{d['theme']} 扩散至 {d['count']} 家",
                                    f"当前{d['rank']}，主导{d['main_count']}家",
                                    f"theme:{d['theme']}:{d['count']}")
        self.prev_zt, self.prev_zb = zt_codes, zb_codes
        self.prev_theme_count = {d["theme"]: d["count"] for d in diffusion}
        if auction["phase"] in ("竞价中", "竞价定格"):
            for row in auction["rows"]:
                if row["pct"] >= CONFIG["auction_alert_pct"]:
                    self.push_alert(trade_date, "竞价异动",
                                    f"昨日涨停 {row['name']} {row['code']} 竞价高开 {row['pct']}%",
                                    f"竞价额{row['amount_yi']}亿，量比昨日{row['amount_ratio']}%"
                                    + (f" · 题材 {'、'.join(fetch_themes(row['code'])[:3])}"
                                       if fetch_themes(row['code']) else ""),
                                    f"auction:{row['code']}")

        # ---- 资金进攻方向：扩散家数+主导家数+扩散增速综合排序 ----
        attack_themes = []
        for d in diffusion:
            growth = d["count"] - self.prev_theme_count.get(d["theme"], d["count"])
            score = d["main_count"] * 2 + d["count"] + max(growth, 0) * 3
            attack_themes.append({"theme": d["theme"], "rank": d["rank"],
                                  "count": d["count"], "main_count": d["main_count"],
                                  "growth": growth, "score": score})
        attack_themes.sort(key=lambda x: -x["score"])
        # 进攻个股：每拍成交占比高且涨幅未封死的命中股（资金正在涌入）
        attack_stocks = sorted(
            [h for h in hits if h.get("tick_share") is not None],
            key=lambda h: -h["tick_share"])[:8]
        attack = {"themes": attack_themes[:5],
                  "stocks": [{"code": h["code"], "name": h["name"], "pct": h["pct"],
                              "tick_share": h["tick_share"], "theme": h.get("theme", ""),
                              "kind": h.get("kind", "")} for h in attack_stocks]}

        max_lbc = max([c["lbc"] for c in ceiling], default=0)
        state = {
            "status": "ok",
            "trade_date": trade_date,
            "updated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "poll_seconds": POLL_SECONDS,
            "stats": {
                "zt_count": len(zt), "zb_count": len(zb),
                "max_lbc": max_lbc,
                "seal_rate": round(len(zt) / (len(zt) + len(zb)) * 100, 1) if (zt or zb) else None,
                "ladder": {str(k): sum(1 for c in ceiling if c["lbc"] == k)
                           for k in sorted({c["lbc"] for c in ceiling}, reverse=True)},
            },
            "hits": hits, "diffusion": diffusion, "ceiling": ceiling[:18],
            "attack": attack,
            "auction": auction, "alerts": self.alerts,
            "webhook_configured": bool(CONFIG.get("webhook_url")),
            "sources": "新浪行情中心涨幅榜 / 东财涨停池·炸板池 / 东财F10核心题材",
        }
        with open(EVENTS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": state["updated_at"], "trade_date": trade_date,
                                "stats": state["stats"],
                                "hits": [h["code"] for h in hits]},
                               ensure_ascii=False) + "\n")
        with self.lock:
            self.state = state
        return state

    def build_auction(self, now, trade_date):
        """昨日涨停梯队今日竞价强弱。竞价时段(9:15-9:25)腾讯报价为虚拟开盘口径；
        9:25-9:30 为定格价；其余时段展示昨日涨停名单预览（涨幅为最近收盘）。"""
        hm = now.hour * 60 + now.minute
        if now.weekday() < 5 and 9 * 60 + 15 <= hm < 9 * 60 + 25:
            phase = "竞价中"
        elif now.weekday() < 5 and 9 * 60 + 25 <= hm < 9 * 60 + 30:
            phase = "竞价定格"
        elif now.weekday() < 5 and 9 * 60 + 30 <= hm < 15 * 60:
            phase = "盘中（竞价已定格）"
        else:
            phase = "非竞价时段（名单预览）"
        # 上一交易日涨停池
        base = datetime.strptime(trade_date, "%Y%m%d")
        prev_zt, prev_date = [], ""
        # 竞价/盘中且今日涨停池尚未生成时，trade_date 本身就是昨日；预览模式则取 trade_date 的前一交易日
        start = 0 if (phase in ("竞价中", "竞价定格") or phase.startswith("盘中")) \
            and trade_date != now.strftime("%Y%m%d") else 1
        for back in range(start, 10):
            d = (base - timedelta(days=back)).strftime("%Y%m%d")
            eff, pool = fetch_pool("ZT", d)
            if pool:
                prev_zt, prev_date = pool, eff
                break
        quotes = fetch_tencent([r["c"] for r in prev_zt]) if prev_zt else {}
        rows = []
        for r in prev_zt:
            q = quotes.get(r["c"], {})
            pct = q.get("pct")
            rows.append({
                "code": r["c"], "name": r["n"], "prev_lbc": r.get("lbc", 1),
                "industry": r.get("hybk", ""), "pct": pct,
                "amount_yi": round(q["amount"] / 1e8, 2) if q.get("amount") else None,
                "amount_ratio": round(q["amount"] / r["amount"] * 100, 1)
                                if q.get("amount") and r.get("amount") else None,
                "one_word": bool(pct is not None and pct >= limit_pct(r["c"], r["n"]) - 0.15),
            })
        rows.sort(key=lambda x: -(x["pct"] if x["pct"] is not None else -99))
        result = {"phase": phase, "prev_trade_date": prev_date, "rows": rows[:18],
                  "strong": sum(1 for x in rows if (x["pct"] or 0) >= 5),
                  "weak": sum(1 for x in rows if (x["pct"] or 0) < 0)}
        if phase == "竞价定格":
            self.auction_freeze = result
        elif phase.startswith("盘中") and self.auction_freeze:
            result = {**self.auction_freeze, "phase": phase}
        return result

    def run_forever(self):
        while True:
            try:
                s = self.build()
                print(f"[{s['updated_at']}] 交易日{s['trade_date']} "
                      f"涨停{s['stats']['zt_count']} 炸板{s['stats']['zb_count']} "
                      f"最高{s['stats']['max_lbc']}板 命中{len(s['hits'])} 题材{len(s['diffusion'])}")
            except Exception as e:
                print(f"[engine] 采集失败: {e}", file=sys.stderr)
                with self.lock:
                    if self.state.get("status") == "starting":
                        self.state = {"status": "error", "error": str(e)}
            # 交易时段快轮询，其余时间降频
            now = datetime.now()
            trading = now.weekday() < 5 and (
                (now.hour == 9 and now.minute >= 15) or now.hour in (10, 11, 13, 14)
                or (now.hour == 15 and now.minute <= 5))
            auction_window = now.weekday() < 5 and now.hour == 9 and 15 <= now.minute <= 35
            time.sleep(10 if auction_window else POLL_SECONDS if trading else 300)

def fmt_time(v):
    """92500 -> 09:25:00 ; 93000 -> 09:30:00"""
    if not v:
        return ""
    s = str(int(v)).zfill(6)
    return f"{s[:2]}:{s[2:4]}:{s[4:]}"

ENGINE = Engine()
_STARTED = False

def collect() -> dict:
    """返回最新流向快照（首次调用启动后台采集线程）。供 /api/flow/state。"""
    engine = start_engine()
    with engine.lock:
        return dict(engine.state)


def start_engine():
    """启动后台采集线程（幂等）。"""
    global _STARTED
    if not _STARTED:
        _STARTED = True
        threading.Thread(target=ENGINE.run_forever, daemon=True).start()
    return ENGINE

_THEME_DETAIL_CACHE = {}

def theme_detail(theme: str, top: int = 30) -> dict:
    """题材全部成分股（F10精确题材）按涨幅降序 + 核心反抽模型盈亏比。

    成分股来自东财F10核心题材反查，报价走腾讯/新浪批量接口；
    盈亏比对涨幅靠前且未封板的个股用核心反抽 score_stock 计算。
    结果缓存60秒，避免点击时重复拉取数百只成分股报价。
    """
    now = time.time()
    cached = _THEME_DETAIL_CACHE.get(theme)
    if cached and now - cached[0] < 60:
        return cached[1]
    codes, names = [], {}
    page = 1
    while page <= 12:
        q = urllib.parse.urlencode({
            "reportName": "RPT_F10_CORETHEME_BOARDTYPE",
            "columns": "SECUCODE,SECURITY_NAME_ABBR,BOARD_NAME,IS_PRECISE",
            "filter": f'(BOARD_NAME="{theme}")(IS_PRECISE="1")',
            "pageNumber": page, "pageSize": 500, "source": "HSF10", "client": "PC"})
        data = json.loads(http_get(
            "https://datacenter.eastmoney.com/securities/api/data/v1/get?" + q))
        rows = (data.get("result") or {}).get("data") or []
        for r in rows:
            code = (r.get("SECUCODE") or "").split(".")[0]
            if code and code not in names:
                codes.append(code)
                names[code] = r.get("SECURITY_NAME_ABBR") or code
        if len(rows) < 500:
            break
        page += 1
    # 剔除科创板(688)与创业板(300/301)：用户无权限买入
    codes = [c for c in codes if not c.startswith(("688", "300", "301"))]
    quotes = fetch_tencent(codes)
    stocks = []
    for code in codes:
        qt = quotes.get(code)
        if not qt or not qt.get("price"):
            continue
        stocks.append({"code": code, "name": qt.get("name") or names[code],
                       "price": qt["price"], "pct": qt["pct"],
                       "amount_yi": round((qt.get("amount") or 0) / 1e8, 2)})
    stocks.sort(key=lambda x: -x["pct"])
    stocks = stocks[:top]
    # 核心反抽模型盈亏比：未封板个股逐只打分（封板股无买入节点，标-）
    try:
        from dragon_quant import reversal_scan as rs
        rr_done = 0
        for st in stocks:
            if st["pct"] >= 9.5 or rr_done >= 10:
                st["rr"] = None; st["score"] = None; st["verdict"] = "已封板"
                continue
            try:
                bars = rs.fetch_daily_bars(st["code"], limit=80)
                sc = rs.score_stock(st["code"], st["name"], bars)
                plan = sc.get("plan") or {}
                st["rr"] = plan.get("rr"); st["score"] = sc.get("score")
                st["verdict"] = sc.get("verdict")
                st["entry_low"] = plan.get("entry_low")
                st["entry_high"] = plan.get("entry_high")
                st["stop"] = plan.get("stop")
                rr_done += 1
            except Exception:
                st["rr"] = None; st["score"] = None; st["verdict"] = ""
    except Exception:
        pass
    result = {"theme": theme, "total": len(codes), "stocks": stocks,
              "updated_at": datetime.now().strftime("%H:%M:%S")}
    _THEME_DETAIL_CACHE[theme] = (now, result)
    return result

