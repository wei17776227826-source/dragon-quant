import { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert,
  Anchor,
  Badge,
  Button,
  Group,
  Paper,
  ScrollArea,
  SegmentedControl,
  Stack,
  Switch,
  Table,
  Text,
  Tooltip,
} from "@mantine/core";
import { IconAlertTriangle, IconPlayerPlay, IconRefresh, IconRosette } from "@tabler/icons-react";
import { fetchBoard, type BoardMode, type BoardResult, type BoardRow } from "../api";
import { GlobalMoodBadge } from "./GlobalMoodBadge";
import { fmtNum, fmtPct, pnlColor } from "../utils";

const MODE_LABEL: Record<BoardMode, string> = { fast: "实时", deep: "深度校验" };

const TEMP_COLOR: Record<string, string> = {
  hot: "red", warm: "yellow", cold: "blue", unknown: "gray",
};

/** 三态条件标记：true→✓ / false→✗ / null→待校验。 */
function Mark({ ok, title }: { ok: boolean | null | undefined; title?: string }) {
  if (ok === true) return <Text span c="teal.4" fw={600}>✓</Text>;
  if (ok === false) return <Text span c="red.4" fw={600}>✗</Text>;
  return (
    <Tooltip label={title || "需要深度校验"} withArrow>
      <Text span c="dimmed">—</Text>
    </Tooltip>
  );
}

/** 颜色标记：ST / 20cm / 北交所。 */
function Flags({ r }: { r: BoardRow }) {
  return (
    <Group gap={3} wrap="nowrap">
      {r.is_st && <Badge size="xs" color="red" variant="light">ST</Badge>}
      {r.is_20cm && <Badge size="xs" color="orange" variant="light">20cm</Badge>}
      {r.is_bj && <Badge size="xs" color="grape" variant="light">北交</Badge>}
    </Group>
  );
}

/**
 * 首板打板页签：通道A（触板瞬间五条件）+ 通道B（炸板回封）。
 *
 * 数据来自 `GET /api/board`（东财涨幅榜 + 涨停池 + 腾讯分时/日K）。
 * 规则见 `dragon_quant/board_scan.py` 顶部注释。**只读展示，不推送不下载。**
 */
export function BoardPanel() {
  const [mode, setMode] = useState<BoardMode>("fast");
  const [data, setData] = useState<BoardResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [auto, setAuto] = useState(false);
  const [onlyPass, setOnlyPass] = useState(false);
  const [onlySealed, setOnlySealed] = useState(false);
  const timer = useRef<number | null>(null);

  const load = useCallback(async (m: BoardMode, force: boolean) => {
    setLoading(true);
    setError(null);
    try {
      setData(await fetchBoard(m, force));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(mode, false);
  }, [load, mode]);

  // 自动刷新：只在扫描时段内开启，且用 fast 模式（deep 太慢）
  useEffect(() => {
    if (timer.current) window.clearInterval(timer.current);
    timer.current = null;
    const inside = data?.window?.inside ?? false;
    if (auto && inside) {
      timer.current = window.setInterval(() => void load("fast", true), 30_000);
    }
    return () => {
      if (timer.current) window.clearInterval(timer.current);
    };
  }, [auto, data?.window?.inside, load]);

  const rows = (data?.rows ?? []).filter(
    (r) => (!onlyPass || r.a_all_pass) && (!onlySealed || r.sealed),
  );
  const passed = (data?.rows ?? []).filter((r) => r.a_all_pass);
  const channelB = (data?.rows ?? []).filter((r) => r.channel === "B");
  const temp = data?.temperature;
  const counts = data?.counts;

  return (
    <Stack gap="md">
      {/* 顶部：温度 / 时段 / 模式 / 刷新 */}
      <Group justify="space-between" align="center" gap="xs" wrap="wrap">
        <Group gap={8} wrap="wrap" align="center">
          <Text size="sm" fw={600}>首板打板</Text>
          {temp && (
            <Tooltip label={temp.note} multiline w={280} withArrow>
              <Badge color={TEMP_COLOR[temp.band] || "gray"} variant="light" radius="sm">
                温度 {temp.label}
                {temp.prev_limit_up != null ? `（昨日涨停 ${temp.prev_limit_up} 家）` : ""}
              </Badge>
            </Tooltip>
          )}
          <Badge color={data?.window?.inside ? "teal" : "gray"} variant="light" radius="sm">
            {data?.window?.inside ? `扫描中 ${data?.window?.now}` : "非扫描时段"}
          </Badge>
          <GlobalMoodBadge mood={data?.global} showAdvice />
          {counts && (
            <Text size="xs" c="dimmed">
              触板 {counts.touched} · 排除 {counts.excluded} · 候选 {counts.candidates} · 展示 {counts.shown}
              {data?.mode === "deep" ? ` · 已深度校验 ${counts.deep_checked}` : ""}
            </Text>
          )}
        </Group>
        <Group gap="xs" align="center">
          <SegmentedControl
            size="xs"
            value={mode}
            onChange={(v) => setMode(v as BoardMode)}
            data={[
              { label: MODE_LABEL.fast, value: "fast" },
              { label: MODE_LABEL.deep, value: "deep" },
            ]}
          />
          <Switch
            size="xs"
            label="30s 自动"
            checked={auto}
            disabled={!data?.window?.inside}
            onChange={(e) => setAuto(e.currentTarget.checked)}
          />
          <Button
            size="xs"
            variant="light"
            leftSection={<IconRefresh size={14} />}
            loading={loading}
            onClick={() => void load(mode, true)}
          >
            刷新
          </Button>
        </Group>
      </Group>

      {error && (
        <Alert color="red" variant="light" title="首板打板获取失败" icon={<IconAlertTriangle size={16} />}>
          <Text size="sm">{error}</Text>
        </Alert>
      )}
      {data?.degraded && (
        <Alert color="orange" variant="light" title="数据降级" icon={<IconAlertTriangle size={16} />}>
          <Text size="sm">{data.degraded}</Text>
        </Alert>
      )}
      {data?.mode === "fast" && (data?.rows.length ?? 0) > 0 && (
        <Alert color="blue" variant="light" icon={<IconPlayerPlay size={16} />}>
          <Text size="sm">
            实时层只算了 ①②⑤（市值/低位/时间）；<b>③放量、④触板前成交额、通道B回封</b> 需要分时数据，
            切到「深度校验」才会补算（前 {data?.deep_limit} 只，约 7~20 秒）。
          </Text>
        </Alert>
      )}

      {/* 仓位纪律 */}
      <Paper withBorder radius="md" p="xs">
        <Group gap="md" wrap="wrap" align="center">
          <Group gap={6} wrap="nowrap">
            <IconRosette size={14} />
            <Text size="xs" fw={600}>仓位纪律</Text>
          </Group>
          <Text size="xs" c="dimmed">每日 ≤2 只 · 单票 ≤10% · 副档(≥70亿)减半 · 优先级 精选 &gt; 稳健 &gt; 副档 &gt; B</Text>
          {passed.length > 0 && (
            <Text size="xs" c="teal.4">
              满足全条件：{passed.slice(0, 2).map((r) => `${r.name}(${r.code})`).join("、")}
            </Text>
          )}
          {passed.length === 0 && data?.mode === "deep" && (
            <Text size="xs" c="dimmed">本轮没有全条件通过的票（正常，打板本就稀疏）</Text>
          )}
        </Group>
      </Paper>

      {/* 筛选 */}
      <Group gap="lg" wrap="wrap">
        <Switch size="xs" label="只看 A 全条件通过" checked={onlyPass} onChange={(e) => setOnlyPass(e.currentTarget.checked)} />
        <Switch size="xs" label="只看已封住" checked={onlySealed} onChange={(e) => setOnlySealed(e.currentTarget.checked)} />
        <Text size="xs" c="dimmed">
          通道B（炸板回封）本轮 {channelB.length} 只
          {channelB.length ? `：${channelB.slice(0, 3).map((r) => r.name).join("、")}` : ""}
        </Text>
        {data?.cached && <Badge size="xs" color="gray" variant="light">缓存</Badge>}
        <Text size="xs" c="dimmed">抓取于 {data?.fetched_at ?? "—"}</Text>
      </Group>

      <Paper withBorder radius="md" style={{ overflow: "hidden" }}>
        <ScrollArea>
          <Table highlightOnHover withTableBorder verticalSpacing="xs" fz="xs" miw={1280}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>代码 / 名称</Table.Th>
                <Table.Th>板块</Table.Th>
                <Table.Th ta="right">涨幅</Table.Th>
                <Table.Th ta="right">现价 / 涨停价</Table.Th>
                <Table.Th>状态</Table.Th>
                <Table.Th>触板时间</Table.Th>
                <Table.Th ta="right">流通市值</Table.Th>
                <Table.Th ta="right">5日涨幅</Table.Th>
                <Table.Th ta="center">②低位</Table.Th>
                <Table.Th ta="center">③放量</Table.Th>
                <Table.Th ta="center">④前额</Table.Th>
                <Table.Th>通道</Table.Th>
                <Table.Th>诚实成交</Table.Th>
                <Table.Th>优先级</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.length === 0 ? (
                <Table.Tr>
                  <Table.Td colSpan={14}>
                    <Text ta="center" c="dimmed" py={28}>
                      {data ? "本轮没有符合条件的候选" : "加载中…"}
                    </Text>
                  </Table.Td>
                </Table.Tr>
              ) : (
                rows.map((r) => (
                  <Table.Tr key={r.code}>
                    <Table.Td>
                      <Group gap={6} wrap="nowrap">
                        <Text size="xs" ff="monospace">{r.code}</Text>
                        <Text size="xs" fw={600}>{r.name}</Text>
                        <Flags r={r} />
                      </Group>
                    </Table.Td>
                    <Table.Td><Text size="xs" c="dimmed">{r.sector || "—"}</Text></Table.Td>
                    <Table.Td ta="right">
                      <Text size="xs" fw={600} c={pnlColor(r.pct)}>{fmtPct(r.pct)}</Text>
                    </Table.Td>
                    <Table.Td ta="right">
                      <Text size="xs" ff="monospace">{fmtNum(r.price, 2)} / {fmtNum(r.limit_price, 2)}</Text>
                    </Table.Td>
                    <Table.Td>
                      {r.sealed
                        ? <Badge size="xs" color="red" variant="filled" radius="sm">封住</Badge>
                        : <Badge size="xs" color="gray" variant="light" radius="sm">炸板</Badge>}
                    </Table.Td>
                    <Table.Td><Text size="xs">{r.first_touch || "—"}</Text></Table.Td>
                    <Table.Td ta="right">
                      <Text size="xs">{r.float_cap_yi != null ? `${fmtNum(r.float_cap_yi, 0)}亿` : "—"}</Text>
                      <Text size="xs" c={r.cap.tier === "main" ? "teal.4" : "orange.4"}>{r.cap.label}</Text>
                    </Table.Td>
                    <Table.Td ta="right">
                      <Text size="xs" c={pnlColor(r.fived_pct)}>{fmtPct(r.fived_pct)}</Text>
                    </Table.Td>
                    <Table.Td ta="center">
                      <Tooltip label={r.low?.why || "需深度校验"} withArrow multiline w={240}>
                        <span><Mark ok={r.low?.ok ?? null} /></span>
                      </Tooltip>
                    </Table.Td>
                    <Table.Td ta="center">
                      <Tooltip
                        label={r.vol_ratio != null ? `量比 ${r.vol_ratio}（≤3 通过）` : (r.note || "需深度校验")}
                        withArrow multiline w={220}
                      >
                        <span><Mark ok={r.check_vol ?? null} title={r.note} /></span>
                      </Tooltip>
                    </Table.Td>
                    <Table.Td ta="center">
                      <Tooltip
                        label={r.pre_cum_amount != null
                          ? `${fmtNum(r.pre_cum_amount / 1e8, 3)} 亿（≤1 亿通过）`
                          : "需深度校验"}
                        withArrow
                      >
                        <span><Mark ok={r.check_pre_amount ?? null} title={r.note} /></span>
                      </Tooltip>
                    </Table.Td>
                    <Table.Td>
                      <Badge size="xs" color={r.channel === "B" ? "violet" : "blue"} variant="light" radius="sm">
                        {r.channel || "A"}
                      </Badge>
                      {r.b_note && (
                        <Text size="xs" c="dimmed" style={{ maxWidth: 160, whiteSpace: "normal" }}>{r.b_note}</Text>
                      )}
                    </Table.Td>
                    <Table.Td>
                      <Text size="xs" c={r.fill.tradable === false ? "orange.4" : undefined}>
                        {r.fill.reason}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Text size="xs">{r.tier.label}</Text>
                      {r.a_all_pass && <Badge size="xs" color="teal" variant="light">全过</Badge>}
                      {r.deep_error && (
                        <Text size="xs" c="orange.4" style={{ maxWidth: 150, whiteSpace: "normal" }}>
                          {r.deep_error}
                        </Text>
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))
              )}
            </Table.Tbody>
          </Table>
        </ScrollArea>
      </Paper>

      <Group gap="md" wrap="wrap">
        {Object.entries(data?.sources ?? {}).map(([k, s]) => (
          <Anchor key={k} href={s.url} target="_blank" rel="noreferrer" size="xs" c="dimmed">
            数据源·{s.name}
          </Anchor>
        ))}
        <Text size="xs" c="dimmed">
          规则：前置排除 ST/退市/科创板；①流通市值≤50亿主档、50~70亿否决、≥70亿副档减半；
          ②近5日涨幅≤0 或 距20日高点≥8%；③触板bar量≤前均量3倍；④触板前累计成交额≤1亿；
          ⑤≤10:30 稳健、13:00-14:30 精选、&gt;14:30 禁打；B 通道浅破板≤3%+换手&lt;8%+回封≤14:00。
        </Text>
      </Group>
    </Stack>
  );
}
