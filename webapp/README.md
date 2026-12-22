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
- 真实模式**不提供重置**（MemoraX 没有删除接口，已写入的记忆删不掉），按钮会直接说明原因；离线模式重置会删掉临时账本按预置历史重灌。
- 跑测试：`python -m unittest tests.test_presenter -v`（12 个，离线）。
- 演示辅助：第 0 步有「▶ 自动演示剩余步骤」，第 1~3 步右上角有「▶ 自动走完」，一键从当前步骤跑到结果变化（默认采信 8000）；冲突小标 / 抽屉里的反向溯源 / 交接包标签都可点。
- 界面细节：图标全部为内联 SVG（不依赖 emoji 字体）；字体优先本机 Noto Serif/Sans SC；正文对比度过 WCAG AA；动效遵循 `prefers-reduced-motion`；支持打印样式；760 / 1100 / 1240 三档响应式。

## 演示路径（一条线：交接 → 冲突 → 裁决 → 结果变化）

| 步 | 做什么 | 走的是哪个接口 | 页面会看到什么 |
|---|---|---|---|
| 0 预置历史 | 初始状态 | `seed_history.seed` 灌入的 16 + 2 + 4 条 | 三列 Agent 各 7 / 6 / 3 条核心事实，底部两条「预置交接」弧线，私有草稿上锁 |
| 1 交接 | 产品 Agent 交给写作 Agent | `write_handoff(pm→writer)` + `write_core` × 2 | 新增「现场交接」弧线、写作 Agent 多出 2 条现场事实、2 条现场结论（带出处） |
| 2 冲突 | 评审会报出预算 8000 | `write_core(fact_key=budget, claim=8000)`，1 号自动检出冲突 | 预算芯片变琥珀色「冲突中」；冲突页并排两张说法卡（3000 vs 8000 + 证据）；3 条结论变「需复核」 |
| 3 裁决 | 选边 + 写理由 | `resolve_conflict(winner_index, resolver, reason)` | 新记录 `supersedes=budget`；检索验证：同一问题裁决前 2 条、裁决后只剩 1 条裁决记录 |
| 4 结果变化 | 立项书写 v2 | `write_core(budget_final)` + `forget(draft_budget)` | 旧结论标「失效」并指向 v2；v2 出处链展开能看到裁决记录 + 被取代的旧说法；账本 archived +1 |

两个分支都支持：采信 8000（v1 预算结论失效、v2 取代 v1）和采信 3000（维持调研口径、评审会结论失效）。

## 四个视图

- **记忆网络**：三段 Agent 卡片（谁写：按作者分列核心事实；谁读：每张卡片标明「✎ 写 / 👁 读」权限；谁继承：底部弧线 = 交接包，仅接手方可读）。冲突时同一事实的两条说法各归各自作者列（调研 3000 / 产品 8000），中间用琥珀色虚线 + 「冲突」小标连起来，点小标直接进冲突裁决页。切换「全局 / 调研 / 产品 / 写作」视角：当前视角的卡片描边强调、读不到的交接包变灰并标「🔒 读不到」、别人的私有草稿打斜纹并提示 user_id 隔离。底部共享核心记忆面板按作者分组、预置/现场分色、容量条（30 条上限）、冲突/已裁决/新写入标记。
- **冲突裁决**：两种说法并排（大字号说法 + 提出者 + 出处 + 时间 + 证据/旁证，旁证区分「有出处」与「未形成书面纪要」），待裁决时：上方「检索验证」先给出当前同一问题能同时搜到两种说法的命中；可直接裁决（选边、裁决人、理由必填），裁决后变「采信 / 被取代」并出现前后对比（裁决前 2 条 → 裁决后 1 条）和自由检索框（调 `search_core`，已过账本过滤）。
- **引用溯源**：每条结论（预置 6 条 + 现场 5 条）都带状态（一致 / 需复核 / 失效）、内联引用标号、出处链「结论 ← 依据的记忆 ← 来源」，已裁决的引用下面挂「被取代的旧说法」，并列出「还被哪些结论引用」的反向链接。点任意记忆节点打开右侧抽屉看详情。
- **时间轴**：21 天记忆回放。横向轨道按真实日期排 16 条事实 / 2 份交接 / 4 条私有草稿（现场步骤后还会加上现场事实与裁决），三条泳道（事实·裁决 / 交接 / 私有），圆点按 Agent 着色；拖滑块或点「回放」逐条显现，点圆点或列表行打开对应记忆详情。

右侧栏（常驻）：演示路径进度、记忆账本统计（核心事实 / 未决冲突 / 已裁决 / 已遗忘 / 交接包 / 私有草稿）、三个 Agent 写入统计、交接包列表。底部是现场写入日志：每推进一步记一条，写清调了哪个接口、写了什么。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/state` | 整页状态（唯一数据源，前端每次操作后拿它重画） |
| POST | `/api/demo/step` | `{action: handoff \| conflict \| resolve \| outcome}`；顺序不对返回 409 `out_of_order` |
| POST | `/api/conflict/resolve` | `{fact_key?, winner_claim, resolver, reason}`；理由 < 4 字返回 400 `reason_too_short` |
| POST | `/api/search` | `{query, top_k}` → 只读 `search_core` 预览（看账本过滤是否生效） |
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

## 3D 记忆核心带（页面首屏的「一眼看懂」）

首屏 hero 下方是一条深色 3D 带（`#core-band`），把核心命题和记忆结构放在一起：

- 左侧一句话：**三个 Agent，共享一个记忆核心** + 三条权限规则（共享核心所有人可读 / 私有只有自己 / 交接包只传接手方）+ 实时计数 pill（共享事实 / 交接包 / 私有草稿 / 待裁决冲突 / 已裁决）。
- 右侧 Canvas 2D 手写透视投影（零依赖）：中心是 170 点斐波那契球点云 + 玻璃球内发光 + 赤道环，三个 Agent 节点沿三条倾斜轨道环绕，光点沿线流向核心。
- 状态联动：**冲突时**整条带变琥珀、核心沿 z 轴裂开、两侧出现 3000 vs 8000 对峙节点与闪电折线；**已裁决**时变回松绿、旧说法画虚线圆、胜者实线圈标「采信」。
- 记忆网络三列与冲突说法卡支持 pointer 跟随的 3D 倾斜（perspective + rotateX/rotateY），离开复位；`prefers-reduced-motion` 下场景只画静态帧、不跑 rAF，倾斜关闭。

## 其它页面与主题

- `http://127.0.0.1:8765/card.html`：**一页纸记忆说明卡**（A4 单页，随当前账本状态实时更新，右上角「打印 / 存为 PDF」）。顶栏「说明卡」按钮直达。内容：多主体四域表、三条协议、技术约束对照、演示路径四步、冲突双方与裁决、账本快照、数据声明。
- 深色主题：顶栏「深色 / 浅色」按钮切换，存 localStorage；首次访问跟随系统 `prefers-color-scheme`。所有表面颜色走 CSS 变量（`--surface / --card / --paper / --ink` 等），深色下无残留浅底。

## 数据声明（红线）

- 预置历史 16 条核心事实 + 2 份交接包 + 4 条私有草稿来自 `scripts/seed_history.py`，全部是**演示剧本数据**，不是真实调研 / 真实用户反馈；每条带 `origin=preset:demo-history-v1`，页面上标「预置」。
- 现场步骤（交接 / 8000 元 / 裁决 / v2 定稿）走真实 `MemoryStore` 接口、不带 origin，页面上标「现场」。离线模式下底层是 1 号的 `FakeMemorax` 假服务，不是真 MemoraX。
- 页面顶栏「数据声明」随时可打开核对，写清当前模式、预置/现场条数、账本统计。

## 截图（docs/screenshots/）

| 文件 | 画面 |
|---|---|
| `01-step0-network.png` | 第 0 步：预置历史三列记忆网络（16 条核心事实 + 2 条预置交接弧线） |
| `02-step0-viewpoint-pm.png` | 切到「产品的视角」：读不到的交接包变灰、私有草稿上锁 |
| `03-step0-fact-drawer.png` | 点事实芯片打开抽屉：说法、出处、入库信息、谁能读、反向溯源 |
| `04-step0-handoff-drawer.png` | 交接包抽屉：压缩摘要量化（已确认事实 3 条 ✓ / 引用 5 条 / 摘要字数 / 入库正文）+ 七个固定字段 + 仅接手方可读 |
| `06-step1-network.png` | 第 1 步交接：现场交接弧线 + 写作 Agent 的 2 条现场事实 |
| `09-step2-network-conflict.png` | 第 2 步冲突：3000 回到调研列、8000 留在产品列，两条芯片都标「冲突中」，中间琥珀色虚线 + 「冲突」小标 |
| `11-step2-conflict-view.png` | 冲突页：3000 vs 8000 并排 + 证据 + 裁决表单 |
| `13-step3-judge-filled.png` | 填好裁决（选 8000、裁决人、理由） |
| `14-step3-resolved.png` | 裁决后：采信 / 被取代 + 检索验证（裁决前 2 条 → 裁决后 1 条） |
| `15-step3-verdict-drawer.png` | 裁决记录的抽屉：两条说法、裁决理由、来源标记 |
| `17-step3-provenance-invalid-chain.png` | 引用溯源：v1 结论失效，出处链展开看到被取代的旧说法 |
| `18-step4-network.png` | 第 4 步结果变化：账本统计、容量条、现场日志 |
| `19-step4-conflict-resolved.png` | 裁决后的冲突页 + 下一步提示 |
| `20-step4-provenance.png` | 引用溯源全貌：现场 5 条（1 失效）+ 预置 6 条（1 失效） |
| `21-step4-v2-chain.png` | v2 定稿的出处链：裁决记录 ← 来源 + 被取代的旧说法 |
| `22-step4-viewpoint-writer.png` | 写作 Agent 视角 |
| `23-declare-modal.png` | 数据声明弹窗（预置 / 现场 / 当前模式 / 边界） |
| `25-step4-full.png` | 第 4 步整页长图 |
| `26-core-band-3d-step0.png` | 首屏 3D 记忆核心带：共享核心点云球 + 三 Agent 倾斜轨道（第 0 步） |
| `27-core-band-3d-conflict.png` | 冲突态：核心带变琥珀、球体裂开、3000 vs 8000 对峙 |
| `28-core-band-3d-resolved.png` | 已裁决态：回松绿，旧说法虚线圆、胜者实线圈标「采信」 |
| `29-timeline.png` | 时间轴视图：21 天回放（三泳道 + 滑块 + 图例） |
| `30-dark-core-band.png` / `31-dark-network.png` | 深色主题：核心带与记忆网络 |
| `32-card-onepager.png` | 一页纸记忆说明卡（A4，第 4 步状态） |

## 边界（没越界）

- 冲突检测、登记、裁决写回、账本过滤、容量淘汰都是 1 号 `MemoryStore` 做的；本层只调用、不实现。
- 本层不写 `conflict_ledger.json` 的字段；现场状态（步骤、结论、现场事实列表、验证快照）存在单独的 `conflict_ledger.web.snapshot.json`。
- 不改 `src/`、`scripts/`、`tests/test_memory_layer.py` 任何文件。
