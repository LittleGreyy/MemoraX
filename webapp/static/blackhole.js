/* MemoraX · 记忆黑洞 —— WebGL 光线追踪黑洞渲染器（零依赖）
 *
 * 思路：每个像素从摄像机发一条光线，按史瓦西度规的近似测地线方程
 *   a = -1.5 · h² · r⃗ / r⁵   （rs = 1）
 * 积分 96 步；光线穿过 y=0 平面时采样吸积盘（开普勒差速、螺旋臂、多普勒集束、
 * 自遮挡透射）；落入 r < 1 视界即被吞掉，逃逸的光线采样程序化星空。
 * 叠加：光子环（由最近距离 rmin 计算，像素级锐利）+ 体积光晕 + 极区喷流微光。
 * 对外：create(canvas) → { setMood, setMotion, setPointer, setMouse, start, layout }。
 */
(function () {
  'use strict';

  var CAM_D = 9.0;        // 摄像机到奇点距离（rs = 1）
  var SHADOW_B = 2.598;   // 光子球临界碰撞参数 3√3/2
  var FOCAL = 1.207;      // 1 / (2·tan(22.5°))，与着色器里的 uv 归一一致

  var VERT = [
    'attribute vec2 aPos;',
    'void main(){ gl_Position = vec4(aPos, 0.0, 1.0); }'
  ].join('\n');

  var FRAG = [
    '#ifdef GL_FRAGMENT_PRECISION_HIGH',
    'precision highp float;',
    '#else',
    'precision mediump float;',
    '#endif',
    '',
    'uniform vec2  uRes;',
    'uniform float uTime;',
    'uniform float uZoom;',
    'uniform vec2  uShift;',
    'uniform float uConflict;',
    'uniform float uFlash;',
    'uniform vec3  uTint;',
    'uniform float uMotion;',
    'uniform vec2  uMouse;',
    'uniform float uMouseK;',
    '',
    '#define STEPS 96',
    'const float DISK_IN  = 1.60;',
    'const float DISK_OUT = 5.4;',
    'const float CAM_H    = 1.45;',
    'const float CAM_D    = 9.0;',
    'const float DISK_SPIN = 0.55;   // 盘面自转速度系数（比之前慢，看得清）',
    '',
    'float hash21(vec2 p){ vec3 p3 = fract(vec3(p.xyx) * 0.1031); p3 += dot(p3, p3.yzx + 33.33); return fract((p3.x + p3.y) * p3.z); }',
    'float hash31(vec3 p){ p = fract(p * 0.1031); p += dot(p, p.yzx + 33.33); return fract((p.x + p.y) * p.z); }',
    'float noise(vec2 p){',
    '  vec2 i = floor(p), f = fract(p);',
    '  f = f * f * (3.0 - 2.0 * f);',
    '  float a = hash21(i), b = hash21(i + vec2(1.0, 0.0)), c = hash21(i + vec2(0.0, 1.0)), d = hash21(i + vec2(1.0, 1.0));',
    '  return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);',
    '}',
    'float fbm(vec2 p){',
    '  float v = 0.0, a = 0.5;',
    '  for (int i = 0; i < 5; i++) { v += a * noise(p); p = p * 2.03 + vec2(13.7, 7.1); a *= 0.5; }',
    '  return v;',
    '}',
    '',
    // 星空：三层 + 一条淡银河带
    'vec3 starfield(vec3 d){',
    '  vec3 c = vec3(0.0);',
    '  for (int k = 0; k < 4; k++) {',
    '    float sc = 60.0 + float(k) * 78.0;',
    '    vec3 q = d * sc;',
    '    vec3 id = floor(q);',
    '    vec3 f = fract(q) - 0.5;',
    '    float h = hash31(id + float(k) * 19.7);',
    '    if (h > 0.981) {',
    '      float s = smoothstep(0.42, 0.0, length(f));',
    '      float tw = 0.60 + 0.40 * sin(uTime * (0.8 + h * 3.0) * uMotion + h * 40.0);',
    '      vec3 tint = mix(vec3(0.70, 0.80, 1.0), vec3(1.0, 0.86, 0.70), hash31(id + 5.3));',
    '      c += s * tw * (0.28 + 0.72 * hash31(id + 2.1)) * tint * (0.9 - 0.17 * float(k));',
    '    }',
    '  }',
    // 银河：沿一条倾斜大圆方向的柔光 + 细尘
    '  float band = exp(-pow(dot(d, normalize(vec3(0.35, 0.82, -0.45))) * 2.6, 2.0));',
    '  vec2 gq = d.xz * 2.2 + d.y * 1.3;',
    '  float gn = fbm(gq * 3.0);',
    '  c += band * (0.10 + 0.16 * gn) * vec3(0.35, 0.45, 0.78) * 0.55;',
    '  return c;',
    '}',
    '',
    // 吸积盘发光：开普勒差速 + 双螺旋臂 + 细丝；返回颜色与密度（alpha 用于自遮挡）
    'vec4 diskEmission(vec3 hit, vec3 rd){',
    '  float r = length(hit.xz);',
    '  float t = clamp((r - DISK_IN) / (DISK_OUT - DISK_IN), 0.0, 1.0);',
    '  float ang = atan(hit.z, hit.x);',
    '  float spin = uTime * uMotion * DISK_SPIN;',
    // 开普勒差速：内圈转得快、外圈慢（真实盘面运动规律）
    '  float omega = 1.55 / pow(max(r, 1.15), 1.5);',
    '  float a = ang - spin * omega;',
    '  vec2 q = vec2(cos(a), sin(a)) * r;',
    '',
    '  float n1 = fbm(q * 1.5 + vec2(0.0, spin * 0.06));',
    '  float n2 = fbm(vec2(r * 3.0, a * 2.2 + r * 0.8));',
    // 双螺旋臂：两条相位相差 π 的亮带，随半径缠绕
    '  float arm = pow(0.5 + 0.5 * cos(2.0 * (a - 1.35 * log(r + 0.6))), 3.0);',
    '  float lanes = 0.5 + 0.5 * sin(r * 10.0 + n1 * 5.0 - spin * 0.5);',
    '  float dens = 0.30 + 0.90 * n1 + 0.40 * n2 * lanes + 0.50 * arm * (0.4 + 0.6 * n1);',
    '',
    '  float radial = smoothstep(DISK_IN, DISK_IN + 0.30, r) * (1.0 - smoothstep(DISK_OUT - 1.8, DISK_OUT, r));',
    '  float inner = exp(-(r - DISK_IN) * 1.5);',
    // 盘面外侧的稀薄外缘（噪声驱动的碎屑）
    '  float dust = smoothstep(DISK_OUT - 2.2, DISK_OUT - 0.6, r) * smoothstep(DISK_OUT, DISK_OUT - 0.4, r) * n2 * 0.6;',
    '  dens += dust;',
    '',
    // 颜色：内圈炽白蓝 → 中段金橙 → 外缘暗红
    '  vec3 hot  = vec3(0.78, 0.88, 1.00);',
    '  vec3 mid  = vec3(1.00, 0.72, 0.40);',
    '  vec3 cold = vec3(0.72, 0.22, 0.08);',
    '  vec3 col = mix(hot, mid, smoothstep(0.0, 0.34, t));',
    '  col = mix(col, cold, smoothstep(0.34, 1.0, t));',
    '  col = mix(col, vec3(1.0, 0.88, 0.66), inner * 0.65);',
    // 螺旋臂偏正蓝的冷光
    '  col = mix(col, vec3(0.62, 0.80, 1.0), arm * 0.35);',
    '',
    // 多普勒集束：左侧（朝向观测者）蓝移增亮，右侧红移偏暗
    '  vec3 vel = normalize(vec3(hit.z, 0.0, -hit.x));',
    '  float beta = 0.50 * inversesqrt(max(r * 0.62, 1.0));',
    '  float dop = 1.0 / max(1.0 - beta * dot(vel, -normalize(rd)), 0.25);',
    '  col = mix(col, col * vec3(0.66, 0.84, 1.34), clamp((dop - 1.0) * 1.7, 0.0, 1.0));',
    '  col = mix(col, col * vec3(1.16, 0.70, 0.42), clamp((1.0 - dop) * 1.5, 0.0, 1.0));',
    '',
    '  float inten = dens * radial * (0.50 + 2.4 * inner) * pow(dop, 2.5);',
    '  float alpha = clamp(radial * (0.25 + 0.75 * dens) * 0.55, 0.0, 0.9);',
    '  return vec4(col * inten, alpha);',
    '}',
    '',
    'void main(){',
    '  vec2 frag = gl_FragCoord.xy;',
    '  vec2 uv = (frag - 0.5 * uRes - uShift) / uRes.y / uZoom;',
    // 鼠标引力透镜：指针周围的光线被拉向指针（小黑洞式偏折）
    '  vec2 muv = (uMouse - 0.5 * uRes - uShift) / uRes.y / uZoom;',
    '  vec2 mdv = uv - muv;',
    '  uv -= mdv * (uMouseK * 0.0022 / (dot(mdv, mdv) + 0.010));',
    '  vec3 ro = vec3(0.0, CAM_H, CAM_D);',
    '  vec3 fw = normalize(-ro);',
    '  vec3 rt = normalize(cross(fw, vec3(0.0, 1.0, 0.0)));',
    '  vec3 up = cross(rt, fw);',
    '  vec3 rd = normalize(fw + rt * uv.x + up * uv.y);',
    '',
    '  vec3 p = ro, v = rd;',
    '  vec3 hv = cross(p, v);',
    '  float h2 = dot(hv, hv);',
    '  float rmin = 1e5;',
    '  vec3 acc = vec3(0.0);',
    '  float trans = 1.0;',
    '  bool captured = false;',
    '',
    '  for (int i = 0; i < STEPS; i++) {',
    '    float r2 = dot(p, p);',
    '    float r = sqrt(r2);',
    '    rmin = min(rmin, r);',
    '    if (r < 1.0) { captured = true; break; }',
    '    if (r > 28.0) break;',
    '    float dt = clamp(0.080 * r, 0.026, 0.40);',
    '    vec3 a = -1.5 * h2 * p / (r2 * r2 * r + 1e-4);',
    '    vec3 vn = v + a * dt;',
    '    vec3 pn = p + vn * dt;',
    '    if (p.y * pn.y < 0.0) {',
    '      float f = p.y / (p.y - pn.y);',
    '      vec3 hit = mix(p, pn, f);',
    '      float rr = length(hit.xz);',
    '      if (rr > DISK_IN && rr < DISK_OUT) {',
    '        vec4 e = diskEmission(hit, vn);',
    '        acc += trans * e.rgb * 0.60;',
    '        trans *= 1.0 - e.a;',
    '      }',
    '    }',
    '    p = pn; v = vn;',
    '  }',
    '',
    '  vec3 col = acc;',
    '  if (!captured) {',
    '    col += trans * (starfield(normalize(v)) + uTint * 0.008);',
    '  }',
    // 光子环：rmin 越接近 1.5 越亮；极细的亮线 + 外侧柔光
    '  float ringCore = exp(-pow((rmin - 1.50) * 7.0, 2.0));',
    '  float ringHalo = exp(-pow((rmin - 1.52) * 2.2, 2.0));',
    '  col += ringCore * vec3(0.82, 0.90, 1.0) * (0.55 + 1.4 * uFlash) * (0.55 + 0.45 * uMotion);',
    '  col += ringHalo * vec3(0.62, 0.76, 1.0) * (0.10 + 0.25 * uFlash);',
    // 极区喷流微光：沿 y 轴方向（屏幕上下）的淡淡锥形光
    '  vec2 pc = frag - 0.5 * uRes - uShift;',
    '  float py = pc.y / uRes.y, px = abs(pc.x) / uRes.y;',
    '  float jets = exp(-abs(px) * 26.0) * smoothstep(0.06, 0.34, abs(py)) * smoothstep(0.75, 0.42, abs(py));',
    '  col += jets * vec3(0.45, 0.62, 1.0) * (0.06 + 0.10 * uConflict);',
    '',
    // 冲突：整体转琥珀；闪光：暖白脉冲
    '  col = mix(col, col * vec3(1.28, 0.76, 0.40) + vec3(0.07, 0.02, 0.0), uConflict * 0.78);',
    '  col += uFlash * vec3(1.0, 0.84, 0.60) * 0.22 * (ringCore + ringHalo);',
    '  col *= uTint;',
    '',
    '  vec2 vv = frag / uRes - 0.5;',
    '  col *= 1.0 - dot(vv, vv) * 0.50;',
    // 柔和肩部压缩：保住高光层次，不至于死白
    '  col = col / (1.0 + col * 0.42);',
    '  col = pow(max(col, 0.0), vec3(0.90));',
    '  gl_FragColor = vec4(col, 1.0);',
    '}'
  ].join('\n');

  function compile(gl, type, src) {
    var sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      var log = gl.getShaderInfoLog(sh);
      gl.deleteShader(sh);
      throw new Error('shader: ' + log);
    }
    return sh;
  }

  function create(canvas) {
    var gl = null;
    try {
      gl = canvas.getContext('webgl', {
        antialias: false, alpha: false, depth: false, stencil: false,
        premultipliedAlpha: false, powerPreference: 'high-performance'
      }) || canvas.getContext('experimental-webgl');
    } catch (e) { gl = null; }
    if (!gl) return null;

    var prog, loc, buf;
    try {
      prog = gl.createProgram();
      gl.attachShader(prog, compile(gl, gl.VERTEX_SHADER, VERT));
      gl.attachShader(prog, compile(gl, gl.FRAGMENT_SHADER, FRAG));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
        throw new Error('link: ' + gl.getProgramInfoLog(prog));
      }
    } catch (err) {
      if (window.console) console.warn('[blackhole] WebGL 初始化失败：', err.message);
      return null;
    }
    gl.useProgram(prog);
    loc = {
      aPos: gl.getAttribLocation(prog, 'aPos'),
      uRes: gl.getUniformLocation(prog, 'uRes'),
      uTime: gl.getUniformLocation(prog, 'uTime'),
      uZoom: gl.getUniformLocation(prog, 'uZoom'),
      uShift: gl.getUniformLocation(prog, 'uShift'),
      uConflict: gl.getUniformLocation(prog, 'uConflict'),
      uFlash: gl.getUniformLocation(prog, 'uFlash'),
      uTint: gl.getUniformLocation(prog, 'uTint'),
      uMotion: gl.getUniformLocation(prog, 'uMotion'),
      uMouse: gl.getUniformLocation(prog, 'uMouse'),
      uMouseK: gl.getUniformLocation(prog, 'uMouseK')
    };
    buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(loc.aPos);
    gl.vertexAttribPointer(loc.aPos, 2, gl.FLOAT, false, 0, 0);

    var cssW = 1, cssH = 1, dpr = 1;
    var quality = 0.72;          // 渲染分辨率系数（自适应）
    var maxWidth = 1400;
    var frameAcc = 0, frameN = 0, lastT = 0;
    var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var motion = !reduced;
    var mood = { conflict: 0, tConflict: 0, flash: 0, tint: [1, 1, 1], tTint: [1, 1, 1] };
    var pointer = { x: 0, y: 0, tx: 0, ty: 0 };
    // 鼠标引力透镜状态：鼠标 CSS 坐标（屏幕像素）、是否在窗口内、当前强度（0..1 平滑）
    var mouse = { cx: 0, cy: 0, tx: 0, ty: 0, on: false, k: 0, tk: 0 };
    var zoom = 1, cx = 0, cy = 0, shiftX = 0, shiftY = 0, tShiftX = 0, tShiftY = 0;
    var time = 0;
    var raf = 0;

    function measure() {
      cssW = canvas.clientWidth || window.innerWidth;
      cssH = canvas.clientHeight || window.innerHeight;
      dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    }

    function targetCenter() {
      // 与页面布局一致：宽屏黑洞偏右，打开右侧面板时回到偏左
      var w = cssW, h = cssH;
      var isNarrow = w < 900;
      var open = document.body.classList.contains('sheet-open');
      var nx = isNarrow ? 0.5 : (open ? 0.36 : 0.655);
      var ny = isNarrow ? 0.36 : 0.46;
      return { x: w * nx, y: h * ny };
    }

    function layoutNow() {
      // 黑洞占比：宽屏阴影半径约屏高 1/5，节点轨道全部在阴影之外
      var isNarrow = cssW < 900;
      zoom = isNarrow ? Math.max(0.30, Math.min(0.46, cssW / 1700)) : Math.max(0.5, Math.min(0.62, cssW / 2500));
      var shadowR = FOCAL * cssH * (SHADOW_B / CAM_D) * zoom * 0.985;
      var orbitRx = shadowR;         // 轨道基准 = 阴影半径（app.js 的 K_RING 是它的倍数）
      // 渲染坐标：uv=0 处即黑洞中心，frag = 0.5*buffer + shift；换算成 CSS 屏幕坐标
      var fx = 0.5 * canvas.width + shiftX * (canvas.width / cssW);
      var fy = 0.5 * canvas.height + shiftY * (canvas.width / cssW);
      var screenX = fx / canvas.width * cssW;
      var screenY = (1 - fy / canvas.height) * cssH;
      return { cx: screenX, cy: screenY, shadowR: shadowR, orbitRx: orbitRx, orbitRy: orbitRx * 0.30, zoom: zoom };
    }

    function resize() {
      measure();
      var bufW = Math.round(Math.min(maxWidth, cssW * dpr * quality));
      var bufH = Math.round(bufW * cssH / cssW);
      if (canvas.width !== bufW || canvas.height !== bufH) {
        canvas.width = bufW;
        canvas.height = bufH;
      }
      gl.viewport(0, 0, bufW, bufH);
      // 改 canvas 尺寸不会丢 program/attrib 绑定，但保险起见每帧都重新声明一次
      gl.useProgram(prog);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.enableVertexAttribArray(loc.aPos);
      gl.vertexAttribPointer(loc.aPos, 2, gl.FLOAT, false, 0, 0);
      var c = targetCenter();
      if (!cx && !cy) { cx = c.x; cy = c.y; }
    }

    function draw() {
      var t = targetCenter();
      cx += (t.x - cx) * 0.10;
      cy += (t.y - cy) * 0.10;
      // 视差减弱：鼠标移动只让黑洞极轻微漂移
      pointer.x += (pointer.tx - pointer.x) * 0.04;
      pointer.y += (pointer.ty - pointer.y) * 0.04;
      tShiftX = (cx - cssW / 2) - pointer.x * 7;
      tShiftY = (cssH / 2 - cy) + pointer.y * 5;
      shiftX += (tShiftX - shiftX) * 0.08;
      shiftY += (tShiftY - shiftY) * 0.08;

      mood.conflict += (mood.tConflict - mood.conflict) * 0.045;
      for (var i = 0; i < 3; i++) mood.tint[i] += (mood.tTint[i] - mood.tint[i]) * 0.035;

      // 鼠标引力透镜：位置平滑跟随 + 强度渐入渐出（灵敏度调低）
      mouse.cx += (mouse.tx - mouse.cx) * 0.16;
      mouse.cy += (mouse.ty - mouse.cy) * 0.16;
      mouse.k += (mouse.tk - mouse.k) * 0.06;

      gl.useProgram(prog);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.enableVertexAttribArray(loc.aPos);
      gl.vertexAttribPointer(loc.aPos, 2, gl.FLOAT, false, 0, 0);
      gl.uniform2f(loc.uRes, canvas.width, canvas.height);
      gl.uniform1f(loc.uTime, time);
      gl.uniform1f(loc.uZoom, zoom);
      gl.uniform2f(loc.uShift, shiftX * (canvas.width / cssW), shiftY * (canvas.width / cssW));
      gl.uniform1f(loc.uConflict, mood.conflict);
      gl.uniform1f(loc.uFlash, mood.flash);
      gl.uniform3f(loc.uTint, mood.tint[0], mood.tint[1], mood.tint[2]);
      gl.uniform1f(loc.uMotion, motion ? 1 : 0);
      // uMouse 用 buffer 像素坐标（frag 同坐标系）：x 同向、y 翻转
      var sx = canvas.width / cssW;
      gl.uniform2f(loc.uMouse, mouse.cx * sx, (cssH - mouse.cy) * sx);
      gl.uniform1f(loc.uMouseK, mouse.k);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }

    function tick(now) {
      raf = requestAnimationFrame(tick);
      if (!lastT) lastT = now;
      var dt = Math.min(0.05, (now - lastT) / 1000);
      lastT = now;
      if (motion) time += dt;
      mood.flash *= Math.exp(-dt * 2.4);
      if (mood.flash < 0.002) mood.flash = 0;

      draw();

      // 自适应画质：掉帧就降分辨率，流畅就慢慢升回去
      frameAcc += dt; frameN++;
      if (frameN >= 24) {
        var avg = frameAcc / frameN * 1000;
        frameAcc = 0; frameN = 0;
        if (avg > 30 && quality > 0.40) { quality = Math.max(0.40, quality - 0.10); resize(); }
        else if (avg < 15 && quality < 1.0) { quality = Math.min(1.0, quality + 0.04); resize(); }
      }
    }

    window.addEventListener('resize', function () { resize(); });
    resize();
    var c0 = targetCenter();
    cx = c0.x; cy = c0.y;

    return {
      ok: true,
      start: function () { resize(); if (!raf) raf = requestAnimationFrame(tick); },
      setMood: function (m) {
        if (!m) return;
        if (typeof m.conflict === 'number') mood.tConflict = Math.max(0, Math.min(1, m.conflict));
        if (typeof m.flash === 'number') mood.flash = Math.max(mood.flash, m.flash);
        if (m.tint) mood.tTint = m.tint;
      },
      setMotion: function (on) { motion = !!on; },
      setPointer: function (nx, ny) { pointer.tx = Math.max(-1, Math.min(1, nx)); pointer.ty = Math.max(-1, Math.min(1, ny)); },
      // 鼠标在屏幕上的 CSS 坐标（像素）；离开窗口时传 on=false 让透镜淡出
      setMouse: function (cssX, cssY, on) {
        if (typeof cssX === 'number' && typeof cssY === 'number') {
          mouse.tx = Math.max(0, Math.min(cssW, cssX));
          mouse.ty = Math.max(0, Math.min(cssH, cssY));
        }
        mouse.tk = on === false ? 0 : 1;
      },
      layout: layoutNow,
      _debug: function () { return { quality: quality, w: canvas.width, h: canvas.height, time: time, zoom: zoom, sx: shiftX, sy: shiftY, cx: cx, cy: cy, tint: mood.tint, conflict: mood.conflict, flash: mood.flash, motion: motion, lost: gl.isContextLost() }; }
    };
  }

  window.BlackHole = { create: create };
})();
