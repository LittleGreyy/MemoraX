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
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from webapp import bootstrap  # noqa: E402
from webapp.bootstrap import build_service  # noqa: E402
from webapp.server import make_server  # noqa: E402
from webapp.service import DemoError, PresenterService  # noqa: E402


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

    def _req(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = {"Content-Type": "application/json"} if body is not None else {}
            payload = json.dumps(body).encode("utf-8") if body is not None else None
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
        finally:
            conn.close()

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
                         headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 400)
            resp.read()
        finally:
            conn.close()
        status, data = self._req("POST", "/api/demo/step", {"action": "nope"})
        self.assertEqual(status, 400)
        self.assertEqual(data["code"], "bad_action")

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


if __name__ == "__main__":
    unittest.main()
