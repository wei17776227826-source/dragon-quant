import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Group,
  Modal,
  NumberInput,
  Paper,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
  TextInput,
} from "@mantine/core";
import {
  IconAlertTriangle,
  IconInfoCircle,
  IconRefresh,
  IconTrash,
} from "@tabler/icons-react";
import {
  clearLogs,
  fetchLogsList,
  fetchLogsQuery,
  fetchLogsSummary,
  fetchLogsTail,
  type LogClearResult,
  type LogEntry,
  type LogFolder,
  type LogQuery,
  type LogSummary,
} from "../api";
import { errText, fmtStamp, normalizeDate } from "../utils";
import { DataTable, type Column } from "./DataTable";
import { SectionCard } from "./SectionCard";

const LEVEL_COLORS: Record<string, string> = {
  error: "red",
  warn: "yellow",
  warning: "yellow",
  info: "blue",
  debug: "gray",
};

function levelBadge(level: string | undefined) {
  if (!level) return <Text size="xs" c="dimmed">—</Text>;
  return (
    <Badge size="sm" radius="sm" variant="light" color={LEVEL_COLORS[level] ?? "gray"}>
      {level}
    </Badge>
  );
}

function tsOf(entry: LogEntry): string {
  const raw = entry.ts ?? entry.timestamp;
  if (raw == null) return "—";
  if (typeof raw === "string") return raw;
  // 日志 ts 可能是 epoch 秒（time.time()）也可能是毫秒
  return fmtStamp(raw);
}

/** 用「时间 + 级别 + 类别 + 前 40 字」拼一个稳定 key（日志没有主键）。 */
function logKey(e: LogEntry, i: number): string {
  return `${String(e.ts ?? e.timestamp ?? "")}-${e.level ?? ""}-${e.category ?? ""}-${String(
    e.message ?? ""
  ).slice(0, 40)}-${i}`;
}

const LOG_COLUMNS: Column<LogEntry>[] = [
  { key: "ts", label: "时间", render: (e) => <Text size="xs">{tsOf(e)}</Text> },
  { key: "level", label: "级别", render: (e) => levelBadge(e.level) },
  {
    key: "category",
    label: "类别",
    render: (e) => (
      <Text size="xs" ff="monospace">
        {e.category || "—"}
      </Text>
    ),
  },
  {
    key: "code",
    label: "代码",
    render: (e) => (
      <Text size="xs" ff="monospace">
        {e.code || "—"}
      </Text>
    ),
  },
  {
    key: "message",
    label: "内容",
    nowrap: false,
    render: (e) => (
      <Text size="xs" style={{ whiteSpace: "pre-wrap", wordBreak: "break-word", minWidth: 220 }}>
        {e.message || "—"}
      </Text>
    ),
  },
];

const FOLDER_COLUMNS: Column<LogFolder>[] = [
  {
    key: "scan_id",
    label: "批次 scan_id",
    render: (f) => (
      <Text size="xs" ff="monospace">
        {f.scan_id}
      </Text>
    ),
  },
  {
    key: "entries",
    label: "条数",
    align: "right",
    render: (f) => <Text size="xs">{typeof f.entries === "number" ? f.entries : "—"}</Text>,
  },
  {
    key: "first_ts",
    label: "起始",
    render: (f) => <Text size="xs">{fmtStamp(typeof f.first_ts === "number" ? f.first_ts : null)}</Text>,
  },
  {
    key: "last_ts",
    label: "结束",
    render: (f) => <Text size="xs">{fmtStamp(typeof f.last_ts === "number" ? f.last_ts : null)}</Text>,
  },
];

export function LogsPage() {
  const [source, setSource] = useState("v2");
  const [tab, setTab] = useState<string | null>("tail");

  // 尾部
  const [tailLines, setTailLines] = useState(50);
  const [tailLogs, setTailLogs] = useState<LogEntry[]>([]);

  // 条件查询
  const [date, setDate] = useState("");
  const [category, setCategory] = useState("");
  const [level, setLevel] = useState("");
  const [code, setCode] = useState("");
  const [tailCount, setTailCount] = useState(200);
  const [queryLogs, setQueryLogs] = useState<LogEntry[]>([]);

  // 摘要 / 列表
  const [summary, setSummary] = useState<LogSummary | null>(null);
  const [folders, setFolders] = useState<LogFolder[]>([]);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // 清理
  const [clearOpen, setClearOpen] = useState(false);
  const [clearDays, setClearDays] = useState(7);
  const [clearResult, setClearResult] = useState<LogClearResult | null>(null);
  const [clearing, setClearing] = useState(false);

  const loadTail = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setTailLogs(await fetchLogsTail(tailLines, source));
    } catch (e) {
      setTailLogs([]);
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, [source, tailLines]);

  const loadQuery = useCallback(async () => {
    setLoading(true);
    setError(null);
    const q: LogQuery = {
      date: date.trim() ? normalizeDate(date) : undefined,
      category: category.trim() || undefined,
      level: level || undefined,
      code: code.trim() || undefined,
      tail: tailCount,
      source,
    };
    try {
      setQueryLogs(await fetchLogsQuery(q));
    } catch (e) {
      setQueryLogs([]);
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, [category, code, date, level, source, tailCount]);

  const loadSummary = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setSummary(await fetchLogsSummary(date.trim() ? normalizeDate(date) : undefined, source));
    } catch (e) {
      setSummary(null);
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, [date, source]);

  const loadFolders = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setFolders(await fetchLogsList(source));
    } catch (e) {
      setFolders([]);
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, [source]);

  // 首屏加载「最近日志」
  useEffect(() => {
    void loadTail();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const onTab = useCallback(
    (v: string | null) => {
      setTab(v);
      setError(null);
      if (v === "query") void loadQuery();
      else if (v === "summary") {
        void loadSummary();
        void loadFolders();
      }
    },
    [loadFolders, loadQuery, loadSummary]
  );

  const doClear = useCallback(async () => {
    setClearing(true);
    setError(null);
    try {
      const r = await clearLogs(clearDays, source);
      setClearResult(r);
      setClearOpen(false);
      await loadTail();
    } catch (e) {
      setError(errText(e));
    } finally {
      setClearing(false);
    }
  }, [clearDays, loadTail, source]);

  const sourceSelect = (
    <Select
      size="xs"
      label="日志体系"
      w={{ base: "100%", sm: 150 }}
      data={[
        { value: "v2", label: "v2（当前）" },
        { value: "v1", label: "v1（历史）" },
      ]}
      value={source}
      onChange={(v) => setSource(v ?? "v2")}
      allowDeselect={false}
    />
  );

  const summaryRows = useMemo(() => {
    if (!summary) return [];
    const out: { key: string; value: string }[] = [];
    if (summary.error) out.push({ key: "提示", value: summary.error });
    if (summary.scan_id) out.push({ key: "scan_id", value: summary.scan_id });
    if (summary.total_entries != null) out.push({ key: "日志条数", value: String(summary.total_entries) });
    if (summary.error_count != null) out.push({ key: "错误数", value: String(summary.error_count) });
    if (summary.scorer_count != null) out.push({ key: "评分类日志", value: String(summary.scorer_count) });
    for (const [k, v] of Object.entries(summary.phases ?? {})) {
      out.push({ key: `阶段 ${k}`, value: v });
    }
    for (const [k, v] of Object.entries(summary.api_stats ?? {})) {
      out.push({ key: `接口 ${k}`, value: typeof v === "string" ? v : JSON.stringify(v) });
    }
    return out;
  }, [summary]);

  return (
    <Stack gap="md">
      <SectionCard
        title="运行日志"
        hint="结构化日志存在 SQLite scan_logs_v2 表里，不是文件"
        actions={
          <Group gap="xs" wrap="nowrap">
            {sourceSelect}
            <Button
              size="xs"
              variant="subtle"
              color="gray"
              leftSection={<IconRefresh size={14} />}
              loading={loading}
              onClick={() => {
                if (tab === "query") void loadQuery();
                else if (tab === "summary") {
                  void loadSummary();
                  void loadFolders();
                } else void loadTail();
              }}
            >
              刷新
            </Button>
          </Group>
        }
      >
        <Tabs value={tab} onChange={onTab} keepMounted={false}>
          <Tabs.List>
            <Tabs.Tab value="tail">最近日志</Tabs.Tab>
            <Tabs.Tab value="query">条件查询</Tabs.Tab>
            <Tabs.Tab value="summary">摘要 / 批次列表</Tabs.Tab>
            <Tabs.Tab value="clear">清理</Tabs.Tab>
          </Tabs.List>

          <Tabs.Panel value="tail" pt="sm">
            <Stack gap="sm">
              <Group gap="sm" align="flex-end" wrap="wrap">
                <NumberInput
                  size="xs"
                  label="条数"
                  w={{ base: "100%", sm: 110 }}
                  min={1}
                  max={2000}
                  clampBehavior="strict"
                  value={tailLines}
                  onChange={(v) => setTailLines(typeof v === "number" ? v : tailLines)}
                />
                <Button size="xs" onClick={() => void loadTail()} loading={loading}>
                  读取最近日志
                </Button>
              </Group>
              <DataTable
                columns={LOG_COLUMNS}
                rows={tailLogs}
                rowKey={logKey}
                loading={loading}
                minWidth={820}
                maxHeight={560}
                empty="暂无日志（还没有跑过扫榜，或该体系下没有记录）"
              />
            </Stack>
          </Tabs.Panel>

          <Tabs.Panel value="query" pt="sm">
            <Stack gap="sm">
              <Group gap="sm" align="flex-end" wrap="wrap">
                <TextInput
                  size="xs"
                  label="日期"
                  description="YYYYMMDD"
                  w={{ base: "100%", sm: 150 }}
                  value={date}
                  onChange={(e) => setDate(e.currentTarget.value)}
                />
                <TextInput
                  size="xs"
                  label="类别"
                  description="如 phase / api / scorer:drive"
                  w={{ base: "100%", sm: 200 }}
                  value={category}
                  onChange={(e) => setCategory(e.currentTarget.value)}
                />
                <Select
                  size="xs"
                  label="级别"
                  w={{ base: "100%", sm: 130 }}
                  data={[
                    { value: "", label: "全部" },
                    { value: "info", label: "info" },
                    { value: "warn", label: "warn" },
                    { value: "error", label: "error" },
                  ]}
                  value={level}
                  onChange={(v) => setLevel(v ?? "")}
                  allowDeselect={false}
                />
                <TextInput
                  size="xs"
                  label="股票代码"
                  w={{ base: "100%", sm: 130 }}
                  value={code}
                  onChange={(e) => setCode(e.currentTarget.value)}
                />
                <NumberInput
                  size="xs"
                  label="最多条数"
                  w={{ base: "100%", sm: 120 }}
                  min={1}
                  max={2000}
                  clampBehavior="strict"
                  value={tailCount}
                  onChange={(v) => setTailCount(typeof v === "number" ? v : tailCount)}
                />
                <Button size="xs" onClick={() => void loadQuery()} loading={loading}>
                  查询
                </Button>
              </Group>
              <Text size="xs" c="dimmed">
                日期留空 = 不限日期（全表按时间倒序取前 N 条）；填了日期会先按日期前缀定位到那一批
                scan_id。
              </Text>
              <DataTable
                columns={LOG_COLUMNS}
                rows={queryLogs}
                rowKey={logKey}
                loading={loading}
                minWidth={820}
                maxHeight={560}
                empty="没有匹配的日志"
              />
            </Stack>
          </Tabs.Panel>

          <Tabs.Panel value="summary" pt="sm">
            <Stack gap="sm">
              <Group gap="sm" align="flex-end" wrap="wrap">
                <TextInput
                  size="xs"
                  label="日期"
                  description="留空 = 最新一批"
                  w={{ base: "100%", sm: 160 }}
                  value={date}
                  onChange={(e) => setDate(e.currentTarget.value)}
                />
                <Button
                  size="xs"
                  loading={loading}
                  onClick={() => {
                    void loadSummary();
                    void loadFolders();
                  }}
                >
                  读取摘要
                </Button>
              </Group>

              {summary && summary.error && (
                <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />}>
                  <Text size="sm">后端：{summary.error}（没有跑过扫榜就没有日志，属正常）</Text>
                </Alert>
              )}

              {summaryRows.length > 0 && (
                <SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }} spacing="xs">
                  {summaryRows.map((r) => (
                    <Paper key={r.key} withBorder radius="sm" p="xs">
                      <Text size="xs" c="dimmed">
                        {r.key}
                      </Text>
                      <Text size="sm" style={{ wordBreak: "break-all" }}>
                        {r.value}
                      </Text>
                    </Paper>
                  ))}
                </SimpleGrid>
              )}

              <Text size="sm" fw={600}>
                批次列表（{folders.length}）
              </Text>
              <DataTable
                columns={FOLDER_COLUMNS}
                rows={folders}
                rowKey={(f) => f.scan_id}
                loading={loading}
                minWidth={640}
                empty="暂无批次"
              />
            </Stack>
          </Tabs.Panel>

          <Tabs.Panel value="clear" pt="sm">
            <Stack gap="sm">
              <Alert variant="light" color="red" icon={<IconAlertTriangle size={16} />} title="破坏性操作">
                <Text size="sm">
                  清理会<strong>永久删除</strong> SQLite 里 {source} 体系 N 天前的日志记录，无法撤销。
                  清理前请确认不再需要这些排查依据。
                </Text>
              </Alert>
              <Group gap="sm" align="flex-end" wrap="wrap">
                <NumberInput
                  size="xs"
                  label="保留最近天数"
                  description="更早的会被删除"
                  w={{ base: "100%", sm: 160 }}
                  min={0}
                  max={3650}
                  clampBehavior="strict"
                  value={clearDays}
                  onChange={(v) => setClearDays(typeof v === "number" ? v : clearDays)}
                />
                <Button
                  size="xs"
                  color="red"
                  variant="light"
                  leftSection={<IconTrash size={14} />}
                  onClick={() => setClearOpen(true)}
                >
                  清理日志…
                </Button>
              </Group>

              {clearResult && (
                <Alert variant="light" color="teal" title="清理完成">
                  <Text size="sm">
                    删除 {clearResult.cleared} 条，保留 {clearResult.kept < 0 ? "未统计" : clearResult.kept} 条，
                    移除文件 {clearResult.files_removed.length} 个（日志已改为 SQLite 存储，files_removed 恒为空数组）。
                  </Text>
                </Alert>
              )}
            </Stack>
          </Tabs.Panel>
        </Tabs>
      </SectionCard>

      {error && (
        <Alert variant="light" color="red" icon={<IconAlertTriangle size={16} />} title="日志操作失败">
          <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
            {error}
          </Text>
        </Alert>
      )}

      <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />}>
        <Text size="xs">
          「文件日志」是这个项目的旧形态；现在 logging/query.py 全部走 SQLite 的 scan_logs_v2
          表，所以「批次列表」返回的是 scan_id 而不是磁盘目录。
        </Text>
      </Alert>

      <Modal
        opened={clearOpen}
        onClose={() => setClearOpen(false)}
        title="确认清理日志"
        centered
        size="md"
      >
        <Stack gap="sm">
          <Text size="sm">
            即将删除 <strong>{source}</strong> 体系中 {clearDays} 天前的全部日志记录。此操作不可撤销。
          </Text>
          <Table withTableBorder>
            <Table.Tbody>
              <Table.Tr>
                <Table.Td>日志体系</Table.Td>
                <Table.Td>{source}</Table.Td>
              </Table.Tr>
              <Table.Tr>
                <Table.Td>保留天数</Table.Td>
                <Table.Td>{clearDays} 天</Table.Td>
              </Table.Tr>
            </Table.Tbody>
          </Table>
          <Group justify="flex-end" gap="xs">
            <Button size="sm" variant="default" onClick={() => setClearOpen(false)}>
              取消
            </Button>
            <Button
              size="sm"
              color="red"
              loading={clearing}
              onClick={() => void doClear()}
            >
              确认清理
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Stack>
  );
}
