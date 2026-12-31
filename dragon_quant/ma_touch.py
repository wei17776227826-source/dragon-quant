#!/usr/bin/env python3
"""均线贴近扫描：全市场主板股中找贴近 MA5/10/20/30、未大破位、有承接的股票。

口径：
  - 只看主板（剔除 688 科创板、300/301 创业板、北交所），成交额 >= 1 亿。
  - 均线用昨日及以前收盘价计算（盘中不含今日未完成 K 线），当日缓存。
  - 贴近：现价距均线 -1.5% ~ +2.5%；未大破位：日内最低 >= 均线*0.985；
    有承接：现价自日内低点反弹 >=0.3% 或现价站上开盘价。
  - 首次扫描需拉候选股日K建均线缓存（约 1-2 分钟），之后点击秒出，
    实时价每 3 分钟刷新一轮。
"""
import json, os, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from dragon_quant.flow_monitor import http_get

try:
    from dragon_quant.storage.paths import DATA_DIR as _DQ_DATA_DIR
    DATA_DIR = os.path.join(str(_DQ_DATA_DIR), "ma_touch")
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "ma_touch")
os.makedirs(DATA_DIR, exist_ok=True)
CACHE_FILE = os.path.join(DATA_DIR, "ma_cache.json")

MA_OPTIONS = (5, 10, 20, 30)
MIN_AMOUNT = 1e8
SPOT_TTL = 180

_lock = threading.Lock()
_state = {"building": False, "progress": "", "spot": [], "spot_at": 0.0,
          "ma": {}, "ma_date": "", "error": ""}


def _is_main(code):
    return not code.startswith(("688", "300", "301", "8", "4", "9"))


def _fetch_universe_em():
    """东财 clist 按成交额降序分页，取成交额>=1亿的主板股。"""
    rows = []
    for pn in range(1, 16):
        url = (f"https://82.push2.eastmoney.com/api/qt/clist/get?pn={pn}&pz=100"
               "&po=1&np=1&fltt=2&invt=2&fid=f6"
               "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
               "&fields=f12,f14,f2,f3,f5,f6,f15,f16,f17,f18")
        data = None
        time.sleep(0.6)
        for _ in range(3):
            try:
                data = json.loads(http_get(url, timeout=10)).get("data") or {}
                break
            except Exception:
                time.sleep(1)
        diff = (data or {}).get("diff") or []
        if not diff:
            break
        for r in diff:
            try:
                rows.append({"code": r["f12"], "name": r["f14"],
                             "price": float(r["f2"]), "pct": float(r["f3"]),
                             "amount": float(r["f6"]), "volume": float(r.get("f5") or 0), "high": float(r["f15"]),
                             "low": float(r["f16"]), "open": float(r["f17"]),
                             "prev_close": float(r["f18"])})
            except (KeyError, TypeError, ValueError):
                continue
        if rows and rows[-1]["amount"] < MIN_AMOUNT:
            break
    return [r for r in rows if _is_main(r["code"]) and r["amount"] >= MIN_AMOUNT
            and "ST" not in r["name"] and r["price"] > 0]


def _fetch_universe_sina():
    """新浪成交额榜兜底（分页较慢）。"""
    rows = []
    for p in range(1, 16):
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
               f"Market_Center.getHQNodeData?page={p}&num=100&sort=amount"
               "&asc=0&node=hs_a&symbol=&_s_r_a=page")
        data = json.loads(http_get(url, "gbk"))
        if not data:
            break
        for r in data:
            try:
                rows.append({"code": r["code"], "name": r["name"],
                             "price": float(r["trade"]),
                             "pct": float(r["changepercent"]),
                             "amount": float(r["amount"]), "volume": float(r["volume"]) / 100,
                             "high": float(r["high"]), "low": float(r["low"]),
                             "open": float(r["open"]),
                             "prev_close": float(r["settlement"])})
            except (KeyError, TypeError, ValueError):
                continue
        if rows and rows[-1]["amount"] < MIN_AMOUNT:
            break
    return [r for r in rows if _is_main(r["code"]) and r["amount"] >= MIN_AMOUNT
            and "ST" not in r["name"] and r["price"] > 0]


def _fetch_universe():
    try:
        rows = _fetch_universe_em()
        if len(rows) >= 400:
            return rows
    except Exception:
        pass
    return _fetch_universe_sina()


def _ma_of(code):
    """单只股票均线（昨日收盘口径）+ 近30日收盘序列，供前端画小图。"""
    from dragon_quant.reversal_scan import fetch_daily_bars, drop_partial_bar
    bars = drop_partial_bar(fetch_daily_bars(code, 45))
    closes = [b["close"] for b in bars if b.get("close")]
    if len(closes) < 31:
        return code, None
    out = {f"ma{n}": round(sum(closes[-n:]) / n, 3) for n in MA_OPTIONS}
    out["closes"] = [round(c, 3) for c in closes[-30:]]
    vols = [b.get("vol") or 0 for b in bars[-6:-1]]
    out["avg_vol5"] = sum(vols) / len(vols) if vols else 0
    recent = [b.get("vol") or 0 for b in bars[-3:]]
    prior = [b.get("vol") or 0 for b in bars[-13:-3]]
    out["recent_vol_ratio"] = round(
        (sum(recent) / len(recent)) / (sum(prior) / len(prior)), 2) \
        if recent and prior and sum(prior) else 0
    return code, out


def _load_disk_cache(today):
    try:
        d = json.load(open(CACHE_FILE, encoding="utf-8"))
        if d.get("date") == today and d.get("ma"):
            return d["ma"]
    except Exception:
        pass
    return {}


def _refresh_quotes(spot):
    """新浪逐股批量报价刷新现价/高低/成交额（60只/批）。"""
    by = {r["code"]: r for r in spot}
    codes = list(by)
    for i in range(0, len(codes), 60):
        batch = codes[i:i + 60]
        q = ",".join(("sh" if c.startswith("6") else "sz") + c for c in batch)
        try:
            text = http_get(f"https://hq.sinajs.cn/list={q}", "gbk")
        except Exception:
            continue
        for line in text.strip().splitlines():
            if '="' not in line:
                continue
            code = line.split("hq_str_")[1][2:8]
            f = line.split('"')[1].split(",")
            if code not in by or len(f) < 10:
                continue
            try:
                price, prev = float(f[3]), float(f[2])
                if price <= 0:
                    continue
                by[code].update(price=price, open=float(f[1]),
                                high=float(f[4]), low=float(f[5]),
                                amount=float(f[9]), volume=float(f[8]) / 100, prev_close=prev,
                                pct=round((price / prev - 1) * 100, 2) if prev else 0)
            except (ValueError, IndexError):
                continue
    return spot


def _build():
    today = datetime.now().strftime("%Y-%m-%d")
    try:
        with _lock:
            cached_spot = list(_state["spot"]) if _state["ma_date"] == today else []
            _state["progress"] = "刷新实时报价…" if cached_spot else "拉取全市场成交额榜…"
        spot = _refresh_quotes(cached_spot) if cached_spot else _fetch_universe()
        ma = _load_disk_cache(today)
        missing = [r["code"] for r in spot if r["code"] not in ma]
        if missing:
            done = [0]
            def work(code):
                try:
                    c, v = _ma_of(code)
                except Exception:
                    c, v = code, None
                done[0] += 1
                if done[0] % 50 == 0:
                    with _lock:
                        _state["progress"] = f"计算均线 {done[0]}/{len(missing)}…"
                return c, v
            with ThreadPoolExecutor(max_workers=10) as ex:
                for c, v in ex.map(work, missing):
                    if v:
                        ma[c] = v
            try:
                json.dump({"date": today, "ma": ma},
                          open(CACHE_FILE, "w", encoding="utf-8"))
            except Exception:
                pass
        with _lock:
            _state.update(spot=spot, spot_at=time.time(), ma=ma,
                          ma_date=today, error="", progress="")
    except Exception as e:
        with _lock:
            _state["error"] = f"扫描失败: {e}"
    finally:
        with _lock:
            _state["building"] = False


def _ensure(force=False):
    with _lock:
        fresh = time.time() - _state["spot_at"] < SPOT_TTL and _state["spot"]
        if _state["building"] or (fresh and not force):
            return
        _state["building"] = True
    threading.Thread(target=_build, daemon=True).start()


def _hot_filter(rows):
    """只留热门题材（当日扩散>=3家）且近期放量（量比>=1.2）的股票。"""
    from dragon_quant.flow_monitor import Engine, fetch_themes
    try:
        diffusion = Engine().build().get("diffusion", [])
    except Exception:
        diffusion = []
    hot = [d["theme"] for d in diffusion if d.get("count", 0) >= 3][:12]
    hot_set = set(hot)
    cand = [r for r in rows[:150] if r.get("vol_ratio", 0) >= 1.2]
    def check(r):
        try:
            themes = fetch_themes(r["code"])
        except Exception:
            themes = []
        hit = [t for t in themes if t in hot_set]
        return r, hit
    out = []
    with ThreadPoolExecutor(max_workers=10) as ex:
        for r, hit in ex.map(check, cand):
            if hit:
                r["themes"] = hit
                out.append(r)
    out.sort(key=lambda x: -x["score"])
    return out, hot


def _attach_themes(rows):
    """给每只股票标当前跟随的题材：优先当日热门扩散题材，其次F10核心题材首个。"""
    from dragon_quant.flow_monitor import Engine, fetch_themes
    try:
        diffusion = Engine().build().get("diffusion", [])
    except Exception:
        diffusion = []
    hot_rank = {d["theme"]: i for i, d in enumerate(diffusion)
                if d.get("count", 0) >= 3}
    def work(r):
        if r.get("themes"):
            return
        try:
            themes = fetch_themes(r["code"])
        except Exception:
            themes = []
        hit = sorted([t for t in themes if t in hot_rank],
                     key=lambda t: hot_rank[t])
        r["themes"] = hit[:2] if hit else themes[:2]
    with ThreadPoolExecutor(max_workers=10) as ex:
        list(ex.map(work, rows))


def scan(ma_n=5, force=False, hot=False):
    """返回贴近指定均线的股票列表；缓存未就绪时 building=True，前端轮询。"""
    if ma_n not in MA_OPTIONS:
        ma_n = 5
    _ensure(force)
    with _lock:
        spot, ma = list(_state["spot"]), dict(_state["ma"])
        building, progress, error = (_state["building"], _state["progress"],
                                     _state["error"])
        spot_at = _state["spot_at"]
    rows = []
    key = f"ma{ma_n}"
    for r in spot:
        m = ma.get(r["code"])
        if not m or not m.get(key):
            continue
        ma_v = m[key]
        dist = (r["price"] / ma_v - 1) * 100
        if not (-1.5 <= dist <= 2.5):
            continue
        if r["low"] < ma_v * 0.985:      # 日内大破位，排除
            continue
        bounce = (r["price"] / r["low"] - 1) * 100 if r["low"] else 0
        support = bounce >= 0.3 or r["price"] >= r["open"]
        if not support:                  # 无承接（贴着低点走），排除
            continue
        prev_close = m["closes"][-1] if m.get("closes") else r["prev_close"]
        first_touch = prev_close > ma_v * 1.01   # 昨日还在均线上方1%以上，今天刚回踩
        score = (40 * (1 - abs(dist) / 2.5) + min(bounce, 3) * 8
                 + min(r["amount"] / 5e8, 1) * 15
                 + (10 if r["price"] >= ma_v else 0)
                 + (10 if first_touch else 0))
        rows.append({
            "score": round(score, 1), "first_touch": first_touch,
            "code": r["code"], "name": r["name"], "price": r["price"],
            "pct": round(r["pct"], 2), "amount": r["amount"],
            "ma": ma_v, "dist": round(dist, 2),
            "low_dist": round((r["low"] / ma_v - 1) * 100, 2),
            "bounce": round(bounce, 2),
            "above_ma": r["price"] >= ma_v,
            "vol_ratio": round(max(
                (r.get("volume") or 0) / m["avg_vol5"] if m.get("avg_vol5") else 0,
                m.get("recent_vol_ratio") or 0), 2),
            "closes": m.get("closes", []),
        })
    rows = [r for r in rows if "银行" not in r["name"]]   # 剔除银行板块
    rows.sort(key=lambda x: -x["score"])
    hot_themes = []
    if hot:
        rows, hot_themes = _hot_filter(rows)
    total = len(rows)
    rows = rows[:60]
    _attach_themes(rows)
    return {
        "hot": hot, "hot_themes": hot_themes,
        "ma": ma_n, "rows": rows, "total": total,
        "universe": len(spot), "building": building,
        "progress": progress, "error": error,
        "updated_at": datetime.fromtimestamp(spot_at).strftime("%H:%M:%S")
        if spot_at else "",
    }
