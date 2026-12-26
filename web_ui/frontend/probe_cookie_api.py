"""Cookie 三源写接口的契约校验（对 127.0.0.1:8799 真实后端）。

为什么单列一个脚本：
  1. `POST /api/cookie/set` 成功会**覆盖真实 Cookie 文件**，所以这里只压 400 分支；
  2. `POST /api/cookie/fetch` 会去开真实浏览器，可能长时间挂住，所以只验证 202/409 契约、
     不等待作业结束。
真正的 UI 交互（textarea + 保存 + 作业日志）由 smoke_web_ui.py 覆盖。
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover
    pass

BASE = "http://127.0.0.1:8799"
TOKEN = "testtok123"
HDRS = {"X-DQ-Token": TOKEN, "Content-Type": "application/json"}


def call(path: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=HDRS)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}


def main() -> int:
    fails: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(f"  [{'OK ' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
        if not ok:
            fails.append(name)

    print("\n== /api/cookie/* 契约校验 ==")

    status, body = call("/api/cookie/status")
    cookies = body.get("cookies", {})
    check("GET /api/cookie/status 三源齐全", set(cookies) == {"eastmoney", "eastmoney_his", "xueqiu"}, str(list(cookies)))
    check(
        "cookie status 每源含 ok/length",
        all(isinstance(v, dict) and "ok" in v and "length" in v for v in cookies.values()),
    )
    print("       " + json.dumps(cookies, ensure_ascii=False))
    backup = {k: v.get("length") for k, v in cookies.items()}

    # 400：空 cookie
    status, body = call("/api/cookie/set", "POST", {"source": "xq", "cookie": "   "})
    check("POST set 空串 → 400「需要 cookie 字符串」", status == 400 and body.get("error") == "需要 cookie 字符串", f"{status} {body}")

    # 400：非法 source（契约外的防御分支）
    status, body = call("/api/cookie/set", "POST", {"source": "bogus", "cookie": "a=b"})
    check("POST set 非法 source → 400", status == 400, f"{status} {body}")

    # 兜底：万一空串那条真的写进去了，用备份长度确认没被破坏
    status, body = call("/api/cookie/status")
    after = {k: v.get("length") for k, v in body.get("cookies", {}).items()}
    check("400 路径没有改动真实 Cookie 文件", after == backup, f"before={backup} after={after}")

    # POST /api/cookie/fetch → 202 + job_id（不等待作业结果）
    status, body = call("/api/cookie/fetch", "POST", {"source": "xueqiu"})
    if status == 202:
        check("POST fetch → 202 + job_id", isinstance(body.get("job_id"), str) and bool(body["job_id"]), json.dumps(body, ensure_ascii=False))
        job_id = body["job_id"]
        status2, body2 = call("/api/jobs/" + job_id)
        check("GET /api/jobs/{id} 能查到该作业", body2.get("kind") == "cookie_fetch", f"kind={body2.get('kind')} status={body2.get('status')}")
        # 同类型并发 → 409（exclusive 由 jobs.submit 决定；这里如实记录实际行为）
        status3, body3 = call("/api/cookie/fetch", "POST", {"source": "xueqiu"})
        check(
            "重复 POST fetch 的语义（202 允许并发 / 409 拒绝重复）",
            status3 in (202, 409),
            f"{status3} {json.dumps(body3, ensure_ascii=False)[:160]}",
        )
    else:
        check("POST fetch → 202 + job_id", False, f"{status} {json.dumps(body, ensure_ascii=False)[:200]}")

    print("\n" + "=" * 72)
    print(f"失败 {len(fails)} 项" + (f"：{fails}" if fails else ""))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
