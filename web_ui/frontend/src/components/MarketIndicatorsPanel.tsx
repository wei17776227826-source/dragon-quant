import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Anchor,
  Badge,
  Button,
  Group,
  Paper,
  SimpleGrid,
  Stack,
  Text,
} from "@mantine/core";
import { IconAlertTriangle, IconRefresh } from "@tabler/icons-react";
import { fetchGlobal, fetchIndicators, type GlobalMood, type IndicatorSource, type MarketIndicators } from "../api";
import { GlobalRows } from "./GlobalMoodBadge";
import { fmtNum, fmtPct, pnlColor } from "../utils";

/** 卡片外壳：标题 + 右上角提示 + 内容 + 底部「数据源 / 失败原因」。 */
function Card({
  title,
  hint,
  ok,
  error,
  source,
  children,
}: {
  title: string;
  hint?: string;
  ok: boolean;
  error?: string;
  source?: IndicatorSource;
  children: React.ReactNode;
}) {
  return (
    <Paper withBorder radius="md" p="sm" h="100%">
      <Stack gap={6} justify="space-between" h="100%">
        <div>
          <Group gap={6} align="baseline" wrap="nowrap">
            <Text size="sm" fw={600}>
              {title}
            </Text>
            {hint && (
              <Text size="xs" c="dimmed" style={{ whiteSpace: "nowrap" }}>
                {hint}
              </Text>
            )}
          </Group>
          {ok ? (
            <Stack gap={4} mt="xs">
              {children}
            </Stack>
          ) : (
            <Group gap={4} mt="xs" align="flex-start" wrap="nowrap">
              <IconAlertTriangle size={14} color="var(--mantine-color-orange-4)" />
              <Text size="xs" c="orange.4" style={{ wordBreak: "break-word" }}>
                {error || "获取失败"}
              </Text>
            </Group>
          )}
        </div>
        {ok && source && (
          <Anchor href={source.url} target="_blank" rel="noreferrer" size="xs" c="dimmed">
            数据源：{source.name}
          </Anchor>
        )}
      </Stack>
    </Paper>
  );
}

/** 一行「名称 —— 数值」：用于指数与涨停统计。 */
function StatRow({ label, value, color }: { label: string; value: string; color?: string }) {
  return (
    <Group justify="space-between" gap="xs" wrap="nowrap">
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text size="sm" fw={600} c={color} style={{ fontVariantNumeric: "tabular-nums" }}>
        {value}
      </Text>
    </Group>
  );
}

/**
 * 市场指标面板（扫榜页「市场指标」页签）。
 *
 * 数据来自后端 `GET /api/indicators`（腾讯指数 / 东财涨停池 / 新浪 VIX）。
 * 刷新是手动的：后端有 60 秒缓存，避免反复打接口被 WAF 盯上。
 * 每张卡片独立降级 —— 某个源挂了只让那张卡变红，不影响其它卡。
 */
export function MarketIndicatorsPanel() {
  const [data, setData] = useState<MarketIndicators | null>(null);
  const [globalMood, setGlobalMood] = useState<GlobalMood | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async (force: boolean) => {
    setLoading(true);
    setError(null);
    // 外围情绪独立取：它挂了不影响 A 股这几张卡
    void fetchGlobal(force).then(setGlobalMood).catch(() => setGlobalMood(null));
    try {
      setData(await fetchIndicators(force));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(false);
  }, [load]);

  const indices = data?.indices;
  const vix = data?.vix;
  const limitUp = data?.limit_up;

  return (
    <Stack gap="md">
      <Group justify="space-between" align="center" gap="xs" wrap="wrap">
        <Group gap={8} wrap="wrap" align="center">
          <Text size="sm" fw={600}>
            市场指标
          </Text>
          {data?.as_of && (
            <Badge variant="light" radius="sm">
              行情时间 {data.as_of}
            </Badge>
          )}
          {data?.cached && (
            <Badge color="gray" variant="light" radius="sm">
              缓存
            </Badge>
          )}
        </Group>
        <Group gap="xs" align="center">
          <Text size="xs" c="dimmed">
            抓取于 {data?.fetched_at ?? "—"}
          </Text>
          <Button
            size="xs"
            variant="light"
            leftSection={<IconRefresh size={14} />}
            loading={loading}
            onClick={() => void load(true)}
          >
            刷新
          </Button>
        </Group>
      </Group>

      {error && (
        <Alert color="red" variant="light" title="市场指标获取失败" icon={<IconAlertTriangle size={16} />}>
          <Text size="sm">{error}</Text>
        </Alert>
      )}

      <SimpleGrid cols={{ base: 1, sm: 2, xl: 4 }} spacing="md">
        <Card
          title="指数"
          hint={indices?.ok ? undefined : "获取失败"}
          ok={Boolean(indices?.ok)}
          error={indices?.error}
          source={indices?.source}
        >
          {(indices?.items ?? []).map((it) => (
            <Group key={it.code} justify="space-between" gap="xs" wrap="nowrap">
              <Text size="xs" c="dimmed" style={{ whiteSpace: "nowrap" }}>
                {it.name}
              </Text>
              <Group gap={6} wrap="nowrap">
                <Text size="sm" fw={600} style={{ fontVariantNumeric: "tabular-nums" }}>
                  {fmtNum(it.price, 2)}
                </Text>
                <Text size="xs" fw={600} c={pnlColor(it.pct)} style={{ fontVariantNumeric: "tabular-nums" }}>
                  {fmtPct(it.pct)}
                </Text>
              </Group>
            </Group>
          ))}
          <Text size="xs" c="dimmed" mt={2}>
            成交额：{" "}
            {(indices?.items ?? [])
              .map((i) => `${i.name.replace("指数", "").replace("成指", "")} ${fmtNum(i.amount_yi, 0)}亿`)
              .join(" · ")}
          </Text>
        </Card>

        <Card
          title="两市成交额"
          hint="上证 + 深证"
          ok={Boolean(indices?.ok)}
          error={indices?.error}
          source={indices?.source}
        >
          <Text size="xl" fw={700} style={{ fontVariantNumeric: "tabular-nums" }}>
            {fmtNum(indices?.amount_total_yi, 0)} <Text span size="sm" c="dimmed">亿元</Text>
          </Text>
          {(indices?.items ?? [])
            .filter((i) => i.code === "000001" || i.code === "399001")
            .map((i) => (
              <StatRow key={i.code} label={i.name} value={`${fmtNum(i.amount_yi, 0)} 亿`} />
            ))}
          <Text size="xs" c="dimmed">
            创业板指是深市子集，不计入合计
          </Text>
        </Card>

        <Card
          title="涨停情绪"
          hint={limitUp?.date}
          ok={Boolean(limitUp?.ok)}
          error={limitUp?.error}
          source={limitUp?.source}
        >
          <Group gap="lg" align="baseline">
            <div>
              <Text size="xl" fw={700} c="red.4" style={{ fontVariantNumeric: "tabular-nums" }}>
                {limitUp?.count ?? "—"}
              </Text>
              <Text size="xs" c="dimmed">
                涨停家数
              </Text>
            </div>
            <div>
              <Text size="xl" fw={700} style={{ fontVariantNumeric: "tabular-nums" }}>
                {limitUp?.max_board ?? "—"}
              </Text>
              <Text size="xs" c="dimmed">
                最高板
              </Text>
            </div>
          </Group>
          <StatRow label="连板（≥2 板）" value={`${limitUp?.multi_board ?? "—"} 只`} />
          <StatRow label="最早封板" value={limitUp?.earliest_seal || "—"} />
        </Card>

        <Card
          title="VIX 恐慌指数"
          hint={vix?.data_time}
          ok={Boolean(vix?.ok)}
          error={vix?.error}
          source={vix?.source}
        >
          <Text size="xl" fw={700} c={pnlColor(vix?.pct)} style={{ fontVariantNumeric: "tabular-nums" }}>
            {fmtNum(vix?.value, 2)}
          </Text>
          <StatRow
            label="涨跌"
            value={`${fmtNum(vix?.chg, 2)}（${fmtPct(vix?.pct)}）`}
            color={pnlColor(vix?.pct)}
          />
        </Card>

        <Card
          title="外围情绪"
          hint={globalMood ? `${globalMood.label} · 加权 ${globalMood.weighted_pct ?? "—"}%` : undefined}
          ok={Boolean(globalMood?.ok)}
          error={globalMood?.error ?? undefined}
          source={globalMood?.sources?.tencent}
        >
          <GlobalRows mood={globalMood} />
        </Card>
      </SimpleGrid>

      <Text size="xs" c="dimmed">
        口径：指数/成交额来自腾讯财经（带行情时间，非交易日显示最近交易日）；涨停家数来自东财涨停池；
        VIX 来自新浪财经；外围情绪 = 纳指30% + 道指15% + 标普15% + 日经15% + 韩国KOSPI10% + 恒生15%
        的加权涨跌幅（缺失指数剔除并归一化权重）。涨跌家数（AD Ratio）与 TRIN 暂未接入 ——
        板块口径会重叠、全市场逐股要 50+ 次请求，宁可少一个指标也不报假数。
      </Text>
    </Stack>
  );
}
