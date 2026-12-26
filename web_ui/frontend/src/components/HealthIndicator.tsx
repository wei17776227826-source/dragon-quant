import { useCallback, useEffect, useState } from "react";
import { ActionIcon, Badge, Code, Group, Text, Tooltip } from "@mantine/core";
import {
  IconAlertTriangle,
  IconCheck,
  IconCopy,
  IconRefresh,
} from "@tabler/icons-react";
import { fetchHealth, getToken, type Health } from "../api";
import { errText } from "../utils";

/** 壳层头部的服务状态：版本号 + 局域网地址（手机照着这个地址打开）。 */
export function HealthIndicator() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const load = useCallback(async () => {
    try {
      const h = await fetchHealth();
      setHealth(h);
      setError(null);
    } catch (e) {
      setHealth(null);
      setError(errText(e));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 60000);
    return () => window.clearInterval(timer);
  }, [load]);

  const copy = useCallback(async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      /* 非安全上下文（http 局域网）拿不到剪贴板权限，忽略即可 */
    }
  }, []);

  if (error) {
    return (
      <Group gap={6} wrap="nowrap">
        <Tooltip label={error} multiline w={300} withArrow>
          <Badge
            color="red"
            variant="light"
            radius="sm"
            leftSection={<IconAlertTriangle size={12} />}
          >
            服务未连接
          </Badge>
        </Tooltip>
        <ActionIcon
          size="sm"
          variant="subtle"
          color="gray"
          aria-label="重新检查服务状态"
          onClick={() => void load()}
        >
          <IconRefresh size={14} />
        </ActionIcon>
      </Group>
    );
  }

  if (!health) {
    return (
      <Text size="xs" c="dimmed">
        检查服务…
      </Text>
    );
  }

  const lanUrl = health.lan_url;
  return (
    <Group gap={6} wrap="wrap">
      <Tooltip label={`数据目录：${health.data_dir}`} multiline w={320} withArrow>
        <Badge color="teal" variant="light" radius="sm">
          v{health.version}
        </Badge>
      </Tooltip>
      {/*
        只在"确实需要令牌但页面没有"时警告。后端对回环地址（本机浏览器）免令牌，
        此时 health.token_required=false，不该再显示"缺少令牌"——否则本机打开
        页面会一直挂着一个误导性的黄色徽标。
      */}
      {health.auth_required && health.token_required !== false && !getToken() && (
        <Tooltip
          label="后端已开启令牌校验，但当前页面没有令牌：请用带 ?token= 的完整地址打开"
          multiline
          w={260}
          withArrow
        >
          <Badge color="yellow" variant="light" radius="sm">
            缺少令牌
          </Badge>
        </Tooltip>
      )}
      {lanUrl ? (
        <Group gap={4} wrap="nowrap">
          <Text size="xs" c="dimmed" visibleFrom="sm">
            手机访问
          </Text>
          <Code style={{ fontSize: 11, wordBreak: "break-all" }}>{lanUrl}</Code>
          <ActionIcon
            size="sm"
            variant="subtle"
            color="gray"
            aria-label="复制手机访问地址"
            onClick={() => void copy(lanUrl)}
          >
            {copied ? <IconCheck size={14} /> : <IconCopy size={14} />}
          </ActionIcon>
        </Group>
      ) : (
        <Text size="xs" c="dimmed">
          仅本机可访问
        </Text>
      )}
    </Group>
  );
}
