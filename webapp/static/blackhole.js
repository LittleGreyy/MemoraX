/* MemoraX · 记忆黑洞 —— WebGL 光线追踪黑洞渲染器（零依赖）
 *
 * 思路：每个像素从摄像机发一条光线，按史瓦西度规的近似测地线方程
 *   a = -1.5 · h² · r⃗ / r⁵   （rs = 1）
 * 积分 84 步；光线穿过 y=0 平面时采样吸积盘（开普勒差速 + 多普勒集束），
 * 落入 r < 1 视界即被吞掉，逃逸的光线采样程序化星空。
 * 对外只暴露 create(canvas) → { setMood, setMotion, setPointer, start, layout }。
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
    '#define STEPS 84',
    'const float DISK_IN  = 1.75;',
    'const float DISK_OUT = 4.6;',
    'const float CAM_H    = 1.55;',
    'const float CAM_D    = 9.0;',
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
    '  for (int i = 0; i < 4; i++) { v += a * noise(p); p = p * 2.02 + vec2(13.7, 7.1); a *= 0.5; }',
    '  return v;',
    '}',
    '',
    'vec3 starfield(vec3 d){',
    '  vec3 c = vec3(0.0);',
    '  for (int k = 0; k < 3; k++) {',
    '    float sc = 68.0 + float(k) * 92.0;',
    '    vec3 q = d * sc;',
    '    vec3 id = floor(q);',
    '    vec3 f = fract(q) - 0.5;',
    '    float h = hash31(id + float(k) * 19.7);',
    '    if (h > 0.982) {',
    '      float s = smoothstep(0.40, 0.0, length(f));',
    '      float tw = 0.62 + 0.38 * sin(uTime * (1.1 + h * 4.0) * uMotion + h * 40.0);',
    '      vec3 tint = mix(vec3(0.72, 0.82, 1.0), vec3(1.0, 0.88, 0.74), hash31(id + 5.3));',
    '      c += s * tw * (0.30 + 0.70 * hash31(id + 2.1)) * tint * (0.85 - 0.18 * float(k));',
    '    }',
    '  }',
    '  return c;',
    '}',
    '',
    'vec3 diskEmission(vec3 hit, vec3 rd){',
    '  float r = length(hit.xz);',
    '  float t = clamp((r - DISK_IN) / (DISK_OUT - DISK_IN), 0.0, 1.0);',
    '  float ang = atan(hit.z, hit.x);',
    '  float spin = uTime * uMotion;',
    '  float omega = 1.35 / pow(max(r, 1.2), 1.35);',
    '  float a = ang - spin * omega;',
    '  vec2 q = vec2(cos(a), sin(a)) * r;',
    '',
    '  float n1 = fbm(q * 1.9 + vec2(0.0, spin * 0.12));',
    '  float n2 = fbm(vec2(r * 3.4, a * 2.6 + r * 1.2));',
    '  float lanes = 0.5 + 0.5 * sin(r * 11.0 + n1 * 5.0 - spin * 0.8);',
    '  float dens = 0.28 + 0.95 * n1 + 0.42 * n2 * lanes;',
    '',
    '  float radial = smoothstep(DISK_IN, DISK_IN + 0.35, r) * (1.0 - smoothstep(DISK_OUT - 1.3, DISK_OUT, r));',
    '  float inner = exp(-(r - DISK_IN) * 1.6);',
    '',
    '  vec3 hot  = vec3(0.80, 0.90, 1.00);',
    '  vec3 mid  = vec3(1.00, 0.74, 0.44);',
    '  vec3 cold = vec3(0.78, 0.26, 0.10);',
    '  vec3 col = mix(hot, mid, smoothstep(0.0, 0.38, t));',
    '  col = mix(col, cold, smoothstep(0.38, 1.0, t));',
    '  col = mix(col, vec3(1.0, 0.86, 0.62), inner * 0.55);',
    '',
    '  vec3 vel = normalize(vec3(hit.z, 0.0, -hit.x));',
    '  float beta = 0.52 * inversesqrt(max(r * 0.6, 1.0));',
    '  float dop = 1.0 / max(1.0 - beta * dot(vel, -normalize(rd)), 0.25);',
    '  col = mix(col, col * vec3(0.70, 0.86, 1.30), clamp((dop - 1.0) * 1.6, 0.0, 1.0));',
    '  col = mix(col, col * vec3(1.15, 0.72, 0.45), clamp((1.0 - dop) * 1.4, 0.0, 1.0));',
    '',
    '  float inten = dens * radial * (0.55 + 2.3 * inner) * pow(dop, 2.4);',
    '  return col * inten;',
    '}',
    '',
    'void main(){',
    '  vec2 frag = gl_FragCoord.xy;',
    '  vec2 uv = (frag - 0.5 * uRes - uShift) / uRes.y / uZoom;',
    // 鼠标引力透镜：指针周围的光线被拉向指针（小黑洞式偏折）
    '  vec2 muv = (uMouse - 0.5 * uRes - uShift) / uRes.y / uZoom;',
    '  vec2 mdv = uv - muv;',
    '  uv -= mdv * (uMouseK * 0.0028 / (dot(mdv, mdv) + 0.009));',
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
    '    if (r > 26.0) break;',
    '    float dt = clamp(0.085 * r, 0.028, 0.42);',
    '    vec3 a = -1.5 * h2 * p / (r2 * r2 * r + 1e-4);',
    '    vec3 vn = v + a * dt;',
    '    vec3 pn = p + vn * dt;',
    '    if (p.y * pn.y < 0.0) {',
    '      float f = p.y / (p.y - pn.y);',
    '      vec3 hit = mix(p, pn, f);',
    '      float rr = length(hit.xz);',
    '      if (rr > DISK_IN && rr < DISK_OUT) {',
    '        vec3 e = diskEmission(hit, vn);',
    '        acc += trans * e * 0.62;',
    '        trans *= 1.0 - 0.42 * smoothstep(DISK_IN, DISK_IN + 0.4, rr) * (1.0 - smoothstep(DISK_OUT - 0.8, DISK_OUT, rr));',
    '      }',
    '    }',
    '    p = pn; v = vn;',
    '  }',
    '',
    '  vec3 col = acc;',
    '  if (!captured) {',
    '    col += trans * (starfield(normalize(v)) + uTint * 0.010);',
    '  }',
    '  float ring = exp(-pow((rmin - 1.48) * 2.6, 2.0));',
    '  col += ring * vec3(0.62, 0.78, 1.0) * (0.10 + 0.55 * uFlash);',
    '',
    '  col = mix(col, col * vec3(1.25, 0.78, 0.42) + vec3(0.06, 0.02, 0.0), uConflict * 0.75);',
    '  col += uFlash * vec3(1.0, 0.86, 0.62) * 0.25 * ring;',
    '  col *= uTint;',
    '',
    '  vec2 vv = frag / uRes - 0.5;',
    '  col *= 1.0 - dot(vv, vv) * 0.55;',
    '  col = col / (1.0 + col * 0.55);',
    '  col = pow(max(col, 0.0), vec3(0.92));',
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
      zoom = isNarrow ? Math.max(0.42, Math.min(0.62, cssW / 1180)) : Math.max(0.5, Math.min(0.62, cssW / 2500));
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
      pointer.x += (pointer.tx - pointer.x) * 0.06;
      pointer.y += (pointer.ty - pointer.y) * 0.06;
      // 视差：鼠标轻微推拉黑洞
      tShiftX = (cx - cssW / 2) - pointer.x * 14;
      tShiftY = (cssH / 2 - cy) + pointer.y * 9;
      shiftX += (tShiftX - shiftX) * 0.14;
      shiftY += (tShiftY - shiftY) * 0.14;

      mood.conflict += (mood.tConflict - mood.conflict) * 0.045;
      for (var i = 0; i < 3; i++) mood.tint[i] += (mood.tTint[i] - mood.tint[i]) * 0.035;

      // 鼠标引力透镜：位置平滑跟随 + 强度渐入渐出
      mouse.cx += (mouse.tx - mouse.cx) * 0.35;
      mouse.cy += (mouse.ty - mouse.cy) * 0.35;
      mouse.k += (mouse.tk - mouse.k) * 0.10;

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
