import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActionIcon,
  Alert,
  Badge,
  Button,
  Group,
  Modal,
  NumberInput,
  Paper,
  SimpleGrid,
  Stack,
  Text,
  TextInput,
  Tooltip,
} from "@mantine/core";
import { DatePickerInput } from "@mantine/dates";
import {
  IconAlertTriangle,
  IconInfoCircle,
  IconPencil,
  IconPlus,
  IconRefresh,
  IconTrash,
} from "@tabler/icons-react";
import dayjs from "dayjs";
import {
  addHolding,
  clearHoldings,
  deleteHolding,
  fetchHoldings,
  updateHolding,
  DEFAULT_SL_PCT,
  DEFAULT_TP_PCT,
  type Holding,
  type HoldingsPayload,
  type HoldingPatch,
  type MonitorHoldingEval,
  type MonitorHoldingsSummary,
} from "../api";
import {
  errText,
  fmtCnDate,
  fmtInt,
  fmtNum,
  fmtPct,
  pctColor,
  todayIso,
} from "../utils";
import { DataTable, type Column } from "./DataTable";
import { SectionCard } from "./SectionCard";

/** 盘中判定动作 → 徽章配色（止盈红=落袋、止损青、保本黄、持有灰）。 */
const ACTION_META: Record<string, { color: string; filled: boolean }> = {
  止盈: { color: "red", filled: true },
  止损: { color: "teal", filled: true },
  保本: { color: "yellow", filled: false },
  持有: { color: "gray", filled: false },
  待行情: { color: "gray", filled: false },
};

/** 需要用户动手的三个动作（其余是「继续拿着」）。 */
const ALERT_ACTIONS = new Set(["止盈", "止损", "保本"]);

/** 清空全部需要输入的确认词。 */
const CLEAR_WORD = "清空持仓";

/** 表格行 = REST 持仓（真相）+ 盘中判定（叠加现价/浮盈/动作）。 */
interface HoldingRow {
  h: Holding;
  ev: MonitorHoldingEval | null;
}

interface FormState {
  code: string;
  name: string;
  qty: number | string;
  cost: number | string;
  buyDate: string;
  tpAbs: number | string;
  tpPct: number | string;
  slAbs: number | string;
  slPct: number | string;
  note: string;
}

interface EditState extends FormState {
  id: string;
}

const EMPTY_FORM: FormState = {
  code: "",
  name: "",
  qty: 1000,
  cost: "",
  buyDate: todayIso(),
  tpAbs: "",
  tpPct: DEFAULT_TP_PCT,
  slAbs: "",
  slPct: DEFAULT_SL_PCT,
  note: "",
};

function toNum(v: number | string): number | null {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  const s = v.trim();
  if (!s) return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

interface Parsed {
  qty: number;
  cost: number;
  tpAbs: number;
  tpPct: number;
  slAbs: number;
  slPct: number;
}

type Validated = { ok: true; parsed: Parsed } | { ok: false; msg: string };

/**
 * 本地校验（与后端同一套规则，先把错误说清楚，别等 400）。
 * 后端 `HoldingStore.add` 的口径：qty 必须是 100 的整数倍、cost 必须 > 0。
 */
function validate(v: FormState, needCode: boolean): Validated {
  if (needCode) {
    const code = v.code.trim();
    if (!code) return { ok: false, msg: "请填写股票代码（6 位数字，如 002640）" };
    if (!/^\d{6}$/.test(code)) return { ok: false, msg: "股票代码应为 6 位数字（如 002640）" };
  }
  const qty = toNum(v.qty);
  if (qty == null || qty <= 0) return { ok: false, msg: "股数必须大于 0" };
  if (qty % 100 !== 0) return { ok: false, msg: "股数必须是 100 的整数倍（A 股一手）" };
  const cost = toNum(v.cost);
  if (cost == null || cost <= 0) return { ok: false, msg: "成本价必须大于 0" };

  const tpAbs = toNum(v.tpAbs) ?? 0;
  const slAbs = toNum(v.slAbs) ?? 0;
  const tpPct = toNum(v.tpPct) ?? 0;
  const slPct = toNum(v.slPct) ?? 0;
  if (tpAbs < 0 || slAbs < 0) return { ok: false, msg: "止盈/止损价不能为负数" };
  if (tpPct < 0 || slPct < 0) return { ok: false, msg: "止盈/止损百分比不能为负数" };
  if (tpAbs === 0 && tpPct === 0) {
    return { ok: false, msg: `止盈请至少填绝对价或百分比（留空默认 +${DEFAULT_TP_PCT}%）` };
  }
  if (slAbs === 0 && slPct === 0) {
    return { ok: false, msg: `止损请至少填绝对价或百分比（留空默认 -${DEFAULT_SL_PCT}%）` };
  }
  if (tpAbs > 0 && tpAbs <= cost) return { ok: false, msg: "绝对止盈价应高于成本价" };
  if (slAbs > 0 && slAbs >= cost) return { ok: false, msg: "绝对止损价应低于成本价" };
  return { ok: true, parsed: { qty, cost, tpAbs, tpPct, slAbs, slPct } };
}

/** 止盈/止损价 + 取值方式（绝对价 or 百分比），让用户知道这个价怎么来的。 */
function PriceCell({
  price,
  abs,
  pct,
  drop = false,
}: {
  price: number;
  abs: number;
  pct: number;
  /** 止损列：百分比是「低于成本」的幅度，显示成 -4.0% 而不是 +4.0% */
  drop?: boolean;
}) {
  return (
    <Stack gap={0} align="flex-end">
      <Text size="sm">{fmtNum(price)}</Text>
      <Text size="xs" c="dimmed">
        {abs > 0 ? "绝对价" : `${drop ? "-" : "+"}${fmtNum(Math.abs(pct), 1)}%`}
      </Text>
    </Stack>
  );
}

function Stat({
  label,
  value,
  hint,
  color,
}: {
  label: string;
  value: string;
  hint?: string;
  color?: string;
}) {
  return (
    <Paper withBorder radius="sm" p="xs">
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text size="sm" fw={700} c={color}>
        {value}
      </Text>
      {hint && (
        <Text size="xs" c="dimmed">
          {hint}
        </Text>
      )}
    </Paper>
  );
}

interface Strip {
  live: boolean;
  count: number;
  market_value: number | null;
  cost_amount: number;
  pnl_amount: number | null;
  pnl_pct: number | null;
  alerts: number | null;
}

interface Props {
  /** 监测流下发的逐条持仓判定；有值时覆盖 REST 的现价/浮盈/动作 */
  liveHoldings: MonitorHoldingEval[];
  /** 监测流下发的持仓汇总；未运行时为 null */
  liveSummary: MonitorHoldingsSummary | null;
  /** 父页面「刷新」自增计数：变化即重新拉取 */
  refreshToken: number;
}

/**
 * 我的持仓：记录真实买入 + 盘中止盈止损判定。
 *
 * 两条数据源：REST `/api/holdings`（记录本身，增删改）与监测流的
 * `tick.holdings` / `tick.holdings_summary`（现价、浮盈、该不该卖）。
 * 记录字段永远以 REST 为准，行情相关字段有实时值就覆盖。
 */
export function HoldingsPanel({ liveHoldings, liveSummary, refreshToken }: Props) {
  const [data, setData] = useState<HoldingsPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [busy, setBusy] = useState(false);
  const [edit, setEdit] = useState<EditState | null>(null);
  const [editBusy, setEditBusy] = useState(false);
  const [toDelete, setToDelete] = useState<Holding | null>(null);
  const [delBusy, setDelBusy] = useState(false);
  const [clearOpen, setClearOpen] = useState(false);
  const [clearWord, setClearWord] = useState("");
  const [clearBusy, setClearBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await fetchHoldings());
    } catch (e) {
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshToken]);

  // 监测流里出现了本地列表还没有的持仓（别处刚加的）→ 补一次 REST 对账，避免一直不显示
  const knownIds = useMemo(
    () => new Set((data?.holdings ?? []).map((h) => h.id)),
    [data]
  );
  const resyncedRef = useRef(false);
  useEffect(() => {
    if (!data) return;
    const missing = liveHoldings.some((e) => e.id !== "" && !knownIds.has(e.id));
    if (missing && !resyncedRef.current) {
      resyncedRef.current = true;
      void load();
    } else if (!missing) {
      resyncedRef.current = false;
    }
  }, [data, knownIds, liveHoldings, load]);

  const rows = useMemo<HoldingRow[]>(() => {
    const byId = new Map(liveHoldings.map((e) => [e.id, e]));
    const byCode = new Map<string, MonitorHoldingEval>();
    for (const e of liveHoldings) if (!byCode.has(e.code)) byCode.set(e.code, e);
    return (data?.holdings ?? []).map((h) => ({
      h,
      ev: byId.get(h.id) ?? byCode.get(h.code) ?? null,
    }));
  }, [data, liveHoldings]);

  const strip = useMemo<Strip>(() => {
    if (liveSummary) {
      return { live: true, ...liveSummary };
    }
    const hasLive = rows.some((r) => r.ev !== null);
    return {
      live: false,
      count: rows.length,
      market_value: null,
      cost_amount: data?.cost_amount ?? 0,
      pnl_amount: null,
      pnl_pct: null,
      alerts: hasLive ? rows.filter((r) => r.ev && ALERT_ACTIONS.has(r.ev.action)).length : null,
    };
  }, [liveSummary, rows, data]);

  const onAdd = useCallback(async () => {
    setNotice(null);
    setError(null);
    const v = validate(form, true);
    if (!v.ok) {
      setError(v.msg);
      return;
    }
    setBusy(true);
    try {
      const h = await addHolding({
        code: form.code.trim(),
        name: form.name.trim(),
        qty: v.parsed.qty,
        cost: v.parsed.cost,
        buy_date: form.buyDate || todayIso(),
        take_profit: v.parsed.tpAbs,
        stop_loss: v.parsed.slAbs,
        take_profit_pct: v.parsed.tpPct,
        stop_loss_pct: v.parsed.slPct,
        note: form.note.trim(),
      });
      setNotice(
        `已记录 ${h.code}${h.name ? ` ${h.name}` : ""}：${fmtInt(h.qty)} 股 · 成本 ${fmtNum(
          h.cost
        )} · 止盈 ${fmtNum(h.tp_price)} / 止损 ${fmtNum(h.sl_price)}` +
          (h.sellable_today ? "" : "（今日买入，T+1 明日才可卖）")
      );
      // 清空表单，但保留买入日期，方便连续录入同一天的多笔
      setForm({ ...EMPTY_FORM, buyDate: form.buyDate });
      await load();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  }, [form, load]);

  const openEdit = useCallback((h: Holding) => {
    setNotice(null);
    setError(null);
    setEdit({
      id: h.id,
      code: h.code,
      name: h.name,
      qty: h.qty,
      cost: h.cost,
      buyDate: h.buy_date,
      tpAbs: h.take_profit > 0 ? h.take_profit : "",
      tpPct: h.take_profit_pct,
      slAbs: h.stop_loss > 0 ? h.stop_loss : "",
      slPct: h.stop_loss_pct,
      note: h.note,
    });
  }, []);

  const onEditSave = useCallback(async () => {
    if (!edit) return;
    setError(null);
    const v = validate(edit, false);
    if (!v.ok) {
      setError(v.msg);
      return;
    }
    // 绝对价显式发 0：后端只忽略空串/null，发 0 才能把「改成百分比」真正落库
    const patch: HoldingPatch = {
      qty: v.parsed.qty,
      cost: v.parsed.cost,
      buy_date: edit.buyDate || todayIso(),
      take_profit: v.parsed.tpAbs,
      stop_loss: v.parsed.slAbs,
      take_profit_pct: v.parsed.tpPct,
      stop_loss_pct: v.parsed.slPct,
      note: edit.note.trim(),
    };
    if (edit.name.trim()) patch.name = edit.name.trim();
    setEditBusy(true);
    try {
      const h = await updateHolding(edit.id, patch);
      setEdit(null);
      setNotice(
        `已更新 ${h.code}：${fmtInt(h.qty)} 股 · 成本 ${fmtNum(h.cost)} · 止盈 ${fmtNum(
          h.tp_price
        )} / 止损 ${fmtNum(h.sl_price)}`
      );
      await load();
    } catch (e) {
      setError(errText(e));
    } finally {
      setEditBusy(false);
    }
  }, [edit, load]);

  const onDelete = useCallback(async () => {
    if (!toDelete) return;
    setError(null);
    setDelBusy(true);
    try {
      await deleteHolding(toDelete.id);
      setNotice(`已删除 ${toDelete.code}${toDelete.name ? ` ${toDelete.name}` : ""}`);
      setToDelete(null);
      await load();
    } catch (e) {
      setError(errText(e));
      setToDelete(null);
    } finally {
      setDelBusy(false);
    }
  }, [toDelete, load]);

  const onClearAll = useCallback(async () => {
    setError(null);
    setClearBusy(true);
    try {
      const removed = await clearHoldings();
      setNotice(`已清空全部持仓（${removed} 笔）`);
      setClearOpen(false);
      setClearWord("");
      await load();
    } catch (e) {
      setError(errText(e));
    } finally {
      setClearBusy(false);
    }
  }, [load]);

  const columns = useMemo<Column<HoldingRow>[]>(
    () => [
      {
        key: "code",
        label: "代码",
        render: ({ h }) => (
          <Text size="sm" ff="monospace">
            {h.code}
          </Text>
        ),
      },
      { key: "name", label: "名称", render: ({ h }) => <Text size="sm">{h.name || "—"}</Text> },
      {
        key: "qty",
        label: "股数",
        align: "right",
        render: ({ h }) => (
          <Group gap={6} justify="flex-end" wrap="nowrap">
            <Text size="sm">{fmtInt(h.qty)}</Text>
            {!h.sellable_today && (
              <Tooltip
                withArrow
                openDelay={300}
                label={`${fmtCnDate(h.buy_date)} 买入，A 股 T+1：今天卖不了，明日开盘才可执行`}
              >
                <Badge size="xs" radius="sm" color="yellow" variant="light">
                  T+1 明日可卖
                </Badge>
              </Tooltip>
            )}
          </Group>
        ),
      },
      {
        key: "cost",
        label: "成本",
        align: "right",
        render: ({ h }) => <Text size="sm">{fmtNum(h.cost)}</Text>,
      },
      {
        key: "tp",
        label: "止盈价",
        align: "right",
        render: ({ h }) => (
          <PriceCell price={h.tp_price} abs={h.take_profit} pct={h.take_profit_pct} />
        ),
      },
      {
        key: "sl",
        label: "止损价",
        align: "right",
        render: ({ h }) => (
          <PriceCell price={h.sl_price} abs={h.stop_loss} pct={h.stop_loss_pct} drop />
        ),
      },
      {
        key: "amount",
        label: "成本额",
        align: "right",
        render: ({ h }) => <Text size="sm">{fmtInt(h.cost_amount)}</Text>,
      },
      {
        key: "price",
        label: "现价",
        align: "right",
        render: ({ ev }) =>
          ev ? (
            <Text size="sm">{fmtNum(ev.price)}</Text>
          ) : (
            <Text size="sm" c="dimmed">
              —
            </Text>
          ),
      },
      {
        key: "pnl",
        label: "浮动盈亏",
        align: "right",
        render: ({ ev }) =>
          ev ? (
            <Text size="sm" fw={600} c={pctColor(ev.pct)}>
              {fmtInt(ev.pnl_amount)}（{fmtPct(ev.pct)}）
            </Text>
          ) : (
            <Text size="sm" c="dimmed">
              —
            </Text>
          ),
      },
      {
        key: "action",
        label: "动作",
        render: ({ ev }) => {
          if (!ev) {
            return (
              <Text size="xs" c="dimmed">
                待行情
              </Text>
            );
          }
          const meta = ACTION_META[ev.action] ?? { color: "gray", filled: false };
          return (
            <Stack gap={2} align="flex-start">
              <Tooltip
                withArrow
                openDelay={300}
                disabled={ev.reasons.length === 0}
                label={ev.reasons.join("；")}
              >
                <Badge
                  size="sm"
                  radius="sm"
                  color={meta.color}
                  variant={meta.filled ? "filled" : "light"}
                >
                  {ev.action}
                </Badge>
              </Tooltip>
              {ALERT_ACTIONS.has(ev.action) && !ev.executable && (
                <Text size="xs" c="orange.4">
                  待明日执行（T+1）
                </Text>
              )}
            </Stack>
          );
        },
      },
      {
        key: "hold_days",
        label: "持有天数",
        align: "right",
        render: ({ ev }) =>
          ev ? (
            <Text size="sm">{ev.hold_days} 天</Text>
          ) : (
            <Text size="sm" c="dimmed">
              —
            </Text>
          ),
      },
      {
        key: "ops",
        label: "操作",
        render: ({ h }) => (
          <Group gap={4} wrap="nowrap">
            <Tooltip withArrow openDelay={300} label="编辑这笔持仓">
              <ActionIcon
                size="sm"
                variant="subtle"
                color="gray"
                aria-label={`编辑 ${h.code}`}
                onClick={() => openEdit(h)}
              >
                <IconPencil size={14} />
              </ActionIcon>
            </Tooltip>
            <Tooltip withArrow openDelay={300} label="删除这笔持仓">
              <ActionIcon
                size="sm"
                variant="subtle"
                color="red"
                aria-label={`删除 ${h.code}`}
                onClick={() => setToDelete(h)}
              >
                <IconTrash size={14} />
              </ActionIcon>
            </Tooltip>
          </Group>
        ),
      },
    ],
    [openEdit]
  );

  const rowBackground = useCallback(({ ev }: HoldingRow) => {
    if (!ev) return undefined;
    if (ev.action === "止盈") return "rgba(224, 49, 49, 0.12)";
    if (ev.action === "止损") return "rgba(12, 166, 120, 0.12)";
    if (ev.action === "保本") return "rgba(250, 176, 5, 0.12)";
    return undefined;
  }, []);

  const liveCount = rows.filter((r) => r.ev !== null).length;

  return (
    <SectionCard
      title="我的持仓"
      hint={
        data
          ? `${data.count} 笔 · 成本合计 ${fmtInt(data.cost_amount)} 元${
              liveCount > 0 ? ` · 其中 ${liveCount} 笔有盘中实时判定` : ""
            }`
          : "记录真实买入，盘中对照现价给止盈止损提示"
      }
      actions={
        <Group gap="xs" wrap="nowrap">
          <Badge color={strip.live ? "teal" : "gray"} variant="light" radius="sm">
            {strip.live ? "实时判定" : "无实时流"}
          </Badge>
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
          <Button
            size="xs"
            variant="light"
            color="red"
            leftSection={<IconTrash size={14} />}
            disabled={rows.length === 0}
            onClick={() => {
              setClearWord("");
              setClearOpen(true);
            }}
          >
            清空全部
          </Button>
        </Group>
      }
    >
      <Stack gap="sm">
        <SimpleGrid cols={{ base: 2, sm: 4 }} spacing="xs">
          <Stat
            label="总市值"
            value={strip.market_value == null ? "—" : `${fmtInt(strip.market_value)} 元`}
            hint={strip.live ? "按盘中现价" : "需要监测流"}
          />
          <Stat label="总成本" value={`${fmtInt(strip.cost_amount)} 元`} hint={`${strip.count} 笔`} />
          <Stat
            label="总浮盈"
            value={
              strip.pnl_amount == null
                ? "—"
                : `${fmtInt(strip.pnl_amount)} 元（${fmtPct(strip.pnl_pct)}）`
            }
            color={strip.pnl_amount == null ? undefined : pctColor(strip.pnl_pct)}
            hint={strip.live ? "市值 − 成本" : "需要监测流"}
          />
          <Stat
            label="触发提醒"
            value={strip.alerts == null ? "—" : `${strip.alerts} 只`}
            color={strip.alerts != null && strip.alerts > 0 ? "red.4" : undefined}
            hint="止盈 / 止损 / 保本"
          />
        </SimpleGrid>

        <Text size="xs" c="dimmed" style={{ overflowWrap: "anywhere" }}>
          {strip.live
            ? "行情与动作来自「盘中监测」实时流（连续竞价默认每 5 分钟一次、竞价每 5 秒一次）。"
            : "监测未运行：现价/浮盈/动作留空，点顶部「开始监测」后自动填入。"}
          {data?.path ? ` 持仓文件：${data.path}` : ""}
        </Text>

        <Paper withBorder radius="sm" p="sm">
          <Stack gap="xs">
            <Group gap={6} align="center">
              <IconPlus size={14} />
              <Text size="sm" fw={600}>
                记录买入
              </Text>
              <Text size="xs" c="dimmed">
                止盈/止损默认按百分比 +{DEFAULT_TP_PCT}% / -{DEFAULT_SL_PCT}%；填了绝对价则绝对价优先
              </Text>
            </Group>
            <SimpleGrid cols={{ base: 1, xs: 2, sm: 3, lg: 5 }} spacing="xs">
              <TextInput
                size="xs"
                label="代码"
                placeholder="002640"
                required
                value={form.code}
                onChange={(e) => setForm((p) => ({ ...p, code: e.currentTarget.value }))}
              />
              <TextInput
                size="xs"
                label="名称"
                placeholder="可留空"
                value={form.name}
                onChange={(e) => setForm((p) => ({ ...p, name: e.currentTarget.value }))}
              />
              <NumberInput
                size="xs"
                label="股数"
                description="100 的整数倍"
                step={100}
                min={100}
                value={form.qty}
                onChange={(v) => setForm((p) => ({ ...p, qty: v }))}
              />
              <NumberInput
                size="xs"
                label="成本价"
                description="元"
                step={0.01}
                min={0}
                decimalScale={3}
                value={form.cost}
                onChange={(v) => setForm((p) => ({ ...p, cost: v }))}
              />
              <DatePickerInput
                size="xs"
                label="买入日期"
                description="T+1 判定依据"
                valueFormat="YYYY年M月D日"
                value={form.buyDate ? dayjs(form.buyDate).toDate() : null}
                onChange={(d) =>
                  setForm((p) => ({ ...p, buyDate: d ? dayjs(d).format("YYYY-MM-DD") : "" }))
                }
                clearable={false}
              />
              <NumberInput
                size="xs"
                label="止盈价（绝对）"
                description="填了就忽略百分比"
                step={0.01}
                min={0}
                decimalScale={3}
                value={form.tpAbs}
                onChange={(v) => setForm((p) => ({ ...p, tpAbs: v }))}
              />
              <NumberInput
                size="xs"
                label="止盈（%）"
                description={`默认 +${DEFAULT_TP_PCT}`}
                step={0.5}
                min={0}
                value={form.tpPct}
                onChange={(v) => setForm((p) => ({ ...p, tpPct: v }))}
              />
              <NumberInput
                size="xs"
                label="止损价（绝对）"
                description="填了就忽略百分比"
                step={0.01}
                min={0}
                decimalScale={3}
                value={form.slAbs}
                onChange={(v) => setForm((p) => ({ ...p, slAbs: v }))}
              />
              <NumberInput
                size="xs"
                label="止损（%）"
                description={`默认 -${DEFAULT_SL_PCT}`}
                step={0.5}
                min={0}
                value={form.slPct}
                onChange={(v) => setForm((p) => ({ ...p, slPct: v }))}
              />
              <TextInput
                size="xs"
                label="备注"
                placeholder="可选"
                value={form.note}
                onChange={(e) => setForm((p) => ({ ...p, note: e.currentTarget.value }))}
              />
            </SimpleGrid>
            <Group gap="xs">
              <Button
                size="xs"
                leftSection={<IconPlus size={14} />}
                loading={busy}
                onClick={() => void onAdd()}
              >
                记录买入
              </Button>
              <Text size="xs" c="dimmed">
                持仓只写本地 holdings.json，不动数据库；成本额 = 成本价 × 股数。
              </Text>
            </Group>
          </Stack>
        </Paper>

        {notice && (
          <Alert variant="light" color="teal" withCloseButton onClose={() => setNotice(null)}>
            <Text size="sm">{notice}</Text>
          </Alert>
        )}

        {error && (
          <Alert
            variant="light"
            color="red"
            icon={<IconAlertTriangle size={16} />}
            title="持仓操作未成功"
            withCloseButton
            onClose={() => setError(null)}
          >
            <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
              {error}
            </Text>
          </Alert>
        )}

        <DataTable
          columns={columns}
          rows={rows}
          rowKey={({ h }) => h.id}
          loading={loading && rows.length === 0}
          minWidth={1240}
          rowBackground={rowBackground}
          empty="还没有持仓记录：用上面的表单记一笔（代码/股数/成本价必填）"
        />

        <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />}>
          <Text size="xs">
            动作由后端按现价判定：现价 ≥ 止盈价 → 止盈；现价 ≤ 止损价 → 止损；曾浮盈 ≥ 5%
            后回落到 1% 以内 → 保本（建议把止损上移到成本）。
            <strong>A 股 T+1：当天买入的票即便触价也只能明日卖</strong>
            ，所以这类行会额外标「T+1 明日可卖 / 待明日执行」，别把它当成当天可执行的卖出信号。
          </Text>
        </Alert>
      </Stack>

      <Modal
        opened={edit !== null}
        onClose={() => setEdit(null)}
        title={edit ? `编辑持仓：${edit.code}${edit.name ? ` ${edit.name}` : ""}` : "编辑持仓"}
        centered
        size="lg"
      >
        {edit && (
          <Stack gap="sm">
            <TextInput
              size="xs"
              label="名称"
              value={edit.name}
              onChange={(e) => setEdit((p) => (p ? { ...p, name: e.currentTarget.value } : p))}
            />
            <SimpleGrid cols={{ base: 1, xs: 2 }} spacing="xs">
              <NumberInput
                size="xs"
                label="股数"
                description="100 的整数倍"
                step={100}
                min={100}
                value={edit.qty}
                onChange={(v) => setEdit((p) => (p ? { ...p, qty: v } : p))}
              />
              <NumberInput
                size="xs"
                label="成本价"
                step={0.01}
                min={0}
                decimalScale={3}
                value={edit.cost}
                onChange={(v) => setEdit((p) => (p ? { ...p, cost: v } : p))}
              />
              <DatePickerInput
                size="xs"
                label="买入日期"
                valueFormat="YYYY年M月D日"
                value={edit.buyDate ? dayjs(edit.buyDate).toDate() : null}
                onChange={(d) =>
                  setEdit((p) =>
                    p ? { ...p, buyDate: d ? dayjs(d).format("YYYY-MM-DD") : "" } : p
                  )
                }
                clearable={false}
              />
              <NumberInput
                size="xs"
                label="止盈价（绝对）"
                description="清空 = 改用百分比"
                step={0.01}
                min={0}
                decimalScale={3}
                value={edit.tpAbs}
                onChange={(v) => setEdit((p) => (p ? { ...p, tpAbs: v } : p))}
              />
              <NumberInput
                size="xs"
                label="止盈（%）"
                step={0.5}
                min={0}
                value={edit.tpPct}
                onChange={(v) => setEdit((p) => (p ? { ...p, tpPct: v } : p))}
              />
              <NumberInput
                size="xs"
                label="止损价（绝对）"
                description="清空 = 改用百分比"
                step={0.01}
                min={0}
                decimalScale={3}
                value={edit.slAbs}
                onChange={(v) => setEdit((p) => (p ? { ...p, slAbs: v } : p))}
              />
              <NumberInput
                size="xs"
                label="止损（%）"
                step={0.5}
                min={0}
                value={edit.slPct}
                onChange={(v) => setEdit((p) => (p ? { ...p, slPct: v } : p))}
              />
              <TextInput
                size="xs"
                label="备注"
                value={edit.note}
                onChange={(e) => setEdit((p) => (p ? { ...p, note: e.currentTarget.value } : p))}
              />
            </SimpleGrid>
            <Text size="xs" c="dimmed">
              止盈方式：绝对价 &gt; 0 时用绝对价，否则用百分比；止损同理。
            </Text>
            <Group justify="flex-end" gap="xs">
              <Button size="sm" variant="default" onClick={() => setEdit(null)}>
                取消
              </Button>
              <Button size="sm" loading={editBusy} onClick={() => void onEditSave()}>
                保存修改
              </Button>
            </Group>
          </Stack>
        )}
      </Modal>

      <Modal
        opened={toDelete !== null}
        onClose={() => setToDelete(null)}
        title="确认删除持仓"
        centered
      >
        {toDelete && (
          <Stack gap="sm">
            <Alert variant="light" color="red" icon={<IconAlertTriangle size={16} />}>
              <Text size="sm">
                将删除 {toDelete.code}
                {toDelete.name ? ` ${toDelete.name}` : ""} · {fmtInt(toDelete.qty)} 股 · 成本{" "}
                {fmtNum(toDelete.cost)}（成本额 {fmtInt(toDelete.cost_amount)} 元）。
              </Text>
            </Alert>
            <Text size="xs" c="dimmed">
              删除只是不再盯这笔票的止盈止损，不会影响任何扫描/回测数据。
            </Text>
            <Group justify="flex-end" gap="xs">
              <Button size="sm" variant="default" onClick={() => setToDelete(null)}>
                取消
              </Button>
              <Button
                size="sm"
                color="red"
                loading={delBusy}
                onClick={() => void onDelete()}
              >
                确认删除
              </Button>
            </Group>
          </Stack>
        )}
      </Modal>

      <Modal
        opened={clearOpen}
        onClose={() => setClearOpen(false)}
        title="二次确认：清空全部持仓"
        centered
      >
        <Stack gap="sm">
          <Alert variant="light" color="red" icon={<IconAlertTriangle size={16} />}>
            <Text size="sm">
              将删除全部 {rows.length} 笔持仓记录（含止盈止损设置），无法撤销。
            </Text>
          </Alert>
          <Text size="sm">
            请在下面输入 <strong>{CLEAR_WORD}</strong> 以确认：
          </Text>
          <TextInput
            size="sm"
            placeholder={CLEAR_WORD}
            value={clearWord}
            onChange={(e) => setClearWord(e.currentTarget.value)}
            autoFocus
          />
          <Group justify="flex-end" gap="xs">
            <Button size="sm" variant="default" onClick={() => setClearOpen(false)}>
              取消
            </Button>
            <Button
              size="sm"
              color="red"
              disabled={clearWord.trim() !== CLEAR_WORD}
              loading={clearBusy}
              onClick={() => void onClearAll()}
            >
              确认清空全部
            </Button>
          </Group>
        </Stack>
      </Modal>
    </SectionCard>
  );
}
