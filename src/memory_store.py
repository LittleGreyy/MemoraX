"""记忆协议层：四个域 + 交接包 + 冲突账本 + 容量淘汰。

1 号交付。2 号（Agent 编排）和 3 号（可视化）都调这里，不要直接碰 MemoraX。

四个域怎么隔离（靠 user_id + metadata.domain）：
- 共享核心记忆：user_id=t7-mem-v7-core，metadata.domain="core"
- 私有专项记忆：user_id=t7-mem-v7-private-{agent}，metadata.domain="private"（别人 user_id 不同，天然读不到）
- 交接包：user_id=t7-mem-v7-core，metadata.domain="handoff"，metadata.to_agent 指定接手方

【踩坑记录 · 命名空间为什么不是 t7-shared】
实测真实 MemoraX 会按 user_id 做语义去重：同一 user_id 下语义相近的新写入会被合并进旧记录
（旧记录的 app_id / metadata 保留，新 app_id 带过滤就查不到），且与 app_id 无关。
t7-shared / t7-private-* 在开发期已被几十次冒烟与探针写满同主题内容，新数据进不去；
因此演示/测试统一改用干净的 t7-mem-* 命名空间，并支持用环境变量 T7_SHARED_USER /
T7_PRIVATE_PREFIX 覆盖（重灌演示数据时换一个没用过的名字即可，MemoraX 没有删除接口）。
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
  已裁决的 fact_key 若又出现不同说法 → 上一轮整轮归档到 history，重新开一轮冲突（上一轮被淘汰的
  旧说法不再显示、也不再参与比对）；已遗忘的 fact_key 再写入 → 视为重建（facts[fact_key].rebuilt_at），
  早于重建时间的旧记录检索时屏蔽。已裁决后又写入与胜者一致的说法 → 不算冲突，照常可见。
- 时间比较一律先归一化（_ts）：服务端 created_at 是 "...Z"，本地 isoformat() 是 "+00:00"，
  直接比字符串会错位。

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
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from .memorax_client import MemoraxClient

APP_ID = "t7-agent-memory"
# 共享核心记忆的 user_id（干净命名空间，见文件头注释）；重灌演示数据时可换一个没用过的名字
SHARED_USER = os.environ.get("T7_SHARED_USER", "t7-mem-v7-core")
# 私有域 user_id 前缀：{PRIVATE_PREFIX}{agent}
PRIVATE_PREFIX = os.environ.get("T7_PRIVATE_PREFIX", "t7-mem-v7-private-")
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

# 时间解析失败的兜底值：当作「无穷早」，排序/比较时不会炸，也不会被误判成最新
_MIN_TIME = datetime.min.replace(tzinfo=timezone.utc)


def abs_time():
    """绝对时间（ISO 8601）。「上周」「昨天」入库即失真，一律转绝对时间。"""
    return datetime.now(timezone.utc).isoformat()


def iso_from_ms(timestamp_ms):
    """13 位毫秒时间戳 → ISO 8601（UTC）。相当于 ISO 字符串的「绝对时间」。"""
    return datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc).isoformat()


def private_user(agent_id):
    """每个 Agent 的私有域 user_id，互相隔离。"""
    return f"{PRIVATE_PREFIX}{agent_id}"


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
        # 写入落库确认：只有真实 MemoraxClient 才需要（它偶发静默丢弃写入）；
        # 离线假服务 FakeMemorax 不会丢，跳过确认能省掉每次写入的等待时间。
        self.verify_writes = client is None or isinstance(client, MemoraxClient)
        # 重试用尽仍没被服务端索引到的写入（答辩/报告里要如实标注，不能当作成功）
        self.unverified_writes = []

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
        - 没搜到旧说法、但账本里本来就挂着另一条说法（比如检索没召回）→ 也登记。

        另外两种特殊情形会自动处理，不报冲突：
        - 这个 fact_key 之前被 forget 过 → 视为重建（设 rebuilt_at 屏蔽旧记录，旧冲突归档到 history）；
        - 已裁决、又写了与胜者一致的 claim → 标记 resolution_consistent，检索时照常可见。
        已裁决、又写了不同 claim → 重开一轮冲突（上一轮整轮进 history，旧说法不再出现）。
        """
        claim_text = claim if claim is not None else content
        written_at = iso_from_ms(timestamp_ms) if timestamp_ms is not None else abs_time()
        self.last_conflict = None
        new_norm = self._norm(claim_text)
        entry = self.ledger["conflicts"].get(fact_key) if fact_key else None
        # 这条 fact_key 之前是否被遗忘后重建过（重建前的旧记忆一律作废，见 rebuilt_at）
        prior_rebuilt_at = ((self.ledger["facts"].get(fact_key) or {}).get("rebuilt_at")
                            if fact_key else None)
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
                # 已裁决的事实又冒出不同说法：上一轮整轮归档到 history，重新开一轮冲突
                self._reopen_locked(entry)
                reopened = entry
        elif fact_key and check_conflict:
            others = self.detect_conflict(fact_key, claim_text)
            # 重建后的旧记忆（written_at < rebuilt_at）已经作废，不能拿它们当冲突旧说法
            info = self.ledger["facts"].get(fact_key) or {}
            rebuilt_at = info.get("rebuilt_at")
            if rebuilt_at:
                cutoff = self._time_or_min(rebuilt_at)
                others = [h for h in others if self._time_or_min(self._sort_time(h)) >= cutoff]
            # 真实 MemoraX 的语义检索对短 claim（如 "8000"）不一定能召回同 fact_key 的旧记录，
            # 只靠检索会漏检冲突。本地事实索引 facts[fact_key] 记着上一次写入的 claim，
            # 检索没召回时用它兜底：把旧说法补成一条 others 记录（meta 结构与服务端命中一致）。
            if not others and info.get("claim") is not None:
                prev_claim = info.get("claim")
                prev_norm = self._norm(prev_claim)
                retired_now = self._retired_norms(entry) if entry else set()
                if prev_norm and prev_norm != new_norm and prev_norm not in retired_now:
                    if not (rebuilt_at and self._time_or_min(info.get("written_at")) < self._time_or_min(rebuilt_at)):
                        others = [{"memory": prev_claim, "agent_id": info.get("agent_id"),
                                   "metadata": {"fact_key": fact_key, "claim": prev_claim,
                                                "source": info.get("source"),
                                                "agent_id": info.get("agent_id"),
                                                "written_at": info.get("written_at")}}]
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
        metadata["write_id"] = self._write_id(content, metadata)
        task_id, _ = self._add_verified(SHARED_USER, content, agent_id=agent_id,
                                     session_id=session_id, metadata=metadata,
                                     timestamp_ms=timestamp_ms)
        if fact_key:
            # 同一个 fact_key 重新写入 = 恢复这条事实（之前被 forget 过也重新可见）
            self.ledger["archived"].pop(fact_key, None)
            prior_info = self.ledger["facts"].get(fact_key) or {}
            # 预置来源是「这条事实的源头」属性：预置历史里的 fact_key 被现场改写后
            # 仍要能标出来源，不能因为覆盖索引就把 preset 标记洗掉了
            carried_preset = bool(prior_info.get("preset")
                                  or str(prior_info.get("origin") or "").startswith("preset:"))
            # 本地事实索引：容量淘汰按它排序，不依赖语义检索能召回全部事实
            self.ledger["facts"][fact_key] = {
                "written_at": metadata["written_at"], "agent_id": agent_id,
                "claim": claim_text, "source": source, "origin": origin,
                "preset": bool(carried_preset or origin or self.is_seeded(fact_key)),
            }
            # 检索时用来屏蔽「重建之前」的旧记忆（那个 fact_key 被忘前/上一轮留下的残留）。
            # 本次写入若不是重建（比如裁决后重开一轮冲突），必须把原有的 rebuilt_at 继承下来，
            # 否则索引被整块覆盖后遮挡标记丢失，重建前的旧记录会重新冒出来。
            shield = rebuilt_at or prior_rebuilt_at
            if shield:
                self.ledger["facts"][fact_key]["rebuilt_at"] = shield
            if others or reopened is not None or potential:
                # 旧说法先从检索结果里补登记，再登记新说法，账本里就是两边各一条
                retired = self._retired_norms(entry) if entry else set()
                for hit in others:
                    meta = self._metadata(hit)
                    old_claim = meta.get("claim")
                    if old_claim is None:
                        old_claim = hit.get("memory", "")
                    # 上一轮已被淘汰的旧说法不再拉回本轮（否则重开一轮又变成三条说法）
                    if self._norm(old_claim) in retired:
                        continue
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
        # 真实服务会把一次写入拆成多条 fact（同 write_id）：同一条写入只留一条命中，
        # 否则回答里会把同一份裁决记录引用两遍。按 write_id 去重，保留先命中的（分数高的）。
        seen_writes = set()
        deduped = []
        for hit in hits:
            write_key = self._metadata(hit).get("write_id")
            if write_key:
                if write_key in seen_writes:
                    continue
                seen_writes.add(write_key)
            deduped.append(hit)
        return deduped[:top_k]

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
        metadata["write_id"] = self._write_id(content, metadata)
        return self._add_verified(private_user(agent_id), content, agent_id=agent_id,
                                  session_id=session_id, metadata=metadata,
                                  timestamp_ms=timestamp_ms)[0]

    def search_private(self, agent_id, query, *, top_k=5):
        hits = self._search(private_user(agent_id), query, top_k=max(top_k * _CANDIDATE_FACTOR, 10))
        return hits[:top_k]

    # ---------- 交接包 ----------
    def write_handoff(self, *, from_agent, to_agent, session_id, packet, timestamp_ms=None,
                      origin=None):
        """写交接包：只放压缩摘要（3-5 条核心 + 固定字段），不复制原文。

        packet 是 dict，必须包含 HANDOFF_FIELDS 的 7 个字段（空字段可给 None / []，会写成「无」）。
        """
        if not isinstance(packet, dict):
            raise ValueError(f"packet 必须是 dict，收到的是 {type(packet).__name__}")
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
        # 真实 MemoraX 会用 LLM 改写正文（7 个字段的原文保不住），而且会丢弃嵌套 dict 的
        # metadata（实测 metadata.packet 不返回）；字符串字段则原样保留（实测 packet_json 完整返回）。
        # 所以结构化交接包另存一份 JSON 字符串在 metadata.packet_json，读取时优先用它。
        metadata = {"domain": "handoff", "from_agent": from_agent,
                    "to_agent": to_agent, "written_at": written_at,
                    "packet_json": json.dumps(packet, ensure_ascii=False)}
        if origin:
            metadata["origin"] = origin
        metadata["write_id"] = self._write_id(content, metadata)
        return self._add_verified(SHARED_USER, content, agent_id=from_agent,
                                  session_id=session_id, metadata=metadata,
                                  timestamp_ms=timestamp_ms)[0]

    @staticmethod
    def handoff_packet(hit):
        """取一条交接包命中里的结构化 packet（dict）。取不到返回 None。

        优先 metadata.packet（假服务/旧数据，dict），其次 metadata.packet_json（真实服务
        保留的 JSON 字符串）；都没有（比如正文被改写、metadata 丢失）返回 None，
        调用方再退回解析正文。
        """
        meta = MemoryStore._metadata(hit)
        packet = meta.get("packet")
        if isinstance(packet, dict):
            return packet
        raw = meta.get("packet_json")
        if isinstance(raw, str) and raw.strip():
            try:
                packet = json.loads(raw)
            except (ValueError, TypeError):
                return None
            return packet if isinstance(packet, dict) else None
        return None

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
        matched.sort(key=lambda h: self._time_or_min(self._sort_time(h)), reverse=True)
        # 真实服务会把一份交接包拆成多条 fact（同 write_id、同 packet_json），
        # 这里按 write_id 去重，避免同一份交接包被当成多份重复继承。
        # 另外同一方向（from → to）只保留最新一份：网络重试/重跑会在服务端留下多份旧版本，
        # 接手方应该继承最新交接包，而不是同时读进几份互相打架的旧版本。
        seen = set()
        unique = []
        for hit in matched:
            meta = self._metadata(hit)
            write_key = meta.get("write_id") or hit.get("id")
            if write_key in seen:
                continue
            seen.add(write_key)
            unique.append(hit)
        by_direction = {}
        for hit in unique:
            meta = self._metadata(hit)
            direction = (meta.get("from_agent") or "", self._handoff_target(hit) or to_agent)
            by_direction.setdefault(direction, hit)   # matched 已按时间倒序，第一条即最新
        return sorted(by_direction.values(),
                      key=lambda h: self._time_or_min(self._sort_time(h)), reverse=True)[:top_k]

    def can_read(self, agent_id, hit):
        """读权限校验：核心记忆所有 Agent 可读；私有记忆仅本人；交接包仅接手方。"""
        domain = self._domain(hit)
        user_id = hit.get("user_id")
        if domain == "private" or (user_id and str(user_id).startswith(PRIVATE_PREFIX)):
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
        retired = self._retired_norms(entry) if entry else set()
        hits = self._search(SHARED_USER, claim, top_k=max(top_k * 2, 10))
        others = []
        new_claim = self._norm(claim)
        for hit in hits:
            meta = self._metadata(hit)
            if meta.get("fact_key") != fact_key:
                continue
            if meta.get("resolution") is True or str(meta.get("resolution")).lower() == "true":
                continue
            if self._domain(hit) == "handoff":
                continue
            old_claim = meta.get("claim")
            if old_claim is None:
                old_claim = hit.get("memory", "")
            if self._norm(old_claim) == new_claim or self._norm(old_claim) in retired:
                continue
            others.append(hit)
        return others

    def record_conflict(self, *, fact_key, claim, source, agent_id):
        """发现同一事实有两种说法时登记。两条都保留，不直接合并。

        同一说法（忽略空白）只记一次，重复登记不会产生第三条。
        已裁决的冲突又登记了不同说法 → 和 write_core 一样重开一轮（上一轮归档到 history）。
        """
        entry = self.ledger["conflicts"].get(fact_key)
        if entry and entry.get("resolved"):
            winner_norm = self._norm(entry["resolved"].get("winner"))
            if self._norm(claim) != winner_norm:
                self._reopen_locked(entry)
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
            # 裁决记录的出处要跟着胜者说法走，否则展示层只能标「未注明」
            "source": winner.get("source") or "冲突裁决",
            "proposer": winner.get("agent_id") or resolver,
        }
        if origin:
            metadata["origin"] = origin
        metadata["write_id"] = self._write_id(content, metadata)
        task_id, _ = self._add_verified(SHARED_USER, content, agent_id=resolver,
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
        # fact_key -> 用于淘汰排序的时间（统一成 datetime，避免字符串和 datetime 混着排序）
        visible = {}
        for item in self.list_facts():
            visible[item["fact_key"]] = self._time_or_min(item["written_at"])
        hits = self._search(SHARED_USER, query, top_k=50)
        for hit in hits:
            meta = self._metadata(hit)
            if self._domain(hit) == "handoff":
                continue
            fact_key = meta.get("fact_key")
            if fact_key and fact_key not in visible and not self.is_archived(fact_key):
                visible[fact_key] = self._time_or_min(self._sort_time(hit))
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
                "preset": bool(info.get("preset") or info.get("origin")
                               or self.is_seeded(fact_key)),
                "status": status,
            }
            if resolved:
                item["resolver"] = entry["resolved"].get("resolver")
                item["reason"] = entry["resolved"].get("reason")
            if status == "conflict":
                item["claims"] = copy.deepcopy(entry["claims"])
            facts.append(item)
        facts.sort(key=lambda f: self._time_or_min(f["written_at"]))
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

    def _reopen_locked(self, entry):
        """已裁决的冲突又出现不同说法：上一轮整轮归档到 history，开新一轮。

        新一轮以原胜者说法为一方，等调用方把新说法登记进来就是两边。
        """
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
        return entry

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

    @staticmethod
    def _write_id(content, metadata):
        """这次写入的落库标记：写进 metadata，检索回来核对用（真实服务保留字符串 metadata）。"""
        basis = json.dumps([content, metadata.get("fact_key"), metadata.get("domain"),
                            metadata.get("written_at")], ensure_ascii=False, sort_keys=True)
        return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]

    def _probe_terms(self, content, metadata):
        """给「写入后能不能被召回」的探针挑检索词。

        真实服务偶发静默丢弃写入（返回 success，但 raw 层也查不到），离线假服务不会。
        实测：把 fact_key 和正文拼成一个长串去搜，语义检索经常召回 0 条；直接用正文前
        30 字（完整句子片段）反而稳定命中。所以主查询用正文前缀，不再拼 fact_key。
        """
        text = " ".join(str(content).split())
        return text[:30] or str(metadata.get("fact_key") or "记忆")

    def _landed(self, user_id, content, metadata, *, agent_id=None, session_id=None):
        """写入后核对：这条内容到底有没有被服务端索引到（凭 metadata 标记判定）。

        判定顺序：write_id 精确匹配 → fact_key 匹配 → 正文片段包含。
        真实服务会把语义相近的 summary 合并（metadata 可能取最后一次写入的值），
        所以只要命中里出现本次标记就算落库；一次都没出现才算被丢弃。
        """
        marker = metadata.get("write_id")
        fact_key = metadata.get("fact_key")
        flat = " ".join(str(content).split())
        probe = self._probe_terms(content, metadata)
        try:
            hits = self._search(user_id, probe, top_k=10,
                                agent_id=agent_id, session_id=session_id)
        except Exception:  # noqa: BLE001  探针失败不该把整次写入搞挂
            return True
        for hit in hits:
            meta = self._metadata(hit)
            if marker and meta.get("write_id") == marker:
                return True
            if fact_key and meta.get("fact_key") == fact_key:
                return True
            # 正文被服务端改写后不含原句，退化用「改写后的片段是否落在原文里」判断
            body = str(hit.get("memory", "")).replace("\n", " ").strip()
            if body and (body[:16] in flat or flat[:16] in body):
                return True
        return False

    def _add_verified(self, user_id, content, *, agent_id, session_id, metadata,
                      timestamp_ms=None, attempts=4, wait_s=2.5):
        """写入 + 确认落库，没落库就重试（真实服务偶发静默丢弃）。

        返回 (task_id, landed)。landed=False 表示重试用尽仍没被服务端索引到——这时
        不抛错（演示不能因为一次服务抖动整场挂掉），而是记进 self.unverified_writes，
        上层可以把它如实标进 trace / 报告，绝不假装成功。
        self.verify_writes=False（离线假服务）时直接写，不做探针。
        """
        if not self.verify_writes:
            task_id = self._add(user_id, content, agent_id=agent_id, session_id=session_id,
                                metadata=metadata, timestamp_ms=timestamp_ms)
            return task_id, True
        task_id = None
        for attempt in range(1, attempts + 1):
            task_id = self._add(user_id, content, agent_id=agent_id, session_id=session_id,
                                metadata=metadata, timestamp_ms=timestamp_ms)
            # 索引有延迟：先给一点时间，再连续探两次
            time.sleep(wait_s)
            for _ in range(2):
                if self._landed(user_id, content, metadata,
                                agent_id=agent_id, session_id=session_id):
                    return task_id, True
                time.sleep(wait_s)
            if attempt < attempts:
                print(f"  [warn] 第 {attempt} 次写入没被索引到，重试：{str(content)[:24]}…")
        print(f"  [warn] {attempts} 次写入都没被索引到，记为未确认：{str(content)[:24]}…")
        self.unverified_writes.append({
            "content": str(content)[:60], "fact_key": metadata.get("fact_key"),
            "write_id": metadata.get("write_id"),
        })
        return task_id, False

    def _search(self, user_id, query, *, top_k, agent_id=None, session_id=None):
        """带 app_id（+可选 agent_id / session_id）服务端过滤的检索，只认文档里支持的 filters 字段。"""
        conditions = [{"app_id": {"eq": self.app_id}}]
        if agent_id:
            conditions.append({"agent_id": {"eq": agent_id}})
        if session_id:
            conditions.append({"session_id": {"eq": session_id}})
        # 文档规定 top_k 取值 1~50，本地放大的候选数也要压回范围内
        top_k = max(1, min(int(top_k), 50))
        hits = self.client.search(user_id, query, top_k=top_k,
                                  filters={"and": conditions})
        # 实测真实服务偶发过滤异常（带 app_id 过滤却返回了别的 app 的命中），
        # 这里客户端再兜一层：命中带了 app_id 且不是本 app 的直接丢弃；没带 app_id 的保留。
        return [h for h in hits if not h.get("app_id") or h.get("app_id") == self.app_id]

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
        """原子落盘：先写同目录临时文件再 os.replace 换名。

        账本是唯一的裁决/遗忘状态载体，直接 open(..., "w") 写一半（Ctrl+C、断电、
        或 3 号可视化进程同时在读）会留下截断的 JSON，下次启动 _load_ledger 直接抛
        JSONDecodeError，整个记忆层起不来。临时文件 + 原子替换可以避免这个问题。
        """
        path = Path(self.ledger_path)
        if path.parent and not path.parent.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.ledger, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def _apply_ledger(self, hits):
        """检索结果过滤。

        四种状态分别处理：
        - 已遗忘（archived）→ 剔除；
        - 重建过（rebuilt_at）→ 重建之前写的记录一律剔除；
        - 已裁决（resolved）→ 只留本轮裁决记录 + 和胜者一致的说法；
        - 未裁决但有两条以上说法（open）→ 只留当前两边的说法，旧轮次的裁决记录、
          已被淘汰的旧说法都不显示（防止同一个事实搜出三条互相打架的说法）。
        """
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
                if hit_time is None or hit_time < self._time_or_min(info["rebuilt_at"]):
                    continue
            entry = self.ledger["conflicts"].get(fact_key) if fact_key else None
            if entry:
                resolved = entry.get("resolved")
                if resolved:
                    # 已裁决：只留本轮裁决记录 + 裁决后写的、与胜者一致的话
                    keep = (self._is_resolution_hit(hit, fact_key)
                            or self._resolution_consistent(hit))
                    if not keep:
                        continue
                elif len(entry.get("claims", [])) >= 2:
                    # 未裁决的多说法：踢掉上一轮已被淘汰的旧说法和旧裁决记录，
                    # 避免同一个事实搜出三条以上互相打架的说法
                    if self._looks_like_resolution(hit, fact_key):
                        continue
                    if self._is_retired_claim(hit, entry):
                        continue
            filtered.append(hit)
        return filtered

    @staticmethod
    def _retired_norms(entry):
        """上一轮已被淘汰、且不在本轮 claims 里的旧说法（归一化后的集合）。"""
        current = {MemoryStore._norm(c.get("claim")) for c in entry.get("claims", [])}
        retired = set()
        for old in entry.get("history", []) or []:
            for c in old.get("claims", []) or []:
                norm = MemoryStore._norm(c.get("claim"))
                if norm and norm not in current:
                    retired.add(norm)
        return retired

    @staticmethod
    def _is_retired_claim(hit, entry):
        """这条命中说的是不是「上一轮已被淘汰」的旧说法。

        重开一轮冲突后，entry.claims 只留新一轮的双方，上一轮的说法都归档在 history。
        那些旧说法在 MemoraX 里还躺着，检索时得挡住。
        """
        retired = MemoryStore._retired_norms(entry)
        return bool(retired) and MemoryStore._claim_of(hit) in retired

    @staticmethod
    def _resolution_consistent(hit):
        meta = MemoryStore._metadata(hit)
        flag = meta.get("resolution_consistent")
        return flag is True or str(flag).lower() == "true"

    @staticmethod
    def _claim_of(hit):
        """取一条命中的规范说法（metadata.claim，没有就退回正文），归一化后返回。"""
        meta = MemoryStore._metadata(hit)
        claim = meta.get("claim")
        if claim is None:
            claim = hit.get("memory", "")
        return MemoryStore._norm(claim)

    @staticmethod
    def _looks_like_resolution(hit, fact_key):
        meta = MemoryStore._metadata(hit)
        if meta.get("resolution") is True or str(meta.get("resolution")).lower() == "true":
            return True
        text = str(hit.get("memory", ""))
        return text.startswith("【裁决】") and fact_key in text

    def _is_resolution_hit(self, hit, fact_key):
        """这条命中是不是该 fact_key「当前这一轮」裁决写下的记录。

        账本 history 里留着上一轮的裁决记录，MemoraX 里那条旧记录也还在；
        靠 written_at == resolved.at 认当前这一条，旧轮次的不算。
        """
        if not self._looks_like_resolution(hit, fact_key):
            return False
        entry = self.ledger["conflicts"].get(fact_key) or {}
        resolved = entry.get("resolved")
        if not resolved:
            return False
        meta = self._metadata(hit)
        if meta.get("written_at") and resolved.get("at"):
            return meta.get("written_at") == resolved.get("at")
        return self._norm(meta.get("claim")) == self._norm(resolved.get("winner"))

    @staticmethod
    def _ts(value):
        """ISO 时间字符串 → 可比较的 datetime（统一成 UTC）。解析不了返回 None。

        服务端 created_at 形如 "2026-11-06T00:00:00Z"，本地 isoformat() 形如
        "2026-12-01T08:00:00+00:00"，直接按字符串比字典序会错位（"+" < "Z"），
        所以凡是要比较时间的地方都先走这里归一化。
        """
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        if not value:
            return None
        text = str(value).strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    @classmethod
    def _time_or_min(cls, value):
        """解析不了的时间当「无穷早」，排序/比较时不会炸，也不会误判为最新。"""
        return cls._ts(value) or _MIN_TIME

    @classmethod
    def _sort_time(cls, hit):
        """排序用时间：优先 metadata.written_at，退回服务端 created_at。返回 datetime 或 None。"""
        meta = cls._metadata(hit)
        return cls._ts(meta.get("written_at") or hit.get("created_at"))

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
