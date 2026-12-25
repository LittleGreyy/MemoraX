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

## 记忆架构

分四个域,先画清谁写、谁读、谁继承:

| 域 | 存什么 | 谁能读 |
|---|---|---|
| 共享核心记忆 | 项目事实、决策、约束、未决问题 | 所有 Agent |
| 私有专项记忆 | 各自的过程草稿、原始材料 | 仅自己 |
| 交接包 | 压缩后的结构化摘要(3–5 条核心记忆) | 接手方 |
| 冲突账本 | 同一事实的两种说法、证据、裁决结果 | 裁决者 |

三条协议:

1. **谁能写** — 任何 Agent 可提出记忆,但正式决策必须带理由和来源;私有草稿不能直接写进共享核心记忆。
2. **交接怎么压** — 只传 3–5 条核心记忆 + 结构化交接包,不复制聊天记录原文。
3. **冲突怎么裁** — 同时保留两份说法和出处,交产品 Agent 或人裁决,结果写成新记录并标记 `supersedes`。

交接包固定字段:任务、已确认事实、关键决策及理由、未决问题、下一步、引用了哪几条记忆、不要重复做什么。

## 评委在看什么

评分权重:记忆核心性 30% / 产品完成度 25% / 创新性 20% / 技术实现 15% / 现场呈现 10%。

T7 重点考察四件事,这也是我们的验收标准:

- **多主体建模** — 谁写、谁读、谁继承?记忆域与可见性是否清晰?
- **记忆压缩** — 交接时传什么?摘要质量如何?
- **冲突裁决** — 矛盾记忆如何被发现、呈现与处理?
- **一致性** — 多个 Agent 对同一事实的表述是否自洽?

加分项:记忆可视化、回答带出处、认真处理遗忘与隐私。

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
└── test_presenter.py     呈现层后端测试：预置状态 / 步骤顺序 / 裁决 / 结果变化 / 重置（14 个）
scripts/
├── seed_history.py     预置历史种子：调研→产品→写作 21 天 16 条事实 + 2 份交接 + 4 条私有（全为预置剧本数据）
├── smoke_test.py       全链路冒烟：写入→检索→冲突→裁决→遗忘→容量→预置→重载
├── demo_chain.py       编排演示入口：跑完整条接力链路，产出 web/trace.json 给 3 号界面
└── eval_memory.py      对比评测：15 题 有记忆 vs 无记忆，产出 web/eval_report.{json,md,js}
webapp/                 3 号呈现层（记忆黑洞版）：记忆网络 + 冲突裁决 + 引用溯源（零依赖，离线可跑）
├── server.py           HTTP 服务（标准库 ThreadingHTTPServer）
├── service.py          PresenterService：只读消费 MemoryStore 视图 + 现场 4 步剧本
├── bootstrap.py        离线（FakeMemorax + 预置历史）/ 真实（MemoraxClient）两种装配
├── demo_contract.json  2 号 → 3 号输出契约样例（预置剧本，页面「数据声明」如实标注）
├── static/             index.html / blackhole.js / blackhole.css / app.js（WebGL 黑洞 + 原生 JS，无构建）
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
└── 06-真实服务踩坑记录.md    真实 MemoraX 实测踩坑与处理（答辩硬料）
.env.example             环境变量样例（复制为 .env 填 Key）
```

常用命令（都不需要 Key）：

```bash
python -m unittest discover -s tests            # 全部离线测试（共 101 个：记忆层 73 + 编排层 14 + 呈现层 14）
python -m unittest tests.test_memory_layer -v   # 记忆层单元测试（73 个）
python -m unittest tests.test_agents -v         # 编排层测试（14 个）
python -m unittest tests.test_presenter -v      # 呈现层后端测试（14 个）
python scripts/smoke_test.py --dry-run          # 全链路冒烟，假服务 + 临时账本
python scripts/seed_history.py --list           # 看预置历史清单（不写）
python scripts/seed_history.py --dry-run        # 假服务走一遍灌入，临时账本
python scripts/demo_chain.py --dry-run          # 2 号编排演示：产出 web/trace.dryrun.json（离线，不覆盖 live 的 trace.json）
python scripts/demo_chain.py --dry-run --serve  # 同上并起本地服务，打开 http://127.0.0.1:8765/index.html
python scripts/eval_memory.py --dry-run         # 离线对比评测回归（写 web/eval_report.dryrun.*，不覆盖 live 报告）
python webapp/server.py --offline --port 8765   # 3 号呈现层（记忆黑洞）：离线演示（假服务 + 预置历史），开 http://127.0.0.1:8765/
```

### 呈现层（3 号）：让记忆被看见

`python webapp/server.py --offline` 起来后打开 `http://127.0.0.1:8765/`，一条演示路径走完
**交接 → 冲突 → 裁决 → 结果变化**：三列 Agent 记忆网络（谁写 / 谁读 / 谁继承，可按视角切换）、
预算 3000 vs 8000 并排 + 证据 + 现场裁决、裁决前后同一问题的检索对比、每条结论可展开出处链。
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
> ⚠️ 现场重演冲突要**干净命名空间**：v7 里 budget 已裁决为 8000，重跑 s4 会 `detected=false`；换 `T7_SHARED_USER` / `T7_PRIVATE_PREFIX`（下一批用 v8，见 [docs/05](docs/05-一键演示命令.md) §2）。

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
- `llm`：配置 `MEMORAX_LLM_API_KEY`（或 `OPENAI_API_KEY`）+ 可选 `MEMORAX_LLM_BASE_URL` /
  `MEMORAX_LLM_MODEL` 后，把记忆拼进 prompt 真调大模型；调用失败自动回退 `offline` 并在
  `reply["note"]` 里记原因。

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
  演示用干净命名空间 `t7-mem-v7-core` / `t7-mem-v7-private-{agent}`，可用 `T7_SHARED_USER` / `T7_PRIVATE_PREFIX` 覆盖重灌；
  已用尽 `t7-shared`、`t7-team-core`、`t7-mem-core`、`t7-mem-v2-core`、`v3`–`v6`（v5 把 `out_of_scope` 并进 handoff、v6 把 `success_metrics` 并进 `positioning`、v7 首次 `schedule` 被并掉后补写）。
- **一次写入拆成多条 fact**：同一 `write_id` 会在检索里出现多次 → `read_handoff` 按 `write_id` 去重 + 同方向只留最新；`search_core` 按 `write_id` 去重。
- **偶发静默丢弃写入**：返回 success 但查不到 → `_add_verified` 落库确认 + 最多 4 次重试，失败记 `unverified_writes`。
- **语义检索对疑问词敏感**：整句「用户痛点是什么？」召回不到 `pain_point` → 拆子句、剥疑问词；再进一步改成**锚词优先 + 锚词补检**（`_anchor_facts` + `_select_core`），引文从 105 条收敛到 27 条且零噪声。
- **语义分/正文波动**：同一子句两次检索 top1 可能不同；服务端会改写正文（排期「14 天」→ 按周表述）→ 选条靠锚词锁定，评测关键词按库内真实正文核验。
- **服务端改写正文**（「14 天」→「14天」，甚至改成按周表述）→ 评测关键词两边去空白再比；`q-schedule` 的 live 关键词按 v7 库内正文用「4 周 / 上线」。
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

## 约定

- API Key 只放本地 `.env`(已被 `.gitignore` 忽略),绝不提交仓库、不发群里。
- 提交物:开源仓库、10 分钟内演示视频、可运行 Demo + 离线录屏兜底、一页纸「记忆说明卡」。
- 分工见 [分工.md](分工.md)。
