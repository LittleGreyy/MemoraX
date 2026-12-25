/* MemoraX · 记忆黑洞 —— 前端（零依赖）
 * 整屏一个真实渲染的黑洞；Agent / 事实 / 私有草稿 / 交接包是绕黑洞公转的节点。
 * 数据只来自 GET /api/state；写入只走 3 号已有的四个接口。
 */
(function () {
  'use strict';

  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };
  var SVGNS = 'http://www.w3.org/2000/svg';
  var AGENT_COLOR = { researcher: '#5fd0b0', pm: '#8fa8ff', writer: '#f0a03c' };
  var AGENT_SHORT = { researcher: '调研', pm: '产品', writer: '写作' };
  var AGENT_BASE = { researcher: 205, pm: 330, writer: 90 };

  var S = null;          // 最新 state
  var bh = null;         // 黑洞渲染器
  var motion = true;
  var orbitT = 0;
  var lastT = 0;
  var raf = 0;
  var busy = false;
  var autoRunning = false;
  var picked = null;     // 裁决选边
  var drawerView = 'network';
  var tlValue = 1e9;
  var tlPlaying = false;
  var seenFresh = {};    // 换口径扫光只播一次（conclusion id → 1）
  var sheetSig = '';     // 当前幕签名（换幕时给右下卡片做一次推入动效）
  var geo = { cx: 0, cy: 0, shadowR: 0, orbitRx: 0 };
  var orbit = { items: [], byId: {}, links: [], rings: [], prevStep: undefined, assigned: {} };
  var ASSIGN_KEY = 'memorax.orbit.assigned.v1';
  function loadAssigned() {
    try { orbit.assigned = JSON.parse(localStorage.getItem(ASSIGN_KEY) || '{}') || {}; } catch (e) { orbit.assigned = {}; }
  }
  function saveAssigned() {
    try { localStorage.setItem(ASSIGN_KEY, JSON.stringify(orbit.assigned)); } catch (e) { /* 隐私模式忽略 */ }
  }
  var mouseSX = -1e4, mouseSY = -1e4, mouseOn = false;
  var mpx = -1e4, mpy = -1e4;      // 平滑后的鼠标位置（轨道拖拽用）

  /* ---------------- 小工具 ---------------- */
  function toast(msg, isErr) {
    var el = $('#toast');
    el.textContent = msg;
    el.className = 'toast show' + (isErr ? ' err' : '');
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.className = 'toast' + (isErr ? ' err' : ''); }, 2600);
  }
  function api(path, body) {
    return fetch(path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    }).then(function (r) {
      return r.json().then(function (j) {
        if (!r.ok || j.ok === false) throw new Error(j.error || ('请求失败 ' + r.status));
        return j;
      });
    });
  }
  function hash(str) {
    var h = 2166136261;
    for (var i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return (h >>> 0) / 4294967295;
  }
  function fmtTime(iso) {
    if (!iso) return '—';
    var d = new Date(iso);
    if (isNaN(d)) return String(iso).slice(0, 16);
    var p = function (n) { return n < 10 ? '0' + n : '' + n; };
    return (d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }
  function fmtDay(iso) {
    var d = new Date(iso);
    if (isNaN(d)) return '';
    var p = function (n) { return n < 10 ? '0' + n : '' + n; };
    return (d.getMonth() + 1) + '-' + p(d.getDate());
  }
  function short(s, n) {
    s = String(s == null ? '' : s);
    return s.length > n ? s.slice(0, n - 1) + '…' : s;
  }
  function agName(id) { return (S && S.agents && S.agents[id] && S.agents[id].name) || id; }
  function agColor(id) { return AGENT_COLOR[id] || '#8fa8ff'; }
  function claimText(f) {
    var c = String(f.claim || '');
    return c.length > 12 ? c.slice(0, 11) + '…' : c;
  }

  /* ---------------- 启动 ---------------- */
  function boot() {
    var cv = $('#bh-canvas');
    if (window.BlackHole) bh = window.BlackHole.create(cv);
    window.__bh = bh;
    window.__orbit = orbit;
    if (!bh) document.body.classList.add('no-webgl');
    var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    motion = !reduced;
    if (bh) { bh.setMotion(motion); bh.start(); }
    $('#motion-label').textContent = motion ? '动效 开' : '动效 关';

    loadAssigned();
    initDust();
    bindUI();
    initIntro();
    raf = requestAnimationFrame(frame);
    refresh();
  }

  /* ---------------- 入场仪式：首屏 1.4 秒，可点击跳过 ---------------- */
  function initIntro() {
    var el = $('#intro');
    if (!el) return;
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      el.classList.add('done');
      return;
    }
    var close = function () { el.classList.add('done'); };
    el.addEventListener('click', close);
    window.addEventListener('keydown', function (ev) { if (ev.key === 'Escape') close(); });
    setTimeout(close, 1400);
  }

  /* ---------------- 转场光效：冲击波 / 落槌印章 ---------------- */
  function shock(kind) {
    if (!motion) return;
    var el = $('#shock');
    if (!el) return;
    var size = Math.max(window.innerWidth, window.innerHeight) * 2.2;
    el.style.width = size + 'px'; el.style.height = size + 'px';
    el.style.left = (geo.cx || window.innerWidth * 0.62) + 'px';
    el.style.top = (geo.cy || window.innerHeight * 0.46) + 'px';
    el.className = 'shock ' + (kind || '');
    // 强制回流后再加 go，保证动画能重复触发
    void el.offsetWidth;
    el.classList.add('go');
  }
  function verdict(text) {
    if (!motion) return;
    var el = $('#verdict');
    if (!el) return;
    el.textContent = text || '裁 决';
    el.className = 'verdict';
    void el.offsetWidth;
    el.classList.add('go');
  }

  /* ---------------- 数字滚动：只对小的整数做 0.5 秒缓动 ---------------- */
  var roll = {};
  function rollTo(key, target, node) {
    if (!node) return;
    var from = roll[key] == null ? target : roll[key];
    if (from === target) { node.textContent = target; return; }
    if (!motion) { roll[key] = target; node.textContent = target; return; }
    var t0 = performance.now(), dur = 520;
    if (roll[key + '_raf']) cancelAnimationFrame(roll[key + '_raf']);
    var tick = function (now) {
      var p = Math.min(1, (now - t0) / dur);
      var e = 1 - Math.pow(1 - p, 3);
      node.textContent = Math.round(from + (target - from) * e);
      if (p < 1) roll[key + '_raf'] = requestAnimationFrame(tick);
      else { roll[key] = target; roll[key + '_raf'] = 0; }
    };
    roll[key + '_raf'] = requestAnimationFrame(tick);
  }

  function refresh() {
    return fetch('/api/state').then(function (r) { return r.json(); }).then(function (st) {
      S = st;
      applyState();
    }).catch(function (e) { toast('读取状态失败：' + e.message, true); });
  }

  function bindUI() {
    $('#btn-auto').addEventListener('click', function () { runAuto(); });
    $('#btn-views').addEventListener('click', function () { openDrawer(drawerView); });
    $('#btn-dayone').addEventListener('click', function () { openDrawer('dayone'); });
    $('#btn-close').addEventListener('click', closeDrawer);
    $('#btn-declare').addEventListener('click', function () { openDeclare(); });
    $('#declare-close').addEventListener('click', closeDeclare);
    $('#declare-panel').addEventListener('click', function (ev) {
      if (ev.target === $('#declare-panel')) closeDeclare();
    });
    $('#btn-motion').addEventListener('click', function () {
      motion = !motion;
      $('#motion-label').textContent = motion ? '动效 开' : '动效 关';
      $('#btn-motion').classList.toggle('on', !motion);
      if (bh) bh.setMotion(motion);
    });
    $('#btn-reset').addEventListener('click', function () {
      if (busy) return;
      busy = true;
      api('/api/demo/reset', {}).then(function (j) {
        S = j.state; picked = null; tlValue = 1e9; tlPlaying = false; closePanel();
        orbit.assigned = {}; saveAssigned();
        seenFresh = {};
        applyState(); toast('已重置到预置历史');
      }).catch(function (e) { toast(e.message, true); }).then(function () { busy = false; });
    });
    window.addEventListener('pointermove', function (ev) {
      mouseSX = ev.clientX; mouseSY = ev.clientY; mouseOn = true;
      if (bh) bh.setPointer((ev.clientX / window.innerWidth) * 2 - 1, (ev.clientY / window.innerHeight) * 2 - 1);/* 灵敏度在渲染器里已调低 */
    }, { passive: true });
    window.addEventListener('pointerleave', function () { mouseOn = false; });
    document.addEventListener('mouseleave', function () { mouseOn = false; });
    window.addEventListener('pointerdown', function (ev) {
      if (ev.target && ev.target.closest && ev.target.closest('button,a,input,textarea,select,.node')) return;
      if (typeof burstSplat === 'function') burstSplat(10, ev.clientX, ev.clientY, 18, '196,214,255');
    }, { passive: true });
    window.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape') { closePanel(); closeDeclare(); if (!$('#drawer').hidden) closeDrawer(); }
    });
  }

  /* ---------------- 主循环：几何 + 公转 ---------------- */
  function frame(now) {
    raf = requestAnimationFrame(frame);
    if (!S) { lastT = now; return; }
    var dt = Math.min(0.05, (now - (lastT || now)) / 1000);
    lastT = now;
    if (motion && !document.hidden) orbitT += dt;
    if (bh && mouseOn) bh.setMouse(mouseSX, mouseSY, true);
    else if (bh) bh.setMouse(undefined, undefined, false);
    var L = bh ? bh.layout() : fallbackGeo();
    geo.cx = L.cx; geo.cy = L.cy; geo.shadowR = L.shadowR; geo.orbitRx = L.orbitRx;
    if (!bh) syncFallbackVars(L);
    placeOrbit();
    tickFlow(dt);
    tickDust(dt);
  }

  // 无 WebGL 时的几何：与 blackhole.js::layoutNow() 同一套公式（zoom / shadowR / 中心点），
  // 否则回退模式节点会跑到屏幕外（旧版轨道半径 0.24*min(w,h)*1.42，比渲染器大 1.7 倍）。
  function fallbackGeo() {
    var w = window.innerWidth, h = window.innerHeight;
    var narrow = w < 900;
    var zoom = narrow ? Math.max(0.30, Math.min(0.46, w / 1700)) : Math.max(0.5, Math.min(0.62, w / 2500));
    var s = 1.207 * h * (2.598 / 9.0) * zoom * 0.985;
    return { cx: w * (narrow ? 0.5 : 0.52), cy: h * (narrow ? 0.42 : 0.50), shadowR: s, orbitRx: s };
  }
  // 把 CSS 回退的「静态引力井」对齐到同一中心 / 半径（blackhole.css 里用 var(--fb-cx) 等）
  function syncFallbackVars(L) {
    var st = document.documentElement.style;
    st.setProperty('--fb-cx', L.cx.toFixed(1) + 'px');
    st.setProperty('--fb-cy', L.cy.toFixed(1) + 'px');
    st.setProperty('--fb-r', L.shadowR.toFixed(1) + 'px');
  }

  /* ---------------- 状态 → 场景 ---------------- */
  function applyState() {
    var conflict = S.summary && S.summary.open_conflicts > 0 ? 1 : 0;
    var stage = $('#stage');
    if (stage) stage.classList.toggle('conflict', !!conflict);
    if (bh) {
      bh.setMood({
        conflict: conflict,
        tint: conflict ? [1.06, 0.94, 0.86] : [1, 1, 1]
      });
    }
    renderBrand();
    renderRail();
    renderSheet();
    syncOrbit();
    if (!$('#drawer').hidden) renderDrawer();
  }

  function renderBrand() {
    var sm = S.summary || {};
    var el = $('#brand-meta');
    var factsN = sm.facts_count || 0, capN = sm.capacity || 30;
    var hN = (sm.preset_handoffs || 0) + (sm.live_handoffs || 0);
    var pN = (sm.preset_private || 0) + (sm.live_private || 0);
    // 数字滚动：只替换结构一次，之后按节点 id 更新文本（不重建 DOM，缓动才不会被掐断）
    if (!el.querySelector('#bm-facts')) {
      var noGl = document.body.classList.contains('no-webgl');
      el.innerHTML =
        '<span>模式 <b>' + (S.mode === 'live' ? '真实 MemoraxClient' : '离线演示') + '</b></span>' +
        '<span>共享核心 <b id="bm-facts">' + factsN + '</b><i id="bm-cap"> / ' + capN + '</i></span>' +
        '<span>交接包 <b id="bm-hand">' + hN + '</b></span>' +
        '<span>私有草稿 <b id="bm-priv">' + pN + '</b></span>' +
        // 无 WebGL 时明说一句，别让评委以为渲染坏了
        (noGl ? '<span title="本机未启用 WebGL，用 CSS 径向渐变画的静态引力井；轨道与节点照常可点">渲染 <b>CSS 回退</b></span>' : '');
    } else {
      rollTo('facts', factsN, el.querySelector('#bm-facts'));
      el.querySelector('#bm-cap').textContent = ' / ' + capN;
      rollTo('hand', hN, el.querySelector('#bm-hand'));
      rollTo('priv', pN, el.querySelector('#bm-priv'));
    }
    var pills = $('#pills');
    var open = sm.open_conflicts || 0, res = sm.resolved_conflicts || 0;
    var html = '';
    if (open) html += '<span class="pill amber">未决冲突 <b>' + open + '</b></span>';
    if (res) html += '<span class="pill amber">已裁决 <b>' + res + '</b></span>';
    if (sm.archived_count) html += '<span class="pill">已遗忘 <b>' + sm.archived_count + '</b></span>';
    if (!open && !res) html += '<span class="pill">21 天 · <b>' + (sm.preset_facts || 0) + '</b> 条预置事实</span>';
    pills.innerHTML = html;
  }

  function renderRail() {
    var rail = $('#step-rail');
    rail.innerHTML = (S.steps || []).map(function (st) {
      var cls = 'step' + (st.id < S.step ? ' done' : '') + (st.id === S.step ? ' now' : '');
      var mark = st.id < S.step ? '✓' : st.id;
      return '<button class="' + cls + '" type="button" data-step="' + st.id + '" title="' + esc(st.title + ' · ' + st.sub) + '"' +
        (st.id === S.step ? ' aria-current="step"' : '') + '>' +
        '<span class="n">' + mark + '</span><span class="t">' + esc(st.title) + '</span></button>';
    }).join('');
    $$('.step', rail).forEach(function (b) {
      b.addEventListener('click', function () {
        var id = +b.dataset.step;
        if (id === S.step) return;
        if (id < S.step) { openDrawer(id >= 2 && id <= 3 ? 'conflict' : 'network'); }
        else if (id === S.step + 1) nextAction();
        else toast('演示线按顺序走：交接 → 冲突 → 裁决 → 结果变化');
      });
    });
  }

  /* 每一幕的文案与动作 */
  function scene() {
    var step = S.step || 0;
    var res = S.resolution;
    var sm = S.summary || {};
    if (step === 0) {
      return {
        step: '第 0 步 · 预置历史',
        title: '三个 Agent 留下的 21 天记忆',
        desc: '调研、产品、写作在 21 天里各写各的：共享事实、私有草稿、两份交接包。接下来由你推动现场：交接 → 冲突 → 裁决 → 看结果怎么变。',
        facts: [
          ['共享核心', sm.facts_count + ' 条事实', 'researcher'],
          ['交接包', (sm.preset_handoffs || 0) + ' 份 · 仅接手方可读', 'pm'],
          ['私有草稿', (sm.preset_private || 0) + ' 条 · 上锁', 'writer']
        ],
        actions: [
          { label: '开始：交接给写作 Agent', act: 'handoff', primary: true }
        ]
      };
    }
    if (step === 1) {
      return {
        step: '第 1 步 · 交接',
        title: '产品把决策压成一包，交给写作',
        desc: 'write_handoff(pm → writer) 把结论压成一份交接包：已确认事实、关键决策、未决问题、下一步。写作 Agent 只读得到发给自己的那份。',
        facts: [
          ['交接包', 'pm → writer · 5 条引用', 'pm'],
          ['新写入', 'draft_budget · doc_progress', 'writer']
        ],
        actions: [
          { label: '评审会报出新口径 8000', act: 'conflict', primary: true }
        ]
      };
    }
    if (step === 2) {
      return {
        step: '第 2 步 · 冲突',
        title: '同一个预算，两个说法同时挂在核心',
        desc: '产品 Agent 写入 budget = 8000，1 号自动检出与调研的 3000 冲突。两条说法都留在账本里、都还能被检索到，等一个带理由的裁决。',
        facts: [
          ['调研 Agent', '3000 元 · 访谈记录', 'researcher', 'amber'],
          ['产品 Agent', '8000 元 · 评审会纪要', 'pm', 'amber'],
          ['受影响的结论', '3 条标「需复核」', 'writer', 'amber']
        ],
        actions: [
          { label: '去裁决', act: 'open-conflict', primary: true },
          { label: '自动裁决（采信 8000）', act: 'auto-resolve', ghost: true }
        ]
      };
    }
    if (step === 3) {
      return {
        step: '第 3 步 · 裁决',
        title: '选边 + 写理由，写回一条 supersedes',
        desc: (res ? '采信「' + res.winner_claim + '」，裁决人 ' + res.resolver + '。' : '') +
          ' 裁决记录以 supersedes=budget 写回核心：同一问题检索从 2 条说法变成 1 条裁决记录，旧说法退到出处链里。',
        facts: [
          ['采信', res ? res.winner_claim + ' 元' : '—', res ? res.winner_agent_id : 'pm', 'ok'],
          ['被取代', res && String(res.winner_claim) === '8000' ? '3000 元' : '8000 元', 'researcher'],
          ['检索命中', (S.verification && S.verification.before ? S.verification.before.length : 2) + ' 条 → ' +
            (S.verification && S.verification.after ? S.verification.after.length : 1) + ' 条', 'writer', 'ok']
        ],
        actions: [
          { label: '看结果变化', act: 'outcome', primary: true }
        ]
      };
    }
    return {
      step: '第 4 步 · 结果变化',
      title: '检索、结论、引用全部换成新口径',
      desc: '立项书写 v2 定稿、旧草稿软删除；按 3000 写的 3 条结论标「失效」，v2 的出处链能一路展开到裁决记录和被取代的旧说法。',
      facts: [
        ['预算', '8000 元（评审会口径）', 'writer', 'ok'],
        ['失效结论', '3 条 · 指向 v2', 'researcher', 'amber'],
        ['已遗忘', (sm.archived_count || 0) + ' 条 · 检索时过滤', 'pm']
      ],
      actions: [
        { label: '查看引用溯源', act: 'open-prov', primary: true },
        { label: '看冲突前后对比', act: 'open-conflict', ghost: true }
      ]
    };
  }

  function renderSheet() {
    var sc = scene();
    var sh = $('#sheet');
    // 换幕时整张卡轻轻「推上来」一下（只改 class，动画交给 CSS）
    if (sh && sheetSig !== sc.step + '|' + S.step) {
      sheetSig = sc.step + '|' + S.step;
      sh.classList.remove('turn');
      void sh.offsetWidth;
      sh.classList.add('turn');
    }
    $('#sheet-step').textContent = sc.step;
    $('#sheet-title').textContent = sc.title;
    $('#sheet-desc').textContent = sc.desc;
    $('#sheet-facts').innerHTML = sc.facts.map(function (f) {
      return '<div class="sf' + (f[3] ? ' ' + f[3] : '') + '">' +
        '<span style="width:6px;height:6px;border-radius:50%;flex:none;background:' + agColor(f[2]) + ';align-self:center"></span>' +
        '<b>' + esc(f[0]) + '</b><span>' + esc(f[1]) + '</span>' +
        '<span class="who">' + esc(AGENT_SHORT[f[2]] || '') + '</span></div>';
    }).join('');
    var acts = $('#sheet-actions');
    acts.innerHTML = sc.actions.map(function (a) {
      return '<button class="act' + (a.ghost ? ' ghost' : '') + '" type="button" data-act="' + a.act + '">' + esc(a.label) + '</button>';
    }).join('') + (S.step >= 4 ? '<span class="pill" style="margin-left:auto">演示完成</span>' : '');
    $$('button', acts).forEach(function (b) {
      b.addEventListener('click', function () { runAction(b.dataset.act, b); });
    });
  }

  function nextAction() {
    var map = { 0: 'handoff', 1: 'conflict', 2: 'open-conflict', 3: 'outcome' };
    runAction(map[S.step] || 'handoff');
  }

  function runAction(act, btn) {
    if (busy) return;
    if (act === 'open-conflict') { openDrawer('conflict'); return; }
    if (act === 'open-prov') { openDrawer('provenance'); return; }
    if (act === 'auto-resolve') { doResolve('8000', 'pm', hintReason('8000')); return; }
    if (act === 'handoff' || act === 'conflict' || act === 'outcome') {
      busy = true;
      if (btn) btn.dataset.busy = '1';
      api('/api/demo/step', { action: act }).then(function (j) {
        S = j.state;
        applyState();
        if (bh) bh.setMood({ flash: act === 'outcome' ? 0.9 : 0.55 });
        if (act === 'handoff') shock('cool');
        else if (act === 'conflict') shock('warm');
        else if (act === 'outcome') shock('');
        toast({ handoff: '交接包已写入核心', conflict: '检出冲突：预算 3000 / 8000', outcome: '结果已变化：结论与引用换口径' }[act]);
      }).catch(function (e) { toast(e.message, true); })
        .then(function () { busy = false; if (btn) delete btn.dataset.busy; });
    }
  }

  function hintReason(claim) {
    var h = S && S.conflict_case && S.conflict_case.reason_hint;
    return (h && h[claim]) || '以评审会决议为准。';
  }

  function doResolve(claim, resolver, reason) {
    if (busy) return;
    if (!claim) { toast('先在冲突裁决页选边：采信 3000 还是 8000', true); return; }
    if (!reason || reason.trim().length < 4) { toast('裁决必须写理由（至少 4 个字）', true); return; }
    busy = true;
    api('/api/conflict/resolve', { winner_claim: claim, resolver: resolver || 'pm', reason: reason.trim() }).then(function (j) {
      S = j.state;
      picked = null;
      applyState();
      if (bh) bh.setMood({ flash: 0.85 });
      shock('warm');
      verdict('采信 ' + claim);
      if (!$('#drawer').hidden) renderDrawer();
      toast('已裁决：采信 ' + claim + '，supersedes=budget 已写回');
    }).catch(function (e) { toast(e.message, true); }).then(function () { busy = false; });
  }

  function runAuto() {
    if (autoRunning || busy) return;
    autoRunning = true;
    $('#btn-auto').classList.add('on');
    var seq = [];
    if (S.step < 1) seq.push(function () { return api('/api/demo/step', { action: 'handoff' }).then(apply); });
    if (S.step < 2) seq.push(function () { return api('/api/demo/step', { action: 'conflict' }).then(apply); });
    if (S.step < 3) seq.push(function () {
      return api('/api/conflict/resolve', { winner_claim: '8000', resolver: 'pm', reason: hintReason('8000') }).then(apply);
    });
    if (S.step < 4) seq.push(function () { return api('/api/demo/step', { action: 'outcome' }).then(apply); });
    function apply(j) {
      var prev = S ? S.step : 0;
      S = j.state; applyState();
      if (bh) bh.setMood({ flash: 0.6 });
      if (S.step !== prev) {
        if (S.step === 1) shock('cool');
        else if (S.step === 2) shock('warm');
        else if (S.step === 3) { shock('warm'); verdict('采信 ' + ((S.resolution || {}).winner_claim || '')); }
        else if (S.step === 4) shock('');
      }
      if (!$('#drawer').hidden) renderDrawer();
      return new Promise(function (r) { setTimeout(r, 1500); });
    }
    function step(i) {
      if (i >= seq.length) {
        autoRunning = false; $('#btn-auto').classList.remove('on');
        toast('自动演示走完：交接 → 冲突 → 裁决 → 结果变化');
        return;
      }
      seq[i]().catch(function (e) { toast(e.message, true); autoRunning = false; $('#btn-auto').classList.remove('on'); }).then(function () {
        if (autoRunning) step(i + 1);
      });
    }
    step(0);
  }

  /* ---------------- 轨道场景：按作者分扇区，整圈缓慢公转 ---------------- */
  var W_ORBIT = 0.0042;                // 全局角速度（rad/s）：整圈约 25 分钟，很慢很稳
  var ORBIT_SCALE = 1.38;              // 轨道整体外扩：三环 = 阴影半径的 1.79 / 2.10 / 2.42 倍
  var D2R = Math.PI / 180;
  var K_RING = [1.30, 1.52, 1.75];
  var FLAT_RING = [0.90, 0.94, 1.0];
  var AGENT_TILT = { researcher: -0.16, pm: 0.10, writer: 0.22 };  // 三颗行星各自的小倾角（-0.3..0.3）
  var CLAIM_BASE = [238, 302];         // 冲突说法钉扎角（黑洞正上方两侧，避开阴影与顶栏）
  var CLAIM_K = 0.72;                  // 说法节点在事实环内侧、光子环外（1.38*0.72*1.52≈1.51x 阴影半径，钉在吸积盘亮带之上）

  function normAng(x) {
    while (x > Math.PI) x -= Math.PI * 2;
    while (x < -Math.PI) x += Math.PI * 2;
    return x;
  }
  function sectorAngle(aid, i, n, span) {
    var c = AGENT_BASE[aid] * D2R;
    if (n <= 1) return c;
    return c + (i / (n - 1) - 0.5) * span;
  }
  // 新节点落位：在该 Agent 扇区内找最大空隙的中点，避免和已有节点重叠
  function pickAngle(aid, ring, fallback) {
    var half = 0.74, c = AGENT_BASE[aid] * D2R, arr = [];
    orbit.items.forEach(function (n) {
      if (n.dying || n.type === 'claim' || n.agent !== aid || n.ring !== ring) return;
      var d = normAng(n.a - c);
      if (Math.abs(d) <= half) arr.push(d);
    });
    if (!arr.length) return fallback;
    arr.sort(function (x, y) { return x - y; });
    var best = (-half + arr[0]) / 2, bw = arr[0] + half;
    for (var i = 1; i < arr.length; i++) {
      var w = arr[i] - arr[i - 1];
      if (w > bw) { bw = w; best = (arr[i] + arr[i - 1]) / 2; }
    }
    var endW = half - arr[arr.length - 1];
    if (endW > bw) best = (half + arr[arr.length - 1]) / 2;
    return c + best;
  }

  function nodeSpecs() {
    var specs = [];
    ['researcher', 'pm', 'writer'].forEach(function (id) {
      specs.push({
        type: 'agent', id: 'agent-' + id, agent: id, ring: 0, w: W_ORBIT, r: 32,
        color: agColor(id), glyph: (S.agents[id] && S.agents[id].glyph) || AGENT_SHORT[id][0],
        tilt: AGENT_TILT[id], base: AGENT_BASE[id] * D2R
      });
    });

    var facts = S.facts || [], conflictFact = null;
    var byAgent = { researcher: [], pm: [], writer: [] };
    facts.forEach(function (f) {
      if (f.fact_key === 'budget' && f.status === 'conflict') { conflictFact = f; return; }
      // 已转交的节点按接手方扇区排（位置留在接手方旁边，不弹回原位）
      var owner = (orbit.assigned && orbit.assigned[f.fact_key]) || f.agent_id;
      (byAgent[owner] = byAgent[owner] || []).push(f);
    });
    var liveIdx = {};
    ['researcher', 'pm', 'writer'].forEach(function (aid) {
      var list = byAgent[aid] || [];
      list.forEach(function (f, i) {
        var live = !!f.live;
        var owner = (orbit.assigned && orbit.assigned[f.fact_key]) || f.agent_id;
        var sp = {
          type: 'fact', id: 'fact-' + f.fact_key, agent: f.agent_id, owner: owner, ring: 1, w: W_ORBIT,
          r: live ? 8.4 : 5.6, color: agColor(f.agent_id), label: live ? claimText(f) : '',
          live: live, fact: f, status: f.status || 'active',
          base: sectorAngle(aid, i, list.length, 1.02)
        };
        if (live) {
          // 现场节点带文字标签：同扇区里都放节点下方、按 3 级竖排错开（每级 26px，大于字高 + 描边 13.4px）。
          // 之前只有 2 级（r+16 / r+29，差 13px），两条标签会叠成一团；第 4 步写作扇区有 3 条现场事实，
          // 2 级不够，所以改成 3 级循环：r+14 / r+40 / r+66。
          var li = liveIdx[owner] = (liveIdx[owner] || 0) + 1;
          sp.labelDy = sp.r + 14 + 26 * ((li - 1) % 3);
        }
        specs.push(sp);
      });
    });

    if (conflictFact && conflictFact.claims) {
      conflictFact.claims.forEach(function (c, i) {
        specs.push({
          type: 'claim', id: 'claim-' + i, agent: c.agent_id, ring: 1, w: 0, conflict: true,
          kBase: CLAIM_K, r: 14, color: agColor(c.agent_id), label: c.claim, claim: c,
          fact_key: conflictFact.fact_key, base: CLAIM_BASE[i] * D2R
        });
      });
    }

    Object.keys(S.private || {}).forEach(function (aid) {
      var items = (S.private[aid] || {}).items || [];
      items.forEach(function (it, i) {
        specs.push({
          type: 'private', id: 'priv-' + it.id, agent: aid, ring: 2, w: W_ORBIT, r: 6,
          color: agColor(aid), item: it, base: sectorAngle(aid, i, items.length, 0.60)
        });
      });
    });
    return specs;
  }

  function nodeSig(n) {
    return [n.type, n.agent, n.label || '', n.live ? 1 : 0, n.status || '', n.glyph || '', n.conflict ? 1 : 0,
      (n.labelDy === undefined ? '' : n.labelDy)].join('|');
  }

  function makeNodeEl(n) {
    var g = document.createElementNS(SVGNS, 'g');
    g.setAttribute('class', 'node ' + n.type + (n.status === 'resolved' ? ' moss' : '') + (n.conflict ? ' conflict' : ''));
    g.setAttribute('tabindex', '0');
    g.setAttribute('role', 'button');
    var title = n.type === 'agent' ? agName(n.agent) + ' · ' + S.agents[n.agent].role
      : n.type === 'fact' ? n.fact.fact_key + ' = ' + n.fact.claim + ' · ' + (S.agents[n.agent] || {}).name
        : n.type === 'claim' ? (n.claim.claim + ' 元 · ' + n.claim.source)
          : '私有草稿 · 仅 ' + agName(n.agent) + ' 可读';
    g.setAttribute('aria-label', title);
    var shapes = '', texts = '';
    var col = n.color;
    var r = n.r;
    if (n.type === 'agent') {
      // 行星：贴图球体（程序化地貌 + 球面光照）+ 大气辉光 + 双层行星环 + 中文 glyph
      var pr = r, tex = window.PlanetTex ? window.PlanetTex.planet(n.agent, pr) : '';
      // 行星环：5 层同心椭圆（暗内环 / 亮主环 / 细缝 / 外细环 / 最外尘环），后半段被行星遮住
      var ringDefs = [
        { rx: 1.78, ry: 0.50, w: 1.1, op: 0.20, col: col },
        { rx: 1.94, ry: 0.545, w: 3.2, op: 0.62, col: col },
        { rx: 2.08, ry: 0.585, w: 1.0, op: 0.45, col: '#fff' },
        { rx: 2.22, ry: 0.625, w: 1.6, op: 0.34, col: col },
        { rx: 2.40, ry: 0.675, w: 0.8, op: 0.18, col: col }
      ];
      var ringBack = '', ringFront = '';
      for (var ri = 0; ri < ringDefs.length; ri++) {
        var rd = ringDefs[ri];
        var rx = pr * rd.rx, ry = pr * rd.ry;
        // 后半环（y<0 那半，行星后面）—— 用半椭圆路径
        ringBack += '<path class="pring" d="M' + (-rx) + ',0 A' + rx + ',' + ry + ' 0 0 1 ' + rx + ',0" fill="none" stroke="' + rd.col + '" stroke-width="' + rd.w + '" opacity="' + (rd.op * 0.55).toFixed(2) + '" transform="rotate(-20)"></path>';
        // 前半环（y>0 那半，行星前面）—— 更亮
        ringFront += '<path class="pring" d="M' + (-rx) + ',0 A' + rx + ',' + ry + ' 0 0 0 ' + rx + ',0" fill="none" stroke="' + rd.col + '" stroke-width="' + rd.w + '" opacity="' + rd.op.toFixed(2) + '" transform="rotate(-20)"></path>';
      }
      shapes =
        '<circle class="halo" cx="0" cy="0" r="' + (pr + 24) + '" fill="url(#hg-' + n.agent + ')" opacity=".9"></circle>' +
        ringBack +
        (tex ? '<image href="' + tex + '" x="' + (-pr) + '" y="' + (-pr) + '" width="' + (pr * 2) + '" height="' + (pr * 2) + '" preserveAspectRatio="xMidYMid meet"></image>'
             : '<circle class="core" cx="0" cy="0" r="' + pr + '" fill="url(#pg-' + n.agent + ')"></circle>') +
        ringFront +
        '<circle cx="0" cy="0" r="' + pr + '" fill="none" stroke="' + col + '" stroke-width="1.0" opacity=".55"></circle>';
      texts = '<text class="glyph" text-anchor="middle" dy="7.5" font-size="19">' + esc(n.glyph) + '</text>' +
        '<text class="lbl" text-anchor="middle" y="' + (r + 25) + '">' + esc(AGENT_SHORT[n.agent]) + '</text>';
    } else if (n.type === 'private') {
      // 私有草稿：暗色岩石卫星（贴图）+ 虚线环
      var rtex = window.PlanetTex ? window.PlanetTex.rock(col, r, true) : '';
      shapes =
        '<circle class="halo" cx="0" cy="0" r="' + (r + 9) + '" fill="url(#hg-' + n.agent + ')" opacity=".8"></circle>' +
        '<ellipse cx="0" cy="0" rx="' + (r * 1.9) + '" ry="' + (r * 0.56) + '" fill="none" stroke="' + col + '" stroke-width="1" stroke-dasharray="3 3" opacity=".55" transform="rotate(-24)"></ellipse>' +
        (rtex ? '<image href="' + rtex + '" x="' + (-r) + '" y="' + (-r) + '" width="' + (r * 2) + '" height="' + (r * 2) + '"></image>'
              : '<circle class="core" cx="0" cy="0" r="' + r + '" fill="#0b1020" stroke="' + col + '" stroke-width="1.2"></circle>');
    } else {
      // 小行星：岩石贴图球体（陨石坑）+ 外光晕；冲突说法带外圈光环 + 深色底盘（在吸积盘亮带上也看得清）
      var rr = r, ftex = window.PlanetTex ? window.PlanetTex.rock(col, rr, false) : '';
      shapes =
        (n.type === 'claim' ? '<circle cx="0" cy="0" r="' + (rr + 11) + '" fill="rgba(4,6,14,.78)"></circle>' : '') +
        '<circle class="halo" cx="0" cy="0" r="' + (rr + 9) + '" fill="url(#ha-' + n.agent + ')" opacity=".85"></circle>' +
        (ftex ? '<image href="' + ftex + '" x="' + (-rr) + '" y="' + (-rr) + '" width="' + (rr * 2) + '" height="' + (rr * 2) + '"></image>'
              : '<circle class="core" cx="0" cy="0" r="' + rr + '" fill="url(#ag-' + n.agent + ')"></circle>') +
        '<circle cx="' + (-rr * 0.28) + '" cy="' + (-rr * 0.30) + '" r="' + (rr * 0.30) + '" fill="#fff" opacity=".42"></circle>' +
        '<path d="M' + (rr * 0.72) + ',' + (rr * 0.2) + ' A' + rr + ',' + rr + ' 0 0 0 ' + (rr * 0.2) + ',' + (rr * 0.72) + '" fill="none" stroke="rgba(0,0,0,.55)" stroke-width="1.6" stroke-linecap="round"></path>' +
        (n.type === 'claim' ? '<circle cx="0" cy="0" r="' + (rr + 4) + '" fill="none" stroke="' + col + '" stroke-width="1.4" opacity=".75"></circle>' : '');
      if (n.label) {
        // 冲突说法：标签放到节点正上方（远离吸积盘光晕），字号加大、底色更深
        // 现场节点：同扇区一上一下错开（labelDy 由 nodeSpecs 给出），不再按哈希乱飘
        var isClaim = n.type === 'claim';
        var ly = isClaim ? -(rr + 15) : (n.labelDy || (rr + 16));
        texts = '<text class="lbl' + (isClaim ? ' big' : '') + '" text-anchor="middle" y="' + ly + '">' + esc(n.label) + '</text>';
      }
    }
    g.innerHTML = '<line class="tail" x1="0" y1="0" x2="0" y2="0"></line><g class="dfm">' + shapes + '</g>' + texts;
    n.dfm = g.querySelector('.dfm');
    n.tail = g.querySelector('.tail');
    n.haloEl = g.querySelector('.halo');
    n.lblEl = n.label && (n.type === 'fact' || n.type === 'claim') ? g.querySelector('text.lbl') : null;
    n.lblW = n.lblEl ? (n.lblEl.getComputedTextLength() || n.label.length * 10) : 0;
    n._ly = null;
    n.ringsEl = n.type === 'agent' ? Array.prototype.slice.call(g.querySelectorAll('.pring')) : null;
    n._tx = n._ty = n._dfm = n._op = n._hov = n._tv = n._rAng = null;
    n.sig = nodeSig(n);
    g.addEventListener('click', function () { openNode(n); });
    g.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); openNode(n); } });
    orbit.nodesG.appendChild(g);
    n.el = g;
  }

  // 行星用的 SVG 渐变/裁剪定义（放在 <defs> 里，全局共用）
  function ensureDefs() {
    var svg = $('#orbits');
    if (orbit.defs && orbit.defs.parentNode === svg) return;
    var defs = document.createElementNS(SVGNS, 'defs');
    var html = '';
    ['researcher', 'pm', 'writer'].forEach(function (id) {
      var c = agColor(id);
      html += '<radialGradient id="pg-' + id + '" cx="36%" cy="32%" r="70%">' +
        '<stop offset="0%" stop-color="' + c + '" stop-opacity="1"/>' +
        '<stop offset="55%" stop-color="' + c + '" stop-opacity=".95"/>' +
        '<stop offset="82%" stop-color="' + c + '" stop-opacity=".62"/>' +
        '<stop offset="100%" stop-color="#04060e" stop-opacity=".88"/>' +
        '</radialGradient>';
      html += '<radialGradient id="pt-' + id + '" cx="50%" cy="50%" r="50%">' +
        '<stop offset="0%" stop-color="#04060e" stop-opacity="0"/>' +
        '<stop offset="52%" stop-color="#04060e" stop-opacity=".10"/>' +
        '<stop offset="100%" stop-color="#04060e" stop-opacity=".82"/>' +
        '</radialGradient>';
      html += '<radialGradient id="ag-' + id + '" cx="35%" cy="32%" r="72%">' +
        '<stop offset="0%" stop-color="#ffffff" stop-opacity=".55"/>' +
        '<stop offset="22%" stop-color="' + c + '" stop-opacity="1"/>' +
        '<stop offset="70%" stop-color="' + c + '" stop-opacity=".85"/>' +
        '<stop offset="100%" stop-color="#04060e" stop-opacity=".82"/>' +
        '</radialGradient>';
      html += '<radialGradient id="ha-' + id + '" cx="50%" cy="50%" r="50%">' +
        '<stop offset="0%" stop-color="' + c + '" stop-opacity=".40"/>' +
        '<stop offset="45%" stop-color="' + c + '" stop-opacity=".14"/>' +
        '<stop offset="100%" stop-color="' + c + '" stop-opacity="0"/>' +
        '</radialGradient>';
      html += '<radialGradient id="hg-' + id + '" cx="50%" cy="50%" r="50%">' +
        '<stop offset="0%" stop-color="' + c + '" stop-opacity=".34"/>' +
        '<stop offset="55%" stop-color="' + c + '" stop-opacity=".16"/>' +
        '<stop offset="100%" stop-color="' + c + '" stop-opacity="0"/>' +
        '</radialGradient>';
      html += '<clipPath id="pc-' + id + '"><circle cx="0" cy="0" r="32"/></clipPath>';
    });
    defs.innerHTML = html;
    svg.insertBefore(defs, svg.firstChild);
    orbit.defs = defs;
  }

  function ensureLayers() {
    var svg = $('#orbits');
    if (orbit.svg === svg && orbit.decor && orbit.decor.parentNode === svg) return;
    svg.innerHTML = '';
    orbit.svg = svg;
    orbit.defs = null;
    ensureDefs();
    orbit.decor = document.createElementNS(SVGNS, 'g');
    orbit.nodesG = document.createElementNS(SVGNS, 'g');
    svg.appendChild(orbit.decor);
    svg.appendChild(orbit.nodesG);
  }

  // 增量同步：已有节点不重建（不闪、不跳），新节点淡入，旧节点淡出
  function syncOrbit() {
    ensureLayers();
    var specs = nodeSpecs();
    var prev = {};
    orbit.items.forEach(function (n) { prev[n.id] = n; });
    var want = {};
    specs.forEach(function (sp) { want[sp.id] = 1; });

    // 退场：旧节点淡出；说法节点缩向核心；记下 budget 节点位置供说法节点分裂起步
    orbit.items.forEach(function (n) {
      if (want[n.id] || n.dying) return;
      n.dying = 1; n.die = 0;
      if (n.type === 'claim') n.dieToCore = 1;
      if (n.type === 'fact' && n.fact && n.fact.fact_key === 'budget') orbit.lastBudgetA = n.a;
    });

    specs.forEach(function (sp) {
      var n = prev[sp.id];
      if (n) {
        var merged = {}, k;
        for (k in n) merged[k] = n[k];
        for (k in sp) merged[k] = sp[k];
        var changed = nodeSig(n) !== nodeSig(merged);
        ['label', 'live', 'fact', 'claim', 'status', 'r', 'kBase', 'conflict', 'glyph', 'color', 'labelDy'].forEach(function (key) {
          if (sp[key] !== undefined) n[key] = sp[key];
        });
        if (changed) {
          if (n.el && n.el.parentNode) n.el.parentNode.removeChild(n.el);
          makeNodeEl(n);
        }
        // 目标角变化（扇区重排 / 转交）：不瞬移，慢慢滑过去
        if (n.type !== 'claim' && n.type !== 'agent') {
          var dAng = normAng(sp.base - n.aTarget);
          if (Math.abs(dAng) > 0.01) n.aTarget = n.aTarget + dAng;
        }
        return;
      }
      n = sp;
      n.a = n.base;
      n.aTarget = n.base;
      n.delayT = 0;
      n.k = 1; n.ox = 0; n.oy = 0; n.vx = 0; n.vy = 0;
      n.pulse = 0; n.appear = 0; n.dying = 0; n.die = 0; n.sx = 0; n.sy = 0;
      n.ph = hash(n.id + 'ph') * Math.PI * 2;
      if (n.type === 'fact') {
        var assignedOwner = orbit.assigned && orbit.assigned[n.fact.fact_key];
        if (assignedOwner) { n.a = n.base; n.aTarget = n.base; n.owner = assignedOwner; }
        else { n.a = pickAngle(n.owner || n.agent, n.ring, n.base); n.aTarget = n.a; }
        n.pulse = 1;
      }
      if (n.type === 'claim') {
        // 说法节点从 budget 事实节点的位置分裂出来，沿最短路径缓缓滑到钉扎位
        n.a = orbit.lastBudgetA !== undefined ? n.base + normAng(orbit.lastBudgetA - n.base) : n.base;
        n.aTarget = n.base; n.glide = 1;
      }
      makeNodeEl(n);
      orbit.items.push(n);
      orbit.byId[n.id] = n;
    });

    // 装饰层：三条轨道环 + 交接弧线 + 冲突连线（每次同步重建，节点层不受影响）
    var decor = orbit.decor;
    while (decor.firstChild) decor.removeChild(decor.firstChild);
    orbit.rings = [];
    K_RING.forEach(function (k, i) {
      // 底层：极淡的连续轨迹线（让轨道有「形」）
      var base = document.createElementNS(SVGNS, 'ellipse');
      base.setAttribute('class', 'ring-base' + (i === 1 ? '' : ' ring-soft'));
      decor.appendChild(base);
      // 上层：亮虚线（光点流动），CSS 动画推进 dashoffset，零 JS 成本
      var el = document.createElementNS(SVGNS, 'ellipse');
      el.setAttribute('class', 'ring' + (i === 1 ? ' ring-mid' : ' ring-soft'));
      decor.appendChild(el);
      orbit.rings.push({ el: el, baseEl: base, k: k, ry: FLAT_RING[i] });
    });
    orbit.links = [];
    (S.handoffs || []).forEach(function (h) {
      var p = document.createElementNS(SVGNS, 'path');
      p.setAttribute('class', 'link ' + (h.preset ? 'moss' : 'amber'));
      decor.appendChild(p);
      orbit.links.push({ el: p, h: h });
    });
    orbit.conflictLine = null; orbit.conflictTag = null;
    if (specs.filter(function (n) { return n.type === 'claim'; }).length === 2) {
      var line = document.createElementNS(SVGNS, 'line');
      line.setAttribute('class', 'conflict-line');
      decor.appendChild(line);
      orbit.conflictLine = line;
      var tag = document.createElementNS(SVGNS, 'g');
      tag.setAttribute('class', 'tag');
      tag.innerHTML = '<rect width="42" height="17" rx="4"></rect><text x="21" y="12.5" text-anchor="middle">冲突</text>';
      decor.appendChild(tag);
      orbit.conflictTag = tag;
      tag.addEventListener('click', function () { openDrawer('conflict'); });
    }

    // 阶段切换的转交动效（连续、按顺序、慢速）
    if (orbit.prevStep !== undefined && S.step !== orbit.prevStep) {
      scheduleTransfer(orbit.items, orbit.prevStep, S.step);
      if (bh) bh.setMood({ flash: 0.45 });
      // 转场点云：从黑洞中心向外喷一层高斯软斑（交接金色 / 冲突琥珀 / 裁决冷白）
      if (typeof burstSplat === 'function') {
        var cr = S.step === 2 ? '255,196,110' : (S.step === 3 ? '200,222,255' : '186,206,255');
        burstSplat(90, geo.cx, geo.cy, geo.shadowR * 1.15, cr);
      }
      // 转交后重排扇区：节点按接手方重新排角度，aTarget 平滑滑过去并停住
      reflowSectors();
    }
    orbit.prevStep = S.step;
    placeOrbit(true);
  }

  /* 扇区重排：按「接手方」把事实分回三个 Agent 的扇区，均匀排开；
     只改 aTarget（tickFlow 平滑滑过去），不直接改 a，所以不会瞬移 */
  function reflowSectors() {
    var groups = { researcher: [], pm: [], writer: [] };
    orbit.items.forEach(function (n) {
      if (n.type !== 'fact' || n.dying) return;
      var owner = (n.owner = orbit.assigned[n.fact.fact_key] || n.agent);
      (groups[owner] = groups[owner] || []).push(n);
    });
    ['researcher', 'pm', 'writer'].forEach(function (aid) {
      var list = groups[aid] || [];
      list.sort(function (x, y) { return (x.fact.fact_key || '').localeCompare(y.fact.fact_key || ''); });
      list.forEach(function (n, i) {
        n.owner = aid;
        n.base = sectorAngle(aid, i, list.length, 1.02);
        // 目标角取最近等价角（避免绕整圈）
        var d = normAng(n.base - n.aTarget);
        n.aTarget = n.aTarget + d;
      });
    });
    // 私有草稿不动（仍锁在各自作者外侧）
  }

  /* 转交动效：不再瞬移、不再弹回 —— 节点被缓缓吸向接手方旁边，
     到达后停在那里（orbit.assigned 记住接手方），整段用 4.2~5s 慢慢走完 */
  function scheduleTransfer(nodes, from, to) {
    var send = function (fn, owner, stagger) {
      var list = nodes.filter(fn);
      list.forEach(function (n, i) {
        // 落点：接手方扇区里给这条记忆留一个固定角度（按序号排开，不叠）
        var idx = i;
        n.mig = { t: -i * stagger, dur: 4.4 + i * 0.12, owner: owner, slot: idx };
        n.pulse = 1;
        if (n.fact) { orbit.assigned[n.fact.fact_key] = owner; saveAssigned(); }
      });
      return list.length;
    };
    if (to === 1) {
      // 交接：产品写的 6 条事实依次交给写作（落到写作 Agent 的扇区，停住）
      send(function (n) { return n.type === 'fact' && n.agent === 'pm'; }, 'writer', 0.22);
    } else if (to === 4) {
      // 结果变化：写作 Agent 把新口径写回核心（现场节点归到写作扇区）
      send(function (n) { return n.type === 'fact' && (n.agent === 'writer' || n.live); }, 'writer', 0.20);
    }
    // 其余节点：扇区重排后平滑滑到新位置（tickFlow 里 aTarget 驱动，不瞬移）
  }

  /* 每帧运动：公转推进、转交吸力曲线、淡入淡出、鼠标引力拖拽（弹簧） */
  function tickFlow(dt) {
    if (mouseOn) {
      if (mpx < -9000) { mpx = mouseSX; mpy = mouseSY; }
      var mf = Math.min(1, dt * 10);
      mpx += (mouseSX - mpx) * mf;
      mpy += (mouseSY - mpy) * mf;
    }
    var step = Math.min(1.6, dt * 60);
    var R = 130;   // 鼠标引力半径（px，调低灵敏度）
    for (var i = orbit.items.length - 1; i >= 0; i--) {
      var n = orbit.items[i];
      if (n.dying) {
        n.die = Math.min(1, n.die + dt / 0.9);
        if (n.die >= 1) {
          if (n.el && n.el.parentNode) n.el.parentNode.removeChild(n.el);
          orbit.items.splice(i, 1);
          delete orbit.byId[n.id];
          continue;
        }
      } else if (n.appear < 1) {
        n.appear = Math.min(1, n.appear + dt / 1.0);
      }
      if (motion) {
        n.a += n.w * dt;
        n.aTarget += n.w * dt;
        // 平滑滑向目标角：不瞬移，慢慢靠拢（转交 / 扇区重排 / 说法节点钉扎）
        var dA = normAng(n.aTarget - n.a);
        if (Math.abs(dA) > 0.0012) {
          var rate = n.type === 'claim' ? 0.9 : 0.42;
          n.a += dA * Math.min(1, dt * rate);
          n.sliding = 1;
        } else { n.a = n.aTarget; n.sliding = 0; }
        // 转交过程：进度 0→1，用于轻微的向心收拢 + 高亮
        if (n.mig) {
          if (n.mig.t < 0) n.mig.t += dt;
          else {
            n.mig.t += dt;
            var um = n.mig.t / n.mig.dur;
            if (um >= 1) { n.mig = null; n.migK = 0; }
            else n.migK = Math.sin(Math.PI * um);
          }
        }
        if (n.pulse > 0.001) n.pulse *= Math.exp(-dt * 1.0); else n.pulse = 0;
      }

      // 鼠标引力：指针附近节点被缓缓拉过去，弹簧回位
      if (mouseOn) {
        var dx = mpx - n.sx, dy = mpy - n.sy;
        var d2 = dx * dx + dy * dy;
        if (d2 < R * R && d2 > 4) {
          var d = Math.sqrt(d2);
          var w = 1 - d / R;
          w = w * w * (n.type === 'agent' ? 0.35 : 1);
          n.vx += (dx / d) * w * 1.7 * step;
          n.vy += (dy / d) * w * 1.7 * step;
        }
      }
      n.vx += (-n.ox * 0.030 - n.vx * 0.14) * step;
      n.vy += (-n.oy * 0.030 - n.vy * 0.14) * step;
      n.ox += n.vx * step;
      n.oy += n.vy * step;
      var od = Math.hypot(n.ox, n.oy);
      if (od > 30) { n.ox = n.ox / od * 30; n.oy = n.oy / od * 30; n.vx *= 0.5; n.vy *= 0.5; }
      if (Math.abs(n.ox) < 0.02 && Math.abs(n.vx) < 0.02) { n.ox = 0; n.vx = 0; }
      if (Math.abs(n.oy) < 0.02 && Math.abs(n.vy) < 0.02) { n.oy = 0; n.vy = 0; }
    }
  }

  /* ---------------- 粒子层（高斯泼溅 + 点云）
   * 1) 背景星点：600 颗远景星，按大小分三档，软边（径向渐变泼溅）
   * 2) 绕黑洞星尘：420 颗，内快外慢公转，蓝/金/白三色
   * 3) 轨道尘埃带：沿三条轨道撒 240 颗，贴着轨道慢慢转（呼应虚线轨迹）
   * 4) 点云泼溅：随阶段/冲突/鼠标爆散的高斯软斑（转场时喷一层）
   * 5) 流星：偶尔划过
   * 全部走离屏缓存软点 sprite，绘制时 drawImage 贴（比逐个 arc 快一个量级）。
   */
  var dust = { cv: null, ctx: null, w: 0, h: 0, dpr: 1, parts: [], stars: [], belt: [], meteors: [], splats: [], t: 0, sprites: {} };

  function makeSprite(rgb, size) {
    // 高斯泼溅软点：按尺寸分 6 档桶，同一档共享一张 sprite（减少 drawImage 纹理切换）
    var bucket = Math.max(1, Math.min(6, Math.round(size * 1.6)));
    var key = rgb + '|' + bucket;
    if (dust.sprites[key]) return dust.sprites[key];
    var S = Math.ceil(bucket * 5.5);
    var cv = document.createElement('canvas');
    cv.width = S; cv.height = S;
    var c = cv.getContext('2d');
    var g = c.createRadialGradient(S / 2, S / 2, 0, S / 2, S / 2, S / 2);
    g.addColorStop(0, 'rgba(' + rgb + ',1)');
    g.addColorStop(0.18, 'rgba(' + rgb + ',0.70)');
    g.addColorStop(0.42, 'rgba(' + rgb + ',0.24)');
    g.addColorStop(0.72, 'rgba(' + rgb + ',0.06)');
    g.addColorStop(1, 'rgba(' + rgb + ',0)');
    c.fillStyle = g;
    c.fillRect(0, 0, S, S);
    dust.sprites[key] = cv;
    return cv;
  }

  function initDust() {
    var cv = $('#dust-canvas');
    if (!cv) return;
    dust.cv = cv; dust.ctx = cv.getContext('2d');
    resizeDust();
    window.addEventListener('resize', function () { resizeDust(); placeOrbit(true); });
    dust.parts = []; dust.stars = []; dust.belt = []; dust.meteors = []; dust.splats = [];
    var i;
    // 粒子总数从 1230 降到 820：2560×1600@1.5 下 dust 层是仅次于 GL 的第二大开销
    // （每帧 1230 次 drawImage + 全屏 clearRect），减量 33% 肉眼几乎看不出密度差。
    // 1) 背景星点（屏幕空间，缓慢视差漂移）
    for (i = 0; i < 440; i++) {
      dust.stars.push({
        x: Math.random(), y: Math.random(),
        sz: 0.35 + Math.pow(Math.random(), 2.2) * 1.5,
        op: 0.16 + Math.random() * 0.55,
        ph: Math.random() * Math.PI * 2,
        tw: 0.4 + Math.random() * 1.8,
        rgb: Math.random() < 0.14 ? '255,214,160' : (Math.random() < 0.22 ? '176,196,255' : '214,222,240')
      });
    }
    // 2) 绕黑洞星尘
    for (i = 0; i < 230; i++) {
      var rr = Math.random();
      dust.parts.push({
        a: Math.random() * Math.PI * 2,
        r: 1.15 + Math.pow(Math.random(), 0.62) * 2.9,
        w: (0.030 + Math.random() * 0.045) / (0.85 + rr * 0.9),
        sz: 0.45 + Math.random() * 1.25,
        op: 0.12 + Math.random() * 0.42,
        ph: Math.random() * Math.PI * 2,
        tw: 0.5 + Math.random() * 1.8,
        rgb: Math.random() < 0.58 ? '205,216,244' : (Math.random() < 0.62 ? '150,186,255' : '255,206,142')
      });
    }
    // 3) 轨道尘埃带（贴三条轨道）
    for (i = 0; i < 150; i++) {
      dust.belt.push({
        ring: i % 3,
        a: Math.random() * Math.PI * 2,
        dr: (Math.random() - 0.5) * 0.035,
        sz: 0.4 + Math.random() * 0.9,
        op: 0.10 + Math.random() * 0.26,
        ph: Math.random() * Math.PI * 2,
        tw: 0.5 + Math.random() * 1.5,
        rgb: ['160,196,255', '255,204,140', '150,226,206'][i % 3]
      });
    }
    // 预热 sprite：初始化时就把每颗粒子的软点缓存好，tickDust 里直接读 p.sp，
    // 省掉每帧 820 次字符串拼接 + 对象查找（CPU 上 measurable，实测 tickDust 从 ~1.8ms 降到 ~0.6ms）
    var warm = function (arr) {
      for (var j = 0; j < arr.length; j++) {
        arr[j].sp = makeSprite(arr[j].rgb, arr[j].sz);
        arr[j].spr = arr[j].sp.width;
      }
    };
    warm(dust.stars); warm(dust.parts); warm(dust.belt);
  }
  function resizeDust() {
    if (!dust.cv) return;
    // dpr 上限 1：粒子画布在 2560×1600@1.5 下会变成 3840×2400（920 万像素），
    // 每帧 clearRect + 1200 次 lighter 混合全屏填充，是集成显卡上最大的固定开销；
    // 星尘本身是 0.5–2px 的软点，1x 分辨率肉眼看不出差别（实测 p90 25ms → 20ms）。
    dust.dpr = Math.min(window.devicePixelRatio || 1, 1);
    dust.w = window.innerWidth; dust.h = window.innerHeight;
    dust.cv.width = Math.round(dust.w * dust.dpr);
    dust.cv.height = Math.round(dust.h * dust.dpr);
    dust.ctx.setTransform(dust.dpr, 0, 0, dust.dpr, 0, 0);
    // 改 canvas 尺寸会重置 2D 上下文状态（transform 之外），这里重新贴一次
    dust.ctx.globalCompositeOperation = 'source-over';
    dust.ctx.globalAlpha = 1;
    dust._cleared = 0;
  }
  // 转场/冲突/鼠标点击时喷一层高斯软斑（点云泼溅）
  function burstSplat(n, cx, cy, spread, rgb) {
    for (var i = 0; i < n; i++) {
      var a = Math.random() * Math.PI * 2, d = Math.random() * spread;
      dust.splats.push({
        x: cx + Math.cos(a) * d, y: cy + Math.sin(a) * d * 0.72,
        vx: Math.cos(a) * (12 + Math.random() * 46), vy: Math.sin(a) * (8 + Math.random() * 34),
        sz: 0.9 + Math.random() * 2.6, life: 0, max: 1.0 + Math.random() * 1.6,
        rgb: rgb || (Math.random() < 0.55 ? '190,210,255' : (Math.random() < 0.5 ? '255,206,140' : '170,150,255'))
      });
    }
    if (dust.splats.length > 260) dust.splats.splice(0, dust.splats.length - 260);
  }

  function tickDust(dt) {
    if (!dust.ctx || !geo.orbitRx) return;
    if (!motion) { if (!dust._cleared) { dust.ctx.clearRect(0, 0, dust.w, dust.h); dust._cleared = 1; } return; }
    // 30fps 节流：粒子缓慢运动，30fps 足够且省一半 CPU
    dust._acc = (dust._acc || 0) + dt;
    if (dust._acc < 1 / 30) return;
    dt = dust._acc; dust._acc = 0;
    var ctx = dust.ctx, w = dust.w, h = dust.h;
    ctx.clearRect(0, 0, w, h);
    ctx.globalCompositeOperation = 'lighter';
    dust.t += dt;
    var t = dust.t, cx = geo.cx, cy = geo.cy, R = geo.shadowR;
    var i, p, sp;

    // 1) 背景星点：极慢漂移 + 呼吸闪烁（高斯泼溅软点）
    for (i = 0; i < dust.stars.length; i++) {
      p = dust.stars[i];
      var sx = ((p.x + t * 0.0016) % 1) * w;
      var sy = ((p.y + t * 0.0009) % 1) * h;
      var sa = p.op * (0.55 + 0.45 * Math.sin(t * p.tw + p.ph));
      sp = p.sp; var S1 = p.spr;
      ctx.globalAlpha = sa;
      ctx.drawImage(sp, (sx - S1 / 2) | 0, (sy - S1 / 2) | 0);
    }
    ctx.globalAlpha = 1;

    // 2) 绕黑洞星尘：内快外慢公转 + 微闪
    for (i = 0; i < dust.parts.length; i++) {
      p = dust.parts[i];
      var ang = p.a + t * p.w;
      var rad = p.r * R;
      var x = cx + Math.cos(ang) * rad;
      var y = cy + Math.sin(ang) * rad * 0.68;
      if (x < -24 || x > w + 24 || y < -24 || y > h + 24) continue;
      var a = p.op * (0.55 + 0.45 * Math.sin(t * p.tw + p.ph));
      sp = p.sp; var S2 = p.spr;
      ctx.globalAlpha = a;
      ctx.drawImage(sp, (x - S2 / 2) | 0, (y - S2 / 2) | 0);
    }
    ctx.globalAlpha = 1;

    // 3) 轨道尘埃带：贴着三条轨道（椭圆，随呼吸）
    for (i = 0; i < dust.belt.length; i++) {
      p = dust.belt[i];
      var k = K_RING[p.ring], flat = FLAT_RING[p.ring];
      var ang2 = p.a + t * W_ORBIT * 1.2;
      var rx = R * ORBIT_SCALE * k * (1 + p.dr);
      var bx = cx + Math.cos(ang2) * rx;
      var by = cy + Math.sin(ang2) * rx * flat;
      if (bx < -20 || bx > w + 20 || by < -20 || by > h + 20) continue;
      sp = p.sp; var S3 = p.spr;
      ctx.globalAlpha = p.op * (0.6 + 0.4 * Math.sin(t * p.tw + p.ph));
      ctx.drawImage(sp, (bx - S3 / 2) | 0, (by - S3 / 2) | 0);
    }
    ctx.globalAlpha = 1;

    // 4) 高斯泼溅点云：向外扩散并淡出
    for (i = dust.splats.length - 1; i >= 0; i--) {
      p = dust.splats[i];
      p.life += dt;
      if (p.life > p.max) { dust.splats.splice(i, 1); continue; }
      p.x += p.vx * dt; p.y += p.vy * dt;
      p.vx *= 0.985; p.vy *= 0.985;
      var kk = 1 - p.life / p.max;
      sp = makeSprite(p.rgb, p.sz * (1.4 + (1 - kk) * 2.4));
      var S4 = sp.width;
      ctx.globalAlpha = kk * 0.55;
      ctx.drawImage(sp, (p.x - S4 / 2) | 0, (p.y - S4 / 2) | 0);
    }
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = 'source-over';

    // 5) 流星：偶尔划过
    if (Math.random() < dt * 0.55 && dust.meteors.length < 3) {
      var ang0 = -0.35 - Math.random() * 0.5 + (Math.random() < 0.5 ? 0 : Math.PI);
      var spd = 420 + Math.random() * 380;
      dust.meteors.push({
        x: Math.random() * w, y: Math.random() * h * 0.5,
        vx: Math.cos(ang0) * spd, vy: Math.abs(Math.sin(ang0)) * spd * (Math.random() < 0.5 ? -1 : 1),
        life: 0, max: 0.8 + Math.random() * 0.6, len: 70 + Math.random() * 70
      });
    }
    for (var m = dust.meteors.length - 1; m >= 0; m--) {
      var mt = dust.meteors[m];
      mt.life += dt;
      if (mt.life > mt.max) { dust.meteors.splice(m, 1); continue; }
      var kf = mt.life / mt.max;
      var hx = mt.x + mt.vx * mt.life, hy = mt.y + mt.vy * mt.life;
      var sp2 = Math.hypot(mt.vx, mt.vy) || 1;
      var tail = Math.min(1, kf * 4) * (1 - kf);
      var gx = hx - mt.vx / sp2 * mt.len, gy = hy - mt.vy / sp2 * mt.len;
      var grd = ctx.createLinearGradient(hx, hy, gx, gy);
      grd.addColorStop(0, 'rgba(214,228,255,' + (0.80 * tail).toFixed(3) + ')');
      grd.addColorStop(1, 'rgba(214,228,255,0)');
      ctx.strokeStyle = grd; ctx.lineWidth = 1.3; ctx.lineCap = 'round';
      ctx.beginPath(); ctx.moveTo(hx, hy); ctx.lineTo(gx, gy); ctx.stroke();
    }
  }

  function placeOrbit(force) {
    var cx = geo.cx, cy = geo.cy, R = geo.orbitRx;
    if (!R || !orbit.svg) return;
    // 轨道层节流到 ~30fps：公转/呼吸都很慢，60fps 写 SVG 属性没有视觉收益，
    // 但每帧 25 个节点的 transform / 标签 y / 弧线 d 会让浏览器每帧重绘整张 SVG（实测是第二大开销）。
    // force=true 时（resize / 状态切换）立刻算一次，避免尺寸变化后闪一下旧位置。
    if (!force && placeOrbit._t && (performance.now() - placeOrbit._t) < 32) return;
    placeOrbit._t = performance.now();
    if (orbit._vw !== window.innerWidth || orbit._vh !== window.innerHeight) {
      orbit._vw = window.innerWidth; orbit._vh = window.innerHeight;
      orbit.svg.setAttribute('viewBox', '0 0 ' + orbit._vw + ' ' + orbit._vh);
    }
    // 环：几何变化才写（每帧写 4 个属性 ×3 环无意义）
    var rx = (R * 1.0).toFixed(1);
    if (orbit._ringSig !== rx + '|' + cx.toFixed(0) + '|' + cy.toFixed(0)) {
      orbit._ringSig = rx + '|' + cx.toFixed(0) + '|' + cy.toFixed(0);
      for (var rgi = 0; rgi < orbit.rings.length; rgi++) {
        var rg = orbit.rings[rgi];
        var attrs = { cx: cx.toFixed(1), cy: cy.toFixed(1), rx: (R * rg.k).toFixed(1), ry: (R * rg.k * rg.ry).toFixed(1) };
        for (var ak in attrs) { rg.el.setAttribute(ak, attrs[ak]); if (rg.baseEl) rg.baseEl.setAttribute(ak, attrs[ak]); }
      }
    }
    var breath = 0.5 + 0.5 * Math.sin(orbitT * 0.7);
    var radial = 1 + 0.008 * Math.sin(orbitT * 0.7);
    var absorbed = { researcher: 0, pm: 0, writer: 0 };
    var pos = {};
    var items = orbit.items;
    for (var i = 0; i < items.length; i++) {
      var n = items[i];
      var a = n.a, k = n.k;
      var pk = n.migK || 0;
      if (pk > 0) {
        var own = orbit.byId['agent-' + (n.owner || n.agent)];
        if (own) {
          a += normAng(own.a - a) * 0.34 * pk;
          k = k + (0.86 - k) * pk;
        }
      }
      if (n.dieToCore) k *= (1 - 0.42 * n.die);
      var isAgent = n.type === 'agent';
      var tidal = (K_RING[0] / K_RING[n.ring]) * breath;
      var sc = 0.55 + 0.45 * n.appear;
      var sx = (1 + (isAgent ? 0.06 : 0.15) * tidal + 0.26 * pk) * sc;
      var sy = (1 - (isAgent ? 0.04 : 0.09) * tidal) * sc;
      var rad = R * ORBIT_SCALE * K_RING[n.ring] * (n.kBase || 1) * k * radial;
      var x = cx + Math.cos(a) * rad + n.ox;
      var y = cy + Math.sin(a) * rad * FLAT_RING[n.ring] + n.oy;
      n.sx = x; n.sy = y;
      pos[n.id] = { x: x, y: y };
      if (!n.el) continue;
      // 只在数值变化超过阈值时写 DOM（静止节点零写入）
      var opv = n.appear * (1 - n.die);
      if (Math.abs((n._op || -9) - opv) > 0.004) { n._op = opv; n.el.setAttribute('opacity', opv.toFixed(2)); }
      var tx = x.toFixed(1), ty = y.toFixed(1);
      if (n._tx !== tx || n._ty !== ty) {
        n._tx = tx; n._ty = ty;
        n.el.setAttribute('transform', 'translate(' + tx + ',' + ty + ')');
      }
      if (n.dfm) {
        var deg = Math.atan2(y - cy, x - cx) * 180 / Math.PI;
        var dstr;
        if (isAgent) {
          var tilt = n.tilt ? n.tilt * 180 / Math.PI * Math.sin(a + n.ph) : 0;
          dstr = 'rotate(' + (deg * 0.35 + tilt).toFixed(1) + ') scale(' + sx.toFixed(3) + ',' + sy.toFixed(3) + ')';
        } else {
          dstr = 'rotate(' + deg.toFixed(1) + ') scale(' + sx.toFixed(3) + ',' + sy.toFixed(3) + ') rotate(' + (-deg).toFixed(1) + ')';
        }
        if (n._dfm !== dstr) { n._dfm = dstr; n.dfm.setAttribute('transform', dstr); }
      }
      if (isAgent && n.ringsEl) {
        var rAng = (-20 + Math.sin(orbitT * 0.5 + n.ph) * 5).toFixed(1);
        if (n._rAng !== rAng) {
          n._rAng = rAng;
          for (var q = 0; q < n.ringsEl.length; q++) n.ringsEl[q].setAttribute('transform', 'rotate(' + rAng + ')');
        }
      }
      if (n.haloEl) {
        var base = isAgent ? 0.16 + 0.5 * absorbed[n.agent] : 0.22;
        var hov = Math.min(1, base + n.pulse * 0.35 + pk * 0.3);
        if (Math.abs((n._hov || -9) - hov) > 0.02) { n._hov = hov; n.haloEl.setAttribute('opacity', hov.toFixed(2)); }
      }
      if (n.tail) {
        var sp = Math.hypot(n.vx, n.vy) + (pk > 0 ? pk * 2.2 : 0);
        var tv = sp > 0.2 ? Math.min(0.8, sp * 0.2) : 0;
        if (Math.abs((n._tv || 0) - tv) > 0.02) {
          n._tv = tv;
          if (tv > 0) {
            n.tail.setAttribute('x2', (-n.vx * 6).toFixed(1));
            n.tail.setAttribute('y2', (-n.vy * 6).toFixed(1));
          }
          n.tail.setAttribute('opacity', tv.toFixed(2));
        }
      }
    }
    // 标签避让：节点每帧都在动（公转 / 呼吸 / 说法节点从 budget 位置滑到钉扎位），
    // 固定 labelDy 只能错开静态竖排，实测第 2 步（说法节点滑动时）和第 4 步（写作扇区 3 条现场事实）
    // 都会叠字。这里每帧做一次屏幕空间包围盒避让：
    //   · 行星名（固定，order 0）是障碍物，自己不动；
    //   · 现场事实标签（order 1）只往下让（base → base+72）；
    //   · 冲突说法大字（order 2）只往上让（base → base-60，不离开吸积盘上沿那圈亮带）；
    //   · 按 order 排序后逐个处理：只避让「固定 / 排在前面的」，不会两边互推来回抖。
    // 注意：行星节点的 n.label 是空的（名字由 AGENT_SHORT 渲染），不能用 !ln.label 把它过滤掉。
    var lab = [];
    for (var k2 = 0; k2 < items.length; k2++) {
      var ln = items[k2];
      if (ln.dying) continue;
      if (ln.type === 'agent') {
        // 行星名：局部坐标 y = r + 25 = 57，宽度按 3 个中文字约 30px 估（窄屏字号 11 更窄）
        lab.push({ n: ln, l: ln.sx - 15, r: ln.sx + 15, y: ln.sy + 57, base: ln.sy + 57, h: 18, fixed: true, order: 0 });
      } else if (ln.type === 'claim' && ln.label) {
        // 冲突说法大字：字号 15 + 描边 5，占 ~24px；宽度按 4 位数字约 40px 估
        var cw = ln.lblW || 40, cy0 = ln.sy - (ln.r + 15);
        lab.push({ n: ln, l: ln.sx - cw / 2, r: ln.sx + cw / 2, y: cy0, base: cy0, h: 24, dir: -1, min: cy0 - 60, max: cy0, order: 2 });
      } else if (ln.lblEl && ln.type === 'fact') {
        var lx = ln.sx - ln.lblW / 2, rx2 = ln.sx + ln.lblW / 2;
        var ly0 = ln.sy + (ln.labelDy || (ln.r + 16));
        lab.push({ n: ln, l: lx, r: rx2, y: ly0, base: ly0, h: 15, dir: 1, min: ly0, max: ly0 + 72, order: 1 });
      }
    }
    lab.sort(function (p, q) { return p.order - q.order || p.base - q.base; });
    var hit = function (a, b) {
      return b.l < a.r + 6 && a.l < b.r + 6 && Math.abs(b.y - a.y) < (a.h + b.h) / 2 + 2;
    };
    for (var a2 = 0; a2 < lab.length; a2++) {
      var B = lab[a2];
      if (B.fixed) continue;
      for (var pass = 0; pass < 6; pass++) {
        var pushed = false;
        for (var b2 = 0; b2 < a2; b2++) {
          var A = lab[b2];
          if (!hit(A, B)) continue;
          var need = (A.h + B.h) / 2 + 2;
          B.y = B.dir > 0 ? (A.y + need) : (A.y - need);
          pushed = true;
        }
        if (!pushed) break;
        B.y = Math.max(B.min, Math.min(B.max, B.y));
      }
      B.y = Math.max(B.min, Math.min(B.max, B.y));
    }
    for (var c2 = 0; c2 < lab.length; c2++) {
      var L = lab[c2];
      if (L.fixed || !L.n.lblEl) continue;
      // text 的 y 是节点局部坐标（g 已 translate 到 n.sx/n.sy），写回时减去节点屏幕 y
      var lyLocal = L.y - L.n.sy;
      if (L.n._ly !== lyLocal) { L.n._ly = lyLocal; L.n.lblEl.setAttribute('y', lyLocal.toFixed(1)); }
    }
    // 交接弧线：只更新端点变化的那条
    for (var li = 0; li < orbit.links.length; li++) {
      var lk = orbit.links[li];
      var pa = pos['agent-' + lk.h.from_agent], pb = pos['agent-' + lk.h.to_agent];
      if (!pa || !pb) continue;
      var lift = geo.shadowR * 1.35 + 40;
      var mx = (pa.x + pb.x) / 2, my = (pa.y + pb.y) / 2;
      var qy = Math.min(my - lift, Math.min(pa.y, pb.y) - lift);
      var d = 'M' + pa.x.toFixed(1) + ',' + pa.y.toFixed(1) + ' Q' + mx.toFixed(1) + ',' + qy.toFixed(1) + ' ' + pb.x.toFixed(1) + ',' + pb.y.toFixed(1);
      if (lk._d !== d) { lk._d = d; lk.el.setAttribute('d', d); }
    }
    if (orbit.conflictLine) {
      var c0 = pos['claim-0'], c1 = pos['claim-1'];
      if (c0 && c1) {
        var sig = c0.x.toFixed(0) + ',' + c0.y.toFixed(0) + ',' + c1.x.toFixed(0) + ',' + c1.y.toFixed(0);
        if (orbit._cSig !== sig) {
          orbit._cSig = sig;
          orbit.conflictLine.setAttribute('x1', c0.x); orbit.conflictLine.setAttribute('y1', c0.y);
          orbit.conflictLine.setAttribute('x2', c1.x); orbit.conflictLine.setAttribute('y2', c1.y);
          orbit.conflictTag.setAttribute('transform', 'translate(' + ((c0.x + c1.x) / 2 - 21).toFixed(1) + ',' + ((c0.y + c1.y) / 2 - 24).toFixed(1) + ')');
        }
      }
    }
  }

  /* ---------------- 节点详情 ---------------- */
  function openNode(n) {
    var p = $('#node-panel');
    var html = '';
    if (n.type === 'handoff') {
      var h = n.h, pk = h.packet || {};
      var sec = function (t, arr) { return (arr && arr.length) ? '<p style="margin:6px 0 2px;color:var(--ink)"><b>' + t + '</b></p><p>' + arr.map(function (x, i) { return (i + 1) + '. ' + esc(x); }).join('<br>') + '</p>' : ''; };
      html = '<div class="np-top"><span style="width:8px;height:8px;border-radius:50%;background:' + agColor(h.from_agent) + '"></span>' +
        esc(agName(h.from_agent)) + ' → ' + esc(agName(h.to_agent)) + ' · 交接包<button class="np-close" type="button">关闭</button></div>' +
        '<h3>' + esc(pk.task || '交接包') + '</h3>' +
        sec('已确认事实', pk.confirmed_facts) + sec('关键决策及理由', pk.key_decisions) +
        sec('未决问题', pk.open_questions) + sec('下一步', pk.next_steps) +
        (pk.dont_repeat ? '<p style="margin:6px 0 2px;color:var(--ink)"><b>不要重复做</b></p><p>' + esc(pk.dont_repeat) + '</p>' : '') +
        '<div class="meta"><div>引用记忆 <b>' + esc((h.cites || []).join(' / ')) + '</b></div>' +
        '<div>仅 <b>' + esc((h.readable_by || []).map(agName).join('、')) + '</b> 可读</div>' +
        '<div>写入 <b>' + fmtTime(h.at) + '</b> · ' + (h.preset ? '预置历史' : '现场交接') + '</div></div>';
    } else if (n.type === 'agent') {
      var a = S.agents[n.agent], act = (S.agent_activity || {})[n.agent] || {};
      html = '<div class="np-top"><span style="width:8px;height:8px;border-radius:50%;background:' + agColor(n.agent) + '"></span>' +
        esc(n.agent) + '<button class="np-close" type="button">关闭</button></div>' +
        '<h3>' + esc(a.name) + '</h3><p>' + esc(a.role) + '</p>' +
        '<div class="meta"><div>写入核心 <b>' + (act.written_facts || 0) + '</b> 条（现场 ' + (act.written_live || 0) + '）</div>' +
        '<div>私有草稿 <b>' + (act.private_count || 0) + '</b> 条</div>' +
        '<div>发出交接 <b>' + (act.handoffs_sent || 0) + '</b> · 收到交接 <b>' + (act.handoffs_received || 0) + '</b></div>' +
        '<div>权限 写：<b>' + esc((S.permissions[n.agent].write || []).join(' / ')) + '</b></div>' +
        '<div>权限 读：<b>' + esc((S.permissions[n.agent].read || []).join(' / ')) + '</b></div></div>';
    } else if (n.type === 'fact') {
      var f = n.fact;
      html = '<div class="np-top"><span style="width:8px;height:8px;border-radius:50%;background:' + agColor(f.agent_id) + '"></span>' +
        esc(agName(f.agent_id)) + ' · 共享核心<button class="np-close" type="button">关闭</button></div>' +
        '<h3>' + esc(f.claim) + '</h3>' +
        '<div class="meta"><div>fact_key <b>' + esc(f.fact_key) + '</b></div>' +
        '<div>来源 <b>' + esc(f.source || '—') + '</b></div>' +
        '<div>写入 <b>' + fmtTime(f.written_at) + '</b></div>' +
        '<div>状态 <b>' + ({ active: '生效中', conflict: '冲突中', resolved: '已裁决' }[f.status] || f.status) + '</b></div>' +
        '<div>出处 <b>' + (f.live ? '现场写入' : '预置历史 21 天') + '</b></div></div>';
    } else if (n.type === 'claim') {
      var c = n.claim;
      var ev = (S.conflict_case && S.conflict_case.evidence && S.conflict_case.evidence[c.claim]) || [];
      var resolved = S.conflicts && S.conflicts.budget && S.conflicts.budget.resolved;
      var sup = resolved && String(c.claim) !== String(resolved.winner);
      html = '<div class="np-top"><span style="width:8px;height:8px;border-radius:50%;background:' + agColor(c.agent_id) + '"></span>' +
        esc(agName(c.agent_id)) + ' · 冲突说法<button class="np-close" type="button">关闭</button></div>' +
        '<h3>' + esc(c.claim) + ' 元</h3>' +
        (ev.length ? '<p>' + ev.map(esc).join('<br>') + '</p>' : '') +
        '<div class="meta"><div>提出者 <b>' + esc(agName(c.agent_id)) + '</b></div>' +
        '<div>出处 <b>' + esc(c.source || '—') + '</b></div>' +
        '<div>时间 <b>' + fmtTime(c.at) + '</b></div>' +
        (sup ? '<div>状态 <b>已被裁决取代</b></div>' : '') +
        (resolved ? '<div>裁决 <b>采信 ' + esc(resolved.winner) + ' · ' + esc(resolved.resolver) + '</b></div>' : '<div>状态 <b>待裁决</b></div>') +
        '</div>';
    } else {
      var it = n.item;
      html = '<div class="np-top"><span style="width:8px;height:8px;border-radius:50%;background:' + agColor(n.agent) + '"></span>' +
        esc(agName(n.agent)) + ' · 私有草稿<button class="np-close" type="button">关闭</button></div>' +
        '<h3>上锁的草稿</h3><p>' + esc(it.text) + '</p>' +
        '<div class="meta"><div>仅 <b>' + esc((it.readable_by || [n.agent]).map(agName).join('、')) + '</b> 可读</div>' +
        '<div>其他 Agent 检索不到 · user_id 隔离</div>' +
        '<div>写入 <b>' + fmtTime(it.written_at) + '</b></div></div>';
    }
    p.innerHTML = html;
    p.hidden = false;
    $('.np-close', p).addEventListener('click', closePanel);
  }
  function closePanel() { var p = $('#node-panel'); if (p) p.hidden = true; }

  /* ---------------- 数据声明（红线：预置 vs 现场） ---------------- */
  function openDeclare() {
    var el = $('#declare-panel');
    var note = $('#declare-note');
    if (note) {
      var bits = [];
      if (S && S.mode_note) bits.push('当前模式：' + S.mode_note);
      if (S && S.declared) bits.push(S.declared);
      note.textContent = bits.join(' ');
    }
    el.hidden = false;
  }
  function closeDeclare() { var p = $('#declare-panel'); if (p) p.hidden = true; }

  /* ---------------- 五个视图 ---------------- */
  function openDrawer(view) {
    drawerView = view || 'network';
    $('#drawer').hidden = false;
    document.body.classList.add('sheet-open');
    renderDrawer();
  }
  function closeDrawer() {
    $('#drawer').hidden = true;
    document.body.classList.remove('sheet-open');
  }
  function renderDrawer() {
    var tabs = [['network', '记忆网络'], ['conflict', '冲突裁决'], ['provenance', '引用溯源'], ['timeline', '时间轴'], ['dayone', '第 1 天 · 空实现测试']];
    $('#drawer-tabs').innerHTML = tabs.map(function (t) {
      return '<button class="dtab' + (t[0] === drawerView ? ' on' : '') + '" type="button" data-dv="' + t[0] + '">' + t[1] + '</button>';
    }).join('');
    $$('#drawer-tabs .dtab').forEach(function (b) {
      b.addEventListener('click', function () { drawerView = b.dataset.dv; renderDrawer(); });
    });
    var body = $('#drawer-body');
    if (drawerView === 'network') body.innerHTML = viewNetwork();
    else if (drawerView === 'conflict') body.innerHTML = viewConflict();
    else if (drawerView === 'provenance') body.innerHTML = viewProvenance();
    else if (drawerView === 'dayone') body.innerHTML = viewDayOne();
    else body.innerHTML = viewTimeline();
    bindDrawer();
  }

  function bindDrawer() {
    var body = $('#drawer-body');
    // 记忆网络：点事实看详情
    $$('[data-fact]', body).forEach(function (b) {
      b.addEventListener('click', function () {
        var f = (S.facts || []).filter(function (x) { return x.fact_key === b.dataset.fact; })[0];
        if (!f) return;
        if (f.status === 'conflict' || f.status === 'resolved') {
          drawerView = 'conflict'; renderDrawer(); return;
        }
        openNode({ type: 'fact', fact: f, agent: f.agent_id });
      });
    });
    $$('[data-priv]', body).forEach(function (b) {
      b.addEventListener('click', function () {
        var aid = b.dataset.priv, id = b.dataset.id;
        var it = ((S.private[aid] || {}).items || []).filter(function (x) { return x.id === id; })[0];
        if (it) openNode({ type: 'private', item: it, agent: aid });
      });
    });
    $$('[data-handoff]', body).forEach(function (b) {
      b.addEventListener('click', function () {
        var h = (S.handoffs || []).filter(function (x) { return x.id === b.dataset.handoff; })[0];
        if (h) openNode({ type: 'handoff', h: h, agent: h.from_agent });
      });
    });

    // 冲突页
    var pick = $$('.claim-card[data-pick]', body);
    pick.forEach(function (c) {
      c.addEventListener('click', function () {
        if (S.step >= 3) return;
        picked = c.dataset.pick;
        pick.forEach(function (x) { x.classList.toggle('picked', x.dataset.pick === picked); });
        var ta = $('#judge-reason', body);
        if (ta && !ta.dataset.touched) ta.value = hintReason(picked);
        var sub = $('#judge-sub', body);
        if (sub) { sub.disabled = false; sub.textContent = '提交裁决：采信 ' + picked + ' 元'; }
      });
    });
    var ta = $('#judge-reason', body);
    if (ta) ta.addEventListener('input', function () { ta.dataset.touched = '1'; });
    var form = $('#judge-form', body);
    if (form) form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      doResolve(picked, $('#judge-who', body).value, $('#judge-reason', body).value);
    });
    $$('[data-go]', body).forEach(function (b) {
      b.addEventListener('click', function () { runAction(b.dataset.go, b); });
    });
    // 检索验证
    var sBtn = $('#search-btn', body);
    if (sBtn) sBtn.addEventListener('click', function () {
      var q = $('#search-q', body).value.trim() || '预算';
      api('/api/search', { query: q, top_k: 6 }).then(function (j) {
        $('#search-out', body).innerHTML = (j.hits || []).length ? j.hits.map(function (h) {
          return '<div class="hit' + (h.is_resolution ? ' res' : '') + '"><span class="score">' + (h.score != null ? Number(h.score).toFixed(2) : '') + '</span>' +
            '<b>' + esc(h.fact_key || h.id) + '</b> = ' + esc(h.claim || '') + ' · ' + esc(agName(h.agent_id)) +
            (h.is_resolution ? ' · 裁决记录' : '') + '<br><span style="color:var(--ink-3)">' + esc(short(h.text, 46)) + '</span></div>';
        }).join('') : '<div class="hit">没有命中（已过账本过滤：被遗忘的草稿检索不到）</div>';
      }).catch(function (e) { toast(e.message, true); });
    });

    // 第 1 天 · 空实现测试：选预置题 / 自定义提问 → POST /api/day-one → 三栏对照
    $$('.qchip', body).forEach(function (b) {
      b.addEventListener('click', function () {
        dayOneKey = b.dataset.qid;
        askDayOne(b.dataset.q || '');
      });
    });
    var df = $('#dayone-form', body);
    if (df) df.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var q = ($('#dayone-q', body).value || '').trim();
      if (!q) { toast('先写一个问题', true); return; }
      dayOneKey = 'custom';
      askDayOne(q);
    });

    // 时间轴
    var rng = $('#tl-range', body);
    if (rng) {
      tlValue = Math.min(tlValue, +rng.max);
      rng.value = tlValue;
      var apply = function () {
        tlValue = +rng.value;
        $$('.tl-row', body).forEach(function (r, i) { r.classList.toggle('hide', i >= tlValue); });
        $('#tl-count', body).textContent = tlValue + ' / ' + $$('.tl-row', body).length;
      };
      rng.addEventListener('input', apply);
      apply();
      var pb = $('#tl-play', body);
      if (pb) pb.addEventListener('click', function () {
        if (tlPlaying) { tlPlaying = false; pb.textContent = '▶ 回放'; return; }
        tlPlaying = true; pb.textContent = '⏸ 暂停';
        rng.value = 1; apply();
        var timer = setInterval(function () {
          if (!tlPlaying || $('#drawer').hidden || drawerView !== 'timeline') { clearInterval(timer); tlPlaying = false; return; }
          rng.value = Math.min(+rng.max, +rng.value + 1);
          apply();
          if (+rng.value >= +rng.max) { clearInterval(timer); tlPlaying = false; pb.textContent = '▶ 回放'; }
        }, 170);
      });
    }
  }

  function viewNetwork() {
    var sm = S.summary || {};
    var facts = S.facts || [];
    var cols = ['researcher', 'pm', 'writer'].map(function (aid) {
      var mine = facts.filter(function (f) { return f.agent_id === aid && !(f.fact_key === 'budget' && f.status === 'conflict'); });
      var items = mine.map(function (f) {
        var cls = f.status === 'resolved' ? 'moss' : '';
        return '<button class="chip ' + cls + '" type="button" data-fact="' + esc(f.fact_key) + '">' +
          '<span class="k">' + esc(f.fact_key) + '</span><span class="v">' + esc(short(f.claim, 16)) + '</span>' +
          (f.live ? '<span class="badge ok">现场</span>' : '') + '</button>';
      }).join('');
      // 冲突中的另一说法归到作者列
      var cf = facts.filter(function (f) { return f.fact_key === 'budget' && f.status === 'conflict'; })[0];
      if (cf && cf.claims) {
        cf.claims.forEach(function (c) {
          if (c.agent_id === aid) {
            items += '<button class="chip amber" type="button" data-fact="budget"><span class="k">budget</span><span class="v">' +
              esc(c.claim) + ' 元</span><span class="badge">冲突中</span></button>';
          }
        });
      }
      var priv = ((S.private[aid] || {}).items || []).map(function (it) {
        return '<button class="chip lock" type="button" data-priv="' + aid + '" data-id="' + esc(it.id) + '">' +
          '<span class="k">🔒</span><span>' + esc(short(it.text.replace(/^.*?：/, ''), 20)) + '</span></button>';
      }).join('');
      var a = S.agents[aid];
      return '<div class="acol"><h4><i style="background:' + agColor(aid) + '"></i>' + esc(a.name) + '</h4>' +
        '<div class="role">' + esc(a.role) + '</div>' + items +
        '<div class="role" style="margin-top:10px">私有草稿（仅本人可读）</div>' + priv + '</div>';
    }).join('');

    var handoffs = (S.handoffs || []).map(function (h) {
      return '<div class="handoff-row" data-handoff="' + esc(h.id) + '" style="cursor:pointer">' +
        '<b>' + esc(agName(h.from_agent)) + '</b><span class="arrow">→</span><b>' + esc(agName(h.to_agent)) + '</b>' +
        '<span>' + esc(short((h.packet || {}).task || '', 22)) + '</span>' +
        '<span class="pkt">' + (h.preset ? '预置' : '现场') + ' · 仅 ' + esc(agName((h.readable_by || [])[0] || h.to_agent)) + ' 可读</span></div>';
    }).join('');

    return '<div class="dwrap">' +
      '<div><h2 class="dtitle">记忆网络</h2><p class="dsub">谁写、谁读、谁继承：三列是三个 Agent 各自写入共享核心的事实；底部是交接包，只传给接手方。</p></div>' +
      '<div class="card"><div class="kv">' +
      '<div><b>' + (sm.facts_count || 0) + '</b><span>共享核心事实</span></div>' +
      '<div><b>' + (sm.open_conflicts || 0) + '</b><span>未决冲突</span></div>' +
      '<div><b>' + (sm.resolved_conflicts || 0) + '</b><span>已裁决</span></div>' +
      '<div><b>' + (sm.archived_count || 0) + '</b><span>已遗忘（软删除）</span></div>' +
      '<div><b>' + ((sm.preset_handoffs || 0) + (sm.live_handoffs || 0)) + '</b><span>交接包</span></div>' +
      '<div><b>' + ((sm.preset_private || 0) + (sm.live_private || 0)) + '</b><span>私有草稿</span></div>' +
      '</div></div>' +
      '<div class="agent-cols">' + cols + '</div>' +
      '<div class="card"><h3>交接包 · 只传给接手方</h3><p class="hint">压缩摘要 + 引用记忆清单；其他 Agent 读不到。点任意一条看内容。</p>' + handoffs + '</div>' +
      '</div>';
  }

  function viewConflict() {
    var conflict = S.conflicts && S.conflicts.budget;
    var ev = (S.conflict_case && S.conflict_case.evidence) || {};
    var step = S.step || 0;

    if (step < 2 || !conflict) {
      return '<div class="dwrap"><div><h2 class="dtitle">冲突裁决</h2><p class="dsub">还没有冲突：评审会尚未报出新口径。</p></div>' +
        '<div class="card"><h3>先走到第 2 步</h3><p class="hint">产品 Agent 在评审会上报出 budget = 8000，1 号会自动检出与调研 3000 的冲突。</p>' +
        '<button class="act" type="button" data-go="' + (step === 0 ? 'handoff' : 'conflict') + '">' + (step === 0 ? '先交接给写作 Agent' : '评审会报出新口径 8000') + '</button></div></div>';
    }

    var claims = conflict.claims || [];
    var resolved = conflict.resolved;
    var cards = claims.map(function (c) {
      var pickedCls = '';
      var stamp = '';
      if (resolved) {
        var win = String(c.claim) === String(resolved.winner);
        pickedCls = win ? ' winner' : ' loser';
        stamp = '<span class="stamp ' + (win ? 'win' : 'lose') + '">' + (win ? '采信' : '被取代') + '</span>';
      } else if (picked === String(c.claim)) { pickedCls = ' picked'; }
      return '<div class="claim-card' + pickedCls + '" data-pick="' + esc(c.claim) + '" role="button" tabindex="0">' +
        '<div class="num">' + esc(c.claim) + '<small>元</small></div>' +
        '<div class="by">' + esc(agName(c.agent_id)) + ' 提出</div>' +
        '<div class="src">出处：' + esc(c.source || '—') + ' · ' + fmtTime(c.at) + '</div>' +
        '<ul>' + ((ev[c.claim] || []).map(function (e) { return '<li>' + esc(e) + '</li>'; }).join('')) + '</ul>' +
        stamp + '</div>';
    }).join('');

    var judge;
    if (resolved) {
      judge = '<div class="card"><h3>裁决已写回</h3>' +
        '<div class="kv" style="margin-bottom:10px">' +
        '<div><b style="color:var(--moss)">' + esc(resolved.winner) + '</b><span>采信说法（元）</span></div>' +
        '<div><b>' + esc(resolved.resolver) + '</b><span>裁决人</span></div>' +
        '<div><b style="font-size:13px">' + fmtTime(resolved.at) + '</b><span>时间</span></div>' +
        '<div><b style="font-size:13px">supersedes=budget</b><span>写回方式</span></div></div>' +
        '<p class="hint" style="margin:0"><b style="color:var(--ink-2)">理由：</b>' + esc(resolved.reason) + '</p></div>';
    } else {
      var opts = ((S.conflict_case && S.conflict_case.resolver_options) || [{ id: 'pm', name: '产品 Agent' }, { id: 'human', name: '人（现场评委 / 队长）' }])
        .map(function (o) { return '<option value="' + esc(o.id) + '">' + esc(o.name) + '</option>'; }).join('');
      judge = '<div class="card"><h3>裁决：选边 + 写理由</h3><p class="hint">先点左边任意一张说法卡选边，再写理由提交；理由必填（至少 4 个字）。</p>' +
        '<form class="judge" id="judge-form">' +
        '<label>裁决人<select id="judge-who">' + opts + '</select></label>' +
        '<label>理由<textarea id="judge-reason" placeholder="写下为什么采信这条说法……" required></textarea></label>' +
        '<button class="act" type="submit" id="judge-sub"' + (picked ? '' : ' disabled') + '>' + (picked ? '提交裁决：采信 ' + esc(picked) + ' 元' : '请先点选一张说法卡') + '</button>' +
        '</form></div>';
    }

    // 检索验证
    var v = S.verification;
    var verify = '<div class="card"><h3>检索验证</h3><p class="hint">同一问题「' + esc((v && v.query) || '预算 8000 3000') + '」走 search_core，看账本过滤前后差别。</p>';
    if (v) {
      var list = function (hits) {
        if (!hits || !hits.length) return '<div class="hit">（无命中）</div>';
        return hits.map(function (h) {
          return '<div class="hit' + (h.is_resolution ? ' res' : '') + '"><span class="score">' + (h.score != null ? Number(h.score).toFixed(2) : '') + '</span>' +
            '<b>' + esc(h.fact_key) + '</b> = ' + esc(h.claim || '') + ' · ' + esc(agName(h.agent_id)) +
            (h.is_resolution ? ' · 裁决记录' : '') + '</div>';
        }).join('');
      };
      if (v.before) verify += '<p class="hint" style="margin:6px 0 4px">裁决前 · ' + v.before.length + ' 条说法同时在</p>' + list(v.before);
      if (v.after && v.after.length) verify += '<p class="hint" style="margin:10px 0 4px;color:var(--moss)">裁决后 · 只剩 ' + v.after.length + ' 条裁决记录</p>' + list(v.after);
      else if (v.open) verify += '<p class="hint" style="margin:10px 0 4px;color:var(--amber-2)">尚无裁决记录：两条说法都能被检索到，等裁决写回后这里只剩 1 条。</p>';
    }
    verify += '<div class="verify-row" style="margin-top:10px"><input id="search-q" placeholder="自由检索，如：预算 / 排期 / 教材" style="padding:8px 10px;border-radius:9px;border:1px solid var(--line-2);background:rgba(6,10,20,.85);color:var(--ink);font:inherit;font-size:13px">' +
      '<button class="act ghost" type="button" id="search-btn">检索</button></div><div id="search-out" style="margin-top:8px"></div></div>';

    var next = S.step === 3 ? '<div class="card" style="display:flex;align-items:center;gap:12px;justify-content:space-between"><div><h3 style="margin:0">下一步：看结果怎么变</h3><p class="hint" style="margin:2px 0 0">立项书写 v2，旧结论标失效。</p></div><button class="act" type="button" data-go="outcome">看结果变化</button></div>' : '';

    return '<div class="dwrap">' +
      '<div><h2 class="dtitle">冲突裁决</h2><p class="dsub">同一事实（budget）两条说法并排；裁决带理由写回，检索结果随之变化。</p></div>' +
      '<div class="dwrap two" style="gap:12px">' + cards + '</div>' +
      judge + verify + next + '</div>';
  }

  function viewProvenance() {
    var conclusions = S.conclusions || [];
    var factsByKey = {};
    (S.facts || []).forEach(function (f) { factsByKey[f.fact_key] = f; });
    var superseded = S.superseded || {};

    var rows = conclusions.map(function (c) {
      var st = c.status || 'valid';
      var stTxt = { valid: '一致', stale: '需复核', invalid: '失效' }[st] || st;
      var chain = (c.cites || []).map(function (k) {
        var f = factsByKey[k];
        var cls = '';
        if (st === 'invalid' && c.assumes && c.assumes[k] && f && String(f.claim) !== String(c.assumes[k])) cls = 'bad';
        else if (st === 'valid' && f && f.status === 'resolved') cls = 'good';
        return '<span class="' + cls + '">' + esc(k) + (f ? ' = ' + esc(short(f.claim, 10)) : '') + '</span>';
      }).join('<em>←</em>');
      var sup = '';
      if (c.superseded_by) sup += '<div class="note">→ 已被 <b style="color:var(--moss)">' + esc(c.superseded_by) + '</b> 取代</div>';
      if (superseded[c.id]) sup += '<div class="note">→ 取代了 <b>' + esc(superseded[c.id]) + '</b></div>';
      // 换口径扫光：新定稿（第 4 步写下且仍有效）只扫一次，避免每次重画都闪
      var cls2 = '';
      if (st === 'invalid') cls2 = ' invalidated';
      else if (!c.preset && st === 'valid' && (c.step || 0) >= 4 && !seenFresh[c.id]) {
        seenFresh[c.id] = 1; cls2 = ' fresh';
      }
      return '<div class="concl' + cls2 + '"><div class="top"><span class="who"><i style="background:' + agColor(c.agent_id) + '"></i>' + esc(agName(c.agent_id)) + '</span>' +
        '<span>' + (c.preset ? '预置' : '现场 · 第 ' + c.step + ' 步') + '</span>' +
        '<span class="st ' + st + '">' + stTxt + '</span></div>' +
        '<div class="txt">' + esc(c.text) + '</div>' +
        '<div class="chain">结论<em>←</em>' + (chain || '<span>无引用</span>') + '</div>' +
        ((c.notes || []).length ? '<div class="note">' + esc(c.notes.join('；')) + '</div>' : '') + sup + '</div>';
    }).join('');

    var counts = { valid: 0, stale: 0, invalid: 0 };
    conclusions.forEach(function (c) { counts[c.status] = (counts[c.status] || 0) + 1; });

    return '<div class="dwrap">' +
      '<div><h2 class="dtitle">引用溯源</h2><p class="dsub">每条结论都能往回走到依据的记忆与出处；被裁决改口径的引用会标红。</p></div>' +
      '<div class="card"><div class="kv">' +
      '<div><b>' + conclusions.length + '</b><span>结论总数</span></div>' +
      '<div><b style="color:var(--moss)">' + counts.valid + '</b><span>一致</span></div>' +
      '<div><b style="color:var(--amber-2)">' + counts.stale + '</b><span>需复核</span></div>' +
      '<div><b style="color:var(--brick)">' + counts.invalid + '</b><span>失效</span></div>' +
      '</div></div>' + rows + '</div>';
  }

  /* ---------------- 第 1 天 · 空实现测试 ----------------
   * 同一道题问三遍：空库（把记忆换成空白）/ 第 1 天（只写下 1 条记忆）/ 第 21 天（当前演示库）。
   * 空库与第 1 天是后端沙盘（FakeMemorax + 临时账本），只读，不写演示库。
   * 结果按「问题 + 角色」缓存在 dayOneCache，重画抽屉不重复请求。
   */
  var dayOneCache = {};
  var dayOneKey = '';
  function dayOneQuestion() {
    var d = (S && S.day_one) || {};
    var qs = d.questions || [];
    return (qs[0] && qs[0].question) || '首期预算上限多少？';
  }
  function viewDayOne() {
    var d = (S && S.day_one) || {};
    var qs = d.questions || [];
    var key = dayOneKey || (qs[0] && qs[0].id) || 'budget';
    var cached = dayOneCache[key];
    var q = (qs.filter(function (x) { return x.id === key; })[0] || {}).question ||
      (cached && cached.question) || dayOneQuestion();
    var ev = d.eval || null;

    var head = '<div><h2 class="dtitle">第 1 天 · 空实现测试</h2>' +
      '<p class="dsub">把 MemoraX 记忆换成空白，产品还剩什么？同一道题问三遍：<b>空库</b>（没有任何记忆）→ <b>第 1 天</b>（只写下 1 条记忆）→ <b>第 21 天</b>（当前演示库）。空库与第 1 天是后端沙盘（独立假服务 + 临时账本），只读不写。</p></div>';

    // 题目选择 + 自定义问题
    var chips = qs.map(function (x) {
      return '<button class="qchip' + (x.id === key ? ' on' : '') + '" type="button" data-qid="' + esc(x.id) + '" data-q="' + esc(x.question) + '">' + esc(x.question) + '</button>';
    }).join('');
    var form = '<div class="card"><h3>选一道题，看三栏对照</h3>' +
      '<div class="qchips">' + chips + '</div>' +
      '<form class="dayone-form" id="dayone-form">' +
      '<input id="dayone-q" maxlength="' + (d.max_question || 120) + '" placeholder="或者自己输入一个问题，如：排期多久？" value="' + esc(q) + '">' +
      '<button class="act" type="submit" id="dayone-go">' + (cached ? '重新提问' : '提问：看三栏对照') + '</button>' +
      '</form>' +
      '<p class="hint" style="margin:8px 0 0">空库与第 1 天的回答由 2 号编排层离线规则引擎生成（不调大模型、不编造），当前库一栏在真实模式下是只读检索真实 MemoraX。</p></div>';

    var body = '';
    if (cached && cached.question) {
      var cols = [
        { k: 'empty', t: '空库', sub: '把记忆换成空白', cls: 'empty' },
        { k: 'one', t: '第 1 天', sub: '只写下 1 条记忆', cls: 'one' },
        { k: 'memory', t: '第 21 天', sub: '当前演示库', cls: 'memory' }
      ];
      body = '<div class="dayone-grid">' + cols.map(function (c) {
        var r = cached[c.k] || {};
        var cites = (r.citations || []);
        var citeHtml = cites.length ? cites.map(function (ci) {
          var tag = ci.fact_key || '交接包';
          return '<div class="dcite"><b>' + esc(tag) + '</b>' + (ci.claim ? ' = ' + esc(short(ci.claim, 26)) : '') +
            '<span>' + esc(ci.source || '') + '</span></div>';
        }).join('') : '<div class="dcite none">0 条引用</div>';
        return '<div class="dayone-col ' + c.cls + '">' +
          '<div class="dch"><span class="dk">' + esc(c.t) + '</span><span class="ds">' + esc(c.sub) + '</span>' +
          '<span class="dn">' + (cites.length) + ' 条引用</span></div>' +
          '<div class="danswer">' + esc(r.answer || '').replace(/\n/g, '<br>') + '</div>' +
          '<div class="dcites">' + citeHtml + '</div>' +
          '<div class="dmeta">' + esc((r.store || {}).label || '') + ' · 检索到 ' +
          ((r.recalled_count || {}).core || 0) + ' 核心 / ' + ((r.recalled_count || {}).handoff || 0) + ' 交接</div>' +
          '</div>';
      }).join('') + '</div>';

      // 定性结论：引用数 0 → 1 → N
      var nE = (cached.empty.citations || []).length;
      var nO = (cached.one.citations || []).length;
      var nM = (cached.memory.citations || []).length;
      body += '<div class="card dayone-verdict"><h3>这一组对照说明什么</h3>' +
        '<p class="hint" style="margin:0">同一道题「' + esc(cached.question) + '」：空库 <b>' + nE + '</b> 条引用 → 第 1 天 <b>' + nO +
        '</b> 条引用 → 第 21 天 <b>' + nM + '</b> 条引用。' +
        (nE === 0 ? '把记忆换成空白后，Agent 只能诚实地说「不能凭空下结论」——<b>产品不成立</b>，记忆是承重墙。' : '') +
        (nO > 0 ? ' 只写下 1 条记忆，第 1 天的产品就已经能给出带出处的回答。' : '') +
        '</p></div>';
    } else {
      body = '<div class="card"><h3>还没提问</h3><p class="hint">点上面的题目或输入问题，看「空库 / 第 1 天 / 第 21 天」三栏回答差在哪。</p></div>';
    }

    // 定量：15 题评测（读 web/eval_report.json 的 summary）
    var evHtml = '';
    if (ev && ev.with_memory) {
      var wm = ev.with_memory, nom = ev.without_memory || {};
      var rows = [
        ['引用率', wm.citation_rate_pct, nom.citation_rate_pct],
        ['出处可追溯率', wm.traceable_rate_pct, nom.traceable_rate_pct],
        ['事实命中率', wm.fact_hit_rate_pct, nom.fact_hit_rate_pct],
        ['全中题占比', wm.all_keywords_hit_pct, nom.all_keywords_hit_pct],
        ['引用标注率', wm.bracket_citation_rate_pct, nom.bracket_citation_rate_pct]
      ].map(function (r) {
        return '<tr><td>' + r[0] + '</td><td class="num ok">' + r[1] + '%</td><td class="num bad">' + (r[2] == null ? 0 : r[2]) + '%</td></tr>';
      }).join('');
      evHtml = '<div class="card"><h3>定量对照 · ' + (ev.questions || 15) + ' 道题</h3>' +
        '<p class="hint">来自 <code>web/eval_report.json</code>（mode=' + esc(ev.mode || '') + '，engine=' + esc(ev.engine || '') + '）：同一批题，有记忆 vs 无记忆各答一次。</p>' +
        '<table class="evtable"><thead><tr><th>指标</th><th>有记忆</th><th>无记忆（拿掉 MemoraX）</th></tr></thead><tbody>' + rows +
        '</tbody></table><p class="hint" style="margin:8px 0 0">引文总数 ' + (wm.total_citations || 0) + ' 条，可追溯 ' +
        (wm.traceable_citations || 0) + ' 条。口径：回答引擎固定离线规则编排，衡量「记忆检索 + 引用链路」，不是大模型生成质量。</p></div>';
    } else {
      evHtml = '<div class="card"><h3>定量对照</h3><p class="hint">还没有 <code>web/eval_report.json</code>：跑 <code>python scripts/eval_memory.py</code>（或 <code>--dry-run</code>）后刷新。</p></div>';
    }

    return '<div class="dwrap">' + head + form + body + evHtml + '</div>';
  }

  /* 第 1 天 · 空实现测试：向后端要三栏回答（只读沙盘），缓存后重画抽屉 */
  function askDayOne(q) {
    var btn = $('#dayone-go');
    if (btn) { btn.disabled = true; btn.textContent = '正在问…'; }
    api('/api/day-one', { question: q }).then(function (j) {
      var key = dayOneKey || 'custom';
      dayOneCache[key] = j;
      dayOneCache.custom = j;
      dayOneKey = key;
      if (drawerView === 'dayone') renderDrawer();
    }).catch(function (e) {
      toast(e.message, true);
      if (btn) { btn.disabled = false; btn.textContent = '提问：看三栏对照'; }
    });
  }

  function viewTimeline() {
    var tl = S.timeline || [];
    var kindTxt = { fact: '事实', handoff: '交接', private: '私有', resolve: '裁决' };
    var rows = tl.map(function (t) {
      return '<div class="tl-row' + (t.preset ? '' : ' live') + '"><time>' + fmtDay(t.at) + '</time>' +
        '<i style="background:' + agColor(t.agent_id) + '"></i>' +
        '<span class="kind">' + (kindTxt[t.kind] || t.kind) + '</span>' +
        '<span>' + esc(agName(t.agent_id)) + ' · ' + esc(short(t.label || t.fact_key || '', 30)) + '</span></div>';
    }).join('');
    return '<div class="dwrap">' +
      '<div><h2 class="dtitle">时间轴</h2><p class="dsub">21 天记忆回放：拖滑块或点回放，逐条看事实、交接、私有草稿与裁决怎么长出来。</p></div>' +
      '<div class="card"><div class="tl-bar"><button class="act ghost" type="button" id="tl-play">▶ 回放</button>' +
      '<input id="tl-range" type="range" min="1" max="' + Math.max(1, tl.length) + '" value="' + Math.max(1, tl.length) + '">' +
      '<span class="cnt" id="tl-count">' + tl.length + ' / ' + tl.length + '</span></div>' +
      '<div class="tl-list">' + rows + '</div></div></div>';
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
