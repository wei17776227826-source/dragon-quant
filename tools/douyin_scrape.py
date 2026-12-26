"""抖音账号内容抓取 + 交易策略统计（个人研究用途）。

## 为什么需要它

想统计某个交易博主的"策略体系"，正常路径是：抓视频清单 → 拿视频文字 → 分类统计。
但抖音这条路有三个卡点，脚本按卡点拆成两个模式：

1. **视频清单只有登录后才下发**。未登录访问 `douyin.com/search` 或用户主页，
   页面正文只有"登录后即可搜索更多精彩视频 / 扫码登录"，拿不到列表。
   → `crawl` 模式用 Playwright **持久化用户目录**（独立于项目 Cookie，不动 `DQ_DATA_DIR/cookies/`），
     首次运行请你在弹出的窗口里扫码登录一次，之后复用登录态。
2. **视频内容是音频，本脚本不做语音识别**。抖音自己的"视频转文字"、剪映、飞书妙记都能导出文字稿，
   把导出的 `.txt/.md` 丢给 `analyze` 即可。
3. **文案 ≠ 他说的话**。`crawl` 抓到的 `title`（作品文案）常含要点，但只是二手线索，
   统计结论要标注来源（文案 / 文字稿），别混为一谈。

## 用法

```bash
# 1) 抓某个账号的作品清单（首次会提示扫码登录）
python tools/douyin_scrape.py crawl --account "https://www.douyin.com/user/MS4wLjABAAAA..." --limit 200

# 2) 对抓到的清单 + 你导出的文字稿做策略统计，产出 HTML 报告
python tools/douyin_scrape.py analyze --input "<DQ_DATA_DIR>/douyin/Bruce_Gold" --out strategy_report.html

# 3) 只给文字稿也能统计（.txt/.md 逐个当一条视频）
python tools/douyin_scrape.py analyze --input ./transcripts --out strategy_report.html
```

产物（`--out-dir`，默认 `<DQ_DATA_DIR>/douyin/<account_slug>/`）：
- `videos.json`  作品清单（id/title/url/publish_time/likes/text）
- `summary.json` 统计结果（分类命中/占比/代表句）
- `report.html`  自包含 HTML 报告（内联样式，双击可看）

> ⚠️ 抖音页面结构常变，`crawl` 的 DOM 选择器带多级兜底；抓完会打印"拿到 N 条 / 请求 N 条"，
> 差得多说明选择器需要跟着改。
> ⚠️ 仅限个人研究，遵守抖音用户协议，不要高频抓取、不要二次分发原视频。
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional


# ════════════════════════════════════════════════════════════
# 一、策略分类词典（改这里就能统计新维度）
# ════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class Rule:
    key: str
    name: str
    keywords: tuple[str, ...]
    hint: str


STRATEGY_RULES: tuple[Rule, ...] = (
    Rule("trend", "趋势跟随",
         ("顺势", "趋势", "上升趋势", "下降趋势", "多头", "空头", "回踩不破", "趋势线"),
         "顺着主趋势做，回调不破趋势线就继续持有"),
    Rule("breakout", "突破/追强势",
         ("突破", "站稳", "有效突破", "假突破", "破位", "颈线", "新高", "启动位"),
         "价格突破关键位后跟进，破位则反向"),
    Rule("pullback", "回调买入",
         ("回调", "回踩", "回抽", "黄金分割", "斐波那契", "缩量回调", "低吸", "接回"),
         "等回调到支撑/分割位再进，避免追高"),
    Rule("reversal", "反转/抄底摸顶",
         ("抄底", "摸顶", "反转", "反弹", "底部", "见顶", "见底", "V型", "背离", "超卖", "超买",
          "大奇迹日", "冰点", "中继", "假摔"),
         "在极端位置逆势介入，靠背离/底部形态确认"),
    Rule("breadth", "市场广度/情绪指标",
         ("宽广度", "广度", "阿姆士", "arms", "trin", "腾落", "涨跌家数", "新高新低",
          "情绪", "冰点", "赚钱效应", "涨停家数"),
         "用广度指标（Arms/TRIN/涨跌家数）判断大盘强弱与转折"),
    Rule("theme", "题材/板块主线",
         ("板块", "题材", "主线", "龙头", "科技股", "光模块", "算力", "半导体", "新能源",
          "券商", "地产", "军工", "消费", "医药"),
         "跟随资金主线与题材轮动，而非只看指数"),
    Rule("range", "区间/网格",
         ("震荡", "区间", "箱体", "网格", "高抛低吸", "上下沿", "盘整"),
         "箱体内高抛低吸，突破区间才换逻辑"),
    Rule("ma", "均线系统",
         ("均线", "MA", "EMA", "金叉", "死叉", "60日线", "年线", "半年线", "20线"),
         "用均线排列/金叉死叉定方向与买卖点"),
    Rule("indicator", "技术指标",
         ("MACD", "KDJ", "RSI", "布林", "BOLL", "CCI", "指标", "量能指标"),
         "靠指标信号触发，注意指标滞后与共振"),
    Rule("volume", "量价关系",
         ("放量", "缩量", "量能", "成交量", "天量", "地量", "量价", "换手"),
         "用量能确认突破与衰竭（放量突破 / 缩量回调）"),
    Rule("pattern", "形态识别",
         ("头肩", "三角形", "旗形", "楔形", "双底", "双顶", "缺口", "N字", "平台", "中继"),
         "按经典形态找进出场与目标位"),
    Rule("position", "仓位管理",
         ("仓位", "半仓", "满仓", "轻仓", "加仓", "减仓", "分批", "金字塔", "底仓"),
         "分批建仓/加减仓，控制单次风险敞口"),
    Rule("risk", "风控止损",
         ("止损", "止盈", "风控", "保本", "盈亏比", "回撤", "不要扛单", "纪律止损", "移动止损"),
         "先定止损再谈盈利，盈亏比不划算就不做"),
    Rule("timing", "周期与择时",
         ("周期", "日线", "周线", "月线", "4小时", "1小时", "分钟", "多周期", "共振", "时间窗口"),
         "多周期共振确认方向，择时进出"),
    Rule("macro", "宏观/消息驱动",
         ("美元指数", "非农", "CPI", "美联储", "降息", "加息", "利率", "地缘", "避险", "ETF"),
         "黄金/贵金属常见驱动：实际利率、美元、避险情绪"),
    Rule("discipline", "心态与纪律",
         ("心态", "纪律", "耐心", "空仓", "不追高", "计划", "复盘", "情绪", "知行合一"),
         "交易系统的执行层，强调不冲动、留空仓"),
    Rule("leverage", "杠杆与资金",
         ("杠杆", "融资", "保证金", "爆仓", "重仓", "资金管理"),
         "杠杆放大盈亏，需配套更严格的仓位与止损"),
    Rule("flow", "资金面/主力",
         ("主力", "游资", "龙虎榜", "北向", "资金流", "机构", "筹码"),
         "跟踪大资金动向判断持续性"),
)

_CLAUSE_SPLIT = re.compile(r"[。！？；;\n\r]+|(?<=[.!?])\s+")
_HASHTAG = re.compile(r"#([^\s#]{1,30})")
_TOKEN_SPLIT = re.compile(r"[\s,，、。.;；:：!！?？/|()（）\[\]【】\"'“”‘’#]+")

# 高频词统计的停用词：抖音活动标签 + 太泛的财经词（保留"交易系统/宽广度"这类有信息量的）
STOPWORDS = {
    "交易心得", "股民日常", "创作者中心", "创作灵感", "说说你的股市日常",
    "一起探讨交易策略", "你的交易心得", "交流你的交易故事", "一起交流交易心得",
    "交易感悟", "干货满满超实用", "交流你的投资心得", "股市日常", "股民",
    "a股", "股票", "交易", "心得", "日常", "观点", "看法", "财经博主",
    "布鲁斯的金融宝藏", "断更", "25年断更", "博主",
}


def hashtags_of(text: str) -> list[str]:
    """提取话题标签（`#xxx`）。"""
    return [h for h in _HASHTAG.findall(normalize_text(text)) if h and h not in STOPWORDS]


def top_terms(texts, limit: int = 30) -> list[tuple[str, int]]:
    """高频词（去停用词/去话题标签），用来反映作者自己的用词，弥补关键词词典的偏差。

    `texts` 可以是字符串或字符串列表 —— 传字符串时**当成一篇**，不要逐字符迭代
    （踩过：传 str 进去会被拆成单字，结果全被 len<2 过滤掉，统计为空）。
    """
    if isinstance(texts, str):
        texts = [texts]
    counter: dict[str, int] = {}
    for text in texts:
        body = _HASHTAG.sub(" ", normalize_text(text))
        for tok in _TOKEN_SPLIT.split(body):
            tok = tok.strip()
            if len(tok) < 2 or tok in STOPWORDS or tok.isdigit():
                continue
            counter[tok] = counter.get(tok, 0) + 1
    ranked = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    return ranked[:limit]


def normalize_text(text: str) -> str:
    """统一空白与标点，便于关键词匹配（不改动语义）。"""
    if not text:
        return ""
    text = str(text).replace("\u3000", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def split_clauses(text: str) -> list[str]:
    """切成"句/分句"，用于取代表句。"""
    norm = normalize_text(text)
    if not norm:
        return []
    return [c.strip() for c in _CLAUSE_SPLIT.split(norm) if c.strip()]


def classify(text: str) -> dict[str, list[str]]:
    """返回 {策略 key: 命中的关键词列表}（只保留命中的分类）。"""
    norm = normalize_text(text)
    if not norm:
        return {}
    low = norm.lower()
    hits: dict[str, list[str]] = {}
    for rule in STRATEGY_RULES:
        matched = [kw for kw in rule.keywords if kw.lower() in low]
        if matched:
            hits[rule.key] = matched
    return hits


def snippets(text: str, keywords: Iterable[str], limit: int = 2) -> list[str]:
    """取包含任一关键词的句子作为代表句（过长截断）。"""
    kws = [k.lower() for k in keywords]
    out: list[str] = []
    for clause in split_clauses(text):
        low = clause.lower()
        if any(k in low for k in kws):
            out.append(clause if len(clause) <= 120 else clause[:117] + "…")
            if len(out) >= limit:
                break
    return out


# ════════════════════════════════════════════════════════════
# 二、统计与报告（纯函数，可单测）
# ════════════════════════════════════════════════════════════

def _doc_body(doc: dict) -> str:
    """拼一条样本的正文（title + text），**去重**。

    抓取时 `title` 与 `text` 都是同一条作品文案；直接相加会让每个关键词被统计两次
    （踩过：20 条文案统计出 2002 字、`反弹×16` 全虚高一倍）。
    """
    parts: list[str] = []
    for key in ("title", "text"):
        val = str(doc.get(key) or "").strip()
        if val and val not in parts:
            parts.append(val)
    return " ".join(parts)


def aggregate(docs: Iterable[dict]) -> dict:
    """把多条作品/文字稿汇总成策略统计。

    Args:
        docs: `[{"id","title","text","url","publish_time","likes","source"}…]`
            `source` 用于标注口径：`caption`（作品文案）/ `transcript`（文字稿）。

    Returns:
        统计字典（可直接 json 序列化）。
    """
    docs = [d for d in (docs or []) if isinstance(d, dict)]
    per_key: dict[str, dict] = {
        r.key: {"key": r.key, "name": r.name, "hint": r.hint,
                "doc_hits": 0, "mentions": 0, "keywords": {}, "snippets": [],
                "doc_ids": []}
        for r in STRATEGY_RULES
    }
    char_count = 0
    dates: list[str] = []

    for doc in docs:
        body = _doc_body(doc)
        char_count += len(body)
        if doc.get("publish_time"):
            dates.append(str(doc["publish_time"]))
        hits = classify(body)
        for key, kws in hits.items():
            bucket = per_key[key]
            bucket["doc_hits"] += 1
            bucket["mentions"] += len(kws)
            bucket["doc_ids"].append(doc.get("id") or doc.get("url") or "")
            for kw in kws:
                bucket["keywords"][kw] = bucket["keywords"].get(kw, 0) + 1
            for snip in snippets(body, kws, limit=2):
                if len(bucket["snippets"]) < 12:
                    bucket["snippets"].append(snip)

    total_mentions = sum(b["mentions"] for b in per_key.values())
    categories = []
    for bucket in per_key.values():
        if not bucket["doc_hits"]:
            continue
        bucket["share"] = round(bucket["mentions"] / total_mentions * 100, 1) if total_mentions else 0.0
        bucket["keywords"] = dict(sorted(bucket["keywords"].items(), key=lambda kv: -kv[1]))
        categories.append(bucket)
    categories.sort(key=lambda b: (-b["mentions"], -b["doc_hits"]))

    sources: dict[str, int] = {}
    for doc in docs:
        src = doc.get("source") or "unknown"
        sources[src] = sources.get(src, 0) + 1

    # 高频标签 / 高频词：不依赖上面的分类词典，避免"词典没覆盖就等于没讲"的偏差
    tag_counter: dict[str, int] = {}
    for doc in docs:
        for tag in hashtags_of(_doc_body(doc)):
            tag_counter[tag] = tag_counter.get(tag, 0) + 1
    hashtags = sorted(tag_counter.items(), key=lambda kv: (-kv[1], kv[0]))[:20]
    terms = top_terms([_doc_body(d) for d in docs], limit=30)

    return {
        "doc_count": len(docs),
        "char_count": char_count,
        "time_range": [min(dates), max(dates)] if dates else [],
        "sources": sources,
        "total_mentions": total_mentions,
        "categories": categories,
        "hashtags": hashtags,
        "top_terms": terms,
        "docs": docs,
    }


_CSS = """
:root{--bg:#1a1b1e;--panel:#25262b;--border:#373a40;--text:#c1c2c5;--dim:#909296;--red:#fa5252;--orange:#ffa94d;--blue:#4dabf7;}
*{box-sizing:border-box}
body{margin:0;padding:22px 18px 48px;background:var(--bg);color:var(--text);
 font-family:"Microsoft YaHei UI","PingFang SC",system-ui,sans-serif;font-size:14px}
.page{max-width:1180px;margin:0 auto}
h1{margin:0 0 6px;font-size:20px;color:#e9ecef}
.meta{color:var(--dim);font-size:12px;line-height:1.8}
.meta code{color:var(--text);font-family:Consolas,monospace}
.cards{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0 4px}
.card{flex:1 1 150px;background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:12px}
.card b{display:block;font-size:22px;color:#e9ecef}
.card span{color:var(--dim);font-size:12px}
h2{margin:26px 0 10px;font-size:15px;color:#e9ecef}
table{border-collapse:collapse;width:100%;background:var(--panel);border:1px solid var(--border);border-radius:8px;overflow:hidden}
th,td{padding:9px 10px;text-align:left;border-bottom:1px solid #2c2e33;vertical-align:top;font-size:13px}
th{background:#2c2e33;font-size:12px;color:#e9ecef;white-space:nowrap}
tr:last-child td{border-bottom:none}
.bar{display:inline-block;height:7px;border-radius:4px;background:var(--blue);vertical-align:middle;margin-right:6px}
.num{font-variant-numeric:tabular-nums;white-space:nowrap}
.kw{display:inline-block;background:rgba(77,171,247,.14);color:var(--blue);border-radius:4px;
 padding:1px 6px;margin:1px 3px 1px 0;font-size:12px}
.snip{color:var(--dim);font-size:12px;line-height:1.7}
.reject{color:var(--orange)}
footer{margin-top:22px;color:var(--dim);font-size:11.5px;text-align:center}
"""


def render_html(summary: dict, title: str = "抖音账号交易策略统计") -> str:
    """把 `aggregate()` 的结果渲染成自包含 HTML（内联样式，无外链）。"""
    cats = summary.get("categories") or []
    top = max([c["mentions"] for c in cats], default=1) or 1
    trs = []
    for c in cats:
        width = max(4, round(c["mentions"] / top * 90))
        kws = "".join(f'<span class="kw">{html.escape(k)}×{n}</span>'
                      for k, n in list(c["keywords"].items())[:8])
        snips = "<br>".join(html.escape(s) for s in c["snippets"][:3])
        trs.append(
            "<tr>"
            f'<td><b>{html.escape(c["name"])}</b><div class="snip">{html.escape(c["hint"])}</div></td>'
            f'<td class="num"><span class="bar" style="width:{width}px"></span>{c["mentions"]}</td>'
            f'<td class="num">{c["doc_hits"]}</td>'
            f'<td class="num">{c["share"]}%</td>'
            f'<td>{kws}</td>'
            f'<td class="snip">{snips or "—"}</td>'
            "</tr>"
        )
    if not trs:
        trs.append('<tr><td colspan="6" style="text-align:center;padding:28px;color:#909296">'
                   "没有匹配到任何策略关键词（内容太少或词典不覆盖）</td></tr>")

    src = summary.get("sources") or {}
    src_txt = " · ".join(f"{k} {v} 条" for k, v in src.items()) or "—"
    tr_range = " → ".join(summary.get("time_range") or []) or "—"

    tags = summary.get("hashtags") or []
    terms = summary.get("top_terms") or []
    tag_html = "".join(f'<span class="kw">#{html.escape(t)} ×{n}</span>' for t, n in tags) \
        or '<span class="snip">（无话题标签）</span>'
    term_html = "".join(f'<span class="kw">{html.escape(t)} ×{n}</span>' for t, n in terms) \
        or '<span class="snip">（无高频词）</span>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title><style>{_CSS}</style></head>
<body><div class="page">
<h1>🎯 {html.escape(title)}</h1>
<div class="meta">样本：<code>{summary.get('doc_count', 0)}</code> 条（{html.escape(src_txt)}）
 · 时间范围 <code>{html.escape(tr_range)}</code>
 · 总字数 <code>{summary.get('char_count', 0)}</code></div>
<div class="cards">
  <div class="card"><b>{summary.get('doc_count', 0)}</b><span>样本条数</span></div>
  <div class="card"><b>{len(cats)}</b><span>命中的策略维度</span></div>
  <div class="card"><b>{summary.get('total_mentions', 0)}</b><span>关键词命中总次数</span></div>
  <div class="card"><b>{summary.get('char_count', 0)}</b><span>总字数</span></div>
</div>
<h2>他的高频话题标签</h2>
<div style="background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:12px">{tag_html}</div>
<h2>高频词（已去抖音活动标签与泛词）</h2>
<div style="background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:12px">{term_html}</div>
<h2>策略维度统计（按命中次数降序）</h2>
<table><thead><tr>
<th>策略维度</th><th class="num">命中次数</th><th class="num">涉及样本</th><th class="num">占比</th>
<th>高频词</th><th>代表句子</th>
</tr></thead><tbody>{''.join(trs)}</tbody></table>
<footer>由 tools/douyin_scrape.py 生成 · 口径：文案/文字稿关键词统计，<b>不代表作者原话</b></footer>
</div></body></html>
"""


def load_docs(path: Path) -> list[dict]:
    """读入样本：`.json`（crawl 产物）或目录下的 `.txt/.md/.json`。

    ⚠️ 目录模式下会**跳过 `summary.json`**：那份是上一次 `crawl`/`analyze` 写的统计结果，
    里面也有 `docs` 键，不跳过就会把同一批作品重复计入（自己产出的文件污染自己的输入）。
    最后按 `id` 去重，防止同一视频从多个文件里被读进来。
    """
    path = Path(path)
    docs = _load_file(path) if path.is_file() else _load_dir(path)
    return _dedupe(docs)


def _load_dir(path: Path) -> list[dict]:
    docs: list[dict] = []
    for p in sorted(path.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in {".json", ".txt", ".md"}:
            continue
        # 跳过浏览器登录态目录（`_browser/` 里也有 .json，会把垃圾样本混进统计）
        if any(part.startswith(("_", ".")) for part in p.relative_to(path).parts[:-1]):
            continue
        if p.suffix.lower() == ".json" and p.stem.lower() in {"summary", "report", "strategy_report"}:
            continue
        docs.extend(_load_file(p))
    return docs


def _dedupe(docs: list[dict]) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for d in docs:
        key = str(d.get("id") or d.get("url") or "")
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append(d)
    return out


def _load_file(p: Path) -> list[dict]:
    # Windows 工具（PowerShell 5.1 的 Set-Content、记事本、Excel 导出）常写 UTF-8 **带 BOM**，
    # 用 utf-8 读会报 "Unexpected UTF-8 BOM"；utf-8-sig 对无 BOM 的文件同样适用。
    if p.suffix.lower() == ".json":
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"  ⚠️ 跳过 {p.name}: {exc}", file=sys.stderr)
            return []
        if isinstance(data, dict):
            data = data.get("videos") or data.get("docs") or []
        if not isinstance(data, list):
            print(f"  ⚠️ 跳过 {p.name}: 不是列表", file=sys.stderr)
            return []
        return [d for d in data if isinstance(d, dict)]
    text = p.read_text(encoding="utf-8-sig", errors="replace")
    return [{"id": p.stem, "title": p.stem, "text": text, "source": "transcript"}]


# ════════════════════════════════════════════════════════════
# 三、抓取（需要 Playwright + 一次扫码登录）
# ════════════════════════════════════════════════════════════

_VIDEO_ID = re.compile(r"/video/(\d{6,})")
_LOGIN_WALL = ("扫码登录", "登录后即可", "验证码登录")


def _account_slug(account: str) -> str:
    m = re.search(r"/user/([A-Za-z0-9_\-]+)", account or "")
    if m:
        return m.group(1)[:40]
    slug = re.sub(r"[^A-Za-z0-9_\-]+", "_", (account or "account")).strip("_")
    return (slug or "account")[:40]


def _login_needed(page, has_cards: bool = False) -> bool:
    """判断当前页面是不是登录墙。

    ⚠️ 不能只看正文长度：搜索页/主页的登录墙形态不同（搜索页约 600 字，
    主页可能带一堆推荐内容）。判据 = 没有任何作品卡片 + 出现登录提示语。
    """
    if has_cards:
        return False
    try:
        body = page.inner_text("body")
    except Exception:
        return False
    return any(w in body for w in _LOGIN_WALL) or len(body) < 1200


def _extract_cards(page) -> list[dict]:
    """从主页 DOM 抽作品卡片（多级兜底，抖音结构常变）。"""
    js = """
    () => {
      const out = [];
      const seen = new Set();
      const push = (id, title, url) => {
        if (!id || seen.has(id)) return;
        seen.add(id);
        out.push({id, title: (title || '').trim(), url: url || ('https://www.douyin.com/video/' + id)});
      };
      // 1) 常规作品卡片
      document.querySelectorAll('[data-e2e="user-post-list"] li, li[data-e2e]').forEach(li => {
        const a = li.querySelector('a[href*="/video/"]');
        if (!a) return;
        const m = a.getAttribute('href').match(/\\/video\\/(\\d+)/);
        const desc = li.querySelector('[data-e2e="video-desc"], p, span');
        push(m ? m[1] : '', desc ? desc.innerText : '', a.href);
      });
      // 2) 兜底：页面上所有 /video/ 链接
      document.querySelectorAll('a[href*="/video/"]').forEach(a => {
        const m = a.getAttribute('href').match(/\\/video\\/(\\d+)/);
        push(m ? m[1] : '', a.innerText || a.title || '', a.href);
      });
      return out;
    }
    """
    try:
        items = page.evaluate(js) or []
    except Exception as exc:
        print(f"  ⚠️ DOM 抽取失败: {exc}", file=sys.stderr)
        items = []
    return [it for it in items if isinstance(it, dict) and it.get("id")]


_LOOKS_LIKE_COUNT = re.compile(r"^[\d.,]+\s*[万wW千kK]?$")


def _clean_card_title(title: str) -> str:
    """过滤 DOM 卡片上误抓的"标题"——主页网格里那个位置常常是点赞数（`2.4万`）。"""
    t = (title or "").strip()
    return "" if _LOOKS_LIKE_COUNT.match(t) else t


def _ts_to_date(ts) -> str:
    """Unix 秒 → `YYYY-MM-DD`（失败返回空串，不抛）。"""
    try:
        return time.strftime("%Y-%m-%d", time.localtime(int(ts)))
    except (TypeError, ValueError, OSError, OverflowError):
        return ""


def _aweme_to_doc(item: dict) -> Optional[dict]:
    """抖音 `aweme/post` 接口的单条 → 我们的 doc 结构（纯函数，可单测）。"""
    if not isinstance(item, dict):
        return None
    aid = str(item.get("aweme_id") or "").strip()
    if not aid:
        return None
    stats = item.get("statistics") or {}
    return {
        "id": aid,
        "title": str(item.get("desc") or "").strip(),
        "url": f"https://www.douyin.com/video/{aid}",
        "publish_time": _ts_to_date(item.get("create_time")),
        "likes": stats.get("digg_count"),
        "comments": stats.get("comment_count"),
        "text": str(item.get("desc") or "").strip(),   # 文案当正文，供 analyze 复用
        "source": "caption",
    }


_SCROLL_JS = """
async () => {
  const cands = [...document.querySelectorAll('*')].filter(e =>
    e.scrollHeight > e.clientHeight + 100 && e.clientHeight > 200);
  let n = 0;
  for (const e of cands) {
    e.scrollTop = e.scrollHeight;
    e.dispatchEvent(new Event('scroll', {bubbles: true}));
    n++;
  }
  window.scrollTo(0, document.body.scrollHeight);
  return n;
}
"""


def _scroll_page(page) -> int:
    """把页面上所有可滚动容器 + window 都滚到底（主页的视频网格在内部容器里，不在 body）。"""
    try:
        n = page.evaluate(_SCROLL_JS) or 0
    except Exception:
        n = 0
    try:
        page.mouse.wheel(0, 4000)
    except Exception:
        pass
    return int(n)


def crawl(account: str, out_dir: Path, limit: int = 200,
          headless: bool = False, profile_dir: Optional[Path] = None,
          login_wait: int = 180) -> list[dict]:
    """打开主页 → 拦截作品接口 JSON → 滚动翻页 → 返回清单。

    优先走 **XHR 拦截**：`/aweme/v1/web/aweme/post/` 的响应里直接有
    `desc`（文案）/ `create_time` / `statistics`，实测**未登录也能拿到 20 条/页**，
    比扒 DOM 稳得多（DOM 卡片上那个"标题"位置其实是点赞数）。
    接口不出数据时才退回 DOM 卡片，并在日志里明确警告"没有文案"。
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("❌ 需要 playwright：.venv\\Scripts\\python.exe -m pip install playwright", file=sys.stderr)
        return []

    url = account
    if not url.startswith("http"):
        url = f"https://www.douyin.com/user/{account}"

    profile_dir = Path(profile_dir or (out_dir / "_browser"))
    profile_dir.mkdir(parents=True, exist_ok=True)
    collected: dict[str, dict] = {}
    state = {"pages": 0, "has_more": True}

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=headless,
            locale="zh-CN",
            viewport={"width": 1440, "height": 900},
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"),
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        def on_response(resp):
            if "aweme/post" not in resp.url:
                return
            try:
                data = resp.json()
            except Exception:
                return
            state["pages"] += 1
            state["has_more"] = bool(data.get("has_more"))
            for item in data.get("aweme_list") or []:
                doc = _aweme_to_doc(item)
                if doc:
                    collected.setdefault(doc["id"], doc)

        page.on("response", on_response)
        try:
            print(f"→ 打开 {url}")
            page.goto(url, timeout=60000, wait_until="domcontentloaded")
            page.wait_for_timeout(3500)

            waited = 0
            while not collected and _login_needed(page) and waited < login_wait:
                if waited == 0:
                    print(f"⚠️ 需要登录：请在打开的浏览器窗口里用抖音 App 扫码登录"
                          f"（最多等 {login_wait}s）…")
                page.wait_for_timeout(3000)
                waited += 3

            if not collected:
                # 接口没出数据 → DOM 兜底（大概率没有文案，只当索引）
                cards = _extract_cards(page)
                for it in cards:
                    title = _clean_card_title(it.get("title"))
                    collected.setdefault(it["id"], {
                        "id": it["id"], "title": title, "text": title,
                        "url": it.get("url") or f"https://www.douyin.com/video/{it['id']}",
                        "publish_time": "", "source": "caption",
                    })
                if collected:
                    print("  ⚠️ 只拿到 DOM 卡片（无文案/发布时间），建议 --headful 登录后重抓")

            if not collected:
                try:
                    title = page.title()[:80]
                    body = page.inner_text("body")[:200].replace("\n", " ")
                except Exception:
                    title, body = "?", "?"
                print(f"❌ 没抓到任何作品。页面标题：{title}", file=sys.stderr)
                print(f"   正文片段：{body}", file=sys.stderr)
                print("   → 先确认链接有效；链接正确则多半被风控或需要登录，用 --headful 重试。",
                      file=sys.stderr)
                return []

            print(f"  首屏：接口 {state['pages']} 页 / 共 {len(collected)} 条")

            # 匿名态只放第一页（20 条），`has_more` 仍为 1 但第 2 页永不返回。
            # 所以要继续翻页时**必须登录** —— 这里主动等扫码，别用 not collected 挡住。
            if state["has_more"] and len(collected) < limit and login_wait > 0:
                pages_before = state["pages"]
                waited = 0
                printed = False
                while waited < login_wait and state["pages"] == pages_before:
                    if not printed:
                        print("⚠️ 匿名只能看第一页。要继续翻页请在浏览器窗口里用抖音 App 扫码登录"
                              f"（最多等 {login_wait}s，扫完会自动继续）…")
                        printed = True
                    _scroll_page(page)
                    page.wait_for_timeout(2500)
                    waited += 3
                if state["pages"] == pages_before:
                    print("  ℹ️ 未检测到登录，停止在第一页（可加 --headful 手动登录后重跑）")
                else:
                    print(f"  ✅ 登录后已翻到第 {state['pages']} 页，共 {len(collected)} 条")

            stagnant = 0
            while len(collected) < limit and state["has_more"] and stagnant < 5:
                before, pages_before = len(collected), state["pages"]
                _scroll_page(page)
                page.wait_for_timeout(2000)
                if len(collected) == before and state["pages"] == pages_before:
                    stagnant += 1
                else:
                    stagnant = 0
            print(f"  收集完成：{len(collected)} 条（接口 {state['pages']} 页）")
        finally:
            ctx.close()

    return list(collected.values())


def save_crawl(videos: list[dict], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "videos.json"
    path.write_text(json.dumps(videos, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# ════════════════════════════════════════════════════════════
# 四、入口
# ════════════════════════════════════════════════════════════

def _default_data_dir() -> Path:
    import os
    env = os.environ.get("DQ_DATA_DIR")
    return Path(env) if env else Path.home() / ".dragon-quant"


def cmd_crawl(args) -> int:
    out_dir = Path(args.out_dir) if args.out_dir else (
        _default_data_dir() / "douyin" / _account_slug(args.account))
    videos = crawl(args.account, out_dir, limit=args.limit,
                   headless=not args.headful,
                   profile_dir=Path(args.profile_dir) if args.profile_dir else None,
                   login_wait=args.login_wait)
    if not videos:
        print("❌ 没抓到作品。先确认账号链接有效、且已登录。", file=sys.stderr)
        return 1
    path = save_crawl(videos, out_dir)
    print(f"✅ 已保存 {len(videos)} 条作品 → {path}")
    summary = aggregate(videos)
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    report = out_dir / "report.html"
    report.write_text(render_html(summary, f"抖音账号策略统计 · {args.account}"), encoding="utf-8")
    print(f"✅ 报告 → {report}")
    print("   ⚠️ 该报告只统计「作品文案」；要统计他说的内容，请导出文字稿后用 analyze 重跑。")
    return 0


def cmd_analyze(args) -> int:
    docs = load_docs(Path(args.input))
    if not docs:
        print(f"❌ {args.input} 里没有可读样本（.json/.txt/.md）", file=sys.stderr)
        return 1
    summary = aggregate(docs)
    out = Path(args.out) if args.out else (Path(args.input) / "strategy_report.html"
                                           if Path(args.input).is_dir()
                                           else Path(args.input).with_suffix(".report.html"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(summary, args.title), encoding="utf-8")
    print(f"✅ 样本 {summary['doc_count']} 条 / 命中 {len(summary['categories'])} 个策略维度 "
          f"/ 关键词总命中 {summary['total_mentions']} 次")
    for c in summary["categories"][:8]:
        print(f"   {c['name']:<10} 命中 {c['mentions']:>3} 次 / 涉及 {c['doc_hits']:>2} 条 / {c['share']}%")
    print(f"✅ 报告 → {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="douyin_scrape",
        description="抖音账号作品抓取 + 交易策略关键词统计（个人研究用）",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("crawl", help="抓账号作品清单（需扫码登录一次）")
    c.add_argument("--account", required=True, help="账号主页链接，或 sec_uid")
    c.add_argument("--limit", type=int, default=200, help="最多收集多少条（默认 200）")
    c.add_argument("--out-dir", default=None, help="产物目录（默认 <DQ_DATA_DIR>/douyin/<slug>）")
    c.add_argument("--profile-dir", default=None, help="浏览器登录态目录（默认 产物目录/_browser）")
    c.add_argument("--headful", action="store_true", help="显示浏览器窗口（首次登录必须）")
    c.add_argument("--login-wait", type=int, default=180, help="等待扫码登录的秒数（默认 180）")
    c.set_defaults(func=cmd_crawl)

    a = sub.add_parser("analyze", help="统计策略（读取 videos.json 或文字稿）")
    a.add_argument("--input", required=True, help="videos.json / 目录 / .txt/.md 文件")
    a.add_argument("--out", default=None, help="输出 HTML 路径")
    a.add_argument("--title", default="抖音账号交易策略统计", help="报告标题")
    a.set_defaults(func=cmd_analyze)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
