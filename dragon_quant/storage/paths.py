"""
统一数据目录管理

所有持久化路径收口于此：
  DATA_DIR    — 数据根目录
  COOKIE_DIR  — Cookie 存储
  CACHE_DIR   — 接口数据缓存
  LOG_DIR     — 结构化日志 (JSONL)
  RESULTS_DIR — 扫描报告 (TXT, data/results)
  SHARED_DIR  — 子进程共享缓存快照
  DB_PATH     — SQLite 数据库文件

跨平台兼容：macOS / Linux / Windows
"""

import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional


def _get_data_dir() -> Path:
    override = os.environ.get("DQ_DATA_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / "dragon-quant"
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "dragon-quant"
    else:
        base = Path(
            os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")
        )
        return base / "dragon-quant"


DATA_DIR = _get_data_dir()
COOKIE_DIR = DATA_DIR / "cookies"
CACHE_DIR = DATA_DIR / "cache"
LOG_DIR = DATA_DIR / "logs"
RESULTS_DIR = DATA_DIR / "results"
SHARED_DIR = DATA_DIR / "shared"
DB_PATH = DATA_DIR / "dragon.db"

for _d in [COOKIE_DIR, CACHE_DIR, LOG_DIR, RESULTS_DIR, SHARED_DIR]:
    _d.mkdir(parents=True, exist_ok=True)


def get_save_dir(fallback_base: Optional[Path] = None) -> Path:
    """扫榜快照 / 信号文件的落盘目录（**不创建目录**，调用方自行 mkdir）。

    环境变量 `DQ_SAVE_DIR` 优先；未设置时回退到 `fallback_base / "Save"`。
    `fallback_base` 由调用方显式传入（H5 跟 `DATA_DIR.parent`），不传时按
    `DATA_DIR.parent` —— **不写死**，避免以后换入口时悄悄挪动既有落盘位置。
    """
    override = os.environ.get("DQ_SAVE_DIR")
    if override:
        return Path(override)
    base = Path(fallback_base) if fallback_base is not None else DATA_DIR.parent
    return base / "Save"


def scan_snapshot_path(save_dir: Path, now: Optional[datetime] = None,
                       ext: str = ".html") -> Path:
    """扫榜结果报告的路径：`2026-10-12.html`，同日已有则依次 `2026-10-12-2.html`、
    `2026-10-12-3.html` …（`-N` = 当天第 N 个文件，**不覆盖已有报告**）。

    日期用 ISO 补零（`%Y-%m-%d`）。⚠️ `Save/` 里旧版 `.txt` 存档用的是**不补零**的
    `2026.9.17.txt` 命名，那是历史存档，**保留不动**；新报告一律 ISO 命名，互不冲突。

    内容是 `report_html.render_scan_html()` 产出的自包含 HTML（旧版是日志全文 .txt，
    历史 .txt 存档保留不动，只是不再新增）。`ext` 仅为兼容显式指定扩展名而留。
    """
    now = now or datetime.now()
    stem = f"{now.year:04d}-{now.month:02d}-{now.day:02d}"
    save_dir = Path(save_dir)
    path = save_dir / f"{stem}{ext}"
    if not path.exists():
        return path
    # 当天第 N 个：从 2 开始往后找第一个没被占用的序号
    n = 2
    while True:
        path = save_dir / f"{stem}-{n}{ext}"
        if not path.exists():
            return path
        n += 1
