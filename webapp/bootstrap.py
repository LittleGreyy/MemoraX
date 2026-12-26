"""离线演示服务装配：没有 .env 时用 1 号的 FakeMemorax 假服务 + 独立账本，
并按 scripts/seed_history.py 的预置历史灌入 16 条核心 + 2 份交接 + 4 条私有。

真实模式（--live）：用真实 MemoraxClient + 仓库根目录冲突账本（1 号已灌过种子），
不会自动灌任何东西；reset 被拒绝。
"""

import contextlib
import hashlib
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import memory_store as _memstore  # noqa: E402
from src.fake_memorax import FakeMemorax  # noqa: E402
from src.memory_store import MemoryStore  # noqa: E402
from src.memorax_client import MemoraxClient  # noqa: E402
from scripts import seed_history  # noqa: E402
from webapp.acl import AclStore  # noqa: E402
from webapp.service import (  # noqa: E402
    DEFAULT_CONTRACT, DEFAULT_LEDGER_OFFLINE, DEFAULT_SNAPSHOT, STEP_LOG, PresenterService,
)


PLACEHOLDER_KEYS = {"your_api_key_here", "your-api-key", "changeme", "placeholder", "none", "null"}

# 页面里输入的 Key：只放进程内存（不落盘、不写日志、不回显）。勾了「记住到本机 .env」才会写文件。
_KEY_LOCK = threading.Lock()
_RUNTIME_KEY = None        # 清洗后的 Key 字符串或 None
_RUNTIME_PERSISTED = False  # 是否同时写进了本机 .env


def _valid_key(value):
    """Key 是否像真的：非空、不是 .env.example 里的占位符。"""
    v = str(value or "").strip().strip('"').strip("'")
    if not v:
        return False
    if v.lower() in PLACEHOLDER_KEYS:
        return False
    return True


def clean_key(value):
    """清洗页面输入 / API 传来的 Key；明显不是 Key（空、占位符、含空白/控制字符、超长）返回空串。"""
    v = str(value or "").strip().strip('"').strip("'").strip()
    if len(v) > 512:
        return ""
    # Key 不可能含空白或换行/控制字符：放行会被 remember_key 写进 .env 时注入额外配置行
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in v):
        return ""
    return v if _valid_key(v) else ""


def set_runtime_key(value, persisted=False):
    """把页面输入并通过校验的 Key 放进进程内存。返回清洗后的 Key（不可用返回空串）。"""
    global _RUNTIME_KEY, _RUNTIME_PERSISTED
    v = clean_key(value)
    with _KEY_LOCK:
        _RUNTIME_KEY = v or None
        _RUNTIME_PERSISTED = bool(persisted) if v else False
    return v


def runtime_key():
    with _KEY_LOCK:
        return _RUNTIME_KEY


def clear_runtime_key():
    """测试 / 清空用：忘掉页面输入的 Key（不会动 .env）。"""
    global _RUNTIME_KEY, _RUNTIME_PERSISTED
    with _KEY_LOCK:
        _RUNTIME_KEY = None
        _RUNTIME_PERSISTED = False


def remember_key(value):
    """把 Key 写进本机 .env（只改 MEMORAX_API_KEY 这一行，保留其它配置；.env 已在 .gitignore）。"""
    v = clean_key(value)
    if not v:
        raise ValueError("Key 为空或格式不对")
    env_file = ROOT / ".env"
    lines = []
    if env_file.is_file():
        lines = env_file.read_text(encoding="utf-8-sig").splitlines()
    out, replaced = [], False
    for raw in lines:
        stripped = raw.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped \
                and stripped.split("=", 1)[0].strip() == "MEMORAX_API_KEY":
            if not replaced:
                out.append("MEMORAX_API_KEY=" + v)
                replaced = True
            continue
        out.append(raw)
    if not replaced:
        out.append("MEMORAX_API_KEY=" + v)
    # 原子写：先写同目录临时文件再替换，写到一半崩溃不会把原有 .env 截断
    payload = "\n".join(out).rstrip("\n") + "\n"
    tmp = env_file.with_name(f"{env_file.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(payload, encoding="utf-8")
        for i in range(8):
            try:
                os.replace(tmp, env_file)
                return env_file
            except OSError:  # noqa: PERF203  Windows 上目标偶发被占用时短暂重试
                time.sleep(0.02 * (i + 1))
        env_file.write_text(payload, encoding="utf-8")
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return env_file


def _dotenv_key(path=None):
    """只读 .env 里的 MEMORAX_API_KEY（不 import 客户端、不写 os.environ）。"""
    env_file = Path(path) if path else (ROOT / ".env")
    if not env_file.is_file():
        return None
    try:
        text = env_file.read_text(encoding="utf-8-sig")
    except OSError:
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == "MEMORAX_API_KEY":
            return value.strip().strip('"').strip("'")
    return None


def _file_key_status():
    env_key = os.environ.get("MEMORAX_API_KEY")
    if _valid_key(env_key):
        return True, "本机已有 Key（环境变量或本机 .env 里的 MEMORAX_API_KEY）"
    env_file = ROOT / ".env"
    if env_file.is_file():
        file_key = _dotenv_key(env_file)
        if _valid_key(file_key):
            return True, ".env 里的 MEMORAX_API_KEY 已填写"
        if file_key is None:
            return False, ".env 存在但没有 MEMORAX_API_KEY 这一项"
        return False, ".env 里的 MEMORAX_API_KEY 还是空值或占位符（your_api_key_here）"
    if env_key is not None:
        return False, "环境变量 MEMORAX_API_KEY 是空值或占位符"
    return False, "没有 .env / MEMORAX_API_KEY"


def key_info():
    """返回 (是否可用, 说明, 来源)。来源：input=本次页面输入 / saved=页面输入并存进本机 .env /
    file=环境变量或 .env / None=还没有。说明给人看，绝不回显 Key 本身。"""
    rk = runtime_key()
    if _valid_key(rk):
        with _KEY_LOCK:
            persisted = _RUNTIME_PERSISTED
        if persisted:
            return True, "页面输入的 Key 已存进本机 .env（不会提交到仓库）", "saved"
        return True, "页面输入的 Key（只在本次服务运行期间有效，重启后要重填）", "input"
    ok, note = _file_key_status()
    return ok, note, ("file" if ok else None)


def key_status():
    """返回 (是否可用真实 Key, 说明)。说明给启动日志 / 页面提示用，绝不回显 Key 本身。"""
    ok, note, _src = key_info()
    if runtime_key() is None:
        # 保持以前的口径：没有可用 Key 时提示「走离线演示模式」
        if not ok:
            return False, note + "，走离线演示模式"
    return ok, note


def has_real_key():
    return key_status()[0]


def current_key():
    """当前生效的 Key：页面输入的 → 环境变量 → .env。没有返回空串。"""
    return clean_key(runtime_key()) or clean_key(os.environ.get("MEMORAX_API_KEY")) \
        or clean_key(_dotenv_key())


# ---------- 真实模式的「一场」：每个 Key 各自一场、各自一个干净命名空间 ----------
# 为什么需要：MemoraX 没有删除接口，写进真库的记忆删不掉；而且服务端按 user_id 做语义去重，
# 与 app_id 无关（见 docs/06-真实服务踩坑记录.md 第 1 条）：老的 t7-mem-v8-* 命名空间里已经
# 有过全部预置历史，往同一个 user_id 再写同样的内容会被合并/丢弃。所以「换 Key 重新开始」
# 不靠删数据，靠「新开一场」：每个 Key 的每一场都有
#   - 自己的 user_id 命名空间（t7-mem-<指纹前8位>-r<场次>-core / -private-<agent>）：
#     1 号协议层 SHARED_USER / PRIVATE_PREFIX 指向它，远端天然是一张白纸
#   - 自己的 app_id（t7-agent-memory-<指纹前8位>-r<场次>）：检索再按 app 过滤一层
#   - 独立的本地账本 / 现场快照 / 事件日志（runs/live/<Key指纹>/r<N>/ 下）
#   - 一份预置历史（16 条事实 + 2 份交接 + 4 条私有草稿）：新场是空库，先在后台写进去
# 旧场原样留在远端和磁盘上；同一个 Key 切回来还是它自己那一场（进度不丢）。
#
# 不改 src/（1 号的地盘）：1 号的 SHARED_USER / PRIVATE_PREFIX 是模块级常量，这里在每次
# 调 1 号接口前把这两个常量切到当前这一场（_RunStore 代理 + 进程级 _NS_LOCK 串行），
# 调完由下一次调用再切到它自己那场 —— 所以并发的灌种子线程和页面请求不会互相串场。
KEY_FP_PREFIX = "memorax-live-key:"
SEED_ITEMS_TOTAL = (len(seed_history.FACTS) + len(seed_history.HANDOFFS)
                    + len(seed_history.PRIVATE_NOTES))
_DEFAULT_SHARED_USER = _memstore.SHARED_USER        # 1 号默认命名空间（t7-mem-v8-core）
_DEFAULT_PRIVATE_PREFIX = _memstore.PRIVATE_PREFIX  # t7-mem-v8-private-


def run_namespace(fp, run_no):
    """这一场的 user_id 命名空间（共享核心 user_id, 私有域前缀）。"""
    tag = f"{str(fp)[:8]}-r{int(run_no)}"
    return f"t7-mem-{tag}-core", f"t7-mem-{tag}-private-"


_NS_LOCK = threading.RLock()
_NS_TAG = {"tag": None}   # 1 号模块常量当前指向哪一场（None = 1 号默认的 t7-mem-v8-*）


def _set_namespace_locked(fp, run_no):
    """（必须持有 _NS_LOCK）把 1 号协议层的共享 / 私有 user_id 命名空间切到这一场。"""
    if fp is None:
        if _NS_TAG["tag"] is not None:
            _memstore.SHARED_USER = _DEFAULT_SHARED_USER
            _memstore.PRIVATE_PREFIX = _DEFAULT_PRIVATE_PREFIX
            _NS_TAG["tag"] = None
        return
    tag = f"{str(fp)[:8]}-r{int(run_no)}"
    if _NS_TAG["tag"] == tag:
        return
    shared, private = run_namespace(fp, run_no)
    _memstore.SHARED_USER = shared
    _memstore.PRIVATE_PREFIX = private
    _NS_TAG["tag"] = tag


@contextlib.contextmanager
def _ns_guard(fp, run_no):
    with _NS_LOCK:
        _set_namespace_locked(fp, run_no)
        yield


def key_fingerprint(key):
    """Key 的短指纹（10 位十六进制）：只给这一场起目录名 / 命名空间，不可逆、不含 Key 本身。"""
    v = str(key or "").strip()
    return hashlib.sha256((KEY_FP_PREFIX + v).encode("utf-8")).hexdigest()[:10]


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def live_runs_root():
    return Path(ROOT) / "runs" / "live"


def live_key_dir(fp):
    return live_runs_root() / fp


def live_run_dir(fp, run_no):
    return live_key_dir(fp) / f"r{int(run_no)}"


def live_run_paths(fp, run_no):
    d = live_run_dir(fp, run_no)
    return {"dir": str(d), "ledger": str(d / "ledger.json"), "snapshot": str(d / "snapshot.json"),
            "log": str(d / "log.json"), "meta": str(d / "meta.json")}


def live_run_app_id(fp, run_no):
    """这一场的 app_id：带 Key 指纹与场次，和老的默认 app_id t7-agent-memory 互不干扰。"""
    return f"t7-agent-memory-{str(fp)[:8]}-r{int(run_no)}"


def read_run_meta(path):
    """读这一场的 meta.json（不存在或坏了返回 {}）。"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_run_meta(path, meta):
    """原子写 meta.json（后台灌种子线程和 HTTP 线程都可能读写它）。

    Windows 上页面每 2.5 秒来读一次 meta（进度条），`os.replace` 偶尔会撞上「目标正被打开」
    报 WinError 5 —— 灌种线程不能因此挂掉：短重试几次；还不行就原地写（读方解析失败会当
    暂时读不到，下一轮就好，不会把 Already-seeded 的场次搞坏）。
    """
    parent = os.path.dirname(str(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    payload = json.dumps(meta, ensure_ascii=False, indent=2)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(payload)
    for i in range(12):
        try:
            os.replace(tmp, path)
            return
        except OSError:  # noqa: PERF203  被并发读挡住时短暂重试
            time.sleep(0.02 * (i + 1))
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(payload)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def live_current_run_no(fp):
    """这个 Key 当前是哪一场（还没跑过返回 None）。"""
    data = read_run_meta(str(live_key_dir(fp) / "current.json"))
    try:
        n = int(data.get("run") or 0)
    except (TypeError, ValueError):
        n = 0
    return n or None


def _next_run_no(fp):
    top = 0
    base = live_key_dir(fp)
    if base.is_dir():
        for name in os.listdir(base):
            if name.startswith("r") and name[1:].isdigit():
                top = max(top, int(name[1:]))
    return max(top, live_current_run_no(fp) or 0) + 1


def create_live_run(fp):
    """给这个 Key 新开一场：新命名空间 + 空本地账本 + 待灌预置历史，并把它设为该 Key 的当前场。"""
    n = _next_run_no(fp)
    paths = live_run_paths(fp, n)
    os.makedirs(paths["dir"], exist_ok=True)
    shared_user, private_prefix = run_namespace(fp, n)
    meta = {
        "fp": fp, "run": n, "app_id": live_run_app_id(fp, n),
        "shared_user": shared_user, "private_prefix": private_prefix,
        "created_at": _now_iso(),
        "seed": {"status": "pending", "written": 0, "total": SEED_ITEMS_TOTAL,
                 "error": None, "unverified": 0, "updated_at": _now_iso()},
    }
    write_run_meta(paths["meta"], meta)
    write_run_meta(str(live_key_dir(fp) / "current.json"), {"run": n, "at": _now_iso()})
    return paths


# 同一场的共享运行时：一个内存 store（http 线程和灌种子线程共用，账本不会两边各存一份）
_RUNS_LOCK = threading.Lock()
_RUN_STATE = {}
_SEED_THREADS = set()


def _run_state(run_dir):
    with _RUNS_LOCK:
        st = _RUN_STATE.get(run_dir)
        if st is None:
            st = {"lock": threading.RLock(), "store": None}
            _RUN_STATE[run_dir] = st
        return st


class _RunStore:
    """真实分场的 store 代理：每次调 1 号接口前把模块级命名空间切到这一场（持 _NS_LOCK），
    非可调用属性（ledger / ledger_path / app_id / client）原样透传。"""

    def __init__(self, store, fp, run_no):
        self._store = store
        self._fp = fp
        self._run_no = run_no

    def ns_guard(self):
        """整段代码保持这一场的命名空间（沙盘 / 连续多次调用需要同一命名空间时用）。"""
        return _ns_guard(self._fp, self._run_no)

    def __getattr__(self, name):
        attr = getattr(self._store, name)
        if not callable(attr):
            return attr
        fp, run_no = self._fp, self._run_no

        def call(*args, **kwargs):
            with _ns_guard(fp, run_no):
                return attr(*args, **kwargs)
        return call


def _seeded_count(store):
    try:
        return len((store.ledger.get("seeded") or {}).get(seed_history.SEED_NAME, []))
    except Exception:  # noqa: BLE001
        return 0


def _seed_live_store(store, meta_path):
    """把预置历史写进这一场的库（同步，可续跑），每写完一条就更新 meta.json 的进度。

    store 是 _RunStore 代理：每条写入都会在它自己的命名空间下执行，和别的场互不干扰。
    """
    meta = read_run_meta(meta_path)
    meta["seed"] = {"status": "seeding", "written": min(_seeded_count(store), SEED_ITEMS_TOTAL),
                    "total": SEED_ITEMS_TOTAL, "error": None, "unverified": 0,
                    "updated_at": _now_iso()}
    write_run_meta(meta_path, meta)

    def tick(_msg):
        cur = read_run_meta(meta_path) or meta
        cur["seed"] = {"status": "seeding", "written": min(_seeded_count(store), SEED_ITEMS_TOTAL),
                       "total": SEED_ITEMS_TOTAL, "error": None, "unverified": 0,
                       "updated_at": _now_iso()}
        write_run_meta(meta_path, cur)

    stats = seed_history.seed(store, seed_history.SEED_NAME,
                              now=datetime.now(timezone.utc) - timedelta(days=1), log=tick)
    cur = read_run_meta(meta_path) or meta
    cur["seed"] = {"status": "done", "written": min(_seeded_count(store), SEED_ITEMS_TOTAL),
                   "total": SEED_ITEMS_TOTAL, "error": None,
                   "unverified": len(stats.get("unverified") or []), "updated_at": _now_iso()}
    write_run_meta(meta_path, cur)
    return stats


def ensure_live_seed(svc):
    """这一场的预置历史还没写完就在后台线程里写（幂等、断了能续）；写完把 meta 标成 done。

    返回 True 表示「已就绪或已经开始灌」；没有 run_meta_path（显式账本路径的旧模式）返回 False。
    """
    meta_path = getattr(svc, "run_meta_path", None)
    if not meta_path:
        return False
    store = svc.store
    meta = read_run_meta(meta_path)
    if _seeded_count(store) >= SEED_ITEMS_TOTAL:
        if (meta.get("seed") or {}).get("status") != "done":
            meta["seed"] = {"status": "done", "written": SEED_ITEMS_TOTAL, "total": SEED_ITEMS_TOTAL,
                            "error": None, "unverified": 0, "updated_at": _now_iso()}
            write_run_meta(meta_path, meta)
        return True
    run_dir = os.path.dirname(meta_path)
    with _RUNS_LOCK:
        if run_dir in _SEED_THREADS:
            return True
        _SEED_THREADS.add(run_dir)

    def work():
        try:
            stats = _seed_live_store(store, meta_path)
            print(f"  预置历史已写入第 {meta.get('run')} 场（命名空间 {meta.get('shared_user')} / "
                  f"{meta.get('app_id')}）：{_seeded_count(store)}/{SEED_ITEMS_TOTAL} 条，"
                  f"未确认 {len(stats.get('unverified') or [])} 条", flush=True)
        except Exception as exc:  # noqa: BLE001  后台失败只记进度，下一次进入这一场会自动续灌
            cur = read_run_meta(meta_path)
            cur["seed"] = {"status": "failed", "written": min(_seeded_count(store), SEED_ITEMS_TOTAL),
                           "total": SEED_ITEMS_TOTAL, "error": str(exc)[:200], "unverified": 0,
                           "updated_at": _now_iso()}
            write_run_meta(meta_path, cur)
            print(f"  预置历史写入失败（{meta.get('app_id')}）：{exc}", flush=True)
        finally:
            with _RUNS_LOCK:
                _SEED_THREADS.discard(run_dir)

    threading.Thread(target=work, name="seed-live", daemon=True).start()
    return True


def fake_mem_path(ledger_path):
    """离线假服务 FakeMemorax 的记忆落盘文件（和离线账本放同一目录）。

    FakeMemorax 本来是纯内存的：服务一重启（或页面里切回离线）它就是一个空库，
    交接包 / 私有草稿 / 检索验证都会变成 0。这个文件让离线记忆跨重启保留。
    """
    base, ext = os.path.splitext(str(ledger_path))
    return base + ".fake-memorax" + (ext or ".json")


class OfflineFakeMemorax(FakeMemorax):
    """离线假服务 + 记忆落盘：把写进去的记忆存到 path，服务重启 / 切回离线后还能读回来。

    FakeMemorax 本身是纯内存的（重启或切模式后就是空库，交接包 / 私有草稿 / 检索验证全变 0）。
    这里只继承加一层可选落盘，不改 1 号假服务的任何行为；不传 path 时和 FakeMemorax 一样。
    """

    def __init__(self, path=None):
        super().__init__()
        self.path = str(path) if path else None
        self._persist_lock = threading.RLock()
        if self.path and os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                data = None
            if isinstance(data, dict) and isinstance(data.get("mems"), list):
                self.mems = data["mems"]
                self.n = max(int(data.get("n") or 0), len(self.mems))

    def add_and_wait(self, *args, **kwargs):
        with self._persist_lock:
            out = super().add_and_wait(*args, **kwargs)
            if self.path:
                tmp = f"{self.path}.{os.getpid()}.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"n": self.n, "mems": self.mems}, f, ensure_ascii=False)
                os.replace(tmp, self.path)
            return out


def _with_fast_wait(client, wait_interval=0.35):
    """把真实客户端的写入任务状态轮询调密（默认 1.5s → 0.35s）。

    只改「多久问一次任务状态」，协议、60s 超时、重试逻辑都还是 1 号 MemoraxClient 原件；
    测试里把 bootstrap.MemoraxClient 换成假客户端（没有 wait 方法）时原样返回、不做改动。
    """
    if client is None:
        return None
    wait0 = getattr(client, "wait", None)
    if not callable(wait0):
        return client

    def _fast_wait(task_id, *, timeout=60, interval=None):
        return wait0(task_id, timeout=timeout,
                     interval=wait_interval if interval is None else interval)

    client.wait = _fast_wait
    return client


class DemoMemoryStore(MemoryStore):
    """真实模式演示用 store：把「写入后确认落库」的等待节奏调紧（不改 1 号 src/memory_store.py）。

    1 号 MemoryStore._add_verified 每写一条固定先等 2.5s 再检索核对，实测真实库一条要 ~8s；
    而 MemoraX 的 add/status 返回 success 时基本已经能检索到，这里改成：成功后 0.5s 探第一次，
    没探到再过 0.9s 探第二次，仍没探到才按 1 号原逻辑重试整次写入（最多 4 次，重试用尽
    照样记进 unverified_writes，不伪装成功）。离线假客户端本来就不做核对，走 1 号原路径。
    """

    FIRST_PROBE_WAIT = 0.5
    SECOND_PROBE_WAIT = 0.9

    def _landed(self, user_id, content, metadata, *, agent_id=None, session_id=None):
        """写入后核对（真实模式）：同一 fact_key 的**旧说法**不能被当成这次写入已落库。

        1 号原版只要命中里出现同 fact_key 就算落库；但冲突场景下库里本来就躺着一条同
        fact_key 的旧说法（如 budget=3000），写新说法（budget=8000）时如果真服务静默丢弃了
        本次写入，探针仍会命中旧记录 → 误判成功、不重试，页面把没写进去的 8000 当成已落库。
        这里改为：
        - write_id 相同 → 本次落库；
        - 命中带着别的 write_id → 是另一次写入（旧版本/重试前的版本），跳过；
        - 同 fact_key 且都带 claim → 说法一致才算本次落库，说法不同不算；
        - 没有可用 metadata 的老记录，才退回正文片段包含判定。
        """
        marker = metadata.get("write_id")
        fact_key = metadata.get("fact_key")
        want_claim = self._norm(metadata.get("claim") or "")
        flat = " ".join(str(content).split())
        probe = self._probe_terms(content, metadata)
        try:
            hits = self._search(user_id, probe, top_k=10,
                                agent_id=agent_id, session_id=session_id)
        except Exception:  # noqa: BLE001  探针失败不该把整次写入搞挂
            return True
        for hit in hits:
            meta = self._metadata(hit)
            hit_marker = meta.get("write_id")
            if marker and hit_marker == marker:
                return True
            if marker and hit_marker and hit_marker != marker:
                continue
            if fact_key and meta.get("fact_key") == fact_key:
                hit_claim = meta.get("claim")
                if hit_claim is not None and want_claim:
                    if self._norm(hit_claim) == want_claim:
                        return True
                    continue
            body = str(hit.get("memory", "")).replace("\n", " ").strip()
            if body and (body[:16] in flat or flat[:16] in body):
                return True
        return False

    def _add_verified(self, user_id, content, *, agent_id, session_id, metadata,
                      timestamp_ms=None, attempts=4, wait_s=None):
        if not self.verify_writes:
            return super()._add_verified(
                user_id, content, agent_id=agent_id, session_id=session_id,
                metadata=metadata, timestamp_ms=timestamp_ms, attempts=attempts)
        task_id = None
        for attempt in range(1, attempts + 1):
            task_id = self._add(user_id, content, agent_id=agent_id, session_id=session_id,
                                metadata=metadata, timestamp_ms=timestamp_ms)
            for gap in (self.FIRST_PROBE_WAIT, self.SECOND_PROBE_WAIT):
                time.sleep(gap)
                if self._landed(user_id, content, metadata,
                                agent_id=agent_id, session_id=session_id):
                    return task_id, True
            if attempt < attempts:
                print(f"  [warn] 第 {attempt} 次写入没被索引到，重试：{str(content)[:24]}…")
        print(f"  [warn] {attempts} 次写入都没被索引到，记为未确认：{str(content)[:24]}…")
        self.unverified_writes.append({
            "content": str(content)[:60], "fact_key": metadata.get("fact_key"),
            "write_id": metadata.get("write_id"),
        })
        return task_id, False


def build_service(live=None, *, contract_path=None, ledger_path=None, snapshot_path=None,
                  log_path=None, app_id=None, reset_all=False, api_key=None, new_run=False):
    """装配 PresenterService。

    live=None：自动判断（有 .env / Key 且有预置历史才走真实模式，否则离线演示模式）。
    离线模式首次启动会灌一次 16 + 2 + 4 条预置历史，之后复用临时账本（可续跑、幂等）。
    reset_all=True：离线模式下先删掉临时账本/快照/日志再重新灌（彻底回到第 0 步）。
    api_key 不传时依次用：页面输入的 Key → 环境变量 → .env。

    真实模式（没显式传 ledger/snapshot/log 路径时）：按 Key 指纹分场 —— 每个 Key 各自一场、
    各自一个 app_id 命名空间（runs/live/<指纹>/r<N>/），新场自动在后台灌入预置历史；
    new_run=True 给这个 Key 新开一场（第 N+1 场），从第 0 步重新开始。
    显式传了路径（测试 / 脚本）则沿用旧的单账本行为，不分场。
    """
    if live is None:
        live = has_real_key()
    ok_key, note = key_status()
    if live:
        key = clean_key(api_key) or runtime_key() or clean_key(os.environ.get("MEMORAX_API_KEY")) \
            or clean_key(_dotenv_key())
        if key and not ok_key:
            note = "调用方传入的 Key（未写进本机配置）"
        client = _with_fast_wait(MemoraxClient(api_key=key)) if key else None
        explicit = any(p is not None for p in (ledger_path, snapshot_path, log_path))
        if explicit or not key:
            store = DemoMemoryStore(client=client, ledger_path=ledger_path or str(ROOT / "conflict_ledger.json"),
                                    app_id=app_id or None)
            # 权限网关：读接口强制 can_read、写接口校验 Agent 白名单（H3，见 webapp/acl.py）
            svc = PresenterService(AclStore(store), live=True, contract_path=contract_path or DEFAULT_CONTRACT,
                                   state_path=snapshot_path or str(ROOT / "conflict_ledger.web.live.json"),
                                   log_path=log_path or str(STEP_LOG))
            svc.mode_note = "真实 MemoraxClient：" + (note if ok_key else "显式 --live，但 " + note)
            return svc
        fp = key_fingerprint(key)
        cur = live_current_run_no(fp)
        paths = create_live_run(fp) if (new_run or not cur) else live_run_paths(fp, cur)
        meta = read_run_meta(paths["meta"])
        run_no = int(meta.get("run") or cur or 1)
        run_app = app_id or meta.get("app_id") or live_run_app_id(fp, run_no)
        st = _run_state(paths["dir"])
        if st["store"] is None:
            raw = DemoMemoryStore(client=client, ledger_path=paths["ledger"], app_id=run_app)
            st["store"] = _RunStore(raw, fp, run_no)
        svc = PresenterService(AclStore(st["store"]), live=True, contract_path=contract_path or DEFAULT_CONTRACT,
                               state_path=paths["snapshot"], log_path=paths["log"], lock=st["lock"])
        svc.run_meta_path = paths["meta"]
        svc.run_no = run_no
        svc.run_app_id = run_app
        svc.run_fp = fp
        shared_user, _priv = run_namespace(fp, run_no)
        svc.mode_note = ("真实 MemoraxClient：" + note + f" · 第 {run_no} 场 · 命名空间 {shared_user}")
        ensure_live_seed(svc)
        return svc
    ledger = str(ledger_path or DEFAULT_LEDGER_OFFLINE)
    snap = str(snapshot_path or DEFAULT_SNAPSHOT)
    log = str(log_path or STEP_LOG)
    fake_path = fake_mem_path(ledger)
    if reset_all:
        for p in (ledger, snap, log, fake_path):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
    total = len(seed_history.FACTS) + len(seed_history.HANDOFFS) + len(seed_history.PRIVATE_NOTES)
    client = OfflineFakeMemorax(path=fake_path)
    seeded_ledger = False
    if os.path.exists(ledger):
        try:
            with open(ledger, encoding="utf-8") as f:
                seeded_ledger = len(((json.load(f) or {}).get("seeded") or {}).get(
                    seed_history.SEED_NAME, [])) >= total
        except (OSError, ValueError, AttributeError):
            seeded_ledger = False
    if seeded_ledger and len(client.mems) < total:
        # 旧版本留下的账本：账本里写着灌过 22 条预置历史，但 FakeMemorax 里没有（那时还没落盘）。
        # 两边对不上，按「重置」处理：清空账本和现场快照，整份重新灌。
        for p in (ledger, snap, fake_path):
            try:
                with open(p, "w", encoding="utf-8") as f:
                    f.write("{}")
            except OSError:
                pass
        client = OfflineFakeMemorax(path=fake_path)
    store = MemoryStore(client=client, ledger_path=ledger, app_id=app_id or "t7-agent-memory")
    store.fake_mem_path = fake_path
    seeded_now = store.ledger.get("seeded", {}).get(seed_history.SEED_NAME, [])
    if len(seeded_now) < total:
        seed_history.seed(store, seed_history.SEED_NAME,
                          now=datetime.now(timezone.utc) - timedelta(days=1), log=lambda *_: None)
    svc = PresenterService(AclStore(store), live=False, contract_path=contract_path or DEFAULT_CONTRACT,
                           state_path=snap, log_path=log)
    # 离线分支必须明说「离线演示模式」：即使 .env 里有真 Key（测试 / 显式 live=False），
    # 这一页跑的也是 FakeMemorax + 预置历史，不能只显示「Key 已填写」让人误以为连了真服务
    svc.mode_note = "离线模拟模式（本地 FakeMemorax 假服务 + 预置历史，不代表 MemoraX 真实返回）：" + note
    return svc

