"""3 号 · 呈现层后端：只读地消费 1 号 MemoryStore 的视图，把「谁写 / 谁读 / 谁继承 / 冲突」摆给人看。

边界（分工.md）：
- 不改 1 号的数据结构：本模块不写 conflict_ledger.json 的字段，只调 MemoryStore 的公开接口
  （list_facts / ledger_snapshot / read_handoff / search_private / can_read / recall /
  write_core / write_handoff / write_private / resolve_conflict / forget / search_core）。
- 冲突检测与裁决逻辑归 1 号：这里只调 store.write_core(..., check_conflict=True) 让 1 号
  自动登记冲突，再调 store.resolve_conflict(...) 裁决；本模块只负责「怎么画出来」和现场剧本。
- 演示数据（webapp/demo_contract.json）全部是预置剧本，接口返回里带 declared 声明；现场步骤
  写入 MemoraX 时不带 origin，在 facts 里 preset=False，与预置历史（origin=preset:...）区分。

离线模式（默认）：没有 .env / MEMORAX_API_KEY 时，用 1 号的 FakeMemorax 假服务 + 独立账本
（conflict_ledger.web.json），并模拟 seed_history 的 16 + 2 + 4 条预置历史，页面完整可演示。
真实模式：--live 时用真实 MemoraxClient + 仓库根目录账本，reset 被拒绝（MemoraX 没有删除接口）。
"""

import copy
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.memory_store import MemoryStore
from webapp.acl import AclStore

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONTRACT = Path(__file__).with_name("demo_contract.json")
DEFAULT_LEDGER_OFFLINE = ROOT / "conflict_ledger.web.json"
DEFAULT_SNAPSHOT = ROOT / "conflict_ledger.web.snapshot.json"
STEP_LOG = ROOT / "webapp_demo_log.json"
EVAL_REPORT = ROOT / "web" / "eval_report.json"

SEED_NAME = "demo-history-v1"
PRESET_ORIGIN = "preset:demo-history-v1"

# 「第 1 天 / 空实现测试」视图的可选问题（都用库里真实存在的事实，离线/真实模式都能答）
DAY_ONE_QUESTIONS = (
    {"id": "budget", "agent": "pm", "question": "首期预算上限多少？"},
    {"id": "users", "agent": "researcher", "question": "目标用户是谁？"},
    {"id": "mixed", "agent": "writer", "question": "立项书里预算、目标用户和 MVP 范围怎么写？"},
)
DAY_ONE_MAX_Q = 120      # 现场自定义问题最长 120 字，避免把超长文本塞进检索
DAY_ONE_MAX_CLAIM = 80   # 第一条记忆的说法最长 80 字
DAY_ONE_DEFAULT_CLAIM = "首期预算 3000 元（学生会创业基金上限）"
DAY_ONE_DEFAULT_SOURCE = "第 1 天 · 手动写下的第一条记忆"
_DAY_ONE_AGENTS = ("researcher", "pm", "writer")

# eval_report.json 的 mtime 缓存：只在文件变化时重新读，/api/state 每次调用不重复解析
_EVAL_CACHE = {"mtime": None, "data": None}

# 状态 / 检索结果缓存（真实模式下的卡顿修复，见 PresenterService.state 的说明）：
# - 整页状态缓存：只有写操作会清掉它；读 /api/state 直接命中，毫秒级返回
# - 私有域 / 交接包 / 检索预览的结果缓存：真实模式每次远端检索 ~0.6–0.9s，
#   一次 state 要 6 次；缓存后只有「相关写入发生的那一次」才重新检索
PRIVATE_CACHE_TTL = 300.0   # 私有域本服务只读不写，5 分钟内复用检索结果
HANDOFF_CACHE_TTL = 300.0   # 交接包只在本服务写交接时失效
SEARCH_CACHE_TTL = 300.0    # 检索预览（裁决前后对比）在写操作后失效


def _eval_summary():
    """只读 web/eval_report.json 的 summary（15 题有/无记忆对比）。缺失或损坏返回 None，不抛错。"""
    try:
        st = os.stat(EVAL_REPORT)
    except OSError:
        return None
    if _EVAL_CACHE["mtime"] != st.st_mtime:
        try:
            with open(EVAL_REPORT, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return None
        summary = raw.get("summary") if isinstance(raw, dict) else None
        if not isinstance(summary, dict):
            return None
        _EVAL_CACHE["data"] = summary
        _EVAL_CACHE["mtime"] = st.st_mtime
    return copy.deepcopy(_EVAL_CACHE["data"])

# 页面上的演示路径：交接 → 冲突 → 裁决 → 结果变化
STEPS = (
    {"id": 0, "key": "preset", "title": "预置历史", "sub": "21 天 · 16 条事实"},
    {"id": 1, "key": "handoff", "title": "交接", "sub": "产品 → 写作，压缩摘要"},
    {"id": 2, "key": "conflict", "title": "冲突", "sub": "预算 3000 / 8000 并排"},
    {"id": 3, "key": "resolve", "title": "裁决", "sub": "选边 + 理由，写回记忆"},
    {"id": 4, "key": "outcome", "title": "结果变化", "sub": "检索·结论·引用换口径"},
)

# 呈现层自己的现场状态（不是 1 号账本的字段，单独存一个文件，不改 conflict_ledger.json）
_EMPTY_LIVE = {
    "step": 0,
    "handoffs": [],       # [{id, from, to, at, cites:[fact_key], origin:"live", preset:false}]
    "live_facts": [],     # [{fact_key, agent_id, origin:"live", at}]
    "forgotten": [],      # [{fact_key, reason, at}]
    "conclusions": [],    # 2 号输出契约：{id, agent_id, text, cites, assumes, step, preset}
    "superseded": {},     # old_conclusion_id -> new_conclusion_id
    "resolution": None,   # {fact_key, winner_index, winner_claim, winner_agent_id, winner_source, resolver, reason, at}
}


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


class DemoError(Exception):
    """业务错误，带 HTTP 状态码。"""

    def __init__(self, message, status=400, extra=None):
        super().__init__(message)
        self.status = status
        self.extra = extra or {}


class PresenterService:
    def __init__(self, store, *, contract=None, contract_path=None, state_path=None,
                 live=False, log_path=None, lock=None):
        self.store = store
        self.live = live
        self.state_path = str(state_path) if state_path else None
        self.log_path = str(log_path) if log_path else None
        if contract is not None:
            self.contract = contract
        else:
            with open(contract_path or DEFAULT_CONTRACT, encoding="utf-8") as f:
                self.contract = json.load(f)
        # 真实模式分场：bootstrap 会传进来这一场共享的锁（和后台灌预置历史线程共用），
        # 也会在构造后补上 run_meta_path / run_no / run_app_id；离线模式保持默认。
        self._lock = lock or threading.RLock()
        self.run_meta_path = None
        self.run_no = None
        self.run_app_id = None
        self._seed_done = None
        self._live_state = self._load_state()
        # ---- 读缓存（真实模式下 /api/state 每次 4.2s 的修复）----
        # 一次 _build_state 要 3 次 search_private + 2 次 read_handoff + 1 次 search_core，
        # 真实服务每次远端检索 0.6–0.9s，串起来 4 秒多；而页面每次操作后都要拿整页状态。
        # 这里分四层缓存，写操作只清掉受影响的那几层：
        #   _state_cache   整页状态（任何写操作 / reset 清空）
        #   _priv_cache    私有域检索（本服务不写私有域，只在 reset 清空）
        #   _handoff_cache 交接包读取（按接手方缓存，写交接时只清被写的那一方）
        #   _search_cache  检索预览（写核心事实 / 裁决 / 遗忘后清空）
        self._state_cache = None      # 整页状态 dict（命中时返回深拷贝）
        self._state_stamp = None      # 构建缓存时的文件指纹（账本/快照/日志 mtime），变了就重建
        self._priv_cache = {}         # agent_id -> (monotonic_ts, list)
        self._handoff_cache = {}      # to_agent -> (monotonic_ts, list)
        self._search_cache = {}       # (query, top_k) -> (monotonic_ts, dict)
        # 真实模式写入进度（前端在等写入时 0.3s 轮询一次，看到「写到哪一步、写了多久」）
        self._progress = None

    def _invalidate(self, *, state=True, core=False, handoff_to=None, private=False):
        """写操作后清缓存：只清受影响的层，没被写到的检索结果继续复用。"""
        if state:
            self._state_cache = None
        if core:
            self._search_cache.clear()
        if handoff_to:
            self._handoff_cache.pop(handoff_to, None)
        if private:
            self._priv_cache.clear()

    # ---------- 写入进度（真实模式：一条写入要等 MemoraX 索引 + 核对，前端据此显示写到哪了） ----------
    def _progress_set(self, action, label, done, total):
        self._progress = {"active": True, "action": action, "label": label,
                          "done": max(0, int(done)), "total": max(1, int(total)),
                          "started_at": time.time()}

    def _progress_clear(self):
        self._progress = None

    def progress(self):
        """当前写入进度（只读、不拿大厅锁：写入进行中也能秒回）。超过 90 秒没更新视为已失效。"""
        p = self._progress
        if not p:
            return {"active": False}
        elapsed = max(0.0, time.time() - p.get("started_at", time.time()))
        if elapsed > 90:
            return {"active": False}
        out = dict(p)
        out["elapsed"] = round(elapsed, 1)
        return out

    # ---------- 检索结果缓存（真实模式每次远端检索 0.6–0.9s）----------
    def _files_stamp(self):
        """本地状态文件的指纹（mtime_ns + size）。外部脚本改了账本 / 快照 / 日志时，
        缓存能立刻察觉并重建，不会一直给旧状态。三次 stat，开销 ~10µs。"""
        out = []
        paths = [getattr(self.store, "ledger_path", None), self.state_path, self.log_path,
                 str(EVAL_REPORT), getattr(self, "run_meta_path", None)]
        for p in paths:
            try:
                st = os.stat(p)
                out.append((st.st_mtime_ns, st.st_size))
            except (OSError, TypeError):
                out.append(None)
        return tuple(out)

    # ---------- 真实模式分场：预置历史后台写入进度 ----------
    def _seeding_info(self):
        """读这一场的 meta.json（真实分场才有；离线 / 显式账本返回 None）。

        {active, done, failed, written, total, unverified, error, run, app_id}
        """
        path = getattr(self, "run_meta_path", None)
        if not path:
            return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        seed = data.get("seed")
        if not isinstance(seed, dict):
            return None
        try:
            total = int(seed.get("total") or 0)
            written = int(seed.get("written") or 0)
        except (TypeError, ValueError):
            total, written = 0, 0
        status = str(seed.get("status") or "pending")
        return {
            "active": status in ("pending", "seeding"),
            "done": status == "done",
            "failed": status == "failed",
            "written": written,
            "total": total,
            "unverified": int(seed.get("unverified") or 0),
            "error": seed.get("error"),
            "run": data.get("run"),
            "app_id": data.get("app_id"),
        }

    def _refuse_while_seeding(self):
        """预置历史还没写完时不让推进演示步骤（不然第 0 步写交接会基于空库，冲突也检不出来）。"""
        info = self._seeding_info()
        if not info:
            return
        if info["active"]:
            self._err("seeding_in_progress",
                      f"正在为这个 Key 灌入预置历史（{info['written']}/{info['total']}），写完才能开始演示",
                      409, "页面顶部有进度，约 4 分钟；写完会自动提示，不用刷新")
        if info["failed"]:
            self._err("seeding_failed", "预置历史没写完：" + str(info.get("error") or "未知原因"), 502,
                      "切一下模式或点「更多 → 新开一场」会重新灌")

    def _private_hits(self, agent_id, top_k=10):
        """search_private 的带缓存版本。私有域本服务只读不写，命中缓存直接用。

        真实 MemoraX 会把一次写入拆成多条 fact（同 write_id）：实测一条私有草稿会返回
        2 条命中（原文 + 摘要），协议层 search_private 没做 write_id 去重（search_core /
        read_handoff 有），所以这里按 write_id 去重后再交给状态统计，否则页面「私有草稿」
        数量会翻倍（实测 4 条显示成 6 条）。多取一些候选，避免重复命中挤掉后面的草稿。
        """
        now = time.monotonic()
        hit = self._priv_cache.get(agent_id)
        if hit and now - hit[0] < PRIVATE_CACHE_TTL:
            return hit[1]
        raw = self.store.search_private(agent_id, "草稿 备忘 提纲 记录",
                                        top_k=max(top_k * 2, 10))
        seen = set()
        hits = []
        for h in raw:
            meta = self.store._metadata(h)
            key = meta.get("write_id") or h.get("id")
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            hits.append(h)
            if len(hits) >= top_k:
                break
        self._priv_cache[agent_id] = (now, hits)
        return hits

    def _handoff_hits(self, to_agent, top_k=10):
        """read_handoff 的带缓存版本（取该接手方全部版本，调用方再截断）。"""
        now = time.monotonic()
        hit = self._handoff_cache.get(to_agent)
        if hit and now - hit[0] < HANDOFF_CACHE_TTL:
            return hit[1]
        hits = list(self.store.read_handoff(to_agent, top_k=top_k, latest_per_direction=False))
        self._handoff_cache[to_agent] = (now, hits)
        return hits

    def _search_preview_cached(self, query, top_k):
        """search_preview 的带缓存版本：同一 (query, top_k) 在写操作前只查一次远端。"""
        key = (query, top_k)
        now = time.monotonic()
        hit = self._search_cache.get(key)
        if hit and now - hit[0] < SEARCH_CACHE_TTL:
            return copy.deepcopy(hit[1])
        res = self._search_preview_uncached(query, top_k)
        self._search_cache[key] = (now, copy.deepcopy(res))
        return res

    # ---------- 状态存取 ----------
    def _load_state(self):
        if self.state_path and os.path.exists(self.state_path):
            try:
                with open(self.state_path, encoding="utf-8") as f:
                    data = json.load(f)
                state = copy.deepcopy(_EMPTY_LIVE)
                if isinstance(data, dict):
                    state.update(data)
                return state
            except (OSError, ValueError) as exc:
                # 快照坏了（写到一半断电 / 被手改坏）：和账本一样留一份 .corrupt 备份再从头开始，
                # 不能静默当成「还没开始」把现场进度吞掉（否则还可能让步骤重复写库）
                backup = f"{self.state_path}.corrupt-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
                try:
                    os.replace(self.state_path, backup)
                except OSError:
                    backup = "(备份失败)"
                print(f"[警告] 现场快照 {self.state_path} 读取失败（{exc}），已另存为 {backup}，"
                      f"本次从第 0 步开始", file=sys.stderr)
        return copy.deepcopy(_EMPTY_LIVE)

    def _save_state(self):
        if not self.state_path:
            self._state_cache = None
            return
        # 任何落盘都意味着现场状态变了：整页状态缓存先失效（调用方还会按需清检索缓存）
        self._state_cache = None
        # 原子写：先写同目录临时文件再 os.replace，写到一半崩溃不会把现场快照截断
        tmp = f"{self.state_path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._live_state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.state_path)

    def _log_event(self, event, **detail):
        if not self.log_path:
            return
        record = {"at": _now_iso(), "event": event}
        record.update(detail)
        tmp = None
        try:
            events = []
            if os.path.exists(self.log_path):
                with open(self.log_path, encoding="utf-8") as f:
                    loaded = json.load(f)
                events = loaded if isinstance(loaded, list) else []
            events.append(record)
            # 原子写：日志也是操作审计的一部分，不能写到一半把整份日志截断
            tmp = f"{self.log_path}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(events, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.log_path)
        except (OSError, ValueError):
            if tmp:
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except OSError:
                    pass

    # ---------- 对外：只读状态 ----------
    def state(self):
        """整页状态。前端每次操作后拿它重画，避免前后端各算一套。

        命中 _state_cache 时直接返回深拷贝（毫秒级）；只有写操作 / reset 才会清掉缓存。
        返回深拷贝是必须的：HTTP 层会 json.dumps 它，调用方也可能改字段，不能把缓存对象
        本身交出去（否则下一次命中拿到的是被改过的脏状态）。
        """
        with self._lock:
            # 预置历史刚写完：灌种子期间算出来的私有域 / 交接包 / 检索预览缓存都是「空库版」，必须全部作废
            info = self._seeding_info()
            done = bool(info and info.get("done"))
            if done != self._seed_done:
                self._seed_done = done
                if done:
                    self._invalidate(state=True, core=True, private=True)
                    self._handoff_cache.clear()
            if self._state_cache is not None and self._state_stamp == self._files_stamp():
                return copy.deepcopy(self._state_cache)
            built = self._build_state()
            self._state_cache = copy.deepcopy(built)
            self._state_stamp = self._files_stamp()
            return built

    def _build_state(self):
        store = self.store
        snap = store.ledger_snapshot()
        facts = copy.deepcopy(store.list_facts())
        # 1 号 preset 的语义是「fact_key 的源头是否预置」：预置 key 被现场改写后仍为 True。
        # 呈现层需要区分「这条事实的当前说法是不是本场现场写的」，所以派生 live 字段：
        # 本场 live_facts 里出现过的 fact_key（冲突 / 裁决 / 结果变化写入）即 live。
        live_keys = set(x.get("fact_key") for x in self._live_state.get("live_facts", []))
        for f in facts:
            f["live"] = f.get("fact_key") in live_keys
        agent_ids = self._all_agent_ids()

        # 私有计数：每个 Agent 只给自己看，这里只给数量不给内容
        private = {}
        for aid in agent_ids:
            hits = self._private_hits(aid)
            own = [h for h in hits if store.can_read(aid, h)]
            private[aid] = {
                "count": len(own),
                "items": [
                    {
                        "id": h.get("id"),
                        "text": h.get("memory", ""),
                        "written_at": (h.get("metadata") or {}).get("written_at")
                        or h.get("created_at", ""),
                        "origin": (h.get("metadata") or {}).get("origin"),
                        "preset": bool((h.get("metadata") or {}).get("origin")),
                        "readable_by": [aid],
                    }
                    for h in own
                ],
            }

        # 交接包：账本视图没有「列表」接口，按接手方逐一读（真实模式下每次读都是一次远端检索，
        # 同一接手方在一次 state 构建里只读一次；跨请求再复用 _handoff_cache）
        handoff_cache = {}

        def read_handoff(to, top_k):
            # 同一次构建里同一接手方只读一次（top_k 只在本地截断，远端查询统一取 10 条够用）
            if to not in handoff_cache:
                handoff_cache[to] = self._handoff_hits(to)
            return handoff_cache[to][:top_k]

        handoffs = []
        live_handoffs = self._live_state.get("handoffs", [])
        for h in live_handoffs:
            # 取全部版本（不按方向只留最新），否则同方向的预置交接包会被现场包盖掉
            hits = read_handoff(h["to"], 5)
            # read_handoff 已按 written_at 倒序；现场交接包是最新写入的，取第一条匹配 from 且非预置的即可
            picked = next((hit for hit in hits
                           if self._handoff_from(hit) == h["from"]
                           and store._metadata(hit).get("origin") != PRESET_ORIGIN), None)
            if picked is None:
                picked = next((hit for hit in hits if self._handoff_from(hit) == h["from"]), None)
            if picked is None and hits:
                picked = hits[0]
            handoffs.append({
                "id": h["id"], "from_agent": h["from"], "to_agent": h["to"],
                "at": h["at"], "cites": list(h.get("cites", [])),
                "origin": "live", "preset": False,
                "memory_id": (picked or {}).get("id"),
                "packet": self._handoff_packet_of(picked) if picked else None,
                "readable_by": [h["to"]],
                "text": (picked or {}).get("memory", ""),
            })
        # 预置交接包（seed_history 的 2 份）
        for item in self._preset_handoff_index():
            hits = read_handoff(item["to_agent"], 10)
            # 预置包只认 metadata.origin == PRESET_ORIGIN；同方向的现场交接包 from_agent 相同，
            # 不能按 from_agent 认（否则会把现场包误当预置包，预置原文丢失）
            picked = next((hit for hit in hits
                           if store._metadata(hit).get("origin") == PRESET_ORIGIN), None)
            if picked is None:
                # 兼容 origin 丢失的旧数据：退回正文首行同时包含 from / to 的交接包
                # （只看首行「【交接】from → to」，避免正文里恰好出现两个名字的现场包被误认）
                def _first_line(hit):
                    return str(hit.get("memory", "")).splitlines()[0] if hit.get("memory") else ""
                picked = next((hit for hit in hits
                               if item["from_agent"] in _first_line(hit)
                               and item["to_agent"] in _first_line(hit)), None)
            if picked is None:
                continue
            meta = store._metadata(picked)
            handoffs.append({
                "id": item["id"], "from_agent": item["from_agent"], "to_agent": item["to_agent"],
                "at": meta.get("written_at") or picked.get("created_at", ""),
                "cites": item["cites"], "origin": PRESET_ORIGIN, "preset": True,
                "memory_id": picked.get("id"),
                "packet": item["packet"],
                "readable_by": [item["to_agent"]],
                "text": picked.get("memory", ""),
            })

        agent_activity = self._agent_activity(facts, private, handoffs)

        summary = dict(snap.get("summary") or {})
        summary.update({
            "live_facts": sum(1 for f in facts if f.get("live")),
            "preset_facts": sum(1 for f in facts if not f.get("live")),
            "live_handoffs": sum(1 for h in handoffs if not h.get("preset")),
            "preset_handoffs": sum(1 for h in handoffs if h.get("preset")),
            "live_private": sum(1 for a in private.values() for i in a["items"] if not i["preset"]),
            "preset_private": sum(1 for a in private.values() for i in a["items"] if i["preset"]),
            "forgotten_live": len(self._live_state.get("forgotten", [])),
        })

        conclusions = self._conclusions(facts)

        return {
            "mode": "live" if self.live else "offline",
            "mode_note": getattr(self, "mode_note", ""),
            "seeding": self._seeding_info(),
            "app_id": getattr(store, "app_id", None),
            "declared": self.contract.get("declared", ""),
            "agents": self.contract.get("agents", {}),
            "steps": [dict(s) for s in STEPS],
            "step": int(self._live_state.get("step", 0)),
            "finished": bool(self._live_state.get("resolution")),
            "summary": summary,
            "facts": facts,
            "private": private,
            "handoffs": handoffs,
            "conflicts": copy.deepcopy(snap.get("conflicts") or {}),
            "archived": copy.deepcopy(snap.get("archived") or {}),
            "seeded": copy.deepcopy(snap.get("seeded") or {}),
            "conclusions": conclusions,
            "superseded": copy.deepcopy(self._live_state.get("superseded", {})),
            "resolution": copy.deepcopy(self._live_state.get("resolution")),
            "verification": self._verification(),
            "timeline": self._timeline(facts, handoffs, private),
            "conflict_case": copy.deepcopy(self.contract.get("conflict_case") or {}),
            "permissions": {
                "researcher": {"write": ["共享核心（自己的结论）", "私有草稿"], "read": ["共享核心（全部）", "发给自己的交接包"]},
                "pm": {"write": ["共享核心（产品决策 / 裁决记录）", "私有草稿"], "read": ["共享核心（全部）", "发给自己的交接包"]},
                "writer": {"write": ["共享核心（立项书结论）", "私有草稿"], "read": ["共享核心（全部）", "发给自己的交接包"]},
            },
            "agent_activity": agent_activity,
            "live_log": self._read_log(),
            "day_one": {
                "questions": [dict(q) for q in DAY_ONE_QUESTIONS],
                "default_claim": DAY_ONE_DEFAULT_CLAIM,
                "max_question": DAY_ONE_MAX_Q,
                "max_claim": DAY_ONE_MAX_CLAIM,
                "eval": _eval_summary(),
            },
            "generated_at": _now_iso(),
        }

    def _verification(self):
        """检索验证：裁决前先给「当前命中」（两种说法都在）；裁决后给前后对比（只剩裁决记录）。"""
        res = self._live_state.get("resolution")
        if not res:
            # 还没裁决：如果冲突正挂着，就把「现在检索能同时搜到两种说法」摆出来
            entry = self.store.get_conflict(self.contract["conflict_case"]["fact_key"])
            if entry and len(entry.get("claims", [])) >= 2 and not entry.get("resolved"):
                fk = self.contract["conflict_case"]["fact_key"]
                q = self._verify_query(fk)
                hits = [h for h in self.search_preview(q)["hits"] if h.get("fact_key") == fk]
                return {"query": q, "fact_key": fk, "open": True, "before": hits, "after": []}
            return None
        fk = res.get("fact_key")
        q = res.get("verify_query") or self._verify_query(fk)
        after = [h for h in self.search_preview(q)["hits"] if h.get("fact_key") == fk]
        return {"query": q, "fact_key": fk, "before": res.get("preview_before"),
                "after": after, "after_now": after, "resolved": True}

    def _timeline(self, facts, handoffs, private=None):
        """按时间排的演示时间轴：预置历史的 16 条事实 / 2 份交接 / 4 条私有 + 现场事件。

        每条 {at, kind: fact|handoff|private|resolve|outcome, agent_id, label, fact_key?, preset}
        前端「时间轴」视图用它画 21 天回放。只读，不改任何账本。
        private 直接复用 _build_state 已查好的私有视图（真实模式下少 3 次远端检索）。
        """
        items = []
        for f in facts:
            items.append({
                "at": f.get("written_at") or "", "kind": "fact", "agent_id": f.get("agent_id"),
                "fact_key": f.get("fact_key"), "label": f.get("claim") or "",
                "preset": not bool(f.get("live")), "status": f.get("status"),
            })
        for h in handoffs:
            items.append({
                "at": h.get("at") or "", "kind": "handoff", "agent_id": h.get("from_agent"),
                "to_agent": h.get("to_agent"), "label": (h.get("packet") or {}).get("task") or "交接包",
                "preset": bool(h.get("preset")), "id": h.get("id"),
            })
        for aid, info in (private or {}).items():
            for it in info.get("items", []):
                items.append({
                    "at": it.get("written_at") or "", "kind": "private", "agent_id": aid,
                    "label": it.get("text", "")[:28], "preset": bool(it.get("preset")),
                })
        res = self._live_state.get("resolution")
        if res:
            items.append({
                "at": res.get("at") or "", "kind": "resolve", "agent_id": res.get("resolver"),
                "label": "裁决 budget → " + str(res.get("winner_claim")), "preset": False,
                "status": "resolved",
            })
        items.sort(key=lambda x: x.get("at") or "")
        return items

    def _read_log(self):
        if not self.log_path or not os.path.exists(self.log_path):
            return []
        try:
            with open(self.log_path, encoding="utf-8") as f:
                loaded = json.load(f)
            return loaded[-30:] if isinstance(loaded, list) else []
        except (OSError, ValueError):
            return []

    def _all_agent_ids(self):
        ids = list(self.contract.get("agents", {}).keys())
        for aid in getattr(self.store, "AGENTS", ("researcher", "pm", "writer")):
            if aid not in ids:
                ids.append(aid)
        return ids

    def _handoff_from(self, hit):
        meta = self.store._metadata(hit)
        if meta.get("from_agent"):
            return meta["from_agent"]
        text = str(hit.get("memory") or "")
        first = text.splitlines()[0] if text else ""
        if first.startswith("【交接】") and "→" in first:
            return first.replace("【交接】", "").split("→")[0].strip()
        return None

    @staticmethod
    def _preset_handoff_index():
        """预置交接包的清单（与 scripts/seed_history.py 的 HANDOFFS 对应；只读引用，不改 1 号数据）。"""
        return [
            {
                "id": "handoff-researcher-pm", "from_agent": "researcher", "to_agent": "pm",
                "cites": ["users", "pain_point", "budget", "competitor"],
                "packet": {
                    "task": "把调研结论交给产品，确定 MVP 范围、预算与排期",
                    "confirmed_facts": [
                        "目标用户：本校大二、大三学生，年均教材支出约 600 元",
                        "用户痛点：新书贵，二手书交易靠微信群，信息乱、约见面难",
                        "首期预算上限 3000 元（学生会创业基金）",
                    ],
                    "key_decisions": ["先做教材这一刚需品类，不做全品类二手（理由：品类越散越难冷启动）"],
                    "open_questions": ["预算 3000 元够不够同时做开发与推广？", "首版要不要在线支付？"],
                    "next_steps": ["产品在 3 天内给出 MVP 范围", "确认排期与成功指标"],
                    "dont_repeat": "不要重新做用户访谈；不要重复验证「新书贵」这个结论",
                },
            },
            {
                "id": "handoff-pm-writer", "from_agent": "pm", "to_agent": "writer",
                "cites": ["mvp_scope", "out_of_scope", "schedule", "revenue_model", "platform"],
                "packet": {
                    "task": "根据产品决策撰写立项书，每条结论标注来源",
                    "confirmed_facts": [
                        "MVP 只做开学季教材专区：发布、搜索、站内私信、线下自提",
                        "首版不做在线支付、物流配送、多校区",
                        "4 周排期：2 周开发、1 周内测、1 周上线",
                    ],
                    "key_decisions": [
                        "首版不抽成，靠学生会补贴（理由：用户规模比收入更优先）",
                        "技术选型微信小程序加云开发（理由：开发量最小）",
                    ],
                    "open_questions": ["立项书里预算写 3000 还是按新口径调整？", "种子库存 50 本书从哪来？"],
                    "next_steps": ["3 天内交立项书初稿", "把风险与对策写进第 3 章"],
                    "dont_repeat": "不要重新讨论 MVP 范围；不要推翻已定的技术选型",
                },
            },
        ]

    def _handoff_packet_of(self, hit):
        """从一条交接包命中里取结构化 packet（7 个固定字段）。

        优先用协议层的 metadata.packet / packet_json；取不到（正文被服务端改写、metadata 丢了）
        就解析正文「字段：值」兜底。取不到时返回 None，前端退回只显示正文。
        没有这个兜底，现场交接包在页面上点开是空壳（h.packet=None，各段都不显示）。
        """
        packet = MemoryStore.handoff_packet(hit)
        if isinstance(packet, dict) and packet:
            return packet
        text = str(hit.get("memory") or "")
        label_map = {
            "任务": "task", "已确认事实": "confirmed_facts", "关键决策及理由": "key_decisions",
            "未决问题": "open_questions", "下一步": "next_steps",
            "引用记忆": "cited_memory_ids", "不要重复做": "dont_repeat",
        }
        parsed = {}
        for line in text.splitlines()[1:]:
            if "：" not in line:
                continue
            label, value = line.split("：", 1)
            key = label_map.get(label.strip())
            if key:
                parsed[key] = value.strip()
        # 正文里的数组字段是「(1) …；(2) …」形式：拆回列表，前端按条显示
        def as_list(v):
            if isinstance(v, list):
                return v
            s = str(v or "").strip()
            if not s or s == "无":
                return []
            # 先按「(n)」切（正文用「；」分隔、条目以 (1)/(2) 开头）
            parts = [p.strip() for p in re.split(r"[；;]\s*(?=\()", s) if p.strip()]
            if len(parts) <= 1:
                parts = [p.strip() for p in re.split(r"[；;]", s) if p.strip()]
            # 只剥掉条目开头的「(1) 」编号，不能用 lstrip（会把「(2) 4 周排期」的 4 也吃掉）
            return [re.sub(r"^[(（]\s*\d+\s*[)）]\s*", "", p) for p in parts]
        if not parsed:
            return None
        out = {}
        for k in ("task", "dont_repeat"):
            if parsed.get(k):
                out[k] = parsed[k]
        for k in ("confirmed_facts", "key_decisions", "open_questions", "next_steps", "cited_memory_ids"):
            if k in parsed:
                out[k] = as_list(parsed[k])
        return out or None

    def _agent_activity(self, facts, private, handoffs):
        """每个 Agent 写了多少条核心事实（与记忆网络的分列口径一致：冲突中的事实按说法归各自提出者）。"""
        out = {}
        for aid in self._all_agent_ids():
            written_preset = written_live = 0
            for f in facts:
                if f.get("status") == "conflict" and f.get("claims"):
                    for c in f["claims"]:
                        if c.get("agent_id") != aid:
                            continue
                        if str(c.get("source") or "").startswith("预置"):
                            written_preset += 1
                        else:
                            written_live += 1
                elif f.get("agent_id") == aid:
                    if f.get("live"):
                        written_live += 1
                    else:
                        written_preset += 1
            out[aid] = {
                "written_facts": written_preset + written_live,
                "written_preset": written_preset,
                "written_live": written_live,
                "private_count": private.get(aid, {}).get("count", 0),
                "handoffs_sent": sum(1 for h in handoffs if h["from_agent"] == aid),
                "handoffs_received": sum(1 for h in handoffs if h["to_agent"] == aid),
            }
        return out

    # ---------- 结论（2 号输出契约）----------
    def _all_conclusions(self):
        items = [c for c in self.contract.get("preset_conclusions", []) if c.get("step", 0) <= int(self._live_state.get("step", 0))]
        items += copy.deepcopy(self._live_state.get("conclusions", []))
        # 去重（同一 id 只留一份，后加的覆盖先前的）
        by_id = {}
        for c in items:
            by_id[c["id"]] = c
        return list(by_id.values())

    def _conclusions(self, facts):
        facts_by_key = {f["fact_key"]: f for f in facts}
        conflicts = self.store.ledger_snapshot().get("conflicts", {})
        out = []
        for c in self._all_conclusions():
            assumes = c.get("assumes") or {}
            status, notes = "valid", []
            for fk, expected in assumes.items():
                fact = facts_by_key.get(fk)
                if fact is None:
                    status = "invalid"
                    notes.append(f"引用的记忆 {fk} 当前不可见（已遗忘或未写入）")
                    continue
                entry = conflicts.get(fk) or {}
                if entry.get("resolved"):
                    winner = entry["resolved"].get("winner")
                    if self._same_claim(winner, expected):
                        notes.append(f"{fk} 已被裁决为「{winner}」，与结论一致")
                    else:
                        status = "invalid"
                        notes.append(f"{fk} 已被裁决为「{winner}」，结论依据的「{expected}」被取代")
                elif fact.get("status") == "conflict":
                    if status != "invalid":
                        status = "stale"
                    claims = [x.get("claim") for x in fact.get("claims", [])]
                    notes.append(f"{fk} 正在冲突中（{' / '.join(str(x) for x in claims)}），结论需复核")
                else:
                    if not self._same_claim(fact.get("claim"), expected):
                        status = "invalid"
                        notes.append(f"{fk} 当前口径为「{fact.get('claim')}」，与结论依据的「{expected}」不一致")
            out.append({
                "id": c["id"], "agent_id": c["agent_id"], "text": c["text"],
                "cites": list(c.get("cites", [])), "assumes": assumes,
                "step": c.get("step", 0), "preset": bool(c.get("preset")),
                "status": status, "notes": notes,
                "superseded_by": self._live_state.get("superseded", {}).get(c["id"]),
            })
        return out

    @staticmethod
    def _same_claim(a, b):
        """两个说法是否同一个（只做空白 / 全半角括号 / 大小写归一后的精确比较）。

        不能做前缀匹配：「8」是「8000」的前缀、「3000」和「30000」也互为前缀，
        会把「采信 8」误判成采信 8000。归一化规则与 1 号协议层 `MemoryStore._norm` 保持一致。
        """
        def norm(x):
            return "".join(str(x).split()).lower().replace("（", "(").replace("）", ")")
        na, nb = norm(a), norm(b)
        return bool(na) and na == nb

    # ---------- 错误 ----------
    def _err(self, code, message, status=400, hint=None):
        """抛出业务错误（带 code / hint，HTTP 层转成 JSON）。"""
        raise DemoError(message, status=status, extra={"code": code, "hint": hint})

    # ---------- 幂等辅助：写库成功但现场快照没存下来时，重试不重复写 ----------
    def _fact_already(self, fact_key, claim):
        """这条事实在本地事实索引里已经是同一个说法 → 说明上次已经写成功（重试时跳过）。"""
        info = (self.store.ledger.get("facts") or {}).get(str(fact_key))
        if not info:
            return False
        return self._same_claim(info.get("claim"), claim)

    def _live_handoff_exists(self, from_agent, to_agent, task):
        """库里是否已有同方向、同任务的现场交接包（origin 非预置）。"""
        hits = self.store.read_handoff(to_agent, top_k=10, latest_per_direction=False)
        for hit in hits:
            meta = self.store._metadata(hit)
            if meta.get("origin") == PRESET_ORIGIN:
                continue
            if self._handoff_from(hit) != from_agent:
                continue
            packet = self.store.handoff_packet(hit) or {}
            if not task or packet.get("task") == task:
                return hit
        return None

    # ---------- 现场步骤：交接 ----------
    def step_handoff(self):
        with self._lock:
            self._refuse_while_seeding()
            step = int(self._live_state.get("step", 0))
            if step >= 1:
                return {"ok": True, "already": True, "step": step}
            if step < 0:
                self._err("out_of_order", "演示路径要从第 0 步顺序推进", 409)
            cfg = self.contract["live"]["step1_handoff"]
            store = self.store
            # 写之前先清缓存（写失败回滚时也保持「无缓存」，下一次 state 重建即可，不会读到旧值）
            self._invalidate(state=True, core=True, handoff_to="writer")
            state_before = copy.deepcopy(self._live_state)
            total = 1 + len(cfg["facts"])
            self._progress_set("handoff", "交接包", 0, total)
            try:
                # 1 号协议层：交接包写入 + 等 MemoraX 写成功（写入类接口内部已轮询到 success）
                # 幂等：上一次可能写库成功但现场快照没存下来，重试时已落库的不再重复写
                if self._live_handoff_exists("pm", "writer", cfg["packet"].get("task")) is None:
                    store.write_handoff(from_agent="pm", to_agent="writer", session_id="live-handoff",
                                        packet=cfg["packet"])
                self._progress_set("handoff", "交接包", 1, total)
                for i, f in enumerate(cfg["facts"]):
                    if not self._fact_already(f["fact_key"], f["claim"]):
                        store.write_core(f["content"], agent_id=f["agent_id"], session_id=f["session_id"],
                                         fact_key=f["fact_key"], source=f["source"], claim=f["claim"],
                                         check_conflict=False)
                    self._progress_set("handoff", "现场事实 " + str(f["fact_key"]), 2 + i, total)
                now = _now_iso()
                self._live_state["handoffs"].append({
                    "id": "live-handoff-pm-writer", "from": "pm", "to": "writer", "at": now,
                    "cites": list(cfg["packet"]["cited_memory_ids"]),
                })
                for f in cfg["facts"]:
                    self._live_state["live_facts"].append({
                        "fact_key": f["fact_key"], "agent_id": f["agent_id"], "at": now,
                    })
                for c in cfg["conclusions"]:
                    c = copy.deepcopy(c)
                    c["at"] = now
                    self._live_state["conclusions"].append(c)
                self._live_state["step"] = 1
                self._save_state()
            except Exception:
                # 写库或落盘失败：现场状态回到这一步之前，下一次重试从头走（已落库的会被幂等跳过）
                self._live_state = state_before
                raise
            finally:
                self._progress_clear()
            self._log_event("handoff", from_agent="pm", to_agent="writer",
                            fact_keys=[f["fact_key"] for f in cfg["facts"]])
            return {"ok": True, "already": False, "step": 1}

    # ---------- 现场步骤：冲突 ----------
    def step_conflict(self):
        with self._lock:
            self._refuse_while_seeding()
            step = int(self._live_state.get("step", 0))
            if step >= 2:
                return {"ok": True, "already": True, "step": step}
            if step < 1:
                self._err("out_of_order", "请先完成上一步「交接」", 409,
                          "评审会要在写作 Agent 接手之后才报出新口径")
            cfg = self.contract["live"]["step2_conflict"]
            f = cfg["fact"]
            store = self.store
            self._invalidate(state=True, core=True)
            state_before = copy.deepcopy(self._live_state)
            self._progress_set("conflict", "写入 8000 并自动检出冲突", 0, 1)
            try:
                # 幂等：上次可能已把 8000 写进库、甚至已登记冲突，但现场快照没存下来。
                # 已落库（索引里是 8000 且账本里已登记 8000 这条说法）就不再重复写。
                entry = store.get_conflict(f["fact_key"]) or {}
                already_recorded = any(self._same_claim(c.get("claim"), f["claim"])
                                       for c in entry.get("claims", []))
                if not (already_recorded and self._fact_already(f["fact_key"], f["claim"])):
                    # 1 号协议层：带 fact_key 写入 → 自动查同 key 其它说法 → 登记进冲突账本
                    store.write_core(f["content"], agent_id=f["agent_id"], session_id=f["session_id"],
                                     fact_key=f["fact_key"], source=f["source"], claim=f["claim"],
                                     check_conflict=True)
                self._progress_set("conflict", "核对冲突账本", 1, 1)
                conflict = store.get_conflict(f["fact_key"])
                if conflict is None:
                    conflict = store.last_conflict
                now = _now_iso()
                self._live_state["live_facts"].append({
                    "fact_key": f["fact_key"], "agent_id": f["agent_id"], "at": now,
                })
                c = copy.deepcopy(cfg["conclusion"])
                c["at"] = now
                self._live_state["conclusions"].append(c)
                self._live_state["step"] = 2
                self._save_state()
            except Exception:
                self._live_state = state_before
                raise
            finally:
                self._progress_clear()
            self._log_event("conflict", fact_key=f["fact_key"], claim=f["claim"],
                            claims=[x.get("claim") for x in (conflict or {}).get("claims", [])])
            return {
                "ok": True, "already": False, "step": 2,
                "detected": bool(conflict and len(conflict.get("claims", [])) >= 2),
                "claims": [x.get("claim") for x in (conflict or {}).get("claims", [])],
            }

    # ---------- 现场步骤：裁决 ----------
    def resolve(self, payload):
        with self._lock:
            self._refuse_while_seeding()
            step = int(self._live_state.get("step", 0))
            if step >= 3:
                self._err("already_resolved", "这次冲突已经裁决过了", 409,
                          "要重演请点「重置演示」")
            if step < 2:
                self._err("out_of_order", "还没有待裁决的冲突", 409,
                          "先完成第 2 步「评审会报出新口径」")
            case = self.contract["conflict_case"]
            fact_key = payload.get("fact_key") or case["fact_key"]
            if fact_key != case["fact_key"]:
                self._err("bad_fact_key", f"本页只演示 {case['fact_key']} 的冲突", 400)
            entry = self.store.get_conflict(fact_key)
            if not entry or len(entry.get("claims", [])) < 2:
                self._err("no_conflict", "账本里没有挂起的冲突", 409)
            if entry.get("resolved"):
                # 现场快照停在「冲突」(step 2)，但账本里这条冲突已经裁决过了
                # （上一次裁决写库成功、快照没来得及落盘，或账本是在别处裁决的）。
                # MemoraX 没有删除接口、账本里的裁决也不能撤销：不重复写库、也不让演示卡死，
                # 把账本里已有的裁决认领回现场状态，补成第 3 步。
                return self._adopt_ledger_resolution(entry, fact_key)
            claims = entry["claims"]
            winner_claim = payload.get("winner_claim")
            if winner_claim is None:
                self._err("missing_winner", "缺少 winner_claim（采信哪条说法）", 400)
            idx = next((i for i, c in enumerate(claims)
                        if self._same_claim(c.get("claim"), winner_claim)), None)
            if idx is None:
                self._err("bad_winner", f"账本里没有说法「{winner_claim}」", 400)
            reason = str(payload.get("reason") or "").strip()
            if len(reason) < 4:
                self._err("reason_too_short", "请写下裁决理由（至少 4 个字）", 400,
                          "裁决必须带理由，否则无法审计")
            resolver = str(payload.get("resolver") or case.get("default_resolver") or "pm").strip()[:40]
            # 裁决人只能来自契约列出的身份（pm / human），不能由请求体随便伪装成别的 Agent（H3）
            allowed_resolvers = {str(case.get("default_resolver") or "pm")}
            for opt in (case.get("resolver_options") or []):
                if isinstance(opt, dict) and opt.get("id"):
                    allowed_resolvers.add(str(opt["id"]))
            if resolver not in allowed_resolvers:
                self._err("bad_resolver",
                          f"裁决人只能是 {' / '.join(sorted(allowed_resolvers))}，收到 {resolver!r}",
                          400)
            winner = claims[idx]
            # 裁决前先记一份检索快照：同一问题裁决后只剩裁决记录（呈现层的「结果变化」证据）
            self._progress_set("resolve", "取裁决前检索快照", 0, 3)
            verify_query = self._verify_query(fact_key)
            before = [h for h in self.search_preview(verify_query)["hits"]
                      if h.get("fact_key") == fact_key]
            state_before = copy.deepcopy(self._live_state)
            self._progress_set("resolve", "写入裁决记录（supersedes）", 1, 3)
            try:
                # 1 号协议层：把结果写成新记录（supersedes=fact_key），等写入成功再返回。
                # 幂等：上次可能已经写成功但现场快照没存下来，重试时 resolve_conflict 按同一胜者幂等返回
                resolved = self.store.resolve_conflict(
                    fact_key=fact_key, winner_index=idx, resolver=resolver, reason=reason,
                    session_id="live-review",
                )
                # 裁决写完必须清检索缓存，否则下面的 after 会命中裁决前缓存的 before
                # （「裁决后检索只剩裁决记录」的证据就变成假的了）
                self._invalidate(state=True, core=True)
                self._progress_set("resolve", "核对裁决后检索对比", 2, 3)
                after = [h for h in self.search_preview(verify_query)["hits"]
                         if h.get("fact_key") == fact_key]
                now = _now_iso()
                self._live_state["resolution"] = {
                    "fact_key": fact_key, "winner_index": idx,
                    "winner_claim": winner.get("claim"),
                    "winner_agent_id": winner.get("agent_id"),
                    "winner_source": winner.get("source"),
                    "resolver": resolver, "reason": reason, "at": now,
                    "supersedes": fact_key,
                    "resolution_task_id": (resolved.get("resolved") or {}).get("resolution_task_id"),
                    "verify_query": verify_query,
                    "preview_before": before, "preview_after": after,
                }
                self._live_state["step"] = 3
                self._save_state()
            except Exception:
                self._live_state = state_before
                raise
            finally:
                self._progress_clear()
            self._log_event("resolve", fact_key=fact_key, winner=winner.get("claim"),
                            resolver=resolver, reason=reason)
            return {"ok": True, "step": 3, "resolution": copy.deepcopy(self._live_state["resolution"])}

    def _adopt_ledger_resolution(self, entry, fact_key):
        """账本已有裁决、现场快照还停在第 2 步时：把账本裁决认领为现场第 3 步。

        只补 _live_state 并落盘快照；不写 MemoraX、不改账本。
        preview_before 留 None：裁决前的检索结果已经无法复现，不拿现在的结果冒充。
        """
        resolved = entry.get("resolved") or {}
        claims = entry.get("claims") or []
        idx = resolved.get("winner_index")
        winner = claims[idx] if isinstance(idx, int) and 0 <= idx < len(claims) else None
        if winner is None:
            winner = next((c for c in claims
                           if self._same_claim(c.get("claim"), resolved.get("winner"))), None)
            if winner is not None:
                idx = claims.index(winner)
        winner_claim = resolved.get("winner")
        if winner_claim is None:
            winner_claim = (winner or {}).get("claim")
        resolution = {
            "fact_key": fact_key,
            "winner_index": idx if isinstance(idx, int) else 0,
            "winner_claim": winner_claim,
            "winner_agent_id": resolved.get("winner_agent_id") or (winner or {}).get("agent_id"),
            "winner_source": resolved.get("winner_source") or (winner or {}).get("source"),
            "resolver": resolved.get("resolver") or "pm",
            "reason": resolved.get("reason") or "",
            "at": resolved.get("at") or _now_iso(),
            "supersedes": resolved.get("supersedes") or fact_key,
            "resolution_task_id": resolved.get("resolution_task_id"),
            "verify_query": self._verify_query(fact_key),
            "preview_before": None,
            "recovered": True,
        }
        self._live_state["resolution"] = resolution
        self._live_state["step"] = 3
        self._save_state()
        self._log_event("resolve", fact_key=fact_key, winner=winner_claim,
                        resolver=resolution["resolver"], reason=resolution["reason"],
                        recovered=True)
        return {"ok": True, "step": 3, "recovered": True,
                "resolution": copy.deepcopy(resolution)}

    # ---------- 现场步骤：结果变化 ----------
    def step_outcome(self):
        with self._lock:
            self._refuse_while_seeding()
            step = int(self._live_state.get("step", 0))
            if step >= 4:
                return {"ok": True, "already": True, "step": step}
            if step < 3:
                self._err("out_of_order", "请先裁决", 409, "先完成第 3 步「裁决」")
            resolution = self._live_state.get("resolution") or {}
            winner = str(resolution.get("winner_claim") or "")
            key = "winner_8000" if self._same_claim(winner, "8000") else "winner_3000"
            cfg = self.contract["live"]["step4_outcome"][key]
            store = self.store
            now = _now_iso()
            self._invalidate(state=True, core=True)
            state_before = copy.deepcopy(self._live_state)
            self._progress_set("outcome", "写入 v2 定稿（budget_final）", 0, 1)
            try:
                for f in cfg.get("forget", []):
                    # 幂等：上次已经软删除过的不再重复记
                    if not store.is_archived(f["fact_key"]):
                        store.forget(f["fact_key"], reason=f["reason"])
                    self._live_state["forgotten"].append({"fact_key": f["fact_key"], "reason": f["reason"], "at": now})
                self._progress_set("outcome", "写入 v2 定稿（budget_final）", 0, 1)
                for f in cfg["facts"]:
                    if not self._fact_already(f["fact_key"], f["claim"]):
                        store.write_core(f["content"], agent_id=f.get("agent_id", "writer"),
                                         session_id=f.get("session_id", "live-writer"),
                                         fact_key=f["fact_key"], source=f["source"], claim=f["claim"],
                                         check_conflict=False)
                    self._progress_set("outcome", "写入 v2 定稿（budget_final）", 1, 1)
                    self._live_state["live_facts"].append({
                        "fact_key": f["fact_key"], "agent_id": f.get("agent_id", "writer"), "at": now,
                    })
                for old_id, new_id in (cfg.get("supersede") or {}).items():
                    self._live_state["superseded"][old_id] = new_id
                for c in cfg["conclusions"]:
                    c = copy.deepcopy(c)
                    c["at"] = now
                    self._live_state["conclusions"].append(c)
                self._live_state["step"] = 4
                self._save_state()
            except Exception:
                self._live_state = state_before
                raise
            finally:
                self._progress_clear()
            self._log_event("outcome", winner=winner, new_facts=[f["fact_key"] for f in cfg["facts"]])
            return {"ok": True, "already": False, "step": 4, "winner": winner}

    @staticmethod
    def _verify_query(fact_key):
        """裁决前后用来验证的固定检索问题（呈现层文案，不是 1 号的数据结构）。"""
        return {"budget": "预算 8000 3000"}.get(fact_key, fact_key)

    # ---------- 检索验证（呈现层只读调用 search_core，看 1 号账本过滤是否生效）----------
    def search_preview(self, query, top_k=8):
        with self._lock:
            q = str(query or "").strip()
            if not q:
                return {"query": "", "hits": [], "count": 0}
            # top_k 来自 HTTP 请求体，可能是 "6" / 6.0 / None / "abc"：只接受数字（含数字字符串），
            # 其它一律 400，不能让 int("abc") 的 ValueError 冒成 500
            if isinstance(top_k, bool):
                self._err("bad_top_k", "top_k 必须是 1–20 的整数", 400, "不传默认 8")
            if top_k is None:
                top_k = 8
            try:
                if isinstance(top_k, str):
                    top_k_num = float(top_k.strip())
                elif isinstance(top_k, (int, float)):
                    top_k_num = float(top_k)
                else:
                    raise ValueError
                if top_k_num != top_k_num or top_k_num in (float("inf"), float("-inf")):
                    raise ValueError
            except (TypeError, ValueError):
                self._err("bad_top_k", f"top_k 必须是 1–20 的整数，收到 {top_k!r}", 400, "不传默认 8")
            k = max(1, min(int(top_k_num), 20))
            # 缓存键用归一化后的 (q, k)：同一问题的重复查询（每次刷新页面、裁决前后对比）
            # 只查一次远端；写操作会清空 _search_cache，不会读到旧结果
            return self._search_preview_cached(q, k)

    def _search_preview_uncached(self, q, k):
        hits = self.store.search_core(q, top_k=k)
        out = []
        for h in hits:
            meta = self.store._metadata(h)
            out.append({
                "id": h.get("id"),
                "fact_key": meta.get("fact_key"),
                "claim": meta.get("claim"),
                "agent_id": h.get("agent_id"),
                "source": meta.get("source"),
                "written_at": meta.get("written_at") or h.get("created_at"),
                "origin": meta.get("origin"),
                "preset": bool(meta.get("origin")),
                "is_resolution": bool(meta.get("resolution")),
                "text": h.get("memory", ""),
                "score": h.get("score"),
            })
        return {"query": q, "hits": out, "count": len(out)}

    # ---------- 第 1 天 / 空实现测试（只读：用临时空库问同一个问题，看「没有记忆」时产品还剩什么）----------
    def _sandbox_store(self, ledger_path):
        """本地沙盘 MemoryStore：独立的 FakeMemorax 实例 + 临时账本，和演示库/真实服务完全隔离。

        空实现测试要的是「把记忆换成空白」，所以空库和第 1 天的库都不能碰真实 MemoraX
        （否则既会读到真库，又会烧配额）。沙盘只用来回答「没有记忆时 Agent 会说什么」。
        """
        from src.fake_memorax import FakeMemorax
        return AclStore(MemoryStore(client=FakeMemorax(), ledger_path=ledger_path,
                                    app_id=getattr(self.store, "app_id", None)))

    def day_one(self, question=None, agent_id=None, claim=None):
        """同一个问题问三遍：空库（空实现测试）/ 第 1 天（只有 1 条记忆）/ 当前演示库。

        只读：空库和第 1 天的库都是本地沙盘（FakeMemorax + 系统临时目录里的临时账本，
        查完即删），不写当前账本 / 快照 / 日志，也不碰真实 MemoraX。
        - question 为空时用预置的第一道题；agent_id 不合法回退到该题的角色。
        - claim 是「第 1 天手动写下的第一条记忆」的说法（不传或空串用默认值）。
        """
        # 真实分场下沙盘 store 是普通 MemoryStore，直接用 1 号模块级命名空间：
        # 整段 day_one 拿住这一场的命名空间（ns_guard），沙盘的写和读才会落在同一个命名空间里。
        # 锁顺序必须是「先服务锁、后命名空间锁」：step/outcome 等路径是持 _lock 再调 store 拿
        # _NS_LOCK（即 ns_guard）；若这里反过来先拿 _NS_LOCK 再等 _lock，两个线程会互相死等。
        guard = getattr(self.store, "ns_guard", None)
        with self._lock:
            if guard is None:
                return self._day_one_locked(question, agent_id, claim)
            with guard():
                return self._day_one_locked(question, agent_id, claim)

    def _day_one_locked(self, question=None, agent_id=None, claim=None):
        with self._lock:
            # 只接受字符串（数字 / 数组 / 对象一律当没传，走默认值），避免把脏输入拼进检索
            q = (question if isinstance(question, str) else "").strip()
            if not q:
                q = DAY_ONE_QUESTIONS[0]["question"]
            if len(q) > DAY_ONE_MAX_Q:
                self._err("question_too_long", f"问题最多 {DAY_ONE_MAX_Q} 个字", 400)
            aid = (agent_id if isinstance(agent_id, str) else "").strip()
            if aid not in _DAY_ONE_AGENTS:
                # 预置题按契约里标的角色答（预算→pm / 用户→researcher / 立项书→writer）；
                # 自定义问题或未知角色回退到默认题的角色（pm）
                aid = next((x["agent"] for x in DAY_ONE_QUESTIONS if x["question"] == q),
                           DAY_ONE_QUESTIONS[0]["agent"])
            first_claim = ((claim if isinstance(claim, str) else "").strip()[:DAY_ONE_MAX_CLAIM]
                           or DAY_ONE_DEFAULT_CLAIM)

            from src.agents import MemoryAgent  # 延迟导入：service 的其它接口不依赖编排层

            tmp_dir = tempfile.mkdtemp(prefix="memorax-day1-")
            try:
                # 1) 空库：第 1 天之前，什么都还没写 → 「空实现测试」
                empty_store = self._sandbox_store(os.path.join(tmp_dir, "empty.json"))
                empty_reply = MemoryAgent(aid, empty_store, top_k=5).ask(q, use_llm=False)
                # 2) 第 1 天：空库 + 刚写下的第一条记忆（只在沙盘里，不写演示库）
                one_store = self._sandbox_store(os.path.join(tmp_dir, "day1.json"))
                one_store.write_core(
                    first_claim, agent_id=aid, session_id="day1",
                    fact_key="first_memory", source=DAY_ONE_DEFAULT_SOURCE,
                    claim=first_claim, check_conflict=False,
                )
                one_reply = MemoryAgent(aid, one_store, top_k=5).ask(q, use_llm=False)
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)

            # 3) 现在的演示库（积累 21 天后；真实模式下这一步是只读检索真实 MemoraX）
            memory_reply = MemoryAgent(aid, self.store, top_k=5).ask(q, use_llm=False)

            def pack(reply, store_meta):
                return {
                    "answer": reply.get("answer", ""),
                    "citations": [
                        {"fact_key": c.get("fact_key"), "claim": c.get("claim"),
                         "source": c.get("source"), "agent_id": c.get("agent_id"),
                         "preset": c.get("preset")}
                        for c in reply.get("citations", [])
                    ],
                    "recalled_count": reply.get("recalled_count", {}),
                    "inherited_handoff": bool(reply.get("inherited_handoff")),
                    "engine": reply.get("engine"),
                    "store": store_meta,
                }

            return {
                "question": q,
                "agent_id": aid,
                "agent_name": (memory_reply.get("agent_name") or aid),
                "claim": first_claim,
                "empty": pack(empty_reply, {"facts": 0, "handoffs": 0, "label": "空库 · 还没有任何记忆"}),
                "one": pack(one_reply, {"facts": 1, "handoffs": 0, "label": "第 1 天 · 刚写下 1 条记忆"}),
                "memory": pack(memory_reply, {
                    "facts": len(self.store.list_facts()),
                    "handoffs": len(self._live_state.get("handoffs", [])) + len(self._preset_handoff_index()),
                    "label": "第 21 天 · 当前演示库",
                }),
                "read_only": True,
                "sandbox": True,
                "sandbox_note": "空库与第 1 天是本地沙盘（独立 FakeMemorax + 临时账本），只读不写；当前库一栏在真实模式下为只读检索。",
            }

    # ---------- 重置（只允许离线模式：MemoraX 没有删除接口，真服务数据删不掉）----------
    def reset(self):
        """离线模式彻底重来：与并发请求串行（持服务锁），避免一边 reset 一边有人读/写账本。"""
        with self._lock:
            return self._reset_locked()

    def _reset_locked(self):
        """离线模式彻底重来：把临时账本清空重写（不删文件，直接覆盖为空白账本）→ 按预置历史重新灌一份，回到第 0 步。

        真实模式拒绝（MemoraX 没有删除接口，已写入的记忆删不掉）。
        """
        if self.live:
            self._err("reset_forbidden", "真实模式不能重置：MemoraX 没有删除接口，已写入的记忆删不掉",
                      409, "要重演请换一个 app_id / 换一个账本，或改用离线演示模式")
        ledger_path = self.store.ledger_path
        # 用「覆盖写空白账本」代替删文件：不依赖文件系统删除，也不会被安全策略拦
        with open(ledger_path, "w", encoding="utf-8") as f:
            f.write("{}")
        for p in (self.state_path, self.log_path):
            if p:
                try:
                    with open(p, "w", encoding="utf-8") as f:
                        f.write("[]" if p == self.log_path else "{}")
                except OSError:
                    pass
        # 重建离线假服务并重新灌预置历史（记忆落盘文件也清空，免得下次重启读回旧数据）
        from scripts import seed_history
        fake_path = getattr(self.store, "fake_mem_path", None)
        if fake_path:
            try:
                with open(fake_path, "w", encoding="utf-8") as f:
                    f.write("{}")
            except OSError:
                pass
        fake_cls = type(self.store.client)
        try:
            client = fake_cls(path=fake_path) if fake_path else fake_cls()
        except TypeError:
            client = fake_cls()
        fresh = MemoryStore(client=client, ledger_path=ledger_path,
                            app_id=getattr(self.store, "app_id", "t7-agent-memory"))
        fresh.fake_mem_path = fake_path
        seed_history.seed(fresh, seed_history.SEED_NAME,
                          now=datetime.now(timezone.utc) - timedelta(days=1), log=lambda *_: None)
        self.store = fresh
        self._live_state = copy.deepcopy(_EMPTY_LIVE)
        # 换了 store（新的假服务实例）→ 所有检索缓存和整页状态缓存都必须清空
        self._invalidate(state=True, core=True, private=True)
        self._handoff_cache.clear()
        self._save_state()
        self._log_event("reset")
        return {"ok": True, "step": 0}
