"""
web_ui/jobs.py — H5 后台作业管理

Tk 界面用「后台线程 + queue + 主线程轮询」跑长任务；H5 里没有主线程事件循环，
所以改成服务端作业模型：

    submit() → 起工作线程 → 更新 phase / 追加日志行 → 通知订阅者
    前端     → GET /api/jobs/{id}          轮询快照
             → GET /api/jobs/{id}/stream   SSE 实时推送

设计要点：
- 作业状态在**内存**里（进程重启即清空），只保留最近 MAX_JOBS 条。
- 日志行有上限（MAX_LOG_LINES），防止长任务把内存吃满。
- 工作线程内会把进程级 stdout/stderr 重定向进本作业的日志缓冲
  （orchestrator 是 print 驱动进度的），因此**同一时刻只允许一个 scan**
  ——否则两个线程抢全局 stdout 会互相串日志。
- threading.Lock 保护所有读写；Condition 用于 SSE 等待新日志，避免忙轮询。
"""

from __future__ import annotations

import io
import sys
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

MAX_JOBS = 20           # 保留的作业条数（超出丢最旧）
MAX_LOG_LINES = 2000    # 每个作业保留的日志行数
DONE_STATUSES = ("done", "error")


def _save_dir() -> Path:
    """Save 目录（`DQ_SAVE_DIR` 优先，否则 `<DATA_DIR>/../Save`），并确保存在。

    目录解析统一走 `storage.paths.get_save_dir()`（`DQ_SAVE_DIR` 优先）；回退基准用
    `DATA_DIR.parent`（历史口径），避免改这里时悄悄挪动既有落盘位置。
    """
    from dragon_quant.storage.paths import DATA_DIR, get_save_dir
    d = get_save_dir(DATA_DIR.parent)
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_scan_snapshot(job: "Job", result: Any = None,
                       now: Optional[datetime] = None) -> Optional[str]:
    """把一轮扫榜作业的结果渲染成 HTML，落盘到 `<Save>/YYYY-MM-DD.html`
    （同日第 N 个为 `YYYY-MM-DD-N.html`，如 `2026-10-12-2.html`，不覆盖）。

    内容口径：**结果表 + 底部折叠的本轮日志**，由 `report_html.render_scan_html()`
    渲染（自包含单文件）。日志取自作业日志缓冲，含各 Phase 过程与五维详细报告。

    落盘失败**不抛异常**：扫榜已经跑完，不能因为写文件失败把作业判成 error。
    失败信息打到 stderr —— 它会被作业日志捕获，前端看得到。

    Args:
        job: 作业（日志来源）。
        result: `orchestrator.scan()` 的返回；不传时退回 `job.result`。

    Returns: 落盘路径；失败返回 None。
    """
    from dragon_quant.report_html import render_scan_html
    from dragon_quant.storage.paths import scan_snapshot_path
    try:
        path = scan_snapshot_path(_save_dir(), now)
        entries = job.logs()
        lines: list[str] = []
        if entries and entries[0]["seq"] > 0:
            lines.append(f"（前 {entries[0]['seq']} 行超出日志缓冲上限，未保留）")
        lines.extend(e["line"] for e in entries)

        payload = result if isinstance(result, dict) else job.result
        if not isinstance(payload, dict):
            payload = {}
        # 作业失败时也把错误写进报告，避免落一份"看着正常"的空报告
        if job.error and not payload.get("error"):
            payload = dict(payload, error=job.error)

        path.write_text(render_scan_html(payload, lines), encoding="utf-8")
        return str(path)
    except Exception as e:
        print(f"  ⚠️ 扫榜返回信息保存失败: {e}", file=sys.stderr)
        return None


class Job:
    """一次后台作业（目前只有 scan）。"""

    def __init__(self, kind: str, params: dict):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.params = params
        self.status = "running"           # running | done | error
        self.phase: str = ""
        self.phase_message: str = ""
        self.error: Optional[str] = None
        self.result: Any = None
        self.created_at = time.time()
        self.finished_at: Optional[float] = None
        # (phase, phase_message, line)：阶段随行一起记录。
        # 不能等到读取时再取 job.phase —— 行入队后阶段可能已经推进，
        # 会把 "Phase C" 那行贴成 D 的标签（真实踩过的竞态）。
        self._lines: deque[tuple[str, str, str]] = deque(maxlen=MAX_LOG_LINES)
        self._dropped = 0                 # 因上限被丢弃的行数

    # ─── 状态更新（调用方须持有 JobManager._lock）───

    def append_line(self, line: str):
        if len(self._lines) == self._lines.maxlen:
            self._dropped += 1
        self._lines.append((self.phase, self.phase_message, line))

    def set_phase(self, phase: str, message: str):
        self.phase = phase
        self.phase_message = message

    def finish(self, status: str, result: Any = None, error: Optional[str] = None):
        self.status = status
        self.result = result
        self.error = error
        self.finished_at = time.time()

    # ─── 快照 ───

    @property
    def log_count(self) -> int:
        return self._dropped + len(self._lines)

    def snapshot(self, include_result: bool = True) -> dict:
        d = {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "params": self.params,
            "phase": self.phase,
            "phase_message": self.phase_message,
            "error": self.error,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "elapsed_s": round((self.finished_at or time.time()) - self.created_at, 1),
            "log_count": self.log_count,
        }
        if include_result:
            d["result"] = self.result
        return d

    def logs(self, since: int = 0) -> list[dict]:
        """返回第 since 条之后的新日志行（全局序号），每行带写入时的阶段。"""
        base = self._dropped
        out = []
        for i, (phase, msg, line) in enumerate(self._lines):
            seq = base + i
            if seq >= since:
                out.append({"seq": seq, "line": line,
                            "phase": phase, "phase_message": msg})
        return out

    def log_cursor(self) -> int:
        return self._dropped + len(self._lines)


class _TeeWriter(io.TextIOBase):
    """把写入同时转给原 stdout 和作业日志缓冲，按行切分。"""

    def __init__(self, job: Job, jobs: "JobManager", original, echo: bool = True):
        self._job = job
        self._jobs = jobs
        self._original = original
        self._echo = echo
        self._buf = ""

    def write(self, s: str) -> int:  # type: ignore[override]
        if not isinstance(s, str):
            s = str(s)
        if self._echo:
            try:
                self._original.write(s)
            except Exception:
                pass
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._jobs._emit_log(self._job, line.rstrip("\r"))
        # 进度行可能没有换行结尾，过长时也吐出去
        if len(self._buf) > 4096:
            self._jobs._emit_log(self._job, self._buf)
            self._buf = ""
        return len(s)

    def flush(self) -> None:  # type: ignore[override]
        try:
            self._original.flush()
        except Exception:
            pass

    def isatty(self) -> bool:  # type: ignore[override]
        return False


class JobManager:
    """线程安全的作业表 + 日志订阅。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._jobs: dict[str, Job] = {}
        self._order: deque[str] = deque()
        self._running_scan: Optional[str] = None

    # ─── 提交 ───

    def submit(self, kind: str, params: dict, fn: Callable[[Job], Any],
               exclusive: bool = False) -> tuple[Optional[Job], Optional[str]]:
        """提交作业。返回 (job, error)。exclusive=True 时同类作业不可并发。"""
        with self._lock:
            if exclusive and self._running_scan is not None:
                other = self._jobs.get(self._running_scan)
                if other is not None and other.status not in DONE_STATUSES:
                    return None, f"已有 {other.kind} 作业正在运行（{other.id}），请等它结束"
            job = Job(kind, params)
            self._jobs[job.id] = job
            self._order.append(job.id)
            if exclusive:
                self._running_scan = job.id
            while len(self._order) > MAX_JOBS:
                old = self._order.popleft()
                self._jobs.pop(old, None)

        t = threading.Thread(target=self._run, args=(job, fn), daemon=True,
                             name=f"dq-job-{job.kind}-{job.id}")
        t.start()
        return job, None

    def _run(self, job: Job, fn: Callable[[Job], Any]):
        try:
            # orchestrator 靠 print 报进度 → 捕获进本作业日志
            with self._capture_stdout(job):
                result = fn(job)
            with self._cond:
                job.finish("done", result=result)
                self._cond.notify_all()
        except Exception as e:  # 任何失败都落到作业状态里，别吞
            import traceback
            tb = traceback.format_exc()
            with self._cond:
                for line in tb.rstrip("\n").split("\n"):
                    job.append_line(line)
                job.finish("error", error=f"{type(e).__name__}: {e}")
                self._cond.notify_all()
        finally:
            with self._cond:
                if self._running_scan == job.id:
                    self._running_scan = None
                self._cond.notify_all()

    @contextmanager
    def _capture_stdout(self, job: Job):
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout = _TeeWriter(job, self, old_out)          # type: ignore[assignment]
        sys.stderr = _TeeWriter(job, self, old_err)          # type: ignore[assignment]
        try:
            yield
        finally:
            sys.stdout, sys.stderr = old_out, old_err

    # ─── 日志/阶段 ───

    # orchestrator 用 emoji + "Phase X" 打印阶段名，这里从日志流里识别，
    # 不改 orchestrator 的签名（scan() 没有 progress 回调形参）。
    _PHASE_MARKERS = (
        ("Phase A", "A", "板块排行"),
        ("Phase B", "B", "候选股筛选"),
        ("Phase C", "C", "连板高度"),
        ("Phase D", "D", "并发加载"),
        ("Phase E", "E", "五维打分"),
        ("Phase F", "F", "输出与持久化"),
    )

    def _emit_log(self, job: Job, line: str):
        with self._cond:
            # 先认阶段，再收行：这样这一行会带上它自己所属的阶段
            for marker, phase, label in self._PHASE_MARKERS:
                if marker in line:
                    job.set_phase(phase, label)
                    break
            job.append_line(line)
            self._cond.notify_all()

    # ─── 查询 ───

    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self) -> list[dict]:
        with self._lock:
            return [self._jobs[i].snapshot(include_result=False)
                    for i in reversed(self._order) if i in self._jobs]

    def has_running(self, kind: str) -> Optional[Job]:
        with self._lock:
            for i in self._order:
                j = self._jobs.get(i)
                if j is not None and j.kind == kind and j.status not in DONE_STATUSES:
                    return j
        return None

    def wait_for_change(self, job: Job, cursor: int, timeout: float = 15.0) -> None:
        """SSE 用：等待新日志或状态变化（带超时以便发 keepalive）。"""
        with self._cond:
            if job.log_cursor() > cursor or job.status in DONE_STATUSES:
                return
            self._cond.wait(timeout)


# 进程内单例（web_ui/server.py 与 api 层共用）
JOBS = JobManager()


# ════════════════════════════════════════════════════════════
# 盘中买入监测（长驻轮询）
# ════════════════════════════════════════════════════════════

class MonitorRunner:
    """在 Web 服务进程内跑 `monitor.IntradayBuyMonitor` 的轮询线程。

    与 `monitor.py` 的关系：
    - 复用同一个 `monitor.py`（该模块本身无界面/无线程/不写盘）；
    - 由 `POST /api/monitor/start|stop` 驱动守护线程；
    - **信号落盘在这里补上**（monitor.py 只返回信号），
      格式：TSV 追加到 `<DQ_SAVE_DIR>/buy_signals_YYYY.M.D.txt`。

    只保留最新一个 tick（前端要的是"当前盘面"，不是历史流水）。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._thread: Optional[threading.Thread] = None
        self._stop: Optional[threading.Event] = None
        self._config = None
        self._monitor = None
        self._tick: Optional[dict] = None
        self._signals: list[dict] = []
        self._errors: list[str] = []
        self._started_at: Optional[float] = None
        self._ticks = 0
        self._gen = 0                     # 每次 start/stop 自增，供 SSE 判断换代
        self._exits_written: set[str] = set()   # 已落盘的持仓代码（当日去重，防刷屏）

    # ─── 生命周期 ───

    def start(self, params: dict) -> dict:
        from datetime import datetime

        from dragon_quant.monitor import IntradayBuyMonitor, MonitorConfig

        trade_date = _norm_trade_date(params.get("trade_date"))
        if not trade_date:
            raise ValueError("需要 trade_date（YYYYMMDD 或 YYYY-MM-DD）")

        with self._cond:
            if self._thread is not None and self._thread.is_alive():
                raise ValueError("监测已在运行，请先停止")

            cfg = MonitorConfig(
                trade_date=trade_date,
                interval_seconds=int(params.get("interval_seconds", 300)),
                auction_interval_seconds=int(params.get("auction_interval_seconds", 5)),
                market_temp_min=float(params.get("market_temp_min", 35.0)),
                market_temp_max=float(params.get("market_temp_max", 85.0)),
                sector_min_pct=float(params.get("sector_min_pct", -0.5)),
                max_buy_pct=float(params.get("max_buy_pct", 7.0)),
                min_volume_ratio=float(params.get("min_volume_ratio", 1.0)),
                auction_min_pct=float(params.get("auction_min_pct", 0.5)),
                auction_max_pct=float(params.get("auction_max_pct", 5.0)),
                rearm_seconds=int(params.get("rearm_seconds", 600)),
            )
            if cfg.market_temp_min >= cfg.market_temp_max:
                raise ValueError("市场温度下限必须小于上限")
            if cfg.auction_min_pct >= cfg.auction_max_pct:
                raise ValueError("竞价涨幅下限必须小于上限")

            self._config = cfg
            self._monitor = IntradayBuyMonitor(cfg)
            self._stop = threading.Event()
            self._tick = None
            self._signals = []
            self._errors = []
            self._ticks = 0
            self._started_at = time.time()
            self._gen += 1
            self._exits_written = set()
            self._thread = threading.Thread(target=self._loop, args=(self._stop,),
                                            daemon=True, name="dq-monitor")
            self._thread.start()
        return self.status()

    def stop(self) -> dict:
        with self._cond:
            stop, thread = self._stop, self._thread
            if stop is not None:
                stop.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=5)
        with self._cond:
            self._thread = None
            self._stop = None
            self._gen += 1
            self._cond.notify_all()
        return self.status()

    # ─── 轮询线程 ───

    def _loop(self, stop: threading.Event):
        # 每轮重新取 monitor：load_targets 每次都读库，所以新入库的真龙会自动纳入
        while not stop.is_set():
            try:
                tick = self._monitor.poll_once()
                data = _tick_to_dict(tick)
                new_signals = tick.signals or []
                if new_signals:
                    self._write_signals(new_signals)
                if data.get("holdings"):
                    self._write_exits(data["holdings"])   # 止盈/止损留痕
                with self._cond:
                    self._tick = data
                    self._ticks += 1
                    self._signals.extend(new_signals)
                    self._signals = self._signals[-50:]
                    self._errors = list(tick.errors or [])
                    self._cond.notify_all()
                delay = max(1, int(tick.next_poll_seconds or 60))
            except Exception as e:  # 单轮失败不能让线程死掉
                import traceback
                with self._cond:
                    self._errors = [f"{type(e).__name__}: {e}"]
                    self._tick = {"error": self._errors[0],
                                  "traceback": traceback.format_exc()[-1500:]}
                    self._cond.notify_all()
                delay = 60
            # 分片等待，保证 stop 后最多 1s 就退出
            deadline = time.time() + delay
            while time.time() < deadline and not stop.is_set():
                time.sleep(min(1.0, max(0.05, deadline - time.time())))

    def _write_signals(self, signals: list[dict]):
        """追加到 Save/buy_signals_YYYY.M.D.txt。

        ⚠️ 文件名沿用**不补零**写法 → `2026.9.17`，与历史上已落盘的信号文件逐字一致。
        直接用 `replace("-", ".")` 会得到补零的 `2026.09.17`，于是同一台机器上
        同一交易日会分裂成两个信号文件（真踩过的坑，别改回去）。
        """
        from datetime import datetime
        try:
            save_dir = _save_dir()
            for s in signals:
                raw = str(s.get("trade_date") or datetime.now().strftime("%Y-%m-%d"))
                path = save_dir / f"buy_signals_{_stem(raw)}.txt"
                line = (f"{s.get('created_at', '')}\t{s.get('code', '')}\t"
                        f"{s.get('name', '')}\t{s.get('action', '')}\t"
                        f"{s.get('price', '')}\t{s.get('pct', '')}%\t"
                        f"{s.get('reason', '')}\n")
                with open(path, "a", encoding="utf-8") as f:
                    f.write(line)
        except Exception as e:
            # 不静默：落盘失败要让用户能看到（但也不能影响监测主流程）
            print(f"  ⚠️ 买入信号落盘失败: {e}", file=sys.stderr)

    def _write_exits(self, evals: list[dict]):
        """把**触发的**持仓止盈/止损/保本写入 Save/sell_signals_YYYY.M.D.txt。

        与买入信号分开一个文件：语义不同（买 vs 卖），混在一起容易误读。
        每个 (代码, 动作) 每天只写一次，避免逐 tick 刷屏。
        """
        from datetime import datetime
        try:
            save_dir = _save_dir()
            fresh = []
            for e in evals:
                action = e.get("action")
                if action not in ("止盈", "止损", "保本"):
                    continue
                key = f"{e.get('code')}"
                if key in self._exits_written:
                    continue
                self._exits_written.add(key)
                fresh.append(e)
            if not fresh:
                return
            today = datetime.now().strftime("%Y-%m-%d")
            path = save_dir / f"sell_signals_{_stem(today)}.txt"
            with open(path, "a", encoding="utf-8") as f:
                for e in fresh:
                    reason = "；".join(e.get("reasons") or [])[:200]
                    exec_note = "可执行" if e.get("executable") else "T+1待明日"
                    f.write(
                        f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\t"
                        f"{e.get('code','')}\t{e.get('name','')}\t{e.get('action','')}\t"
                        f"{e.get('price','')}\t{e.get('pct','')}%\t"
                        f"{exec_note} 成本{e.get('cost','')} 止盈{e.get('tp_price','')} "
                        f"止损{e.get('sl_price','')}\t{reason}\n")
        except Exception as e:
            print(f"  ⚠️ 卖出信号落盘失败: {e}", file=sys.stderr)

    # ─── 查询 ───

    @property
    def running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def status(self) -> dict:
        with self._lock:
            cfg = self._config
            return {
                "running": self._thread is not None and self._thread.is_alive(),
                "trade_date": getattr(cfg, "trade_date", None),
                "config": _config_to_dict(cfg) if cfg else None,
                "started_at": self._started_at,
                "elapsed_s": round(time.time() - self._started_at, 1) if self._started_at else None,
                "ticks": self._ticks,
                "errors": list(self._errors),
                "signal_count": len(self._signals),
                "signals": list(self._signals[-20:]),
                "tick": self._tick,
                "generation": self._gen,
            }

    def wait_for_update(self, cursor: tuple, timeout: float = 20.0) -> None:
        """SSE 用：cursor = (generation, ticks)，有变化或超时即返回。"""
        with self._cond:
            if (self._gen, self._ticks) != cursor:
                return
            self._cond.wait(timeout)

    @property
    def cursor(self) -> tuple:
        with self._lock:
            return (self._gen, self._ticks)


def _norm_trade_date(raw) -> Optional[str]:
    v = str(raw or "").strip().replace("-", "").replace("/", "")
    if len(v) != 8 or not v.isdigit():
        return None
    return f"{v[:4]}-{v[4:6]}-{v[6:8]}"


def _stem(raw: str) -> str:
    """日期 → 文件名用的**不补零**写法（2026.9.17）。

    与 `Save/` 里历史信号文件（`buy_signals_2026.9.17.txt`）逐字一致 ——
    改成补零会让同一交易日分裂成两个文件。
    """
    from datetime import datetime
    try:
        d = datetime.strptime(str(raw).replace(".", "-")[:10], "%Y-%m-%d")
        return f"{d.year}.{d.month}.{d.day}"
    except ValueError:
        return str(raw).replace("-", ".")


def _config_to_dict(cfg) -> Optional[dict]:
    if cfg is None:
        return None
    keys = ("trade_date", "interval_seconds", "auction_interval_seconds",
            "market_temp_min", "market_temp_max", "sector_min_pct", "max_buy_pct",
            "min_volume_ratio", "auction_min_pct", "auction_max_pct", "rearm_seconds")
    return {k: getattr(cfg, k, None) for k in keys}


def _tick_to_dict(tick) -> dict:
    m = tick.market
    return {
        "ts": time.time(),
        "phase": tick.phase,
        "phase_label": tick.phase_label,
        "next_poll_seconds": tick.next_poll_seconds,
        "market": {
            "temperature": m.temperature, "status": m.status,
            "average_pct": m.average_pct, "index_pcts": m.index_pcts,
            "error": m.error,
        },
        "rows": tick.rows,
        "signals": tick.signals,
        "errors": tick.errors,
        # 竞价买入决策（仅 auction 阶段有内容）
        "auction": getattr(tick, "auction", None) or [],
        # 我的持仓止盈止损判定（每个 tick 都有）
        "holdings": getattr(tick, "holdings", None) or [],
        "holdings_summary": getattr(tick, "holdings_summary", None) or {},
    }


MONITOR = MonitorRunner()
