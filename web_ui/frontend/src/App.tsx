import { useCallback, useState } from "react";
import { Container, Group, ScrollArea, Tabs, Text, Title } from "@mantine/core";
import {
  IconAlertOctagon,
  IconChartBar,
  IconChartHistogram,
  IconClockPlay,
  IconCookie,
  IconDatabase,
  IconFileText,
  IconRadar,
  IconSearch,
} from "@tabler/icons-react";
import { BlacklistPage } from "./components/BlacklistPage";
import { CookiePage } from "./components/CookiePage";
import { DataQueryPage } from "./components/DataQueryPage";
import { DragonsPage } from "./components/DragonsPage";
import { HealthIndicator } from "./components/HealthIndicator";
import { LogsPage } from "./components/LogsPage";
import { MonitorPage } from "./components/MonitorPage";
import { ScanPage } from "./components/ScanPage";
import { StoragePage } from "./components/StoragePage";
import { VpaPage } from "./components/VpaPage";

type View =
  | "scan"
  | "dragons"
  | "data"
  | "monitor"
  | "vpa"
  | "logs"
  | "storage"
  | "blacklist"
  | "cookie";

const VIEWS: View[] = [
  "scan",
  "dragons",
  "data",
  "monitor",
  "vpa",
  "logs",
  "storage",
  "blacklist",
  "cookie",
];

/** 老入口的兼容写法 → 新 view（避免旧的收藏链接 404 到扫榜首页） */
const ALIASES: Record<string, View> = {
  kline: "data",
  quote: "data",
  sector: "data",
  buy: "monitor",
  intraday: "monitor",
  review: "dragons",
};

function isView(v: string | null): v is View {
  return v != null && (VIEWS as string[]).includes(v);
}

function initialView(): View {
  const params = new URLSearchParams(window.location.search);
  const tab = params.get("tab");
  if (isView(tab)) return tab;
  if (tab && ALIASES[tab]) return ALIASES[tab];
  // 兼容旧入口：`review --ui-only` 打开的地址带 ?source=，那还是落回龙头回测表；
  // 手机/局域网入口（?token= 或没参数）默认落在新的扫榜页。
  return params.has("source") ? "dragons" : "scan";
}

/** 切页时把 tab 写回 URL（保留 token/source 等其它参数），刷新不丢当前页。 */
function syncUrl(view: View) {
  try {
    const url = new URL(window.location.href);
    url.searchParams.set("tab", view);
    window.history.replaceState(null, "", url.toString());
  } catch {
    /* 历史记录 API 不可用时忽略 */
  }
}

interface TabDef {
  value: View;
  label: string;
  icon: React.ReactNode;
}

// 页签多，手机上靠 ScrollArea 横向滑动，不能换行把内容区顶下去
const TABS: TabDef[] = [
  { value: "scan", label: "扫榜", icon: <IconRadar size={16} /> },
  { value: "dragons", label: "龙头回测", icon: <IconChartBar size={16} /> },
  { value: "data", label: "数据查询", icon: <IconSearch size={16} /> },
  { value: "monitor", label: "盘中监测", icon: <IconClockPlay size={16} /> },
  { value: "vpa", label: "量价分析", icon: <IconChartHistogram size={16} /> },
  { value: "logs", label: "日志", icon: <IconFileText size={16} /> },
  { value: "storage", label: "存储", icon: <IconDatabase size={16} /> },
  { value: "blacklist", label: "黑名单", icon: <IconAlertOctagon size={16} /> },
  { value: "cookie", label: "Cookie", icon: <IconCookie size={16} /> },
];

/** H5 壳层：头部服务状态 + 九个页签。 */
export function App() {
  const [view, setView] = useState<View>(() => initialView());

  const onViewChange = useCallback((value: string | null) => {
    const next: View = isView(value) ? value : "scan";
    setView(next);
    syncUrl(next);
  }, []);

  return (
    <Container size="100%" px={{ base: "xs", sm: "md", lg: "xl" }} py={{ base: "sm", sm: "md" }}>
      <Group justify="space-between" align="center" gap="xs" wrap="wrap" mb="sm">
        <Group gap={8} wrap="nowrap">
          <Text span fz={24} lh={1}>
            🐉
          </Text>
          <Title order={3}>龙头量化</Title>
          <Text size="xs" c="dimmed" visibleFrom="sm">
            扫榜 · 回测 · 数据 · 监测 · 量价 · 日志 · 存储 · 黑名单 · Cookie
          </Text>
        </Group>
        <HealthIndicator />
      </Group>

      <Tabs value={view} onChange={onViewChange} keepMounted>
        <ScrollArea type="never" scrollbars="x" offsetScrollbars>
          <Tabs.List style={{ flexWrap: "nowrap" }}>
            {TABS.map((t) => (
              <Tabs.Tab key={t.value} value={t.value} leftSection={t.icon}>
                {t.label}
              </Tabs.Tab>
            ))}
          </Tabs.List>
        </ScrollArea>

        <Tabs.Panel value="scan" pt="md" keepMounted>
          <ScanPage />
        </Tabs.Panel>
        <Tabs.Panel value="dragons" pt="md" keepMounted>
          <DragonsPage />
        </Tabs.Panel>
        <Tabs.Panel value="data" pt="md" keepMounted>
          <DataQueryPage />
        </Tabs.Panel>
        <Tabs.Panel value="monitor" pt="md" keepMounted>
          <MonitorPage />
        </Tabs.Panel>
        <Tabs.Panel value="vpa" pt="md" keepMounted>
          <VpaPage />
        </Tabs.Panel>
        <Tabs.Panel value="logs" pt="md" keepMounted>
          <LogsPage />
        </Tabs.Panel>
        <Tabs.Panel value="storage" pt="md" keepMounted>
          <StoragePage />
        </Tabs.Panel>
        <Tabs.Panel value="blacklist" pt="md" keepMounted>
          <BlacklistPage />
        </Tabs.Panel>
        <Tabs.Panel value="cookie" pt="md" keepMounted>
          <CookiePage />
        </Tabs.Panel>
      </Tabs>
    </Container>
  );
}
