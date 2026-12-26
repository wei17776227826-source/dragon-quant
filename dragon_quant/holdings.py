"""
holdings.py — 我的持仓记录与止盈止损判定

定位：这是**纪律工具**，不是策略引擎。用户录入自己的真实持仓（代码/股数/成本），
盘中每个 tick 对照现价给出「该不该卖」的判断。

设计取舍：
- 持仓落在 `<DQ_DATA_DIR>/holdings.json`（原子写），**不动 SQLite 表结构** ——
  `dragons_*` 表的列名/约束属于历史兼容铁律，不许为了新功能改它。
- A 股 **T+1**：当天买入当天不能卖。所以对「今天建仓」的持仓，即便触价也只报
  `executable=False`（明日可执行），绝不给出"今天能卖"的假信号。
- 判定是纯函数（`evaluate_holding`），文件读写与行情拉取在 `HoldingStore` / web 层，
  便于单测。

止盈止损取值优先级：
    take_profit > 0 用绝对价；否则 take_profit_pct > 0 用百分比；
    两者都没有 → 用 `DEFAULT_TP_PCT` / `DEFAULT_SL_PCT`（按成本算）。
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

# ─── 默认风控参数（新建持仓时用；页面上可改）───
DEFAULT_TP_PCT = 8.0      # 止盈 +8%
DEFAULT_SL_PCT = 4.0      # 止损 -4%
DEFAULT_CAPITAL = 300_000.0   # 总资金（元），仅用于算建议股数
DEFAULT_MAX_POS_PCT = 20.0    # 单票资金上限（% of 总资金）
BREAKEVEN_TRIGGER_PCT = 5.0   # 浮盈曾达 +5% 后回落 → 提示保本
BREAKEVEN_FLOOR_PCT = 1.0     # 回落到 +1% 以内触发保本提示

ACTION_TAKE_PROFIT = "止盈"
ACTION_STOP_LOSS = "止损"
ACTION_BREAKEVEN = "保本"
ACTION_HOLD = "持有"
ACTION_PENDING = "待行情"


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _round2(v: float) -> float:
    return round(float(v) + 1e-9, 2)


def suggest_quantity(price: float, capital: float = DEFAULT_CAPITAL,
                     max_pos_pct: float = DEFAULT_MAX_POS_PCT) -> int:
    """按总资金与单票上限折算建议股数（A 股 100 股整数倍，至少 100）。

    资金不够买 100 股 → 返回 0。
    """
    if price <= 0 or capital <= 0:
        return 0
    budget = capital * max_pos_pct / 100.0
    lots = int(budget // (price * 100))
    return max(0, lots * 100)


@dataclass
class Holding:
    """一笔真实持仓。"""
    code: str
    name: str = ""
    qty: int = 0                      # 股数（100 的整数倍）
    cost: float = 0.0                 # 成本价
    buy_date: str = ""                # 买入日 YYYY-MM-DD（T+1 判定用）
    take_profit: float = 0.0          # 绝对止盈价，0 = 用百分比
    stop_loss: float = 0.0            # 绝对止损价，0 = 用百分比
    take_profit_pct: float = DEFAULT_TP_PCT
    stop_loss_pct: float = DEFAULT_SL_PCT
    note: str = ""
    id: str = ""
    created_at: float = 0.0
    # 盘中更新（不用于持久化决策，记录用）
    peak_pct: float = 0.0             # 持有期间见过的最大浮盈%（保本判定用）

    def __post_init__(self):
        if not self.id:
            self.id = uuid.uuid4().hex[:10]
        if not self.buy_date:
            self.buy_date = _today()
        if not self.created_at:
            self.created_at = time.time()

    # ─── 阈值换算 ───

    @property
    def tp_price(self) -> float:
        if self.take_profit > 0:
            return _round2(self.take_profit)
        return _round2(self.cost * (1 + self.take_profit_pct / 100.0))

    @property
    def sl_price(self) -> float:
        if self.stop_loss > 0:
            return _round2(self.stop_loss)
        return _round2(self.cost * (1 - self.stop_loss_pct / 100.0))

    @property
    def cost_amount(self) -> float:
        return _round2(self.cost * self.qty)

    @property
    def sellable_today(self) -> bool:
        """A 股 T+1：今天买的今天不能卖。"""
        return self.buy_date < _today()

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Holding":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class HoldingEval:
    """一次持仓判定结果。"""
    id: str
    code: str
    name: str
    qty: int
    cost: float
    price: float
    pct: float                      # 当前浮盈 %
    pnl_amount: float               # 当前浮盈金额
    tp_price: float
    sl_price: float
    action: str
    executable: bool                # 触价是否今天就能卖（T+1）
    reasons: list[str] = field(default_factory=list)
    hold_days: int = 0
    peak_pct: float = 0.0

    def as_dict(self) -> dict:
        return asdict(self)


def evaluate_holding(h: Holding, price: float, *, today: Optional[str] = None,
                     peak_pct: Optional[float] = None) -> HoldingEval:
    """对照现价判定该持仓该不该卖。纯函数，无 IO。

    Args:
        h: 持仓
        price: 现价（<=0 表示行情缺失）
        today: 覆盖"今天"（测试用）
        peak_pct: 已知的持有期最大浮盈%，用于保本判定；不传则用 h.peak_pct
    """
    today = today or _today()
    peak = h.peak_pct if peak_pct is None else peak_pct
    tp, sl = h.tp_price, h.sl_price
    exec_today = h.buy_date < today

    try:
        d0 = datetime.strptime(h.buy_date, "%Y-%m-%d")
        d1 = datetime.strptime(today, "%Y-%m-%d")
        hold_days = max(0, (d1 - d0).days)
    except ValueError:
        hold_days = 0

    if price <= 0 or h.cost <= 0:
        return HoldingEval(
            id=h.id, code=h.code, name=h.name, qty=h.qty, cost=h.cost,
            price=0.0, pct=0.0, pnl_amount=0.0, tp_price=tp, sl_price=sl,
            action=ACTION_PENDING, executable=False,
            reasons=["行情缺失，无法判定"], hold_days=hold_days, peak_pct=peak,
        )

    pct = (price / h.cost - 1) * 100.0
    pnl = (price - h.cost) * h.qty
    peak = max(peak, pct)
    reasons: list[str] = []

    if price >= tp:
        action = ACTION_TAKE_PROFIT
        reasons.append(f"现价 {price:.2f} ≥ 止盈价 {tp:.2f}（浮盈 {pct:+.2f}%）")
    elif price <= sl:
        action = ACTION_STOP_LOSS
        reasons.append(f"现价 {price:.2f} ≤ 止损价 {sl:.2f}（浮亏 {pct:+.2f}%）")
    elif peak >= BREAKEVEN_TRIGGER_PCT and pct <= BREAKEVEN_FLOOR_PCT:
        action = ACTION_BREAKEVEN
        reasons.append(
            f"曾达 +{peak:.2f}% 后回落到 {pct:+.2f}%，建议上移止损到成本 {h.cost:.2f}")
    else:
        action = ACTION_HOLD
        to_tp = (tp / price - 1) * 100 if price > 0 else 0
        to_sl = (1 - sl / price) * 100 if price > 0 else 0
        reasons.append(f"距止盈 {to_tp:+.1f}% / 距止损 {-to_sl:+.1f}%")

    if action != ACTION_HOLD and not exec_today:
        reasons.append(f"T+1：{h.buy_date} 买入，今日不可卖，明日开盘可执行")

    return HoldingEval(
        id=h.id, code=h.code, name=h.name, qty=h.qty, cost=h.cost,
        price=_round2(price), pct=round(pct, 2), pnl_amount=_round2(pnl),
        tp_price=tp, sl_price=sl, action=action, executable=exec_today and action != ACTION_HOLD,
        reasons=reasons, hold_days=hold_days, peak_pct=round(peak, 2),
    )


def _validate_levels(cost: float, tp: float, sl: float):
    """校验止盈/止损与成本的关系。倒挂会导致一开仓就同时触价，必须拦住。

    tp/sl 为 0 表示"用百分比"，此时不校验该侧。
    """
    if cost <= 0:
        raise ValueError("成本价必须大于 0")
    if tp and sl and sl >= tp:
        raise ValueError(f"止损价 {sl} 不能高于或等于止盈价 {tp}（否则一开仓就同时触价）")
    if tp and tp <= cost:
        raise ValueError(f"止盈价 {tp} 不能低于或等于成本价 {cost}")
    if sl and sl >= cost:
        raise ValueError(f"止损价 {sl} 不能高于或等于成本价 {cost}")


class HoldingStore:
    """持仓的 JSON 持久化（原子写）+ 线程安全 CRUD。"""

    def __init__(self, path: Optional[Path] = None):
        if path is None:
            from dragon_quant.storage.paths import DATA_DIR
            path = Path(DATA_DIR) / "holdings.json"
        self._path = Path(path)
        self._lock = threading.Lock()
        self._rows: list[Holding] = []
        self._settings: dict = {
            "capital": DEFAULT_CAPITAL,
            "max_pos_pct": DEFAULT_MAX_POS_PCT,
        }
        self._load()

    # ─── 文件 IO ───

    def _load(self):
        try:
            if self._path.is_file():
                blob = json.loads(self._path.read_text(encoding="utf-8"))
                rows = blob.get("holdings") or []
                self._rows = [Holding.from_dict(r) for r in rows if isinstance(r, dict)]
                st = blob.get("settings") or {}
                for k in ("capital", "max_pos_pct"):
                    if isinstance(st.get(k), (int, float)):
                        self._settings[k] = float(st[k])
        except Exception:
            # 文件损坏不能拖垮服务：保留空列表，下次写入自愈
            self._rows = []

    def _save_locked(self):
        payload = {
            "holdings": [h.to_dict() for h in self._rows],
            "settings": self._settings,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_name(f"{self._path.name}.{uuid.uuid4().hex}.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            os.replace(tmp, self._path)
        except Exception as e:
            print(f"  ⚠️ 持仓保存失败: {e}", file=sys.stderr)

    # ─── 查询 ───

    @property
    def path(self) -> Path:
        return self._path

    def settings(self) -> dict:
        with self._lock:
            return dict(self._settings)

    def set_settings(self, capital: Optional[float] = None,
                     max_pos_pct: Optional[float] = None) -> dict:
        with self._lock:
            if capital is not None and capital > 0:
                self._settings["capital"] = float(capital)
            if max_pos_pct is not None and max_pos_pct > 0:
                self._settings["max_pos_pct"] = float(max_pos_pct)
            self._save_locked()
            return dict(self._settings)

    def list(self) -> list[Holding]:
        with self._lock:
            return list(self._rows)

    def get(self, holding_id: str) -> Optional[Holding]:
        with self._lock:
            return next((h for h in self._rows if h.id == holding_id), None)

    def find(self, code: str) -> list[Holding]:
        with self._lock:
            return [h for h in self._rows if h.code == code]

    # ─── 变更 ───

    def add(self, *, code: str, qty: int, cost: float, name: str = "",
            buy_date: str = "", take_profit: float = 0.0, stop_loss: float = 0.0,
            take_profit_pct: Optional[float] = None,
            stop_loss_pct: Optional[float] = None, note: str = "") -> Holding:
        code = (code or "").strip()
        if not code:
            raise ValueError("需要股票代码")
        if qty <= 0:
            raise ValueError("股数必须大于 0")
        if qty % 100 != 0:
            raise ValueError("股数必须是 100 的整数倍（A 股一手）")
        if cost <= 0:
            raise ValueError("成本价必须大于 0")
        _validate_levels(float(cost), float(take_profit or 0), float(stop_loss or 0))
        h = Holding(
            code=code, name=name, qty=int(qty), cost=float(cost),
            buy_date=buy_date or _today(),
            take_profit=float(take_profit or 0), stop_loss=float(stop_loss or 0),
            take_profit_pct=float(take_profit_pct if take_profit_pct is not None
                                  else DEFAULT_TP_PCT),
            stop_loss_pct=float(stop_loss_pct if stop_loss_pct is not None
                                else DEFAULT_SL_PCT),
            note=note,
        )
        with self._lock:
            self._rows.append(h)
            self._save_locked()
        return h

    def update(self, holding_id: str, **fields) -> Holding:
        """改持仓。**先校验、后落值** —— 校验失败不能留下半改的内存对象。

        （曾经的写法是先 setattr 再校验，校验抛错后内存里留着非法值、磁盘还是旧值，
        后续读到的是脏对象。）
        """
        with self._lock:
            h = next((x for x in self._rows if x.id == holding_id), None)
            if h is None:
                raise KeyError(f"持仓不存在: {holding_id}")

            # 1) 先构造候选值并整体校验
            cand = {k: v for k, v in fields.items()
                    if k not in ("id", "created_at") and hasattr(h, k) and v is not None}
            qty = cand.get("qty", h.qty)
            if int(qty) % 100 != 0:
                raise ValueError("股数必须是 100 的整数倍（A 股一手）")
            _validate_levels(float(cand.get("cost", h.cost)),
                             float(cand.get("take_profit", h.take_profit) or 0),
                             float(cand.get("stop_loss", h.stop_loss) or 0))

            # 2) 校验通过才落值
            for k, v in cand.items():
                setattr(h, k, v)
            self._save_locked()
            return h

    def remove(self, holding_id: str) -> bool:
        with self._lock:
            n = len(self._rows)
            self._rows = [h for h in self._rows if h.id != holding_id]
            if len(self._rows) != n:
                self._save_locked()
                return True
            return False

    def clear(self) -> int:
        with self._lock:
            n = len(self._rows)
            self._rows = []
            self._save_locked()
            return n

    # ─── 盘中更新峰值（保本判定用）───

    def touch_peak(self, holding_id: str, pct: float):
        with self._lock:
            h = next((x for x in self._rows if x.id == holding_id), None)
            if h is not None and pct > h.peak_pct:
                h.peak_pct = round(pct, 2)
                self._save_locked()


# 进程内单例（web_ui 层共用）
STORE: Optional[HoldingStore] = None
_STORE_LOCK = threading.Lock()


def store() -> HoldingStore:
    global STORE
    if STORE is None:
        with _STORE_LOCK:
            if STORE is None:
                STORE = HoldingStore()
    return STORE
