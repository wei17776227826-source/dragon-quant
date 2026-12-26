import { Badge, Group, Text, Tooltip } from "@mantine/core";
import { IconWorld } from "@tabler/icons-react";
import type { GlobalMood } from "../api";
import { fmtPct, pnlColor } from "../utils";

export const GLOBAL_COLOR: Record<string, string> = {
  hot: "red",
  warm: "orange",
  neutral: "gray",
  cool: "blue",
  ice: "cyan",
  unknown: "gray",
};

/**
 * 外围情绪徽标 —— 美股/日经/韩国KOSPI/恒生的加权温度。
 * 悬停可看每个指数的涨跌与**数据时间**（美股那条是隔夜收盘，必须标明）。
 */
export function GlobalMoodBadge({
  mood,
  showAdvice = false,
}: {
  mood?: GlobalMood | null;
  showAdvice?: boolean;
}) {
  if (!mood || mood.band === "unknown") {
    return (
      <Badge color="gray" variant="light" radius="sm" leftSection={<IconWorld size={11} />}>
        外围 未知
      </Badge>
    );
  }
  const label = (
    <Group gap={4} wrap="nowrap">
      <IconWorld size={11} />
      <span>
        外围 {mood.label}
        {mood.weighted_pct != null ? ` ${mood.weighted_pct > 0 ? "+" : ""}${mood.weighted_pct}%` : ""}
      </span>
    </Group>
  );
  return (
    <Tooltip
      multiline
      w={330}
      withArrow
      label={
        <div>
          {mood.rows.map((r) => (
            <div key={r.key} style={{ fontSize: 11 }}>
              {r.name}：{r.pct != null ? `${r.pct > 0 ? "+" : ""}${r.pct}%` : "—"}
              {r.data_time ? `（${r.data_time}）` : ""}
            </div>
          ))}
          <div style={{ fontSize: 11, marginTop: 4, opacity: 0.85 }}>
            上涨 {mood.up_count}/{mood.total} · 覆盖权重 {(mood.coverage * 100).toFixed(0)}%
          </div>
          {showAdvice && mood.advice && (
            <div style={{ fontSize: 11, marginTop: 4 }}>{mood.advice}</div>
          )}
        </div>
      }
    >
      <Badge color={GLOBAL_COLOR[mood.band] || "gray"} variant="light" radius="sm">
        {label}
      </Badge>
    </Tooltip>
  );
}

/** 外围 6 个指数的小表格（用于市场指标页的卡片）。 */
export function GlobalRows({ mood }: { mood?: GlobalMood | null }) {
  if (!mood) return <Text size="xs" c="dimmed">外围数据取不到</Text>;
  return (
    <div>
      {mood.rows.map((r) => (
        <Group key={r.key} justify="space-between" gap={8} wrap="nowrap" mt={2}>
          <Text size="xs" c="dimmed" style={{ flex: "0 0 72px" }}>{r.name}</Text>
          <Text size="xs" ta="right" style={{ flex: 1 }} ff="monospace">
            {r.price != null ? r.price.toLocaleString() : "—"}
          </Text>
          <Text size="xs" ta="right" fw={600} c={pnlColor(r.pct)} style={{ flex: "0 0 62px" }}>
            {fmtPct(r.pct)}
          </Text>
        </Group>
      ))}
      <Text size="xs" c="dimmed" mt={6}>
        美股为隔夜收盘；日经/韩国为当日 14:30 收盘。
      </Text>
    </div>
  );
}
