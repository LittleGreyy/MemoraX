"""2 号交付：Agent 编排层（调研 → 产品 → 写作 三个 Agent 的记忆化接力）。

分工边界（见 分工.md）：
- 记忆怎么存 / 冲突怎么检测：1 号 src/memory_store.py，这里只调用 MemoryStore，不碰 HTTP。
- 三个 Agent 的 prompt、交接流程、冲突场景、裁决流程、有记忆/无记忆对比：本模块。
- 冲突怎么画出来：3 号 web/index.html，读 scripts/demo_chain.py 产出的 trace。

两种生成模式，输出里用 reply["engine"] 如实标注，答辩不要混说：
- "llm"     ：配置了 LLM Key（MEMORAX_LLM_API_KEY / OPENAI_API_KEY），真实调用大模型，
               把 recall 回来的记忆拼进 prompt，要求逐条标 [fact_key] 出处。
- "offline" ：没配 LLM Key 时的离线规则编排。回答由 recall 到的记忆按固定模板拼出
               （不是大模型生成，是可离线复现的演示脚本），供 --dry-run、单元测试、
               以及现场断网兜底使用。

对外主要入口：
    agent = MemoryAgent("researcher", store)      # 三个角色：researcher / pm / writer
    reply = agent.ask("首期预算多少？")             # 带记忆回答，返回 answer + citations
    contrast = agent.ask_without_memory("首期预算多少？")   # 同一问题的无记忆对照
    handoff = build_handoff(store, "researcher", "pm", session_id, task)  # 生成并写入交接包
    run_chain(store, session_id)                  # 跑完整条演示链路，返回 trace dict（给 3 号）
"""

import json
import os
import re
import urllib.error
import urllib.request

from .memory_store import HANDOFF_FIELDS, MemoryStore

# ---------------------------------------------------------------------------
# 三个 Agent 的角色设定（system prompt 同源：LLM 直接当 system，离线模式只取 name/role）
# ---------------------------------------------------------------------------
AGENT_PROFILES = {
    "researcher": {
        "name": "调研 Agent",
        "role": "负责用户访谈与事实收集，只陈述有出处的调研结论，不替产品做决策。",
        "reads": ["共享核心记忆（全部）", "发给自己的交接包（没有）", "自己的私有草稿"],
        "writes": "共享核心记忆里的调研事实（带 source / claim / fact_key）+ 私有草稿",
        "style": "先给结论，再列依据；数字和出处必须来自记忆，记忆里没有就明说「不知道」。",
    },
    "pm": {
        "name": "产品 Agent",
        "role": "接手调研结论，决定 MVP 范围、预算与排期；也是记忆冲突的裁决者。",
        "reads": ["共享核心记忆（全部）", "researcher 发给 pm 的交接包", "自己的私有草稿"],
        "writes": "共享核心记忆里的产品决策（带理由）+ 冲突裁决记录（supersedes）",
        "style": "第一句先体现继承了哪些已确认事实和未决问题；决策必须给出理由和出处。",
    },
    "writer": {
        "name": "写作 Agent",
        "role": "接手产品决策写立项书，每条结论标注来源记忆编号。",
        "reads": ["共享核心记忆（全部）", "pm 发给 writer 的交接包", "自己的私有草稿"],
        "writes": "共享核心记忆里的立项结论 + 自己的私有提纲草稿",
        "style": "每条结论后面用 [fact_key] 标注来源；没有来源的句子不写。",
    },
}

# 交接包模板：离线模式下的未决问题 / 下一步 / 不要重复做什么（按交接方向）
HANDOFF_TEMPLATES = {
    ("researcher", "pm"): {
        "open_questions": ["预算 3000 元够不够同时做开发与推广？", "首版要不要在线支付？"],
        "next_steps": ["产品在 3 天内给出 MVP 范围", "确认排期与成功指标"],
        "dont_repeat": "不要重新做用户访谈；不要重复验证「新书贵」这个结论",
    },
    ("pm", "writer"): {
        "open_questions": ["定金预算按最终裁决口径写", "种子库存 50 本书从哪来？"],
        "next_steps": ["3 天内交立项书初稿", "把风险与对策写进第 3 章"],
        "dont_repeat": "不要重新讨论 MVP 范围；不要推翻已定的技术选型",
    },
}

# 视为「关键决策」的 fact_key（进交接包的 key_decisions，而不是 confirmed_facts）。
# 判断一条事实算不算决策还要看是谁写的：调研 Agent 写下「预算上限 3000」是事实，
# 产品 Agent 拍板「预算调成 8000」才是决策；裁决记录（status=resolved）一律算决策。
_DECISION_KEYS = {"mvp_scope", "out_of_scope", "schedule", "revenue_model", "platform",
                  "success_metrics", "positioning", "budget"}

# fact_key → 中文提示词。作用：离线模式（假服务 / 断网兜底）没有语义分，
# 只靠 claim 字面匹配会把「预算」匹配不到 claim 为「3000」的 budget，
# 交接包选条就退化成「按写入顺序取前 5 条」。这里给每个 fact_key 补一组同义说法，
# 让「预算/排期/MVP/竞品」这类任务描述能稳定命中对应事实。真实服务下不影响语义分，
# 只参与子句级选择的词法精度（precision）计算。
_FACT_HINTS = {
    "budget": "预算 成本 费用 上限 支出 经费",
    "users": "目标用户 用户 人群 学生 谁",
    "pain_point": "痛点 问题 麻烦 抱怨 麻烦事",
    "market_size": "市场规模 规模 多大 容量 空间 年流通",
    "competitor": "竞品 对手 替代方案 同类产品",
    "constraint_school": "校方 约束 限制 规定 合规 政策",
    "research_sample": "调研样本 样本 方法 问卷 深访",
    "mvp_scope": "MVP 范围 功能 做什么 首版 最小可用",
    "out_of_scope": "不做 不做清单 范围外 砍掉 边界",
    "schedule": "排期 时间 里程碑 多久 上线 周期",
    "revenue_model": "盈利 收入 收费 抽成 变现 商业模式",
    "platform": "技术选型 技术 平台 架构 小程序 开发",
    "success_metrics": "成功指标 指标 验收 目标 量化 转化",
    "positioning": "定位 一句话 立项书 价值主张",
    "risks": "风险 对策 挑战 隐患",
    "milestone": "里程碑 评审 通过 节点",
}

# 离线词面锚定表：只放「指代某个事实的词」，不放「谁/目标/产品/立项书/用户」这类会在
# 多个事实里出现的泛词。真实服务语义分偶尔波动（同一子句两次检索 top1 不同），
# 离线假服务没有语义分，都按「子句里有没有在问某个事实」来选条。
_FACT_ANCHORS = {
    "budget": "预算 成本 费用 上限 支出 经费",
    "users": "目标用户 人群 学生 学生群体",
    "pain_point": "痛点 麻烦 抱怨",
    "market_size": "市场规模 规模 市场 容量 空间 年流通",
    "competitor": "竞品 对手 替代品",
    "constraint_school": "校方 约束 限制 规定",
    "research_sample": "调研样本 样本 方法 问卷",
    "mvp_scope": "MVP 范围 功能 最小可用",
    "out_of_scope": "首版不做 不做清单 不做 砍掉 边界",
    "schedule": "排期 时间表 周期 上线",
    "revenue_model": "盈利 收入 收费 抽成 变现",
    "platform": "技术选型 技术 平台 架构 小程序 开发",
    "success_metrics": "成功指标 指标 验收 量化",
    "positioning": "定位 价值主张",
    "risks": "风险 对策",
    "milestone": "里程碑 评审",
}

# 锚词命中判定：子句里出现了某个事实的锚词，就认为这个子句在问这件事。
# 返回命中强度最高的 fact_key 列表（长锚词优先、原文命中优先）。
def _anchor_facts(raw, clean):
    best = {}
    low_raw = str(raw or "").lower()
    low_clean = str(clean or "").lower()
    for fk, toks in _FACT_ANCHORS.items():
        b = None
        for tok in toks.split():
            t = tok.lower()
            if len(t) < 2:
                continue
            pos = low_raw.find(t)
            if pos >= 0:
                cand = (len(t), 1, -pos)
            elif len(low_clean) >= 2 and low_clean in t:
                cand = (len(low_clean), 0, 0)
            else:
                continue
            if b is None or cand > b:
                b = cand
        if b is not None:
            best[fk] = b
    if not best:
        return []
    top = max(best.values())
    return [fk for fk, s in best.items() if s == top]


# 子句级精确选择的参数（在真实 MemoraX 只读检索缓存上标定：18 题覆盖 18/18，
# 而「服务排序 top1」是 16/18、纯语义分 15/18，见 docs/06 §9）
_SEM_BAND = 0.10        # 同子句里语义分落在最高分下方这个带宽内的候选才有资格比较
_PREC_FLOOR = 0.01      # 词法精度门槛：正文里连一个查询二元组都没有的候选，不当依据
_WEAK_SEM = 0.40        # 弱信号子句（词法全 0，如「成功指标」）回退：最高分不低于这个值才收
_MAX_PER_CLAUSE = 2     # 每个子句最多收 2 条（预算这类问题「pain_point/budget」两边都合理时都要）

# 问句切子句 / 剥疑问词 / 话语性引导词
_CLAUSE_SPLIT = re.compile(r"[？?，,。；;、！!\s]+")
_QUESTION_WORDS = re.compile(
    r"(有多大|有多少|有多长|是什么|有哪些|是多少|多久|多少|怎么样|怎么定|怎么写|怎么做|做什么|"
    r"怎么|如何|为什么|是谁|谁|吗|呢)")
# 「基于调研交接」这类子句是话语引导，不是事实问题：检索它只会带回噪声（research_sample）
_FRAMING_LEAD = re.compile(r"^(基于|根据|关于|对于|针对|按照|结合|围绕|通过|鉴于)")
_FILLER_CLAUSES = {"做什么", "怎么做", "怎么办", "怎么样", "什么"}


# ---------------------------------------------------------------------------
# LLM（可选）：OpenAI 兼容 /chat/completions，零依赖
# ---------------------------------------------------------------------------
def llm_config():
    """读 LLM 配置；没有 Key 返回 None（走离线规则编排）。"""
    key = (os.environ.get("MEMORAX_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
           or os.environ.get("LLM_API_KEY") or "")
    if not key:
        return None
    return {
        "key": key,
        "base": (os.environ.get("MEMORAX_LLM_BASE_URL")
                 or os.environ.get("OPENAI_BASE_URL")
                 or "https://api.openai.com/v1").rstrip("/"),
        "model": os.environ.get("MEMORAX_LLM_MODEL") or os.environ.get("LLM_MODEL") or "gpt-4o-mini",
    }


def call_llm(system, user, *, timeout=60):
    """调用大模型返回文本；失败抛 RuntimeError（调用方决定是否回退离线）。"""
    cfg = llm_config()
    if not cfg:
        raise RuntimeError("未配置 LLM Key")
    body = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0.2,
    }
    req = urllib.request.Request(
        cfg["base"] + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {cfg['key']}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"LLM HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:200]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"LLM 网络错误: {exc.reason}") from exc
    try:
        return data["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"LLM 返回格式异常: {str(data)[:200]}") from exc


# ---------------------------------------------------------------------------
# 记忆 → 引文（出处）
# ---------------------------------------------------------------------------
def citation_of(store, hit, bucket=None):
    """把一条检索命中整理成可展示的引文（带出处、预置标记、所属域）。

    bucket 是这条命中从哪个记忆域来的（handoff / core / private）：
    真实服务的 score 在 core 与 private 两域量纲不同，所以只把语义分当参考值带出去，
    不参与跨域排序；展示层要按 bucket 分区，不能只按 domain 猜。
    """
    meta = MemoryStore._metadata(hit)
    fact_key = meta.get("fact_key")
    domain = MemoryStore._domain(hit) or "core"
    text = str(hit.get("memory", ""))
    origin = meta.get("origin")
    # 交接包：真实服务会改写正文，结构化字段在 metadata.packet_json 里；
    # 取得到就按固定 7 字段重新拼回原文（引用/提示词都用它），取不到才退回改写后的正文。
    if domain == "handoff":
        packet = MemoryStore.handoff_packet(hit)
        if packet:
            text = _format_packet(meta.get("from_agent") or "上一任",
                                  meta.get("to_agent") or "接手方", packet)
    # 裁决记录的正文是「【裁决】…」，claim 字段只是胜者那个词；展示用正文更清楚
    is_resolution = bool(meta.get("resolution"))
    sem = _semantic_of(hit)
    return {
        "display": text if is_resolution else (meta.get("claim") if meta.get("claim") is not None else text),
        "id": hit.get("id"),
        "fact_key": fact_key,
        "domain": domain,
        "bucket": bucket or domain,
        "claim": meta.get("claim") if meta.get("claim") is not None else text,
        "text": text,
        "source": meta.get("source") or ("交接包" if domain == "handoff" else
                                          ("私有草稿" if domain == "private" else "未注明")),
        "agent_id": (meta.get("agent_id") or meta.get("proposer")
                     or hit.get("agent_id")),
        "written_at": meta.get("written_at") or hit.get("created_at"),
        "resolution": bool(meta.get("resolution")),
        "preset": bool(origin or (fact_key and store.is_seeded(fact_key))),
        "origin": origin,
        # 语义分（真实服务有、离线假服务为 None）；只做展示/调试，不作跨域比较
        "semantic": None if sem is None else round(sem, 4),
    }


def _parse_handoff(text):
    """把交接包正文解析回结构化字段（【交接】A → B + 7 个固定字段各占一行）。"""
    parsed = {"from": None, "to": None}
    lines = str(text or "").splitlines()
    if lines:
        m = re.match(r"^【交接】\s*(\S+)\s*→\s*(\S+)", lines[0].strip())
        if m:
            parsed["from"], parsed["to"] = m.group(1), m.group(2)
    label_map = {
        "任务": "task", "已确认事实": "confirmed_facts", "关键决策及理由": "key_decisions",
        "未决问题": "open_questions", "下一步": "next_steps", "引用记忆": "cited_memory_ids",
        "不要重复做": "dont_repeat",
    }
    for line in lines[1:]:
        if "：" not in line:
            continue
        label, value = line.split("：", 1)
        key = label_map.get(label.strip())
        if key:
            parsed[key] = value.strip()
    return parsed


def _handoff_fields(store, hit):
    """一条交接包命中 → 7 个固定字段的结构化 dict（展示与 LLM 提示词共用）。

    优先取 metadata 里原样保存的 packet（真实服务改写正文，但 metadata.packet_json 完整保留）；
    老数据/假服务没有时退回解析正文。返回的 dict 一定包含 HANDOFF_FIELDS 全部键。
    """
    meta = MemoryStore._metadata(hit)
    packet = MemoryStore.handoff_packet(hit)
    if packet is None:
        parsed = _parse_handoff(hit.get("memory", ""))
        packet = {k: parsed.get(k) for k in HANDOFF_FIELDS}
    fields = {k: packet.get(k) for k in HANDOFF_FIELDS}
    fields["from"] = meta.get("from_agent")
    fields["to"] = meta.get("to_agent")
    if not fields["from"] or not fields["to"]:
        parsed = _parse_handoff(hit.get("memory", ""))
        fields["from"] = fields["from"] or parsed.get("from")
        fields["to"] = fields["to"] or parsed.get("to")
    return fields


def _bigrams(text):
    """字符二元组集合（去空白、小写）。中英文都适用，零依赖。"""
    s = re.sub(r"\s+", "", str(text or "").lower())
    return {s[i:i + 2] for i in range(len(s) - 1)} or set(s)


def _relevance(text, query):
    """粗排相关度：查询的字符二元组有多大比例出现在文本里（召回率）。

    离线模式与交接包选条用，避免为排序再调一次服务。
    """
    a, b = _bigrams(query), _bigrams(text)
    return len(a & b) / max(1, len(a))


def _precision(text, query):
    """词法精度：文本里的字符二元组有多大比例来自查询（精确率）。

    与 _relevance 互补：长文档（真实服务把多条事实合并成一段的 memory）用召回率会被稀释，
    但用精度能压低「顺便提到预算」的痛点记录，把真正讲预算的那条顶上来。
    """
    a, b = _bigrams(query), _bigrams(text)
    return len(a & b) / max(1, len(b))


def _doc_of(hit):
    """候选的「可读文档」：正文 + claim，打分用（与标定实验的口径一致）。"""
    meta = MemoryStore._metadata(hit)
    return " ".join(p for p in (str(hit.get("memory", "") or ""),
                                str(meta.get("claim") or "")) if p)


def _semantic_of(hit):
    """取服务端语义相似度；离线假服务没有这个字段，返回 None。

    真实 MemoraX 的 score 是 RRF 融合值（core ~0.01–0.03、private ~0.3–0.6，两域不可比），
    只有 score_details.semantic_similarity 在不同域之间口径一致，所以优先用它。
    """
    details = hit.get("score_details")
    if isinstance(details, dict):
        for key in ("semantic_similarity", "semantic", "cosine"):
            val = details.get(key)
            if isinstance(val, (int, float)):
                return float(val)
    return None


def _fallback_score(hit):
    """没有语义分时的兜底分（离线假服务）：用服务返回的 score 归一化到 0–1。

    假服务的 score 是关键词覆盖率，量纲和 semantic_similarity 接近，可直接当语义分用。
    """
    try:
        val = float(hit.get("score") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, val))


def _split_clauses(question):
    """问句 → 子句列表；每项 (原始子句, 去过疑问词的核心词)。

    真实 MemoraX 是语义检索，整句「用户痛点是什么？」会把「是什么」当语义噪声，
    剥成「用户痛点」才稳定命中 pain_point。去疑问词后不足 2 字的（「谁」「呢」）只保留原句。
    """
    out = []
    for raw in _CLAUSE_SPLIT.split(str(question or "")):
        raw = raw.strip()
        if len(raw) < 2:
            continue
        clean = _QUESTION_WORDS.sub("", raw).strip()
        clean = re.sub(r"[和与及的地]$", "", clean).strip()
        if len(clean) < 2:
            clean = raw
        if (raw, clean) not in out:
            out.append((raw, clean))
    return out


def _is_framing_clause(raw, clean):
    """话语性引导子句：不是要问的事实，检索它只会带回噪声。"""
    if clean in _FILLER_CLAUSES:
        return True
    # 「基于调研交接」——去掉引导词后剩下的还是同一句话，说明整句只有引导语
    return bool(_FRAMING_LEAD.match(raw)) and clean == raw


# ---------------------------------------------------------------------------
# 记忆化 Agent
# ---------------------------------------------------------------------------
class MemoryAgent:
    def __init__(self, agent_id, store, *, top_k=5):
        if agent_id not in AGENT_PROFILES:
            raise ValueError(f"未知 Agent: {agent_id}（可选 {list(AGENT_PROFILES)}）")
        self.agent_id = agent_id
        self.store = store
        self.top_k = top_k
        self.profile = AGENT_PROFILES[agent_id]

    # ---- 带记忆回答 ----
    def ask(self, question, *, top_k=None, use_llm=True):
        """读自己的三类记忆后回答问题，返回结构化答复（含逐条引文）。"""
        top_k = top_k or self.top_k
        recalled = self.store.recall(self.agent_id, question, top_k=top_k)
        # 召回去重排序：一个问句里往往问了好几件事（用户是谁 / 预算多少），
        # 向量或关键词召回可能只命中其中一件。用问句里每个子句各再检索一次，
        # 按「子句级」精确挑证据（不是把每路召回都堆进来），见 _select_core。
        core, picked = self._select_core(question, recalled.get("core", []), top_k)
        recalled["core"] = core
        # 私有草稿不当「引用」：它是本人草稿、没有出处，只在回答里做性质说明。
        # 分开返回，界面/评测按引用统计时不会被私有条数灌水。
        private_notes = [citation_of(self.store, h, bucket="private")
                         for h in recalled.get("private", [])[:2]]
        citations = []
        seen = set()
        for bucket in ("handoff", "core"):
            for hit in recalled.get(bucket, []):
                c = citation_of(self.store, hit, bucket=bucket)
                key = c["id"] or (c["domain"], c["fact_key"], c["text"])
                if key in seen:
                    continue
                seen.add(key)
                citations.append(c)
        llm_text = None
        if use_llm and llm_config():
            try:
                llm_text = self._llm_answer(question, recalled)
            except Exception as exc:  # noqa: BLE001 —— LLM 失败要能回退离线，不中断演示
                llm_text = None
                engine_note = f"llm_failed_fallback_offline: {exc}"
            else:
                engine_note = None
        else:
            engine_note = None
        if llm_text:
            answer, engine = llm_text, "llm"
        else:
            answer, engine = self._offline_answer(question, recalled), "offline"
        return {
            "agent": self.agent_id,
            "agent_name": self.profile["name"],
            "question": question,
            "with_memory": True,
            "answer": answer,
            "engine": engine,
            "citations": citations,
            "private_notes": private_notes,
            "evidence": picked,
            "inherited_handoff": bool(recalled.get("handoff")),
            "handoff_packet": (_handoff_fields(self.store, recalled["handoff"][0])
                               if recalled.get("handoff") else None),
            "recalled_count": {k: len(recalled.get(k, [])) for k in ("core", "handoff", "private")},
            "note": engine_note,
        }

    # ---- 子句级精确选择 ----
    @staticmethod
    def _anchor_score(raw, clean, s, hit_by_fk):
        """锚词命中时的选条分：锚词命中即主要依据，语义分只做同强度时的微调。

        真实服务语义分偶尔波动（同一子句两次检索 top1 可能不同），不能只靠它定生死。
        所以锚词命中时给底分 +1.0，超过非锚词候选（precision+0.1sem ≤ ~0.5），
        排序时锚词候选永远在前。
        """
        return 1.0 + 0.1 * s["semantic"] + s["precision"]

    def _select_core(self, question, seed_core, top_k):
        """按子句挑选证据：每个子句只在候选里选「真的在讲这件事」的 1–2 条。

        为什么不能把所有子句的召回合起来截断（V2 的做法）：一个问句往往含 3 个子问题，
        每个子句各召回 5 条就会堆进十几条，截断到 top_k 后按整句词法重排，
        噪声（「基于调研交接」召回的 research_sample、「预算」召回的 pain_point）
        会把真正的证据挤出引用列表。

        选条第 1 步：锚词命中（_anchor_facts）。问句里「预算/C 端/痛点/排期/MVP…」
        这些词指向某个事实，直接收养该事实的候选（召回里没有就按锚词补检一次）。
        这解决了真实服务语义分波动：v4 里「首期预算上限」top1 一度是 pain_point。

        选条第 2 步（锚词没命中时）：semantic_similarity 先卡带宽（同子句里
        语义分落在最高分下方 _SEM_BAND 内才是候选），再按词法精度 _precision 排序；
        精度为 0 的候选直接丢掉（正文里连一个查询词都没有，属于顺带提及）。
        弱信号子句（整句词法全 0，例如「成功指标」）回退服务排序的第一名，
        但要求其语义分不低于 _WEAK_SEM，否则宁可这条子句不给证据。

        离线假服务没有 semantic_similarity，_semantic_of 退回服务 score（关键词覆盖率），
        此时 _SEM_BAND 相当于「覆盖度相近才算候选」，行为与真实服务一致。
        返回 (选中的命中列表, 证据明细)。
        """
        clauses = _split_clauses(question)
        picked = []      # 证据明细：dict(fact_key/clause/score/semantic/precision/agent)
        chosen = {}      # fact_key -> 证据明细（同一事实被多个子句选中时取分高的）
        hit_by_key = {}  # fact_key -> 命中的原始 hit（用于最终 core）

        # 原始 recall 的第一条是「整句检索」的结果，作为无子句命中时的兜底
        seed_best = (seed_core or [None])[0]

        for raw, clean in clauses:
            if _is_framing_clause(raw, clean):
                continue
            fetch_k = max(top_k, 5)
            hits = self.store.search_core(clean, top_k=fetch_k)
            if not hits and clean != raw:
                hits = self.store.search_core(raw, top_k=fetch_k)
            if not hits:
                continue
            offline_mode = _semantic_of(hits[0]) is None
            if offline_mode:
                more = self.store.search_core(clean, top_k=10)
                seen_ids = {x.get("id") for x in hits}
                hits = list(hits) + [x for x in more if x.get("id") not in seen_ids]

            # 第 1 步：锚词命中 → 直接取该 fact_key 的候选；召回里没有就按锚词补检一次
            anchors = _anchor_facts(raw, clean)
            anchor_keys = set(anchors)
            hits_by_fk = {}
            for h in hits:
                fk = MemoryStore._metadata(h).get("fact_key")
                if fk and fk not in hits_by_fk:
                    hits_by_fk[fk] = h
            missing = [fk for fk in anchors if fk not in hits_by_fk]
            for fk in missing:
                tok = (_FACT_ANCHORS.get(fk) or fk).split()[0]
                extra = self.store.search_core(tok, top_k=fetch_k)
                for h in extra:
                    if MemoryStore._metadata(h).get("fact_key") == fk:
                        hits_by_fk[fk] = h
                        hits = list(hits) + [h]
                        break

            scored = []
            for rank, hit in enumerate(hits):
                meta = MemoryStore._metadata(hit)
                sem = _semantic_of(hit)
                if sem is None:
                    sem = _fallback_score(hit)
                prec = _precision(_doc_of(hit), clean)
                scored.append({"hit": hit, "fact_key": meta.get("fact_key"),
                               "clause": clean, "semantic": sem, "precision": prec,
                               "rank": rank})

            if anchor_keys:
                # 锚词命中的 fact_key：每个只保留一条证据（同 fact_key 多条时取语义分最高）
                by_fk = {}
                for s in scored:
                    fk = s["fact_key"]
                    if fk in anchor_keys and (fk not in by_fk or s["semantic"] > by_fk[fk]["semantic"]):
                        by_fk[fk] = s
                winners = [by_fk[fk] for fk in anchors if fk in by_fk]
                for w in winners:
                    w["anchor"] = True
            else:
                sem_max = max(s["semantic"] for s in scored)
                band = [s for s in scored if s["semantic"] >= sem_max - _SEM_BAND]
                strong = [s for s in band if s["precision"] >= _PREC_FLOOR]
                if strong:
                    # 精度第一、语义第二；同分保留原排名靠前的
                    strong.sort(key=lambda s: (s["precision"], s["semantic"]), reverse=True)
                    winners = strong[:_MAX_PER_CLAUSE]
                else:
                    # 弱信号子句：服务排序第一名，且语义分够高才收
                    winners = [s for s in sorted(band, key=lambda s: s["semantic"], reverse=True)
                               if s["semantic"] >= _WEAK_SEM][:1]
            for w in winners:
                fk = w["fact_key"] or w["hit"].get("id")
                if w.get("anchor"):
                    score = round(self._anchor_score(raw, clean, w, hits_by_fk), 4)
                else:
                    score = round(w["precision"] + 0.1 * w["semantic"], 4)
                detail = {"fact_key": w["fact_key"], "clause": clean, "score": score,
                          "semantic": round(w["semantic"], 4),
                          "precision": round(w["precision"], 4),
                          "anchor": bool(w.get("anchor")),
                          "agent_id": (MemoryStore._metadata(w["hit"]).get("agent_id")
                                       or w["hit"].get("agent_id"))}
                picked.append(detail)
                hit_by_key[fk] = w["hit"]
                if fk not in chosen or score > chosen[fk]["score"]:
                    chosen[fk] = detail

        # 没有任何子句给出证据：退回整句检索的第一条（宁可少引，也不能凭空回答）
        if not chosen and seed_best is not None:
            meta = MemoryStore._metadata(seed_best)
            fk = meta.get("fact_key") or seed_best.get("id")
            prec = _precision(_doc_of(seed_best), str(question))
            chosen[fk] = {
                "fact_key": meta.get("fact_key"), "clause": str(question),
                "score": round(prec + 0.1 * (_semantic_of(seed_best) or _fallback_score(seed_best)), 4),
                "semantic": round(_semantic_of(seed_best) or _fallback_score(seed_best), 4),
                "precision": round(prec, 4),
                "anchor": False,
                "agent_id": meta.get("agent_id") or seed_best.get("agent_id"),
            }
            hit_by_key[fk] = seed_best

        # 锚词命中的证据分带 +1.0 底分，排在前面；同分语义高的优先，再用本角色归属微调
        ordered = sorted(chosen.values(),
                         key=lambda d: (d["score"], d["semantic"],
                                        1 if d["agent_id"] == self.agent_id else 0),
                         reverse=True)
        # 证据里没有对应命中的（理论上不会）丢掉，保证 core 与 citations 一致
        core = [hit_by_key[d["fact_key"]] for d in ordered if d["fact_key"] in hit_by_key][:top_k]
        keys = {MemoryStore._metadata(h).get("fact_key") or h.get("id") for h in core}
        picked = [d for d in ordered if (d["fact_key"] in keys)]
        return core, picked[:top_k]

    # ---- 无记忆对照 ----
    def ask_without_memory(self, question):
        """同一问题、同一个 Agent，但拿不到任何记忆。用来证明「拿掉 MemoraX 作品不成立」。"""
        answer = (
            f"【{self.profile['name']}·无记忆对照】我没有可用的项目记忆：不知道目标用户、预算、"
            f"既往结论和未决问题，也无法追溯任何出处。只能给通用建议：先做用户调研、再定 MVP、"
            f"控制成本。针对「{question}」我无法给出有依据的具体数字。"
        )
        return {
            "agent": self.agent_id,
            "agent_name": self.profile["name"],
            "question": question,
            "with_memory": False,
            "answer": answer,
            "engine": "offline",
            "citations": [],
            "inherited_handoff": False,
            "handoff_packet": None,
            "recalled_count": {"core": 0, "handoff": 0, "private": 0},
        }

    # ---- 离线规则拼答 ----
    @staticmethod
    def _join_field(value):
        """交接包字段（list 或 str）拼成一句话，用于离线回答首句概括。"""
        if isinstance(value, (list, tuple)):
            parts = [str(v).strip() for v in value if str(v).strip()]
            return "；".join(parts) if parts else "无"
        return str(value).strip() if value else "无"

    def _offline_answer(self, question, recalled):
        core = recalled.get("core", [])
        handoff = recalled.get("handoff", [])
        private = recalled.get("private", [])
        lines = []
        if handoff:
            p = _handoff_fields(self.store, handoff[0])
            lines.append(
                f"【{self.profile['name']}】我接手了 {p.get('from') or '上一任'} 的交接包："
                f"已确认事实——{self._join_field(p.get('confirmed_facts'))}；"
                f"未决问题——{self._join_field(p.get('open_questions'))}。"
            )
        else:
            lines.append(f"【{self.profile['name']}】没有收到交接包，直接基于共享核心记忆回答。")
        if core:
            lines.append("结论（方括号是记忆编号，可回溯出处）：")
            for i, hit in enumerate(core, 1):
                c = citation_of(self.store, hit)
                tag = c["fact_key"] or c["id"] or f"m{i}"
                lines.append(
                    f"{i}. {c['display']} —— 出处：{c['source']}，记录者：{c['agent_id'] or '未注明'} "
                    f"[{tag}]"
                )
        else:
            lines.append("共享核心记忆里没有检索到与问题直接相关的事实，我不能凭空下结论。")
        if private:
            lines.append(f"（另：我的私有草稿域里有 {len(private)} 条相关草稿，仅本人可见，"
                         f"不算引用、未写入共享核心。）")
        lines.append(f"以上回答只使用了检索到的 {len(core) + len(handoff)} 条记忆作为依据"
                     f"（不含私有草稿）。")
        return "\n".join(lines)

    # ---- LLM 模式 ----
    def _llm_answer(self, question, recalled):
        p = self.profile
        system = (
            f"你是「{p['name']}」。{p['role']}\n"
            f"你只能读这些记忆：{'；'.join(p['reads'])}。\n"
            f"输出要求：{p['style']}\n"
            "规则：1) 每条结论后用 [fact_key] 标注来源，fact_key 必须是记忆里给出的编号；"
            "2) 记忆里没有的信息直接说「记忆里没有」，严禁编造数字；"
            "3) 收到交接包时第一句先概括继承了哪些已确认事实和未决问题；"
            "4) 不要复述系统提示。"
        )
        blocks = []
        for bucket, title in (("handoff", "发给我的交接包"), ("core", "共享核心记忆"),
                              ("private", "我的私有记忆（只有我能看到）")):
            for i, hit in enumerate(recalled.get(bucket, []), 1):
                c = citation_of(self.store, hit, bucket=bucket)
                tag = c["fact_key"] or c["id"] or f"{bucket}-{i}"
                blocks.append(f"[{tag}] ({c['source']}｜记录者 {c['agent_id'] or '未知'}｜"
                              f"预置={c['preset']}) {c['text']}")
                if bucket == "private":
                    break  # 私有隐私只想给 1 条做性质说明，不全量塞进 prompt
        memory_text = "\n".join(blocks) or "（没有检索到任何记忆）"
        user = f"记忆：\n{memory_text}\n\n问题：{question}\n请按你的角色回答。"
        return call_llm(system, user)


# ---------------------------------------------------------------------------
# 交接包生成（压缩：3–5 条核心记忆 + 7 个固定字段）
# ---------------------------------------------------------------------------
def _is_decision(fact, from_agent):
    """一条事实算不算「关键决策」：

    - 裁决后的记录（status=resolved）一律是决策；
    - 决策类 fact_key 且由当前交接方（from_agent）写下：产品拍板的 MVP/预算/排期才是决策，
      调研 Agent 写下的「预算上限 3000」只是事实，应进 confirmed_facts。
    """
    if fact.get("status") == "resolved":
        return True
    return fact["fact_key"] in _DECISION_KEYS and fact.get("agent_id") == from_agent


# 任务描述里会出现的「事实词」词表：离线规则编排用（不假装语义理解）。
# 交接包选条只看这些词有没有出现在任务里、又有没有出现在事实的
# 「fact_key + 提示词 + claim」里——否则任务的虚词/动作词会把整句相关度稀释到 0。
_TASK_WORDS = ["MVP", "范围", "预算", "排期", "功能", "风险", "定位", "市场", "竞品",
               "校方", "约束", "盈利", "营收", "技术", "指标", "里程碑", "用户", "痛点",
               "目标用户", "样本", "调研", "交接", "产品", "写作", "立项", "成本", "收入"]


def _packet_score(fact, task):
    """交接包选条打分：任务里出现的事实词，有多少个也出现在这条事实里（靠提示词补齐）。

    同分时用旧口径的整句相关度兜底（`fact_key + claim + source`）：旧实现没有提示词，
    「mvp_scope / out_of_scope / revenue_model」靠这个同分并列、按写入顺序稳定排前三；
    保留它作为 tie-break，就不会因为新打分全 0 分而让顺序漂移。
    """
    text = " ".join([fact["fact_key"], _FACT_HINTS.get(fact["fact_key"], ""),
                     str(fact.get("claim") or "")])
    hit = sum(1 for t in _TASK_WORDS if t in str(task) and t in text)
    old_tie = _relevance(f"{fact['fact_key']} {fact['claim']} {fact.get('source') or ''}", task)
    return hit + old_tie


def build_packet(store, from_agent, to_agent, task, *, max_facts=5):
    """从共享核心记忆里压缩出交接包（不复制聊天原文）。

    选条规则：只取可见且非冲突的事实（status active / resolved），优先选「该 Agent 职责范围内
    写下的事实」（agent_id == from_agent），不足再放宽到全员共享的，按与 task 的相关度排序，
    最多 max_facts 条、至少尽量凑 3 条；cited_memory_ids 就是这些 fact_key，可回查。

    字段分工（避免两个字段完全重复）：
    - confirmed_facts：已确认的事实（交接方职责内的事实为主，含来源）；
    - key_decisions：交接方自己拍板的决策 + 已裁决的裁决记录（见 _is_decision）；
      没有决策时留空并写「无」，不再拿 confirmed 第一条充数。
    """
    facts = [f for f in store.list_facts() if f["status"] in ("active", "resolved")]
    own = [f for f in facts if f.get("agent_id") == from_agent]

    def score_of(fact):
        # 任务词命中 + 提示词命中（见 _packet_score）：离线假服务下 claim 字面（「3000」）
        # 匹配不到「预算」这类任务词，不补同义说法就退化成按写入顺序取前 5 条。
        return _packet_score(fact, task)

    def rank(pool):
        return sorted(pool, key=score_of, reverse=True)

    # 先排自己职责内的事实，不够 max_facts 再用共享池补齐
    chosen = rank(own)[:max_facts]
    if len(chosen) < max_facts:
        chosen += rank([f for f in facts if f not in chosen])[:max_facts - len(chosen)]
    # 太少就按时间补，保证交接包至少 3 条（有那么多事实的前提下）
    if len(chosen) < min(3, len(facts)):
        chosen = facts[:min(3, len(facts))]

    tpl = HANDOFF_TEMPLATES.get((from_agent, to_agent), {})
    confirmed = [f"{f['claim']}（出处：{f.get('source') or '未注明'}）" for f in chosen]
    decisions = [f"{f['claim']}（出处：{f.get('source') or '未注明'}）"
                 for f in chosen if _is_decision(f, from_agent)]
    if not decisions:
        decisions = ["无（本次交接没有新增待决事项，沿用已确认事实）"]
    # 账本里还没裁决的冲突，自动进「未决问题」
    open_q = list(tpl.get("open_questions", []))
    for fkey, entry in store.ledger.get("conflicts", {}).items():
        if entry.get("resolved") or len(entry.get("claims", [])) < 2:
            continue
        sides = " / ".join(c["claim"] for c in entry["claims"])
        q = f"【待裁决】{fkey} 存在两种说法：{sides}"
        if q not in open_q:
            open_q.append(q)
    packet = {
        "task": task,
        "confirmed_facts": confirmed,
        "key_decisions": decisions,
        "open_questions": open_q,
        "next_steps": list(tpl.get("next_steps", ["接手方确认交接内容后继续推进"])),
        "cited_memory_ids": [f["fact_key"] for f in chosen],
        "dont_repeat": tpl.get("dont_repeat", "不要重复已完成的工作"),
    }
    assert all(k in packet for k in HANDOFF_FIELDS)
    return packet


def build_handoff(store, from_agent, to_agent, session_id, task, *, max_facts=5,
                  timestamp_ms=None, origin=None):
    """生成交接包并写入 MemoraX（write_handoff 会等到写入成功）。返回 packet + 结构化信息。"""
    packet = build_packet(store, from_agent, to_agent, task, max_facts=max_facts)
    task_id = store.write_handoff(from_agent=from_agent, to_agent=to_agent,
                                  session_id=session_id, packet=packet,
                                  timestamp_ms=timestamp_ms, origin=origin)
    text = _format_packet(from_agent, to_agent, packet)
    return {
        "from": from_agent, "to": to_agent, "task": task, "task_id": task_id,
        "packet": packet, "memory_text": text,
        "parsed": _parse_handoff(text),
    }


def _format_packet(from_agent, to_agent, packet):
    """与 MemoryStore.write_handoff 的正文格式保持一致，方便前端展示与解析。"""
    fmt = MemoryStore._fmt_field
    return (
        f"【交接】{from_agent} → {to_agent}\n"
        f"任务：{fmt(packet['task'])}\n"
        f"已确认事实：{fmt(packet['confirmed_facts'])}\n"
        f"关键决策及理由：{fmt(packet['key_decisions'])}\n"
        f"未决问题：{fmt(packet['open_questions'])}\n"
        f"下一步：{fmt(packet['next_steps'])}\n"
        f"引用记忆：{fmt(packet['cited_memory_ids'])}\n"
        f"不要重复做：{fmt(packet['dont_repeat'])}"
    )


# ---------------------------------------------------------------------------
# 冲突场景 + 裁决
# ---------------------------------------------------------------------------
def describe_conflict(store, fact_key):
    """账本里某条冲突的展示结构：两边说法并排 + 各自出处 + 状态。"""
    entry = store.get_conflict(fact_key)
    if not entry:
        return None
    claims = []
    for c in entry.get("claims", []):
        c2 = dict(c)
        c2["fact_key"] = fact_key
        # 预置标记逐条说法判断：预置历史灌进来的说法来源是「预置剧本·…」，
        # 现场新写的说法（如「现场·产品评审会」）不能因为同 fact_key 被标成预置。
        # （seed_history 的 seeded 段记的是 item_id 如 researcher-budget，不是 fact_key，
        #  所以不能拿 is_seeded(fact_key) 当依据。）
        c2["preset"] = str(c.get("source") or "").startswith("预置")
        claims.append(c2)
    return {
        "fact_key": fact_key,
        "claims": claims,
        "resolved": entry.get("resolved"),
        "history_count": len(entry.get("history", []) or []),
    }


def resolve(store, fact_key, winner_claim, *, resolver="pm", reason, session_id=None):
    """按 claim 文本选胜者并裁决（写回一条 supersedes 新记忆）。"""
    entry = store.get_conflict(fact_key)
    if not entry or len(entry.get("claims", [])) < 2:
        raise ValueError(f"fact_key={fact_key} 没有可裁决的冲突")
    winner_index = next((i for i, c in enumerate(entry["claims"])
                         if MemoryStore._norm(c.get("claim")) == MemoryStore._norm(winner_claim)),
                        None)
    if winner_index is None:
        raise ValueError(f"claim={winner_claim!r} 不在冲突说法里: "
                         f"{[c.get('claim') for c in entry['claims']]}")
    return store.resolve_conflict(fact_key=fact_key, winner_index=winner_index,
                                  resolver=resolver, reason=reason, session_id=session_id)


# ---------------------------------------------------------------------------
# 全链路编排：调研 → 交接 → 产品（继承）→ 冲突 → 裁决 → 写作 → 有/无记忆对比
# ---------------------------------------------------------------------------
def _effective_engine(steps, default="offline"):
    """trace 的引擎标注要如实反映实际用的是什么：任一带记忆回答是真大模型生成
    就标 "llm"（哪怕有的步骤回退成了离线，也会在对应步骤的 note 里注明）；否则 "offline"。"""
    for step in steps:
        if step.get("type") == "ask" and step.get("engine") == "llm":
            return "llm"
        if step.get("type") == "contrast" and (step.get("with_memory") or {}).get("engine") == "llm":
            return "llm"
    return "offline" if default not in ("llm",) else default


def run_chain(store, *, session_id="demo-live", mode="dry-run", engine="offline"):
    """跑完整条演示链路，返回 trace dict（给 3 号 web/index.html 直接渲染）。"""
    from .memory_store import abs_time

    steps = []

    def summary():
        return store.ledger_snapshot()["summary"]

    def add_step(step):
        step["summary"] = summary()
        steps.append(step)
        return step

    researcher = MemoryAgent("researcher", store)
    pm = MemoryAgent("pm", store)
    writer = MemoryAgent("writer", store)

    # 1) 调研 Agent 带记忆回答（命中预置历史）
    q1 = "目标用户是谁？预算上限多少？用户痛点是什么？"
    r1 = researcher.ask(q1)
    add_step({"id": "s1-research", "type": "ask", "title": "调研 Agent：带记忆回答（预置历史）",
              "phase": "调研", **r1})

    # 2) 调研 Agent 生成交接包 researcher → pm（压缩 3–5 条核心记忆）
    h1 = build_handoff(store, "researcher", "pm", session_id,
                       "把调研结论交给产品，确定 MVP 范围、预算与排期")
    add_step({"id": "s2-handoff-1", "type": "handoff", "title": "交接：调研 → 产品（压缩为 3–5 条核心记忆）",
              "phase": "交接", **h1})

    # 3) 产品 Agent 接手：第一句要体现继承了已确认事实与未决问题
    q2 = "基于调研交接，MVP 做什么、预算怎么定、排期多久？"
    r2 = pm.ask(q2)
    add_step({"id": "s3-pm-inherit", "type": "ask", "title": "产品 Agent：接手交接包后回答（继承）",
              "phase": "交接", **r2})

    # 4) 冲突：产品 Agent 现场写一条不同说法 → write_core 自动检出并登记账本
    pm.store.write_core(
        "产品评审（现场）：预算上调到 8000 元，含开学季推广费用", agent_id="pm",
        session_id=session_id, fact_key="budget", source="现场·产品评审会", claim="8000")
    conflict_after = describe_conflict(store, "budget")
    add_step({"id": "s4-conflict", "type": "conflict", "title": "冲突：同一事实出现两种说法（两边都保留）",
              "phase": "冲突", "fact_key": "budget", "detected": store.last_conflict is not None,
              "conflict": conflict_after})

    # 5) 裁决：产品 Agent 裁决，写回 supersedes 新记忆
    resolved = resolve(store, "budget", "8000", resolver="pm",
                       reason="产品评审会拍板：推广必须做，预算按 8000 元", session_id=session_id)
    add_step({"id": "s5-resolve", "type": "resolve", "title": "裁决：采纳 8000，写回 supersedes 新记忆",
              "phase": "裁决", "fact_key": "budget",
              "winner": resolved["resolved"]["winner"],
              "winner_source": resolved["resolved"].get("winner_source"),
              "resolver": resolved["resolved"]["resolver"],
              "reason": resolved["resolved"]["reason"],
              "supersedes": resolved["resolved"]["supersedes"],
              "resolution_task_id": resolved["resolved"].get("resolution_task_id"),
              "conflict": describe_conflict(store, "budget")})

    # 6) 裁决后的检索：旧说法被账本屏蔽，只剩裁决记录（检索结果变化）
    after_hits = store.search_core("预算", top_k=10)
    budget_hits = [citation_of(store, h) for h in after_hits
                   if MemoryStore._metadata(h).get("fact_key") == "budget"]
    add_step({"id": "s6-after-resolve", "type": "retrieval", "title": "裁决后检索：账本屏蔽旧说法",
              "phase": "裁决", "query": "预算", "fact_key": "budget", "hits": budget_hits})

    # 7) 产品 → 写作 交接（裁决后的口径进交接包）
    h2 = build_handoff(store, "pm", "writer", session_id,
                       "根据产品决策撰写立项书，每条结论标注来源")
    add_step({"id": "s7-handoff-2", "type": "handoff", "title": "交接：产品 → 写作（带上裁决后口径）",
              "phase": "交接", **h2})

    # 8) 写作 Agent 带记忆回答 + 无记忆对照
    q3 = "立项书里预算、目标用户和 MVP 范围怎么写？"
    r3 = writer.ask(q3)
    add_step({"id": "s8-writer", "type": "ask", "title": "写作 Agent：每条结论标注来源", "phase": "写作",
              **r3})
    wo = writer.ask_without_memory(q3)
    add_step({"id": "s9-contrast", "type": "contrast", "title": "对照：同一问题 有记忆 vs 无记忆",
              "phase": "对照", "question": q3, "with_memory": r3, "without_memory": wo})

    return {
        "meta": {
            "title": "T7 · Agent 记忆网络 · 演示轨迹",
            "generated_at": abs_time(),
            "mode": mode,               # dry-run（离线假服务） / live（真 MemoraX）
            "engine": _effective_engine(steps, engine),
            "app_id": store.app_id,
            "session_id": session_id,
            "declared": ("预置历史为演示剧本数据（metadata.origin=preset:demo-history-v1）；"
                         "现场步骤由本脚本实时写入。dry-run 使用离线假服务，不代表真实 MemoraX 返回。"),
            "agents": {k: {"name": v["name"], "role": v["role"], "reads": v["reads"],
                           "writes": v["writes"]} for k, v in AGENT_PROFILES.items()},
        },
        "steps": steps,
        "snapshot": store.ledger_snapshot(),
        "network": build_network(store),
    }


def build_network(store):
    """3 号记忆网络图数据：Agent 节点 + 记忆域 + 事实/交接/冲突边。"""
    facts = store.list_facts()
    snap = store.ledger_snapshot()
    handoffs = []
    for h in store.read_handoff("pm", top_k=10) + store.read_handoff("writer", top_k=10):
        meta = MemoryStore._metadata(h)
        # 真实服务会改写正文，优先用 metadata 里保存的结构化 packet（见 handoff_packet）
        p = _handoff_fields(store, h)
        handoffs.append({
            "from": p.get("from") or meta.get("from_agent"),
            "to": p.get("to") or meta.get("to_agent"),
            "task": p.get("task"),
            "cited_memory_ids": p.get("cited_memory_ids"),
            "preset": bool(meta.get("origin")),
            "written_at": meta.get("written_at") or h.get("created_at"),
        })
    return {
        "agents": [{"id": k, "name": v["name"], "role": v["role"]}
                   for k, v in AGENT_PROFILES.items()],
        "facts": facts,
        "handoffs": handoffs,
        "summary": snap["summary"],
    }
