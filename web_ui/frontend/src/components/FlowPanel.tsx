import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Badge, Group, SimpleGrid, Stack, Text } from "@mantine/core";
import { fetchFlowState, fetchFlowTheme, type FlowState, type FlowThemeDetail } from "../api";
import { SectionCard } from "./SectionCard";

/**
 * 盘中资金流向：播报命中 → 题材扩散 → 天花板池（三栏流向图）。
 *
 * 设计：每个题材一种专属色，命中/题材/天花板池三栏同色贯穿，
 * 连线带辉光与左→右流动虚线；悬停任意一行高亮整条链路、其余变暗。
 * 数据由后端 flow_monitor 引擎后台刷新，本面板按 poll_seconds 倒计时轮询。
 */

/** 题材专属色（按扩散排名分配，循环使用） */
const THEME_COLORS = [
  "#ff4d6d", "#ffa940", "#ffd166", "#3ddc97", "#22d3ee", "#4d7dff",
  "#a78bfa", "#f472b6", "#84cc16", "#fb923c", "#38bdf8", "#e879f9",
  "#34d399", "#facc15", "#60a5fa", "#f87171",
];
const FALLBACK = "#7d8db0";

const rowBase: React.CSSProperties = {
  display: "flex", alignItems: "center", gap: 6, padding: "3.5px 7px",
  fontSize: 12.5, whiteSpace: "nowrap", overflow: "hidden",
  borderRadius: 6, borderLeft: "3px solid transparent",
  transition: "background .15s, opacity .15s", cursor: "default",
};
const dim: React.CSSProperties = { color: "#7d8db0", fontSize: 11 };
const right: React.CSSProperties = { marginLeft: "auto", textAlign: "right" };
const colTitle: React.CSSProperties = {
  fontSize: 12, fontWeight: 700, letterSpacing: 1.5, color: "#93a7cf",
  padding: "0 7px 6px", display: "flex", justifyContent: "space-between",
};

export function FlowPanel() {
  const [state, setState] = useState<FlowState | null>(null);
  const [remain, setRemain] = useState(20);
  const [wires, setWires] = useState("");
  const [hover, setHover] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [themeDetail, setThemeDetail] = useState<FlowThemeDetail | null>(null);
  const [themeLoading, setThemeLoading] = useState(false);
  useEffect(() => {
    if (!selected) { setThemeDetail(null); return; }
    let alive = true;
    setThemeLoading(true);
    fetchFlowTheme(selected)
      .then((d) => { if (alive) setThemeDetail(d); })
      .catch(() => { if (alive) setThemeDetail(null); })
      .finally(() => { if (alive) setThemeLoading(false); });
    return () => { alive = false; };
  }, [selected]);
  const boardRef = useRef<HTMLDivElement>(null);
  const pollRef = useRef(20);
  const seenAlerts = useRef<string[] | null>(null);

  const refresh = useCallback(async () => {
    try {
      const s = await fetchFlowState();
      setState(s);
      pollRef.current = s.poll_seconds || 20;
      const alerts = s.alerts || [];
      if (seenAlerts.current && "Notification" in window && Notification.permission === "granted") {
        alerts
          .filter((a) => !seenAlerts.current!.includes(a.ts + a.title))
          .forEach((a) => new Notification(`【${a.kind}】${a.title}`, { body: a.detail }));
      }
      seenAlerts.current = alerts.map((a) => a.ts + a.title);
    } catch {
      /* 单次失败保留旧快照，等下一轮 */
    }
    setRemain(pollRef.current);
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    const id = window.setInterval(() => {
      setRemain((r) => {
        if (r <= 1) { void refresh(); return pollRef.current; }
        return r - 1;
      });
    }, 1000);
    return () => window.clearInterval(id);
  }, [refresh]);

  /** 题材 → 专属色 */
  const colorOf = useMemo(() => {
    const map: Record<string, string> = {};
    (state?.diffusion || []).forEach((d, i) => {
      map[d.theme] = THEME_COLORS[i % THEME_COLORS.length];
    });
    return (theme: string) => map[theme] || FALLBACK;
  }, [state]);

  // 连线：命中→主导题材、题材→天花板池，颜色随题材；悬停时只亮该题材链路
  useEffect(() => {
    const board = boardRef.current;
    if (!board || !state || state.status !== "ok") return;
    const draw = () => {
      const B = board.getBoundingClientRect();
      const anchor = (el: Element, side: "l" | "r"): [number, number] => {
        const r = el.getBoundingClientRect();
        return [side === "r" ? r.right - B.left : r.left - B.left, r.top - B.top + r.height / 2];
      };
      const themeEl: Record<string, Element> = {};
      board.querySelectorAll("[data-theme-row]").forEach((el) => {
        themeEl[(el as HTMLElement).dataset.themeRow!] = el;
      });
      const curve = (a: [number, number], b: [number, number], theme: string) => {
        const color = colorOf(theme);
        const active = !hover || hover === theme;
        const mx = (a[0] + b[0]) / 2;
        const d = `M${a[0]},${a[1]} C${mx},${a[1]} ${mx},${b[1]} ${b[0]},${b[1]}`;
        return `<path d="${d}" fill="none" stroke="${color}" stroke-width="${hover === theme ? 9 : 5}" opacity="${active ? 0.18 : 0.03}" stroke-linecap="round"/>`
          + `<path class="flow-wire" d="${d}" fill="none" stroke="${color}" stroke-width="${hover === theme ? 2.8 : 2}" opacity="${active ? 0.95 : 0.12}" stroke-linecap="round"/>`
          + `<circle cx="${a[0]}" cy="${a[1]}" r="2.8" fill="${color}" opacity="${active ? 1 : 0.25}"/>`
          + `<circle cx="${b[0]}" cy="${b[1]}" r="2.8" fill="${color}" opacity="${active ? 1 : 0.25}"/>`;
      };
      let paths = "";
      board.querySelectorAll("[data-hit]").forEach((el) => {
        const theme = (el as HTMLElement).dataset.theme!;
        const t = themeEl[theme];
        if (t) paths += curve(anchor(el, "r"), anchor(t, "l"), theme);
      });
      board.querySelectorAll("[data-ceil]").forEach((el) => {
        const theme = (el as HTMLElement).dataset.theme!;
        const t = themeEl[theme];
        if (t) paths += curve(anchor(t, "r"), anchor(el, "l"), theme);
      });
      setWires(paths);
    };
    const raf = requestAnimationFrame(draw);
    window.addEventListener("resize", draw);
    return () => { cancelAnimationFrame(raf); window.removeEventListener("resize", draw); };
  }, [state, hover, colorOf]);

  if (!state) {
    return (
      <SectionCard title="资金流向 · 播报命中 → 题材扩散 → 天花板池">
        <Text size="sm" c="dimmed">正在采集数据…</Text>
      </SectionCard>
    );
  }
  if (state.status !== "ok") {
    return (
      <SectionCard title="资金流向 · 播报命中 → 题材扩散 → 天花板池">
        <Text size="sm" c="dimmed">数据采集中或接口异常：{state.error || state.status}</Text>
      </SectionCard>
    );
  }

  const st = state.stats;
  const ladder = Object.entries(st.ladder).map(([k, v]) => `${k}板×${v}`).join(" / ") || "无";
  const au = state.auction;
  const maxCount = Math.max(1, ...state.diffusion.map((d) => d.count));
  const maxFund = Math.max(0.01, ...state.ceiling.map((c) => c.fund_yi));

  const rowStyle = (theme: string): React.CSSProperties => ({
    ...rowBase,
    borderLeftColor: colorOf(theme),
    background: hover === theme ? `${colorOf(theme)}22` : "transparent",
    opacity: !hover || hover === theme ? 1 : 0.38,
  });
  const hoverProps = (theme: string) => ({
    onMouseEnter: () => setHover(theme),
    onMouseLeave: () => setHover(null),
  });

  return (
    <SectionCard
      title="资金流向 · 播报命中 → 题材扩散 → 天花板池"
      hint={`交易日 ${state.trade_date} · 更新于 ${state.updated_at} · ${remain}秒后刷新 · 悬停高亮链路 · 点击题材展开主导个股`}
      actions={
        <Group gap={6}>
          <Badge variant="light" color="red">涨停 {st.zt_count}</Badge>
          <Badge variant="light" color="green">炸板 {st.zb_count}</Badge>
          <Badge variant="light">封板率 {st.seal_rate ?? "-"}%</Badge>
          <Badge variant="light" color="orange">最高 {st.max_lbc}板</Badge>
          <Badge variant="light" color="gray">{ladder}</Badge>
        </Group>
      }
    >
      {state.attack && state.attack.themes.length > 0 && (
        <div style={{ marginBottom: 10, fontSize: 13, lineHeight: 1.9 }}>
          <b>🎯 资金进攻方向：</b>
          {state.attack.themes.map((t, i) => (
            <span key={t.theme} style={{ marginRight: 12 }}>
              <b>{i + 1}. {t.theme}</b> 扩散{t.count}家·主导{t.main_count}家
              {t.growth > 0 && <span style={{ color: "#ff2e4d" }}> ↑+{t.growth}</span>}
            </span>
          ))}
          {state.attack.stocks.length > 0 && (
            <div>
              <b>进攻个股（每拍占比）：</b>
              {state.attack.stocks.slice(0, 6).map((h) => (
                <span key={h.code} style={{ marginRight: 12 }}>
                  {h.name} <b style={{ color: h.pct >= 0 ? "#ff2e4d" : "#12b76a" }}>
                    {h.pct >= 0 ? "+" : ""}{h.pct.toFixed(2)}%</b>
                  <span style={{ opacity: 0.7 }}> 每拍{h.tick_share.toFixed(2)}%</span>
                </span>
              ))}
            </div>
          )}
        </div>
      )}
      <div
        ref={boardRef}
        style={{
          position: "relative", borderRadius: 12, padding: "14px 16px 10px",
          background:
            "radial-gradient(900px 320px at 18% -10%, rgba(77,125,255,.14), transparent 60%)," +
            "radial-gradient(900px 320px at 82% -10%, rgba(255,77,109,.13), transparent 60%)," +
            "linear-gradient(180deg,#0a1122,#0c1428)",
          border: "1px solid #1c2a4a", color: "#dbe4f5",
        }}
      >
        <style>{`
          .flow-wire { stroke-dasharray: 7 6; animation: flow-dash 0.85s linear infinite; }
          @keyframes flow-dash { to { stroke-dashoffset: -13; } }
          @media (prefers-reduced-motion: reduce) { .flow-wire { animation: none; } }
        `}</style>
        <svg
          style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" }}
          dangerouslySetInnerHTML={{ __html: wires }}
        />
        <div
          style={{
            position: "relative", display: "grid",
            gridTemplateColumns: "minmax(240px,1fr) minmax(200px,0.8fr) minmax(290px,1.1fr)",
            columnGap: 120,
          }}
        >
          <Stack gap={1}>
            <div style={colTitle}><span>播报命中 · 每拍占比</span><span>{state.hits.length}条</span></div>
            {state.hits.length ? state.hits.map((h) => (
              <div key={h.code} style={rowStyle(h.theme)} data-hit={h.code} data-theme={h.theme} {...hoverProps(h.theme)}>
                <span style={dim}>{h.time}</span>
                <b>{h.name}</b>
                <span style={dim}>{h.code}</span>
                <Badge size="xs" variant="light" color={h.kind === "封板" ? "red" : h.kind === "炸板" ? "green" : "yellow"}>
                  {h.kind}{h.extra ? `·${h.extra}` : ""}
                </Badge>
                <span style={right}>
                  <b style={{ color: h.pct >= 0 ? "#ff2e4d" : "#12b76a", marginRight: 6 }}>
                    {h.pct >= 0 ? "+" : ""}{h.pct.toFixed(2)}%
                  </b>
                  {h.tick_share != null && (
                    <span style={{ color: colorOf(h.theme), fontSize: 11, marginRight: 6 }}>{h.tick_share}%</span>
                  )}
                  <b style={{ color: h.progress >= 100 ? "#ff2e4d" : "#ff8fa3" }}>进度{h.progress}</b>
                </span>
              </div>
            )) : <Text size="sm" c="dimmed">暂无命中信号</Text>}
          </Stack>

          <Stack gap={1}>
            <div style={colTitle}><span>题材扩散</span><span>{state.diffusion.length}条</span></div>
            {state.diffusion.length ? state.diffusion.map((d) => {
              const color = colorOf(d.theme);
              return (
                <div key={d.theme}
                     style={{ ...rowStyle(d.theme), padding: "5px 7px", cursor: "pointer",
                              outline: selected === d.theme ? `1px solid ${color}` : "none" }}
                     data-theme-row={d.theme} {...hoverProps(d.theme)}
                     onClick={() => setSelected(selected === d.theme ? null : d.theme)}>
                  <span style={{
                    background: color, color: "#0a1122", fontWeight: 800, fontSize: 10.5,
                    borderRadius: 5, padding: "1px 6px", minWidth: 26, textAlign: "center",
                    boxShadow: `0 0 10px ${color}88`,
                  }}>{d.rank}</span>
                  <span style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
                    <b style={{ color }}>{d.theme}</b>
                    <span style={{
                      height: 4, borderRadius: 2, background: "#1c2a4a", width: 110, overflow: "hidden",
                    }}>
                      <span style={{
                        display: "block", height: "100%", borderRadius: 2,
                        width: `${(d.count / maxCount) * 100}%`,
                        background: `linear-gradient(90deg, ${color}66, ${color})`,
                      }} />
                    </span>
                  </span>
                  <span style={{ ...right, fontSize: 11.5, color: "#aebfe2" }}>
                    {d.count}家 · 主导{d.main_count} {selected === d.theme ? "▾" : "▸"}
                  </span>
                </div>
              );
            }) : <Text size="sm" c="dimmed">暂无题材扩散</Text>}
          </Stack>

          <Stack gap={1}>
            <div style={colTitle}><span>天花板池 · 封单</span><span>{state.ceiling.length}只</span></div>
            {state.ceiling.length ? state.ceiling.map((c) => (
              <div key={c.code} style={rowStyle(c.theme)} data-ceil={c.code} data-theme={c.theme} {...hoverProps(c.theme)}>
                <b>{c.name}</b>
                <span style={dim}>{c.code}</span>
                <Badge size="xs" variant="filled" color={c.lbc >= 3 ? "red" : c.lbc === 2 ? "orange" : "gray"}>
                  {c.lbc > 1 ? `${c.lbc}B` : "首"}
                </Badge>
                <span style={dim}>{c.industry}{c.zbc ? ` · 炸${c.zbc}` : ""} · 首封{c.first_time.slice(0, 5)}</span>
                <span style={{ ...right, display: "flex", alignItems: "center", gap: 6 }}>
                  <span style={{
                    display: "inline-block", height: 5, borderRadius: 3,
                    width: Math.max(6, (c.fund_yi / maxFund) * 44),
                    background: `linear-gradient(90deg, ${colorOf(c.theme)}55, ${colorOf(c.theme)})`,
                  }} />
                  <b style={{ color: "#ffd166" }}>{c.fund_yi}y</b>
                </span>
              </div>
            )) : <Text size="sm" c="dimmed">当日无涨停</Text>}
          </Stack>
        </div>
      </div>


      {selected && (() => {
        const d = state.diffusion.find((x) => x.theme === selected);
        if (!d) return null;
        const color = colorOf(d.theme);
        // 兼容旧后端 members 为代码字符串数组；主导归属用命中/天花板池的 theme 兜底
        const raw = (d.members || []) as unknown[];
        const nameOf = (code: string) =>
          state.hits.find((h) => h.code === code)?.name ||
          state.ceiling.find((c) => c.code === code)?.name || code;
        const members = raw.map((m) =>
          typeof m === "string"
            ? { code: m, name: nameOf(m),
                main: state.hits.some((h) => h.code === m && h.theme === d.theme) ||
                      state.ceiling.some((c) => c.code === m && c.theme === d.theme) }
            : (m as { code: string; name: string; main: boolean }));
        const mains = members.filter((m) => m.main);
        const others = members.filter((m) => !m.main);
        const ceilCodes = new Set(state.ceiling.map((c) => c.code));
        const hitCodes = new Set(state.hits.map((h) => h.code));
        const pctOf = (m: { code: string; pct?: number | null }) =>
          m.pct ?? state.hits.find((h) => h.code === m.code)?.pct ??
          state.ceiling.find((c) => c.code === m.code)?.pct ?? null;
        const chip = (m: { code: string; name: string; main: boolean; pct?: number | null }) => (
          <span key={m.code} style={{
            display: "inline-flex", gap: 5, alignItems: "center",
            padding: "3px 9px", borderRadius: 999, fontSize: 12,
            background: m.main ? `${color}2e` : "rgba(127,140,180,.12)",
            border: `1px solid ${m.main ? color : "#2a3a5f"}`,
            color: "#dbe4f5",
          }}>
            <b>{m.name}</b>
            <span style={{ opacity: 0.65 }}>{m.code}</span>
            {pctOf(m) != null && (
              <b style={{ color: (pctOf(m) as number) >= 0 ? "#ff2e4d" : "#12b76a" }}>
                {(pctOf(m) as number) >= 0 ? "+" : ""}{(pctOf(m) as number).toFixed(2)}%
              </b>
            )}
            {ceilCodes.has(m.code) && <Badge size="xs" variant="filled" color="red">天花板池</Badge>}
            {!ceilCodes.has(m.code) && hitCodes.has(m.code) && (
              <Badge size="xs" variant="light" color="yellow">命中</Badge>
            )}
          </span>
        );
        return (
          <div style={{
            marginTop: 10, borderRadius: 12, padding: "12px 14px",
            background: "linear-gradient(180deg,#0c1428,#0a1122)",
            border: `1px solid ${color}66`, color: "#dbe4f5",
          }}>
            <Group justify="space-between" mb={8}>
              <Text size="sm" fw={700} style={{ color }}>
                {d.rank} {d.theme} · 扩散{d.count}家 · 主导{d.main_count}家
              </Text>
              <Text size="xs" c="dimmed" style={{ cursor: "pointer" }}
                    onClick={() => setSelected(null)}>收起 ✕</Text>
            </Group>
            <Text size="xs" c="dimmed" mb={4}>主导个股（以该题材为第一归属）</Text>
            <Group gap={6} mb={others.length ? 10 : 0}>
              {mains.length ? mains.map(chip) : <Text size="xs" c="dimmed">暂无</Text>}
            </Group>
            {others.length > 0 && (
              <>
                <Text size="xs" c="dimmed" mb={4}>扩散成员（同属该题材，主导归属在其他题材）</Text>
                <Group gap={6}>{others.map(chip)}</Group>
              </>
            )}
            <Text size="xs" c="dimmed" mt={12} mb={4}>
              全部成分股（涨幅由高到低 · 盈亏比为核心反抽模型）
              {themeDetail && ` · 共${themeDetail.total}只 · 更新${themeDetail.updated_at}`}
            </Text>
            {themeLoading && <Text size="xs" c="dimmed">加载成分股与模型盈亏比中…</Text>}
            {themeDetail && themeDetail.theme === d.theme && (
              <div style={{ fontSize: 12.5 }}>
                {themeDetail.stocks.map((st) => (
                  <div key={st.code} style={{
                    display: "grid", alignItems: "center", gap: 10,
                    gridTemplateColumns: "170px 130px 90px 1fr",
                    padding: "3.5px 7px", fontSize: 12.5, whiteSpace: "nowrap",
                    borderRadius: 6, borderLeft: `3px solid ${color}`,
                  }}>
                    <span><b>{st.name}</b> <span style={dim}>{st.code}</span></span>
                    <span style={dim}>现价{st.price} · 额{st.amount_yi}亿</span>
                    <span>
                      <b style={{ color: st.pct >= 0 ? "#ff2e4d" : "#12b76a" }}>
                        {st.pct >= 0 ? "+" : ""}{st.pct.toFixed(2)}%
                      </b>
                      <span style={{ marginLeft: 10 }}>
                        {st.rr != null
                          ? <>评分{st.score} · 盈亏比 <b style={{ color: st.rr >= 2 ? "#ffd166" : "#dbe4f5" }}>{st.rr}</b>
                              {st.entry_low != null && <span style={dim}> 入场{st.entry_low}-{st.entry_high} 止损{st.stop}</span>}</>
                          : <span style={dim}>{st.verdict || "-"}</span>}
                      </span>
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        );
      })()}
      <SimpleGrid cols={{ base: 1, md: 2 }} spacing="md" mt="md">
        <Stack gap={1}>
          <Text size="xs" fw={600} c="dimmed">
            竞价强弱 · 昨日涨停今日表现（{au.phase} · 高开≥5% {au.strong}只 / 低开 {au.weak}只）
          </Text>
          {au.rows.length ? au.rows.map((r) => (
            <div key={r.code} style={{ ...rowBase, borderLeftColor: (r.pct ?? 0) >= 5 ? "#ff4d6d" : (r.pct ?? 0) >= 0 ? "#ffa940" : "#3ddc97" }}>
              <b>{r.name}</b>
              <span style={dim}>{r.code}</span>
              <Badge size="xs" variant="light" color="red">昨{r.prev_lbc > 1 ? `${r.prev_lbc}B` : "首板"}</Badge>
              <span style={dim}>{r.industry}{r.one_word ? " · 一字预判" : ""}</span>
              <span style={right}>
                <span style={dim}>额{r.amount_yi ?? "-"}亿 · 量比昨{r.amount_ratio ?? "-"}% </span>
                <b style={{ color: (r.pct ?? 0) >= 0 ? "#ff2e4d" : "#12b76a" }}>
                  {r.pct == null ? "-" : `${r.pct >= 0 ? "+" : ""}${r.pct}%`}
                </b>
              </span>
            </div>
          )) : <Text size="sm" c="dimmed">暂无昨日涨停数据</Text>}
        </Stack>
        <Stack gap={1}>
          <Group justify="space-between">
            <Text size="xs" fw={600} c="dimmed">告警流</Text>
            <Text
              size="xs" c="blue" style={{ cursor: "pointer" }}
              onClick={() => "Notification" in window && void Notification.requestPermission()}
            >
              开启浏览器通知
            </Text>
          </Group>
          {state.alerts.length ? state.alerts.map((a, i) => (
            <div key={i} style={rowBase}>
              <span style={dim}>{a.ts}</span>
              <Badge size="xs" variant="light" color={a.kind === "炸板" ? "green" : a.kind === "封板" ? "red" : "yellow"}>
                {a.kind}
              </Badge>
              <span>{a.title}</span>
              <span style={dim}>{a.detail}</span>
            </div>
          )) : (
            <Text size="sm" c="dimmed">
              暂无告警。封板/炸板/题材扩散/竞价高开将在此出现
              {state.webhook_configured ? "，并已配置 Webhook 推送" : "；设置环境变量 DQ_FLOW_WEBHOOK 可推送到飞书/企业微信/Telegram"}。
            </Text>
          )}
        </Stack>
      </SimpleGrid>
      <Text size="xs" c="dimmed" mt="sm">
        口径：进度=涨幅/涨跌幅限制×100（封板=100）；每拍占比=本轮成交额增量/当日累计成交额（快照差分近似，非逐笔）；
        题材扩散=命中与涨停个股按F10核心题材聚类，主导题材取扩散家数最高者；封单单位亿元(y)。数据源：{state.sources}。仅做数据整理与监控，不构成投资建议。
      </Text>
    </SectionCard>
  );
}
