import { useCallback, useEffect, useState } from "react";
import {
  ActionIcon,
  Alert,
  Badge,
  Button,
  CloseButton,
  Group,
  Loader,
  Paper,
  Stack,
  Text,
  TextInput,
} from "@mantine/core";
import {
  IconAlertTriangle,
  IconInfoCircle,
  IconPlus,
  IconRefresh,
} from "@tabler/icons-react";
import { addBlacklist, fetchBlacklist, removeBlacklist } from "../api";
import { errText } from "../utils";
import { SectionCard } from "./SectionCard";

/** 常用种子（点一下即填入输入框）。板块名可含中文，提交/删除都必须做 URL 编码。 */
const SEEDS = ["次新股", "ST板块", "融资融券", "深股通", "沪股通", "标普道琼斯A股"];

export function BlacklistPage() {
  const [names, setNames] = useState<string[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [busyName, setBusyName] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setNames(await fetchBlacklist());
    } catch (e) {
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const onAdd = useCallback(async () => {
    const name = input.trim();
    setNotice(null);
    setError(null);
    if (!name) {
      setError("请填写要拉黑的板块名称（可含中文，如 次新股）");
      return;
    }
    setLoading(true);
    try {
      setNames(await addBlacklist(name));
      setInput("");
      setNotice(`已加入黑名单：${name}（扫榜时拉取领涨/领跌板块会过滤掉它）`);
    } catch (e) {
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, [input]);

  const onRemove = useCallback(async (name: string) => {
    setNotice(null);
    setError(null);
    setBusyName(name);
    try {
      setNames(await removeBlacklist(name));
      setNotice(`已移出黑名单：${name}`);
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusyName(null);
    }
  }, []);

  return (
    <Stack gap="md">
      <SectionCard
        title="板块黑名单"
        hint="扫榜拉取领涨/领跌板块时按名称过滤（DB 表 sector_blacklist）"
        actions={
          <Button
            size="xs"
            variant="subtle"
            color="gray"
            leftSection={<IconRefresh size={14} />}
            loading={loading}
            onClick={() => void load()}
          >
            刷新
          </Button>
        }
      >
        <Stack gap="sm">
          <Group gap="sm" align="flex-end" wrap="wrap">
            <TextInput
              size="xs"
              label="板块名称"
              description="与同花顺行业板块名完全一致才生效"
              w={{ base: "100%", sm: 260 }}
              value={input}
              onChange={(e) => setInput(e.currentTarget.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void onAdd();
              }}
            />
            <Button
              size="xs"
              leftSection={<IconPlus size={14} />}
              loading={loading && input.trim() !== ""}
              onClick={() => void onAdd()}
            >
              加入黑名单
            </Button>
          </Group>

          <Group gap={6} wrap="wrap">
            <Text size="xs" c="dimmed">
              快捷填入：
            </Text>
            {SEEDS.map((s) => (
              <Badge
                key={s}
                size="sm"
                radius="sm"
                variant="light"
                color="gray"
                style={{ cursor: "pointer" }}
                onClick={() => setInput(s)}
              >
                {s}
              </Badge>
            ))}
          </Group>
        </Stack>
      </SectionCard>

      {notice && (
        <Alert variant="light" color="teal" onClose={() => setNotice(null)} withCloseButton>
          <Text size="sm">{notice}</Text>
        </Alert>
      )}

      {error && (
        <Alert
          variant="light"
          color="red"
          icon={<IconAlertTriangle size={16} />}
          title="黑名单操作失败"
          withCloseButton
          onClose={() => setError(null)}
        >
          <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
            {error}
          </Text>
        </Alert>
      )}

      <SectionCard
        title={`当前黑名单（${names.length}）`}
        hint="点右侧 ✕ 即删除，无需二次确认（可随时重新加入）"
      >
        {loading && names.length === 0 ? (
          <Group gap="xs">
            <Loader size="xs" />
            <Text size="sm" c="dimmed">
              读取中…
            </Text>
          </Group>
        ) : names.length === 0 ? (
          <Text size="sm" c="dimmed">
            黑名单为空：所有板块都会参与领涨/领跌筛选。
          </Text>
        ) : (
          <Group gap="xs" wrap="wrap">
            {names.map((n) => (
              <Paper key={n} withBorder radius="sm" px="xs" py={4}>
                <Group gap={6} wrap="nowrap">
                  <Text size="sm">{n}</Text>
                  <ActionIcon
                    size="sm"
                    variant="subtle"
                    color="red"
                    disabled={busyName === n}
                    aria-label={`删除 ${n}`}
                    onClick={() => void onRemove(n)}
                  >
                    <CloseButton size="xs" aria-label={`删除 ${n}`} />
                  </ActionIcon>
                </Group>
              </Paper>
            ))}
          </Group>
        )}
      </SectionCard>

      <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />}>
        <Text size="xs">
          删除走 DELETE /api/blacklist/&#123;name&#125;，中文板块名必须先做 URL 编码
          （前端已用 encodeURIComponent，否则后端收到的是乱码或 404）。
          黑名单只影响板块筛选，不会从已有扫描结果里删数据。
        </Text>
      </Alert>
    </Stack>
  );
}
