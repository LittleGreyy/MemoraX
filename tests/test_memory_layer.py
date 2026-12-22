"""记忆层离线测试：不连真实 MemoraX，用一个按开发者文档 v0.1.0 建模的假服务。

运行：python -m unittest tests.test_memory_layer -v
假服务故意做得很"严"：
- add 的签名只有文档里有的参数（没有 mem_type，多传就 TypeError）
- search 只认文档支持的 filters 字段（app_id / agent_id / session_id），不认 metadata 键
- 返回条数不做 top_k 截断（文档说 top_k 是每路召回数、两路合计可达 2*top_k）
"""

import copy
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.memory_store import MemoryStore, HANDOFF_FIELDS, abs_time  # noqa: E402


class FakeMemorax:
    def __init__(self):
        self.mems = []
        self.calls = []
        self.n = 0

    def add_and_wait(self, user_id, content, *, agent_id, session_id, app_id,
                     timestamp_ms=None, metadata=None, mode="default", content_type="work"):
        self.n += 1
        self.mems.append({
            "id": f"m{self.n}", "user_id": user_id, "memory": content,
            "agent_id": agent_id, "app_id": app_id, "session_id": session_id,
            "metadata": copy.deepcopy(metadata or {}), "created_at": abs_time(),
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
        return copy.deepcopy(out)


def make_packet(**kw):
    packet = {f: f"<{f}>" for f in HANDOFF_FIELDS}
    packet.update(kw)
    return packet


class MemoryLayerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.ledger = os.path.join(self.tmp, "conflict_ledger.json")
        self.fake = FakeMemorax()
        self.store = MemoryStore(client=self.fake, ledger_path=self.ledger)
        self.store.write_core("用户痛点是教材太贵，预算 3000 元", agent_id="researcher",
                              session_id="s1", fact_key="budget", source="访谈1", claim="3000")
        self.store.write_core("目标用户是本校大二学生", agent_id="researcher",
                              session_id="s1", fact_key="users", source="访谈1", claim="大二学生")
        self.store.write_private("researcher", "草稿：张三说二手书 8 折", session_id="s1")
        self.store.write_handoff(from_agent="researcher", to_agent="pm", session_id="s1",
                                 packet=make_packet(task="调研交接"))

    # ---- 域隔离 ----
    def test_search_core_never_returns_handoff_or_private(self):
        hits = self.store.search_core("预算", top_k=10)
        self.assertTrue(hits)
        self.assertEqual({self.store._domain(h) for h in hits}, {"core"})

    def test_search_core_respects_top_k(self):
        hits = self.store.search_core("预算", top_k=1)
        self.assertEqual(len(hits), 1)

    def test_search_uses_documented_filters_only(self):
        self.store.search_core("预算")
        _, user_id, top_k, filters = self.fake.calls[-1]
        self.assertEqual(user_id, "t7-shared")
        self.assertEqual(filters, {"and": [{"app_id": {"eq": "t7-agent-memory"}}]})
        self.assertTrue(1 <= top_k <= 50)

    def test_detect_conflict_keeps_candidate_top_k_in_documented_range(self):
        self.store.detect_conflict("budget", "8000", top_k=40)  # 本地会放大到 80，必须压回 50
        _, _, top_k, _ = self.fake.calls[-1]
        self.assertEqual(top_k, 50)

    def test_private_domain_isolated(self):
        self.assertEqual(len(self.store.search_private("researcher", "草稿")), 1)
        self.assertEqual(len(self.store.search_private("pm", "草稿")), 0)

    def test_read_handoff_only_for_target(self):
        hits = self.store.read_handoff("pm")
        self.assertEqual(len(hits), 1)
        self.assertIn("调研交接", hits[0]["memory"])
        self.assertEqual(self.store.read_handoff("writer"), [])

    def test_write_handoff_validates_fields(self):
        with self.assertRaises(ValueError):
            self.store.write_handoff(from_agent="pm", to_agent="writer",
                                     session_id="s1", packet={"task": "缺字段"})

    # ---- 冲突 ----
    def test_detect_conflict(self):
        # 已有 budget=3000，新说法 8000 应该检出旧说法
        others = self.store.detect_conflict("budget", "8000")
        self.assertEqual([h["metadata"]["claim"] for h in others], ["3000"])
        # 同一说法不算冲突（忽略空白差异）
        self.assertEqual(self.store.detect_conflict("budget", " 3000 "), [])
        # 两条同 fact_key 的不同说法才叫冲突；不同 fact_key 不串台
        self.assertEqual(self.store.detect_conflict("nope", "8000"), [])

    def test_resolve_writes_superseding_record_and_filters_old(self):
        self.store.record_conflict(fact_key="budget", claim="3000", source="访谈1", agent_id="researcher")
        self.store.record_conflict(fact_key="budget", claim="8000", source="访谈2", agent_id="pm")
        entry = self.store.resolve_conflict(fact_key="budget", winner_index=0, resolver="pm",
                                            reason="样本量更大", session_id="s1")
        self.assertEqual(entry["resolved"]["supersedes"], "budget")
        self.assertIsNotNone(entry["resolved"]["resolution_task_id"])
        # 新记录写进了共享核心记忆并带 supersedes
        new_meta = self.fake.mems[-1]["metadata"]
        self.assertEqual(new_meta["supersedes"], "budget")
        self.assertTrue(new_meta["resolution"])
        # 裁决后检索：旧说法被屏蔽，只剩裁决记录
        hits = self.store.search_core("预算", top_k=10)
        budget_hits = [h for h in hits if h["metadata"].get("fact_key") == "budget"]
        self.assertTrue(budget_hits)
        self.assertTrue(all(self.store._is_resolution_hit(h, "budget") for h in budget_hits))
        # 已裁决的不再重复报冲突
        self.assertEqual(self.store.detect_conflict("budget", "8000"), [])

    def test_resolve_requires_two_claims(self):
        with self.assertRaises(ValueError):
            self.store.resolve_conflict(fact_key="nope", winner_index=0, resolver="pm", reason="x")

    # ---- 遗忘与容量 ----
    def test_forget_hides_from_search(self):
        self.store.forget("users", reason="测试")
        self.assertTrue(self.store.is_archived("users"))
        keys = [h["metadata"].get("fact_key") for h in self.store.search_core("用户", top_k=10)]
        self.assertNotIn("users", keys)

    def test_capacity_evicts_oldest(self):
        for i in range(4):
            self.store.write_core(f"事实 {i}", agent_id="writer", session_id="s1",
                                  fact_key=f"f{i}", claim=f"c{i}")
        evicted = self.store.enforce_capacity(max_facts=3)
        # 现有 6 条可见事实（budget/users + f0..f3），上限 3 → 淘汰最旧 3 条
        self.assertEqual(evicted, ["budget", "users", "f0"])

    # ---- 账本持久化 ----
    def test_ledger_persists_and_loads_legacy_shape(self):
        self.store.record_conflict(fact_key="budget", claim="3000", source="a", agent_id="r")
        reloaded = MemoryStore(client=self.fake, ledger_path=self.ledger)
        self.assertIn("budget", reloaded.ledger["conflicts"])

        legacy_path = os.path.join(self.tmp, "legacy.json")
        with open(legacy_path, "w", encoding="utf-8") as f:
            json.dump({"budget": {"claims": [{"claim": "a"}, {"claim": "b"}], "resolved": None}}, f)
        legacy = MemoryStore(client=self.fake, ledger_path=legacy_path)
        self.assertIn("budget", legacy.ledger["conflicts"])
        self.assertEqual(legacy.ledger["archived"], {})


if __name__ == "__main__":
    unittest.main()
