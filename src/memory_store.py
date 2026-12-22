"""记忆协议层：四个域 + 交接包 + 冲突账本 + 容量淘汰。

1 号交付。2 号（Agent 编排）和 3 号（可视化）都调这里，不要直接碰 MemoraX。

四个域怎么隔离（靠 user_id + metadata.domain）：
- 共享核心记忆：user_id=t7-shared，metadata.domain="core"
- 私有专项记忆：user_id=t7-private-{agent}，metadata.domain="private"（别人 user_id 不同，天然读不到）
- 交接包：user_id=t7-shared，metadata.domain="handoff"，metadata.to_agent 指定接手方
- 冲突账本：MemoraX 没有删除/更新接口，冲突、裁决、软删除都记在本地 JSON（conflict_ledger.json）

对照 MemoraX 开发者文档 v0.1.0 的几条硬约束（照文档改过）：
- Add 没有 mem_type 参数！记忆分类是 MemoraX 自己抽的 categories，不是调用方写的。
  所以分域只能靠 user_id + metadata 打标，别往 add() 里传 mem_type。
- Add 支持 metadata（任意键会存下来并在 Search 结果里原样返回），但 Search 的 filters
  只认 agent_id / app_id / session_id / mem_type / created_at，不支持按自定义 metadata 键过滤。
  因此 fact_key / domain / to_agent / claim 都是检索返回后在本层过滤。
- Search 的 top_k 是每路召回数量，返回条数最多可达 2*top_k；本层会自己截断到 top_k。
- 裁决结果写成一条新记忆（metadata.supersedes=fact_key），旧说法不删，靠账本在检索时屏蔽。
- 记忆容量有上限（CAPACITY），淘汰是软删除：账本记 archived，检索时过滤掉。
  MemoraX 没有删除接口，别在答辩里说"调了删除接口"。
- 账本四种状态：conflicts（冲突/裁决）、archived（遗忘/淘汰）、facts（事实索引）、seeded（预置声明）。
  已裁决的 fact_key 若又出现不同说法 → 上一轮整轮归档到 history，重新开一轮冲突；
  已遗忘的 fact_key 再写入 → 视为重建（facts[fact_key].rebuilt_at），早于重建时间的旧记录检索时屏蔽。

对外 API 一览（2 号、3 号只用这些）：
    store.write_core(content, agent_id=, session_id=, fact_key=, source=, claim=,
                     check_conflict=True, timestamp_ms=None, origin=None) -> task_id
        # 带 fact_key 时自动查冲突：有别的说法就登记进账本（两边都保留，不合并）
        # 本次检出的冲突条目在 store.last_conflict，也可以事后 store.get_conflict(fact_key) 查
    store.search_core(query, top_k=5, agent_id=None, session_id=None) -> list[dict]（已过账本过滤）
    store.recall(agent_id, query, top_k=5) -> {"core": [...], "handoff": [...], "private": [...]}
        # 2 号首选：一个 Agent 一次拿全自己能读的三类记忆
    store.write_private(agent_id, content, session_id=, timestamp_ms=None, origin=None) -> task_id
    store.search_private(agent_id, query, top_k=5) -> list[dict]
    store.write_handoff(from_agent=, to_agent=, session_id=, packet=, timestamp_ms=None,
                        origin=None) -> task_id
    store.read_handoff(to_agent, top_k=3) -> list[dict]
    store.can_read(agent_id, hit) -> bool                      # 读权限校验（3 号标注谁能看）
    store.detect_conflict(fact_key, claim) -> list[dict]      # 其它不同说法
    store.record_conflict(fact_key=, claim=, source=, agent_id=) -> dict
    store.resolve_conflict(fact_key=, winner_index=, resolver=, reason=, session_id=,
                           timestamp_ms=None, origin=None) -> dict
    store.forget(fact_key, reason=)                           # 软删除
    store.enforce_capacity(max_facts=) -> list[str]           # 淘汰最旧的
    store.get_conflict(fact_key)                              # 单条冲突（只读副本）
    store.list_facts() -> list[dict]                          # 可见事实列表（3 号画记忆网络）
    store.ledger_snapshot() -> dict                           # 账本只读快照 + 统计（3 号可视化）
    store.mark_seeded(seed_name, item)                        # 记一笔「这是预置历史」，答辩要声明
    store.ledger                                              # 账本原文（内部用，外部别直接改）

写入类接口（write_core / write_private / write_handoff / resolve_conflict）都接受可选
timestamp_ms（13 位毫秒）和 origin（数据来源标记，预置历史传 "preset:..."，现场产生留空）：
灌预置历史时把事件时间设成过去，metadata.written_at 和入库时间戳同步用这个时间；不传就是当前时间。
检索类接口返回的命中是 MemoraX 原样结构（id/memory/score/metadata/...）。
"""

import copy
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .memorax_client import MemoraxClient

APP_ID = "t7-agent-memory"
SHARED_USER = "t7-shared"          # 共享核心记忆的 user_id
AGENTS = ("researcher", "pm", "writer")  # 调研 / 产品 / 写作

# 账本默认放在仓库根目录（不随启动目录漂移；文件被 .gitignore 忽略，是运行时状态）
DEFAULT_LEDGER_PATH = Path(__file__).resolve().parent.parent / "conflict_ledger.json"

# 交接包固定字段（手册要求的结构化摘要）
HANDOFF_FIELDS = (
    "task", "confirmed_facts", "key_decisions", "open_questions",
    "next_steps", "cited_memory_ids", "dont_repeat",
)

# 容量上限：核心事实按 fact_key 计，超过就淘汰最旧的（软删除）
CAPACITY = {"core_max_facts": 30}

# 记忆检索时多取一些候选，再在本地按域过滤；服务端 top_k 会翻倍，别开太大
_CANDIDATE_FACTOR = 3


def abs_time():
    """绝对时间（ISO 8601）。「上周」「昨天」入库即失真，一律转绝对时间。"""
    return datetime.now(timezone.utc).isoformat()


def iso_from_ms(timestamp_ms):
    """13 位毫秒时间戳 → ISO 8601（UTC）。相当于 ISO 字符串的「绝对时间」。"""
    return datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc).isoformat()


def private_user(agent_id):
    """每个 Agent 的私有域 user_id，互相隔离。"""
    return f"t7-private-{agent_id}"


class MemoryStore:
    def __init__(self, client=None, ledger_path=None, app_id=None):
        self.client = client or MemoraxClient()
        # 不传就用仓库根目录的 conflict_ledger.json，不随启动目录漂移
        self.ledger_path = str(ledger_path) if ledger_path else str(DEFAULT_LEDGER_PATH)
        # app_id 默认就是本项目的 APP_ID；冒烟脚本用独立 app_id，免得测试数据混进演示数据
        self.app_id = app_id or APP_ID
        self.ledger = self._load_ledger()
        # 最近一次 write_core 自动检出的冲突条目（没有冲突就是 None）
        self.last_conflict = None

    # ---------- 共享核心记忆 ----------
    def write_core(self, content, *, agent_id, session_id, fact_key=None, source=None,
                   claim=None, check_conflict=True, timestamp_ms=None, origin=None):
        """写入共享核心记忆。正式决策必须带 source（出处）和理由。

        claim 是这条事实的规范说法（用于冲突比对），默认就是 content。
        check_conflict=True 且带了 fact_key 时，写之前先查同 fact_key 有没有别的说法；
        有就自动登记进冲突账本（旧说法和新说法都保留，不合并），条目放在 self.last_conflict。
        不想多花一次检索（比如灌历史种子数据）可以传 check_conflict=False。
        timestamp_ms 不传就是现在；灌预置历史时传过去的时间，written_at 也跟着改。
        origin 标记数据来源，比如预置历史传 "preset:demo-history-v1"，现场产生的留空。

        潜在冲突的情形（先登记「待裁决」，两边说法都保留，检索照常能搜到）：
        - 库里已有同 fact_key 的不同说法（靠 detect_conflict 语义检索发现）→ 登记两边，last_conflict 有值；
        - 没搜到旧说法、但账本里本来就挂着另一条说法（比如上一条已被 forget 或检索没召回）→ 也登记。
        """
        claim_text = claim if claim is not None else content
        written_at = iso_from_ms(timestamp_ms) if timestamp_ms is not None else abs_time()
        self.last_conflict = None
        new_norm = self._norm(claim_text)
        entry = self.ledger["conflicts"].get(fact_key) if fact_key else None
        rebuilt_at = None
        others = []
        potential = False
        reopened = None
        follows_resolution = False
        if fact_key and fact_key in self.ledger["archived"]:
            # 遗忘后重新写入 = 重建这条事实：早于这次写入的旧记忆以后一律屏蔽（rebuilt_at），
            # 旧冲突整轮归档到 history，从头开始，不报冲突
            rebuilt_at = written_at
            if entry is not None:
                entry.setdefault("history", []).append({
                    "claims": copy.deepcopy(entry.get("claims", [])),
                    "resolved": copy.deepcopy(entry.get("resolved")),
                    "reason": "forgotten_then_rewritten",
                })
                entry["claims"] = []
                entry["resolved"] = None
        elif entry and entry.get("resolved"):
            if new_norm == self._norm(entry["resolved"].get("winner")):
                # 裁决之后又有人说了和胜者一致的话：不算冲突，照常可见
                follows_resolution = True
            elif check_conflict:
                # 已裁决的事实又冒出不同说法：上一轮「说法+裁决」整轮归档到 history，
                # 新一轮以胜者说法为一方、新说法为另一方，重新开一轮冲突
                w = entry["resolved"]
                entry.setdefault("history", []).append({
                    "claims": copy.deepcopy(entry["claims"]), "resolved": copy.deepcopy(w),
                })
                entry["claims"] = [{
                    "claim": w.get("winner"),
                    "source": w.get("winner_source") or "上一轮裁决",
                    "agent_id": w.get("winner_agent_id") or w.get("resolver") or "unknown",
                    "at": w.get("at") or abs_time(),
                }]
                entry["resolved"] = None
                reopened = entry
        elif fact_key and check_conflict:
            others = self.detect_conflict(fact_key, claim_text)
            # 重建后的旧记忆（written_at < rebuilt_at）已经作废，不能拿它们当冲突旧说法
            info = self.ledger["facts"].get(fact_key) or {}
            rebuilt_at = info.get("rebuilt_at")
            if rebuilt_at:
                others = [h for h in others if self._sort_time(h) >= rebuilt_at]
            if not others and entry and entry.get("claims"):
                # 没搜到旧说法，但账本里已有另一条说法（检索没召回）→ 潜在冲突，先登记
                if any(self._norm(c.get("claim")) != new_norm for c in entry["claims"]):
                    potential = True

        metadata = {"domain": "core", "written_at": written_at}
        if fact_key:
            metadata["fact_key"] = fact_key
        if source:
            metadata["source"] = source
        metadata["claim"] = claim_text
        if origin:
            metadata["origin"] = origin
        if follows_resolution:
            metadata["resolution_consistent"] = True
        if potential:
            metadata["potential_conflict"] = True
        task_id = self._add(SHARED_USER, content, agent_id=agent_id,
                            session_id=session_id, metadata=metadata,
                            timestamp_ms=timestamp_ms)
        if fact_key:
            # 同一个 fact_key 重新写入 = 恢复这条事实（之前被 forget 过也重新可见）
            self.ledger["archived"].pop(fact_key, None)
            # 本地事实索引：容量淘汰按它排序，不依赖语义检索能召回全部事实
            self.ledger["facts"][fact_key] = {
                "written_at": metadata["written_at"], "agent_id": agent_id,
                "claim": claim_text, "source": source, "origin": origin,
            }
            if rebuilt_at:
                # 检索时用来屏蔽「重建之前」的旧记忆（那个 fact_key 被忘前的残留）
                self.ledger["facts"][fact_key]["rebuilt_at"] = rebuilt_at
            if others or reopened is not None or potential:
                # 旧说法先从检索结果里补登记，再登记新说法，账本里就是两边各一条
                for hit in others:
                    meta = self._metadata(hit)
                    old_claim = meta.get("claim")
                    if old_claim is None:
                        old_claim = hit.get("memory", "")
                    self._record_conflict_locked(
                        fact_key, old_claim,
                        meta.get("source") or "未注明",
                        meta.get("agent_id") or hit.get("agent_id") or "unknown",
                    )
                entry = self._record_conflict_locked(
                    fact_key, claim_text, source or "未注明", agent_id)
                self.last_conflict = copy.deepcopy(entry)
            self._save_ledger()
        return task_id

    def search_core(self, query, *, top_k=5, agent_id=None, session_id=None):
        """检索共享核心记忆，结果先经过冲突账本过滤（被取代的旧说法会被剔除）。

        agent_id 只按「谁写的」过滤；session_id 按会话过滤（服务端 filters 支持的字段）。
        """
        hits = self._search(SHARED_USER, query, top_k=max(top_k * _CANDIDATE_FACTOR, 10),
                            agent_id=agent_id, session_id=session_id)
        # 交接包不是核心事实，别混进核心检索结果；extraction 丢了 domain 的按 core 兜底
        hits = [h for h in hits if self._domain(h) not in ("handoff", "private")]
        hits = self._apply_ledger(hits)
        return hits[:top_k]

    def recall(self, agent_id, query, *, top_k=5):
        """2 号首选入口：一个 Agent 一次拿回自己能读的三类记忆。

        共享核心（所有人都能读，不按作者限制）+ 发给自己的交接包 + 自己的私有域。
        """
        return {
            "agent_id": agent_id,
            "query": query,
            "core": self.search_core(query, top_k=top_k),
            "handoff": self.read_handoff(agent_id, top_k=min(top_k, 3)),
            "private": self.search_private(agent_id, query, top_k=top_k),
        }

    # ---------- 私有专项记忆 ----------
    def write_private(self, agent_id, content, *, session_id, timestamp_ms=None, origin=None):
        """写自己的私有域。私有草稿不能直接进共享核心记忆。"""
        written_at = iso_from_ms(timestamp_ms) if timestamp_ms is not None else abs_time()
        metadata = {"domain": "private", "written_at": written_at}
        if origin:
            metadata["origin"] = origin
        return self._add(private_user(agent_id), content, agent_id=agent_id,
                         session_id=session_id, metadata=metadata, timestamp_ms=timestamp_ms)

    def search_private(self, agent_id, query, *, top_k=5):
        hits = self._search(private_user(agent_id), query, top_k=max(top_k * _CANDIDATE_FACTOR, 10))
        return hits[:top_k]

    # ---------- 交接包 ----------
    def write_handoff(self, *, from_agent, to_agent, session_id, packet, timestamp_ms=None,
                      origin=None):
        """写交接包：只放压缩摘要（3-5 条核心 + 固定字段），不复制原文。"""
        missing = [f for f in HANDOFF_FIELDS if f not in packet]
        if missing:
            raise ValueError(f"交接包缺字段: {missing}")
        content = (
            f"【交接】{from_agent} → {to_agent}\n"
            f"任务：{self._fmt_field(packet['task'])}\n"
            f"已确认事实：{self._fmt_field(packet['confirmed_facts'])}\n"
            f"关键决策及理由：{self._fmt_field(packet['key_decisions'])}\n"
            f"未决问题：{self._fmt_field(packet['open_questions'])}\n"
            f"下一步：{self._fmt_field(packet['next_steps'])}\n"
            f"引用记忆：{self._fmt_field(packet['cited_memory_ids'])}\n"
            f"不要重复做：{self._fmt_field(packet['dont_repeat'])}"
        )
        written_at = iso_from_ms(timestamp_ms) if timestamp_ms is not None else abs_time()
        metadata = {"domain": "handoff", "from_agent": from_agent,
                    "to_agent": to_agent, "written_at": written_at}
        if origin:
            metadata["origin"] = origin
        return self._add(SHARED_USER, content, agent_id=from_agent,
                         session_id=session_id, metadata=metadata,
                         timestamp_ms=timestamp_ms)

    def read_handoff(self, to_agent, *, top_k=3):
        """接手方读交接包，继承上下文。按 to_agent + written_at 在本地筛，最新的在前。"""
        query = f"交接包 {to_agent} 任务 已确认事实 关键决策 未决问题 下一步"
        hits = self._search(SHARED_USER, query, top_k=max(top_k * 5, 15))
        matched = []
        for hit in hits:
            meta = self._metadata(hit)
            text = str(hit.get("memory", ""))
            is_handoff = meta.get("domain") == "handoff" or text.startswith("【交接】")
            if not is_handoff:
                continue
            # metadata 里有 to_agent 就按它精确匹配；丢了就退回正文首行「→ pm」兜底
            if self._handoff_target(hit) == to_agent:
                matched.append(hit)
        matched.sort(key=self._sort_time, reverse=True)
        return matched[:top_k]

    def can_read(self, agent_id, hit):
        """读权限校验：核心记忆所有 Agent 可读；私有记忆仅本人；交接包仅接手方。"""
        domain = self._domain(hit)
        user_id = hit.get("user_id")
        if domain == "private" or (user_id and str(user_id).startswith("t7-private-")):
            return user_id == private_user(agent_id)
        if domain == "handoff":
            return self._handoff_target(hit) == agent_id
        return domain == "core" or user_id == SHARED_USER

    # ---------- 冲突检测 + 冲突账本（应用层，因为 MemoraX 没有更新/删除接口）----------
    def detect_conflict(self, fact_key, claim, *, top_k=10):
        """同一 fact_key 下是否已有不同说法。返回其它说法（命中列表），没有冲突返回 []。

        注意：只比对未裁决的 fact_key；已裁决的冲突以账本为准，不再重复报。
        已遗忘（archived）的 fact_key 视为不存在，重新写入就是重建事实，不算冲突。
        """
        if fact_key in self.ledger["archived"]:
            return []
        entry = self.ledger["conflicts"].get(fact_key)
        if entry and entry.get("resolved"):
            return []
        hits = self._search(SHARED_USER, claim, top_k=max(top_k * 2, 10))
        others = []
        new_claim = self._norm(claim)
        for hit in hits:
            meta = self._metadata(hit)
            if meta.get("fact_key") != fact_key or meta.get("resolution"):
                continue
            if self._domain(hit) == "handoff":
                continue
            old_claim = meta.get("claim")
            if old_claim is None:
                old_claim = hit.get("memory", "")
            if self._norm(old_claim) == new_claim:
                continue
            others.append(hit)
        return others

    def record_conflict(self, *, fact_key, claim, source, agent_id):
        """发现同一事实有两种说法时登记。两条都保留，不直接合并。

        同一说法（忽略空白）只记一次，重复登记不会产生第三条。
        """
        entry = self._record_conflict_locked(fact_key, claim, source, agent_id)
        self._save_ledger()
        return copy.deepcopy(entry)

    def resolve_conflict(self, *, fact_key, winner_index, resolver, reason, session_id=None,
                         timestamp_ms=None, origin=None):
        """裁决：保留两边说法，记下胜者和理由，并把结果写成一条新记录（supersedes=fact_key）。

        新记录写进共享核心记忆，等 MemoraX 写入成功（轮询到 success）才返回，
        这样紧接着检索就能搜到裁决结果；旧说法的屏蔽靠本地账本。
        timestamp_ms 可选：补记历史裁决时传当时的时间。
        """
        entry = self.ledger["conflicts"].get(fact_key)
        if not entry or len(entry["claims"]) < 2:
            raise ValueError(f"fact_key={fact_key} 还没有两条冲突说法")
        if not 0 <= winner_index < len(entry["claims"]):
            raise ValueError(f"winner_index 越界: {winner_index}")
        winner = entry["claims"][winner_index]
        losers = [c for i, c in enumerate(entry["claims"]) if i != winner_index]
        loser_text = "；".join(f"{c['claim']}（出处：{c.get('source') or '未注明'}）" for c in losers)
        content = (
            f"【裁决】{fact_key}：采纳「{winner['claim']}」"
            f"（裁决人：{resolver}；理由：{reason}）。"
            f"取代旧说法：{loser_text}"
        )
        resolved_at = iso_from_ms(timestamp_ms) if timestamp_ms is not None else abs_time()
        metadata = {
            "domain": "core", "fact_key": fact_key, "claim": winner["claim"],
            "resolution": True, "supersedes": fact_key,
            "resolver": resolver, "reason": reason, "written_at": resolved_at,
        }
        if origin:
            metadata["origin"] = origin
        task_id = self._add(SHARED_USER, content, agent_id=resolver,
                            session_id=session_id or "conflict-resolution",
                            metadata=metadata, timestamp_ms=timestamp_ms)
        for i, claim_entry in enumerate(entry["claims"]):
            claim_entry["superseded"] = (i != winner_index)
        entry["resolved"] = {
            "winner_index": winner_index,
            "winner": winner["claim"],
            "winner_agent_id": winner.get("agent_id"),
            "winner_source": winner.get("source"),
            "resolver": resolver, "reason": reason, "at": resolved_at,
            "supersedes": fact_key, "resolution_task_id": task_id,
        }
        self._save_ledger()
        return copy.deepcopy(entry)

    def get_conflict(self, fact_key):
        """单条冲突的只读副本（改它不会影响账本）。没有这条冲突返回 None。"""
        entry = self.ledger["conflicts"].get(fact_key)
        return copy.deepcopy(entry) if entry is not None else None

    # ---------- 容量与淘汰（软删除）----------
    def forget(self, fact_key, *, reason="人工遗忘"):
        """软删除一条事实：记进账本 archived，之后检索会被过滤。MemoraX 里没有删。"""
        self.ledger["archived"][fact_key] = {"reason": reason, "at": abs_time()}
        self._save_ledger()

    def is_archived(self, fact_key):
        return fact_key in self.ledger["archived"]

    def enforce_capacity(self, *, max_facts=None,
                         query="项目事实 决策 约束 未决问题 预算 排期 MVP 范围 用户痛点"):
        """核心事实超过上限时，淘汰最旧的几条（软删除），返回被淘汰的 fact_key 列表。

        计数口径与 list_facts 一致：没被遗忘的 fact_key 各算 1 条（已裁决的算裁决记录那 1 条，
        时间取裁决时间）。优先用本地事实索引（write_core 时登记，含写入时间）；索引里没有的
        老数据再借助一次检索发现。已遗忘的不计。
        """
        max_facts = CAPACITY["core_max_facts"] if max_facts is None else max_facts
        visible = {}
        for item in self.list_facts():
            visible[item["fact_key"]] = item["written_at"] or ""
        hits = self._search(SHARED_USER, query, top_k=50)
        for hit in hits:
            meta = self._metadata(hit)
            if self._domain(hit) == "handoff":
                continue
            fact_key = meta.get("fact_key")
            if fact_key and fact_key not in visible and not self.is_archived(fact_key):
                visible[fact_key] = self._sort_time(hit)
        if len(visible) <= max_facts:
            return []
        evicted = []
        for fact_key, _ in sorted(visible.items(), key=lambda kv: kv[1])[:len(visible) - max_facts]:
            self.forget(fact_key, reason=f"容量淘汰：核心事实超过 {max_facts} 条，淘汰最旧")
            evicted.append(fact_key)
        return evicted

    # ---------- 只读视图（给 3 号可视化 / 2 号拼 prompt） ----------
    def list_facts(self):
        """当前可见的核心事实（已过账本：遗忘的剔除，已裁决的显示胜者说法）。

        只覆盖 write_core 时带了 fact_key 的事实（本地索引里有的）。
        每条的 written_at 就是它登记的写入时间；已裁决的取裁决时间（裁决记录是新的那条）。
        """
        facts = []
        for fact_key, info in self.ledger.get("facts", {}).items():
            if fact_key in self.ledger["archived"]:
                continue
            entry = self.ledger["conflicts"].get(fact_key)
            resolved = bool(entry and entry.get("resolved"))
            if resolved:
                status, claim = "resolved", entry["resolved"]["winner"]
                written_at = entry["resolved"].get("at") or info.get("written_at", "")
            elif entry and len(entry["claims"]) >= 2:
                status, claim = "conflict", info.get("claim")
                written_at = info.get("written_at", "")
            else:
                status, claim = "active", info.get("claim")
                written_at = info.get("written_at", "")
            item = {
                "fact_key": fact_key,
                "claim": claim,
                "source": info.get("source"),
                "agent_id": info.get("agent_id"),
                "written_at": written_at,
                "origin": info.get("origin"),
                "preset": bool(info.get("origin") or self.is_seeded(fact_key)),
                "status": status,
            }
            if resolved:
                item["resolver"] = entry["resolved"].get("resolver")
                item["reason"] = entry["resolved"].get("reason")
            if status == "conflict":
                item["claims"] = copy.deepcopy(entry["claims"])
            facts.append(item)
        facts.sort(key=lambda f: f["written_at"] or "")
        return facts

    def ledger_snapshot(self):
        """账本只读快照 + 统计，3 号画冲突面板/容量进度条直接读这个。"""
        conflicts = self.ledger["conflicts"]
        facts = self.list_facts()
        open_conflicts = sum(
            1 for e in conflicts.values() if not e.get("resolved") and len(e.get("claims", [])) >= 2)
        resolved_conflicts = sum(1 for e in conflicts.values() if e.get("resolved"))
        cap = CAPACITY["core_max_facts"]
        seeded = self.ledger.get("seeded", {})
        return {
            "conflicts": copy.deepcopy(conflicts),
            "archived": copy.deepcopy(self.ledger["archived"]),
            "facts": copy.deepcopy(self.ledger.get("facts", {})),
            "seeded": copy.deepcopy(seeded),
            "summary": {
                "facts_count": len(facts),
                "open_conflicts": open_conflicts,
                "resolved_conflicts": resolved_conflicts,
                "archived_count": len(self.ledger["archived"]),
                "capacity": cap,
                "remaining_capacity": max(0, cap - len(facts)),
                "seeded_count": sum(len(v) for v in seeded.values()),
            },
        }

    # ---------- 预置历史声明（红线：硬编码剧本 / 预置数据必须声明） ----------
    def mark_seeded(self, seed_name, item):
        """记一笔「这是预置历史」，答辩要如实说哪些是预置、哪些是现场产生。

        item 可以是 fact_key / 交接包描述等，用来事后对账。重复标记自动去重。
        """
        bucket = self.ledger.setdefault("seeded", {}).setdefault(seed_name, [])
        if item not in bucket:
            bucket.append(item)
            self._save_ledger()
        return bucket

    def is_seeded(self, fact_key, seed_name=None):
        seeded = self.ledger.get("seeded", {})
        names = [seed_name] if seed_name else list(seeded)
        return any(fact_key in seeded.get(n, []) for n in names)

    # ---------- 内部工具 ----------
    @staticmethod
    def _fmt_field(value):
        """交接包字段格式化：列表按 (1)(2) 编号拼成一行，空值写「无」。"""
        if isinstance(value, (list, tuple)):
            parts = [str(v).strip() for v in value if str(v).strip()]
            if not parts:
                return "无"
            if len(parts) == 1:
                return parts[0]
            return "；".join(f"({i + 1}) {p}" for i, p in enumerate(parts))
        if value is None or not str(value).strip():
            return "无"
        return str(value)

    def _record_conflict_locked(self, fact_key, claim, source, agent_id):
        """登记说法（不落盘，由调用方统一保存）。同一说法只记一次。"""
        entry = self.ledger["conflicts"].setdefault(fact_key, {"claims": [], "resolved": None})
        new_norm = self._norm(claim)
        exists = any(self._norm(c["claim"]) == new_norm for c in entry["claims"])
        if not exists:
            entry["claims"].append({
                "claim": claim, "source": source, "agent_id": agent_id, "at": abs_time(),
            })
        return entry

    def _add(self, user_id, content, *, agent_id, session_id, metadata, timestamp_ms=None):
        kwargs = {}
        if timestamp_ms is not None:
            kwargs["timestamp_ms"] = int(timestamp_ms)
        return self.client.add_and_wait(
            user_id, content, agent_id=agent_id, session_id=session_id,
            app_id=self.app_id, metadata=metadata, **kwargs,
        )

    def _search(self, user_id, query, *, top_k, agent_id=None, session_id=None):
        """带 app_id（+可选 agent_id / session_id）服务端过滤的检索，只认文档里支持的 filters 字段。"""
        conditions = [{"app_id": {"eq": self.app_id}}]
        if agent_id:
            conditions.append({"agent_id": {"eq": agent_id}})
        if session_id:
            conditions.append({"session_id": {"eq": session_id}})
        # 文档规定 top_k 取值 1~50，本地放大的候选数也要压回范围内
        top_k = max(1, min(int(top_k), 50))
        return self.client.search(user_id, query, top_k=top_k,
                                  filters={"and": conditions})

    def _load_ledger(self):
        empty = {"conflicts": {}, "archived": {}, "facts": {}, "seeded": {}}
        if not os.path.exists(self.ledger_path):
            return empty
        with open(self.ledger_path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and "conflicts" in data and "archived" in data:
            data.setdefault("facts", {})
            data.setdefault("seeded", {})
            return data
        # 兼容旧格式：顶层就是 fact_key -> {claims, resolved}，可选 archived
        conflicts = {k: v for k, v in data.items()
                     if not k.startswith("_") and isinstance(v, dict) and "claims" in v}
        archived = data.get("archived") or data.get("_archived") or {}
        return {"conflicts": conflicts, "archived": archived, "facts": {},
                "seeded": data.get("seeded") or {}}

    def _save_ledger(self):
        with open(self.ledger_path, "w", encoding="utf-8") as f:
            json.dump(self.ledger, f, ensure_ascii=False, indent=2)

    def _apply_ledger(self, hits):
        """检索结果过滤：软删除/被重建取代的旧记录剔除；裁决过的 fact_key 只保留裁决记录本身。"""
        filtered = []
        archived = self.ledger["archived"]
        for hit in hits:
            meta = self._metadata(hit)
            fact_key = meta.get("fact_key")
            if fact_key and fact_key in archived:
                continue
            info = self.ledger["facts"].get(fact_key) if fact_key else None
            if info and info.get("rebuilt_at"):
                # 这条 fact_key 被遗忘后又重建过：重建之前写的记录（含旧裁决）不再算数；
                # 重建那条本身 written_at == rebuilt_at，不算「之前」
                hit_time = self._sort_time(hit)
                if not hit_time or hit_time < info["rebuilt_at"]:
                    continue
            entry = self.ledger["conflicts"].get(fact_key) if fact_key else None
            if entry and entry.get("resolved") and not self._is_resolution_hit(hit, fact_key):
                continue
            filtered.append(hit)
        return filtered

    @staticmethod
    def _is_resolution_hit(hit, fact_key):
        meta = MemoryStore._metadata(hit)
        if meta.get("resolution") is True or str(meta.get("resolution")).lower() == "true":
            return True
        # 裁决之后写的、和胜者说法一致的话，也算一致记录，保留可见
        flag = meta.get("resolution_consistent")
        if flag is True or str(flag).lower() == "true":
            return True
        text = str(hit.get("memory", ""))
        return text.startswith("【裁决】") and fact_key in text

    @staticmethod
    def _sort_time(hit):
        meta = MemoryStore._metadata(hit)
        return meta.get("written_at") or hit.get("created_at") or ""

    @staticmethod
    def _handoff_target(hit):
        """交接包接手方：优先 metadata.to_agent，丢了就解析正文首行「【交接】A → B」。"""
        meta = MemoryStore._metadata(hit)
        target = meta.get("to_agent")
        if target:
            return target
        text = str(hit.get("memory") or "")
        lines = text.splitlines()
        first = lines[0] if lines else ""
        if first.startswith("【交接】") and "→" in first:
            return first.split("→")[-1].strip()
        return None

    @staticmethod
    def _norm(text):
        return "".join(str(text).split()).lower()

    @staticmethod
    def _metadata(hit):
        for key in ("metadata", "meta", "extra"):
            value = hit.get(key) if isinstance(hit, dict) else None
            # 文档说 metadata 原样返回；万一服务端把它序列化成 JSON 字符串也兜住
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except (ValueError, TypeError):
                    continue
            if isinstance(value, dict):
                return value
        return {}

    @staticmethod
    def _domain(hit):
        meta = MemoryStore._metadata(hit)
        domain = meta.get("domain")
        if domain:
            return domain
        text = str(hit.get("memory", ""))
        if text.startswith("【交接】"):
            return "handoff"
        if text.startswith("【裁决】"):
            return "core"
        return ""

    @staticmethod
    def _mem_type(hit):
        """兼容旧调用：返回域（core / private / handoff）。"""
        return MemoryStore._domain(hit)
