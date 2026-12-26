"""
report_html.py — 扫榜结果 HTML 报告渲染器

用途：H5 扫榜作业结束时（`web_ui.jobs.save_scan_snapshot`）把本轮结果落盘成
`<DQ_SAVE_DIR>/YYYY-MM-DD.html`（同日第 N 个为 `YYYY-MM-DD-N.html`）。

设计约束：
- **自包含**：内联 CSS + 内联原生 JS，**不引用任何外部资源** —— Save 目录是用
  `file://` 双击打开的，CDN/相对路径都会失效。
- **纯函数**：`render_scan_html()` 不发请求、不碰文件系统、不依赖 Tk，
  便于单测。落盘由调用方负责。
- 结果表的列与配色对齐 H5 扫榜结果表（`web_ui/frontend/.../ScanResultTable.tsx`）：
  代码 / 名称 / 综合分 / 真龙 / 连板 / 带动 / 领涨 / 抗跌 / 流动 / 承接 / 板块 / 否决原因。
- 容错：`result` 为空、扫榜被拦截（`{"error": "未收盘"}`）等异常输入只渲染提示，
  **绝不抛异常** —— 扫榜已经跑完，报告渲染失败不该把整轮作业判成 error。
"""

import html
from datetime import datetime
from typing import Any, Optional

from dragon_quant._version import __version__

# 维度顺序与百分比权重必须与 `scorers` 一致（仅用于表头 title 提示，不参与计算）
_DIMS = (
    ("drive", "带动", "带动性 30%：封板最早 / 带动板块 / 板块共鸣"),
    ("leadership", "领涨", "领涨性 25%：连板最多 / 5 日涨幅分位"),
    ("anti_drop", "抗跌", "抗跌性 15%：大盘 + 板块双基准（横盘稳住 / 率先起飞）"),
    ("liquidity", "流动", "流动性 20%：换手充沛度 / 封板质量"),
    ("absorption", "承接", "资金承接 10%：跨板块虹吸（不参与一票否决）"),
)

_CSS = """
:root {
  --bg: #1a1b1e;
  --panel: #25262b;
  --border: #373a40;
  --text: #c1c2c5;
  --dim: #909296;
  --red: #fa5252;
  --red-4: #ff8787;
  --orange-4: #ffa94d;
  --blue: #4dabf7;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  padding: 20px 16px 40px;
  background: var(--bg);
  color: var(--text);
  font-family: "Microsoft YaHei UI", "PingFang SC", "Hiragino Sans GB",
               system-ui, -apple-system, "Segoe UI", sans-serif;
  font-size: 14px;
  -webkit-font-smoothing: antialiased;
}
.page { max-width: 1680px; margin: 0 auto; }
h1 { margin: 0 0 4px; font-size: 19px; font-weight: 700; color: #e9ecef; }
.meta { color: var(--dim); font-size: 12px; line-height: 1.7; }
.meta code { font-family: Consolas, "Cascadia Mono", monospace; color: var(--text); }
.bar {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  margin: 14px 0 0; padding: 10px 12px;
  background: var(--panel); border: 1px solid var(--border);
  border-bottom: none; border-radius: 8px 8px 0 0;
}
.bar .title { font-weight: 600; font-size: 14px; }
.badge-red {
  background: var(--red); color: #fff; border-radius: 4px;
  padding: 2px 8px; font-size: 12px; font-weight: 600;
}
.dim { color: var(--dim); font-size: 12px; }
.chk {
  margin-left: auto; display: inline-flex; align-items: center; gap: 6px;
  font-size: 12px; color: var(--dim); cursor: pointer; user-select: none;
}
.chk input { accent-color: var(--blue); cursor: pointer; }
.table-wrap {
  background: var(--panel); border: 1px solid var(--border);
  border-radius: 0 0 8px 8px; overflow-x: auto;
}
table { border-collapse: collapse; width: 100%; min-width: 1180px; }
thead th {
  position: sticky; top: 0; z-index: 1;
  background: #2c2e33; color: #e9ecef;
  font-size: 12px; font-weight: 600; text-align: left; white-space: nowrap;
  padding: 9px 10px; border-bottom: 1px solid var(--border);
  cursor: pointer;
}
thead th:hover { color: var(--blue); }
thead th.num, tbody td.num { font-variant-numeric: tabular-nums; }
tbody td {
  padding: 8px 10px; border-bottom: 1px solid #2c2e33;
  vertical-align: top; line-height: 1.45;
}
tbody tr:hover { background: rgba(255, 255, 255, 0.055); }
tbody tr:last-child td { border-bottom: none; }
.code { font-family: Consolas, "Cascadia Mono", monospace; font-size: 13px; }
.sub { display: block; color: var(--dim); font-size: 11.5px; }
.score { font-weight: 700; color: #e9ecef; }
.score.hi { color: var(--red-4); }
.score.mid { color: var(--orange-4); }
.badge-dragon {
  display: inline-block; background: var(--red); color: #fff;
  border-radius: 4px; padding: 1px 7px; font-size: 12px; white-space: nowrap;
}
.badge-no {
  display: inline-block; background: rgba(144, 146, 150, 0.16); color: var(--dim);
  border-radius: 4px; padding: 1px 8px; font-size: 12px;
}
.low { color: var(--dim); }
.reject { color: var(--orange-4); font-size: 12px; white-space: normal; }
.empty { padding: 32px; text-align: center; color: var(--dim); }
.err {
  margin: 14px 0 0; padding: 12px 14px; border-radius: 8px;
  background: rgba(250, 82, 82, 0.12); border: 1px solid rgba(250, 82, 82, 0.4);
  color: var(--red-4); white-space: pre-wrap;
}
details {
  margin-top: 18px; background: var(--panel);
  border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px;
}
summary { cursor: pointer; font-weight: 600; font-size: 13px; color: #e9ecef; }
summary .dim { font-weight: 400; margin-left: 6px; }
pre {
  margin: 10px 0 0; padding: 10px; max-height: 620px; overflow: auto;
  background: rgba(127, 127, 127, 0.1); border-radius: 6px;
  font-family: Consolas, "Cascadia Mono", monospace;
  font-size: 12px; line-height: 1.65; white-space: pre-wrap; word-break: break-word;
}
footer { margin-top: 16px; color: var(--dim); font-size: 11.5px; text-align: center; }
"""

_JS = """
(function () {
  var table = document.getElementById("result");
  if (!table) { return; }
  var tbody = table.tBodies[0];
  var rows = Array.prototype.slice.call(tbody.rows).filter(function (r) {
    return !r.classList.contains("empty-row");
  });
  var candText = document.getElementById("candText");
  var total = rows.length;
  var box = document.getElementById("onlyDragons");

  function applyFilter() {
    var only = box && box.checked;
    var shown = 0;
    rows.forEach(function (r) {
      var ok = !only || r.getAttribute("data-dragon") === "1";
      r.style.display = ok ? "" : "none";
      if (ok) { shown++; }
    });
    if (candText) {
      candText.textContent = only
        ? "候选 " + total + " 只，当前显示 " + shown + " 只"
        : "候选 " + total + " 只";
    }
  }
  if (box) { box.addEventListener("change", applyFilter); }

  // 点表头排序：优先用单元格的 data-v（数值），否则用文本
  var headers = Array.prototype.slice.call(table.tHead.rows[0].cells);
  headers.forEach(function (th, idx) {
    th.addEventListener("click", function () {
      var dir = th.getAttribute("data-dir") === "desc" ? "asc" : "desc";
      headers.forEach(function (o) {
        o.removeAttribute("data-dir");
        o.textContent = o.textContent.replace(/\\s*[\\u25B2\\u25BC]$/, "");
      });
      th.setAttribute("data-dir", dir);
      th.textContent = th.textContent + (dir === "desc" ? " \\u25BC" : " \\u25B2");
      var sorted = rows.slice().sort(function (a, b) {
        var x = a.cells[idx], y = b.cells[idx];
        var vx = x.getAttribute("data-v"), vy = y.getAttribute("data-v");
        var nx = parseFloat(vx), ny = parseFloat(vy);
        var cmp;
        if (vx !== null && vy !== null && !isNaN(nx) && !isNaN(ny)) {
          cmp = nx - ny;
        } else {
          cmp = x.textContent.trim().localeCompare(y.textContent.trim(), "zh-Hans-CN");
        }
        return dir === "desc" ? -cmp : cmp;
      });
      sorted.forEach(function (r) { tbody.appendChild(r); });
    });
  });
})();
"""


def _fmt_num(v: Any, digits: int = 1) -> str:
    """数值格式化：None/非数值 → `—`（与 H5 的 fmtNum 口径一致）。"""
    if v is None or isinstance(v, bool):
        return "—"
    try:
        return f"{float(v):.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _score_class(score: Any) -> str:
    """综合分配色：≥80 红 / ≥60 橙 / 其余默认（对齐 H5 ScanResultTable）。"""
    try:
        val = float(score)
    except (TypeError, ValueError):
        return "score"
    if val >= 80:
        return "score hi"
    if val >= 60:
        return "score mid"
    return "score"


def _esc(v: Any) -> str:
    return html.escape("" if v is None else str(v))


def _headers() -> str:
    cols = [
        ("代码", False, ""),
        ("名称", False, ""),
        ("综合分", True, "五维门槛 + 加权聚合总分"),
        ("真龙", False, "四大特征全部过门槛才是真龙"),
        ("连板", True, "连续涨停天数"),
    ]
    for _, label, hint in _DIMS:
        cols.append((label, True, hint))
    cols.append(("板块", False, "主要带动板块"))
    cols.append(("否决原因", False, "未过门槛的维度"))
    out = []
    for label, is_num, hint in cols:
        cls = ' class="num"' if is_num else ""
        title = f' title="{_esc(hint)}"' if hint else ""
        out.append(f'<th{cls}{title}>{_esc(label)}</th>')
    return "".join(out)


def _row(r: dict) -> str:
    dims = r.get("dimensions") or {}
    concepts = " · ".join((r.get("concepts") or [])[:2])
    score = r.get("composite_score")

    dragon = r.get("is_true_dragon")
    if dragon is None:
        dragon_cell = "—"
    elif dragon:
        dragon_cell = '<span class="badge-dragon">🐉 真龙</span>'
    else:
        dragon_cell = '<span class="badge-no">✗</span>'

    board = r.get("board_count")
    board_cell = "—" if board is None else _esc(board)

    dim_cells = []
    for key, _, _ in _DIMS:
        s = (dims.get(key) or {}).get("score")
        text = _fmt_num(s)
        cls = "num low" if (s is not None and isinstance(s, (int, float)) and s < 40) else "num"
        dim_cells.append(f'<td class="{cls}" data-v="{_esc(text)}">{text}</td>')

    sector = r.get("primary_sector_name") or r.get("primary_sector") or "—"
    reason = r.get("reject_reason")
    reason_cell = f'<span class="reject">{_esc(reason)}</span>' if reason else "—"

    return (
        '<tr data-dragon="{}">'
        '<td class="code" data-v="{}">{}</td>'
        '<td data-v="{}">{}<span class="sub">{}</span></td>'
        '<td class="num" data-v="{}"><span class="{}">{}</span></td>'
        '<td data-v="{}">{}</td>'
        '<td class="num" data-v="{}">{}</td>'
        "{}"
        '<td data-v="{}">{}</td>'
        '<td data-v="{}">{}</td>'
        "</tr>"
    ).format(
        "1" if dragon else "0",
        _esc(r.get("code", "")), _esc(r.get("code", "")),
        _esc(r.get("name", "")), _esc(r.get("name", "")), _esc(concepts),
        _esc(score if score is not None else ""),
        _score_class(score), _fmt_num(score),
        _esc("1" if dragon else "0"), dragon_cell,
        _esc(board if board is not None else ""), board_cell,
        "".join(dim_cells),
        _esc(sector), _esc(sector),
        _esc(reason or ""), reason_cell,
    )


def _log_section(result: dict, log_lines: Optional[list[str]]) -> str:
    """底部折叠区：本轮日志 + 五维详细报告（已在日志里出现的报告不重复贴）。"""
    lines = [str(x) for x in (log_lines or []) if str(x).strip() != ""]
    log_text = "\n".join(lines)
    report = (result or {}).get("report_text") or ""
    report = report.strip()

    blocks = []
    if report and report not in log_text:
        blocks.append(
            '<div><span class="dim">五维详细报告</span>'
            f"<pre>{_esc(report)}</pre></div>"
        )
    if log_text:
        blocks.append(
            '<div><span class="dim">本轮扫榜日志（Phase A→F）</span>'
            f"<pre>{_esc(log_text)}</pre></div>"
        )
    if not blocks:
        return ""

    n = len(lines) + (len(report.splitlines()) if report and report not in log_text else 0)
    return (
        "<details><summary>完整信息（日志与五维详细报告）"
        f'<span class="dim">{n} 行</span></summary>'
        + "".join(blocks)
        + "</details>"
    )


def render_scan_html(result: Optional[dict],
                     log_lines: Optional[list[str]] = None,
                     now: Optional[datetime] = None) -> str:
    """把一轮扫榜结果渲染成自包含 HTML 报告。

    Args:
        result: `orchestrator.scan()` 的返回（`ranking` / `timestamp` / `elapsed_s` /
            `params` / `report_text` …）；为空或含 `error` 时渲染提示区。
        log_lines: 本轮日志行（H5 从作业日志缓冲取）。
        now: 生成时间，仅用于页脚（便于单测固定）。

    Returns:
        完整 HTML 文本（UTF-8 可直接写盘）。
    """
    result = result if isinstance(result, dict) else {}
    ranking = result.get("ranking") or []
    if not isinstance(ranking, list):
        ranking = []

    dragon_count = sum(1 for r in ranking
                       if isinstance(r, dict) and r.get("is_true_dragon"))
    total = len(ranking)
    generated = (now or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")

    ts = str(result.get("timestamp") or "")
    if len(ts) == 15 and ts[8] == "_":          # YYYYMMDD_HHMMSS
        ts_disp = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]} {ts[9:11]}:{ts[11:13]}:{ts[13:]}"
    else:
        ts_disp = ts or "—"

    params = result.get("params") or {}
    meta_bits = [
        f"扫描时间 <code>{_esc(ts_disp)}</code>",
        f"耗时 <code>{_esc(_fmt_num(result.get('elapsed_s')))}s</code>",
        f"数据源 <code>{_esc(result.get('source') or 'v2')}</code>",
        f"top_n <code>{_esc(params.get('top_n', '—'))}</code>",
        f"候选 <code>{_esc(params.get('candidates_n', '—'))}</code>/板块 · "
        f"workers <code>{_esc(params.get('workers', '—'))}</code>",
    ]
    if log_lines is None:
        meta_bits.append("（未附日志）")

    if ranking:
        body = "".join(_row(r) for r in ranking if isinstance(r, dict))
        table = (
            '<div class="table-wrap"><table id="result">'
            f"<thead><tr>{_headers()}</tr></thead>"
            f"<tbody>{body}</tbody></table></div>"
        )
    else:
        table = (
            '<div class="table-wrap"><table id="result">'
            f"<thead><tr>{_headers()}</tr></thead>"
            '<tbody><tr class="empty-row"><td class="empty" colspan="12">'
            "本轮没有评分结果</td></tr></tbody></table></div>"
        )
        total = 0
        dragon_count = 0

    err = result.get("error")
    err_block = f'<div class="err">⚠️ {_esc(err)}</div>' if err else ""

    title_date = ts_disp.split(" ")[0] if ts_disp != "—" else generated.split(" ")[0]
    return "".join([
        "<!DOCTYPE html>\n",
        '<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n',
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n',
        f"<title>扫榜结果 {_esc(title_date)} · dragon-quant</title>\n",
        f"<style>{_CSS}</style>\n</head>\n<body>\n<div class=\"page\">\n",
        "<h1>🐉 龙头战法扫榜结果</h1>\n",
        f'<div class="meta">{" · ".join(meta_bits)}</div>\n',
        err_block,
        '<div class="bar">\n<span class="title">扫榜结果</span>\n',
        f'<span class="badge-red">{dragon_count} 真龙</span>\n',
        f'<span class="dim" id="candText">候选 {total} 只</span>\n',
        '<label class="chk"><input type="checkbox" id="onlyDragons">只看真龙</label>\n</div>\n',
        table,
        _log_section(result, log_lines),
        f"<footer>dragon-quant v{_esc(__version__)} · 生成于 {_esc(generated)}</footer>\n",
        f"</div>\n<script>{_JS}</script>\n</body>\n</html>\n",
    ])
