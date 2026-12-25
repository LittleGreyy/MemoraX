# 呈现层（3 号）· 让记忆被看见

对应 `分工.md` 里 3 号的三件事：**记忆网络可视化**、**引用溯源面板**、**冲突呈现 + 演示界面**。
零依赖（Python 标准库 + 原生 JS/CSS），离线可跑，不碰 1 号的数据结构，只调 `MemoryStore` 的公开接口。

## 启动

```bash
# 离线演示模式：没有 .env / Key 时自动走这个（1 号 FakeMemorax 假服务 + 预置历史 16+2+4 条）
python webapp/server.py --offline --port 8765
# 打开 http://127.0.0.1:8765/

# 真实模式：.env 里填好 MEMORAX_API_KEY 且已灌过预置历史（scripts/seed_history.py）后
python webapp/server.py --live --port 8765
```

- 离线账本 `conflict_ledger.web.json`、现场快照 `conflict_ledger.web.snapshot.json`、写入日志 `webapp_demo_log.json` 都在仓库根目录，已 gitignore；和演示数据账本 `conflict_ledger.json` 分开，互不影响。
- 真实模式**不提供重置**（MemoraX 没有删除接口，已写入的记忆删不掉），按钮会直接说明原因；离线模式重置会清空临时账本按预置历史重灌。
- 跑测试：`python -m unittest tests.test_presenter -v`（29 个，离线）。

## 界面一览（记忆黑洞版）

整屏是一个**按广义相对论测地线真实渲染的 WebGL 黑洞**，记忆结构变成绕黑洞的引力轨道：

- **黑洞渲染器 `blackhole.js`**（WebGL 片元着色器，零依赖）：每个像素从摄像机发射光线，按史瓦西度规近似方程 `a = -1.5·h²·r/|r|⁵` 数值积分 **72 步**；落入视界 `r < 1` 的光线被吞掉（纯黑阴影），逃逸光线采样程序化星空；穿过吸积盘平面时按开普勒差速旋转 + 多普勒集束着色（一侧蓝移偏白、一侧红移偏橙），形成上下光弧与光子环。冲突时黑洞整体转琥珀色（`setMood({conflict, tint})`），写入步骤触发闪光脉冲（`flash`）。
- **引力轨道 `#orbits`（SVG 层）**：三个 Agent 的行星走内环公转；16 条预置事实是无标签小圆点（避免画面杂乱），现场写入的关键事实带文字标签；私有草稿在外环虚线上锁；交接弧线从黑洞上缘掠过连接两个 Agent；**冲突说法 3000 / 8000 钉扎在黑洞上方两侧**（琥珀大节点 + 虚线 + 「冲突」小标，点击直达裁决页）。
- **行星贴图 `textures.js`**（ImageData 逐像素程序化，行星 192px / 岩石 ≥54px）：调研 = 冰巨星、产品 = 海洋行星、写作 = 气态巨行星（条带 + 大红斑）；星环 5 层同心环拆前后弧、缓慢进动；私有卫星是带 18 个陨石坑的岩石。
- **信息分层**：主画面只留「黑洞 + 轨道 + 当前一步」（右下「当前一幕」卡片），五个视图收进全屏抽屉；节点详情是右侧弹窗。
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

演示辅助：第 0 步有「开始：交接给写作 Agent」，第 1~4 步右下卡片给出下一步；顶栏「自动演示」一键从当前步骤跑到结果变化（默认采信 8000）。

## 五个视图（抽屉「全部视图」）

- **记忆网络**：三列 Agent 卡片（谁写：按作者分列核心事实；谁读：每张卡片标明权限；谁继承：交接包只给接手方）。冲突时同一事实的两条说法各归各自作者列，中间用琥珀色「冲突中」连起来。私有草稿上锁。底部交接包列表可点开看内容。
- **冲突裁决**：两种说法并排（大字号说法 + 提出者 + 出处 + 时间 + 证据），待裁决时可直接裁决（选边、裁决人、理由必填），裁决后变「采信 / 被取代」并出现前后对比（裁决前 2 条 → 裁决后 1 条）和自由检索框（调 `search_core`，已过账本过滤）。
- **引用溯源**：每条结论（预置 6 条 + 现场若干）都带状态（一致 / 需复核 / 失效）、内联引用标号、出处链「结论 ← 依据的记忆 ← 来源」，已裁决的引用下面挂「被取代的旧说法」，并列出「还被哪些结论引用」。
- **时间轴**：21 天记忆回放。按真实日期排事实 / 交接 / 私有 / 裁决，三条泳道，滑块或「回放」逐条显现。
- **第 1 天 · 空实现测试**（本轮新增）：同一道题问三遍——**空库**（把记忆换成空白）/ **第 1 天**（只写下 1 条记忆）/ **第 21 天**（当前演示库），三栏并排看引用数 0 → 1 → N；下方附 15 题有/无记忆评测表（读 `web/eval_report.json` 的 `summary`）。空库与第 1 天是后端沙盘（独立 `FakeMemorax` + 系统临时目录里的临时账本，查完即删），**只读**：不写演示库、不写日志、真实模式下也不碰真实 MemoraX。顶栏「空实现测试」按钮直接打开这个视图。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/state` | 整页状态（唯一数据源，前端每次操作后拿它重画）；含 `day_one` 字段（预置问题 + 评测摘要） |
| POST | `/api/demo/step` | `{action: handoff \| conflict \| resolve \| outcome}`；顺序不对返回 409 `out_of_order` |
| POST | `/api/conflict/resolve` | `{fact_key?, winner_claim, resolver, reason}`；理由 < 4 字返回 400 `reason_too_short` |
| POST | `/api/search` | `{query, top_k}` → 只读 `search_core` 预览（看账本过滤是否生效）；`top_k` 非法 400 `bad_top_k` |
| POST | `/api/day-one` | `{question?, agent_id?, claim?}` → 只读空实现测试：空库 / 第 1 天 / 当前库各答一次；问题超 120 字 400 `question_too_long` |
| POST | `/api/demo/reset` | 仅离线模式；真实模式 409 `reset_forbidden` |
| GET | `/api/health` | `{ok, mode}` |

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

## 性能（第 9 轮：卡顿修复，实测数据）

测试环境：Windows 11 / 2560×1600 屏 / devicePixelRatio 1.5 / Intel 核显（ANGLE D3D11）/ Chrome headless。
量法：`requestAnimationFrame` 采 180–240 帧的**帧间隔分布**（p50 / p90 / p99 / mean / slowPct = 帧间隔 >20ms 的占比）。
只看平均值会被大量 8ms 快帧拉平（改前 mean 只有 18.9ms，但 46% 的帧超过 20ms，肉眼就是卡），
所以判据用 slowPct。

### 前端（改前 → 改后）

| 指标 | 改前 | 改后 |
|---|---|---|
| slowPct（>20ms 帧占比） | **46%** | **0–2%** |
| p50 帧间隔 | 16.7 ms | **4.2 ms** |
| p90 | 37.5 ms | **8.4 ms** |
| p99 | 58.2 ms | **12.7 ms** |
| 打开右侧抽屉时 p50 | 20.8 ms | **5.9 ms** |

四处根因与改法：

1. **`#orbits` SVG 每帧重写 25 个节点**（最大头，单独隐藏后 p50 8.5→4.2ms）
   → `.orbits` 提成独立合成层（`will-change: transform` + `translateZ(0)`，只重绘这张 SVG 不带着整页重排）
   → `placeOrbit()` 节流到 32ms（~30fps）；`resize` / 状态切换传 `force=true` 立即刷新，不闪旧位置。
2. **`dust-canvas` 在 dpr 1.5 下是 3840×2400（920 万像素）+ 每帧 1230 次 `drawImage` 全屏叠加**
   → `dpr` 上限 2→1（画布 2560×1600）；粒子 1230→820；sprite 预热进缓存（不再每帧 `makeSprite`）。
3. **`backdrop-filter: blur(14px)` 拖慢合成**（抽屉打开时 p50 20.8→16.6ms）
   → 删掉（抽屉底色本来就是 `rgba(4,6,14,.94)` 几乎不透明，视觉无损）。
4. **GL 自适应画质是坏的**：`bufW = min(1280, cssW*dpr*quality)` 里 `maxWidth=1280` 把 `quality` 完全截断
   （2560×1600@1.5 下 `cssW*dpr*quality=2380` 永远被截到 1280），降画质根本不生效。
   → 改成 `targetW = min(1152, cssW*dpr)` 再 `* quality`，并把 GL 缓冲宽度上限设 1152（实测 1280 宽
   slowPct 13–23%、1152 宽 2%、1024 宽 0%）。判据从「平均值」改成「slowPct」：>35% 降画质降帧，
   <8% 才敢升。另删掉 `draw()` 里每帧重复的 `bindBuffer / enableVertexAttribArray / vertexAttribPointer`。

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

## 边界（没越界）

- 冲突检测、登记、裁决写回、账本过滤、容量淘汰都是 1 号 `MemoryStore` 做的；本层只调用、不实现。
- 本层不写 `conflict_ledger.json` 的字段；现场状态（步骤、结论、现场事实列表、验证快照）存在单独的 `conflict_ledger.web.snapshot.json`。
- `day_one` 的空库 / 第 1 天用独立的 `FakeMemorax` + 临时账本，**不写**演示库、快照、日志；真实模式下「当前库」一栏是只读检索。
- 不改 `src/`、`scripts/`、`tests/test_memory_layer.py` 任何文件。
