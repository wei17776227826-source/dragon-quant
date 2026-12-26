import type { ReactNode } from "react";
import { Center, Loader, Paper, Table, Text } from "@mantine/core";

export interface Column<T> {
  /** 列的唯一键 */
  key: string;
  label: string;
  /** 单元格内容 */
  render: (row: T, index: number) => ReactNode;
  /** 数字列靠右；文本默认靠左 */
  align?: "left" | "right" | "center";
  /** 是否不换行（默认不换行，表格整体横向滚动） */
  nowrap?: boolean;
}

interface Props<T> {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T, index: number) => string;
  /** 空数据时的提示文案 */
  empty?: string;
  loading?: boolean;
  /** 小于该宽度时表格横向滚动（手机 390px 下务必给足） */
  minWidth?: number;
  /** 行高亮色，返回 undefined 表示用默认 */
  rowColor?: (row: T) => string | undefined;
  /** 行背景色（如止盈/止损告警行），返回 undefined 表示用默认 */
  rowBackground?: (row: T) => string | undefined;
  maxHeight?: number;
}

/**
 * 通用数据表：Mantine `Table.ScrollContainer` 保证窄屏横向滚动，
 * 不给任何固定 px 宽度，所以 390px 手机上不会撑破页面。
 */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  empty = "暂无数据",
  loading = false,
  minWidth = 640,
  rowColor,
  rowBackground,
  maxHeight,
}: Props<T>) {
  return (
    <Paper withBorder radius="md" style={{ overflow: "hidden" }}>
      <Table.ScrollContainer minWidth={minWidth} maxHeight={maxHeight}>
        <Table highlightOnHover stickyHeader verticalSpacing="xs" fz="sm">
          <Table.Thead>
            <Table.Tr>
              {columns.map((c) => (
                <Table.Th
                  key={c.key}
                  style={{ whiteSpace: "nowrap", textAlign: c.align ?? "left" }}
                >
                  {c.label}
                </Table.Th>
              ))}
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.length > 0 ? (
              rows.map((row, i) => (
                <Table.Tr
                  key={rowKey(row, i)}
                  c={rowColor?.(row)}
                  style={{ backgroundColor: rowBackground?.(row) }}
                >
                  {columns.map((c) => (
                    <Table.Td
                      key={c.key}
                      style={{
                        textAlign: c.align ?? "left",
                        whiteSpace: c.nowrap === false ? "normal" : "nowrap",
                      }}
                    >
                      {c.render(row, i)}
                    </Table.Td>
                  ))}
                </Table.Tr>
              ))
            ) : (
              <Table.Tr>
                <Table.Td colSpan={columns.length}>
                  <Center py={28}>
                    {loading ? (
                      <Loader size="sm" type="dots" />
                    ) : (
                      <Text size="sm" c="dimmed">
                        {empty}
                      </Text>
                    )}
                  </Center>
                </Table.Td>
              </Table.Tr>
            )}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Paper>
  );
}
