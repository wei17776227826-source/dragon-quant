import {
  Button,
  Checkbox,
  Group,
  NumberInput,
  Paper,
  Tooltip,
} from "@mantine/core";
import { IconPlayerPlay } from "@tabler/icons-react";
import type { ScanParams } from "../api";

interface Props {
  value: ScanParams;
  onChange: (patch: Partial<ScanParams>) => void;
  running: boolean;
  onStart: () => void;
}

/** NumberInput 清空时会给 ""，这里保持上一个合法值。 */
function toInt(v: number | string, fallback: number): number {
  const n = typeof v === "number" ? v : Number(String(v).trim());
  return Number.isFinite(n) ? Math.round(n) : fallback;
}

/** 扫榜参数区：顶 N / 每板块 / 并发 + 强制 / 跳过缓存 + 开始按钮。 */
export function ScanControls({ value, onChange, running, onStart }: Props) {
  return (
    <Paper withBorder radius="md" p="sm">
      <Group gap="sm" align="flex-end" wrap="wrap">
        <NumberInput
          size="xs"
          w={104}
          label="顶 N"
          description="报告输出前 N 只"
          min={1}
          max={200}
          clampBehavior="strict"
          disabled={running}
          value={value.top}
          onChange={(v) => onChange({ top: toInt(v, value.top) })}
        />
        <NumberInput
          size="xs"
          w={104}
          label="每板块"
          description="每板块候选数"
          min={1}
          max={50}
          clampBehavior="strict"
          disabled={running}
          value={value.candidates}
          onChange={(v) => onChange({ candidates: toInt(v, value.candidates) })}
        />
        <NumberInput
          size="xs"
          w={104}
          label="并发"
          description="数据拉取并发"
          min={1}
          max={16}
          clampBehavior="strict"
          disabled={running}
          value={value.workers}
          onChange={(v) => onChange({ workers: toInt(v, value.workers) })}
        />
        <Tooltip
          label="跳过交易时段拦截与数据库结果缓存（盘中测试用）"
          multiline
          w={220}
          withArrow
        >
          <Checkbox
            size="xs"
            label="强制"
            disabled={running}
            checked={value.force}
            onChange={(e) => onChange({ force: e.currentTarget.checked })}
          />
        </Tooltip>
        <Tooltip
          label="忽略 provider 磁盘缓存，强制重新拉取行情（更慢但最新）"
          multiline
          w={230}
          withArrow
        >
          <Checkbox
            size="xs"
            label="跳过缓存"
            disabled={running}
            checked={value.no_cache}
            onChange={(e) => onChange({ no_cache: e.currentTarget.checked })}
          />
        </Tooltip>
        <Button
          leftSection={<IconPlayerPlay size={16} />}
          loading={running}
          disabled={running}
          onClick={onStart}
          ml={{ base: 0, sm: "auto" }}
          fullWidth
          style={{ maxWidth: 200 }}
        >
          {running ? "扫榜中…" : "开始扫榜"}
        </Button>
      </Group>
    </Paper>
  );
}
