import { Badge, Card, Group, SimpleGrid, Text, ThemeIcon, Tooltip } from "@mantine/core";
import { IconTrendingDown, IconTrendingUp } from "@tabler/icons-react";
import type { SectorItem } from "../api";
import { fmtPct } from "../utils";

function SectorCard({
  title,
  color,
  icon,
  items,
}: {
  title: string;
  color: string;
  icon: React.ReactNode;
  items: SectorItem[];
}) {
  return (
    <Card withBorder radius="md" padding="sm">
      <Group gap={6} mb={8} wrap="nowrap">
        <ThemeIcon color={color} variant="light" size="sm">
          {icon}
        </ThemeIcon>
        <Text size="sm" fw={600}>
          {title}
        </Text>
        <Text size="xs" c="dimmed">
          {items.length} 个
        </Text>
      </Group>
      {items.length === 0 ? (
        <Text size="xs" c="dimmed">
          （无数据）
        </Text>
      ) : (
        <Group gap={6}>
          {items.map((s) => (
            <Tooltip key={s.code} label={`板块代码 ${s.code}`} withArrow>
              <Badge
                variant="light"
                radius="sm"
                size="md"
                color={(s.pct ?? 0) >= 0 ? "red" : "teal"}
              >
                {s.name} {fmtPct(s.pct)}
              </Badge>
            </Tooltip>
          ))}
        </Group>
      )}
    </Card>
  );
}

/** 扫榜结果里的领涨/领跌板块（同花顺行业板块涨跌幅榜）。 */
export function SectorPanels({ up, down }: { up: SectorItem[]; down: SectorItem[] }) {
  return (
    <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="sm">
      <SectorCard
        title="领涨板块"
        color="red"
        icon={<IconTrendingUp size={14} />}
        items={up}
      />
      <SectorCard
        title="领跌板块"
        color="teal"
        icon={<IconTrendingDown size={14} />}
        items={down}
      />
    </SimpleGrid>
  );
}
