"""桌面一键打开演示：没有服务就起一个（离线模式），等健康检查通过，再打开默认浏览器。

给「双击桌面快捷方式」用：Windows 下由 pythonw.exe 启动，不会弹黑框。
也可以命令行跑：python scripts/open_demo.py --port 8765

行为：
  1. 先探 http://127.0.0.1:<port>/api/health：
     - 已经是本项目的服务（offline / live）→ 直接打开浏览器，不重复起；
     - 端口没人听 → 起 webapp/server.py --offline（首次会自动灌预置历史 16+2+4 条）；
     - 端口被别的程序占着 → 顺延到下一个端口（最多试 20 个）。
  2. 刚起的服务如果停在上次的第 N 步（快照里有），先 POST /api/demo/reset 回到第 0 步，
     这样点开看到的是入场幕 + 第 0 步；复用已在跑的服务则不动现场状态。
  3. 打开浏览器；服务日志写在仓库根 .webapp-server.log（已 gitignore）。
  4. 起不来就弹窗说明原因（pythonw 没有控制台，只能弹窗），并把最后几行日志带出来。

为什么不用 `python` 而是 `pythonw`：本机 PATH 里的 python 是 WindowsApps 的商店占位符，
所以快捷方式写的是真实解释器绝对路径；找不到 pythonw 时退回 python。
"""

import argparse
import json
import os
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


def pick_port(preferred):
    """返回 (端口, 是否已在跑)。已在跑：优先复用；没在跑：找第一个空端口。"""
    for p in range(preferred, preferred + 20):
        if health(p) is not None:
            return p, True
        if not port_busy(p):
            return p, False
    raise RuntimeError("从 %d 起连续 20 个端口都被占用，找不到可用端口" % preferred)


def start_server(port):
    """用 pythonw（无控制台）起离线服务，脱离本进程；日志追加到 .webapp-server.log。"""
    py = Path(sys.executable)
    pw = py.with_name("pythonw.exe")
    exe = str(pw if pw.is_file() else py)
    logf = open(LOG, "ab", buffering=0)
    logf.write(("\n=== %s 启动 http://127.0.0.1:%d/ ===\n"
                % (time.strftime("%Y-%m-%d %H:%M:%S"), port)).encode("utf-8"))
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP
        if exe.lower().endswith("python.exe"):
            # 用控制台版 python 时别弹黑框；pythonw 本身是 GUI 子系统，不需要这个 flag
            flags |= subprocess.CREATE_NO_WINDOW
    return subprocess.Popen(
        [exe, str(SERVER), "--offline", "--port", str(port)],
        cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=logf, stderr=logf,
        creationflags=flags, close_fds=True,
    )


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


def post_json(url, payload, timeout=15.0):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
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
    ap = argparse.ArgumentParser(description="一键打开 MemoraX 记忆黑洞演示（离线模式）")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--no-reset", action="store_true", help="刚起的服务也保留上次进度，不回第 0 步")
    ap.add_argument("--no-open", action="store_true", help="只起服务，不开浏览器（自检用）")
    args = ap.parse_args(argv)

    try:
        port, running = pick_port(args.port)
        if running:
            print("已有演示服务在 http://127.0.0.1:%d/ ，直接打开" % port)
        else:
            proc = start_server(port)
            if not wait_health(port, proc):
                raise RuntimeError(
                    "服务没能在 30 秒内起来（端口 %d）。日志末尾：\n%s" % (port, _tail(LOG))
                )
            print("已启动离线演示服务 http://127.0.0.1:%d/（日志：%s）" % (port, LOG.name))
            # 刚起的服务：如果是上次停在半路的快照，回到第 0 步，点开就是入场幕
            if not args.no_reset:
                try:
                    st = json.load(urllib.request.urlopen(
                        "http://127.0.0.1:%d/api/state" % port, timeout=5))
                    if (st.get("step") or 0) > 0:
                        post_json("http://127.0.0.1:%d/api/demo/reset" % port, {})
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
