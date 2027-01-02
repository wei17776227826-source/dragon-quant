"""同花顺扶摇（hithink-finance）REST 快照 — 混合接入的价格层。

依据官方文档 https://fuyao.aicubes.cn/docs/api-reference/prices/（2027-01-02 核对）：
快照字段只有 thscode/ticker/last_price/price_change/price_change_ratio_pct/
open_price/high_price/low_price/prev_price/volume(股)/turnover(元)，
没有名称、换手率、量比、市值、PE、涨跌停价、买一封单量。
dragon-quant 的 scorers 用到 bid1_volume(封单)、turnover_rate、volume_ratio，
所以扶摇只能做价格层，盘口层仍由腾讯 gtimg 补齐 —— 混合接入，不能全量替代。

Key 配置（切勿提交到仓库）：
  1. 环境变量 DQ_FUYAO_API_KEY（或 HITHINK_FINANCE_API_KEY）
  2. 项目根目录 .env 文件中的 DQ_FUYAO_API_KEY=...（.env 已被 .gitignore 排除）
未配置 Key 时本模块完全不发请求，上层自动走原腾讯/新浪链路。

限流：秒限额/日限额触发 HTTP 429 + code=4001；message=rate_limited 退避重试一次，
message=daily_limited 当日停用（熔断到次日零点）、上层切回腾讯。
5 秒轮询全天约 2880 次，日限额具体数值文档未公布，需实测是否触发 daily_limited。
"""
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

BASE = "https://fuyao.aicubes.cn"
SNAPSHOT_PATH = "/api/a-share/prices/snapshot"
MAX_CODES_PER_REQUEST = 600

_lock = threading.Lock()
_daily_limited_until = 0.0   # daily_limited 熔断截止时间戳
_last_volume = {}            # {code: 上次累计成交量(手)}，旧数据校验


def _env_file_key() -> str:
    """从项目根目录 .env 读取 Key（仅本地文件，不提交仓库）。"""
    candidates = [
        os.path.join(os.getcwd(), ".env"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".env"),
    ]
    for path in candidates:
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    name, _, value = line.partition("=")
                    if name.strip() in ("DQ_FUYAO_API_KEY", "HITHINK_FINANCE_API_KEY"):
                        return value.strip().strip('"').strip("'")
        except OSError:
            continue
    return ""


def api_key() -> str:
    return (os.environ.get("DQ_FUYAO_API_KEY")
            or os.environ.get("HITHINK_FINANCE_API_KEY")
            or _env_file_key())


def configured() -> bool:
    return bool(api_key())


def thscode(code: str) -> str:
    """6 位代码 -> thscode。6/9 开头沪市，8/4 北交所，其余深市。"""
    code = str(code).strip().lower()
    for prefix in ("sh", "sz", "bj"):
        if code.startswith(prefix):
            code = code[2:]
            break
    if code.startswith(("6", "9")):
        return f"{code}.SH"
    if code.startswith(("8", "4")):
        return f"{code}.BJ"
    return f"{code}.SZ"


def parse_snapshot(payload: dict) -> dict:
    """解析 ApiResponse 信封，返回 {6位代码: 价格层字段}。code!=0 抛错由调用方处理。"""
    if payload.get("code") != 0:
        raise RuntimeError(f"fuyao code={payload.get('code')} msg={payload.get('message')}")
    data = payload.get("data") or {}
    out = {}
    for it in data.get("item") or []:
        prev = float(it.get("prev_price") or 0)
        high = float(it.get("high_price") or 0)
        low = float(it.get("low_price") or 0)
        volume_shares = float(it.get("volume") or 0)
        amount = float(it.get("turnover") or 0)
        out[it["ticker"]] = {
            "price": float(it.get("last_price") or 0),
            "prev_close": prev,
            "open_px": float(it.get("open_price") or 0),
            "high": high,
            "low": low,
            "pct": float(it.get("price_change_ratio_pct") or 0),
            "chg": float(it.get("price_change") or 0),
            # 可推导：振幅、均价；量单位换算 股->手 与腾讯 Quote.volume 对齐
            "amplitude": (high - low) / prev * 100 if prev else 0.0,
            "avg_price": amount / volume_shares if volume_shares else 0.0,
            "volume": volume_shares / 100.0,
            "amount": amount,
            "timestamp_ms": data.get("timestamp"),
        }
    return out


class DailyLimited(RuntimeError):
    """扶摇日限额触发：当日停用，上层切回腾讯。"""


def _fetch_batch(codes, key, timeout):
    url = f"{BASE}{SNAPSHOT_PATH}?thscodes=" + ",".join(thscode(c) for c in codes)
    for attempt in range(2):
        req = urllib.request.Request(url, headers={"X-api-key": key})
        # 直连，不走系统代理（与 flow_monitor 一致，避免代理未启动时 10061）
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout) as resp:
                return parse_snapshot(json.loads(resp.read().decode("utf-8")))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")
            if e.code == 429 and "daily_limited" in body:
                raise DailyLimited("fuyao daily_limited: 当日额度用完，切回腾讯") from e
            if e.code == 429 and attempt == 0:
                time.sleep(2.0)   # rate_limited 退避一次，不连续重试
                continue
            raise
    raise RuntimeError("fuyao snapshot 重试后仍限流")


def fetch_snapshot(codes, timeout=4.0) -> dict:
    """批量快照，返回 {6位代码: 价格层字段}。

    未配置 Key、daily_limited 熔断中或请求失败时抛错，由上层切回腾讯/新浪。
    累计成交量比上一次小的条目视为旧数据丢弃（扶摇偶尔返回旧快照）。
    """
    global _daily_limited_until
    key = api_key()
    if not key:
        raise RuntimeError("未配置 DQ_FUYAO_API_KEY")
    if time.time() < _daily_limited_until:
        raise DailyLimited("fuyao daily_limited 熔断中，切回腾讯")
    codes = [str(c).strip()[-6:] for c in codes]
    out = {}
    try:
        for i in range(0, len(codes), MAX_CODES_PER_REQUEST):
            out.update(_fetch_batch(codes[i:i + MAX_CODES_PER_REQUEST], key, timeout))
    except DailyLimited:
        tomorrow = (datetime.now() + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0)
        with _lock:
            _daily_limited_until = tomorrow.timestamp()
        print("[fuyao] daily_limited，当日停用扶摇、切回腾讯", file=sys.stderr)
        raise
    with _lock:
        fresh = {}
        for code, snap in out.items():
            last = _last_volume.get(code)
            if last is not None and snap["volume"] < last:
                continue   # 旧数据，丢弃这一只
            _last_volume[code] = snap["volume"]
            fresh[code] = snap
    return fresh


def overlay_quote(quote, snap: dict):
    """把扶摇价格层覆盖到腾讯 Quote 上，保留腾讯的名称/换手/量比/市值/封单等字段。"""
    if not snap or not snap.get("price"):
        return quote
    for field in ("price", "prev_close", "open_px", "high", "low",
                  "pct", "chg", "amplitude", "avg_price", "volume", "amount"):
        value = snap.get(field)
        if value:
            setattr(quote, field, value)
    return quote


def overlay_quotes(quotes) -> list:
    """对一批腾讯 Quote 做扶摇价格层覆盖；扶摇不可用时原样返回。"""
    if not quotes or not configured():
        return quotes
    try:
        snaps = fetch_snapshot([q.code for q in quotes])
    except Exception as e:
        print(f"[fuyao] 快照失败，走腾讯报价: {e}", file=sys.stderr)
        return quotes
    for q in quotes:
        overlay_quote(q, snaps.get(str(q.code)[-6:]))
    return quotes
