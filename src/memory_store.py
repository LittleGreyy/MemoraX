"""记忆协议层：四个域 + 交接包 + 冲突账本。

1 号交付。2 号（Agent 编排）和 3 号（可视化）都调这里，不要直接碰 MemoraX。

四个域怎么隔离（靠 user_id + agent_id）：
- 共享核心记忆：全项目一个 user_id，所有 Agent 可读
- 私有专项记忆：每个 Agent 一个 user_id，别人读不到
- 交接包：本质是共享核心记忆里的一种特殊记录（mem_type=handoff）
- 冲突账本：MemoraX 没有删除/更新接口，所以存本地 JSON，检索时做过滤

注意：MemoraX 不支持按自定义字段过滤，fact_key / supersedes 这类字段
放在 metadata 里，检索返回后由本层自己过滤。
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
    def write_core(self, content, *, agent_id, session_id, fact_key=None, source=None):
        """写入共享核心记忆。正式决策必须带 source（出处）和理由。"""
        metadata = {"domain": "core", "written_at": abs_time()}
        if fact_key:
            metadata["fact_key"] = fact_key
        if source:
            metadata["source"] = source
        return self.client.add_and_wait(
            SHARED_USER, content, agent_id=agent_id, session_id=session_id,
            app_id=APP_ID, mem_type="core", metadata=metadata,
        )

    def search_core(self, query, *, top_k=5):
        """检索共享核心记忆，结果先经过冲突账本过滤（被取代的旧说法会被剔除）。"""
        hits = self.client.search(SHARED_USER, query, top_k=top_k)
        return self._apply_ledger(hits)

    # ---------- 私有专项记忆 ----------
    def write_private(self, agent_id, content, *, session_id):
        """写自己的私有域。私有草稿不能直接进共享核心记忆。"""
        return self.client.add_and_wait(
            private_user(agent_id), content, agent_id=agent_id, session_id=session_id,
            app_id=APP_ID, mem_type="private",
            metadata={"domain": "private", "written_at": abs_time()},
        )

    def search_private(self, agent_id, query, *, top_k=5):
        return self.client.search(private_user(agent_id), query, top_k=top_k)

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
        return self.client.add_and_wait(
            SHARED_USER, content, agent_id=from_agent, session_id=session_id,
            app_id=APP_ID, mem_type="handoff",
            metadata={"domain": "handoff", "to_agent": to_agent, "written_at": abs_time()},
        )

    def read_handoff(self, to_agent, *, top_k=3):
        """接手方读交接包，继承上下文。"""
        hits = self.client.search(
            SHARED_USER, f"交接给 {to_agent}", top_k=top_k)
        return [h for h in hits if self._mem_type(h) == "handoff"]

    # ---------- 冲突账本（应用层，因为 MemoraX 没有更新/删除接口）----------
    def _load_ledger(self):
        if os.path.exists(self.ledger_path):
            with open(self.ledger_path, encoding="utf-8") as f:
                return json.load(f)
        return {}

    def _save_ledger(self):
        with open(self.ledger_path, "w", encoding="utf-8") as f:
            json.dump(self.ledger, f, ensure_ascii=False, indent=2)

    def record_conflict(self, *, fact_key, claim, source, agent_id):
        """发现同一事实有两种说法时登记。两条都保留，不直接合并。"""
        entry = self.ledger.setdefault(fact_key, {"claims": [], "resolved": None})
        entry["claims"].append({
            "claim": claim, "source": source, "agent_id": agent_id, "at": abs_time(),
        })
        self._save_ledger()
        return entry

    def resolve_conflict(self, *, fact_key, winner_index, resolver, reason):
        """裁决：保留两边说法，记下胜者和理由，标记被取代的旧说法。"""
        entry = self.ledger.get(fact_key)
        if not entry or len(entry["claims"]) < 2:
            raise ValueError(f"fact_key={fact_key} 还没有两条冲突说法")
        entry["resolved"] = {
            "winner_index": winner_index,
            "winner": entry["claims"][winner_index]["claim"],
            "resolver": resolver, "reason": reason, "at": abs_time(),
        }
        self._save_ledger()
        return entry

    def _apply_ledger(self, hits):
        """检索结果过滤：裁决过的 fact_key 只保留胜者那条。"""
        filtered = []
        for hit in hits:
            meta = self._metadata(hit)
            fact_key = meta.get("fact_key")
            entry = self.ledger.get(fact_key) if fact_key else None
            if entry and entry.get("resolved"):
                # 简化处理：胜者说法命中才保留（精确匹配由 2 号按场景细化）
                winner = entry["resolved"]["winner"]
                if winner not in str(hit):
                    continue
            filtered.append(hit)
        return filtered

    # ---------- 小工具 ----------
    @staticmethod
    def _metadata(hit):
        for key in ("metadata", "meta", "extra"):
            value = hit.get(key) if isinstance(hit, dict) else None
            if isinstance(value, dict):
                return value
        return {}

    @staticmethod
    def _mem_type(hit):
        for key in ("mem_type", "type", "memory_type"):
            value = hit.get(key) if isinstance(hit, dict) else None
            if value:
                return value
        return MemoryStore._metadata(hit).get("mem_type", "")
