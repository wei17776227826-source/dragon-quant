"""
Web UI 服务器 — H5 入口

基于 Python 3 stdlib http.server，零外部依赖：
- 静态资源：托管 Vite 产物 `web_ui/dist`，带 SPA fallback。
- 业务接口：统一走 `web_ui/api.py` 的 JSON 路由（含扫榜作业与 SSE 进度）。
- 局域网：`--host 0.0.0.0` 绑全网卡并启用令牌（能读库、能触发真实行情请求，
  裸奔在局域网是事故）。默认只绑 127.0.0.1。

用法：
    python -m web_ui.server [--port 8765] [--host 0.0.0.0] [--token XXX]
    dragon-quant review --ui          # CLI：回测后打开本服务
    dragon-quant web --lan            # CLI：H5 模式（局域网 + 令牌）
"""

import argparse
import json
import secrets
import socket
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

from web_ui.api import LOOPBACK_HOSTS, Api, dumps
from web_ui.jobs import DONE_STATUSES, JOBS, MONITOR

# 项目根目录（web_ui 的父级）
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Vite 构建产物目录（前端源码在 web_ui/frontend，构建到此）
_DIST_DIR = (Path(__file__).resolve().parent / "dist").resolve()

# 静态资源扩展名 → Content-Type
_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".map": "application/json; charset=utf-8",
}

_BUILD_HINT = (
    "<html><body style='font-family:sans-serif;padding:40px'>"
    "<h1>Web UI 尚未构建</h1>"
    "<p>请先构建前端产物：</p>"
    "<pre>cd web_ui/frontend\nnpm install\nnpm run build</pre>"
    "</body></html>"
)

_MAX_BODY = 1 << 20      # 请求体上限 1 MiB（都是小 JSON，不需要更大）
_SSE_WAIT = 15.0         # SSE 无数据时的 keepalive 间隔（秒）


def _local_ip() -> str:
    """取本机对外 IPv4（UDP socket 不发包，只为查路由选中的网卡）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def _resolve_static(path: str) -> Optional[Path]:
    """将 URL 路径解析为 dist 内的安全文件路径。

    做目录边界校验，禁止 `..` 路径穿越；越界或不存在返回 None。
    """
    rel = path.lstrip("/")
    if not rel:
        return None
    candidate = (_DIST_DIR / rel).resolve()
    # 边界校验：必须仍在 dist 目录内
    if candidate != _DIST_DIR and _DIST_DIR not in candidate.parents:
        return None
    if candidate.is_file():
        return candidate
    return None


def _persist_token(token: str) -> Optional[Path]:
    """把自动生成的令牌写进数据目录，方便下次启动复用、也方便用户查。

    与 web_ui/launcher.py 的令牌文件**必须同一个路径**，否则重启后手机上
    存的旧链接会失效。
    """
    try:
        from dragon_quant.storage.paths import DATA_DIR
        p = Path(DATA_DIR) / "h5_token.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(token + "\n", encoding="utf-8")
        return p
    except Exception:
        return None


def _load_persisted_token() -> Optional[str]:
    """读取上次保存的令牌；没有或读失败返回 None。

    与 `_persist_token`、`web_ui/launcher.py` 的令牌文件**必须同一路径**，
    否则重启后手机上存的链接会 401。
    """
    try:
        from dragon_quant.storage.paths import DATA_DIR
        p = Path(DATA_DIR) / "h5_token.txt"
        if p.is_file():
            v = p.read_text(encoding="utf-8").strip()
            return v or None
    except Exception:
        return None
    return None


class ReviewHandler(BaseHTTPRequestHandler):
    """HTTP 请求处理器。

    - `/api/*` → web_ui/api.py 的 JSON 路由（先过令牌）
    - 其余     → dist 静态资源，未命中回退 SPA 入口 index.html

    类属性 `api` / `server_version` 由 start_server 注入（ThreadingHTTPServer
    每个请求新建 handler 实例，类属性是这里传递配置最省事的方式）。
    """

    api: Api = Api()
    protocol_version = "HTTP/1.1"

    # ---------- 基础设施 ----------

    def log_message(self, fmt, *args):  # 降噪：默认会往 stderr 打每行请求
        pass

    def handle_one_request(self):
        """吞掉「客户端提前断开」的 socket 异常。

        手机息屏 / 切页 / 关标签都会重置连接，默认实现会把整个栈打到
        stderr 上，日志里全是噪声（服务本身工作正常）。
        """
        try:
            super().handle_one_request()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            self.close_connection = True
        except OSError as e:
            if getattr(e, "winerror", None) == 10054 or getattr(e, "errno", None) in (104, 32):
                self.close_connection = True
            else:
                raise

    def _client_ok(self) -> bool:
        """校验令牌。

        接受两处来源：`X-DQ-Token` 头，或 `?token=` 查询参数（方便手机直接开链接）。

        **回环地址（本机浏览器）免令牌**：本机打开页面时地址里通常不带 token
        （启动器打印的 localhost 地址就不带），若强制校验会导致页面上每个接口都
        401 —— 用户看到的只是"自动获取失败"，很难定位。局域网来的请求仍然必须带
        令牌，安全性不受影响。
        """
        if self._is_loopback():
            return True
        supplied = self.headers.get("X-DQ-Token")
        if not supplied:
            supplied = (parse_qs(urlparse(self.path).query).get("token") or [None])[0]
        return self.api.check_token(supplied)

    def _is_loopback(self) -> bool:
        try:
            host = (self.client_address[0] or "").strip()
        except Exception:
            return False
        return host in LOOPBACK_HOSTS

    def _read_body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        if n > _MAX_BODY:
            raise ValueError("请求体过大")
        raw = self.rfile.read(n)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("请求体不是合法 JSON")
        return data if isinstance(data, dict) else {"value": data}

    # ---------- 响应工具 ----------

    def _send_json(self, obj, status: int = 200, extra_headers: Optional[dict] = None):
        body = dumps(obj)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, message: str, status: int):
        self._send_json({"error": message}, status)

    def _serve_static(self, raw_path: str):
        """托管 dist 静态资源；未命中文件则回退 SPA 入口 index.html。"""
        index = _DIST_DIR / "index.html"
        if not index.is_file():
            body = _BUILD_HINT.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        target = _resolve_static(raw_path)
        # 命中具体静态文件 → 直接返回；否则回退 index.html（SPA 入口）
        if target is None:
            target = index
            cache = "no-cache, no-store, must-revalidate"
        else:
            # 带哈希的 assets 可长缓存，其余不缓存
            cache = (
                "public, max-age=31536000, immutable"
                if "/assets/" in raw_path
                else "no-cache"
            )

        body = target.read_bytes()
        ctype = _CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    # ---------- 路由分发 ----------

    def do_GET(self):
        parsed = urlparse(self.path)
        raw_path = parsed.path
        path = raw_path.rstrip("/") or "/"

        # 静态资源不需要令牌（页面本身要能打开，否则无法引导用户填 token）
        if not path.startswith("/api/"):
            try:
                self._serve_static(raw_path)
            except Exception:
                pass
            return

        if not self._client_ok():
            self._send_error_json("未授权：缺少或错误的访问令牌", 401)
            return

        # 盘中监测是长驻流，单独处理
        if raw_path.rstrip("/") == "/api/monitor/stream":
            self._serve_monitor_stream()
            return

        # SSE 单独处理（长连接，不走一次性 JSON 分发）；按原始 path 匹配，
        # 避免 rstrip("/") 把 "/api/jobs/{id}/stream/" 的结尾斜杠吃掉后失配
        if raw_path.startswith("/api/jobs/") and raw_path.rstrip("/").endswith("/stream"):
            job_id = raw_path.rstrip("/")[len("/api/jobs/"):-len("/stream")].strip("/")
            self._serve_job_stream(job_id)
            return

        try:
            query = parse_qs(parsed.query)
            # 把客户端地址透给 handler（/api/health 用它判断"你这一侧是否还需要令牌"）
            query["_client_host"] = [self.client_address[0] if self.client_address else ""]
            out, status = self.api.dispatch("GET", path, query, {})
        except Exception as e:
            out, status = {"error": f"{type(e).__name__}: {e}"}, 500
        self._send_json(out, status)

    def do_POST(self):
        self._handle_write("POST")

    def do_PATCH(self):
        self._handle_write("PATCH")

    def do_PUT(self):
        self._handle_write("PUT")

    def do_DELETE(self):
        self._handle_write("DELETE")

    def _handle_write(self, method: str):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if not path.startswith("/api/"):
            self._send_error_json("not found", 404)
            return
        if not self._client_ok():
            self._send_error_json("未授权：缺少或错误的访问令牌", 401)
            return
        try:
            body = self._read_body()
        except ValueError as e:
            self._send_error_json(str(e), 400)
            return
        try:
            query = parse_qs(parsed.query)
            query["_client_host"] = [self.client_address[0] if self.client_address else ""]
            out, status = self.api.dispatch(method, path, query, body)
        except Exception as e:
            out, status = {"error": f"{type(e).__name__}: {e}"}, 500
        self._send_json(out, status)

    # ---------- SSE：作业进度 ----------

    def _serve_job_stream(self, job_id: str):
        """`GET /api/jobs/{id}/stream` — Server-Sent Events 推送日志与阶段。"""
        job = JOBS.get(job_id)
        if job is None:
            self._send_error_json(f"作业不存在: {job_id}", 404)
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        since = 0
        last_phase = None
        try:
            while True:
                # 新日志：阶段随行一起给（写入时刻的快照），前端据此恢复阶段，
                # 不依赖 progress 事件的到达时序。
                emitted = False
                for item in job.logs(since):
                    since = item["seq"] + 1
                    last_phase = item["phase"]
                    emitted = True
                    self._sse("log", {"line": item["line"],
                                      "phase": item["phase"],
                                      "phase_message": item["phase_message"]})

                # 兜底：本轮没有新行但阶段已推进时补一个 progress 事件。
                # 无新行时不读 job.phase，避免开局推一个空阶段。
                if not emitted and job.phase and job.phase != last_phase:
                    last_phase = job.phase
                    self._sse("progress", {"phase": job.phase,
                                           "message": job.phase_message})

                if job.status in DONE_STATUSES:
                    self._sse("done", {
                        "status": job.status,
                        "elapsed_s": job.snapshot(include_result=False)["elapsed_s"],
                        "result": job.result,
                        "error": job.error,
                    })
                    break

                cursor = job.log_cursor()
                JOBS.wait_for_change(job, cursor, timeout=_SSE_WAIT)
                if job.log_cursor() == cursor and job.status not in DONE_STATUSES:
                    self.wfile.write(b": keepalive\n\n")   # 防中间设备掐连接
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            pass   # 客户端关了页面，正常结束
        except Exception:
            pass
        finally:
            try:
                self.wfile.flush()
            except Exception:
                pass

    def _sse(self, event: str, data: dict):
        payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"
        self.wfile.write(payload.encode("utf-8"))
        self.wfile.flush()

    def _serve_monitor_stream(self):
        """`GET /api/monitor/stream` — 盘中监测的实时盘面推送。

        与作业流的区别：这是**长驻**流（监测一开就一直有数据），没有 done 事件；
        客户端断开即结束。没变化时定期发 tick 快照（前端要的就是"当前盘面"）。
        """
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        last_gen = None
        try:
            while True:
                status = MONITOR.status()
                # 换代（start/stop）或新 tick → 推一次完整状态
                cursor = (status["generation"], status["ticks"])
                if cursor != last_gen:
                    last_gen = cursor
                    self._sse("tick", status)
                else:
                    # 无变化：等最多 20s 再检查；期间发注释保活
                    MONITOR.wait_for_update(cursor, timeout=20.0)
                    if MONITOR.cursor == cursor:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            pass
        except Exception:
            pass
        finally:
            try:
                self.wfile.flush()
            except Exception:
                pass


class _Server(ThreadingHTTPServer):
    """支持多并发请求的服务器。

    必须 threading：扫一次榜要 40~80s，单线程 HTTPServer 会把整个站点卡死
    （连静态资源都打不开）。daemon_threads 让 Ctrl+C 能干净退出。
    """

    daemon_threads = True
    allow_reuse_address = True


def start_server(port: int = 8765, open_browser: bool = True,
                 default_source: str = "v2", host: str = "127.0.0.1",
                 token: Optional[str] = None):
    """启动 HTTP 服务器。

    Args:
        port: 监听端口
        open_browser: 是否自动打开浏览器
        default_source: 默认版本体系（v1/v2），前端首屏用
        host: 绑定地址。127.0.0.1=仅本机；0.0.0.0=局域网可访问（需令牌）
        token: 访问令牌。host 为 0.0.0.0 且未提供时自动生成
    """
    default_source = default_source if default_source in {"v1", "v2"} else "v2"

    lan = host not in ("127.0.0.1", "localhost")
    # 令牌来源优先级：显式传入 > 已持久化 > （局域网时）新生成并保存
    if not token:
        token = _load_persisted_token()
    if lan and not token:
        token = secrets.token_urlsafe(12)
        saved = _persist_token(token)
        print(f"🔑 已自动生成访问令牌: {token}")
        if saved:
            print(f"   （已存到 {saved}，下次启动会复用，手机上的链接不会失效）")
    elif token:
        print(f"🔑 使用访问令牌: {token}")

    # 本机地址也带上令牌：这样无论从哪个入口打开，页面里都有令牌可用
    local_url = f"http://localhost:{port}/?source={default_source}"
    if token:
        local_url += f"&token={token}"
    lan_url = ""
    if lan:
        lan_url = f"http://{_local_ip()}:{port}/"
        if token:
            lan_url += f"?token={token}"

    ReviewHandler.api = Api(token=token, lan_url=lan_url)
    server = _Server((host, port), ReviewHandler)

    print(f"🐉 Web UI 已启动 → {local_url}")
    if lan_url:
        print(f"📱 手机/平板（同一局域网）→ {lan_url}")
        print("   ⚠️ 该地址含访问令牌，不要发到群里；令牌即等同于你的数据权限")
    else:
        print("   仅本机可访问；要局域网访问请加 --host 0.0.0.0")
    if token:
        print("   本机回环地址已免令牌；局域网访问仍需上面链接里的令牌")
    print("   按 Ctrl+C 停止服务")

    if open_browser:
        try:
            webbrowser.open(local_url)
        except Exception:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n👋 服务器已停止")
    finally:
        server.server_close()


def main():
    p = argparse.ArgumentParser(description="dragon-quant H5 服务")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--host", default=None,
                   help="绑定地址；0.0.0.0 = 局域网可访问（需令牌）")
    p.add_argument("--lan", action="store_true",
                   help="等价于 --host 0.0.0.0（局域网手机/平板可开）")
    p.add_argument("--token", default=None, help="访问令牌；局域网绑定时未提供则自动生成")
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--source", default="v2", choices=["v1", "v2"])
    args = p.parse_args()

    host = args.host or ("0.0.0.0" if args.lan else "127.0.0.1")
    start_server(args.port, open_browser=not args.no_browser, default_source=args.source,
                 host=host, token=args.token)


if __name__ == "__main__":
    main()
