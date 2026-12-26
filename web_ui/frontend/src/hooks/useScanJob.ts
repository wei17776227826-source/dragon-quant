import { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchJob,
  fetchJobs,
  jobStreamUrl,
  startCookieFetch,
  startScan,
  type CookieFetchSource,
  type Job,
  type JobStatus,
  type ScanParams,
  type ScanResult,
} from "../api";
import { errText } from "../utils";

/** 前端最多保留的日志行数（后端每个作业本身也只保留 2000 行）。 */
const MAX_LOG_LINES = 2000;
/** 日志合批刷新的间隔：SSE 一行一个事件，逐行 setState 会把长榜单页拖卡。 */
const FLUSH_MS = 120;

export interface JobState {
  /** 本地正在跟踪（含已完成前的等待）；流中断且作业仍在后台跑时为 false */
  running: boolean;
  /** 进度流中断（作业可能仍在后台运行），可重新连接 */
  interrupted: boolean;
  jobId: string | null;
  startedAt: number | null;
  phase: string | null;
  phaseMessage: string | null;
  logs: string[];
  dropped: number;
  result: ScanResult | null;
  error: string | null;
  elapsedS: number | null;
  status: JobStatus | null;
}

/** 扫榜页沿用的旧名字，语义与 JobState 相同。 */
export type ScanJobState = JobState;

const INITIAL: JobState = {
  running: false,
  interrupted: false,
  jobId: null,
  startedAt: null,
  phase: null,
  phaseMessage: null,
  logs: [],
  dropped: 0,
  result: null,
  error: null,
  elapsedS: null,
  status: null,
};

interface ProgressData {
  phase?: string;
  message?: string;
  ts?: number;
}

interface LogData {
  line?: string;
  ts?: number;
  /** 后端把「写入时刻」的阶段随行一起发出，避免阶段串台 */
  phase?: string;
  phase_message?: string;
}

interface DoneData {
  status?: string;
  elapsed_s?: number;
  result?: ScanResult | null;
  error?: string | null;
}

export interface JobApi<P = ScanParams> {
  state: JobState;
  /** 页面加载时探测到的后台运行中的同类作业（可一键接入） */
  runningJobId: string | null;
  start: (params: P) => Promise<void>;
  attach: (jobId: string) => void;
  reconnect: () => void;
  reset: () => void;
}

/** 扫榜页沿用的旧名字，语义与 JobApi 相同。 */
export type ScanJobApi = JobApi<ScanParams>;

/** 作业类型参数：默认即原来的扫榜行为。 */
export interface UseJobOptions<P = ScanParams> {
  /** `GET /api/jobs` 里筛选的运行中作业类型（扫榜是 "scan"） */
  kind?: string;
  /** 提交作业的请求；返回 job_id，失败抛 Error */
  request?: (params: P) => Promise<{ job_id: string }>;
  /** 作业自称的名称，用于「作业失败」等兜底文案 */
  label?: string;
  /** 查询失败时允许把状态码拼进中文提示（如 Cookie 自动获取的 409） */
  describeError?: (e: unknown) => string;
}

function parseEvent<T>(ev: Event): T | null {
  const raw = (ev as MessageEvent<string>).data;
  if (typeof raw !== "string" || raw === "") return null;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return null;
  }
}

/** result.error 是「未收盘 / 无候选」这类业务性失败，也当成错误展示。 */
function resultError(result: ScanResult | null): string | null {
  if (!result) return null;
  const err = typeof result.error === "string" && result.error ? result.error : null;
  if (!err) return null;
  const msg = typeof result.message === "string" && result.message ? result.message : "";
  return msg && !err.includes(msg) ? `${err}\n${msg}` : err;
}

/**
 * 后台作业：POST（由 `options.request` 决定）→ EventSource 跟 /api/jobs/{id}/stream。
 *
 * - `log` 事件按 120ms 合批写入 state，最多保留 MAX_LOG_LINES 行；
 * - `done` 事件立即关闭 EventSource（避免浏览器对着已结束的作业自动重连）；
 * - 流异常时用 GET /api/jobs/{id} 兜底对账，作业仍在跑则提示可重新连接。
 *
 * 扫榜（`useScanJob`）与 Cookie 自动获取（`useCookieFetchJob`）共用这套机制。
 */
export function useJob<P = ScanParams>(options: UseJobOptions<P> = {}): JobApi<P> {
  const kind = options.kind ?? "scan";
  const label = options.label ?? "扫榜";
  const [state, setState] = useState<JobState>(INITIAL);
  const [runningJobId, setRunningJobId] = useState<string | null>(null);

  // 用 ref 持有回调，避免调用方每次渲染都重建 EventSource
  const kindRef = useRef(kind);
  kindRef.current = kind;
  const labelRef = useRef(label);
  labelRef.current = label;
  const requestRef = useRef<(params: P) => Promise<{ job_id: string }>>(
    options.request ?? (startScan as unknown as (params: P) => Promise<{ job_id: string }>)
  );
  requestRef.current =
    options.request ?? (startScan as unknown as (params: P) => Promise<{ job_id: string }>);
  const describeErrorRef = useRef(options.describeError);
  describeErrorRef.current = options.describeError;

  const esRef = useRef<EventSource | null>(null);
  const bufRef = useRef<string[]>([]);
  const timerRef = useRef<number | null>(null);
  const jobRef = useRef<string | null>(null);
  const settledRef = useRef(false);

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const closeStream = useCallback(() => {
    if (esRef.current) {
      esRef.current.close();
      esRef.current = null;
    }
  }, []);

  const flushLogs = useCallback(() => {
    timerRef.current = null;
    const pending = bufRef.current;
    if (pending.length === 0) return;
    bufRef.current = [];
    setState((prev) => {
      const all = prev.logs.concat(pending);
      const overflow = all.length - MAX_LOG_LINES;
      return {
        ...prev,
        logs: overflow > 0 ? all.slice(overflow) : all,
        dropped: prev.dropped + (overflow > 0 ? overflow : 0),
      };
    });
  }, []);

  const pushLog = useCallback(
    (line: string) => {
      bufRef.current.push(line);
      if (timerRef.current === null) {
        timerRef.current = window.setTimeout(flushLogs, FLUSH_MS);
      }
    },
    [flushLogs]
  );

  const applySnap = useCallback((jobId: string, snap: Job) => {
    if (snap.status === "error") {
      const fallback = `${labelRef.current}作业失败`;
      setState((prev) => ({
        ...prev,
        jobId,
        running: false,
        interrupted: false,
        status: "error",
        error: snap.error || prev.error || fallback,
      }));
      return;
    }
    if (snap.status === "done") {
      const result = snap.result ?? null;
      setState((prev) => ({
        ...prev,
        jobId,
        running: false,
        interrupted: false,
        status: "done",
        result: result ?? prev.result,
        elapsedS: snap.elapsed_s ?? result?.elapsed_s ?? prev.elapsedS,
        error: prev.error ?? resultError(result),
      }));
      return;
    }
    setState((prev) => ({
      ...prev,
      jobId,
      running: false,
      interrupted: true,
      phase: snap.phase || prev.phase,
      phaseMessage: snap.phase_message || prev.phaseMessage,
      error: prev.error ?? "进度流已中断（作业可能仍在后台运行），可点「重新连接」继续接收日志。",
    }));
  }, []);

  const reconcile = useCallback(
    async (jobId: string) => {
      try {
        applySnap(jobId, await fetchJob(jobId));
      } catch (e) {
        setState((prev) => ({
          ...prev,
          running: false,
          interrupted: true,
          error: `进度流已中断：${errText(e)}`,
        }));
      }
    },
    [applySnap]
  );

  const openStream = useCallback(
    (jobId: string) => {
      closeStream();
      settledRef.current = false;
      jobRef.current = jobId;

      let es: EventSource;
      try {
        es = new EventSource(jobStreamUrl(jobId));
      } catch (e) {
        setState((prev) => ({
          ...prev,
          running: false,
          error: `无法建立进度连接：${errText(e)}`,
        }));
        return;
      }
      esRef.current = es;

      es.addEventListener("progress", (ev) => {
        const data = parseEvent<ProgressData>(ev);
        if (!data) return;
        setState((prev) => ({
          ...prev,
          phase: data.phase ?? prev.phase,
          phaseMessage: data.message ?? prev.phaseMessage,
        }));
      });

      es.addEventListener("log", (ev) => {
        const data = parseEvent<LogData>(ev);
        if (!data || typeof data.line !== "string") return;
        pushLog(data.line);
        // 优先用随行下发的阶段快照（后端 logs.py 记录写入时刻的 phase）；
        // 兜底再从 "Phase X" 日志文本里识别，兼容不带该字段的实现。
        const marker = /Phase\s*([A-F])\b/.exec(data.line);
        const phase = data.phase || (marker ? marker[1] : "");
        if (!phase) return;
        const message = data.phase_message || "";
        setState((prev) =>
          prev.phase === phase && (!message || prev.phaseMessage === message)
            ? prev
            : {
                ...prev,
                phase,
                phaseMessage: message || prev.phaseMessage,
              }
        );
      });

      es.addEventListener("done", (ev) => {
        const data = parseEvent<DoneData>(ev);
        settledRef.current = true;
        closeStream();
        setState((prev) => {
          const result = data?.result ?? null;
          const failed = (data?.status ?? "done") === "error";
          let error = data?.error ?? (failed ? `${labelRef.current}作业失败` : null);
          if (!error) error = resultError(result);
          return {
            ...prev,
            running: false,
            interrupted: false,
            status: failed ? "error" : "done",
            elapsedS: data?.elapsed_s ?? result?.elapsed_s ?? prev.elapsedS,
            result,
            error,
          };
        });
        flushLogs();
      });

      // 未识别的事件（含 `: keepalive` 注释）由浏览器忽略，这里不需要处理
      es.onerror = () => {
        if (settledRef.current) return; // done 之后的正常断开
        closeStream();
        void reconcile(jobId);
      };
    },
    [closeStream, flushLogs, pushLog, reconcile]
  );

  const start = useCallback(
    async (params: P) => {
      closeStream();
      clearTimer();
      bufRef.current = [];
      settledRef.current = false;
      setState({ ...INITIAL, running: true, startedAt: Date.now() });
      try {
        const { job_id } = await requestRef.current(params);
        jobRef.current = job_id;
        setState((prev) => ({ ...prev, jobId: job_id }));
        openStream(job_id);
      } catch (e) {
        const describe = describeErrorRef.current;
        setState((prev) => ({ ...prev, running: false, error: describe ? describe(e) : errText(e) }));
      }
    },
    [clearTimer, closeStream, openStream]
  );

  const attach = useCallback(
    (jobId: string) => {
      closeStream();
      clearTimer();
      bufRef.current = [];
      settledRef.current = false;
      setState({ ...INITIAL, running: true, startedAt: Date.now(), jobId });
      openStream(jobId);
    },
    [clearTimer, closeStream, openStream]
  );

  const reconnect = useCallback(() => {
    const jobId = jobRef.current;
    if (!jobId) return;
    // 服务端每次连接都从头重放日志，所以先清空避免重复
    bufRef.current = [];
    setState((prev) => ({
      ...prev,
      logs: [],
      dropped: 0,
      error: null,
      interrupted: false,
      running: true,
    }));
    openStream(jobId);
  }, [openStream]);

  const reset = useCallback(() => {
    closeStream();
    clearTimer();
    bufRef.current = [];
    jobRef.current = null;
    settledRef.current = false;
    setState(INITIAL);
  }, [clearTimer, closeStream]);

  // 页面加载时探测后台是否已有同类作业在跑（手机端刷新页面后能接回来）
  useEffect(() => {
    let alive = true;
    fetchJobs()
      .then((jobs) => {
        if (!alive) return;
        const running = jobs.find((j) => j.kind === kindRef.current && j.status === "running");
        setRunningJobId(running ? running.id : null);
      })
      .catch(() => {
        /* 探测失败不打扰用户：真要用时点开始会给出明确报错 */
      });
    return () => {
      alive = false;
    };
  }, []);

  // 卸载（切页/关标签）时收尾，别让 EventSource 泄漏
  useEffect(
    () => () => {
      closeStream();
      clearTimer();
    },
    [clearTimer, closeStream]
  );

  return { state, runningJobId, start, attach, reconnect, reset };
}

/** 扫榜作业：POST /api/scan → 跟 /api/jobs/{id}/stream。行为与重构前完全一致。 */
export function useScanJob(): ScanJobApi {
  return useJob({ kind: "scan", label: "扫榜", request: startScan });
}

/** Cookie 自动获取作业：POST /api/cookie/fetch → 跟 /api/jobs/{id}/stream。 */
export interface CookieFetchParams {
  source: string;
}

export function useCookieFetchJob(): JobApi<CookieFetchParams> {
  return useJob<CookieFetchParams>({
    kind: "cookie_fetch",
    label: "Cookie 自动获取",
    request: async (params) => {
      const out = await startCookieFetch(params.source as CookieFetchSource);
      if (out.job) return { job_id: out.job.job_id };
      // 409 时后端说明已有同类作业在跑，提示去接回而不是当成失败
      throw new Error(
        out.conflict
          ? `已有同类作业在运行：${out.conflict}。请点「接入后台作业」继续查看它的进度。`
          : `启动 Cookie 自动获取失败：${out.error ?? "未知错误"}`
      );
    },
  });
}
