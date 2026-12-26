"""
web_ui/launcher.py — 「网页版」启动器（单实例）

唯一的图形入口：双击 `打开网页版.bat` 时走这里（桌面 Tk 版已删除）。

做三件事（都是 bat 里做不了或做起来很难受的）：
1. 计算局域网地址并打印，方便手机直接照着输；
2. 端口被占用时提示「服务已在运行」并直接打开浏览器，而不是报一堆栈；
3. 令牌可选：局域网绑定时自动生成一次并复用（存在数据目录），
   避免每次重启都换地址、手机上要重输。
"""

from __future__ import annotations

import json
import secrets
import socket
import sys
import webbrowser
from pathlib import Path
from typing import Optional


def _port_busy(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.6)
        return s.connect_ex((host, port)) == 0


def _local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def _token_file() -> Path:
    from dragon_quant.storage.paths import DATA_DIR
    return DATA_DIR / "h5_token.txt"


def load_or_create_token(explicit: Optional[str] = None) -> str:
    """令牌优先级：命令行 > 已存文件 > 新建。"""
    if explicit:
        return explicit.strip()
    p = _token_file()
    try:
        if p.is_file():
            saved = p.read_text(encoding="utf-8").strip()
            if saved:
                return saved
    except Exception:
        pass
    token = secrets.token_urlsafe(9)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(token + "\n", encoding="utf-8")
    except Exception:
        pass
    return token


def _probe_running_server(port: int) -> Optional[dict]:
    """探测占用端口的服务是不是我们的 H5（顺带取回它真正的 laa 地址与令牌状态）。

    关键：**不能**用本地生成的令牌去拼地址 —— 已在运行的服务用的是它自己
    启动时的令牌，猜错就会让用户拿到一个 401 的链接。
    """
    import json as _json
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2.5) as r:
            data = _json.loads(r.read().decode("utf-8"))
        return data if isinstance(data, dict) else None
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return {"ok": True, "auth_required": True, "_unauthorized": True}
        return None
    except Exception:
        return None


def _open(url: str):
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main(argv: Optional[list[str]] = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="dragon-quant-h5", description="dragon-quant 网页版启动器")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--lan", action="store_true", help="允许局域网访问（手机/平板）")
    p.add_argument("--token", default=None, help="指定访问令牌")
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args(argv)

    host = "0.0.0.0" if args.lan else "127.0.0.1"
    # 局域网模式才需要令牌；令牌持久化，避免每次重启都换地址
    token = load_or_create_token(args.token) if args.lan else (args.token or None)

    if _port_busy(args.port):
        info = _probe_running_server(args.port)
        url = f"http://localhost:{args.port}/"
        if info is None:
            print(f"❌ 端口 {args.port} 被其它程序占用（不是 dragon-quant H5）。")
            print("   换个端口：--port 8766")
            return 1
        print(f"✅ 服务已在运行（端口 {args.port}），直接打开浏览器。")
        print(f"   本机地址: {url}   ← 本机回环免令牌，直接能用")
        if info.get("auth_required"):
            saved = load_or_create_token(None) if args.lan else None
            if saved:
                print(f"   局域网地址: http://{_local_ip()}:{args.port}/?token={saved}")
                print(f"   （令牌文件: {_token_file()}）")
            else:
                print(f"   该服务需要令牌，令牌在: {_token_file()}")
        if not args.no_browser:
            _open(url)
        return 0

    from web_ui.server import start_server
    try:
        start_server(port=args.port, open_browser=not args.no_browser,
                     default_source="v2", host=host, token=token)
    except KeyboardInterrupt:
        pass
    except OSError as e:
        print(f"❌ 启动失败: {e}")
        print("   端口可能被占用，换一个：--port 8766")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
