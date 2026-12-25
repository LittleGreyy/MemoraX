"""离线演示服务装配：没有 .env 时用 1 号的 FakeMemorax 假服务 + 独立账本，
并按 scripts/seed_history.py 的预置历史灌入 16 条核心 + 2 份交接 + 4 条私有。

真实模式（--live）：用真实 MemoraxClient + 仓库根目录冲突账本（1 号已灌过种子），
不会自动灌任何东西；reset 被拒绝。
"""

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.fake_memorax import FakeMemorax  # noqa: E402
from src.memory_store import MemoryStore  # noqa: E402
from scripts import seed_history  # noqa: E402
from webapp.service import (  # noqa: E402
    DEFAULT_CONTRACT, DEFAULT_LEDGER_OFFLINE, DEFAULT_SNAPSHOT, STEP_LOG, PresenterService,
)


PLACEHOLDER_KEYS = {"your_api_key_here", "your-api-key", "changeme", "placeholder", "none", "null"}


def _valid_key(value):
    """Key 是否像真的：非空、不是 .env.example 里的占位符。"""
    v = str(value or "").strip().strip('"').strip("'")
    if not v:
        return False
    if v.lower() in PLACEHOLDER_KEYS:
        return False
    return True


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


def key_status():
    """返回 (是否可用真实 Key, 说明)。说明给启动日志 / 页面提示用，绝不回显 Key 本身。"""
    env_key = os.environ.get("MEMORAX_API_KEY")
    if _valid_key(env_key):
        return True, "环境变量 MEMORAX_API_KEY 已设置"
    env_file = ROOT / ".env"
    if env_file.is_file():
        file_key = _dotenv_key(env_file)
        if _valid_key(file_key):
            return True, ".env 里的 MEMORAX_API_KEY 已填写"
        if file_key is None:
            return False, ".env 存在但没有 MEMORAX_API_KEY 这一项，走离线演示模式"
        return False, ".env 里的 MEMORAX_API_KEY 还是空值或占位符（your_api_key_here），走离线演示模式"
    if env_key is not None:
        return False, "环境变量 MEMORAX_API_KEY 是空值或占位符，走离线演示模式"
    return False, "没有 .env / MEMORAX_API_KEY，走离线演示模式（FakeMemorax 假服务 + 预置历史）"


def has_real_key():
    return key_status()[0]


def build_service(live=None, *, contract_path=None, ledger_path=None, snapshot_path=None,
                  log_path=None, app_id=None, reset_all=False):
    """装配 PresenterService。

    live=None：自动判断（有 .env / Key 且有预置历史才走真实模式，否则离线演示模式）。
    离线模式首次启动会灌一次 16 + 2 + 4 条预置历史，之后复用临时账本（可续跑、幂等）。
    reset_all=True：离线模式下先删掉临时账本/快照/日志再重新灌（彻底回到第 0 步）。
    """
    if live is None:
        live = has_real_key()
    ok_key, note = key_status()
    if live:
        store = MemoryStore(ledger_path=ledger_path or str(ROOT / "conflict_ledger.json"),
                            app_id=app_id or None)
        svc = PresenterService(store, live=True, contract_path=contract_path or DEFAULT_CONTRACT,
                               state_path=snapshot_path or str(ROOT / "conflict_ledger.web.live.json"),
                               log_path=log_path or str(STEP_LOG))
        svc.mode_note = "真实 MemoraxClient：" + (note if ok_key else "显式 --live，但 " + note)
        return svc
    ledger = str(ledger_path or DEFAULT_LEDGER_OFFLINE)
    snap = str(snapshot_path or DEFAULT_SNAPSHOT)
    log = str(log_path or STEP_LOG)
    if reset_all:
        for p in (ledger, snap, log):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
    store = MemoryStore(client=FakeMemorax(), ledger_path=ledger, app_id=app_id or "t7-agent-memory")
    seeded_now = store.ledger.get("seeded", {}).get(seed_history.SEED_NAME, [])
    total = len(seed_history.FACTS) + len(seed_history.HANDOFFS) + len(seed_history.PRIVATE_NOTES)
    if len(seeded_now) < total:
        seed_history.seed(store, seed_history.SEED_NAME,
                          now=datetime.now(timezone.utc) - timedelta(days=1), log=lambda *_: None)
    svc = PresenterService(store, live=False, contract_path=contract_path or DEFAULT_CONTRACT,
                           state_path=snap, log_path=log)
    # 离线分支必须明说「离线演示模式」：即使 .env 里有真 Key（测试 / 显式 live=False），
    # 这一页跑的也是 FakeMemorax + 预置历史，不能只显示「Key 已填写」让人误以为连了真服务
    svc.mode_note = "离线演示模式（FakeMemorax + 预置历史）：" + note
    return svc

