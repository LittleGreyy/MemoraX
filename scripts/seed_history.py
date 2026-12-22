"""预置历史种子脚本：把「调研 → 产品 → 写作」21 天的演示历史灌进 MemoraX。

【重要声明 · 红线】本脚本写入的全部内容都是**演示剧本的预置数据**，不是真实调研、
不是真实用户反馈。每条记忆的 metadata.origin 都是 "preset:demo-history-v1"，本地账本
的 seeded 段也会记账。答辩时必须说明：这些是预置历史，现场由 2 号编排实时产生的是另一部分。

用法：
    python scripts/seed_history.py --dry-run     # 不连真服务、不写账本，用假服务走一遍看清单
    python scripts/seed_history.py               # 真写（需要 .env 里的 MEMORAX_API_KEY）
    python scripts/seed_history.py --list        # 只列出预置清单，不写
可选：
    --seed-name demo-history-v1   种子批次名（账本按它记已灌条目）
    --ledger PATH                 账本路径（默认仓库根目录 conflict_ledger.json）

幂等 / 可续跑：每条写成功后立刻在账本 seeded[seed_name] 里记一笔；重跑时已记过的条目
直接跳过，所以中途失败再跑不会重复写入。注意 MemoraX 没有删除接口，真要重灌请换
--seed-name（或换 app_id）——别在答辩现场重灌。
"""

import argparse
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.memory_store import MemoryStore, SHARED_USER  # noqa: E402

SEED_NAME = "demo-history-v1"
ORIGIN = "preset:demo-history-v1"

# 每条：(item_id, 距今天数, agent, session_id, fact_key, source, claim, content)
# content 里写清楚事实、出处、理由；claim 是同 fact_key 冲突比对的规范说法。
# 时间线：第 1-7 天调研（researcher）→ 第 8-14 天产品（pm）→ 第 15-21 天写作（writer）
FACTS = [
    # ---- 调研阶段（researcher）----
    ("researcher-budget", 20, "researcher", "seed-s1-research", "budget", "预置剧本·访谈记录",
     "3000",
     "调研结论：小程序首期预算上限 3000 元，来自学生会创业基金（预置剧本数据，非真实调研）。"),
    ("researcher-users", 20, "researcher", "seed-s1-research", "users", "预置剧本·访谈记录",
     "本校大二大三学生",
     "目标用户：本校大二、大三学生，年均教材支出约 600 元（预置剧本数据）。"),
    ("researcher-pain", 19, "researcher", "seed-s1-research", "pain_point", "预置剧本·访谈记录",
     "新书贵且二手交易信息乱",
     "用户痛点：新书贵，一门课三本新书约 180 元；二手书交易靠微信群，信息乱、约见面难（预置剧本数据）。"),
    ("researcher-market", 18, "researcher", "seed-s1-research", "market_size", "预置剧本·估算",
     "校内年流通规模约20万元",
     "市场估算：校内每年二手教材流通规模约 20 万元，按 5% 服务费算年收入约 1 万元（预置剧本估算，未核实）。"),
    ("researcher-competitor", 17, "researcher", "seed-s1-research", "competitor", "预置剧本·竞品分析",
     "校内微信群与闲鱼",
     "竞品：闲鱼、转转品类杂不限定校内；校内微信群没有搜索、没有信用记录（预置剧本数据）。"),
    ("researcher-constraint", 16, "researcher", "seed-s1-research", "constraint_school",
     "预置剧本·校方规定", "不得摆摊且只能用微信支付",
     "校方约束：校外人员不得进宿舍区摆摊；小程序只能用微信支付通道（预置剧本数据）。"),
    ("researcher-sample", 15, "researcher", "seed-s1-research", "research_sample", "预置剧本·方法说明",
     "演示用样本说明",
     "调研方法说明：剧本设定为深访 12 人、问卷 86 份，这是预置剧本的数字，不代表真实调研结果。"),
    # ---- 产品阶段（pm）----
    ("pm-mvp", 12, "pm", "seed-s2-product", "mvp_scope", "预置剧本·产品评审",
     "只做开学季教材专区",
     "MVP 范围：只做「开学季教材专区」——发布二手书、按书名或课程搜索、站内私信、线下自提（预置剧本数据）。"),
    ("pm-out", 12, "pm", "seed-s2-product", "out_of_scope", "预置剧本·产品评审",
     "不做支付物流和多校区",
     "首版不做：在线支付、物流配送、多校区（理由：超出 3000 元预算和 4 周排期，预置剧本数据）。"),
    ("pm-schedule", 11, "pm", "seed-s2-product", "schedule", "预置剧本·排期表",
     "4周排期",
     "排期：第 1-2 周原型与开发，第 3 周在 2 个班级内测，第 4 周开学季上线（预置剧本数据）。"),
    ("pm-revenue", 10, "pm", "seed-s2-product", "revenue_model", "预置剧本·产品评审",
     "首版不抽成",
     "盈利模式：首版不抽成，靠学生会补贴；验证留存后再考虑 3% 服务费（预置剧本数据）。"),
    ("pm-platform", 9, "pm", "seed-s2-product", "platform", "预置剧本·技术选型",
     "微信小程序加云开发",
     "技术选型：微信小程序加云开发，先不单独做 App（理由：开发量最小，预置剧本数据）。"),
    ("pm-metrics", 8, "pm", "seed-s2-product", "success_metrics", "预置剧本·目标设定",
     "4周300用户200书目50单",
     "成功指标：上线 4 周内 300 个注册用户、200 条在售书目、成交 50 单（预置剧本数据）。"),
    # ---- 写作阶段（writer）----
    ("writer-positioning", 4, "writer", "seed-s3-writing", "positioning", "预置剧本·立项书草稿",
     "只服务本校学生的教材循环平台",
     "立项书定位：只服务本校学生的教材循环平台，开学季 3 天完成交易（预置剧本数据）。"),
    ("writer-risks", 3, "writer", "seed-s3-writing", "risks", "预置剧本·立项书草稿",
     "开学季流量集中且书源不足",
     "主要风险：开学季流量集中、冷启动书源不足；对策是先收 50 本学长书做种子库存（预置剧本数据）。"),
    ("writer-milestone", 2, "writer", "seed-s3-writing", "milestone", "预置剧本·立项评审",
     "12月19日立项评审通过",
     "里程碑：12 月 19 日立项评审通过，进入开发（预置剧本数据）。"),
]

# 交接包：两条，researcher → pm（第 13 天）、pm → writer（第 5 天）
# cited_memory_ids 填上面 fact_key，稳定可对账，不依赖 MemoraX 生成的随机 id
HANDOFFS = [
    {
        "item_id": "handoff-researcher-pm", "days_ago": 13,
        "from_agent": "researcher", "to_agent": "pm", "session_id": "seed-handoff-1",
        "packet": {
            "task": "把调研结论交给产品，确定 MVP 范围、预算与排期",
            "confirmed_facts": [
                "目标用户：本校大二、大三学生，年均教材支出约 600 元",
                "用户痛点：新书贵，二手书交易靠微信群，信息乱、约见面难",
                "首期预算上限 3000 元（学生会创业基金）",
            ],
            "key_decisions": [
                "先做教材这一刚需品类，不做全品类二手（理由：品类越散越难冷启动）",
            ],
            "open_questions": [
                "预算 3000 元够不够同时做开发与推广？",
                "首版要不要在线支付？",
            ],
            "next_steps": [
                "产品在 3 天内给出 MVP 范围",
                "确认排期与成功指标",
            ],
            "cited_memory_ids": ["users", "pain_point", "budget", "competitor"],
            "dont_repeat": "不要重新做用户访谈；不要重复验证「新书贵」这个结论",
        },
    },
    {
        "item_id": "handoff-pm-writer", "days_ago": 5,
        "from_agent": "pm", "to_agent": "writer", "session_id": "seed-handoff-2",
        "packet": {
            "task": "根据产品决策撰写立项书，每条结论标注来源",
            "confirmed_facts": [
                "MVP 只做开学季教材专区：发布、搜索、站内私信、线下自提",
                "首版不做在线支付、物流配送、多校区",
                "4 周排期：2 周开发、1 周内测、1 周上线",
            ],
            "key_decisions": [
                "首版不抽成，靠学生会补贴（理由：用户规模比收入更优先）",
                "技术选型微信小程序加云开发（理由：开发量最小）",
            ],
            "open_questions": [
                "立项书里预算写 3000 还是按新口径调整？",
                "种子库存 50 本书从哪来？",
            ],
            "next_steps": [
                "3 天内交立项书初稿",
                "把风险与对策写进第 3 章",
            ],
            "cited_memory_ids": ["mvp_scope", "out_of_scope", "schedule", "revenue_model", "platform"],
            "dont_repeat": "不要重新讨论 MVP 范围；不要推翻已定的技术选型",
        },
    },
]

# 私有专项记忆：各自的草稿，仅本人可读（预置也要有私有域，才能演示隔离）
PRIVATE_NOTES = [
    ("private-researcher-1", 20, "researcher", "seed-s1-research",
     "访谈原声草稿（预置剧本）：有同学说「一门课三本书，新书就要 180 块」；另一位说「群里收书全靠刷屏」。"),
    ("private-researcher-2", 18, "researcher", "seed-s1-research",
     "调研备忘（预置剧本）：问卷回收率偏低，样本以本班同学为主，结论只能当参考。"),
    ("private-pm-1", 12, "pm", "seed-s2-product",
     "产品脑暴草稿（预置剧本）：纠结过要不要做在线支付，为了压预算先砍掉。"),
    ("private-writer-1", 5, "writer", "seed-s3-writing",
     "立项书提纲草稿（预置剧本）：1 背景与痛点 / 2 产品方案 / 3 风险与对策 / 4 预算与排期。"),
]


def _ts_ms(days_ago, now):
    """距现在 N 天的那个时间点，转 13 位毫秒时间戳（预置历史用过去时间入库）。"""
    dt = now - timedelta(days=days_ago)
    return int(dt.timestamp() * 1000)


def seed(store, seed_name=SEED_NAME, now=None, log=print):
    """把预置历史写进 store。返回统计 dict。已记过的条目跳过（可续跑）。"""
    now = now or datetime.now(timezone.utc)
    stats = {"facts_written": 0, "facts_skipped": 0, "handoffs_written": 0,
             "handoffs_skipped": 0, "private_written": 0, "private_skipped": 0}

    for item_id, days_ago, agent, session, fact_key, source, claim, content in FACTS:
        if store.is_seeded(item_id, seed_name):
            stats["facts_skipped"] += 1
            continue
        store.write_core(content, agent_id=agent, session_id=session, fact_key=fact_key,
                         source=source, claim=claim, check_conflict=False,
                         timestamp_ms=_ts_ms(days_ago, now), origin=ORIGIN)
        store.mark_seeded(seed_name, item_id)
        stats["facts_written"] += 1
        log(f"  [核心] {fact_key:<18} {agent:<10} {source}")

    for h in HANDOFFS:
        if store.is_seeded(h["item_id"], seed_name):
            stats["handoffs_skipped"] += 1
            continue
        store.write_handoff(from_agent=h["from_agent"], to_agent=h["to_agent"],
                            session_id=h["session_id"], packet=h["packet"],
                            timestamp_ms=_ts_ms(h["days_ago"], now), origin=ORIGIN)
        store.mark_seeded(seed_name, h["item_id"])
        stats["handoffs_written"] += 1
        log(f"  [交接] {h['from_agent']} → {h['to_agent']} ({h['item_id']})")

    for item_id, days_ago, agent, session, content in PRIVATE_NOTES:
        if store.is_seeded(item_id, seed_name):
            stats["private_skipped"] += 1
            continue
        store.write_private(agent, content, session_id=session,
                            timestamp_ms=_ts_ms(days_ago, now), origin=ORIGIN)
        store.mark_seeded(seed_name, item_id)
        stats["private_written"] += 1
        log(f"  [私有] {agent:<10} {item_id}")

    return stats


def verify(store, log=print):
    """灌完后抽查一次：核心检索、交接包、私有隔离各看一眼。返回是否全部通过。"""
    ok = True
    hits = store.search_core("预算 3000", top_k=5)
    keys = [store._metadata(h).get("fact_key") for h in hits]
    log(f"  抽查 search_core('预算 3000') → fact_key={keys}")
    if "budget" not in keys:
        log("  [警告] 没搜到 budget")
        ok = False
    pm_handoff = store.read_handoff("pm", top_k=3)
    log(f"  抽查 read_handoff('pm') → {len(pm_handoff)} 条")
    if not pm_handoff:
        log("  [警告] pm 没读到交接包")
        ok = False
    leaks = store.search_private("pm", "访谈原声", top_k=3)
    leaked = [h for h in leaks if not store.can_read("pm", h)]
    if leaked or any("访谈原声" in str(h.get("memory", "")) for h in leaks):
        log("  [警告] pm 读到了 researcher 的私有记忆")
        ok = False
    else:
        log(f"  抽查 search_private('pm') → {len(leaks)} 条（都是 pm 自己的，读不到 researcher 的私有草稿）")
    snap = store.ledger_snapshot()
    log(f"  账本统计: {snap['summary']}")
    return ok


def main(argv=None):
    parser = argparse.ArgumentParser(description="灌入演示用预置历史（声明：全部为预置剧本数据）")
    parser.add_argument("--dry-run", action="store_true", help="用假服务走一遍，不连真服务、不写账本")
    parser.add_argument("--list", action="store_true", help="只列出预置清单，不写入")
    parser.add_argument("--seed-name", default=SEED_NAME)
    parser.add_argument("--ledger", default=str(ROOT / "conflict_ledger.json"))
    args = parser.parse_args(argv)

    print("=" * 60)
    print("声明：下面灌入的全部是演示剧本的预置数据，不是真实调研/真实用户反馈。")
    print("      每条都带 metadata.origin=preset:demo-history-v1，账本 seeded 段有记录。")
    print("=" * 60)

    if args.list:
        print(f"核心事实 {len(FACTS)} 条：")
        for item_id, days, agent, _, fact_key, source, claim, _ in FACTS:
            print(f"  -{days:>2}天  {fact_key:<18} {agent:<10} claim={claim}  出处={source}")
        print(f"交接包 {len(HANDOFFS)} 条：")
        for h in HANDOFFS:
            print(f"  -{h['days_ago']:>2}天  {h['from_agent']} → {h['to_agent']}")
        print(f"私有专项记忆 {len(PRIVATE_NOTES)} 条")
        return 0

    if args.dry_run:
        from src.fake_memorax import FakeMemorax
        tmp = tempfile.mkdtemp()
        ledger = os.path.join(tmp, "conflict_ledger.json")
        store = MemoryStore(client=FakeMemorax(), ledger_path=ledger)
        print(f"[dry-run] 假服务 + 临时账本，不调真实接口，不写 {args.ledger}")
        stats = seed(store, args.seed_name)
        print(f"[dry-run] 写入统计: {stats}")
        verify(store)
        return 0

    if not os.environ.get("MEMORAX_API_KEY") and not (ROOT / ".env").is_file():
        print("没找到 MEMORAX_API_KEY（.env 或环境变量），先跑 --dry-run 看清单。")
        return 2
    store = MemoryStore(ledger_path=args.ledger)
    already = store.ledger.get("seeded", {}).get(args.seed_name, [])
    total = len(FACTS) + len(HANDOFFS) + len(PRIVATE_NOTES)
    print(f"开始灌入 seed_name={args.seed_name}（账本里已记 {len(already)}/{total} 条，已记的会跳过）")
    stats = seed(store, args.seed_name)
    print(f"写入统计: {stats}")
    verify(store)
    print("完成。现场演示数据到此就绪；冲突场景留给 2 号实时触发（旧说法 budget=3000 已在库里）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
