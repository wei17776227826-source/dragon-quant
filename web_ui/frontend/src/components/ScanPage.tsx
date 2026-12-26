import { useEffect, useMemo, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Collapse,
  Group,
  Loader,
  Paper,
  Progress,
  Stack,
  Tabs,
  Text,
} from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import {
  IconAlertTriangle,
  IconChevronDown,
  IconChevronUp,
  IconFileText,
  IconGauge,
  IconTargetArrow,
  IconTrendingUp,
  IconInfoCircle,
  IconPlugConnected,
  IconRefresh,
} from "@tabler/icons-react";
import { DEFAULT_SCAN_PARAMS, type ScanParams } from "../api";
import { useScanJob } from "../hooks/useScanJob";
import { fmtNum } from "../utils";
import { BoardPanel } from "./BoardPanel";
import { ReversalPanel } from "./ReversalPanel";
import { MarketIndicatorsPanel } from "./MarketIndicatorsPanel";
import { ScanControls } from "./ScanControls";
import { ScanLogPane } from "./ScanLogPane";
import { ScanResultTable } from "./ScanResultTable";
import { SectorPanels } from "./SectorPanels";

const PHASE_LABELS: Record<string, string> = {
  A: "Phase A · 板块排行",
  B: "Phase B · 候选筛选",
  C: "Phase C · 连板高度",
  D: "Phase D · 并发加载",
  E: "Phase E · 五维打分",
  F: "Phase F · 输出与持久化",
};

function phaseLabel(phase: string | null): string {
  if (!phase) return "准备中";
  return PHASE_LABELS[phase] ?? phase;
}

/** 长文本报告面板：折叠 + 保留换行。 */
function ReportPanel({ text }: { text: string }) {
  const [open, handlers] = useDisclosure(false);
  return (
    <Paper withBorder radius="md" p="sm">
      <Group justify="space-between" gap="xs" wrap="wrap">
        <Group gap={6} wrap="nowrap">
          <IconFileText size={16} />
          <Text size="sm" fw={600}>
            扫描报告
          </Text>
          <Text size="xs" c="dimmed">
            {text.split("\n").length} 行
          </Text>
        </Group>
        <Button
          size="xs"
          variant="subtle"
          onClick={handlers.toggle}
          rightSection={
            open ? <IconChevronUp size={14} /> : <IconChevronDown size={14} />
          }
        >
          {open ? "收起" : "展开"}
        </Button>
      </Group>
      <Collapse in={open}>
        <pre
          style={{
            margin: "8px 0 0",
            padding: 8,
            maxHeight: 480,
            overflow: "auto",
            borderRadius: 6,
            background: "rgba(127, 127, 127, 0.12)",
            fontSize: 12,
            lineHeight: 1.6,
            whiteSpace: "pre-wrap",
            wordBreak: "break-word",
          }}
        >
          {text}
        </pre>
      </Collapse>
    </Paper>
  );
}

/** 扫榜页：参数 → 实时进度/日志 → 结果表 + 板块 + 报告。 */
export function ScanPage() {
  const { state, runningJobId, start, attach, reconnect, reset } = useScanJob();
  const [params, setParams] = useState<ScanParams>(DEFAULT_SCAN_PARAMS);
  const [onlyDragons, setOnlyDragons] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());

  // 运行中每秒刷新一次「已运行」计时
  useEffect(() => {
    if (!state.running) return;
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [state.running]);

  const ranking = useMemo(() => state.result?.ranking ?? [], [state.result]);
  const dragonCount = useMemo(
    () => ranking.filter((r) => r.is_true_dragon).length,
    [ranking]
  );
  const rows = useMemo(
    () => (onlyDragons ? ranking.filter((r) => r.is_true_dragon) : ranking),
    [ranking, onlyDragons]
  );
  const up = state.result?.sectors?.up ?? [];
  const down = state.result?.sectors?.down ?? [];
  const report = state.result?.report_text ?? "";
  const elapsed =
    state.running && state.startedAt
      ? Math.max(0, (nowMs - state.startedAt) / 1000)
      : state.elapsedS;

  const pendingJobId = runningJobId;

  return (
    <Tabs defaultValue="scan" keepMounted={false}>
      <Tabs.List mb="md">
        <Tabs.Tab value="scan" leftSection={<IconFileText size={14} />}>
          扫榜结果
        </Tabs.Tab>
        <Tabs.Tab value="indicator" leftSection={<IconGauge size={14} />}>
          市场指标
        </Tabs.Tab>
        <Tabs.Tab value="board" leftSection={<IconTargetArrow size={14} />}>
          首板打板
        </Tabs.Tab>
        <Tabs.Tab value="reversal" leftSection={<IconTrendingUp size={14} />}>
          核心反抽
        </Tabs.Tab>
      </Tabs.List>

      <Tabs.Panel value="scan">
        <Stack gap="md">
          <ScanControls
            value={params}
            onChange={(patch) => setParams((prev) => ({ ...prev, ...patch }))}
            running={state.running}
            onStart={() => void start(params)}
          />

          {pendingJobId && !state.running && state.jobId !== pendingJobId && (
            <Alert
              variant="light"
              color="blue"
              icon={<IconPlugConnected size={16} />}
              title="后台有正在运行的扫榜作业"
            >
              <Group gap="sm" wrap="wrap" align="center">
                <Text size="sm">
                  作业 <Text span ff="monospace">{pendingJobId}</Text> 仍在跑（可能是刷新页面前的），可以接回来继续看进度。
                </Text>
                <Button
                  size="xs"
                  variant="light"
                  onClick={() => {
                    if (pendingJobId) attach(pendingJobId);
                  }}
                >
                  接入
                </Button>
              </Group>
            </Alert>
          )}

          {state.interrupted && (
            <Alert
              variant="light"
              color="yellow"
              icon={<IconAlertTriangle size={16} />}
              title="进度流中断"
            >
              <Stack gap="xs">
                <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
                  {state.error ?? "进度流已中断（作业可能仍在后台运行）。"}
                </Text>
                <Group gap="xs">
                  <Button
                    size="xs"
                    variant="light"
                    leftSection={<IconRefresh size={14} />}
                    onClick={reconnect}
                  >
                    重新连接
                  </Button>
                  <Button size="xs" variant="subtle" color="gray" onClick={reset}>
                    清空本页状态
                  </Button>
                </Group>
              </Stack>
            </Alert>
          )}

          {!state.interrupted && state.error && (
            <Alert
              variant="light"
              color="red"
              icon={<IconAlertTriangle size={16} />}
              title="扫榜出错"
            >
              <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
                {state.error}
              </Text>
            </Alert>
          )}

          {(state.running || state.interrupted) && (
            <Paper withBorder radius="md" p="sm">
              <Group justify="space-between" gap="xs" wrap="wrap">
                <Group gap={8} wrap="wrap">
                  {state.running ? (
                    <Loader size={16} type="dots" />
                  ) : (
                    <IconAlertTriangle size={16} />
                  )}
                  <Badge color="blue" variant="light" radius="sm" size="lg">
                    {phaseLabel(state.phase)}
                  </Badge>
                  <Text size="sm">{state.phaseMessage || "正在准备…"}</Text>
                </Group>
                <Group gap="md">
                  <Text size="xs" c="dimmed">
                    已运行 {fmtNum(elapsed, 0)}s
                  </Text>
                  <Text size="xs" c="dimmed">
                    日志 {state.logs.length} 行
                  </Text>
                </Group>
              </Group>
              <Progress value={100} striped animated size="sm" mt="xs" color="blue" />
            </Paper>
          )}

          {state.logs.length > 0 && (
            <ScanLogPane lines={state.logs} dropped={state.dropped} />
          )}

          {state.result && (
            <>
              <Group justify="space-between" gap="xs" wrap="wrap">
                <Text size="xs" c="dimmed">
                  扫描时间 {state.result.timestamp ?? "—"} · 耗时{" "}
                  {fmtNum(state.result.elapsed_s ?? elapsed, 1)}s · 候选 {ranking.length} 只
                  {state.result.saved_path ? ` · 已保存 ${state.result.saved_path}` : ""}
                </Text>
                <Button size="xs" variant="subtle" color="gray" onClick={reset}>
                  清空结果
                </Button>
              </Group>
              <SectorPanels up={up} down={down} />
              <ScanResultTable
                rows={rows}
                total={ranking.length}
                dragonCount={dragonCount}
                onlyDragons={onlyDragons}
                onOnlyDragonsChange={setOnlyDragons}
              />
              {report.trim() !== "" && <ReportPanel text={report} />}
            </>
          )}

          {!state.running && !state.result && !state.error && (
            <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />}>
              <Text size="sm">
                点「开始扫榜」会走完整流程 Phase A→F（板块排行 → 候选筛选 → 连板高度 →
                并发加载 → 五维打分 → 输出持久化），一般 40~80 秒。收盘前会被交易时段拦截，
                测试时勾选「强制」。
              </Text>
            </Alert>
          )}
        </Stack>
      </Tabs.Panel>

      <Tabs.Panel value="indicator" pt="md">
        <MarketIndicatorsPanel />
      </Tabs.Panel>

      <Tabs.Panel value="board" pt="md">
        <BoardPanel />
      </Tabs.Panel>

      <Tabs.Panel value="reversal" pt="md">
        <ReversalPanel />
      </Tabs.Panel>
    </Tabs>
  );
}
