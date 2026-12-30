"""盘中买入信号监测。

这个模块只负责行情轮询、环境判断和买入信号计算，不直接依赖任何界面框架。
H5（`web_ui/jobs.py::MonitorRunner`）通过开关启动/停止后台线程，便于测试和避免误触发网络请求。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, time as day_time
from statistics import mean
from typing import Callable, Optional

from dragon_quant.holdings import suggest_quantity


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class MonitorConfig:
    """首版买入监测参数，前端页面（H5 盘中买入页）可覆盖。"""

    trade_date: str
    interval_seconds: int = 5
    auction_interval_seconds: int = 5
    market_temp_min: float = 35.0
    market_temp_max: float = 85.0
    sector_min_pct: float = -0.5
    max_buy_pct: float = 7.0
    min_volume_ratio: float = 1.0
    auction_min_pct: float = 0.5
    auction_max_pct: float = 5.0
    rearm_seconds: int = 600


@dataclass
class MarketSnapshot:
    temperature: float
    status: str
    average_pct: float
    index_pcts: dict[str, float] = field(default_factory=dict)
    error: str = ""

@dataclass
class SectorSnapshot:
    name: str = ""
    pct: Optional[float] = None
    rank: Optional[int] = None
    strength: float = 50.0
    ok: bool = True


@dataclass
class BuySignal:
    trade_date: str
    code: str
    name: str
    signal_type: str
    action: str
    price: float
    pct: float
    market_temperature: float
    market_status: str
    sector_name: str
    sector_pct: Optional[float]
    reason: str
    created_at: str

    def as_dict(self) -> dict:
        return {
            "trade_date": self.trade_date,
            "code": self.code,
            "name": self.name,
            "signal_type": self.signal_type,
            "action": self.action,
            "price": self.price,
            "pct": self.pct,
            "market_temperature": self.market_temperature,
            "market_status": self.market_status,
            "sector_name": self.sector_name,
            "sector_pct": self.sector_pct,
            "reason": self.reason,
            "created_at": self.created_at,
        }


@dataclass
class MonitorTick:
    phase: str
    phase_label: str
    market: MarketSnapshot
    rows: list[dict] = field(default_factory=list)
    signals: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    next_poll_seconds: int = 60
    # 竞价阶段（9:15–9:25）对昨日入选票的开盘买入决策
    auction: list[dict] = field(default_factory=list)
    # 我的持仓的止盈止损判定
    holdings: list[dict] = field(default_factory=list)
    holdings_summary: dict = field(default_factory=dict)


def market_phase(now: datetime) -> str:
    """返回 auction / freeze / continuous / lunch / closed。"""
    t = now.time()
    if day_time(9, 15) <= t < day_time(9, 25):
        return "auction"
    if day_time(9, 25) <= t < day_time(9, 30):
        return "freeze"
    if day_time(9, 30) <= t <= day_time(11, 30):
        return "continuous"
    if day_time(11, 30) < t < day_time(13, 0):
        return "lunch"
    if day_time(13, 0) <= t < day_time(15, 0):
        return "continuous"
    return "closed"


def _parse_trade_date(raw: str) -> str:
    value = (raw or "").strip().replace("-", "").replace("/", "")
    if len(value) != 8 or not value.isdigit():
        raise ValueError("日期必须为 YYYYMMDD，例如 20260917")
    return f"{value[:4]}-{value[4:6]}-{value[6:8]}"


# ════════════════════════════════════════════════════════════
# 9:25 竞价买入决策（纯函数，无 IO，便于单测）
# ════════════════════════════════════════════════════════════

# 竞价涨幅分档（%）：≤BUY 直接给买入区间；BUY~WATCH 只给观察区间；>WATCH 不参与
AUCTION_BUY_MAX_PCT = 3.0      # 温和高开：给「可买」+ 价格区间
AUCTION_WATCH_MAX_PCT = 5.0    # 偏高开：降级为「观察」，区间收窄
AUCTION_MIN_PCT = -3.0         # 低开超过这个幅度说明走弱，不参与
HIGH_BOARD_DOWNGRADE = 4       # 连板 ≥ 此值降级为观察（高位接力风险）
LOW_BOARD_BOOST = 2            # 连板 ≤ 此值且温和高开 → 加分

VERDICT_BUY = "buy"       # 可买
VERDICT_WATCH = "watch"   # 观察（给区间但别急着下手）
VERDICT_AVOID = "avoid"   # 不参与


@dataclass
class AuctionDecision:
    """竞价（9:15–9:25）对单只昨日入选票的开盘买入决策。"""
    code: str
    name: str
    verdict: str                     # buy / watch / avoid
    label: str                       # 中文结论
    open_pct: float                  # 竞价涨幅 %
    price: float                     # 竞价参考价
    prev_close: float
    limit_up: float
    buy_low: float                   # 买入区间下沿（0 = 不给区间）
    buy_high: float                  # 买入区间上沿
    confidence: float                # 0-100 置信度
    suggest_qty: int                 # 建议股数（按总资金/单票上限，100 股整数倍）
    budget: float                    # 该股可用资金
    reasons: list[str] = field(default_factory=list)
    blocks: list[str] = field(default_factory=list)   # 否决理由

    def as_dict(self) -> dict:
        return asdict(self)


def evaluate_auction_buy(
    *,
    code: str,
    name: str = "",
    price: float,
    prev_close: float,
    limit_up: float = 0.0,
    board_count: int = 0,
    composite_score: float = 0.0,
    market_temperature: float = 50.0,
    market_ok: bool = True,
    sector_ok: bool = True,
    sector_name: str = "",
    capital: float = 300_000.0,
    max_pos_pct: float = 20.0,
) -> AuctionDecision:
    """按集合竞价行情判断「今天开盘能不能买、买什么价」。

    这是**追高打板**口径的辅助决策（实测次日开盘买入 T+1 胜率约 43%，
    远低于项目回测里"等回调低吸"的 73.6%），所以默认偏保守：
    高开越多越不给买点，只给观察区间。

    纯函数：不读缓存、不发请求、不写文件。
    """
    limit_up = limit_up if limit_up > 0 else prev_close * 1.1
    reasons: list[str] = []
    blocks: list[str] = []

    if price <= 0 or prev_close <= 0:
        return AuctionDecision(
            code=code, name=name, verdict=VERDICT_AVOID, label="无有效竞价行情",
            open_pct=0.0, price=0.0, prev_close=prev_close, limit_up=round(limit_up, 2),
            buy_low=0.0, buy_high=0.0, confidence=0.0, suggest_qty=0, budget=0.0,
            reasons=reasons, blocks=["等待有效行情"],
        )

    open_pct = (price / prev_close - 1) * 100.0
    eps = limit_up * 0.001

    # ── 硬否决 ──
    if price >= limit_up - eps:
        blocks.append(f"竞价已封涨停（{open_pct:+.2f}%），一字/秒板买不进")
    if open_pct > AUCTION_WATCH_MAX_PCT:
        blocks.append(f"高开 {open_pct:+.2f}% 超过 {AUCTION_WATCH_MAX_PCT:.0f}%，追高风险过大")
    if open_pct < AUCTION_MIN_PCT:
        blocks.append(f"低开 {open_pct:+.2f}%，昨日封板资金已走弱")
    if not market_ok:
        blocks.append(f"市场温度 {market_temperature:.0f} 不在允许区间，暂停买入")
    if not sector_ok:
        blocks.append("板块强度不足")

    # ── 软降级（不否决，但降为观察）──
    soft: list[str] = []
    if board_count >= HIGH_BOARD_DOWNGRADE:
        soft.append(f"已 {board_count} 连板，高位接力风险，仅观察")
    if open_pct > AUCTION_BUY_MAX_PCT:
        soft.append(f"高开 {open_pct:+.2f}% 偏高（>{AUCTION_BUY_MAX_PCT:.0f}%），只给观察区间")

    if blocks:
        return AuctionDecision(
            code=code, name=name, verdict=VERDICT_AVOID, label="不参与",
            open_pct=round(open_pct, 2), price=_round2(price),
            prev_close=_round2(prev_close), limit_up=_round2(limit_up),
            buy_low=0.0, buy_high=0.0, confidence=0.0, suggest_qty=0, budget=0.0,
            reasons=reasons, blocks=blocks,
        )

    verdict = VERDICT_WATCH if soft else VERDICT_BUY

    # ── 买入价格区间（以竞价价为下沿，按档位收窄上沿）──
    if verdict == VERDICT_BUY:
        cap = price * 1.02                       # 温和高开：可容忍 +2% 追价
        reasons.append(f"竞价 {open_pct:+.2f}% 温和高开，可分批介入")
    else:
        cap = price * 1.01                       # 观察档：只容忍 +1%
    buy_low = _round2(price)
    buy_high = _round2(min(cap, limit_up * 0.99))
    if buy_high < buy_low:
        buy_high = buy_low
    reasons.append(f"价格区间 {buy_low:.2f} ~ {buy_high:.2f}（跌破下沿则放弃）")

    # ── 置信度：昨日评分 + 连板位置 + 高开幅度 ──
    conf = 50.0
    conf += min(max((composite_score - 50.0) * 0.8, -15.0), 25.0)
    if board_count <= LOW_BOARD_BOOST:
        conf += 8.0
        reasons.append(f"{board_count} 连板（低位），接力空间相对充足")
    if 0 <= open_pct <= AUCTION_BUY_MAX_PCT:
        conf += 6.0
    if sector_name:
        reasons.append(f"所属板块 {sector_name}")
    confidence = round(max(0.0, min(100.0, conf)), 1)
    if soft:
        confidence = round(confidence * 0.8, 1)

    budget = capital * max_pos_pct / 100.0
    qty = suggest_quantity(buy_high or price, capital, max_pos_pct)

    return AuctionDecision(
        code=code, name=name, verdict=verdict,
        label="可买" if verdict == VERDICT_BUY else "观察",
        open_pct=round(open_pct, 2), price=_round2(price),
        prev_close=_round2(prev_close), limit_up=_round2(limit_up),
        buy_low=buy_low, buy_high=buy_high, confidence=confidence,
        suggest_qty=qty, budget=_round2(budget), reasons=reasons, blocks=soft,
    )


def decide_auction_batch(
    targets: list[dict],
    quotes: dict[str, object],
    *,
    market_temperature: float = 50.0,
    market_ok: bool = True,
    sector_ok_by_code: Optional[dict[str, bool]] = None,
    capital: float = 300_000.0,
    max_pos_pct: float = 20.0,
) -> list[AuctionDecision]:
    """对昨日入选票批量出竞价决策，按置信度降序。"""
    sector_ok_by_code = sector_ok_by_code or {}
    out: list[AuctionDecision] = []
    for t in targets:
        code = str(t.get("code") or "")
        q = quotes.get(code)
        if q is None:
            continue
        out.append(evaluate_auction_buy(
            code=code,
            name=str(t.get("name") or getattr(q, "name", "") or code),
            price=float(getattr(q, "price", 0) or 0),
            prev_close=float(getattr(q, "prev_close", 0) or 0),
            limit_up=float(getattr(q, "limit_up", 0) or 0),
            board_count=int(t.get("board_count") or 0),
            composite_score=float(t.get("composite_score") or 0),
            market_temperature=market_temperature,
            market_ok=market_ok,
            sector_ok=sector_ok_by_code.get(code, True),
            capital=capital,
            max_pos_pct=max_pos_pct,
        ))
    out.sort(key=lambda d: (d.verdict != VERDICT_BUY, -d.confidence))
    return out


def _round2(v: float) -> float:
    return round(float(v) + 1e-9, 2)


class IntradayBuyMonitor:
    """按交易日监控真龙股票，并产生买入观察信号。"""

    INDEX_CODES = ("sh000001", "sz399001", "sz399006", "sh000300")
    INDEX_NAMES = {
        "sh000001": "上证指数",
        "sz399001": "深证成指",
        "sz399006": "创业板指",
        "sh000300": "沪深300",
    }

    def __init__(
        self,
        config: MonitorConfig,
        *,
        quote_provider=None,
        sector_provider=None,
        targets: Optional[list[dict]] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
    ):
        self.config = config
        self.trade_date = _parse_trade_date(config.trade_date)
        self._quote_provider = quote_provider
        self._sector_provider = sector_provider
        self._targets = targets
        self._now_fn = now_fn or datetime.now
        self._last_signal: dict[tuple[str, str], datetime] = {}
        self._released_at: dict[tuple[str, str], datetime] = {}

    def load_targets(self) -> list[dict]:
        if self._targets is not None:
            source = self._targets
        else:
            from dragon_quant.storage import db

            source = db.get_dragons(self.trade_date, source="v2")
        return [
            row for row in source
            if row.get("is_true_dragon") is True
        ]

    def _providers(self):
        if self._quote_provider is None or self._sector_provider is None:
            from dragon_quant.data import get_sector_ranking
            from dragon_quant.providers import create_providers

            providers = create_providers()
            if self._quote_provider is None:
                self._quote_provider = providers["tencent"]
            if self._sector_provider is None:
                self._sector_provider = providers["ths"]
        return self._quote_provider, self._sector_provider

    def _market_snapshot(self, quote_provider) -> MarketSnapshot:
        pcts: dict[str, float] = {}
        errors = []
        for code in self.INDEX_CODES:
            try:
                quote = quote_provider.get_quote(code)
                if quote:
                    pcts[code] = float(quote.pct)
            except Exception as exc:
                errors.append(f"{self.INDEX_NAMES[code]}: {exc}")

        if not pcts:
            return MarketSnapshot(
                temperature=50.0,
                status="指数数据不可用",
                average_pct=0.0,
                error="；".join(errors),
            )

        average = mean(pcts.values())
        temperature = _clamp(50.0 + average * 20.0)
        if temperature < 35:
            status = "冰点"
        elif temperature < 50:
            status = "偏冷"
        elif temperature <= 65:
            status = "中性"
        elif temperature <= 85:
            status = "偏热"
        else:
            status = "过热"
        return MarketSnapshot(
            temperature=round(temperature, 1),
            status=status,
            average_pct=round(average, 2),
            index_pcts=pcts,
            error="；".join(errors),
        )

    def _sector_snapshot(self, target: dict, sectors: list) -> SectorSnapshot:
        concepts = [str(x) for x in (target.get("concepts") or []) if x]
        if not concepts:
            return SectorSnapshot(ok=True)

        matched = None
        for concept in concepts:
            for index, sector in enumerate(sectors):
                name = str(getattr(sector, "name", "") or "")
                if name == concept or (name and (name in concept or concept in name)):
                    matched = (index, sector)
                    break
            if matched:
                break

        if not matched:
            return SectorSnapshot(name=concepts[0], ok=True)

        index, sector = matched
        rank = index + 1
        total = max(1, len(sectors))
        rank_ratio = index / total
        score = _clamp(50.0 + float(sector.pct) * 12.0 + (0.5 - rank_ratio) * 30.0)
        ok = float(sector.pct) >= self.config.sector_min_pct
        return SectorSnapshot(
            name=concepts[0],
            pct=round(float(sector.pct), 2),
            rank=rank,
            strength=round(score, 1),
            ok=ok,
        )

    def _signal_allowed(self, key: tuple[str, str], fired: bool, now: datetime) -> bool:
        if not fired:
            if key in self._last_signal:
                self._last_signal.pop(key, None)
                self._released_at[key] = now
            return False
        if key in self._last_signal:
            return False
        released = self._released_at.get(key)
        if released and (now - released).total_seconds() < self.config.rearm_seconds:
            return False
        if released:
            self._released_at.pop(key, None)
        self._last_signal[key] = now
        return True

    def _evaluate_target(self, target: dict, quote, market: MarketSnapshot,
                         sector: SectorSnapshot, now: datetime) -> tuple[dict, Optional[BuySignal]]:
        code = str(target.get("code") or quote.code)
        name = str(target.get("name") or quote.name or code)
        price = float(quote.price or 0)
        prev_close = float(quote.prev_close or 0)
        avg_price = float(quote.avg_price or 0) or price
        open_px = float(quote.open_px or 0) or price
        pct = float(quote.pct or 0)
        volume_ratio = float(quote.volume_ratio or 0)
        limit_up = float(quote.limit_up or 0) or prev_close * 1.1
        phase = market_phase(now)
        market_ok = (
            self.config.market_temp_min
            <= market.temperature
            <= self.config.market_temp_max
        )

        block_reason = ""
        signal: Optional[BuySignal] = None
        if price <= 0 or prev_close <= 0:
            block_reason = "等待有效行情"
        elif not market_ok:
            block_reason = f"市场温度{market.status}，暂停买入"
        elif not sector.ok:
            block_reason = "板块强度不足"
        elif phase == "auction":
            fired = (
                self.config.auction_min_pct <= pct <= self.config.auction_max_pct
                and price < limit_up
            )
            if self._signal_allowed((code, "auction_watch"), fired, now):
                signal = BuySignal(
                    trade_date=self.trade_date,
                    code=code,
                    name=name,
                    signal_type="auction_watch",
                    action="竞价观察",
                    price=round(price, 2),
                    pct=round(pct, 2),
                    market_temperature=market.temperature,
                    market_status=market.status,
                    sector_name=sector.name,
                    sector_pct=sector.pct,
                    reason=f"竞价涨幅 {pct:+.2f}%，未一字板，等待 09:30 确认",
                    created_at=now.strftime("%Y-%m-%d %H:%M:%S"),
                )
            if not fired:
                block_reason = "竞价涨幅不在观察区间"
        elif phase == "continuous":
            trend_ok = (
                price >= open_px
                and price >= avg_price
                and price >= prev_close * 1.01
            )
            range_ok = (
                self.config.auction_min_pct <= pct <= self.config.max_buy_pct
                and price <= avg_price * 1.03
            )
            volume_ok = volume_ratio >= self.config.min_volume_ratio
            limit_ok = price < limit_up * 0.995
            fired = trend_ok and range_ok and volume_ok and limit_ok
            if self._signal_allowed((code, "buy"), fired, now):
                signal = BuySignal(
                    trade_date=self.trade_date,
                    code=code,
                    name=name,
                    signal_type="buy",
                    action="买入观察",
                    price=round(price, 2),
                    pct=round(pct, 2),
                    market_temperature=market.temperature,
                    market_status=market.status,
                    sector_name=sector.name,
                    sector_pct=sector.pct,
                    reason=(
                        f"站上开盘/均价，量比 {volume_ratio:.2f}，"
                        f"板块 {sector.name or '未匹配'} {sector.pct if sector.pct is not None else '--'}%"
                    ),
                    created_at=now.strftime("%Y-%m-%d %H:%M:%S"),
                )
            # 提前预警：涨幅进入 2.5%~上限、站稳均价且放量时先提示，
            # 避免等全部条件满足时已经封板、没有买入节点。
            early_fired = (
                not fired
                and trend_ok and volume_ok and limit_ok
                and 2.5 <= pct <= self.config.max_buy_pct
                and price <= avg_price * 1.05
            )
            if self._signal_allowed((code, "early_watch"), early_fired, now):
                signal = BuySignal(
                    trade_date=self.trade_date,
                    code=code,
                    name=name,
                    signal_type="early_watch",
                    action="提前预警",
                    price=round(price, 2),
                    pct=round(pct, 2),
                    market_temperature=market.temperature,
                    market_status=market.status,
                    sector_name=sector.name,
                    sector_pct=sector.pct,
                    reason=(
                        f"涨幅 {pct:+.2f}% 站稳均价、量比 {volume_ratio:.2f}，"
                        f"尚未封板，可提前关注买入节点"
                    ),
                    created_at=now.strftime("%Y-%m-%d %H:%M:%S"),
                )
            if not fired and signal is None:
                if not trend_ok:
                    block_reason = "尚未站稳开盘价/均价"
                elif not range_ok:
                    block_reason = "涨幅或偏离均价不符合买入区间"
                elif not volume_ok:
                    block_reason = "量比不足"
                else:
                    block_reason = "接近涨停，不追高"
        else:
            block_reason = "当前不在可监测时段"

        row = {
            "time": now.strftime("%H:%M:%S"),
            "code": code,
            "name": name,
            "price": price,
            "pct": pct,
            "market": f"{market.status} {market.temperature:.1f}",
            "sector": sector.name or "未匹配",
            "sector_strength": sector.strength,
            "status": signal.action if signal else (block_reason or "等待信号"),
        }
        return row, signal

    def poll_once(self, now: Optional[datetime] = None) -> MonitorTick:
        now = now or self._now_fn()
        phase = market_phase(now)
        phase_labels = {
            "auction": "集合竞价",
            "freeze": "竞价结束等待开盘",
            "continuous": "连续竞价",
            "lunch": "午间休市",
            "closed": "非交易时段",
        }
        quote_provider, sector_provider = self._providers()
        tick = MonitorTick(
            phase=phase,
            phase_label=phase_labels[phase],
            market=MarketSnapshot(
                temperature=50.0,
                status="非交易时段" if phase in {"closed", "lunch"} else phase_labels[phase],
                average_pct=0.0,
            ),
            next_poll_seconds=self.seconds_until_next_poll(now),
        )
        if phase not in {"auction", "continuous"}:
            return tick

        market = self._market_snapshot(quote_provider)
        tick.market = market

        targets = self.load_targets()
        if not targets:
            tick.errors.append(f"{self.trade_date} 没有已入库的真龙股票")
            self._poll_holdings(tick, quote_provider, now)
            return tick

        try:
            quotes = quote_provider.batch_get_quotes([str(t.get("code")) for t in targets])
        except Exception as exc:
            tick.errors.append(f"个股行情失败: {exc}")
            self._poll_holdings(tick, quote_provider, now)
            return tick
        quote_map = {str(q.code): q for q in quotes}

        try:
            sectors = sector_provider.get_sector_ranking(asc=False)
        except Exception as exc:
            sectors = []
            tick.errors.append(f"板块行情失败: {exc}")

        for target in targets:
            code = str(target.get("code") or "")
            quote = quote_map.get(code)
            if quote is None:
                tick.rows.append({
                    "time": now.strftime("%H:%M:%S"),
                    "code": code,
                    "name": target.get("name", ""),
                    "price": 0,
                    "pct": 0,
                    "market": f"{market.status} {market.temperature:.1f}",
                    "sector": "",
                    "sector_strength": 0,
                    "status": "行情缺失",
                })
                continue
            sector = self._sector_snapshot(target, sectors)
            row, signal = self._evaluate_target(target, quote, market, sector, now)
            tick.rows.append(row)
            if signal:
                tick.signals.append(signal.as_dict())

        # 竞价阶段额外给「开盘能不能买 / 买什么价」（带上板块榜，让板块走弱能真正否决）
        if phase == "auction":
            tick.auction = self.evaluate_auction(targets, quote_map, market, sectors)

        self._poll_holdings(tick, quote_provider, now)
        return tick

    # ─── 竞价买入决策 ───

    def evaluate_auction(self, targets: list[dict], quote_map: dict,
                         market: MarketSnapshot,
                         sectors: Optional[list] = None) -> list[dict]:
        """9:15–9:25 对昨日入选票出「可买/观察/不参与 + 买入价格区间 + 建议股数」。

        `sectors` 传入板块榜时，会按每只票的所属板块给出**板块走弱否决**
        （否则该维度形同虚设 —— 以前这里没传，文档却写了会否决）。
        """
        from dragon_quant.holdings import store as holding_store

        st = holding_store().settings()
        market_ok = (self.config.market_temp_min
                     <= market.temperature
                     <= self.config.market_temp_max)

        # 板块强度：复用 _sector_snapshot，逐票判定
        sector_ok_by_code: dict[str, bool] = {}
        if sectors:
            for t in targets:
                code = str(t.get("code") or "")
                try:
                    snap = self._sector_snapshot(t, sectors)
                    sector_ok_by_code[code] = bool(snap.ok)
                except Exception:
                    sector_ok_by_code[code] = True

        decisions = decide_auction_batch(
            targets, quote_map,
            market_temperature=market.temperature,
            market_ok=market_ok,
            sector_ok_by_code=sector_ok_by_code,
            capital=float(st.get("capital") or 300_000.0),
            max_pos_pct=float(st.get("max_pos_pct") or 20.0),
        )
        return [d.as_dict() for d in decisions]

    # ─── 我的持仓：止盈止损 ───

    def _poll_holdings(self, tick: MonitorTick, quote_provider, now: datetime):
        """拉持仓票行情并逐条判定止盈/止损/保本。

        单独批量拉一次行情（持仓可能不在真龙列表里），失败不影响主流程。
        """
        from dragon_quant.holdings import evaluate_holding, store as holding_store

        st = holding_store()
        rows = st.list()
        if not rows:
            tick.holdings_summary = {"count": 0, "market_value": 0.0,
                                     "cost_amount": 0.0, "pnl_amount": 0.0,
                                     "pnl_pct": 0.0, "alerts": 0}
            return

        codes = [h.code for h in rows]
        pmap: dict[str, float] = {}
        try:
            quotes = quote_provider.batch_get_quotes(codes)
            pmap = {str(q.code): float(q.price or 0) for q in quotes}
        except Exception as exc:
            tick.errors.append(f"持仓行情失败: {exc}")

        evals = []
        for h in rows:
            price = pmap.get(h.code, 0.0)
            ev = evaluate_holding(h, price, today=self.trade_date)
            if ev.pct > h.peak_pct:
                st.touch_peak(h.id, ev.pct)      # 保本判定需要历史峰值
            evals.append(ev)

        # 触价的排前面，方便一眼看到要处理的
        evals.sort(key=lambda e: (e.action == "持有", e.action == "待行情"))
        tick.holdings = [e.as_dict() for e in evals]

        mv = sum(e.price * e.qty for e in evals)
        cost = sum(e.cost * e.qty for e in evals)
        alerts = sum(1 for e in evals if e.action in ("止盈", "止损", "保本"))
        tick.holdings_summary = {
            "count": len(evals),
            "market_value": round(mv, 2),
            "cost_amount": round(cost, 2),
            "pnl_amount": round(mv - cost, 2),
            "pnl_pct": round((mv / cost - 1) * 100, 2) if cost else 0.0,
            "alerts": alerts,
        }

    def seconds_until_next_poll(self, now: Optional[datetime] = None) -> int:
        now = now or self._now_fn()
        phase = market_phase(now)
        if phase == "auction":
            return max(1, int(self.config.auction_interval_seconds))
        if phase == "continuous":
            return max(5, int(self.config.interval_seconds))
        if phase == "freeze":
            target = now.replace(hour=9, minute=30, second=0, microsecond=0)
            return max(1, min(60, int((target - now).total_seconds())))
        if phase == "lunch":
            target = now.replace(hour=13, minute=0, second=0, microsecond=0)
            return max(1, min(60, int((target - now).total_seconds())))
        return 60
