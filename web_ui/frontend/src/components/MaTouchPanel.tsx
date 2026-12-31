import { useCallback, useEffect, useRef, useState } from "react";
import { Badge, Button, Group, Stack, Text } from "@mantine/core";
import { fetchMaTouch, type MaTouchResult, type MaTouchRow } from "../api";
import { SectionCard } from "./SectionCard";

/**
 * 均线贴近扫描：点 5/10/20/30 日线，在全市场主板股（成交额≥1亿）中
 * 找出贴近该均线、日内未大破位、有承接（自低点反弹或站上开盘）的股票。
 * 均线为昨日收盘口径；首次扫描后端建缓存约1-2分钟，期间轮询进度。
 */
const MA_OPTIONS = [5, 10, 20, 30];
const MA_COLORS: Record<number, string> = {
  5: "#ff4d6d", 10: "#ffa940", 20: "#22d3ee", 30: "#a78bfa",
};

function Spark({ row, ma }: { row: MaTouchRow; ma: number }) {
  const closes = row.closes;
  if (closes.length < 5) return null;
  const w = 110, h = 34, pad = 2;
  const all = [...closes, row.ma, row.price];
  const min = Math.min(...all), max = Math.max(...all);
  const span = max - min || 1;
  const x = (i: number) => pad + (i / (closes.length - 1)) * (w - pad * 2);
  const y = (v: number) => h - pad - ((v - min) / span) * (h - pad * 2);
  const pts = closes.map((c, i) => `${x(i)},${y(c)}`).join(" ");
  return (
    <svg width={w} height={h} style={{ flexShrink: 0 }}>
      <line x1={pad} x2={w - pad} y1={y(row.ma)} y2={y(row.ma)}
        stroke={MA_COLORS[ma]} strokeDasharray="3 2" strokeWidth={1} />
      <polyline points={pts} fill="none" stroke="#93a7cf" strokeWidth={1.4} />
      <circle cx={w - pad} cy={y(row.price)} r={2.4}
        fill={row.above_ma ? "#ff4d6d" : "#3ddc97"} />
    </svg>
  );
}

export function MaTouchPanel() {
  const [ma, setMa] = useState(5);
  const [hot, setHot] = useState(false);
  const [data, setData] = useState<MaTouchResult | null>(null);
  const [loading, setLoading] = useState(false);
  const timer = useRef<number | null>(null);

  const load = useCallback(async (m: number, force = false, h = hot) => {
    setLoading(true);
    try {
      const d = await fetchMaTouch(m, force, h);
      setData(d);
      if (d.building) {
        timer.current = window.setTimeout(() => load(m, false, h), 4000);
      }
    } catch {
      /* 后端未就绪时静默，按钮可重试 */
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load(ma, false, hot);
    return () => { if (timer.current) window.clearTimeout(timer.current); };
  }, [ma, hot, load]);

  const pctColor = (v: number) => (v >= 0 ? "#ff4d6d" : "#3ddc97");

  return (
    <SectionCard
      title="均线贴近扫描"
      hint="全市场主板·成交额≥1亿，贴近均线未大破位且有承接"
    >
      <Stack gap={8}>
        <Group gap={6}>
          {MA_OPTIONS.map((m) => (
            <Button key={m} size="xs"
              variant={ma === m ? "filled" : "light"}
              color={ma === m ? undefined : "gray"}
              style={ma === m ? { background: MA_COLORS[m] } : undefined}
              onClick={() => setMa(m)}>
              {m}日线
            </Button>
          ))}
          <Button size="xs" variant={hot ? "filled" : "light"}
            color={hot ? "orange" : "gray"}
            onClick={() => setHot(!hot)}>
            🔥 热门题材+近期放量
          </Button>
          <Button size="xs" variant="subtle" loading={loading}
            onClick={() => load(ma, true)}>
            刷新
          </Button>
          {data && !data.building && (
            <Text size="xs" c="dimmed">
              共 {data.total} 只贴近 MA{ma}{hot && data.hot_themes.length
                ? ` · 热门题材：${data.hot_themes.slice(0, 6).join("、")}` : ""}
              （扫描 {data.universe} 只
              {data.updated_at ? `，报价 ${data.updated_at}` : ""}）
            </Text>
          )}
        </Group>

        {data?.building && (
          <Text size="sm" c="dimmed">
            首次扫描建均线缓存中{data.progress ? `：${data.progress}` : "…"}
            约1-2分钟，之后点击秒出。
          </Text>
        )}
        {data?.error && <Text size="sm" c="red">{data.error}</Text>}
        {data && !data.building && data.rows.length === 0 && !data.error && (
          <Text size="sm" c="dimmed">当前没有贴近 MA{ma} 且有承接的股票。</Text>
        )}

        {data?.rows.map((r) => (
          <Group key={r.code} gap={10} wrap="nowrap"
            style={{ borderLeft: `3px solid ${MA_COLORS[ma]}`,
                     padding: "2px 8px", borderRadius: 6 }}>
            <div style={{ width: 150, flexShrink: 0 }}>
              <Text size="sm" fw={600}>{r.name}
                <Text span size="xs" c="dimmed"> {r.code}</Text>
              </Text>
              <Text size="xs" style={{ color: pctColor(r.pct) }}>
                {r.price.toFixed(2)} {r.pct >= 0 ? "+" : ""}{r.pct.toFixed(2)}%
              </Text>
            </div>
            <Spark row={r} ma={ma} />
            <div style={{ fontSize: 12, lineHeight: 1.5 }}>
              <div>
                MA{ma} {r.ma.toFixed(2)}，距线{" "}
                <b style={{ color: pctColor(r.dist) }}>
                  {r.dist >= 0 ? "+" : ""}{r.dist.toFixed(2)}%
                </b>
                {r.first_touch
                  ? <Badge size="xs" color="orange" variant="light" ml={6}>首次回踩</Badge>
                  : null}
                {r.above_ma
                  ? <Badge size="xs" color="red" variant="light" ml={6}>站上线</Badge>
                  : <Badge size="xs" color="teal" variant="light" ml={6}>线下贴近</Badge>}
              </div>
              <div style={{ color: "#7d8db0" }}>
                日内低点距线 {r.low_dist.toFixed(2)}% · 自低点反弹 +{r.bounce.toFixed(2)}%
                · 成交 {(r.amount / 1e8).toFixed(2)}亿 · 量比 {r.vol_ratio.toFixed(2)}
                {r.themes?.length ? ` · ${r.themes.join("、")}` : ""}
              </div>
            </div>
          </Group>
        ))}
        <Text size="xs" c="dimmed">
          口径：现价距均线 -1.5%~+2.5%、日内低点不破均线1.5%以上、
          自低点反弹≥0.3%或站上开盘价；均线为昨日收盘口径。仅供观察，非买入信号。
        </Text>
      </Stack>
    </SectionCard>
  );
}
