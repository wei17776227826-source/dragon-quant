import { useCallback, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Collapse,
  Group,
  Loader,
  NumberInput,
  Paper,
  Progress,
  Select,
  SimpleGrid,
  Stack,
  Text,
  TextInput,
} from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import {
  IconAlertTriangle,
  IconChartHistogram,
  IconChevronDown,
  IconChevronUp,
  IconInfoCircle,
  IconSearch,
} from "@tabler/icons-react";
import { fetchVpa, type VpaFactor, type VpaReport } from "../api";
import { errText, fmtNum } from "../utils";
import { SectionCard } from "./SectionCard";

/** 量价因子信号 → 中文与颜色（signal 取值来自 vpa 引擎：bullish/bearish/neutral）。 */
function signalMeta(signal: string): { label: string; color: string } {
  switch (signal) {
    case "bullish":
      return { label: "看多", color: "red" };
    case "bearish":
      return { label: "看空", color: "teal" };
    case "neutral":
      return { label: "中性", color: "gray" };
    default:
      return { label: signal || "—", color: "gray" };
  }
}

function scoreColor(score: number | null): string {
  if (score == null) return "gray";
  if (score >= 70) return "red";
  if (score >= 55) return "orange";
  if (score >= 45) return "yellow";
  return "teal";
}

function detailsText(details: Record<string, unknown>): string {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(details)) {
    const text =
      typeof v === "number"
        ? fmtNum(v, 2)
        : typeof v === "boolean"
          ? v
            ? "是"
            : "否"
          : String(v ?? "");
    parts.push(`${k}=${text}`);
  }
  return parts.join(" ｜ ");
}

function FactorCard({ factor }: { factor: VpaFactor }) {
  const [open, handlers] = useDisclosure(false);
  const meta = signalMeta(factor.signal);
  return (
    <Paper withBorder radius="md" p="sm">
      <Group justify="space-between" gap="xs" wrap="wrap" align="center">
        <Group gap={6} wrap="wrap" align="center">
          <Text size="sm" fw={600}>
            {factor.title || factor.name}
          </Text>
          <Badge size="sm" radius="sm" color={meta.color} variant="light">
            {meta.label}
          </Badge>
          <Badge size="sm" radius="sm" color={scoreColor(factor.score)} variant="filled">
            {fmtNum(factor.score, 1)}
          </Badge>
        </Group>
        {(factor.evidence.length > 0 || Object.keys(factor.details).length > 0) && (
          <Button
            size="compact-xs"
            variant="subtle"
            onClick={handlers.toggle}
            rightSection={open ? <IconChevronUp size={12} /> : <IconChevronDown size={12} />}
          >
            {open ? "收起依据" : "查看依据"}
          </Button>
        )}
      </Group>

      <Text size="xs" c="dimmed" mt={6} style={{ whiteSpace: "pre-wrap" }}>
        {factor.note || "（无说明）"}
      </Text>

      <Collapse in={open}>
        <Stack gap={4} mt="xs">
          {factor.evidence.map((e, i) => (
            <Text key={i} size="xs" style={{ whiteSpace: "pre-wrap" }}>
              · {e}
            </Text>
          ))}
          {Object.keys(factor.details).length > 0 && (
            <Text size="xs" c="dimmed" style={{ wordBreak: "break-all" }}>
              {detailsText(factor.details)}
            </Text>
          )}
        </Stack>
      </Collapse>
    </Paper>
  );
}

export function VpaPage() {
  const [code, setCode] = useState("600519");
  const [source, setSource] = useState("xueqiu");
  const [days, setDays] = useState(60);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [report, setReport] = useState<VpaReport | null>(null);
  const [elapsed, setElapsed] = useState<number | null>(null);
  const [reportOpen, reportHandlers] = useDisclosure(false);

  const run = useCallback(async () => {
    const c = code.trim();
    setError(null);
    if (!c) {
      setError("请填写股票代码，如 600519");
      return;
    }
    setLoading(true);
    setReport(null);
    const t0 = Date.now();
    try {
      const r = await fetchVpa(c, source, days);
      setReport(r);
    } catch (e) {
      setError(errText(e));
    } finally {
      setElapsed((Date.now() - t0) / 1000);
      setLoading(false);
    }
  }, [code, days, source]);

  const meta = report ? signalMeta(report.signal) : null;

  return (
    <Stack gap="md">
      <SectionCard
        title="量价分析"
        hint="四因子（量额灵敏度 / 趋势量价验证 / 突破放量 / 量价背离）→ 健康度评分"
      >
        <Stack gap="sm">
          <Group gap="sm" align="flex-end" wrap="wrap">
            <TextInput
              size="xs"
              label="股票代码"
              description="如 600519 / 000001"
              w={{ base: "100%", sm: 180 }}
              value={code}
              onChange={(e) => setCode(e.currentTarget.value)}
              disabled={loading}
            />
            <Select
              size="xs"
              label="数据源"
              w={{ base: "100%", sm: 240 }}
              data={[
                { value: "xueqiu", label: "雪球（需 Cookie）" },
                { value: "eastmoney", label: "东财（备用链路）" },
              ]}
              value={source}
              onChange={(v) => setSource(v ?? "xueqiu")}
              allowDeselect={false}
              disabled={loading}
            />
            <NumberInput
              size="xs"
              label="回看天数"
              description="默认 60"
              w={{ base: "100%", sm: 120 }}
              min={20}
              max={250}
              clampBehavior="strict"
              value={days}
              onChange={(v) => setDays(typeof v === "number" ? v : days)}
              disabled={loading}
            />
            <Button
              size="xs"
              leftSection={<IconSearch size={14} />}
              loading={loading}
              onClick={() => void run()}
              fullWidth
              style={{ maxWidth: 170 }}
            >
              开始分析
            </Button>
          </Group>

          {loading && (
            <Alert variant="light" color="blue" icon={<Loader size={16} type="dots" />}>
              <Text size="sm">
                正在拉取 {code} 的历史K线并跑四因子分析，单只通常需要 10~60 秒，请稍候…
              </Text>
            </Alert>
          )}
        </Stack>
      </SectionCard>

      {error && (
        <Alert variant="light" color="red" icon={<IconAlertTriangle size={16} />} title="分析失败">
          <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
            {error}
          </Text>
        </Alert>
      )}

      {report && (
        <>
          <SectionCard
            title={`${report.code} 量价健康度`}
            hint={
              <Group gap={6} wrap="wrap">
                <span>{report.source}</span>
                {report.fallback && (
                  <Badge size="xs" radius="sm" color="yellow" variant="light">
                    降级数据
                  </Badge>
                )}
                {elapsed != null && <span>耗时 {fmtNum(elapsed, 1)}s</span>}
              </Group>
            }
            actions={
              <Badge size="lg" radius="sm" color={meta?.color ?? "gray"} variant="light">
                {meta?.label ?? "—"}
              </Badge>
            }
          >
            <Stack gap="xs">
              <Group gap="md" wrap="wrap" align="baseline">
                <Group gap={6} align="baseline">
                  <Text size="xs" c="dimmed">
                    健康度
                  </Text>
                  <Text size="xl" fw={700} c={scoreColor(report.health_score)}>
                    {fmtNum(report.health_score, 1)}
                  </Text>
                  <Text size="xs" c="dimmed">
                    / 100
                  </Text>
                </Group>
                <Text size="sm">{report.summary}</Text>
              </Group>
              <Progress
                value={Math.max(0, Math.min(100, report.health_score ?? 0))}
                color={scoreColor(report.health_score)}
                size="md"
                radius="sm"
              />
            </Stack>
          </SectionCard>

          <SimpleGrid cols={{ base: 1, md: 2 }} spacing="sm">
            {report.factors.map((f) => (
              <FactorCard key={f.name} factor={f} />
            ))}
          </SimpleGrid>

          {report.report_text.trim() !== "" && (
            <Paper withBorder radius="md" p="sm">
              <Group justify="space-between" gap="xs" wrap="wrap">
                <Group gap={6} wrap="nowrap">
                  <IconChartHistogram size={16} />
                  <Text size="sm" fw={600}>
                    完整文本报告
                  </Text>
                  <Text size="xs" c="dimmed">
                    {report.report_text.split("\n").length} 行
                  </Text>
                </Group>
                <Button
                  size="xs"
                  variant="subtle"
                  onClick={reportHandlers.toggle}
                  rightSection={
                    reportOpen ? <IconChevronUp size={14} /> : <IconChevronDown size={14} />
                  }
                >
                  {reportOpen ? "收起" : "展开"}
                </Button>
              </Group>
              <Collapse in={reportOpen}>
                <pre
                  style={{
                    margin: "8px 0 0",
                    padding: 8,
                    maxHeight: 420,
                    overflow: "auto",
                    borderRadius: 6,
                    background: "rgba(127, 127, 127, 0.12)",
                    fontSize: 12,
                    lineHeight: 1.6,
                    whiteSpace: "pre-wrap",
                    wordBreak: "break-word",
                  }}
                >
                  {report.report_text}
                </pre>
              </Collapse>
            </Paper>
          )}
        </>
      )}

      {!report && !loading && !error && (
        <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />}>
          <Text size="sm">
            量价分析只看价与量（不判断题材），结论用于给龙头候选做二次验证：高位看成交额、低位看成交量，
            突破要放量、背离要警惕。回测流程也会顺带写一份结果进 `vpa_analysis` 表。
          </Text>
        </Alert>
      )}
    </Stack>
  );
}
