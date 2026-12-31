import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Code,
  Group,
  NumberInput,
  Paper,
  Progress,
  SimpleGrid,
  Stack,
  Text,
  Tooltip,
} from "@mantine/core";
import { DatePickerInput } from "@mantine/dates";
import {
  IconAlertTriangle,
  IconInfoCircle,
  IconPlayerPlay,
  IconPlayerStop,
  IconRefresh,
} from "@tabler/icons-react";
import {
  fetchMonitorConfig,
  fetchMonitorSignals,
  fetchMonitorStatus,
  monitorStreamUrl,
  startMonitor,
  stopMonitor,
  toMonitorStatus,
  type AuctionDecision,
  type MonitorConfig,
  type MonitorHoldingEval,
  type MonitorRow,
  type MonitorSignalFile,
  type MonitorSignalRow,
  type MonitorStatus,
  type MonitorTickSignal,
} from "../api";
import { errText, fmtCnDate, fmtCnDateTime, fmtNum, fmtPct, normalizeDate, pctColor, todayIso } from "../utils";
import { MONITOR_PHASE_META as PHASE_META } from "../utils";
import dayjs from "dayjs";
import { AuctionPanel } from "./AuctionPanel";
import { FlowPanel } from "./FlowPanel";
import { MaTouchPanel } from "./MaTouchPanel";
import { DataTable, type Column } from "./DataTable";
import { HoldingsPanel } from "./HoldingsPanel";
import { ScanLogPane } from "./ScanLogPane";
import { SectionCard } from "./SectionCard";

/** 表单可编辑的阈值字段（顺序即界面顺序）。 */
const FIELDS: { key: keyof MonitorConfig; label: string; desc: string; step: number }[] = [
  { key: "interval_seconds", label: "连续竞价间隔", desc: "秒", step: 10 },
  { key: "auction_interval_seconds", label: "集合竞价间隔", desc: "秒", step: 1 },
  { key: "market_temp_min", label: "市场温度下限", desc: "低于则暂停买入", step: 1 },
  { key: "market_temp_max", label: "市场温度上限", desc: "高于则暂停买入", step: 1 },
  { key: "sector_min_pct", label: "板块强度下限", desc: "板块涨幅%", step: 0.1 },
  { key: "max_buy_pct", label: "最高买入涨幅", desc: "超过不追", step: 0.5 },
  { key: "min_volume_ratio", label: "最小量比", desc: "低于不买", step: 0.1 },
  { key: "auction_min_pct", label: "竞价涨幅下限", desc: "%", step: 0.1 },
  { key: "auction_max_pct", label: "竞价涨幅上限", desc: "%", step: 0.1 },
  { key: "rearm_seconds", label: "信号重臂间隔", desc: "同票重发间隔（秒）", step: 60 },
];

const DEFAULT_FORM: MonitorConfig = {
  interval_seconds: 5,
  auction_interval_seconds: 5,
  market_temp_min: 35,
  market_temp_max: 85,
  sector_min_pct: -0.5,
  max_buy_pct: 7,
  min_volume_ratio: 1,
  auction_min_pct: 0.5,
  auction_max_pct: 5,
  rearm_seconds: 600,
};

/** 稳定的空数组常量：不必每次渲染都新建，免得子面板的 memo/effect 反复触发。 */
const NO_DECISIONS: AuctionDecision[] = [];
const NO_HOLDINGS: MonitorHoldingEval[] = [];

/** 行状态里带「买入/观察」的是信号，其余是拦截原因。 */
function statusBadge(status: string) {
  if (!status) return <Text size="xs" c="dimmed">—</Text>;
  const isSignal = /买入|竞价观察|观察/.test(status);
  return (
    <Badge size="sm" radius="sm" variant={isSignal ? "filled" : "light"} color={isSignal ? "red" : "gray"}>
      {status}
    </Badge>
  );
}

/**
 * 盘中监测 SSE：长驻流，没有 done 事件。
 * 断线后按指数退避自动重连（服务重启/手机锁屏都会断），最长 8 秒一次。
 */
function useMonitorStream(enabled: boolean) {
  const [status, setStatus] = useState<MonitorStatus | null>(null);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!enabled) {
      setConnected(false);
      return;
    }
    let cancelled = false;
    let es: EventSource | null = null;
    let retry: number | null = null;
    let delay = 1000;

    const connect = () => {
      if (cancelled) return;
      try {
        es = new EventSource(monitorStreamUrl());
      } catch (e) {
        setError(`无法建立监测流：${errText(e)}`);
        return;
      }
      es.addEventListener("tick", (ev) => {
        const raw = (ev as MessageEvent<string>).data;
        if (typeof raw !== "string" || raw === "") return;
        try {
          setStatus(toMonitorStatus(JSON.parse(raw)));
          setConnected(true);
          setError(null);
          delay = 1000;
        } catch {
          /* 单帧解析失败忽略，等下一帧 */
        }
      });
      es.onerror = () => {
        es?.close();
        es = null;
        setConnected(false);
        if (cancelled) return;
        setError("监测流已断开，正在自动重连…");
        retry = window.setTimeout(connect, delay);
        delay = Math.min(delay * 2, 8000);
      };
    };

    connect();
    return () => {
      cancelled = true;
      if (retry !== null) window.clearTimeout(retry);
      es?.close();
    };
  }, [enabled]);

  return { status, connected, error };
}

/** 监测进程落盘用的文件名（日期**不补零**，如 2026.9.17）——与后端 jobs.py 的写法一致。 */
function unpaddedSignalPath(iso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso.trim());
  if (!m) return `buy_signals_${iso.replace(/-/g, ".")}.txt`;
  return `buy_signals_${Number(m[1])}.${Number(m[2])}.${Number(m[3])}.txt`;
}

export function MonitorPage() {
  const [form, setForm] = useState<MonitorConfig>(DEFAULT_FORM);
  const [tradeDate, setTradeDate] = useState<string>(() => todayIso());
  const [status, setStatus] = useState<MonitorStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadedConfig, setLoadedConfig] = useState(false);
  const [signalFile, setSignalFile] = useState<MonitorSignalFile | null>(null);
  const [signalError, setSignalError] = useState<string | null>(null);
  /** 顶部「刷新」的自增计数：竞价决策 / 我的持仓两个面板据此重新拉取 REST 数据 */
  const [refreshToken, setRefreshToken] = useState(0);

  const stream = useMonitorStream(true);
  const shown = stream.status ?? status;

  // 默认阈值来自后端 MonitorConfig（不要在前端硬编码第二份）
  useEffect(() => {
    let alive = true;
    fetchMonitorConfig()
      .then((d) => {
        if (!alive) return;
        setForm((prev) => ({ ...prev, ...d }));
        setLoadedConfig(true);
      })
      .catch((e) => {
        if (!alive) return;
        setError(`读取监测默认阈值失败（先用内置默认值）：${errText(e)}`);
      });
    return () => {
      alive = false;
    };
  }, []);

  const loadStatus = useCallback(async () => {
    try {
      setStatus(await fetchMonitorStatus());
    } catch (e) {
      setError(errText(e));
    }
  }, []);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  const loadSignals = useCallback(async (date: string) => {
    setSignalError(null);
    try {
      setSignalFile(await fetchMonitorSignals(date));
    } catch (e) {
      setSignalFile(null);
      setSignalError(errText(e));
    }
  }, []);

  useEffect(() => {
    void loadSignals(tradeDate);
  }, [loadSignals, tradeDate]);

  const onStart = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      const body: Record<string, unknown> = { ...form, trade_date: normalizeDate(tradeDate) };
      setStatus(await startMonitor(body));
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  }, [form, tradeDate]);

  const onStop = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      setStatus(await stopMonitor());
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  }, []);

  const running = shown?.running === true;
  const tick = shown?.tick ?? null;
  const market = tick?.market ?? null;
  const phase = PHASE_META[tick?.phase ?? ""] ?? {
    label: tick?.phase_label || "—",
    color: "gray",
  };

  const signalIndex = useMemo(() => {
    const m = new Map<string, MonitorTickSignal | MonitorSignalRow>();
    for (const s of shown?.signals ?? []) m.set(`${s.trade_date}-${s.code}`, s);
    for (const s of tick?.signals ?? []) m.set(`${s.trade_date}-${s.code}`, s);
    return m;
  }, [shown, tick]);

  const rowColumns = useMemo<Column<MonitorRow>[]>(
    () => [
      { key: "time", label: "时间", render: (r) => <Text size="xs" ff="monospace">{r.time}</Text> },
      { key: "code", label: "代码", render: (r) => <Text size="sm" ff="monospace">{r.code}</Text> },
      { key: "name", label: "名称", render: (r) => <Text size="sm">{r.name}</Text> },
      { key: "price", label: "现价", align: "right", render: (r) => fmtNum(r.price) },
      {
        key: "pct",
        label: "涨跌幅",
        align: "right",
        render: (r) => (
          <Text size="sm" fw={600} c={pctColor(r.pct)}>
            {fmtPct(r.pct)}
          </Text>
        ),
      },
      { key: "market", label: "市场温度", render: (r) => <Text size="xs">{r.market}</Text> },
      {
        key: "sector",
        label: "板块",
        render: (r) => (
          <Text size="xs">
            {r.sector || "—"} · {fmtNum(r.sector_strength, 0)}
          </Text>
        ),
      },
      {
        key: "status",
        label: "状态",
        render: (r) => {
          const sig = signalIndex.get(`${shown?.trade_date ?? ""}-${r.code}`);
          return sig ? (
            <Badge size="sm" radius="sm" color="red" variant="filled">
              {sig.action}
            </Badge>
          ) : (
            statusBadge(r.status)
          );
        },
      },
    ],
    [signalIndex, shown]
  );

  const tickSignalColumns = useMemo<Column<MonitorTickSignal>[]>(
    () => [
      { key: "created_at", label: "时间", render: (r) => <Text size="xs">{r.created_at}</Text> },
      { key: "code", label: "代码", render: (r) => <Text size="sm" ff="monospace">{r.code}</Text> },
      { key: "name", label: "名称", render: (r) => <Text size="sm">{r.name}</Text> },
      {
        key: "action",
        label: "动作",
        render: (r) => (
          <Badge size="sm" radius="sm" color="red" variant="light">
            {r.action}
          </Badge>
        ),
      },
      { key: "price", label: "价格", align: "right", render: (r) => fmtNum(r.price) },
      {
        key: "pct",
        label: "涨幅",
        align: "right",
        render: (r) => (
          <Text size="sm" c={pctColor(r.pct)}>
            {fmtPct(r.pct)}
          </Text>
        ),
      },
      { key: "sector_name", label: "板块", render: (r) => <Text size="xs">{r.sector_name || "—"}</Text> },
      { key: "reason", label: "原因", render: (r) => <Text size="xs">{r.reason}</Text>, nowrap: false },
    ],
    []
  );

  const fileSignalColumns = useMemo<Column<MonitorSignalRow>[]>(
    () => [
      { key: "created_at", label: "时间", render: (r) => <Text size="xs">{r.created_at}</Text> },
      { key: "code", label: "代码", render: (r) => <Text size="sm" ff="monospace">{r.code}</Text> },
      { key: "name", label: "名称", render: (r) => <Text size="sm">{r.name}</Text> },
      {
        key: "action",
        label: "动作",
        render: (r) => (
          <Badge size="sm" radius="sm" color="red" variant="light">
            {r.action}
          </Badge>
        ),
      },
      { key: "price", label: "价格", align: "right", render: (r) => r.price },
      { key: "pct", label: "涨幅", align: "right", render: (r) => r.pct },
      { key: "reason", label: "原因", render: (r) => <Text size="xs">{r.reason}</Text>, nowrap: false },
    ],
    []
  );

  const tempPct = market?.temperature != null ? Math.max(0, Math.min(100, market.temperature)) : 0;
  const tempColor =
    market?.temperature == null
      ? "gray"
      : market.temperature < (form.market_temp_min ?? 35)
        ? "blue"
        : market.temperature > (form.market_temp_max ?? 85)
          ? "red"
          : "teal";

  const tickErrors = tick?.errors ?? [];
  const shownErrors = tickErrors.length > 0 ? tickErrors : (shown?.errors ?? []);

  return (
    <Stack gap="md">
      <FlowPanel />
      <MaTouchPanel />
      <SectionCard
        title="盘中买入监测"
        hint="长驻轮询进程：集合竞价每 5 秒、连续竞价默认每 300 秒读一次腾讯行情"
        actions={
          <Group gap="xs" wrap="nowrap">
            <Badge color={stream.connected ? "teal" : "gray"} variant="light" radius="sm">
              {stream.connected ? "实时流已连接" : "实时流未连接"}
            </Badge>
            <Button
              size="xs"
              variant="subtle"
              color="gray"
              leftSection={<IconRefresh size={14} />}
              onClick={() => {
                void loadStatus();
                void loadSignals(tradeDate);
                setRefreshToken((n) => n + 1);
              }}
            >
              刷新
            </Button>
          </Group>
        }
      >
        <Stack gap="sm">
          <Group gap="sm" align="flex-end" wrap="wrap">
            <DatePickerInput
              size="xs"
              label="交易日期"
              description="要盯的那一天（用中文日期选择）"
              w={{ base: "100%", sm: 200 }}
              valueFormat="YYYY年M月D日"
              value={tradeDate ? dayjs(tradeDate).toDate() : null}
              onChange={(d) => setTradeDate(d ? dayjs(d).format("YYYY-MM-DD") : "")}
              clearable={false}
              disabled={running}
            />
            <Button
              size="xs"
              leftSection={<IconPlayerPlay size={14} />}
              loading={busy && !running}
              disabled={running || busy}
              onClick={() => void onStart()}
            >
              开始监测
            </Button>
            <Button
              size="xs"
              color="red"
              variant="light"
              leftSection={<IconPlayerStop size={14} />}
              loading={busy && running}
              disabled={!running || busy}
              onClick={() => void onStop()}
            >
              停止监测
            </Button>
          </Group>

          <SimpleGrid cols={{ base: 2, xs: 3, sm: 5 }} spacing="xs">
            {FIELDS.map((f) => (
              <Tooltip key={String(f.key)} label={f.desc} withArrow openDelay={400}>
                <NumberInput
                  size="xs"
                  label={f.label}
                  step={f.step}
                  min={0}
                  disabled={running}
                  value={form[f.key] as number}
                  onChange={(v) =>
                    setForm((prev) => ({
                      ...prev,
                      [f.key]: typeof v === "number" ? v : prev[f.key],
                    }))
                  }
                />
              </Tooltip>
            ))}
          </SimpleGrid>

          {!loadedConfig && (
            <Text size="xs" c="dimmed">
              正在读取后端默认阈值…
            </Text>
          )}

          <Text size="xs" c="dimmed">
            阈值标识「集合竞价 / 连续竞价」的时段由后端按当前系统时间判断；非交易时段
            不产生盘面行（rows 为空）属正常，不会报错。
          </Text>
        </Stack>
      </SectionCard>

      {error && (
        <Alert variant="light" color="red" icon={<IconAlertTriangle size={16} />} title="操作未成功">
          <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
            {error}
          </Text>
        </Alert>
      )}

      {stream.error && (
        <Alert variant="light" color="yellow" icon={<IconAlertTriangle size={16} />}>
          <Text size="sm">{stream.error}</Text>
        </Alert>
      )}

      <SectionCard
        title="当前状态"
        actions={
          <Badge color={running ? "teal" : "gray"} variant={running ? "filled" : "light"} radius="sm">
            {running ? "运行中" : "已停止"}
          </Badge>
        }
      >
        {!shown ? (
          <Text size="sm" c="dimmed">
            尚未取到状态。
          </Text>
        ) : (
          <Stack gap="xs">
            <Group gap="xs" wrap="wrap">
              <Badge color={phase.color} variant="light" radius="sm" size="lg">
                {phase.label}
              </Badge>
              <Text size="xs" c="dimmed">
                交易日 {fmtCnDate(shown.trade_date)}
              </Text>
              <Text size="xs" c="dimmed">
                已运行 {fmtNum(shown.elapsed_s, 0)}s · 轮询 {shown.ticks} 次
              </Text>
              <Text size="xs" c="dimmed">
                下次轮询 {fmtNum(tick?.next_poll_seconds, 0)}s
              </Text>
              <Text size="xs" c="dimmed">
                起始 {fmtCnDateTime(shown.started_at)}
              </Text>
              <Text size="xs" c="dimmed">
                信号 {shown.signal_count} 条
              </Text>
            </Group>

            <Paper withBorder radius="sm" p="xs">
              <Group justify="space-between" gap="xs" wrap="wrap" mb={4}>
                <Group gap={6} wrap="wrap">
                  <Text size="xs" c="dimmed">
                    市场温度
                  </Text>
                  <Text size="sm" fw={700} c={tempColor}>
                    {fmtNum(market?.temperature, 1)}
                  </Text>
                  <Badge size="sm" radius="sm" variant="light" color={tempColor}>
                    {market?.status || "—"}
                  </Badge>
                  <Text size="xs" c="dimmed">
                    均值 {fmtPct(market?.average_pct)}
                  </Text>
                </Group>
                <Text size="xs" c="dimmed">
                  买入区间 {fmtNum(form.market_temp_min, 0)} ~ {fmtNum(form.market_temp_max, 0)}
                </Text>
              </Group>
              <Progress value={tempPct} color={tempColor} size="sm" radius="sm" />
              {market && Object.keys(market.index_pcts).length > 0 && (
                <Group gap={6} mt={8} wrap="wrap">
                  {Object.entries(market.index_pcts).map(([k, v]) => (
                    <Badge key={k} size="sm" radius="sm" variant="light" color={v >= 0 ? "red" : "teal"}>
                      {k} {fmtPct(v)}
                    </Badge>
                  ))}
                </Group>
              )}
              {market?.error && (
                <Text size="xs" c="orange.4" mt={6}>
                  指数数据异常：{market.error}
                </Text>
              )}
            </Paper>

            {shownErrors.length > 0 && (
              <Alert variant="light" color="yellow" icon={<IconAlertTriangle size={16} />} title="本轮告警">
                <Stack gap={2}>
                  {shownErrors.map((e, i) => (
                    <Text key={i} size="xs" style={{ whiteSpace: "pre-wrap" }}>
                      · {e}
                    </Text>
                  ))}
                </Stack>
              </Alert>
            )}
          </Stack>
        )}
      </SectionCard>

      <AuctionPanel
        liveDecisions={tick?.auction ?? NO_DECISIONS}
        liveTradeDate={shown?.trade_date ?? ""}
        livePhase={tick?.phase ?? null}
        refreshToken={refreshToken}
      />

      <HoldingsPanel
        liveHoldings={tick?.holdings ?? NO_HOLDINGS}
        liveSummary={tick?.holdings_summary ?? null}
        refreshToken={refreshToken}
      />

      <SectionCard
        title="监控标的实时盘面"
        hint={
          tick && tick.rows.length > 0
            ? `${tick.rows.length} 只真龙`
            : "当前无行数据（非交易时段或该交易日没有已入库真龙）"
        }
        flush
      >
        <DataTable
          columns={rowColumns}
          rows={tick?.rows ?? []}
          rowKey={(r, i) => `${r.code}-${i}`}
          minWidth={880}
          empty="非交易时段不产生盘面行，开盘后会按阈值轮询填入"
        />
      </SectionCard>

      <SectionCard title="本轮新信号" hint={`最近 ${(tick?.signals ?? []).length} 条`} flush>
        <DataTable
          columns={tickSignalColumns}
          rows={tick?.signals ?? []}
          rowKey={(r, i) => `${r.code}-${r.signal_type}-${i}`}
          minWidth={980}
          empty="本轮没有触发买入条件"
        />
      </SectionCard>

      <SectionCard
        title="历史信号（最近 20 条）"
        hint="监测运行期间的累积信号（内存里只留最近 50 条）"
        flush
      >
        <DataTable
          columns={tickSignalColumns}
          rows={shown?.signals ?? []}
          rowKey={(r, i) => `${r.code}-${r.created_at}-${i}`}
          minWidth={980}
          empty="还没有信号"
        />
      </SectionCard>

      <SectionCard
        title="落盘信号文件"
        hint={
          signalFile ? (
            // Windows 路径不含空格、无法在词间断行：窄屏会把整页撑宽，必须允许任意位置换行
            <span style={{ overflowWrap: "anywhere" }}>
              {signalFile.signals.length} 条 · {signalFile.path}
            </span>
          ) : (
            "读取 Save/buy_signals_*.txt"
          )
        }
        actions={
          <Button size="xs" variant="subtle" color="gray" onClick={() => void loadSignals(tradeDate)}>
            重新读取
          </Button>
        }
        flush
      >
        {signalError ? (
          <Alert variant="light" color="yellow" icon={<IconAlertTriangle size={16} />} m="sm">
            <Text size="xs" style={{ whiteSpace: "pre-wrap" }}>
              {signalError}
            </Text>
          </Alert>
        ) : (
          <>
            {signalFile && signalFile.signals.length === 0 && (
              <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />} m="sm">
                <Text size="xs" component="div">
                  后端查的是 <Code>{signalFile.path}</Code>
                  ，而监测进程落盘的文件名是「日期不补零」写法，正确路径应为{" "}
                  <Code>{unpaddedSignalPath(normalizeDate(tradeDate))}</Code>
                  。两者不一致会导致这里永远读不到已落盘的信号 —— 这是后端{" "}
                  <Code>web_ui/api.py</Code> 拼路径时用了补零日期（与{" "}
                  <Code>web_ui/jobs.py</Code> 的写入命名冲突）的 bug，不是「没有信号」。
                  作业运行期间的真实信号请看上面的「历史信号」表。
                </Text>
              </Alert>
            )}
            <DataTable
              columns={fileSignalColumns}
              rows={signalFile?.signals ?? []}
              rowKey={(r, i) => `${r.code}-${r.created_at}-${i}`}
              minWidth={900}
              empty="该交易日尚无信号文件或文件为空（未触发信号时属正常）"
            />
          </>
        )}
      </SectionCard>

      <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />}>
        <Text size="xs">
          市场温度是指数代理（上证/深证/创业板/沪深300 均值），不是全市场涨跌家数。监测只提示信号、
          不自动下单；关掉浏览器页面监测仍在后端进程里继续跑，需要点「停止监测」才会结束。
        </Text>
      </Alert>

      {stream.error && (
        <ScanLogPane lines={[`${new Date().toLocaleTimeString("zh-CN")} ${stream.error}`]} maxHeight={80} />
      )}
    </Stack>
  );
}
