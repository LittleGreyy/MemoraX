/* MemoraX · 记忆黑洞 —— 前端（零依赖）
 * 整屏一个真实渲染的黑洞；Agent / 事实 / 私有草稿 / 交接包是绕黑洞公转的节点。
 * 数据只来自 GET /api/state；写入只走 3 号已有的四个接口。
 */
(function () {
  'use strict';

  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  // 权限（H3）：服务端把每次启动随机生成的页面令牌注入 <meta name="memorax-token">；
  // 所有 /api/* 请求都带 X-MemoraX-Token（/api/health 公开免令牌）。
  // X-MemoraX-Scope: console 表示「这是演示总控台页面」，才返回私有草稿 / 交接包正文；
  // 缺省视角只返回计数与结构，不下发正文。
  var API_TOKEN = ((document.querySelector('meta[name="memorax-token"]') || {}).content || '').trim();
  function apiHeaders(extra) {
    var h = extra || {};
    if (API_TOKEN) h['X-MemoraX-Token'] = API_TOKEN;
    h['X-MemoraX-Scope'] = 'console';
    return h;
  }
  var esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };
  var SVGNS = 'http://www.w3.org/2000/svg';
  // 2.0 统一身份色：调研冰蓝（信息探索）/ 产品蓝绿（结构决策）/ 写作暖金（表达创作）
  var AGENT_COLOR = { researcher: '#8ec6dc', pm: '#7fc0b4', writer: '#e0b77c' };
  var AGENT_SHORT = { researcher: '调研', pm: '产品', writer: '写作' };
  var AGENT_TAG = { researcher: '信息探索 · 访谈与约束', pm: '结构决策 · 排期与裁决', writer: '表达成文 · 出处与定稿' };
  var AGENT_BASE = { researcher: 205, pm: 330, writer: 90 };

  var S = null;          // 最新 state
  var bh = null;         // 黑洞渲染器
  var motion = true;
  var orbitT = 0;
  var lastT = 0;
  var raf = 0;
  var sceneHooked = false;  // 行星摆放是否已挂到黑洞每帧绘制回调（无 WebGL 时回退到 rAF 节拍）
  var busy = false;
  var autoRun = { on: false, stop: false, timer: 0 };   // 自动演示：进行中 / 请求返回后是否停下 / 步间等待定时器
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
  // 2.0 控制台状态：手风琴开合、当前步骤、新鲜记忆（用于新记录高亮）
  var accState = { shared: true, private: false, handoff: false, conflict: false, resolution: false, outcome: false };
  var consoleStep = -1;
  var prevLiveKeys = {};
  var freshKeys = {};
  var agentRowSig = '';
  var hoverAgentId = null;   // 左侧 Agent 行悬停 → 同步高亮对应行星与轨道
  var modeSel = 'offline';   // 数据源弹层里当前选中的模式（offline / live）
  var keyInfo = { can: false, from: null, note: '' };  // 本机有没有可用 Key（来自 /api/health，不含 Key 本身）
  var introClose = null;     // 关闭入场幕（切换数据源后要等首帧状态回来才关）

  /* ---------------- 小工具 ---------------- */
  function toast(msg, isErr) {
    var el = $('#toast');
    el.textContent = msg;
    el.className = 'toast show' + (isErr ? ' err' : '');
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.className = 'toast' + (isErr ? ' err' : ''); }, isErr ? 5200 : 2600);
  }
  /* ---------------- 真实模式写入进度（等 MemoraX 确认落库时显示写到哪了） ---------------- */
  var waitPoll = 0, waitT0 = 0;
  var WAIT_LABEL = {
    handoff: '交接包与 2 条现场事实', conflict: '8000 与冲突检出',
    resolve: '裁决记录', outcome: 'v2 定稿'
  };
  var WAIT_HINT = {
    handoff: '交接包 + 2 条现场事实，每条都要等真实库确认落库',
    conflict: '写入 8000，由 1 号自动检出与 3000 的冲突',
    resolve: '裁决记录（supersedes=budget）写回共享核心',
    outcome: 'v2 定稿写入核心，旧草稿软删除'
  };
  function waitTip() {
    if (!waitPoll) return '上一步还在处理，稍等一下';
    var sec = Math.max(1, Math.round((performance.now() - waitT0) / 1000));
    return '正在写入真实库（已 ' + sec + ' 秒），写完会自动到下一步，不用重复点';
  }
  function pollWait() {
    var el = $('#act-wait'); if (!el || el.hidden) return;
    var tm = $('#aw-time');
    if (tm) tm.textContent = Math.max(0, Math.round((performance.now() - waitT0) / 1000)) + 's';
    fetch('/api/progress', { cache: 'no-store', headers: apiHeaders() }).then(function (r) { return r.json(); }).then(function (p) {
      var box = $('#act-wait'); if (!box || box.hidden || !p || !p.active) return;
      var t = $('#aw-title'), f = $('#aw-fill');
      if (t) t.textContent = '正在写入 MemoraX 真实库：' + (p.label || WAIT_LABEL[p.action] || '写入中') +
        (p.total > 1 ? '（' + (p.done || 0) + ' / ' + p.total + '）' : '');
      if (f && p.total) f.style.width = Math.max(6, Math.round((p.done || 0) / p.total * 100)) + '%';
    }).catch(function () { /* 进度接口慢或失败不影响写入本身，本地计时继续走 */ });
  }
  function beginWait(act) {
    var el = $('#act-wait'); if (!el) return;
    waitT0 = performance.now();
    var t = $('#aw-title'), s = $('#aw-sub'), f = $('#aw-fill'), tm = $('#aw-time');
    if (t) t.textContent = '正在写入 MemoraX 真实库：' + (WAIT_LABEL[act] || '写入中') + '…';
    if (s) s.textContent = (WAIT_HINT[act] || '每条都要等真实库确认落库') + '，写完自动到下一步';
    if (f) f.style.width = '6%';
    if (tm) tm.textContent = '0s';
    el.hidden = false;
    clearInterval(waitPoll);
    waitPoll = setInterval(pollWait, 300);
  }
  function endWait() {
    clearInterval(waitPoll); waitPoll = 0;
    var el = $('#act-wait'); if (el) el.hidden = true;
  }
  function api(path, body) {
    var act = String((body || {}).action || (path === '/api/conflict/resolve' ? 'resolve' : ''));
    var track = !!(S && S.mode === 'live' && WAIT_LABEL[act] &&
      (path === '/api/demo/step' || path === '/api/conflict/resolve'));
    if (track) beginWait(act);
    var req = fetch(path, {
      method: 'POST', headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(body || {})
    }).then(function (r) {
      return r.json().then(function (j) {
        if (!r.ok || j.ok === false) throw new Error(j.error || ('请求失败 ' + r.status));
        return j;
      });
    });
    if (track) {
      req = req.then(function (j) { endWait(); return j; },
                     function (e) { endWait(); throw e; });
    }
    return req;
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
  // 十六进制颜色线性混合（t=0 取 a，t=1 取 b）：星点本体只用身份色的极淡染色，
  // 绝大部分是星光的暖白，避免高饱和「彩色贴纸」与写实黑洞环境打架。
  function mixHex(a, b, t) {
    var pa = parseInt(a.replace('#', ''), 16), pb = parseInt(b.replace('#', ''), 16);
    var ch = function (sh) {
      var va = (pa >> sh) & 255, vb = (pb >> sh) & 255;
      return Math.round(va + (vb - va) * t);
    };
    var to2 = function (v) { return ('0' + v.toString(16)).slice(-2); };
    return '#' + to2(ch(16)) + to2(ch(8)) + to2(ch(0));
  }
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
    window.__dust = dust;   // 调试句柄（与 __bh/__orbit 一致，供性能自检读取粒子数）
    if (!bh) document.body.classList.add('no-webgl');
    var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    motion = !reduced;
    // 行星摆放挂到黑洞「每画完一帧」的回调上：SVG 行星与 GL 镜头用同一帧的 shift，
    // 不再出现 30fps 的 SVG 追 36fps 的镜头、点击推近时星体一顿一顿
    if (bh && bh.setFrameHook) {
      sceneHooked = true;
      bh.setFrameHook(function () { placeScene(true); });
    }
    if (bh) { bh.setMotion(motion); bh.start(); }
    $('#motion-label').textContent = motion ? '动效 开' : '动效 关';
    $('#btn-motion').setAttribute('aria-pressed', motion ? 'true' : 'false');

    loadAssigned();
    initDust();
    bindUI();
    initIntro();
    raf = requestAnimationFrame(frame);
    refresh();
  }

  /* ---------------- 入场仪式：首屏 0.9 秒，可点击跳过 ---------------- */
  function dismissIntro() {
    if (introClose) introClose();
  }
  function initIntro() {
    var el = $('#intro');
    if (!el) return;
    // 刚在页面里切过数据源：入场幕不自动关，改成「正在连接…」，等 refresh() 拿到首帧状态再关
    var just = null;
    try { just = sessionStorage.getItem('memorax.mode.switching'); sessionStorage.removeItem('memorax.mode.switching'); } catch (e) { /* 隐私模式忽略 */ }
    var onKey = function (ev) { if (ev.key === 'Escape') dismissIntro(); };
    introClose = function () {
      el.classList.remove('hold');
      el.classList.add('done');
      el.removeEventListener('click', dismissIntro);
      window.removeEventListener('keydown', onKey);
      introClose = null;
    };
    if (just) {
      el.classList.add('hold');
      var sub = $('.intro-sub', el);
      if (sub) {
        sub.textContent = just === 'offline' ? '正在切回离线模拟…'
          : (just === 'live-restart' ? '正在新开一场并灌入预置历史…' : '正在连接 MemoraX 真实库…');
      }
      setTimeout(dismissIntro, 30000);   // 兜底：万一状态一直没回来，别把页面永远挡在入场幕后面
      return;
    }
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      el.classList.add('done');
      return;
    }
    el.addEventListener('click', dismissIntro);
    window.addEventListener('keydown', onKey);
    setTimeout(dismissIntro, 900);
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
    return fetch('/api/state', { headers: apiHeaders() }).then(function (r) {
      return r.json().then(function (st) {
        if (!r.ok || (st && st.ok === false)) throw new Error((st && st.error) || ('读取状态失败 ' + r.status));
        return st;
      });
    }).then(function (st) {
      S = st;
      applyState();
      dismissIntro();
    }).catch(function (e) { toast('读取状态失败：' + e.message, true); dismissIntro(); });
  }

  function closeMenu() {
    var btn = $('#btn-more'), menu = $('#more-menu');
    if (menu) menu.hidden = true;
    if (btn) { btn.setAttribute('aria-expanded', 'false'); if (btn.parentNode) btn.parentNode.classList.remove('open'); }
  }
  function toggleMenu() {
    var btn = $('#btn-more'), menu = $('#more-menu');
    if (!btn || !menu) return;
    var open = menu.hidden;
    menu.hidden = !open;
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (btn.parentNode) btn.parentNode.classList.toggle('open', open);
  }
  function syncConsoleToggle() {
    var c = $('#console'), t = $('#console-toggle');
    if (!c || !t) return;
    var mobile = window.innerWidth <= 900;
    var expanded = mobile ? document.body.classList.contains('console-open') : !c.classList.contains('folded');
    t.setAttribute('aria-expanded', expanded ? 'true' : 'false');
  }
  function toggleConsole(open) {
    var c = $('#console');
    if (!c) return;
    if (window.innerWidth <= 900) {
      var on = open === undefined ? !document.body.classList.contains('console-open') : !!open;
      document.body.classList.toggle('console-open', on);
      if (on) c.classList.remove('folded');
    } else {
      var fold = open === undefined ? !c.classList.contains('folded') : !open;
      c.classList.toggle('folded', fold);
    }
    syncConsoleToggle();
  }
  function focusAgent(id) {
    var n = orbit.byId['agent-' + id];
    if (!n) return;
    if (document.body.classList.contains('console-open')) { document.body.classList.remove('console-open'); syncConsoleToggle(); }
    openNode(n);
  }

  function bindUI() {
    $('#btn-auto').addEventListener('click', function () { closeMenu(); runAuto(); });
    $('#btn-views').addEventListener('click', function () { closeMenu(); openDrawer(drawerView); });
    $('#btn-close').addEventListener('click', closeDrawer);
    $('#btn-more').addEventListener('click', function (ev) { ev.stopPropagation(); toggleMenu(); });
    $('#more-menu').addEventListener('click', function (ev) {
      var item = ev.target.closest ? ev.target.closest('.menu-item') : null;
      if (item) setTimeout(closeMenu, 0);
    });
    document.addEventListener('click', function (ev) {
      var m = $('#more-menu');
      if (!m || m.hidden) return;
      if (ev.target.closest && ev.target.closest('.nav-more')) return;
      closeMenu();
    });
    $('#btn-dayone').addEventListener('click', function () { closeMenu(); openDrawer('dayone'); });
    $('#btn-declare').addEventListener('click', function () { closeMenu(); openDeclare(); });
    $('#declare-close').addEventListener('click', closeDeclare);
    $('#declare-veil').addEventListener('click', closeDeclare);
    $('#declare-panel').addEventListener('click', function (ev) { if (ev.target === $('#declare-panel')) closeDeclare(); });
    // 数据源切换：顶栏模式胶囊 → 弹层选模式 → POST /api/mode → 刷新页面（停在新服务当前进度上）
    $('#btn-mode').addEventListener('click', openModeDialog);
    $('#mode-close').addEventListener('click', closeModeDialog);
    $('#mode-cancel').addEventListener('click', closeModeDialog);
    $('#mode-veil').addEventListener('click', closeModeDialog);
    $('#mode-panel').addEventListener('click', function (ev) {
      var opt = ev.target.closest ? ev.target.closest('.mode-opt') : null;
      if (opt) {
        modeSel = opt.getAttribute('data-mode') === 'live' ? 'live' : 'offline';
        var err = $('#mode-err'); if (err) { err.hidden = true; err.textContent = ''; }
        syncModeDialog();
        // 选「真实模式」且本机没有 Key：直接把光标放进输入框，贴 Key 就能回车连接
        if (modeSel === 'live' && !keyInfo.can) { var mi = modeKeyInput(); if (mi) mi.focus(); }
      } else if (ev.target === $('#mode-panel')) closeModeDialog();
    });
    $('#mode-go').addEventListener('click', applyMode);
    var modeRestart = $('#mode-restart');
    if (modeRestart) modeRestart.addEventListener('click', restartLiveRun);
    var mkInp = $('#mode-key');
    if (mkInp) {
      mkInp.addEventListener('input', function () { clearModeErr(); syncModeDialog(); });
      mkInp.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') { ev.preventDefault(); applyMode(); } });
    }
    var mkEye = $('#mode-key-eye');
    if (mkEye) mkEye.addEventListener('click', function () {
      if (!mkInp) return;
      var show = mkInp.type === 'password';
      mkInp.type = show ? 'text' : 'password';
      mkEye.textContent = show ? '隐藏' : '显示';
      mkEye.setAttribute('aria-pressed', show ? 'true' : 'false');
      mkInp.focus();
    });
    $('#btn-motion').addEventListener('click', function () {
      motion = !motion;
      $('#motion-label').textContent = motion ? '动效 开' : '动效 关';
      $('#btn-motion').setAttribute('aria-pressed', motion ? 'true' : 'false');
      $('#btn-motion').classList.toggle('is-on', !motion);
      if (bh) bh.setMotion(motion);
    });
    $('#btn-reset').addEventListener('click', function () {
      closeMenu();
      stopAuto();
      if (busy) { toast(waitTip()); return; }
      // 真实模式：MemoraX 没有删除接口，旧记忆删不掉 —— 但可以「新开一场」：
      // 给当前 Key 开一个新命名空间（旧场原样隔离留着），重新灌 22 条预置历史，回到第 0 步
      if (S && S.mode === 'live') {
        busy = true;
        toast('正在给这个 Key 新开一场（新命名空间，旧记忆不删只隔离）…');
        api('/api/demo/reset', {}).then(function () {
          try { sessionStorage.setItem('memorax.mode.switching', 'live-restart'); } catch (e) { /* 隐私模式忽略 */ }
          location.reload();
        }).catch(function (e) { toast(e.message, true); busy = false; });
        return;
      }
      busy = true;
      api('/api/demo/reset', {}).then(function (j) {
        S = j.state; picked = null; tlValue = 1e9; tlPlaying = false; closePanel();
        clearTimeout(narrT); dust.streams.length = 0;
        orbit.assigned = {}; saveAssigned();
        seenFresh = {};
        prevLiveKeys = {}; freshKeys = {}; consoleStep = -1;
        applyState(); toast('已重置到预置历史');
      }).catch(function (e) { toast(e.message, true); }).then(function () { busy = false; });
    });

    // 记忆控制台：折叠 / 展开（宽屏收成侧条，窄屏为底部抽屉） + 手风琴与快捷入口
    $('#console-toggle').addEventListener('click', function () { toggleConsole(); });
    $('#console-fab').addEventListener('click', function () {
      toggleConsole(!document.body.classList.contains('console-open'));
    });
    $('#console-acc').addEventListener('click', function (ev) {
      var head = ev.target.closest ? ev.target.closest('.acc-head') : null;
      if (head) {
        var sec = head.parentNode, key = sec.getAttribute('data-acc');
        var open = !accState[key];
        accState[key] = open;
        sec.classList.toggle('open', open);
        head.setAttribute('aria-expanded', open ? 'true' : 'false');
        var body = sec.querySelector('.acc-body');
        if (body) body.hidden = !open;
        return;
      }
      var goto = ev.target.closest ? ev.target.closest('[data-goto]') : null;
      if (goto) { openDrawer(goto.getAttribute('data-goto')); return; }
      var ho = ev.target.closest ? ev.target.closest('[data-handoff]') : null;
      if (ho) {
        var h = (S.handoffs || [])[+ho.getAttribute('data-handoff')];
        if (h) openNode({ type: 'handoff', h: h });
      }
    });
    $('#agent-rows').addEventListener('click', function (ev) {
      var row = ev.target.closest ? ev.target.closest('.agent-row') : null;
      if (row) focusAgent(row.getAttribute('data-agent'));
    });
    // 悬停左侧 Agent 行：该行高亮 + 对应行星与轨道同步进入悬停态（与直接悬停星体同一套反馈）
    var rowsEl = $('#agent-rows');
    rowsEl.addEventListener('pointerover', function (ev) {
      var row = ev.target.closest ? ev.target.closest('.agent-row') : null;
      if (!row) return;
      hoverAgentId = row.getAttribute('data-agent');
      $$('.agent-row', rowsEl).forEach(function (r) { r.classList.toggle('hot', r === row); });
    });
    rowsEl.addEventListener('pointerleave', function () {
      hoverAgentId = null;
      $$('.agent-row', rowsEl).forEach(function (r) { r.classList.remove('hot'); });
    });
    rowsEl.addEventListener('pointerout', function (ev) {
      var to = ev.relatedTarget;
      if (to && to.closest && to.closest('#agent-rows .agent-row')) return;
      hoverAgentId = null;
      $$('.agent-row', rowsEl).forEach(function (r) { r.classList.remove('hot'); });
    });
    // 顶部品牌：回到宇宙总览（收起菜单 / 数据声明 / 详情 / 抽屉）
    $('.tb-brand').addEventListener('click', function (ev) {
      ev.preventDefault();
      closeMenu(); closeDeclare(); closeModeDialog(); closePanel();
      if (!$('#drawer').hidden) closeDrawer();
      if (document.body.classList.contains('console-open')) { document.body.classList.remove('console-open'); syncConsoleToggle(); }
    });
    window.addEventListener('resize', function () {
      if (window.innerWidth > 900) document.body.classList.remove('console-open');
      syncConsoleToggle();
    });

    window.addEventListener('pointermove', function (ev) {
      mouseSX = ev.clientX; mouseSY = ev.clientY; mouseOn = true;
      if (bh) bh.setPointer((ev.clientX / window.innerWidth) * 2 - 1, (ev.clientY / window.innerHeight) * 2 - 1);
    }, { passive: true });
    window.addEventListener('pointerleave', function () { mouseOn = false; });
    document.addEventListener('mouseleave', function () { mouseOn = false; });
    window.addEventListener('pointerdown', function (ev) {
      if (ev.target && ev.target.closest && ev.target.closest('button,a,input,textarea,select,.node,.topbar,.leftcol,.console,.timeline,.console-fab')) return;
      if (typeof burstSplat === 'function') burstSplat(10, ev.clientX, ev.clientY, 18, '196,214,255');
    }, { passive: true });
    window.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape') {
        closeMenu(); closePanel(); closeDeclare(); closeModeDialog();
        if (!$('#drawer').hidden) closeDrawer();
        if (document.body.classList.contains('console-open')) { document.body.classList.remove('console-open'); syncConsoleToggle(); }
      }
    });
    syncConsoleToggle();
  }

  /* ---------------- 主循环：几何 + 公转 ---------------- */
  // 读镜头几何 → 摆轨道节点 → 把选中行星的位置同步给聚焦镜头。
  // force=true 时绕过节流（由黑洞每帧绘制回调调用：每帧一次，已经是最合适的节拍）。
  function placeScene(force) {
    var L = bh ? bh.layout() : fallbackGeo();
    geo.cx = L.cx; geo.cy = L.cy; geo.shadowR = L.shadowR; geo.orbitRx = L.orbitRx;
    if (!bh) syncFallbackVars(L);
    placeOrbit(force);
    // 聚焦期间持续把行星当前位置告诉镜头，镜头穿过轨道跟着它走，而不是锁死在点击那一刻
    if (bh && selectedNode && selectedNode.sx !== undefined) {
      bh.setFocus((selectedNode.sx - geo.cx) / (geo.orbitRx || 1), (selectedNode.sy - geo.cy) / (geo.orbitRx || 1), true);
    }
  }

  function frame(now) {
    raf = requestAnimationFrame(frame);
    if (!S) { lastT = now; return; }
    var dt = Math.min(0.05, (now - (lastT || now)) / 1000);
    lastT = now;
    if (motion && !document.hidden) orbitT += dt;
    if (bh && mouseOn) bh.setMouse(mouseSX, mouseSY, true);
    else if (bh) bh.setMouse(undefined, undefined, false);
    // 有 WebGL 时行星摆放由黑洞的帧回调负责（与镜头同拍）；无 WebGL 回退到这里按 30fps 节流摆
    if (!sceneHooked) placeScene(false);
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
    var panel = document.body.classList.contains('panel-open');
    return {
      cx: w * (narrow ? 0.50 : (panel ? 0.42 : 0.50)),
      cy: h * (narrow ? 0.40 : 0.48),
      shadowR: s, orbitRx: s
    };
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
    // 新鲜记忆：这一步新落库的现场事实（与上一步对比得出），仅用于控制台行的首次高亮
    var liveMap = {};
    (S.facts || []).forEach(function (f) { if (f.live) liveMap[f.fact_key] = 1; });
    freshKeys = {};
    Object.keys(liveMap).forEach(function (k) { if (!prevLiveKeys[k]) freshKeys[k] = 1; });
    prevLiveKeys = liveMap;

    renderLeft();
    renderTimeline();
    renderConsole();
    syncOrbit();
    syncSeeding();
    if (!$('#drawer').hidden) renderDrawer();
  }

  /* ---------------- 真实模式分场：预置历史后台写入进度 ---------------- */
  var seedPoll = 0, seedWasActive = false;
  function syncSeeding() {
    var info = (S && S.seeding) || null;   // 离线 / 旧式真实模式没有分场：null
    var active = !!(info && info.active);
    var failed = !!(info && info.failed);
    var banner = $('#seed-banner');
    if (banner) banner.hidden = !(active || failed);
    if (info && (active || failed)) {
      var total = info.total || 22, written = info.written || 0;
      var title = $('#seed-title'), sub = $('#seed-sub'), fill = $('#seed-bar-fill');
      if (title) title.textContent = failed ? '预置历史没写完' : '正在为这个 Key 准备预置历史';
      if (sub) {
        if (failed) {
          sub.textContent = (info.error ? '写入失败：' + info.error + '。' : '写入失败。') +
            '在右上角模式弹层点「新开一场」重来一次。';
        } else if (info.run) {
          var left = Math.max(0, total - written);
          var mins = Math.max(1, Math.ceil(left * 10.5 / 60));
          sub.textContent = '第 ' + info.run + ' 场 · ' + written + ' / ' + total + ' 条 · ' +
            (left ? '约还需 ' + mins + ' 分钟' : '马上就好') + '，写进这个 Key 自己的命名空间，写完自动开始演示';
        } else {
          sub.textContent = written + ' / ' + total + ' 条，写完自动开始演示';
        }
      }
      if (fill) fill.style.width = (total ? Math.max(0, Math.min(100, Math.round(written / total * 100))) : 0) + '%';
    }
    if (active && !seedPoll) {
      // 灌种子期间每 2.5 秒拉一次状态：进度条、事实数会跟着往上走，写完这一轮会看到 done
      seedPoll = setInterval(function () { refresh(); }, 2500);
    } else if (!active && seedPoll) {
      clearInterval(seedPoll); seedPoll = 0;
    }
    if (seedWasActive && info && info.done) {
      var sm = S.summary || {};
      // 数字只认后端 /api/state 的 summary，不再用 16 / 2 / 4 这种硬编码兜底冒充真实数据
      var nf = sm.facts_count || 0;
      var nh = (sm.preset_handoffs || 0) + (sm.live_handoffs || 0);
      var np = (sm.preset_private || 0) + (sm.live_private || 0);
      toast(info.unverified ? ('预置历史已就绪（' + info.unverified + ' 条没被服务端索引到）')
        : ('预置历史已就绪：' + nf + ' 条事实 / ' + nh + ' 份交接 / ' + np + ' 条私有草稿，可以开始演示了'));
    }
    seedWasActive = active;
  }

  /* 左侧列：核心统计 + 三 Agent 协作状态（全部取自真实 state） */
  function renderLeft() {
    var sm = S.summary || {};
    var factsN = sm.facts_count || 0, capN = sm.capacity || 30;
    var hN = (sm.preset_handoffs || 0) + (sm.live_handoffs || 0);
    var pN = (sm.preset_private || 0) + (sm.live_private || 0);
    var open = sm.open_conflicts || 0, res = sm.resolved_conflicts || 0;

    var modeEl = $('#hero-mode');
    if (modeEl) modeEl.textContent = S.mode === 'live' ? '真实模式' : '离线模拟';
    var chip = $('#btn-mode');
    if (chip) {
      var isLive = S.mode === 'live';
      chip.classList.toggle('is-live', isLive);
      var chipLabel = $('#mode-chip-label');
      if (chipLabel) chipLabel.textContent = isLive ? '真实模式' : '离线模拟';
      chip.title = isLive ? '当前连接 MemoraX 真实库 · 点击切模式 / 换 Key / 新开一场'
        : '当前是离线模拟（FakeMemorax，不是真实 MemoraX）· 点击连接 MemoraX 真实库';
      var resetBtn = $('#btn-reset');
      if (resetBtn) {
        resetBtn.title = isLive ? '真实模式：给当前 Key 新开一场（新命名空间，从第 0 步重新开始；旧记忆隔离不删）'
          : '重置演示到预置历史';
        var resetTxt = resetBtn.querySelector('span');
        if (resetTxt) resetTxt.textContent = isLive ? '新开一场（重新开始）' : '重置演示';
      }
    }
    var noteEl = $('#stat-note');
    if (noteEl) noteEl.textContent = S.step === 0 ? '预置历史' : (S.step >= 4 ? '演示完成' : '现场演进');

    rollTo('facts', factsN, $('#bm-facts'));
    var capEl = $('#bm-cap'); if (capEl) capEl.textContent = ' / ' + capN;
    var bar = $('#core-bar'); if (bar) bar.style.width = Math.min(100, Math.round(factsN / Math.max(1, capN) * 100)) + '%';
    rollTo('hand', hN, $('#bm-hand'));
    rollTo('priv', pN, $('#bm-priv'));
    rollTo('conf', open, $('#bm-conf'));
    var confSub = $('#bm-conf-sub');
    if (confSub) confSub.textContent = open ? '未决冲突' : (res ? '已裁决' : '冲突记录');
    var confStat = $('#bm-conf') && $('#bm-conf').parentNode;
    if (confStat) confStat.classList.toggle('warn', open > 0);

    var wrap = $('#agent-rows');
    if (wrap) {
      var maxW = 1;
      ['researcher', 'pm', 'writer'].forEach(function (id) {
        var a = (S.agent_activity || {})[id] || {};
        maxW = Math.max(maxW, a.written_facts || 0);
      });
      var sig = maxW + '|' + ['researcher', 'pm', 'writer'].map(function (id) {
        var a = (S.agent_activity || {})[id] || {};
        return [id, a.written_facts || 0, a.private_count || 0, (S.agents[id] || {}).name || ''].join(':');
      }).join('|');
      if (sig !== agentRowSig) {
        agentRowSig = sig;
        wrap.innerHTML = ['researcher', 'pm', 'writer'].map(function (id) {
          var a = (S.agent_activity || {})[id] || {};
          var name = (S.agents[id] || {}).name || id;
          var pct = Math.max(8, Math.round((a.written_facts || 0) / maxW * 100));
          return '<button class="agent-row" type="button" data-agent="' + id + '" style="--c:' + agColor(id) + '"' +
            ' title="点击聚焦 ' + esc(name) + '：' + esc((S.agents[id] || {}).role || '') + '">' +
            '<span class="ar-dot" aria-hidden="true"></span>' +
            '<span class="ar-main"><b>' + esc(name) + '</b><i>' + esc(AGENT_TAG[id] || '') + '</i></span>' +
            '<span class="ar-meta">共享 <b>' + (a.written_facts || 0) + '</b> · 私有 <b>' + (a.private_count || 0) + '</b></span>' +
            '<span class="ar-bar" aria-hidden="true"><i style="width:' + pct + '%"></i></span>' +
            '</button>';
        }).join('');
      }
    }
    // 无 WebGL 回退说明：只补一行小字，不弹窗
    if (document.body.classList.contains('no-webgl') && !$('#no-webgl-note')) {
      var host = $('.agents-block') || $('.leftcol');
      if (host) {
        var p = document.createElement('p');
        p.id = 'no-webgl-note'; p.className = 'status'; p.style.marginTop = '4px';
        p.innerHTML = '<i></i>本机未启用 WebGL：CSS 静态引力井，轨道与节点照常可点';
        host.appendChild(p);
      }
    }
  }

  /* 底部时间线：五步演化路径（已完成 / 当前 / 下一步 / 未来），点击可回看或推进 */
  function renderTimeline() {
    var el = $('#timeline');
    if (!el) return;
    el.innerHTML = (S.steps || []).map(function (st) {
      var id = st.id;
      var cls = 'tl-step' + (id < S.step ? ' done' : '') + (id === S.step ? ' now' : '') +
        (id === S.step + 1 ? ' next' : '') + (id > S.step + 1 ? ' over' : '');
      var mark = id < S.step ? '✓' : (id + 1);
      return '<button class="' + cls + '" type="button" data-step="' + id + '"' +
        (id === S.step ? ' aria-current="step"' : '') + ' title="' + esc(st.title + ' · ' + st.sub) + '">' +
        '<span class="tl-mark" aria-hidden="true">' + mark + '</span>' +
        '<span class="tl-text"><b>' + esc(st.title) + '</b><em>' + esc(st.sub) + '</em></span></button>';
    }).join('');
    $$('.tl-step', el).forEach(function (b) {
      b.addEventListener('click', function () {
        var id = +b.dataset.step;
        if (id === S.step) return;
        if (id < S.step) {
          closePanel();
          openDrawer(id <= 1 ? 'network' : (id <= 3 ? 'conflict' : 'provenance'));
        } else if (id === S.step + 1) {
          closePanel();
          nextAction();
        } else {
          toast('演示线按顺序走：预置历史 → 交接 → 冲突 → 裁决 → 结果变化');
        }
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
        desc: 'write_handoff(pm → writer) 把结论压成一份交接包：已确认事实、关键决策、未决问题、下一步。写作 Agent 只读得到发给自己的那份；接手后第一句话就引用包里的结论，并带着包里的未决问题（见右侧「交接信息」）。',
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
        desc: '产品 Agent 写入 budget = 8000，1 号自动检出与调研的 3000 冲突。两条说法都留在冲突账本里，等一个带理由的裁决。',
        facts: [
          ['调研 Agent', '3000 元 · 访谈记录', 'researcher', 'amber'],
          ['产品 Agent', '8000 元 · 现场口述', 'pm', 'amber'],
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
          ' 裁决记录以 supersedes=budget 写回核心：' + (function () {
            var v = S.verification;
            var b = v && v.before ? v.before.length : 0, a = v && v.after ? v.after.length : null;
            if (b && a !== null) return '同一问题检索从 ' + b + ' 条说法变成 ' + a + ' 条裁决记录，旧说法退到出处链里。';
            return '同一问题检索只剩 1 条裁决记录，旧说法退到出处链里。';
          })(),
        facts: [
          ['采信', res ? res.winner_claim + ' 元' : '—', res ? res.winner_agent_id : 'pm', 'ok'],
          ['被取代', res && String(res.winner_claim) === '8000' ? '3000 元' : '8000 元', 'researcher'],
          ['检索命中', (function () {
            var v = S.verification;
            var b = v && v.before && v.before.length, a = v && v.after ? v.after.length : null;
            if (b && a !== null) return b + ' 条 → ' + a + ' 条';
            if (a !== null) return '裁决后只剩 ' + a + ' 条';
            return '—';
          })(), 'writer', 'ok']
        ],
        actions: [
          { label: '看结果变化', act: 'outcome', primary: true }
        ]
      };
    }
    return {
      step: '第 4 步 · 结果变化',
      title: '检索、结论、引用全部换成新口径',
      desc: '立项书写 v2 定稿、旧草稿软删除；按 3000 写的 2 条结论标「失效」（v1 那条指向 v2），按 8000 写的 1 条回到「一致」；v2 的出处链能一路展开到裁决记录和被取代的旧说法。',
      facts: [
        ['预算', '8000 元（评审会口径）', 'writer', 'ok'],
        ['失效结论', '2 条 · 1 条指向 v2', 'researcher', 'amber'],
        ['已遗忘', (sm.archived_count || 0) + ' 条 · 检索时过滤', 'pm']
      ],
      actions: [
        { label: '查看引用溯源', act: 'open-prov', primary: true },
        { label: '看冲突前后对比', act: 'open-conflict', ghost: true }
      ]
    };
  }

  /* 右侧记忆控制台：当前步骤块 + 六个分组（全部读真实 state，不编数字） */
  function renderConsole() {
    var sc = scene();
    var openConf = (S.summary && S.summary.open_conflicts) || 0;
    var stepChanged = consoleStep !== S.step;
    if (stepChanged) {
      // 换步（含刷新后直接落在中段）时只展开「当前这一步」对应的分组：共享记忆留给第 0 步和各组标题上的计数，
      // 控制台始终把新发生的那组信息放在首屏可见处（用户仍可手动折叠/展开任意分组）
      var nextAcc = { shared: false, private: false, handoff: false, conflict: false, resolution: false, outcome: false };
      if (S.step === 0) nextAcc.shared = true;
      else {
        var key = { 1: 'handoff', 2: 'conflict', 3: 'resolution', 4: 'outcome' }[S.step];
        if (key) nextAcc[key] = true;
      }
      accState = nextAcc;
      consoleStep = S.step;
    }
    var sh = $('#sheet');
    if (sh && stepChanged) {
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
    }).join('') + (S.step >= 3 ? '<span class="pill" style="margin-left:auto">' + (S.step >= 4 ? '演示完成' : '已裁决') + '</span>' : '');
    $$('button', acts).forEach(function (b) {
      b.addEventListener('click', function () { runAction(b.dataset.act, b); });
    });

    var stateText = S.step === 0 ? '预置历史 · 等待交接'
      : S.step === 1 ? '交接完成 · 等待评审'
        : S.step === 2 ? '冲突未决 · 待裁决'
          : S.step === 3 ? '已裁决 · 等待结果变化'
            : '演示完成 · 结果已更新';
    var cs = $('#console-state'); if (cs) cs.textContent = stateText;
    var con = $('#console');
    if (con) { con.classList.toggle('conflict', openConf > 0); con.classList.toggle('live', S.step > 0 && S.step < 4); }
    var fab = $('#fab-count'); if (fab) fab.textContent = (S.summary && S.summary.facts_count) || 0;

    renderAcc(stepChanged);
  }

  function accSection(key, title, sum, sumCls, body) {
    return '<section class="acc' + (accState[key] ? ' open' : '') + '" data-acc="' + key + '">' +
      '<button class="acc-head" type="button" aria-expanded="' + (accState[key] ? 'true' : 'false') + '">' +
        '<span class="acc-title">' + title + '</span>' +
        '<span class="acc-sum' + (sumCls ? ' ' + sumCls : '') + '">' + esc(sum) + '</span>' +
        '<svg class="acc-chev" viewBox="0 0 24 24" width="11" height="11" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>' +
      '</button>' +
      '<div class="acc-body"' + (accState[key] ? '' : ' hidden') + '>' + body + '</div>' +
    '</section>';
  }

  function renderAcc(scrollTop) {
    var el = $('#console-acc');
    if (!el) return;
    var sm = S.summary || {};
    var facts = S.facts || [];
    var res = S.resolution || null;
    var claims = (S.conflicts && S.conflicts.budget && S.conflicts.budget.claims) || [];
    var html = '';

    // 1) 共享记忆：现场优先 + 最近写入
    var liveN = facts.filter(function (f) { return f.live; }).length;
    var ordered = facts.slice().sort(function (a, b) {
      if (!!b.live !== !!a.live) return b.live ? 1 : -1;
      return String(b.written_at || '').localeCompare(String(a.written_at || ''));
    });
    var rows = ordered.slice(0, 6).map(function (f) {
      var stCls = f.status === 'conflict' ? ' conflict' : (f.status === 'resolved' ? ' ok' : '');
      var tag = f.live ? '现场' : (f.status === 'resolved' ? '已裁' : (f.status === 'conflict' ? '冲突' : '预置'));
      return '<div class="mrow' + (f.live ? ' live' : '') + stCls + (freshKeys[f.fact_key] ? ' fresh' : '') + '">' +
        '<span class="mdot" style="--c:' + agColor(f.agent_id) + '"></span>' +
        '<span class="mkey">' + esc(f.fact_key) + '</span>' +
        '<span class="mval" title="' + esc(f.claim + ' · ' + (f.source || '')) + '">' + esc(short(f.claim, 22)) + '</span>' +
        '<span class="mtag">' + tag + '</span></div>';
    }).join('');
    var capPct = Math.min(100, Math.round((sm.facts_count || 0) / Math.max(1, sm.capacity || 30) * 100));
    html += accSection('shared', '共享记忆', (sm.facts_count || 0) + ' / ' + (sm.capacity || 30), '',
      '<div class="meter" style="margin-top:2px"><i style="width:' + capPct + '%"></i></div>' +
      '<p class="acc-lead">三个 Agent 都能检索的事实：现场 ' + liveN + ' 条 · 预置 ' + (sm.preset_facts || 0) + ' 条，核心容量 ' + (sm.capacity || 30) + '。</p>' +
      (rows || '<div class="empty"><b>核心为空</b>还没有任何事实落库。</div>') +
      '<div class="acc-actions"><button class="btn btn-quiet btn-sm" type="button" data-goto="network">打开记忆网络 →</button></div>');

    // 2) 私有草稿
    var privTotal = 0;
    var privRows = ['researcher', 'pm', 'writer'].map(function (id) {
      var p = (S.private && S.private[id]) || { count: 0, items: [] };
      privTotal += p.count || 0;
      return '<div class="mrow"><span class="mdot" style="--c:' + agColor(id) + '"></span>' +
        '<span class="mval">' + esc(agName(id)) + '</span>' +
        '<span class="mtag">' + (p.count || 0) + ' 条 · 上锁</span></div>';
    }).join('');
    html += accSection('private', '私有草稿', privTotal + ' 条 · 上锁', '',
      '<p class="acc-lead">按 user_id 隔离，只有本人能检索；其他 Agent 与共享核心都看不到。本页是只读演示控制台，集中展示三段草稿供审计，不代表各 Agent 互相可读。</p>' + privRows);

    // 3) 交接信息
    var hs = S.handoffs || [];
    var hRows = hs.map(function (h, i) {
      var pk = h.packet || {};
      return '<button class="hrow" type="button" data-handoff="' + i + '" title="查看交接包详情：' + esc(pk.task || '交接包') + '">' +
        '<span class="hdot" style="background:' + agColor(h.from_agent) + '"></span>' +
        '<span><b>' + esc(AGENT_SHORT[h.from_agent] || agName(h.from_agent)) + '</b> → <b>' + esc(AGENT_SHORT[h.to_agent] || agName(h.to_agent)) + '</b></span>' +
        '<span class="hmeta">' + (h.cites || []).length + ' 引用 · ' + (h.preset ? '预置' : '现场') + '</span></button>';
    }).join('');
    // T7 手册 Demo 建议：接手方的第一句话就体现「继承了关键结论与未决问题」
    var firstSay = (S.conclusions || []).filter(function (c) { return c.step === 1 && !c.preset; });
    var liveH = hs.filter(function (h) { return !h.preset; });
    var openQ = (liveH.length && (liveH[liveH.length - 1].packet || {}).open_questions) || [];
    var firstBlock = '';
    if (firstSay.length) {
      firstBlock = '<div class="first-say">' +
        '<div class="fs-h"><b>接手后第一句话</b><em>' + esc(agName(firstSay[0].agent_id || 'writer')) + ' · 继承交接包</em></div>' +
        firstSay.map(function (c) {
          var cites = (c.cites || []).map(function (k) { return '[' + esc(k) + ']'; }).join(' ');
          return '<p>' + esc(c.text) + (cites ? ' <span class="fs-cites">' + cites + '</span>' : '') + '</p>';
        }).join('') +
        (openQ.length ? '<div class="fs-oq"><b>带着未决问题</b>：' + openQ.map(function (q) { return esc(q); }).join('；') + '</div>' : '') +
        '</div>';
    }
    html += accSection('handoff', '交接信息', hs.length + ' 份', '',
      '<p class="acc-lead">只读给接手方的压缩摘要：已确认事实 / 关键决策 / 未决问题 / 下一步。</p>' +
      (firstBlock || '') +
      (hRows || '<div class="empty"><b>暂无交接包</b>开始演示后，产品 Agent 会把决策压成一包交给写作 Agent。</div>'));

    // 4) 冲突记录
    var conflictBody;
    if (claims.length) {
      conflictBody = '<p class="acc-lead">同一个 fact_key（budget），两种说法都留在账本里，都能被检索到。</p>' + claims.map(function (c) {
        var win = res && String(res.winner_claim) === String(c.claim);
        var lose = res && !win;
        var st = res ? (win ? '采信' : '被取代') : '待裁决';
        return '<div class="crow' + (win ? ' win' : lose ? ' lose' : '') + '">' +
          '<b>' + esc(c.claim) + '</b><span>元</span>' +
          '<span class="cwho">' + esc(AGENT_SHORT[c.agent_id] || agName(c.agent_id)) + ' · ' + esc(short(c.source || '—', 9)) + '</span>' +
          '<span class="cst">' + st + '</span></div>';
      }).join('') + '<div class="acc-actions"><button class="btn btn-quiet btn-sm" type="button" data-goto="conflict">打开冲突裁决页 →</button></div>';
    } else {
      conflictBody = '<div class="empty"><b>尚无冲突记录</b>预置历史里核心只有「预算 3000」一种说法；第 2 步产品写入 8000 时会自动检出。</div>';
    }
    html += accSection('conflict', '冲突记录', claims.length ? (res ? '已裁决' : claims.length + ' 条说法') : '无',
      claims.length && !res ? 'warn' : (res ? 'ok' : ''), conflictBody);

    // 5) 裁决状态
    var resBody, resSum, resCls = '';
    if (res) {
      resSum = '采信 ' + res.winner_claim; resCls = 'ok';
      resBody = '<div class="res-box">' +
        '<div>采信 <span class="win">' + esc(res.winner_claim) + ' 元</span>（' + esc(agName(res.winner_agent_id)) + '）· 裁决人 ' + esc(agName(res.resolver)) + '</div>' +
        '<div class="why">' + esc(res.reason || '') + '</div>' +
        '<div>写回一条 <b>supersedes = ' + esc(res.supersedes || '') + '</b> 的裁决记录 · ' + fmtTime(res.at) + '</div></div>' +
        '<div class="acc-actions"><button class="btn btn-quiet btn-sm" type="button" data-goto="conflict">查看裁决记录 →</button></div>';
    } else if (claims.length) {
      resSum = '待裁决'; resCls = 'warn';
      resBody = '<div class="empty"><b>尚未裁决</b>到「冲突裁决」里选边并写理由，裁决会以 supersedes 写回共享核心。</div>' +
        '<div class="acc-actions"><button class="btn btn-quiet btn-sm" type="button" data-goto="conflict">去裁决 →</button></div>';
    } else {
      resSum = '未发生';
      resBody = '<div class="empty"><b>尚未裁决</b>冲突出现后，选边 + 写理由，旧说法退到出处链里。</div>';
    }
    html += accSection('resolution', '裁决状态', resSum, resCls, resBody);

    // 6) 结果变化
    var v = S.verification;
    var outBody, outSum = '未发生', outCls = '';
    if (v && v.after) {
      var invalidN = (S.conclusions || []).filter(function (c) { return c.status === 'invalid'; }).length;
      var supN = Object.keys(S.superseded || {}).length;
      outSum = '已换口径'; outCls = 'ok';
      outBody = '<div class="kv-mini">' +
        '<div><b>' + ((v.before && v.before.length)
          ? (v.before.length + ' → ' + (v.after ? v.after.length : 0))
          : ((v.after ? v.after.length : 0) + ' 条')) + '</b><span>检索命中</span></div>' +
        '<div><b class="warn">' + invalidN + '</b><span>失效结论</span></div>' +
        '<div><b>' + (sm.archived_count || 0) + '</b><span>已遗忘</span></div></div>' +
        '<p class="acc-lead">v2 定稿写回核心，旧草稿软删除；' + (supN ? supN + ' 条旧结论被新版本取代，' : '') + '出处链能一路展开到裁决记录。</p>' +
        '<div class="acc-actions"><button class="btn btn-quiet btn-sm" type="button" data-goto="provenance">查看引用溯源 →</button></div>';
    } else {
      outBody = '<div class="empty"><b>尚未发生</b>裁决之后，写作 Agent 会写回 v2 定稿：检索只剩裁决记录，按旧口径写的结论标失效。</div>';
    }
    html += accSection('outcome', '结果变化', outSum, outCls, outBody);

    var bodyEl = $('#console-body');
    var keep = bodyEl ? bodyEl.scrollTop : 0;
    el.innerHTML = html;
    if (bodyEl) bodyEl.scrollTop = scrollTop ? 0 : keep;
  }

  function nextAction() {
    var map = { 0: 'handoff', 1: 'conflict', 2: 'open-conflict', 3: 'outcome' };
    runAction(map[S.step] || 'handoff');
  }

  function runAction(act, btn) {
    if (act === 'open-conflict') { openDrawer('conflict'); return; }
    if (act === 'open-prov') { openDrawer('provenance'); return; }
    if (autoRun.on) { toast('自动演示进行中；再点一次顶部「自动演示」可暂停'); return; }
    if (busy) { toast(waitTip()); return; }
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
    if (autoRun.on) { toast('自动演示进行中；再点一次顶部「自动演示」可暂停'); return; }
    if (busy) { toast(waitTip()); return; }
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
      var actual = (j.resolution && j.resolution.winner_claim) || claim;
      toast((j.recovered ? '账本里已有裁决，已按账本结果补到第 3 步：采信 ' : '已裁决：采信 ') + actual + '，supersedes=budget 已写回');
    }).catch(function (e) { toast(e.message, true); }).then(function () { busy = false; });
  }

  /* 自动演示：逐步播放 交接 → 冲突 → 裁决 → 结果变化。
     - 每步完成后按「刚走到第几步」停留几秒（AUTO_DWELL），让人看清画面变化再走下一步；
       旧版每步只停 850ms，离线模式下几乎一闪而过；
     - 运行中按钮显示进度「自动演示 1/4」，再点一次可暂停（正在等下一步就立刻停，
       正在等接口返回就等这一步做完再停）；
     - 运行中手动点写操作会提示，避免两路请求撞车。 */
  var AUTO_DWELL = { 1: 4200, 2: 5400, 3: 5400, 4: 4000 };
  var AUTO_TITLE = '自动播放整条演示线：交接 → 冲突 → 裁决 → 结果变化（每步停留几秒，运行中再点可暂停）';

  function setAutoBtn(label, title) {
    var b = $('#btn-auto');
    if (!b) return;
    var sp = b.querySelector('span');
    if (sp && sp.textContent !== label) sp.textContent = label;
    if (title) b.title = title;
  }

  function stopAuto(msg) {
    autoRun.on = false; autoRun.stop = false;
    if (autoRun.timer) { clearTimeout(autoRun.timer); autoRun.timer = 0; }
    var b = $('#btn-auto');
    if (b) b.classList.remove('on');
    setAutoBtn('自动演示', AUTO_TITLE);
    if (msg) toast(msg);
  }

  function runAuto() {
    if (autoRun.on) {
      if (autoRun.timer) stopAuto('已暂停自动演示');
      else { autoRun.stop = true; setAutoBtn('正在停下…'); toast('这一步完成后就会停下'); }
      return;
    }
    if (busy) { toast(waitTip()); return; }
    if (!S) return;
    var seq = [];
    if (S.step < 1) seq.push({ dwell: AUTO_DWELL[1], run: function () { return api('/api/demo/step', { action: 'handoff' }); } });
    if (S.step < 2) seq.push({ dwell: AUTO_DWELL[2], run: function () { return api('/api/demo/step', { action: 'conflict' }); } });
    if (S.step < 3) seq.push({ dwell: AUTO_DWELL[3], run: function () { return api('/api/conflict/resolve', { winner_claim: '8000', resolver: 'pm', reason: hintReason('8000') }); } });
    if (S.step < 4) seq.push({ dwell: AUTO_DWELL[4], run: function () { return api('/api/demo/step', { action: 'outcome' }); } });
    if (!seq.length) { toast('已经走完第 4 步了：要重演先点「重置演示」'); return; }
    autoRun.on = true; autoRun.stop = false;
    $('#btn-auto').classList.add('on');

    function applyAuto(j) {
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
    }

    function step(i) {
      if (!autoRun.on) return;
      var n = seq.length;
      if (i >= n) {
        stopAuto();
        toast('自动演示走完：交接 → 冲突 → 裁决 → 结果变化');
        return;
      }
      setAutoBtn('自动演示 ' + (i + 1) + '/' + n,
        '自动演示进行中（第 ' + (i + 1) + ' / ' + n + ' 步）：每步停留几秒；再点一次可暂停，当前这步做完就停');
      seq[i].run().then(function (j) {
        applyAuto(j);
        return true;
      }, function (e) {
        stopAuto();
        toast(e.message, true);
        return false;
      }).then(function (ok) {
        if (!ok || !autoRun.on) return;
        if (autoRun.stop) { stopAuto('已暂停自动演示'); return; }
        autoRun.timer = setTimeout(function () {
          autoRun.timer = 0;
          step(i + 1);
        }, seq[i].dwell || 4000);
      });
    }
    step(0);
  }

  /* ---------------- 轨道场景：按作者分扇区，整圈缓慢公转 ---------------- */
  var W_ORBIT = 0.0062;                // 全局角速度（rad/s）：整圈约 17 分钟，仍从容但肉眼能看出转动
  // 轨道整体外扩：三环 = 阴影半径的 1.66 / 1.95 / 2.24 倍（2.0 留出左右信息列空间）
  var ORBIT_SCALE = 1.28;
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
        type: 'agent', id: 'agent-' + id, agent: id, ring: 0, w: W_ORBIT, r: 34,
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

  /* 四芒星光路径：横轴半径 rx、纵轴半径 ry 可不同（竖向星芒略长，像真实衍射芒），
     四条边向中心内凹，k 越小腰越细、越像细针状星芒；k 取 0 附近时几乎是一束光。 */
  function starPath(rx, ry, k) {
    var kk = (k === undefined ? 0.04 : k);
    var x = rx.toFixed(2), nx = (-rx).toFixed(2);
    var y = ry.toFixed(2), ny = (-ry).toFixed(2);
    var cx = (rx * kk).toFixed(2), ncx = (-rx * kk).toFixed(2);
    var cy = (ry * kk).toFixed(2), ncy = (-ry * kk).toFixed(2);
    return 'M0,' + ny + ' Q' + cx + ',' + ncy + ' ' + x + ',0' +
           ' Q' + cx + ',' + cy + ' 0,' + y +
           ' Q' + ncx + ',' + cy + ' ' + nx + ',0' +
           ' Q' + ncx + ',' + ncy + ' 0,' + ny + ' Z';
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
      // 行星：程序化贴图球体 + 大气轮廓 + 多带行星环（渐变环带，两端自然淡出）+ 精致名牌
      var pr = r, tex = window.PlanetTex ? window.PlanetTex.planet(n.agent, pr) : '';
      var rings = [
        { rx: 1.74, ry: 0.450, w: 1.6, op: 0.26, stroke: 'url(#rg-' + n.agent + ')' },
        { rx: 1.94, ry: 0.505, w: 4.0, op: 0.62, stroke: 'url(#rg-' + n.agent + ')' },
        { rx: 2.06, ry: 0.535, w: 0.8, op: 0.40, stroke: 'rgba(255,255,255,.7)' },
        { rx: 2.30, ry: 0.600, w: 1.3, op: 0.24, stroke: 'url(#rg-' + n.agent + ')' }
      ];
      var ringBack = '', ringFront = '';
      for (var ri = 0; ri < rings.length; ri++) {
        var rd = rings[ri];
        var rx = (pr * rd.rx).toFixed(1), ry = (pr * rd.ry).toFixed(1);
        // 后半环（y<0，被行星挡住）：更暗更细；前半环（y>0，压在行星前）：更亮
        ringBack += '<path class="pring pring-back" d="M' + (-rx) + ',0 A' + rx + ',' + ry + ' 0 0 1 ' + rx + ',0" fill="none" stroke="' + rd.stroke + '" stroke-width="' + (rd.w * 0.8).toFixed(1) + '" opacity="' + (rd.op * 0.55).toFixed(2) + '"></path>';
        ringFront += '<path class="pring" d="M' + (-rx) + ',0 A' + rx + ',' + ry + ' 0 0 0 ' + rx + ',0" fill="none" stroke="' + rd.stroke + '" stroke-width="' + rd.w + '" opacity="' + rd.op.toFixed(2) + '"></path>';
      }
      var d1 = (pr * 0.94).toFixed(1), d2 = (pr * 0.34).toFixed(1);
      shapes =
        '<circle class="halo" cx="0" cy="0" r="' + (pr + 36) + '" fill="url(#hg-' + n.agent + ')" opacity=".9"></circle>' +
        // 选中态柔和高亮环（默认透明，仅 .node.selected 时淡入并极缓呼吸）
        '<circle class="selring" cx="0" cy="0" r="' + (pr + 9) + '" fill="none" stroke="' + col + '" stroke-width="1.2" opacity="0"></circle>' +
        '<circle class="selring2" cx="0" cy="0" r="' + (pr + 16) + '" fill="none" stroke="' + col + '" stroke-width=".85" stroke-dasharray="2 7" opacity="0"></circle>' +
        ringBack +
        '<circle cx="0" cy="0" r="' + (pr + 1.2) + '" fill="none" stroke="' + col + '" stroke-width="1.2" opacity=".26"></circle>' +
        (tex ? '<image href="' + tex + '" x="' + (-pr) + '" y="' + (-pr) + '" width="' + (pr * 2) + '" height="' + (pr * 2) + '" preserveAspectRatio="xMidYMid meet"></image>'
             : '<circle class="core" cx="0" cy="0" r="' + pr + '" fill="url(#pg-' + n.agent + ')"></circle>') +
        // 右下缘大气反光（与贴图左上主光互补，球体更立体）
        '<path d="M' + d1 + ',' + d2 + ' A' + pr + ',' + pr + ' 0 0 1 ' + (-d2) + ',' + d1 + '" fill="none" stroke="' + col + '" stroke-width="1.5" stroke-linecap="round" opacity=".34"></path>' +
        ringFront;
      // 名牌：色点 + 名称（不再用压在球面上的大字）；放在行星环下方，避开环带
      texts =
        '<g class="nameplate" transform="translate(0,' + (r + 38) + ')">' +
          '<rect x="-29" y="-10.5" width="58" height="21" rx="10.5" fill="rgba(5,8,18,.74)" stroke="' + col + '" stroke-opacity=".30" stroke-width="1"></rect>' +
          '<circle cx="-18" cy="0" r="2.5" fill="' + col + '"></circle>' +
          '<text x="3" y="4" text-anchor="middle">' + esc(AGENT_SHORT[n.agent]) + '</text>' +
        '</g>';
    } else if (n.type === 'private') {
      // 私有草稿：偏暗的冷白小星 + 虚线小轨道（仍与共享核心的星辰区分开）
      // 细针状四芒星芒，只带一点身份色，其余是冷白星光，和背景星尘同一套材质语言
      var sr = r * 1.62;
      shapes =
        '<circle class="halo" cx="0" cy="0" r="' + (r * 3.8).toFixed(1) + '" fill="url(#hs-' + n.agent + ')" opacity=".30"></circle>' +
        '<ellipse cx="0" cy="0" rx="' + (r * 2.75).toFixed(1) + '" ry="' + (r * 0.84).toFixed(1) + '" fill="none" stroke="' + col + '" stroke-width=".9" stroke-dasharray="2 4" opacity=".34"></ellipse>' +
        '<circle cx="0" cy="0" r="' + (sr * 0.92).toFixed(1) + '" fill="url(#sw-' + n.agent + ')" opacity=".26"></circle>' +
        '<path class="star" d="' + starPath(sr * 0.78, sr * 1.04, 0.02) + '" fill="url(#st-' + n.agent + ')" opacity=".50"></path>' +
        '<circle cx="0" cy="0" r="' + (sr * 0.24).toFixed(1) + '" fill="url(#coreGlow)" opacity=".80"></circle>';
    } else {
      // 事实 / 冲突说法：自然星光材质 —— 不是彩色实心星形，而是
      // 暗底托 → 极淡身份色余晕 → 暖白柔光 bloom → 细针四芒星芒（竖向略长，尖端渐隐）→ 45° 极淡副芒 → 亮星核。
      // 本体颜色以暖白为主、只混约 1/4 身份色，和写实黑洞 / 背景星尘的冷暖白色温统一。
      var isClaim = n.type === 'claim';
      var sr = isClaim ? r * 1.28 : r * (n.live ? 2.05 : 1.85);
      var vRay = sr * 1.16, hRay = sr * 0.80;
      shapes =
        (isClaim ? '<circle cx="0" cy="0" r="' + (r * 3.0).toFixed(1) + '" fill="url(#claimDisc)"></circle>'
                 : '<circle cx="0" cy="0" r="' + (r * 4.3).toFixed(1) + '" fill="url(#backDisc)"></circle>') +
        '<circle class="halo" cx="0" cy="0" r="' + (r * (isClaim ? 3.4 : 4.6)).toFixed(1) + '" fill="url(#hs-' + n.agent + ')" opacity=".34"></circle>' +
        '<circle cx="0" cy="0" r="' + (sr * 1.0).toFixed(1) + '" fill="url(#sw-' + n.agent + ')" opacity=".30"></circle>' +
        '<path class="star" d="' + starPath(hRay, vRay, 0.02) + '" fill="url(#st-' + n.agent + ')" opacity=".72"></path>' +
        '<path class="star" d="' + starPath(hRay * 0.50, vRay * 0.50, 0.05) + '" transform="rotate(45)" fill="url(#st-' + n.agent + ')" opacity=".18"></path>' +
        '<circle cx="0" cy="0" r="' + (sr * 0.30).toFixed(1) + '" fill="url(#coreGlow)" opacity=".94"></circle>' +
        (isClaim ? '<circle cx="0" cy="0" r="' + (r * 1.85).toFixed(1) + '" fill="none" stroke="' + col + '" stroke-width="1.1" opacity=".46"></circle>' +
          '<circle cx="0" cy="0" r="' + (r * 2.25).toFixed(1) + '" fill="none" stroke="' + col + '" stroke-width=".75" stroke-dasharray="2 5" opacity=".32"></circle>' : '');
      if (n.label) {
        // 冲突说法：标签放到节点正上方（远离吸积盘光晕），字号加大、底色更深
        // 现场节点：同扇区一上一下错开（labelDy 由 nodeSpecs 给出），不再按哈希乱飘
        var ly = isClaim ? -(r + 15) : (n.labelDy || (r + 16));
        texts = '<text class="lbl' + (isClaim ? ' big' : '') + '" text-anchor="middle" y="' + ly + '">' + esc(n.label) + '</text>';
      }
    }
    // 星点收敛后视觉半径变小，补一个透明命中区保证仍容易点中（不影响画面）
    var hitR = n.type === 'agent' ? r : Math.max(13, r * 2.4);
    var hitCircle = '<circle class="hit" cx="0" cy="0" r="' + hitR + '" fill="none" pointer-events="all"></circle>';
    g.innerHTML = '<line class="tail" x1="0" y1="0" x2="0" y2="0"></line><g class="dfm">' + shapes + hitCircle + '</g>' + texts;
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
      // 星点本体色：只留约 1/4 身份色，其余融进环境星光的暖白（与背景星尘同色温体系）
      var st = mixHex(c, '#fffaf2', 0.76);
      // 外围余晕：身份色减半饱和，留一点冷暖倾向（像星云反光），不抢星光本体
      var hal = mixHex(c, '#fff7ea', 0.50);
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
      // 星点柔光：暖白核心 → 低饱和本色 → 透明（无硬边、无尖芒）
      html += '<radialGradient id="sp-' + id + '" cx="50%" cy="50%" r="50%">' +
        '<stop offset="0%" stop-color="#fffdf7" stop-opacity=".96"/>' +
        '<stop offset="14%" stop-color="#fffdf7" stop-opacity=".72"/>' +
        '<stop offset="32%" stop-color="' + c + '" stop-opacity=".42"/>' +
        '<stop offset="62%" stop-color="' + c + '" stop-opacity=".10"/>' +
        '<stop offset="100%" stop-color="' + c + '" stop-opacity="0"/>' +
        '</radialGradient>';
      // 星辰外晕：极淡的身份色余晕，像星云反光，不与黑洞光子环抢亮度
      html += '<radialGradient id="hs-' + id + '" cx="50%" cy="50%" r="50%">' +
        '<stop offset="0%" stop-color="' + hal + '" stop-opacity=".30"/>' +
        '<stop offset="34%" stop-color="' + hal + '" stop-opacity=".11"/>' +
        '<stop offset="70%" stop-color="' + hal + '" stop-opacity=".028"/>' +
        '<stop offset="100%" stop-color="' + hal + '" stop-opacity="0"/>' +
        '</radialGradient>';
      // 星点柔光 bloom：暖白中心 → 极淡染色 → 透明，像真实星光的弥散光斑
      html += '<radialGradient id="sw-' + id + '" cx="50%" cy="50%" r="50%">' +
        '<stop offset="0%" stop-color="#fffefb" stop-opacity=".95"/>' +
        '<stop offset="20%" stop-color="#fffaf0" stop-opacity=".78"/>' +
        '<stop offset="48%" stop-color="' + st + '" stop-opacity=".24"/>' +
        '<stop offset="76%" stop-color="' + st + '" stop-opacity=".06"/>' +
        '<stop offset="100%" stop-color="' + st + '" stop-opacity="0"/>' +
        '</radialGradient>';
      // 四芒星芒：暖白星心 → 极淡染色 → 尖端渐隐成透明（光，而不是实心色块）
      html += '<radialGradient id="st-' + id + '" cx="50%" cy="50%" r="50%">' +
        '<stop offset="0%" stop-color="#fffefb" stop-opacity="1"/>' +
        '<stop offset="16%" stop-color="#fffaf0" stop-opacity=".96"/>' +
        '<stop offset="38%" stop-color="' + st + '" stop-opacity=".78"/>' +
        '<stop offset="66%" stop-color="' + st + '" stop-opacity=".34"/>' +
        '<stop offset="88%" stop-color="' + st + '" stop-opacity=".08"/>' +
        '<stop offset="100%" stop-color="' + st + '" stop-opacity="0"/>' +
        '</radialGradient>';
      // 行星环：两端完全淡出、中段低饱和暖白，避免硬椭圆线
      html += '<linearGradient id="rg-' + id + '" x1="0" y1="0" x2="1" y2="0">' +
        '<stop offset="0%" stop-color="' + c + '" stop-opacity="0"/>' +
        '<stop offset="18%" stop-color="' + c + '" stop-opacity=".34"/>' +
        '<stop offset="44%" stop-color="#fff6e6" stop-opacity=".62"/>' +
        '<stop offset="50%" stop-color="' + c + '" stop-opacity=".80"/>' +
        '<stop offset="56%" stop-color="#fff6e6" stop-opacity=".62"/>' +
        '<stop offset="82%" stop-color="' + c + '" stop-opacity=".34"/>' +
        '<stop offset="100%" stop-color="' + c + '" stop-opacity="0"/>' +
        '</linearGradient>';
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
        '<stop offset="0%" stop-color="' + c + '" stop-opacity=".30"/>' +
        '<stop offset="38%" stop-color="' + c + '" stop-opacity=".14"/>' +
        '<stop offset="72%" stop-color="' + c + '" stop-opacity=".04"/>' +
        '<stop offset="100%" stop-color="' + c + '" stop-opacity="0"/>' +
        '</radialGradient>';
      html += '<clipPath id="pc-' + id + '"><circle cx="0" cy="0" r="34"/></clipPath>';
    });
    // 星核：极亮的暖白点，边缘自然晕开（真实星点的高光核心，不是硬边白点）
    html += '<radialGradient id="coreGlow" cx="50%" cy="50%" r="50%">' +
      '<stop offset="0%" stop-color="#fffefb" stop-opacity="1"/>' +
      '<stop offset="30%" stop-color="#fffaf0" stop-opacity=".92"/>' +
      '<stop offset="62%" stop-color="#fff4e2" stop-opacity=".42"/>' +
      '<stop offset="100%" stop-color="#fff2dc" stop-opacity="0"/>' +
      '</radialGradient>';
    // 星点背后的极淡暗托（不是硬边圆）：在吸积盘亮带上把星点与背景分开，暗空里几乎看不见
    html += '<radialGradient id="backDisc" cx="50%" cy="50%" r="50%">' +
      '<stop offset="0%" stop-color="#04060e" stop-opacity=".40"/>' +
      '<stop offset="45%" stop-color="#04060e" stop-opacity=".22"/>' +
      '<stop offset="78%" stop-color="#04060e" stop-opacity=".06"/>' +
      '<stop offset="100%" stop-color="#04060e" stop-opacity="0"/>' +
      '</radialGradient>';
    // 冲突说法背后的柔边暗盘（不是硬边圆）：让说法节点在吸积盘亮带上也读得清
    html += '<radialGradient id="claimDisc" cx="50%" cy="50%" r="50%">' +
      '<stop offset="0%" stop-color="#04060e" stop-opacity=".70"/>' +
      '<stop offset="52%" stop-color="#04060e" stop-opacity=".48"/>' +
      '<stop offset="82%" stop-color="#04060e" stop-opacity=".16"/>' +
      '<stop offset="100%" stop-color="#04060e" stop-opacity="0"/>' +
      '</radialGradient>';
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
    // 悬停/选中 Agent 时顺着星体亮起的一段轨道流光（比整圈发亮更有主次）
    orbit.hoverArcs = {};
    ['researcher', 'pm', 'writer'].forEach(function (id) {
      var arc = document.createElementNS(SVGNS, 'path');
      arc.setAttribute('class', 'hover-arc');
      arc.setAttribute('stroke', agColor(id));
      arc.setAttribute('opacity', '0');
      decor.appendChild(arc);
      orbit.hoverArcs[id] = arc;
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
        var cr = S.step === 2 ? '242,196,136' : (S.step === 3 ? '214,226,246' : '186,210,236');
        burstSplat(55, geo.cx, geo.cy, geo.shadowR * 1.15, cr);
      }
      // 记忆写入视觉叙事：真实发起 Agent → 粒子汇聚 → 吸积盘光波；计数由 rollTo 平滑更新，
      // 右下角记忆面板由 renderSheet 推入新记录
      var actor = narrativeActor(S.step);
      if (actor) narrative(S.step, actor, S.step === 2 || S.step === 3 ? '242,196,136' : '246,226,190');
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

  /* 每帧运动：公转推进、转交吸力曲线、淡入淡出、鼠标温和引力与悬停反馈。
   * 第 10 轮·第二轮：旧的「加速度 + 欠阻尼弹簧」在鼠标停留时会持续累积动能，
   * 阻尼比 ζ≈0.4，节点来回过冲 30px，体感就是「一碰小球就剧烈晃动」。
   * 现在改成「目标偏移 + 指数平滑逼近」：无速度项、无过冲、停留即静止；
   * 偏移按未叠加偏移的轨道位置计算，且指针贴近星点时（<36px）衰减到 0，
   * 位移上限 5px（行星 2.2px），指针移开后柔和回位。 */
  function tickFlow(dt) {
    if (mouseOn) {
      if (mpx < -9000) { mpx = mouseSX; mpy = mouseSY; }
      var mf = Math.min(1, dt * 10);
      mpx += (mouseSX - mpx) * mf;
      mpy += (mouseSY - mpy) * mf;
    }
    var R = 110;                          // 引力半径（px）
    var follow = motion ? 1 - Math.exp(-dt * 6.0) : 1;
    var hovF = motion ? 1 - Math.exp(-dt * 9.5) : 1;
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
        if (n.arcT > 0) n.arcT = Math.max(0, n.arcT - dt);
      }

      var isAg = n.type === 'agent';
      var tx = 0, ty = 0, hovTarget = 0;
      if (motion && mouseOn && n.sx !== undefined) {
        // 用「未叠加偏移」的轨道位置算力与悬停：旧版用 n.sx（含自身偏移）做反馈，
        // 指针贴近星点时星点被吸向指针 → 距离变小、力更大 → 在 2px 截止圈附近反复弹跳；
        // 现在力场只由指针与轨道位置决定，指针停住即静止，悬停判定也不会闪进闪出。
        var bx = n.bx !== undefined ? n.bx : n.sx;
        var by = n.by !== undefined ? n.by : n.sy;
        var dx = mpx - bx, dy = mpy - by;
        var d2 = dx * dx + dy * dy;
        if (d2 < R * R) {
          var d = Math.sqrt(d2) || 1e-4;
          var w = 1 - d / R;
          w = w * w;
          // 内圈 36px 内平滑衰减到 0：指针真正靠近星点时星点稳住不动，方便悬停与点击
          var nf = Math.min(1, d / 36);
          nf = nf * nf * (3 - 2 * nf);
          var maxOff = isAg ? 2.2 : (n.type === 'claim' ? 3.4 : 5.0);
          tx = (dx / d) * w * nf * maxOff;
          ty = (dy / d) * w * nf * maxOff;
        }
        // 悬停判定：行星区域更大；星辰只需靠近核心
        var hr = isAg ? 44 : (n.r + 15);
        if (d2 < hr * hr) hovTarget = 1;
      }
      // 左侧 Agent 行悬停：等价于鼠标悬在该行星上（同样放大、光晕、轨道弧高亮）
      if (isAg && hoverAgentId && n.agent === hoverAgentId) hovTarget = 1;
      n.ox += (tx - n.ox) * follow;
      n.oy += (ty - n.oy) * follow;
      if (!mouseOn && Math.abs(n.ox) < 0.05) n.ox = 0;
      if (!mouseOn && Math.abs(n.oy) < 0.05) n.oy = 0;
      n.hov = (n.hov || 0) + (hovTarget - (n.hov || 0)) * hovF;
      n.sel = (n.sel || 0) + ((selectedNode === n ? 1 : 0) - (n.sel || 0)) * (motion ? 1 - Math.exp(-dt * 8) : 1);
      // 拖尾只表达「偏移方向」，不再用速度积分，避免长线与抖动
      n.vx = n.ox * 0.8;
      n.vy = n.oy * 0.8;
    }
  }

  /* ---------------- 粒子层（高斯泼溅 + 点云）
   * 1) 背景星点：884 颗远景星，按大小分三档，冷暖八色，软边（径向渐变泼溅）
   * 2) 绕黑洞星尘：230 颗，内快外慢公转，蓝/金/白三色
   * 3) 轨道尘埃带：沿三条轨道撒 150 颗，贴着轨道慢慢转（呼应虚线轨迹）
   * 4) 点云泼溅：随阶段/冲突/鼠标爆散的高斯软斑（转场时喷一层）
   * 5) 流星：偶尔划过
   * 全部走离屏缓存软点 sprite，绘制时 drawImage 贴（比逐个 arc 快一个量级）。
   */
  var dust = { cv: null, ctx: null, w: 0, h: 0, dpr: 1, parts: [], stars: [], belt: [], meteors: [], splats: [], streams: [], t: 0, sprites: {} };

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
    g.addColorStop(0, 'rgba(' + rgb + ',0.86)');
    g.addColorStop(0.16, 'rgba(' + rgb + ',0.52)');
    g.addColorStop(0.40, 'rgba(' + rgb + ',0.16)');
    g.addColorStop(0.72, 'rgba(' + rgb + ',0.035)');
    g.addColorStop(1, 'rgba(' + rgb + ',0)');
    c.fillStyle = g;
    c.fillRect(0, 0, S, S);
    dust.sprites[key] = cv;
    return cv;
  }

  /* 亮星 sprite：柔和点光源 + 一道极细短的衍射微光。
     不再画十字/四芒星贴纸 —— 真实长曝光星点是「圆核 + 极淡短痕」，克制才有电影感。 */
  function makeStarSprite(rgb, size) {
    var bucket = Math.max(2, Math.min(7, Math.round(size * 2.0)));
    var key = 's' + rgb + '|' + bucket;
    if (dust.sprites[key]) return dust.sprites[key];
    var S = Math.ceil(bucket * 6.2);
    var cv = document.createElement('canvas');
    cv.width = S; cv.height = S;
    var c = cv.getContext('2d');
    var h = S / 2;
    var g = c.createRadialGradient(h, h, 0, h, h, h);
    g.addColorStop(0, 'rgba(255,253,248,0.90)');
    g.addColorStop(0.09, 'rgba(' + rgb + ',0.56)');
    g.addColorStop(0.28, 'rgba(' + rgb + ',0.14)');
    g.addColorStop(0.62, 'rgba(' + rgb + ',0.025)');
    g.addColorStop(1, 'rgba(' + rgb + ',0)');
    c.fillStyle = g; c.fillRect(0, 0, S, S);
    c.globalCompositeOperation = 'lighter';
    var lg = c.createLinearGradient(h * 0.36, h, h * 1.64, h);
    lg.addColorStop(0, 'rgba(' + rgb + ',0)');
    lg.addColorStop(0.5, 'rgba(255,250,240,0.22)');
    lg.addColorStop(1, 'rgba(' + rgb + ',0)');
    c.fillStyle = lg;
    c.beginPath();
    c.moveTo(h * 0.36, h); c.quadraticCurveTo(h, h - h * 0.020, h * 1.64, h);
    c.quadraticCurveTo(h, h + h * 0.020, h * 0.36, h); c.fill();
    dust.sprites[key] = cv;
    return cv;
  }
  function wrap01(v) { return v - Math.floor(v); }

  function initDust() {
    var cv = $('#dust-canvas');
    if (!cv) return;
    dust.cv = cv; dust.ctx = cv.getContext('2d');
    resizeDust();
    window.addEventListener('resize', function () { resizeDust(); dust._acc = 1; placeOrbit(true); });
    dust.parts = []; dust.stars = []; dust.belt = []; dust.meteors = []; dust.splats = [];
    var i, rnd = Math.random;
    // 星域：总数 1264（背景星 884 分三层 + 绕洞星尘 230 + 轨道尘埃 150）。
    // 背景星色温拉开层次：暖白 / 蓝白 / 冰蓝 / 淡青 / 香槟金 / 琥珀 / 淡玫 / 藕紫，以冷色为主、暖色点睛；
    // 星点数量与亮度比上一版略提，让「星辰」成片、有银河感，但仍压住亮度不抢黑洞与三个 Agent。
    // 1) 背景星点：三层景深（远/中/近），各层速度、方向、亮度、闪烁频率都不同
    var STAR_RGB = ['240,243,250', '208,224,250', '160,204,246', '150,214,222',
                    '250,228,188', '255,206,150', '240,196,206', '196,206,238'];
    var layers = [
      { n: 520, sz: [0.28, 0.72], op: [0.09, 0.28], sp: [0.0005, 0.0010], spark: 0 },
      { n: 300, sz: [0.46, 1.02], op: [0.15, 0.40], sp: [0.0012, 0.0022], spark: 0 },
      { n: 64,  sz: [0.82, 1.45], op: [0.28, 0.60], sp: [0.0022, 0.0038], spark: 0.22 }
    ];
    layers.forEach(function (ly, li) {
      for (var j = 0; j < ly.n; j++) {
        var cr = rnd();
        var rgb = cr < 0.28 ? STAR_RGB[0] : cr < 0.44 ? STAR_RGB[1] : cr < 0.58 ? STAR_RGB[2] :
          cr < 0.66 ? STAR_RGB[3] : cr < 0.80 ? STAR_RGB[4] : cr < 0.88 ? STAR_RGB[5] :
          cr < 0.94 ? STAR_RGB[6] : STAR_RGB[7];
        var ang = rnd() * Math.PI * 2, spd = ly.sp[0] + rnd() * (ly.sp[1] - ly.sp[0]);
        dust.stars.push({
          x: rnd(), y: rnd(),
          vx: Math.cos(ang) * spd, vy: Math.sin(ang) * spd * 0.72,
          sz: ly.sz[0] + Math.pow(rnd(), 1.8) * (ly.sz[1] - ly.sz[0]),
          op: ly.op[0] + rnd() * (ly.op[1] - ly.op[0]),
          ph: rnd() * Math.PI * 2,
          tw: 0.22 + rnd() * 0.95,
          rgb: rgb,
          spark: rnd() < ly.spark
        });
      }
    });
    // 2) 绕黑洞星尘：开普勒差速（内圈快、外圈慢），冰蓝为主 + 少量香槟金余烬
    for (i = 0; i < 230; i++) {
      var rr = rnd();
      var rad = 1.12 + Math.pow(rnd(), 0.62) * 3.0;
      dust.parts.push({
        a: rnd() * Math.PI * 2,
        r: rad,
        w: 0.115 / Math.pow(rad, 1.42) * (0.85 + rnd() * 0.3),
        sz: 0.35 + rnd() * 0.80,
        op: 0.07 + rnd() * 0.24,
        ph: rnd() * Math.PI * 2,
        tw: 0.3 + rnd() * 1.1,
        rgb: rnd() < 0.62 ? '214,226,244' : (rnd() < 0.62 ? '186,210,236' : '246,220,178')
      });
    }
    // 3) 轨道尘埃带（贴三条轨道，与轨道虚线同向流动）
    for (i = 0; i < 150; i++) {
      dust.belt.push({
        ring: i % 3,
        a: rnd() * Math.PI * 2,
        dr: (rnd() - 0.5) * 0.028,
        sz: 0.32 + rnd() * 0.60,
        op: 0.06 + rnd() * 0.14,
        ph: rnd() * Math.PI * 2,
        tw: 0.3 + rnd() * 1.0,
        rgb: ['186,210,236', '235,214,178', '166,196,222'][i % 3]
      });
    }
    // 预热 sprite：初始化时把每颗粒子的软点缓存好，tickDust 里直接读 p.sp
    var warm = function (arr, allowSpark) {
      for (var j = 0; j < arr.length; j++) {
        var p = arr[j];
        p.sp = allowSpark && p.spark ? makeStarSprite(p.rgb, p.sz * 1.45) : makeSprite(p.rgb, p.sz);
        p.spr = p.sp.width;
      }
    };
    warm(dust.stars, true); warm(dust.parts, false); warm(dust.belt, false);
  }
  function resizeDust() {
    if (!dust.cv) return;
    // dpr 上限 1.5（跟屏幕一致，不再压到 1）：压到 1 虽然省 ~1ms，但 1.5 倍屏上星尘会变糊，
    // 用户一眼就看出「画质降低了」。实测 dpr 1.5（3840×2400）比 1（2560×1600）只多 1% 慢帧
    // （p90 12.6→16.6ms、slowPct 1→2%），代价可接受，所以恢复清晰度。
    dust.dpr = Math.min(window.devicePixelRatio || 1, 1.5);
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

  /* 记忆写入的视觉叙事：从真实发起 Agent 的星体出发，沿轨道螺旋汇聚到黑洞，
     抵达时吸积盘给一次光波反馈。粒子数量有上限，全部走已缓存的软点 sprite。 */
  function streamToCore(agentId, count, rgb) {
    var a = orbit.byId['agent-' + agentId];
    if (!a || a.sx === undefined || !geo.orbitRx) return;
    var a0 = Math.atan2((a.sy - geo.cy) / FLAT_RING[0], a.sx - geo.cx);
    var r0 = Math.hypot(a.sx - geo.cx, a.sy - geo.cy);
    for (var i = 0; i < count; i++) {
      dust.streams.push({
        a0: a0 + (Math.random() - 0.5) * 0.28,
        r0: r0 * (0.92 + Math.random() * 0.16),
        t: -Math.random() * 0.55,
        dur: 1.10 + Math.random() * 0.60,
        swirl: 0.70 + Math.random() * 0.55,
        sz: 1.2 + Math.random() * 1.7,
        rgb: rgb || '255,214,150'
      });
    }
    if (dust.streams.length > 140) dust.streams.splice(0, dust.streams.length - 140);
  }

  // 每一步的发起 Agent 都从真实 state 里取，不写死剧本角色
  function narrativeActor(step) {
    if (step === 1) {
      var hs = S.handoffs || [];
      return hs.length ? hs[hs.length - 1].from_agent : null;
    }
    if (step === 2) {
      // 冲突说法挂在 conflicts.budget.claims（不是 conflict_case）
      var cl = (S.conflicts && S.conflicts.budget && S.conflicts.budget.claims) ||
        (S.conflict_case && S.conflict_case.claims) || [];
      if (!cl.length) return null;
      var hit = cl.filter(function (c) { return String(c.claim) === '8000'; })[0];
      return (hit || cl[cl.length - 1]).agent_id;
    }
    if (step === 3) return (S.resolution || {}).resolver || null;
    if (step === 4) {
      var fs = (S.facts || []).filter(function (f) { return f.live; });
      return fs.length ? fs[fs.length - 1].agent_id : null;
    }
    return null;
  }

  var narrT = 0, flashT = 0;
  function narrative(step, agentId, rgb) {
    if (!motion) return;
    var ag = agentId && orbit.byId['agent-' + agentId];
    if (!ag) return;
    ag.pulse = 1;                                  // 1) 发起 Agent 星体能量反馈
    // 冲突 / 裁决：相关 Agent 星体短暂反馈 + 各自轨道亮起一段流光（相关方从真实 claims / resolution 取）
    if (step === 2 || step === 3) {
      var ids = {};
      ids[agentId] = 1;
      var cl = (S.conflicts && S.conflicts.budget && S.conflicts.budget.claims) || [];
      cl.forEach(function (c) { ids[c.agent_id] = 1; });
      if (step === 3 && S.resolution && S.resolution.winner_agent_id) ids[S.resolution.winner_agent_id] = 1;
      ['researcher', 'pm', 'writer'].forEach(function (id) {
        var an = orbit.byId['agent-' + id];
        if (an && ids[id]) an.arcT = 2.4;
      });
      if (ag.el) {
        ag.el.classList.remove('conflict-flash');
        void ag.el.getBoundingClientRect();
        ag.el.classList.add('conflict-flash');
        clearTimeout(flashT);
        flashT = setTimeout(function () { if (ag.el) ag.el.classList.remove('conflict-flash'); }, 950);
      }
    }
    streamToCore(agentId, 30, rgb);                // 2) 粒子沿轨道向黑洞汇聚
    clearTimeout(narrT);
    narrT = setTimeout(function () {               // 3) 抵达时吸积盘给一次柔和光波
      if (bh && !document.hidden) bh.setMood({ flash: 0.32 });
      shock(step === 2 || step === 3 ? 'warm' : (step === 1 ? 'cool' : ''));
    }, 820);
  }

  function tickDust(dt) {
    if (!dust.ctx || !geo.orbitRx) return;
    if (document.body.classList.contains('sheet-open')) { dust._acc = 0; return; }
    if (!motion) { if (!dust._cleared) { dust.ctx.clearRect(0, 0, dust.w, dust.h); dust._cleared = 1; } return; }
    // 30fps 节流：星尘背景缓慢移动，30fps 肉眼无差，把合成线程留给黑洞与点击反馈
    dust._acc = (dust._acc || 0) + dt;
    if (dust._acc < 1 / 30) return;
    dt = dust._acc; dust._acc = 0;
    var ctx = dust.ctx, w = dust.w, h = dust.h;
    ctx.clearRect(0, 0, w, h);
    ctx.globalCompositeOperation = 'lighter';
    dust.t += dt;
    var t = dust.t, cx = geo.cx, cy = geo.cy, R = geo.shadowR;
    var i, p, sp;

    // 1) 背景星点：三层景深，各层速度/方向不同（近层快、远层慢）+ 呼吸闪烁；极少数亮星带柔和衍射微光
    for (i = 0; i < dust.stars.length; i++) {
      p = dust.stars[i];
      var sx = wrap01(p.x + t * p.vx) * w;
      var sy = wrap01(p.y + t * p.vy) * h;
      var sa = p.op * (0.58 + 0.42 * Math.sin(t * p.tw + p.ph));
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

    // 4b) 记忆写入：粒子沿轨道螺旋汇向黑洞，带短尾迹；抵达时由叙事回调点亮吸积盘
    for (i = dust.streams.length - 1; i >= 0; i--) {
      p = dust.streams[i];
      p.t += dt;
      if (p.t > p.dur) { dust.streams.splice(i, 1); continue; }
      if (p.t < 0) continue;
      var u = p.t / p.dur, e = 1 - Math.pow(1 - u, 2.2);
      var ang = p.a0 + p.swirl * e, rad = p.r0 * (1 - e * 0.94);
      var flat = FLAT_RING[0] + (1 - FLAT_RING[0]) * e;
      var x = cx + Math.cos(ang) * rad, y = cy + Math.sin(ang) * rad * flat;
      var fade = Math.sin(Math.PI * Math.min(1, u * 1.15)) * (u > 0.85 ? (1 - u) / 0.15 : 1);
      var u2 = Math.max(0, u - 0.045), e2 = 1 - Math.pow(1 - u2, 2.2);
      var ang2 = p.a0 + p.swirl * e2, rad2 = p.r0 * (1 - e2 * 0.94);
      var flat2 = FLAT_RING[0] + (1 - FLAT_RING[0]) * e2;
      var tx = cx + Math.cos(ang2) * rad2, ty = cy + Math.sin(ang2) * rad2 * flat2;
      ctx.strokeStyle = 'rgba(' + p.rgb + ',' + (fade * 0.38).toFixed(3) + ')';
      ctx.lineWidth = 1.1; ctx.lineCap = 'round';
      ctx.beginPath(); ctx.moveTo(tx, ty); ctx.lineTo(x, y); ctx.stroke();
      sp = makeSprite(p.rgb, p.sz * (1 + e * 0.8));
      ctx.globalAlpha = Math.max(0, fade) * 0.85;
      ctx.drawImage(sp, (x - sp.width / 2) | 0, (y - sp.width / 2) | 0);
    }
    ctx.globalAlpha = 1;

    // 5) 流星：更克制（约每 4~6 秒一颗），细、冷、尾巴渐隐
    if (Math.random() < dt * 0.28 && dust.meteors.length < 2) {
      var ang0 = -0.30 - Math.random() * 0.42 + (Math.random() < 0.5 ? 0 : Math.PI);
      var spd = 380 + Math.random() * 300;
      dust.meteors.push({
        x: Math.random() * w, y: Math.random() * h * 0.6,
        vx: Math.cos(ang0) * spd, vy: Math.abs(Math.sin(ang0)) * spd * (Math.random() < 0.5 ? -1 : 1),
        life: 0, max: 0.9 + Math.random() * 0.7, len: 56 + Math.random() * 54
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

  /* 悬停 Agent 的身份简介：只显示真实 state 里的角色与计数，不编数字；
     面板/抽屉打开时自动退场，快速划过多个星体不会残留或闪跳 */
  var tip = { id: '', tHide: 0 };
  function updateAgentTip() {
    var el = $('#agent-tip');
    if (!el) return;
    // 窄屏布局信息密度已经很高，悬停浮层只在宽屏出现（窄屏点开详情即可）
    var blocked = window.innerWidth < 900 || document.body.classList.contains('panel-open') || document.body.classList.contains('sheet-open');
    var best = null, bestH = 0.32;
    for (var i = 0; i < orbit.items.length; i++) {
      var n = orbit.items[i];
      if (n.type === 'agent' && !n.dying && (n.hov || 0) > bestH) { best = n; bestH = n.hov; }
    }
    if (blocked || !best) {
      if (tip.id) {
        tip.id = '';
        el.classList.remove('show');
        clearTimeout(tip.tHide);
        tip.tHide = setTimeout(function () { if (!tip.id) el.hidden = true; }, 190);
      }
      return;
    }
    clearTimeout(tip.tHide);
    if (tip.id !== best.id) {
      tip.id = best.id;
      var act = (S.agent_activity || {})[best.agent] || {};
      el.innerHTML = '<div class="tip-top"><span class="tip-dot" style="background:' + best.color + '"></span>' +
        esc(agName(best.agent)) + '</div>' +
        '<div class="tip-role">' + esc((S.agents[best.agent] || {}).role || '') + '</div>' +
        '<div class="tip-stat">核心 ' + (act.written_facts || 0) + ' · 私有 ' + (act.private_count || 0) + ' · 交接 ' + (act.handoffs_sent || 0) + '</div>';
      el.hidden = false;
      el.classList.add('show');
    }
    var left = Math.max(126, Math.min(window.innerWidth - 126, best.sx));
    // 浮层高约 103px、transform 上移 12px；优先放星体上方，放不下就翻到下方，避免压住星体
    var desired = best.sy - best.r - 106;
    var top = desired >= 92 ? desired : Math.min(window.innerHeight - 120, best.sy + best.r + 34);
    if (tip._l !== Math.round(left)) { tip._l = Math.round(left); el.style.left = left.toFixed(0) + 'px'; }
    if (tip._t !== Math.round(top)) { tip._t = Math.round(top); el.style.top = top.toFixed(0) + 'px'; }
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
      var hovK = 1 + (isAgent ? 0.045 : 0.09) * (n.hov || 0) + (isAgent ? 0.11 * (n.sel || 0) : 0);
      var sx = (1 + (isAgent ? 0.06 : 0.15) * tidal + 0.26 * pk) * sc * hovK;
      var sy = (1 - (isAgent ? 0.04 : 0.09) * tidal) * sc * hovK;
      var rad = R * ORBIT_SCALE * K_RING[n.ring] * (n.kBase || 1) * k * radial;
      var bx = cx + Math.cos(a) * rad;
      var by = cy + Math.sin(a) * rad * FLAT_RING[n.ring];
      n.bx = bx; n.by = by;
      var x = bx + n.ox;
      var y = by + n.oy;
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
        var hov = Math.min(1, base + n.pulse * 0.35 + pk * 0.3 + (n.hov || 0) * 0.15 + (isAgent ? 0.22 * (n.sel || 0) : 0));
        if (Math.abs((n._hov || -9) - hov) > 0.02) { n._hov = hov; n.haloEl.setAttribute('opacity', hov.toFixed(2)); }
      }
      if (n.tail) {
        var sp = Math.hypot(n.vx, n.vy) + (pk > 0 ? pk * 2.2 : 0);
        var tv = sp > 0.2 ? Math.min(0.55, sp * 0.14) : 0;
        if (Math.abs((n._tv || 0) - tv) > 0.02) {
          n._tv = tv;
          if (tv > 0) {
            n.tail.setAttribute('x2', (-n.vx * 2.6).toFixed(1));
            n.tail.setAttribute('y2', (-n.vy * 2.6).toFixed(1));
          }
          n.tail.setAttribute('opacity', tv.toFixed(2));
        }
      }
    }
    // 轨道流光：跟随悬停/选中的 Agent，只亮它脚下那一段弧，避免三条轨道同时抢眼
    for (var hi = 0; hi < items.length; hi++) {
      var an = items[hi];
      if (an.type !== 'agent' || !orbit.hoverArcs || !orbit.hoverArcs[an.agent]) continue;
      var arcEl = orbit.hoverArcs[an.agent];
      var arcBoost = Math.min(1, (an.arcT || 0) / 1.2) * 0.44;
      var strength = Math.min(0.78, (an.hov || 0) * 0.46 + (an.sel || 0) * 0.34 + arcBoost);
      if (Math.abs((an._arcOp || 0) - strength) > 0.02) { an._arcOp = strength; arcEl.setAttribute('opacity', strength.toFixed(2)); }
      if (strength > 0.02) {
        var aRad = R * ORBIT_SCALE * K_RING[0] * (1 + 0.008 * Math.sin(orbitT * 0.7));
        var aRy = aRad * FLAT_RING[0];
        var a0 = an.a - 0.30, a1 = an.a + 0.30;
        var arcD = 'M' + (cx + Math.cos(a0) * aRad).toFixed(1) + ',' + (cy + Math.sin(a0) * aRy).toFixed(1) +
          ' A' + aRad.toFixed(1) + ',' + aRy.toFixed(1) + ' 0 0 1 ' +
          (cx + Math.cos(a1) * aRad).toFixed(1) + ',' + (cy + Math.sin(a1) * aRy).toFixed(1);
        if (an._arcD !== arcD) { an._arcD = arcD; arcEl.setAttribute('d', arcD); }
      }
    }
    updateAgentTip();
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
        // 行星名牌：局部坐标 y = r + 38 = 70，胶囊 58×21
        lab.push({ n: ln, l: ln.sx - 29, r: ln.sx + 29, y: ln.sy + 70, base: ln.sy + 70, h: 21, fixed: true, order: 0 });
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
      var myFacts = (S.facts || []).filter(function (f) { return f.agent_id === n.agent; })
        .sort(function (x, y) {
          if (!!y.live !== !!x.live) return y.live ? 1 : -1;
          return String(y.written_at || '').localeCompare(String(x.written_at || ''));
        }).slice(0, 3);
      var myPriv = ((S.private || {})[n.agent] || {}).items || [];
      var memHtml = myFacts.length ? myFacts.map(function (f) {
        return '<div class="np-mem"><i style="--c:' + agColor(f.agent_id) + '"></i><b>' + esc(short(f.claim, 20)) + '</b>' +
          '<em>' + (f.live ? '现场' : '预置') + '</em></div>';
      }).join('') : '<div class="empty"><b>还没有记忆</b></div>';
      html = '<div class="np-top"><span style="width:8px;height:8px;border-radius:50%;background:' + agColor(n.agent) + '"></span>' +
        'Agent 节点<button class="np-close" type="button">返回总览</button></div>' +
        '<h3>' + esc(a.name) + '</h3><p>' + esc(a.role) + '</p>' +
        '<div class="np-stats">' +
          '<div class="np-stat"><b>' + (act.written_facts || 0) + '</b><span>写入核心</span></div>' +
          '<div class="np-stat"><b>' + (act.private_count || 0) + '</b><span>私有草稿</span></div>' +
          '<div class="np-stat"><b>' + (act.handoffs_sent || 0) + '</b><span>发出交接</span></div>' +
        '</div>' +
        '<div class="np-sec"><div class="np-sec-h">最近写入<em>现场 ' + (act.written_live || 0) + ' 条</em></div>' +
          '<div class="np-mems">' + memHtml + '</div></div>' +
        (myPriv.length ? '<div class="np-sec"><div class="np-sec-h">私有草稿<em>仅本人可读</em></div><div class="np-mems">' +
          myPriv.map(function (it) {
            return '<div class="np-mem"><i style="--c:' + agColor(n.agent) + '"></i><b>' + esc(short(it.text, 22)) + '</b><em>上锁</em></div>';
          }).join('') + '</div></div>' : '') +
        '<div class="np-sec"><div class="np-sec-h">检索权限</div><div class="np-perm">' +
          '<div>可写 <b>' + esc((S.permissions[n.agent].write || []).join(' / ')) + '</b></div>' +
          '<div>可读 <b>' + esc((S.permissions[n.agent].read || []).join(' / ')) + '</b></div>' +
          '<div>收到交接 <b>' + (act.handoffs_received || 0) + '</b> 次</div>' +
        '</div></div>' +
        '<div class="np-actions"><button class="btn btn-ghost btn-sm" type="button" data-np-views>在全部视图里查看</button></div>';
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
    clearTimeout(openNode._t);
    setSelection(n);
    // 点 Agent 时先让镜头穿轨道推进，再展开面板；快速连点会取消上次的定时器
    if (n.type === 'agent' && motion) {
      openNode._t = setTimeout(function () { showPanel(p, 'node'); }, 130);
    } else {
      showPanel(p, 'node');
    }
    $('.np-close', p).addEventListener('click', closePanel);
    var npv = $('[data-np-views]', p);
    if (npv) npv.addEventListener('click', function () { closePanel(); openDrawer('network'); });
  }
  /* 选中态：行星柔和高亮环 + 其余节点让位；与镜头推进/左移同步，快速连点不会残留 */
  var selectedEl = null;
  var selectedNode = null;
  function setSelection(n) {
    var el = n && n.el ? n.el : null;
    if (selectedEl && selectedEl !== el) selectedEl.classList.remove('selected');
    selectedEl = el;
    selectedNode = n && n.type === 'agent' ? n : null;
    if (bh) {
      if (selectedNode && selectedNode.sx !== undefined) {
        bh.setFocus((selectedNode.sx - geo.cx) / (geo.orbitRx || 1), (selectedNode.sy - geo.cy) / (geo.orbitRx || 1), true);
      } else {
        bh.setFocus(undefined, undefined, false);
      }
    }
    var svg = $('#orbits');
    if (svg) {
      var nodes = svg.querySelectorAll('.node');
      var isPlanet = !!(n && n.type === 'agent');
      for (var i = 0; i < nodes.length; i++) {
        var other = nodes[i] !== el;
        nodes[i].classList.toggle('dim', !!(n && other && isPlanet));
        nodes[i].classList.toggle('dim-lite', !!(n && other && !isPlanet));
      }
    }
    if (el) el.classList.add('selected');
  }
  /* 面板显隐统一入口：带进出动画 + 定时器可取消（快速连点不会错乱） */
  function showPanel(el, kind) {
    if (!el) return;
    clearTimeout(el._tHide);
    el.hidden = false;
    el.classList.remove('out');
    el.style.animation = 'none';
    void el.offsetWidth;          // 强制回流，重启动画
    el.style.animation = '';
    if (kind === 'node') document.body.classList.add('panel-open');
  }
  function hidePanel(el, kind) {
    if (kind === 'node') document.body.classList.remove('panel-open');
    if (!el || el.hidden) return;
    clearTimeout(el._tHide);
    el.classList.add('out');
    el._tHide = setTimeout(function () {
      el.hidden = true;
      el.classList.remove('out');
    }, 140);
  }
  function closePanel() {
    clearTimeout(openNode._t);
    setSelection(null);
    hidePanel($('#node-panel'), 'node');
  }

  /* ---------------- 数据声明（红线：预置 vs 现场） ---------------- */
  function openDeclare() {
    var el = $('#declare-panel');
    var note = $('#declare-note');
    if (note) {
      var bits = [];
      if (S && S.mode === 'live') {
        bits.push('当前是真实模式：本页的写入 / 检索 / 裁决来自真实 MemoraX。');
      } else {
        bits.push('当前是离线模拟：本页的写入 / 检索由本地 FakeMemorax 假服务完成，不是 MemoraX 真实返回（仅测试 / 断网兜底）。');
      }
      if (S && S.mode_note) bits.push(S.mode_note);
      if (S && S.declared) bits.push(S.declared);
      note.textContent = bits.join(' ');
    }
    var veil = $('#declare-veil'); if (veil) veil.hidden = false;
    showPanel(el);
  }
  function closeDeclare() {
    var veil = $('#declare-veil'); if (veil) veil.hidden = true;
    hidePanel($('#declare-panel'));
  }

  /* ---------------- 数据源切换（离线演示 ↔ 真实 MemoraxClient） ---------------- */
  function curMode() { return (S && S.mode === 'live') ? 'live' : 'offline'; }
  function modeKeyInput() { return $('#mode-key'); }
  function clearModeErr() {
    var err = $('#mode-err');
    if (err) { err.hidden = true; err.textContent = ''; }
  }
  function setModeErr(msg) {
    var err = $('#mode-err');
    if (err) { err.textContent = msg || ''; err.hidden = !msg; }
  }
  function refreshKeyInfo() {
    // 只问「本机有没有可用 Key、从哪来」，服务端绝不回显 Key 本身
    return fetch('/api/health', { headers: apiHeaders() }).then(function (r) { return r.json(); }).then(function (j) {
      keyInfo = { can: !!(j && j.can_live), from: (j && j.key_from) || null, note: (j && j.key_note) || '' };
      syncModeDialog();
    }).catch(function () { /* 读不到就按「还没配置」处理，让用户填 */ });
  }
  function syncModeDialog() {
    $$('.mode-opt').forEach(function (b) {
      var on = b.getAttribute('data-mode') === modeSel;
      b.classList.toggle('on', on);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
    });
    var isLive = modeSel === 'live';
    var box = $('#mode-key-box');
    if (box) box.hidden = !isLive;
    var inp = modeKeyInput();
    var typed = !!(inp && inp.value.trim());
    var state = $('#mode-key-state');
    if (state) {
      state.textContent = keyInfo.can
        ? '本机已配置 Key' + (keyInfo.from === 'input' ? '（只在本次服务运行期间有效）' : '') + '，留空直接用；填新的会替换。'
        : '还没有配置 Key，在上面贴一个（在 platform.memoraxai.com 控制台创建）。';
    }
    if (inp) inp.placeholder = (keyInfo.can && !typed) ? '本机已配置，留空沿用；填新的则替换' : '粘贴你的 Key';
    var runNote = $('#mode-run-note');
    if (runNote) {
      runNote.hidden = !isLive;
      if (isLive) {
        runNote.textContent = typed
          ? '用这个 Key 连真实库：它在这一台上还没跑过的话，会为它新开一场（独立命名空间 + 单独本地账本），约 4 分钟灌入 16+2+4 条预置历史（页面顶部有进度条），然后停在第 0 步。'
          : '每个 Key 各有一场独立的真实演示：换一个 Key 就连到它自己那一场；还没跑过的 Key 会从第 0 步开始（第一次约 4 分钟灌预置历史，有进度条）。';
      }
    }
    var restart = $('#mode-restart');
    if (restart) {
      restart.hidden = !(isLive && curMode() === 'live');
      if (!restart.hidden) {
        var rBusy = restart.getAttribute('data-busy') === '1';
        restart.textContent = rBusy ? '正在新开一场并灌预置历史…' : '这个 Key 新开一场（从第 0 步重新开始）';
      }
    }
    var go = $('#mode-go');
    if (!go) return;
    var busy = go.getAttribute('data-busy') === '1';
    var same = modeSel === curMode();
    var replace = isLive && same && typed;        // 已是真实模式，填了新 Key → 用新 Key 重连
    var needKey = isLive && !keyInfo.can && !typed;
    go.disabled = busy || (same && !replace) || needKey;
    go.setAttribute('data-need-key', needKey ? '1' : '0');
    if (!busy) {
      go.textContent = replace ? '用新 Key 重新连接'
        : same ? '当前就是这个模式'
        : needKey ? '先填入 Key'
        : isLive ? (typed ? '验证 Key 并连接' : '连接真实库') : '切回离线模拟';
    }
  }
  function openModeDialog() {
    closeMenu();
    var panel = $('#mode-panel'), veil = $('#mode-veil');
    if (!panel || !veil) return;
    modeSel = curMode();
    clearModeErr();
    var inp = modeKeyInput();
    if (inp) { inp.value = ''; inp.type = 'password'; }
    var eye = $('#mode-key-eye');
    if (eye) { eye.textContent = '显示'; eye.setAttribute('aria-pressed', 'false'); }
    var go = $('#mode-go'); if (go) go.removeAttribute('data-busy');
    var restart = $('#mode-restart');
    if (restart) { restart.removeAttribute('data-busy'); restart.disabled = false; }
    syncModeDialog();
    veil.hidden = false;
    showPanel(panel);
    refreshKeyInfo().then(function () {
      syncModeDialog();
      if (modeSel === 'live' && !keyInfo.can && inp) inp.focus();
    });
    if (modeSel === 'live' && !keyInfo.can) { if (inp) inp.focus(); }
    else if (go && !go.disabled) go.focus();
    else { var cur = $('.mode-opt.on'); if (cur) cur.focus(); }
  }
  function closeModeDialog() {
    var panel = $('#mode-panel'), veil = $('#mode-veil');
    if (!panel || panel.hidden) return;
    var go = $('#mode-go');
    if (go && go.getAttribute('data-busy') === '1') return; // 正在切，别关
    var restart = $('#mode-restart');
    if (restart && restart.getAttribute('data-busy') === '1') return; // 正在新开一场，别关
    var inp = modeKeyInput(); if (inp) inp.value = '';
    if (veil) veil.hidden = true;
    hidePanel(panel);
  }
  function applyMode() {
    var go = $('#mode-go');
    if (!go || go.getAttribute('data-busy') === '1') return;
    stopAuto();
    var isLive = modeSel === 'live';
    var same = modeSel === curMode();
    var inp = modeKeyInput();
    var typed = !!(inp && inp.value.trim());
    if (same && !(isLive && typed)) return;
    if (isLive && !keyInfo.can && !typed) {
      setModeErr('先填入 MemoraX API Key，再连接真实库。');
      if (inp) inp.focus();
      syncModeDialog();
      return;
    }
    if (go.disabled) return;
    clearModeErr();
    go.setAttribute('data-busy', '1');
    go.disabled = true;
    go.textContent = isLive ? (typed ? '正在验证 Key 并连接真实库…' : '正在连接真实库…') : '正在切回离线…';
    var payload = { mode: modeSel };
    if (isLive && typed) {
      payload.key = inp.value.trim();
      var rem = $('#mode-remember');
      payload.remember = !!(rem && rem.checked);
    }
    api('/api/mode', payload).then(function () {
      if (inp) inp.value = '';
      try { sessionStorage.setItem('memorax.mode.switching', modeSel); } catch (e) { /* 隐私模式忽略 */ }
      location.reload();
    }).catch(function (e) {
      go.removeAttribute('data-busy');
      syncModeDialog();
      setModeErr(e.message || '切换失败，请稍后再试');
      if (inp && isLive) inp.focus();
    });
  }
  // 真实模式「新开一场」：给当前 Key 开一个新命名空间（第 N+1 场）+ 重灌 22 条预置历史，从第 0 步重来
  function restartLiveRun() {
    var restart = $('#mode-restart');
    if (!restart || restart.hidden) return;
    if (restart.getAttribute('data-busy') === '1') return;
    clearModeErr();
    restart.setAttribute('data-busy', '1');
    restart.disabled = true;
    restart.textContent = '正在新开一场并灌预置历史…';
    var go = $('#mode-go'); if (go) go.disabled = true;
    api('/api/demo/reset', {}).then(function () {
      var inp = modeKeyInput(); if (inp) inp.value = '';
      try { sessionStorage.setItem('memorax.mode.switching', 'live-restart'); } catch (e) { /* 隐私模式忽略 */ }
      location.reload();
    }).catch(function (e) {
      restart.removeAttribute('data-busy');
      restart.disabled = false;
      syncModeDialog();
      setModeErr(e.message || '新开一场失败，请稍后再试');
    });
  }

  /* ---------------- 五个视图 ---------------- */
  function openDrawer(view) {
    drawerView = view || 'network';
    closeMenu();
    if (document.body.classList.contains('console-open')) { document.body.classList.remove('console-open'); syncConsoleToggle(); }
    var d = $('#drawer');
    clearTimeout(d._tHide);
    d.hidden = false;
    d.classList.remove('out');
    document.body.classList.add('sheet-open');
    renderDrawer();
  }
  function closeDrawer() {
    var d = $('#drawer');
    if (!d || d.hidden) return;
    clearTimeout(d._tHide);
    d.classList.add('out');
    document.body.classList.remove('sheet-open');
    dust._acc = 1;   // 抽屉收起后立即补画星尘，不空帧
    d._tHide = setTimeout(function () { d.hidden = true; d.classList.remove('out'); }, 150);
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
      if (v.before && v.before.length) verify += '<p class="hint" style="margin:6px 0 4px">裁决前 · ' + v.before.length + ' 条说法同时在</p>' + list(v.before);
      else if (v.resolved && !v.before) verify += '<p class="hint" style="margin:6px 0 4px">账本里已有裁决记录（这次裁决发生在之前的会话，裁决前检索快照不可复现）</p>';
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
