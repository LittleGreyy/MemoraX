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
└── memory_store.py     记忆协议层：四个域 / 交接包 / 冲突账本 / 容量淘汰（1 号）
tests/
└── test_memory_layer.py  离线测试：假服务按文档建模，不烧配额
.env.example             环境变量样例（复制为 .env 填 Key）
```

1 号已经把地基搭好。2 号、3 号不要直接碰 HTTP,统一调 `MemoryStore`:

```python
from src.memory_store import MemoryStore

store = MemoryStore()                       # 自动读 .env 里的 Key
store.write_core("预算 3000", agent_id="researcher", session_id="s1", fact_key="budget")
hits = store.search_core("预算多少？")       # 结果已过冲突账本过滤
store.write_handoff(from_agent="researcher", to_agent="pm", session_id="s1", packet={...})
```

地基函数清单见 `src/memory_store.py` 顶部注释。补充几条 2 号、3 号会用到的：

- `store.detect_conflict(fact_key, claim)` — 写新事实前查有没有别的说法，返回旧说法列表
- `store.record_conflict(fact_key=, claim=, source=, agent_id=)` — 登记两条冲突说法
- `store.resolve_conflict(fact_key=, winner_index=, resolver=, reason=, session_id=)` — 裁决定胜负，会把结果写成一条带 `supersedes` 的新记忆
- `store.forget(fact_key)` / `store.enforce_capacity()` — 软删除 / 超容量淘汰最旧
- `store.ledger` — 账本原文（`conflicts` 冲突、`archived` 遗忘、`facts` 索引），3 号可视化读这里

跑离线测试（不需要 Key、不调真实接口）：`python -m unittest tests.test_memory_layer -v`

## 约定

- API Key 只放本地 `.env`(已被 `.gitignore` 忽略),绝不提交仓库、不发群里。
- 提交物:开源仓库、10 分钟内演示视频、可运行 Demo + 离线录屏兜底、一页纸「记忆说明卡」。
- 分工见 [分工.md](分工.md)。
