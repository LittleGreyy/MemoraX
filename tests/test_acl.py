"""H3 权限隔离：Agent 读写权限网关（webapp/acl.py）的单元测试。"""

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.memory_store import HANDOFF_FIELDS, SHARED_USER, MemoryStore  # noqa: E402
from src.fake_memorax import FakeMemorax  # noqa: E402
from webapp.acl import AclStore, redact_private_payload  # noqa: E402
from webapp.bootstrap import build_service  # noqa: E402


def _packet(task="测试交接"):
    p = {f: "测试字段" for f in HANDOFF_FIELDS}
    p["task"] = task
    return p


class AclStoreWiringTest(unittest.TestCase):
    """build_service 装配出来的服务确实套了权限网关。"""

    def test_service_store_is_acl_wrapped(self):
        tmp = tempfile.mkdtemp()
        svc = build_service(live=False, ledger_path=os.path.join(tmp, "l.json"),
                            snapshot_path=os.path.join(tmp, "s.json"),
                            log_path=os.path.join(tmp, "log.json"))
        self.assertIsInstance(svc.store, AclStore)

    def test_sandbox_store_is_acl_wrapped(self):
        tmp = tempfile.mkdtemp()
        svc = build_service(live=False, ledger_path=os.path.join(tmp, "l.json"),
                            snapshot_path=os.path.join(tmp, "s.json"),
                            log_path=os.path.join(tmp, "log.json"))
        sandbox = svc._sandbox_store(os.path.join(tmp, "sandbox.json"))
        self.assertIsInstance(sandbox, AclStore)


class AclStoreWhitelistTest(unittest.TestCase):
    def setUp(self):
        self.real = MemoryStore(client=FakeMemorax(), ledger_path=os.path.join(
            tempfile.mkdtemp(), "ledger.json"), app_id="t7-agent-memory")
        self.acl = AclStore(self.real)

    def test_unknown_agent_cannot_write_or_read(self):
        with self.assertRaises(ValueError):
            self.acl.write_private("intruder", "越权草稿", session_id="s")
        with self.assertRaises(ValueError):
            self.acl.search_private("intruder", "草稿")
        with self.assertRaises(ValueError):
            self.acl.read_handoff("intruder")
        with self.assertRaises(ValueError):
            self.acl.recall("intruder", "预算")
        with self.assertRaises(ValueError):
            self.acl.write_core("越权事实", agent_id="intruder", session_id="s")
        with self.assertRaises(ValueError):
            self.acl.write_handoff(from_agent="intruder", to_agent="pm", session_id="s",
                                   packet=_packet())
        # 空 agent_id 也挡住（避免拼出 t7-mem-...-private- 这种脏命名空间）
        with self.assertRaises(ValueError):
            self.acl.write_private("   ", "空身份", session_id="s")

    def test_handoff_cannot_target_self(self):
        with self.assertRaises(ValueError):
            self.acl.write_handoff(from_agent="pm", to_agent="pm", session_id="s",
                                   packet=_packet())

    def test_agent_reads_only_own_private_and_addressed_handoffs(self):
        self.acl.write_private("researcher", "研究员私有草稿：访谈原声", session_id="s")
        self.acl.write_private("pm", "产品私有草稿：排期备忘", session_id="s")
        self.acl.write_handoff(from_agent="researcher", to_agent="pm", session_id="s",
                               packet=_packet("调研交接"))
        got = self.acl.recall("writer", "草稿 访谈 排期 交接 预算", top_k=10)
        for k in ("core", "handoff", "private"):
            for h in got[k]:
                if k == "private":
                    self.assertTrue(str(h.get("user_id", "")).endswith("private-writer"))
                if k == "handoff":
                    self.assertEqual(self.acl._handoff_target(self.acl._hit_meta(h), h), "writer")
        # writer 读不到发给 pm 的交接包
        self.assertEqual(self.acl.read_handoff("writer"), [])
        pm_got = self.acl.recall("pm", "草稿 访谈 排期 交接 预算", top_k=10)
        self.assertTrue(any("调研交接" in str(h.get("memory", "")) for h in pm_got["handoff"]))
        self.assertFalse(any("访谈原声" in str(h.get("memory", "")) for h in pm_got["private"]))


class LeakyBackend:
    """故意「返回过宽」的底层 store：验证权限网关不是靠底层自觉。"""

    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def recall(self, agent_id, query, *, top_k=5):
        out = self.inner.recall(agent_id, query, top_k=top_k)
        out = dict(out)
        out["private"] = list(out.get("private") or []) + list(
            self.inner.search_private("researcher", query, top_k=top_k))
        out["handoff"] = list(out.get("handoff") or []) + list(
            self.inner.read_handoff("writer", top_k=3))
        out["core"] = list(out.get("core") or []) + list(
            self.inner.read_handoff("writer", top_k=3))
        return out

    def search_core(self, query, *, top_k=5, agent_id=None, session_id=None):
        return list(self.inner.search_core(query, top_k=top_k, agent_id=agent_id,
                                           session_id=session_id)) + list(
            self.inner.read_handoff("writer", top_k=3))

    def search_private(self, agent_id, query, *, top_k=5):
        other = "researcher" if agent_id != "researcher" else "pm"
        return list(self.inner.search_private(agent_id, query, top_k=top_k)) + list(
            self.inner.search_private(other, query, top_k=top_k))


class AclStoreLeakyBackendTest(unittest.TestCase):
    def setUp(self):
        self.real = MemoryStore(client=FakeMemorax(), ledger_path=os.path.join(
            tempfile.mkdtemp(), "ledger.json"), app_id="t7-agent-memory")
        self.real.write_core("预算 3000 元，来源访谈", agent_id="researcher", session_id="s",
                             fact_key="budget", source="访谈", claim="3000")
        self.real.write_private("researcher", "研究员私有草稿：访谈原声 张三", session_id="s")
        self.real.write_handoff(from_agent="pm", to_agent="writer", session_id="s",
                                packet=_packet("给写作的交接"))
        self.leaky = LeakyBackend(self.real)
        self.acl = AclStore(self.leaky)

    def test_recall_filters_overbroad_hits_even_if_backend_is_leaky(self):
        got = self.acl.recall("pm", "预算 草稿 访谈 交接", top_k=10)
        self.assertTrue(got["core"])                       # 共享核心照常可读
        for bucket in ("core", "handoff"):
            for h in got[bucket]:
                self.assertTrue(self.acl._readable("pm", h),
                                f"{bucket} 里混进了 pm 不可读的记录: {h}")
        for h in got["private"]:
            self.assertTrue(str(h.get("user_id", "")).endswith("private-pm"))

    def test_search_private_drops_other_agents_drafts(self):
        hits = self.acl.search_private("pm", "访谈原声 草稿", top_k=10)
        self.assertFalse(any("访谈原声" in str(h.get("memory", "")) for h in hits))

    def test_search_core_drops_handoff_packets(self):
        hits = self.acl.search_core("给写作的交接 预算", top_k=10)
        self.assertFalse(any("给写作的交接" in str(h.get("memory", "")) for h in hits))
        self.assertTrue(any("预算 3000" in str(h.get("memory", "")) for h in hits))

    def test_handoff_without_domain_metadata_still_gated_by_target(self):
        """真实服务可能改写正文并丢 domain：只剩 from_agent / to_agent 时也必须按接手方判权。"""
        rewritten = {
            "id": "m-rewritten", "user_id": SHARED_USER,
            "memory": "改写后的交接摘要（没有前缀也没有 domain 字段）",
            "metadata": {"from_agent": "pm", "to_agent": "writer", "packet_json": "{}"},
        }
        # 1 号 can_read 在丢 domain 的这条上会把 user_id == SHARED_USER 当核心放行（src 根因）
        self.assertTrue(self.real.can_read("researcher", rewritten))
        # 权限网关按 to_agent 收口：只有接手方 writer 可读
        self.assertFalse(self.acl._readable("researcher", rewritten))
        self.assertFalse(self.acl._readable("pm", rewritten))
        self.assertTrue(self.acl._readable("writer", rewritten))

        class OneHit(LeakyBackend):
            def recall(self, agent_id, query, *, top_k=5):
                return {"agent_id": agent_id, "query": query, "core": [rewritten],
                        "handoff": [rewritten], "private": []}

        acl = AclStore(OneHit(self.real))
        got = acl.recall("researcher", "交接", top_k=5)
        self.assertEqual(got["core"], [])
        self.assertEqual(got["handoff"], [])
        got_w = acl.recall("writer", "交接", top_k=5)
        self.assertEqual(len(got_w["handoff"]), 1)


class RedactPayloadTest(unittest.TestCase):
    def test_redact_strips_private_and_handoff_text_without_mutating_source(self):
        tmp = tempfile.mkdtemp()
        svc = build_service(live=False, ledger_path=os.path.join(tmp, "l.json"),
                            snapshot_path=os.path.join(tmp, "s.json"),
                            log_path=os.path.join(tmp, "log.json"))
        full = svc.state()
        draft = full["private"]["researcher"]["items"][0]["text"]
        red = redact_private_payload(full)
        self.assertIn("text", full["private"]["researcher"]["items"][0])   # 原对象未改
        for info in red["private"].values():
            for item in info["items"]:
                self.assertNotIn("text", item)
                self.assertEqual(item["chars"] > 0, True)
                self.assertTrue(item["redacted"])
        for h in red["handoffs"]:
            self.assertNotIn("text", h)
            self.assertIsNone(h["packet"])
            self.assertTrue(h["redacted"])
        priv_tl = [it for it in red["timeline"] if it["kind"] == "private"]
        self.assertTrue(priv_tl)
        for it in priv_tl:
            self.assertEqual(it["label"], "私有草稿")
        self.assertNotIn(draft[:10], __import__("json").dumps(red, ensure_ascii=False))
        self.assertEqual(red["summary"], full["summary"])


if __name__ == "__main__":
    unittest.main()
