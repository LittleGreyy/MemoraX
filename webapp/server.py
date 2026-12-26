"""3 号呈现层 HTTP 服务（只用标准库，零依赖）。

启动：
    python webapp/server.py                 # 自动：有 .env/Key 走真实模式，否则离线演示模式（假服务 + 预置历史）
    python webapp/server.py --offline --port 8765
    python webapp/server.py --live          # 真实 MemoraxClient（需要 .env 里的 MEMORAX_API_KEY）

API（全部返回 JSON，UTF-8）：
    GET  /api/state                → 整页状态（facts / handoffs / conflicts / private / conclusions / summary）
    GET  /api/progress             → 真实模式当前写入进度（0.3s 轮询：写到哪一步 / 第几条 / 已用秒数）
    POST /api/demo/step            {action: handoff|conflict|resolve|outcome, ...}
    POST /api/conflict/resolve     {winner_claim, resolver, reason}
    POST /api/search               {query, top_k} → 只读检索验证（看 1 号账本过滤）
    POST /api/day-one              {question?, agent_id?, claim?} → 只读空实现测试：空库 / 第 1 天 / 当前库各答一次
    POST /api/demo/reset           → 仅离线模式：删临时账本按预置历史重灌
    POST /api/mode                 {mode: live|offline, key?, remember?} → 页面内切换数据源（离线演示 ↔ 真实 MemoraxClient；Key 可现场填）
"""

import argparse
import hmac
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from webapp.acl import redact_private_payload  # noqa: E402
from webapp.bootstrap import (  # noqa: E402
    build_service, clean_key, current_key, key_fingerprint, key_info, live_current_run_no,
    read_run_meta, remember_key, set_runtime_key,
)
from webapp.service import DemoError, PresenterService  # noqa: E402

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BODY = 1_000_000  # 1 MB
_MODE_LOCK = threading.Lock()  # 页面内切换数据源（offline ↔ live）时串行换服务对象


def _live_run_info(service):
    """这一场真实演示的标识与灌种子进度（离线 / 显式账本路径返回 run=None）。"""
    meta_path = getattr(service, "run_meta_path", None)
    if not meta_path or not getattr(service, "live", False):
        return {"run": None, "app_id": None, "seeding": None}
    meta = read_run_meta(meta_path)
    seed = meta.get("seed") if isinstance(meta.get("seed"), dict) else {}
    return {
        "run": getattr(service, "run_no", None) or meta.get("run"),
        "app_id": getattr(service, "run_app_id", None) or meta.get("app_id"),
        "seeding": {
            "status": seed.get("status") or "pending",
            "written": int(seed.get("written") or 0),
            "total": int(seed.get("total") or 0),
        },
    }


def _probe_live_key(key):
    """用一次只读检索校验页面输入的 Key；通过返回 None，失败返回给人看的原因（绝不带 Key 本身）。"""
    from src.memorax_client import MemoraxClient
    from src.memory_store import SHARED_USER

    try:
        client = MemoraxClient(api_key=key)
        client.search(SHARED_USER, "记忆", top_k=1)
        return None
    except Exception as exc:  # noqa: BLE001
        raw = str(exc) or exc.__class__.__name__
        detail, code = raw, ""
        # MemoraxClient 把服务端 JSON 原样放在 "HTTP 401: {...}" 里，这里只取一句人能看懂的话
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            try:
                err = (json.loads(raw[start:end + 1]) or {}).get("error")
                if isinstance(err, dict):
                    detail = str(err.get("message") or err.get("reason") or err.get("code") or raw)
                    code = str(err.get("code") or "")
                elif err:
                    detail = str(err)
            except ValueError:
                pass
        low = (raw + " " + code + " " + detail).lower()
        if ("401" in raw or "403" in raw or "auth" in low or "unauthorized" in low
                or "forbidden" in low or "invalid" in low or "token" in low
                or "鉴权" in raw or "密钥" in raw):
            return "Key 校验没通过：" + detail[:100]
        return "连不上 MemoraX，没法校验 Key：" + detail[:120]


def _warm_state(service):
    """真实模式首次 /api/state 要 3–4 秒（多次远端检索），起服务后先在后台热一次缓存。"""
    t0 = time.time()
    try:
        service.state()
        print(f"  预热: /api/state 缓存已就绪（首次构建 {time.time() - t0:.2f}s，之后毫秒级）", flush=True)
    except Exception as exc:  # noqa: BLE001  预热失败不影响服务，请求时再建
        print(f"  预热失败（不影响使用）: {exc}", flush=True)


def _json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "MemoraX-Presenter/1.0"
    service = None  # 类属性由 make_server 注入
    api_token = ""  # 同源页面令牌（PresenterServer 注入）：所有 /api/*（除 /api/health）都要带 X-MemoraX-Token

    def log_message(self, fmt, *args):  # 安静一点，只留错误
        if str(args[0] if args else "").startswith(("GET /api", "POST /api")):
            return
        if args and str(args[1]).startswith(("4", "5")):
            sys.stderr.write("[http] %s %s\n" % (args[0], args[1]))

    # ---------- 基础 ----------
    def _host_allowed(self):
        """只接受本机 Host（防 DNS rebinding 把本地接口当同源读走）。"""
        raw = (self.headers.get("Host") or "").strip()
        if not raw:
            return False
        hostname = (urlparse("//" + raw).hostname or "").lower()
        bind_host = str(getattr(self.server, "bind_host", "127.0.0.1")).lower()
        if bind_host in ("127.0.0.1", "localhost", "::1"):
            return hostname in ("127.0.0.1", "localhost", "::1")
        return True

    def _request_guard(self, *, is_post=False, path=None):
        """请求来源、格式与令牌校验：

        - Host 必须是本机（服务只监听回环时），挡住 DNS rebinding 读取 /api/state；
        - POST 若带 Origin，必须与 Host 同源；没有 Origin 的非浏览器客户端（测试 / curl）放行；
        - 带请求体的 POST 必须是 application/json：浏览器跨站的简单请求只能发 text/plain 等
          三种 Content-Type，卡住它就能挡住 CSRF（否则任意网页都能往本机接口发 no-cors POST
          切模式 / 推步骤 / 重置）；
        - /api/*（除公开的 /api/health）必须带页面注入的 X-MemoraX-Token，否则 401。
          令牌每次启动随机生成、只随同源 HTML 下发（不写日志、不回显），本机其它进程 /
          其它页签不能直接读私有数据或推进演示。
        """
        if not self._host_allowed():
            self._send(403, {"ok": False, "error": "forbidden host", "code": "bad_host"})
            return False
        if is_post:
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                o = urlparse(origin)
                h = urlparse("//" + (self.headers.get("Host") or "").strip())
                o_port = o.port or (443 if o.scheme == "https" else 80)
                h_port = h.port or 80
                same = (o.scheme in ("http", "https")
                        and (o.hostname or "").lower() == (h.hostname or "").lower()
                        and o_port == h_port)
                if not same:
                    self._send(403, {"ok": False, "error": "cross-origin request blocked",
                                     "code": "bad_origin"})
                    return False
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                length = -1
            if length < 0:
                self._send(400, {"ok": False, "error": "Content-Length 不合法",
                                 "code": "bad_length"})
                return False
            if length > 0:
                ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if ctype != "application/json":
                    self._send(415, {"ok": False, "error": "请求体必须是 application/json",
                                     "code": "bad_content_type"})
                    return False
        if path and path.startswith("/api/") and path != "/api/health":
            want = str(getattr(type(self), "api_token", "") or "")
            got = (self.headers.get("X-MemoraX-Token") or "").strip()
            if not want or not got or not hmac.compare_digest(got.encode("utf-8"),
                                                              want.encode("utf-8")):
                self._send(401, {"ok": False,
                                 "error": "未认证：缺少或无效的页面令牌（X-MemoraX-Token）",
                                 "code": "unauthorized"})
                return False
            # 只有页面自己声明控制台视角（X-MemoraX-Scope: console）才返回私有正文；
            # 默认只给计数 / 结构，见 webapp/acl.py::redact_private_payload
            self._console_scope = (
                (self.headers.get("X-MemoraX-Scope") or "").strip().lower() == "console")
        return True

    def _send(self, status, payload, content_type="application/json; charset=utf-8"):
        if isinstance(payload, (dict, list)) and not getattr(self, "_console_scope", False):
            payload = redact_private_payload(payload)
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
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            raise DemoError("Content-Length 不合法", status=400, extra={"code": "bad_length"})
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
        if not self._request_guard(path=path):
            return
        if path == "/api/state":
            try:
                self._send(200, self.service.state())
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if path == "/api/progress":
            # 写入进度：真实模式下一步/裁决在等 MemoraX 确认落库时，前端每 0.3s 轮询它显示写到哪了；
            # 只读内存字段、不拿服务锁，写入进行中也能秒回
            try:
                self._send(200, self.service.progress())
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if path == "/api/health":
            ok_key, key_note, key_from = key_info()
            self._send(200, {"ok": True, "mode": "live" if self.service.live else "offline",
                             "can_live": ok_key, "key_from": key_from, "key_note": key_note})
            return
        self._serve_static(path)

    def do_POST(self):
        path = urlparse(self.path).path
        if not self._request_guard(is_post=True, path=path):
            return
        svc = self.service
        try:
            body = self._read_json()
            if path == "/api/mode":
                self._switch_mode(body)
                return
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
                if svc.live:
                    # 真实模式：MemoraX 没有删除接口，旧记忆删不掉 —— 改为给当前 Key 新开一场
                    # （新 app_id 命名空间 + 独立本地账本 + 重新灌 22 条预置历史），从第 0 步重新开始
                    result = self._restart_live()
                    self._send(200, {"ok": True, "result": result, "state": self.service.state()})
                    return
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

    # ---------- 页面内切换数据源（offline ↔ live） ----------
    def _switch_mode(self, body):
        """把当前服务对象换成离线演示服务或真实 MemoraxClient 服务。

        body: {mode: live|offline, key?: "页面里填的 Key", remember?: 是否写进本机 .env}
        key 只在进程内存里用（不写日志、不回显）；写 .env 必须显式 remember=true。
        不删不改任何账本：离线那份临时账本原样留着（切回来进度还在），
        真实模式读的是仓库根目录的真实账本与快照。真实模式没有删除接口，reset 仍会被拒绝。
        """
        want = str(body.get("mode") or "").strip().lower()
        if want not in ("live", "offline"):
            raise DemoError("mode 只能是 live 或 offline", status=400, extra={"code": "bad_mode"})
        raw_key = body.get("key")
        key = ""
        if raw_key is not None and str(raw_key).strip() != "":
            key = clean_key(raw_key)
            if not key:
                raise DemoError("这个 Key 看起来是空的或占位符，请检查后重填", status=400,
                                extra={"code": "bad_key"})
        remember = bool(body.get("remember"))
        with _MODE_LOCK:
            cur = type(self).service
            if want == "offline":
                if not cur.live:
                    self._send(200, {"ok": True, "mode": want, "unchanged": True,
                                     "note": getattr(cur, "mode_note", "")})
                    return
                # 回到离线：优先复用启动时创建 / 上次离线的那一份服务，保留它的自定义账本路径、
                # 进度与内存状态；不能按默认路径重新 build（否则会读错账本，测试里实测 16→18）
                offline = getattr(type(self), "offline_service", None)
                if offline is None:
                    try:
                        offline = build_service(live=False)
                    except Exception as exc:  # noqa: BLE001
                        raise DemoError("切换失败：" + str(exc), status=503,
                                        extra={"code": "mode_switch_failed"})
                    type(self).offline_service = offline
                type(self).service = offline
                ok_key, key_note, key_from = key_info()
                self._send(200, {"ok": True, "mode": want, "note": getattr(offline, "mode_note", ""),
                                 "key_from": key_from, "key_note": key_note,
                                 "run": None, "app_id": None, "seeding": None,
                                 "fresh_run": False})
                return
            if not key and cur.live:
                self._send(200, {"ok": True, "mode": want, "unchanged": True,
                                 "note": getattr(cur, "mode_note", "")})
                return
            if want == "live":
                if key:
                    # 先用一次只读检索验证 Key 真能用，再换服务；无效 Key 不会被保存
                    bad = _probe_live_key(key)
                    if bad:
                        raise DemoError(bad, status=401, extra={"code": "bad_key"})
                    persisted = False
                    if remember:
                        try:
                            remember_key(key)
                            persisted = True
                        except OSError as exc:
                            raise DemoError("Key 校验通过，但写本机 .env 失败：" + str(exc), status=500,
                                            extra={"code": "key_save_failed"})
                    set_runtime_key(key, persisted=persisted)
                else:
                    ok_key, key_note, _from = key_info()
                    if not ok_key:
                        raise DemoError("还没有 MemoraX Key：在弹层里填一个再连接（" + key_note + "）",
                                        status=400, extra={"code": "key_required"})
            try:
                eff_key = key or current_key()
                fp = key_fingerprint(eff_key) if (want == "live" and eff_key) else None
                prev_run = live_current_run_no(fp) if fp else None
                new_svc = build_service(live=(want == "live"), api_key=key or None)
            except Exception as exc:  # noqa: BLE001
                raise DemoError("切换失败：" + str(exc), status=503,
                                extra={"code": "mode_switch_failed"})
            type(self).service = new_svc
            info = _live_run_info(new_svc) if want == "live" else {"run": None, "app_id": None, "seeding": None}
            if want == "live":
                # 后台先把真实库读一遍热好缓存，页面刷新后的第一次 /api/state 不用干等 4 秒
                threading.Thread(target=_warm_state, args=(new_svc,),
                                 name="state-warm", daemon=True).start()
            ok_key, key_note, key_from = key_info()
            # fresh_run：这个 Key 之前没跑过 / 还没灌过预置历史 → 这次是新开的一场（第 0 步）
            self._send(200, {"ok": True, "mode": want, "note": getattr(new_svc, "mode_note", ""),
                             "key_from": key_from, "key_note": key_note,
                             "run": info["run"], "app_id": info["app_id"], "seeding": info["seeding"],
                             "fresh_run": bool(want == "live" and info["run"] and info["run"] != prev_run)})

    def _restart_live(self):
        """真实模式下「新开一场」：给当前 Key 开一个新命名空间（第 N+1 场），从第 0 步重新灌预置历史。

        旧场的数据一条不删（MemoraX 没有删除接口），只是检索按 app_id 隔离、旧场原样留在
        runs/live/<指纹>/r<N-1> 里。显式账本路径启动的旧式真实服务仍然拒绝（返回 409 reset_forbidden）。
        """
        with _MODE_LOCK:
            cur = type(self).service
            if not cur.live:
                raise DemoError("当前不是真实模式", status=409, extra={"code": "not_live"})
            if not getattr(cur, "run_meta_path", None):
                cur.reset()  # 显式账本路径的旧式真实服务：照旧抛 409 reset_forbidden
            key = current_key()
            if not key:
                raise DemoError("还没有 MemoraX Key，没法新开一场", status=400,
                                extra={"code": "key_required"})
            prev_run = getattr(cur, "run_no", None)
            try:
                new_svc = build_service(live=True, api_key=key, new_run=True)
            except Exception as exc:  # noqa: BLE001
                raise DemoError("新开一场失败：" + str(exc), status=503,
                                extra={"code": "mode_switch_failed"})
            type(self).service = new_svc
            threading.Thread(target=_warm_state, args=(new_svc,),
                             name="state-warm", daemon=True).start()
            return {"ok": True, "step": 0, "fresh_run": True, "run": getattr(new_svc, "run_no", None),
                    "prev_run": prev_run, "app_id": getattr(new_svc, "run_app_id", None),
                    "seeding": (_live_run_info(new_svc) or {}).get("seeding")}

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
        # 同源页面令牌注入 HTML：页面 JS 读 <meta name="memorax-token"> 后放进 X-MemoraX-Token 头。
        # 令牌只出现同源 HTML 里，不写日志、不回显在接口响应里。
        if target.suffix == ".html":
            try:
                html = data.decode("utf-8")
            except UnicodeDecodeError:
                html = None
            if html is not None:
                meta = '<meta name="memorax-token" content="%s">' % str(self.api_token or "")
                if re.search(r"<head[^>]*>", html, flags=re.I):
                    html = re.sub(r"(<head[^>]*>)", lambda m: m.group(1) + "\n  " + meta,
                                  html, count=1, flags=re.I)
                else:
                    html = meta + "\n" + html
                data = html.encode("utf-8")
        self._send(200, data, content_type=ctype)


class PresenterServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, service, api_token=None):
        self.bind_host = str(addr[0])
        # 页面令牌：优先用环境变量（open_demo 启动子进程时注入同一个值，便于它自己做健康检查后的重置），
        # 否则每次启动随机生成。见 ApiHandler._request_guard。
        self.api_token = (str(api_token or "").strip()
                          or str(os.environ.get("MEMORAX_API_TOKEN") or "").strip()
                          or secrets.token_urlsafe(24))
        handler = type("BoundApiHandler", (ApiHandler,), {
            "service": service,
            "api_token": self.api_token,
            # 启动时若是离线服务，切换 live → offline 要回到这一份（保留启动参数与进度）
            "offline_service": service if not getattr(service, "live", False) else None,
        })
        super().__init__(addr, handler)


def make_server(host="127.0.0.1", port=8765, service=None, api_token=None, **service_kwargs):
    service = service or build_service(**service_kwargs)
    return PresenterServer((host, port), service, api_token=api_token)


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
    print("  鉴权: /api/* 需页面令牌（启动时随机生成并注入同源 HTML，直接开页面即可；/api/health 公开）")
    print("=" * 64)
    # 真实模式首次 /api/state 要 3–4 秒（3 次私有检索 + 2 次交接包检索 + 1 次核心检索都是远端请求，
    # 之后全部命中缓存，毫秒级）。这里在后台线程里先热一次：静态页面（HTML/CSS/JS）照常秒开，
    # /api/state 第一次请求会等热缓存线程把锁放掉再命中，用户不用盯着空白页等 4 秒。
    if service.live:
        threading.Thread(target=_warm_state, args=(service,), name="state-warm", daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
