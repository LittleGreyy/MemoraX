# T7 · Agent 记忆网络

MemoraX 记忆黑客松参赛项目。

## 这个项目要做什么

三个 AI Agent 接力完成一个长期项目,靠 MemoraX 记忆传递上下文,并现场演示一次记忆冲突的裁决。

场景是「校园二手书小程序从调研到立项」:

| Agent | 干什么 | 交给下一任 |
|---|---|---|
| 调研 Agent | 访谈同学,产出用户痛点、约束条件、未决问题 | 交接包 |
| 产品 Agent | 接手调研结论,决定 MVP 范围、预算、排期 | 交接包 |
| 写作 Agent | 接手产品决策,写立项书,每条结论标注来源 | — |

**拿掉 MemoraX,三个 Agent 各自失忆、接力断裂,作品不成立。** 这是项目成立的前提,也是评委「空实现测试」要验的。

一句话命题:让多个 Agent 共享、继承与交接记忆,完成单个 Agent 做不到的长期协作。

> 口径以主办方《赛道命题手册》v1.0 为准：核心链路必须基于 **MemoraX 真实记忆能力**。
> 因此**答辩与录屏主路径是「真实模式」（真实 MemoraxClient 真写 / 真检索）**；
> 离线模式是本地 FakeMemorax 模拟，只用于自动化测试、无 Key / 断网兜底，**不作为真实 MemoraX 调用的证据**。

## 快速开始

**主路径：连真实 MemoraX（答辩用这个）**——把 Key 放进 `.env`（已在 `.gitignore`，不会提交），再起服务：

```bash
git clone https://github.com/LittleGreyy/MemoraX.git && cd MemoraX
cp .env.example .env                            # 填 MEMORAX_API_KEY=...
python webapp/server.py --live --port 8765      # 真实模式：真写 / 真检索 MemoraX，打开 http://127.0.0.1:8765/
```

**兜底：离线模拟（不需要 Key / 断网 / 跑测试用）**——本地 FakeMemorax 假服务 + 预置历史，不是真实 MemoraX 返回：

```bash
python webapp/server.py --offline --port 8765   # 离线模拟，打开 http://127.0.0.1:8765/
python -m unittest discover -s tests            # 155 个离线测试（不联网、不烧配额）
```

初始化细节、四类域与字段、预置历史声明见下文「记忆的使用方式与初始化步骤」。

## 记忆架构

分四个域,先画清谁写、谁读、谁继承:

| 域 | 存什么 | 谁能读 |
|---|---|---|
| 共享核心记忆 | 项目事实、决策、约束、未决问题 | 所有 Agent |
| 私有专项记忆 | 各自的过程草稿、原始材料 | 仅自己 |
| 交接包 | 压缩后的结构化摘要(3–5 条核心记忆) | 接手方 |
| 冲突账本 | 同一事实的两种说法、证据、裁决结果 | 裁决者 |

三条协议 + 一条自洽检验:

1. **谁能写** — 任何 Agent 可提出记忆,但正式决策必须带理由和来源;私有草稿不能直接写进共享核心记忆。
2. **交接怎么压** — 只传 3–5 条核心记忆 + 结构化交接包,不复制聊天记录原文。
3. **冲突怎么裁** — 同时保留两份说法和出处,交产品 Agent 或人裁决,结果写成新记录并标记 `supersedes`。
4. **说法是否自洽** — 每条结论记着引用了哪几条记忆;呈现层 `_conclusions` 逐条重算:引用还在、说法没变 → 一致;同一 `fact_key` 出现另一种说法 → 需复核;引用的记忆被裁决取代/遗忘 → 失效并指向新记录。比对用 `_same_claim` 归一化后逐字比,不做模糊相似度。

交接包固定字段:任务、已确认事实、关键决策及理由、未决问题、下一步、引用了哪几条记忆、不要重复做什么。

## 记忆的使用方式与初始化步骤

> 对应命题手册「提交清单」第一条：README 写清记忆的使用方式与初始化步骤。

### 1. 记什么、分几类、每条有哪些字段

**记什么**：只记「项目事实 / 决策 / 约束 / 未决问题」这类可复用结论，**不存聊天记录原文**（检索会全是噪声）。
一条记忆 = 一个 `fact_key`（如 `budget`、`mvp_scope`）+ 一个规范说法 `claim`（如 `8000`）+ 正文 + 出处。

| 字段（`metadata`） | 含义 | 示例 |
|---|---|---|
| `fact_key` | 事实的稳定编号，冲突比对与引用溯源都靠它 | `budget` |
| `claim` | 这条事实的规范说法（冲突比对只比它，不做前缀匹配） | `8000` |
| `domain` | 属于哪个域：`core` / `handoff` / `private` | `core` |
| `written_at` | **绝对时间**（ISO 8601）。入库一律转绝对时间，「上周」这种相对时间不能用 | `2026-12-05T09:12:00+00:00` |
| `source` | 出处（谁说的 / 哪份材料）。回答里每条结论都回指它 | `评审会纪要` |
| `agent_id`（写入者，MemoraX 原生字段） | 主体：谁写的 | `pm` |
| `origin` | 数据来源标记。预置历史带 `preset:demo-history-v1`，现场产生的不带 | `preset:demo-history-v1` |
| `to_agent` | 仅交接包：只给谁读 | `writer` |
| `supersedes` / `resolution` | 仅裁决记录：取代哪条事实、裁决人 / 理由 | `budget` |

> **关于手册建议的「标签、重要度」字段**：我们没有单独的 `tags` / `importance` 列，这是有意的取舍——
> MemoraX 的检索过滤只认 `agent_id / app_id / session_id / mem_type / created_at`，自定义字段要在返回后本地过滤；
> 再加两列标签只会增加维护面、不带来检索收益。我们用三个更硬的机制替代：
> ① `fact_key` 就是结构化标签（检索锚词直接锁定它）；② `domain` 决定可见性（谁能读比「重要度」更关键）；
> ③ 重要度体现在**协议动作**上——冲突中的事实自动标 `stale`、裁决写 `supersedes`、容量上限 30 条按 `written_at` 淘汰最旧。

### 2. 怎么取（写入 → 检索 → 使用 的闭环）

```python
from src.memory_store import MemoryStore
from src.agents import MemoryAgent, build_handoff, resolve

store = MemoryStore()                                # 自动读 .env 里的 MEMORAX_API_KEY
store.write_core("首期预算上限 8000 元", agent_id="pm", session_id="s1",
                 fact_key="budget", source="评审会纪要", claim="8000")   # ① 写入（等 success 才返回）
hits = store.search_core("预算多少？")                # ② 检索（已过冲突账本：旧说法被屏蔽）
agent = MemoryAgent("pm", store)
reply = agent.ask("首期预算上限多少？")                # ③ 使用：回答里每条结论带 [fact_key] 出处
build_handoff(store, "pm", "writer", "s1", "把产品决策交给写作")          # 压缩 3–5 条 + 7 字段交接包
resolve(store, "budget", "8000", resolver="pm", reason="评审会拍板")      # 冲突裁决写回 supersedes
```

| 步骤 | 调谁 | 做什么 |
|---|---|---|
| 写入 | `MemoryStore.write_core / write_private / write_handoff` | 写 MemoraX（异步 202 → 轮询到 `status=success` → 真实客户端再做落库确认）；同时登记本地事实索引 |
| 检索 | `MemoryStore.search_core / recall / read_handoff` | 调 MemoraX 检索 → 按域过滤 → 用冲突账本屏蔽被取代 / 已遗忘 / 重建前的旧记录 → 截断到 `top_k` |
| 使用 | `MemoryAgent.ask` / `build_handoff` / `eval_memory.py` | 把检索结果当**唯一**事实来源拼进回答 / 交接包；每条结论带 `[fact_key]`，可点回出处；记忆里没有就明说「不能凭空下结论」 |

### 3. 初始化步骤（从零到可演示）

**A. 真实 MemoraX（答辩主路径，有 Key 时）**

```bash
cp .env.example .env            # 填 MEMORAX_API_KEY=...（.env 已 gitignore，绝不提交）
python scripts/smoke_test.py    # ① 冒烟：每次换新 app_id=t7-agent-memory-smoke-<时间>，不碰演示数据，可反复跑
python scripts/seed_history.py  # ② 灌预置历史（幂等可续跑，结尾对账 16/16）
python scripts/demo_chain.py    # ③ 跑 9 步接力 → web/trace.json + trace.js（live）
python scripts/eval_memory.py   # ④ 15 题有/无记忆对比评测（只读检索）→ web/eval_report.{json,md,js}
python webapp/server.py --live --port 8765   # ⑤ 真实模式界面（按 Key 分场；页面可点「新开一场」重演）
```

> 预置历史脚本 `scripts/seed_history.py` 灌的是**演示剧本数据**（16 条核心事实 + 2 份交接包 + 4 条私有草稿），
> 每条带 `origin=preset:demo-history-v1` 与过去的 13 位毫秒 `timestamp`，页面与文档都如实标「预置」。详见 [docs/01](docs/01-预置历史说明.md)。
> Web 呈现层的真实模式按 Key 分场：首次进入新场次会用真实 MemoraX 接口灌同一套 22 条预置历史（进度在页面横幅可见），
> 之后每步的写入 / 裁决 / 检索都是真实的 MemoraX 调用（`runs/live/<key_fp>/r<N>/` 只存本地账本与进度）。

**B. 离线模拟（无 Key / 断网兜底 / 自动化测试；不是真实 MemoraX 返回）**

```bash
git clone https://github.com/LittleGreyy/MemoraX.git && cd MemoraX
python webapp/server.py --offline --port 8765      # 首次启动自动灌预置历史 16+2+4 条（幂等，可续跑）
# 打开 http://127.0.0.1:8765/ → 按「交接 → 冲突 → 裁决 → 结果变化」走一遍
python -m unittest discover -s tests               # 155 个离线测试
python scripts/smoke_test.py --dry-run             # 全链路冒烟（写入→检索→冲突→裁决→遗忘→容量→预置→重载）
```

离线模式用 1 号 `FakeMemorax`（按开发者文档 v0.1.0 建模的假服务）+ 独立账本 `conflict_ledger.web.json`，
不碰真实 MemoraX、不烧配额；代码路径与真实模式**完全同一条**（同一个 `MemoryStore` / `MemoryAgent`），
但**离线发生的一切是本机模拟，页面数据声明里会明确标出，不作为真实 MemoraX 调用证据**。

### 4. 「第 1 天」体验（没有历史时产品也要成立）

预置历史是为了演示「积累之后」，但**第 1 天不能是空的**：

- **页面可现场点**：顶栏「空实现测试」/ 抽屉第五个视图「第 1 天 · 空实现测试」，同一道题问三遍——
  **空库**（把记忆换成空白）→ **第 1 天**（只写下 1 条记忆）→ **第 21 天**（当前演示库），三栏并排看回答怎么从「不能凭空下结论」长成带出处的完整答案。
  空库与第 1 天是后端沙盘（独立假服务 + 临时账本，只读不写，不碰真实服务）。
- **真实入口**：`POST /api/day-one {question?, agent_id?, claim?}` 返回三栏回答；`GET /api/state` 的 `day_one` 字段带预置问题与评测摘要。
- **第 1 天就有的东西**：写第一条记忆时就有 `fact_key` / `source` / 绝对时间，第 1 天起每条回答就带出处、可溯源；
  没有记忆时 `MemoryAgent.ask` 的离线回答是「共享核心记忆里没有检索到与问题直接相关的事实，我不能凭空下结论」——**不编数字**。

## 空实现测试：拿掉 MemoraX，作品还剩什么

评审规则：把记忆换成空白，产品仍几乎完整可用 = 记忆只是装饰；产品直接不成立 = 记忆是承重墙。

| 把 MemoraX 换成空白 | 会发生什么 | 代码 / 证据 |
|---|---|---|
| 交接 | `read_handoff` 读不到任何交接包 → 写作 Agent 没有「已确认事实 / 未决问题」，第一句话无法体现继承 | `src/agents.py::_offline_answer`（无 handoff 分支）；页面「第 1 天 · 空实现测试」空库栏 |
| 冲突 | 没有两份说法可比 → 冲突检测无从发生，裁决台永远空着 | `src/memory_store.py::detect_conflict` 依赖检索；`webapp/service.py::step_conflict` 检出 `detected=false` |
| 引用溯源 | 没有 `fact_key` / `source` → 每条结论无法点回记忆，`citation_rate = 0` | `web/eval_report.json`：无记忆组五项指标全 0%，27 条引文 → 0 条 |
| 回答 | 只能给通用建议（「先做用户调研、再定 MVP」），不能给出任何具体数字 | `src/agents.py::ask_without_memory`；`webapp/service.py::day_one` 空库栏 |
| 可视化 | 黑洞轨道上没有任何节点、没有轨道、没有交接弧线 | `webapp/static/app.js::nodeSpecs` 全部来自 `/api/state` 的 facts / handoffs / private |

**空实现测试怎么现场做**：打开页面 → 顶栏「空实现测试」→ 点一道题 → 左边「空库」栏就是答案：0 条引用、0 条核心、0 条交接、
「共享核心记忆里没有检索到与问题直接相关的事实，我不能凭空下结论」。再点右边「第 21 天」栏：2 条引用、继承交接包、每条带出处。
（`scripts/eval_memory.py` 的 15 题有/无记忆对照是同一件事的定量版：有记忆五项 100%，无记忆全 0%。）

## 评分维度自检（对应通用评分标准）

| 维度 | 权重 | 我们的证据 |
|---|---:|---|
| 记忆核心性 | 30% | 空实现测试见上（无记忆全 0%）；页面可点三栏对照；`eval_memory.py` 15 题定量 |
| 产品完成度 | 25% | 一条线走完「预置 → 交接 → 冲突 → 裁决 → 结果变化」；155 个离线测试；真实服务踩坑 8 条已修；原子写账本 + 失败回滚 + 幂等重试 |
| 创新性 | 20% | 「记忆黑洞」：把记忆域 / 交接 / 冲突映射成引力轨道，裁决 = 两条说法钉在视界两侧；`supersedes` 写回新记忆而非覆盖；容量 30 条淘汰最旧 |
| 技术实现 | 15% | 四域隔离（`user_id` + `metadata.domain`）；异步写入轮询 + 落库确认 + 重试；冲突账本本地软删除（MemoraX 无删除接口）；重建屏蔽 `rebuilt_at`；写入失败账本回滚 |
| 现场呈现 | 10% | 答辩主路径＝真实模式（真实 MemoraxClient 真写 / 真检索）；断网兜底＝离线模拟（FakeMemorax，明确标模拟）；10 分钟讲稿 + 视频分镜（docs/04）；数据声明入口；`--dry-run` 不覆盖 live 数据 |

**加分观察点**：记忆可视化（黑洞 + 五视图）✓ / 带出处的回答（每条结论 `[fact_key]` 可点回出处）✓ /
遗忘与隐私（私有域 `user_id` 隔离、软删除、容量淘汰、`forget` 后重建屏蔽）✓ /
真实数据（live `web/trace.json` 与 `web/eval_report.json` 来自真实 MemoraX，预置剧本如实声明，不虚构用户反馈）✓

## 评委在看什么

评分权重:记忆核心性 30% / 产品完成度 25% / 创新性 20% / 技术实现 15% / 现场呈现 10%。

T7 重点考察四件事,这也是我们的验收标准:

- **多主体建模** — 谁写、谁读、谁继承?记忆域与可见性是否清晰?
- **记忆压缩** — 交接时传什么?摘要质量如何?
- **冲突裁决** — 矛盾记忆如何被发现、呈现与处理?
- **一致性** — 多个 Agent 对同一事实的表述是否自洽?

加分项:记忆可视化、回答带出处、认真处理遗忘与隐私。

**T7 四个评审点 → 落点在哪(逐条可查)**

| 评审点 | 我们的做法 | 代码 / 现场证据 |
|---|---|---|
| 多主体建模 | 四个域(`user_id` + `metadata.domain`):共享核心 / 私有草稿(每人独立 `user_id`)/ 交接包(`to_agent`)/ 冲突账本;`can_read` 判权,私有草稿只有本人搜得到 | `src/memory_store.py::can_read / search_private / read_handoff`;`tests/test_memory_layer.py` 私有隔离用例;抽屉「记忆网络」三列 + 上锁的私有卫星 |
| 记忆压缩 | 交接只传 3–5 条核心记忆 + 7 个固定字段(任务 / 已确认事实 / 关键决策及理由 / 未决问题 / 下一步 / 引用了哪几条记忆 / 不要重复做什么),不复制聊天原文;`build_packet` 按重要度选条,`cited_memory_ids` 保留回溯引用 | `src/agents.py::build_packet / _parse_handoff` + `src/memory_store.py::HANDOFF_FIELDS`;`webapp/service.py::_handoff_packet_of`;现场交接包点开可见 7 段 |
| 冲突裁决 | 同一 `fact_key` 出现不同 `claim` → 协议层自动检出并登记账本(两边说法 + 出处并排、不合并);裁决写成带 `supersedes` 的新记忆,旧说法检索时被账本屏蔽(不删除、可审计) | `src/memory_store.py::detect_conflict / record_conflict / resolve_conflict`;`webapp/service.py::step_conflict / resolve`;抽屉「冲突裁决」并排卡 + 裁决前后检索对比 |
| 一致性 | 每条结论记 `cites` + `assumes`(当时依据的说法);呈现层 `_conclusions` 每次刷新逐条重算:引用还在且说法没变 → 一致;同一事实出现另一种说法 → 需复核;引用的记忆被裁决取代 / 遗忘 → 失效并指向新记录。`_same_claim` 归一化后逐字比,不做前缀 / 模糊匹配 | `webapp/service.py::_conclusions / _same_claim`;`tests/test_presenter.py::test_step_conflict_detects_and_marks_stale_conclusions / test_same_claim_is_exact_not_prefix / test_outcome_when_8000_wins`;实测:第 2 步 3 条结论变「需复核」→ 采信 8000 后 3000 方 2 条变「失效」、8000 方 1 条回「一致」→ 第 4 步 v1 结论 `superseded_by=live-writer-v2-budget` |

> 说明卡 `webapp/static/card.html` 第 2 块把这四条写成「四条协议」,打印出来一页 A4 可直接交评委。

## 技术约束(动手前必读)

MemoraX 公开接口目前只有三个:

- 记忆写入 `POST /v1/memories/add` — 异步返回 202,必须轮询任务状态
- 记忆检索 `POST /v1/memories/search`
- 任务状态查询

这意味着:

- **没有删除、更新、用户画像接口。** 软删除、冲突裁决、权限控制全部在我们自己的协议层做,别在答辩里说"调了删除接口"。
- **写入是异步的**,必须等 `status: success` 再检索,否则现场会搜出空结果。
- **检索过滤只支持** `agent_id`、`app_id`、`session_id`、`mem_type`、`created_at`。自定义字段要在检索返回后由应用层过滤。
- **Add 没有 `mem_type` 参数**（按开发者文档 v0.1.0 核对过）：记忆分类是 MemoraX 自己抽的 `categories`，不是调用方写的。所以域隔离用 `user_id` + `metadata` 打标，检索时本地过滤。
- **请求级 `timestamp` 只写 `event_created_at`**：文档说「合法时间会用于写入的 `event_created_at` 元数据」，`created_at` 是服务端记录创建时间，不保证等于事件时间。所以预置历史的排序、重建屏蔽一律读 `metadata.written_at`（本地写入时已记下），再退回 `event_created_at` / `created_at`；smoke 里验证的是 `event_created_at`。
- **`metadata` 是扩展属性，文档没承诺原样回传**：协议层的域隔离、冲突检测依赖 `metadata`（`fact_key` / `domain` / `claim` / `to_agent`）。`smoke_test.py` 真服务模式会实测 metadata 是否原样返回；若真服务不回传，需要改成正文标记兜底（已记在待验证清单）。
- **时间一律转绝对时间入库**,「上周」「昨天」入库即失真。

## 红线

- 别做成几个 prompt 互相聊天 — 重点是记忆的结构化流转与压缩
- 别让记忆无限膨胀 — 要设计容量与淘汰策略
- 不伪造实测数据、不虚构用户反馈
- 硬编码演示剧本必须声明
- 不把聊天记录直接塞进 prompt 冒充记忆
- 预置的历史数据,答辩时要如实说明哪些是预置、哪些是实时产生

## 代码结构

```
src/
├── memorax_client.py   MemoraX 客户端：add / 轮询 / search（1 号）
├── memory_store.py     记忆协议层：四个域 / 交接包 / 冲突账本 / 容量淘汰 / 预置声明（1 号）
├── fake_memorax.py     离线假服务：按文档 v0.1.0 建模，只给测试和 --dry-run 用
└── agents.py           Agent 编排层：三个 Agent 角色 / 记忆化回答带出处 / 交接包压缩 / 冲突场景 / 有·无记忆对照（2 号）
tests/
├── test_memory_layer.py  离线测试：假服务按文档建模，不烧配额（73 个：1 号 70 + 2 号 3）
├── test_agents.py        编排层离线测试：接力 / 交接压缩 / 冲突裁决 / 对照 / 子句选条（14 个）
├── test_presenter.py     呈现层后端测试：预置状态 / 步骤顺序 / 裁决 / 结果变化 / 重置 / 空实现测试 / 分场 / 鉴权（47 个）
├── test_acl.py           Agent 权限网关：读写白名单 / 漏网后端过滤 / 丢 domain 交接判权 / 正文裁剪（10 个）
└── test_open_demo.py     一键启动脚本：真实模式优先 / 离线强制 / 端口复用与顺延 / 令牌透传（11 个）
scripts/
├── seed_history.py     预置历史种子：调研→产品→写作 21 天 16 条事实 + 2 份交接 + 4 条私有（全为预置剧本数据）
├── smoke_test.py       全链路冒烟：写入→检索→冲突→裁决→遗忘→容量→预置→重载
├── demo_chain.py       编排演示入口：跑完整条接力链路，产出 web/trace.json 给 3 号界面
└── eval_memory.py      对比评测：15 题 有记忆 vs 无记忆，产出 web/eval_report.{json,md,js}
webapp/                 3 号呈现层（记忆黑洞版）：记忆网络 + 冲突裁决 + 引用溯源 + 第 1 天（零依赖，离线可跑）
├── server.py           HTTP 服务（标准库 ThreadingHTTPServer）
├── service.py          PresenterService：只读消费 MemoryStore 视图 + 现场 4 步剧本 + day_one 空实现测试
├── bootstrap.py        离线（FakeMemorax + 预置历史）/ 真实（MemoraxClient）两种装配
├── demo_contract.json  2 号 → 3 号输出契约样例（预置剧本，页面「数据声明」如实标注）
├── static/             index.html / blackhole.js（WebGL 黑洞）/ textures.js（行星贴图）/ blackhole.css / app.js / card.html
└── README.md           3 号交付说明：启动、演示路径、API、契约、声明
web/                    2 号界面（早期版）：记忆网络图 / 冲突裁决台 / 有·无记忆对照 / 对比评测面板
├── index.html          读 web/trace.json（或 trace.js）离线回放
├── trace.json           demo_chain.py 生成的 live 轨迹（同名 .js 供 file:// 直接打开）
├── trace.dryrun.*      --dry-run 回归产物（不覆盖 live trace）
├── eval_report.json    eval_memory.py 的 live 评测结果（逐题 15 条）
├── eval_report.md      同一份评测的 Markdown 报告
├── eval_report.js      window.__EVAL__，供 file:// 直接打开 index.html 渲染评测面板
├── eval_report.dryrun.*  --dry-run 回归产物（不覆盖 live 报告）
docs/
├── 01-预置历史说明.md        预置 22 条逐条清单 + 哪些是预置/哪些实时 + 对账方式
├── 02-对比结果报告.md        15 题评测口径、汇总指标、逐题明细、诚实边界
├── 03-记忆说明卡.md          一页纸「记忆说明卡」（提交物）
├── 04-10分钟演示讲稿.md      10 分钟口播讲稿 + 视频分镜脚本
├── 05-一键演示命令.md        离线 / live 命令顺序、重演注意、常见问题
├── 06-真实服务踩坑记录.md    真实 MemoraX 实测踩坑与处理（答辩硬料）
├── 07-后端架构审计报告.md    后端架构审计（A–J 分类、真实/模拟边界）
└── 08-命题手册对照.md        主办方《赛道命题手册》v1.0 对照：红线、评分、提交清单、缺口
.env.example             环境变量样例（复制为 .env 填 Key）
```

常用命令（都不需要 Key）：

```bash
python -m unittest discover -s tests            # 全部离线测试（共 155 个：记忆层 73 + 编排层 14 + 呈现层 47 + 启动脚本 11 + 权限网关 10）
python -m unittest tests.test_memory_layer -v   # 记忆层单元测试（73 个）
python -m unittest tests.test_agents -v         # 编排层测试（14 个）
python -m unittest tests.test_presenter -v      # 呈现层后端测试（47 个）
python -m unittest tests.test_acl -v             # Agent 权限网关测试（10 个）
python -m unittest tests.test_open_demo -v       # 一键启动脚本测试（11 个）
python scripts/smoke_test.py --dry-run          # 全链路冒烟，假服务 + 临时账本
python scripts/seed_history.py --list           # 看预置历史清单（不写）
python scripts/seed_history.py --dry-run        # 假服务走一遍灌入，临时账本
python scripts/demo_chain.py --dry-run          # 2 号编排演示：产出 web/trace.dryrun.json（离线，不覆盖 live 的 trace.json）
python scripts/demo_chain.py --dry-run --serve  # 同上并起本地服务，打开 http://127.0.0.1:8765/index.html
python scripts/eval_memory.py --dry-run         # 离线对比评测回归（写 web/eval_report.dryrun.*，不覆盖 live 报告）
python webapp/server.py --offline --port 8765   # 3 号呈现层（记忆黑洞）：离线演示（假服务 + 预置历史），开 http://127.0.0.1:8765/
```

### 呈现层（3 号）：让记忆被看见

`python webapp/server.py --offline` 起来后打开 `http://127.0.0.1:8765/`，整屏是**按广义相对论测地线真实渲染的 WebGL 黑洞**
（`blackhole.js` 片元着色器，72 步数值积分）：三个 Agent 的行星、事实 / 私有草稿 / 交接包是绕黑洞公转的轨道节点
（`textures.js` 逐像素程序化贴图），冲突时两条说法钉在视界两侧、整屏转琥珀色。

一条演示路径走完**交接 → 冲突 → 裁决 → 结果变化**：右下「当前一幕」卡片推进四步；「全部视图」抽屉收着
**记忆网络 / 冲突裁决 / 引用溯源 / 时间轴 / 第 1 天 · 空实现测试** 五个视图（冲突页 3000 vs 8000 并排 + 证据 + 现场裁决 + 裁决前后检索对比；
引用溯源每条结论可展开出处链，被取代的旧说法标红；第 1 天三栏对照：空库 0 引用 → 第 1 天 1 条 → 第 21 天继承交接包）；顶栏还有**「空实现测试」**（直达第 1 天视图）与**「数据声明」**（预置 / 现场 / 评测口径）。
入场仪式、转场冲击波、裁决落槌印章、数字滚动、换口径扫光等动效遵循 `prefers-reduced-motion`；无 WebGL 时自动回退成 CSS 黑洞。
详见 [webapp/README.md](webapp/README.md)。离线模式下用 1 号 `FakeMemorax` 假服务 + 独立账本
`conflict_ledger.web.json`，不碰演示数据；有 `.env` 时可 `--live` 走真实服务（不提供重置）。

拿到 Key、在 `.env` 填好 `MEMORAX_API_KEY` 之后（按顺序跑，详见 [docs/05-一键演示命令.md](docs/05-一键演示命令.md)）：

```bash
python scripts/smoke_test.py                    # 真服务冒烟：每次换新 app_id=t7-agent-memory-smoke-<时间>，不碰演示数据，可反复跑
python scripts/seed_history.py                  # 真写预置历史（幂等可续跑，写一条记一条；结尾对账 16/16）
python scripts/demo_chain.py                    # 真服务跑一遍演示链路 → web/trace.json + trace.js（live；彩排请加 --ledger/--app-id 隔离）
python scripts/eval_memory.py                   # 真服务对比评测（只读检索，不写库）→ web/eval_report.{json,md,js}
```

> 约定：`demo_chain.py --dry-run` 默认写 `web/trace.dryrun.json`（同名 `.js` 为 `web/trace.dryrun.js`），**不会覆盖 live 的 `web/trace.json` / `web/trace.js`**；要输出到别处加 `--out /tmp/trace_dry.json`（同名 `.js` 一起走）。
> ⚠️ 现场重演冲突要**干净命名空间**：v8 里 budget 已裁决为 8000，重跑 s4 会 `detected=false`；换 `T7_SHARED_USER` / `T7_PRIVATE_PREFIX`（下一批用 v8，见 [docs/05](docs/05-一键演示命令.md) §2）。

## 2 号编排层 & 3 号界面（已补齐）

`src/agents.py` 把三个 Agent 接在 `MemoryStore` 上（不碰 HTTP，只调 1 号接口）：

```python
from src.agents import MemoryAgent, build_handoff, resolve, run_chain

agent = MemoryAgent("researcher", store)
reply = agent.ask("目标用户是谁？预算多少？")       # 带记忆回答，每条结论带 [fact_key] 出处
none  = agent.ask_without_memory("目标用户是谁？")   # 同一问题的无记忆对照
h = build_handoff(store, "researcher", "pm", "s1", "把调研结论交给产品")  # 压缩 3–5 条 + 7 字段
resolve(store, "budget", "8000", resolver="pm", reason="评审会拍板")      # 裁决写回 supersedes
trace = run_chain(store)                           # 9 步全链路，返回 trace dict
```

两种回答引擎，`reply["engine"]` 如实标注，答辩不要混说：

- `offline`：没配 LLM Key 时的规则编排，回答由 recall 到的记忆按模板拼出（不是大模型生成），
  可离线复现、供测试与断网兜底。
- `llm`：配置 `MEMORAX_LLM_API_KEY` + `MEMORAX_LLM_BASE_URL` + `MEMORAX_LLM_MODEL` 后，
  把记忆拼进 prompt 真调大模型；调用失败自动回退 `offline` 并在 `reply["note"]` 里记原因。
  **比赛期间 LLM 走主办方模型 API 平台 AffordableRouter**（OpenAI 兼容）：
  注册/兑换码在 https://cn.affordablerouter.com/ ，接入教程 https://cn.affordablerouter.com/docs ，
  模型与价格 https://cn.affordablerouter.com/pricing 。本地 `.env` 填：
  `MEMORAX_LLM_BASE_URL=https://cn.affordablerouter.com/v1`、`MEMORAX_LLM_API_KEY=<平台创建的 Key>`、
  `MEMORAX_LLM_MODEL=<GET /v1/models 返回的模型 ID>`（用 `curl -H "Authorization: Bearer $KEY" https://cn.affordablerouter.com/v1/models` 查）。

`web/index.html` 读 `web/trace.json`（或 `trace.js`）：记忆网络图（谁写谁读谁继承 + 私有域隔离 +
预置声明 + 冲突账本）、账本概览与容量条、9 步时间线（交接 → 冲突 → 裁决 → 裁决后检索 → 对照）、
冲突裁决台（两边说法与出处并排，裁决后标采纳/被取代）、**对比评测面板**（读 `eval_report.js` 的
15 题 live 结果：有记忆 vs 无记忆五项指标 + 逐题明细）。顶部徽章会显示 `DRY-RUN / LIVE` 与
`离线规则编排 / 大模型`，`dry-run` 的轨迹不代表真实 MemoraX 返回。

账本 `conflict_ledger.json` 默认在仓库根目录（已 gitignore，是运行时状态）；冒烟脚本用独立的
`conflict_ledger.smoke.json`（每次真跑前自动清空），和演示数据分开。
账本是原子写（先写同目录临时文件再替换），写到一半崩溃不会把账本截断；万一账本文件读坏了
（比如被手改坏），启动时会另存一份 `.broken-<时间戳>` 备份并以空账本继续跑，不会让演示直接崩。

1 号已经把地基搭好。2 号、3 号不要直接碰 HTTP,统一调 `MemoryStore`:

```python
from src.memory_store import MemoryStore

store = MemoryStore()                       # 自动读 .env 里的 Key
store.write_core("预算 3000", agent_id="researcher", session_id="s1",
                 fact_key="budget", source="访谈1", claim="3000")  # 自动查重/登记冲突
hits = store.search_core("预算多少？")       # 结果已过冲突账本过滤
store.write_handoff(from_agent="researcher", to_agent="pm", session_id="s1", packet={...})
memory = store.recall("pm", "预算")          # 一次拿回 core / handoff / private 三类
```

地基函数清单见 `src/memory_store.py` 顶部注释。补充几条 2 号、3 号会用到的：

- `store.write_core(..., fact_key=, claim=)` — 带 `fact_key` 时**自动**查同 key 的不同说法并登记进账本；有冲突时 `store.last_conflict` 就是账本条目（`None` 表示没有）。灌数据不想多一次检索可传 `check_conflict=False`（只是跳过语义检索；账本里已挂着这条事实的冲突/裁决时，新说法仍会照常登记或重开冲突，不会绕过账本）
- `store.detect_conflict(fact_key, claim)` — 只查不登记，返回旧说法列表
- `store.record_conflict(fact_key=, claim=, source=, agent_id=)` — 手动登记一条说法（同一说法去重；`fact_key` / `claim` 为空会 `ValueError`；若这条事实已在本地索引里，会把库里那条当前说法一并记成第一方）
- `store.resolve_conflict(fact_key=, winner_index=, resolver=, reason=, session_id=)` — 裁决定胜负，把结果写成一条带 `supersedes` 的新记忆；裁决后如果又出现**不同**说法会重开一轮冲突（上一轮归档到 `history`），如果又出现**相同**说法不算冲突、照常可见。**重复裁决同一胜者按幂等返回（不会多写记录）；想改判必须先写入或登记不同说法重开冲突**，不能直接覆盖上一轮裁决。`resolver` / `reason` 为空会 `ValueError`；裁决后 `facts` 索引里的 claim/agent/source 会同步成胜者口径
- `store.forget(fact_key)` / `store.enforce_capacity(max_facts=)` — 软删除 / 超容量淘汰最旧（按 fact_key 计，上限 30）；`enforce_capacity` 批量淘汰只落盘一次
- `store.list_facts()` — 可见事实列表（每条带 `status`: active / conflict / resolved，`preset` 标记预置，`claims` 冲突两边说法）
- `store.ledger_snapshot()` — 账本只读快照 + `summary`（事实数、未决/已裁决冲突数、已遗忘数、容量、预置条数）；已遗忘的事实不计入冲突统计，和 `list_facts` 口径一致
- `store.can_read(agent_id, hit)` — 读权限校验（核心所有人可读，私有仅本人，交接包仅接手方）；传非 dict 返回 `False`
- `store.mark_seeded(seed_name, item)` / `store.is_seeded(item)` — 预置历史声明，答辩对账用
- `store.recall(agent_id, query)` — 2 号首选：一次返回 `{"core": [...], "handoff": [...], "private": [...]}`

几条输入约定（写错会直接 `ValueError`，不会悄悄写入脏数据）：

- `fact_key` 统一按字符串存（传数字也会转成 `"123"`，否则 JSON 落盘重载后键会变字符串、账本对不上）；`fact_key` 为空串或纯空白等于没传。
- 私有域（`write_private` / `search_private`）的 `agent_id` 不能为空（否则会拼出 `t7-private-None` 这种脏命名空间）。
- `timestamp_ms` 只接受 13 位毫秒整数或 `-1`（`-1` 表示当前时间，字符串 `"-1"` 也认）；`content` 不能是空白。
- 账本里被手改坏的结构（字段类型错、`resolved` 不是 dict、`claims` 混进非 dict、旧格式 `archived` 是字符串）加载时统一归一化，不会让演示中途崩。

### 预置历史数据（答辩必须声明）

`scripts/seed_history.py` 写入的是**演示剧本的预置数据**，不是真实调研或真实用户反馈：
16 条核心事实（调研 7 / 产品 6 / 写作 3）、2 份交接包（researcher→pm、pm→writer）、4 条私有草稿。
每条都带 `metadata.origin="preset:demo-history-v1"` 和过去的 `timestamp`（第 1–20 天），
本地账本 `seeded` 段逐条记账，`list_facts()` 里 `preset=True`。现场由 2 号编排实时产生的记忆不带 `origin`。
逐条清单、哪些是预置/哪些是实时、怎么对账见 [docs/01-预置历史说明.md](docs/01-预置历史说明.md)。

### 对比评测（任务 4 交付）

`scripts/eval_memory.py`：15 题覆盖调研 / 产品 / 写作，每题在「有记忆」与「无记忆」两种条件下各答一次，
输出 `web/eval_report.{json,md,js}`（live）或 `web/eval_report.dryrun.*`（离线回归，不覆盖 live）。
口径：回答引擎固定离线规则编排，衡量「记忆检索 + 引用链路」，不是大模型生成质量。
当前 live 结果（`app_id=t7-agent-memory`，只读检索）：有记忆 引用率 100% / 出处可追溯率 100% /
事实命中率 100% / 全中题 100% / 引用标注率 100% / 引文 27 条全部可追溯；无记忆全部 0%。
口径与诚实边界见 [docs/02-对比结果报告.md](docs/02-对比结果报告.md)。

### 真实服务实测约束与踩坑（答辩硬料）

- **按 `user_id` 语义去重**（与 `app_id` 无关）：同一 user_id 语义相近的新写入会被合并进旧记录，槽位饱和后直接丢弃。
  演示用干净命名空间 `t7-mem-v8-core` / `t7-mem-v8-private-{agent}`，可用 `T7_SHARED_USER` / `T7_PRIVATE_PREFIX` 覆盖重灌；
  已用尽 `t7-shared`、`t7-team-core`、`t7-mem-core`、`t7-mem-v2-core`、`v3`–`v6`（v5 把 `out_of_scope` 并进 handoff、v6 把 `success_metrics` 并进 `positioning`、v7 首次 `schedule` 被并掉后补写）。
- **一次写入拆成多条 fact**：同一 `write_id` 会在检索里出现多次 → `read_handoff` 按 `write_id` 去重 + 同方向只留最新；`search_core` 按 `write_id` 去重。
- **偶发静默丢弃写入**：返回 success 但查不到 → `_add_verified` 落库确认 + 最多 4 次重试，失败记 `unverified_writes`。
- **语义检索对疑问词敏感**：整句「用户痛点是什么？」召回不到 `pain_point` → 拆子句、剥疑问词；再进一步改成**锚词优先 + 锚词补检**（`_anchor_facts` + `_select_core`），引文从 105 条收敛到 27 条且零噪声。
- **语义分/正文波动**：同一子句两次检索 top1 可能不同；服务端会改写正文（排期「14 天」→ 按周表述）→ 选条靠锚词锁定，评测关键词按库内真实正文核验。
- **服务端改写正文**（「14 天」→「14天」，甚至改成按周表述）→ 评测关键词两边去空白再比；`q-schedule` 的 live 关键词按 v8 库内正文用「4 周 / 上线」。
- 完整 8 条见 [docs/06-真实服务踩坑记录.md](docs/06-真实服务踩坑记录.md)。

### 答辩交付物（docs/）

| 交付物 | 文件 |
|---|---|
| 预置历史说明 | [docs/01-预置历史说明.md](docs/01-预置历史说明.md) |
| 对比结果报告 | [docs/02-对比结果报告.md](docs/02-对比结果报告.md)（原始：`web/eval_report.md`） |
| 一页纸「记忆说明卡」 | [docs/03-记忆说明卡.md](docs/03-记忆说明卡.md) |
| 10 分钟演示讲稿 / 视频分镜 | [docs/04-10分钟演示讲稿.md](docs/04-10分钟演示讲稿.md) |
| 一键演示命令 | [docs/05-一键演示命令.md](docs/05-一键演示命令.md) |
| 真实服务踩坑记录 | [docs/06-真实服务踩坑记录.md](docs/06-真实服务踩坑记录.md) |
| 命题手册对照（主办方要求核对） | [docs/08-命题手册对照.md](docs/08-命题手册对照.md) |

## 约定

- API Key 只放本地 `.env`(已被 `.gitignore` 忽略),绝不提交仓库、不发群里。页面里填 Key 也只写到本机 `.env`（不落日志、不进仓库）。
- 提交物:开源仓库、10 分钟内演示视频、可运行 Demo + 离线录屏兜底、一页纸「记忆说明卡」。
- 口径:核心链路以**真实 MemoraX** 为准（答辩主路径＝`--live` 真实模式）；离线模式是本地 FakeMemorax 模拟，只作测试与断网兜底，页面「数据声明」与预置历史（16+2+4）均如实标注。自动演示的冲突裁决按预设剧本采纳 8000 元，不是算法自动判定。
- 分工见 [分工.md](分工.md)。
