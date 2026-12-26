import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Group,
  NumberInput,
  Stack,
  Text,
  Tooltip,
} from "@mantine/core";
import { DatePickerInput } from "@mantine/dates";
import {
  IconAlertTriangle,
  IconDeviceFloppy,
  IconInfoCircle,
  IconRefresh,
} from "@tabler/icons-react";
import dayjs from "dayjs";
import {
  DEFAULT_HOLDINGS_SETTINGS,
  fetchAuction,
  saveHoldingsSettings,
  type AuctionDecision,
  type AuctionPayload,
} from "../api";
import {
  errText,
  fmtCnDate,
  fmtInt,
  fmtNum,
  fmtPct,
  MONITOR_PHASE_META,
  pctColor,
} from "../utils";
import { DataTable, type Column } from "./DataTable";
import { SectionCard } from "./SectionCard";

/** 结论徽章：可买给醒目的实心红（A 股红=看多），观察黄、不参与灰。 */
const VERDICT_META: Record<string, { label: string; color: string; filled: boolean }> = {
  buy: { label: "可买", color: "red", filled: true },
  watch: { label: "观察", color: "yellow", filled: false },
  avoid: { label: "不参与", color: "gray", filled: false },
};

/**
 * 结论分组权重：可买 → 观察 → 不参与。
 * 后端 `decide_auction_batch` 只保证「可买」排在最前（其余按置信度混排），
 * 这里用稳定排序再分组一次，**同组内仍保留后端给的置信度顺序**。
 */
const VERDICT_RANK: Record<string, number> = { buy: 0, watch: 1, avoid: 2 };

/** 后端在 count=0 的提前返回里不带 disclaimer，兜底用同一句。 */
const FALLBACK_DISCLAIMER =
  "开盘买入属追高口径，实测 T+1 胜率低于等回调低吸，仅作参考，务必自行控制仓位。";

interface Props {
  /** 监测流下发的实时竞价决策（仅 9:15–9:25 非空）；为空时回落到 REST 结果 */
  liveDecisions: AuctionDecision[];
  /** 监测流针对的交易日（说明实时值是哪天的） */
  liveTradeDate: string;
  /** 监测流当前时段 */
  livePhase: string | null;
  /** 父页面「刷新」自增计数：变化即重新拉取 */
  refreshToken: number;
}

/**
 * 竞价买入决策面板：9:25 后判断「昨日入选票今天能不能开盘买」。
 *
 * 数据源两条：REST `GET /api/auction`（任意时刻手动问一次）与监测流的
 * `tick.auction`（竞价时段每 5 秒一次，非空时优先）。
 */
export function AuctionPanel({ liveDecisions, liveTradeDate, livePhase, refreshToken }: Props) {
  const [data, setData] = useState<AuctionPayload | null>(null);
  /** 空 = 不传 date，由后端取「最近一次扫榜入库的交易日」 */
  const [date, setDate] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [capital, setCapital] = useState<number | string>(DEFAULT_HOLDINGS_SETTINGS.capital);
  const [maxPosPct, setMaxPosPct] = useState<number | string>(
    DEFAULT_HOLDINGS_SETTINGS.max_pos_pct
  );
  const [saving, setSaving] = useState(false);

  const load = useCallback(async (d: string) => {
    setLoading(true);
    setError(null);
    try {
      setData(await fetchAuction(d));
    } catch (e) {
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(date);
  }, [load, date, refreshToken]);

  // 后端 settings 是唯一真相：拿到新值就同步到输入框
  const savedCapital = data?.settings.capital;
  const savedMaxPosPct = data?.settings.max_pos_pct;
  useEffect(() => {
    if (savedCapital != null) setCapital(savedCapital);
    if (savedMaxPosPct != null) setMaxPosPct(savedMaxPosPct);
  }, [savedCapital, savedMaxPosPct]);

  const live = liveDecisions.length > 0;
  const decisions = useMemo(() => {
    const src = live ? liveDecisions : (data?.decisions ?? []);
    return [...src].sort(
      (a, b) => (VERDICT_RANK[a.verdict] ?? 9) - (VERDICT_RANK[b.verdict] ?? 9)
    );
  }, [live, liveDecisions, data]);

  const shownDate = live ? liveTradeDate || data?.date || "" : data?.date || "";
  const phaseMeta =
    MONITOR_PHASE_META[String(live ? livePhase : data?.phase ?? "")] ?? {
      label: String((live ? livePhase : data?.phase) || "—"),
      color: "gray",
    };

  const onSave = useCallback(async () => {
    const cap = typeof capital === "number" ? capital : Number(capital);
    const pct = typeof maxPosPct === "number" ? maxPosPct : Number(maxPosPct);
    setNotice(null);
    setError(null);
    if (!Number.isFinite(cap) || cap <= 0) {
      setError("总资金必须是大于 0 的数字（元）");
      return;
    }
    if (!Number.isFinite(pct) || pct <= 0 || pct > 100) {
      setError("单票上限必须在 0 ~ 100 之间（占总资金百分比）");
      return;
    }
    setSaving(true);
    try {
      const saved = await saveHoldingsSettings(cap, pct);
      setCapital(saved.capital);
      setMaxPosPct(saved.max_pos_pct);
      setNotice(
        `已保存：总资金 ${fmtInt(saved.capital)} 元 · 单票上限 ${fmtNum(
          saved.max_pos_pct,
          0
        )}%，建议股数已按新设置重算`
      );
      await load(date);
    } catch (e) {
      setError(errText(e));
    } finally {
      setSaving(false);
    }
  }, [capital, maxPosPct, load, date]);

  const columns = useMemo<Column<AuctionDecision>[]>(
    () => [
      {
        key: "code",
        label: "代码",
        render: (r) => (
          <Text size="sm" ff="monospace">
            {r.code}
          </Text>
        ),
      },
      { key: "name", label: "名称", render: (r) => <Text size="sm">{r.name || "—"}</Text> },
      {
        key: "verdict",
        label: "结论",
        render: (r) => {
          const meta = VERDICT_META[r.verdict] ?? {
            label: r.verdict || "—",
            color: "gray",
            filled: false,
          };
          return (
            <Badge
              size="sm"
              radius="sm"
              color={meta.color}
              variant={meta.filled ? "filled" : "light"}
            >
              {r.label || meta.label}
            </Badge>
          );
        },
      },
      {
        key: "open_pct",
        label: "竞价涨幅",
        align: "right",
        render: (r) => (
          <Tooltip
            withArrow
            openDelay={300}
            label={`竞价价 ${fmtNum(r.price)} · 昨收 ${fmtNum(r.prev_close)} · 涨停 ${fmtNum(
              r.limit_up
            )}`}
          >
            <Text size="sm" fw={600} c={pctColor(r.open_pct)}>
              {fmtPct(r.open_pct)}
            </Text>
          </Tooltip>
        ),
      },
      {
        key: "range",
        label: "买入区间",
        align: "right",
        render: (r) =>
          r.buy_low > 0 && r.buy_high > 0 ? (
            <Text size="sm" ff="monospace">
              {fmtNum(r.buy_low)} ~ {fmtNum(r.buy_high)}
            </Text>
          ) : (
            <Text size="sm" c="dimmed">
              —
            </Text>
          ),
      },
      {
        key: "confidence",
        label: "置信度",
        align: "right",
        render: (r) => (
          <Text size="sm">
            {fmtNum(r.confidence, 0)}
            <Text span size="xs" c="dimmed">
              {" "}
              /100
            </Text>
          </Text>
        ),
      },
      {
        key: "qty",
        label: "建议股数",
        align: "right",
        render: (r) =>
          r.suggest_qty > 0 ? (
            <Tooltip
              withArrow
              openDelay={300}
              label={`可用资金 ${fmtInt(r.budget)} 元 · 约 ${fmtInt(r.suggest_qty / 100)} 手`}
            >
              <Text size="sm">{fmtInt(r.suggest_qty)} 股</Text>
            </Tooltip>
          ) : (
            <Text size="sm" c="dimmed">
              —
            </Text>
          ),
      },
      {
        key: "why",
        label: "理由 / 否决原因",
        nowrap: false,
        render: (r) => {
          const blockHead = r.verdict === "watch" ? "降级" : "否决";
          if (r.reasons.length === 0 && r.blocks.length === 0) {
            return (
              <Text size="xs" c="dimmed">
                —
              </Text>
            );
          }
          return (
            <Stack gap={2}>
              {r.reasons.length > 0 && (
                <Text size="xs">✔ {r.reasons.join("；")}</Text>
              )}
              {r.blocks.length > 0 && (
                <Text size="xs" c="orange.4">
                  ⛔ {blockHead}：{r.blocks.join("；")}
                </Text>
              )}
            </Stack>
          );
        },
      },
    ],
    []
  );

  const noteText =
    data?.note ||
    (data && data.count === 0 ? `${fmtCnDate(data.date)} 没有已入库的真龙，先扫榜` : "");

  return (
    <SectionCard
      title="竞价买入决策"
      hint={
        data || live
          ? `${fmtCnDate(shownDate)} · ${decisions.length} 只候选`
          : "9:25 后判断昨日入选票能不能开盘买"
      }
      actions={
        <Group gap="xs" wrap="nowrap">
          <Badge color={phaseMeta.color} variant="light" radius="sm">
            {phaseMeta.label}
          </Badge>
          {live && (
            <Badge color="grape" variant="filled" radius="sm">
              竞价实时
            </Badge>
          )}
          <Button
            size="xs"
            variant="subtle"
            color="gray"
            leftSection={<IconRefresh size={14} />}
            loading={loading}
            onClick={() => void load(date)}
          >
            刷新
          </Button>
        </Group>
      }
    >
      <Stack gap="sm">
        <Group gap="sm" align="flex-end" wrap="wrap">
          <DatePickerInput
            size="xs"
            label="决策日期"
            description="留空 = 最近一次扫榜入库的交易日"
            w={{ base: "100%", sm: 210 }}
            valueFormat="YYYY年M月D日"
            value={date ? dayjs(date).toDate() : null}
            onChange={(d) => setDate(d ? dayjs(d).format("YYYY-MM-DD") : "")}
            clearable
            placeholder="最近扫榜日"
          />
          <NumberInput
            size="xs"
            label="总资金"
            description="元"
            step={10000}
            min={0}
            w={{ base: "100%", sm: 150 }}
            value={capital}
            onChange={setCapital}
          />
          <NumberInput
            size="xs"
            label="单票上限"
            description="占总资金 %"
            step={1}
            min={0}
            max={100}
            w={{ base: "100%", sm: 130 }}
            value={maxPosPct}
            onChange={setMaxPosPct}
          />
          <Button
            size="xs"
            leftSection={<IconDeviceFloppy size={14} />}
            loading={saving}
            onClick={() => void onSave()}
          >
            保存资金设置
          </Button>
        </Group>

        <Text size="xs" c="dimmed">
          建议股数 = 总资金 × 单票上限 ÷ 买入价，按 100 股（一手）向下取整；
          改完设置点保存会立即重算。9:15–9:25 集合竞价期间，本面板随「盘中监测」的实时流每
          5 秒刷新一次（用监测日期那一批真龙）；其余时段点「刷新」按当前价重算。
        </Text>

        <Alert
          variant="light"
          color="orange"
          icon={<IconAlertTriangle size={16} />}
          title="风险提示"
        >
          <Text size="xs">{data?.disclaimer || FALLBACK_DISCLAIMER}</Text>
        </Alert>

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
            title="竞价决策读取失败"
            withCloseButton
            onClose={() => setError(null)}
          >
            <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
              {error}
            </Text>
          </Alert>
        )}

        {!live && data?.count === 0 && noteText && (
          <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />}>
            <Text size="sm">{noteText}</Text>
          </Alert>
        )}

        <DataTable
          columns={columns}
          rows={decisions}
          rowKey={(r, i) => `${r.code}-${i}`}
          loading={loading && decisions.length === 0}
          minWidth={1020}
          empty="该交易日没有可决策的真龙（先扫榜，或换一个决策日期）"
        />
      </Stack>
    </SectionCard>
  );
}
