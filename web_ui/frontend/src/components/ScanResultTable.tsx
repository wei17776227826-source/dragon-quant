import { useMemo, useState } from "react";
import {
  Badge,
  Checkbox,
  Group,
  Paper,
  Table,
  Text,
  Tooltip,
} from "@mantine/core";
import { IconChevronDown, IconChevronUp } from "@tabler/icons-react";
import type { DimensionKey, RankingRow } from "../api";
import { fmtNum } from "../utils";

type DimSortKey = `dim:${DimensionKey}`;

type SortKey =
  | "code"
  | "name"
  | "composite_score"
  | "is_true_dragon"
  | "board_count"
  | DimSortKey
  | "primary_sector_name"
  | "reject_reason";

interface Col {
  key: SortKey;
  label: string;
  hint: string;
}

const DIMS: { key: DimensionKey; label: string; hint: string }[] = [
  { key: "drive", label: "带动", hint: "带动性 30%：封板最早 / 带动板块 / 板块共鸣" },
  { key: "leadership", label: "领涨", hint: "领涨性 25%：连板最多 / 5 日涨幅分位" },
  { key: "anti_drop", label: "抗跌", hint: "抗跌性 15%：大盘 + 板块双基准（横盘稳住 / 率先起飞）" },
  { key: "liquidity", label: "流动", hint: "流动性 20%：换手充沛度 / 封板质量" },
  { key: "absorption", label: "承接", hint: "资金承接 10%：跨板块虹吸（不参与一票否决）" },
];

const COLUMNS: Col[] = [
  { key: "code", label: "代码", hint: "股票代码" },
  { key: "name", label: "名称", hint: "股票名称与概念" },
  { key: "composite_score", label: "综合分", hint: "五维门槛 + 加权聚合总分" },
  { key: "is_true_dragon", label: "真龙", hint: "四大特征全部过门槛才是真龙" },
  { key: "board_count", label: "连板", hint: "连续涨停天数" },
  ...DIMS.map((d) => ({
    key: `dim:${d.key}` as SortKey,
    label: d.label,
    hint: d.hint,
  })),
  { key: "primary_sector_name", label: "板块", hint: "主要带动板块" },
  { key: "reject_reason", label: "否决原因", hint: "未过门槛的维度" },
];

function dimScore(row: RankingRow, key: DimSortKey): number | null {
  const dim = key.slice(4) as DimensionKey;
  const score = row.dimensions?.[dim]?.score;
  return typeof score === "number" ? score : null;
}

function sortValue(row: RankingRow, key: SortKey): string | number {
  if (key.startsWith("dim:")) return dimScore(row, key as DimSortKey) ?? -1;
  switch (key) {
    case "code":
      return row.code ?? "";
    case "name":
      return row.name ?? "";
    case "composite_score":
      return row.composite_score ?? -1;
    case "is_true_dragon":
      return row.is_true_dragon ? 1 : 0;
    case "board_count":
      return row.board_count ?? -1;
    case "primary_sector_name":
      return row.primary_sector_name || row.primary_sector || "";
    case "reject_reason":
      return row.reject_reason ?? "";
    default:
      return 0;
  }
}

interface Props {
  rows: RankingRow[];
  /** 候选池总数（未过滤前） */
  total: number;
  /** 候选池里真龙数量 */
  dragonCount: number;
  onlyDragons: boolean;
  onOnlyDragonsChange: (v: boolean) => void;
}

/** 扫榜结果表：可排序，默认综合分降序；小屏横向滚动。 */
export function ScanResultTable({
  rows,
  total,
  dragonCount,
  onlyDragons,
  onOnlyDragonsChange,
}: Props) {
  const [sort, setSort] = useState<{ by: SortKey; dir: "asc" | "desc" }>({
    by: "composite_score",
    dir: "desc",
  });

  const sorted = useMemo(() => {
    const arr = [...rows];
    const { by, dir } = sort;
    arr.sort((a, b) => {
      const va = sortValue(a, by);
      const vb = sortValue(b, by);
      let cmp: number;
      if (typeof va === "string" || typeof vb === "string") {
        cmp = String(va).localeCompare(String(vb), "zh-Hans-CN");
      } else {
        cmp = va - vb;
      }
      if (cmp !== 0) return dir === "asc" ? cmp : -cmp;
      return (b.composite_score ?? 0) - (a.composite_score ?? 0);
    });
    return arr;
  }, [rows, sort]);

  const onSort = (by: SortKey) =>
    setSort((prev) => ({
      by,
      dir: prev.by === by && prev.dir === "desc" ? "asc" : "desc",
    }));

  const renderHeader = (col: Col) => {
    const active = sort.by === col.key;
    return (
      <Table.Th
        key={col.key}
        style={{ cursor: "pointer", whiteSpace: "nowrap" }}
        onClick={() => onSort(col.key)}
        c={active ? "blue" : undefined}
      >
        <Tooltip label={col.hint} withArrow multiline w={260} openDelay={300}>
          <Group gap={2} wrap="nowrap">
            {col.label}
            {active &&
              (sort.dir === "asc" ? (
                <IconChevronUp size={12} />
              ) : (
                <IconChevronDown size={12} />
              ))}
          </Group>
        </Tooltip>
      </Table.Th>
    );
  };

  const renderRow = (r: RankingRow) => {
    const score = r.composite_score;
    const concepts = (r.concepts ?? []).slice(0, 2).join(" · ");
    return (
      <Table.Tr key={r.code}>
        <Table.Td>
          <Text size="sm" ff="monospace">
            {r.code}
          </Text>
        </Table.Td>
        <Table.Td>
          <Text size="sm">{r.name}</Text>
          {concepts && (
            <Text size="xs" c="dimmed">
              {concepts}
            </Text>
          )}
        </Table.Td>
        <Table.Td>
          <Text
            span
            fw={700}
            c={
              score == null
                ? "dimmed"
                : score >= 80
                  ? "red.4"
                  : score >= 60
                    ? "orange.4"
                    : undefined
            }
          >
            {fmtNum(score, 1)}
          </Text>
        </Table.Td>
        <Table.Td>
          {r.is_true_dragon == null ? (
            "—"
          ) : r.is_true_dragon ? (
            <Badge color="red" variant="filled" radius="sm">
              🐉 真龙
            </Badge>
          ) : (
            <Badge color="gray" variant="light" radius="sm">
              ✗
            </Badge>
          )}
        </Table.Td>
        <Table.Td>{r.board_count ?? "—"}</Table.Td>
        {DIMS.map((d) => {
          const s = dimScore(r, `dim:${d.key}` as DimSortKey);
          return (
            <Table.Td key={d.key}>
              <Text span c={s != null && s < 40 ? "dimmed" : undefined}>
                {fmtNum(s, 1)}
              </Text>
            </Table.Td>
          );
        })}
        <Table.Td>
          <Text size="sm">{r.primary_sector_name || r.primary_sector || "—"}</Text>
        </Table.Td>
        <Table.Td>
          {r.reject_reason ? (
            <Text size="xs" c="orange.4" style={{ maxWidth: 240, whiteSpace: "normal" }}>
              {r.reject_reason}
            </Text>
          ) : (
            "—"
          )}
        </Table.Td>
      </Table.Tr>
    );
  };

  return (
    <Paper withBorder radius="md" style={{ overflow: "hidden" }}>
      <Group justify="space-between" gap="xs" wrap="wrap" p="sm" pb={4}>
        <Group gap="xs" wrap="wrap">
          <Text size="sm" fw={600}>
            扫榜结果
          </Text>
          <Badge color="red" variant="light" radius="sm">
            {dragonCount} 真龙
          </Badge>
          <Text size="xs" c="dimmed">
            候选 {total} 只{onlyDragons ? `，当前显示 ${sorted.length} 只` : ""}
          </Text>
        </Group>
        <Checkbox
          size="xs"
          label="只看真龙"
          checked={onlyDragons}
          onChange={(e) => onOnlyDragonsChange(e.currentTarget.checked)}
        />
      </Group>

      <Table.ScrollContainer minWidth={1020}>
        <Table highlightOnHover stickyHeader verticalSpacing="xs">
          <Table.Thead>
            <Table.Tr>{COLUMNS.map(renderHeader)}</Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {sorted.length > 0 ? (
              sorted.map(renderRow)
            ) : (
              <Table.Tr>
                <Table.Td colSpan={COLUMNS.length}>
                  <Text ta="center" c="dimmed" py={32}>
                    {onlyDragons ? "本轮没有真龙" : "暂无评分结果"}
                  </Text>
                </Table.Td>
              </Table.Tr>
            )}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Paper>
  );
}
