# 呈现层（3 号）· 让记忆被看见

对应 `分工.md` 里 3 号的三件事：**记忆网络可视化**、**引用溯源面板**、**冲突呈现 + 演示界面**。
零依赖（Python 标准库 + 原生 JS/CSS），离线可跑，不碰 1 号的数据结构，只调 `MemoryStore` 的公开接口。

## 启动

```bash
# 真实模式（答辩主路径）：.env 里填好 MEMORAX_API_KEY 后，真写 / 真检索 MemoraX
python webapp/server.py --live --port 8765
# 打开 http://127.0.0.1:8765/

# 离线模拟（无 Key / 断网兜底 / 自动化测试）：1 号 FakeMemorax 假服务 + 预置历史 16+2+4 条
# 注意：离线是本地模拟，不是 MemoraX 真实返回，不作为真实调用证据
python webapp/server.py --offline --port 8765
```

- 离线账本 `conflict_ledger.web.json`、现场快照 `conflict_ledger.web.snapshot.json`、写入日志 `webapp_demo_log.json` 都在仓库根目录，已 gitignore；和演示数据账本 `conflict_ledger.json` 分开，互不影响。
- **真实模式按 Key 分场（第 19 轮）**：每个 Key 各自一场（自己的干净 `user_id` 命名空间 + 自己的 `app_id`），数据存 `runs/live/<Key 指纹>/r<N>/`（已 gitignore）。新 Key 第一次进、或点「新开一场」，都会新开一场并从第 0 步开始，后台先灌 22 条预置历史（约 4 分钟，页面顶部有进度条，灌完自动提示）；同一个 Key 再进还是它那一场、进度不丢；旧场只隔离不删除。MemoraX 没有删除接口，所以这里的「重新开始」是新开一个干净命名空间，不是清空旧数据。
- 离线模式重置会清空临时账本按预置历史重灌（不删真实库任何东西）。
- 两种模式也能**在页面里直接切**：顶栏右侧的模式胶囊（`离线模拟` / `真实模式`）→ 弹层选模式 → 确认后页面自动重载。**选「真实模式」时会直接出现 Key 输入框**：没有 Key 就贴一个（可勾「记住到本机 `.env`」下次不用再填），已有 Key 可留空直接用或填新的替换；填错会在 1 秒内报「Key 校验没通过」。在真实模式下打开弹层会出现「这个 Key 新开一场（从第 0 步重新开始）」。底层接口 `POST /api/mode {mode, key?, remember?}`、`POST /api/demo/reset`；桌面快捷方式现在**有 Key 默认起真实模式**（无 Key / `--offline` 才起离线模拟，详见第 22 轮说明）。
- 跑测试：`python -m unittest discover -s tests -v`（155 个，离线；呈现层单测用 `tests.test_presenter -v` 是 47 个，权限网关用 `tests.test_acl -v` 是 10 个，启动脚本用 `tests.test_open_demo -v` 是 11 个）。

## 界面一览（记忆黑洞版）

整屏是一个**按广义相对论测地线真实渲染的 WebGL 黑洞**，记忆结构变成绕黑洞的引力轨道。

**2.0 信息架构（第 15 轮重构）**：顶部导航降密成两组——场景（自动演示 / 全部视图）与系统（动效开关 / 更多：空实现测试、说明卡、数据声明、重置演示，后两项归入「数据」）；左侧信息列 = 品牌 + 标题 + 一句话简介 + 记忆核心统计（共享事实容量条 / 交接包 / 私有草稿 / 冲突）+ 三个 Agent 协作状态（悬停同步高亮对应行星与轨道）；中央黑洞始终是绝对中心；右侧「记忆控制台」= 当前步骤卡 + 六组记忆（共享记忆、私有草稿、交接信息、冲突记录、裁决状态、结果变化），全部读真实 `/api/state`，**随步骤只自动展开当前那组**，其余可手动折叠/展开；底部是可点击的时间线（预置历史 → 交接 → 冲突 → 裁决 → 结果变化：点已走过的步打开对应视图、点下一步直接推进、点更远的步给出顺序提示）。窄屏（≤900px）时控制台收成右下「记忆控制台」悬浮按钮 + 底部抽屉。

- **黑洞渲染器 `blackhole.js`**（WebGL 片元着色器，零依赖）：每个像素从摄像机发射光线，按史瓦西度规近似方程 `a = -1.5·h²·r/|r|⁵` 数值积分 **72 步**；落入视界 `r < 1` 的光线被吞掉（纯黑阴影），逃逸光线采样程序化星空；穿过吸积盘平面时按开普勒差速旋转 + 多普勒集束着色（一侧蓝移偏白、一侧红移偏橙），形成上下光弧与光子环。冲突时黑洞整体转琥珀色（`setMood({conflict, tint})`），写入步骤触发闪光脉冲（`flash`）。
- **引力轨道 `#orbits`（SVG 层）**：三个 Agent 的行星走内环公转；16 条预置事实是无标签小圆点（避免画面杂乱），现场写入的关键事实带文字标签；私有草稿在外环虚线上锁；交接弧线从黑洞上缘掠过连接两个 Agent；**冲突说法 3000 / 8000 钉扎在黑洞上方两侧**（琥珀大节点 + 虚线 + 「冲突」小标，点击直达裁决页）。
- **行星贴图 `textures.js`**（ImageData 逐像素程序化，行星 192px / 岩石 ≥54px）：调研 = 冰巨星、产品 = 海洋行星、写作 = 气态巨行星（条带 + 大红斑）；星环 5 层同心环拆前后弧、缓慢进动；私有卫星是带 18 个陨石坑的岩石。
- **信息分层**：主画面只留「黑洞 + 轨道 + 左侧核心状态 + 右侧记忆控制台 + 底部时间线」，五个视图收进全屏抽屉；节点详情是右侧详情面板（与控制台同一右边线同位，打开时控制台淡出让位）。
- **按作者分扇区、整圈缓慢公转**（`W_ORBIT = 0.0042 rad/s`，约 25 分钟一圈）；交接时产品写的节点滑向写作行星的扇区（`localStorage` 记住归属）；新增节点落到本扇区最大空隙、淡入；失效节点淡出。
- **动效**：入场仪式（1.4s 标题幕，可点击 / Esc 跳过）、转场冲击波（交接冷白 / 冲突琥珀 / 裁决暖红）、裁决落槌印章、数字滚动、冲突呼吸边、右下卡片换幕推入、换口径扫光（新定稿只扫一次）、失效结论压暗删除线；全部遵循 `prefers-reduced-motion`，「动效 开/关」可一键暂停。
- **标签避让**：行星名是固定障碍物；现场事实标签只往下让（最多 72px）；冲突说法大字只往上让（最多 60px，不离开吸积盘上沿亮带）。每帧按屏幕包围盒算一次（`placeOrbit()` 末尾），实测第 2 步说法节点滑动时、第 4 步写作扇区 3 条现场事实均 0 重叠。
- **无 WebGL 回退**：`body.no-webgl` 用 CSS 径向渐变画一个静态「引力井」，页面仍可读可点；回退模式的几何（中心点 / 视界半径 / 轨道半径）与 WebGL 渲染器共用同一套公式（`fallbackGeo()` 对齐 `layoutNow()`），节点不会跑出屏幕，顶栏同时标出「渲染 CSS 回退」，不让评委误以为渲染坏了。
- **一页纸说明卡** `card.html`：自带样式的独立 A4 页，随账本状态实时更新，打印自动切白底（`@media print` 里把浅色字全改深、`zoom:.78` 压到一页；改前 A4 宽下实测 1432px 会打成两页，改后 1004px、`printToPDF` 实测 1 页）。

## 演示路径（一条线：交接 → 冲突 → 裁决 → 结果变化）

| 步 | 做什么 | 走的是哪个接口 | 页面会看到什么 |
|---|---|---|---|
| 0 预置历史 | 初始状态 | `seed_history.seed` 灌入的 16 + 2 + 4 条 | 三颗 Agent 行星 + 16 条轨道事实 + 2 条预置交接弧线 + 4 条上锁的私有卫星；右下卡片给出下一步 |
| 1 交接 | 产品 Agent 交给写作 Agent | `write_handoff(pm→writer)` + `write_core` × 2 | 新增「现场交接」弧线、写作扇区多出 2 条现场事实（带标签）、2 条现场结论 |
| 2 冲突 | 评审会报出预算 8000 | `write_core(fact_key=budget, claim=8000)`，1 号自动检出冲突 | 整屏转琥珀、四周呼吸边；3000 / 8000 钉在视界两侧；冲突页并排两张说法卡 + 证据；3 条结论变「需复核」 |
| 3 裁决 | 选边 + 写理由 | `resolve_conflict(winner_index, resolver, reason)` | 落槌印章「采信 8000」；新记录 `supersedes=budget`；检索验证：同一问题裁决前 2 条、裁决后只剩 1 条裁决记录 |
| 4 结果变化 | 立项书写 v2 | `write_core(budget_final)` + `forget(draft_budget)` | 旧结论标「失效」并指向 v2；v2 出处链展开能看到裁决记录 + 被取代的旧说法；账本 archived +1 |

两个分支都支持：采信 8000（v1 预算结论失效、v2 取代 v1）和采信 3000（维持调研口径、评审会结论失效）。

演示辅助：第 0 步有「开始：交接给写作 Agent」，第 1~4 步右下卡片给出下一步；顶栏「自动演示」一键从当前步骤跑到结果变化（默认采信 8000），每步完成后停留几秒（交接后 4.2s、冲突/裁决后各 5.4s、结果变化后 4.0s）再走下一步，按钮上显示进度「自动演示 1/4」，运行中再点一次可暂停（等下一步时立刻停，等接口返回时这步做完再停）；自动演示进行中手动写操作会被拦截提示。

## 五个视图（抽屉「全部视图」）

- **记忆网络**：三列 Agent 卡片（谁写：按作者分列核心事实；谁读：每张卡片标明权限；谁继承：交接包只给接手方）。冲突时同一事实的两条说法各归各自作者列，中间用琥珀色「冲突中」连起来。私有草稿上锁。底部交接包列表可点开看内容。
- **冲突裁决**：两种说法并排（大字号说法 + 提出者 + 出处 + 时间 + 证据），待裁决时可直接裁决（选边、裁决人、理由必填），裁决后变「采信 / 被取代」并出现前后对比（裁决前 2 条 → 裁决后 1 条）和自由检索框（调 `search_core`，已过账本过滤）。
- **引用溯源**：每条结论（预置 6 条 + 现场若干）都带状态（一致 / 需复核 / 失效）、内联引用标号、出处链「结论 ← 依据的记忆 ← 来源」，已裁决的引用下面挂「被取代的旧说法」，并列出「还被哪些结论引用」。
- **时间轴**：21 天记忆回放。按真实日期排事实 / 交接 / 私有 / 裁决，三条泳道，滑块或「回放」逐条显现。
- **第 1 天 · 空实现测试**（本轮新增）：同一道题问三遍——**空库**（把记忆换成空白）/ **第 1 天**（只写下 1 条记忆）/ **第 21 天**（当前演示库），三栏并排看引用数 0 → 1 → N；下方附 15 题有/无记忆评测表（读 `web/eval_report.json` 的 `summary`）。空库与第 1 天是后端沙盘（独立 `FakeMemorax` + 系统临时目录里的临时账本，查完即删），**只读**：不写演示库、不写日志、真实模式下也不碰真实 MemoraX。顶栏「空实现测试」按钮直接打开这个视图。

## API

> **鉴权（第 23 轮 H3）**：除 `/api/health` 外，所有 `/api/*` 都必须带 `X-MemoraX-Token`（每次启动随机生成、注入同源 HTML 的 `<meta name="memorax-token">`；页面 JS 自动带上，直接打开页面即可；未带/错令牌返回 401 `unauthorized`）。默认响应视角不含私有草稿 / 交接包正文：`/api/state`（及步骤响应内嵌 `state`）只给计数与结构（私有项带 `chars / redacted`、交接项 `packet: null`、时间轴私有文案为「私有草稿」）；演示总控台页面带 `X-MemoraX-Scope: console` 才返回全文。`/api/health` 公开（一键启动脚本探端口模式用）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/state` | 整页状态（唯一数据源，前端每次操作后拿它重画）；含 `day_one` 字段（预置问题 + 评测摘要）与 `seeding` 字段（真实模式当前场次 / 灌预置历史进度：`{active, done, failed, written, total, unverified, error, run, app_id}`；离线为 `null`）；默认视角不含私有 / 交接正文（见上方鉴权说明） |
| GET | `/api/progress` | 真实模式当前写入进度（前端在等写入时每 0.3 秒轮询）：`{active, action, label, done, total, elapsed}`；没在写入时 `{active:false}`；只读内存、不拿服务锁，写入中也能秒回 |
| POST | `/api/demo/step` | `{action: handoff \| conflict \| resolve \| outcome}`；顺序不对返回 409 `out_of_order`；真实模式灌预置历史期间 409 `seeding_in_progress`（灌失败 502 `seeding_failed`） |
| POST | `/api/conflict/resolve` | `{fact_key?, winner_claim, resolver, reason}`；理由 < 4 字返回 400 `reason_too_short`；`resolver` 只接受契约 `resolver_options`（`pm` / `human`），否则 400 `bad_resolver` |
| POST | `/api/search` | `{query, top_k}` → 只读 `search_core` 预览（看账本过滤是否生效）；`top_k` 非法 400 `bad_top_k` |
| POST | `/api/day-one` | `{question?, agent_id?, claim?}` → 只读空实现测试：空库 / 第 1 天 / 当前库各答一次；问题超 120 字 400 `question_too_long` |
| POST | `/api/demo/reset` | 离线模式：清空临时账本重灌，回到第 0 步。真实模式（按 Key 分场）：给当前 Key 新开一场（新命名空间 + 新 `app_id`），返回 `{ok, step:0, fresh_run:true, run, prev_run, app_id, seeding}`，旧场保留不动；`--live` 且显式指定账本路径的旧式单账本仍 409 `reset_forbidden` |
| POST | `/api/mode` | `{mode: live \| offline, key?, remember?}`：页面内切换数据源（换当前服务对象，不删不改账本）；`live` 带 `key` 时先用一次只读检索校验，无效 401 `bad_key`（不保存）；没有可用 Key 且没填 → 400 `key_required`；`remember:true` 把校验通过的 Key 写进本机 `.env`（被 `.gitignore` 忽略）；只填不勾则只存在服务内存。响应含 `run / app_id / seeding / fresh_run`（换了新场才 `fresh_run:true`）。非法 mode 400 `bad_mode` |
| GET | `/api/health` | `{ok, mode, can_live, key_from, key_note}`：`key_from` = `input`（本次页面输入）/ `saved`（已存 `.env`）/ `file`（环境变量或 `.env`）/ `null`；只给状态说明，绝不回显 Key |

## 2 号 → 3 号的输出契约

`webapp/demo_contract.json`：现场剧本用的交接包、现场事实、结论（含 `cites` 引用的 fact_key 与 `assumes` 假设的说法）。2 号编排层产出同结构的结论对象，3 号按它做引用溯源和一致性检查：

```json
{
  "id": "live-writer-v2-budget",
  "agent_id": "writer",
  "text": "立项书 v2 定稿：首期预算 8000 元……",
  "cites": ["budget", "budget_final"],
  "assumes": {"budget": "8000", "budget_final": "8000 元（评审会口径）"},
  "step": 4,
  "preset": false
}
```

- `cites`：引用了哪几条记忆（fact_key）。
- `assumes`：这条结论成立所依赖的说法；当前记忆的说法变了 / 正在冲突 / 已遗忘，结论就会标「需复核 / 失效」并给出原因。
- `preset`：预置剧本数据标记（页面上单独分组，答辩时好区分）。

## 预置 / 现场口径（与 1 号 preset 语义对齐）

1 号 `list_facts()` 的 `preset` 表示「**fact_key 的源头**是否预置历史」：预置 key（如 `budget`）被现场改写后仍为 `preset=True`（1 号 `test_preset_mark_survives_live_conflict_and_resolution` 专门保证这一点，答辩要如实区分来源）。呈现层需要区分「当前说法是不是本场现场写的」，因此 `webapp/service.py` 在 `facts` 每条上派生 `live` 字段（本场 `live_facts` 里出现过的 fact_key 即 `live=True`）；`summary.live_facts / preset_facts`、时间轴、写入统计都按 `live` 计，前端节点/徽标也用 `f.live`。

## 数据声明（红线）

- 预置历史 16 条核心事实 + 2 份交接包 + 4 条私有草稿来自 `scripts/seed_history.py`，全部是**演示剧本数据**，不是真实调研 / 真实用户反馈；每条带 `origin=preset:demo-history-v1`，页面上标「预置」。
- 现场步骤（交接 / 8000 元 / 裁决 / v2 定稿）走真实 `MemoryStore` 接口、不带 origin，页面上标「现场」。离线模式下底层是 1 号的 `FakeMemorax` 假服务，不是真 MemoraX。
- 页面顶栏「数据声明」随时可打开核对，写清当前模式、预置/现场条数、账本统计；「第 1 天 · 空实现测试」里空库 / 第 1 天两栏是本地沙盘，页面明说「只读不写」。

## 截图（docs/screenshots/blackhole/）

| 文件 | 画面 |
|---|---|
| `k-step0.png` / `m-step0.png` | 第 0 步：黑洞 + 轨道节点 + 三颗 Agent 行星 + 右下当前一幕 |
| `k-planet.png` / `m-planet-ice.png` / `m-planet-ocean.png` / `m-planet-gas.png` | 三颗行星的程序化贴图特写 |
| `h-sector-step0.png` | 按作者分扇区的轨道布局 |
| `h-transfer-seq.png` / `f-transfer-b.png` | 交接时节点滑向接手方扇区的转场 |
| `k-conflict.png` / `m-conflict.png` / `h-conflict-pin.png` | 冲突态：整屏琥珀 + 3000 / 8000 钉在视界两侧 |
| `w-conflict.png` / `w-resolved.png` | 冲突裁决页：并排说法 + 裁决后采信/被取代 |
| `w-prov.png` / `w-step4.png` | 引用溯源与第 4 步结果变化 |
| `f-mouse.png` / `g-lens.png` | 鼠标引力拖拽与指针引力透镜 |
| `w-narrow.png` / `h-narrow.png` / `k-narrow.png` / `m-narrow.png` | 窄屏（≤900px）布局 |
| `r3-dayone-empty-test.png` | 第 1 天 · 空实现测试：空库 / 第 1 天 / 第 21 天三栏对照（0 / 1 / 2 条引用） |
| `r3-dayone-eval.png` | 同一视图下方：15 题有/无记忆评测表（100% vs 0%） |
| `r5-no-webgl-fallback.png` | 无 WebGL 回退：CSS 引力井 + 节点全在屏内 + 顶栏标「渲染 CSS 回退」 |
| `r5-no-webgl-drawer.png` | 回退模式下点「去裁决」仍能打开冲突裁决抽屉（功能不受影响） |
| `r5-card-print-one-page.png` | 说明卡 `card.html` 的打印态：白底深字、整张压进一页 A4（`printToPDF` 实测 1 页） |
| `r6-conflict-labels-clean.png` | 第 2 步冲突：说法大字「3000 / 8000」会绕着黑洞转，转到行星名底下时自动上让，不再叠字 |
| `r6-step4-labels-clean.png` | 第 4 步：写作扇区 3 条现场事实标签按 3 级错开 + 每帧避让，实测 0 重叠 |
| `r8-live-mode-step1.png` | 真实模式（`server.py --live`，v8 命名空间）第 1 步：顶栏「模式 真实 MemoraxClient」、共享核心 18/30（16 预置 + 2 条现场写入）、交接包 3（2 预置 + 1 现场） |

> 旧版（星场版 / 星云版）截图保留在 `docs/screenshots/` 根目录与 `docs/screenshots/cosmos/`，仅作历史对照；当前界面以 `blackhole/` 为准。

## 性能（第 9 轮：卡顿修复 + 第 9b 轮：画质回归，实测数据）

测试环境：Windows 11 / 2560×1600 屏 / devicePixelRatio 1.5 / Intel 核显（ANGLE D3D11）/ Chrome headless。
量法：`requestAnimationFrame` 采 180–240 帧的**帧间隔分布**（p50 / p90 / p99 / mean / slowPct = 帧间隔 >20ms 的占比）。
只看平均值会被大量 8ms 快帧拉平（改前 mean 只有 18.9ms，但 46% 的帧超过 20ms，肉眼就是卡），
所以判据用 slowPct。

### 前端（三轮对照）

| 指标 | 改前（第 8 轮） | 第 9 轮（降画质换流畅） | **第 9b 轮（画质恢复后）** |
|---|---|---|---|
| slowPct（>20ms 帧占比） | **46%** | 0–2% | **6–8%** |
| p50 帧间隔 | 16.7 ms | 4.2 ms | **8.3–8.4 ms** |
| p90 | 37.5 ms | 8.4 ms | **16.7–17.4 ms** |
| p99 | 58.2 ms | 12.7 ms | **25.3 ms** |
| mean | 18.9 ms | — | **9.7 ms** |
| 打开右侧抽屉时 p50 | 20.8 ms | 5.9 ms | **8.3 ms**（slowPct 11%） |
| GL 缓冲 / 步数 / quality | 1280 宽 / 72 步 / 被截断 | 1152 宽 / 72 步 / 0.62 | **1280×800 / 56 步 / 1.0** |
| dust 画布 / 粒子数 | 3840×2400 / 1230 | 2560×1600 / 820 | **3840×2400 / 1230** |

> 第 9 轮修好了 GL 自适应的截断 bug，结果 `quality=0.62` 的初始值**第一次真正生效**，加上上限降到 1152、
> dust dpr 降到 1、粒子砍到 820 —— 卡顿是没了，但画面糊了、星尘稀了（用户反馈「画质怎么降低那么多」）。
> 第 9b 轮把这三项全部恢复到第 8 轮水平，改成**先降光线步数、再降分辨率、最后降帧**，用更划算的方式换回流畅：
> slowPct 6–8%（改前 46%），p50 8.3ms 仍在 16.7ms 帧预算的一半以内。

四处根因与改法：

1. **`#orbits` SVG 每帧重写 25 个节点**（最大头，单独隐藏后 p50 8.5→4.2ms）
   → `.orbits` 提成独立合成层（`will-change: transform` + `translateZ(0)`，只重绘这张 SVG 不带着整页重排）
   → `placeOrbit()` 节流到 32ms（~30fps）；`resize` / 状态切换传 `force=true` 立即刷新，不闪旧位置。
2. **`dust-canvas` 在 dpr 1.5 下是 3840×2400（920 万像素）+ 每帧 1230 次 `drawImage` 全屏叠加**
   → 第 9 轮把 dpr 降到 1、粒子砍到 820 换来 0–2%；第 9b 轮实测 dpr 1.5 只多 1% 慢帧（p90 12.6→16.6ms），
   于是**恢复 dpr 1.5 + 1230 粒子**，改为 sprite 预热进缓存（不再每帧 `makeSprite`）+ `resizeDust` 重置 ctx 状态。
3. **`backdrop-filter: blur(14px)` 拖慢合成**（抽屉打开时 p50 20.8→16.6ms）
   → 删掉（抽屉底色本来就是 `rgba(4,6,14,.94)` 几乎不透明，视觉无损）。
4. **GL 自适应画质是坏的 + 降分辨率太亏**：`bufW = min(1280, cssW*dpr*quality)` 里 `maxWidth=1280` 把 `quality` 完全截断
   （2560×1600@1.5 下 `cssW*dpr*quality=2380` 永远被截到 1280），降画质根本不生效。
   → 改成 `targetW = min(MAX_GL_WIDTH, cssW*dpr)` 再 `* quality`，`MAX_GL_WIDTH=1280`、`quality` 初始 **1.0**（满档）。
   → 光线步数从编译期常量 `#define STEPS 72` 改成 `STEPS_MAX 56` + `uniform float uSteps`，运行时可在 **56↔48** 动态调
   （实测 56 步与 72 步截图肉眼无差别，但 1280 宽 + 56 步 slowPct 仅 1%；降分辨率到 1408 宽反而 18%）。
   → **步数下限必须 ≥48（踩过的坑）**：步数 ≤40 时，从上方绕过来本该打到吸积盘的光线跑不完循环就退出，
   盘的上半部整块消失、被一条水平直线硬切（用户截图「上半部呢」就是这个）。44 正常、40 开始截断 → 取 48 留余量。
   另加 1.5s 启动预热期不统计 slowPct（首屏要编译着色器 + 灌预置历史 + 建 25 个 SVG 节点，不排除就会一进来被判慢、步数直降）。
   → 自适应顺序：**slowPct>35 先降步数（56→48，每次 -8）→ 再降 glFps（30→20）→ 最后才降 quality（1.0→0.6，每次 -0.08）**；
   `slowPct<8 且 avg<13` 才逐级回升（顺序相反）。另删掉 `draw()` 里每帧重复的 `bindBuffer / enableVertexAttribArray / vertexAttribPointer`。

剩余慢帧归因（2560×1600@1.5 实测）：隐藏 dust → slowPct 3%；隐藏 orbits → slowPct 1%；
即 6–8% 的慢帧里约一半来自 920 万像素的星尘层、另一半来自 25 节点 SVG 的 30fps 重排 —— 都在预算内，不再继续砍画质。

### 快捷方式与重置（第 9b 轮修复）

- 桌面快捷方式 → `scripts/open_demo.py` → `pick_port()` 原来遇到「端口上已有服务且健康」就直接复用，
  结果复用了当时在 8765 上跑的 `--live` 测试服务，页面进的是**真实模式**，而真实模式不能重置
  （MemoraX 没有删除接口，已写入的记忆删不掉）→ 点「重置」报 409 `reset_forbidden`。
  → `pick_port()` 改为**只复用 offline 服务、遇到 live 跳过**（也不抢它的端口），保证快捷方式永远打开可重演的离线演示。
- 另在 `app.js` 给 `#btn-reset` 加了 live 模式守卫：真在真实模式下点重置，会提示原因并指路「关掉页签，双击桌面 MemoraX 记忆黑洞」。
- **第 22 轮（按主办方《赛道命题手册》调整）**：有 Key 时桌面入口默认起真实模式（`--live`）：同模式服务复用、遇到另一种模式顺延找空端口；真实模式起不来（Key 失效 / 网络）才自动退回离线模拟；`open_demo.py --offline` 可强制离线模拟。真实模式不再自动 reset（保留进度 / 按 Key 分场）。

### 后端（`/api/state`）

| 指标 | 改前 | 改后 |
|---|---|---|
| 第 1 次 `/api/state`（冷） | **4.2 s** | 启动后台预热 3.5 s，用户请求时已命中缓存 |
| 第 2 次起 `/api/state`（热） | **4.2 s** | **3–6 ms** |
| 页面从 reload 到 25 个节点出现 | **~4.2 s** | **0.65–0.76 s** |

根因：一次 `_build_state` 要 3 次 `search_private` + 2 次 `read_handoff` + 1 次 `search_core`，
真实服务每次远端检索 0.6–0.9 s（串起来 4 秒多），而页面每次操作后都要拿整页状态。

改法（`webapp/service.py`）：四层缓存 + 写操作精准失效 ——
- `_state_cache` 整页状态（命中返回深拷贝，防止调用方改脏缓存）；用 `_files_stamp()`
  （账本/快照/日志/eval 报告的 `mtime_ns+size` 指纹）校验，外部脚本改了账本立刻感知并重建。
- `_priv_cache` 私有域检索（本层只读不写，仅 `reset` 清空）。
- `_handoff_cache` 交接包（按接手方缓存，写交接只清 `writer` 那一方）。
- `_search_cache` 检索预览（写核心事实 / 裁决 / 遗忘后清空；`resolve()` 里裁决后立刻失效，
  保证 `verification.after` 真的是裁决后的检索结果，不是缓存里的裁决前快照）。
- `webapp/server.py` 启动时后台线程预热一次 `state()`（静态页面照常秒开，不阻塞）。

> 回归：`python -m unittest discover -s tests -q` 116 tests OK；离线模式五步（交接→冲突→裁决→结果变化→重置）
> 全链路走通，裁决后 `verification.after` 只剩裁决记录 `8000`（缓存失效正确）。

## 视觉与交互升级（第 10 轮，三轮，实测数据）

风格基准：深空黑 / 暗蓝 / 深空灰为底，冷白 / 冰蓝 / 少量星云紫为强调，克制发光、玻璃面板、统一圆角与缓动令牌（`--r-* / --sh-* / --ease-out / --ease-in-out`），无大面积高饱和渐变与廉价霓虹。

**第一轮 · 视觉设计、布局、颜色、字体、组件**
- 行星（`textures.js` / `app.js`）：贴图分辨率 8×（r=34 → 272px）；更硬的晨昏线 + 临边昏暗 + 晨昏线散射 + 海面高光 + 夜面城市灯 + 冰极光；4 层渐变行星环（前后环分层遮挡，两端自然淡出）+ 右下大气反光弧；胶囊名牌（色点 + 名称）替代压在球体上的大字，下移避开环带。
- 小球 → 星辰：`fact` / `claim` 改为白热核心 + 彩色光晕 + 四芒主星 + 45° 副芒；`claim` 另加深色柔边盘与双细环；`private` 改为暗冷小星 + 虚线小轨道。
- 粒子（`app.js::initDust`）：背景星 720 颗分 3 层景深（远 380 / 中 260 / 近 80），各层独立速度方向、色温与十字星芒；绕洞星尘 360 颗按开普勒差速；轨道尘埃 200 颗；流星更克制。
- 黑洞（`blackhole.js`）：光子环 4 层（白热内线 / 金白主环 / 暖晕 / 冰蓝外缘，外加宽柔桥接光晕），吸积盘降过曝（`0.52+1.15`、`0.54`）；修 `starfield()` 星点半径 `0.46→0.19`，消除引力透镜拉出的斜向条纹；二次穿越按光学深度衰减，外缘渐隐至 `DISK_OUT+2.6` 并用轻量尘埃分支填补主盘与透镜像之间的空隙，使上下弧连成一整圈（详见下方补修说明）。
- 全局 UI：新增 `--ice/--ice-2/--violet` 与圆角/阴影/缓动令牌，展示字体改无衬线；顶栏与步骤轨改玻璃胶囊；主按钮去廉价实心渐变；入场幕加第二道环与扫光加载条；抽屉/节点面板/数据声明进出动画与快速连点保护（`showPanel/hidePanel` + `_tHide` + `.out`）。
- **性能取舍（实测）**：`backdrop-filter` 在 2560×1600@1.5 下使 p90 从 16.7ms 升到 20.7ms、slowPct 从 7.8% 升到 10–13%，故全部移除（CSS 中 `backdrop-filter` 计数 0），常驻面板改用多层渐变玻璃 + 内高光 + 阴影，视觉秩序不变。

**第二轮 · 转场、镜头运动、行星选中、交互反馈**
- 物理引擎去抖动：`tickFlow` 原来是「加速度 + 欠阻尼弹簧」（阻尼比 ζ≈0.4），指针停留时持续施力、反复过冲 30px。改为「目标偏移 + 指数平滑逼近」，无速度项、无过冲、位移上限 7px（行星 2.5px），指针移开约 0.2s 柔和回位。实测悬停 1.6s 内偏移单调衰减 1.4→0px，无任何往复振荡。
- 镜头聚焦：`blackhole.js::targetCenter()` 在 `body.panel-open` 时目标中心从 0.52 左移到 0.43，给右侧详情面板让位；`cx/cy` 改为帧率无关的指数缓动，并按距离动态收敛（帧率 30→20 时节奏不变）。实测点击行星后中心 660.7→606.3 平滑过渡，关闭后回到 728。
- 选中与悬停：行星加 `.selring / .selring2` 柔和高亮环（淡入 + 极缓呼吸），其余节点 `.dim/.dim-lite` 让位；去掉浏览器给 SVG `<g tabindex>` 画的默认方形焦点框，键盘焦点改走 `:focus-visible` 高亮环；节点悬停平滑缩放 + 光晕提亮；信息面板内容按阅读顺序错峰淡入（`npItemIn` 0.03–0.28s）。
- 交互态补齐：`.dtab / .qchip / .np-close` 补 hover / active / focus-visible / disabled；全链路快速连点无残留（连点三颗行星后仅 1 个 `.selected`，面板标题为最后一颗）。

**第三轮 · 性能、动画冲突、响应式、原有功能（2026-12-26 实测）**

| 指标（2560×1600@1.5，预热 8s 后 4.5s 窗口） | 结果 |
|---|---|
| p50 / p90 / p99 帧间隔 | **12.4–12.5 / 16.6 / 20.7–25.0 ms** |
| slowPct（>20ms 帧占比） | **1.0–2.7%**（第 9b 轮 6–8%，改前 46%） |
| GL 画质档位 | **quality 1.0 / 56 步 / 30fps，全程不降级** |

- 多视口：1401×870、1280×720@1.5、934×580、800×600、420×860@2 均无横向溢出（`scrollWidth == innerWidth`）、无 JS 错误、23 个节点齐全、画质满档。
- `prefers-reduced-motion: reduce`：`motion=false`、CSS 动画时长 `1e-06s`、JS 镜头与鼠标平滑直接到位，无报错。
- 动画冲突：进出动画统一走 `showPanel/hidePanel` 与 `_tHide` 取消，`.out` 与 `panelIn` 互斥；`#orbits` 节点淡入淡出由 CSS 过渡，与 JS 每帧写 `opacity` 属性不打架。
- 功能回归：`node --check` 三文件 OK；`python -m unittest discover -s tests -q` **116 tests OK**；节点详情、5 步自动演示、自动裁决写回、五视图、说明卡、数据声明、重置均正常，`window.__errs=[]`。

**第 10 轮补修 · 吸积盘左右接缝（2026-12-26）**
- 现象：主盘与下方弯折透镜像在左右两侧留下明显断口，下半圈顶部还有一道水平硬线。
- 定位：用诊断着色分别输出「捕获标记 / 盘面穿越次数 / 最近距离 rmin」，确认断口不是几何漏洞，而是薄盘内缘焦散被二次穿越按主盘同等亮度叠加、外缘又在 `DISK_OUT=5.8` 硬截断露出的零命中空隙。
- 修法：① 同一光线的二次/三次穿越按光学深度衰减（`0.24 * smoothstep(1.50, 2.85, rmin)` / `0.09`）；② 内缘径向渐隐从 `0.26` 放宽到 `0.72`，去掉尖锐 `rim` 亮刺；③ 外缘渐隐延伸到 `DISK_OUT+2.6`，并用不含 3 组 fbm 的轻量尘埃分支（`r > DISK_OUT` 早退）柔和填满空隙；④ 冰蓝外缘 `ringCool` 从 `0.085` 降到 `0.040`，加宽柔暖桥接光晕 `ringBridge`。
- 实测：A/B 对照证明轻量分支把外缘延伸带来的 p90 开销从 +4.2ms 压回基线（33.3 vs 33.4ms，2560×1600@1.5 高负载下）；语法、116 项单测、5 视口、全链路功能回归均通过。

### 第 12 轮 · 黑屏闪烁根治、画质提升与节奏提速（2026-12-26 实测）

**黑屏闪烁（三处根因，逐个消除）**
1. 自适应降画质每次改 `canvas.width/height` 都会清空 WebGL 绘图缓冲，而 GL 限帧让下一帧不能立刻补画，实测出现 75ms 空档 → 分辨率系数锁定 `quality=1.0`，自适应只调步数与帧率，绝不再改缓冲尺寸；`resize()` 置 `forceDraw=true` 下一帧无条件补画，窗口 resize 做 100ms 防抖，切回标签页也补画。
2. 偶发 WebGL 上下文丢失后无恢复逻辑 → 监听 `webglcontextlost`（`preventDefault` + 暂停绘制）与 `webglcontextrestored`（重建 program/buffer 并立即补画）；用 `WEBGL_lose_context` 实测丢失→恢复正常（draws 58→77→95→114）。
3. 打开全屏抽屉时 GL 与星尘仍在后台满速绘制、抽屉又做整屏 alpha 混合，实测点击后合成器卡 384ms → 抽屉打开时暂停 GL/dust 并清零统计，关闭瞬间补画；`drawerIn` 去掉全屏 opacity 混合（保留位移与 `.drawer-body` 淡入，关闭仍柔和淡出）。实测开抽屉同步耗时 0.4–0.5ms、连开连关 3 次无残留。

**画质提升（更锐利且帧率更稳）**
- 渲染缓冲宽度上限 `1280 → 1440`，光线步数 `56/48 → 64/56`，GL 限帧 `30/20 → 36/24fps`，吸积盘自转 `0.50 → 0.72`，星尘 `30fps` 保持（慢速星空肉眼无差，把合成线程留给黑洞与点击反馈）。
- `fbm` 由 4 层精简为 3 层并补偿振幅（第 4 层权重仅 6.7%，肉眼不可辨），省 25% 噪声开销。A/B 实测：2560×1600@1.5 下 3 层 `p90 16.7–20.7ms / slowPct 6–10.6% / 64 步满档不降级`，4 层 `p90 20.8–20.9ms / slowPct 17.6–18.6% / 被迫降到 58 步`。

**节奏提速（点击、转场、镜头更利落）**
- 入场 1.4s→0.9s、自动演示步骤间隔 1.5s→0.85s、`.sheet.turn` .5s→.32s、冲击波 .95s→.6s、落槌 1.15s→.72s、抽屉 .32s→.22s、详情面板 .3s→.22s（关闭 .18s→.14s）、面板条目错峰 .03–.28s→.02–.17s；轨道公转 `W_ORBIT` 0.0042→0.0062；黑洞镜头与视差插值改为帧率无关并加快收敛。
- 实测（2560×1600@1.5，预热后）：`p50 12.5ms / p90 16.7–20.7ms / slowPct 5.6–11.1%`，画质 `quality 1.0 / 64 步 / 36fps` 全程满档；5 视口无溢出、reduced-motion 生效、116 项单测与全链路功能回归通过，`window.__errs=[]`。

### 第 13 轮 · 镜头穿轨道聚焦、悬停轨道高亮与记忆写入叙事（2026-12-26 实测）

按 ChatGPT 第二条针对性诊断里最核心的三处差距补齐，画质与性能档位保持不变：

1. **点击 Agent 镜头推进聚焦**：`blackhole.js` 新增 `setFocus(ux, uy, on)` 与 `camZoom`（1→1.14，帧率无关指数缓动、`forceDraw` 只在进出聚焦时补画一帧，不破 36fps 上限）；`app.js::setSelection` 把被选行星相对黑洞中心的归一化偏移交给渲染器，`frame()` 每帧追踪行星当前位置，镜头穿过轨道平滑靠近、停在左侧焦点区，右侧留给详情面板；关闭/Escape/重置按同一条曲线回总览。选中的行星同时平滑放大（`n.sel`）、光晕提亮。
2. **悬停轨道高亮 + 身份简介**：`orbit.hoverArcs` 为三颗 Agent 各建一段顺着星体走的轨道流光弧（只亮脚下一段，不整圈发亮）；`#agent-tip` 显示真实 state 里的角色与「核心 / 私有 / 交接」计数，不编数字；浮层优先放星体上方、放不下翻到下方以免遮挡星体，窄屏不显示，面板/抽屉打开时自动退场。
3. **记忆写入视觉叙事**：每一步的发起 Agent 都从真实 state 取（`narrativeActor`，不写死角色）——Agent 星体脉冲 → 粒子沿轨道螺旋汇向黑洞（`dust.streams`，带短尾迹、上限 140 颗）→ 约 820ms 抵达时吸积盘给一次光波/冲击波反馈；计数由 `rollTo` 平滑更新、右下角记忆面板由 `renderSheet` 推入新记录。点击反馈仍即时，光波是抵达后的因果收尾。

实测（干净浏览器实例，2560×1600@1.5）：`p50 12.5–12.6ms / p90 16.8–20.8ms / slowPct 8.4–11.6%`，画质 `quality 1.0 / 64 步 / 36fps / 1440w` 满档；1400×900 基线 `p50 8.4ms / p90 12.6ms / slowPct 2.3%`。5 步演示三步叙事粒子均触发（34/29/34/44 颗），快速连点三颗行星后仅 1 个选中、Escape 后镜头与面板正常回位，5 视口无溢出，`node --check` 与 116 项单测通过，`window.__errs=[]`。

### 第 14 轮 · 视觉重构与外围星域重做（2026-12-26 实测）

用户指出「最外围的小星辰怎么又变那么丑」，并按 Premium AI Space Interface / Cinematic Black Hole Experience 规格要求从视觉层级、空间构图、组件关系、动画逻辑与交互体验做实质升级（功能与数据结构不变）。

1. **外围星域重做（核心痛点）**：`makeStarSprite()` 去掉廉价十字星芒，改为「暖白圆核 + 极淡短衍射痕」；背景星色表去掉荧光青绿与高饱和紫，统一暖白/冰蓝/香槟金，最亮层带微光比例 38%→18%；星尘与轨道尘埃数量 360/200→230/150、亮度下调；SVG 事实/私有/冲突节点从「尖锐四芒星 + 45° 副芒 + 高饱和光晕」改为柔和星点 + 极细横向微光（`glintPath`），并补透明命中圆保证仍易点击。三颗 Agent 与行星贴图统一到冰蓝/深海蓝/香槟琥珀同调色系，保留身份辨识但不跳色。
2. **黑洞纵深与能量细节**：`DISK_SPIN` 0.72→0.56 更沉稳，细纹层以快于主盘螺旋臂的角速度推进（复用同一条 `sin`，零额外三角函数开销）形成内外不同速的两层结构；内缘叠冰蓝电离辉光、主调收敛到香槟金；`nebula()` 大幅压低紫分量改深空蓝黑 + 香槟金尘埃；鼠标透镜系数 0.0011→0.00075，光波与闪光幅度收柔；分辨率/步数/帧率档位保持不变。
3. **布局与设计系统**：统一设计令牌（香槟金/暖白/冰蓝/低饱和紫、三层时长 160/280/480ms、统一缓动）；左上品牌精简、标题字重与副标题层级拉开、状态标签去胶囊边框；顶部工具栏与步骤轨降噪、按钮尺寸统一；轨道虚线更细更淡（0.26–0.32 透明度、长间隔）；右下信息卡升级为「MEMORY TERMINAL · LIVE STATE」高级悬浮终端（分层眉标/分隔线/边缘高光/分组行距）；左下命题降对比不与标题竞争；Agent 详情面板「关闭」改「返回总览」。
4. **动画与交互**：悬停轨道流光弧缩短至 ±0.30rad、亮度上限 0.56；修复冲突步 `narrativeActor(2)` 读错字段（`conflict_case.claims` → `conflicts.budget.claims`），冲突/裁决时对应星体短暂琥珀反馈（`.conflict-flash` 950ms）与粒子汇聚真正联动；抽屉正文改为淡入 + 轻微位移；`initIntro` 清理事件监听。

实测：1400×900 基线 `p50 8.4ms / p90 20.8ms / GL slow 8.3%`；2560×1600@1.5 稳态 `p50 12.5–12.6ms / p90 20.6–21.0ms / GL slow 10.5–11.1%`，画质 `quality 1.0 / 1440w` 锁定；5 步演示粒子流与冲突反馈全触发（30/46/51/52 颗、`conflictFlash=1`），悬停、聚焦、Escape、快速连点、五视图抽屉、数据声明、5 视口无溢出、reduced-motion 生效，`node --check` 与 116 项单测通过，`window.__errs=[]`。

### 第 15 轮 · 2.0 全局 UI/UX 重构（2026-12-26 实测）

按「Premium Cosmic Intelligence / Cinematic Space Visualization」规格重排信息架构、统一设计系统、升级 Agent 交互叙事（功能、数据口径、渲染档位全部不变，仍是零依赖原生 JS/WebGL/SVG/Canvas）：

1. **信息架构**：`index.html` 重写为 顶栏（场景 / 系统两组，低频功能收进「更多」二级菜单，含系统：空实现测试、说明卡；数据：数据声明、重置演示）→ 左侧信息列 → 中央黑洞 → 右侧记忆控制台 → 底部时间线。旧「左上说明 + 右下剧本卡 + 底部步骤轨」全部退役。窄屏降级：左上简介压两行、三 Agent 列表隐藏、控制台变悬浮按钮 + 底部抽屉、详情卡变底部抽屉。
2. **设计系统**：`blackhole.css` 重建令牌（深空黑/蓝黑底、香槟金仅给核心与主操作、冰川蓝系统信息、能量青 Agent 活动、低饱和紫辅助、暖白正文；统一圆角 / 内距 / 阴影层级 / 三段时长 160–280–480ms）；抽出 `Button / Navigation / Status / Pill / Empty / Toast / Modal / Agent Label / Agent Card / Memory Panel / Timeline / Tooltip / Loading` 组件及其 hover / active / focus-visible / disabled / busy（`[data-busy]` 旋转圈）状态。
3. **黑洞、行星与轨道**：三颗行星统一材质光照，身份色改为 调研=冰蓝 · 产品=蓝绿 · 写作=暖金（`textures.js` 海洋行星大陆/浅海/夜面城市灯全部换到蓝绿同调）；轨道整体外扩（`ORBIT_SCALE 1.38→1.28`，三环 = 1.66 / 1.95 / 2.24 倍），镜头构图中心按宽屏 0.50、窄屏 0.50 对齐；吸积盘着色器与分辨率/步数/帧率锁定不动。
4. **Agent 交互与叙事**：悬停行星（或悬停左侧 Agent 行）→ 行星放大光晕 + 轨道流光弧 + 身份浮层（真实计数）；点击 → 镜头推近 1.14 倍 + 其他星体降权 + 右侧「Agent 节点」卡（写入核心 / 私有草稿 / 发出交接三格 + 最近写入 + 私有草稿 + 检索权限 + 「在全部视图里查看」）；`返回总览` / Esc 回位。记忆写入保持方向性粒子流 + 吸积盘光波 + 计数滚动，并在控制台对应记忆行上以金色 `fresh` 高亮新落库事实；冲突 / 裁决时相关 Agent 的轨道流光 `arcT` 同步点亮。
5. **右侧记忆控制台**：当前步骤卡（步骤眉标 / 标题 / 说明 / 关键事实条 / 主操作 + 次操作，已裁决与演示完成有状态 pill）下方是六组手风琴（共享记忆容量条 + 最近 6 条带现场/冲突/已裁/预置标签；私有草稿按 Agent 统计；交接信息逐条可点开交接包原件；冲突记录两种说法 + 采信/被取代；裁决状态含采信方、理由、supersedes 与时间；结果变化含检索命中 2→1、失效结论、已遗忘与溯源入口）。换步时只自动展开当前组，控制台始终把新发生的信息放在首屏。
6. **响应式与回归**：修掉窄桌面（934×580）网点面板标题与事实行横向溢出（控制台网格改 `minmax(0,1fr)`、事实行中段省略）、左侧眉标换行、精确对齐详情面板与控制台右/上边界；窄屏悬浮按钮开合与箭头方向修正。实测（干净浏览器实例）：1400×900 基线 `p50 8.4ms / p90 20.8ms`，2560×1600@1.5 稳态 `p50 12.5–12.6ms / p90 20.9–25.0ms`，画质 `quality 1.0 / 64→56 步 / 36fps / 1440w` 锁定；7 个视口（1401×870、1280×720、934×580、800×600、420×860、1920×1080、2560×1600）无溢出无重叠，时间线前进/回看/越界提示、连点裁决只写一次、自动演示走完、重置回第 0 步、刷新后停在中段仍聚焦当前组、reduced-motion 生效；`node --check` 三文件与 116 项单测通过，`window.__errs=[]`。

### 第 16 轮 · 页面内切换数据源：离线演示 ↔ 真实 MemoraxClient（2026-12-26 实测）

以前切模式要改启动命令、重启服务；现在页面顶栏右侧多了一个**模式胶囊**（离线演示 = 冰蓝点 / 真实模式 = 香槟金呼吸点）：

1. **后端** `webapp/server.py`：`POST /api/mode {mode: live|offline}`，在 `_MODE_LOCK` 下换当前服务对象。切 `live` 前用 `key_status()` 检查 Key，没有可用 Key 直接 503 `no_key`（中文说明）；新建 `build_service(live=True)` 后在后台线程 `_warm_state()` 预热门缓存（首次 `/api/state` 约 4 秒，期间页面显示「正在连接 MemoraX 真实库…」）；切回 `offline` 复用原离线账本与快照（进度不丢）。**不写不删任何账本** —— 只读切换不会改 `conflict_ledger.json` / `conflict_ledger.web.live.json`。`/api/health` 增加 `can_live`；`/api/mode` 非法值返回 400 `bad_mode`。
2. **前端**：`index.html` 顶栏 `.tb-right` 包住导航 + `#btn-mode` 胶囊；新增 `#mode-panel` 弹层（复用 `.node-panel` + `.modal-veil`）列出两种模式及后果（离线 = 可重置；真实 = 真写入、不可重置）。`app.js` 新增 `openModeDialog / closeModeDialog / syncModeDialog / applyMode`；确认后 `POST /api/mode`，成功后 `sessionStorage` 记一个标记再 `location.reload()`，入场幕变成 hold 态显示「正在连接 MemoraX 真实库… / 正在切回离线演示…」，等首帧 `/api/state` 回来才关闭（30 秒兜底）；Esc / 点蒙层 / 取消可关，请求进行中不可关。真实模式下点重置的提示改成指路「点右上角真实模式切回离线演示」。`renderLeft()` 同步胶囊文案、颜色、`title`。
3. **响应式**：≤900px 胶囊缩到 34px 高；≤424px 收紧导航按钮与胶囊内距；≤392px 只保留品牌标记、隐藏 `MEMORAX` 字样，320–430px 逐档量过顶栏无重叠、无溢出。弹层在窄屏仍居中（已从底部抽屉规则排除）。

实测（干净 Chrome 实例 9342，服务 8765）：离线第 0 步（16 条）→ 弹层选真实模式 → 4.1 秒后页面显示「真实模式」、真实库第 2 步（18 条、3 份交接、冲突未决），两份账本 mtime 前后不变、只读状态无写入；真实模式下点重置只弹提示不改状态；切回离线 1.6 秒，回到第 0 步 16 条；离线先走到第 1 步（18 条）再切真实、切回离线，仍是第 1 步（进度保留）；`POST /api/mode {mode:bogus}` → 400；7 档宽度顶栏与弹层无溢出；`node --check`、`py_compile`、116 项单测通过，`window.__errs=[]`。未提交未推送。

### 第 17 轮 · 真实模式弹层里直接填 Key（2026-12-26 实测）

以前要连真实库，得先在仓库里放好 `.env` 或让我改命令；现在只要在页面里点「真实模式」就能现场填 Key：

1. **弹层**：选中「真实模式」时出现 `MEMORAX API KEY` 输入区（密码框 + 显示/隐藏、`记住到本机 .env` 勾选框、状态提示）。本机已有 Key 时提示「留空直接用，填新的会替换」、按钮为「连接真实库」；没有 Key 时按钮变「先填入 Key」（禁用）并自动把光标放进输入框，贴上 Key 后按钮变「验证 Key 并连接」、按回车即可提交。已是真实模式时填新 Key，按钮变「用新 Key 重新连接」。
2. **后端**：`POST /api/mode` 接受 `key` / `remember`。带 `key` 时先调 `_probe_live_key()` 做一次只读检索（用 `SHARED_USER`）验证，失败返回 401 `bad_key` + 人话原因（从 Memorax 的 JSON 里取 `error.message`，不回显 Key、不落盘）；通过后进进程内存 `bootstrap.set_runtime_key()`，若 `remember:true` 再调 `remember_key()` 只改本机 `.env` 的 `MEMORAX_API_KEY` 一行（其余行保留，`.env` 在 `.gitignore` 里）。`build_service(live=True, api_key=...)` 显式传 Key 构造 `MemoraxClient`，不依赖环境变量。`/api/health` 增加 `key_from / key_note` 供弹层显示状态。
3. **安全与细节**：Key 只在内存/本机 `.env`，页面只显示状态不回显；关闭弹层清空输入框；校验中转圈且不可关闭；报错立刻显示不参与错峰淡入；矮屏（≤660px 高）收紧弹层间距，934×580 与 375×640 均无需滚动即可点到按钮；手机 420/375 宽弹层居中不溢出。
4. **测试**：新增 `test_runtime_key_and_remember_key`（清洗、内存 Key、说明不回显、写 `.env` 保留其它行且只留一行 Key）；全量 117 项单测通过。

实测（干净 Chrome 实例 9343，服务 8765）：离线弹层 → 选真实模式出现 Key 区；填假 Key 0.5 秒内报「Key 校验没通过：API key 无效或无权限。」且模式仍为 offline、`.env` 未变；真实 Key 经接口验证 200 → live（真实库第 2 步 18 条）→ 切回 offline 恢复第 0 步 16 条、`key_from=input` 仍可免填重连；显示/隐藏切换、Esc 关闭清空输入、无 Key 模拟态按钮禁用与提示、420/375 宽度与 934×580 短屏弹层不溢出；`node --check`、`py_compile`、117 项单测通过，`window.__errs=[]`。未提交未推送。

### 第 18 轮 · 离线记忆落盘 + 真实库「已裁决但快照停在第 2 步」自愈（2026-12-26 实测）

**问题一：离线服务重启（或页面切回离线）后，交接包 / 私有草稿 / 检索变成 0。** 根因是 `FakeMemorax` 纯内存：账本 `conflict_ledger.web.json` 里记着「预置历史灌过 22 条」，但新起的假服务内存是空的，`build_service` 见账本已 seeded 就跳过重灌，页面只剩 16 条事实、交接包 0、私有 0。
- 修：`webapp/bootstrap.py` 新增 `OfflineFakeMemorax(FakeMemorax)` 子类（不改 1 号 `src/`）：`add_and_wait` 之后把 `{n, mems}` 原子写到 `conflict_ledger.web.fake-memorax.json`（`.gitignore` 的 `conflict_ledger.web*.json` 已覆盖），启动时读回；不传 path 时和原来完全一样。
- 旧账本（有 seeded 但落盘文件不存在 / 不足 22 条）→ 自动按重置处理：清空账本与现场快照重灌一次；`PresenterService.reset()` 与 `build_service(reset_all=True)` 一并清空该落盘文件；切模式（offline ↔ live）不再丢离线记忆。

**问题二：真实库上次演示走到一半（第 2 步、18 条），但那条预算冲突在更早的会话里已经被裁决过（账本 `resolved.winner=8000`，现场快照还停在第 2 步）。** 点「自动裁决 / 去裁决」报 `already_resolved`「账本里这条冲突已经裁决过了」，演示线卡死。
- 修：`PresenterService.resolve()` 遇到账本已 resolved 且 `step == 2` 时不再报错，改走 `_adopt_ledger_resolution()`：从账本裁决记录补出 `resolution`（winner / 裁决人 / 理由 / supersedes / 时间 + `recovered: True`）写回现场快照并推进到第 3 步；**不写 MemoraX、不改账本**。`preview_before` 留 `None`（裁决前检索快照不可复现，不伪造）；前端 `verification.before` 为空时显示「裁决后只剩 N 条 / 账本里已有裁决记录」，toast 写明「账本里已有裁决，已按账本结果补到第 3 步」。`step >= 3` 时重复提交仍按原来的 `already_resolved` 拒绝。

测试：新增 `test_resolve_recovers_when_ledger_already_resolved`、`test_offline_restart_keeps_memories_in_fake_memorax`，全量 119 项单测通过。实测：重启服务两次仍保持第 1 步 / 18 条 / 3 份交接（含现场交接包原文）/ 私有 4 条 / 检索有命中；reset 后回到第 0 步 16 条 / 2 份交接 / 私有 4 条；页面首屏 `hand=2 / priv=4 / 私有 2·1·1`，`window.__errs=[]`。未提交未推送。

### 第 19 轮 · 真实模式按 Key 分场：换 Key / 新开一场就从第 0 步重来（2026-12-26 实测）

**问题**：真实模式里换个 Key，打开页面就已经是「第 4 步 · 演示完成」——因为真实模式读的是 `.env` 里那把 Key 早先跑完的旧账本（预算已裁决、budget=8000）；而且 MemoraX 没有删除接口，1 号按 `user_id` 语义去重（与 `app_id` 无关），同一账号下换 Key 也还是同一批记忆。旧命名空间 `t7-mem-v8-*` 已被预置历史占满，重灌会被合并丢弃。

**做法：按 Key 分场**（`webapp/bootstrap.py`）
- Key 指纹 `sha256("memorax-live-key:" + key)[:10]`（不可逆、不含 Key），只用来拼目录名与命名空间；每场独立 `user_id` 命名空间 `t7-mem-<指纹>-r<场次>-core` / `-private-` + 独立 `app_id` `t7-agent-memory-<指纹>-r<场次>`，本地账本 / 现场快照 / 日志 / `meta.json` 放 `runs/live/<指纹>/r<N>/`（`runs/` 已 gitignore）。
- 1 号的 `SHARED_USER` / `PRIVATE_PREFIX` 是 `src/memory_store.py` 模块级常量（不改 `src/`）→ `bootstrap._RunStore` 代理 + 进程级 `_NS_LOCK` 在每次调 store 前把两个常量切到当前场（整段 `day_one` 用 `ns_guard` 保持同一命名空间）。
- 新场建好后后台线程灌 22 条预置（16 事实 + 2 交接 + 4 私有），每写完一条把进度写进 `meta.json`（线程安全原子写）；与 HTTP 线程共用该场 `MemoryStore` 与该场锁。灌完标 `done`（带 `unverified` 数），失败标 `failed` 并记原因；`state.seeding` 把进度带给前端。
- 灌种期间写操作被守卫拒绝（409 `seeding_in_progress`，带人话说明；失败 502 `seeding_failed`），只看不写不受影响；写完 `_seed_done` 翻转 → 作废 `state/core/private/handoff` 缓存。`--live` 且显式传账本路径的旧式单账本仍 409 `reset_forbidden`。
- `POST /api/mode`（live）与 `POST /api/demo/reset`（live）都支持分场：同一 Key 再进 → 回到它那一场（进度不丢）；换 Key → 指纹变 → 新场从第 0 步开始；`/api/demo/reset` → 当前 Key 新开一场（`r<N+1>`），旧场隔离不删。`/api/mode` 响应新增 `run / app_id / seeding / fresh_run`。

**前端**（`index.html` / `app.js` / `blackhole.css`）
- 页面顶部新增灌种进度横幅 `#seed-banner`（「第 N 场 · w / t 条 · 还剩约 X 分钟」+ 进度条）；灌种期间每 2.5 秒自动 `refresh()`，`done` 时横幅消失并按 `state.summary` 实际条数提示（如「预置历史已就绪：16 条事实 / 2 份交接 / 4 条私有草稿，可以开始演示了」），`failed` 时显示原因并指路新开一场。
- 模式弹层：真实模式下多一行本场说明 + 「这个 Key 新开一场（从第 0 步重新开始）」按钮（`restartLiveRun()`，成功后 `sessionStorage='live-restart'` 重载，入场幕文案「正在新开一场并灌入预置历史…」）；矮屏（≤660px）隐藏说明性文字，弹层 426px 无滚动。
- 「更多 → 重置演示」在真实模式改称「新开一场（重新开始）」，点击走 `/api/demo/reset` 而不是拒绝。

**测试**：`tests/test_presenter.py` 新增 `LiveRunPerKeyTest`（5 项：指纹稳定且不含 Key、新 Key 得独立命名空间且灌满预置、灌完能走完全部步骤、换 Key 从第 0 步重开且新开一场换命名空间、灌种期间拒绝写操作）与 `LiveRunHttpTest.test_change_key_and_new_run_flow`；全量 **125 项**单测通过。

**真实环境实测**：真 Key 首场（指纹 `7e3dc96e`，`t7-mem-7e3dc96e-r1-core` / `t7-agent-memory-7e3dc96e-r1`）灌满 22/22 用 **237 秒**、`unverified 0`，停在第 0 步（16 事实 / 2 交接 / 私有 3+1+1；多出的 1 条 researcher 私有草稿是预置脚本正常改写）；页面实测：离线弹层 → 选真实 4.6 秒进真实模式第 0 步 16 条；真实模式弹层出现「新开一场」按钮；把 `meta.json` 临时改成 `written=7` 后横幅显示「第 1 场 · 7 / 22 条 · 约还需 3 分钟… 32%」、点自动演示被守卫拒绝并 toast「正在为这个 Key 灌入预置历史（7/22），写完才能开始演示」；还原 `meta.json` 后 5 秒内自动轮询横幅消失并 toast 就绪；420×860 与 1000×580 弹层无滚动；`window.__errs=[]`。未提交未推送。

### 第 20 轮 · 真实模式「下一步」提速 + 写入进度可见、等待中不再点不动（2026-12-26 实测）

**问题**：真实模式点下一步要等很久（第 1 步交接实测 25–29 秒、其余每步 6–10 秒），等待中页面只有按钮转圈：重复点没反应、其他操作被静默忽略，看起来像「卡住 / 点击互动卡卡的」。

**原因与实测**（真 Key 逐条计时）：
- 每次写入要等 MemoraX 服务端把任务处理到 `success`：add 0.5s + 任务处理 2.5–3.5s（交接包那条单次就要 14.9s）+ 核对检索 0.7s；而第 1 步「交接」要**串行写 3 条**（交接包 + 2 条现场事实），所以最慢。
- 旧代码每条写入还固定先睡 2.5 秒再做落库核对，任务状态每 1.5 秒才问一次 → 每条白等约 2.5–3 秒。

**改法**
- `webapp/bootstrap.py`：`_with_fast_wait()` 把写入任务状态轮询从 1.5s 调密到 0.35s（协议/60s 超时/重试逻辑仍是 1 号原件）；`DemoMemoryStore` 继承 1 号 `MemoryStore`，只把落库核对节奏调紧（成功后 0.5s 探第一次、再 0.9s 探第二次，都没探到才按 1 号原逻辑重试整次写入，4 次用尽照样记 `unverified_writes`，不伪装成功）。不改 `src/` 任何文件；测试里替换成假客户端（无 `wait`）时自动跳过。
- `webapp/service.py` + `server.py`：新增 `GET /api/progress`，step / resolve / outcome 在真正写库的位置更新进度（交接 1/3→2/3→3/3、裁决 0/3→3/3），只读内存、不拿服务锁；`write_run_meta` 在 Windows 上遇到页面并发读 meta 导致 `os.replace` 报 WinError 5 时短重试 + 兜底原地写，灌种线程不再因此中断。
- 前端（`index.html` / `app.js` / `blackhole.css`）：步骤卡里新增写入进度块 `#act-wait`（「正在写入 MemoraX 真实库：交接包（1 / 3）」+ 进度条 + 已等秒数），每 0.3s 拉进度；等待期间**仍可点行星、开全部视图、翻手风琴**（不再被锁）；重复点下一步 / 自动演示会 toast「正在写入真实库（已 N 秒），写完会自动到下一步，不用重复点」而不是没反应。

**实测**：探针命名空间一次完整交接（3 条写入）28.8s（其中交接包一条 add+wait 就 14.9s，是服务端耗时；2 条事实各 4.9/5.3s，均首探命中、unverified 0）；预置历史灌 22 条 237s→**197s**（unverified 0）。模拟真实模式（每条人为延迟 1.6s）页面实测：点击后立即出现进度块，0.7s 显示「交接包（0 / 3）」、2.1s「（1 / 3）33%」、3.3s「draft_budget（2 / 3）67%」、5.4s 完成并切到第 1 步 toast「交接包已写入核心」，等待中点其他按钮弹提示；`node --check` 与 **128 项**单测通过（新增进度上报、快速轮询/探测节奏与 unverified 记账 3 项），`window.__errs=[]`。服务 8765 已为这个 Key 新开第 2 场（`t7-mem-7e3dc96e-r2-core`）并灌完 22/22，停在第 0 步。未提交未推送。

### 第 21 轮 · 动画 / 点击后星体移动不再卡 + 自动演示放慢（2026-12-26 实测）

**问题**：用户反馈「动画和点击之后的星体移动卡卡的；自动演示太快了」。并明确要求**不要降低画质**。

**实测定位**（测试环境同下：2560×1600 屏 / dpr 1.5 / Intel UHD + ANGLE D3D11 / 1707×1067 CSS 视口，缓冲 1440×900）：

- 空转时慢帧（帧间隔 >20ms）占 **26–33%**，黑洞自适应被压到 56 步 / 24fps。
- 逐项关闭做归因：隐藏黑洞画布、隐藏星尘画布、去掉全部 CSS 动画分别测 —— **去掉 CSS 动画后慢帧率从 32% 直接掉到 0%，黑洞回到 64 步 / 36fps**；再细分：`.orbits .ring` 的 `ringflow` 与 `.link / .conflict-line` 的 `dash` 是把整张全屏 SVG 每帧重绘的元凶（`.selected` 的 `selRing / selRing2`、冲突 `blink` 同理）。点击行星后掉帧 33% 里还有一部分来自详情卡 `panelIn/panelOut` 的 `filter: blur()`（每帧重光栅化整张卡片）。
- 行星位置更新另有一个隐性抖动：SVG 摆放走 rAF 节流 30fps（实测 33–50ms 不等），黑洞画面走 36fps，点击聚焦推近时两者各走各的，星体看起来一顿一顿。

**改法（画质不降：分辨率锁满档，缓冲始终 1440×900 / quality 1.0）**
- `blackhole.css`：去掉持续运行的 SVG 动画（轨道 `ringflow`、连线 `dash`、选中环 `selRing/selRing2`、冲突 `blink`）。轨道/连线保留静态虚线，选中行星改成静态柔光高亮环（放大/靠拢仍由 JS `n.sel` 驱动），悬停流光弧仍是 JS 驱动。`panelIn/panelOut/dlgIn/dlgOut` 去掉 `filter: blur()`，只保留透明度 + 位移（合成器友好）。
- `blackhole.js`：着色器加**早退**：在 `r > 9.15` 且沿径向朝外飞的光线直接 `break`（引力只会推散、不可能再折回），远场步长上限 `0.40 → 0.95`（近洞区 `0.078·r` 精度不变）——原先背景光线在远场被 0.40 步长夹住，56 步都走不出 r>30，等于白算；现在十几步就退出，且仍按原方向采样星云/星点。自适应帧率下限 24→30fps；**不做动态降分辨率**（用户要求不降画质，`quality` 锁 1.0，自适应只调 64↔56 步与 36↔30fps）。
- `blackhole.js` + `app.js`：新增 `setFrameHook`——黑洞**每画完一帧**回调 `placeScene()`：读本帧 `layout()`（同一份 shiftX/shiftY）→ 摆 SVG 行星 → 同步聚焦目标。实测点击聚焦 2.2s 内行星 `transform` 写入次数与 GL `draws` 完全一致（55 / 55），不再出现 30fps 追 36fps。无 WebGL 回退路径仍走 rAF 节流。
- `app.js`：自动演示重写节奏 —— 每步完成后按到达步号停留 `AUTO_DWELL = {1: 4200, 2: 5400, 3: 5400, 4: 4000}ms`（旧版固定 850ms）；按钮文案显示「自动演示 1/4」，运行中再点一次可暂停（等下一步时立刻停，等接口返回时这步做完再停并 toast），结束后恢复「自动演示」并 toast；自动演示进行中手动写操作（下一步 / 裁决）被拦截并提示；重置 / 切换模式会先停掉自动演示。

**实测结果**
- 空转：慢帧率 **0–3%（最好）/ 4–11%（最差一轮）**，黑洞稳态 `steps 64 / fps 36 / quality 1.0 / w 1440`，不再掉到 24fps。
- 点击行星（pm / researcher / writer 各两次，等页面 7–10s 后测）：帧间隔 `p50 8.3ms / p90 16.7–20.8ms`，慢帧 16–28 / 212–250（≈7–12%）；改前同条件 `p90 25ms / 慢帧 33%`、黑洞 `56 步 / 24fps`。聚焦动画期间行星位置与 GL 绘制同拍（55 / 55）。
- 自动演示（离线实例 8766）：点击后 0.10s 到第 1 步、4.37s 第 2 步、9.84s 第 3 步、15.31s 第 4 步、19.32s 收尾 toast；按钮文案 `自动演示 1/4 → 4/4 → 自动演示`；运行中点下一步被拦截 toast「自动演示进行中；再点一次顶部「自动演示」可暂停」；中途再点按钮立即停（toast「已暂停自动演示」）且 5.5s 后仍停在第 1 步，恢复后再点从 1/3 继续。
- 回归：`node --check` 两文件通过；`python -m unittest discover -s tests -q` **128 tests OK**；`window.__errs=[]`；前后截图对比黑洞视觉一致（仅轨道虚线不再流动、选中环不再呼吸、弹层不再模糊渐入 —— 这些是拿掉持续重绘换来的平滑，分辨率与锐度未降）。

### 第 22 轮 · 后端架构全面审计与高风险修复（2026-12-26）

**范围**：`src/`（协议层/编排层）× `webapp/`（呈现层后端/前端）× 测试/脚本；完整报告见 `docs/07-后端架构审计报告.md`（A–J 分类、每个问题含路径/行号/原因/后果/修复建议）。

**真实复现并修掉的问题**
- **切回离线读错账本**（`server.py`）：以前 `POST /api/mode offline` 无条件按默认路径重新 `build_service(live=False)`，丢掉启动参数和原服务进度（测试里 16 条事实变成 18 条 = 读到了根目录 `conflict_ledger.web.json`）。现在 `PresenterServer` 记住 `offline_service`，切回离线复用原服务（只有初始是 live 才新建并缓存）。
- **CSRF / DNS rebinding**（`server.py`）：本机接口以前无来源校验。新增 `_request_guard`：回环绑定时 Host 必须是 `127.0.0.1/localhost/::1`；带 `Origin` 的 POST 必须同源；带请求体的 POST 必须 `application/json`（挡浏览器跨站 no-cors `text/plain` 简单请求）；`Content-Length` 解析失败给 400。
- **`day_one` 锁顺序死锁**（`service.py`）：原来先拿 `_NS_LOCK` 再等服务锁，与 `step_*`（先服务锁再拿 `_NS_LOCK`）构成 AB-BA 死锁；改为统一先服务锁后命名空间锁。`reset` 也补上服务锁串行化。
- **真实落库校验把旧说法当新写入**（`bootstrap.py`，未改 `src/`）：1 号 `_landed` 同 `fact_key` 即判成功；写 `budget=8000` 被静默丢弃时命中旧 `budget=3000` 会被误判为成功。`DemoMemoryStore._landed` 覆盖为：`write_id` 相同才算、带别的 `write_id` 跳过、同 `fact_key` 须 claim 一致、无 metadata 老记录才退正文片段。1 号的 `src/memory_store.py:_landed` 仍需同步修根因。
- **私有草稿计数翻倍**（`service.py`，未改 `src/`）：真实 MemoraX 把一次私有写入拆成 2 条命中（同 `write_id`），`search_private` 没去重，r2 实测 4 条显示成 6 条（researcher 2→4）。`_private_hits` 现按 `write_id` 去重后再计数；1 号的 `src/memory_store.py:search_private` 仍需同步修根因。
- **快照损坏静默归零 & 日志非原子**（`service.py`）：`_load_state` 损坏时先改名 `.corrupt-<时间>` 备份并打印告警；`_log_event` 改临时文件 + fsync + `os.replace`。
- **Key 清洗/落盘**（`bootstrap.py`）：`clean_key` 拒绝含空白/控制字符/换行的输入（防写 `.env` 被注入额外配置行）；`remember_key` 改原子写。
- **前端硬编码兜底**（`app.js`）：灌种完成 toast 的 `16/2/4` 兜底数字删除，只读 `/api/state` summary。

**测试与实测**：基线 `128` 项里 `LiveRunHttpTest.test_change_key_and_new_run_flow` 失败（H1）；修后 `python -m unittest discover -s tests -q` **131 tests OK**（新增：旧说法不误判落库、私有 `write_id` 去重、Host/Origin/Content-Type 防护），`node --check app.js` 通过。8765 真实模式重启加载新代码：仍是 r2 第 0 步，`facts_count=16 / preset_handoffs=2 / preset_private=4（修前 6）/ seeded_count=22 / seeding.done=true`，researcher/pm/writer 私有数 2/1/1；恶意 Origin POST 与恶意 Host GET 实测均 403。未改 `src/`；未提交未推送（origin 仍 7fc36f7）。

**仍待确认的开放项（未修）**：H6 远端/本地无事务（需 outbox + 启动对账）；M2 跨进程无锁；M3 交接无状态机/幂等键；M4 冲突检测依赖语义检索；M6 `_NS_LOCK` 覆盖网络 I/O；以及中低风险项详见报告第四节。（H3 已在第 23 轮修复，见下）

## 第 23 轮：H3 权限隔离（用户确认「修」）

**范围**：`webapp/acl.py`、`webapp/server.py`、`webapp/bootstrap.py`、`webapp/service.py`、`webapp/static/app.js`、`webapp/static/card.html`、`scripts/open_demo.py`、测试与文档；未改 `src/`。

- **读权限网关（`webapp/acl.py::AclStore`）**：包在离线 / 显式 live / 分场 live 的 store 与 `day_one` 沙盘外，其余属性透传。`recall` / `search_core` / `search_private` / `read_handoff` 返回前逐条强制 `can_read`；交接记录即使被改写正文、丢了 `domain`，只要 metadata 有 `from_agent` / `to_agent` / `packet_json` 或正文首行 `【交接】`，就只给 `to_agent` 读，且不进 `search_core`。
- **写白名单**：`write_core` / `write_private` / `write_handoff` 的 `agent_id` 必须是 `researcher / pm / writer`，空值或未知值 `ValueError`；交接不能发给自己。
- **页面令牌鉴权**：`PresenterServer` 每次启动随机生成 `api_token`（或读环境变量 `MEMORAX_API_TOKEN`）；`/api/*` 除 `/api/health` 外都校验 `X-MemoraX-Token`（`hmac.compare_digest`），缺失/错误 401 `unauthorized`；HTML（`index.html` / `card.html`）响应注入 `<meta name="memorax-token">`，不写日志、不进响应体。已通过 `open_demo` 经环境变量传给子进程，起完离线服务后的状态读取 / 重置都带同一令牌（令牌不进命令行）。
- **默认正文裁剪**：`redact_private_payload` 在 `_send` 里对未声明 `X-MemoraX-Scope: console` 的 JSON 响应生效：私有草稿项去 `text` 留 `chars / redacted`，交接包去 `text` 且 `packet: null`，时间轴私有条目文案固定为「私有草稿」，`summary` 计数不变。页面 JS（`app.js` 全部请求 + `card.html`）读取 meta 令牌并声明控制台视角，演示体验不变。
- **裁决人白名单**：`resolve` 的 `resolver` 只接受契约 `resolver_options`（`pm` / `human`），其它 400 `bad_resolver`。

**测试与实测**：新增 `tests/test_acl.py`（10 项：装配包网关、读写白名单、交接不能发自己、私有/交接只能本人/接手方读、过宽后端仍被拦、丢 `domain` 交接按 `to_agent` 判权、裁剪不改原对象）；`test_presenter.py` +3（令牌必需与注入、默认裁剪与控制台视角、裁决人白名单）；`test_open_demo.py` +2（令牌进子进程环境不进命令行、状态/重置请求带令牌）；全量 **155 项通过**。8765 重启实测：无令牌 `GET /api/state` → 401、`/api/health` → 200；`GET /` 含 meta；带令牌无 scope 无正文、脚本 4/4 私有与 2 份交接正文不出现；带 scope 正文完整；场次仍为 r2 第 0 步（16 事实 / 2 交接 / 4 私有 / seeded 22）；无头 Chrome 1400×900 页面加载 `window.__errs=[]`。未提交未推送。

**残余口径**：`src/memory_store.py::_domain` 在 metadata 与 `【交接】` 前缀全丢时仍识别不出交接记录（建议 1 号按 `AclStore._handoff_like` 同步）；`scripts/` 直连 `MemoryStore` 不受网关约束（可信脚本路径）；页面令牌是单机单用户令牌，不是多用户账号体系。

## 星辰画面美化（第 26 轮，仅渲染层）

**范围**：`webapp/static/blackhole.js`（片元着色器）、`webapp/static/app.js`（2D 背景星点）；不改数据、接口、权限与协议；未改 `src/`。

- **星点调色板**：新增 `starTint()` 八段色温（冰蓝 → 蓝白 → 暖白 → 香槟金 → 琥珀 → 淡玫），替换旧版「冷蓝 + 暖白」两种。
- **星空 `starfield()`**：主体五层星点密度 `0.955→0.912` 起步，亮度按 `pow(hash,1.6)` 分布（少数亮星 + 大量暗星），亮星叠一层柔光晕；新增 2 层远景微尘（网格 250/390）；新增极少量带十字衍射微光的主星（阈值 0.9925）；星点与微尘的密度/亮度受银河带 `bn` 调制（带内密、带外稀）。
- **星云 `nebula()`**：重做为「深靛底 + 斜跨银河带（窄带 + 宽晕）+ 噪声分区青蓝电离云 / 玫紫尘埃云 / 金核 + 尘埃暗带 `carve` + 高频颗粒 `det/det2`」；旧版是一层紫灰雾，现在明暗与冷暖分区明显，被引力透镜弯成多重弧。
- **远景星系 `galaxy()`**：左上天空一枚倾斜小星系（暖核 + 蓝旋臂），轴向按像素到天空方向的数值反解落在低剪切区 `(-0.271, 0.130, -0.954)`，被透镜拉成一道细长弧光。
- **暗部抖动**：主函数末加 `(hash21(frag+3.7)-0.5)*0.007` 打散 8bit 色阶断带（暗色星云渐变常见）。
- **2D 背景星**（`app.js::initDust`）：706→884 颗（520 / 300 / 64），色温 5 色→8 色，中层不透明度 0.14–0.38→0.15–0.40，亮星 `spark` 0.18→0.22；绕洞星尘 230 / 轨道尘埃 150 不变。
- **性能**：`quality=1.0 / MAX_GL_WIDTH=1440 / STEPS 64↔56 / GL_FPS 36↔30` 全部未动；背景每像素噪声 18→21 次。无头 Chrome 1400×900 实测稳态 `steps=64 / fps=36 / p50 7.3ms / p90 12.6ms / slowPct 0–19%`（降档阈值 32%），`window.__errs=[]`；带 `getComputedStyle` 无变化、无横向溢出。

## 星辰画面美化（第 26 轮，仅渲染层）

**范围**：`webapp/static/blackhole.js`（片元着色器）、`webapp/static/app.js`（2D 背景星点）；不改数据、接口、权限与协议；未改 `src/`。

- **星点调色板**：新增 `starTint()` 八段色温（冰蓝 → 蓝白 → 暖白 → 香槟金 → 琥珀 → 淡玫），替换旧版「冷蓝 + 暖白」两种。
- **星空 `starfield()`**：主体五层星点密度 `0.955→0.912` 起步，亮度按 `pow(hash,1.6)` 分布（少数亮星 + 大量暗星），亮星叠一层柔光晕；新增 2 层远景微尘（网格 250/390）；新增极少量带十字衍射微光的主星（阈值 0.9925）；星点与微尘的密度/亮度受银河带 `bn` 调制（带内密、带外稀）。
- **星云 `nebula()`**：重做为「深靛底 + 斜跨银河带（窄带 + 宽晕）+ 噪声分区青蓝电离云 / 玫紫尘埃云 / 金核 + 尘埃暗带 `carve` + 高频颗粒 `det/det2`」；旧版是一层紫灰雾，现在明暗与冷暖分区明显，被引力透镜弯成多重弧。
- **远景星系 `galaxy()`**：左上天空一枚倾斜小星系（暖核 + 蓝旋臂），轴向按像素到天空方向的数值反解落在低剪切区 `(-0.271, 0.130, -0.954)`，被透镜拉成一道细长弧光。
- **暗部抖动**：主函数末加 `(hash21(frag+3.7)-0.5)*0.007` 打散 8bit 色阶断带（暗色星云渐变常见）。
- **2D 背景星**（`app.js::initDust`）：706→884 颗（520 / 300 / 64），色温 5 色→8 色，中层不透明度 0.14–0.38→0.15–0.40，亮星 `spark` 0.18→0.22；绕洞星尘 230 / 轨道尘埃 150 不变。
- **性能**：`quality=1.0 / MAX_GL_WIDTH=1440 / STEPS 64↔56 / GL_FPS 36↔30` 全部未动；背景每像素噪声 18→21 次。无头 Chrome 1400×900 实测稳态 `steps=64 / fps=36 / p50 7.3ms / p90 12.6ms / slowPct 0–19%`（降档阈值 32%），`window.__errs=[]`；带 `getComputedStyle` 无变化、无横向溢出。

## 星点与靠近手感（第 27 轮，仅渲染层）

- **星点重做**（`app.js::makeNodeEl` + `ensureDefs`）：
  - 事实 / 说法星点改为多层叠光：极淡暗底托 `backDisc`（在吸积盘亮带上也能读清）→ 本色大气晕 `hs-` → 星体 `sw-`（暖白核心 15% → 暖米 15% → 本色 33–58% → 透明）→ 水平长 + 垂直短的细衍射微光 `gl-` → 白热星核（r×0.30）。旧版只有白核 + 极淡极细的横线，近看是一颗白圆点。
  - 私有草稿星也换用 `sw-`/`gl-`，保留虚线小轨道与更暗的亮度。
  - 新增渐变（每个 Agent 一份）：`sw-{agent}` 星体、`gl-{agent}` 衍射微光；全局 `backDisc` 暗托；`hs-` 外晕略提（0.28→0.36）。
- **靠近不抖**（`app.js::tickFlow` / `placeOrbit`）：
  - `placeOrbit` 记录未叠加鼠标偏移的轨道位置 `n.bx/n.by`；`tickFlow` 的引力与悬停判定都改用 `bx/by`，不再用含自身偏移的 `sx/sy` 做反馈（旧版星点被吸向指针 → 距离变小/力变大 → 在 2px 截止圈附近反复弹跳）。
  - 指针距星点 36px 内引力平滑衰减到 0（星点贴近时稳住，方便悬停/点击）；位移上限 7→5px（说法 3.4、行星 2.2），跟随/悬停平滑略放缓（6.0 / 9.5）。
  - 实测（无头 Chrome，鼠标靠近 `fact-users` 后 1.4s 采样）：`ox/oy` 峰峰值 1.8/1.5px → 0.29/0.38px，悬停无闪烁；`window.__errs=[]`、`fps=36`、`steps=64`、`quality=1` 未变。
- 无头 Chrome 走查：悬停 → `hov=1`、点击打开详情面板、移开后 `hov=0 / ox=0`；全量单测 **155 OK**。

## 星点改为自然星光材质（第 27–28 轮，仅渲染层）

- **四芒小星星**（`app.js::starPath`）：由「白圆点 + 细横线」改为上下左右四芒星光；`starPath(rx, ry, k)` 支持横纵半径不同，`k` 控制腰部粗细（k≈0 细针状、k 大饱满）。
- **颜色向环境靠拢**（`app.js::mixHex` + `ensureDefs`）：
  - 星点本体 / 星芒不再用高饱和身份色实心填充，改为暖白为主、只混约 24% 身份色（`st-{agent}`：`#fffefb` 星心 → 极淡染色 → 尖端渐隐透明），与背景星尘的暖白 / 冰蓝 / 香槟金色温统一。
  - 外晕 `hs-{agent}` 用身份色减半饱和（`mixHex(c, '#fff7ea', .50)`）的低透明度柔晕，只留一点冷暖倾向；`sw-` 是暖白柔光 bloom；新增全局 `coreGlow`（暖白星核，边缘自然晕开）。
  - 暗底托 `backDisc` 与 `claimDisc` 透明度略降（.50→.40 / .78→.70），减少星点周围的「黑圈」感。
- **材质层次**（`makeNodeEl`）：事实 / 说法星 = 暗底托 → 淡晕 → bloom → 细针四芒（竖向 1.16×、横向 0.80×，尖端渐隐）→ 45° 极淡副芒（0.18）→ 暖白星核；私有星同语言但更小更暗（虚线小轨道保留）；说法星保留外圈实线 + 虚线圈。`starPath` 节点仍走反旋转，星芒始终屏幕对齐不随公转打转。
- 验证：`node --check webapp/static/app.js` 通过；无头 Chrome 离线实例 8769 截图 `.workbuddy/judge/nat1.png`（第 0 步）与 `nat2.png`（冲突步骤）+ 局部放大 `nat1_zoom.png` / `nat2_zoom.png`，`window.__errs=[]`；全量单测 **155 OK**；未动数据 / 接口 / 权限 / 画质档位 / `src/`。

## 边界（没越界）

- 冲突检测、登记、裁决写回、账本过滤、容量淘汰都是 1 号 `MemoryStore` 做的；本层只调用、不实现。
- 本层不写 `conflict_ledger.json` 的字段；现场状态（步骤、结论、现场事实列表、验证快照）存在单独的 `conflict_ledger.web.snapshot.json`。
- `day_one` 的空库 / 第 1 天用独立的 `FakeMemorax` + 临时账本，**不写**演示库、快照、日志；真实模式下「当前库」一栏是只读检索。
- 不改 `src/`、`scripts/`、`tests/test_memory_layer.py` 任何文件。
