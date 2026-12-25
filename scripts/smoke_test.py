"""快速验证脚本（smoke test）：一条龙跑完记忆协议层全链路，确认 1 号地基能用。

链路：写入 → 检索（核心/私有/交接/权限）→ 冲突检测 → 自动登记 → 裁决（写回 supersedes）
      → 裁决后检索被过滤 → 遗忘 → 容量淘汰 → 预置声明 → 落盘重载

用法：
    python scripts/smoke_test.py --dry-run   # 离线：假服务 + 临时账本，不烧配额、不连网（先跑这个）
    python scripts/smoke_test.py             # 真服务：需要 .env 里的 MEMORAX_API_KEY

安全：真服务模式每次用独立 app_id=t7-agent-memory-smoke-<时间戳> 和独立账本
     conflict_ledger.smoke.json（开跑前清空上次的本地账本），不会污染演示数据
     （演示数据 app_id=t7-agent-memory）。每次 app_id 不同，所以重复跑不会和
     上次冒烟留在 MemoraX 里的记忆互相干扰。MemoraX 没有删除接口，跑完会留下
     几批 smoke_ 前缀的冒烟记忆，属于正常（量很小）。
"""

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.memory_store import CAPACITY, HANDOFF_FIELDS, MemoryStore, iso_from_ms  # noqa: E402

SMOKE_APP_ID = "t7-agent-memory-smoke"
SMOKE_LEDGER = ROOT / "conflict_ledger.smoke.json"
SESSION = "smoke-session"


class Group:
    """一组检查。构造函数里把失败项记下来，最后统一汇总（不会半路中断）。"""

    def __init__(self, title, failed):
        self.title = title
        self.failed = failed
        print(f"\n[{title}]")

    def ok(self, cond, desc, detail=""):
        cond = bool(cond)
        print(f"  {'PASS' if cond else 'FAIL'}  {desc}" + (f"  → {detail}" if detail else ""))
        if not cond:
            self.failed.append(f"{self.title} · {desc}")
        return cond


def run(store, cleanup=None):
    """跑全链路，返回失败项列表。"""
    failed = []
    base_count = store.ledger_snapshot()["summary"]["facts_count"]
    cap = CAPACITY["core_max_facts"]

    def key_of(hit):
        return store._metadata(hit).get("fact_key")

    # 1. 写入共享核心 + 自动冲突登记
    g = Group("1 写入共享核心 + 自动冲突登记（真实写入是异步的，这里会等）", failed)
    t0 = time.time()
    store.write_core("冒烟：调研结论预算 3000 元，来自学生会基金", agent_id="researcher",
                     session_id=SESSION, fact_key="smoke_budget", source="冒烟访谈",
                     claim="3000")
    store.write_core("冒烟：调研访谈确认，目标用户是本校大二和大三的本科生，年均教材支出约 600 元",
                     agent_id="researcher", session_id=SESSION, fact_key="smoke_users",
                     source="冒烟访谈", claim="大二学生")
    g.ok(store.last_conflict is None, "同 fact_key 第一次写入不会被误报冲突")
    store.write_core("冒烟：产品评审提出预算 8000 元", agent_id="pm",
                     session_id=SESSION, fact_key="smoke_budget", source="冒烟评审",
                     claim="8000")
    conflict = store.get_conflict("smoke_budget")
    g.ok(store.last_conflict is not None, "第二次写入不同 claim → 自动检出冲突并登记")
    g.ok(conflict and sorted(x["claim"] for x in conflict["claims"]) == ["3000", "8000"],
         "账本里两边说法都在（不合并）")
    g.ok(conflict and all(x.get("source") for x in conflict["claims"]), "每条说法都有来源",
         " / ".join(f"{x['claim']}@{x['source']}" for x in (conflict or {}).get("claims", [])))
    print(f"  INFO  4 次写入（含轮询）耗时 {time.time() - t0:.1f}s")

    # 2. 检索：核心 / 私有域隔离 / 交接包 / 读权限
    # 真实服务是语义检索：两条不同主题的事实要分开查，一个查询不一定同时召回两条。
    g = Group("2 检索与域隔离", failed)
    budget_hits = store.search_core("调研预算 3000 元 8000 元", top_k=10)
    user_hits = store.search_core("目标用户 大二学生 本科生 教材支出", top_k=10)
    budget_keys = [key_of(h) for h in budget_hits]
    user_keys = [key_of(h) for h in user_hits]
    g.ok("smoke_budget" in budget_keys, "search_core 搜到刚写的预算事实",
         f"命中 fact_key={budget_keys}")
    g.ok("smoke_users" in user_keys, "search_core 搜到刚写的目标用户事实",
         f"命中 fact_key={user_keys}")
    g.ok(all(store._domain(h) != "handoff" for h in budget_hits + user_hits),
         "search_core 不混入交接包")

    # 私有草稿写完整句子：实测真实 MemoraX 会丢弃/不索引过短、信息量太低的内容。
    store.write_private("researcher",
                        "冒烟私有草稿：受访者张三提到，校内二手书交易通常按原价的 8 折成交，"
                        "这条只是个人观察，还没写进共享核心记忆。",
                        session_id=SESSION)
    own = store.search_private("researcher", "冒烟私有草稿 张三 二手书 8 折", top_k=3)
    other = store.search_private("pm", "冒烟私有草稿 张三 二手书 8 折", top_k=3)
    g.ok(len(own) >= 1, "researcher 能搜到自己的私有草稿", f"{len(own)} 条")
    g.ok(len(other) == 0, "pm 搜不到 researcher 的私有域（user_id 隔离）", f"{len(other)} 条")
    priv_hit = own[0] if own else {"user_id": "t7-mem-v7-private-researcher",
                                   "metadata": {"domain": "private"}}
    g.ok(store.can_read("researcher", priv_hit) and not store.can_read("pm", priv_hit),
         "can_read：私有记忆仅本人可读")

    packet = {f: f"冒烟-{f}" for f in HANDOFF_FIELDS}
    packet.update({
        "task": "把调研交给产品",
        # 交接包的 confirmed_facts 不复述核心事实原句：实测真实服务按语义合并 summary 时，
        # 交接包正文若和某条核心事实太像，会把那条核心事实的 summary 吞并进 handoff 域，
        # 导致 search_core 再也搜不到它。这里只写交接本身的结论。
        "confirmed_facts": ["交接材料已按三协议压缩为五条以内要点", "后续评审由产品负责人接手"],
        "cited_memory_ids": ["smoke_budget", "smoke_users"],
    })
    store.write_handoff(from_agent="researcher", to_agent="pm", session_id=SESSION,
                        packet=packet)
    got = store.read_handoff("pm", top_k=3)
    pkt = store.handoff_packet(got[0]) if got else None
    g.ok(got and ((pkt and pkt.get("task") == packet["task"])
                  or "把调研交给产品" in got[0]["memory"]),
         "pm 读到发给自己的交接包", f"{len(got)} 条")
    g.ok(store.read_handoff("writer", top_k=3) == [], "writer 读不到发给 pm 的交接包")
    if got and "把调研交给产品" in got[0]["memory"]:
        # 假服务/未改写正文：校验列表按 (1)(2) 编号成一行
        expected_cf = "；".join(f"({i}) {v}" for i, v in enumerate(packet["confirmed_facts"], 1))
        g.ok(f"已确认事实：{expected_cf}" in got[0]["memory"],
             "交接包字段格式化：列表按 (1)(2) 编号成一行")
    # 真实 MemoraX 会用 LLM 改写正文（7 个字段原文保不住），且丢弃嵌套 dict 的 metadata；
    # 所以结构化 packet 以 JSON 字符串存在 metadata.packet_json 里，这里校验 7 个字段完整保留。
    g.ok(pkt is not None and all(pkt.get(f) == packet[f] for f in HANDOFF_FIELDS),
         "交接包 7 个固定字段结构化保留（真实服务改写正文时靠 metadata.packet_json 还原）")
    if g.ok(bool(got), "交接包检索有结果（后续 can_read 断言基于它）"):
        g.ok(store.can_read("pm", got[0]) and not store.can_read("writer", got[0]),
             "can_read：交接包仅接手方可读")

    r = store.recall("pm", "冒烟 预算 交接包", top_k=3)
    g.ok(set(r) == {"agent_id", "query", "core", "handoff", "private"} and r["handoff"]
         and r["core"] and r["private"] == [],
         "recall 一次返回三类记忆：pm 的 core / handoff 非空，private 是 pm 自己的（空）")
    g.ok(any(key_of(h) == "smoke_budget" for h in r["core"]),
         "pm 通过 recall 的 core 能看到共享核心里的预算事实")

    # 3. 裁决 + 写回 supersedes
    g = Group("3 冲突裁决 → 写回 supersedes → 检索过滤", failed)
    entry = store.get_conflict("smoke_budget") or {"claims": []}
    idx = next(i for i, x in enumerate(entry["claims"]) if x["claim"] == "8000")
    before = [h for h in store.search_core("预算 8000 3000", top_k=10)
              if key_of(h) == "smoke_budget"]
    before_claims = {store._metadata(h).get("claim") for h in before}
    ledger_claims = {c["claim"] for c in entry["claims"]}
    # 真实 MemoraX 会对同一 fact_key 的 summary 做合并/覆盖（实测旧说法在 summary 层消失，
    # 原始对话层 raw 里仍能查到两条），且没有删除/更新接口；所以「两边说法都保留」由本地
    # 冲突账本保证（第 1 步已校验），服务端这里只要求能搜到该事实的当前记录。
    g.ok(before and {"3000", "8000"} <= ledger_claims,
         "裁决前：账本同时保留新旧两种说法，服务端能搜到该事实",
         f"服务端 {len(before)} 条 claims={before_claims}；账本 claims={ledger_claims}")
    resolved = store.resolve_conflict(fact_key="smoke_budget", winner_index=idx,
                                      resolver="pm", reason="评审会拍板", session_id=SESSION)
    g.ok(resolved["resolved"]["winner"] == "8000", "裁决结果记下胜者")
    g.ok(resolved["resolved"]["resolution_task_id"], "裁决写成新记录并等到写入成功")
    g.ok(resolved["resolved"]["supersedes"] == "smoke_budget", "新记录标记 supersedes")
    after = [h for h in store.search_core("预算 8000 3000", top_k=10)
             if key_of(h) == "smoke_budget"]
    g.ok(after and all(store._is_resolution_hit(h, "smoke_budget") for h in after),
         "裁决后：旧说法被账本屏蔽，只留裁决记录", f"{len(after)} 条")
    g.ok(any(store._metadata(h).get("claim") == "8000" for h in after),
         "裁决记录里能看到胜者说法 8000")
    g.ok(store.detect_conflict("smoke_budget", "8000") == [], "已裁决的不再重复报冲突")
    hits = store.search_core("目标用户 大二学生 本科生 教材支出", top_k=10)
    g.ok("smoke_users" in [key_of(h) for h in hits], "裁决不影响其它事实的可见性")

    # 4. 遗忘（软删除）
    g = Group("4 遗忘（软删除，检索时过滤）", failed)
    store.forget("smoke_users", reason="冒烟测试")
    g.ok(store.is_archived("smoke_users"), "is_archived = True")
    keys = [key_of(h) for h in store.search_core("目标用户 大二学生", top_k=10)]
    g.ok("smoke_users" not in keys, "遗忘后 search_core 搜不到", f"命中={keys}")
    g.ok("smoke_users" not in [f["fact_key"] for f in store.list_facts()], "list_facts 也剔除了")

    # 5. 容量淘汰（把上限压低来演示：会淘汰最旧的）
    g = Group("5 容量与淘汰", failed)
    snap = store.ledger_snapshot()
    g.ok(snap["summary"]["capacity"] == cap, f"容量上限 = {cap} 条")
    # 按 fact_key 计数：smoke_budget 写了两条说法但只算 1 条事实（裁决后是裁决记录那 1 条），
    # smoke_users 已遗忘不算，所以可见数 = 原有 + 1
    expected = base_count + 1
    g.ok(snap["summary"]["facts_count"] == expected,
         "可见事实按 fact_key 计数（裁决记录算 1 条，已遗忘不算）",
         f"{snap['summary']['facts_count']} == {expected}")
    store.write_core("冒烟：额外的旧事实", agent_id="writer", session_id=SESSION,
                     fact_key="smoke_extra", source="冒烟", claim="extra",
                     check_conflict=False, timestamp_ms=1577836800000)  # 2020-01-01，最旧
    evicted = store.enforce_capacity(max_facts=expected)
    g.ok(evicted == ["smoke_extra"], "超过上限时淘汰最旧的那条", f"evicted={evicted}")
    g.ok(store.is_archived("smoke_extra"), "淘汰 = 软删除（账本 archived 记一笔）")
    keys = [key_of(h) for h in store.search_core("额外的旧事实", top_k=10)]
    g.ok("smoke_extra" not in keys, "被淘汰的事实检索不到了")

    # 6. 预置声明 + 时间戳
    g = Group("6 预置历史声明与时间戳", failed)
    ts = 1796112000000  # 2026-12-01 08:00 UTC
    # 正文要有实质信息量：实测真实 MemoraX 会把过短/无信息量的内容（如「冒烟：预置历史样例」）
    # 静默丢弃（写入返回 success 但永远搜不到），所以这里写一句完整事实。
    store.write_core("冒烟：预置历史样例，调研阶段记录的样本量是深访 12 人、问卷 86 份",
                     agent_id="researcher", session_id=SESSION,
                     fact_key="smoke_preset", source="预置剧本", claim="preset",
                     check_conflict=False, timestamp_ms=ts, origin="preset:smoke")
    store.mark_seeded("smoke", "smoke_preset")
    g.ok(store.is_seeded("smoke_preset", "smoke"), "mark_seeded / is_seeded 可对账")
    hits = [h for h in store.search_core("预置历史样例 调研 样本量 深访 问卷", top_k=10)
            if key_of(h) == "smoke_preset"]
    if g.ok(hits, "带过去时间戳写入的预置事实能搜到"):
        meta = store._metadata(hits[0])
        g.ok(meta.get("written_at") == iso_from_ms(ts), "metadata.written_at 是传入的绝对时间",
             meta.get("written_at", ""))
        g.ok(meta.get("origin") == "preset:smoke", "metadata.origin 声明了预置来源")
        # 文档：请求级 timestamp 写入的是 event_created_at；created_at 是服务端入库时间，
        # 不保证落在过去（真实服务上 created_at 通常是现在），所以这里查 event_created_at
        g.ok(str(meta.get("event_created_at", "")).startswith("2026-12-01"),
             "event_created_at 落在传入的事件时间（说明 timestamp 生效）",
             str(meta.get("event_created_at", "")))
        g.ok(hits[0].get("created_at") and not str(hits[0].get("created_at")).startswith("1970"),
             "服务端 created_at 是合法入库时间（不要求等于事件时间）",
             hits[0].get("created_at", ""))
    g.ok(any(f["fact_key"] == "smoke_preset" and f["preset"] for f in store.list_facts()),
         "list_facts 标出 preset=True")

    # 7. 只读视图 & 落盘重载
    g = Group("7 账本快照 / 落盘重载", failed)
    snap = store.ledger_snapshot()
    g.ok(snap["summary"]["resolved_conflicts"] >= 1, "快照统计：已裁决冲突 ≥ 1")
    g.ok(snap["summary"]["archived_count"] >= 2, "快照统计：已遗忘 ≥ 2（smoke_users + smoke_extra）")
    g.ok(snap["summary"]["seeded_count"] >= 1, "快照统计：预置条目 ≥ 1")
    if store.ledger_path and os.path.exists(store.ledger_path):
        reloaded = MemoryStore(client=store.client, ledger_path=store.ledger_path,
                               app_id=store.app_id)
        g.ok((reloaded.get_conflict("smoke_budget") or {}).get("resolved", {}).get("winner") == "8000",
             "重开一个 MemoryStore（模拟重启），裁决账本还在")
        g.ok(reloaded.is_archived("smoke_users") and reloaded.is_seeded("smoke_preset"),
             "重载后遗忘与预置声明都在")
    else:
        g.ok(False, "账本文件不存在，无法验证重载")

    if cleanup:
        cleanup()
    return failed


def main(argv=None):
    parser = argparse.ArgumentParser(description="记忆协议层全链路冒烟测试")
    parser.add_argument("--dry-run", action="store_true",
                        help="离线：假服务 + 临时账本，不连真服务、不烧配额")
    args = parser.parse_args(argv)

    print("=" * 60)
    print("冒烟测试：写入 → 检索 → 冲突 → 裁决 → 遗忘 → 容量 → 预置声明 → 重载")
    print("=" * 60)

    if args.dry_run:
        from src.fake_memorax import FakeMemorax
        tmp = tempfile.mkdtemp()
        ledger = os.path.join(tmp, "conflict_ledger.json")
        store = MemoryStore(client=FakeMemorax(), ledger_path=ledger, app_id=SMOKE_APP_ID)
        print(f"[dry-run] 假服务 + 临时账本（{tmp}）；不调真实接口")
        failed = run(store, cleanup=lambda: _rmtree(tmp))
    else:
        if not os.environ.get("MEMORAX_API_KEY") and not (ROOT / ".env").is_file():
            print("没找到 MEMORAX_API_KEY（.env 或环境变量）。先用 --dry-run 离线验证流程。")
            return 2
        # 每次真跑都换一个新 app_id，并清掉上次的冒烟账本：
        # MemoraX 没有删除接口，上次跑留在服务端的冒烟记忆还会被召回；旧账本也带着
        # 上次的裁决/遗忘状态。不这样做的话第二次跑必有 5 项 FAIL（本地已验证过）。
        run_id = time.strftime("%Y%m%d-%H%M%S")
        app_id = f"{SMOKE_APP_ID}-{run_id}"
        try:
            os.remove(SMOKE_LEDGER)
        except FileNotFoundError:
            pass
        except OSError as exc:  # 比如文件被别的程序占着
            print(f"旧冒烟账本删不掉（{exc}），请手动删除 {SMOKE_LEDGER} 后再跑，避免旧状态干扰")
            return 3
        store = MemoryStore(ledger_path=str(SMOKE_LEDGER), app_id=app_id)
        print(f"[真服务] app_id={app_id}，账本={SMOKE_LEDGER}（每次换新 app_id、清空旧账本）")
        print("注意：MemoraX 没有删除接口，每次会留下几批 smoke_ 前缀的记忆（不影响演示数据）")
        failed = run(store, cleanup=None)

    print("\n" + "=" * 60)
    if failed:
        print(f"结果：{len(failed)} 项失败")
        for f in failed:
            print(f"  - {f}")
        return 1
    print("结果：全部通过")
    return 0


def _rmtree(path):
    import shutil
    shutil.rmtree(path, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
