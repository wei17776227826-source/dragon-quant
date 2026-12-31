// 后端 API 类型定义与 fetch 封装。
// - 回测/龙头数据字段对齐 dragon_quant/storage/db.py
// - 扫榜作业与 SSE 契约对齐 web_ui/api.py + web_ui/jobs.py
//
// 约定：页面可能以 `http://host:8765/?token=XXXX` 打开，令牌存 sessionStorage，
// 之后所有请求带 `X-DQ-Token` 头（EventSource 不能设头，改走 `?token=`）。

import { errText } from "./utils";

// ════════════════════════════════════════════════════════════
// 访问令牌
// ════════════════════════════════════════════════════════════

const TOKEN_KEY = "dq_token";

function tokenStore(): Storage | null {
  try {
    return window.sessionStorage;
  } catch {
    return null; // 隐私模式等场景下 sessionStorage 可能不可用
  }
}

export function getToken(): string | null {
  const s = tokenStore();
  if (!s) return null;
  try {
    const v = s.getItem(TOKEN_KEY);
    return v && v.trim() ? v.trim() : null;
  } catch {
    return null;
  }
}

/** 从 URL `?token=` 读取并持久化；URL 未带 token 时返回已保存的令牌。 */
export function initTokenFromUrl(): string | null {
  try {
    const raw = new URLSearchParams(window.location.search).get("token");
    if (raw && raw.trim()) {
      const token = raw.trim();
      try {
        tokenStore()?.setItem(TOKEN_KEY, token);
      } catch {
        /* 存不下也不影响本次会话 */
      }
      return token;
    }
  } catch {
    /* location 异常时回落 */
  }
  return getToken();
}

/** 带令牌的请求头；无令牌时不加该头（后端未开鉴权时可直接访问）。 */
export function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const token = getToken();
  return token ? { ...extra, "X-DQ-Token": token } : { ...extra };
}

/** SSE 地址：EventSource 无法自定义请求头，令牌只能放查询串（后端两处都接受）。 */
export function jobStreamUrl(jobId: string): string {
  const base = `/api/jobs/${encodeURIComponent(jobId)}/stream`;
  const token = getToken();
  return token ? `${base}?token=${encodeURIComponent(token)}` : base;
}

// ════════════════════════════════════════════════════════════
// 请求基础工具
// ════════════════════════════════════════════════════════════

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

/** 从失败响应里抠出可读错误：优先后端 {"error": "..."}，否则截断原始文本。 */
async function errorText(res: Response, what: string): Promise<string> {
  let detail = "";
  try {
    const text = (await res.text()).trim();
    if (text) {
      try {
        const parsed: unknown = JSON.parse(text);
        detail =
          isRecord(parsed) && typeof parsed.error === "string"
            ? parsed.error
            : text.slice(0, 200);
      } catch {
        detail = text.slice(0, 200);
      }
    }
  } catch {
    /* 读响应体失败就只用状态码 */
  }
  if (res.status === 401) {
    return "未授权：访问令牌缺失或错误。请用服务器打印的带 ?token= 的完整局域网地址重新打开本页。";
  }
  const head = `${what}失败（HTTP ${res.status}）`;
  return detail ? `${head}：${detail}` : head;
}

async function getJson<T>(url: string, what: string): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, { headers: authHeaders() });
  } catch (e) {
    throw new Error(`${what}请求失败：无法连接后端服务（${errText(e)}）`);
  }
  if (!res.ok) throw new Error(await errorText(res, what));
  return (await res.json()) as T;
}

/** 只取失败的 HTTP 状态码与中文说明，不拼「XX失败」前缀（少数调用方要认状态码）。 */
async function errorInfo(res: Response): Promise<{ status: number; detail: string }> {
  let detail = "";
  try {
    const text = (await res.text()).trim();
    if (text) {
      try {
        const parsed: unknown = JSON.parse(text);
        detail =
          isRecord(parsed) && typeof parsed.error === "string"
            ? parsed.error
            : text.slice(0, 200);
      } catch {
        detail = text.slice(0, 200);
      }
    }
  } catch {
    /* 读响应体失败就只用状态码 */
  }
  if (res.status === 401) {
    detail = "未授权：访问令牌缺失或错误，请用带 ?token= 的完整地址重新打开本页";
  }
  return { status: res.status, detail };
}

/**
 * POST/PUT/DELETE 的通用封装（失败时抛 Error，中文文案与 getJson 一致）。
 * 返回 `T | null`：后端返回空体时给 null，调用方自己兜底。
 * 需要区分状态码的调用方用 `requestRaw`。
 */
async function sendJson<T>(
  url: string,
  body: unknown,
  what: string,
  method = "POST"
): Promise<T | null> {
  const out = await requestRaw<T>(url, {
    method,
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(body ?? {}),
  });
  if (!out.ok) {
    throw new Error(
      out.detail ? `${what}失败（HTTP ${out.status}）：${out.detail}` : `${what}失败（HTTP ${out.status}）`
    );
  }
  return out.data;
}

interface RawResult<T> {
  ok: boolean;
  status: number;
  detail: string;
  data: T | null;
}

/** 底层请求：网络异常当成 status=0，便于调用方区分「连不上」和「业务报错」。 */
async function requestRaw<T>(url: string, init: RequestInit): Promise<RawResult<T>> {
  let res: Response;
  try {
    res = await fetch(url, init);
  } catch (e) {
    return { ok: false, status: 0, detail: `无法连接后端服务（${errText(e)}）`, data: null };
  }
  if (!res.ok) {
    const info = await errorInfo(res);
    return { ok: false, status: info.status, detail: info.detail, data: null };
  }
  const text = await res.text();
  if (text.trim() === "") {
    return { ok: true, status: res.status, detail: "", data: null };
  }
  try {
    return { ok: true, status: res.status, detail: "", data: JSON.parse(text) as T };
  } catch {
    return { ok: true, status: res.status, detail: "", data: null };
  }
}

// ════════════════════════════════════════════════════════════
// 回测/龙头数据（与既有页面保持一致）
// ════════════════════════════════════════════════════════════

export interface Dragon {
  source: "v1" | "v2";
  trade_date: string;
  code: string;
  name: string;
  scan_id: string;
  rank: number | null;
  composite_score: number | null;
  board_count: number | null;
  open_px: number | null;
  close_px: number | null;
  high_px: number | null;
  low_px: number | null;
  pct: number | null;
  turnover_rate: number | null;
  amount: number | null;
  market_cap: number | null;
  concepts: string[];
  report_text: string;
  is_true_dragon: boolean | null;
  buy_date: string | null;
  buy_price: number | null;
  sell_date: string | null;
  sell_price: number | null;
  max_return_5d: number | null;
  max_drawdown_5d: number | null;
  max_return_hold_days: number | null;
  review_status: string | null;
  version: string;
}

export interface Summary {
  source: "v1" | "v2";
  total: number;
  completed: number;
  pending: number;
  avg_return: number | null;
  win_rate: number | null;
  best_stock_code: string | null;
  best_stock_name: string | null;
  best_return: number | null;
}

export interface DragonFilters {
  source?: "v1" | "v2";
  code?: string;
  name?: string;
  date_from?: string;
  date_to?: string;
  score_min?: string;
  score_max?: string;
  return_min?: string;
  return_max?: string;
  drawdown_min?: string;
  drawdown_max?: string;
  version_min?: string;
  version_max?: string;
  status?: string;
  sort_by: string;
  sort_dir: string;
}

const DRAGON_FILTER_KEYS: (keyof DragonFilters)[] = [
  "source",
  "code",
  "name",
  "date_from",
  "date_to",
  "score_min",
  "score_max",
  "return_min",
  "return_max",
  "drawdown_min",
  "drawdown_max",
  "version_min",
  "version_max",
  "status",
  "sort_by",
  "sort_dir",
];

/** 汇总统计：新后端 `/api/review/summary`（包一层 summary），旧后端 `/api/summary`。 */
export async function fetchSummary(source: "v1" | "v2" = "v2"): Promise<Summary> {
  const qs = new URLSearchParams({ source }).toString();
  let firstError: unknown = null;
  try {
    const raw = await getJson<unknown>(`/api/review/summary?${qs}`, "汇总统计");
    const body = isRecord(raw) && isRecord(raw.summary) ? raw.summary : raw;
    if (isRecord(body)) return { ...(body as unknown as Summary), source };
  } catch (e) {
    firstError = e;
  }
  try {
    const raw = await getJson<unknown>(`/api/summary?${qs}`, "汇总统计");
    const body = isRecord(raw) && isRecord(raw.summary) ? raw.summary : raw;
    if (isRecord(body)) return { ...(body as unknown as Summary), source };
  } catch (e) {
    throw firstError ?? e;
  }
  throw new Error("汇总统计失败：响应格式异常");
}

function toNum(v: string | undefined): number | null {
  if (v == null) return null;
  const s = String(v).trim();
  if (s === "") return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

function isBlank(v: string | undefined): boolean {
  return v == null || String(v).trim() === "";
}

function verParts(v: string): number[] {
  return v
    .split(/[.\-+_]/)
    .map((p) => {
      const n = Number(p.replace(/[^0-9].*$/, ""));
      return Number.isFinite(n) ? n : 0;
    });
}

function cmpVersion(a: string, b: string): number {
  const x = verParts(a);
  const y = verParts(b);
  const n = Math.max(x.length, y.length);
  for (let i = 0; i < n; i += 1) {
    const d = (x[i] ?? 0) - (y[i] ?? 0);
    if (d !== 0) return d > 0 ? 1 : -1;
  }
  return 0;
}

/**
 * 客户端筛选（语义对齐 db.query_dragons）。
 * 后端各版本认的参数名不一致（status vs review_status、date_from/date_to 等），
 * 服务端过滤只做能做的部分，这里再补一遍，保证筛选行为与旧版一致。
 */
function filterDragonRows(rows: Dragon[], f: DragonFilters): Dragon[] {
  const code = (f.code ?? "").trim().toLowerCase();
  const name = (f.name ?? "").trim().toLowerCase();
  const status = (f.status ?? "").trim();
  const scoreMin = toNum(f.score_min);
  const scoreMax = toNum(f.score_max);
  const retMin = toNum(f.return_min);
  const retMax = toNum(f.return_max);
  const ddMin = toNum(f.drawdown_min);
  const ddMax = toNum(f.drawdown_max);
  const vMin = isBlank(f.version_min) ? null : (f.version_min ?? "").trim();
  const vMax = isBlank(f.version_max) ? null : (f.version_max ?? "").trim();
  const dateFrom = isBlank(f.date_from) ? null : (f.date_from ?? "").trim();
  const dateTo = isBlank(f.date_to) ? null : (f.date_to ?? "").trim();

  return rows.filter((r) => {
    if (code && !String(r.code ?? "").toLowerCase().includes(code)) return false;
    if (name && !String(r.name ?? "").toLowerCase().includes(name)) return false;
    if (status && r.review_status !== status) return false;
    if (dateFrom && String(r.trade_date ?? "") < dateFrom) return false;
    if (dateTo && String(r.trade_date ?? "") > dateTo) return false;
    if (scoreMin != null && !(r.composite_score != null && r.composite_score >= scoreMin)) return false;
    if (scoreMax != null && !(r.composite_score != null && r.composite_score <= scoreMax)) return false;
    const ret = r.max_return_5d;
    if (retMin != null && (ret ?? -9999) < retMin) return false;
    if (retMax != null && (ret ?? 9999) > retMax) return false;
    const dd = r.max_drawdown_5d;
    if (ddMin != null && (dd ?? -9999) < ddMin) return false;
    if (ddMax != null && (dd ?? 9999) > ddMax) return false;
    const ver = r.version ?? "";
    if (vMin && cmpVersion(ver, vMin) < 0) return false;
    if (vMax && cmpVersion(ver, vMax) > 0) return false;
    return true;
  });
}

/** 龙头查询：兼容 `{data}` / `{dragons}` 两种响应体。 */
export async function fetchDragons(
  filters: DragonFilters
): Promise<{ data: Dragon[]; count: number }> {
  const params = new URLSearchParams();
  for (const k of DRAGON_FILTER_KEYS) {
    const v = filters[k];
    if (v != null && String(v).trim() !== "") params.set(k, String(v).trim());
  }
  // 新后端用 review_status，旧后端用 status —— 都发上，认不出的参数会被忽略
  if (!isBlank(filters.status)) params.set("review_status", (filters.status ?? "").trim());

  const raw = await getJson<unknown>(`/api/dragons?${params.toString()}`, "回测数据");
  let rows: Dragon[] = [];
  if (Array.isArray(raw)) rows = raw as Dragon[];
  else if (isRecord(raw) && Array.isArray(raw.data)) rows = raw.data as Dragon[];
  else if (isRecord(raw) && Array.isArray(raw.dragons)) rows = raw.dragons as Dragon[];

  const data = filterDragonRows(rows, filters);
  return { data, count: data.length };
}

// ════════════════════════════════════════════════════════════
// 健康检查
// ════════════════════════════════════════════════════════════

export interface Health {
  ok: boolean;
  version: string;
  auth_required: boolean;
  /** 服务端据此客户端来源判断是否还需要令牌；回环地址为 false（免令牌）。 */
  token_required?: boolean;
  /** 后端已开鉴权，但当前来源（本机回环）免令牌。 */
  loopback_exempt?: boolean;
  data_dir: string;
  lan_url: string;
  server_time?: string;
}

export function fetchHealth(): Promise<Health> {
  return getJson<Health>("/api/health", "健康检查");
}

// ════════════════════════════════════════════════════════════
// 扫榜作业
// ════════════════════════════════════════════════════════════

export interface ScanParams {
  top: number;
  candidates: number;
  workers: number;
  force: boolean;
  no_cache: boolean;
}

export const DEFAULT_SCAN_PARAMS: ScanParams = {
  top: 25,
  candidates: 5,
  workers: 2,
  force: false,
  no_cache: false,
};

export type JobStatus = "running" | "done" | "error";

export type DimensionKey =
  | "drive"
  | "leadership"
  | "anti_drop"
  | "liquidity"
  | "absorption";

export interface DimensionScore {
  score: number | null;
  weight: number | null;
  details: Record<string, unknown> | null;
}

/** 五维评分结果中的单只个股（orchestrator._score_one 的产物）。 */
export interface RankingRow {
  code: string;
  name: string;
  concepts: string[] | null;
  board_count: number | null;
  primary_sector: string | null;
  primary_sector_name: string | null;
  composite_score: number | null;
  is_true_dragon: boolean | null;
  reject_reason: string | null;
  dimensions: Record<string, DimensionScore | undefined> | null;
}

export interface SectorItem {
  code: string;
  name: string;
  pct: number | null;
}

/** orchestrator.scan() 的完整返回值（关键字段 + 允许未知字段）。 */
export interface ScanResult {
  timestamp?: string;
  source?: string;
  elapsed_s?: number | null;
  params?: Record<string, unknown>;
  sectors?: { up?: SectorItem[]; down?: SectorItem[] } | null;
  ranking?: RankingRow[] | null;
  report_text?: string | null;
  log_count?: number;
  report_path?: string;
  /** H5 扫榜结束后把本轮返回信息落盘到 Save/ 的路径（无则为空） */
  saved_path?: string;
  /** 交易时段拦截 / 无候选等情况不抛异常，而是把原因放进 result.error */
  error?: string | null;
  message?: string | null;
  [key: string]: unknown;
}

export interface Job {
  id: string;
  kind: string;
  status: JobStatus;
  created_at: number | null;
  finished_at: number | null;
  elapsed_s?: number | null;
  params: Record<string, unknown> | null;
  phase: string | null;
  phase_message: string | null;
  error: string | null;
  result: ScanResult | null;
  log_count: number | null;
  logs?: { seq: number; line: string }[];
  log_cursor?: number;
}

/** POST /api/scan → 202 {"job_id": "..."} */
export async function startScan(
  params: ScanParams
): Promise<{ job_id: string; status?: string }> {
  let res: Response;
  try {
    res = await fetch("/api/scan", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(params),
    });
  } catch (e) {
    throw new Error(`启动扫榜失败：无法连接后端服务（${errText(e)}）`);
  }
  if (!res.ok) throw new Error(await errorText(res, "启动扫榜"));
  const raw = (await res.json()) as unknown;
  const jobId = isRecord(raw) && typeof raw.job_id === "string" ? raw.job_id : "";
  if (!jobId) throw new Error("启动扫榜失败：后端未返回 job_id");
  return {
    job_id: jobId,
    status: isRecord(raw) && typeof raw.status === "string" ? raw.status : undefined,
  };
}

function asJobs(raw: unknown): Job[] {
  const rows: unknown[] = Array.isArray(raw)
    ? raw
    : isRecord(raw) && Array.isArray(raw.jobs)
      ? raw.jobs
      : [];
  return rows.filter((r): r is Job => isRecord(r) && typeof r.id === "string");
}

export async function fetchJobs(): Promise<Job[]> {
  return asJobs(await getJson<unknown>("/api/jobs", "任务列表"));
}

export async function fetchJob(jobId: string): Promise<Job> {
  const raw = await getJson<unknown>(`/api/jobs/${encodeURIComponent(jobId)}`, "任务详情");
  if (isRecord(raw) && typeof raw.id === "string") return raw as unknown as Job;
  throw new Error("任务详情失败：响应格式异常");
}

// ════════════════════════════════════════════════════════════
// 通用解析助手（后端字段可能为 null，这里统一收敛成 number|null）
// ════════════════════════════════════════════════════════════

function num(v: unknown): number | null {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  if (typeof v === "string") {
    const s = v.trim().replace(/%$/, "");
    if (s === "") return null;
    const n = Number(s);
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

function str(v: unknown, fallback = ""): string {
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return fallback;
}

function intOrNull(v: unknown): number | null {
  const n = num(v);
  return n == null ? null : Math.round(n);
}

function rowsOf(raw: unknown, key: string): Record<string, unknown>[] {
  if (!isRecord(raw)) return [];
  const arr = raw[key];
  if (!Array.isArray(arr)) return [];
  return arr.filter(isRecord);
}

// ════════════════════════════════════════════════════════════
// 数据查询
// ════════════════════════════════════════════════════════════

export interface SectorRow {
  code: string;
  name: string;
  pct: number | null;
}

export interface ComponentRow {
  code: string;
  name: string;
  pct: number | null;
  price: number | null;
}

export interface KBarRow {
  time: number;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  volume: number | null;
  pct: number | null;
  turnover: number | null;
  amount: number | null;
}

export interface QuoteRow {
  code: string;
  name: string;
  price: number | null;
  prev_close: number | null;
  open_px: number | null;
  high: number | null;
  low: number | null;
  pct: number | null;
  turnover_rate: number | null;
  volume: number | null;
  amount: number | null;
  market_cap: number | null;
  volume_ratio: number | null;
  pe: number | null;
  limit_up: number | null;
  limit_down: number | null;
  avg_price: number | null;
  bid1_price: number | null;
  bid1_volume: number | null;
  ask1_volume: number | null;
}

function toSector(r: Record<string, unknown>): SectorRow {
  return { code: str(r.code), name: str(r.name), pct: num(r.pct) };
}

function toComponent(r: Record<string, unknown>): ComponentRow {
  return { code: str(r.code), name: str(r.name), pct: num(r.pct), price: num(r.price) };
}

function toBar(r: Record<string, unknown>): KBarRow {
  return {
    time: intOrNull(r.time) ?? 0,
    open: num(r.open),
    high: num(r.high),
    low: num(r.low),
    close: num(r.close),
    volume: num(r.volume),
    pct: num(r.pct),
    turnover: num(r.turnover),
    amount: num(r.amount),
  };
}

function toQuote(r: Record<string, unknown>): QuoteRow {
  return {
    code: str(r.code),
    name: str(r.name),
    price: num(r.price),
    prev_close: num(r.prev_close),
    open_px: num(r.open_px),
    high: num(r.high),
    low: num(r.low),
    pct: num(r.pct),
    turnover_rate: num(r.turnover_rate),
    volume: num(r.volume),
    amount: num(r.amount),
    market_cap: num(r.market_cap),
    volume_ratio: num(r.volume_ratio),
    pe: num(r.pe),
    limit_up: num(r.limit_up),
    limit_down: num(r.limit_down),
    avg_price: num(r.avg_price),
    bid1_price: num(r.bid1_price),
    bid1_volume: num(r.bid1_volume),
    ask1_volume: num(r.ask1_volume),
  };
}

/**
 * 板块涨跌幅榜。
 *
 * 契约里是 `asc=0|1`，但后端 `web_ui/api.py:api_sectors` 实际读的是
 * `order=asc|desc`（`asc` 参数被忽略，永远返回涨幅榜）。两个都发，
 * 后端认哪个都行 —— 这是需要后端对齐的接口文档差异。
 */
export async function fetchSectors(asc: boolean, limit = 50): Promise<SectorRow[]> {
  const params = new URLSearchParams({
    asc: asc ? "1" : "0",
    order: asc ? "asc" : "desc",
    limit: String(limit),
  });
  const raw = await getJson<unknown>(`/api/sectors?${params.toString()}`, "板块排行");
  return rowsOf(raw, "sectors").map(toSector);
}

export interface SectorComponents {
  sector: string;
  components: ComponentRow[];
}

export async function fetchSectorComponents(
  code: string,
  all = true
): Promise<SectorComponents> {
  const params = new URLSearchParams({ all: all ? "1" : "0" });
  const raw = await getJson<unknown>(
    `/api/sectors/${encodeURIComponent(code)}/components?${params.toString()}`,
    "板块成分股"
  );
  return {
    sector: isRecord(raw) ? str(raw.sector, code) : code,
    components: rowsOf(raw, "components").map(toComponent),
  };
}

export interface KlineData {
  code: string;
  source: string;
  bars: KBarRow[];
}

export async function fetchKline(
  code: string,
  days = 20,
  source = "xueqiu"
): Promise<KlineData> {
  const params = new URLSearchParams({ days: String(days), source });
  const raw = await getJson<unknown>(
    `/api/kline/${encodeURIComponent(code)}?${params.toString()}`,
    "日K线"
  );
  return {
    code: isRecord(raw) ? str(raw.code, code) : code,
    source: isRecord(raw) ? str(raw.source, source) : source,
    bars: rowsOf(raw, "bars").map(toBar),
  };
}

export async function fetchMinute(code: string, source = "xueqiu"): Promise<KlineData> {
  const params = new URLSearchParams({ source });
  const raw = await getJson<unknown>(
    `/api/minute/${encodeURIComponent(code)}?${params.toString()}`,
    "分时数据"
  );
  return {
    code: isRecord(raw) ? str(raw.code, code) : code,
    source: isRecord(raw) ? str(raw.source, source) : source,
    bars: rowsOf(raw, "bars").map(toBar),
  };
}

export async function fetchQuote(code: string, source = "tencent"): Promise<QuoteRow | null> {
  const params = new URLSearchParams({ source });
  const raw = await getJson<unknown>(
    `/api/quote/${encodeURIComponent(code)}?${params.toString()}`,
    "个股行情"
  );
  if (!isRecord(raw) || !isRecord(raw.quote)) return null;
  return toQuote(raw.quote);
}

export async function fetchQuotes(codes: string[], source = "tencent"): Promise<QuoteRow[]> {
  const params = new URLSearchParams({ codes: codes.join(","), source });
  const raw = await getJson<unknown>(`/api/quotes?${params.toString()}`, "批量行情");
  return rowsOf(raw, "quotes").map(toQuote);
}

// ════════════════════════════════════════════════════════════
// 盘中监测
// ════════════════════════════════════════════════════════════

/** 监测阈值：与 `dragon_quant/monitor.py` 的 MonitorConfig 字段同名同义。 */
export interface MonitorConfig {
  trade_date?: string;
  interval_seconds: number;
  auction_interval_seconds: number;
  market_temp_min: number;
  market_temp_max: number;
  sector_min_pct: number;
  max_buy_pct: number;
  min_volume_ratio: number;
  auction_min_pct: number;
  auction_max_pct: number;
  rearm_seconds: number;
  [key: string]: unknown;
}

export type MonitorPhase = "auction" | "freeze" | "continuous" | "lunch" | "closed";

export interface MonitorMarket {
  temperature: number | null;
  status: string;
  average_pct: number | null;
  index_pcts: Record<string, number>;
  error: string;
}

export interface MonitorRow {
  time: string;
  code: string;
  name: string;
  price: number | null;
  pct: number | null;
  market: string;
  sector: string;
  sector_strength: number | null;
  status: string;
}

export interface MonitorTickSignal {
  trade_date: string;
  code: string;
  name: string;
  signal_type: string;
  action: string;
  price: number | null;
  pct: number | null;
  market_temperature: number | null;
  market_status: string;
  sector_name: string;
  sector_pct: number | null;
  reason: string;
  created_at: string;
}

/**
 * 盘中单笔持仓的止盈止损判定（`tick.holdings[i]`）。
 * 字段对齐 `dragon_quant/holdings.py:HoldingEval`。
 */
export interface MonitorHoldingEval {
  id: string;
  code: string;
  name: string;
  qty: number;
  cost: number;
  price: number;
  /** 当前浮动盈亏 % */
  pct: number;
  /** 当前浮动盈亏金额（元） */
  pnl_amount: number;
  tp_price: number;
  sl_price: number;
  /** 止盈 / 止损 / 保本 / 持有 / 待行情 */
  action: string;
  /** false = 触价但 T+1 今天卖不了（明日开盘可执行） */
  executable: boolean;
  reasons: string[];
  hold_days: number;
  peak_pct: number;
}

/** 持仓汇总（`tick.holdings_summary`）；无持仓时各项为 0，不是异常。 */
export interface MonitorHoldingsSummary {
  count: number;
  market_value: number;
  cost_amount: number;
  pnl_amount: number;
  pnl_pct: number;
  /** 触发提醒（止盈/止损/保本）的条数 */
  alerts: number;
}

export interface MonitorTick {
  ts: number | null;
  phase: MonitorPhase | string | null;
  phase_label: string;
  next_poll_seconds: number | null;
  market: MonitorMarket;
  rows: MonitorRow[];
  signals: MonitorTickSignal[];
  errors: string[];
  /** 竞价阶段（9:15–9:25）对上一次扫榜真龙的开盘买入决策；其余时段为空数组 */
  auction: AuctionDecision[];
  /** 我的持仓的盘中判定（每个 tick 都有） */
  holdings: MonitorHoldingEval[];
  /** 持仓汇总；后端未下发该字段时为 null（如监测没跑过） */
  holdings_summary: MonitorHoldingsSummary | null;
}

export interface MonitorStatus {
  running: boolean;
  trade_date: string;
  config: MonitorConfig;
  started_at: number | null;
  elapsed_s: number | null;
  ticks: number;
  errors: string[];
  signal_count: number;
  signals: MonitorTickSignal[];
  tick: MonitorTick | null;
  generation?: number;
}

function toMonitorRow(r: Record<string, unknown>): MonitorRow {
  return {
    time: str(r.time),
    code: str(r.code),
    name: str(r.name),
    price: num(r.price),
    pct: num(r.pct),
    market: str(r.market),
    sector: str(r.sector),
    sector_strength: num(r.sector_strength),
    status: str(r.status),
  };
}

function toMonitorSignal(r: Record<string, unknown>): MonitorTickSignal {
  return {
    trade_date: str(r.trade_date),
    code: str(r.code),
    name: str(r.name),
    signal_type: str(r.signal_type),
    action: str(r.action),
    price: num(r.price),
    pct: num(r.pct),
    market_temperature: num(r.market_temperature),
    market_status: str(r.market_status),
    sector_name: str(r.sector_name),
    sector_pct: num(r.sector_pct),
    reason: str(r.reason),
    created_at: str(r.created_at),
  };
}

function strList(v: unknown): string[] {
  return Array.isArray(v) ? v.map((x) => str(x)).filter((x) => x !== "") : [];
}

function toMonitorHoldingEval(r: Record<string, unknown>): MonitorHoldingEval {
  return {
    id: str(r.id),
    code: str(r.code),
    name: str(r.name),
    qty: intOrNull(r.qty) ?? 0,
    cost: num(r.cost) ?? 0,
    price: num(r.price) ?? 0,
    pct: num(r.pct) ?? 0,
    pnl_amount: num(r.pnl_amount) ?? 0,
    tp_price: num(r.tp_price) ?? 0,
    sl_price: num(r.sl_price) ?? 0,
    action: str(r.action),
    executable: r.executable === true,
    reasons: strList(r.reasons),
    hold_days: intOrNull(r.hold_days) ?? 0,
    peak_pct: num(r.peak_pct) ?? 0,
  };
}

/**
 * 后端没下发 holdings_summary（如监测没跑过）时返回 null，由页面决定兜底展示。
 * 注意：非交易时段 `poll_once` 会提前 return，此时 `holdings_summary` 是**空对象**
 * （`jobs.py:_tick_to_dict` 里 `or {}`），不能当成「0 持仓」的实时汇总 —— 所以这里
 * 要求字段真的存在才算有汇总。
 */
function toHoldingsSummary(v: unknown): MonitorHoldingsSummary | null {
  if (!isRecord(v) || !("count" in v) || !("market_value" in v)) return null;
  return {
    count: intOrNull(v.count) ?? 0,
    market_value: num(v.market_value) ?? 0,
    cost_amount: num(v.cost_amount) ?? 0,
    pnl_amount: num(v.pnl_amount) ?? 0,
    pnl_pct: num(v.pnl_pct) ?? 0,
    alerts: intOrNull(v.alerts) ?? 0,
  };
}

export function toMonitorStatus(raw: unknown): MonitorStatus {
  const o = isRecord(raw) ? raw : {};
  const market = isRecord(o.tick) && isRecord(o.tick.market) ? o.tick.market : {};
  const indexPcts: Record<string, number> = {};
  if (isRecord(market.index_pcts)) {
    for (const [k, v] of Object.entries(market.index_pcts)) {
      const n = num(v);
      if (n != null) indexPcts[k] = n;
    }
  }
  const tickRaw = isRecord(o.tick) ? o.tick : null;
  return {
    running: o.running === true,
    trade_date: str(o.trade_date),
    config: (isRecord(o.config) ? o.config : {}) as MonitorConfig,
    started_at: num(o.started_at),
    elapsed_s: num(o.elapsed_s),
    ticks: intOrNull(o.ticks) ?? 0,
    errors: Array.isArray(o.errors) ? o.errors.map((x) => str(x)) : [],
    signal_count: intOrNull(o.signal_count) ?? 0,
    signals: rowsOf(raw, "signals").map(toMonitorSignal),
    tick: tickRaw
      ? {
          ts: num(tickRaw.ts),
          phase: typeof tickRaw.phase === "string" ? tickRaw.phase : null,
          phase_label: str(tickRaw.phase_label),
          next_poll_seconds: num(tickRaw.next_poll_seconds),
          market: {
            temperature: num(market.temperature),
            status: str(market.status),
            average_pct: num(market.average_pct),
            index_pcts: indexPcts,
            error: str(market.error),
          },
          rows: rowsOf(tickRaw, "rows").map(toMonitorRow),
          signals: rowsOf(tickRaw, "signals").map(toMonitorSignal),
          errors: Array.isArray(tickRaw.errors) ? tickRaw.errors.map((x) => str(x)) : [],
          auction: rowsOf(tickRaw, "auction").map(toAuctionDecision),
          holdings: rowsOf(tickRaw, "holdings").map(toMonitorHoldingEval),
          holdings_summary: toHoldingsSummary(tickRaw.holdings_summary),
        }
      : null,
    generation: intOrNull(o.generation) ?? undefined,
  };
}

export async function fetchMonitorConfig(): Promise<MonitorConfig> {
  const raw = await getJson<unknown>("/api/monitor/config", "监测默认配置");
  const defaults = isRecord(raw) && isRecord(raw.defaults) ? raw.defaults : {};
  return defaults as MonitorConfig;
}

export async function fetchMonitorStatus(): Promise<MonitorStatus> {
  return toMonitorStatus(await getJson<unknown>("/api/monitor/status", "监测状态"));
}

export async function startMonitor(body: Record<string, unknown>): Promise<MonitorStatus> {
  return toMonitorStatus(await sendJson<unknown>("/api/monitor/start", body, "启动监测"));
}

export async function stopMonitor(): Promise<MonitorStatus> {
  return toMonitorStatus(await sendJson<unknown>("/api/monitor/stop", {}, "停止监测"));
}

export interface MonitorSignalRow {
  created_at: string;
  code: string;
  name: string;
  action: string;
  price: string;
  pct: string;
  reason: string;
}

export interface MonitorSignalFile {
  date: string;
  path: string;
  signals: MonitorSignalRow[];
}

/**
 * 当日买入信号落盘文件。
 *
 * 注意：后端返回的 `price` / `pct` 是**字符串**（从 `Save/buy_signals_*.txt`
 * 按 tab 切分出来的原文），这里保持字符串，页面直接展示。
 */
export async function fetchMonitorSignals(date?: string): Promise<MonitorSignalFile> {
  const params = new URLSearchParams();
  if (date && date.trim()) params.set("date", date.trim());
  const qs = params.toString();
  const raw = await getJson<unknown>(
    `/api/monitor/signals${qs ? `?${qs}` : ""}`,
    "盘中信号"
  );
  const o = isRecord(raw) ? raw : {};
  return {
    date: str(o.date),
    path: str(o.path),
    signals: rowsOf(raw, "signals").map((r) => ({
      created_at: str(r.created_at),
      code: str(r.code),
      name: str(r.name),
      action: str(r.action),
      price: str(r.price),
      pct: str(r.pct),
      reason: str(r.reason),
    })),
  };
}

/** 盘中监测是长驻 SSE（没有 done 事件），令牌只能走查询串。 */
export function monitorStreamUrl(): string {
  const token = getToken();
  return token ? `/api/monitor/stream?token=${encodeURIComponent(token)}` : "/api/monitor/stream";
}

// ════════════════════════════════════════════════════════════
// 竞价买入决策（GET /api/auction）
// ════════════════════════════════════════════════════════════

/** 竞价结论：buy 可买 / watch 观察 / avoid 不参与。 */
export type AuctionVerdict = "buy" | "watch" | "avoid";

/**
 * 一只昨日入选票的竞价买入决策。
 * 字段对齐 `dragon_quant/monitor.py:AuctionDecision`；实时值同时挂在
 * `tick.auction`（仅 9:15–9:25 非空），与这个接口同构。
 */
export interface AuctionDecision {
  code: string;
  name: string;
  verdict: AuctionVerdict | string;
  /** 中文结论：可买 / 观察 / 不参与 */
  label: string;
  /** 竞价涨幅 % */
  open_pct: number;
  /** 竞价参考价 */
  price: number;
  prev_close: number;
  limit_up: number;
  /** 买入区间下沿；0/0 表示不给区间 */
  buy_low: number;
  buy_high: number;
  /** 0-100 置信度 */
  confidence: number;
  /** 建议股数（100 的整数倍，按总资金/单票上限折算） */
  suggest_qty: number;
  /** 该股可用资金 */
  budget: number;
  /** 支持理由 */
  reasons: string[];
  /** 否决/降级理由（avoid 时是硬否决，watch 时是降级原因） */
  blocks: string[];
}

export interface AuctionPayload {
  /** 决策针对的交易日（ISO YYYY-MM-DD） */
  date: string;
  /** auction / freeze / continuous / lunch / closed */
  phase: MonitorPhase | string;
  settings: HoldingsSettings;
  count: number;
  decisions: AuctionDecision[];
  /** 追高风险提示（后端下发，页面必须显著展示） */
  disclaimer: string;
  /** count=0 时后端给的原因，如「2026-09-17 没有已入库的真龙，先扫榜」 */
  note: string;
}

function toAuctionDecision(r: Record<string, unknown>): AuctionDecision {
  return {
    code: str(r.code),
    name: str(r.name),
    verdict: str(r.verdict),
    label: str(r.label),
    open_pct: num(r.open_pct) ?? 0,
    price: num(r.price) ?? 0,
    prev_close: num(r.prev_close) ?? 0,
    limit_up: num(r.limit_up) ?? 0,
    buy_low: num(r.buy_low) ?? 0,
    buy_high: num(r.buy_high) ?? 0,
    confidence: num(r.confidence) ?? 0,
    suggest_qty: intOrNull(r.suggest_qty) ?? 0,
    budget: num(r.budget) ?? 0,
    reasons: strList(r.reasons),
    blocks: strList(r.blocks),
  };
}

/**
 * 竞价买入决策。
 *
 * `date` 传 YYYYMMDD（后端 `_ymd` 也接受 YYYY-MM-DD）；**不传则取最近一次
 * 扫榜入库的交易日** —— 跨零点后「今天」还没有真龙，传今天会查空，所以默认留空。
 */
export async function fetchAuction(date?: string): Promise<AuctionPayload> {
  const d = (date ?? "").trim().replace(/-/g, "");
  const qs = d ? `?date=${encodeURIComponent(d)}` : "";
  const raw = await getJson<unknown>(`/api/auction${qs}`, "竞价买入决策");
  const o = isRecord(raw) ? raw : {};
  return {
    date: str(o.date),
    phase: str(o.phase, "closed"),
    settings: toHoldingsSettings(o.settings),
    count: intOrNull(o.count) ?? 0,
    decisions: rowsOf(raw, "decisions").map(toAuctionDecision),
    disclaimer: str(o.disclaimer),
    note: str(o.note),
  };
}

// ════════════════════════════════════════════════════════════
// 我的持仓（GET/POST/PATCH/DELETE /api/holdings*）
// ════════════════════════════════════════════════════════════

/** 总资金与单票上限（% of 总资金）：决定竞价决策里的建议股数。 */
export interface HoldingsSettings {
  capital: number;
  max_pos_pct: number;
}

/** 与后端默认值一致（`dragon_quant/holdings.py` 的 DEFAULT_CAPITAL/MAX_POS_PCT）。 */
export const DEFAULT_HOLDINGS_SETTINGS: HoldingsSettings = {
  capital: 300000,
  max_pos_pct: 20,
};

/** 默认止盈/止损百分比（后端 DEFAULT_TP_PCT / DEFAULT_SL_PCT）。 */
export const DEFAULT_TP_PCT = 8;
export const DEFAULT_SL_PCT = 4;

function toHoldingsSettings(v: unknown): HoldingsSettings {
  const o = isRecord(v) ? v : {};
  return {
    capital: num(o.capital) ?? DEFAULT_HOLDINGS_SETTINGS.capital,
    max_pos_pct: num(o.max_pos_pct) ?? DEFAULT_HOLDINGS_SETTINGS.max_pos_pct,
  };
}

/**
 * 一笔持仓。前 13 个字段是后端 `Holding` dataclass 的持久化字段，
 * 后 4 个是计算属性（`api.py:_holding_view` 补进响应里）。
 */
export interface Holding {
  id: string;
  code: string;
  name: string;
  /** 股数（100 的整数倍，A 股一手） */
  qty: number;
  cost: number;
  /** 买入日 ISO YYYY-MM-DD（T+1 判定依据） */
  buy_date: string;
  /** 绝对止盈价；0 = 改用 take_profit_pct */
  take_profit: number;
  /** 绝对止损价；0 = 改用 stop_loss_pct */
  stop_loss: number;
  take_profit_pct: number;
  stop_loss_pct: number;
  note: string;
  created_at: number | null;
  /** 持有期间见过的最大浮盈 %（保本判定用） */
  peak_pct: number;
  /** 换算后的止盈价（绝对价优先，否则按百分比算） */
  tp_price: number;
  /** 换算后的止损价 */
  sl_price: number;
  cost_amount: number;
  /** false = 今天买的，T+1 今天不能卖（触价也只能明日执行） */
  sellable_today: boolean;
}

export interface HoldingsPayload {
  count: number;
  holdings: Holding[];
  settings: HoldingsSettings;
  /** 全部持仓的成本合计 */
  cost_amount: number;
  /** 后端持仓文件路径（<DQ_DATA_DIR>/holdings.json） */
  path: string;
}

function toHolding(r: Record<string, unknown>): Holding {
  return {
    id: str(r.id),
    code: str(r.code),
    name: str(r.name),
    qty: intOrNull(r.qty) ?? 0,
    cost: num(r.cost) ?? 0,
    buy_date: str(r.buy_date),
    take_profit: num(r.take_profit) ?? 0,
    stop_loss: num(r.stop_loss) ?? 0,
    take_profit_pct: num(r.take_profit_pct) ?? DEFAULT_TP_PCT,
    stop_loss_pct: num(r.stop_loss_pct) ?? DEFAULT_SL_PCT,
    note: str(r.note),
    created_at: num(r.created_at),
    peak_pct: num(r.peak_pct) ?? 0,
    tp_price: num(r.tp_price) ?? 0,
    sl_price: num(r.sl_price) ?? 0,
    cost_amount: num(r.cost_amount) ?? 0,
    // 后端给的是布尔；字段缺失时按「不可卖」保守处理，不给出能卖的假信号
    sellable_today: r.sellable_today === true,
  };
}

export async function fetchHoldings(): Promise<HoldingsPayload> {
  const raw = await getJson<unknown>("/api/holdings", "我的持仓");
  const o = isRecord(raw) ? raw : {};
  return {
    count: intOrNull(o.count) ?? 0,
    holdings: rowsOf(raw, "holdings").map(toHolding),
    settings: toHoldingsSettings(o.settings),
    cost_amount: num(o.cost_amount) ?? 0,
    path: str(o.path),
  };
}

export interface HoldingInput {
  code: string;
  name?: string;
  qty: number;
  cost: number;
  /** ISO YYYY-MM-DD；留空后端按今天算 */
  buy_date?: string;
  take_profit?: number;
  stop_loss?: number;
  take_profit_pct?: number;
  stop_loss_pct?: number;
  note?: string;
}

/** 编辑时可改的字段（代码不可改 —— 后端 PATCH 也不认 code）。 */
export type HoldingPatch = Partial<Omit<HoldingInput, "code">>;

function holdingOf(raw: unknown): Holding {
  const o = isRecord(raw) && isRecord(raw.holding) ? raw.holding : null;
  if (!o) throw new Error("持仓操作失败：后端响应缺少 holding 字段");
  return toHolding(o);
}

/** 新增持仓（201）。股数非 100 整数倍 / 成本≤0 时后端返回 400 中文原因。 */
export async function addHolding(input: HoldingInput): Promise<Holding> {
  return holdingOf(await sendJson<unknown>("/api/holdings", input, "新增持仓"));
}

/** 局部更新；只发想改的字段（后端会忽略空串与 null，所以「清空」要显式发 0）。 */
export async function updateHolding(id: string, patch: HoldingPatch): Promise<Holding> {
  return holdingOf(
    await sendJson<unknown>(
      `/api/holdings/${encodeURIComponent(id)}`,
      patch,
      "修改持仓",
      "PATCH"
    )
  );
}

/** 删除单笔持仓（不存在时后端 404）。 */
export async function deleteHolding(id: string): Promise<void> {
  const out = await requestRaw<unknown>(`/api/holdings/${encodeURIComponent(id)}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
  if (!out.ok) {
    const head = `删除持仓失败（HTTP ${out.status}）`;
    throw new Error(out.detail ? `${head}：${out.detail}` : head);
  }
}

/** 清空全部持仓（破坏性，必须由用户显式确认后才调用）。返回清掉的条数。 */
export async function clearHoldings(): Promise<number> {
  const raw = await sendJson<unknown>("/api/holdings/clear", { confirm: true }, "清空持仓");
  return isRecord(raw) ? (intOrNull(raw.removed) ?? 0) : 0;
}

/** 保存总资金 / 单票上限（后端只接受 >0 的值，非正数会被静默忽略）。 */
export async function saveHoldingsSettings(
  capital: number,
  maxPosPct: number
): Promise<HoldingsSettings> {
  const raw = await sendJson<unknown>(
    "/api/holdings/settings",
    { capital, max_pos_pct: maxPosPct },
    "保存资金设置"
  );
  const o = isRecord(raw) && isRecord(raw.settings) ? raw.settings : null;
  if (!o) throw new Error("保存资金设置失败：后端响应缺少 settings 字段");
  return toHoldingsSettings(o);
}

// ════════════════════════════════════════════════════════════
// 量价分析
// ════════════════════════════════════════════════════════════

export interface VpaFactor {
  name: string;
  title: string;
  signal: string;
  score: number | null;
  note: string;
  evidence: string[];
  details: Record<string, unknown>;
}

export interface VpaReport {
  code: string;
  source: string;
  health_score: number | null;
  signal: string;
  summary: string;
  fallback: boolean;
  factors: VpaFactor[];
  report_text: string;
}

/** 量价分析：单只可能跑 10~60s，调用方需要自己给 loading 态。 */
export async function fetchVpa(
  code: string,
  source = "xueqiu",
  days = 60
): Promise<VpaReport> {
  const params = new URLSearchParams({ source, days: String(days) });
  const raw = await getJson<unknown>(
    `/api/vpa/${encodeURIComponent(code)}?${params.toString()}`,
    "量价分析"
  );
  const o = isRecord(raw) ? raw : {};
  return {
    code: str(o.code, code),
    source: str(o.source, source),
    health_score: num(o.health_score),
    signal: str(o.signal),
    summary: str(o.summary),
    fallback: o.fallback === true,
    factors: rowsOf(raw, "factors").map((f) => ({
      name: str(f.name),
      title: str(f.title),
      signal: str(f.signal),
      score: num(f.score),
      note: str(f.note),
      evidence: Array.isArray(f.evidence) ? f.evidence.map((x) => str(x)) : [],
      details: isRecord(f.details) ? f.details : {},
    })),
    report_text: str(o.report_text),
  };
}

// ════════════════════════════════════════════════════════════
// 日志
// ════════════════════════════════════════════════════════════

export interface LogEntry {
  id?: number;
  scan_id?: string;
  timestamp?: number;
  ts?: string;
  category?: string;
  level?: string;
  code?: string;
  message?: string;
  /** 后端列顺序可能调整，未识别的字段原样保留 */
  [key: string]: unknown;
}

export interface LogSummary {
  scan_id?: string;
  total_entries?: number;
  phases?: Record<string, string>;
  api_stats?: Record<string, unknown>;
  error_count?: number;
  scorer_count?: number;
  error?: string;
}

export interface LogFolder {
  scan_id: string;
  /** 该批次的日志条数（对齐 db.list_scan_log_folders） */
  entries?: number;
  /** 该批次最早/最晚一条日志的时间戳（epoch 秒） */
  first_ts?: number | null;
  last_ts?: number | null;
  [key: string]: unknown;
}

export async function fetchLogsTail(lines = 50, source = "v2"): Promise<LogEntry[]> {
  const params = new URLSearchParams({ lines: String(lines), source });
  const raw = await getJson<unknown>(`/api/logs/tail?${params.toString()}`, "日志尾部");
  return rowsOf(raw, "logs") as LogEntry[];
}

export interface LogQuery {
  date?: string;
  category?: string;
  level?: string;
  code?: string;
  tail?: number;
  source?: string;
}

export async function fetchLogsQuery(q: LogQuery): Promise<LogEntry[]> {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) {
    if (v != null && String(v).trim() !== "") params.set(k, String(v).trim());
  }
  const raw = await getJson<unknown>(`/api/logs/query?${params.toString()}`, "日志查询");
  return rowsOf(raw, "logs") as LogEntry[];
}

export async function fetchLogsSummary(date?: string, source = "v2"): Promise<LogSummary> {
  const params = new URLSearchParams({ source });
  if (date && date.trim()) params.set("date", date.trim());
  const raw = await getJson<unknown>(`/api/logs/summary?${params.toString()}`, "日志摘要");
  return (isRecord(raw) && isRecord(raw.summary) ? raw.summary : {}) as LogSummary;
}

export async function fetchLogsList(source = "v2"): Promise<LogFolder[]> {
  const params = new URLSearchParams({ source });
  const raw = await getJson<unknown>(`/api/logs/list?${params.toString()}`, "日志列表");
  return rowsOf(raw, "folders").map((f) => ({ ...f, scan_id: str(f.scan_id) }));
}

export interface LogClearResult {
  cleared: number;
  kept: number;
  files_removed: string[];
}

/** 清理 N 天前的日志（破坏性，调用方必须先让用户确认）。 */
export async function clearLogs(days: number, source = "v2"): Promise<LogClearResult> {
  const raw = await sendJson<unknown>(
    "/api/logs/clear",
    { days, source },
    "清理日志"
  );
  const r = isRecord(raw) && isRecord(raw.result) ? raw.result : {};
  return {
    cleared: intOrNull(r.cleared) ?? 0,
    kept: intOrNull(r.kept) ?? -1,
    files_removed: Array.isArray(r.files_removed) ? r.files_removed.map((x) => str(x)) : [],
  };
}

// ════════════════════════════════════════════════════════════
// 存储
// ════════════════════════════════════════════════════════════

export interface StorageDirInfo {
  path: string;
  exists: boolean;
  files: number;
  bytes: number;
  size: string;
}

export interface StorageStatus {
  data_dir: string;
  cookies: StorageDirInfo;
  cache: StorageDirInfo;
  logs: StorageDirInfo;
  results: StorageDirInfo;
  shared: StorageDirInfo;
}

export interface StorageSize {
  /** 人类可读总量，如 "3.0K"（后端字段名就是 total） */
  total: string;
  /** 字节总量，后端字段名是 total_bytes */
  total_bytes: number;
  by_dir: Record<string, number>;
}

function toDirInfo(v: unknown): StorageDirInfo {
  const o = isRecord(v) ? v : {};
  return {
    path: str(o.path),
    exists: o.exists === true,
    files: intOrNull(o.files) ?? 0,
    bytes: intOrNull(o.bytes) ?? 0,
    size: str(o.size, "—"),
  };
}

export async function fetchStorageStatus(): Promise<StorageStatus> {
  const raw = await getJson<unknown>("/api/storage/status", "存储状态");
  const s = isRecord(raw) && isRecord(raw.status) ? raw.status : {};
  return {
    data_dir: str(s.data_dir),
    cookies: toDirInfo(s.cookies),
    cache: toDirInfo(s.cache),
    logs: toDirInfo(s.logs),
    results: toDirInfo(s.results),
    shared: toDirInfo(s.shared),
  };
}

export async function fetchStorageSize(): Promise<StorageSize> {
  const raw = await getJson<unknown>("/api/storage/size", "磁盘占用");
  const s = isRecord(raw) && isRecord(raw.size) ? raw.size : {};
  const byDir: Record<string, number> = {};
  if (isRecord(s.by_dir)) {
    for (const [k, v] of Object.entries(s.by_dir)) {
      byDir[k] = intOrNull(v) ?? 0;
    }
  }
  return {
    total: str(s.total, "—"),
    total_bytes: intOrNull(s.total_bytes) ?? 0,
    by_dir: byDir,
  };
}

export type StorageClearTarget = "all" | "cache" | "results" | "logs";

export interface StorageClearResult {
  cache?: Record<string, unknown>;
  results?: Record<string, unknown>;
  logs?: Record<string, unknown>;
  [key: string]: unknown;
}

/** 清理存储（破坏性，调用方必须先让用户输入确认词）。 */
export async function clearStorage(
  target: StorageClearTarget,
  days?: number
): Promise<StorageClearResult> {
  const body: Record<string, unknown> = { target };
  if (days != null) body.days = days;
  const raw = await sendJson<unknown>("/api/storage/clear", body, "清理存储");
  return (isRecord(raw) && isRecord(raw.cleared) ? raw.cleared : {}) as StorageClearResult;
}

// ════════════════════════════════════════════════════════════
// 黑名单
// ════════════════════════════════════════════════════════════

function namesOf(raw: unknown): string[] {
  if (!isRecord(raw) || !Array.isArray(raw.names)) return [];
  return raw.names.map((x) => str(x)).filter((x) => x !== "");
}

export async function fetchBlacklist(): Promise<string[]> {
  return namesOf(await getJson<unknown>("/api/blacklist", "黑名单"));
}

export async function addBlacklist(name: string): Promise<string[]> {
  return namesOf(await sendJson<unknown>("/api/blacklist", { name }, "添加黑名单"));
}

/** 删除黑名单项：板块名可含中文，必须 encodeURIComponent 后再拼路径。 */
export async function removeBlacklist(name: string): Promise<string[]> {
  const out = await requestRaw<unknown>(
    `/api/blacklist/${encodeURIComponent(name)}`,
    { method: "DELETE", headers: authHeaders() }
  );
  if (!out.ok) {
    throw new Error(
      out.detail ? `删除黑名单失败（HTTP ${out.status}）：${out.detail}` : `删除黑名单失败（HTTP ${out.status}）`
    );
  }
  return namesOf(out.data);
}

// ════════════════════════════════════════════════════════════
// Cookie
// ════════════════════════════════════════════════════════════

export interface CookieState {
  ok: boolean;
  length: number;
}

export interface CookieStatus {
  eastmoney: CookieState;
  eastmoney_his: CookieState;
  xueqiu: CookieState;
}

/** 前端展示用的三源顺序与中文名（键名对齐后端 cookie_status()）。 */
export const COOKIE_SOURCES: { key: keyof CookieStatus; label: string; cli: CookieSourceKey }[] = [
  { key: "xueqiu", label: "雪球（扫榜个股日K/分时，硬依赖）", cli: "xq" },
  { key: "eastmoney", label: "东财 push2（行情/板块，备用链路）", cli: "em" },
  { key: "eastmoney_his", label: "东财 push2his（K 线，备用链路）", cli: "em_his" },
];

export type CookieSourceKey = "xq" | "em" | "em_his";

function toCookieStatus(v: unknown): CookieStatus {
  const o = isRecord(v) ? v : {};
  const one = (x: unknown): CookieState => {
    const r = isRecord(x) ? x : {};
    return { ok: r.ok === true, length: intOrNull(r.length) ?? 0 };
  };
  return {
    eastmoney: one(o.eastmoney),
    eastmoney_his: one(o.eastmoney_his),
    xueqiu: one(o.xueqiu),
  };
}

export async function fetchCookieStatus(): Promise<CookieStatus> {
  const raw = await getJson<unknown>("/api/cookie/status", "Cookie 状态");
  return toCookieStatus(isRecord(raw) ? raw.cookies : null);
}

export interface CookieSetResult {
  source: CookieSourceKey;
  length: number;
  cookies: CookieStatus;
}

export async function setCookie(
  source: CookieSourceKey,
  cookie: string
): Promise<CookieSetResult> {
  const raw = await sendJson<unknown>(
    "/api/cookie/set",
    { source, cookie },
    "保存 Cookie"
  );
  const o = isRecord(raw) ? raw : {};
  return {
    source,
    length: intOrNull(o.length) ?? 0,
    cookies: toCookieStatus(o.cookies),
  };
}

export type CookieFetchSource = "all" | "xueqiu" | "eastmoney";

export interface CookieFetchStart {
  job_id: string;
  status?: string;
}

/**
 * 自动获取 Cookie：**后台作业**（会开真实浏览器，无头/无 Playwright 的机器上多半失败）。
 *
 * 这里不用 sendJson —— 需要区分状态码：后端用 409 表示「已有同类作业在跑」，
 * 页面要提示用户去接回正在跑的作业而不是当成普通失败。
 */
export async function startCookieFetch(
  source: CookieFetchSource
): Promise<{ job: CookieFetchStart | null; conflict: string | null; error: string | null }> {
  const out = await requestRaw<unknown>("/api/cookie/fetch", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ source }),
  });
  if (out.ok) {
    const o = isRecord(out.data) ? out.data : {};
    const jobId = str(o.job_id);
    if (!jobId) return { job: null, conflict: null, error: "后端未返回 job_id" };
    return { job: { job_id: jobId, status: str(o.status) || undefined }, conflict: null, error: null };
  }
  if (out.status === 409) return { job: null, conflict: out.detail || "已有同类作业在运行", error: null };
  return {
    job: null,
    conflict: null,
    error: out.detail ? `${out.detail}（HTTP ${out.status}）` : `HTTP ${out.status}`,
  };
}

// ════════════════════════════════════════════════════════════
// 市场指标（扫榜页「市场指标」页签）
// ════════════════════════════════════════════════════════════

/** 数据来源（后端会带上，前端展示成可点链接，便于自己核对原始数据）。 */
export interface IndicatorSource {
  name: string;
  url: string;
}

export interface IndexRow {
  code: string;
  name: string;
  price: number;
  prev_close: number;
  chg: number;
  pct: number;
  high: number;
  low: number;
  volume: number;
  /** 成交额（亿元） */
  amount_yi: number;
  /** 行情自带时间戳，非交易日 = 最近交易日 */
  data_time: string;
}

export interface IndicesCard {
  ok: boolean;
  error?: string;
  items?: IndexRow[];
  /** 两市（上证 + 深证）合计成交额，亿元；不含创业板（它是深市子集） */
  amount_total_yi?: number;
  data_time?: string;
  source?: IndicatorSource;
}

export interface VixCard {
  ok: boolean;
  error?: string;
  name?: string;
  value?: number;
  chg?: number;
  pct?: number;
  data_time?: string;
  source?: IndicatorSource;
}

export interface LimitUpCard {
  ok: boolean;
  error?: string;
  count?: number;
  multi_board?: number;
  max_board?: number;
  earliest_seal?: string;
  date?: string;
  source?: IndicatorSource;
}

export interface MarketIndicators {
  indices: IndicesCard;
  vix: VixCard;
  limit_up: LimitUpCard;
  /** 行情自带时间（非交易日 = 最近交易日），不是抓取时间 */
  as_of: string;
  /** 本次抓取时间 */
  fetched_at: string;
  /** 是否命中后端 60 秒缓存 */
  cached: boolean;
}

/** 拉市场指标；`force=true` 跳过后端缓存。 */
export async function fetchIndicators(force = false): Promise<MarketIndicators> {
  const url = force ? "/api/indicators?force=1" : "/api/indicators";
  const out = await getJson<{ indicators: MarketIndicators }>(url, "市场指标");
  return out.indicators;
}

// ════════════════════════════════════════════════════════════
// 首板打板（扫榜页「首板打板」页签）
// ════════════════════════════════════════════════════════════

export type BoardMode = "fast" | "deep";

export interface CapTier {
  tier: "main" | "veto" | "sub" | "unknown";
  label: string;
  position_factor: number;
}

export interface TimeTier {
  tier: "prime" | "steady" | "forbidden" | "gray" | "unknown";
  label: string;
  priority: number;
}

export interface FillInfo {
  tradable: boolean | null;
  reason: string;
}

export interface BoardRow {
  code: string;
  name: string;
  sector: string;
  price: number;
  prev_close: number;
  high: number;
  limit_price: number;
  pct: number | null;
  turnover: number | null;
  float_cap_yi: number | null;
  sealed: boolean;
  first_seal: string;
  first_touch: string | null;
  fived_pct: number | null;
  in_yesterday_pool: boolean;
  is_st: boolean;
  is_20cm: boolean;
  is_bj: boolean;
  exclude: string | null;
  cap: CapTier;
  ttime: TimeTier;
  fill: FillInfo;
  tier: { tier: string; priority: number; label: string };
  /** 深度层才有 */
  vol_ratio?: number | null;
  pre_cum_amount?: number | null;
  max_drop_pct?: number | null;
  refill_time?: string | null;
  broke?: boolean;
  high20?: number | null;
  low?: { ok: boolean | null; why: string };
  check_vol?: boolean | null;
  check_pre_amount?: boolean | null;
  channel?: "A" | "B";
  b_note?: string;
  note?: string;
  /** 深度层取数失败原因（分时/日K） */
  deep_error?: string | null;
  a_all_pass: boolean;
  pending: string[];
}

export interface BoardResult {
  ok: boolean;
  error?: string | null;
  degraded?: string | null;
  mode: BoardMode;
  window: { inside: boolean; now: string; windows: string[]; is_trading_day: boolean };
  temperature: {
    band: "hot" | "warm" | "cold" | "unknown";
    label: string;
    note: string;
    prev_limit_up: number | null;
    prev_date: string;
  };
  counts: {
    gainers: number; touched: number; excluded: number;
    candidates: number; shown: number; deep_checked: number;
  };
  rows: BoardRow[];
  deep_limit: number;
  params: Record<string, number | string>;
  as_of: string;
  fetched_at: string;
  cached: boolean;
  sources: Record<string, { name: string; url: string }>;
  /** 外围市场情绪（叠加判断，只提示） */
  global?: GlobalMood | null;
}

/** 跑一轮首板打板选股（deep 会逐只校验，慢一些）。 */
export async function fetchBoard(mode: BoardMode = "fast", force = false): Promise<BoardResult> {
  const q = new URLSearchParams({ mode });
  if (force) q.set("force", "1");
  const out = await getJson<{ board: BoardResult }>(`/api/board?${q.toString()}`, "首板打板");
  return out.board;
}

// ════════════════════════════════════════════════════════════
// 核心反抽（扫榜页「核心反抽」页签 · 挑战123456 口径）
// ════════════════════════════════════════════════════════════

export interface MaSupport {
  ok?: boolean;
  ma?: number;
  dist_pct?: number;
  touched?: boolean;
  first_touch?: boolean;
}

export interface TradePlan {
  ok: boolean;
  reason?: string;
  /** 买点轴用的是哪条均线（30 表示 MA30） */
  entry_ma?: number;
  /** 现价在买点均线上方 → 只能等回踩 */
  needs_pullback?: boolean;
  entry_low?: number;
  entry_high?: number;
  entry_mid?: number;
  stop?: number;
  stop_pct?: number;
  ma30?: number;
  target1?: number;
  target2?: number;
  target1_pct?: number;
  target2_pct?: number;
  /** 盈亏比 =（目标1 − 买点）/（买点 − 止损） */
  rr?: number | null;
  position_pct?: string;
  position_note?: string;
  /** 外围闸门：今天能不能执行（执行/小仓试/等回踩/不做） */
  today_action?: "执行" | "小仓试" | "等回踩" | "不做" | string;
  today_position?: string;
  today_reason?: string;
  /** 卖出提示（随外围调整：冷市到目标1 全兑现） */
  sell_hint?: string;
  global_band?: string;
  /** 上方向下缺口上沿（压力位），技术面闸门写入 */
  gap_resistance?: number | null;
  gap_resistance_pct?: number | null;
  /** 脚下向上缺口下沿（支撑位） */
  gap_support?: number | null;
  /** 技术面闸门结论：ok / overbought / dead_cross / gap_pressure / bear_ma */
  tech_gate?: string;
}

/** 技术面画像（reversal_indicators.tech_profile） */
export interface ReversalTech {
  rsi?: number | null;
  rsi_state?: string;
  macd?: {
    ok?: boolean;
    dif?: number | null;
    dea?: number | null;
    hist?: number | null;
    cross?: "golden" | "dead" | null;
    cross_days?: number | null;
    above_zero?: boolean | null;
    hist_expanding?: boolean | null;
    note?: string;
  };
  ma_alignment?: { state?: string; label?: string; note?: string };
  gaps?: {
    up?: { date: string; bottom: number; top: number; pct: number; filled: boolean }[];
    down?: { date: string; bottom: number; top: number; pct: number; filled: boolean }[];
    up_open?: { date: string; bottom: number; top: number; pct: number; filled: boolean }[];
    down_open?: { date: string; bottom: number; top: number; pct: number; filled: boolean }[];
  };
  swing?: {
    supports?: { price: number; date: string }[];
    resistances?: { price: number; date: string }[];
  };
  gap_support?: { top: number; bottom: number; dist_pct: number } | null;
  gap_resistance?: { top: number; bottom: number; dist_pct: number } | null;
  close?: number;
}

/** 技术面提示（level=warn 只降级，info 只做说明） */
export interface ReversalTechFlag {
  level: "warn" | "info";
  text: string;
}

export interface ReversalIntraday {
  near_support?: boolean;
  at_stop?: boolean;
  at_target?: boolean;
  price_scale_low?: boolean;
  price?: number | null;
  low?: number | null;
  high?: number | null;
  pct?: number | null;
  error?: string;
  phase?: string;
  merged?: boolean;
  source?: string | null;
  note?: string | null;
  near_ma?: number | null;
  near_ma_price?: number | null;
  volume?: number | null;
}

export interface ReversalNewsItem {
  kind?: string;
  title: string;
  date: string;
  url: string;
  source?: string;
  content?: string;
  tone?: "positive" | "negative" | "neutral" | "other";
}

export interface ReversalNews {
  stance?: string;
  note?: string;
  counts?: { positive: number; negative: number; neutral: number };
  upcoming?: ReversalNewsItem[];
  recent?: ReversalNewsItem[];
  items?: ReversalNewsItem[];
  ok?: boolean;
  fetched_at?: string;
  anns?: number;
  search?: number;
}

export interface ReversalRow {
  code: string;
  name: string;
  sector: string;
  close: number;
  pct: number;
  limit_today: boolean;
  sixty_pct: number | null;
  five_pct: number | null;
  twenty_pct: number | null;
  limits20: number;
  max_board: number;
  high20: number | null;
  drawdown_pct: number | null;
  vol_ratio: number | null;
  divergence: { ok: boolean; hist_up?: boolean; cur_dif?: number; cur_dea?: number };
  supports: Record<string, MaSupport>;
  hit_ma: number[];
  first_hit_ma: number[];
  score: number;
  score_parts: { core: number; position: number; space: number; divergence: number };
  verdict: string;
  verdict_key: "buy" | "watch" | "skip";
  target_ma: number | null;
  /** 具体买卖点位（买点区间/止损/目标/盈亏比/建议仓位） */
  plan?: TradePlan;
  float_cap_yi?: number | null;
  clist_pct?: number | null;
  /** 实时盘中状态（点刷新才拉取，可能为空） */
  intraday?: ReversalIntraday;
  /** 消息面（公告 + 资讯，可能为空） */
  news?: ReversalNews;
  /** 技术面画像：RSI / MACD 状态 / 均线排列 / 未回补缺口 / 摆动高低点 */
  tech?: ReversalTech | null;
  /** 技术面提示（超买/死叉/头顶缺口压力/空头排列…） */
  tech_flags?: ReversalTechFlag[];
  plan_basis?: "prev_close" | "live";
  live_context?: ReversalIntraday;
  /** 当日买点稳定器：实时刷新时复用已保存的 buy 结论 */
  score_result?: {
    score_date?: string;
    verdict?: string;
    verdict_key?: "buy";
    score?: number;
    saved_at?: string;
  } | null;
}

export interface ReversalResult {
  ok: boolean;
  error?: string | null;
  /** 强势池口径降级说明（主源挂了回落时的解释） */
  degraded?: string | null;
  /** 实际用的强势池来源名 */
  pool_source?: string;
  /** 参与计算的最后一根日K 日期（YYYY-MM-DD） */
  bars_as_of?: string;
  /** prev_close = 只用昨收；live = 点刷新时的实时盘 + 消息面 */
  mode?: "prev_close" | "live";
  intraday_meta?: { attached: number; failed: number; skipped: number };
  news_meta?: Record<string, number | boolean> & { attached?: number };
  /** 盘中是否已剔除今日未完成 K 线 */
  intraday_trimmed?: boolean;
  as_of: string;
  fetched_at: string;
  cached: boolean;
  counts: {
    pool: number; excluded_bj: number; failed?: number; checked: number;
    buy: number; watch: number; skip: number; actionable?: number;
  };
  /** 今日结论：外围档位 + 可执行只数 + 总仓位上限 */
  today?: {
    band: string;
    label: string;
    weighted_pct: number | null;
    actionable: number;
    codes: string[];
    position_cap: string;
    note: string;
  };
  rows: ReversalRow[];
  params: Record<string, unknown>;
  sources: Record<string, { name: string; url: string }>;
  note: string;
  global?: GlobalMood | null;
}

// ════════════════════════════════════════════════════════════
// 外围市场情绪（美股 / 日经 / 韩国KOSPI / 恒生 → 暖~冰）
// ════════════════════════════════════════════════════════════

export interface GlobalIndexRow {
  key: string;
  name: string;
  region: "US" | "APAC" | "CN";
  weight: number;
  source: "tencent" | "sina";
  ok: boolean;
  price: number | null;
  pct: number | null;
  chg: number | null;
  data_time: string;
}

export interface GlobalMood {
  ok: boolean;
  error?: string | null;
  warnings?: string[] | null;
  band: "hot" | "warm" | "neutral" | "cool" | "ice" | "unknown";
  label: string;
  note: string;
  advice: string;
  weighted_pct: number | null;
  coverage: number;
  consensus: number | null;
  up_count: number;
  total: number;
  us_avg_pct: number | null;
  apac_avg_pct: number | null;
  as_of: string;
  cached: boolean;
  rows: GlobalIndexRow[];
  sources: Record<string, { name: string; url: string }>;
}

/** 拉外围市场情绪（120s 后端缓存）。 */
export async function fetchGlobal(force = false): Promise<GlobalMood> {
  const url = force ? "/api/global?force=1" : "/api/global";
  const out = await getJson<{ global: GlobalMood }>(url, "外围市场");
  return out.global;
}

/** 跑一轮核心反抽筛选（limit = 算多少只日K，越大越慢）。 */
export async function fetchReversal(
  force = false,
  limit = 40,
  mode: "prev_close" | "live" = "prev_close",
): Promise<ReversalResult> {
  const q = new URLSearchParams({ limit: String(limit) });
  if (force) q.set("force", "1");
  if (mode === "live") q.set("mode", "live");
  const out = await getJson<{ reversal: ReversalResult }>(`/api/reversal?${q.toString()}`, "核心反抽");
  return out.reversal;
}

// ════════════════════════════════════════════════════════════
// 盘中资金流向（播报命中 → 题材扩散 → 天花板池）
// ════════════════════════════════════════════════════════════

export interface FlowHit {
  code: string; name: string; time: string; kind: string; extra: string;
  progress: number; tick_share: number | null; theme: string; pct: number;
}
export interface FlowThemeMember { code: string; name: string; main: boolean; pct?: number | null }
export interface FlowTheme {
  rank: string; theme: string; count: number; main_count: number;
  members?: FlowThemeMember[];
}
export interface FlowCeiling {
  code: string; name: string; lbc: number; industry: string; zbc: number;
  first_time: string; fund_yi: number; theme: string; pct?: number;
}
export interface FlowAuctionRow {
  code: string; name: string; prev_lbc: number; industry: string;
  one_word: boolean; amount_yi: number | null; amount_ratio: number | null;
  pct: number | null;
}
export interface FlowAlert { ts: string; kind: string; title: string; detail: string }
export interface FlowState {
  status: string; error?: string; trade_date: string; updated_at: string;
  poll_seconds: number; webhook_configured: boolean; sources: string;
  stats: { zt_count: number; zb_count: number; max_lbc: number;
           seal_rate: number | null; ladder: Record<string, number> };
  hits: FlowHit[]; diffusion: FlowTheme[]; ceiling: FlowCeiling[];
  attack?: {
    themes: { theme: string; rank: string; count: number; main_count: number; growth: number; score: number }[];
    stocks: { code: string; name: string; pct: number; tick_share: number; theme: string; kind: string }[];
  };
  auction: { phase: string; prev_trade_date: string; strong: number;
             weak: number; rows: FlowAuctionRow[] };
  alerts: FlowAlert[];
}

export async function fetchFlowState(): Promise<FlowState> {
  return getJson<FlowState>("/api/flow/state", "资金流向");
}

export interface FlowThemeStock {
  code: string; name: string; price: number; pct: number; amount_yi: number;
  score?: number | null; rr?: number | null; verdict?: string;
  entry_low?: number; entry_high?: number; stop?: number;
}
export interface FlowThemeDetail {
  theme: string; total: number; stocks: FlowThemeStock[]; updated_at: string;
}
export async function fetchFlowTheme(theme: string): Promise<FlowThemeDetail> {
  return getJson<FlowThemeDetail>(
    `/api/flow/theme?theme=${encodeURIComponent(theme)}`, "题材成分股");
}

export interface MaTouchRow {
  code: string; name: string; price: number; pct: number; amount: number;
  ma: number; dist: number; low_dist: number; bounce: number;
  above_ma: boolean; closes: number[]; score: number; first_touch: boolean;
  vol_ratio: number; themes?: string[];
}
export interface MaTouchResult {
  ma: number; rows: MaTouchRow[]; total: number; universe: number;
  building: boolean; progress: string; error: string; updated_at: string;
  hot: boolean; hot_themes: string[];
}
export async function fetchMaTouch(ma: number, force = false, hot = false): Promise<MaTouchResult> {
  return getJson<MaTouchResult>(
    `/api/monitor/ma-touch?ma=${ma}${force ? "&force=1" : ""}${hot ? "&hot=1" : ""}`,
    "均线贴近扫描");
}
