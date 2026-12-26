import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Group,
  NumberInput,
  SegmentedControl,
  Select,
  Stack,
  Text,
  TextInput,
} from "@mantine/core";
import { IconAlertTriangle, IconInfoCircle, IconSearch } from "@tabler/icons-react";
import {
  fetchKline,
  fetchMinute,
  fetchQuote,
  fetchQuotes,
  fetchSectorComponents,
  fetchSectors,
  type ComponentRow,
  type KBarRow,
  type QuoteRow,
  type SectorRow,
} from "../api";
import {
  errText,
  fmtClock,
  fmtCompact,
  fmtDateTime,
  fmtNum,
  fmtPct,
  pctColor,
} from "../utils";
import { DataTable, type Column } from "./DataTable";
import { SectionCard } from "./SectionCard";

type Mode = "sectors" | "components" | "kline" | "minute" | "quote" | "quotes";

const MODES: { value: Mode; label: string }[] = [
  { value: "sectors", label: "板块排行" },
  { value: "components", label: "成分股" },
  { value: "kline", label: "日K线" },
  { value: "minute", label: "分时" },
  { value: "quote", label: "个股行情" },
  { value: "quotes", label: "批量行情" },
];

const SOURCES = [
  { value: "xueqiu", label: "雪球（个股日K/分时，需 Cookie）" },
  { value: "tencent", label: "腾讯（行情，零认证）" },
  { value: "eastmoney", label: "东财（备用链路）" },
];

const SECTOR_LIMITS = ["20", "50", "100", "200"];

function pct(v: number | null): string {
  return fmtPct(v);
}

export function DataQueryPage() {
  const [mode, setMode] = useState<Mode>("sectors");
  const [source, setSource] = useState("xueqiu");
  const [code, setCode] = useState("600519");
  const [codes, setCodes] = useState("600519,000001");
  const [sectorCode, setSectorCode] = useState("881101");
  const [days, setDays] = useState(20);
  const [limit, setLimit] = useState(50);
  const [asc, setAsc] = useState("0");
  const [allPages, setAllPages] = useState("1");

  const [sectors, setSectors] = useState<SectorRow[]>([]);
  const [components, setComponents] = useState<ComponentRow[]>([]);
  const [bars, setBars] = useState<KBarRow[]>([]);
  const [quotes, setQuotes] = useState<QuoteRow[]>([]);
  const [sectorName, setSectorName] = useState("");

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [meta, setMeta] = useState<string | null>(null);

  const run = useCallback(
    async (m: Mode) => {
      setLoading(true);
      setError(null);
      setMeta(null);
      try {
        if (m === "sectors") {
          const rows = await fetchSectors(asc === "1", limit);
          setSectors(rows);
          setMeta(`${rows.length} 个行业板块 · ${asc === "1" ? "涨幅升序（跌幅榜）" : "涨幅降序（涨幅榜）"}`);
        } else if (m === "components") {
          const code0 = sectorCode.trim();
          if (!code0) throw new Error("请填写板块代码（同花顺行业板块，如 881101）");
          const res = await fetchSectorComponents(code0, allPages === "1");
          setComponents(res.components);
          setSectorName(code0);
          setMeta(`${code0} 共 ${res.components.length} 只成分股`);
        } else if (m === "kline" || m === "minute") {
          const c = code.trim();
          if (!c) throw new Error("请填写股票代码，如 600519");
          const res =
            m === "kline" ? await fetchKline(c, days, source) : await fetchMinute(c, source);
          setBars(res.bars);
          setMeta(
            m === "kline"
              ? `${res.code} · ${res.source} · 近 ${res.bars.length} 个交易日`
              : `${res.code} · ${res.source} · 当日 ${res.bars.length} 根 1 分K`
          );
          if (res.bars.length === 0) {
            setError(
              m === "kline"
                ? "后端返回 0 根K线：多半是雪球 Cookie 失效或该源不提供此股票（先去「Cookie」页看状态）。"
                : "后端返回 0 根分时：非交易日或雪球 Cookie 失效都可能是原因。"
            );
          }
        } else if (m === "quote") {
          const c = code.trim();
          if (!c) throw new Error("请填写股票代码，如 600519");
          const q = await fetchQuote(c, source === "xueqiu" ? "xueqiu" : source);
          setQuotes(q ? [q] : []);
          setMeta(q ? `${q.code} ${q.name} · ${source}` : "未取到行情");
        } else {
          const list = codes
            .split(/[,，\s]+/)
            .map((s) => s.trim())
            .filter(Boolean);
          if (list.length === 0) throw new Error("请填写股票代码，逗号分隔，如 600519,000001");
          const rows = await fetchQuotes(list, source === "xueqiu" ? "xueqiu" : source);
          setQuotes(rows);
          setMeta(`请求 ${list.length} 个代码，取到 ${rows.length} 条行情`);
        }
      } catch (e) {
        setError(errText(e));
        if (m === "sectors") setSectors([]);
        else if (m === "components") setComponents([]);
        else if (m === "kline" || m === "minute") setBars([]);
        else setQuotes([]);
      } finally {
        setLoading(false);
      }
    },
    [allPages, asc, code, codes, days, limit, sectorCode, source]
  );

  // 首次进入与切换查询类型时自动查一次；同类型内改参数不影响，点「查询」即可
  useEffect(() => {
    void run(mode);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);

  const sectorColumns = useMemo<Column<SectorRow>[]>(
    () => [
      { key: "code", label: "板块代码", render: (r) => <Text size="sm" ff="monospace">{r.code}</Text> },
      {
        key: "name",
        label: "板块名称",
        render: (r) => (
          <Button
            size="compact-xs"
            variant="subtle"
            px={0}
            onClick={() => {
              setSectorCode(r.code);
              setMode("components");
            }}
          >
            {r.name}
          </Button>
        ),
      },
      {
        key: "pct",
        label: "涨跌幅",
        align: "right",
        render: (r) => (
          <Text size="sm" fw={600} c={pctColor(r.pct)}>
            {pct(r.pct)}
          </Text>
        ),
      },
    ],
    []
  );

  const componentColumns = useMemo<Column<ComponentRow>[]>(
    () => [
      {
        key: "code",
        label: "代码",
        render: (r) => (
          <Button
            size="compact-xs"
            variant="subtle"
            px={0}
            ff="monospace"
            onClick={() => {
              setCode(r.code);
              setMode("kline");
            }}
          >
            {r.code}
          </Button>
        ),
      },
      { key: "name", label: "名称", render: (r) => <Text size="sm">{r.name}</Text> },
      { key: "price", label: "现价", align: "right", render: (r) => fmtNum(r.price) },
      {
        key: "pct",
        label: "涨跌幅",
        align: "right",
        render: (r) => (
          <Text size="sm" fw={600} c={pctColor(r.pct)}>
            {pct(r.pct)}
          </Text>
        ),
      },
    ],
    []
  );

  const barColumns = useMemo<Column<KBarRow>[]>(() => {
    const isMinute = mode === "minute";
    return [
      {
        key: "time",
        label: isMinute ? "时间" : "日期",
        render: (r) => (isMinute ? fmtClock(r.time) : fmtDateTime(r.time)),
      },
      { key: "open", label: "开", align: "right", render: (r) => fmtNum(r.open) },
      { key: "high", label: "高", align: "right", render: (r) => fmtNum(r.high) },
      { key: "low", label: "低", align: "right", render: (r) => fmtNum(r.low) },
      { key: "close", label: "收", align: "right", render: (r) => fmtNum(r.close) },
      {
        key: "pct",
        label: "涨跌幅",
        align: "right",
        render: (r) => (
          <Text size="sm" c={pctColor(r.pct)}>
            {pct(r.pct)}
          </Text>
        ),
      },
      { key: "volume", label: "成交量", align: "right", render: (r) => fmtCompact(r.volume) },
      { key: "amount", label: "成交额", align: "right", render: (r) => fmtCompact(r.amount) },
      ...(isMinute
        ? []
        : [
            {
              key: "turnover",
              label: "换手%",
              align: "right" as const,
              render: (r: KBarRow) => fmtNum(r.turnover),
            },
          ]),
    ];
  }, [mode]);

  const quoteColumns = useMemo<Column<QuoteRow>[]>(
    () => [
      { key: "code", label: "代码", render: (r) => <Text size="sm" ff="monospace">{r.code}</Text> },
      { key: "name", label: "名称", render: (r) => <Text size="sm">{r.name}</Text> },
      {
        key: "price",
        label: "现价",
        align: "right",
        render: (r) => (
          <Text size="sm" fw={600}>
            {fmtNum(r.price)}
          </Text>
        ),
      },
      {
        key: "pct",
        label: "涨跌幅",
        align: "right",
        render: (r) => (
          <Text size="sm" fw={600} c={pctColor(r.pct)}>
            {pct(r.pct)}
          </Text>
        ),
      },
      { key: "prev_close", label: "昨收", align: "right", render: (r) => fmtNum(r.prev_close) },
      { key: "open_px", label: "今开", align: "right", render: (r) => fmtNum(r.open_px) },
      { key: "high", label: "最高", align: "right", render: (r) => fmtNum(r.high) },
      { key: "low", label: "最低", align: "right", render: (r) => fmtNum(r.low) },
      { key: "avg_price", label: "均价", align: "right", render: (r) => fmtNum(r.avg_price) },
      {
        key: "turnover_rate",
        label: "换手%",
        align: "right",
        render: (r) => fmtNum(r.turnover_rate),
      },
      {
        key: "volume_ratio",
        label: "量比",
        align: "right",
        render: (r) => fmtNum(r.volume_ratio),
      },
      { key: "volume", label: "成交量(手)", align: "right", render: (r) => fmtCompact(r.volume) },
      { key: "amount", label: "成交额", align: "right", render: (r) => fmtCompact(r.amount) },
      { key: "market_cap", label: "总市值", align: "right", render: (r) => fmtCompact(r.market_cap) },
      { key: "pe", label: "PE", align: "right", render: (r) => fmtNum(r.pe) },
      {
        key: "order",
        label: "买一/卖一(手)",
        align: "right",
        render: (r) => (
          <Text size="xs">
            {fmtNum(r.bid1_price)} / {fmtCompact(r.bid1_volume)} ｜ {fmtCompact(r.ask1_volume)}
          </Text>
        ),
      },
      {
        key: "limits",
        label: "涨停/跌停",
        align: "right",
        render: (r) => (
          <Text size="xs">
            <Text span c="red.4">
              {fmtNum(r.limit_up)}
            </Text>
            {" / "}
            <Text span c="teal.4">
              {fmtNum(r.limit_down)}
            </Text>
          </Text>
        ),
      },
    ],
    []
  );

  const sourceField = (
    <Select
      size="xs"
      label="数据源"
      w={{ base: "100%", sm: 260 }}
      data={
        mode === "quote" || mode === "quotes"
          ? SOURCES.filter((s) => s.value !== "eastmoney")
          : SOURCES
      }
      value={source}
      onChange={(v) => setSource(v ?? "xueqiu")}
      allowDeselect={false}
      disabled={mode === "sectors" || mode === "components"}
    />
  );

  return (
    <Stack gap="md">
      <SectionCard
        title="数据查询"
        hint="板块排行 / 成分股 / K线 / 分时 / 实时行情，全部直连真实数据源"
      >
        <Stack gap="sm">
          <SegmentedControl
            size="xs"
            fullWidth
            value={mode}
            onChange={(v) => setMode(v as Mode)}
            data={MODES.map((m) => ({ value: m.value, label: m.label }))}
          />

          <Group gap="sm" align="flex-end" wrap="wrap">
            {mode === "sectors" && (
              <>
                <Select
                  size="xs"
                  label="排序"
                  w={{ base: "100%", sm: 190 }}
                  data={[
                    { value: "0", label: "涨幅降序（涨幅榜）" },
                    { value: "1", label: "涨幅升序（跌幅榜）" },
                  ]}
                  value={asc}
                  onChange={(v) => setAsc(v ?? "0")}
                  allowDeselect={false}
                />
                <Select
                  size="xs"
                  label="条数"
                  w={{ base: "100%", sm: 110 }}
                  data={SECTOR_LIMITS}
                  value={String(limit)}
                  onChange={(v) => setLimit(Number(v) || 50)}
                  allowDeselect={false}
                />
              </>
            )}

            {mode === "components" && (
              <>
                <TextInput
                  size="xs"
                  label="板块代码"
                  description="同花顺行业板块，如 881101"
                  w={{ base: "100%", sm: 200 }}
                  value={sectorCode}
                  onChange={(e) => setSectorCode(e.currentTarget.value)}
                />
                <Select
                  size="xs"
                  label="分页"
                  w={{ base: "100%", sm: 150 }}
                  data={[
                    { value: "1", label: "拉取全部页" },
                    { value: "0", label: "仅第一页" },
                  ]}
                  value={allPages}
                  onChange={(v) => setAllPages(v ?? "1")}
                  allowDeselect={false}
                />
              </>
            )}

            {(mode === "kline" || mode === "minute" || mode === "quote") && (
              <>
                <TextInput
                  size="xs"
                  label="股票代码"
                  description="如 600519 / 000001"
                  w={{ base: "100%", sm: 180 }}
                  value={code}
                  onChange={(e) => setCode(e.currentTarget.value)}
                />
                {mode === "kline" && (
                  <NumberInput
                    size="xs"
                    label="天数"
                    w={{ base: "100%", sm: 110 }}
                    min={1}
                    max={250}
                    clampBehavior="strict"
                    value={days}
                    onChange={(v) => setDays(typeof v === "number" ? v : days)}
                  />
                )}
                {sourceField}
              </>
            )}

            {mode === "quotes" && (
              <>
                <TextInput
                  size="xs"
                  label="股票代码"
                  description="逗号分隔，最多 200 个"
                  w={{ base: "100%", sm: 280 }}
                  value={codes}
                  onChange={(e) => setCodes(e.currentTarget.value)}
                />
                {sourceField}
              </>
            )}

            <Button
              size="xs"
              leftSection={<IconSearch size={14} />}
              loading={loading}
              onClick={() => void run(mode)}
              fullWidth
              style={{ maxWidth: 160 }}
            >
              查询
            </Button>
          </Group>

          {meta && (
            <Text size="xs" c="dimmed">
              {meta}
            </Text>
          )}
        </Stack>
      </SectionCard>

      {error && (
        <Alert variant="light" color="yellow" icon={<IconAlertTriangle size={16} />} title="查询未成功">
          <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
            {error}
          </Text>
        </Alert>
      )}

      {mode === "sectors" && (
        <DataTable
          columns={sectorColumns}
          rows={sectors}
          rowKey={(r) => r.code}
          loading={loading}
          minWidth={420}
          empty="暂无板块数据"
        />
      )}

      {mode === "components" && (
        <DataTable
          columns={componentColumns}
          rows={components}
          rowKey={(r) => r.code}
          loading={loading}
          minWidth={480}
          empty={`板块 ${sectorName || "—"} 暂无成分股`}
        />
      )}

      {(mode === "kline" || mode === "minute") && (
        <DataTable
          columns={barColumns}
          rows={bars}
          rowKey={(r, i) => `${r.time}-${i}`}
          loading={loading}
          minWidth={mode === "minute" ? 720 : 820}
          maxHeight={560}
          empty="暂无K线数据"
        />
      )}

      {(mode === "quote" || mode === "quotes") && (
        <DataTable
          columns={quoteColumns}
          rows={quotes}
          rowKey={(r, i) => `${r.code}-${i}`}
          loading={loading}
          minWidth={1180}
          empty="暂无行情数据"
        />
      )}

      <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />}>
        <Text size="xs" component="div">
          日K线走雪球 type=after 前复权口径，价格是<strong>复权价</strong>
          ，与实时行情的原始价不同（属正常现象）；分时与行情是原始价。
          分时/日K 为空时先去「Cookie」页确认雪球 Cookie 是否有效。
        </Text>
      </Alert>
    </Stack>
  );
}
