/* MemoraX T7 · 呈现层前端（3 号）
   零依赖：原生 JS，所有数据都从 /api/state 来；每次操作后端返回最新 state，这里只负责画。 */
(function () {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  const AGENT_ORDER = ["researcher", "pm", "writer"];
  const AGENT_SHORT = { researcher: "调研", pm: "产品", writer: "写作" };
  const AGENT_DEFAULT = {
    researcher: { name: "调研 Agent", role: "访谈同学，产出用户痛点、约束条件、未决问题", glyph: "研" },
    pm: { name: "产品 Agent", role: "接手调研结论，决定 MVP 范围、预算与排期", glyph: "产" },
    writer: { name: "写作 Agent", role: "接手产品决策，写立项书，每条结论标注来源", glyph: "写" },
  };
  const STATUS_LABEL = { active: "生效中", conflict: "冲突中", resolved: "已裁决" };
  const RESOLVER_LABEL = { pm: "产品 Agent（裁决者）", human: "人（现场评委 / 队长）" };

  const state = {
    data: null,
    view: "network",        // network | timeline | conflict | provenance
    viewpoint: "all",       // all | researcher | pm | writer
    focusFact: null,        // 记忆网络里点了哪条事实（高亮）
    hoverFact: null,
    focusConclusion: null,  // 引用溯源里展开了哪条结论
    drawer: null,           // {type:'fact'|'handoff'|'private'|'conclusion'|'conflict', key}
    busy: false,
    seenFacts: new Set(),   // 用来给新写入的事实加「新」标记
    seenHandoffs: new Set(),
    seenConclusions: new Set(),
    firstPaint: true,
    judge: { winner: null, resolver: null, reason: "", error: "" },
    search: { query: "", loading: false, result: null, error: "" },
    auto: false,
    timelineCut: 100,       // 时间轴滑块位置 0..100（100 = 全部显示）
    tlPlaying: false,
  };

  /* ---------- 图标（内联 SVG 线性图标，统一 1.8 描边，不依赖 emoji 字体） ---------- */
  const ICONS = {
    check: '<path d="M4 12.5l5 5L20 6.5"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    alert: '<path d="M12 3.5L21.5 20h-19L12 3.5z"/><path d="M12 10v4.5"/><circle cx="12" cy="17.2" r=".6" fill="currentColor"/>',
    lock: '<rect x="5" y="11" width="14" height="9.5" rx="2.2"/><path d="M8 11V8a4 4 0 018 0v3"/>',
    eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
    pen: '<path d="M4 20l1.2-4.2L16.4 4.6a2 2 0 012.8 0l.2.2a2 2 0 010 2.8L8.2 18.8 4 20z"/><path d="M14.5 6.5l3 3"/>',
    play: '<path d="M7 4.5v15l12-7.5-12-7.5z" fill="currentColor" stroke="none"/>',
    rotate: '<path d="M4 12a8 8 0 0113.6-5.7L20 8.5"/><path d="M20 4v4.5h-4.5"/><path d="M20 12a8 8 0 01-13.6 5.7L4 15.5"/><path d="M4 20v-4.5h4.5"/>',
    scale: '<path d="M12 4v16"/><path d="M7 20h10"/><path d="M5 8h14"/><path d="M5 8l-2.5 6a3 3 0 005 0L5 8z"/><path d="M19 8l-2.5 6a3 3 0 005 0L19 8z"/>',
    quote: '<path d="M5 6h5v6H6.5a3 3 0 01-1.5 2.6V17A5 5 0 0010 12"/><path d="M14 6h5v6h-3.5a3 3 0 01-1.5 2.6V17A5 5 0 0019 12"/>',
    network: '<circle cx="12" cy="5" r="2.4"/><circle cx="5" cy="18.5" r="2.4"/><circle cx="19" cy="18.5" r="2.4"/><path d="M10.6 7L6.4 16.4M13.4 7l4.2 9.4M7.4 18.5h9.2"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    chevronDown: '<path d="M6 9l6 6 6-6"/>',
    chevronUp: '<path d="M6 15l6-6 6 6"/>',
    arrowRight: '<path d="M4 12h15M13 6l6 6-6 6"/>',
    arrowLeft: '<path d="M20 12H5M11 6l-6 6 6 6"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5"/><circle cx="12" cy="7.8" r=".7" fill="currentColor"/>',
    external: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 01-1 1H5a1 1 0 01-1-1V7a1 1 0 011-1h5"/>',
    inbox: '<path d="M3.5 13.5L6 5h12l2.5 8.5V19a1 1 0 01-1 1h-15a1 1 0 01-1-1v-5.5z"/><path d="M3.5 13.5H8l1.2 2.5h5.6L16 13.5h4.5"/>',
    file: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/><path d="M9 12h6M9 16h6"/>',
    sparkle: '<path d="M12 3l1.8 5.4L19 10l-5.2 1.6L12 17l-1.8-5.4L5 10l5.2-1.6L12 3z"/>',
    circleCheck: '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.8 2.8L16 9.5"/>',
    circleX: '<circle cx="12" cy="12" r="9"/><path d="M8.8 8.8l6.4 6.4M15.2 8.8l-6.4 6.4"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7.5V12l3 2"/>',
  };
  function icon(name, size, cls) {
    const px = size || 16;
    return '<svg class="ico' + (cls ? " " + cls : "") + '" width="' + px + '" height="' + px + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || "") + "</svg>";
  }

  /* ---------- 小工具 ---------- */
  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function fmtTime(iso, withDate) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    const pad = (n) => String(n).padStart(2, "0");
    const hm = pad(d.getHours()) + ":" + pad(d.getMinutes());
    const md = pad(d.getMonth() + 1) + "-" + pad(d.getDate());
    return withDate === false ? hm : md + " " + hm;
  }
  function fmtDay(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    const pad = (n) => String(n).padStart(2, "0");
    return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
  }
  function agentMeta(id) {
    return (state.data && state.data.agents && state.data.agents[id]) || AGENT_DEFAULT[id] || { name: id, role: "", glyph: "?" };
  }
  function P(key) {
    return "p" + String(key == null ? "null" : key).replace(/[^a-zA-Z0-9_-]/g, "_");
  }
  function svgPath(ax, ay, bx, by, bend) {
    const mx = (ax + bx) / 2;
    const my = (ay + by) / 2 + (bend || 0);
    return "M" + ax.toFixed(1) + "," + ay.toFixed(1) + " Q" + mx.toFixed(1) + "," + my.toFixed(1) + " " + bx.toFixed(1) + "," + by.toFixed(1);
  }

  /* ---------- API ---------- */
  async function api(method, path, body) {
    const opt = { method, headers: { "Content-Type": "application/json" } };
    if (body !== undefined) opt.body = JSON.stringify(body);
    let resp;
    try {
      resp = await fetch(path, opt);
    } catch (e) {
      throw { message: "连不上本地服务，请确认 python webapp/server.py 还在运行", hint: "" };
    }
    let data = null;
    try { data = await resp.json(); } catch (e) { /* ignore */ }
    if (!resp.ok) {
      throw {
        message: (data && data.error) || ("请求失败（HTTP " + resp.status + "）"),
        hint: (data && data.hint) || "", code: data && data.code,
      };
    }
    return data;
  }

  async function refresh() {
    const data = await api("GET", "/api/state");
    applyState(data);
  }

  function applyState(data, opts) {
    opts = opts || {};
    // 标记新出现的事实 / 交接包 / 结论（只在非首次加载且不是重置时）
    if (state.data && !opts.reset) {
      const prevFacts = new Set((state.data.facts || []).map((f) => f.fact_key + "|" + f.claim));
      (data.facts || []).forEach((f) => {
        const k = f.fact_key + "|" + f.claim;
        if (!prevFacts.has(k)) state.seenFacts.add(f.fact_key);
      });
      const prevH = new Set((state.data.handoffs || []).map((h) => h.id));
      (data.handoffs || []).forEach((h) => { if (!prevH.has(h.id)) state.seenHandoffs.add(h.id); });
      const prevC = new Set((state.data.conclusions || []).map((c) => c.id));
      (data.conclusions || []).forEach((c) => { if (!prevC.has(c.id)) state.seenConclusions.add(c.id); });
    }
    state.data = data;
    if (opts.reset) {
      state.seenFacts.clear(); state.seenHandoffs.clear(); state.seenConclusions.clear();
      state.focusFact = null; state.focusConclusion = null;
      stopTimeline(); state.timelineCut = 100;
      closeDrawer(); closeModal();
      state.viewpoint = "all"; state.view = "network";
      state.judge = { winner: null, resolver: null, reason: "", error: "" };
      state.search = { query: "", loading: false, result: null, error: "" };
    }
    // 裁决默认选项跟随冲突双方
    const conflict = currentConflict();
    if (conflict && !conflict.resolved && !state.judge.winner) {
      state.judge.resolver = state.judge.resolver || (data.conflict_case && data.conflict_case.default_resolver) || "pm";
    }
    if (state.data && state.data.resolution && !state.judge.winner) {
      state.judge.winner = state.data.resolution.winner_claim;
      state.judge.resolver = state.data.resolution.resolver;
      state.judge.reason = state.data.resolution.reason;
    }
    render();
  }

  function currentConflict() {
    const d = state.data;
    if (!d) return null;
    const fk = (d.conflict_case && d.conflict_case.fact_key) || "budget";
    return (d.conflicts && d.conflicts[fk]) || null;
  }
  function currentConflictKey() {
    const d = state.data;
    return (d && d.conflict_case && d.conflict_case.fact_key) || "budget";
  }

  /* =====================================================================
     渲染：顶栏 / 步骤条 / Hero / 日志 / 右侧栏
     ===================================================================== */
  function render() {
    const d = state.data;
    if (!d) return;
    renderTop();
    renderStepper();
    renderHero();
    renderTabs();
    renderView();
    renderInspector();
    renderTerminal();
    syncScene();
    requestAnimationFrame(bindTilt);
  }

  function renderTop() {
    const d = state.data;
    const badge = $("#mode-badge");
    badge.className = "mode-badge " + (d.mode === "live" ? "is-live" : "is-offline");
    badge.textContent = d.mode === "live" ? "LIVE · 真实 Memorax" : "DEMO · 离线演示";
    badge.title = d.mode === "live"
      ? "写入/检索调用真实 MemoraX（需要 .env 里的 Key）；不能重置"
      : "没有 .env / Key，用 1 号的 FakeMemorax 走真实流程，预置历史 16 + 2 + 4 条是演示剧本数据";
  }

  function stepUnlocked(i) {
    const d = state.data;
    return i <= d.step;
  }

  function renderStepper() {
    const d = state.data;
    const conf = currentConflict();
    const parts = [];
    d.steps.forEach((s) => {
      const cls = ["step"];
      if (s.id < d.step || (s.id === 3 && conf && conf.resolved && d.step >= 3)) cls.push("is-done");
      if (s.id === d.step) cls.push("is-current");
      if (stepUnlocked(s.id) && s.id !== d.step) cls.push("is-clickable");
      if (s.key === "conflict" && conf && !conf.resolved && d.step === 2) cls.push("is-attn");
      parts.push(
        '<button type="button" class="' + cls.join(" ") + '" data-step="' + s.id + '" title="' + esc(s.sub) + '">' +
          '<span class="step-num">' + (s.id < d.step ? icon("check", 14) : s.id) + "</span>" +
          '<span class="step-text"><span class="step-title">' + esc(s.title) + "</span>" +
          '<span class="step-sub">' + esc(s.sub) + "</span></span>" +
        "</button>"
      );
    });
    const sm = d.summary;
    const used = sm.facts_count, cap = sm.capacity;
    const pct = cap ? Math.min(100, Math.round((used / cap) * 100)) : 0;
    parts.push(
      '<div class="step-progress" title="共享核心记忆容量：上限 ' + cap + ' 条，超出会淘汰最旧的（软删除）">' +
        '<div class="step-progress-label">核心记忆 <b>' + used + "</b> / " + cap + " 条 · 已遗忘 " + (sm.archived_count || 0) + " 条</div>" +
        '<div class="cap-bar' + (pct >= 85 ? " is-warn" : "") + '"><i style="width:' + pct + '%"></i></div>' +
      "</div>"
    );
    $("#stepper").innerHTML = parts.join("");
  }

  function renderHero() {
    const d = state.data;
    const s = d.step;
    const conf = currentConflict();
    const res = d.resolution;
    const winner = res ? res.winner_claim : null;
    const title = $("#hero-title"), kicker = $("#hero-kicker"), desc = $("#hero-desc"), actions = $("#hero-actions");
    const stepDef = d.steps.find((x) => x.id === s) || d.steps[0];
    kicker.textContent = "第 " + s + " 步 · " + stepDef.title;
    let act = "";
    let hint = "";
    if (s === 0) {
      title.textContent = "三个 Agent 留下的 21 天记忆";
      desc.innerHTML = "这是<b>预置历史</b>：调研、产品、写作三个 Agent 在 21 天里各自写下 16 条共享事实（调研 7 / 产品 6 / 写作 3）、2 份交接包和 4 条私有草稿。每条都带 <span class=\"mono\">origin=preset:demo-history-v1</span>。接下来由你推动现场接力：交给写作 Agent → 评审会报出新口径 → 裁决 → 看结果怎么变。";
      act = '<button class="btn btn-primary btn-lg" data-act="handoff" type="button">开始：交接给写作 Agent →</button>';
      hint = "全程离线可跑；写入、检索都走 1 号 MemoryStore 协议层";
    } else if (s === 1) {
      title.textContent = "产品 Agent 把手上的决策交给写作 Agent";
      desc.innerHTML = "交接包只传压缩摘要：<b>任务 / 已确认事实 / 关键决策及理由 / 未决问题 / 下一步 / 引用了哪几条记忆 / 不要重复做什么</b>，不复制聊天记录原文。写作 Agent 接到后写下 2 条现场事实和 2 条带出处的结论。";
      act = '<button class="btn btn-accent btn-lg" data-act="conflict" type="button">下一步：评审会报出新预算口径 →</button>';
      hint = "看看记忆网络里 pm → writer 的交接线，和 writer 收到的事实";
    } else if (s === 2) {
      title.textContent = "同一件事，两种说法：预算 3000 还是 8000";
      desc.innerHTML = "调研阶段记的是 <b>3000 元</b>（学生会创业基金上限），评审会报出 <b>8000 元</b>（学生会追加 3000 + 赞助 2000）。1 号协议层自动检出冲突：两边说法、出处都在账本里，<b>不合并、不删除</b>，交给裁决。";
      act = '<button class="btn btn-primary btn-lg" data-act="goto-conflict" type="button">去冲突裁决页，看两边证据 →</button>';
      hint = "也可以在冲突页直接裁决，回到第 3 步";
    } else if (s === 3) {
      title.textContent = "裁决：采纳「" + esc(winner) + "」";
      desc.innerHTML = "裁决结果写成一条<b>新记录</b>并标记 <span class=\"mono\">supersedes=" + esc(res ? res.supersedes : "budget") + "</span>；旧说法不删，靠账本在检索时屏蔽。裁决人：<b>" + esc(RESOLVER_LABEL[res ? res.resolver : ""] || (res && res.resolver) || "") + "</b>。";
      act = '<button class="btn btn-accent btn-lg" data-act="outcome" type="button">下一步：看结果怎么变 →</button>';
      hint = "可以切到「引用溯源」看哪些结论失效了";
    } else {
      title.textContent = "裁决之后：检索、结论、引用都换了口径";
      desc.innerHTML = "检索「预算」只剩<b>裁决记录</b>（旧说法被账本屏蔽）；引用它的旧结论标记失效并指向新版本；立项书写下 v2 定稿，并把被取代的草稿软删除（账本记 archived，不是调删除接口）。";
      act = '<button class="btn btn-secondary btn-lg" data-act="reset" type="button">' + icon("rotate", 16) + "重置演示，再演一遍</button>";
      hint = "离线模式下重置会删临时账本、按预置历史重灌";
    }
    // 自动演示按钮：第 0 步写「自动演示剩余步骤」，第 1~3 步给一个小的「自动走完」次按钮
    if (!state.auto) {
      if (s === 0) act += '<button class="btn btn-secondary btn-lg" data-act="auto" type="button">' + icon("play", 13) + "自动演示剩余步骤</button>";
      else if (s >= 1 && s <= 3) act += '<button class="btn btn-ghost" data-act="auto" type="button" title="从当前步骤一路跑到结果变化">' + icon("play", 12) + "自动走完</button>";
    }
    desc.querySelectorAll ? null : null;
    // 上面 desc 里手动 esc 了 winner；其余字段来自固定文案
    actions.innerHTML = '<div class="hero-actions-row">' + act + '</div>' + (hint ? '<div class="hero-hint">' + esc(hint) + "</div>" : "");
  }

  function renderTabs() {
    const d = state.data;
    $$(".tab").forEach((t) => t.classList.toggle("is-active", t.dataset.view === state.view));
    const dot = $("#tab-conflict-dot");
    const conf = currentConflict();
    dot.hidden = !(conf && !conf.resolved);
  }

  function renderTerminal() {
    const d = state.data;
    const logs = d.live_log || [];
    const label = { handoff: "交接", conflict: "冲突", resolve: "裁决", outcome: "结果", reset: "重置" };
    const lines = [];
    if (!logs.length) {
      lines.push('<div class="t-empty">// 等待现场操作。每推进一步，这里会记一条：哪个 Agent、写了什么、过了哪些接口。</div>');
    } else {
      logs.slice().reverse().forEach((ev) => {
        let msg = "";
        if (ev.event === "handoff") msg = "MemoryStore.write_handoff(" + ev.from_agent + " → " + ev.to_agent + ") + write_core × " + (ev.fact_keys || []).length + "  [" + (ev.fact_keys || []).join(", ") + "]";
        else if (ev.event === "conflict") msg = "write_core(fact_key=" + ev.fact_key + ", claim=" + ev.claim + ") → 自动检出冲突，账本登记 " + (ev.claims || []).join(" / ");
        else if (ev.event === "resolve") msg = "resolve_conflict(fact_key=" + ev.fact_key + ", winner=" + ev.winner + ", resolver=" + ev.resolver + ") → 写回 supersedes";
        else if (ev.event === "outcome") msg = "写入新结论 · 软删除被取代草稿 · 新事实 [" + (ev.new_facts || []).join(", ") + "]";
        else if (ev.event === "reset") msg = "离线重置：删临时账本，按预置历史重灌 16 + 2 + 4 条";
        else msg = ev.event;
        lines.push(
          '<div class="t-line"><span class="t-time">' + esc(fmtTime(ev.at, false)) + '</span>' +
          '<span class="t-tag ' + esc(ev.event) + '">' + esc(label[ev.event] || ev.event) + "</span>" +
          '<span class="t-msg" title="' + esc(msg) + '">' + esc(msg) + "</span></div>"
        );
      });
    }
    $("#terminal").innerHTML =
      '<div class="terminal-head"><span class="dots"><i></i><i></i><i></i></span>' +
      "<span>现场写入日志 · localStorage 不算数，这里每一条都是真的过了 MemoryStore</span>" +
      '<span class="grow"></span><span class="count">' + logs.length + " 条</span></div>" +
      '<div class="terminal-body">' + lines.join("") + "</div>";
  }

  /* =====================================================================
     视图分发
     ===================================================================== */
  function renderView() {
    const host = $("#view");
    if (state.view === "network") host.innerHTML = viewNetwork();
    else if (state.view === "timeline") host.innerHTML = viewTimeline();
    else if (state.view === "conflict") host.innerHTML = viewConflict();
    else host.innerHTML = viewProvenance();
    host.classList.remove("view-enter");
    // 触发重排让动画重新播
    void host.offsetWidth;
    host.classList.add("view-enter");
    if (state.view === "network") requestAnimationFrame(drawNetLines);
    if (state.view === "timeline") requestAnimationFrame(bindTimeline);
    if (state.view === "conflict") requestAnimationFrame(fillJudgeDefaults);
  }

  /* =====================================================================
     视图 1 · 记忆网络
     ===================================================================== */
  function factsByAgent() {
    const d = state.data;
    const map = { researcher: [], pm: [], writer: [] };
    (d.facts || []).forEach((f) => {
      if (f.status === "conflict" && f.claims && f.claims.length >= 2) {
        // 冲突中的事实：账本里两边说法都在，按各自提出者分列（researcher 的 3000 回调研列，pm 的 8000 留产品列）
        f.claims.forEach((c) => {
          const aid = c.agent_id || f.agent_id;
          if (!map[aid]) map[aid] = [];
          map[aid].push(Object.assign({}, f, {
            claim: c.claim, agent_id: aid, source: c.source,
            written_at: c.at || f.written_at,
            _conflictClaim: true,
          }));
        });
      } else {
        if (!map[f.agent_id]) map[f.agent_id] = [];
        map[f.agent_id].push(f);
      }
    });
    return map;
  }

  function factStatusMeta(f) {
    if (f.status === "conflict") return { cls: "is-conflict", flag: "冲突中", flagCls: "flag-conflict", label: "冲突中" };
    if (f.status === "resolved") {
      return { cls: "is-resolved", flag: "已裁决 " + esc(f.claim), flagCls: "flag-resolved", label: "已裁决" };
    }
    return { cls: "", flag: "", flagCls: "", label: "生效中" };
  }

  function canReadFact(agent, f) {
    if (state.viewpoint === "all") return true;
    const vp = state.viewpoint;
    if (vp === agent) return true; // 自己写的
    return true; // 共享核心记忆：所有 Agent 可读
  }

  function viewNetwork() {
    const d = state.data;
    const vp = state.viewpoint;
    const byAgent = factsByAgent();
    const conf = currentConflict();

    // 视角提示条
    let vpBar = "";
    if (vp !== "all") {
      const meta = agentMeta(vp);
      vpBar =
        '<div class="viewpoint-bar"><b>' + esc(meta.name) + " 的视角</b>" +
        '<span>共享核心记忆：所有 Agent 都能读（亮着）；私有专项记忆：只有本人能读（别人那栏会标「仅本人」）；交接包：只有接手方能读。</span></div>';
    } else {
      vpBar = '<div class="viewpoint-bar"><b>全局视角</b><span>三列各是一个 Agent 写下的核心事实（按作者分列；冲突时两边说法各归各列，中间用琥珀色虚线标「冲突」）；卡片下方的弧线是交接包流向（圆点 = 发出方与接手方），点标签能打开交接包。切换视角，看每个 Agent 能读到什么。</span></div>';
    }

    const cards = AGENT_ORDER.map((aid) => {
      const meta = agentMeta(aid);
      const act = (d.agent_activity && d.agent_activity[aid]) || {};
      const priv = (d.private && d.private[aid]) || { count: 0, items: [] };
      const items = (byAgent[aid] || []).slice().sort((a, b) => String(a.written_at).localeCompare(String(b.written_at)));
      const presetN = items.filter((x) => x.preset).length;
      const liveN = items.length - presetN;
      const isVp = vp === aid;
      const isOtherVp = vp !== "all" && vp !== aid;
      const chips = items.map((f) => {
        const st = factStatusMeta(f);
        const isNew = state.seenFacts.has(f.fact_key) && !f.preset;
        const dim = state.focusFact && state.focusFact !== f.fact_key;
        const cls = ["fact-chip", "agent-" + aid, st.cls];
        if (state.focusFact === f.fact_key) cls.push("is-focus");
        if (dim) cls.push("is-dim");
        if (isNew) cls.push("is-new");
        return (
          '<button type="button" class="' + cls.join(" ") + '" data-fact="' + esc(f.fact_key) + '" data-agent="' + esc(aid) + '" title="' + esc(f.fact_key + " · " + (f.source || "")) + '">' +
            '<span class="fk-icon">' + (f.status === "conflict" ? icon("alert", 12) : f.status === "resolved" ? icon("check", 12) : esc((meta.glyph || "·"))) + "</span>" +
            '<span class="fk-text"><span class="fk-claim">' + esc(f.claim) + "</span>" +
            '<span class="fk-key">' + esc(f.fact_key) + (f.preset ? " · 预置" : " · 现场") + "</span></span>" +
            (st.flag ? '<span class="fk-flag ' + st.flagCls + '">' + (f.status === "resolved" ? "已裁决" : st.flag) + "</span>" : "") +
            (isNew ? '<span class="fk-flag flag-new">新</span>' : "") +
          "</button>"
        );
      }).join("");
      const emptyChips = '<div class="muted" style="font-size:12.5px;padding:4px 2px">还没有核心事实</div>';
      return (
        '<div class="agent-node agent-' + aid + (isVp ? " is-vp" : "") + '" data-agent-node="' + aid + '">' +
          '<div class="agent-head' + (isVp ? " is-focus" : "") + '">' +
            '<div class="agent-glyph">' + esc(meta.glyph || "?") + "</div>" +
            '<div style="min-width:0"><div class="agent-name">' + esc(meta.name) + "</div>" +
            '<div class="agent-role">' + esc(meta.role) + "</div></div>" +
          "</div>" +
          '<div class="agent-stats">' +
            '<span class="stat-chip">核心 ' + (items.length) + "（预置 " + presetN + " · 现场 " + liveN + "）</span>" +
            '<span class="stat-chip">发交接 ' + (act.handoffs_sent || 0) + " · 收 " + (act.handoffs_received || 0) + "</span>" +
          "</div>" +
          '<div class="agent-rw" title="写：共享核心（必须带出处和理由）+ 自己的私有草稿；读：共享核心全部 + 发给自己的交接包"><span class="rw-chip rw-write">' + icon("pen", 11) + '写 核心+私有</span><span class="rw-chip">' + icon("eye", 11) + "读 核心" + ((act.handoffs_received || 0) ? "+交接" : "") + "</span></div>" +
          '<div class="agent-facts">' + (chips || emptyChips) + "</div>" +
          '<div class="agent-private' + (isOtherVp ? " is-muted" : "") + '" data-private="' + aid + '" role="button" tabindex="0" title="私有专项记忆，仅本人可读">' +
            '<span class="lock">' + icon("lock", 12) + "私有草稿 " + priv.count + " 条</span>" +
            '<span class="muted">' + (vp === "all" ? "仅本人可读 →" : (vp === aid ? "你是本人，可以读 →" : esc(AGENT_SHORT[aid]) + " 专属 · 你读不到")) + "</span>" +
          "</div>" +
        "</div>"
      );
    }).join("");

    // 共享核心记忆面板：按作者分组
    const groups = AGENT_ORDER.map((aid) => {
      const list = byAgent[aid] || [];
      if (!list.length) return "";
      const chips = list.slice().sort((a, b) => String(a.written_at).localeCompare(String(b.written_at))).map((f) => {
        const st = factStatusMeta(f);
        const isNew = state.seenFacts.has(f.fact_key) && !f.preset;
        const cls = ["core-chip", "agent-" + aid, st.cls];
        if (state.focusFact === f.fact_key) cls.push("is-focus");
        if (state.focusFact && state.focusFact !== f.fact_key) cls.push("is-dim");
        return (
          '<button type="button" class="' + cls.join(" ") + '" data-fact="' + esc(f.fact_key) + '" data-agent="' + esc(aid) + '" title="' + esc(f.source || "") + '">' +
            '<span class="agent-dot" style="background:var(--' + aid + ')"></span>' +
            '<span class="ck">' + esc(f.fact_key) + "</span>" +
            '<span class="cv">' + esc(f.claim) + "</span>" +
            (f.status === "conflict" ? '<span class="who who-no" style="text-decoration:none;background:#f7dfb8">冲突中</span>' : "") +
            (f.status === "resolved" ? '<span class="who who-ok">已裁决</span>' : "") +
            (isNew ? '<span class="who who-you">新</span>' : "") +
          "</button>"
        );
      }).join("");
      return (
        '<div class="core-group">' +
          '<div class="core-group-title"><span class="agent-dot" style="background:var(--' + aid + ')"></span>' + esc(agentMeta(aid).name) + " 写的" +
          '<span class="muted" style="font-weight:400">（' + list.length + ' 条）</span><span class="line"></span></div>' +
          '<div class="core-chips">' + chips + "</div>" +
        "</div>"
      );
    }).join("");

    const sm = d.summary;
    const pct = Math.min(100, Math.round((sm.facts_count / sm.capacity) * 100));

    const handoffCount = (d.handoffs || []).length;
    // 走廊留白：最深的车道 + 标签高度 + 余量；与 drawNetLines 里的 dip 公式保持一致
    const corridorPad = 86 + Math.max(0, handoffCount - 1) * 30;
    return (
      vpBar +
      '<div class="net-top">' +
        '<div class="seg" role="group" aria-label="记忆网络视角">' +
          segBtn("all", "全局视角") + AGENT_ORDER.map((a) => segBtn(a, AGENT_SHORT[a] + "的视角")).join("") +
        "</div>" +
        '<div class="net-legend">' +
          '<span><i class="legend-line"></i>交接包（压缩摘要，仅接手方可读）</span>' +
          '<span><i class="legend-line dashed"></i>引用 / 继承</span>' +
        "</div>" +
      "</div>" +
      '<div class="net-board' + (vp !== "all" ? " is-vp" : "") + '" id="net-board" style="padding-bottom:' + corridorPad + 'px">' +
        '<svg class="net-lines" id="net-lines" aria-hidden="true"></svg>' +
        cards +
      "</div>" +
      '<div class="core-panel">' +
        '<div class="core-head">' +
          '<div><h3>共享核心记忆 <span class="muted" style="font-family:var(--sans);font-size:12.5px;font-weight:400">「' + esc(d.app_id || "") + "」 · 所有 Agent 可读，谁能写要带出处和理由</span></h3></div>" +
          '<div class="core-head-right">' +
            '<span class="pill pill-preset">预置 ' + sm.preset_facts + " 条</span>" +
            '<span class="pill pill-live">现场 ' + sm.live_facts + " 条</span>" +
            '<div class="cap-meter"><div class="cap-bar' + (pct >= 85 ? " is-warn" : "") + '"><i style="width:' + pct + '%"></i></div>' +
            '<span class="cap-num">容量 ' + sm.facts_count + " / " + sm.capacity + " · 已遗忘 " + (sm.archived_count || 0) + "</span></div>" +
          "</div>" +
        "</div>" +
        '<div class="core-body">' + (groups || '<div class="muted">还没有核心事实</div>') + "</div>" +
      "</div>"
    );
  }

  function segBtn(id, label) {
    return '<button type="button" data-vp="' + id + '" class="' + (state.viewpoint === id ? "is-on" : "") + '">' + esc(label) + "</button>";
  }

  /* 画交接弧线：统一走卡片下方的「底部走廊」——从 from 卡片底边中点出发，向下弯再从 to 卡片底边进入。
     冲突中的事实：在两个 Agent 的芯片之间画一条琥珀色虚线 + 「冲突」标记（网络视图里一眼看到两边各持一说）。 */
  function drawNetLines() {
    const board = $("#net-board");
    const svg = $("#net-lines");
    if (!board || !svg) return;
    const d = state.data;
    const br = board.getBoundingClientRect();
    svg.setAttribute("viewBox", "0 0 " + br.width + " " + br.height);
    svg.setAttribute("width", br.width);
    svg.setAttribute("height", br.height);
    const paths = [];
    const nodes = {};
    $$(".agent-node", board).forEach((el) => { nodes[el.dataset.agentNode] = el.getBoundingClientRect(); });
    const bottoms = Object.keys(nodes).map((k) => nodes[k].bottom - br.top);
    const maxBottom = bottoms.length ? Math.max.apply(null, bottoms) : br.height - 40;

    // 车道分配：现场交接放最浅一层（最醒目），预置交接依次往下排
    const handoffs = d.handoffs || [];
    let liveCount = handoffs.filter((h) => !h.preset).length;
    // 预置的先画（下层、颜色淡），现场的在上层
    const list = handoffs.slice().sort((a, b) => (a.preset ? 0 : 1) - (b.preset ? 0 : 1));
    let liveLane = 0, presetLane = liveCount;
    list.forEach((h) => {
      const a = nodes[h.from_agent], b = nodes[h.to_agent];
      if (!a || !b) return;
      const ax = a.left - br.left + a.width / 2, bx = b.left - br.left + b.width / 2;
      if (bx <= ax + 10) return; // 同一行内只画从左到右的交接
      const ay = a.bottom - br.top + 3, by = b.bottom - br.top + 3;
      const color = h.preset ? "#c7a25a" : "#5fd0b0";
      const w = h.preset ? 1.7 : 2.6;
      const lane = h.preset ? presetLane++ : liveLane++;
      // 视角模式：当前视角读不到的交接包（接手方不是自己）整条变淡
      const unreadable = state.viewpoint !== "all" && h.to_agent !== state.viewpoint;
      const readable = state.viewpoint !== "all" && h.to_agent === state.viewpoint;
      // 弧底高度：以两张卡片里较低的那张为基准，再按车道错开、按跨度微调
      const base = Math.max(ay, by);
      const span = bx - ax;
      const dip = base + 26 + lane * 30 + Math.min(24, span * 0.05);
      const cpY = dip + 30;
      const path = "M" + ax.toFixed(1) + "," + ay.toFixed(1) +
        " C" + ax.toFixed(1) + "," + cpY.toFixed(1) + " " + bx.toFixed(1) + "," + cpY.toFixed(1) + " " + bx.toFixed(1) + "," + by.toFixed(1);
      paths.push('<path d="' + path + '" stroke="' + color + '" stroke-width="' + (unreadable ? 1.4 : w) + '" stroke-opacity="' + (unreadable ? .2 : (h.preset ? .55 : .95)) + '" class="' + (h.preset || unreadable ? "" : "flow") + '" style="filter:drop-shadow(0 0 6px ' + color + ')"/>');
      paths.push('<circle cx="' + ax.toFixed(1) + '" cy="' + ay.toFixed(1) + '" r="4.5" fill="#0b1226" stroke="' + color + '" stroke-width="' + w + '"/>');
      paths.push('<circle cx="' + bx.toFixed(1) + '" cy="' + by.toFixed(1) + '" r="4.5" fill="' + color + '"/>');
      // 标签贴在弧底正中
      const lx = (ax + bx) / 2, ly = dip + 12;
      const label = (unreadable ? "读不到 · " : (h.preset ? "预置交接" : "现场交接") + " → ") + (AGENT_SHORT[h.to_agent] || h.to_agent);
      const tw = label.length * 10.6 + 24;
      const fill = unreadable ? "rgba(24,32,56,.85)" : readable ? "rgba(20,44,42,.95)" : (h.preset ? "rgba(34,28,18,.92)" : "rgba(14,36,34,.95)");
      paths.push('<g class="net-tag" data-handoff="' + esc(h.id) + '" style="cursor:pointer" opacity="' + (unreadable ? .55 : 1) + '">' +
        '<rect x="' + (lx - tw / 2).toFixed(1) + '" y="' + (ly - 10).toFixed(1) + '" width="' + tw.toFixed(1) + '" height="20" rx="10" fill="' + fill + '" stroke="' + color + '" stroke-width="' + (readable ? 2 : 1.2) + '"/>' +
        '<text x="' + lx.toFixed(1) + '" y="' + (ly + 3.6).toFixed(1) + '" text-anchor="middle" font-size="10.5" font-weight="700" fill="' + (h.preset ? "#ffd9a0" : "#8ef0d4") + '" font-family="PingFang SC, Microsoft YaHei, sans-serif">' + label + "</text></g>");
    });

    // 冲突连线：同一 fact_key 的两条说法芯片之间画琥珀色虚线 + 中间一个「冲突」小标
    const conf = currentConflict();
    if (conf && !conf.resolved) {
      const fk = currentConflictKey();
      const chips = $$('.fact-chip.is-conflict[data-fact="' + CSS.escape(fk) + '"]', board);
      if (chips.length >= 2) {
        const ra = chips[0].getBoundingClientRect(), rb = chips[chips.length - 1].getBoundingClientRect();
        // 从左边芯片的右缘连到右边芯片的左缘
        const left = ra.left <= rb.left ? ra : rb, right = ra.left <= rb.left ? rb : ra;
        const ax = left.right - br.left + 2, ay = left.top - br.top + left.height / 2;
        const bx = right.left - br.left - 2, by = right.top - br.top + right.height / 2;
        const mx = (ax + bx) / 2, my = (ay + by) / 2;
        paths.push('<path d="M' + ax.toFixed(1) + "," + ay.toFixed(1) + ' Q' + mx.toFixed(1) + ',' + (my - 14).toFixed(1) + ' ' + bx.toFixed(1) + "," + by.toFixed(1) + '" stroke="#f0a03c" stroke-width="2" stroke-dasharray="5 4" fill="none" style="filter:drop-shadow(0 0 6px rgba(240,160,60,.8))"/>');
        const label = "冲突";
        const tw = 40;
        paths.push('<g class="net-tag" data-conflict-tag="1" style="cursor:pointer">' +
          '<rect x="' + (mx - tw / 2).toFixed(1) + '" y="' + (my - 28).toFixed(1) + '" width="' + tw + '" height="19" rx="9.5" fill="#f0a03c"/>' +
          '<text x="' + mx.toFixed(1) + '" y="' + (my - 14.5).toFixed(1) + '" text-anchor="middle" font-size="10.5" font-weight="700" fill="#1a0f02" font-family="PingFang SC, Microsoft YaHei, sans-serif">' + label + "</text></g>");
      }
    }
    svg.innerHTML = paths.join("");
  }

  /* =====================================================================
     视图 2 · 时间轴（21 天回放）
     ===================================================================== */
  function timelineBounds() {
    const d = state.data;
    const items = d.timeline || [];
    const times = items.map((x) => Date.parse(x.at || "")).filter((t) => !isNaN(t));
    if (!times.length) return null;
    // 左端：最早时间的前一天；右端：max(最晚时间, 现在)
    const min = Math.min.apply(null, times);
    const max = Math.max(Math.max.apply(null, times), Date.now());
    return { min: min - 12 * 3600 * 1000, max: max + 6 * 3600 * 1000 };
  }

  function viewTimeline() {
    const d = state.data;
    const items = (d.timeline || []).slice().sort((a, b) => String(a.at).localeCompare(String(b.at)));
    const bounds = timelineBounds();
    if (!bounds || !items.length) {
      return '<div class="empty-state"><div class="es-ico">' + icon("clock", 24) + '</div><h3>还没有可回放的时间轴</h3><p>预置历史写入后这里会出现 21 天的时间轴。</p></div>';
    }
    const total = Math.max(1, bounds.max - bounds.min);
    const pos = (iso) => {
      const t = Date.parse(iso || "");
      if (isNaN(t)) return 0;
      return Math.max(0, Math.min(100, ((t - bounds.min) / total) * 100));
    };
    const cur = state.timelineCut; // 0..100，null = 全显示
    const cut = cur == null ? 100 : cur;
    const visible = items.filter((x) => pos(x.at) <= cut + 0.001);
    const hiddenCount = items.length - visible.length;
    const days = Math.round(total / 86400000);
    const fmtTick = (t) => {
      const dt = new Date(t);
      return String(dt.getMonth() + 1).padStart(2, "0") + "-" + String(dt.getDate()).padStart(2, "0");
    };
    const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => fmtTick(bounds.min + total * f));
    const firstDay = fmtTick(bounds.min), lastDay = fmtTick(bounds.max);
    const kindLabel = { fact: "写入事实", handoff: "交接包", private: "私有草稿", resolve: "裁决" };
    const kindIcon = { fact: "pen", handoff: "inbox", private: "lock", resolve: "scale" };
    // 三条泳道：事实/裁决在最上（贴着轨道），交接中间，私有最下；同泳道内按时间先后错开一点
    const laneOf = { fact: 0, resolve: 0, handoff: 1, private: 2 };
    const lastPos = {};
    const dots = visible.map((x, i) => {
      const p = pos(x.at);
      const ac = x.agent_id || "pm";
      const lane = laneOf[x.kind] == null ? 0 : laneOf[x.kind];
      // 同一泳道里太近的点（<1.2%）交替上下错 14px，避免重叠
      const key = lane + ":" + Math.round(p / 1.2);
      lastPos[key] = (lastPos[key] || 0) + 1;
      const jitter = ((lastPos[key] - 1) % 2) * 13;
      const top = 26 + lane * 28 - jitter;
      const clickAttr = x.kind === "fact" ? ' data-tl-fact="' + esc(x.fact_key || "") + '"'
        : x.kind === "handoff" ? ' data-tl-handoff="' + esc(x.id || "") + '"'
        : x.kind === "private" ? ' data-tl-private="' + esc(ac) + '"'
        : ' data-tl-resolve="1"';
      return '<button type="button" class="tl-dot tl-' + esc(x.kind) + ' agent-' + esc(ac) + '" style="left:' + p.toFixed(2) + '%;top:' + top + 'px" data-tl-idx="' + i + '"' + clickAttr + ' title="' + esc(fmtTime(x.at) + " · " + (kindLabel[x.kind] || x.kind) + " · " + (agentMeta(ac).name || ac) + " · " + x.label) + '">' +
        '<span class="tl-dot-ico">' + icon(kindIcon[x.kind] || "pen", 11) + "</span></button>";
    }).join("");

    // 列表（倒序，最新在前）
    const rows = visible.slice().reverse().map((x, ri) => {
      const ac = x.agent_id || "pm";
      const rowAttr = x.kind === "fact" ? ' data-tl-fact="' + esc(x.fact_key || "") + '"'
        : x.kind === "handoff" ? ' data-tl-handoff="' + esc(x.id || "") + '"'
        : x.kind === "private" ? ' data-tl-private="' + esc(ac) + '"'
        : ' data-tl-resolve="1"';
      return '<div class="tl-row agent-' + esc(ac) + '" role="button" tabindex="0"' + rowAttr + '>' +
        '<span class="tl-when">' + esc(fmtTime(x.at)) + "</span>" +
        '<span class="tl-kind">' + icon(kindIcon[x.kind] || "pen", 12) + esc(kindLabel[x.kind] || x.kind) + "</span>" +
        '<span class="tl-who"><i class="agent-dot" style="background:var(--' + esc(ac) + ')"></i>' + esc((agentMeta(ac).name || ac).replace(" Agent", "")) + "</span>" +
        '<span class="tl-label">' + esc(x.label) + "</span>" +
        (x.kind === "handoff" && x.to_agent ? '<span class="tl-to">→ ' + esc(AGENT_SHORT[x.to_agent] || x.to_agent) + "</span>" : "") +
        '<span class="pill ' + (x.preset ? "pill-preset" : "pill-live") + '">' + (x.preset ? "预置" : "现场") + "</span>" +
      "</div>";
    }).join("");

    return (
      '<div class="tl-wrap">' +
        '<div class="tl-head">' +
          '<div><h2>21 天记忆时间轴 <span class="muted" style="font-family:var(--sans);font-size:12.5px;font-weight:400">拖动滑块回放：三个 Agent 在什么时候写下了什么</span></h2>' +
            '<div class="tl-sub">' + esc(firstDay) + " → " + esc(lastDay) + " · 共 " + days + " 天 · " + items.length + " 条记忆事件（预置 " + items.filter((x) => x.preset).length + " · 现场 " + items.filter((x) => !x.preset).length + "）</div></div>" +
          '<div class="tl-play">' +
            '<button type="button" class="btn btn-secondary btn-sm" data-act="tl-play">' + icon("play", 12) + (state.tlPlaying ? "暂停" : "回放") + "</button>" +
            '<button type="button" class="btn btn-ghost btn-sm" data-act="tl-reset">' + icon("rotate", 13) + "回到全量</button>" +
          "</div>" +
        "</div>" +
        '<div class="tl-track-box">' +
          '<div class="tl-axis">' + ticks.map((t, i) => '<span>' + esc(t) + (i === ticks.length - 1 ? " · 现在" : "") + "</span>").join("") + "</div>" +
          '<div class="tl-track">' +
            '<div class="tl-rail"></div>' +
            '<div class="tl-rail-fill" style="width:' + cut + '%"></div>' +
            dots +
          "</div>" +
          '<input id="tl-slider" class="tl-slider" type="range" min="0" max="100" step="0.25" value="' + cut + '" aria-label="时间轴位置">' +
          '<div class="tl-range-hint"><span>' + esc(fmtDay(bounds.min)) + '</span><span>' + esc(fmtDay(bounds.max)) + "</span></div>" +
          '<div class="tl-status"><span class="pill pill-live">已显示 ' + visible.length + " / " + items.length + " 条</span>" +
            (hiddenCount ? '<span class="muted" style="font-size:12.5px">还有 ' + hiddenCount + " 条在未来，往右拖</span>" : '<span class="muted" style="font-size:12.5px">已到最新</span>') +
            '<span class="tl-legend">' +
              '<span><i class="agent-dot" style="background:var(--researcher)"></i>调研</span>' +
              '<span><i class="agent-dot" style="background:var(--pm)"></i>产品</span>' +
              '<span><i class="agent-dot" style="background:var(--writer)"></i>写作</span>' +
              '<span class="tl-legend-sep"></span>' +
              '<span>' + icon("pen", 11) + "事实</span>" +
              '<span>' + icon("inbox", 11) + "交接</span>" +
              '<span>' + icon("lock", 11) + "私有</span>" +
              '<span>' + icon("scale", 11) + "裁决</span>" +
            "</span>" +
          "</div>" +
        "</div>" +
        '<div class="tl-list">' + rows + "</div>" +
      "</div>"
    );
  }

  function bindTimeline() {
    const slider = $("#tl-slider");
    if (!slider) return;
    slider.addEventListener("input", () => {
      state.timelineCut = Number(slider.value);
      state.tlPlaying = false;
      render();
    });
  }

  /* =====================================================================
     视图 3 · 冲突裁决
     ===================================================================== */
  function claimBig(claim) {
    // 「3000」「8000」这类纯数字放大显示；其它说法原样
    return esc(claim);
  }

  function claimSide(claim, opts) {
    opts = opts || {};
    const meta = agentMeta(claim.agent_id);
    const st = opts.status; // 'winner' | 'loser' | null
    const cls = ["claim", "agent-" + (claim.agent_id || "pm")];
    if (st === "winner") cls.push("is-winner");
    if (st === "loser") cls.push("is-loser");
    return (
      '<div class="' + cls.join(" ") + '">' +
        (st === "winner" ? '<span class="claim-badge win">' + icon("check", 12) + "采信</span>" : st === "loser" ? '<span class="claim-badge lose">被取代</span>' : '<span class="claim-badge solo">说法 ' + (opts.idx + 1) + "</span>") +
        '<div class="claim-top">' +
          '<div class="claim-who">' +
            '<div class="claim-avatar agent-' + (claim.agent_id || "pm") + '">' + esc(meta.glyph || "?") + "</div>" +
            '<div><div class="name">' + esc(meta.name) + " · 提出</div>" +
            '<div class="meta">' + esc(claim.source || "未注明出处") + " · " + esc(fmtTime(claim.at)) + "</div></div>" +
          "</div>" +
        "</div>" +
        '<div class="claim-value-row"><div class="claim-value">' + claimBig(claim.claim) + "<small>元</small></div></div>" +
        '<div class="claim-rule"></div>' +
        '<div class="claim-quote">' + esc(opts.content || "") + "</div>" +
        (opts.evidence && opts.evidence.length
          ? '<div class="claim-evidence"><div class="claim-evidence-title">证据 / 旁证' +
            (st === "winner" ? " · 有出处、可复核" : st === "loser" ? " · 未形成书面纪要" : "") + "</div>" +
            opts.evidence.map((e) => {
              const ev = typeof e === "string" ? { text: e, warn: false } : e;
              return '<div class="ev-item' + (ev.warn ? " is-warn" : " is-ok") + '">' + icon(ev.warn ? "alert" : "check", 12) + "<span>" + esc(ev.text) + "</span></div>";
            }).join("") + "</div>"
          : "") +
        '<div class="claim-foot">' +
          '<span class="pill pill-' + (claim.agent_id || "pm") + '" style="background:var(--' + (claim.agent_id || "pm") + '-soft);color:var(--' + (claim.agent_id || "pm") + ');border-color:transparent">' + esc(claim.agent_id) + "</span>" +
          '<span class="pill pill-preset">' + (claim.agent_id === "researcher" ? "预置历史" : "现场写入") + "</span>" +
          '<button type="button" class="link-btn" data-conflict-detail="1">看原始记忆 →</button>' +
        "</div>" +
      "</div>"
    );
  }

  function viewConflict() {
    const d = state.data;
    const fk = currentConflictKey();
    const conf = currentConflict();
    const res = d.resolution;
    const caseCfg = d.conflict_case || {};

    if (!conf || !conf.claims || conf.claims.length < 2) {
      // 还没有冲突
      const nextBtn = d.step < 2
        ? '<button type="button" class="btn btn-accent btn-lg" data-act="conflict">' + (d.step === 0 ? "下一步：评审会报出新预算口径 →" : "下一步：评审会报出新预算口径 →") + "</button>"
        : "";
      return (
        '<div class="empty-state">' +
          '<div class="es-ico">' + icon("scale", 26) + "</div>" +
          "<h3>还没有待裁决的冲突</h3>" +
          "<p>冲突由 1 号协议层在写入时<b>自动检出</b>：同一 <span class=\"mono\">fact_key</span> 出现不同说法，两边说法和出处都会登记进账本。现在预置历史里预算只有一个口径（3000 元）。</p>" +
          "<p>" + (d.step >= 1 ? "写作 Agent 已接手交接包。下一步由评审会报出新口径（8000 元），这里会把两边说法并排摆出来让你裁。" : "推进入口：先完成交接，再由评审会报出新口径，这里会把两边并排摆出来让你裁。") + "</p>" +
          '<div style="margin-top:6px">' + nextBtn + "</div>" +
        "</div>"
      );
    }

    const resolved = !!conf.resolved;
    const claims = conf.claims;
    const claimsSorted = claims.map((c, i) => ({ c, i })).sort((a, b) => Number(b.c.claim) - Number(a.c.claim));
    // 并排：左边 3000（调研口径），右边 8000（评审会口径），按说法数值升序更符合「旧 → 新」的阅读
    const ordered = claims.map((c, i) => ({ c, i })).sort((a, b) => Number(a.c.claim) - Number(b.c.claim));
    const winnerIdx = resolved ? conf.resolved.winner_index : null;

    const contentOf = (c) => {
      const f = (d.facts || []).find((x) => x.fact_key === fk);
      if (c.claim === "3000") return "调研结论：小程序首期预算上限 3000 元，来自学生会创业基金（第 1 周访谈）。";
      if (c.claim === "8000") return "产品评审会拍板：首期预算调整为 8000 元（学生会追加 3000 + 赞助 2000），取代调研阶段的 3000 元上限。";
      return (f && f.claim) || c.claim;
    };
    const evidenceOf = (c) => {
      const list = (caseCfg.evidence && caseCfg.evidence[String(c.claim)]) || [];
      // 8000 这条里「尚未写入书面纪要」的旁证标成待核实（warn），其余算有出处
      return list.map((e) => ({ text: e, warn: String(c.claim) === "8000" && e.indexOf("书面") >= 0 }));
    };

    const banner = resolved
      ? '<div class="conflict-banner is-resolved">' +
          '<div><h2>' + icon("circleCheck", 20) + "已裁决：采纳「" + esc(conf.resolved.winner) + "」</h2>" +
          "<p>裁决人 <b>" + esc(RESOLVER_LABEL[conf.resolved.resolver] || conf.resolved.resolver) + "</b> · " + esc(fmtTime(conf.resolved.at)) + " · 理由：" + esc(conf.resolved.reason) + "</p></div>" +
          '<span class="pill pill-resolved">新记录标记 supersedes=' + esc(fk) + "</span>" +
        "</div>"
      : '<div class="conflict-banner">' +
          '<div><h2>' + icon("scale", 20) + '待裁决：fact_key = <span class="cm">' + esc(fk) + "</span> 有两种说法</h2>" +
          "<p>两边都保留在账本里，没有合并、没有删除。裁决前，检索同一件事会把<b>两种说法都搜出来</b>——这正是要现场处理的矛盾。</p></div>" +
          '<span class="pill pill-conflict">待裁决 · 2 条说法</span>' +
        "</div>";

    const cards =
      '<div class="claim-grid" style="position:relative">' +
        '<span class="vs-badge">VS</span>' +
        claimSide(ordered[0].c, {
          idx: ordered[0].i, content: contentOf(ordered[0].c), evidence: evidenceOf(ordered[0].c),
          status: resolved ? (winnerIdx === ordered[0].i ? "winner" : "loser") : null,
        }) +
        claimSide(ordered[1].c, {
          idx: ordered[1].i, content: contentOf(ordered[1].c), evidence: evidenceOf(ordered[1].c),
          status: resolved ? (winnerIdx === ordered[1].i ? "winner" : "loser") : null,
        }) +
      "</div>";

    // 裁决区 / 裁决结果
    let judgeHtml = "";
    if (!resolved) {
      const j = state.judge;
      const opts = (caseCfg.resolver_options || [{ id: "pm", name: "产品 Agent（裁决者）" }, { id: "human", name: "人（现场评委 / 队长）" }]);
      const hintMap = caseCfg.reason_hint || {};
      const hint = j.winner ? (hintMap[String(j.winner)] || "") : "";
      judgeHtml =
        '<div class="judge">' +
          "<h3>裁决 <span class=\"muted\" style=\"font-size:12.5px;font-weight:400;font-family:var(--sans)\">裁决结果会写成一条新记忆，旧说法不删、靠账本屏蔽</span></h3>" +
          '<div class="judge-row"><div class="judge-label">① 采信哪条说法</div>' +
            '<div class="pick-row">' +
              ordered.map((x) =>
                '<button type="button" class="pick-opt' + (j.winner === x.c.claim ? " is-on" : "") + '" data-pick-winner="' + esc(x.c.claim) + '"><span class="radio"></span>' + esc(x.c.claim) + " 元 · " + esc((agentMeta(x.c.agent_id).name)) + "</button>"
              ).join("") +
            "</div></div>" +
          '<div class="judge-row"><div class="judge-label">② 裁决人<small>产品 Agent 或人</small></div>' +
            '<div><select id="judge-resolver">' +
              opts.map((o) => '<option value="' + esc(o.id) + '"' + (j.resolver === o.id ? " selected" : "") + ">" + esc(o.name) + "</option>").join("") +
            "</select></div></div>" +
          '<div class="judge-row"><div class="judge-label">③ 裁决理由<small>必填，至少 4 个字</small></div>' +
            '<div style="display:flex;flex-direction:column;gap:7px">' +
              '<textarea id="judge-reason" placeholder="写下为什么采信这一边（会随裁决记录一起入库）">' + esc(j.reason) + "</textarea>" +
              (hint ? '<div><button type="button" class="chip-btn" data-fill-reason="' + esc(hint) + '">用参考理由填入</button></div>' : "") +
            "</div></div>" +
          '<div class="judge-actions">' +
            '<button type="button" class="btn btn-primary btn-lg' + (state.busy ? " is-busy" : "") + '" data-act="resolve"' + (state.busy ? " disabled" : "") + ">" + (state.busy ? "正在写回裁决" : "写下裁决（supersedes=" + esc(fk) + "）") + "</button>" +
            (j.error ? '<span class="judge-err">' + esc(j.error) + "</span>" : '<span class="muted" style="font-size:12.5px">写入是异步的：后端会轮询 MemoraX 到 status=success 才算数</span>') +
          "</div>" +
        "</div>";
    } else if (res) {
      judgeHtml =
        '<div class="verdict">' +
          '<div class="verdict-head">' + icon("circleCheck", 18) + "裁决记录已写回共享核心记忆</div>" +
          '<div class="verdict-body">采纳：<b>' + esc(res.winner_claim) + " 元</b>（原说法由 " + esc(agentMeta(res.winner_agent_id).name) + " 提出，出处 " + esc(res.winner_source || "—") + "）。理由：" + esc(res.reason) + "。</div>" +
          '<div class="verdict-meta">' +
            "<span>裁决人 <b>" + esc(RESOLVER_LABEL[res.resolver] || res.resolver) + "</b></span>" +
            "<span>时间 <b>" + esc(fmtTime(res.at)) + "</b></span>" +
            '<span>新记录标记 <span class="mono">supersedes=' + esc(res.supersedes) + "</span></span>" +
            '<span>task_id <span class="mono">' + esc(res.resolution_task_id || "—") + "</span></span>" +
          "</div>" +
        "</div>";
    }

    // 检索验证
    let verifyHtml = "";
    const ver = d.verification;
    if (ver && ver.open) {
      // 冲突挂起、还没裁决：同一问题现在就能搜出两种说法
      const q = ver.query;
      const now = ver.before || [];
      verifyHtml =
        '<div class="verify">' +
          '<div class="verify-head"><h3>检索验证 <span class="muted" style="font-size:12.5px;font-weight:400;font-family:var(--sans)">现在用同一问题 <span class="verify-q">' + esc(q) + "</span> 检索（只列 fact_key=" + esc(fk) + " 的记录）</span></h3>" +
            '<span class="pill pill-conflict">待裁决 · 两种说法都能搜到</span></div>' +
          '<div class="verify-col before" style="max-width:520px"><div class="verify-col-head"><span>裁决前（现在）</span><span>' + now.length + " 条</span></div><div class=\"verify-items\">" +
            (now.length ? now.map((h) => vItem(h, "old")).join("") : '<div class="v-empty">没有命中</div>') +
          "</div></div>" +
          '<div class="verify-note"><b>矛盾就在这：</b>同一件事、同一个问题，库里同时躺着两条互相打架的说法（3000 和 8000）。裁决之后这里会变成前后对比：旧说法被 1 号账本过滤掉，只剩裁决记录。</div>' +
        "</div>";
    } else if (ver) {
      const q = ver.query;
      const before = ver.before || [];
      const after = ver.after || [];
      verifyHtml =
        '<div class="verify">' +
          '<div class="verify-head"><h3>检索验证 <span class="muted" style="font-size:12.5px;font-weight:400;font-family:var(--sans)">同一问题 <span class="verify-q">' + esc(q) + "</span> 在裁决前后的命中（只列 fact_key=" + esc(fk) + " 的记录）</span></h3></div>" +
          '<div class="verify-cols">' +
            '<div class="verify-col before"><div class="verify-col-head"><span>裁决前</span><span>' + before.length + " 条</span></div><div class=\"verify-items\">" +
              (before.length ? before.map((h) => vItem(h, "old")).join("") : '<div class="v-empty">没有命中</div>') +
            "</div></div>" +
            '<div class="verify-arrow">→</div>' +
            '<div class="verify-col after"><div class="verify-col-head"><span>裁决后</span><span>' + after.length + " 条</span></div><div class=\"verify-items\">" +
              (after.length ? after.map((h) => vItem(h, "res")).join("") : '<div class="v-empty">没有命中</div>') +
            "</div></div>" +
          "</div>" +
          '<div class="verify-note"><b>看点是这个：</b>裁决前同一问题搜出两种说法；裁决后旧说法被 1 号账本过滤掉，只剩裁决记录这一条（它带着 <span class="mono">supersedes=' + esc(fk) + "</span>）。MemoraX 里旧记录没删，删不掉——是协议层在检索结果上做了屏蔽。</div>" +
        "</div>";
    } else {
      verifyHtml =
        '<div class="verify">' +
          '<div class="verify-head"><h3>检索验证 <span class="muted" style="font-size:12.5px;font-weight:400;font-family:var(--sans)">裁决后同一问题只会搜出一条（裁决记录）</span></h3>' +
            '<span class="pill pill-conflict">完成第 3 步裁决后自动生成对比</span></div>' +
          '<div class="verify-note">现在可以先在下面亲手搜一下：<b>同一条事实的两种说法都能被搜到</b>（因为 MemoraX 没有删除/更新接口，旧的还在库里）。</div>' +
        "</div>";
    }

    // 自由检索
    const sr = state.search;
    const searchHtml =
      '<div class="verify">' +
        '<div class="verify-head"><h3>亲手搜一下 <span class="muted" style="font-size:12.5px;font-weight:400;font-family:var(--sans)">调 MemoraX 检索接口（走 1 号 search_core，已过账本过滤）</span></h3></div>' +
        '<div class="search-row">' +
          '<input id="search-input" type="text" placeholder="比如：预算 8000 3000" value="' + esc(sr.query) + '" autocomplete="off">' +
          '<button type="button" class="btn btn-secondary" data-act="search"' + (sr.loading ? " disabled" : "") + ">检索</button>" +
        "</div>" +
        (sr.error ? '<div class="judge-err">' + esc(sr.error) + "</div>" : "") +
        (sr.result ? renderSearchResult(sr.result) : '<div class="verify-note">搜「预算 8000 3000」或「立项书 预算」试试。裁决前会同时搜出 3000 和 8000 两条；裁决后只剩裁决记录。</div>') +
      "</div>";

    let nextHtml = "";
    if (d.step === 3 && resolved) {
      nextHtml = '<div class="next-hint"><span><b>裁决已写回。</b> 下一步看结果怎么变：检索过滤、旧结论失效、立项书 v2 定稿。</span>' +
        '<button type="button" class="btn btn-accent" data-act="outcome">下一步：看结果怎么变 →</button></div>';
    }
    if (d.step === 4) {
      nextHtml = '<div class="next-hint"><span><b>验证完毕。</b> 回到记忆网络看裁决后的账本，或去引用溯源看 v2 定稿的出处链。</span>' +
        '<button type="button" class="btn btn-secondary btn-sm" data-toast-act="network">看记忆网络 →</button>' +
        '<button type="button" class="btn btn-secondary btn-sm" data-toast-act="provenance">看引用溯源 →</button></div>';
    }
    return '<div class="conflict-wrap">' + nextHtml + banner + cards + judgeHtml + verifyHtml + searchHtml + "</div>";
  }

  function vItem(h, kind) {
    const res = h.is_resolution;
    return (
      '<button type="button" class="v-item ' + (res ? "is-res" : "is-old") + '" data-ver-hit="1" data-claim="' + esc(h.claim || "") + '" data-text="' + esc(h.text || "") + '">' +
        '<span class="v-claim">' + esc(h.claim || "?") + "</span>" +
        '<span class="v-main"><b>' + esc(res ? "【裁决】" : (h.source || "未注明")) + "</b>" +
        "<span>" + esc(fmtTime(h.written_at || h.created_at)) + (res ? " · 新记录 supersedes" : " · 说法") + "</span></span>" +
        (res ? '<span class="pill pill-resolved">裁决记录</span>' : '<span class="pill pill-conflict">待裁决</span>') +
      "</button>"
    );
  }

  function renderSearchResult(r) {
    if (!r.hits || !r.hits.length) {
      return '<div class="search-results"><div class="search-empty">没有搜到相关记忆（q=' + esc(r.query) + "，命中 0 条）</div></div>";
    }
    const items = r.hits.map((h) => {
      const meta = [h.fact_key || "—", h.source || "未注明", h.agent_id || "—", fmtTime(h.written_at)].join(" · ");
      return (
        '<button type="button" class="search-hit' + (h.is_resolution ? " is-res" : "") + '" data-hit-fact="' + esc(h.fact_key || "") + '">' +
          (h.is_resolution ? '<span class="pill pill-resolved">裁决记录</span>' : h.preset ? '<span class="pill pill-preset">预置</span>' : '<span class="pill pill-live">现场</span>') +
          '<span class="sh-main"><b>' + esc(h.claim || h.text.slice(0, 40)) + '</b><span class="sh-meta">' + esc(meta) + "</span></span>" +
          '<span class="sh-arrow" aria-hidden="true">' + icon("chevronDown", 14) + "</span>" +
        "</button>"
      );
    }).join("");
    return '<div class="search-results"><div class="verify-note">命中 <b>' + r.count + "</b> 条：</div>" + items + "</div>";
  }

  function fillJudgeDefaults() {
    const d = state.data;
    const conf = currentConflict();
    if (!conf || conf.resolved) return;
    const j = state.judge;
    if (!j.resolver) {
      j.resolver = (d.conflict_case && d.conflict_case.default_resolver) || "pm";
      const sel = $("#judge-resolver");
      if (sel) sel.value = j.resolver;
    }
  }

  /* =====================================================================
     视图 3 · 引用溯源
     ===================================================================== */
  function viewProvenance() {
    const d = state.data;
    const concls = d.conclusions || [];
    const sev2 = { invalid: 0, stale: 1, valid: 2 };
    const live = concls.filter((c) => !c.preset).slice().sort((a, b) => (b.step - a.step) || (sev2[a.status] - sev2[b.status]));
    const sev = { invalid: 0, stale: 1, valid: 2 };
    const preset = concls.filter((c) => c.preset).slice().sort((a, b) => (sev[a.status] - sev[b.status]) || 0);
    const count = { valid: 0, stale: 0, invalid: 0 };
    concls.forEach((c) => { count[c.status] = (count[c.status] || 0) + 1; });
    const factsByKey = {};
    (d.facts || []).forEach((f) => { factsByKey[f.fact_key] = f; });
    const archived = d.archived || {};

    const backrefsOf = (fk) => concls.filter((c) => (c.cites || []).indexOf(fk) >= 0);

    function chainOf(c) {
      const rows = [];
      (c.cites || []).forEach((fk, i) => {
        const f = factsByKey[fk];
        const isResolved = f && f.status === "resolved";
        const isArchived = !!archived[fk];
        const conf = (d.conflicts && d.conflicts[fk]) || null;
        let memNode;
        if (!f && isArchived) {
          memNode = '<div class="chain-node node-old"><span class="cn-k">记忆 ' + (i + 1) + " · " + esc(fk) + '</span><span class="cn-v">已遗忘（软删除）</span><span class="cn-sub">' + esc((archived[fk] && archived[fk].reason) || "") + "</span></div>";
        } else if (!f) {
          memNode = '<div class="chain-node"><span class="cn-k">记忆 ' + (i + 1) + " · " + esc(fk) + '</span><span class="cn-v">未写入</span></div>';
        } else {
          const resFlag = isResolved ? " · 已裁决" : f.status === "conflict" ? " · 冲突中" : "";
          const claimText = isResolved
            ? "【裁决】采纳「" + f.claim + "」"
            : f.status === "conflict" && f.claims && f.claims.length
              ? "两种说法并存：" + f.claims.map((x) => x.claim).join(" / ")
              : f.claim;
          memNode =
            '<button type="button" class="chain-node node-memory' + (f.status === "conflict" ? " is-oldver" : "") + '" data-open-fact="' + esc(fk) + '">' +
              '<span class="cn-k">记忆 ' + (i + 1) + " · " + esc(fk) + "</span>" +
              '<span class="cn-v">' + esc(claimText) + "</span>" +
              '<span class="cn-sub">' + esc(f.source || "未注明") + " · " + esc(agentMeta(f.agent_id).name) + " · " + esc(fmtTime(f.written_at)) + (f.preset ? " · 预置" : " · 现场") + resFlag + "</span>" +
            "</button>";
        }
        const srcNode = f
          ? '<div class="chain-node node-source"><span class="cn-k">来源</span><span class="cn-v">' + esc(f.source || "未注明") + "</span>" +
            '<span class="cn-sub">' + esc(agentMeta(f.agent_id).name) + " 写入 · " + esc(fmtDay(f.written_at)) + "</span></div>"
          : "";
        let oldRow = "";
        if (conf && conf.claims && conf.claims.length >= 2) {
          oldRow = '<div class="chain-row" style="margin:2px 0 0 14px">' +
            '<span class="chain-frozen">' + (conf.resolved ? "被取代的旧说法" : "两种说法都在账本里（未裁决）") + "</span>" +
            conf.claims.map((x) => {
              const win = conf.resolved && String(x.claim) === String(conf.resolved.winner);
              const cls = conf.resolved ? (win ? "" : " is-superseded") : "";
              const tag = conf.resolved ? (win ? "采信" : "取代") : "说法";
              return '<span class="chain-node node-old' + cls + '" style="max-width:230px;padding:5px 9px">' +
                '<span class="cn-k">' + tag + " · " + esc(x.source || "未注明") + "</span>" +
                '<span class="cn-v">' + esc(x.claim) + "</span></span>";
            }).join("") + "</div>";
        }
        rows.push('<div class="chain-sub"><div class="chain-row">' + memNode + '<span class="chain-arrow">←</span>' + srcNode + "</div>" + oldRow + "</div>");
      });
      return rows.join("");
    }

    function card(c) {
      const meta = agentMeta(c.agent_id);
      const focused = state.focusConclusion === c.id;
      const cls = ["concl", "is-" + c.status, focused ? "is-focused" : ""].join(" ");
      const statusPill = c.status === "valid" ? '<span class="pill pill-valid">' + icon("check", 12) + '与当前记忆一致</span>'
        : c.status === "stale" ? '<span class="pill pill-stale">' + icon("alert", 12) + '需复核：依据的事实正在冲突中</span>'
        : '<span class="pill pill-invalid">' + icon("x", 12) + '失效：依据已被取代</span>';
      const badges = [];
      if (c.superseded_by) badges.push('<span class="pill pill-invalid">已被 v2 结论取代</span>');
      if (c.preset) badges.push('<span class="pill pill-preset">预置剧本</span>');
      else badges.push('<span class="pill pill-live">现场产生</span>');
      const cites = (c.cites || []).map((fk, i) => {
        const bad = (c.assumes && c.assumes[fk] != null) && c.status !== "valid";
        return '<button type="button" class="cite' + (bad ? " is-bad" : "") + '" data-open-fact="' + esc(fk) + '" title="出处：' + esc(fk) + '">' + (i + 1) + "</button>";
      }).join("");
      const notes = (c.notes || []).map((n) => {
        const k = c.status === "invalid" ? "bad" : c.status === "stale" ? "warn" : "ok";
        return '<div class="concl-note ' + k + '">' + icon(k === "ok" ? "check" : k === "warn" ? "alert" : "x", 13) + "<span>" + esc(n) + "</span></div>";
      }).join("");
      const refs = (c.cites || []).map((fk) => {
        const rb = backrefsOf(fk).filter((x) => x.id !== c.id);
        return '<div class="concl-backrefs"><span>记忆 <span class="mono">' + esc(fk) + "</span> 还被这些结论引用：</span>" +
          (rb.length ? rb.map((x) => '<button type="button" class="backref-chip" data-goto-concl="' + esc(x.id) + '">' + esc(agentMeta(x.agent_id).name) + (x.preset ? "（预置）" : "（现场）") + (x.status !== "valid" ? " · " + (x.status === "stale" ? "需复核" : "失效") : "") + "</button>").join("") : '<span class="muted">没有其它结论引用</span>') +
          "</div>";
      }).join("");
      return (
        '<article class="' + cls + '" data-concl="' + esc(c.id) + '">' +
          '<div class="concl-head">' +
            '<div class="concl-who agent-' + esc(c.agent_id) + '">' +
              '<span class="c-av">' + esc(meta.glyph || "?") + "</span>" +
              '<span class="c-name">' + esc(meta.name) + " 的结论</span>" +
              '<span class="c-time">' + esc(c.at ? fmtTime(c.at) : (c.preset ? "预置历史" : "")) + "</span>" +
              badges.join("") +
            "</div>" +
            '<div style="display:flex;align-items:center;gap:8px">' + statusPill +
              '<button type="button" class="btn btn-ghost btn-sm" data-toggle-concl="' + esc(c.id) + '">' + (focused ? "收起出处链 ↑" : "展开出处链 ↓") + "</button>" +
            "</div>" +
          "</div>" +
          '<div class="concl-text">' + esc(c.text) + (cites ? '<span style="white-space:nowrap"> ' + cites + "</span>" : "") + "</div>" +
          (notes ? '<div class="concl-notes">' + notes + "</div>" : "") +
          (focused
            ? '<div class="concl-chain-wrap">' +
                '<div class="chain-label">出处链：结论 ← 依据的记忆 ← 来源（点任意记忆节点看详情）</div>' +
                '<div class="chain" style="flex-direction:column;align-items:stretch">' + chainOf(c) + "</div>" +
                refs +
              "</div>"
            : '<div class="concl-chain-wrap"><div class="concl-backrefs"><span class="muted">引用了</span> ' + (c.cites || []).map((fk) => '<button type="button" class="backref-chip mono" data-open-fact="' + esc(fk) + '">' + esc(fk) + "</button>").join(" ") + '<span class="muted">· 点「展开出处链」看每条出处来自哪里</span></div></div>') +
        "</article>"
      );
    }

    const liveHtml = live.length
      ? '<div class="section-head" style="margin-top:2px"><h2>现场产生的结论</h2><span class="sub">' + live.length + " 条 · 2 号编排的输出，每条都带 cites</span></div>" +
        '<div class="prov-list">' + live.map(card).join("") + "</div>"
      : '<div class="empty-state" style="padding:26px 22px">' +
          '<div class="es-ico" style="background:var(--moss-soft);color:var(--moss);border-color:#b9d6c7">' + icon("quote", 24) + "</div>" +
          "<h3>还没有现场结论</h3>" +
          "<p>写作 Agent 接手交接包之后，会写下 2 条现场结论，每条都标出处；裁决之后还会写出 v2 定稿。先回到第 0 步开始演示。</p>" +
          (d.step === 0 ? '<button type="button" class="btn btn-primary" data-act="handoff">开始：交接给写作 Agent →</button>' : "") +
        "</div>";

    return (
      '<div class="prov-top">' +
        '<div class="prov-stats">' +
          '<span class="pill pill-valid">与当前记忆一致 ' + count.valid + "</span>" +
          '<span class="pill pill-stale">需复核 ' + count.stale + "</span>" +
          '<span class="pill pill-invalid">失效 ' + count.invalid + "</span>" +
          '<span class="pill pill-preset">预置 ' + preset.length + "</span>" +
          '<span class="pill pill-live">现场 ' + live.length + "</span>" +
        "</div>" +
        '<span class="muted" style="font-size:13px">每条结论都能点回它来自哪条记忆 —— 回答带出处，不是黑箱</span>' +
      "</div>" +
      liveHtml +
      '<div class="section-head" style="margin-top:18px"><h2>预置历史里的结论</h2><span class="sub">' + preset.length + " 条 · 来自预置剧本，评审会口径变化后会标出哪条受影响</span></div>" +
      '<div class="prov-list">' + preset.map(card).join("") + "</div>"
    );
  }

  /* =====================================================================
     右侧栏
     ===================================================================== */
  function renderInspector() {
    const d = state.data;
    const sm = d.summary;
    const conf = currentConflict();
    const res = d.resolution;
    const acts = d.agent_activity || {};

    // 卡片 1：当前阶段
    const stepDef = d.steps.find((x) => x.id === d.step) || d.steps[0];
    const rows = d.steps.map((s) => {
      const done = s.id < d.step || (s.id === 3 && conf && conf.resolved && d.step >= 3);
      const cur = s.id === d.step;
      return '<div class="stage-row ' + (done ? "is-done" : cur ? "is-cur" : "") + '"><span class="step-num" style="width:24px;height:24px;font-size:11px">' + (done ? icon("check", 12) : s.id) + "</span>" +
        '<span style="font-weight:' + (cur ? "700" : "500") + ';color:' + (done ? "var(--moss)" : cur ? "var(--ink)" : "var(--ink-3)") + '">' + esc(s.title) + "</span>" +
        '<span class="sr-k">' + (done ? "完成" : cur ? "进行中" : "待开始") + "</span></div>";
    }).join("");

    const stats = [
      { k: "共享核心事实", v: sm.facts_count, s: "预置 " + sm.preset_facts + " · 现场 " + sm.live_facts, cls: "" },
      { k: "未决冲突", v: sm.open_conflicts, s: sm.open_conflicts ? "等你裁决" : "没有挂起", cls: sm.open_conflicts ? "is-warn" : "" },
      { k: "已裁决冲突", v: sm.resolved_conflicts, s: sm.resolved_conflicts ? "已写回 supersedes" : "还没裁决", cls: sm.resolved_conflicts ? "is-good" : "" },
      { k: "已遗忘（软删除）", v: sm.archived_count, s: "账本 archived", cls: sm.archived_count ? "is-bad" : "" },
      { k: "交接包", v: (sm.preset_handoffs || 0) + (sm.live_handoffs || 0), s: "预置 " + sm.preset_handoffs + " · 现场 " + sm.live_handoffs, cls: "" },
      { k: "私有草稿", v: (sm.preset_private || 0) + (sm.live_private || 0), s: "预置 " + sm.preset_private + " · 现场 " + sm.live_private, cls: "" },
    ].map((x) =>
      '<div class="stat-box ' + x.cls + '"><div class="k">' + esc(x.k) + '</div><div class="v">' + esc(x.v) + '</div><div class="k" style="font-size:10.5px">' + esc(x.s) + "</div></div>"
    ).join("");

    // 卡片 2：Agent 写入统计
    const stageRows = AGENT_ORDER.map((aid) => {
      const a = acts[aid] || {};
      const total = Math.max(1, (a.written_preset || 0) + (a.written_live || 0));
      const livePct = Math.round(((a.written_live || 0) / total) * 100);
      return (
        '<div class="stage-row agent-' + aid + '"><span class="agent-dot" style="background:var(--' + aid + ')"></span>' +
          '<span style="min-width:52px;font-weight:600;font-size:12.5px">' + esc(AGENT_SHORT[aid]) + "</span>" +
          '<span class="sr-bar"><i style="width:' + Math.max(6, Math.round(total / 8 * 100)) + '%;opacity:.35"></i><i style="width:' + livePct + '%;position:relative;margin-top:-4px;background:var(--' + aid + ')"></i></span>' +
          '<span class="sr-v" title="预置 ' + (a.written_preset || 0) + ' 条 · 现场 ' + (a.written_live || 0) + ' 条">' + (a.written_preset || 0) + "</span>" +
          '<span class="sr-k" style="min-width:52px;text-align:right">现场 ' + (a.written_live || 0) + "</span></div>"
      );
    }).join("");

    // 卡片 3：交接包
    const handoffs = (d.handoffs || []).slice().sort((a, b) => String(b.at).localeCompare(String(a.at))).map((h) => {
      return (
        '<button type="button" class="handoff-mini-item" data-open-handoff="' + esc(h.id) + '">' +
          '<div class="hm-top"><span class="hm-route"><i class="agent-dot" style="background:var(--' + h.from_agent + ')"></i>' + esc(AGENT_SHORT[h.from_agent]) + ' <span class="muted" style="font-weight:400">→</span> <i class="agent-dot" style="background:var(--' + h.to_agent + ')"></i>' + esc(AGENT_SHORT[h.to_agent]) + "</span>" +
          '<span class="pill ' + (h.preset ? "pill-preset" : "pill-live") + '">' + (h.preset ? "预置" : "现场") + "</span></div>" +
          '<div class="hm-task">' + esc((h.packet && h.packet.task) || "点开看交接包") + "</div>" +
        "</button>"
      );
    }).join("");

    $("#inspector").innerHTML =
      '<div class="insp-card"><div class="insp-head"><h3>演示路径</h3><span class="sub">交接 → 冲突 → 裁决 → 结果</span></div><div class="insp-body"><div class="stage-list timeline-wrap">' + rows + "</div></div></div>" +
      '<div class="insp-card"><div class="insp-head"><h3>记忆账本</h3><span class="sub">1 号账本的只读视图</span></div><div class="insp-body"><div class="stat-grid">' + stats + "</div></div></div>" +
      '<div class="insp-card"><div class="insp-head"><h3>三个 Agent 各写了多少</h3><span class="sub">预置 + 现场</span></div><div class="insp-body"><div class="stage-list">' + stageRows + "</div>" +
        '<div class="muted" style="font-size:11.5px">条形深浅 = 现场写入占比；私有草稿在各自那一栏点开看。</div></div></div>' +
      '<div class="insp-card"><div class="insp-head"><h3>交接包</h3><span class="sub">' + (d.handoffs || []).length + " 份 · 点开看字段</span></div><div class=\"insp-body\"><div class=\"handoff-mini\">" + handoffs + "</div></div></div>";
  }

  /* =====================================================================
     抽屉（详情）
     ===================================================================== */
  function openDrawer(drawer) {
    state.drawer = drawer;
    renderDrawer();
  }
  function closeDrawer() {
    state.drawer = null;
    $("#drawer-backdrop").hidden = true;
    const old = $("#drawer");
    if (old) old.remove();
  }

  function renderDrawer() {
    const dr = state.drawer;
    const old = $("#drawer");
    if (old) old.remove();
    if (!dr || !state.data) { $("#drawer-backdrop").hidden = true; return; }
    const d = state.data;
    let html = "";
    if (dr.type === "fact" || dr.type === "conflict") {
      const fk = dr.key;
      const f = (d.facts || []).find((x) => x.fact_key === fk);
      const arch = (d.archived || {})[fk];
      const conf = (d.conflicts || {})[fk];
      html = factDrawer(fk, f, conf, arch, dr.agentHint);
    } else if (dr.type === "handoff") {
      html = handoffDrawer(dr.key);
    } else if (dr.type === "private") {
      html = privateDrawer(dr.key);
    } else if (dr.type === "conclusion") {
      html = conclusionDrawer(dr.key);
    }
    $("#drawer-backdrop").hidden = false;
    $("#drawer-backdrop").insertAdjacentHTML("afterend", '<aside id="drawer" class="drawer" role="dialog" aria-modal="true" tabindex="-1">' + html + "</aside>");
    const closeBtn = $("#drawer [data-close-drawer]");
    if (closeBtn && closeBtn.focus) closeBtn.focus({ preventScroll: true });
  }

  function permRows(kind, owner) {
    return AGENT_ORDER.map((a) => {
      let yes;
      if (kind === "core") yes = true;
      else if (kind === "private") yes = a === owner;
      else if (kind === "handoff") yes = a === owner; // owner = 接手方
      const you = state.viewpoint === a && state.viewpoint !== "all";
      return '<div class="d-perm-row ' + (yes ? "is-yes" : "is-no") + '">' +
        '<span><i class="agent-dot" style="background:var(--' + a + ')"></i> ' + esc(agentMeta(a).name) + "</span>" +
        '<span><span class="who ' + (yes ? "who-ok" : "who-no") + '">' + (yes ? "可读" : "不可读") + "</span>" + (you ? ' <span class="who who-you">当前视角</span>' : "") + "</span></div>";
    }).join("");
  }

  function factDrawer(fk, f, conf, arch, agentHint) {
    if (!f && !conf) return '<div class="drawer-head"><div><div class="dh-k">记忆</div><h2>' + esc(fk) + '</h2></div><button type="button" class="btn btn-ghost btn-sm" data-close-drawer="1" aria-label="关闭">' + icon("x", 16) + '</button></div><div class="drawer-body"><p class="muted">这条记忆当前不可见（已遗忘或未写入）。</p></div>';
    const owner = f ? f.agent_id : (conf && conf.claims && conf.claims[0] && conf.claims[0].agent_id);
    const status = conf && conf.resolved ? "已裁决" : (conf && conf.claims && conf.claims.length >= 2) ? "冲突中" : arch ? "已遗忘" : (f ? "生效中" : "不可见");
    const statusCls = status === "已裁决" ? "pill-resolved" : status === "冲突中" ? "pill-conflict" : status === "已遗忘" ? "pill-archived" : "pill-valid";
    const agent = owner || agentHint;
    const meta = agentMeta(agent);
    let claimsHtml = "";
    if (conf && conf.claims && conf.claims.length) {
      claimsHtml =
        '<div class="d-section"><div class="d-label">冲突账本 · ' + conf.claims.length + " 条说法" + (conf.resolved ? "（已裁决）" : "（待裁决）") + '</div><div class="d-claims">' +
        conf.claims.map((c, i) => {
          const win = conf.resolved && i === conf.resolved.winner_index;
          return '<div class="d-claim' + (win ? " is-winner" : "") + '">' +
            '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px"><span class="dc-v">' + esc(c.claim) + "</span>" + (conf.resolved ? '<span class="pill ' + (win ? "pill-resolved" : "pill-archived") + '">' + (win ? "采信" : "被取代") + "</span>" : '<span class="pill pill-conflict">待裁决</span>') + "</div>" +
            '<div class="dc-m">提出：' + esc(agentMeta(c.agent_id).name) + " · 出处：" + esc(c.source || "未注明") + " · " + esc(fmtTime(c.at)) + "</div>" +
            "</div>";
        }).join("") + "</div>" +
        (conf.resolved ? '<div class="muted" style="font-size:12.5px">裁决人：' + esc(RESOLVER_LABEL[conf.resolved.resolver] || conf.resolved.resolver) + " · " + esc(fmtTime(conf.resolved.at)) + " · 理由：" + esc(conf.resolved.reason) + "</div>" : "") +
        "</div>";
    }
    return (
      '<div class="drawer-head"><div><div class="dh-k">共享核心记忆 · fact_key</div><h2>' + esc(fk) + "</h2>" +
        '<div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap"><span class="pill ' + statusCls + '">' + status + "</span>" +
        '<span class="pill ' + (f && !f.preset ? "pill-live" : "pill-preset") + '">' + (f && !f.preset ? "现场写入" : "预置历史") + "</span>" +
        '<span class="pill pill-core">所有 Agent 可读</span></div></div>' +
        '<button type="button" class="btn btn-ghost btn-sm" data-close-drawer="1" aria-label="关闭">' + icon("x", 16) + '</button></div>' +
      '<div class="drawer-body">' +
        (f
          ? '<div class="d-section"><div class="d-label">当前可见的说法</div><div class="d-quote">' + esc(f.claim) + "</div></div>"
          : '<div class="d-section"><div class="d-label">当前状态</div><div class="d-quote">这条事实已被遗忘（软删除）：' + esc((arch && arch.reason) || "") + "</div></div>") +
        claimsHtml +
        '<div class="d-section"><div class="d-label">入库信息</div><dl class="d-kv">' +
          "<dt>写入者</dt><dd>" + (agent ? '<i class="agent-dot" style="background:var(--' + agent + ')"></i> ' + esc(meta.name) + "（" + esc(agent) + "）" : "—") + "</dd>" +
          "<dt>出处 source</dt><dd>" + esc((f && f.source) || "—") + "</dd>" +
          "<dt>写入时间</dt><dd>" + esc(f ? fmtTime(f.written_at) : "—") + "（" + esc(f ? fmtDay(f.written_at) : "—") + "）</dd>" +
          "<dt>来源标记</dt><dd class=\"mono\">" + esc(f ? (f.preset ? (f.origin || "preset:demo-history-v1") : "现场产生（无 origin）") : "—") + "</dd>" +
          "<dt>状态</dt><dd>" + esc(status) + (f && f.resolver ? " · 裁决人 " + esc(f.resolver) : "") + "</dd>" +
          (f && f.reason ? "<dt>裁决理由</dt><dd>" + esc(f.reason) + "</dd>" : "") +
          (arch ? "<dt>遗忘原因</dt><dd>" + esc(arch.reason || "—") + " · " + esc(fmtTime(arch.at)) + "</dd>" : "") +
        "</dl></div>" +
        '<div class="d-section"><div class="d-label">谁能读（多主体权限）</div><div class="d-perm">' + permRows("core", agent) + "</div></div>" +
        (function () {
          const refs = (state.data.conclusions || []).filter((c) => (c.cites || []).indexOf(fk) >= 0);
          if (!refs.length) return "";
          return '<div class="d-section"><div class="d-label">被哪些结论引用（反向溯源）</div><div style="display:flex;flex-direction:column;gap:5px">' +
            refs.map((c) => {
              const stLabel = c.status === "valid" ? "一致" : c.status === "stale" ? "需复核" : "失效";
              const stCls = c.status === "valid" ? "pill-valid" : c.status === "stale" ? "pill-stale" : "pill-invalid";
              return '<button type="button" class="handoff-mini-item" data-goto-concl="' + esc(c.id) + '" data-close-drawer="1">' +
                '<span class="hm-route" style="font-size:12.5px;font-weight:600">' + esc(agentMeta(c.agent_id).name) + " 的结论 " +
                '<span class="pill ' + stCls + '">' + stLabel + "</span></span>" +
                '<span class="hm-task">' + esc(c.text.slice(0, 42)) + "…</span></button>";
            }).join("") +
            "</div></div>";
        })() +
      "</div>"
    );
  }

  function handoffDrawer(id) {
    const d = state.data;
    const h = (d.handoffs || []).find((x) => x.id === id);
    if (!h) return "";
    const p = h.packet || {};
    // 压缩摘要的量化：7 个固定字段、正文字数、引用条数；协议要求「3–5 条核心记忆」
    const pktText = [p.task, p.dont_repeat].concat(p.confirmed_facts || [], p.key_decisions || [], p.open_questions || [], p.next_steps || []).filter(Boolean).join("");
    const factsN = (p.confirmed_facts || []).length;
    const citesN = (h.cites || []).length;
    const rawLen = String(h.text || "").length;
    const compactRow = h.packet
      ? '<div class="d-stats">' +
          '<div class="d-stat"><b>' + factsN + '</b><span>已确认事实（协议 3–5 条）' + (factsN >= 3 && factsN <= 5 ? " " + icon("check", 11) : "") + "</span></div>" +
          '<div class="d-stat"><b>' + citesN + "</b><span>引用记忆</span></div>" +
          '<div class="d-stat"><b>' + pktText.length + '</b><span>摘要字数</span></div>' +
          '<div class="d-stat"><b>' + rawLen + '</b><span>入库正文（含字段名）</span></div>' +
        "</div>"
      : "";
    const list = (v) => Array.isArray(v) ? '<ol style="margin:0;padding-left:18px;display:flex;flex-direction:column;gap:4px">' + v.map((x) => "<li>" + esc(x) + "</li>").join("") + "</ol>" : esc(v || "无");
    const factsMap = {};
    (d.facts || []).forEach((f) => { factsMap[f.fact_key] = f; });
    const cites = (h.cites || []).map((fk) => {
      const f = factsMap[fk];
      const claim = f ? f.claim : "未写入";
      return '<button type="button" class="cite-chip" data-open-fact="' + esc(fk) + '">' +
        '<span class="cc-k">' + esc(fk) + "</span>" +
        '<span class="cc-v">' + esc(claim) + "</span>" +
        (f && f.status === "resolved" ? '<span class="cc-flag">已裁决</span>' : "") +
      "</button>";
    }).join("") || '<span class="muted">—</span>';
    return (
      '<div class="drawer-head"><div><div class="dh-k">交接包 · ' + (h.preset ? "预置历史" : "现场产生") + "</div><h2>" + esc(agentMeta(h.from_agent).name) + " → " + esc(agentMeta(h.to_agent).name) + "</h2>" +
        '<div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap"><span class="pill pill-handoff">仅接手方可读</span><span class="pill ' + (h.preset ? "pill-preset" : "pill-live") + '">' + (h.preset ? "预置" : "现场") + "</span>" +
        (h.at ? '<span class="muted" style="font-size:12px;padding-top:2px">' + esc(fmtTime(h.at)) + "</span>" : "") + "</div></div>" +
        '<button type="button" class="btn btn-ghost btn-sm" data-close-drawer="1" aria-label="关闭">' + icon("x", 16) + '</button></div>' +
      '<div class="drawer-body">' +
        (h.memory_id ? '<div class="d-id-row"><span class="d-label">MemoraX 记忆 id</span><span class="mono d-id">' + esc(h.memory_id) + "</span></div>" : "") +
        compactRow +
        (h.packet
          ? '<div class="d-section"><div class="d-label">任务</div><div class="d-quote">' + esc(p.task) + "</div></div>" +
            '<div class="d-section"><div class="d-label">已确认事实</div><div style="font-size:13.5px">' + list(p.confirmed_facts) + "</div></div>" +
            '<div class="d-section"><div class="d-label">关键决策及理由</div><div style="font-size:13.5px">' + list(p.key_decisions) + "</div></div>" +
            '<div class="d-section"><div class="d-label">未决问题</div><div style="font-size:13.5px">' + list(p.open_questions) + "</div></div>" +
            '<div class="d-section"><div class="d-label">下一步</div><div style="font-size:13.5px">' + list(p.next_steps) + "</div></div>" +
            '<div class="d-section"><div class="d-label">不要重复做</div><div class="d-quote" style="border-left-color:var(--amber)">' + esc(p.dont_repeat) + "</div></div>"
          : '<div class="d-section"><div class="d-label">交接包正文（压缩摘要，无原文复制）</div><div class="d-quote" style="white-space:pre-wrap">' + esc(h.text) + "</div></div>") +
        '<div class="d-section"><div class="d-label">引用了哪几条记忆（cited_memory_ids）</div><div class="d-handoff-cite"><div>' + cites + "</div></div></div>" +
        '<div class="d-section"><div class="d-label">谁能读</div><div class="d-perm">' + permRows("handoff", h.to_agent) + "</div></div>" +
      "</div>"
    );
  }

  function privateDrawer(aid) {
    const d = state.data;
    const priv = (d.private && d.private[aid]) || { items: [] };
    const meta = agentMeta(aid);
    const items = priv.items.map((it) =>
      '<div class="d-section"><div class="d-quote" style="border-left-color:var(--plum)">' + esc(it.text) + "</div>" +
      '<div class="muted" style="font-size:12px">' + esc(fmtTime(it.written_at)) + " · " + (it.preset ? "预置" : "现场") + (it.id ? " · id " + esc(it.id) : "") + "</div></div>"
    ).join("") || '<div class="muted">还没有私有草稿</div>';
    return (
      '<div class="drawer-head"><div><div class="dh-k">私有专项记忆</div><h2>' + icon("lock", 18) + " " + esc(meta.name) + " 的草稿</h2>" +
        '<div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap"><span class="pill pill-private">user_id = t7-private-' + esc(aid) + '</span><span class="pill pill-archived">仅本人可读</span></div></div>' +
        '<button type="button" class="btn btn-ghost btn-sm" data-close-drawer="1" aria-label="关闭">' + icon("x", 16) + '</button></div>' +
      '<div class="drawer-body">' + items +
        '<div class="d-section"><div class="d-label">谁能读</div><div class="d-perm">' + permRows("private", aid) + "</div></div>" +
        '<div class="muted" style="font-size:12.5px">私有草稿不能直接进共享核心记忆：要变成正式结论，必须带出处和理由重新写进共享域。</div>' +
      "</div>"
    );
  }

  function conclusionDrawer(id) {
    const d = state.data;
    const c = (d.conclusions || []).find((x) => x.id === id);
    if (!c) return "";
    return (
      '<div class="drawer-head"><div><div class="dh-k">2 号输出契约 · 结论</div><h2>' + esc(c.id) + "</h2></div>" +
        '<button type="button" class="btn btn-ghost btn-sm" data-close-drawer="1" aria-label="关闭">' + icon("x", 16) + '</button></div>' +
      '<div class="drawer-body">' +
        '<div class="d-section"><div class="d-label">结论</div><div class="d-quote">' + esc(c.text) + "</div></div>" +
        '<div class="d-section"><div class="d-label">引用 / 假设</div><dl class="d-kv"><dt>cites</dt><dd class="mono">' + esc((c.cites || []).join(", ")) + '</dd><dt>assumes</dt><dd class="mono">' + esc(JSON.stringify(c.assumes || {})) + '</dd><dt>状态</dt><dd>' + esc(c.status) + "</dd></dl></div>" +
        (c.notes || []).map((n) => '<div class="concl-note ' + (c.status === "invalid" ? "bad" : c.status === "stale" ? "warn" : "ok") + '">' + esc(n) + "</div>").join("") +
      "</div>"
    );
  }

  /* =====================================================================
     弹窗
     ===================================================================== */
  function openModal(html) {
    const root = $("#modal-root");
    root.hidden = false;
    root.innerHTML = '<div class="modal-backdrop" data-close-modal="1"><div class="modal" role="dialog" aria-modal="true">' + html + "</div></div>";
    const btn = root.querySelector(".modal-actions button");
    if (btn && btn.focus) btn.focus({ preventScroll: true });
  }
  function closeModal() {
    const root = $("#modal-root");
    root.hidden = true;
    root.innerHTML = "";
  }

  function showDeclareModal() {
    const d = state.data;
    const sm = d.summary;
    openModal(
      "<h2>数据声明</h2>" +
      '<div class="note"><b>预置历史（演示剧本数据）</b><br>21 天历史里的 16 条共享事实、2 份交接包、4 条私有草稿来自 <span class="mono">scripts/seed_history.py</span> 的预置剧本，每条带 <span class="mono">origin=preset:demo-history-v1</span>，在账本 seeded 段逐条记账，页面上标「预置」。<b>不是真实调研，也不是真实用户反馈。</b></div>' +
      '<div class="note"><b>现场产生</b><br>交接、评审会报出 8000 元、裁决、v2 定稿这几步走的是 1 号 MemoryStore 的写入接口（write_handoff / write_core / resolve_conflict / forget），不带 origin，页面上标「现场」。每次写入都会等异步任务到 <span class="mono">status=success</span> 才返回。</div>' +
      '<div class="note"><b>当前运行模式</b><br>' + (d.mode === "live"
        ? "真实服务：写入和检索调用真实 MemoraX（<span class=\"mono\">" + esc(d.app_id || "") + "</span>），不能重置（MemoraX 没有删除接口）。"
        : "离线演示：没有 .env / Key，用 1 号 <span class=\"mono\">src/fake_memorax.py</span> 假服务走真实代码路径，数据在 <span class=\"mono\">conflict_ledger.web.json</span> 临时账本里，重置会删掉重灌。") + "</div>" +
      '<div class="note"><b>边界（分工.md）</b><br>冲突检测与裁决逻辑归 1 号（<span class="mono">write_core</span> 自动检出、<span class="mono">resolve_conflict</span> 写回 supersedes、账本过滤）；本页只做三件事：把记忆画出来、把两边说法并排摆出来、把结论的出处链展开给人看。</div>' +
      '<p class="muted" style="font-size:12.5px">当前账本：核心事实 ' + sm.facts_count + " 条（预置 " + sm.preset_facts + " · 现场 " + sm.live_facts + "），未决冲突 " + sm.open_conflicts + "，已裁决 " + sm.resolved_conflicts + "，已遗忘 " + sm.archived_count + "，容量 " + sm.facts_count + "/" + sm.capacity + "。</p>" +
      '<div class="modal-actions"><button type="button" class="btn btn-primary" data-close-modal="1">知道了</button></div>'
    );
  }

  function showResetModal() {
    const d = state.data;
    if (d.mode === "live") {
      openModal(
        "<h2>真实模式不能重置</h2>" +
        "<p>MemoraX 没有删除接口：已经写进真实服务的记忆删不掉，所以这里不提供重置。</p>" +
        '<div class="note">要重演，可以换一个 <span class="mono">app_id</span> / 换一个账本重启服务；或者改用离线演示模式（<span class="mono">python webapp/server.py --offline</span>）。</div>' +
        '<div class="modal-actions"><button type="button" class="btn btn-primary" data-close-modal="1">知道了</button></div>'
      );
      return;
    }
    openModal(
      "<h2>重置演示？</h2>" +
      "<p>会删掉离线演示的临时账本和现场状态，按预置历史重新灌 16 + 2 + 4 条，回到第 0 步。演示路径要重新走一遍。</p>" +
      '<div class="note">只影响本机的 <span class="mono">conflict_ledger.web.json</span> 与 <span class="mono">conflict_ledger.web.snapshot.json</span>，不碰 <span class="mono">conflict_ledger.json</span>（演示数据）。</div>' +
      '<div class="modal-actions"><button type="button" class="btn btn-secondary" data-close-modal="1">取消</button>' +
      '<button type="button" class="btn btn-danger" data-confirm-reset="1">确认重置</button></div>'
    );
  }

  function toast(msg, kind, action) {
    const root = $("#toast-root");
    // 新 toast 顶掉旧的，免得叠成一摞挡视线
    while (root.firstChild) root.removeChild(root.firstChild);
    const el = document.createElement("div");
    el.className = "toast " + (kind === "err" ? "is-err" : kind === "ok" ? "is-ok" : "");
    el.innerHTML = '<span class="t-dot"></span><span>' + esc(msg) + "</span>" +
      (action ? '<button type="button" class="toast-act" data-toast-act="' + esc(action.view) + '">' + esc(action.label) + "</button>" : "");
    root.appendChild(el);
    const dismiss = () => { el.style.opacity = "0"; el.style.transition = "opacity .3s"; setTimeout(() => el.remove(), 320); };
    setTimeout(dismiss, kind === "err" ? 5200 : 3600);
  }

  /* =====================================================================
     动作
     ===================================================================== */
  function setBusy(b) {
    state.busy = b;
    $$("button[data-act]").forEach((btn) => {
      if (["handoff", "conflict", "outcome", "resolve", "reset", "auto"].indexOf(btn.dataset.act) >= 0) {
        btn.disabled = b;
        if (b && btn.dataset.act === btn.dataset.acting) btn.classList.add("is-busy");
      }
    });
  }

  async function doStep(action, trigger) {
    if (state.busy) return;
    state.busy = true;
    if (trigger) { trigger.classList.add("is-busy"); trigger.disabled = true; }
    try {
      const r = await api("POST", "/api/demo/step", { action });
      state.busy = false;
      state.timelineCut = 100;
      applyState(r.state);
      if (action === "handoff") toast("交接完成：pm → writer 的交接包已写入", "ok");
      if (action === "conflict") toast("自动检出冲突：budget 出现 3000 / 8000 两种说法", "ok", { label: "去看看 →", view: "conflict" });
      if (action === "outcome") toast("结果已更新：v2 定稿写入，旧结论失效", "ok", { label: "看引用溯源 →", view: "provenance" });
    } catch (e) {
      state.busy = false;
      if (trigger) trigger.disabled = false;
      toast(e.message + (e.hint ? "（" + e.hint + "）" : ""), "err");
      render();
    }
  }

  async function doResolve() {
    if (state.busy) return;
    const j = state.judge;
    if (!j.winner) { j.error = "请先选择采信哪条说法"; render(); return; }
    const reason = (j.reason || "").trim();
    const resolverEl = $("#judge-resolver");
    j.resolver = (resolverEl && resolverEl.value) || j.resolver || "pm";
    if (reason.length < 4) { j.error = "请写下裁决理由（至少 4 个字）"; render(); return; }
    j.error = "";
    state.busy = true;
    render();
    try {
      const r = await api("POST", "/api/conflict/resolve", {
        fact_key: currentConflictKey(), winner_claim: j.winner, resolver: j.resolver, reason,
      });
      state.busy = false;
      state.timelineCut = 100;
      applyState(r.state);
      state.judge.winner = j.winner;
      toast("裁决已写回：supersedes=" + currentConflictKey() + "，旧说法检索时被屏蔽", "ok");
    } catch (e) {
      state.busy = false;
      j.error = e.message + (e.hint ? "（" + e.hint + "）" : "");
      render();
      toast(e.message, "err");
    }
  }

  async function doReset() {
    closeModal();
    if (state.busy) return;
    state.busy = true;
    try {
      const r = await api("POST", "/api/demo/reset", {});
      state.busy = false;
      applyState(r.state, { reset: true });
      toast("已重置：临时账本按预置历史重灌，回到第 0 步", "ok");
    } catch (e) {
      state.busy = false;
      toast(e.message + (e.hint ? "（" + e.hint + "）" : ""), "err");
    }
  }

  async function doSearch() {
    const input = $("#search-input");
    const q = (input ? input.value : state.search.query || "").trim();
    state.search.query = q;
    if (!q) { state.search.error = "先输入要检索的问题"; render(); return; }
    state.search.error = "";
    state.search.loading = true;
    render();
    try {
      const r = await api("POST", "/api/search", { query: q, top_k: 8 });
      state.search.loading = false;
      state.search.result = r;
      render();
    } catch (e) {
      state.search.loading = false;
      state.search.error = e.message;
      render();
    }
  }

  function sleep(ms) { return new Promise((res) => setTimeout(res, ms)); }

  let tlTimer = null;
  function stopTimeline() {
    if (tlTimer) { clearInterval(tlTimer); tlTimer = null; }
    state.tlPlaying = false;
  }
  function toggleTimeline() {
    if (state.tlPlaying) { stopTimeline(); render(); return; }
    state.tlPlaying = true;
    if (state.timelineCut == null || state.timelineCut >= 99.5) state.timelineCut = 0;
    render();
    tlTimer = setInterval(() => {
      state.timelineCut = Math.min(100, (state.timelineCut || 0) + 1.2);
      if (state.timelineCut >= 100) { stopTimeline(); }
      // 只重画视图区，避免整页抖动
      const host = $("#view");
      if (host && state.view === "timeline") { host.innerHTML = viewTimeline(); bindTimeline(); }
      else { stopTimeline(); render(); }
    }, 90);
  }

  async function doAuto() {
    // 自动演示：从当前步骤一路跑到结果变化（每步之间留停顿，让人看清变化）
    if (state.busy) return;
    state.auto = true;
    render();
    try {
      const cur = () => state.data.step;
      if (cur() === 0) {
        await doStep("handoff");
        await sleep(1100);
      }
      if (cur() === 1) {
        await doStep("conflict");
        await sleep(500);
        state.view = "conflict";   // 冲突一出现就切过去看两边并排
        render();
        await sleep(1400);
      }
      if (cur() === 2) {
        const conf = currentConflict();
        const claims = (conf && conf.claims) || [];
        // 默认采信评审会的新口径（8000）；没有就取第一条
        const pick = claims.find((c) => String(c.claim) === "8000") || claims[0];
        const winner = pick ? pick.claim : null;
        const caseCfg = state.data.conflict_case || {};
        state.judge.winner = winner;
        state.judge.resolver = caseCfg.default_resolver || "pm";
        state.judge.reason = (caseCfg.reason_hint && caseCfg.reason_hint[String(winner)]) || "以评审会决议为准。";
        state.judge.error = "";
        state.view = "conflict";
        render();
        await sleep(1600);
        await doResolve();          // 内部会重新渲染并推进到第 3 步
        await sleep(1000);
      }
      if (cur() === 3) {
        state.view = "conflict";
        render();
        await sleep(600);
        await doStep("outcome");
        await sleep(500);
        state.view = "network";     // 结果变化落在记忆网络：看芯片/结论/统计怎么变
        render();
        await sleep(700);
      }
    } finally {
      state.auto = false;
      render();
    }
  }

  async function runAction(act, trigger) {
    if (act === "handoff" || act === "conflict" || act === "outcome") return doStep(act, trigger);
    if (act === "resolve") return doResolve();
    if (act === "reset") return showResetModal();
    if (act === "auto") return doAuto();
    if (act === "goto-conflict") { state.view = "conflict"; render(); return; }
    if (act === "search") return doSearch();
    if (act === "tl-reset") { stopTimeline(); state.timelineCut = 100; render(); return; }
    if (act === "tl-play") return toggleTimeline();
  }

  /* =====================================================================
     事件绑定
     ===================================================================== */
  document.addEventListener("click", (ev) => {
    const t = ev.target;
    const closest = (sel) => (t.closest ? t.closest(sel) : null);

    // 弹窗：点遮罩空白处、点关闭按钮才关；点弹窗内容不关
    const backdrop = closest(".modal-backdrop");
    if (backdrop && t === backdrop) { closeModal(); return; }
    const closeBtn = closest("button[data-close-modal], .modal [data-close-modal]");
    if (closeBtn && closeBtn.tagName === "BUTTON") { closeModal(); return; }
    const confirmReset = closest("[data-confirm-reset]");
    if (confirmReset) { ev.preventDefault(); doReset(); return; }

    const actBtn = closest("[data-act]");
    if (actBtn) { ev.preventDefault(); runAction(actBtn.dataset.act, actBtn); return; }

    const tab = closest(".tab");
    if (tab) { stopTimeline(); state.view = tab.dataset.view; render(); return; }

    const toastAct = closest("[data-toast-act]");
    if (toastAct) {
      state.view = toastAct.dataset.toastAct;
      const tEl = toastAct.closest(".toast");
      if (tEl) tEl.remove();
      render();
      return;
    }

    const vp = closest("[data-vp]");
    if (vp) { state.viewpoint = vp.dataset.vp; render(); return; }

    const stepBtn = closest(".step");
    if (stepBtn && stepBtn.classList.contains("is-clickable")) {
      const id = Number(stepBtn.dataset.step);
      const d = state.data;
      // 点已完成的步骤：跳到对应最相关的视图
      if (id === 2 || id === 3) state.view = "conflict";
      else if (id === 4) state.view = "provenance";
      else state.view = "network";
      render();
      return;
    }

    const pick = closest("[data-pick-winner]");
    if (pick) {
      state.judge.winner = pick.dataset.pickWinner;
      state.judge.error = "";
      const j = state.judge;
      if (j.winner && (state.data.conflict_case && state.data.conflict_case.reason_hint)) {
        // 没填过理由时，顺手把参考理由带上，现场可改
        if (!j.reason.trim()) j.reason = state.data.conflict_case.reason_hint[String(j.winner)] || "";
      }
      render();
      return;
    }

    const fillReason = closest("[data-fill-reason]");
    if (fillReason) {
      state.judge.reason = fillReason.dataset.fillReason;
      state.judge.error = "";
      render();
      return;
    }

    const chip = closest("[data-fact]");
    if (chip) {
      const fk = chip.dataset.fact, aid = chip.dataset.agent;
      if (state.focusFact === fk && state.drawer && state.drawer.type === "fact" && state.drawer.key === fk) {
        state.focusFact = null; closeDrawer(); render(); return;
      }
      state.focusFact = fk;
      render();
      openDrawer({ type: "fact", key: fk, agentHint: aid });
      requestAnimationFrame(drawNetLines);
      return;
    }

    const openFact = closest("[data-open-fact]");
    if (openFact) { openDrawer({ type: "fact", key: openFact.dataset.openFact }); return; }

    const conflictDetail = closest("[data-conflict-detail]");
    if (conflictDetail) { openDrawer({ type: "fact", key: currentConflictKey(), agentHint: "researcher" }); return; }

    const verHit = closest("[data-ver-hit]");
    if (verHit) {
      openDrawer({ type: "fact", key: currentConflictKey(), agentHint: verHit.dataset.claim === "8000" ? "pm" : "researcher" });
      return;
    }

    const hitFact = closest("[data-hit-fact]");
    if (hitFact) {
      const fk = hitFact.dataset.hitFact;
      const f = (state.data.facts || []).find((x) => x.fact_key === fk);
      openDrawer({ type: "fact", key: fk, agentHint: f ? f.agent_id : null });
      return;
    }

    const priv = closest("[data-private]");
    if (priv) {
      const aid = priv.dataset.private;
      if (state.viewpoint !== "all" && state.viewpoint !== aid) {
        toast(agentMeta(aid).name + " 的私有域 user_id 是 t7-private-" + aid + "，当前视角（" + AGENT_SHORT[state.viewpoint] + "）读不到", "err");
        return;
      }
      openDrawer({ type: "private", key: aid });
      return;
    }

    const hoff = closest("[data-open-handoff]");
    if (hoff) { openDrawer({ type: "handoff", key: hoff.dataset.openHandoff }); return; }

    const netTag = closest("[data-handoff]");
    if (netTag) { openDrawer({ type: "handoff", key: netTag.dataset.handoff }); return; }

    // 网络图里弧线上的「冲突」小标：直接跳到冲突裁决页
    const confTag = closest("[data-conflict-tag]");
    if (confTag) { state.view = "conflict"; render(); return; }

    // 时间轴：点圆点或行 → 打开对应记忆详情
    const tlFact = closest("[data-tl-fact]");
    if (tlFact) { openDrawer({ type: "fact", key: tlFact.dataset.tlFact }); return; }
    const tlHandoff = closest("[data-tl-handoff]");
    if (tlHandoff) { openDrawer({ type: "handoff", key: tlHandoff.dataset.tlHandoff }); return; }
    const tlPrivate = closest("[data-tl-private]");
    if (tlPrivate) { openDrawer({ type: "private", key: tlPrivate.dataset.tlPrivate }); return; }
    const tlResolve = closest("[data-tl-resolve]");
    if (tlResolve) { state.view = "conflict"; render(); return; }

    const toggleC = closest("[data-toggle-concl]");
    if (toggleC) {
      const id = toggleC.dataset.toggleConcl;
      state.focusConclusion = state.focusConclusion === id ? null : id;
      render();
      if (state.focusConclusion) {
        const el = $('#view [data-concl="' + CSS.escape(id) + '"]');
        if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
      return;
    }

    const gotoConcl = closest("[data-goto-concl]");
    if (gotoConcl) {
      state.focusConclusion = gotoConcl.dataset.gotoConcl;
      if (state.drawer) { state.drawer = null; closeDrawer(); }
      if (state.view !== "provenance") state.view = "provenance";
      render();
      const el = $('#view [data-concl="' + CSS.escape(state.focusConclusion) + '"]');
      if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
      return;
    }

    const closeDr = closest("[data-close-drawer]");
    if (closeDr) { state.focusFact = null; closeDrawer(); render(); return; }
    if (t && t.id === "drawer-backdrop") { state.focusFact = null; closeDrawer(); render(); return; }

    // 顶栏按钮里现在有 SVG 图标，点到的可能是子元素 → 用 closest 找按钮本身
    if (closest("#btn-declare")) { showDeclareModal(); return; }
    if (closest("#btn-theme")) { toggleMotion(); return; }
    if (closest("#btn-reset")) { showResetModal(); return; }
  });

  document.addEventListener("input", (ev) => {
    const t = ev.target;
    if (t && t.id === "judge-reason") {
      state.judge.reason = t.value;
      state.judge.error = "";
    }
    if (t && t.id === "search-input") state.search.query = t.value;
  });

  document.addEventListener("change", (ev) => {
    const t = ev.target;
    if (t && t.id === "judge-resolver") state.judge.resolver = t.value;
  });

  document.addEventListener("keydown", (ev) => {
    const t = ev.target;
    if (ev.key === "Enter" && t && t.id === "search-input") { ev.preventDefault(); doSearch(); }
    if (ev.key === "Escape") {
      if (!$("#modal-root").hidden) { closeModal(); return; }
      if (state.drawer) { state.focusFact = null; closeDrawer(); render(); }
    }
    if (ev.key === "Enter" && t && t.hasAttribute && t.hasAttribute("data-private")) t.click();
  });

  window.addEventListener("resize", () => {
    if (state.view === "network") drawNetLines();
  });
  window.addEventListener("scroll", () => {
    if (state.view === "network") drawNetLines();
  }, { passive: true });

  /* ---------- 主题：整站深空暗色（固定），顶栏按钮改为「粒子动效开/关」 ---------- */
  const MOTION_KEY = "memorax-motion";
  function applyMotion(on) {
    document.documentElement.setAttribute("data-motion", on ? "on" : "off");
    const label = $("#theme-label");
    if (label) label.textContent = on ? "动效 开" : "动效 关";
    try { localStorage.setItem(MOTION_KEY, on ? "1" : "0"); } catch (e) { /* 隐私模式忽略 */ }
    if (!on) {
      cosmos.reduced = true; coreNebula.reduced = true;
      if (cosmos.canvas) drawCosmos(); if (coreNebula.canvas) drawCoreNebula();
    } else {
      const rm = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      cosmos.reduced = !!rm; coreNebula.reduced = !!rm;
      startCosmos(); startCoreNebula();
    }
  }
  function initMotion() {
    let saved = null;
    try { saved = localStorage.getItem(MOTION_KEY); } catch (e) { /* ignore */ }
    applyMotion(saved == null ? true : saved === "1");
  }
  function toggleMotion() {
    const on = document.documentElement.getAttribute("data-motion") !== "off";
    applyMotion(!on);
  }

  /* =====================================================================
     深空星云引擎（Canvas 2D，零依赖）
     - 全屏：#cosmos 铺底——深空星场 + 缓慢流动的星云雾 + 鼠标像黑洞一样吸动粒子
     - 面板：#core-canvas 嵌在核心带里——共享记忆核心是一团星云，三个 Agent 是星云里的三颗亮星
     状态联动：冲突 → 整体转琥珀、核心被撕开；已裁决 → 收束成一颗亮核、旧星变暗
     ===================================================================== */
  const cosmos = {
    canvas: null, ctx: null, w: 0, h: 0, dpr: 1, raf: 0, t: 0, running: false, visible: true, reduced: false,
    stars: [], dust: [], mouse: { x: 0, y: 0, vx: 0, vy: 0, active: false, inside: false },
    state: { step: 0, open: false, resolved: false, winner: null },
  };
  const coreNebula = {
    canvas: null, ctx: null, w: 0, h: 0, dpr: 1, t: 0, raf: 0, running: false, visible: true, reduced: false,
    pts: [], stars: [], mouse: { x: 0, y: 0, active: false },
  };

  function hexA2(hex, a) {
    const h = String(hex || "#000000").replace("#", "");
    const n = parseInt(h.length === 3 ? h.split("").map((c) => c + c).join("") : h, 16);
    const r = (n >> 16) & 255, g = (n >> 8) & 255, b = n & 255;
    return "rgba(" + r + "," + g + "," + b + "," + a + ")";
  }
  function rand(a, b) { return a + Math.random() * (b - a); }

  /* ---------- 全屏深空背景 ---------- */
  function initCosmos() {
    const c = $("#cosmos");
    if (!c) return;
    cosmos.canvas = c; cosmos.ctx = c.getContext("2d");
    cosmos.reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    resizeCosmos();
    window.addEventListener("resize", () => { resizeCosmos(); drawCosmos(); });
    window.addEventListener("pointermove", (ev) => {
      const now = performance.now();
      if (cosmos.mouse.t && now - cosmos.mouse.t < 60) return;
      cosmos.mouse.t = now;
      const dx = ev.clientX - cosmos.mouse.x, dy = ev.clientY - cosmos.mouse.y;
      cosmos.mouse.vx = dx; cosmos.mouse.vy = dy;
      cosmos.mouse.x = ev.clientX; cosmos.mouse.y = ev.clientY;
      cosmos.mouse.inside = true; cosmos.mouse.active = true;
    }, { passive: true });
    window.addEventListener("pointerdown", () => { cosmos.mouse.burst = 1; });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) cancelAnimationFrame(cosmos.raf);
      else if (!cosmos.reduced) startCosmos();
    });
    startCosmos();
  }
  function resizeCosmos() {
    const c = cosmos.canvas; if (!c) return;
    const dpr = Math.min(1.6, window.devicePixelRatio || 1);
    cosmos.w = window.innerWidth; cosmos.h = window.innerHeight; cosmos.dpr = dpr;
    c.width = Math.round(cosmos.w * dpr); c.height = Math.round(cosmos.h * dpr);
    c.style.width = cosmos.w + "px"; c.style.height = cosmos.h + "px";
    cosmos.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    seedCosmos();
  }
  function seedCosmos() {
    const area = cosmos.w * cosmos.h;
    const starN = Math.round(Math.min(420, Math.max(160, area / 5200)));
    cosmos.stars = Array.from({ length: starN }, () => ({
      x: Math.random() * cosmos.w, y: Math.random() * cosmos.h,
      r: rand(0.35, 1.5), a: rand(0.12, 0.78), tw: rand(0.4, 1.8), ph: rand(0, 6.28),
      vx: rand(-0.05, 0.05), vy: rand(-0.05, 0.05), col: Math.random() < 0.16 ? "#cfd6ff" : (Math.random() < 0.1 ? "#ffd9b8" : "#e8f0ff"),
    }));
    const dustN = Math.round(Math.min(240, Math.max(70, area / 9000)));
    cosmos.dust = Array.from({ length: dustN }, () => ({
      x: Math.random() * cosmos.w, y: Math.random() * cosmos.h,
      r: rand(0.6, 2.1), a: rand(0.05, 0.22), vx: rand(-0.12, 0.12), vy: rand(-0.2, -0.02),
      hue: Math.random() < 0.5 ? "120,150,255" : (Math.random() < 0.5 ? "80,200,180" : "150,110,220"),
      ox: 0, oy: 0, vx0: 0, vy0: 0,
    }));
  }
  function startCosmos() {
    if (!cosmos.canvas || cosmos.running) return;
    cosmos.running = true;
    const loop = () => {
      if (!cosmos.visible || document.hidden) { cosmos.running = false; return; }
      if (!cosmos.reduced) cosmos.t += 0.016;
      drawCosmos();
      cosmos.raf = requestAnimationFrame(loop);
    };
    cosmos.raf = requestAnimationFrame(loop);
  }
  function drawCosmos() {
    const ctx = cosmos.ctx; if (!ctx) return;
    const W = cosmos.w, H = cosmos.h, t = cosmos.t;
    const open = sceneState().open, done = sceneState().resolved;
    ctx.clearRect(0, 0, W, H);
    const m = cosmos.mouse;

    // 星云雾：几团很淡的径向渐变，极慢漂移（不抢正文）
    const neb = open ? ["rgba(232,150,60,", "rgba(170,90,50,"] : (done ? ["rgba(90,200,170,", "rgba(70,140,130,"] : ["rgba(70,110,230,", "rgba(90,60,180,"]);
    const blobs = [
      { x: W * 0.78 + Math.sin(t * 0.12) * 60, y: H * 0.18 + Math.cos(t * 0.1) * 40, r: Math.max(W, H) * 0.55, c: open ? neb[0] : neb[0], a: 0.10 },
      { x: W * 0.12 + Math.cos(t * 0.09) * 50, y: H * 0.72 + Math.sin(t * 0.11) * 50, r: Math.max(W, H) * 0.6, c: neb[1], a: 0.09 },
      { x: W * 0.55 + Math.sin(t * 0.07) * 80, y: H * 0.55 + Math.cos(t * 0.13) * 60, r: Math.max(W, H) * 0.45, c: neb[0], a: 0.06 },
    ];
    ctx.globalCompositeOperation = "lighter";
    blobs.forEach((b) => {
      const g = ctx.createRadialGradient(b.x, b.y, 0, b.x, b.y, b.r);
      g.addColorStop(0, b.c + b.a + ")"); g.addColorStop(0.55, b.c + (b.a * 0.45) + ")"); g.addColorStop(1, b.c + "0)");
      ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    });
    ctx.globalCompositeOperation = "source-over";

    // 星点：闪烁 + 极慢漂移
    cosmos.stars.forEach((st) => {
      const tw = 0.55 + 0.45 * Math.sin(t * st.tw + st.ph);
      st.x += st.vx; st.y += st.vy;
      if (st.x < -4) st.x = W + 4; if (st.x > W + 4) st.x = -4;
      if (st.y < -4) st.y = H + 4; if (st.y > H + 4) st.y = -4;
      ctx.globalAlpha = st.a * tw;
      ctx.fillStyle = st.col;
      ctx.beginPath(); ctx.arc(st.x, st.y, st.r, 0, 6.283); ctx.fill();
    });
    ctx.globalAlpha = 1;

    // 尘粒：被鼠标像黑洞一样吸引（只有鼠标在窗口内才生效）
    ctx.globalCompositeOperation = "lighter";
    cosmos.dust.forEach((d) => {
      d.x += d.vx; d.y += d.vy;
      if (d.y < -20) { d.y = H + 20; d.x = Math.random() * W; }
      if (d.x < -20) d.x = W + 20; if (d.x > W + 20) d.x = -20;
      if (m.inside) {
        const dx = m.x - d.x, dy = m.y - d.y;
        const dist2 = dx * dx + dy * dy;
        const R = 240;
        if (dist2 < R * R) {
          const k = (1 - Math.sqrt(dist2) / R) * 0.22;
          d.vx += dx * k * 0.016; d.vy += dy * k * 0.016;
          // 切向分量 → 绕黑洞转
          d.vx += -dy * k * 0.030; d.vy += dx * k * 0.030;
        }
      }
      if (m.burst) { d.vx *= 1.06; d.vy *= 1.06; }
      d.vx *= 0.985; d.vy *= 0.985;
      if (Math.abs(d.vx) < 0.01) d.vx = (Math.random() - 0.5) * 0.06;
      if (Math.abs(d.vy) < 0.01) d.vy = -0.02 - Math.random() * 0.03;
      ctx.globalAlpha = d.a;
      ctx.fillStyle = "rgb(" + d.hue + ")";
      ctx.beginPath(); ctx.arc(d.x, d.y, d.r, 0, 6.283); ctx.fill();
    });
    m.burst = Math.max(0, (m.burst || 0) - 0.04);
    ctx.globalAlpha = 1; ctx.globalCompositeOperation = "source-over";

    // 鼠标黑洞：一圈柔和的光环（不遮挡内容，很淡）
    if (m.inside) {
      const col = open ? "232,150,60" : (done ? "90,200,170" : "150,180,255");
      const g = ctx.createRadialGradient(m.x, m.y, 0, m.x, m.y, 150);
      g.addColorStop(0, "rgba(" + col + ",0.18)");
      g.addColorStop(0.35, "rgba(" + col + ",0.06)");
      g.addColorStop(1, "rgba(" + col + ",0)");
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(m.x, m.y, 150, 0, 6.283); ctx.fill();
      ctx.beginPath(); ctx.arc(m.x, m.y, 3, 0, 6.283); ctx.fillStyle = "rgba(255,255,255,.8)"; ctx.fill();
      ctx.beginPath(); ctx.arc(m.x, m.y, 9, 0, 6.283); ctx.strokeStyle = "rgba(" + col + ",0.5)"; ctx.lineWidth = 1; ctx.stroke();
    }
  }

  /* ---------- 核心带里的星云核心 ---------- */
  function initCoreNebula() {
    const c = $("#core-canvas"); if (!c) return;
    coreNebula.canvas = c; coreNebula.ctx = c.getContext("2d");
    coreNebula.reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    resizeCoreNebula();
    if (window.ResizeObserver) new ResizeObserver(() => { resizeCoreNebula(); drawCoreNebula(); }).observe(c.parentElement);
    else window.addEventListener("resize", () => { resizeCoreNebula(); drawCoreNebula(); });
    const wrap = c.closest(".cb-scene") || c.parentElement;
    wrap.addEventListener("pointermove", (ev) => {
      const r = c.getBoundingClientRect();
      coreNebula.mouse.x = ev.clientX - r.left; coreNebula.mouse.y = ev.clientY - r.top; coreNebula.mouse.active = true;
    });
    wrap.addEventListener("pointerleave", () => { coreNebula.mouse.active = false; });
    if ("IntersectionObserver" in window) {
      new IntersectionObserver((es) => {
        coreNebula.visible = es[0].isIntersecting;
        if (coreNebula.visible && !coreNebula.reduced) startCoreNebula(); else cancelAnimationFrame(coreNebula.raf);
      }, { threshold: 0.05 }).observe(c.parentElement);
    }
    startCoreNebula();
  }
  function resizeCoreNebula() {
    const c = coreNebula.canvas; if (!c) return;
    const box = c.parentElement.getBoundingClientRect();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    coreNebula.w = Math.max(240, box.width); coreNebula.h = Math.max(160, box.height); coreNebula.dpr = dpr;
    c.width = Math.round(coreNebula.w * dpr); c.height = Math.round(coreNebula.h * dpr);
    c.style.width = coreNebula.w + "px"; c.style.height = coreNebula.h + "px";
    coreNebula.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    seedCoreNebula();
  }
  function seedCoreNebula() {
    const W = coreNebula.w, H = coreNebula.h;
    const cx = W * 0.5, cy = H * 0.5;
    const N = 720;
    coreNebula.pts = Array.from({ length: N }, (_, i) => {
      // 两条旋臂 + 核心密、边缘疏
      const arm = i % 2;
      const ang0 = (i / N) * Math.PI * 2 + arm * Math.PI;
      const rad = Math.pow(Math.random(), 0.62) * Math.min(W, H) * 0.46;
      const swirl = rad / Math.max(W, H) * 5.2;
      return {
        ang: ang0 + swirl, rad, r0: rand(0.5, 1.7),
        sp: rand(0.05, 0.16) * (1 + 0.4 / (rad + 6)),
        a: rand(0.25, 0.85), ph: rand(0, 6.28),
        ox: 0, oy: 0, vx: 0, vy: 0,
        col: Math.random() < 0.55 ? "120,160,255" : (Math.random() < 0.5 ? "170,130,255" : "120,230,210"),
      };
    });
    // 三颗 Agent 亮星：绕核心公转
    coreNebula.stars = [
      { id: "researcher", glyph: "研", ang: 0.6, rad: 0.30, sp: 0.55, col: "#5fd0b0", r: 10 },
      { id: "pm", glyph: "产", ang: 2.7, rad: 0.38, sp: 0.42, col: "#6aa8e8", r: 11 },
      { id: "writer", glyph: "写", ang: 4.6, rad: 0.26, sp: 0.66, col: "#e8b06a", r: 10 },
    ];
  }
  function startCoreNebula() {
    if (!coreNebula.canvas || coreNebula.running) return;
    coreNebula.running = true;
    const loop = () => {
      if (!coreNebula.visible || document.hidden) { coreNebula.running = false; return; }
      if (!coreNebula.reduced) coreNebula.t += 0.016;
      drawCoreNebula();
      coreNebula.raf = requestAnimationFrame(loop);
    };
    coreNebula.raf = requestAnimationFrame(loop);
  }
  function drawCoreNebula() {
    const ctx = coreNebula.ctx; if (!ctx) return;
    const W = coreNebula.w, H = coreNebula.h, t = coreNebula.t;
    const st = sceneState();
    const cx = W * 0.5, cy = H * 0.5;
    const R = Math.min(W, H) * 0.42;
    const m = coreNebula.mouse;
    const open = st.open, done = st.resolved;
    const mainCol = open ? "#f0a03c" : (done ? "#5fd0b0" : "#8fa8ff");
    ctx.clearRect(0, 0, W, H);

    // 核心星云底光
    const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 1.5);
    const rgbMain = hexA2(mainCol, 1).replace("rgba(", "").split(",").slice(0, 3).join(",");
    g.addColorStop(0, "rgba(" + rgbMain + "," + (open ? 0.34 : 0.30) + ")");
    g.addColorStop(0.4, "rgba(" + rgbMain + ",0.12)");
    g.addColorStop(1, "rgba(" + rgbMain + ",0)");
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);

    // 外圈旋臂尘带（椭圆弧）
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(t * 0.12);
    for (let i = 0; i < 3; i++) {
      ctx.beginPath();
      ctx.ellipse(0, 0, R * (0.78 + i * 0.17), R * (0.26 + i * 0.07), i * 0.5, 0, 6.283);
      ctx.strokeStyle = "rgba(" + rgbMain + "," + (0.10 - i * 0.025) + ")";
      ctx.lineWidth = 1; ctx.stroke();
    }
    ctx.restore();

    // 粒子：旋臂旋转 + 鼠标吸引（黑洞）+ 冲突时被撕开
    ctx.globalCompositeOperation = "lighter";
    const pulse = open ? 0.5 + 0.5 * Math.sin(t * 4.2) : 0;
    coreNebula.pts.forEach((p) => {
      p.ang += p.sp * 0.016;
      let rad = p.rad;
      // 冲突：沿一条斜线撕开（上下两半向两侧推）
      let sx = 0, sy = 0;
      if (open) {
        const side = Math.sin(p.ang) > 0 ? 1 : -1;
        sx = side * (10 + 8 * pulse); sy = -side * 10;
      }
      let x = cx + Math.cos(p.ang) * rad + sx + p.ox;
      let y = cy + Math.sin(p.ang) * rad * 0.72 + sy + p.oy;
      // 鼠标吸引
      if (m.active) {
        const dx = m.x - x, dy = m.y - y, d2 = dx * dx + dy * dy;
        const Rr = 110;
        if (d2 < Rr * Rr) {
          const k = (1 - Math.sqrt(d2) / Rr) * 0.6;
          p.vx += dx * k * 0.05; p.vy += dy * k * 0.05;
          p.vx += -dy * k * 0.08; p.vy += dx * k * 0.08;
        }
      }
      p.vx *= 0.9; p.vy *= 0.9;
      p.ox += p.vx * 0.4; p.oy += p.vy * 0.4;
      p.ox *= 0.94; p.oy *= 0.94;
      const alpha = p.a * (0.55 + 0.45 * Math.sin(t * 1.5 + p.ph));
      const col = open ? (Math.random() < 0.001 ? "#ffd894" : p.col) : p.col;
      ctx.fillStyle = open ? "rgba(240,160,60," + alpha + ")" : (done ? "rgba(120,225,195," + alpha + ")" : "rgba(" + p.col + "," + alpha + ")");
      ctx.beginPath(); ctx.arc(x, y, p.r0 * (open ? 1.15 : 1), 0, 6.283); ctx.fill();
    });
    ctx.globalCompositeOperation = "source-over";

    // 中心亮核（随状态呼吸）
    const coreR = open ? R * 0.11 : (done ? R * 0.16 : R * 0.11);
    for (let i = 3; i >= 1; i--) {
      ctx.beginPath(); ctx.arc(cx, cy, coreR * i * 1.6, 0, 6.283);
      ctx.fillStyle = "rgba(" + rgbMain + "," + (open ? 0.10 : 0.14) / i + ")"; ctx.fill();
    }
    ctx.beginPath(); ctx.arc(cx, cy, coreR, 0, 6.283); ctx.fillStyle = "rgba(255,255,255,.92)"; ctx.fill();

    // 三颗 Agent 亮星（沿椭圆公转 + 连线到核心）
    coreNebula.stars.forEach((s) => {
      s.ang += s.sp * 0.016;
      const orbitK = (open || done) ? 0.46 : 1;
      const x = cx + Math.cos(s.ang) * R * (0.72 + s.rad) * orbitK, y = cy + Math.sin(s.ang) * R * (0.46 + s.rad * 0.8) * orbitK;
      const grd = ctx.createLinearGradient(x, y, cx, cy);
      grd.addColorStop(0, hexA2(s.col, 0.55)); grd.addColorStop(1, hexA2(s.col, 0.04));
      ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(cx, cy); ctx.strokeStyle = grd; ctx.lineWidth = 1; ctx.stroke();
      // 光点沿线流
      const f = (t * 0.5 + s.ang) % 1;
      ctx.beginPath(); ctx.arc(x + (cx - x) * f, y + (cy - y) * f, 1.6, 0, 6.283); ctx.fillStyle = hexA2(s.col, 0.9); ctx.fill();
      // 星体：外辉 + 脉冲环
      const halo = ctx.createRadialGradient(x, y, 0, x, y, s.r * 3.0);
      halo.addColorStop(0, hexA2(s.col, 0.5)); halo.addColorStop(0.5, hexA2(s.col, 0.14)); halo.addColorStop(1, hexA2(s.col, 0));
      ctx.fillStyle = halo; ctx.beginPath(); ctx.arc(x, y, s.r * 3.0, 0, 6.283); ctx.fill();
      const ringP = (t * 0.45 + s.ang) % 1;
      ctx.beginPath(); ctx.arc(x, y, s.r * (1.2 + ringP * 2.0), 0, 6.283);
      ctx.strokeStyle = hexA2(s.col, 0.4 * (1 - ringP)); ctx.lineWidth = 1.2; ctx.stroke();
      ctx.beginPath(); ctx.arc(x, y, s.r, 0, 6.283); ctx.fillStyle = s.col; ctx.fill();
      ctx.beginPath(); ctx.arc(x - s.r * 0.3, y - s.r * 0.3, s.r * 0.35, 0, 6.283); ctx.fillStyle = "rgba(255,255,255,.85)"; ctx.fill();
      ctx.font = "700 " + Math.round(s.r * 1.05) + "px 'Noto Serif SC','Songti SC',SimSun,serif";
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillStyle = "#0b1310"; ctx.fillText(s.glyph, x, y + 0.5);
      // 标签（加暗底描边，避免与星云粒子重叠看不清）
      ctx.font = "700 " + ((open || done) ? 9 : 10) + "px 'Noto Sans SC','PingFang SC',sans-serif";
      ctx.lineWidth = 3; ctx.strokeStyle = "rgba(5,8,18,.85)"; ctx.lineJoin = "round";
      ctx.strokeText(({ researcher: "调研", pm: "产品", writer: "写作" })[s.id], x, y + s.r + 14);
      ctx.fillStyle = "rgba(232,240,255,.95)";
      ctx.fillText(({ researcher: "调研", pm: "产品", writer: "写作" })[s.id], x, y + s.r + 14);
    });

    // 冲突：两侧 3000 / 8000；已裁决：旧说法变暗 + 胜者亮起
    const chip = (x, y, val, who, on, col, dim) => {
      ctx.beginPath(); ctx.arc(x, y, 17, 0, 6.283);
      ctx.fillStyle = hexA2(col, on ? 0.30 : 0.10); ctx.fill();
      ctx.strokeStyle = hexA2(col, dim ? 0.35 : 0.95); ctx.lineWidth = 1.5;
      if (dim) ctx.setLineDash([3, 3]);
      ctx.stroke(); ctx.setLineDash([]);
      ctx.font = "700 12px 'Noto Serif SC','Songti SC',SimSun,serif";
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillStyle = dim ? "rgba(200,210,225,.45)" : hexA2(col, 1);
      ctx.fillText(val, x, y + 0.5);
      ctx.font = "700 9px 'Noto Sans SC','PingFang SC',sans-serif";
      ctx.lineWidth = 3; ctx.strokeStyle = "rgba(5,8,18,.85)"; ctx.lineJoin = "round";
      ctx.strokeText(who, x, y + 27);
      ctx.fillStyle = dim ? "rgba(200,210,225,.4)" : "rgba(220,228,245,.85)";
      ctx.fillText(who, x, y + 27);
    };
    if (open) {
      const lx = cx - R * 0.98, rx2 = cx + R * 0.98;
      ctx.beginPath(); ctx.moveTo(lx + 19, cy); ctx.lineTo(rx2 - 19, cy);
      ctx.strokeStyle = hexA2("#f0a03c", 0.65); ctx.lineWidth = 1.2; ctx.setLineDash([4, 4]); ctx.stroke(); ctx.setLineDash([]);
      chip(lx, cy, "3000", "调研说法", false, "#f0a03c", false);
      chip(rx2, cy, "8000", "评审会", true, "#ffd894", false);
    } else if (done) {
      chip(cx - R * 0.98, cy, "3000", "旧说法", false, "#8fa0b4", true);
      chip(cx + R * 0.98, cy, String(st.winner || "8000"), "采信", true, "#5fd0b0", false);
    }
  }

  function sceneState() {
    return cosmos.state || { step: 0, open: false, resolved: false, winner: null };
  }
  function syncScene() {
    const d = state.data; if (!d) return;
    const conf = currentConflict();
    const st = {
      step: d.step,
      open: !!(conf && !conf.resolved),
      resolved: !!(conf && conf.resolved),
      winner: conf && conf.resolved ? conf.resolved.winner : null,
    };
    cosmos.state = st;
    const band = $("#core-band");
    if (band) {
      band.classList.toggle("is-conflict", st.open);
      band.classList.toggle("is-resolved", st.resolved);
    }
    const pills = $("#cb-pills");
    if (pills) {
      const sm = d.summary;
      pills.innerHTML =
        '<span class="cb-pill"><b>' + sm.facts_count + "</b> 条共享事实</span>" +
        '<span class="cb-pill"><b>' + (sm.preset_handoffs + sm.live_handoffs) + "</b> 份交接包</span>" +
        '<span class="cb-pill"><b>' + (sm.preset_private + sm.live_private) + "</b> 条私有草稿</span>" +
        (sm.open_conflicts ? '<span class="cb-pill is-amber"><b>' + sm.open_conflicts + "</b> 个待裁决冲突</span>" : "") +
        (sm.resolved_conflicts ? '<span class="cb-pill is-moss"><b>' + sm.resolved_conflicts + "</b> 个已裁决</span>" : "");
    }
    drawCoreNebula(); drawCosmos();
  }

  /* 卡片 3D 倾斜（pointer 跟随，作用于记忆网络三列与冲突说法卡） */
  function bindTilt() {
    $$(".net-board .agent-node, .claim").forEach((el) => {
      if (el._tiltBound) return;
      el._tiltBound = true;
      el.addEventListener("pointermove", (ev) => {
        if (cosmos.reduced) return;
        const r = el.getBoundingClientRect();
        const px = (ev.clientX - r.left) / r.width - 0.5;
        const py = (ev.clientY - r.top) / r.height - 0.5;
        el.style.transform = "perspective(900px) rotateY(" + (px * 5).toFixed(2) + "deg) rotateX(" + (-py * 4).toFixed(2) + "deg) translateY(-2px)";
      });
      el.addEventListener("pointerleave", () => { el.style.transform = ""; });
    });
  }

  /* ---------- 启动 ---------- */
  initMotion();
  initCosmos();
  initCoreNebula();
  refresh().then(() => { state.firstPaint = false; }).catch((e) => {
    $("#view").innerHTML = '<div class="empty-state"><div class="es-ico">!</div><h3>加载失败</h3><p>' + esc(e.message || "未知错误") + "</p></div>";
  });
})();
