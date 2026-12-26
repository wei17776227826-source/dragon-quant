import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Group,
  Modal,
  NumberInput,
  Paper,
  Progress,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Text,
  TextInput,
  ThemeIcon,
} from "@mantine/core";
import {
  IconAlertTriangle,
  IconDatabase,
  IconInfoCircle,
  IconRefresh,
  IconTrash,
} from "@tabler/icons-react";
import {
  clearStorage,
  fetchStorageSize,
  fetchStorageStatus,
  type StorageClearResult,
  type StorageClearTarget,
  type StorageSize,
  type StorageStatus,
} from "../api";
import { errText, fmtInt } from "../utils";
import { DataTable, type Column } from "./DataTable";
import { SectionCard } from "./SectionCard";

const DIR_LABELS: Record<string, string> = {
  cookies: "Cookie（cookies/）",
  cache: "行情缓存（cache/）",
  logs: "日志（logs/）",
  results: "扫榜结果（results/）",
  shared: "共享数据（shared/）",
};

/** 每个清理目标的中文名、确认词与说明。 */
const TARGETS: Record<
  StorageClearTarget,
  { label: string; word: string; desc: string }
> = {
  all: {
    label: "清空全部",
    word: "清空全部",
    desc: "删除 Cookie、缓存、日志、结果、共享数据里的全部文件（数据库文件不在其中）。",
  },
  cache: {
    label: "清缓存",
    word: "确认清缓存",
    desc: "只删 cache/ 下的行情缓存，下次扫榜会重新拉取（变慢但数据更新）。",
  },
  results: {
    label: "清结果（按天数）",
    word: "确认清结果",
    desc: "删除 results/ 下 N 天前的扫榜报告文件（数据库里的记录不受影响）。",
  },
  logs: {
    label: "清日志文件（按天数）",
    word: "确认清日志",
    desc: "删除 logs/ 下 N 天前的文件；SQLite 里的结构化日志要用「日志」页的清理功能。",
  },
};

interface DirRow {
  key: string;
  label: string;
  path: string;
  exists: boolean;
  files: number;
  bytes: number;
  size: string;
}

export function StoragePage() {
  const [status, setStatus] = useState<StorageStatus | null>(null);
  const [size, setSize] = useState<StorageSize | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [target, setTarget] = useState<StorageClearTarget>("all");
  const [days, setDays] = useState(7);
  const [word, setWord] = useState("");
  const [open, setOpen] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [cleared, setCleared] = useState<StorageClearResult | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [s, z] = await Promise.all([fetchStorageStatus(), fetchStorageSize()]);
      setStatus(s);
      setSize(z);
    } catch (e) {
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const dirs = useMemo<DirRow[]>(() => {
    if (!status) return [];
    return (["cookies", "cache", "logs", "results", "shared"] as const).map((k) => {
      const d = status[k];
      return {
        key: k,
        label: DIR_LABELS[k] ?? k,
        path: d.path,
        exists: d.exists,
        files: d.files,
        bytes: d.bytes,
        size: d.size,
      };
    });
  }, [status]);

  const columns = useMemo<Column<DirRow>[]>(
    () => [
      { key: "label", label: "目录", render: (r) => <Text size="sm">{r.label}</Text> },
      {
        key: "path",
        label: "路径",
        nowrap: false,
        render: (r) => (
          <Text size="xs" ff="monospace" style={{ wordBreak: "break-all", minWidth: 220 }}>
            {r.path}
          </Text>
        ),
      },
      {
        key: "exists",
        label: "存在",
        align: "center",
        render: (r) =>
          r.exists ? (
            <Badge size="sm" radius="sm" color="teal" variant="light">
              是
            </Badge>
          ) : (
            <Badge size="sm" radius="sm" color="gray" variant="light">
              否
            </Badge>
          ),
      },
      { key: "files", label: "文件数", align: "right", render: (r) => fmtInt(r.files) },
      { key: "size", label: "占用", align: "right", render: (r) => r.size },
      { key: "bytes", label: "字节", align: "right", render: (r) => fmtInt(r.bytes) },
    ],
    []
  );

  const totalBytes = size?.total_bytes ?? 0;
  const maxBytes = useMemo(
    () => Math.max(1, ...Object.values(size?.by_dir ?? {}).map((v) => v)),
    [size]
  );

  const needWord = TARGETS[target].word;
  const wordOk = word.trim() === needWord;
  const isAll = target === "all";
  const usesDays = target === "results" || target === "logs";

  const doClear = useCallback(async () => {
    setClearing(true);
    setError(null);
    try {
      const r = await clearStorage(target, usesDays ? days : undefined);
      setCleared(r);
      setOpen(false);
      setWord("");
      await load();
    } catch (e) {
      setError(errText(e));
    } finally {
      setClearing(false);
    }
  }, [days, load, target, usesDays]);

  return (
    <Stack gap="md">
      <SectionCard
        title="存储状态"
        hint={status ? `数据目录 ${status.data_dir}` : "读取中…"}
        actions={
          <Button
            size="xs"
            variant="subtle"
            color="gray"
            leftSection={<IconRefresh size={14} />}
            loading={loading}
            onClick={() => void load()}
          >
            刷新
          </Button>
        }
      >
        <Stack gap="sm">
          <Group gap="xs" wrap="wrap" align="center">
            <ThemeIcon variant="light" size="md">
              <IconDatabase size={16} />
            </ThemeIcon>
            <Text size="sm" fw={600}>
              总占用 {size?.total ?? "—"}
            </Text>
            <Text size="xs" c="dimmed">
              {fmtInt(totalBytes)} 字节（不含 SQLite 数据库文件本身）
            </Text>
          </Group>
          <Text size="xs" c="dimmed">
            目录解析：DQ_DATA_DIR 未设置时落到 %APPDATA%\dragon-quant；
            网页版启动脚本会注入工作区那份数据目录。
          </Text>
        </Stack>
      </SectionCard>

      {error && (
        <Alert variant="light" color="red" icon={<IconAlertTriangle size={16} />} title="存储操作失败">
          <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
            {error}
          </Text>
        </Alert>
      )}

      <DataTable
        columns={columns}
        rows={dirs}
        rowKey={(r) => r.key}
        loading={loading}
        minWidth={780}
        empty="暂无目录信息"
      />

      {size && Object.keys(size.by_dir).length > 0 && (
        <SectionCard title="各目录占用占比" hint="按字节数等比展示">
          <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="sm">
            {Object.entries(size.by_dir).map(([k, v]) => (
              <Paper key={k} withBorder radius="sm" p="xs">
                <Group justify="space-between" gap="xs" mb={4}>
                  <Text size="xs">{DIR_LABELS[k] ?? k}</Text>
                  <Text size="xs" c="dimmed">
                    {fmtInt(v)} 字节
                  </Text>
                </Group>
                <Progress
                  value={totalBytes > 0 ? (v / maxBytes) * 100 : 0}
                  size="sm"
                  radius="sm"
                  color={v > 0 ? "blue" : "gray"}
                />
              </Paper>
            ))}
          </SimpleGrid>
        </SectionCard>
      )}

      <SectionCard title="清理存储" hint="破坏性操作：需要先选目标、再输入确认词">
        <Stack gap="sm">
          <Alert variant="light" color="red" icon={<IconAlertTriangle size={16} />} title="不可撤销">
            <Text size="sm">
              清理会直接删除磁盘文件，没有回收站。Cookie 被清掉后需要重新登录/粘贴，
              缓存被清掉后下次扫榜会明显变慢。
            </Text>
          </Alert>

          <SegmentedControl
            size="xs"
            fullWidth
            value={target}
            onChange={(v) => {
              setTarget(v as StorageClearTarget);
              setWord("");
            }}
            data={[
              { value: "all", label: "清空全部" },
              { value: "cache", label: "清缓存" },
              { value: "results", label: "清结果" },
              { value: "logs", label: "清日志文件" },
            ]}
          />

          <Text size="xs" c="dimmed">
            {TARGETS[target].desc}
          </Text>

          <Group gap="sm" align="flex-end" wrap="wrap">
            {usesDays && (
              <NumberInput
                size="xs"
                label="保留最近天数"
                description="更早的会被删除"
                w={{ base: "100%", sm: 160 }}
                min={0}
                max={3650}
                clampBehavior="strict"
                value={days}
                onChange={(v) => setDays(typeof v === "number" ? v : days)}
              />
            )}
            <Button
              size="xs"
              color="red"
              variant="light"
              leftSection={<IconTrash size={14} />}
              onClick={() => {
                setWord("");
                setOpen(true);
              }}
            >
              {TARGETS[target].label}…
            </Button>
          </Group>

          {cleared && (
            <Alert variant="light" color="teal" title="清理完成">
              <pre
                style={{
                  margin: 0,
                  fontSize: 11,
                  lineHeight: 1.5,
                  whiteSpace: "pre-wrap",
                  wordBreak: "break-all",
                }}
              >
                {JSON.stringify(cleared, null, 2)}
              </pre>
            </Alert>
          )}
        </Stack>
      </SectionCard>

      <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />}>
        <Text size="xs">
          这里只清磁盘目录，「日志」页的清理针对 SQLite 里的 scan_logs 表，两者互不影响。
          清理全部也不会删除 dragon.db。
        </Text>
      </Alert>

      <Modal
        opened={open}
        onClose={() => setOpen(false)}
        title={`二次确认：${TARGETS[target].label}`}
        centered
        size="md"
      >
        <Stack gap="sm">
          <Alert variant="light" color="red" icon={<IconAlertTriangle size={16} />}>
            <Text size="sm">{TARGETS[target].desc}</Text>
          </Alert>
          {usesDays && (
            <Text size="sm">
              将删除 {days} 天前的文件。
            </Text>
          )}
          <Text size="sm">
            请在下面输入 <strong>{needWord}</strong> 以确认：
          </Text>
          <TextInput
            size="sm"
            placeholder={needWord}
            value={word}
            onChange={(e) => setWord(e.currentTarget.value)}
            autoFocus
          />
          <Group justify="flex-end" gap="xs">
            <Button size="sm" variant="default" onClick={() => setOpen(false)}>
              取消
            </Button>
            <Button
              size="sm"
              color="red"
              disabled={!wordOk || clearing}
              loading={clearing}
              onClick={() => void doClear()}
            >
              {isAll ? "确认清空全部" : "确认清理"}
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Stack>
  );
}
