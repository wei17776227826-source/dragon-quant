import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Anchor,
  Badge,
  Button,
  Group,
  Paper,
  ScrollArea,
  Stack,
  Table,
  Text,
  Tooltip,
} from "@mantine/core";
import { IconAlertTriangle, IconInfoCircle, IconRefresh } from "@tabler/icons-react";
import { fetchReversal, type ReversalNews, type ReversalResult, type ReversalRow, type ReversalTechFlag } from "../api";
import { GlobalMoodBadge } from "./GlobalMoodBadge";
import { fmtNum, fmtPct, pnlColor } from "../utils";

const VERDICT_COLOR: Record<string, string> = {
  buy: "teal",
  watch: "yellow",
  skip: "gray",
};

const NEWS_COLOR: Record<string, string> = {
  "偏正面": "teal",
  "偏负面": "red",
  中性: "gray",
  事件待验证: "yellow",
  无: "gray",
};

/** 消息面：显示态度 + 未来几天待落地事件；无数据时静默。 */
function NewsCell({ news }: { news?: ReversalNews }) {
  if (!news || !news.items?.length) {
    return <Text size="xs" c="dimmed">—</Text>;
  }
  const upcoming = news.upcoming || [];
  const tone = news.stance || "无";
  const label = `${tone}${upcoming.length ? ` · ${upcoming.length}个事件` : ""}`;
  const tip = [
    news.note,
    ...upcoming.map((n) => `待落地：${n.date} ${n.title}`),
    ...((news.recent || []).slice(0, 3).map((n) => `近期：${n.date} ${n.title}`)),
  ].filter(Boolean).join("\n");
  return (
    <Tooltip label={tip} withArrow multiline w={320}>
      <Group gap={4} wrap="nowrap">
        <Badge size="xs" variant="light" color={NEWS_COLOR[tone] || "gray"} radius="sm">
          {label}
        </Badge>
        {(news.recent || []).slice(0, 1).map((n, i) => (
          <Anchor key={i} href={n.url} target="_blank" rel="noreferrer" size="xs" c="dimmed" lineClamp={1} style={{ maxWidth: 150 }}>
            {n.title}
          </Anchor>
        ))}
      </Group>
    </Tooltip>
  );
}

/** 实时状态：贴近均线 / 当日到目标 / 当日破位；无实时数据显示昨收口径。 */
function IntradayCell({ r }: { r: ReversalRow }) {
  const d = r.intraday || {};
  const phase = d.phase || (r.plan_basis === "live" ? "live" : "closed");
  if (r.plan_basis !== "live") {
    return <Text size="xs" c="dimmed">昨收</Text>;
  }
  if (d.error) {
    return <Text size="xs" c="dimmed">无行情</Text>;
  }
  return (
    <Tooltip
      label={[
        d.note,
        d.price != null ? `现价 ${d.price}（${d.pct ?? "?"}%）` : "",
        d.near_support ? `贴近 MA${d.near_ma}（${d.near_ma_price}）` : "",
        d.at_target ? "当日已在目标区" : "",
        d.at_stop ? "当日低点破位，注意止损" : "",
        d.source ? `来源：${d.source}` : "",
      ].filter(Boolean).join("\n")}
      withArrow multiline w={260}
    >
      <Group gap={4} wrap="nowrap">
        {d.near_support && <Badge size="xs" color="teal" variant="light">贴均线</Badge>}
        {d.at_target && <Badge size="xs" color="blue" variant="light">到目标区</Badge>}
        {d.at_stop && <Badge size="xs" color="red" variant="light">当日破位</Badge>}
        {phase !== "live" && <Text size="xs" c="dimmed">{phase}</Text>}
      </Group>
    </Tooltip>
  );
}

/** 技术面：RSI / MACD / 均线排列 / 缺口 / 摆动点；悬停看全部明细。 */
function TechCell({ r }: { r: ReversalRow }) {
  const t = r.tech;
  if (!t) {
    return <Text size="xs" c="dimmed">—</Text>;
  }
  const macd = t.macd || {};
  const ma = t.ma_alignment || {};
  const gaps = t.gaps || {};
  const swing = t.swing || {};
  const flags: ReversalTechFlag[] = r.tech_flags || [];
  const warnCount = flags.filter((f) => f.level === "warn").length;
  const rsiColor = t.rsi == null ? "dimmed" : t.rsi >= 70 ? "orange.4" : t.rsi <= 30 ? "teal.4" : "dimmed";
  const macdColor = macd.cross === "golden" ? "teal.4" : macd.cross === "dead" ? "red.4" : "dimmed";
  const maColor = ma.state === "bull" ? "teal.4" : ma.state === "bear" ? "red.4" : "dimmed";
  const upOpen = gaps.up_open || [];
  const downOpen = gaps.down_open || [];
  const tip = [
    t.rsi != null ? `RSI(14) ${t.rsi}（${t.rsi_state}）` : "RSI 数据不足",
    macd.ok ? `MACD DIF ${macd.dif} / DEA ${macd.dea} / 柱 ${macd.hist}｜${macd.note}${macd.above_zero ? "｜零轴上方" : "｜零轴下方"}` : "MACD 数据不足",
    ma.label ? `均线：${ma.label}（${ma.note}）` : "",
    ...upOpen.map((g) => `向上缺口 ${g.bottom}~${g.top}（${g.date}，未回补=支撑）`),
    ...downOpen.map((g) => `向下缺口 ${g.bottom}~${g.top}（${g.date}，未回补=压力）`),
    ...((swing.supports || []).slice(0, 2).map((x) => `摆动支撑 ${x.price}（${x.date}）`)),
    ...((swing.resistances || []).slice(0, 2).map((x) => `摆动压力 ${x.price}（${x.date}）`)),
    ...flags.map((f) => `${f.level === "warn" ? "⚠" : "·"} ${f.text}`),
  ].filter(Boolean).join("\n");
  return (
    <Tooltip label={tip} withArrow multiline w={340}>
      <Group gap={4} wrap="nowrap">
        <Text size="xs" ff="monospace" c={rsiColor}>{t.rsi != null ? t.rsi : "—"}</Text>
        <Badge size="xs" variant="light" color={macdColor} radius="sm">
          {macd.cross === "golden" ? `金叉${macd.cross_days != null ? `+${macd.cross_days}d` : ""}` : macd.cross === "dead" ? `死叉${macd.cross_days != null ? `+${macd.cross_days}d` : ""}` : "MACD—"}
        </Badge>
        <Badge size="xs" variant="light" color={maColor} radius="sm">
          {ma.state === "bull" ? "多头" : ma.state === "bear" ? "空头" : "缠绕"}
        </Badge>
        {upOpen.length > 0 && <Badge size="xs" variant="light" color="teal" radius="sm">缺口撑</Badge>}
        {downOpen.length > 0 && <Badge size="xs" variant="light" color="red" radius="sm">缺口压</Badge>}
        {warnCount > 0 && <Badge size="xs" variant="light" color="orange" radius="sm">{warnCount}警示</Badge>}
      </Group>
    </Tooltip>
  );
}

/** 均线距离单元：显示 ±x%，到位时加粗；首次触碰加「首」角标。 */
function MaCell({ r, n }: { r: ReversalRow; n: number }) {
  const s = r.supports?.[String(n)] || {};
  const dist = s.dist_pct;
  if (dist == null) return <Text size="xs" c="dimmed">—</Text>;
  const hit = (r.hit_ma ?? []).includes(n);
  const first = (r.first_hit_ma ?? []).includes(n);
  return (
    <Tooltip
      label={`MA${n} = ${fmtNum(s.ma ?? null, 2)}，收盘距均线 ${dist > 0 ? "+" : ""}${dist}%${s.touched ? "（当日穿线）" : ""}`}
      withArrow
    >
      <Text size="xs" fw={first ? 700 : hit ? 600 : 400}
            c={first ? "teal.4" : hit ? "teal.5" : "dimmed"} ff="monospace">
        {dist > 0 ? "+" : ""}{dist}%{first ? " 首" : ""}
      </Text>
    </Tooltip>
  );
}

/**
 * 「核心反抽」页签 —— 把挑战123456 的三条法则做成可执行筛选：
 * 核心标的 → 到位置（MA5/10/20/30 首次触碰）→ 到位置卖（反抽兑现位）。
 * 只读展示，不构成投资建议。
 */
export function ReversalPanel() {
  const [data, setData] = useState<ReversalResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [limit, setLimit] = useState(40);
  const [mode, setMode] = useState<"prev_close" | "live">("prev_close");

  const load = useCallback(async (force: boolean, n: number, m: "prev_close" | "live" = "prev_close") => {
    setLoading(true);
    setError(null);
    try {
      setData(await fetchReversal(force, n, m));
      setMode(m);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(false, limit, mode);
  }, [load, limit, mode]);

  const rows = data?.rows ?? [];
  const buys = rows.filter((r) => r.verdict_key === "buy");
  const counts = data?.counts;

  return (
    <Stack gap="md">
      <Group justify="space-between" align="center" wrap="wrap" gap="xs">
        <Group gap={8} wrap="wrap" align="center">
          <Text size="sm" fw={600}>核心反抽</Text>
          {counts && (
            <Text size="xs" c="dimmed">
              强势池 {counts.pool} · 已算 {counts.checked} · 可关注 {counts.buy} · 观察 {counts.watch}
              {counts.excluded_bj ? ` · 已排除北交所 ${counts.excluded_bj}` : ""}
            </Text>
          )}
          {buys.length > 0 && (
            <Badge color="teal" variant="light" radius="sm">
              明日可关注 {buys.length} 只
            </Badge>
          )}
          <GlobalMoodBadge mood={data?.global} showAdvice />
          {data?.today && (
            <Tooltip
              label={data.today.codes.length
                ? `今日可执行：${data.today.codes.join("、")}；总仓位上限 ${data.today.position_cap}`
                : "外围或位置不满足，今天没有可执行的票"}
              withArrow
              multiline
              w={280}
            >
              <Badge
                color={data.today.actionable > 0 ? "teal" : "gray"}
                variant={data.today.actionable > 0 ? "filled" : "light"}
                radius="sm"
              >
                今日可执行 {data.today.actionable} 只 · 仓位上限 {data.today.position_cap}
              </Badge>
            </Tooltip>
          )}
          {data?.bars_as_of && (
            <Tooltip
              label={data.mode === "live"
                ? "实时模式：已把今日盘面临时并入昨收日K计算，并叠加公告/资讯；只提示，不推送"
                : data.intraday_trimmed
                  ? "盘中查看：已剔除今日未完成的 K 线，按上一交易日收盘计算（否则回撤/到位会每秒跳变）"
                  : "按该交易日收盘数据计算"}
              withArrow
              multiline
              w={300}
            >
              <Badge size="xs" color={data.mode === "live" ? "teal" : data.intraday_trimmed ? "yellow" : "gray"} variant="light">
                {data.mode === "live" ? "实时盘中" : "昨收"} {data.bars_as_of}
              </Badge>
            </Tooltip>
          )}
          {data?.news_meta && (
            <Tooltip
              label={`消息面已分析 ${data.news_meta.attached ?? 0} 只（公告 + 资讯）`}
              withArrow
            >
              <Badge size="xs" color={data.mode === "live" ? "teal" : "gray"} variant="light">
                消息 {data.news_meta.attached ?? 0}
              </Badge>
            </Tooltip>
          )}
          {data?.cached && <Badge size="xs" color="gray" variant="light">缓存</Badge>}
          <Text size="xs" c="dimmed">抓取于 {data?.fetched_at ?? "—"}</Text>
        </Group>
        <Group gap="xs">
          <Text size="xs" c="dimmed">计算只数</Text>
          <Badge
            component="button"
            size="sm"
            variant="light"
            style={{ cursor: "pointer" }}
            onClick={() => setLimit(limit === 40 ? 80 : 40)}
          >
            {limit}
          </Badge>
          <Button size="xs" variant={mode === "live" ? "filled" : "light"}
                  leftSection={<IconRefresh size={14} />}
                  loading={loading}
                  onClick={() => void load(true, limit, "live")}>
            实时刷新
          </Button>
        </Group>
      </Group>

      <Alert color="blue" variant="light" icon={<IconInfoCircle size={16} />} title="口径（挑战123456「核心反抽」）">
        <Text size="xs">
          评分 = 核心强度 40（60日涨幅+近20日涨停次数+最高连板）+ 到位度 30（距 MA5/10/20/30，
          <b>首次触碰</b>加分）+ 反抽空间 15（距 20 日高点回撤 8~25% 最佳）+ 底背离 15。
          <b>当日涨停的不给买点</b>（他明确不打板，等回踩）。「明日可关注」需同时满足：≥75 分、
          到均线位置、回撤 ≥8%。均线口径为<b>前复权日K</b>。
          <b>已排除北交所</b>（8/4/920 开头，未开通交易权限）。
          <br />
          <b>实时刷新</b> = 手动触发，把<b>今日实时盘面</b>临时并入昨收日K计算，并叠加公告与
          东财资讯（含未来几天待落地事件）。不轮询、不推送；消息面只做<b>风险/事件提示</b>，
          不构成预测。
          <br />
          <b>点位口诀</b>：买点 = 首次触碰的<b>最高级别均线</b> ±2%（MA30 优先，=10 周线）；
          止损 = 跌破该均线且跌破 MA30 3%（认错）；目标 = 前高附近集中兑现；盈亏比 &lt;2 仓位减半。
          <br />
          <b>技术面列</b>（不参与打分，只做执行闸门，<b>只降级不升级</b>）：RSI(14)、MACD 金叉/死叉天数与柱体、
          均线排列（多头/空头/缠绕）、<b>未回补缺口</b>（向上=支撑、向下=压力）、摆动高低点。
          RSI≥80 或 MACD 刚死叉且绿柱放大 → 降为「等回踩 / 最多小仓」；头顶缺口压力在 1.5% 内 → 不追。
        </Text>
      </Alert>

      {error && (
        <Alert color="red" variant="light" title="核心反抽获取失败" icon={<IconAlertTriangle size={16} />}>
          <Text size="sm">{error}</Text>
        </Alert>
      )}
      {data?.degraded && (
        <Alert color="orange" variant="light" title="强势池已降级（不是报错，仍可用）"
               icon={<IconAlertTriangle size={16} />}>
          <Text size="sm">{data.degraded}</Text>
        </Alert>
      )}
      {data?.error && (
        <Alert color="orange" variant="light" title="数据源告警" icon={<IconAlertTriangle size={16} />}>
          <Text size="sm">{data.error}</Text>
        </Alert>
      )}

      <Paper withBorder radius="md" style={{ overflow: "hidden" }}>
        <ScrollArea>
          <Table highlightOnHover withTableBorder verticalSpacing="xs" fz="xs" miw={1980}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>代码 / 名称</Table.Th>
                <Table.Th>板块</Table.Th>
                <Table.Th ta="right">现价/收盘</Table.Th>
                <Table.Th ta="right">今日</Table.Th>
                <Table.Th ta="right">60日</Table.Th>
                <Table.Th ta="right">距MA5</Table.Th>
                <Table.Th ta="right">距MA10</Table.Th>
                <Table.Th ta="right">距MA20</Table.Th>
                <Table.Th ta="right">距MA30</Table.Th>
                <Table.Th ta="right">20日回撤</Table.Th>
                <Table.Th ta="center">涨停/连板</Table.Th>
                <Table.Th ta="center">底背离</Table.Th>
                <Table.Th>技术面</Table.Th>
                <Table.Th ta="right">量比</Table.Th>
                <Table.Th ta="right">买点区间</Table.Th>
                <Table.Th ta="right">止损</Table.Th>
                <Table.Th ta="right">目标（前高）</Table.Th>
                <Table.Th ta="right">盈亏比</Table.Th>
                <Table.Th>今日执行</Table.Th>
                <Table.Th>实时状态</Table.Th>
                <Table.Th>消息面</Table.Th>
                <Table.Th ta="right">评分</Table.Th>
                <Table.Th>结论</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.length === 0 ? (
                <Table.Tr>
                  <Table.Td colSpan={22}>
                    <Text ta="center" c="dimmed" py={28}>
                      {loading ? "正在拉日K并计算…" : "本轮没有筛出标的"}
                    </Text>
                  </Table.Td>
                </Table.Tr>
              ) : (
                rows.map((r) => (
                  <Table.Tr key={r.code}>
                    <Table.Td>
                      <Group gap={6} wrap="nowrap">
                        <Text size="xs" ff="monospace">{r.code}</Text>
                        <Text size="xs" fw={600}>{r.name}</Text>
                      </Group>
                    </Table.Td>
                    <Table.Td><Text size="xs" c="dimmed">{r.sector || "—"}</Text></Table.Td>
                    <Table.Td ta="right">
                      <Tooltip label={r.plan_basis === "live" ? "实时现价口径" : "上一交易日收盘口径"} withArrow>
                        <Text size="xs" ff="monospace" c={r.plan_basis === "live" ? "blue.4" : undefined}>
                          {fmtNum(r.close, 2)}
                        </Text>
                      </Tooltip>
                    </Table.Td>
                    <Table.Td ta="right">
                      <Text size="xs" fw={600} c={pnlColor(r.pct)}>{fmtPct(r.pct)}</Text>
                    </Table.Td>
                    <Table.Td ta="right">
                      <Text size="xs" c={pnlColor(r.sixty_pct)}>{fmtPct(r.sixty_pct)}</Text>
                    </Table.Td>
                    <Table.Td ta="right"><MaCell r={r} n={5} /></Table.Td>
                    <Table.Td ta="right"><MaCell r={r} n={10} /></Table.Td>
                    <Table.Td ta="right"><MaCell r={r} n={20} /></Table.Td>
                    <Table.Td ta="right"><MaCell r={r} n={30} /></Table.Td>
                    <Table.Td ta="right">
                      <Text size="xs">{r.drawdown_pct != null ? `${r.drawdown_pct}%` : "—"}</Text>
                    </Table.Td>
                    <Table.Td ta="center">
                      <Text size="xs">{r.limits20} / {r.max_board}</Text>
                    </Table.Td>
                    <Table.Td ta="center">
                      {r.divergence?.ok
                        ? <Badge size="xs" color="teal" variant="light">背离</Badge>
                        : <Text size="xs" c="dimmed">—</Text>}
                    </Table.Td>
                    <Table.Td><TechCell r={r} /></Table.Td>
                    <Table.Td ta="right">
                      <Text size="xs">{r.vol_ratio != null ? r.vol_ratio : "—"}</Text>
                    </Table.Td>
                    <Table.Td ta="right">
                      {r.plan?.ok ? (
                        <Tooltip
                          label={`买点轴 MA${r.plan.entry_ma}（${r.plan.entry_mid}）±2%；建议仓位 ${r.plan.position_pct}（${r.plan.position_note}）${r.score_result ? `；已保存买点 ${r.score_result.saved_at ?? ""}` : ""}`}
                          withArrow
                          multiline
                          w={260}
                        >
                          <Text size="xs" fw={600} ff="monospace" c={r.verdict_key === "buy" ? "teal.4" : undefined}>
                            {fmtNum(r.plan.entry_low ?? null, 2)}–{fmtNum(r.plan.entry_high ?? null, 2)}
                            {r.plan.needs_pullback && (
                              <Text span size="xs" c="yellow.4"> 等回踩</Text>
                            )}
                          </Text>
                        </Tooltip>
                      ) : (
                        <Text size="xs" c="dimmed">—</Text>
                      )}
                    </Table.Td>
                    <Table.Td ta="right">
                      {r.plan?.ok && r.plan.stop != null ? (
                        <Tooltip
                          label={`跌破 MA${r.plan.entry_ma} 且不收回即认错（约 ${r.plan.stop_pct}%）`}
                          withArrow
                        >
                          <Text size="xs" ff="monospace" c="red.4">
                            {fmtNum(r.plan.stop, 2)}
                            <Text span size="xs" c="dimmed"> ({r.plan.stop_pct}%)</Text>
                          </Text>
                        </Tooltip>
                      ) : (
                        <Text size="xs" c="dimmed">—</Text>
                      )}
                    </Table.Td>
                    <Table.Td ta="right">
                      {r.plan?.target1 != null ? (
                        <Tooltip
                          label={`前高 ${r.high20}；目标1 到前高附近兑现（${r.plan.target1_pct}%），目标2 放量突破才看（${r.plan.target2}）`}
                          withArrow
                          multiline
                          w={280}
                        >
                          <Text size="xs" ff="monospace" c="teal.4">
                            {fmtNum(r.plan.target1, 2)}
                            <Text span size="xs" c="dimmed"> (+{r.plan.target1_pct}%)</Text>
                          </Text>
                        </Tooltip>
                      ) : (
                        <Text size="xs" c="dimmed">—</Text>
                      )}
                    </Table.Td>
                    <Table.Td ta="right">
                      <Text size="xs" fw={600}
                            c={r.plan?.rr == null ? "dimmed" : r.plan.rr >= 2 ? "teal.4" : "orange.4"}>
                        {r.plan?.rr != null ? `${r.plan.rr}` : "—"}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Tooltip
                        label={`${r.plan?.today_reason || ""}${r.plan?.sell_hint ? ` ｜卖法：${r.plan.sell_hint}` : ""}`}
                        withArrow
                        multiline
                        w={260}
                      >
                        <Badge
                          size="xs"
                          radius="sm"
                          variant={r.plan?.today_action === "执行" ? "filled" : "light"}
                          color={
                            r.plan?.today_action === "执行" ? "teal"
                              : r.plan?.today_action === "小仓试" ? "yellow"
                                : r.plan?.today_action === "等回踩" ? "blue"
                                  : "gray"
                          }
                        >
                          {r.plan?.today_action || "—"}
                          {r.plan?.today_position
                            && r.plan.today_action !== "不做"
                            && r.plan.today_action !== "等回踩"
                            ? ` ${r.plan.today_position}` : ""}
                        </Badge>
                      </Tooltip>
                    </Table.Td>
                    <Table.Td><IntradayCell r={r} /></Table.Td>
                    <Table.Td><NewsCell news={r.news} /></Table.Td>
                    <Table.Td ta="right">
                      <Tooltip
                        label={`核心 ${r.score_parts.core} + 到位 ${r.score_parts.position} + 空间 ${r.score_parts.space} + 背离 ${r.score_parts.divergence}`}
                        withArrow
                      >
                        <Text size="xs" fw={700}>{r.score}</Text>
                      </Tooltip>
                    </Table.Td>
                    <Table.Td>
                      <Badge size="xs" color={VERDICT_COLOR[r.verdict_key] || "gray"} variant="light" radius="sm">
                        {r.verdict}
                      </Badge>
                    </Table.Td>
                  </Table.Tr>
                ))
              )}
            </Table.Tbody>
          </Table>
        </ScrollArea>
      </Paper>

      <Group gap="md" wrap="wrap">
        {Object.entries(data?.sources ?? {}).map(([k, s]) => (
          <Anchor key={k} href={s.url} target="_blank" rel="noreferrer" size="xs" c="dimmed">
            数据源·{s.name}
          </Anchor>
        ))}
        <Text size="xs" c="dimmed">
          卖出参考（他的「到位置卖」）：反抽到首碰的均线上方 / 20 日高点附近集中兑现；跌破 MA30 视为趋势破坏。
          <b>仅筛选参考，不构成投资建议。</b>
        </Text>
      </Group>
    </Stack>
  );
}
