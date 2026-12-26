"""Agent 读写权限网关（呈现层，不改 1 号 `src/memory_store.py`）。

审计 H3 的两个根因在协议层之外：`MemoryStore.can_read` 写好了却没被检索入口强制调用，
`write_private` 也接受任意非空 agent_id。这里用一层很薄的代理把权限收口到所有对外入口：

- **读**：`recall / search_core / search_private / read_handoff` 返回前逐条过 `can_read`；
  交接记录即使被真实服务改写正文、丢了 `domain`，只要 metadata 里还有 `from_agent` /
  `to_agent` / `packet_json` 或正文首行是 `【交接】`，仍按「只能给接手方」判权，
  不会被 `search_core` 混进核心检索。
- **写**：`write_core / write_private / write_handoff` 的 agent_id 必须在三个 Agent 白名单内，
  交接包不能发给自己。

只做判权与过滤，不改 1 号任何存储 / 检索 / 冲突逻辑；`scripts/` 与 `tests/` 直接使用
`MemoryStore`（可信脚本路径）不受影响。
"""

AGENT_IDS = ("researcher", "pm", "writer")


class AclStore:
    """包在 MemoryStore / _RunStore 外面的读写权限网关，其余属性全部透传。"""

    def __init__(self, store, agents=AGENT_IDS):
        self._store = store
        self.agents = tuple(agents)

    def __getattr__(self, name):
        # 没有拦截的方法 / 属性（ledger、ledger_path、app_id、_metadata、handoff_packet、
        # can_read、ns_guard ...）原样透传给底层 store
        return getattr(self._store, name)

    # ---------- 内部：白名单与判权 ----------
    def _agent(self, agent_id):
        aid = str(agent_id if agent_id is not None else "").strip()
        if aid not in self.agents:
            raise ValueError(
                f"未知 Agent：{agent_id!r}（只允许 {', '.join(self.agents)}）")
        return aid

    def _hit_meta(self, hit):
        try:
            meta = self._store._metadata(hit)
        except Exception:  # noqa: BLE001  脏 hit 按「无权限」处理，不抛给调用方
            return {}
        return meta if isinstance(meta, dict) else {}

    @staticmethod
    def _handoff_like(meta, hit):
        """是否交接记录：domain=handoff，或带交接专用 metadata 字段，或正文以【交接】开头。"""
        if meta.get("domain") == "handoff":
            return True
        for key in ("from_agent", "to_agent", "packet_json"):
            if meta.get(key):
                return True
        return str(hit.get("memory") or "").startswith("【交接】")

    def _handoff_target(self, meta, hit):
        if meta.get("to_agent"):
            return meta.get("to_agent")
        try:
            return self._store._handoff_target(hit)
        except Exception:  # noqa: BLE001
            return None

    def _readable(self, aid, hit):
        if not isinstance(hit, dict):
            return False
        meta = self._hit_meta(hit)
        # 交接记录优先按接手方判权：即使 domain 丢了，也不能当成共享核心给所有人读
        if self._handoff_like(meta, hit):
            return self._handoff_target(meta, hit) == aid
        try:
            return bool(self._store.can_read(aid, hit))
        except Exception:  # noqa: BLE001
            return False

    def _readable_hits(self, aid, hits):
        return [hit for hit in (hits or []) if self._readable(aid, hit)]

    # ---------- 读：全部强制判权 ----------
    def recall(self, agent_id, query, *, top_k=5):
        """Agent 的三类记忆入口：core / handoff / private 逐条按 can_read 过滤。"""
        aid = self._agent(agent_id)
        out = self._store.recall(aid, query, top_k=top_k)
        if not isinstance(out, dict):
            return out
        return {
            "agent_id": out.get("agent_id", aid),
            "query": out.get("query", query),
            "core": self._readable_hits(aid, out.get("core")),
            "handoff": self._readable_hits(aid, out.get("handoff")),
            "private": self._readable_hits(aid, out.get("private")),
        }

    def search_core(self, query, *, top_k=5, agent_id=None, session_id=None, reader=None):
        """核心检索：顺手剔除「丢了 domain 的交接记录」；给 reader 时再逐条过 can_read。"""
        reader_id = self._agent(reader) if reader is not None else None
        hits = self._store.search_core(query, top_k=top_k, agent_id=agent_id,
                                       session_id=session_id)
        out = []
        for hit in hits or []:
            if self._handoff_like(self._hit_meta(hit), hit):
                continue
            if reader_id is not None and not self._readable(reader_id, hit):
                continue
            out.append(hit)
        return out

    def search_private(self, agent_id, query, *, top_k=5):
        aid = self._agent(agent_id)
        hits = self._store.search_private(aid, query, top_k=top_k)
        return self._readable_hits(aid, hits)

    def read_handoff(self, to_agent, *, top_k=3, latest_per_direction=True):
        aid = self._agent(to_agent)
        hits = self._store.read_handoff(aid, top_k=top_k,
                                        latest_per_direction=latest_per_direction)
        return self._readable_hits(aid, hits)

    # ---------- 写：agent_id 必须在白名单内 ----------
    def write_core(self, content, *, agent_id, session_id, fact_key=None, source=None,
                   claim=None, check_conflict=True, timestamp_ms=None, origin=None):
        aid = self._agent(agent_id)
        return self._store.write_core(
            content, agent_id=aid, session_id=session_id, fact_key=fact_key, source=source,
            claim=claim, check_conflict=check_conflict, timestamp_ms=timestamp_ms, origin=origin)

    def write_private(self, agent_id, content, *, session_id, timestamp_ms=None, origin=None):
        aid = self._agent(agent_id)
        return self._store.write_private(
            aid, content, session_id=session_id, timestamp_ms=timestamp_ms, origin=origin)

    def write_handoff(self, *, from_agent, to_agent, session_id, packet, timestamp_ms=None,
                      origin=None):
        src = self._agent(from_agent)
        dst = self._agent(to_agent)
        if src == dst:
            raise ValueError("交接包的 from_agent 与 to_agent 不能是同一个 Agent")
        return self._store.write_handoff(
            from_agent=src, to_agent=dst, session_id=session_id, packet=packet,
            timestamp_ms=timestamp_ms, origin=origin)


def redact_private_payload(obj):
    """HTTP 默认视图：裁掉私有草稿与定向交接包的正文，只留计数 / 结构元数据。

    深拷贝式重建，不改调用方（服务层缓存）的对象；只处理状态 JSON 里放正文的几处：
    - `private[*].items[*].text` → 移除，保留 id / written_at / origin / preset / chars；
    - `handoffs[*].text` / `packet` → 移除正文与压缩包结构，保留 from / to / cites 等；
    - `timeline` 里 kind=private 的标签 → 固定占位，避免截断文案漏出草稿内容。
    """
    if isinstance(obj, list):
        return [redact_private_payload(x) for x in obj]
    if not isinstance(obj, dict):
        return obj

    out = {k: redact_private_payload(v) for k, v in obj.items()}

    priv = obj.get("private")
    if isinstance(priv, dict):
        new_priv = {}
        for aid, info in priv.items():
            if not isinstance(info, dict):
                new_priv[aid] = info
                continue
            info2 = dict(info)
            items = []
            for item in info.get("items") or []:
                if not isinstance(item, dict):
                    items.append(item)
                    continue
                item2 = dict(item)
                text = item2.pop("text", "") or ""
                item2["chars"] = len(str(text))
                item2["redacted"] = True
                items.append(item2)
            info2["items"] = items
            new_priv[aid] = info2
        out["private"] = new_priv

    handoffs = obj.get("handoffs")
    if isinstance(handoffs, list):
        new_handoffs = []
        for h in handoffs:
            if not isinstance(h, dict):
                new_handoffs.append(h)
                continue
            h2 = dict(h)
            text = h2.pop("text", "") or ""
            h2["chars"] = len(str(text))
            h2["packet"] = None
            h2["redacted"] = True
            new_handoffs.append(h2)
        out["handoffs"] = new_handoffs

    timeline = obj.get("timeline")
    if isinstance(timeline, list):
        new_timeline = []
        for it in timeline:
            if isinstance(it, dict) and it.get("kind") == "private":
                it2 = dict(it)
                it2["label"] = "私有草稿"
                it2["redacted"] = True
                new_timeline.append(it2)
            else:
                new_timeline.append(it)
        out["timeline"] = new_timeline

    return out
