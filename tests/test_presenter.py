"""呈现层（3 号）后端测试：离线假服务 + 临时账本，不连真实 MemoraX。

运行：python -m unittest tests.test_presenter -v
覆盖：预置状态、步骤顺序、交接、冲突、裁决、结果变化、引用溯源、持久化、真实模式拒绝重置。
"""

import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.fake_memorax import FakeMemorax  # noqa: E402
from src.memory_store import MemoryStore  # noqa: E402
from webapp import bootstrap  # noqa: E402
from webapp import server as server_mod  # noqa: E402
from webapp.bootstrap import build_service  # noqa: E402
from webapp.server import make_server  # noqa: E402
from webapp.service import DemoError, PresenterService  # noqa: E402


# ---------- 真实模式分场测试用的「假真实客户端」 ----------
# 所有实例共用同一个 FakeMemorax「账号库」：模拟真实 MemoraX —— 同一账号下换 Key 读到的
# 还是同一批远端记忆，所以各场之间只能靠 app_id 命名空间隔离（这正是要验证的）。
_SHARED_FAKE = {"m": None}


class _FakeLiveClient:
    """签名和 MemoraxClient 一样，但不联网、瞬时完成。"""

    def __init__(self, api_key=None, base_url=None):
        self.api_key = api_key
        if _SHARED_FAKE["m"] is None:
            _SHARED_FAKE["m"] = FakeMemorax()

    def add_and_wait(self, *args, **kwargs):
        return _SHARED_FAKE["m"].add_and_wait(*args, **kwargs)

    def search(self, *args, **kwargs):
        return _SHARED_FAKE["m"].search(*args, **kwargs)


def _wait_for(cond, timeout=15.0, interval=0.05):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(interval)
    return cond()


class PresenterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.paths = dict(
            live=False,
            ledger_path=os.path.join(self.tmp, "ledger.json"),
            snapshot_path=os.path.join(self.tmp, "state.json"),
            log_path=os.path.join(self.tmp, "log.json"),
        )
        self.svc = build_service(**self.paths)

    # ---- 初始状态（预置历史 16 + 2 + 4）----
    def test_initial_state_is_seeded_preset(self):
        s = self.svc.state()
        self.assertEqual(s["step"], 0)
        self.assertEqual(s["mode"], "offline")
        self.assertEqual(s["summary"]["facts_count"], 16)
        self.assertEqual(s["summary"]["preset_facts"], 16)
        self.assertEqual(s["summary"]["live_facts"], 0)
        self.assertEqual(s["summary"]["seeded_count"], 22)
        self.assertEqual(s["summary"]["open_conflicts"], 0)
        self.assertTrue(all(f["preset"] for f in s["facts"]))
        self.assertEqual({h["id"] for h in s["handoffs"]}, {"handoff-researcher-pm", "handoff-pm-writer"})
        self.assertTrue(all(h["preset"] and h["memory_id"] for h in s["handoffs"]))
        self.assertEqual({k: v["count"] for k, v in s["private"].items()},
                         {"researcher": 2, "pm": 1, "writer": 1})
        self.assertEqual(len(s["conclusions"]), 6)
        self.assertTrue(all(c["status"] == "valid" for c in s["conclusions"]))

    def test_permissions_annotation(self):
        s = self.svc.state()
        for aid, info in s["private"].items():
            for item in info["items"]:
                self.assertEqual(item["readable_by"], [aid])
        for h in s["handoffs"]:
            self.assertEqual(h["readable_by"], [h["to_agent"]])
        # 1 号 can_read 与呈现层标注一致
        hits = self.svc.store.read_handoff("writer", top_k=3)
        self.assertTrue(any("立项书" in h["memory"] for h in hits))
        for h in hits:
            self.assertTrue(self.svc.store.can_read("writer", h))
            self.assertFalse(self.svc.store.can_read("researcher", h))

    # ---- 步骤顺序 ----
    def test_steps_must_run_in_order(self):
        # 第 0 步直接点冲突 / 点结果变化（不按路径走）→ 409 out_of_order
        with self.assertRaises(DemoError) as ctx:
            self.svc.step_conflict()
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.extra["code"], "out_of_order")
        with self.assertRaises(DemoError) as ctx:
            self.svc.step_outcome()
        self.assertEqual(ctx.exception.extra["code"], "out_of_order")
        # 交接之后、冲突之前不能先裁决
        self.svc.step_handoff()
        with self.assertRaises(DemoError) as ctx:
            self.svc.resolve({"winner_claim": "8000", "reason": "评审会拍板决定"})
        self.assertEqual(ctx.exception.extra["code"], "out_of_order")

    # ---- 第 1 步：交接 ----
    def test_step_handoff_keeps_preset_handoff_intact(self):
        """现场写一份同方向（pm → writer）交接包后，预置交接包不能被顶掉。"""
        s0 = self.svc.state()
        preset_before = next(h for h in s0["handoffs"] if h["id"] == "handoff-pm-writer")
        self.svc.step_handoff()
        s1 = self.svc.state()
        preset_after = next(h for h in s1["handoffs"] if h["id"] == "handoff-pm-writer")
        live = next(h for h in s1["handoffs"] if h["id"] == "live-handoff-pm-writer")
        self.assertTrue(preset_after["preset"])
        self.assertEqual(preset_after["memory_id"], preset_before["memory_id"])
        self.assertEqual(preset_after["text"], preset_before["text"])
        self.assertIn("根据产品决策撰写立项书", preset_after["text"])
        self.assertFalse(live["preset"])
        self.assertNotEqual(live["memory_id"], preset_after["memory_id"])
        self.assertIn("撰写《校园二手书小程序立项书 v1》", live["text"])
        # 协议层默认仍按方向只留最新（2 号语义），全量查询才拿得到两份
        self.assertEqual(len(self.svc.store.read_handoff("writer", top_k=5)), 1)
        self.assertEqual(len(self.svc.store.read_handoff("writer", top_k=5, latest_per_direction=False)), 2)

    def test_step_handoff_writes_packet_and_live_facts(self):
        r = self.svc.step_handoff()
        self.assertEqual(r["step"], 1)
        s = self.svc.state()
        self.assertEqual(s["summary"]["live_facts"], 2)
        self.assertEqual(s["summary"]["live_handoffs"], 1)
        self.assertEqual(s["summary"]["facts_count"], 18)
        live_handoff = [h for h in s["handoffs"] if not h["preset"]]
        self.assertEqual(len(live_handoff), 1)
        self.assertEqual((live_handoff[0]["from_agent"], live_handoff[0]["to_agent"]), ("pm", "writer"))
        self.assertTrue(live_handoff[0]["memory_id"])
        # 现场交接包的结构化 packet 要能取到（否则前端点开是空壳）
        pk = live_handoff[0]["packet"]
        self.assertIsInstance(pk, dict)
        for k in ("task", "confirmed_facts", "key_decisions", "open_questions", "next_steps"):
            self.assertIn(k, pk)
        self.assertTrue(all(isinstance(pk[k], list) and pk[k] for k in ("confirmed_facts", "key_decisions")))
        # 条目开头的「(2) 」编号要剥掉，但正文开头的数字不能吃（「4 周排期」不能变「周排期」）
        self.assertTrue(any(f.startswith("4 周排期") for f in pk["confirmed_facts"]), pk["confirmed_facts"])
        self.assertFalse(any(f.lstrip().startswith("(") for f in pk["confirmed_facts"]))
        # 写作 Agent 真的能从 1 号协议层读到新交接包，别的 Agent 读不到
        hits = self.svc.store.read_handoff("writer", top_k=5)
        self.assertTrue(any("撰写《校园二手书小程序立项书 v1》" in h["memory"] for h in hits))
        self.assertFalse(any("撰写《校园二手书小程序立项书 v1》" in h["memory"]
                             for h in self.svc.store.read_handoff("researcher", top_k=5)))
        # 幂等：再点一次不重复写
        again = self.svc.step_handoff()
        self.assertTrue(again["already"])
        self.assertEqual(self.svc.state()["summary"]["facts_count"], 18)
        # 新结论都有效
        live = [c for c in s["conclusions"] if not c["preset"]]
        self.assertEqual({c["id"] for c in live}, {"live-writer-v1-budget", "live-writer-v1-scope"})
        self.assertTrue(all(c["status"] == "valid" for c in live))

    # ---- 第 2 步：冲突 ----
    def test_step_conflict_detects_and_marks_stale_conclusions(self):
        self.svc.step_handoff()
        r = self.svc.step_conflict()
        self.assertTrue(r["detected"])
        self.assertEqual(sorted(r["claims"]), ["3000", "8000"])
        s = self.svc.state()
        self.assertEqual(s["summary"]["open_conflicts"], 1)
        entry = s["conflicts"]["budget"]
        self.assertEqual([c["claim"] for c in entry["claims"]], ["3000", "8000"])
        self.assertTrue(all(c["source"] for c in entry["claims"]))
        budget = next(f for f in s["facts"] if f["fact_key"] == "budget")
        self.assertEqual(budget["status"], "conflict")
        stale = {c["id"] for c in s["conclusions"] if c["status"] == "stale"}
        self.assertEqual(stale, {"preset-researcher-budget", "live-writer-v1-budget", "live-pm-review-budget"})
        # 冲突期间旧说法的记忆还在库里（1 号协议层不合并、不删除）
        hits = self.svc.search_preview("小程序首期预算上限 3000")
        self.assertTrue(any(h["claim"] == "3000" for h in hits["hits"]))

    # ---- 第 3 步：裁决 ----
    def test_resolve_validation(self):
        self.svc.step_handoff()
        self.svc.step_conflict()
        for payload, code in [
            ({"winner_claim": "8000"}, "reason_too_short"),
            ({"reason": "评审会拍板决定的"}, "missing_winner"),
            ({"winner_claim": "9999", "reason": "评审会拍板决定的"}, "bad_winner"),
        ]:
            with self.assertRaises(DemoError) as ctx:
                self.svc.resolve(payload)
            self.assertEqual(ctx.exception.extra["code"], code)
            self.assertEqual(ctx.exception.status, 400)

    def _resolve(self, winner="8000"):
        self.svc.step_handoff()
        self.svc.step_conflict()
        return self.svc.resolve({
            "winner_claim": winner, "resolver": "pm",
            "reason": "评审会口径更新且来源明确，以评审会决议为准。" if winner == "8000"
            else "追加预算未形成书面纪要，维持调研口径。",
        })

    def test_resolve_filters_search_and_writes_supersedes(self):
        r = self._resolve("8000")
        self.assertEqual(r["resolution"]["winner_claim"], "8000")
        self.assertEqual(r["resolution"]["supersedes"], "budget")
        s = self.svc.state()
        self.assertEqual(s["summary"]["resolved_conflicts"], 1)
        self.assertEqual(s["summary"]["open_conflicts"], 0)
        budget = next(f for f in s["facts"] if f["fact_key"] == "budget")
        self.assertEqual((budget["status"], budget["claim"]), ("resolved", "8000"))
        # 检索验证：裁决后旧说法被账本屏蔽，只剩裁决记录
        hits = self.svc.search_preview("小程序首期预算上限 3000")["hits"]
        budget_hits = [h for h in hits if h["fact_key"] == "budget"]
        self.assertTrue(budget_hits)
        self.assertTrue(all(h["is_resolution"] for h in budget_hits))
        self.assertTrue(all(h["claim"] == "8000" for h in budget_hits))
        self.assertFalse(any("小程序首期预算上限 3000" in h["text"] for h in budget_hits))
        # 幂等 / 防重复裁决
        with self.assertRaises(DemoError) as ctx:
            self.svc.resolve({"winner_claim": "8000", "reason": "再来一次裁决看看"})
        self.assertEqual(ctx.exception.extra["code"], "already_resolved")

    def test_resolve_recovers_when_ledger_already_resolved(self):
        """账本里已裁决、现场快照还停在第 2 步（上次裁决写库成功但快照没落盘）：
        不报错、不重复写库，把账本裁决认领成第 3 步，后面还能继续走第 4 步。"""
        self._resolve("8000")
        with open(self.paths["ledger_path"], encoding="utf-8") as f:
            ledger_before = json.load(f)
        # 模拟 resolve() 里写库成功后 _save_state() 失败回滚：现场状态退回第 2 步
        self.svc._live_state["step"] = 2
        self.svc._live_state["resolution"] = None
        self.svc._state_cache = None
        s = self.svc.state()
        self.assertEqual((s["step"], s["finished"]), (2, False))
        r = self.svc.resolve({"winner_claim": "8000", "reason": "评审会口径更新且来源明确。"})
        self.assertTrue(r.get("recovered"))
        res = r["resolution"]
        self.assertEqual((res["winner_claim"], res["supersedes"], res["resolver"]), ("8000", "budget", "pm"))
        self.assertTrue(res["reason"])
        self.assertIsNone(res["preview_before"])
        s2 = self.svc.state()
        self.assertEqual((s2["step"], s2["finished"]), (3, True))
        self.assertEqual(s2["resolution"]["recovered"], True)
        self.assertEqual(s2["verification"]["resolved"], True)
        self.assertIsNone(s2["verification"]["before"])
        self.assertTrue(s2["verification"]["after"])
        # 账本没被重复写：裁决结果原样不变
        with open(self.paths["ledger_path"], encoding="utf-8") as f:
            ledger_after = json.load(f)
        self.assertEqual(ledger_before["conflicts"]["budget"]["resolved"],
                         ledger_after["conflicts"]["budget"]["resolved"])
        # 认领之后还能继续走第 4 步
        o = self.svc.step_outcome()
        self.assertEqual((o["step"], o["winner"]), (4, "8000"))

    def test_offline_restart_keeps_memories_in_fake_memorax(self):
        """离线服务重启（重新 build_service，同一份账本/快照）：FakeMemorax 里的记忆不丢，
        交接包、私有草稿、检索都还在（以前重启后这几项会变成 0）。"""
        s0 = self.svc.state()
        self.assertEqual((len(s0["handoffs"]), sum(v["count"] for v in s0["private"].values())), (2, 4))
        self.svc.step_handoff()
        s1 = self.svc.state()
        live_h = next(h for h in s1["handoffs"] if not h["preset"])
        self.assertTrue(live_h["text"])
        svc2 = build_service(**self.paths)
        s2 = svc2.state()
        self.assertEqual(s2["step"], 1)
        self.assertEqual(len(s2["handoffs"]), 3)
        live2 = next(h for h in s2["handoffs"] if not h["preset"])
        self.assertEqual(live2["memory_id"], live_h["memory_id"])
        self.assertEqual({k: v["count"] for k, v in s2["private"].items()},
                         {"researcher": 2, "pm": 1, "writer": 1})
        self.assertTrue(svc2.search_preview("小程序首期预算上限 3000")["hits"])
        # reset 会连同落盘文件一起清空重灌，重启后不会读回旧现场记忆
        svc2.reset()
        s3 = build_service(**self.paths).state()
        self.assertEqual((s3["step"], len(s3["handoffs"]), sum(v["count"] for v in s3["private"].values())),
                         (0, 2, 4))

    # ---- 第 4 步：结果变化（两个胜者分支）----
    def test_outcome_when_8000_wins(self):
        self._resolve("8000")
        r = self.svc.step_outcome()
        self.assertEqual((r["step"], r["winner"]), (4, "8000"))
        s = self.svc.state()
        self.assertEqual(s["summary"]["archived_count"], 1)
        self.assertTrue(self.svc.store.is_archived("draft_budget"))
        keys = {f["fact_key"]: f for f in s["facts"]}
        self.assertNotIn("draft_budget", keys)
        self.assertEqual(keys["budget_final"]["claim"], "8000 元（评审会口径）")
        self.assertEqual(s["superseded"], {"live-writer-v1-budget": "live-writer-v2-budget"})
        concl = {c["id"]: c for c in s["conclusions"]}
        self.assertEqual(concl["live-writer-v1-budget"]["status"], "invalid")
        self.assertEqual(concl["live-writer-v1-budget"]["superseded_by"], "live-writer-v2-budget")
        self.assertEqual(concl["live-writer-v2-budget"]["status"], "valid")
        self.assertEqual(concl["live-writer-v2-review"]["status"], "valid")
        self.assertEqual(concl["preset-researcher-budget"]["status"], "invalid")
        # 引用溯源：v2 定稿指向裁决记录 + budget_final
        self.assertEqual(concl["live-writer-v2-budget"]["cites"], ["budget", "budget_final"])
        hits = self.svc.search_preview("预算")["hits"]
        fks = [h["fact_key"] for h in hits]
        self.assertIn("budget_final", fks)
        self.assertNotIn("draft_budget", fks)

    def test_outcome_when_3000_wins(self):
        self._resolve("3000")
        r = self.svc.step_outcome()
        self.assertEqual(r["winner"], "3000")
        s = self.svc.state()
        keys = {f["fact_key"]: f for f in s["facts"]}
        self.assertEqual(keys["budget_final"]["claim"], "3000 元（调研口径，裁决维持）")
        self.assertEqual(keys["budget"]["claim"], "3000")
        self.assertEqual(s["superseded"], {})
        concl = {c["id"]: c for c in s["conclusions"]}
        self.assertEqual(concl["live-writer-v2-budget"]["status"], "valid")
        self.assertEqual(concl["live-writer-v1-budget"]["status"], "valid")  # 胜者与 v1 一致
        self.assertEqual(concl["preset-researcher-budget"]["status"], "valid")
        self.assertEqual(concl["live-pm-review-budget"]["status"], "invalid")

    # ---- 时间轴（21 天回放数据） ----
    def test_timeline_lists_preset_events_sorted(self):
        s = self.svc.state()
        tl = s["timeline"]
        self.assertEqual(len(tl), 22)  # 16 事实 + 2 交接 + 4 私有
        kinds = {k: sum(1 for x in tl if x["kind"] == k) for k in ("fact", "handoff", "private")}
        self.assertEqual(kinds, {"fact": 16, "handoff": 2, "private": 4})
        self.assertTrue(all(x["preset"] for x in tl))
        times = [x["at"] for x in tl]
        self.assertEqual(times, sorted(times))
        # 现场推进后时间轴多出：2 条现场事实 + 1 份现场交接；冲突写入后 budget 也被标成现场（8000 这条说法）
        self.svc.step_handoff()
        self.svc.step_conflict()
        s2 = self.svc.state()
        self.assertEqual(len(s2["timeline"]), 22 + 3)
        self.assertEqual(sum(1 for x in s2["timeline"] if not x["preset"]), 4)
        self.assertTrue(any(x["kind"] == "fact" and x["fact_key"] == "budget" and not x["preset"]
                            for x in s2["timeline"]))
        self.svc.resolve({"winner_claim": "8000", "resolver": "pm", "reason": "评审会口径更新且来源明确"})
        s3 = self.svc.state()
        self.assertTrue(any(x["kind"] == "resolve" for x in s3["timeline"]))
        self.svc.step_outcome()
        s4 = self.svc.state()
        self.assertTrue(any(x["kind"] == "fact" and x["fact_key"] == "budget_final" for x in s4["timeline"]))
        times = [x["at"] for x in s4["timeline"]]
        self.assertEqual(times, sorted(times))

    # ---- 持久化 / 重置 / 真实模式 ----
    def test_state_persists_across_reload(self):
        self._resolve("8000")
        self.svc.step_outcome()
        reloaded = build_service(**self.paths)
        s = reloaded.state()
        self.assertEqual(s["step"], 4)
        self.assertTrue(s["finished"])
        self.assertEqual(s["resolution"]["winner_claim"], "8000")
        self.assertEqual(s["summary"]["resolved_conflicts"], 1)

    def test_reset_restores_preset_state(self):
        self._resolve("8000")
        self.svc.step_outcome()
        r = self.svc.reset()
        self.assertTrue(r["ok"])
        s = self.svc.state()
        self.assertEqual(s["step"], 0)
        self.assertEqual(s["summary"]["facts_count"], 16)
        self.assertEqual(s["summary"]["open_conflicts"], 0)
        self.assertEqual(s["summary"]["resolved_conflicts"], 0)
        self.assertEqual(s["conflicts"], {})
        self.assertEqual(len(s["conclusions"]), 6)
        self.assertEqual(len(s["handoffs"]), 2)
        # 重置后还能再演一遍
        self.assertEqual(self.svc.step_handoff()["step"], 1)

    def test_live_mode_refuses_reset(self):
        svc = PresenterService(self.svc.store, live=True,
                               state_path=os.path.join(self.tmp, "live_state.json"))
        with self.assertRaises(DemoError) as ctx:
            svc.reset()
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.extra["code"], "reset_forbidden")

    # ---- 第 1 轮修复回归：精确匹配 / top_k 校验 / Key 识别 / 重试幂等 ----
    def test_same_claim_is_exact_not_prefix(self):
        """「8」不能当成「8000」，「30000」不能当成「3000」（旧实现前缀匹配会误采信）。"""
        self.assertTrue(PresenterService._same_claim("8000", "8000"))
        self.assertTrue(PresenterService._same_claim(" 8000 ", "8000"))
        self.assertTrue(PresenterService._same_claim("8000 元（评审会口径）", "8000元(评审会口径)"))
        self.assertFalse(PresenterService._same_claim("8", "8000"))
        self.assertFalse(PresenterService._same_claim("8000", "8"))
        self.assertFalse(PresenterService._same_claim("30000", "3000"))
        self.assertFalse(PresenterService._same_claim("", ""))
        self.svc.step_handoff()
        self.svc.step_conflict()
        with self.assertRaises(DemoError) as ctx:
            self.svc.resolve({"winner_claim": "8", "reason": "评审会拍板决定的"})
        self.assertEqual(ctx.exception.extra["code"], "bad_winner")
        with self.assertRaises(DemoError) as ctx:
            self.svc.resolve({"winner_claim": "30000", "reason": "评审会拍板决定的"})
        self.assertEqual(ctx.exception.extra["code"], "bad_winner")

    def test_search_preview_bad_top_k_is_400(self):
        for bad in ("abc", True, False, [], {}, float("nan"), float("inf")):
            with self.assertRaises(DemoError) as ctx:
                self.svc.search_preview("预算", bad)
            self.assertEqual(ctx.exception.status, 400)
            self.assertEqual(ctx.exception.extra["code"], "bad_top_k")
        # None / 数字字符串 / 浮点 / 越界值都按容错处理，不抛错
        for ok in (None, "6", 6, 6.0, 0, 999):
            r = self.svc.search_preview("预算", ok)
            self.assertIn("hits", r)

    def test_state_carries_mode_note(self):
        s = self.svc.state()
        self.assertIn("mode_note", s)
        self.assertIn("离线", s["mode_note"])
        self.assertIsNone(s["seeding"])   # 离线模式没有「分场灌预置历史」这回事

    def test_has_real_key_rejects_placeholder_and_empty_env(self):
        """只有 .env 存在不算数：占位符 / 空值 / 没有该项都要回退离线。"""
        env_file = os.path.join(self.tmp, ".env")
        cases = [
            ("MEMORAX_API_KEY=your_api_key_here\n", False),
            ("MEMORAX_API_KEY=\n", False),
            ("MEMORAX_API_KEY=\"  \"\n", False),
            ("OTHER=1\n", False),
            ("MEMORAX_API_KEY=sk-real-looking-key-123\n", True),
        ]
        with mock.patch.object(bootstrap, "ROOT", bootstrap.Path(self.tmp)), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MEMORAX_API_KEY", None)
            for text, expect in cases:
                with open(env_file, "w", encoding="utf-8") as f:
                    f.write(text)
                self.assertEqual(bootstrap.has_real_key(), expect, text)
                ok, note = bootstrap.key_status()
                self.assertEqual(ok, expect, text)
                self.assertTrue(note)
                self.assertNotIn("sk-real-looking-key-123", note)  # 说明里绝不回显 Key
            # 没有 .env 且环境变量为空 → 离线
            os.remove(env_file)
            self.assertFalse(bootstrap.has_real_key())

    def test_runtime_key_and_remember_key(self):
        """页面里填的 Key：只在内存生效、说明不回显；勾「记住」只改 .env 里的 Key 一行。"""
        bootstrap.clear_runtime_key()
        try:
            with mock.patch.object(bootstrap, "ROOT", bootstrap.Path(self.tmp)):
                env_file = os.path.join(self.tmp, ".env")
                with open(env_file, "w", encoding="utf-8") as f:
                    f.write("OTHER=1\nMEMORAX_API_KEY=old-key-123\n")
                self.assertEqual(bootstrap.clean_key("  "), "")
                self.assertEqual(bootstrap.clean_key("your_api_key_here"), "")
                self.assertEqual(bootstrap.clean_key(' "sk-new-key-456" '), "sk-new-key-456")
                # 含换行 / 空格 / 控制字符的「Key」会让 .env 被注入额外配置行 → 必须拒绝
                self.assertEqual(bootstrap.clean_key("sk-abc\nT7_SHARED_USER=evil"), "")
                self.assertEqual(bootstrap.clean_key("sk-abc\r\nOPENAI_API_KEY=x"), "")
                self.assertEqual(bootstrap.clean_key("sk abc"), "")
                self.assertEqual(bootstrap.clean_key("sk-abc\x00"), "")
                bootstrap.set_runtime_key("sk-typed-789")
                ok, note, src = bootstrap.key_info()
                self.assertTrue(ok)
                self.assertEqual(src, "input")
                self.assertNotIn("sk-typed-789", note)      # 说明里绝不回显 Key
                bootstrap.remember_key("sk-new-key-456")
                with open(env_file, encoding="utf-8") as f:
                    text = f.read()
                self.assertIn("OTHER=1", text)              # 其它配置保留
                self.assertEqual(text.count("MEMORAX_API_KEY="), 1)
                self.assertIn("MEMORAX_API_KEY=sk-new-key-456", text)
                self.assertNotIn("old-key-123", text)
                self.assertEqual(bootstrap._dotenv_key(env_file), "sk-new-key-456")
        finally:
            bootstrap.clear_runtime_key()

    def test_private_count_dedupes_split_hits_by_write_id(self):
        """真实服务会把一次写入拆成多条命中（同 write_id）：私有草稿计数不能翻倍。"""
        # 同内容 + 同时间戳 → 同一 write_id（模拟真实服务一次写入返回原文 + 摘要两条 fact）
        ts = 1766000000000
        self.svc.store.write_private("researcher", "私有草稿分叉测试", session_id="s", timestamp_ms=ts)
        self.svc.store.write_private("researcher", "私有草稿分叉测试", session_id="s", timestamp_ms=ts)
        self.svc._invalidate(state=True, private=True)
        raw = self.svc.store.search_private("researcher", "草稿 备忘 提纲 记录", top_k=10)
        raw_ids = [self.svc.store._metadata(h).get("write_id") or h.get("id") for h in raw]
        self.assertEqual(len(raw), 4)          # 未去重：2 条预置 + 2 条同 write_id 的分叉命中
        self.assertEqual(len(set(raw_ids)), 3)
        s = self.svc.state()
        self.assertEqual(s["private"]["researcher"]["count"], 3)   # 2 条预置 + 1 条（不是 4）

    def test_retry_after_state_save_failure_is_idempotent(self):
        """写库成功但现场快照落盘失败 → 状态回滚；重试时不再重复写库。"""
        real_save = self.svc._save_state

        def boom():
            raise OSError("disk full")

        with mock.patch.object(self.svc, "_save_state", side_effect=boom):
            with self.assertRaises(OSError):
                self.svc.step_handoff()
        self.assertEqual(self.svc.state()["step"], 0)
        # 库里的 2 条事实和 1 份交接包已经写进去了；重试不应再增加
        facts_after_fail = len(self.svc.store.list_facts())
        self.assertEqual(facts_after_fail, 18)
        self.svc._save_state = real_save
        r = self.svc.step_handoff()
        self.assertEqual(r["step"], 1)
        s = self.svc.state()
        self.assertEqual(s["summary"]["live_facts"], 2)
        self.assertEqual(s["summary"]["live_handoffs"], 1)
        self.assertEqual(s["summary"]["facts_count"], 18)
        self.assertEqual(len(s["conclusions"]), 8)

    def test_retry_conflict_after_state_save_failure_is_idempotent(self):
        self.svc.step_handoff()
        real_save = self.svc._save_state

        def boom():
            raise OSError("disk full")

        with mock.patch.object(self.svc, "_save_state", side_effect=boom):
            with self.assertRaises(OSError):
                self.svc.step_conflict()
        self.assertEqual(self.svc.state()["step"], 1)
        self.svc._save_state = real_save
        r = self.svc.step_conflict()
        self.assertTrue(r["detected"])
        self.assertEqual(sorted(r["claims"]), ["3000", "8000"])
        s = self.svc.state()
        self.assertEqual(s["summary"]["open_conflicts"], 1)
        entry = s["conflicts"]["budget"]
        self.assertEqual([c["claim"] for c in entry["claims"]], ["3000", "8000"])

    # ---- 第 1 天 / 空实现测试 ----
    def test_day_one_empty_store_admits_it_has_nothing(self):
        """空库：把记忆换成空白，Agent 必须承认没有依据，不能凭空给数字。"""
        r = self.svc.day_one()
        self.assertTrue(r["read_only"])
        self.assertTrue(r["sandbox"])
        self.assertEqual(r["empty"]["store"]["facts"], 0)
        self.assertEqual(r["empty"]["citations"], [])
        self.assertEqual(r["empty"]["recalled_count"], {"core": 0, "handoff": 0, "private": 0})
        self.assertIn("不能凭空下结论", r["empty"]["answer"])
        self.assertFalse(r["empty"]["inherited_handoff"])

    def test_day_one_one_memory_then_accumulated(self):
        """第 1 天只有 1 条记忆 → 1 条引用；当前演示库（21 天）→ 引用更多且继承交接包。"""
        r = self.svc.day_one("首期预算上限多少？")
        self.assertEqual(r["one"]["store"]["facts"], 1)
        self.assertEqual([c["fact_key"] for c in r["one"]["citations"]], ["first_memory"])
        self.assertEqual(r["one"]["store"]["handoffs"], 0)
        self.assertGreaterEqual(len(r["memory"]["citations"]), 1)
        self.assertTrue(r["memory"]["inherited_handoff"])
        self.assertEqual(r["memory"]["store"]["facts"], 16)
        # 第 21 天库里的交接包数 = 预置 2 份（不是写死的 +2：走完交接后会变成 3）
        self.assertEqual(r["memory"]["store"]["handoffs"], 2)
        self.svc.step_handoff()
        r2 = self.svc.day_one("首期预算上限多少？")
        self.assertEqual(r2["memory"]["store"]["handoffs"], 3)
        # 同一道题，引用数随记忆积累单调变多：0 → 1 → N
        self.assertLess(len(r["empty"]["citations"]), len(r["one"]["citations"]))
        self.assertLess(len(r["one"]["citations"]), len(r["memory"]["citations"]))

    def test_day_one_is_read_only_and_isolated(self):
        """沙盘不写演示库：账本、快照、日志都不变。"""
        ledger_before = open(self.svc.store.ledger_path, encoding="utf-8").read()
        state_before = self.svc.state()
        self.svc.day_one("目标用户是谁？")
        self.svc.day_one("立项书里预算、目标用户和 MVP 范围怎么写？", agent_id="writer", claim="预算 8000 元")
        self.assertEqual(open(self.svc.store.ledger_path, encoding="utf-8").read(), ledger_before)
        state_after = self.svc.state()
        self.assertEqual(state_after["summary"]["facts_count"], 16)
        self.assertEqual(state_after["summary"]["live_facts"], 0)
        self.assertEqual(state_after["step"], state_before["step"])
        self.assertEqual(len(self.svc.store.list_facts()), 16)
        # 现场日志没有多出任何事件（day_one 是只读的）
        log_path = os.path.join(self.tmp, "log.json")
        self.assertFalse(os.path.exists(log_path) and os.path.getsize(log_path) > 2)

    def test_day_one_question_limits_and_fallbacks(self):
        # 空问题 → 用预置第一题；未知 agent → 回退到该题角色
        r = self.svc.day_one("", agent_id="nobody")
        self.assertEqual(r["question"], "首期预算上限多少？")
        self.assertEqual(r["agent_id"], "pm")
        # 预置题不传 agent 时按题目各自标的角色答（不再一律落到默认题的角色）
        self.assertEqual(self.svc.day_one("目标用户是谁？")["agent_id"], "researcher")
        self.assertEqual(self.svc.day_one("立项书里预算、目标用户和 MVP 范围怎么写？")["agent_id"], "writer")
        self.assertEqual(self.svc.day_one("排期多久？")["agent_id"], "pm")
        # 超长问题 → 400 question_too_long
        with self.assertRaises(DemoError) as ctx:
            self.svc.day_one("问" * 200)
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(ctx.exception.extra["code"], "question_too_long")
        # 第一条记忆的说法留空 → 用默认值；超长 → 截断到 80 字
        r = self.svc.day_one(claim="  ")
        self.assertEqual(r["claim"], "首期预算 3000 元（学生会创业基金上限）")
        r = self.svc.day_one(claim="长" * 200)
        self.assertEqual(len(r["claim"]), 80)

    def test_state_day_one_payload_and_eval_summary(self):
        s = self.svc.state()
        d = s["day_one"]
        self.assertEqual(len(d["questions"]), 3)
        self.assertEqual(d["max_question"], 120)
        self.assertIn("default_claim", d)
        # web/eval_report.json 存在时带 summary（有/无记忆五项指标）
        if os.path.exists(os.path.join(ROOT, "web", "eval_report.json")):
            self.assertIsNotNone(d["eval"])
            self.assertIn("with_memory", d["eval"])
            self.assertEqual(d["eval"]["with_memory"]["citation_rate_pct"], 100.0)
            self.assertEqual(d["eval"]["without_memory"]["citation_rate_pct"], 0.0)


    def test_step_reports_write_progress_while_waiting(self):
        # 写入期间前端轮询 /api/progress 能看到「写到第几条」；结束后立刻清空
        self.assertEqual(self.svc.progress(), {"active": False})
        seen = []
        real = self.svc.store.write_core
        def spy(*a, **kw):
            seen.append(self.svc.progress())
            return real(*a, **kw)
        self.svc.store.write_core = spy
        self.svc.step_handoff()
        self.assertTrue(seen)
        p = seen[0]
        self.assertTrue(p["active"])
        self.assertEqual(p["action"], "handoff")
        self.assertEqual(p["total"], 3)
        self.assertEqual(p["done"], 1)
        self.assertIn("交接包", p["label"])
        self.assertIn("elapsed", p)
        self.assertEqual(self.svc.progress(), {"active": False})

    def test_resolver_must_come_from_contract_identities(self):
        """裁决人不能靠请求体伪装成任意身份：只接受契约列出的 pm / human。"""
        self.svc.step_handoff()
        self.svc.step_conflict()
        with self.assertRaises(DemoError) as ctx:
            self.svc.resolve({"winner_claim": "8000", "resolver": "evil-agent",
                              "reason": "冒充别人来裁决"})
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(ctx.exception.extra["code"], "bad_resolver")
        # 契约里列出的身份（human）仍可裁决
        res = self.svc.resolve({"winner_claim": "8000", "resolver": "human",
                                "reason": "评审会现场拍板决定"})
        self.assertEqual(res["resolution"]["resolver"], "human")


class FastLiveWriteTest(unittest.TestCase):
    """真实模式写入提速：轮询更密 + 落库探测更早，但重试次数 / unverified 记账语义不变。"""

    def test_with_fast_wait_shortens_poll_interval_only(self):
        class FakeCli:
            def __init__(self):
                self.calls = []
            def wait(self, task_id, *, timeout=60, interval=1.5):
                self.calls.append((task_id, timeout, interval))
                return True
        c = bootstrap._with_fast_wait(FakeCli())
        c.wait("t1")
        self.assertEqual(c.calls[-1], ("t1", 60, 0.35))
        c.wait("t2", timeout=30, interval=1.2)
        self.assertEqual(c.calls[-1], ("t2", 30, 1.2))
        # 测试里的假客户端没有 wait 方法：原样返回，不报错
        class NoWait:
            pass
        n = NoWait()
        self.assertIs(bootstrap._with_fast_wait(n), n)
        self.assertIsNone(bootstrap._with_fast_wait(None))

    def test_demo_store_probes_sooner_and_still_retries(self):
        class ProbeStore(bootstrap.DemoMemoryStore):
            def __init__(self, hits):
                self.verify_writes = True
                self.unverified_writes = []
                self.hits = list(hits)
                self.adds = 0
                self.probes = 0
                self.sleeps = []
            def _add(self, user_id, content, *, agent_id, session_id, metadata, timestamp_ms=None):
                self.adds += 1
                return "task-%d" % self.adds
            def _landed(self, user_id, content, metadata, *, agent_id=None, session_id=None):
                self.probes += 1
                return self.hits.pop(0) if self.hits else False

        sleeps = []
        with mock.patch.object(bootstrap.time, "sleep", lambda s: sleeps.append(s)):
            # 第二次探测命中：只写一次，没有 unverified；探测间隔是 0.5s / 0.9s
            st = ProbeStore([False, True])
            tid, landed = st._add_verified("tmo-x-core", "内容", agent_id="writer",
                                           session_id="s", metadata={"fact_key": "draft_budget"})
            self.assertEqual((tid, landed), ("task-1", True))
            self.assertEqual(st.adds, 1)
            self.assertEqual(st.probes, 2)
            self.assertEqual(sleeps, [0.5, 0.9])
            self.assertEqual(st.unverified_writes, [])
            # 一直没被索引到：重试 4 次，如实记 1 条 unverified
            sleeps.clear()
            st2 = ProbeStore([])
            tid2, landed2 = st2._add_verified("tmo-x-core", "内容", agent_id="writer",
                                              session_id="s", metadata={"fact_key": "k", "write_id": "w1"})
            self.assertFalse(landed2)
            self.assertEqual(st2.adds, 4)
            self.assertEqual(st2.probes, 8)
            self.assertEqual(len(sleeps), 8)
            self.assertEqual(len(st2.unverified_writes), 1)
            self.assertEqual(st2.unverified_writes[0]["write_id"], "w1")

    def test_demo_store_landed_does_not_accept_old_claim_of_same_fact_key(self):
        """同 fact_key 的旧说法不能被当成本次写入落库（否则静默丢弃 8000 会被误判成功）。"""
        fake = FakeMemorax()
        old_meta = {"domain": "core", "fact_key": "budget", "claim": "3000",
                    "write_id": "old-write", "written_at": "2026-12-01T00:00:00+00:00"}
        fake.add_and_wait("tmo-landed-core", "调研结论：首期预算上限 3000 元",
                          agent_id="researcher", session_id="s", app_id="t7-agent-memory",
                          metadata=old_meta)
        store = bootstrap.DemoMemoryStore(client=fake,
                                          ledger_path=os.path.join(tempfile.mkdtemp(), "landed.json"),
                                          app_id="t7-agent-memory")
        new_meta = {"domain": "core", "fact_key": "budget", "claim": "8000",
                    "write_id": "new-write", "written_at": "2026-12-02T00:00:00+00:00"}
        content = "产品评审会拍板：首期预算调整为 8000 元"
        # 库里只有 budget=3000 的旧记录 → 不能被当成 8000 已落库
        self.assertFalse(store._landed("tmo-landed-core", content, new_meta))
        # 旧说法即使同 fact_key / 同正文片段，只要 claim 不同也不算
        self.assertFalse(store._landed(
            "tmo-landed-core", "调研结论：首期预算上限 3000 元",
            {"domain": "core", "fact_key": "budget", "claim": "8000", "write_id": "new-write"}))
        # 新说法真的落库后（write_id 或同 claim 命中）才返回 True
        fake.add_and_wait("tmo-landed-core", content, agent_id="pm", session_id="s",
                          app_id="t7-agent-memory", metadata=new_meta)
        self.assertTrue(store._landed("tmo-landed-core", content, new_meta))


class PresenterHttpTest(unittest.TestCase):
    """HTTP 层边界：用真实 socket 起一个临时端口，只测路由与错误码。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.server = make_server(
            host="127.0.0.1", port=0,
            ledger_path=os.path.join(cls.tmp, "ledger.json"),
            snapshot_path=os.path.join(cls.tmp, "state.json"),
            log_path=os.path.join(cls.tmp, "log.json"),
            live=False,
        )
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def _req(self, method, path, body=None, scope=True, token="auto"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = {}
            if body is not None:
                headers["Content-Type"] = "application/json"
            if token == "auto":
                token = self.server.api_token
            if token:
                headers["X-MemoraX-Token"] = token
            if scope:
                headers["X-MemoraX-Scope"] = "console"
            payload = json.dumps(body).encode("utf-8") if body is not None else None
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
        finally:
            conn.close()

    def test_api_token_required_and_injected_into_page(self):
        """H3：/api/*（除公开的 /api/health）必须带页面令牌；令牌只注入同源 HTML。"""
        st, data = self._req("GET", "/api/state", token=None)
        self.assertEqual(st, 401)
        self.assertEqual(data["code"], "unauthorized")
        st, data = self._req("GET", "/api/state", token="wrong-token")
        self.assertEqual(st, 401)
        st, data = self._req("GET", "/api/progress", token=None)
        self.assertEqual(st, 401)
        st, data = self._req("POST", "/api/demo/step", {"action": "handoff"}, token=None)
        self.assertEqual(st, 401)
        # /api/health 公开（open_demo 探端口模式要用）
        st, data = self._req("GET", "/api/health", token=None)
        self.assertEqual(st, 200)
        self.assertEqual(data["mode"], "offline")
        # 页面 HTML 里注入同一个令牌 meta；直接打开页面就能用
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", "/")
            resp = conn.getresponse()
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
        finally:
            conn.close()
        self.assertIn('<meta name="memorax-token" content="%s">' % self.server.api_token, html)
        # 静态资源（app.js / card.html）也注入，说明卡页面能读状态
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", "/card.html")
            resp = conn.getresponse()
            card = resp.read().decode("utf-8")
        finally:
            conn.close()
        self.assertIn('name="memorax-token"', card)

    def test_private_text_redacted_unless_console_scope(self):
        """H3：带令牌但没声明控制台视角时只返回计数与结构，不下发私有草稿 / 交接包正文。"""
        st, full = self._req("GET", "/api/state", scope=True)
        self.assertEqual(st, 200)
        draft = full["private"]["researcher"]["items"][0]["text"]
        self.assertTrue(draft)
        self.assertIn("text", full["handoffs"][0])
        self.assertIsNotNone(full["handoffs"][0]["packet"])

        st, red = self._req("GET", "/api/state", scope=False)
        self.assertEqual(st, 200)
        self.assertEqual(red["summary"]["preset_private"], 4)       # 计数照常
        self.assertEqual(red["summary"]["preset_handoffs"], 2)
        for aid, info in red["private"].items():
            for item in info["items"]:
                self.assertNotIn("text", item)
                self.assertTrue(item["redacted"])
                self.assertGreater(item["chars"], 0)
                self.assertEqual(item["readable_by"], [aid])
        for h in red["handoffs"]:
            self.assertNotIn("text", h)
            self.assertIsNone(h["packet"])
            self.assertTrue(h["redacted"])
        for it in red["timeline"]:
            if it["kind"] == "private":
                self.assertEqual(it["label"], "私有草稿")
        blob = json.dumps(red, ensure_ascii=False)
        self.assertNotIn(draft[:10], blob)                          # 正文没有漏出去
        # 带 Console 视角才拿得到正文（演示总控台页面用）
        self.assertIn(draft, json.dumps(full, ensure_ascii=False))

    def test_search_top_k_edges(self):
        status, data = self._req("POST", "/api/search", {"query": "预算"})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        # 显式 null 走默认 8，不 500
        status, data = self._req("POST", "/api/search", {"query": "预算", "top_k": None})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        # 非数字 → 400 bad_top_k（旧实现会 ValueError 冒成 500）
        status, data = self._req("POST", "/api/search", {"query": "预算", "top_k": "abc"})
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])
        self.assertEqual(data["code"], "bad_top_k")

    def test_bad_json_and_unknown_action(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("POST", "/api/search", body=b"{not json",
                         headers={"Content-Type": "application/json",
                                  "X-MemoraX-Token": self.server.api_token})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 400)
            resp.read()
        finally:
            conn.close()
        status, data = self._req("POST", "/api/demo/step", {"action": "nope"})
        self.assertEqual(status, 400)
        self.assertEqual(data["code"], "bad_action")

    def test_request_origin_host_and_content_type_guard(self):
        """本机接口挡跨站写与 DNS rebinding：跨源 Origin / 非 JSON 请求体 / 非本机 Host 都拒绝。"""
        def post(headers, body=None):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            try:
                payload = json.dumps(body if body is not None else {"mode": "offline"}).encode("utf-8")
                conn.request("POST", "/api/mode", body=payload, headers=headers)
                resp = conn.getresponse()
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw else {})
            finally:
                conn.close()

        # 跨源 Origin → 403（任意网页不能借浏览器改本地服务状态）
        st, data = post({"Content-Type": "application/json", "Origin": "https://evil.example"})
        self.assertEqual(st, 403)
        self.assertEqual(data["code"], "bad_origin")
        # 跨站 no-cors 只能发 text/plain：非 JSON → 415
        st, data = post({"Content-Type": "text/plain"})
        self.assertEqual(st, 415)
        self.assertEqual(data["code"], "bad_content_type")
        # 同源 Origin 正常放行（带页面令牌）
        st, data = post({"Content-Type": "application/json; charset=utf-8",
                         "X-MemoraX-Token": self.server.api_token,
                         "Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(st, 200)
        self.assertEqual(data["mode"], "offline")
        # DNS rebinding：Host 不是本机 → 403（GET 状态也读不到）
        import socket
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
            s.sendall(b"GET /api/state HTTP/1.1\r\nHost: evil.example\r\nConnection: close\r\n\r\n")
            raw = s.recv(4096)
        self.assertIn(b"403", raw.split(b"\r\n", 1)[0])

    def test_health_and_state(self):
        status, data = self._req("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(data["mode"], "offline")
        status, data = self._req("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(data["step"], 0)
        self.assertIn("mode_note", data)
        self.assertIn("day_one", data)

    def test_day_one_route(self):
        status, data = self._req("POST", "/api/day-one", {})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["empty"]["citations"], [])
        self.assertEqual(data["one"]["store"]["facts"], 1)
        self.assertGreaterEqual(len(data["memory"]["citations"]), 1)
        # 自定义问题 + 角色
        status, data = self._req("POST", "/api/day-one", {"question": "排期多久？", "agent_id": "pm"})
        self.assertEqual(status, 200)
        self.assertEqual(data["question"], "排期多久？")
        self.assertEqual(data["agent_id"], "pm")
        # 超长问题 → 400
        status, data = self._req("POST", "/api/day-one", {"question": "问" * 200})
        self.assertEqual(status, 400)
        self.assertEqual(data["code"], "question_too_long")
        # 非字符串问题按空处理 → 用预置第一题，不 500
        status, data = self._req("POST", "/api/day-one", {"question": 123, "agent_id": ["x"]})
        self.assertEqual(status, 200)
        self.assertEqual(data["question"], "首期预算上限多少？")
        self.assertEqual(data["agent_id"], "pm")


class LiveRunPerKeyTest(unittest.TestCase):
    """真实模式按 Key 分场：每个 Key 一场、一个独立命名空间；换 Key / 新开一场 = 从第 0 步重来。

    不联网：bootstrap.MemoraxClient 换成 _FakeLiveClient（所有场共用同一个假「账号库」，
    模拟「换 Key 读到的仍是同一批远端记忆」——隔离只靠 app_id 命名空间）。
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        _SHARED_FAKE["m"] = None
        bootstrap.clear_runtime_key()
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        os.environ.pop("MEMORAX_API_KEY", None)
        self.addCleanup(env.stop)
        root = mock.patch.object(bootstrap, "ROOT", bootstrap.Path(self.tmp))
        root.start()
        self.addCleanup(root.stop)
        client = mock.patch.object(bootstrap, "MemoraxClient", _FakeLiveClient)
        client.start()
        self.addCleanup(client.stop)
        self.addCleanup(bootstrap.clear_runtime_key)

    def _seeded(self, svc):
        return _wait_for(lambda: (svc.state().get("seeding") or {}).get("done"), timeout=15)

    def test_key_fingerprint_is_stable_and_hides_key(self):
        fp = bootstrap.key_fingerprint("sk-live-key-aaa")
        self.assertEqual(fp, bootstrap.key_fingerprint("  sk-live-key-aaa  "))
        self.assertEqual(len(fp), 10)
        self.assertNotEqual(fp, bootstrap.key_fingerprint("sk-live-key-bbb"))
        self.assertNotIn("sk-live", fp)
        self.assertNotIn("aaa", fp)

    def test_new_key_gets_own_namespace_and_preset_history(self):
        svc = build_service(live=True, api_key="sk-live-key-aaa")
        self.assertTrue(svc.live)
        self.assertEqual(svc.run_no, 1)
        fp = bootstrap.key_fingerprint("sk-live-key-aaa")
        self.assertEqual(svc.store.app_id, f"t7-agent-memory-{fp[:8]}-r1")
        # 这一场有自己的 user_id 命名空间（1 号按 user_id 做语义去重，必须和白纸命名空间隔开）
        shared_user, private_prefix = bootstrap.run_namespace(fp, 1)
        self.assertEqual(shared_user, f"t7-mem-{fp[:8]}-r1-core")
        self.assertEqual(private_prefix, f"t7-mem-{fp[:8]}-r1-private-")
        meta = bootstrap.read_run_meta(svc.run_meta_path)
        self.assertEqual(meta["shared_user"], shared_user)
        self.assertEqual(meta["private_prefix"], private_prefix)
        # 账本 / 快照落在 runs/live/<指纹>/r1 下，不再是仓库根目录那一份
        self.assertIn(os.path.join("runs", "live", fp, "r1"), os.path.abspath(svc.store.ledger_path))
        self.assertEqual(svc.run_meta_path, os.path.join(self.tmp, "runs", "live", fp, "r1", "meta.json"))
        # 后台把 22 条预置历史灌进这一场；灌完 step 0 就是完整的 16 + 2 + 4
        self.assertTrue(self._seeded(svc))
        s = svc.state()
        self.assertEqual(s["step"], 0)
        self.assertEqual(s["summary"]["facts_count"], 16)
        self.assertEqual(s["summary"]["preset_handoffs"], 2)
        self.assertEqual(s["summary"]["preset_private"], 4)
        self.assertEqual(s["summary"]["seeded_count"], 22)
        self.assertEqual(s["seeding"]["written"], 22)
        self.assertEqual(s["seeding"]["total"], 22)
        self.assertTrue(s["seeding"]["done"])
        self.assertFalse(s["seeding"]["active"])
        self.assertEqual(s["seeding"]["run"], 1)
        # 22 条确实写进了这一场自己的命名空间（不是 1 号默认的 t7-mem-v8-*）
        mems = _SHARED_FAKE["m"].mems
        self.assertTrue(any(m["user_id"] == shared_user for m in mems))
        self.assertTrue(any(m["user_id"] == private_prefix + "researcher" for m in mems))
        self.assertFalse(any(m["user_id"].startswith("t7-mem-v8") for m in mems))
        # 同一把 Key 再进：还是这一场（进度不丢、不重复开）
        again = build_service(live=True, api_key="sk-live-key-aaa")
        self.assertEqual(again.run_no, 1)
        self.assertEqual(again.store.app_id, svc.store.app_id)
        self.assertEqual(again.state()["step"], 0)

    def test_live_run_can_walk_all_steps_after_seed(self):
        svc = build_service(live=True, api_key="sk-live-key-walk")
        self.assertTrue(self._seeded(svc))
        self.assertEqual(svc.step_handoff()["step"], 1)
        r = svc.step_conflict()
        self.assertTrue(r["detected"])
        self.assertEqual(sorted(r["claims"]), ["3000", "8000"])
        res = svc.resolve({"winner_claim": "8000", "reason": "评审会拍板把预算调到 8000"})
        self.assertEqual(res["step"], 3)
        self.assertEqual(svc.step_outcome()["step"], 4)
        s = svc.state()
        self.assertEqual(s["step"], 4)
        self.assertTrue(s["finished"])
        self.assertEqual(s["summary"]["resolved_conflicts"], 1)
        self.assertEqual(s["summary"]["live_facts"], 3)   # budget / doc_progress / budget_final

    def test_switch_key_restarts_and_new_run_gives_fresh_namespace(self):
        a = build_service(live=True, api_key="sk-live-key-aaa")
        self.assertTrue(self._seeded(a))
        a.step_handoff()
        a.step_conflict()
        a.resolve({"winner_claim": "8000", "reason": "评审会决定按 8000 执行"})
        a.step_outcome()
        self.assertEqual(a.state()["step"], 4)
        fp_a = bootstrap.key_fingerprint("sk-live-key-aaa")
        # 换一把 Key：它自己的一场，从第 0 步开始，命名空间不同（同一远端账号库互不串）
        b = build_service(live=True, api_key="sk-live-key-bbb")
        self.assertEqual(b.run_no, 1)
        self.assertNotEqual(b.store.app_id, a.store.app_id)
        self.assertTrue(self._seeded(b))
        sb = b.state()
        self.assertEqual(sb["step"], 0)
        self.assertFalse(sb["finished"])
        self.assertEqual(sb["summary"]["facts_count"], 16)
        self.assertEqual(sb["summary"]["resolved_conflicts"], 0)
        self.assertEqual(sb["summary"]["preset_handoffs"], 2)
        # 切回原来的 Key：还是它自己的第 1 场，进度不丢
        a2 = build_service(live=True, api_key="sk-live-key-aaa")
        self.assertEqual(a2.run_no, 1)
        self.assertEqual(a2.store.app_id, a.store.app_id)
        self.assertEqual(a2.state()["step"], 4)
        # 同一个 Key 新开一场（new_run=True）：第 2 场、新命名空间、第 0 步
        a3 = build_service(live=True, api_key="sk-live-key-aaa", new_run=True)
        self.assertEqual(a3.run_no, 2)
        self.assertEqual(a3.store.app_id, f"t7-agent-memory-{fp_a[:8]}-r2")
        self.assertEqual(bootstrap.live_current_run_no(fp_a), 2)
        self.assertTrue(self._seeded(a3))
        s3 = a3.state()
        self.assertEqual(s3["step"], 0)
        self.assertFalse(s3["finished"])
        self.assertEqual(s3["summary"]["facts_count"], 16)
        self.assertEqual(s3["summary"]["resolved_conflicts"], 0)
        # 旧场材料还在磁盘上（没删），只是不再是当前场
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "runs", "live", fp_a, "r1", "ledger.json")))

    def test_steps_refused_while_history_is_still_seeding(self):
        meta_path = os.path.join(self.tmp, "runs", "live", "manual", "r1", "meta.json")
        os.makedirs(os.path.dirname(meta_path), exist_ok=True)
        meta = {"fp": "manual", "run": 1, "app_id": "t7-agent-memory-manual-r1",
                "seed": {"status": "seeding", "written": 3, "total": 22, "error": None}}
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f)
        store = MemoryStore(client=FakeMemorax(),
                            ledger_path=os.path.join(self.tmp, "manual-ledger.json"),
                            app_id="t7-agent-memory-manual-r1")
        svc = PresenterService(store, live=True, state_path=os.path.join(self.tmp, "manual-state.json"))
        svc.run_meta_path = meta_path
        s = svc.state()
        self.assertEqual(s["seeding"]["written"], 3)
        self.assertTrue(s["seeding"]["active"])
        self.assertFalse(s["seeding"]["done"])
        for call in (svc.step_handoff, svc.step_conflict, svc.step_outcome):
            with self.assertRaises(DemoError) as ctx:
                call()
            self.assertEqual(ctx.exception.status, 409)
            self.assertEqual(ctx.exception.extra["code"], "seeding_in_progress")
        with self.assertRaises(DemoError) as ctx:
            svc.resolve({"winner_claim": "8000", "reason": "评审会拍板把预算调到 8000"})
        self.assertEqual(ctx.exception.extra["code"], "seeding_in_progress")
        # 写完 → 状态里变 done，守卫解除（step 还是 0，所以下一步是 out_of_order 而不是 seeding）
        meta["seed"] = {"status": "done", "written": 22, "total": 22, "error": None}
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f)
        s2 = svc.state()
        self.assertTrue(s2["seeding"]["done"])
        self.assertFalse(s2["seeding"]["active"])
        with self.assertRaises(DemoError) as ctx:
            svc.step_conflict()
        self.assertEqual(ctx.exception.extra["code"], "out_of_order")


class LiveRunHttpTest(unittest.TestCase):
    """HTTP 层：页面换 Key / 新开一场走通（假客户端顶替真实 MemoraxClient，不联网）。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls._env_backup = os.environ.pop("MEMORAX_API_KEY", None)
        cls._patches = [
            mock.patch.object(bootstrap, "ROOT", bootstrap.Path(cls.tmp)),
            mock.patch.object(bootstrap, "MemoraxClient", _FakeLiveClient),
            mock.patch.object(server_mod, "_probe_live_key", lambda key: None),
        ]
        for p in cls._patches:
            p.start()
        _SHARED_FAKE["m"] = None
        bootstrap.clear_runtime_key()
        cls.server = make_server(
            host="127.0.0.1", port=0, live=False,
            ledger_path=os.path.join(cls.tmp, "off.json"),
            snapshot_path=os.path.join(cls.tmp, "off-state.json"),
            log_path=os.path.join(cls.tmp, "off-log.json"),
        )
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        bootstrap.clear_runtime_key()
        if cls._env_backup is not None:
            os.environ["MEMORAX_API_KEY"] = cls._env_backup
        for p in reversed(cls._patches):
            p.stop()

    def _req(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            headers = {"X-MemoraX-Token": self.server.api_token, "X-MemoraX-Scope": "console"}
            if body is not None:
                headers["Content-Type"] = "application/json"
            payload = json.dumps(body).encode("utf-8") if body is not None else None
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
        finally:
            conn.close()

    def test_change_key_and_new_run_flow(self):
        # 1) 离线起手：没有 seeding 块
        st, data = self._req("GET", "/api/state")
        self.assertEqual(st, 200)
        self.assertEqual(data["mode"], "offline")
        self.assertIsNone(data["seeding"])
        # 1b) 没在写库时，写入进度接口直接说没在写（不阻塞、不拿锁）
        st, prog = self._req("GET", "/api/progress")
        self.assertEqual(st, 200)
        self.assertEqual(prog, {"active": False})
        # 2) 换一把新 Key 进真实模式：为这个 Key 开第 1 场（fresh_run），独立命名空间
        st, data = self._req("POST", "/api/mode", {"mode": "live", "key": "sk-http-key-1"})
        self.assertEqual(st, 200, data)
        self.assertEqual(data["mode"], "live")
        self.assertTrue(data["fresh_run"])
        self.assertEqual(data["run"], 1)
        self.assertTrue(data["app_id"].startswith("t7-agent-memory-"))
        self.assertEqual(data["seeding"]["total"], 22)
        # 等后台把预置历史灌完
        self.assertTrue(_wait_for(lambda: (self._req("GET", "/api/state")[1].get("seeding") or {}).get("done")))
        st, state = self._req("GET", "/api/state")
        self.assertEqual(state["mode"], "live")
        self.assertEqual(state["step"], 0)
        self.assertEqual(state["summary"]["facts_count"], 16)
        self.assertEqual(state["seeding"]["written"], 22)
        app1 = state["app_id"]
        # 3) 同一把 Key 再连：还是第 1 场，不是新开
        st, data = self._req("POST", "/api/mode", {"mode": "live", "key": "sk-http-key-1"})
        self.assertEqual(st, 200, data)
        self.assertFalse(data["fresh_run"])
        self.assertEqual(data["run"], 1)
        self.assertEqual(data["app_id"], app1)
        # 4) 这个 Key 新开一场：第 2 场、新命名空间、回到第 0 步
        st, data = self._req("POST", "/api/demo/reset", {})
        self.assertEqual(st, 200, data)
        self.assertTrue(data["result"]["fresh_run"])
        self.assertEqual(data["result"]["run"], 2)
        self.assertEqual(data["state"]["step"], 0)
        self.assertNotEqual(data["result"]["app_id"], app1)
        # 5) 换另一把 Key：它自己的第 1 场
        st, data = self._req("POST", "/api/mode", {"mode": "live", "key": "sk-http-key-2"})
        self.assertEqual(st, 200, data)
        self.assertTrue(data["fresh_run"])
        self.assertEqual(data["run"], 1)
        self.assertNotEqual(data["app_id"], app1)
        # 6) 切回离线：照旧离线演示
        st, data = self._req("POST", "/api/mode", {"mode": "offline"})
        self.assertEqual(st, 200, data)
        self.assertEqual(data["mode"], "offline")
        st, state = self._req("GET", "/api/state")
        self.assertEqual(state["mode"], "offline")
        self.assertEqual(state["summary"]["facts_count"], 16)


if __name__ == "__main__":
    unittest.main()
