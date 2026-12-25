"""离线假 MemoraX：按开发者文档 v0.1.0 的行为建模，只在 --dry-run / 离线测试里用。

故意做得很「严」，用来提前抓出违反接口约定的调用：
- add_and_wait 的签名只有文档里有的参数（没有 mem_type，多传就 TypeError）；
- timestamp_ms 只接受 13 位毫秒整数或 -1；
- search 只认文档支持的 filters 字段（app_id / agent_id / session_id），不认自定义 metadata 键；
- search 的 top_k 必须落在文档规定的 1~50；
- 返回条数不做 top_k 截断（文档说 top_k 是每路召回数、两路合计最多 2*top_k），
  由协议层自己截断；排序按「关键词重合度」粗排（假服务没有向量，只能近似语义检索）。

注意：它只用于离线验证流程，不参与真实演示。真服务上跑请用 scripts/smoke_test.py。
"""

import copy

from .memory_store import abs_time, iso_from_ms


class FakeMemorax:
    def __init__(self):
        self.mems = []
        self.calls = []
        self.n = 0

    def add_and_wait(self, user_id, content, *, agent_id, session_id, app_id,
                     timestamp_ms=None, metadata=None, mode="default", content_type="work"):
        if timestamp_ms is not None:
            # 文档：timestamp 是 13 位 Unix 毫秒（或 -1）
            assert isinstance(timestamp_ms, int) and (
                timestamp_ms == -1 or 10**12 <= timestamp_ms < 10**13), \
                f"timestamp_ms 不合法: {timestamp_ms}"
        self.n += 1
        # 文档：请求级 timestamp 写入的是 event_created_at 元数据；created_at 是服务端
        # 记录创建时间（当前时间）。预置历史按事件时间排序，所以协议层读 written_at /
        # event_created_at，不能假设 created_at 会落在过去。
        now = abs_time()
        event_at = iso_from_ms(timestamp_ms) if timestamp_ms and timestamp_ms > 0 else now
        meta = copy.deepcopy(metadata or {})
        if timestamp_ms is not None and timestamp_ms > 0:
            meta.setdefault("event_created_at", event_at)
        self.mems.append({
            "id": f"m{self.n}", "user_id": user_id, "memory": content,
            "agent_id": agent_id, "app_id": app_id, "session_id": session_id,
            "content_type": "dialogue", "categories": [],
            "metadata": meta, "created_at": now,
            "updated_at": now, "timestamp_ms": timestamp_ms,
        })
        self.calls.append(("add", user_id))
        return f"task-{self.n}"

    def search(self, user_id, query, *, top_k=5, mode="fast", output_mode="summary", filters=None):
        # 文档：top_k 取值 1~50，越界服务端会 422
        assert 1 <= top_k <= 50, f"top_k 越界: {top_k}"
        self.calls.append(("search", user_id, top_k, filters))
        out = [m for m in self.mems if m["user_id"] == user_id]
        for cond in (filters or {}).get("and", []):
            for field in ("app_id", "agent_id", "session_id"):
                if field in cond:
                    out = [m for m in out if m[field] == cond[field]["eq"]]
        hits = []
        for m in out:
            hit = {k: copy.deepcopy(v) for k, v in m.items() if k != "timestamp_ms"}
            hit["score"] = self._score(query, m["memory"])
            hit["score_details"] = {"keyword_overlap": hit["score"]}
            hits.append(hit)
        hits.sort(key=lambda h: (h["score"], h["created_at"]), reverse=True)
        return hits

    @staticmethod
    def _score(query, text):
        q = {ch for ch in str(query).lower() if ch.strip() and ch not in "，。：；、？！,.?:;!?"}
        if not q:
            return 0.0
        return round(len(q & set(str(text).lower())) / len(q), 4)
