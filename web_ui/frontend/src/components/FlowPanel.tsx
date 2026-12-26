import { useCallback, useEffect, useRef, useState } from "react";
import { Badge, Group, SimpleGrid, Stack, Text } from "@mantine/core";
import { fetchFlowState, type FlowState } from "../api";
import { SectionCard } from "./SectionCard";

/**
 * 盘中资金流向：播报命中 → 题材扩散 → 天花板池（三栏流向图）。
 * 数据由后端 flow_monitor 引擎后台刷新，本面板按 poll_seconds 倒计时轮询快照。
 * 连线：命中→主导题材（蓝），题材→天花板池个股（红）。
 */
const row: React.CSSProperties = {
  display: "flex", alignItems: "center", gap: 6, padding: "3px 4px",
  fontSize: 12.5, whiteSpace: "nowrap", overflow: "hidden",
};
const dim: React.CSSProperties = { color: "var(--mantine-color-dimmed)", fontSize: 11 };
const right: React.CSSProperties = { marginLeft: "auto", textAlign: "right" };

export function FlowPanel() {
  const [state, setState] = useState<FlowState | null>(null);
  const [remain, setRemain] = useState(20);
  const [wires, setWires] = useState("");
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
      const curve = (a: [number, number], b: [number, number], color: string) => {
        const mx = (a[0] + b[0]) / 2;
        const d = `M${a[0]},${a[1]} C${mx},${a[1]} ${mx},${b[1]} ${b[0]},${b[1]}`;
        // 底层辉光 + 上层流动虚线（CSS 动画驱动 dashoffset，形成左→右流动感）+ 两端锚点
        return `<path d="${d}" fill="none" stroke="${color}" stroke-width="5" opacity="0.16" stroke-linecap="round"/>`
          + `<path class="flow-wire" d="${d}" fill="none" stroke="${color}" stroke-width="2" opacity="0.9" stroke-linecap="round"/>`
          + `<circle cx="${a[0]}" cy="${a[1]}" r="2.6" fill="${color}"/>`
          + `<circle cx="${b[0]}" cy="${b[1]}" r="2.6" fill="${color}"/>`;
      };
      let paths = "";
      board.querySelectorAll("[data-hit]").forEach((el) => {
        const t = themeEl[(el as HTMLElement).dataset.theme!];
        if (t) paths += curve(anchor(el, "r"), anchor(t, "l"), "#4d7dff");
      });
      board.querySelectorAll("[data-ceil]").forEach((el) => {
        const t = themeEl[(el as HTMLElement).dataset.theme!];
        if (t) paths += curve(anchor(t, "r"), anchor(el, "l"), "#ff4d6d");
      });
      setWires(paths);
    };
    const raf = requestAnimationFrame(draw);
    window.addEventListener("resize", draw);
    return () => { cancelAnimationFrame(raf); window.removeEventListener("resize", draw); };
  }, [state]);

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

  return (
    <SectionCard
      title="资金流向 · 播报命中 → 题材扩散 → 天花板池"
      hint={`交易日 ${state.trade_date} · 更新于 ${state.updated_at} · ${remain}秒后刷新`}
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
      <div ref={boardRef} style={{ position: "relative" }}>
        <style>{`
          .flow-wire { stroke-dasharray: 7 6; animation: flow-dash 0.9s linear infinite; }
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
            gridTemplateColumns: "minmax(240px,1fr) minmax(190px,0.75fr) minmax(280px,1.1fr)",
            columnGap: 120,
          }}
        >
          <Stack gap={0}>
            <Text size="xs" fw={600} c="dimmed">播报命中 · 每拍占比（{state.hits.length}条）</Text>
            {state.hits.length ? state.hits.map((h) => (
              <div key={h.code} style={row} data-hit={h.code} data-theme={h.theme}>
                <span style={dim}>{h.time}</span>
                <b>{h.name}</b>
                <span style={dim}>{h.code}</span>
                <Badge size="xs" variant="light" color={h.kind === "封板" ? "red" : h.kind === "炸板" ? "green" : "yellow"}>
                  {h.kind}{h.extra ? `·${h.extra}` : ""}
                </Badge>
                <span style={right}>
                  {h.tick_share != null && <span style={{ color: "#4d7dff", fontSize: 11, marginRight: 6 }}>{h.tick_share}%</span>}
                  <b style={{ color: "#ff2e4d" }}>进度{h.progress}</b>
                </span>
              </div>
            )) : <Text size="sm" c="dimmed">暂无命中信号</Text>}
          </Stack>
          <Stack gap={0}>
            <Text size="xs" fw={600} c="dimmed">题材扩散（{state.diffusion.length}条）</Text>
            {state.diffusion.length ? state.diffusion.map((d, i) => (
              <div key={d.theme} style={row} data-theme-row={d.theme}>
                <Badge size="xs" variant={i < 3 ? "filled" : "light"} color="red">{d.rank}</Badge>
                <b>{d.theme}</b>
                <span style={{ ...right, color: "#4d7dff", fontSize: 11.5 }}>
                  {d.count}家扩散 · 主导{d.main_count}家
                </span>
              </div>
            )) : <Text size="sm" c="dimmed">暂无题材扩散</Text>}
          </Stack>
          <Stack gap={0}>
            <Text size="xs" fw={600} c="dimmed">天花板池 · 封单（{state.ceiling.length}只）</Text>
            {state.ceiling.length ? state.ceiling.map((c) => (
              <div key={c.code} style={row} data-ceil={c.code} data-theme={c.theme}>
                <b>{c.name}</b>
                <span style={dim}>{c.code}</span>
                <Badge size="xs" variant="light" color="red">{c.lbc > 1 ? `${c.lbc}B` : "首"}</Badge>
                <span style={dim}>{c.industry}{c.zbc ? ` · 炸${c.zbc}` : ""} · 首封{c.first_time.slice(0, 5)}</span>
                <span style={right}><b style={{ color: "#e8a13a" }}>{c.fund_yi}y</b></span>
              </div>
            )) : <Text size="sm" c="dimmed">当日无涨停</Text>}
          </Stack>
        </div>
      </div>

      <SimpleGrid cols={{ base: 1, md: 2 }} spacing="md" mt="md">
        <Stack gap={0}>
          <Text size="xs" fw={600} c="dimmed">
            竞价强弱 · 昨日涨停今日表现（{au.phase} · 高开≥5% {au.strong}只 / 低开 {au.weak}只）
          </Text>
          {au.rows.length ? au.rows.map((r) => (
            <div key={r.code} style={row}>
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
        <Stack gap={0}>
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
            <div key={i} style={row}>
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
