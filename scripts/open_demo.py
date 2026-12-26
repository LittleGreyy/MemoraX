"""桌面一键打开演示：没有服务就起一个，等健康检查通过，再打开默认浏览器。

给「双击桌面快捷方式」用：Windows 下由 pythonw.exe 启动，不会弹黑框。
也可以命令行跑：python scripts/open_demo.py --port 8765

口径（主办方《赛道命题手册》：核心链路必须基于 MemoraX 真实记忆能力）：
  - **本机有可用 Key → 默认起真实模式（--live）**，真连 MemoraX；同 Key 已有真实服务则直接复用；
  - 没有 Key / 显式 `--offline` → 起离线模拟（FakeMemorax），只作测试与断网兜底；
  - 真实模式没起来（Key 失效 / 网络问题等）→ 自动退回离线模拟并在日志说明，别让演示打不开。

行为：
  1. 先探 http://127.0.0.1:<port>/api/health：
     - 端口上已经是「想要的那种模式」的服务 → 直接打开浏览器，不重复起；
     - 端口上是「另一种模式」的服务（例如要连真实库但 8765 是离线模拟）→ 不复用也不抢端口，顺延；
     - 端口没人听 → 起对应服务（离线模拟首次会自动灌预置历史 16+2+4 条；真实模式按 Key 分场，新场在页面后台灌）；
     - 端口被别的程序占着 → 顺延到下一个端口（最多试 20 个）。
  2. 刚起的**离线模拟**服务如果停在上次的第 N 步（快照里有），先 POST /api/demo/reset 回到第 0 步，
     这样点开看到的是入场幕 + 第 0 步；复用已在跑的服务、或真实模式，都不动现场状态。
  3. 打开浏览器；服务日志写在仓库根 .webapp-server.log（已 gitignore）。
  4. 起不来就弹窗说明原因（pythonw 没有控制台，只能弹窗），并把最后几行日志带出来。

为什么不用 `python` 而是 `pythonw`：本机 PATH 里的 python 是 WindowsApps 的商店占位符，
所以快捷方式写的是真实解释器绝对路径；找不到 pythonw 时退回 python。
"""

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "webapp" / "server.py"
LOG = ROOT / ".webapp-server.log"
DEFAULT_PORT = 8765


# ---------- 小工具 ----------
def _notify(msg):
    """pythonw 下没有控制台：能打印就打印，同时弹窗，别让失败变成「点了没反应」。"""
    try:
        print(msg)
    except Exception:  # noqa: BLE001
        pass
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, str(msg), "MemoraX 演示启动失败", 0x10)
        except Exception:  # noqa: BLE001
            pass


def _tail(path, n=8):
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-n:])


def health(port, timeout=1.0):
    """返回 'offline' / 'live'；没人听或不是本项目就返回 None。"""
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port, timeout=timeout) as r:
            data = json.load(r)
    except Exception:  # noqa: BLE001
        return None
    if isinstance(data, dict) and data.get("ok"):
        return data.get("mode") or "unknown"
    return None


def port_busy(port):
    s = socket.socket()
    s.settimeout(0.3)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def has_real_key():
    """本机是否有可用的 MEMORAX_API_KEY（环境变量或仓库根 .env；不联网校验）。"""
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from webapp import bootstrap  # 延迟导入：没有 Key 时不必加载协议层
        return bool(bootstrap.has_real_key())
    except Exception:  # noqa: BLE001 — 检测失败按「没有 Key」处理，退回离线模拟
        return False


def prefer_live(force_offline=False, key_available=None):
    """是否走真实模式：--offline 强制离线；否则本机有 Key 就走真实模式（手册要求核心链路基于 MemoraX）。"""
    if force_offline:
        return False
    if key_available is None:
        key_available = has_real_key()
    return bool(key_available)


def pick_port(preferred, want="offline"):
    """返回 (端口, 是否已在跑)。已在跑：复用同模式服务；没在跑：找第一个空端口。

    want：想要的服务模式（"live" 真实模式 / "offline" 离线模拟）。
    端口上已经是同模式服务 → 复用；是另一种模式（例如要连真实库但 8765 是离线模拟）→
    不复用也不抢它的端口，顺延到下一个空端口。
    """
    for p in range(preferred, preferred + 20):
        mode = health(p)
        if mode == want:
            return p, True
        if mode is not None:
            continue
        if not port_busy(p):
            return p, False
    raise RuntimeError("从 %d 起连续 20 个端口都被占用，找不到可用端口" % preferred)


def start_server(port, live=False, token=None):
    """用 pythonw（无控制台）起服务（默认离线模拟；live=True 起真实模式），日志追加到 .webapp-server.log。

    token：本次启动的页面令牌（经环境变量 MEMORAX_API_TOKEN 只在父子进程间传递，不写日志）。
    子服务用它校验 /api/*；本脚本在起完服务后做一次状态读取 / 离线重置时也用同一个令牌。
    """
    py = Path(sys.executable)
    pw = py.with_name("pythonw.exe")
    exe = str(pw if pw.is_file() else py)
    logf = open(LOG, "ab", buffering=0)
    logf.write(("\n=== %s 启动 %s http://127.0.0.1:%d/ ===\n"
                % (time.strftime("%Y-%m-%d %H:%M:%S"), "真实模式" if live else "离线模拟", port)).encode("utf-8"))
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP
        if exe.lower().endswith("python.exe"):
            # 用控制台版 python 时别弹黑框；pythonw 本身是 GUI 子系统，不需要这个 flag
            flags |= subprocess.CREATE_NO_WINDOW
    env = None
    if token:
        env = os.environ.copy()
        env["MEMORAX_API_TOKEN"] = str(token)
    try:
        return subprocess.Popen(
            [exe, str(SERVER), "--live" if live else "--offline", "--port", str(port)],
            cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=logf, stderr=logf,
            creationflags=flags, close_fds=True, env=env,
        )
    finally:
        logf.close()  # 子进程已继承句柄，父进程这份可以关掉，别泄露文件描述符


def wait_health(port, proc, timeout=30.0):
    """等服务起来（首次要灌 16+2+4 条预置历史，实测 1~3 秒；给 30 秒余量）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if health(port) is not None:
            return True
        if proc is not None and proc.poll() is not None:
            return False  # 进程已经退了，别干等
        time.sleep(0.25)
    return False


def post_json(url, payload, timeout=15.0, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-MemoraX-Token"] = str(token)
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers=headers, method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def get_json(url, timeout=5.0, token=None):
    headers = {}
    if token:
        headers["X-MemoraX-Token"] = str(token)
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


# 常见浏览器位置（Windows）：默认浏览器关联坏掉时（本机就是），直接调浏览器 exe 兜底
_WIN_BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Mozilla Firefox\firefox.exe",
]


def open_browser(url):
    """打开浏览器：先按系统默认（webbrowser），不生效就找 Edge / Chrome / Firefox 直接拉。

    返回实际用的方式字符串，给日志用。
    """
    env = os.environ.get("MEMORAX_BROWSER", "").strip().strip('"')
    if env and Path(env).is_file():
        subprocess.Popen([env, url], close_fds=True)
        return "MEMORAX_BROWSER=" + env
    if os.name == "nt":
        # 系统默认关联可能是坏的（UserChoice 指向的 ProgId 没有 open 命令）：
        # 这种情况下 webbrowser.open 返回 True 但其实什么都没发生，所以直接优先用找到的浏览器 exe。
        for exe in _WIN_BROWSERS:
            if Path(exe).is_file():
                subprocess.Popen([exe, url], close_fds=True)
                return exe
    try:
        webbrowser.open(url)
        return "webbrowser.open"
    except Exception:  # noqa: BLE001
        return "none"


def main(argv=None):
    ap = argparse.ArgumentParser(description="一键打开 MemoraX 记忆黑洞演示（有 Key 默认真实模式；--offline 强制离线模拟）")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--offline", action="store_true", help="强制离线模拟（FakeMemorax 假服务 + 预置历史，不走真实 MemoraX）")
    ap.add_argument("--no-reset", action="store_true", help="刚起的离线模拟服务也保留上次进度，不回第 0 步")
    ap.add_argument("--no-open", action="store_true", help="只起服务，不开浏览器（自检用）")
    args = ap.parse_args(argv)

    try:
        want_live = prefer_live(force_offline=args.offline)
        port, running = pick_port(args.port, "live" if want_live else "offline")
        if running:
            print("已有%s服务在 http://127.0.0.1:%d/ ，直接打开" % ("真实模式" if want_live else "离线模拟", port))
        else:
            token = secrets.token_urlsafe(24)
            proc = start_server(port, live=want_live, token=token)
            if not wait_health(port, proc):
                if not want_live:
                    raise RuntimeError(
                        "离线模拟服务没能在 30 秒内起来（端口 %d）。日志末尾：\n%s" % (port, _tail(LOG))
                    )
                # 真实模式没起来（Key 失效 / 网络 / 启动异常）→ 自动退回离线模拟，别让演示打不开
                print("真实模式没起来，自动退回离线模拟。日志末尾：\n%s" % _tail(LOG))
                want_live = False
                port, running = pick_port(port, "offline")
                if not running:
                    token = secrets.token_urlsafe(24)
                    proc = start_server(port, live=False, token=token)
                    if not wait_health(port, proc):
                        raise RuntimeError(
                            "离线模拟服务也没能在 30 秒内起来（端口 %d）。日志末尾：\n%s" % (port, _tail(LOG))
                        )
            print("已启动%s服务 http://127.0.0.1:%d/（日志：%s）" % (
                "真实模式（MemoraX 真写 / 真检索）" if want_live else "离线模拟（FakeMemorax，非真实 MemoraX）",
                port, LOG.name))
            # 刚起的离线模拟服务：如果是上次停在半路的快照，回到第 0 步，点开就是入场幕；
            # 真实模式不能 reset（MemoraX 没有删除接口），保留进度 / 按 Key 分场。
            if not want_live and not args.no_reset:
                try:
                    st = get_json("http://127.0.0.1:%d/api/state" % port, token=token)
                    if (st.get("step") or 0) > 0:
                        post_json("http://127.0.0.1:%d/api/demo/reset" % port, {}, token=token)
                        print("已回到第 0 步（上次停在 step %s）" % st.get("step"))
                except Exception as exc:  # noqa: BLE001
                    print("重置跳过：%s" % exc)

        url = "http://127.0.0.1:%d/" % port
        if not args.no_open:
            how = open_browser(url)
            print("已打开 %s（方式：%s）" % (url, how))
        return 0
    except Exception as exc:  # noqa: BLE001
        _notify("MemoraX 演示没打开：%s" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
