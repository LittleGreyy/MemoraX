"""3 号呈现层 HTTP 服务（只用标准库，零依赖）。

启动：
    python webapp/server.py                 # 自动：有 .env/Key 走真实模式，否则离线演示模式（假服务 + 预置历史）
    python webapp/server.py --offline --port 8765
    python webapp/server.py --live          # 真实 MemoraxClient（需要 .env 里的 MEMORAX_API_KEY）

API（全部返回 JSON，UTF-8）：
    GET  /api/state                → 整页状态（facts / handoffs / conflicts / private / conclusions / summary）
    POST /api/demo/step            {action: handoff|conflict|resolve|outcome, ...}
    POST /api/conflict/resolve     {winner_claim, resolver, reason}
    POST /api/search               {query, top_k} → 只读检索验证（看 1 号账本过滤）
    POST /api/day-one              {question?, agent_id?, claim?} → 只读空实现测试：空库 / 第 1 天 / 当前库各答一次
    POST /api/demo/reset           → 仅离线模式：删临时账本按预置历史重灌
"""

import argparse
import json
import mimetypes
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from webapp.bootstrap import build_service  # noqa: E402
from webapp.service import DemoError, PresenterService  # noqa: E402

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BODY = 1_000_000  # 1 MB


def _json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "MemoraX-Presenter/1.0"
    service = None  # 类属性由 make_server 注入

    def log_message(self, fmt, *args):  # 安静一点，只留错误
        if str(args[0] if args else "").startswith(("GET /api", "POST /api")):
            return
        if args and str(args[1]).startswith(("4", "5")):
            sys.stderr.write("[http] %s %s\n" % (args[0], args[1]))

    # ---------- 基础 ----------
    def _send(self, status, payload, content_type="application/json; charset=utf-8"):
        if isinstance(payload, (dict, list)):
            data = _json_bytes(payload)
        elif isinstance(payload, str):
            data = payload.encode("utf-8")
        else:
            data = payload
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise DemoError("请求体过大", status=413, extra={"code": "body_too_large"})
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            raise DemoError("请求体不是合法 JSON", status=400, extra={"code": "bad_json"})
        if not isinstance(data, dict):
            raise DemoError("请求体必须是 JSON 对象", status=400, extra={"code": "bad_json"})
        return data

    def _error(self, exc):
        extra = getattr(exc, "extra", None) or {}
        status = getattr(exc, "status", 500)
        body = {"ok": False, "error": str(exc)}
        body.update(extra)
        self._send(status, body)

    # ---------- 路由 ----------
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/state":
            try:
                self._send(200, self.service.state())
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if path == "/api/health":
            self._send(200, {"ok": True, "mode": "live" if self.service.live else "offline"})
            return
        self._serve_static(path)

    def do_POST(self):
        path = urlparse(self.path).path
        svc = self.service
        try:
            body = self._read_json()
            if path == "/api/demo/step":
                action = str(body.get("action") or "").strip()
                if action == "handoff":
                    result = svc.step_handoff()
                elif action == "conflict":
                    result = svc.step_conflict()
                elif action == "resolve":
                    result = svc.resolve(body)
                elif action == "outcome":
                    result = svc.step_outcome()
                else:
                    raise DemoError(f"未知步骤: {action}", status=400, extra={"code": "bad_action"})
                self._send(200, {"ok": True, "result": result, "state": svc.state()})
            elif path == "/api/conflict/resolve":
                result = svc.resolve(body)
                self._send(200, {"ok": True, "result": result, "state": svc.state()})
            elif path == "/api/search":
                # top_k 不传时用 service 默认值 8；显式传 null / 非数字交给 service 校验（400 bad_top_k）
                if "top_k" in body:
                    result = svc.search_preview(body.get("query"), body.get("top_k"))
                else:
                    result = svc.search_preview(body.get("query"))
                self._send(200, {"ok": True, **result})
            elif path == "/api/demo/reset":
                result = svc.reset()
                self._send(200, {"ok": True, "result": result, "state": svc.state()})
            elif path == "/api/day-one":
                # 只读「空实现测试 / 第 1 天」：同一个问题在空库 / 第 1 天 / 当前演示库各答一次
                result = svc.day_one(body.get("question"), body.get("agent_id"), body.get("claim"))
                self._send(200, {"ok": True, **result})
            else:
                raise DemoError(f"没有这个接口: {path}", status=404, extra={"code": "not_found"})
        except DemoError as exc:
            self._error(exc)
        except Exception as exc:  # noqa: BLE001
            self._error(exc)

    # ---------- 静态文件 ----------
    def _serve_static(self, path):
        if path in ("/", ""):
            path = "/index.html"
        rel = path.lstrip("/")
        target = (STATIC_DIR / rel).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self._send(403, {"ok": False, "error": "forbidden"})
            return
        if not target.is_file():
            self._send(404, {"ok": False, "error": f"not found: {path}", "code": "not_found"})
            return
        ctype, _ = mimetypes.guess_type(str(target))
        if target.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        elif target.suffix == ".json":
            ctype = "application/json; charset=utf-8"
        elif target.suffix == ".svg":
            ctype = "image/svg+xml"
        else:
            ctype = ctype or "application/octet-stream"
        try:
            data = target.read_bytes()
        except OSError as exc:
            self._send(500, {"ok": False, "error": str(exc)})
            return
        self._send(200, data, content_type=ctype)


class PresenterServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, service):
        handler = type("BoundApiHandler", (ApiHandler,), {"service": service})
        super().__init__(addr, handler)


def make_server(host="127.0.0.1", port=8765, service=None, **service_kwargs):
    service = service or build_service(**service_kwargs)
    return PresenterServer((host, port), service)


def main(argv=None):
    parser = argparse.ArgumentParser(description="MemoraX T7 呈现层（3 号）：记忆网络 + 冲突裁决 + 引用溯源")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--offline", action="store_true", help="强制离线演示模式（假服务 + 预置历史）")
    parser.add_argument("--live", action="store_true", help="强制真实模式（需要 .env 里的 MEMORAX_API_KEY）")
    parser.add_argument("--ledger", default=None, help="离线账本路径（默认 conflict_ledger.web.json）")
    parser.add_argument("--snapshot", default=None, help="呈现层现场状态路径")
    args = parser.parse_args(argv)
    if args.offline and args.live:
        print("--offline 和 --live 只能选一个")
        return 2
    live = True if args.live else (False if args.offline else None)
    service = build_service(live=live, ledger_path=args.ledger, snapshot_path=args.snapshot)
    server = PresenterServer((args.host, args.port), service)
    print("=" * 64)
    print("MemoraX T7 · 呈现层（3 号）")
    print(f"  模式: {'真实 MemoraxClient' if service.live else '离线演示（FakeMemorax 假服务 + 预置历史 16+2+4）'}")
    print(f"  地址: http://{args.host}:{args.port}/")
    print(f"  账本: {service.store.ledger_path}")
    print("=" * 64)
    # 真实模式首次 /api/state 要 3–4 秒（3 次私有检索 + 2 次交接包检索 + 1 次核心检索都是远端请求，
    # 之后全部命中缓存，毫秒级）。这里在后台线程里先热一次：静态页面（HTML/CSS/JS）照常秒开，
    # /api/state 第一次请求会等热缓存线程把锁放掉再命中，用户不用盯着空白页等 4 秒。
    def _warm():
        t0 = time.time()
        try:
            service.state()
            print(f"  预热: /api/state 缓存已就绪（首次构建 {time.time() - t0:.2f}s，之后毫秒级）",
                  flush=True)
        except Exception as exc:  # noqa: BLE001  预热失败不影响服务，请求时再建
            print(f"  预热失败（不影响使用）: {exc}", flush=True)

    threading.Thread(target=_warm, name="state-warm", daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
