"""记忆层离线测试：不连真实 MemoraX，用一个按开发者文档 v0.1.0 建模的假服务。

运行：python -m unittest tests.test_memory_layer -v
假服务（src/fake_memorax.py）故意做得很"严"：
- add 的签名只有文档里有的参数（没有 mem_type，多传就 TypeError）
- search 只认文档支持的 filters 字段（app_id / agent_id / session_id），不认 metadata 键
- 返回条数不做 top_k 截断（文档说 top_k 是每路召回数、两路合计可达 2*top_k）
"""

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.memory_store import (MemoryStore, HANDOFF_FIELDS, SHARED_USER,  # noqa: E402
                               abs_time, iso_from_ms)
from src.fake_memorax import FakeMemorax  # noqa: E402
from src.memorax_client import MemoraxClient  # noqa: E402


class _Resp:
    """最小化的 urlopen 响应对象（支持 with 和 read）。"""

    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def make_packet(**kw):
    packet = {f: f"<{f}>" for f in HANDOFF_FIELDS}
    packet.update(kw)
    return packet


class FailingMemorax(FakeMemorax):
    """前 fail_times 次写入直接抛错，用来验证写入失败时账本不留半截状态。"""

    def __init__(self, fail_times=1):
        super().__init__()
        self.fail_times = fail_times

    def add_and_wait(self, *args, **kwargs):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("模拟 MemoraX 写入失败")
        return super().add_and_wait(*args, **kwargs)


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
        self.assertEqual(user_id, SHARED_USER)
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
        with self.assertRaises(ValueError):
            self.store.write_handoff(from_agent="pm", to_agent="", session_id="s1",
                                     packet=make_packet())
        with self.assertRaises(ValueError):
            self.store.write_handoff(from_agent="pm", to_agent="writer", session_id="s1",
                                     packet=None)

    def test_read_handoff_keeps_latest_per_direction(self):
        """同一方向重复写交接包（网络重试/重跑），接手方只继承最新一份。"""
        self.store.write_handoff(from_agent="researcher", to_agent="pm", session_id="s2",
                                 packet=make_packet(task="调研交接·更新版"))
        hits = self.store.read_handoff("pm", top_k=3)
        self.assertEqual(len(hits), 1)
        self.assertIn("更新版", hits[0]["memory"])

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

    # ---- 1 号补齐：自动冲突登记 / 账本视图 / 权限 / 按 session 检索 ----
    def test_write_core_auto_detects_and_records_conflict(self):
        self.assertIsNone(self.store.last_conflict)
        # 已有 budget=3000；新写 budget=8000 应自动登记两边说法
        self.store.write_core("预算其实是 8000 元，包含印刷费", agent_id="pm",
                              session_id="s2", fact_key="budget", source="评审会",
                              claim="8000")
        entry = self.store.last_conflict
        self.assertIsNotNone(entry)
        self.assertEqual({c["claim"] for c in entry["claims"]}, {"3000", "8000"})
        self.assertEqual({c["agent_id"] for c in entry["claims"]}, {"researcher", "pm"})
        self.assertIsNone(entry["resolved"])
        # 两边都保留，没合并；同一说法重复写入不再登记
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", claim="8000", check_conflict=False)
        self.assertEqual(len(self.store.get_conflict("budget")["claims"]), 2)

    def test_write_core_same_claim_no_conflict(self):
        self.store.write_core("预算 3000 元（确认）", agent_id="pm", session_id="s2",
                              fact_key="budget", claim=" 3000 ")
        self.assertIsNone(self.store.last_conflict)
        self.assertIsNone(self.store.get_conflict("budget"))

    def test_write_core_without_fact_key_or_check_flag(self):
        self.store.write_core("随手记一条", agent_id="writer", session_id="s2")
        self.assertIsNone(self.store.last_conflict)
        self.store.write_core("历史档案", agent_id="writer", session_id="s2",
                              fact_key="budget", claim="9999", check_conflict=False)
        self.assertIsNone(self.store.last_conflict)
        self.assertIsNone(self.store.get_conflict("budget"))

    def test_recall_returns_three_readable_domains(self):
        result = self.store.recall("pm", "预算 交接 草稿", top_k=5)
        self.assertEqual(set(result), {"agent_id", "query", "core", "handoff", "private"})
        self.assertEqual(result["agent_id"], "pm")
        self.assertTrue(result["core"])
        self.assertEqual({self.store._domain(h) for h in result["core"]}, {"core"})
        self.assertEqual(len(result["handoff"]), 1)      # 发给 pm 的交接包
        self.assertEqual(result["private"], [])          # pm 自己没写过私有记忆
        # 接手方是 researcher 时读不到发给 pm 的交接包
        other = self.store.recall("researcher", "预算", top_k=5)
        self.assertEqual(other["handoff"], [])
        self.assertTrue(other["private"])

    def test_search_core_filters_by_session(self):
        self.store.write_core("另一个会话里的预算 3000", agent_id="researcher",
                              session_id="s9", fact_key="budget_s9", claim="3000")
        hits = self.store.search_core("预算", top_k=10, session_id="s9")
        self.assertTrue(hits)
        self.assertTrue(all(h["session_id"] == "s9" for h in hits))
        _, _, top_k, filters = self.fake.calls[-1]
        self.assertIn({"session_id": {"eq": "s9"}}, filters["and"])
        self.assertTrue(1 <= top_k <= 50)

    def test_can_read_permissions(self):
        core = self.store.search_core("预算", top_k=1)[0]
        handoff_hit = self.store.read_handoff("pm")[0]
        priv = self.store.search_private("researcher", "草稿")[0]
        self.assertTrue(self.store.can_read("writer", core))
        self.assertTrue(self.store.can_read("pm", handoff_hit))
        self.assertFalse(self.store.can_read("writer", handoff_hit))
        self.assertTrue(self.store.can_read("researcher", priv))
        self.assertFalse(self.store.can_read("pm", priv))

    def test_resolve_keeps_other_facts_visible(self):
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        entry = self.store.get_conflict("budget")
        self.assertEqual(len(entry["claims"]), 2)
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        hits = self.store.search_core("用户 预算", top_k=10)
        keys = {self.store._metadata(h).get("fact_key") for h in hits}
        self.assertIn("users", keys)        # 别的事实照常可见
        budget_hits = [h for h in hits if self.store._metadata(h).get("fact_key") == "budget"]
        self.assertTrue(budget_hits)
        self.assertTrue(all(self.store._is_resolution_hit(h, "budget") for h in budget_hits))
        self.assertIn("8000", budget_hits[0]["memory"])

    def test_list_facts_and_snapshot_are_read_only_views(self):
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        facts = {f["fact_key"]: f for f in self.store.list_facts()}
        self.assertEqual(facts["budget"]["status"], "conflict")
        self.assertEqual(len(facts["budget"]["claims"]), 2)
        self.assertEqual(facts["users"]["status"], "active")
        snap = self.store.ledger_snapshot()
        self.assertEqual(snap["summary"]["facts_count"], 2)
        self.assertEqual(snap["summary"]["open_conflicts"], 1)
        self.assertEqual(snap["summary"]["resolved_conflicts"], 0)
        self.assertEqual(snap["summary"]["capacity"], 30)
        self.assertEqual(snap["summary"]["remaining_capacity"], 28)
        # 改快照不影响账本
        snap["conflicts"]["budget"]["claims"].clear()
        snap["summary"]["facts_count"] = 999
        self.assertEqual(len(self.store.get_conflict("budget")["claims"]), 2)
        self.assertEqual({f["fact_key"] for f in self.store.list_facts()}, {"budget", "users"})
        self.assertEqual(self.store.ledger_snapshot()["summary"]["facts_count"], 2)
        # 裁决后状态与统计跟着变
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        facts = {f["fact_key"]: f for f in self.store.list_facts()}
        self.assertEqual(facts["budget"]["status"], "resolved")
        self.assertEqual(facts["budget"]["claim"], "8000")
        self.assertEqual(facts["budget"]["resolver"], "pm")
        snap = self.store.ledger_snapshot()
        self.assertEqual(snap["summary"]["open_conflicts"], 0)
        self.assertEqual(snap["summary"]["resolved_conflicts"], 1)
        # 遗忘后 list_facts 剔除，archived 计数 +1
        self.store.forget("users", reason="测试")
        self.assertNotIn("users", {f["fact_key"] for f in self.store.list_facts()})
        self.assertEqual(self.store.ledger_snapshot()["summary"]["archived_count"], 1)

    def test_forget_then_rewrite_is_not_conflict_and_visible(self):
        self.store.forget("budget", reason="重新确认")
        # 遗忘后重新写入同 fact_key 的不同说法：按新建处理，不报冲突，并恢复可见
        self.store.write_core("预算改为 5000 元", agent_id="pm", session_id="s3",
                              fact_key="budget", source="复盘会", claim="5000")
        self.assertIsNone(self.store.last_conflict)
        self.assertFalse(self.store.is_archived("budget"))
        # 重建前的旧说法（MemoraX 里那条 3000 还在）被 rebuilt_at 屏蔽；只看到重建后的新事实
        hits = [h for h in self.store.search_core("预算", top_k=10)
                if self.store._metadata(h).get("fact_key") == "budget"]
        self.assertEqual([h["memory"] for h in hits], ["预算改为 5000 元"])
        facts = {f["fact_key"]: f for f in self.store.list_facts()}
        self.assertEqual(facts["budget"]["claim"], "5000")

    def test_forget_after_resolved_then_rewrite_drops_old_resolution(self):
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        self.store.forget("budget", reason="整个作废")
        self.store.write_core("按新口径预算 6000 元", agent_id="pm", session_id="s3",
                              fact_key="budget", source="复盘会", claim="6000")
        self.assertIsNone(self.store.last_conflict)
        hits = [h for h in self.store.search_core("预算", top_k=10)
                if self.store._metadata(h).get("fact_key") == "budget"]
        # 旧的裁决记录（2026 之前写的）也被屏蔽，只留重建后的
        self.assertEqual([h["memory"] for h in hits], ["按新口径预算 6000 元"])
        entry = self.store.get_conflict("budget")
        self.assertIsNone(entry["resolved"])
        self.assertEqual(entry["history"][-1]["reason"], "forgotten_then_rewritten")
        # 重建后出现的新冲突可以正常登记和裁决
        self.store.write_core("财务说只有 4000", agent_id="writer", session_id="s4",
                              fact_key="budget", source="财务", claim="4000")
        self.assertIsNotNone(self.store.last_conflict)
        self.assertEqual({c["claim"] for c in self.store.last_conflict["claims"]}, {"6000", "4000"})

    def test_ledger_snapshot_reloads_from_disk(self):
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        reloaded = MemoryStore(client=self.fake, ledger_path=self.ledger)
        snap = reloaded.ledger_snapshot()
        self.assertEqual(snap["summary"]["open_conflicts"], 1)
        self.assertEqual(len(reloaded.get_conflict("budget")["claims"]), 2)
        self.assertTrue(reloaded.list_facts())

    # ---- 1 号补齐：时间戳 / 裁决后新说法 / 预置声明 / 独立 app_id ----
    def test_write_core_passes_timestamp_and_uses_it_for_written_at(self):
        ts = 1796112000000  # 2026-12-01 08:00 UTC
        self.store.write_core("去年调研：学生最想要的是省钱", agent_id="researcher",
                              session_id="s0", fact_key="old_note", claim="old_note",
                              check_conflict=False, timestamp_ms=ts)
        mem = self.fake.mems[-1]
        self.assertEqual(mem["timestamp_ms"], ts)
        self.assertEqual(mem["metadata"]["written_at"], iso_from_ms(ts))
        # 假服务按文档建模：请求级 timestamp 进 event_created_at，created_at 是服务端当前时间
        self.assertEqual(mem["metadata"]["event_created_at"], iso_from_ms(ts))
        self.assertNotEqual(mem["created_at"], iso_from_ms(ts))
        # 不传还是当前时间，Fake 收到 None
        self.store.write_core("现在的事实", agent_id="researcher", session_id="s1",
                              fact_key="now_note", claim="now_note", check_conflict=False)
        self.assertIsNone(self.fake.mems[-1]["timestamp_ms"])
        # 私有域、交接包也能带过去时间
        self.store.write_private("researcher", "旧草稿", session_id="s0", timestamp_ms=ts)
        self.assertEqual(self.fake.mems[-1]["timestamp_ms"], ts)
        self.store.write_handoff(from_agent="researcher", to_agent="pm", session_id="s0",
                                 packet=make_packet(task="旧交接"), timestamp_ms=ts)
        self.assertEqual(self.fake.mems[-1]["timestamp_ms"], ts)

    def test_after_resolution_same_claim_stays_visible(self):
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        # 裁决后 pm 又按胜者说法写了一遍同样的结论：不算冲突，照常可见
        self.store.write_core("评审会确认预算 8000 元", agent_id="pm", session_id="s3",
                              fact_key="budget", source="评审会", claim="8000")
        self.assertIsNone(self.store.last_conflict)
        hits = self.store.search_core("预算", top_k=10)
        budget_hits = [h for h in hits if h["metadata"].get("fact_key") == "budget"]
        self.assertTrue(any(h["memory"] == "评审会确认预算 8000 元" for h in budget_hits))

    def test_after_resolution_new_disagreement_reopens_conflict(self):
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        # 裁决后财务又说只有 5000：不能假装没看见，重新开一轮冲突，上一轮留档 history
        self.store.write_core("财务口径预算只有 5000 元", agent_id="writer", session_id="s4",
                              fact_key="budget", source="财务访谈", claim="5000")
        entry = self.store.last_conflict
        self.assertIsNotNone(entry)
        self.assertIsNone(entry["resolved"])
        self.assertEqual(len(entry.get("history", [])), 1)
        self.assertEqual(entry["history"][0]["resolved"]["winner"], "8000")
        claims = {c["claim"] for c in entry["claims"]}
        self.assertEqual(claims, {"8000", "5000"})
        # 新一轮裁决可以采纳 5000
        entry = self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                            reason="财务数据为准", session_id="s4")
        self.assertEqual(entry["resolved"]["winner"], "5000")
        self.assertEqual(len(entry["history"]), 1)

    def test_reopened_conflict_hides_retired_claims_and_old_resolution(self):
        """重开一轮后，上一轮被淘汰的说法和旧裁决记录不能再出现在检索里。"""
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        self.store.write_core("财务口径预算只有 5000 元", agent_id="writer", session_id="s4",
                              fact_key="budget", source="财务访谈", claim="5000")
        texts = [h["memory"] for h in self.store.search_core("预算", top_k=10)
                 if self.store._metadata(h).get("fact_key") == "budget"]
        # 本轮两边（8000 / 5000）都在；上一轮的 3000 和旧裁决记录都不在
        self.assertEqual(set(texts), {"预算 8000 元", "财务口径预算只有 5000 元"})
        # 再写第三条不同说法：不能把上一轮退休的 3000 又拉回本轮 claims
        self.store.write_core("财务改口预算 4500 元", agent_id="writer", session_id="s5",
                              fact_key="budget", source="财务访谈", claim="4500")
        claims = {c["claim"] for c in self.store.get_conflict("budget")["claims"]}
        self.assertNotIn("3000", claims)
        texts = [h["memory"] for h in self.store.search_core("预算", top_k=10)
                 if self.store._metadata(h).get("fact_key") == "budget"]
        self.assertFalse(any("3000" in t for t in texts), texts)

    def test_record_conflict_after_resolution_reopens(self):
        """手动 record_conflict 登记了与裁决相反的说法，也要重开一轮而不是被吞掉。"""
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        entry = self.store.record_conflict(fact_key="budget", claim="3000",
                                           source="财务部", agent_id="writer")
        self.assertIsNone(entry["resolved"])
        self.assertEqual({c["claim"] for c in entry["claims"]}, {"8000", "3000"})
        self.assertEqual(len(entry["history"]), 1)
        # 与胜者一致的说法只去重，不会重开
        entry2 = self.store.record_conflict(fact_key="budget", claim="3000",
                                            source="财务部", agent_id="writer")
        self.assertEqual(len(entry2["claims"]), 2)

    def test_preset_mark_survives_live_conflict_and_resolution(self):
        """预置历史里的 fact_key 被现场改写后，list_facts 仍要标 preset=True（答辩要如实区分）。"""
        self.store.write_core("调研结论：预算 3000 元", agent_id="researcher", session_id="s0",
                              fact_key="seed_fact", source="预置剧本", claim="3000",
                              check_conflict=False, origin="preset:demo-history-v1")
        self.store.mark_seeded("demo", "seed_fact")
        self.assertTrue([f for f in self.store.list_facts()
                         if f["fact_key"] == "seed_fact"][0]["preset"])
        # 现场（pm）写了一条不同说法 → 冲突
        self.store.write_core("评审后预算 8000 元", agent_id="pm", session_id="s1",
                              fact_key="seed_fact", source="现场评审会", claim="8000")
        self.assertTrue([f for f in self.store.list_facts()
                         if f["fact_key"] == "seed_fact"][0]["preset"])
        # 裁决后仍然标 preset
        entry = self.store.get_conflict("seed_fact")
        idx = next(i for i, c in enumerate(entry["claims"]) if c["claim"] == "8000")
        self.store.resolve_conflict(fact_key="seed_fact", winner_index=idx, resolver="pm",
                                    reason="评审会拍板", session_id="s1")
        fact = [f for f in self.store.list_facts() if f["fact_key"] == "seed_fact"][0]
        self.assertTrue(fact["preset"])
        self.assertEqual(fact["status"], "resolved")

    def test_seeded_declaration(self):
        self.store.mark_seeded("history", "budget")
        self.store.mark_seeded("history", "budget")  # 去重
        self.store.mark_seeded("history", "users")
        self.assertTrue(self.store.is_seeded("budget"))
        self.assertTrue(self.store.is_seeded("budget", "history"))
        self.assertFalse(self.store.is_seeded("budget", "other"))
        self.assertFalse(self.store.is_seeded("nope"))
        snap = self.store.ledger_snapshot()
        self.assertEqual(snap["seeded"], {"history": ["budget", "users"]})
        self.assertEqual(snap["summary"]["seeded_count"], 2)
        reloaded = MemoryStore(client=self.fake, ledger_path=self.ledger)
        self.assertTrue(reloaded.is_seeded("users"))

    def test_rebuild_shield_survives_reopened_conflict(self):
        """遗忘→重建→又重开冲突：rebuilt_at 遮挡标记不能被覆盖丢掉。

        这是 1 号自查抓到的真 bug：write_core 写 facts[fact_key] 时整块覆盖，
        非重建分支没继承 rebuilt_at，于是重建前的旧记忆（含旧裁决）会重新冒出来。
        """
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        self.store.forget("budget", reason="整个作废")
        self.store.write_core("按新口径预算 6000 元", agent_id="pm", session_id="s3",
                              fact_key="budget", source="复盘会", claim="6000")
        rebuilt_at = self.store.ledger["facts"]["budget"]["rebuilt_at"]
        # 重建后出现新冲突 → 重开一轮（走的是「非重建」写入分支）
        self.store.write_core("财务说只有 4000", agent_id="writer", session_id="s4",
                              fact_key="budget", source="财务", claim="4000")
        self.assertEqual(self.store.ledger["facts"]["budget"].get("rebuilt_at"), rebuilt_at,
                         "重开冲突后 rebuilt_at 必须还在")
        # 重建前的旧记忆仍然被屏蔽：只剩重建那条 + 新说法那条
        texts = [h["memory"] for h in self.store.search_core("预算", top_k=10)
                 if self.store._metadata(h).get("fact_key") == "budget"]
        self.assertNotIn("预算 8000 元", texts)
        self.assertIn("按新口径预算 6000 元", texts)
        self.assertIn("财务说只有 4000", texts)

    def test_time_compare_handles_z_and_offset_formats(self):
        """服务端 created_at 是 ...Z，本地 isoformat 是 +00:00，两种格式必须能正确比较。"""
        ts = 1796112000000  # 2026-12-01 08:00 UTC
        self.store.write_core("预置旧事实", agent_id="researcher", session_id="s0",
                              fact_key="zfmt", claim="zfmt", check_conflict=False,
                              timestamp_ms=ts)
        ts_later = ts + 86_400_000  # 晚一天
        self.store.write_core("预置新事实", agent_id="researcher", session_id="s0",
                              fact_key="zfmt2", claim="zfmt2", check_conflict=False,
                              timestamp_ms=ts_later)
        # 手动塞一条 Z 结尾的 created_at 命中，模拟服务端原样返回
        hit_z = {"memory": "服务端格式的一条", "created_at": "2026-12-01T08:00:00Z",
                 "metadata": {"fact_key": "zfmt"}}
        hit_off = {"memory": "本地格式的一条", "created_at": "2026-12-02T08:00:00+00:00",
                   "metadata": {"fact_key": "zfmt2"}}
        self.assertLess(self.store._ts(hit_z["created_at"]),
                        self.store._ts(hit_off["created_at"]),
                        "Z 结尾和 +00:00 结尾要能正确比大小")
        # list_facts 按时间升序：早写入的在前，两种格式混着也不能乱
        keys = [f["fact_key"] for f in self.store.list_facts()
                if f["fact_key"] in ("zfmt", "zfmt2")]
        self.assertEqual(keys, ["zfmt", "zfmt2"])
        # 解析不了的时间当「无穷早」，不会炸也不会被当成最新
        self.assertIsNone(self.store._ts("不是时间"))
        self.assertLess(self.store._ts("不是时间") or self.store._time_or_min(None),
                        self.store._ts("2026-12-01T08:00:00Z"))

    def test_resolution_record_carries_winner_source(self):
        """裁决记录要带上胜者说法的出处（source / proposer），否则展示层只能标「未注明」。"""
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        meta = self.fake.mems[-1]["metadata"]
        self.assertEqual(meta["source"], "评审会")
        self.assertEqual(meta["proposer"], "pm")
        # 胜者没有 source 时兜底成「冲突裁决」，不能是空
        self.store.record_conflict(fact_key="budget2", claim="a", source="", agent_id="r")
        self.store.record_conflict(fact_key="budget2", claim="b", source="访谈", agent_id="pm")
        self.store.resolve_conflict(fact_key="budget2", winner_index=0, resolver="pm", reason="x")
        self.assertEqual(self.fake.mems[-1]["metadata"]["source"], "冲突裁决")

    def test_save_ledger_is_atomic(self):
        """账本落盘不能留下半截 JSON：写完不应残留 .tmp 文件，内容可被重新加载。"""
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.assertFalse(os.path.exists(self.ledger + ".tmp"))
        reloaded = MemoryStore(client=self.fake, ledger_path=self.ledger)
        self.assertIn("budget", reloaded.ledger["facts"])

    def test_custom_app_id_isolates_smoke_data(self):
        smoke = MemoryStore(client=self.fake, ledger_path=self.ledger + ".smoke",
                            app_id="t7-agent-memory-smoke")
        smoke.write_core("冒烟事实", agent_id="researcher", session_id="smoke",
                         fact_key="smoke_fact", claim="冒烟", check_conflict=False)
        self.assertEqual(self.fake.mems[-1]["app_id"], "t7-agent-memory-smoke")
        # 冒烟库的检索也带自己的 app_id 过滤，不混演示数据
        smoke.search_core("冒烟")
        _, _, top_k, filters = self.fake.calls[-1]
        self.assertIn({"app_id": {"eq": "t7-agent-memory-smoke"}}, filters["and"])
        self.assertTrue(1 <= top_k <= 50)
        # 演示库的检索也带自己的 app_id 过滤：冒烟数据不会混进演示库的结果
        hits = self.store.search_core("冒烟事实", top_k=10)
        self.assertTrue(all(h["app_id"] == "t7-agent-memory" for h in hits))
        _, _, _, filters = self.fake.calls[-1]
        self.assertIn({"app_id": {"eq": "t7-agent-memory"}}, filters["and"])

    # ---- 第三轮自查：健壮性 / 失败回滚 / 边界输入 ----
    def test_corrupt_ledger_falls_back_to_empty_with_backup(self):
        """账本文件坏了不能把演示直接打崩：另存 .broken-* 备份，空账本继续跑。"""
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "conflict_ledger.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{ 这不是合法 JSON")
        store = MemoryStore(client=self.fake, ledger_path=path)
        self.assertEqual(store.ledger, {"conflicts": {}, "archived": {}, "facts": {}, "seeded": {}})
        backups = [n for n in os.listdir(tmp) if n.startswith("conflict_ledger.json.broken-")]
        self.assertEqual(len(backups), 1)
        # 备份里保留原始坏内容，方便事后排查
        with open(os.path.join(tmp, backups[0]), encoding="utf-8") as f:
            self.assertIn("这不是合法 JSON", f.read())
        # 空账本还能继续正常写入并落盘
        store.write_core("坏账本恢复后写的事实", agent_id="pm", session_id="s1",
                         fact_key="after_recover", claim="ok")
        self.assertIn("after_recover", store.ledger["facts"])
        self.assertTrue(os.path.exists(path))

    def test_ledger_with_wrong_field_types_is_normalized(self):
        """账本被手改坏了字段类型（conflicts 不是 dict 等），加载后也要能安全使用。"""
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "conflict_ledger.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"conflicts": [], "archived": "oops", "facts": None, "seeded": 3}, f)
        store = MemoryStore(client=self.fake, ledger_path=path)
        self.assertEqual(store.ledger["conflicts"], {})
        self.assertEqual(store.ledger["archived"], {})
        self.assertEqual(store.list_facts(), [])
        self.assertEqual(store.ledger_snapshot()["summary"]["facts_count"], 0)

    def test_ledger_nested_wrong_types_are_normalized(self):
        """嵌套字段类型坏了（facts 条目不是 dict、archived 是字符串、seeded 桶不是 list）也不炸。"""
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "conflict_ledger.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({
                "conflicts": {"budget": {"claims": "坏", "resolved": None}},
                "archived": {"users": "旧格式原因"},
                "facts": {"users": "坏条目", "ok": {"written_at": "2026-12-01T08:00:00Z",
                                                    "claim": "x"}},
                "seeded": {"demo": "不是列表", "good": ["a"]},
            }, f)
        store = MemoryStore(client=self.fake, ledger_path=path)
        self.assertEqual(store.ledger["conflicts"], {})       # claims 不是 list 的条目被丢掉
        self.assertEqual(store.ledger["archived"]["users"]["reason"], "旧格式原因")
        self.assertEqual([f["fact_key"] for f in store.list_facts()], ["ok"])
        self.assertEqual(store.ledger["seeded"]["demo"], [])
        self.assertTrue(store.is_seeded("a", "good"))
        # 后续写操作也正常
        store.forget("ok", reason="测试")
        store.mark_seeded("demo", "new_item")
        self.assertTrue(store.is_archived("ok"))
        self.assertTrue(store.is_seeded("new_item", "demo"))

    def test_top_k_zero_or_negative_returns_empty(self):
        """top_k 传 0/负数不能落进 Python 切片（hits[:-1] 会返回「除最后一条外全部」）。"""
        self.assertEqual(self.store.search_core("预算", top_k=0), [])
        self.assertEqual(self.store.search_core("预算", top_k=-1), [])
        self.assertEqual(self.store.search_private("researcher", "草稿", top_k=-2), [])
        self.assertEqual(self.store.read_handoff("pm", top_k=-1), [])
        r = self.store.recall("pm", "预算 交接 草稿", top_k=-3)
        self.assertEqual((r["core"], r["handoff"], r["private"]), ([], [], []))
        # 非法字符串/None 退回默认 top_k=5（不抛异常、也不返回空）
        self.assertEqual(len(self.store.search_core("预算", top_k="not-a-number")), 2)
        self.assertEqual(len(self.store.search_core("预算", top_k=None)), 2)
        # detect_conflict 也做规整
        self.assertEqual(self.store.detect_conflict("budget", "8000", top_k=0), [])
        self.assertEqual(len(self.store.detect_conflict("budget", "8000", top_k="x")), 1)

    def test_write_core_failure_rolls_back_reopened_conflict(self):
        """已裁决后再写不同说法，若 MemoraX 写入失败，内存账本必须回到「已裁决」原样。"""
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        before = json.dumps(self.store.ledger, ensure_ascii=False, sort_keys=True)
        self.store.client = FailingMemorax(fail_times=1)
        with self.assertRaises(RuntimeError):
            self.store.write_core("财务口径预算只有 5000 元", agent_id="writer", session_id="s4",
                                  fact_key="budget", source="财务访谈", claim="5000")
        self.assertIsNone(self.store.last_conflict)
        self.assertEqual(json.dumps(self.store.ledger, ensure_ascii=False, sort_keys=True), before)
        entry = self.store.get_conflict("budget")
        self.assertEqual(entry["resolved"]["winner"], "8000")
        self.assertEqual({c["claim"] for c in entry["claims"]}, {"3000", "8000"})
        self.assertEqual(entry.get("history", []), [])
        # 内存账本和磁盘账本一致
        reloaded = MemoryStore(client=self.fake, ledger_path=self.ledger)
        self.assertEqual(reloaded.ledger, self.store.ledger)

    def test_write_core_failure_on_first_write_leaves_ledger_clean(self):
        """首次写入（非重开）失败：facts 索引里不能多出这条。"""
        self.store.client = FailingMemorax(fail_times=1)
        with self.assertRaises(RuntimeError):
            self.store.write_core("失败的新事实", agent_id="pm", session_id="s1",
                                  fact_key="new_fact", claim="x")
        self.assertNotIn("new_fact", self.store.ledger["facts"])
        self.assertNotIn("new_fact", self.store.ledger["conflicts"])

    def test_resolve_conflict_save_failure_rolls_back_memory(self):
        """裁决记录写进 MemoraX 后本地账本落盘失败：内存回滚，重试仍可正常裁决。"""
        self.store.record_conflict(fact_key="budget", claim="3000", source="访谈1", agent_id="researcher")
        self.store.record_conflict(fact_key="budget", claim="8000", source="访谈2", agent_id="pm")
        before = json.dumps(self.store.ledger, ensure_ascii=False, sort_keys=True)
        with mock.patch.object(self.store, "_save_ledger", side_effect=OSError("磁盘满")):
            with self.assertRaises(OSError):
                self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                            reason="评审会拍板", session_id="s2")
        self.assertEqual(json.dumps(self.store.ledger, ensure_ascii=False, sort_keys=True), before)
        self.assertIsNone(self.store.get_conflict("budget")["resolved"])
        # 重试成功：账本记下裁决，检索只留当前这条裁决记录（上一次多写的那条被过滤掉）
        entry = self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                            reason="评审会拍板", session_id="s2")
        self.assertEqual(entry["resolved"]["winner"], "8000")
        hits = [h for h in self.store.search_core("预算", top_k=10)
                if self.store._metadata(h).get("fact_key") == "budget"]
        self.assertEqual(len(hits), 1)
        self.assertTrue(self.store._is_resolution_hit(hits[0], "budget"))

    def test_resolve_conflict_is_idempotent_and_rejects_silent_override(self):
        """同一胜者重复裁决按幂等返回（不多写记录）；想改判必须重开冲突，不能悄悄覆盖。"""
        self.store.record_conflict(fact_key="budget", claim="3000", source="访谈1", agent_id="researcher")
        self.store.record_conflict(fact_key="budget", claim="8000", source="访谈2", agent_id="pm")
        first = self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                            reason="评审会拍板", session_id="s2")
        n_mems = len(self.fake.mems)
        again = self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                            reason="评审会拍板", session_id="s2")
        self.assertEqual(len(self.fake.mems), n_mems, "重复裁决不能多写一条裁决记录")
        self.assertEqual(again["resolved"], first["resolved"])
        # 不重开冲突就想改判 → 报错，原裁决保持不变
        with self.assertRaises(ValueError):
            self.store.resolve_conflict(fact_key="budget", winner_index=0, resolver="pm",
                                        reason="改主意了", session_id="s3")
        self.assertEqual(self.store.get_conflict("budget")["resolved"]["winner"], "8000")
        # winner_index 非整数 → 明确的 ValueError（不是 TypeError）
        with self.assertRaises(ValueError):
            self.store.resolve_conflict(fact_key="budget", winner_index="abc", resolver="pm",
                                        reason="x")

    def test_forget_twice_keeps_first_at(self):
        self.store.forget("users", reason="第一次")
        at = self.store.ledger["archived"]["users"]["at"]
        self.store.forget("users", reason="第二次")
        self.assertEqual(self.store.ledger["archived"]["users"]["at"], at)
        self.assertEqual(self.store.ledger["archived"]["users"]["reason"], "第二次")

    def test_enforce_capacity_saves_ledger_once(self):
        """批量淘汰只落盘一次，且淘汰结果完整写入磁盘。"""
        for i in range(4):
            self.store.write_core(f"事实 {i}", agent_id="writer", session_id="s1",
                                  fact_key=f"f{i}", claim=f"c{i}")
        with mock.patch.object(self.store, "_save_ledger",
                               wraps=self.store._save_ledger) as spy:
            evicted = self.store.enforce_capacity(max_facts=2)
        self.assertEqual(evicted, ["budget", "users", "f0", "f1"])
        self.assertEqual(spy.call_count, 1)
        reloaded = MemoryStore(client=self.fake, ledger_path=self.ledger)
        for k in evicted:
            self.assertTrue(reloaded.is_archived(k))

    def test_detect_conflict_ignores_pre_rebuild_records(self):
        """遗忘→重建后，重建前的旧说法不能再被 detect_conflict 当成冲突旧说法。"""
        self.store.forget("budget", reason="重新确认")
        self.store.write_core("按新口径预算 6000 元", agent_id="pm", session_id="s3",
                              fact_key="budget", source="复盘会", claim="6000")
        others = self.store.detect_conflict("budget", "8000")
        claims = [self.store._metadata(h).get("claim") for h in others]
        self.assertNotIn("3000", claims)
        self.assertEqual(claims, ["6000"])

    def test_timestamp_minus_one_means_now(self):
        """文档里 timestamp=-1 表示当前时间：written_at 不能变成 1970 年。"""
        self.store.write_core("时间戳 -1 的事实", agent_id="pm", session_id="s1",
                              fact_key="ts_minus_one", claim="now", check_conflict=False,
                              timestamp_ms=-1)
        written_at = self.store.ledger["facts"]["ts_minus_one"]["written_at"]
        self.assertGreater(self.store._ts(written_at).year, 2020)

    def test_snapshot_conflict_counts_exclude_archived_facts(self):
        """已遗忘的事实不再计入未决/已裁决冲突数，和 list_facts 的口径对齐。"""
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.assertEqual(self.store.ledger_snapshot()["summary"]["open_conflicts"], 1)
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        self.assertEqual(self.store.ledger_snapshot()["summary"]["resolved_conflicts"], 1)
        self.store.forget("budget", reason="作废")
        snap = self.store.ledger_snapshot()["summary"]
        self.assertEqual(snap["resolved_conflicts"], 0)
        self.assertEqual(snap["open_conflicts"], 0)
        self.assertEqual(snap["facts_count"], 1)  # 只剩 users
        # 但冲突条目本身还留在账本里备查（不是删掉了）
        self.assertIn("budget", self.store.ledger["conflicts"])

    # ---- 第四轮自查：对齐真实 API 行为（event_created_at / 响应校验 / 重试策略） ----
    def test_resolution_survives_same_timestamp_rounds(self):
        """两轮裁决时间戳撞车（补记历史时都传同一时间）也不能互相冒充：靠 resolution_id 认。"""
        ts = 1796112000000
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2", timestamp_ms=ts)
        # 财务又说 5000 → 重开一轮
        self.store.write_core("财务口径预算只有 5000 元", agent_id="writer", session_id="s4",
                              fact_key="budget", source="财务访谈", claim="5000")
        entry = self.store.get_conflict("budget")
        idx = next(i for i, c in enumerate(entry["claims"]) if c["claim"] == "5000")
        # 第二轮裁决故意用同一个时间戳
        self.store.resolve_conflict(fact_key="budget", winner_index=idx, resolver="pm",
                                    reason="财务数据为准", session_id="s4", timestamp_ms=ts)
        hits = [h for h in self.store.search_core("预算", top_k=10)
                if self.store._metadata(h).get("fact_key") == "budget"]
        # 只剩当前这一轮的裁决记录（采纳 5000），上一轮的旧裁决记录不能混进来
        self.assertEqual(len(hits), 1)
        self.assertIn("5000", hits[0]["memory"])
        self.assertTrue(self.store._is_resolution_hit(hits[0], "budget"))

    def test_resolve_conflict_manual_claim_gets_facts_index(self):
        """冲突是手动 record_conflict 登记的（没走过 write_core）：裁决后 list_facts 也要能看到。"""
        self.store.record_conflict(fact_key="manual_fact", claim="A", source="甲", agent_id="pm")
        self.store.record_conflict(fact_key="manual_fact", claim="B", source="乙", agent_id="writer")
        self.assertNotIn("manual_fact", self.store.ledger["facts"])
        self.store.resolve_conflict(fact_key="manual_fact", winner_index=1, resolver="pm",
                                    reason="乙更可靠", session_id="s2")
        facts = {f["fact_key"]: f for f in self.store.list_facts()}
        self.assertIn("manual_fact", facts)
        self.assertEqual(facts["manual_fact"]["status"], "resolved")
        self.assertEqual(facts["manual_fact"]["claim"], "B")
        self.assertEqual(self.store.ledger_snapshot()["summary"]["resolved_conflicts"], 1)

    def test_stale_consistent_record_hidden_after_rejudged_round(self):
        """上一轮胜者的「一致说法」记录，在重开并改判后不能再显示（否则又变两条矛盾说法）。"""
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        # 裁决后 pm 又写了一条与胜者一致的话（带 resolution_consistent=True）
        self.store.write_core("评审会确认预算 8000 元", agent_id="pm", session_id="s3",
                              fact_key="budget", source="评审会", claim="8000")
        # 财务又提出 5000 → 重开一轮 → 改判 5000
        self.store.write_core("财务口径预算只有 5000 元", agent_id="writer", session_id="s4",
                              fact_key="budget", source="财务访谈", claim="5000")
        entry = self.store.get_conflict("budget")
        idx = next(i for i, c in enumerate(entry["claims"]) if c["claim"] == "5000")
        self.store.resolve_conflict(fact_key="budget", winner_index=idx, resolver="pm",
                                    reason="财务数据为准", session_id="s4")
        texts = [h["memory"] for h in self.store.search_core("预算", top_k=10)
                 if self.store._metadata(h).get("fact_key") == "budget"]
        self.assertEqual(len(texts), 1, texts)
        self.assertIn("5000", texts[0])
        # 上一轮那条「评审会确认预算 8000 元」不能再出现（裁决正文里提到旧说法是正常的）
        self.assertFalse(any("评审会确认预算" in t for t in texts), texts)

    def test_empty_or_overlong_query_is_safe(self):
        """空/空白 query 直接返回空（服务端会 422）；超长 query 截到文档上限 1024 字符。"""
        self.assertEqual(self.store.search_core("   "), [])
        self.assertEqual(self.store.search_core(None), [])
        self.assertEqual(self.store.search_private("researcher", ""), [])
        self.assertEqual(self.store.detect_conflict("budget", "  "), [])
        n_calls = len(self.fake.calls)
        self.store.search_core("a" * 3000)
        _, _, _, _ = self.fake.calls[-1]
        self.assertGreater(len(self.fake.calls), n_calls)
        # 传给服务端的 query 已截断（假服务不校验长度，这里直接检查规整函数）
        self.assertEqual(len(self.store._norm_query("a" * 3000)), 1024)
        self.assertEqual(self.store._norm_query("  预算  "), "预算")

    def test_invalid_timestamp_and_empty_content_rejected_before_network(self):
        """timestamp_ms 不是 13 位毫秒或 -1、正文为空：本地直接 ValueError，不浪费一次写入。"""
        n_mems = len(self.fake.mems)
        for bad_ts in (0, 123, 10**16, "abc", 1796112000):
            with self.assertRaises(ValueError):
                self.store.write_core("事实", agent_id="pm", session_id="s1",
                                      fact_key="bad_ts", claim="x", check_conflict=False,
                                      timestamp_ms=bad_ts)
        with self.assertRaises(ValueError):
            self.store.write_core("   ", agent_id="pm", session_id="s1",
                                  fact_key="blank", claim="x", check_conflict=False)
        with self.assertRaises(ValueError):
            self.store.write_private("pm", "", session_id="s1")
        self.assertEqual(len(self.fake.mems), n_mems)
        # 合法边界值仍然可以写
        self.store.write_core("合法时间", agent_id="pm", session_id="s1",
                              fact_key="ok_ts", claim="x", check_conflict=False,
                              timestamp_ms=10**12)
        self.assertEqual(len(self.fake.mems), n_mems + 1)

    def test_search_falls_back_to_event_created_at_when_written_at_missing(self):
        """服务端把 metadata 抽丢了：排序时间要能退回 event_created_at，再退回 created_at。"""
        hit_event = {"memory": "旧事件", "created_at": abs_time(),
                     "metadata": {"event_created_at": "2026-12-01T08:00:00Z"}}
        hit_plain = {"memory": "新事件", "created_at": "2026-12-02T08:00:00Z", "metadata": {}}
        self.assertLess(self.store._sort_time(hit_event), self.store._sort_time(hit_plain))
        self.assertEqual(self.store._sort_time(hit_event), self.store._ts("2026-12-01T08:00:00Z"))

    # ---- 第五轮自查：随机状态机 fuzz 抓到的账本一致性 bug ----
    def test_check_conflict_false_still_records_into_known_conflict(self):
        """已有冲突记录时，write_core(check_conflict=False) 的新说法也要登记进 claims。

        不登记的话 facts 索引写着新说法、claims 里却没有它，list_facts 和检索结果都跟账本对不上。
        """
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.write_core("财务口径预算只有 5000 元", agent_id="writer", session_id="s4",
                              fact_key="budget", source="财务访谈", claim="5000",
                              check_conflict=False)
        entry = self.store.get_conflict("budget")
        self.assertEqual({c["claim"] for c in entry["claims"]}, {"3000", "8000", "5000"})
        facts = {f["fact_key"]: f for f in self.store.list_facts()}
        self.assertEqual(facts["budget"]["status"], "conflict")
        self.assertEqual(self.store._norm(facts["budget"]["claim"]),
                         self.store._norm(self.store.ledger["facts"]["budget"]["claim"]))
        self.assertIn(self.store._norm(facts["budget"]["claim"]),
                      {self.store._norm(c["claim"]) for c in entry["claims"]})

    def test_check_conflict_false_after_resolution_reopens_round(self):
        """已裁决后又用 check_conflict=False 写不同说法：同样要重开一轮，不能绕过账本。"""
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.resolve_conflict(fact_key="budget", winner_index=1, resolver="pm",
                                    reason="评审会拍板", session_id="s2")
        self.store.write_core("档案里写预算 5000 元", agent_id="writer", session_id="s4",
                              fact_key="budget", source="档案", claim="5000",
                              check_conflict=False)
        entry = self.store.get_conflict("budget")
        self.assertIsNone(entry["resolved"])
        self.assertEqual({c["claim"] for c in entry["claims"]}, {"8000", "5000"})
        claims = [self.store._metadata(h).get("claim")
                  for h in self.store.search_core("预算", top_k=10)
                  if self.store._metadata(h).get("fact_key") == "budget"]
        self.assertEqual({self.store._norm(c) for c in claims}, {"8000", "5000"})

    def test_resolve_syncs_facts_index_claim_to_winner(self):
        """resolve 要同步 facts 索引的 claim/agent/source：赢了旧说法后重开一轮，list_facts 才对得上。"""
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        # 第 0 条是 3000（早期写入），让旧说法 3000 赢
        self.store.resolve_conflict(fact_key="budget", winner_index=0, resolver="pm",
                                    reason="以访谈为准", session_id="s2")
        info = self.store.ledger["facts"]["budget"]
        self.assertEqual(info["claim"], "3000")
        self.assertEqual(info["agent_id"], "researcher")
        # 之后又有人登记新说法 5000 → 重开一轮
        self.store.record_conflict(fact_key="budget", claim="5000", source="财务", agent_id="writer")
        facts = {f["fact_key"]: f for f in self.store.list_facts()}
        self.assertEqual(facts["budget"]["status"], "conflict")
        claims = {self.store._norm(c["claim"]) for c in self.store.get_conflict("budget")["claims"]}
        self.assertIn(self.store._norm(facts["budget"]["claim"]), claims)

    def test_record_conflict_includes_existing_fact_claim(self):
        """write_core 先写了一条、没走过冲突检测；之后手动 record_conflict 要把库里那条也记成第一方。"""
        self.store.write_core("定价 9.9 元", agent_id="pm", session_id="s3",
                              fact_key="price", source="定价会", claim="9.9")
        self.store.record_conflict(fact_key="price", claim="19.9", source="复议会", agent_id="writer")
        entry = self.store.get_conflict("price")
        self.assertEqual([c["claim"] for c in entry["claims"]], ["9.9", "19.9"])
        self.assertEqual(len(entry["claims"]), 2)

    def test_rebuild_then_new_claim_detects_conflict(self):
        """遗忘→重建（沿用了历史里的旧口径）→ 又来新说法：必须报冲突，不能漏。"""
        self.store.write_core("预算 8000 元", agent_id="pm", session_id="s2",
                              fact_key="budget", source="评审会", claim="8000")
        self.store.forget("budget", reason="作废")
        self.store.write_core("按新口径重建：预算 8000 元", agent_id="pm", session_id="s3",
                              fact_key="budget", source="复盘会", claim="8000")
        self.store.write_core("财务说预算只有 4000 元", agent_id="writer", session_id="s4",
                              fact_key="budget", source="财务", claim="4000")
        entry = self.store.get_conflict("budget")
        self.assertIsNotNone(self.store.last_conflict, "重建后出现新说法必须报冲突")
        self.assertEqual({c["claim"] for c in entry["claims"]}, {"8000", "4000"})
        self.assertEqual(len(entry["claims"]), 2, "被作废的 3000 不能借尸还魂")
        facts = {f["fact_key"]: f for f in self.store.list_facts()}
        self.assertEqual(facts["budget"]["status"], "conflict")

    def test_string_minus_one_timestamp_means_now(self):
        """字符串形式的 "-1" 也是「当前时间」（文档里 -1 表示不提供事件时间），不能变成 1970。"""
        self.store.write_core("字符串 -1 的事实", agent_id="pm", session_id="s1",
                              fact_key="ts_str_minus_one", claim="now", check_conflict=False,
                              timestamp_ms="-1")
        written_at = self.store.ledger["facts"]["ts_str_minus_one"]["written_at"]
        self.assertGreater(self.store._ts(written_at).year, 2020)

    def test_non_string_fact_key_is_normalized_before_ledger(self):
        """fact_key 传数字：JSON 落盘重载会变字符串，不先统一会导致重启后账本对不上。"""
        self.store.write_core("数字 key 的事实", agent_id="pm", session_id="s1",
                              fact_key=123, claim="x")
        self.assertIn("123", self.store.ledger["facts"])
        self.assertNotIn(123, self.store.ledger["facts"])
        reloaded = MemoryStore(client=self.fake, ledger_path=self.ledger)
        self.assertEqual(set(reloaded.ledger["facts"]), set(self.store.ledger["facts"]))
        self.assertTrue(reloaded.is_archived("123") == self.store.is_archived(123))
        self.store.forget(123, reason="测试")
        self.assertTrue(self.store.is_archived("123"))
        self.assertTrue(self.store.is_archived(123))
        # 冲突路径也统一：数字 key 写出的冲突记录，get_conflict 用数字/字符串都查得到
        self.store.write_core("预算 3000", agent_id="pm", session_id="s1",
                              fact_key=456, claim="3000")
        self.store.record_conflict(fact_key=456, claim="8000", source="会", agent_id="pm")
        self.assertIsNotNone(self.store.get_conflict("456"))
        self.assertIsNotNone(self.store.get_conflict(456))

    def test_record_conflict_and_resolve_reject_blank_fields(self):
        """空 claim / 空 fact_key / 空 resolver / 空 reason 都要在写账本前拒绝。"""
        with self.assertRaises(ValueError):
            self.store.record_conflict(fact_key="x", claim=None, source="s", agent_id="a")
        with self.assertRaises(ValueError):
            self.store.record_conflict(fact_key="x", claim="  ", source="s", agent_id="a")
        with self.assertRaises(ValueError):
            self.store.record_conflict(fact_key="", claim="A", source="s", agent_id="a")
        self.assertIsNone(self.store.get_conflict("x"))
        self.store.record_conflict(fact_key="x", claim="A", source="s", agent_id="a")
        self.store.record_conflict(fact_key="x", claim="B", source="s", agent_id="a")
        with self.assertRaises(ValueError):
            self.store.resolve_conflict(fact_key="x", winner_index=0, resolver="", reason="r")
        with self.assertRaises(ValueError):
            self.store.resolve_conflict(fact_key="x", winner_index=0, resolver="p", reason="   ")
        self.assertIsNone(self.store.get_conflict("x")["resolved"])

    def test_legacy_ledger_with_string_archived_does_not_crash_forget(self):
        """旧格式账本里 archived 的值是字符串（手写备注）时，forget 不能 AttributeError。"""
        path = os.path.join(self.tmp, "legacy_archived.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"budget": {"claims": [{"claim": "a"}, {"claim": "b"}], "resolved": None},
                       "archived": {"users": "旧格式字符串原因"}}, f)
        store = MemoryStore(client=self.fake, ledger_path=path)
        self.assertEqual(store.ledger["archived"]["users"],
                         {"reason": "旧格式字符串原因", "at": ""})
        store.forget("users", reason="再忘一次")   # 不能炸
        self.assertTrue(store.is_archived("users"))

    def test_corrupt_conflict_nested_types_are_normalized(self):
        """账本里 resolved 被写成字符串、claims 混进非 dict、history 不是 list：加载后不崩。"""
        path = os.path.join(self.tmp, "bad_conflict.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({
                "conflicts": {"budget": {
                    "claims": [{"claim": "a"}, "坏条目", {"claim": "b"}],
                    "resolved": "坏数据", "history": "坏"}},
                "archived": {}, "facts": {"budget": {"claim": "a", "written_at": ""}},
                "seeded": {},
            }, f)
        store = MemoryStore(client=FakeMemorax(), ledger_path=path)
        entry = store.ledger["conflicts"]["budget"]
        self.assertEqual([c["claim"] for c in entry["claims"]], ["a", "b"])
        self.assertIsNone(entry["resolved"])
        self.assertEqual(entry["history"], [])
        # 这些操作之前都会 TypeError / AttributeError
        self.assertEqual([(f["fact_key"], f["status"]) for f in store.list_facts()],
                         [("budget", "conflict")])
        store.write_core("新说法 c", agent_id="pm", session_id="s1",
                         fact_key="budget", claim="c")
        self.assertEqual({c["claim"] for c in store.get_conflict("budget")["claims"]},
                         {"a", "b", "c"})

    def test_private_domain_rejects_blank_agent_and_can_read_handles_non_dict(self):
        """私有域 agent_id 为空会拼出 t7-private-None 脏命名空间；can_read 传非 dict 不能崩。"""
        with self.assertRaises(ValueError):
            self.store.write_private("", "草稿", session_id="s1")
        with self.assertRaises(ValueError):
            self.store.write_private(None, "草稿", session_id="s1")
        with self.assertRaises(ValueError):
            self.store.search_private("  ", "草稿")
        for bad in (None, "字符串", 123, []):
            self.assertFalse(self.store.can_read("pm", bad))


class MemoraxClientTest(unittest.TestCase):
    """MemoraxClient 的请求体/响应校验/重试策略（不连网，mock urlopen）。"""

    def setUp(self):
        self.client = MemoraxClient(api_key="test-key", base_url="https://example.invalid")

    def test_add_body_has_documented_fields_and_request_timestamp(self):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _Resp({"success": True, "data": {"task_id": "t-1"}})

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            task_id = self.client.add("u1", "内容", agent_id="pm", session_id="s1",
                                      app_id="app", timestamp_ms=1796112000000,
                                      metadata={"domain": "core"})
        self.assertEqual(task_id, "t-1")
        body = captured["body"]
        self.assertEqual(body["timestamp"], 1796112000000)   # 请求级事件时间
        self.assertEqual(body["messages"][0]["timestamp"], 1796112000000)
        self.assertNotIn("mem_type", body)                  # 文档里没有这个参数
        self.assertEqual(body["async_mode"], True)
        self.assertEqual(body["metadata"], {"domain": "core"})

    def test_add_without_timestamp_does_not_send_request_timestamp(self):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _Resp({"success": True, "data": {"task_id": "t-1"}})

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            self.client.add("u1", "内容", agent_id="pm", session_id="s1", app_id="app")
        self.assertNotIn("timestamp", captured["body"])
        self.assertIsInstance(captured["body"]["messages"][0]["timestamp"], int)

    def test_add_rejects_response_without_task_id(self):
        with mock.patch("urllib.request.urlopen", return_value=_Resp({"success": True, "data": {}})):
            with self.assertRaises(RuntimeError):
                self.client.add("u1", "内容", agent_id="pm", session_id="s1", app_id="app")

    def test_success_false_payload_raises(self):
        payload = {"success": False, "error": {"code": "quota_exceeded", "message": "额度不足"}}
        with mock.patch("urllib.request.urlopen", return_value=_Resp(payload)):
            with self.assertRaises(RuntimeError):
                self.client.search("u1", "查询")

    def test_get_retries_on_5xx_but_post_does_not(self):
        calls = {"n": 0}

        def flaky_get(req, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, io.BytesIO(b"busy"))
            return _Resp({"success": True, "data": {"status": "success"}})

        with mock.patch("urllib.request.urlopen", side_effect=flaky_get), \
                mock.patch("time.sleep"):
            self.assertTrue(self.client.wait("t-1", timeout=5, interval=0.01))
        self.assertEqual(calls["n"], 2)

        def always_500(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 500, "boom", {}, io.BytesIO(b"boom"))

        with mock.patch("urllib.request.urlopen", side_effect=always_500), \
                mock.patch("time.sleep"):
            with self.assertRaises(RuntimeError):
                self.client.add("u1", "内容", agent_id="pm", session_id="s1", app_id="app")

    def test_wait_failed_status_includes_error_detail(self):
        payload = {"success": True, "data": {"status": "failed", "error": "内容过长"}}
        with mock.patch("urllib.request.urlopen", return_value=_Resp(payload)), \
                mock.patch("time.sleep"):
            with self.assertRaises(RuntimeError) as ctx:
                self.client.wait("t-1", timeout=5, interval=0.01)
        self.assertIn("内容过长", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
