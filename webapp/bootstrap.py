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


def has_real_key():
    if os.environ.get("MEMORAX_API_KEY"):
        return True
    return (ROOT / ".env").is_file()


def build_service(live=None, *, contract_path=None, ledger_path=None, snapshot_path=None,
                  log_path=None, app_id=None, reset_all=False):
    """装配 PresenterService。

    live=None：自动判断（有 .env / Key 且有预置历史才走真实模式，否则离线演示模式）。
    离线模式首次启动会灌一次 16 + 2 + 4 条预置历史，之后复用临时账本（可续跑、幂等）。
    reset_all=True：离线模式下先删掉临时账本/快照/日志再重新灌（彻底回到第 0 步）。
    """
    if live is None:
        live = has_real_key()
    if live:
        store = MemoryStore(ledger_path=ledger_path or str(ROOT / "conflict_ledger.json"),
                            app_id=app_id or None)
        return PresenterService(store, live=True, contract_path=contract_path or DEFAULT_CONTRACT,
                                state_path=snapshot_path or str(ROOT / "conflict_ledger.web.live.json"),
                                log_path=log_path or str(STEP_LOG))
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
    return PresenterService(store, live=False, contract_path=contract_path or DEFAULT_CONTRACT,
                            state_path=snap, log_path=log)
