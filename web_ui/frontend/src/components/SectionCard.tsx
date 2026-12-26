import type { ReactNode } from "react";
import { Group, Paper, Stack, Text } from "@mantine/core";

interface Props {
  title: string;
  /** 标题右侧的说明文字 */
  hint?: ReactNode;
  /** 右上角操作区（按钮/开关） */
  actions?: ReactNode;
  children: ReactNode;
  /** 贴边内容（如表格）时不加内边距 */
  flush?: boolean;
}

/** 页面里的分区卡片：统一标题排版 + 窄屏自动换行。 */
export function SectionCard({ title, hint, actions, children, flush = false }: Props) {
  return (
    <Paper withBorder radius="md" p="sm">
      <Stack gap="xs">
        <Group justify="space-between" align="center" gap="xs" wrap="wrap">
          <Group gap={8} wrap="wrap" align="baseline">
            <Text size="sm" fw={600}>
              {title}
            </Text>
            {hint != null && (
              <Text size="xs" c="dimmed">
                {hint}
              </Text>
            )}
          </Group>
          {actions}
        </Group>
        <div style={flush ? { margin: "0 -12px -12px" } : undefined}>{children}</div>
      </Stack>
    </Paper>
  );
}
