// 通用工具函数

export function fmtPct(v: number | null | undefined): string {
  if (v == null) return "—";
  return (v > 0 ? "+" : "") + v.toFixed(2) + "%";
}

export function fmtNum(
  v: number | null | undefined,
  digits = 2
): string {
  if (v == null) return "—";
  return v.toFixed(digits);
}

/** 收益/回撤红绿着色：A股习惯红涨绿跌，>0 红，<0 绿，否则默认 */
export function pnlColor(v: number | null | undefined): string | undefined {
  if (v == null || v === 0) return undefined;
  return v > 0 ? "var(--mantine-color-red-5)" : "var(--mantine-color-teal-4)";
}

export type StatusMeta = { label: string; color: string };

export function statusMeta(status: string | null | undefined): StatusMeta {
  switch (status) {
    case "completed":
      return { label: "已完成", color: "teal" };
    case "pending":
      return { label: "待回测", color: "yellow" };
    case "no_entry":
      return { label: "无介入", color: "gray" };
    case "error":
      return { label: "错误", color: "red" };
    default:
      return { label: status ?? "—", color: "gray" };
  }
}

/** 把 unknown 异常转成可展示的错误文本（fetch 失败/后端 error 字段等） */
export function errText(e: unknown): string {
  if (e instanceof Error) return e.message;
  if (typeof e === "string") return e;
  if (e == null) return "未知错误";
  return String(e);
}

/** 千分位整数/保留位数，空值给 "—"。 */
export function fmtInt(v: number | null | undefined): string {
  if (v == null) return "—";
  return v.toLocaleString("zh-CN", { maximumFractionDigits: 0 });
}

/** 大数缩写：亿 / 万。 */
export function fmtCompact(v: number | null | undefined): string {
  if (v == null) return "—";
  const abs = Math.abs(v);
  if (abs >= 1e8) return `${(v / 1e8).toFixed(2)}亿`;
  if (abs >= 1e4) return `${(v / 1e4).toFixed(2)}万`;
  return String(Math.round(v));
}

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

/** epoch ms → `HH:MM`（分时/盘中时间轴）。 */
export function fmtClock(ms: number | null | undefined): string {
  if (ms == null) return "—";
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return "—";
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

/** epoch ms → `MM-DD HH:MM`（日K/日志时间）。 */
export function fmtDateTime(ms: number | null | undefined): string {
  if (ms == null) return "—";
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return "—";
  return `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(
    d.getMinutes()
  )}`;
}

/** epoch 秒/毫秒 → `YYYY-MM-DD HH:MM:SS`；兼容后端直接给字符串的情况。 */
export function fmtStamp(v: number | string | null | undefined): string {
  if (v == null || v === "") return "—";
  if (typeof v === "string") return v;
  // 后端有的地方给秒（time.time()），有的给毫秒，靠量级区分
  const ms = v > 1e11 ? v : v * 1000;
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return "—";
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(
    d.getHours()
  )}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
}

/** `20260917` / `2026-09-17` → `2026-09-17`；识别不了就原样返回。 */
export function normalizeDate(input: string): string {
  const s = input.trim().replace(/[/.]/g, "-");
  if (/^\d{8}$/.test(s)) return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`;
  return s;
}

/**
 * 日期 → 中文显示 `2026年9月17日`。
 *
 * 只做**显示**用，不改数值/排序（表格排序仍按原始 `YYYY-MM-DD` 字符串比较，
 * ISO 格式的字典序恰好等于时间序，不会因显示格式而错乱）。
 * 支持 `20260917` / `2026-09-17` / `2026/9/17` / `2026.9.17`；空值返回 `—`。
 */
export function fmtCnDate(input: string | null | undefined): string {
  if (!input) return "—";
  let s = String(input).trim();
  if (!s) return "—";
  if (/^\d{8}$/.test(s)) s = `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`;
  const m = /^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})/.exec(s.replace(/\//g, "-"));
  if (!m) return s; // 认不出来就原样显示，别把信息弄丢
  const [, y, mo, d] = m;
  return `${y}年${Number(mo)}月${Number(d)}日`;
}

/** 日期时间 → `2026年9月17日 10:30`（用于"起始时间"这类展示）。 */
export function fmtCnDateTime(input: string | number | null | undefined): string {
  if (input == null || input === "") return "—";
  if (typeof input === "string" && /^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}/.test(input)) {
    const [datePart, timePart] = input.split(/[ T]/);
    const date = fmtCnDate(datePart);
    return timePart ? `${date} ${timePart.slice(0, 5)}` : date;
  }
  const ms = typeof input === "number" && input < 1e11 ? input * 1000 : (input as number);
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return "—";
  return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日 ${pad2(
    d.getHours()
  )}:${pad2(d.getMinutes())}`;
}

/** 今天是 `YYYY-MM-DD`（本地时区）。 */
export function todayIso(): string {
  const d = new Date();
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}

/** 按 A 股习惯给涨跌着色：>0 红，<0 绿，0/空 默认。 */
export function pctColor(v: number | null | undefined): string | undefined {
  if (v == null || v === 0) return undefined;
  return v > 0 ? "red.4" : "teal.4";
}

/**
 * 盘中时段（后端 `monitor.market_phase`）→ 中文名与徽章色。
 * 监测页与竞价决策面板共用同一份，避免两处文案漂移。
 */
export const MONITOR_PHASE_META: Record<string, { label: string; color: string }> = {
  auction: { label: "集合竞价", color: "grape" },
  freeze: { label: "竞价结束等待开盘", color: "grape" },
  continuous: { label: "连续竞价", color: "teal" },
  lunch: { label: "午间休市", color: "gray" },
  closed: { label: "非交易时段", color: "gray" },
};
