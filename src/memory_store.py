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

对外 API 一览（2 号、3 号只用这些）：
    store.write_core(content, agent_id=, session_id=, fact_key=, source=, claim=) -> task_id
    store.search_core(query, top_k=5, agent_id=None) -> list[dict]（已过账本过滤）
    store.write_private(agent_id, content, session_id=) -> task_id
    store.search_private(agent_id, query, top_k=5) -> list[dict]
    store.write_handoff(from_agent=, to_agent=, session_id=, packet=) -> task_id
    store.read_handoff(to_agent, top_k=3) -> list[dict]
    store.detect_conflict(fact_key, claim) -> list[dict]      # 其它不同说法
    store.record_conflict(fact_key=, claim=, source=, agent_id=) -> dict
    store.resolve_conflict(fact_key=, winner_index=, resolver=, reason=, session_id=) -> dict
    store.forget(fact_key, reason=)                           # 软删除
    store.enforce_capacity(max_facts=) -> list[str]           # 淘汰最旧的
    store.get_conflict(fact_key) / store.ledger               # 3 号可视化读
"""

import json
import os
from datetime import datetime, timezone

from .memorax_client import MemoraxClient

APP_ID = "t7-agent-memory"
SHARED_USER = "t7-shared"          # 共享核心记忆的 user_id
AGENTS = ("researcher", "pm", "writer")  # 调研 / 产品 / 写作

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


def private_user(agent_id):
    """每个 Agent 的私有域 user_id，互相隔离。"""
    return f"t7-private-{agent_id}"


class MemoryStore:
    def __init__(self, client=None, ledger_path="conflict_ledger.json"):
        self.client = client or MemoraxClient()
        self.ledger_path = ledger_path
        self.ledger = self._load_ledger()

    # ---------- 共享核心记忆 ----------
    def write_core(self, content, *, agent_id, session_id, fact_key=None, source=None,
                   claim=None):
        """写入共享核心记忆。正式决策必须带 source（出处）和理由。

        claim 是这条事实的规范说法（用于冲突比对），默认就是 content。
        """
        metadata = {"domain": "core", "written_at": abs_time()}
        if fact_key:
            metadata["fact_key"] = fact_key
        if source:
            metadata["source"] = source
        metadata["claim"] = claim if claim is not None else content
        task_id = self._add(SHARED_USER, content, agent_id=agent_id,
                            session_id=session_id, metadata=metadata)
        if fact_key:
            # 本地事实索引：容量淘汰按它排序，不依赖语义检索能召回全部事实
            self.ledger["facts"].setdefault(fact_key, {
                "written_at": metadata["written_at"], "agent_id": agent_id,
                "claim": metadata["claim"],
            })
            self._save_ledger()
        return task_id

    def search_core(self, query, *, top_k=5, agent_id=None):
        """检索共享核心记忆，结果先经过冲突账本过滤（被取代的旧说法会被剔除）。"""
        hits = self._search(SHARED_USER, query, top_k=max(top_k * _CANDIDATE_FACTOR, 10),
                            agent_id=agent_id)
        # 交接包不是核心事实，别混进核心检索结果；extraction 丢了 domain 的按 core 兜底
        hits = [h for h in hits if self._domain(h) not in ("handoff", "private")]
        hits = self._apply_ledger(hits)
        return hits[:top_k]

    # ---------- 私有专项记忆 ----------
    def write_private(self, agent_id, content, *, session_id):
        """写自己的私有域。私有草稿不能直接进共享核心记忆。"""
        metadata = {"domain": "private", "written_at": abs_time()}
        return self._add(private_user(agent_id), content, agent_id=agent_id,
                         session_id=session_id, metadata=metadata)

    def search_private(self, agent_id, query, *, top_k=5):
        hits = self._search(private_user(agent_id), query, top_k=max(top_k * _CANDIDATE_FACTOR, 10))
        return hits[:top_k]

    # ---------- 交接包 ----------
    def write_handoff(self, *, from_agent, to_agent, session_id, packet):
        """写交接包：只放压缩摘要（3-5 条核心 + 固定字段），不复制原文。"""
        missing = [f for f in HANDOFF_FIELDS if f not in packet]
        if missing:
            raise ValueError(f"交接包缺字段: {missing}")
        content = (
            f"【交接】{from_agent} → {to_agent}\n"
            f"任务：{packet['task']}\n"
            f"已确认事实：{packet['confirmed_facts']}\n"
            f"关键决策及理由：{packet['key_decisions']}\n"
            f"未决问题：{packet['open_questions']}\n"
            f"下一步：{packet['next_steps']}\n"
            f"引用记忆：{packet['cited_memory_ids']}\n"
            f"不要重复做：{packet['dont_repeat']}"
        )
        metadata = {"domain": "handoff", "from_agent": from_agent,
                    "to_agent": to_agent, "written_at": abs_time()}
        return self._add(SHARED_USER, content, agent_id=from_agent,
                         session_id=session_id, metadata=metadata)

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
            target = meta.get("to_agent")
            # metadata 完整就按 to_agent 精确匹配；丢了就退回正文里的「→ pm」兜底
            if (target == to_agent) or (not target and f"→ {to_agent}" in text):
                matched.append(hit)
        matched.sort(key=self._sort_time, reverse=True)
        return matched[:top_k]

    # ---------- 冲突检测 + 冲突账本（应用层，因为 MemoraX 没有更新/删除接口）----------
    def detect_conflict(self, fact_key, claim, *, top_k=10):
        """同一 fact_key 下是否已有不同说法。返回其它说法（命中列表），没有冲突返回 []。

        注意：只比对未裁决的 fact_key；已裁决的冲突以账本为准，不再重复报。
        """
        entry = self.get_conflict(fact_key)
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
        """发现同一事实有两种说法时登记。两条都保留，不直接合并。"""
        conflicts = self.ledger["conflicts"]
        entry = conflicts.setdefault(fact_key, {"claims": [], "resolved": None})
        exists = any(c["claim"] == claim and c["agent_id"] == agent_id
                     for c in entry["claims"])
        if not exists:
            entry["claims"].append({
                "claim": claim, "source": source, "agent_id": agent_id, "at": abs_time(),
            })
        self._save_ledger()
        return entry

    def resolve_conflict(self, *, fact_key, winner_index, resolver, reason, session_id=None):
        """裁决：保留两边说法，记下胜者和理由，并把结果写成一条新记录（supersedes=fact_key）。

        新记录写进共享核心记忆，等 MemoraX 写入成功（轮询到 success）才返回，
        这样紧接着检索就能搜到裁决结果；旧说法的屏蔽靠本地账本。
        """
        entry = self.get_conflict(fact_key)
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
        metadata = {
            "domain": "core", "fact_key": fact_key, "claim": winner["claim"],
            "resolution": True, "supersedes": fact_key,
            "resolver": resolver, "reason": reason, "written_at": abs_time(),
        }
        task_id = self._add(SHARED_USER, content, agent_id=resolver,
                            session_id=session_id or "conflict-resolution",
                            metadata=metadata)
        for i, claim_entry in enumerate(entry["claims"]):
            claim_entry["superseded"] = (i != winner_index)
        entry["resolved"] = {
            "winner_index": winner_index,
            "winner": winner["claim"],
            "winner_agent_id": winner.get("agent_id"),
            "resolver": resolver, "reason": reason, "at": abs_time(),
            "supersedes": fact_key, "resolution_task_id": task_id,
        }
        self._save_ledger()
        return entry

    def get_conflict(self, fact_key):
        return self.ledger["conflicts"].get(fact_key)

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

        优先用本地事实索引（write_core 时登记，含写入时间）；索引里没有的老数据
        再借助一次检索发现。已裁决、已遗忘的不计。
        """
        max_facts = CAPACITY["core_max_facts"] if max_facts is None else max_facts
        seen = {}
        for fact_key, info in self.ledger.get("facts", {}).items():
            seen[fact_key] = info.get("written_at", "")
        hits = self._search(SHARED_USER, query, top_k=50)
        for hit in hits:
            meta = self._metadata(hit)
            if self._domain(hit) == "handoff" or meta.get("resolution"):
                continue
            fact_key = meta.get("fact_key")
            if fact_key and fact_key not in seen:
                seen[fact_key] = self._sort_time(hit)
        visible = {}
        for fact_key, ts in seen.items():
            if self.is_archived(fact_key):
                continue
            # 已裁决的 fact_key 本来就靠账本屏蔽、不算可见事实，不占容量
            entry = self.ledger["conflicts"].get(fact_key)
            if entry and entry.get("resolved"):
                continue
            visible[fact_key] = ts
        if len(visible) <= max_facts:
            return []
        evicted = []
        for fact_key, _ in sorted(visible.items(), key=lambda kv: kv[1])[:len(visible) - max_facts]:
            self.forget(fact_key, reason=f"容量淘汰：核心事实超过 {max_facts} 条，淘汰最旧")
            evicted.append(fact_key)
        return evicted

    # ---------- 内部工具 ----------
    def _add(self, user_id, content, *, agent_id, session_id, metadata):
        return self.client.add_and_wait(
            user_id, content, agent_id=agent_id, session_id=session_id,
            app_id=APP_ID, metadata=metadata,
        )

    def _search(self, user_id, query, *, top_k, agent_id=None):
        """带 app_id（+可选 agent_id）服务端过滤的检索，只认文档里支持的 filters 字段。"""
        conditions = [{"app_id": {"eq": APP_ID}}]
        if agent_id:
            conditions.append({"agent_id": {"eq": agent_id}})
        # 文档规定 top_k 取值 1~50，本地放大的候选数也要压回范围内
        top_k = max(1, min(int(top_k), 50))
        return self.client.search(user_id, query, top_k=top_k,
                                  filters={"and": conditions})

    def _load_ledger(self):
        empty = {"conflicts": {}, "archived": {}, "facts": {}}
        if not os.path.exists(self.ledger_path):
            return empty
        with open(self.ledger_path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and "conflicts" in data and "archived" in data:
            data.setdefault("facts", {})
            return data
        # 兼容旧格式：顶层就是 fact_key -> {claims, resolved}，可选 archived
        conflicts = {k: v for k, v in data.items()
                     if not k.startswith("_") and isinstance(v, dict) and "claims" in v}
        archived = data.get("archived") or data.get("_archived") or {}
        return {"conflicts": conflicts, "archived": archived, "facts": {}}

    def _save_ledger(self):
        with open(self.ledger_path, "w", encoding="utf-8") as f:
            json.dump(self.ledger, f, ensure_ascii=False, indent=2)

    def _apply_ledger(self, hits):
        """检索结果过滤：软删除的剔除；裁决过的 fact_key 只保留裁决记录本身。"""
        filtered = []
        archived = self.ledger["archived"]
        for hit in hits:
            meta = self._metadata(hit)
            fact_key = meta.get("fact_key")
            if fact_key and fact_key in archived:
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
        text = str(hit.get("memory", ""))
        return text.startswith("【裁决】") and fact_key in text

    @staticmethod
    def _sort_time(hit):
        meta = MemoryStore._metadata(hit)
        return meta.get("written_at") or hit.get("created_at") or ""

    @staticmethod
    def _norm(text):
        return "".join(str(text).split()).lower()

    @staticmethod
    def _metadata(hit):
        for key in ("metadata", "meta", "extra"):
            value = hit.get(key) if isinstance(hit, dict) else None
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
