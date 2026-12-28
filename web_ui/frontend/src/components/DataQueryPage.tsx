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


// ── 可视化组件：纯 SVG，无新依赖 ──────────────────────────────
const UP = "#ff4d6d";
const DOWN = "#3ddc97";
const GRID = "rgba(140,150,180,.18)";

function SectorBars({ rows, title, onPick }: { rows: SectorRow[]; title?: string; onPick?: (code: string) => void }) {
  const data = rows.filter((r) => r.pct != null).slice(0, 24);
  if (!data.length) return null;
  const max = Math.max(...data.map((r) => Math.abs(r.pct as number)), 0.1);
  return (
    <SectionCard title={title ?? "板块涨跌热力"} hint="条长=涨跌幅绝对值，红涨绿跌，点击卡片看成分股">
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(230px,1fr))", gap: 6 }}>
        {data.map((r) => {
          const v = r.pct as number;
          const w = Math.max(4, (Math.abs(v) / max) * 100);
          return (
            <div key={r.code} onClick={() => onPick?.(r.code)} style={{ background: "rgba(127,140,180,.08)", borderRadius: 8, padding: "6px 8px", cursor: onPick ? "pointer" : "default" }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12 }}>
                <span>{r.name}</span>
                <b style={{ color: v >= 0 ? UP : DOWN }}>{v >= 0 ? "+" : ""}{v.toFixed(2)}%</b>
              </div>
              <div style={{ height: 6, background: GRID, borderRadius: 3, marginTop: 4 }}>
                <div style={{ height: "100%", width: `${w}%`, borderRadius: 3,
                  background: `linear-gradient(90deg,${v >= 0 ? "#ff8fa3" : "#7be8bb"},${v >= 0 ? UP : DOWN})` }} />
              </div>
            </div>
          );
        })}
      </div>
    </SectionCard>
  );
}

function Breadth({ rows }: { rows: ComponentRow[] }) {
  const vals = rows.map((r) => r.pct).filter((v): v is number => v != null);
  if (!vals.length) return null;
  const up = vals.filter((v) => v > 0).length;
  const down = vals.filter((v) => v < 0).length;
  const flat = vals.length - up - down;
  const buckets = [-10, -7, -5, -3, -1, 0, 1, 3, 5, 7, 10];
  const counts = buckets.slice(0, -1).map((lo, i) =>
    vals.filter((v) => v >= lo && v < buckets[i + 1]).length);
  const maxC = Math.max(...counts, 1);
  return (
    <SectionCard title="成分股涨跌分布" hint={`上涨 ${up} · 下跌 ${down} · 平盘 ${flat}`}>
      <div style={{ display: "flex", height: 10, borderRadius: 5, overflow: "hidden", marginBottom: 10 }}>
        <div style={{ width: `${(up / vals.length) * 100}%`, background: UP }} />
        <div style={{ width: `${(flat / vals.length) * 100}%`, background: "#8a94b8" }} />
        <div style={{ width: `${(down / vals.length) * 100}%`, background: DOWN }} />
      </div>
      <div style={{ display: "flex", alignItems: "flex-end", gap: 3, height: 90 }}>
        {counts.map((c, i) => (
          <div key={i} style={{ flex: 1, textAlign: "center" }}>
            <div style={{ fontSize: 10, opacity: 0.75 }}>{c || ""}</div>
            <div style={{ height: Math.max(2, (c / maxC) * 62), borderRadius: "3px 3px 0 0",
              background: buckets[i] >= 0 ? UP : DOWN, opacity: 0.85 }} />
            <div style={{ fontSize: 9, opacity: 0.6 }}>{buckets[i]}%</div>
          </div>
        ))}
      </div>
    </SectionCard>
  );
}

function CandleChart({ bars, minute }: { bars: KBarRow[]; minute: boolean }) {
  const data = bars.filter((b) => b.close != null && b.high != null && b.low != null);
  if (data.length < 2) return null;
  const W = 920, H = 320, VH = 64, pad = 8;
  const hi = Math.max(...data.map((b) => b.high as number));
  const lo = Math.min(...data.map((b) => b.low as number));
  const span = hi - lo || 1;
  const vmax = Math.max(...data.map((b) => b.volume ?? 0), 1);
  const step = (W - pad * 2) / data.length;
  const bw = Math.max(1.5, step * 0.62);
  const y = (v: number) => pad + ((hi - v) / span) * (H - VH - pad * 2);
  const ma = (n: number) => data.map((_, i) =>
    i + 1 >= n ? data.slice(i + 1 - n, i + 1).reduce((s, b) => s + (b.close as number), 0) / n : null);
  const maLine = (vals: (number | null)[], color: string) => {
    const pts = vals.map((v, i) => (v == null ? null : `${pad + step * (i + 0.5)},${y(v)}`))
      .filter(Boolean).join(" ");
    return pts ? <polyline points={pts} fill="none" stroke={color} strokeWidth={1.4} opacity={0.9} /> : null;
  };
  const last = data[data.length - 1];
  return (
    <SectionCard title={minute ? "分时走势" : "K线图"}
      hint={minute ? "当日1分钟收盘线 + 成交量" : "红涨绿跌 · 黄=MA5 紫=MA10 蓝=MA20 · 下方成交量"}>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", display: "block" }}>
        {[0.25, 0.5, 0.75].map((f) => (
          <line key={f} x1={pad} x2={W - pad} y1={pad + f * (H - VH)} y2={pad + f * (H - VH)}
            stroke={GRID} strokeDasharray="3 4" />
        ))}
        <text x={pad + 2} y={pad + 11} fontSize={11} fill={UP}>{hi.toFixed(2)}</text>
        <text x={pad + 2} y={H - VH - 2} fontSize={11} fill={DOWN}>{lo.toFixed(2)}</text>
        {minute ? (
          <polyline fill="none" stroke="#4d7dff" strokeWidth={1.8}
            points={data.map((b, i) => `${pad + step * (i + 0.5)},${y(b.close as number)}`).join(" ")} />
        ) : (
          data.map((b, i) => {
            const up = (b.close as number) >= (b.open ?? (b.close as number));
            const c = up ? UP : DOWN;
            const cx = pad + step * (i + 0.5);
            const top = y(Math.max(b.open ?? (b.close as number), b.close as number));
            const bot = y(Math.min(b.open ?? (b.close as number), b.close as number));
            return (
              <g key={i}>
                <line x1={cx} x2={cx} y1={y(b.high as number)} y2={y(b.low as number)} stroke={c} strokeWidth={1} />
                <rect x={cx - bw / 2} y={top} width={bw} height={Math.max(1.2, bot - top)} fill={c} />
              </g>
            );
          })
        )}
        {!minute && maLine(ma(5), "#ffa940")}
        {!minute && maLine(ma(10), "#b37dff")}
        {!minute && maLine(ma(20), "#4d7dff")}
        {data.map((b, i) => {
          const up = (b.close as number) >= (b.open ?? (b.close as number));
          const h = ((b.volume ?? 0) / vmax) * (VH - 12);
          return <rect key={`v${i}`} x={pad + step * (i + 0.5) - bw / 2} y={H - h}
            width={bw} height={h} fill={up ? UP : DOWN} opacity={0.55} />;
        })}
      </svg>
      <Text size="xs" c="dimmed">
        最新 {fmtNum(last.close)} · 区间最高 {hi.toFixed(2)} · 最低 {lo.toFixed(2)} · 共 {data.length} 根
      </Text>
    </SectionCard>
  );
}

function QuoteCards({ rows }: { rows: QuoteRow[] }) {
  if (!rows.length) return null;
  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(260px,1fr))", gap: 10 }}>
      {rows.map((r, i) => {
        const v = r.pct ?? 0;
        const lo = r.limit_down ?? r.low ?? 0;
        const hi = r.limit_up ?? r.high ?? 0;
        const pos = hi > lo && r.price != null
          ? Math.min(100, Math.max(0, ((r.price - lo) / (hi - lo)) * 100)) : 50;
        return (
          <div key={`${r.code}-${i}`} style={{ borderRadius: 12, padding: 12,
            background: `linear-gradient(135deg, ${v >= 0 ? "rgba(255,77,109,.14)" : "rgba(61,220,151,.12)"}, rgba(127,140,180,.06))`,
            border: `1px solid ${v >= 0 ? "rgba(255,77,109,.35)" : "rgba(61,220,151,.3)"}` }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
              <b>{r.name} <span style={{ opacity: 0.6, fontWeight: 400 }}>{r.code}</span></b>
              <b style={{ color: v >= 0 ? UP : DOWN, fontSize: 18 }}>{pct(r.pct)}</b>
            </div>
            <div style={{ fontSize: 26, fontWeight: 700, lineHeight: 1.2 }}>{fmtNum(r.price)}</div>
            <div style={{ fontSize: 11, opacity: 0.75 }}>
              今开 {fmtNum(r.open_px)} · 最高 {fmtNum(r.high)} · 最低 {fmtNum(r.low)} · 均价 {fmtNum(r.avg_price)}
            </div>
            <div style={{ position: "relative", height: 8, borderRadius: 4, margin: "10px 0 4px",
              background: `linear-gradient(90deg, ${DOWN}, #8a94b8 50%, ${UP})` }}>
              <div style={{ position: "absolute", left: `calc(${pos}% - 5px)`, top: -3, width: 10, height: 14,
                borderRadius: 3, background: "#fff", border: "2px solid #333" }} />
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10, opacity: 0.65 }}>
              <span>跌停 {fmtNum(r.limit_down)}</span><span>昨收 {fmtNum(r.prev_close)}</span>
              <span>涨停 {fmtNum(r.limit_up)}</span>
            </div>
            <div style={{ fontSize: 11, opacity: 0.8, marginTop: 6 }}>
              量比 {fmtNum(r.volume_ratio)} · 换手 {fmtNum(r.turnover_rate)}% · 成交额 {fmtCompact(r.amount)} · 市值 {fmtCompact(r.market_cap)}
            </div>
          </div>
        );
      })}
    </div>
  );
}


function ComponentTiles({ rows, onPick }: { rows: ComponentRow[]; onPick?: (code: string) => void }) {
  const data = [...rows].sort((a, b) => (b.pct ?? -999) - (a.pct ?? -999));
  if (!data.length) return null;
  return (
    <SectionCard title="成分股热力图" hint="按涨跌幅排序，颜色越深涨跌越极端，点击看日K">
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(128px,1fr))", gap: 6 }}>
        {data.map((r) => {
          const v = r.pct ?? 0;
          const a = Math.min(0.92, 0.12 + Math.abs(v) / 10 * 0.8);
          const bg = v > 0 ? `rgba(255,77,109,${a})` : v < 0 ? `rgba(61,220,151,${a})` : "rgba(138,148,184,.25)";
          return (
            <div key={r.code} onClick={() => onPick?.(r.code)}
              style={{ background: bg, borderRadius: 10, padding: "8px 10px", cursor: "pointer", color: "#fff" }}>
              <div style={{ fontSize: 13, fontWeight: 600, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{r.name}</div>
              <div style={{ fontSize: 11, opacity: 0.85 }}>{r.code} · {fmtNum(r.price)}</div>
              <div style={{ fontSize: 16, fontWeight: 700 }}>{pct(r.pct)}</div>
            </div>
          );
        })}
      </div>
    </SectionCard>
  );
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
  const [losers, setLosers] = useState<SectorRow[]>([]);
  const [components, setComponents] = useState<ComponentRow[]>([]);
  const [bars, setBars] = useState<KBarRow[]>([]);
  const [quotes, setQuotes] = useState<QuoteRow[]>([]);
  const [, setSectorName] = useState("");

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
          const [gain, lose] = await Promise.all([
            fetchSectors(false, limit),
            fetchSectors(true, limit),
          ]);
          setSectors(gain);
          setLosers(lose.filter((r) => (r.pct ?? 0) < 0));
          setMeta(`涨幅榜 ${gain.length} 个 · 跌幅榜 ${lose.filter((r) => (r.pct ?? 0) < 0).length} 个行业板块`);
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

      {mode === "sectors" && sectors.length > 0 && (
        <SectorBars
          rows={sectors}
          title="涨幅板块"
          onPick={(c) => {
            setSectorCode(c);
            setMode("components");
          }}
        />
      )}
      {mode === "sectors" && losers.length > 0 && (
        <SectorBars
          rows={losers}
          title="跌幅板块"
          onPick={(c) => {
            setSectorCode(c);
            setMode("components");
          }}
        />
      )}

      {mode === "components" && components.length > 0 && <Breadth rows={components} />}
      {mode === "components" && components.length > 0 && (
        <ComponentTiles
          rows={components}
          onPick={(c) => {
            setCode(c);
            setMode("kline");
          }}
        />
      )}

      {(mode === "kline" || mode === "minute") && bars.length > 0 && (
        <CandleChart bars={bars} minute={mode === "minute"} />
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

      {(mode === "quote" || mode === "quotes") && quotes.length > 0 && <QuoteCards rows={quotes} />}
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
