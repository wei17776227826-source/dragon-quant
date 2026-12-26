import { useEffect, useRef, useState } from "react";
import { Checkbox, Group, Paper, Text } from "@mantine/core";
import { IconTerminal2 } from "@tabler/icons-react";

interface Props {
  lines: string[];
  /** 因行数上限被丢弃的行数 */
  dropped?: number;
  maxHeight?: number;
}

/**
 * 运行日志窗格：整块渲染成单个 `<pre>` 文本节点。
 * 逐行 `<div>` 在 2000 行时会明显拖慢长任务页面，而日志不需要逐行样式。
 */
export function ScanLogPane({ lines, dropped = 0, maxHeight = 320 }: Props) {
  const ref = useRef<HTMLPreElement | null>(null);
  const [autoScroll, setAutoScroll] = useState(true);
  const text = lines.join("\n");

  useEffect(() => {
    const el = ref.current;
    if (!el || !autoScroll) return;
    el.scrollTop = el.scrollHeight;
  }, [text, autoScroll]);

  return (
    <Paper withBorder radius="md" p="xs">
      <Group justify="space-between" gap="xs" mb={6} wrap="nowrap">
        <Group gap={6} wrap="nowrap">
          <IconTerminal2 size={14} />
          <Text size="sm" fw={600}>
            运行日志
          </Text>
          <Text size="xs" c="dimmed" style={{ whiteSpace: "nowrap" }}>
            {lines.length} 行{dropped > 0 ? `（已省略前 ${dropped} 行）` : ""}
          </Text>
        </Group>
        <Checkbox
          size="xs"
          label="自动滚动"
          checked={autoScroll}
          onChange={(e) => setAutoScroll(e.currentTarget.checked)}
        />
      </Group>
      <pre
        ref={ref}
        onScroll={(e) => {
          const el = e.currentTarget;
          const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
          if (atBottom !== autoScroll) setAutoScroll(atBottom);
        }}
        style={{
          margin: 0,
          padding: 8,
          maxHeight,
          overflow: "auto",
          borderRadius: 6,
          background: "rgba(127, 127, 127, 0.12)",
          fontSize: 11,
          lineHeight: 1.5,
          whiteSpace: "pre-wrap",
          wordBreak: "break-word",
        }}
      >
        {text || "（暂无日志）"}
      </pre>
    </Paper>
  );
}
