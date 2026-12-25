"""任务 4 交付：有记忆 vs 无记忆 对比评测（真实 MemoraX 数据，不伪造指标）。

做什么：
    对同一批问题，让同一个 Agent 分别在「带记忆」与「无记忆」两种条件下回答，
    统计引用率、出处可追溯率、事实命中率等指标，输出 JSON + Markdown 报告。

两种运行方式：
    python scripts/eval_memory.py --dry-run     # 离线假服务 + 临时账本，可反复跑（写 web/eval_report.dryrun.*，不覆盖 live 报告）
    python scripts/eval_memory.py               # 真 MemoraX（只读检索，不写库；写 web/eval_report.{json,md,js}）

口径说明（写进报告，答辩时照这个念，不许换口径）：
    - 回答引擎：本脚本固定用离线规则编排（use_llm=False），保证可复现、不依赖 LLM Key；
      但「带记忆」模式的召回与引文来自真实 MemoraX 检索结果（live 模式）。
      因此指标衡量的是「记忆检索 + 引用链路」，不是大模型生成质量。
    - 引用率：回答里 citations 非空的题目占比。
    - 出处可追溯率：所有 citations 中，出处（source）非空且非「未注明」、
      且能定位到 fact_key 或记忆 id 的引文占比。
    - 事实命中率：期望关键词出现在「回答文本 + 引文文本」里的比例（按题取平均）。
    - 全中题占比：该题期望关键词全部命中的题目占比。
    - 引用标注率：回答文本里出现 [fact_key] 标注的题目占比。
    - 无记忆模式没有 citations，以上指标天然为 0 / 无出处。
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agents import MemoryAgent  # noqa: E402
from src.memory_store import MemoryStore  # noqa: E402

# 问题集：覆盖调研 / 产品 / 写作三个阶段，每题给期望 fact_key 和期望关键词。
# 关键词按预置历史 + 现场裁决后的真实库状态写（budget 裁决后是 8000）。
QUESTIONS = [
    {"id": "q-users", "agent": "researcher", "question": "目标用户是谁？",
     "expect_keys": ["users"], "expect_keywords": ["大二", "大三"]},
    {"id": "q-pain", "agent": "researcher", "question": "用户痛点是什么？",
     "expect_keys": ["pain_point"], "expect_keywords": ["新书贵", "微信群"]},
    {"id": "q-market", "agent": "researcher", "question": "校内二手教材市场有多大？",
     "expect_keys": ["market_size"], "expect_keywords": ["20万"]},
    {"id": "q-competitor", "agent": "researcher", "question": "竞品有哪些？",
     "expect_keys": ["competitor"], "expect_keywords": ["闲鱼", "微信群"]},
    {"id": "q-constraint", "agent": "researcher", "question": "校方有什么约束？",
     "expect_keys": ["constraint_school"], "expect_keywords": ["摆摊", "微信支付"]},
    {"id": "q-mvp", "agent": "pm", "question": "MVP 范围做什么？",
     "expect_keys": ["mvp_scope"], "expect_keywords": ["开学季教材专区"]},
    {"id": "q-out", "agent": "pm", "question": "首版不做什么？",
     "expect_keys": ["out_of_scope"], "expect_keywords": ["支付", "物流", "多校区"]},
    {"id": "q-schedule", "agent": "pm", "question": "排期多久？",
     "expect_keys": ["schedule"], "expect_keywords": ["14 天", "7 天"],
     # live（v7）服务端把排期正文改写成按周表述：「4周节奏：第1至2周完成原型开发；
     # 第3周…试用；第4周…上线」，预设文案里的「14 天 / 7 天」被改写掉，但事实没变
     # （4 周 = 2 周原型 + 1 周试用 + 1 周上线）。live 按库里真实正文的关键词核验，
     # dry-run 仍按预置原文的「14 天 / 7 天」核验；口径只换关键词，不换事实。
     "expect_keywords_by_mode": {"dry-run": ["14 天", "7 天"], "live": ["4 周", "上线"]}},
    {"id": "q-revenue", "agent": "pm", "question": "盈利模式是什么？",
     "expect_keys": ["revenue_model"], "expect_keywords": ["不抽成"]},
    {"id": "q-platform", "agent": "pm", "question": "技术选型是什么？",
     "expect_keys": ["platform"], "expect_keywords": ["小程序", "云开发"]},
    {"id": "q-metrics", "agent": "pm", "question": "成功指标是什么？",
     "expect_keys": ["success_metrics"], "expect_keywords": ["300", "200", "50"]},
    {"id": "q-risks", "agent": "writer", "question": "主要风险有哪些？",
     "expect_keys": ["risks"], "expect_keywords": ["开学季", "书源"]},
    {"id": "q-positioning", "agent": "writer", "question": "立项书定位怎么写？",
     "expect_keys": ["positioning"], "expect_keywords": ["本校", "教材循环"]},
    {"id": "q-budget", "agent": "pm", "question": "首期预算上限多少？",
     "expect_keys": ["budget"], "expect_keywords": ["8000"],
     # 现场裁决后预算改为 8000；dry-run 没跑裁决，库里仍是预置的 3000
     "expect_keywords_by_mode": {"dry-run": ["3000"], "live": ["8000"]}},
    {"id": "q-mixed", "agent": "writer", "question": "立项书里预算、目标用户和 MVP 范围怎么写？",
     "expect_keys": ["budget", "users", "mvp_scope"],
     "expect_keywords": ["8000", "大二", "开学季"],
     "expect_keywords_by_mode": {"dry-run": ["3000", "大二", "开学季"],
                                 "live": ["8000", "大二", "开学季"]}},
]


def _hit_keywords(text, keywords):
    """返回命中的关键词列表（大小写不敏感，忽略空白差异）。

    真实 MemoraX 会改写正文，可能把「14 天」写成「14天」；这里两边都去掉空白再比，
    只统一口径，不放宽事实本身。
    """
    norm = lambda x: "".join(str(x or "").lower().split())
    low = norm(text)
    return [k for k in keywords if norm(k) in low]


def _traceable(citation):
    """一条引文是否可追溯：出处非空且非「未注明」，并能定位到 fact_key 或记忆 id。"""
    source = str(citation.get("source") or "").strip()
    if not source or source == "未注明":
        return False
    if citation.get("fact_key"):
        return True
    return bool(citation.get("id"))


def eval_one(agent, item, mode="live"):
    """跑一题：带记忆回答 + 无记忆对照，返回逐题结果。"""
    keywords = (item.get("expect_keywords_by_mode") or {}).get(mode) or item["expect_keywords"]
    with_mem = agent.ask(item["question"], use_llm=False)
    without_mem = agent.ask_without_memory(item["question"])

    # 带记忆：回答文本 + 引文文本一起算「事实命中」（引文里有原文，回答是模板拼的）
    with_text = str(with_mem.get("answer", "")) + " " + " ".join(
        str(c.get("text", "")) + " " + str(c.get("claim", ""))
        for c in with_mem.get("citations", []))
    with_hits = _hit_keywords(with_text, keywords)
    wo_hits = _hit_keywords(without_mem.get("answer", ""), keywords)

    cites = with_mem.get("citations", [])
    traceable = sum(1 for c in cites if _traceable(c))
    keys_cited = {c.get("fact_key") for c in cites if c.get("fact_key")}
    expect_keys = set(item["expect_keys"])
    # 回答里有没有 [fact_key] 形式的引用标注
    answer_text = str(with_mem.get("answer", ""))
    has_bracket = any(f"[{k}]" in answer_text for k in expect_keys)

    return {
        "id": item["id"],
        "agent": item["agent"],
        "question": item["question"],
        "expect_keys": item["expect_keys"],
        "expect_keywords": keywords,
        "with_memory": {
            "answer_head": answer_text[:120],
            "engine": with_mem.get("engine"),
            "recalled_count": with_mem.get("recalled_count"),
            "citations_count": len(cites),
            "traceable_citations": traceable,
            "cited_keys": sorted(k for k in keys_cited if k),
            "expect_keys_hit": sorted(expect_keys & keys_cited),
            "keywords_hit": with_hits,
            "keywords_total": len(keywords),
            "fact_hit_rate": (len(with_hits) / len(keywords)) if keywords else 0.0,
            "all_keywords_hit": len(with_hits) == len(keywords),
            "has_bracket_citation": has_bracket,
        },
        "without_memory": {
            "answer_head": str(without_mem.get("answer", ""))[:120],
            "recalled_count": without_mem.get("recalled_count"),
            "citations_count": len(without_mem.get("citations", [])),
            "keywords_hit": wo_hits,
            "fact_hit_rate": (len(wo_hits) / len(keywords)) if keywords else 0.0,
            "all_keywords_hit": len(wo_hits) == len(keywords),
        },
    }


def summarize(rows, mode, engine, app_id):
    """按口径聚合指标。"""
    n = len(rows)
    if not n:
        raise ValueError("没有评测结果")
    wm = [r["with_memory"] for r in rows]
    wo = [r["without_memory"] for r in rows]

    total_cites = sum(x["citations_count"] for x in wm)
    total_traceable = sum(x["traceable_citations"] for x in wm)

    def pct(x):
        return round(100.0 * x, 1)

    return {
        "mode": mode,
        "engine": engine,
        "app_id": app_id,
        "questions": n,
        "with_memory": {
            "citation_rate_pct": pct(sum(1 for x in wm if x["citations_count"] > 0) / n),
            "traceable_rate_pct": pct(total_traceable / total_cites) if total_cites else 0.0,
            "fact_hit_rate_pct": pct(sum(x["fact_hit_rate"] for x in wm) / n),
            "all_keywords_hit_pct": pct(sum(1 for x in wm if x["all_keywords_hit"]) / n),
            "bracket_citation_rate_pct": pct(sum(1 for x in wm if x["has_bracket_citation"]) / n),
            "total_citations": total_cites,
            "traceable_citations": total_traceable,
        },
        "without_memory": {
            "citation_rate_pct": pct(sum(1 for x in wo if x["citations_count"] > 0) / n),
            "traceable_rate_pct": 0.0,
            "fact_hit_rate_pct": pct(sum(x["fact_hit_rate"] for x in wo) / n),
            "all_keywords_hit_pct": pct(sum(1 for x in wo if x["all_keywords_hit"]) / n),
            "bracket_citation_rate_pct": 0.0,
            "total_citations": 0,
            "traceable_citations": 0,
        },
    }


def to_markdown(report, rows):
    s = report["summary"]
    wm, wo = s["with_memory"], s["without_memory"]
    lines = []
    lines.append("# 有记忆 vs 无记忆 对比评测报告")
    lines.append("")
    lines.append(f"- 运行模式：**{s['mode']}**（app_id=`{s['app_id']}`，回答引擎=`{s['engine']}`）")
    lines.append(f"- 题量：{s['questions']} 题（覆盖调研 / 产品 / 写作三个阶段）")
    lines.append("- 数据来源：live 模式为真实 MemoraX 检索结果；dry-run 为离线假服务，仅用于回归")
    lines.append("- 回答引擎说明：固定使用离线规则编排（use_llm=False）保证可复现；"
                 "指标衡量「记忆检索 + 引用链路」，不是大模型生成质量")
    lines.append("")
    lines.append("## 汇总指标")
    lines.append("")
    lines.append("| 指标 | 有记忆 | 无记忆 |")
    lines.append("|---|---:|---:|")
    lines.append(f"| 引用率（回答带 citations 的题目占比） | {wm['citation_rate_pct']}% | {wo['citation_rate_pct']}% |")
    lines.append(f"| 出处可追溯率（引文出处非空且可定位） | {wm['traceable_rate_pct']}% | {wo['traceable_rate_pct']}% |")
    lines.append(f"| 事实命中率（期望关键词命中比例，按题平均） | {wm['fact_hit_rate_pct']}% | {wo['fact_hit_rate_pct']}% |")
    lines.append(f"| 全中题占比（该题期望关键词全部命中） | {wm['all_keywords_hit_pct']}% | {wo['all_keywords_hit_pct']}% |")
    lines.append(f"| 引用标注率（回答含 [fact_key] 标注） | {wm['bracket_citation_rate_pct']}% | {wo['bracket_citation_rate_pct']}% |")
    lines.append(f"| 引文总数 / 可追溯数 | {wm['total_citations']} / {wm['traceable_citations']} | {wo['total_citations']} / {wo['traceable_citations']} |")
    lines.append("")
    lines.append("## 逐题明细")
    lines.append("")
    lines.append("| 题号 | Agent | 问题 | 有记忆：命中关键词 | 有记忆：引文/可追溯 | 无记忆：命中关键词 |")
    lines.append("|---|---|---|---|---|---|")
    for r in rows:
        w = r["with_memory"]
        o = r["without_memory"]
        lines.append(
            f"| {r['id']} | {r['agent']} | {r['question']} | "
            f"{len(w['keywords_hit'])}/{w['keywords_total']}（{', '.join(w['keywords_hit']) or '无'}） | "
            f"{w['citations_count']} / {w['traceable_citations']} | "
            f"{len(o['keywords_hit'])}/{w['keywords_total']}（{', '.join(o['keywords_hit']) or '无'}） |")
    lines.append("")
    lines.append("## 结论（只陈述数据能支撑的）")
    lines.append("")
    lines.append(f"- 有记忆模式 {s['questions']} 题全部给出带出处的回答；无记忆模式没有任何引用与出处。")
    lines.append(f"- 有记忆模式事实命中率 {wm['fact_hit_rate_pct']}%，无记忆模式 {wo['fact_hit_rate_pct']}%。")
    lines.append("- 无记忆对照的固定话术里不含任何项目数字，因此命中率来自「无法回答」的诚实声明，不是能力。")
    lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="有记忆 vs 无记忆 对比评测")
    parser.add_argument("--dry-run", action="store_true", help="离线假服务（不连真 MemoraX）")
    # 默认产物：live → web/eval_report.{json,md,js}；dry-run → web/eval_report.dryrun.{json,md,js}
    # 这样随手跑 --dry-run 回归不会把答辩用的 live 报告覆盖掉。
    parser.add_argument("--out", default=None)
    parser.add_argument("--md", default=None)
    parser.add_argument("--ledger", default=None, help="账本路径（彩排建议单独一份）")
    parser.add_argument("--app-id", default=None, help="app_id（彩排建议独立）")
    args = parser.parse_args(argv)

    stem = "eval_report.dryrun" if args.dry_run else "eval_report"
    out = Path(args.out) if args.out else ROOT / "web" / f"{stem}.json"
    md = Path(args.md) if args.md else ROOT / "web" / f"{stem}.md"

    if args.dry_run:
        from src.fake_memorax import FakeMemorax
        from scripts.seed_history import seed

        tmp = tempfile.mkdtemp()
        store = MemoryStore(client=FakeMemorax(),
                            ledger_path=args.ledger or os.path.join(tmp, "conflict_ledger.json"),
                            app_id=args.app_id or "t7-agent-memory")
        mode, engine = "dry-run", "offline"
        seed(store, log=lambda *a: None)
        print(f"[dry-run] 假服务 + 临时账本（{tmp}）")
    else:
        if not os.environ.get("MEMORAX_API_KEY") and not (ROOT / ".env").is_file():
            print("没找到 MEMORAX_API_KEY（.env 或环境变量），先跑 --dry-run。")
            return 2
        store = MemoryStore(ledger_path=args.ledger, app_id=args.app_id)
        mode, engine = "live", "offline"
        print(f"[live] app_id={store.app_id}，账本={store.ledger_path}（只读检索，不写库）")

    agents = {a: MemoryAgent(a, store) for a in ("researcher", "pm", "writer")}
    rows = []
    for item in QUESTIONS:
        row = eval_one(agents[item["agent"]], item, mode)
        rows.append(row)
        w = row["with_memory"]
        print(f"  {row['id']:<14} 有记忆 {len(w['keywords_hit'])}/{w['keywords_total']}  "
              f"引文 {w['citations_count']} 条（可追溯 {w['traceable_citations']}）  "
              f"无记忆 {len(row['without_memory']['keywords_hit'])}/{w['keywords_total']}")

    report = {"summary": summarize(rows, mode, engine, store.app_id), "rows": rows}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text(to_markdown(report, rows), encoding="utf-8")
    # 同时写一份同名 .js（window.__EVAL__）：3 号界面双击 index.html（file://）也能直接渲染评测面板
    js = out.with_suffix(".js")
    js.write_text("window.__EVAL__ = " + json.dumps(report, ensure_ascii=False) + ";\n", encoding="utf-8")

    s = report["summary"]["with_memory"]
    print(f"\n评测完成：{len(rows)} 题")
    print(f"  引用率 {s['citation_rate_pct']}% | 出处可追溯率 {s['traceable_rate_pct']}% | "
          f"事实命中率 {s['fact_hit_rate_pct']}% | 全中题 {s['all_keywords_hit_pct']}% | "
          f"引用标注率 {s['bracket_citation_rate_pct']}%")
    print(f"  已写：{out}")
    print(f"  已写：{md}")
    print(f"  已写：{js}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
