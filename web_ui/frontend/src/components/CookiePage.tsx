import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Group,
  Loader,
  Paper,
  Select,
  Stack,
  Table,
  Text,
  Textarea,
} from "@mantine/core";
import {
  IconAlertTriangle,
  IconCheck,
  IconInfoCircle,
  IconRefresh,
  IconRobot,
  IconX,
} from "@tabler/icons-react";
import {
  COOKIE_SOURCES,
  fetchCookieStatus,
  setCookie,
  type CookieSourceKey,
  type CookieStatus,
} from "../api";
import { useCookieFetchJob } from "../hooks/useScanJob";
import { errText } from "../utils";
import { ScanLogPane } from "./ScanLogPane";
import { SectionCard } from "./SectionCard";

const PLACEHOLDER: Record<CookieSourceKey, string> = {
  xq: "xq_a_token=xxxx; xq_is_login=1; u=xxxx;\n（从浏览器开发者工具 Network 里复制整条 Cookie 请求头）",
  em: "qgqp_b_id=xxxx; st_pvi=xxxx; ...\n（东财 push2 域，行情/板块备用链路）",
  em_his: "qgqp_b_id=xxxx; st_pvi=xxxx; ...\n（东财 push2his 域，K 线备用链路）",
};

const FETCH_HINT: Record<string, string> = {
  all: "刷新雪球（默认不刷东财，与 CLI `cookie fetch` 行为一致）",
  xueqiu: "只刷新雪球",
  eastmoney: "刷新东财 push2 + push2his 两个域",
};

function stateBadge(ok: boolean) {
  return ok ? (
    <Badge size="sm" radius="sm" color="teal" variant="light" leftSection={<IconCheck size={12} />}>
      已配置
    </Badge>
  ) : (
    <Badge size="sm" radius="sm" color="red" variant="light" leftSection={<IconX size={12} />}>
      缺失/失效
    </Badge>
  );
}

export function CookiePage() {
  const [status, setStatus] = useState<CookieStatus | null>(null);
  const [source, setSource] = useState<CookieSourceKey>("xq");
  const [text, setText] = useState("");
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [fetchSource, setFetchSource] = useState("all");
  const job = useCookieFetchJob();

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setStatus(await fetchCookieStatus());
    } catch (e) {
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // 自动获取作业结束后刷一次状态（作业本身只回日志，状态要另查）
  useEffect(() => {
    if (job.state.status === "done") void load();
  }, [job.state.status, load]);

  const onSave = useCallback(async () => {
    const raw = text.trim();
    setNotice(null);
    setError(null);
    if (!raw) {
      setError("需要 cookie 字符串（后端会返回 400「需要 cookie 字符串」）");
      return;
    }
    setSaving(true);
    try {
      const r = await setCookie(source, raw);
      setStatus(r.cookies);
      setText("");
      const label = COOKIE_SOURCES.find((s) => s.cli === source)?.label ?? source;
      setNotice(`已保存 ${label}，长度 ${r.length} 字符。`);
    } catch (e) {
      setError(errText(e));
    } finally {
      setSaving(false);
    }
  }, [source, text]);

  const rows = useMemo(
    () =>
      COOKIE_SOURCES.map((s) => ({
        key: s.key,
        label: s.label,
        cli: s.cli,
        state: status ? status[s.key] : null,
      })),
    [status]
  );

  return (
    <Stack gap="md">
      <SectionCard
        title="Cookie 状态"
        hint="扫榜的个股日K/分时硬依赖雪球 Cookie；板块数据走同花顺，无需 Cookie"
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
        {loading && !status ? (
          <Group gap="xs">
            <Loader size="xs" />
            <Text size="sm" c="dimmed">
              读取中…
            </Text>
          </Group>
        ) : (
          <Table.ScrollContainer minWidth={520}>
            <Table highlightOnHover verticalSpacing="xs">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th style={{ whiteSpace: "nowrap" }}>数据源</Table.Th>
                  <Table.Th style={{ whiteSpace: "nowrap" }}>状态</Table.Th>
                  <Table.Th style={{ whiteSpace: "nowrap" }}>长度</Table.Th>
                  <Table.Th style={{ whiteSpace: "nowrap" }}>粘贴对应键名</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {rows.map((r) => (
                  <Table.Tr key={r.key}>
                    <Table.Td>
                      <Text size="sm">{r.label}</Text>
                    </Table.Td>
                    <Table.Td>{r.state ? stateBadge(r.state.ok) : "—"}</Table.Td>
                    <Table.Td>
                      <Text size="sm" ff="monospace">
                        {r.state ? r.state.length : "—"}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Text size="xs" ff="monospace">
                        {r.cli}
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </SectionCard>

      <SectionCard title="手动粘贴 Cookie" hint="浏览器里没法弹 Playwright 登录窗，H5 只提供粘贴">
        <Stack gap="sm">
          <Group gap="sm" align="flex-end" wrap="wrap">
            <Select
              size="xs"
              label="数据源"
              w={{ base: "100%", sm: 240 }}
              data={COOKIE_SOURCES.map((s) => ({ value: s.cli, label: s.label }))}
              value={source}
              onChange={(v) => setSource((v as CookieSourceKey) ?? "xq")}
              allowDeselect={false}
            />
            <Button
              size="xs"
              loading={saving}
              onClick={() => void onSave()}
              fullWidth
              style={{ maxWidth: 160 }}
            >
              保存 Cookie
            </Button>
          </Group>

          <Textarea
            label="Cookie 字符串"
            description="整条粘贴即可，后端会自动解析（支持浏览器导出的表格与 name=value 串）"
            placeholder={PLACEHOLDER[source]}
            minRows={5}
            maxRows={12}
            autosize
            value={text}
            onChange={(e) => setText(e.currentTarget.value)}
            styles={{ input: { fontFamily: "monospace", fontSize: 12 } }}
          />

          <Text size="xs" c="dimmed">
            输入为空点保存会拿到 400「需要 cookie 字符串」；保存成功后会立刻回显上面表格的最新长度。
          </Text>
        </Stack>
      </SectionCard>

      <SectionCard
        title="自动获取 Cookie（后台作业）"
        hint="POST /api/cookie/fetch 返回 202 + job_id，日志走既有作业 SSE"
        actions={
          job.runningJobId && !job.state.running && job.state.jobId !== job.runningJobId ? (
            <Button size="xs" variant="light" onClick={() => job.attach(job.runningJobId ?? "")}>
              接入后台作业
            </Button>
          ) : undefined
        }
      >
        <Stack gap="sm">
          <Alert variant="light" color="yellow" icon={<IconAlertTriangle size={16} />} title="重要提醒">
            <Text size="sm">
              自动获取会<strong>打开真实浏览器</strong>去登录站点，必须在装了 Playwright 的
              桌面环境（有显示器/可交互）上跑；无头服务器、CI 或手机浏览器里调用多半会失败或长时间挂住。
              此时请改用手动粘贴。
            </Text>
          </Alert>

          <Group gap="sm" align="flex-end" wrap="wrap">
            <Select
              size="xs"
              label="刷新范围"
              w={{ base: "100%", sm: 220 }}
              data={[
                { value: "all", label: "全部（实际只刷新雪球）" },
                { value: "xueqiu", label: "只刷雪球" },
                { value: "eastmoney", label: "只刷东财" },
              ]}
              value={fetchSource}
              onChange={(v) => setFetchSource(v ?? "all")}
              allowDeselect={false}
              disabled={job.state.running}
            />
            <Button
              size="xs"
              leftSection={<IconRobot size={14} />}
              loading={job.state.running}
              disabled={job.state.running}
              onClick={() => void job.start({ source: fetchSource })}
            >
              {job.state.running ? "获取中…" : "开始自动获取"}
            </Button>
            {job.state.jobId && (
              <Text size="xs" c="dimmed">
                作业 {job.state.jobId}
                {job.state.phase ? ` · 阶段 ${job.state.phase}` : ""}
              </Text>
            )}
          </Group>

          <Text size="xs" c="dimmed">
            {FETCH_HINT[fetchSource]}
          </Text>

          {job.state.error && (
            <Alert variant="light" color="red" icon={<IconAlertTriangle size={16} />} title="自动获取失败">
              <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
                {job.state.error}
              </Text>
            </Alert>
          )}

          {job.state.status === "done" && !job.state.error && (
            <Alert variant="light" color="teal" icon={<IconCheck size={16} />} title="作业已完成">
              <Text size="sm">
                耗时 {job.state.elapsedS != null ? `${job.state.elapsedS.toFixed(1)}s` : "—"}
                ，上方表格已自动刷新。若雪球仍显示缺失，说明登录态没拿到，请改用手动粘贴。
              </Text>
            </Alert>
          )}

          {job.state.logs.length > 0 && (
            <ScanLogPane lines={job.state.logs} dropped={job.state.dropped} maxHeight={260} />
          )}

          {!job.state.running && job.state.logs.length === 0 && !job.state.error && (
            <Paper withBorder radius="sm" p="xs">
              <Text size="xs" c="dimmed">
                还没有跑过自动获取。作业日志会实时出现在这里。
              </Text>
            </Paper>
          )}
        </Stack>
      </SectionCard>

      {notice && (
        <Alert variant="light" color="teal" withCloseButton onClose={() => setNotice(null)}>
          <Text size="sm">{notice}</Text>
        </Alert>
      )}

      {error && (
        <Alert
          variant="light"
          color="red"
          icon={<IconAlertTriangle size={16} />}
          title="Cookie 操作失败"
          withCloseButton
          onClose={() => setError(null)}
        >
          <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
            {error}
          </Text>
        </Alert>
      )}

      <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />}>
        <Text size="xs" component="div">
          Cookie 文件位置（DQ_DATA_DIR 下）：cookies/xueqiu、cookies/eastmoney、
          cookies/eastmoney_his。雪球 Cookie 有效期几天到数周，返回空/403 时先来这里看状态；
          当前数据目录见「存储」页。
        </Text>
      </Alert>
    </Stack>
  );
}
