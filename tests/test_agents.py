"""2 号编排层离线测试：用假服务验证 Agent 记忆接力、交接包压缩、冲突场景与有/无记忆对照。

运行：python -m unittest tests.test_agents -v
"""

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.agents import (  # noqa: E402
    AGENT_PROFILES, MemoryAgent, build_handoff, build_packet, describe_conflict,
    resolve, run_chain,
)
from src.fake_memorax import FakeMemorax  # noqa: E402
from src.memory_store import HANDOFF_FIELDS, MemoryStore  # noqa: E402


def seeded_store():
    """造一个含预置历史的 MemoryStore（假服务 + 临时账本）。"""
    from scripts.seed_history import seed
    tmp = tempfile.mkdtemp()
    store = MemoryStore(client=FakeMemorax(), ledger_path=os.path.join(tmp, "ledger.json"))
    seed(store, log=lambda *a: None)
    return store


class AgentLayerTest(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()

    # ---- 带记忆 / 无记忆对照 ----
    def test_ask_with_memory_cites_sources(self):
        agent = MemoryAgent("researcher", self.store)
        reply = agent.ask("目标用户是谁？预算多少？")
        self.assertEqual(reply["engine"], "offline")
        self.assertTrue(reply["with_memory"])
        self.assertIn("结论", reply["answer"])
        self.assertTrue(reply["citations"])
        keys = [c["fact_key"] for c in reply["citations"]]
        self.assertIn("users", keys)
        self.assertIn("budget", keys)
        # 每条引文都带出处
        self.assertTrue(all(c["source"] for c in reply["citations"]))
        # 预置历史的引文被标 preset
        self.assertTrue(any(c["preset"] for c in reply["citations"] if c["fact_key"] == "users"))

    def test_private_drafts_never_count_as_citations(self):
        """私有草稿只进 private_notes（性质说明），不算「引用」——引用必须有出处。"""
        agent = MemoryAgent("researcher", self.store)
        reply = agent.ask("目标用户是谁？")
        self.assertTrue(reply["citations"])
        self.assertFalse(any(c["domain"] == "private" or c["bucket"] == "private"
                             for c in reply["citations"]))
        self.assertTrue(all(c["bucket"] in ("core", "handoff") for c in reply["citations"]))
        # 私有草稿单独返回、带 bucket=private，界面可以标注「仅本人可见，不计入引用」
        self.assertTrue(reply["private_notes"])
        self.assertTrue(all(n["bucket"] == "private" for n in reply["private_notes"]))

    def test_clause_selection_filters_noise_and_reports_evidence(self):
        """多子句问句按子句精确选证据：问 5 件事不会把十几条噪声堆进引用。"""
        agent = MemoryAgent("writer", self.store)
        reply = agent.ask("基于调研交接，立项书里预算、目标用户和 MVP 范围怎么写？")
        keys = [c["fact_key"] for c in reply["citations"] if c["fact_key"]]
        for k in ("budget", "users", "mvp_scope"):
            self.assertIn(k, keys)
        # 话语性引导子句「基于调研交接」不应单独带来 research_sample 噪声
        self.assertNotIn("research_sample", keys)
        # 每条核心引用都对应一条选条依据，且带子句 / 分数 / 语义分
        evidence = reply["evidence"]
        self.assertTrue(evidence)
        self.assertTrue(all(e["clause"] and "score" in e for e in evidence))
        cited_core = {c["fact_key"] for c in reply["citations"] if c["fact_key"]}
        self.assertEqual(cited_core, {e["fact_key"] for e in evidence})

    def test_ask_without_memory_has_no_citations(self):
        agent = MemoryAgent("writer", self.store)
        reply = agent.ask_without_memory("预算多少？")
        self.assertFalse(reply["with_memory"])
        self.assertEqual(reply["citations"], [])
        self.assertIn("没有可用的项目记忆", reply["answer"])

    def test_ask_llm_falls_back_to_offline_when_call_fails(self):
        """配了 LLM Key 但调用失败时必须回退离线，不能把演示搞挂。"""
        import src.agents as agents_mod
        old_cfg, old_call = agents_mod.llm_config, agents_mod.call_llm
        agents_mod.llm_config = lambda: {"key": "x", "base": "http://x", "model": "m"}
        def boom(*a, **k):
            raise RuntimeError("模拟网络错误")
        agents_mod.call_llm = boom
        try:
            reply = MemoryAgent("pm", self.store).ask("预算多少？")
        finally:
            agents_mod.llm_config, agents_mod.call_llm = old_cfg, old_call
        self.assertEqual(reply["engine"], "offline")
        self.assertTrue(reply["note"].startswith("llm_failed_fallback_offline"))

    def test_unknown_agent_rejected(self):
        with self.assertRaises(ValueError):
            MemoryAgent("nobody", self.store)

    # ---- 交接包压缩 ----
    def test_build_packet_compresses_and_respects_fields(self):
        packet = build_packet(self.store, "researcher", "pm", "把调研结论交给产品，确定 MVP 范围、预算与排期")
        self.assertEqual(set(packet), set(HANDOFF_FIELDS))
        self.assertLessEqual(len(packet["cited_memory_ids"]), 5)
        self.assertGreaterEqual(len(packet["cited_memory_ids"]), 3)
        # 调研 Agent 的交接包应主要引用调研阶段的事实，不抢产品的活
        self.assertIn("budget", packet["cited_memory_ids"])
        self.assertIn("users", packet["cited_memory_ids"])
        self.assertNotIn("mvp_scope", packet["cited_memory_ids"])

    def test_build_packet_surfaces_open_conflict_as_open_question(self):
        self.store.write_core("现场：预算上调到 8000 元", agent_id="pm", session_id="live",
                              fact_key="budget", source="现场评审", claim="8000")
        packet = build_packet(self.store, "researcher", "pm", "把调研结论交给产品")
        self.assertTrue(any("待裁决" in q and "budget" in q for q in packet["open_questions"]))

    def test_build_handoff_writes_and_is_readable_by_target_only(self):
        h = build_handoff(self.store, "researcher", "pm", "sess-1", "把调研结论交给产品")
        self.assertTrue(h["task_id"])
        self.assertEqual(h["parsed"]["from"], "researcher")
        self.assertEqual(h["parsed"]["to"], "pm")
        got = self.store.read_handoff("pm", top_k=5)
        self.assertTrue(any(h["packet"]["task"] in x["memory"] for x in got))
        self.assertEqual(self.store.read_handoff("writer", top_k=5),
                         [x for x in self.store.read_handoff("writer", top_k=5)
                            if "researcher" not in str(x.get("memory", ""))[:20]])

    # ---- 冲突与裁决 ----
    def test_describe_conflict_and_resolve(self):
        self.store.write_core("现场：预算上调到 8000 元", agent_id="pm", session_id="live",
                              fact_key="budget", source="现场评审", claim="8000")
        desc = describe_conflict(self.store, "budget")
        self.assertEqual({c["claim"] for c in desc["claims"]}, {"3000", "8000"})
        self.assertIsNone(desc["resolved"])
        entry = resolve(self.store, "budget", "8000", resolver="pm", reason="评审会拍板")
        self.assertEqual(entry["resolved"]["winner"], "8000")
        after = describe_conflict(self.store, "budget")
        self.assertTrue(after["resolved"])
        # 未知 claim 必须报错，不能默默选错人
        with self.assertRaises(ValueError):
            resolve(self.store, "budget", "9999", resolver="pm", reason="x")

    def test_resolve_missing_conflict_raises(self):
        with self.assertRaises(ValueError):
            resolve(self.store, "users", "x", resolver="pm", reason="x")

    # ---- 全链路 ----
    def test_run_chain_steps_and_state(self):
        trace = run_chain(self.store, session_id="test-chain")
        ids = [s["id"] for s in trace["steps"]]
        self.assertEqual(ids, ["s1-research", "s2-handoff-1", "s3-pm-inherit", "s4-conflict",
                               "s5-resolve", "s6-after-resolve", "s7-handoff-2", "s8-writer",
                               "s9-contrast"])
        by_id = {s["id"]: s for s in trace["steps"]}
        # 调研 Agent 的交接包是压缩后的（≤5 条）
        self.assertLessEqual(len(by_id["s2-handoff-1"]["packet"]["cited_memory_ids"]), 5)
        # 产品 Agent 接手时确实读到了交接包（继承）
        self.assertTrue(by_id["s3-pm-inherit"]["inherited_handoff"])
        self.assertEqual(by_id["s3-pm-inherit"]["handoff_packet"]["from"], "researcher")
        # 冲突被自动检出并登记
        self.assertTrue(by_id["s4-conflict"]["detected"])
        self.assertEqual({c["claim"] for c in by_id["s4-conflict"]["conflict"]["claims"]}, {"3000", "8000"})
        # 裁决后检索只剩裁决记录
        hits = by_id["s6-after-resolve"]["hits"]
        self.assertTrue(hits)
        self.assertTrue(all(h["resolution"] for h in hits))
        self.assertTrue(all(h["claim"] == "8000" for h in hits))
        # 有/无记忆对照
        contrast = by_id["s9-contrast"]
        self.assertTrue(contrast["with_memory"]["citations"])
        self.assertEqual(contrast["without_memory"]["citations"], [])
        # 写作 Agent 的交接包带上裁决后的口径
        self.assertEqual(by_id["s7-handoff-2"]["packet"]["cited_memory_ids"][:3],
                         ["mvp_scope", "out_of_scope", "revenue_model"])
        # 账本最终状态：budget 已裁决，预置标记没丢
        snap = trace["snapshot"]["summary"]
        self.assertEqual(snap["resolved_conflicts"], 1)
        self.assertEqual(snap["open_conflicts"], 0)
        budget = [f for f in self.store.list_facts() if f["fact_key"] == "budget"][0]
        self.assertEqual(budget["status"], "resolved")
        self.assertTrue(budget["preset"])
        # trace 可 JSON 序列化（3 号直接读）
        json.dumps(trace, ensure_ascii=False)

    def test_run_chain_twice_is_idempotent_enough(self):
        """同一账本连跑两次不能炸：第二次写的 8000 与已裁决胜者一致 → 不算冲突、照常可见。"""
        run_chain(self.store, session_id="c1")
        trace = run_chain(self.store, session_id="c2")
        self.assertFalse(trace["steps"][3]["detected"])  # 与胜者一致，不重开冲突
        self.assertEqual(trace["snapshot"]["summary"]["open_conflicts"], 0)
        # 第二次仍能正常裁决（resolve 用的是账本里现存的 claims）
        self.assertEqual(trace["steps"][4]["winner"], "8000")
        self.assertEqual(trace["snapshot"]["summary"]["resolved_conflicts"], 1)

    def test_agent_profiles_complete(self):
        self.assertEqual(set(AGENT_PROFILES), {"researcher", "pm", "writer"})
        for p in AGENT_PROFILES.values():
            for k in ("name", "role", "reads", "writes", "style"):
                self.assertTrue(p.get(k))


if __name__ == "__main__":
    unittest.main()
