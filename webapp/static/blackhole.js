/* MemoraX · 记忆黑洞 —— WebGL 光线追踪黑洞渲染器（零依赖）
 *
 * 思路：每个像素从摄像机发一条光线，按史瓦西度规的近似测地线方程
 *   a = -1.5 · h² · r⃗ / r⁵   （rs = 1）
 * 积分 72 步；光线穿过 y=0 平面时采样吸积盘（开普勒差速、螺旋臂、多普勒集束、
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
    'uniform float uSteps;',
    '',
    '#define STEPS_MAX 64',
    'const float DISK_IN  = 1.58;',
    'const float DISK_OUT = 5.80;',
    'const float CAM_H    = 1.42;',
    'const float CAM_D    = 9.0;',
    'const float DISK_SPIN = 0.56;   // 盘面自转速度系数：克制、缓慢、连续',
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
    '  float v = 0.0, a = 0.535;',
    // 3 层即可（第 4 层权重仅 6.7%，肉眼不可辨），省 25% 噪声开销换更高分辨率与帧率
    '  for (int i = 0; i < 3; i++) { v += a * noise(p); p = p * 2.03 + vec2(13.7, 7.1); a *= 0.5; }',
    '  return v;',
    '}',
    'float ridged(vec2 p){',
    '  float v = 0.0, a = 0.5;',
    '  for (int i = 0; i < 3; i++) { float n = 1.0 - abs(2.0 * noise(p) - 1.0); v += a * n * n; p = p * 2.07 + vec2(7.3, 3.1); a *= 0.5; }',
    '  return v;',
    '}',
    '',
    // 星色调色板：冰蓝 → 蓝白 → 暖白 → 香槟金 → 琥珀 → 淡玫（避免整片同色白点）
    'vec3 starTint(float h){',
    '  vec3 c = mix(vec3(0.66, 0.80, 1.00), vec3(0.86, 0.92, 1.00), smoothstep(0.00, 0.30, h));',
    '  c = mix(c, vec3(1.00, 0.97, 0.92), smoothstep(0.30, 0.52, h));',
    '  c = mix(c, vec3(1.00, 0.84, 0.60), smoothstep(0.52, 0.72, h));',
    '  c = mix(c, vec3(1.00, 0.70, 0.44), smoothstep(0.72, 0.88, h));',
    '  c = mix(c, vec3(1.00, 0.74, 0.80), smoothstep(0.88, 1.00, h));',
    '  return c;',
    '}',
    '',
    // 远处旋涡星系：左上天空的一枚倾斜小星系（暖核 + 蓝旋臂），被引力透镜轻微拉伸，给空阔处一个定睛细节
    'vec3 galaxy(vec3 d){',
    '  vec3 axis = normalize(vec3(-0.271, 0.130, -0.954));',
    '  float fd = dot(d, axis);',
    '  if (fd < 0.965) return vec3(0.0);',
    '  vec3 gu = normalize(cross(axis, vec3(0.0, 1.0, 0.0)));',
    '  vec3 gv = cross(axis, gu);',
    '  float x = dot(d, gu) / fd;',
    '  float y = dot(d, gv) / fd;',
    // 旋转 37° 后压扁：主轴 2.6、副轴 6.8，得到倾斜的纺锤椭圆盘
    '  vec2 g = vec2((x * 0.80 - y * 0.60) * 3.4, (x * 0.60 + y * 0.80) * 6.0);',
    '  float r = length(g);',
    '  if (r > 0.46) return vec3(0.0);',
    '  float ang = atan(g.y, g.x);',
    '  float prof = exp(-r * r * 15.0);',
    '  float arm = 0.55 + 0.45 * cos(2.0 * ang - 6.0 * log(r + 0.10));',
    '  vec3 c = vec3(1.0, 0.90, 0.68) * exp(-r * r * 85.0) * 0.80;',
    '  c += vec3(0.50, 0.68, 1.0) * prof * arm * 0.30;',
    '  c += vec3(0.70, 0.48, 0.84) * exp(-r * r * 42.0) * 0.14;',
    '  return c;',
    '}',
    '',
    // 星空：主体五层星点（亮度按幂分布，亮星少、暗星多）+ 远景微尘层 + 少量带十字微光的主星
    'vec3 starfield(vec3 d){',
    '  vec3 c = vec3(0.0);',
    // 银河星云带：星点与微尘在带内更密、带外星稀如墨 —— 疏密有致，不再是均匀撒点
    '  float bn = exp(-pow(dot(d, normalize(vec3(0.70, 0.55, 0.15))) * 2.1, 2.0));',
    '  for (int k = 0; k < 5; k++) {',
    '    float sc = 44.0 + float(k) * 58.0;',
    '    vec3 q = d * sc;',
    '    vec3 id = floor(q);',
    '    vec3 f = fract(q) - 0.5;',
    '    float h = hash31(id + float(k) * 19.7);',
    '    if (h > 0.912 + 0.004 * float(k)) {',
    '      float dist = length(f);',
    '      // 星点仍保持小半径：旧值 0.46 被引力透镜一拉就成斜向拉丝，这里核心半径 ≤ 0.20',
    '      float rad = 0.150 + 0.050 * hash31(id + 4.4);',
    '      float s = smoothstep(rad + 0.04, 0.0, dist);',
    '      s *= s;',
    '      // 亮星加一层极淡柔光，远看有星晕',
    '      float halo = smoothstep(0.40, 0.0, dist);',
    '      halo *= halo * 0.12;',
    '      float bright = 0.26 + 0.78 * pow(hash31(id + 2.1), 1.6);',
    '      float tw = 0.58 + 0.42 * sin(uTime * (0.5 + h * 2.6) * uMotion + h * 47.0);',
    '      vec3 tint = starTint(hash31(id + 7.3));',
    '      c += (s + halo * bright) * bright * tw * tint * (0.96 - 0.12 * float(k)) * (0.78 + 0.46 * bn);',
    '    }',
    '  }',
    // 远景微尘：更密更暗的细碎星点，只做底色颗粒感
    '  for (int k = 0; k < 2; k++) {',
    '    float sc = 250.0 + float(k) * 140.0;',
    '    vec3 q = d * sc;',
    '    vec3 id = floor(q);',
    '    vec3 f = fract(q) - 0.5;',
    '    float h = hash31(id + 71.3 + float(k) * 13.1);',
    '    if (h > 0.805 - 0.12 * bn) {',
    '      float s = smoothstep(0.20, 0.0, length(f));',
    '      s *= s;',
    '      float tw = 0.5 + 0.5 * sin(uTime * 0.7 * uMotion + h * 53.0);',
    '      vec3 dtint = mix(vec3(0.72, 0.82, 1.0), starTint(hash31(id + 1.9)), 0.60);',
    '      c += s * (0.09 + 0.18 * hash31(id + 5.9)) * tw * dtint * (0.30 + 1.05 * bn);',
    '    }',
    '  }',
    // 少量主星：更大更亮，带极细的十字衍射微光（长曝光星点的经典形态，克制不抢黑洞）
    '  {',
    '    vec3 q = d * 27.0;',
    '    vec3 id = floor(q);',
    '    vec3 f = fract(q) - 0.5;',
    '    float h = hash31(id + 91.3);',
    '    if (h > 0.9925) {',
    '      float dist = length(f);',
    '      float s = smoothstep(0.13, 0.0, dist);',
    '      s *= s;',
    '      float flare = exp(-abs(f.x) * 46.0) * exp(-abs(f.y) * 12.0) + exp(-abs(f.y) * 46.0) * exp(-abs(f.x) * 12.0);',
    '      float tw = 0.70 + 0.30 * sin(uTime * (0.4 + h * 1.6) * uMotion + h * 59.0);',
    '      vec3 tint = starTint(hash31(id + 3.7));',
    '      c += (s * 1.25 + flare * 0.24) * tw * tint * (0.66 + 0.60 * bn);',
    '    }',
    '  }',
    '  return c;',
    '}',
    '',
    // 深空星云：深靛底 + 斜贯银河带（青蓝电离云 / 玫紫尘埃云 / 金核）+ 尘埃暗带 + 细颗粒星云团
    'vec3 nebula(vec3 d){',
    '  float up = d.y * 0.5 + 0.5;',
    '  vec3 c = mix(vec3(0.005, 0.009, 0.022), vec3(0.011, 0.015, 0.038), up);',
    '  c += vec3(0.016, 0.007, 0.020) * pow(1.0 - up, 2.0) * 0.40;',
    // 主银河带：窄带 + 宽晕；带轴让亮带斜跨画面上方（从左上到右上），被引力透镜弯成爱因斯坦弧
    '  float b1 = dot(d, normalize(vec3(0.70, 0.55, 0.15)));',
    '  float band = exp(-b1 * b1 * 11.0);',
    '  float haloB = exp(-b1 * b1 * 2.4);',
    '  float n1 = fbm(d.xz * 2.2 + d.y * 1.3 + 3.1);',
    '  float n2 = fbm(d.xy * 3.2 - d.z * 1.0 + 11.7);',
    '  float n3 = fbm(d.yz * 1.8 + d.x * 0.9 + 27.3);',
    '  float rg = ridged(vec2(d.xz.x * 3.6 + 5.0, d.y * 2.0) + d.xz.y * 1.1);',
    '  float lane = ridged(vec2(d.y * 2.6 + 1.7, d.z * 2.0) + d.x * 1.3);',
    '  float det = fbm(d.xy * 9.5 + d.z * 5.5 + 1.3);',
    '  float det2 = fbm(d.xy * 24.0 + d.z * 16.0 + 5.3);',
    // 暗尘埃带把星云撕成几块，透镜后能看到明暗相间的弧
    '  float carve = 1.0 - 0.86 * smoothstep(0.30, 0.70, lane);',
    '  float mott = 0.30 + 1.05 * det * (0.65 + 0.55 * det2);',
    // 青蓝电离云 + 玫紫尘埃云 + 金核：用不同噪声阈值分区，颜色成片而不是一锅紫
    '  float mTeal = smoothstep(0.36, 0.66, n2);',
    '  float mRose = smoothstep(0.44, 0.76, n3);',
    '  float mGold = smoothstep(0.46, 0.80, n1) * smoothstep(0.34, 0.70, n3);',
    '  c += vec3(0.03, 0.28, 0.46) * mTeal * band * 1.00 * mott * carve;',
    '  c += vec3(0.72, 0.14, 0.40) * mRose * band * 0.52 * mott * carve;',
    '  c += vec3(0.86, 0.46, 0.14) * mGold * haloB * 0.40 * mott * carve;',
    '  c += vec3(0.10, 0.16, 0.58) * pow(n1, 2.2) * haloB * 0.42 * mott;',
    // 大尺度星云丝 + 暗带外沿的淡紫
    '  c += vec3(0.16, 0.22, 0.56) * pow(rg, 2.6) * band * 0.34 * mott;',
    '  c += vec3(0.20, 0.08, 0.32) * (1.0 - carve) * band * 0.45;',
    // 主带亮核：窄而柔的暖白银河核心
    '  float core = exp(-b1 * b1 * 30.0) * smoothstep(0.34, 0.76, det2);',
    '  c += vec3(0.92, 0.78, 0.54) * core * 0.34 * carve;',
    '  return c;',
    '}',
    '',
    'vec4 diskEmission(vec3 hit, vec3 rd){',
    '  float r = length(hit.xz);',
    '  float t = clamp((r - DISK_IN) / (DISK_OUT - DISK_IN), 0.0, 1.0);',
    '  float ang = atan(hit.z, hit.x);',
    // 外缘稀薄尘埃：只保留一道柔光与多普勒色偏，跳过 3 组 fbm，避免为了填满空隙拖慢帧率
    '  if (r > DISK_OUT) {',
    '    float rad = 1.0 - smoothstep(DISK_OUT - 2.4, DISK_OUT + 2.6, r);',
    '    float n = 0.72 + 0.55 * noise(vec2(r * 1.35, ang * 2.0 - uTime * uMotion * 0.06));',
    '    vec3 vel = normalize(vec3(hit.z, 0.0, -hit.x));',
    '    float beta = 0.52 * inversesqrt(max(r * 0.6, 1.0));',
    '    float dop = 1.0 / max(1.0 - beta * dot(vel, -normalize(rd)), 0.25);',
    '    vec3 c = vec3(0.72, 0.34, 0.14);',
    '    c = mix(c, c * vec3(0.72, 0.88, 1.36), clamp((dop - 1.0) * 1.8, 0.0, 1.0));',
    '    c = mix(c, c * vec3(1.18, 0.68, 0.38), clamp((1.0 - dop) * 1.6, 0.0, 1.0));',
    '    return vec4(c * (n * rad * 0.52 * pow(dop, 2.4)), clamp(rad * n * 0.55, 0.0, 0.9));',
    '  }',
    '  float spin = uTime * uMotion * DISK_SPIN;',
    '  float omega = 1.55 / pow(max(r, 1.12), 1.5);',
    '  float a = ang - spin * omega;',
    '  vec2 q = vec2(cos(a), sin(a)) * r;',
    '',
    '  float n1 = fbm(q * 1.35 + vec2(0.0, spin * 0.05));',
    '  float n2 = fbm(vec2(r * 2.6, a * 2.0 + r * 0.7));',
    '  float nm = fbm(q * 3.0 + vec2(4.2, 1.7) + spin * 0.03);',
    '  float rid = 1.0 - abs(2.0 * nm - 1.0);',
    '  float fil = pow(clamp(rid, 0.0, 1.0), 7.0);',
    '  float arm = pow(0.5 + 0.5 * cos(2.0 * (a - 1.42 * log(r + 0.55))), 3.0);',
    // 细纹层以快于主盘螺旋臂的角速度推进，复用同一条 sin（零额外三角函数开销）
    '  float lanes = 0.5 + 0.5 * sin(r * 9.0 + n1 * 5.5 - spin * 1.10);',
    '  float ionBand = exp(-pow((r - (DISK_IN + 0.42)) * 1.20, 2.0)) * (0.30 + 0.70 * lanes);',
    '  float dens = 0.26 + 0.92 * n1 + 0.34 * n2 * lanes + 0.62 * arm * (0.35 + 0.65 * n1);',
    '  dens += fil * (0.38 + 0.58 * smoothstep(0.10, 0.80, t));',
    '',
    '  float radial = smoothstep(DISK_IN, DISK_IN + 0.72, r) * (1.0 - smoothstep(DISK_OUT - 2.4, DISK_OUT + 2.6, r));',
    '  float inner = exp(-(r - DISK_IN) * 0.95);',
    '  float dust = smoothstep(DISK_OUT - 2.9, DISK_OUT - 1.0, r) * smoothstep(DISK_OUT, DISK_OUT - 0.6, r) * n2 * 0.80;',
    '  dens += dust;',
    '',
    // 香槟金主调：暖白内缘 → 香槟金 → 深琥珀，内缘叠一道缓慢流动的冰蓝电离光
    '  vec3 hot  = vec3(1.00, 0.96, 0.88);',
    '  vec3 mid  = vec3(0.96, 0.68, 0.34);',
    '  vec3 cold = vec3(0.72, 0.32, 0.12);',
    '  vec3 col = mix(hot, mid, smoothstep(0.0, 0.30, t));',
    '  col = mix(col, cold, smoothstep(0.30, 1.0, t));',
    '  col = mix(col, vec3(1.0, 0.95, 0.84), inner * 0.68);',
    '  col = mix(col, vec3(0.64, 0.82, 1.0), ionBand * 0.22);',
    '  col = mix(col, vec3(0.72, 0.84, 1.0), max(arm * (1.0 - t), 0.0) * 0.20);',
    '',
    '  vec3 vel = normalize(vec3(hit.z, 0.0, -hit.x));',
    '  float beta = 0.52 * inversesqrt(max(r * 0.6, 1.0));',
    '  float dop = 1.0 / max(1.0 - beta * dot(vel, -normalize(rd)), 0.25);',
    '  col = mix(col, col * vec3(0.72, 0.88, 1.36), clamp((dop - 1.0) * 1.8, 0.0, 1.0));',
    '  col = mix(col, col * vec3(1.18, 0.68, 0.38), clamp((1.0 - dop) * 1.6, 0.0, 1.0));',
    '',
    '  float inten = dens * radial * (0.52 + 1.15 * inner) * pow(dop, 2.4);',
    '  float rim = smoothstep(0.36, 0.0, abs(r - (DISK_IN + 0.22))) * 0.35;',
    '  inten += rim * (0.35 + 0.65 * n1) * dop;',
    '  float alpha = clamp(radial * (0.22 + 0.78 * dens) * 0.55, 0.0, 0.92);',
    '  return vec4(col * inten, alpha);',
    '}',
    '',
    'void main(){',
    '  vec2 frag = gl_FragCoord.xy;',
    '  vec2 uv = (frag - 0.5 * uRes - uShift) / uRes.y / uZoom;',
    // 鼠标引力透镜：指针周围的光线被拉向指针（小黑洞式偏折）
    '  vec2 muv = (uMouse - 0.5 * uRes - uShift) / uRes.y / uZoom;',
    '  vec2 mdv = uv - muv;',
    '  uv -= mdv * (uMouseK * 0.00075 / (dot(mdv, mdv) + 0.014));',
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
    '  int hits = 0;   // 同一条光线穿越盘面的次数（二次像要按光学深度衰减）',
    '',
    '  for (int i = 0; i < STEPS_MAX; i++) {',
    '    if (float(i) >= uSteps) break;',
    '    float r2 = dot(p, p);',
    '    float r = sqrt(r2);',
    '    rmin = min(rmin, r);',
    '    if (r < 1.0) { captured = true; break; }',
    '    if (r > 30.0) break;',
    // 早早逃逸：在 r>9.15（光子球外很远处）且沿径向朝外飞的光线，引力只会把它越推越散、
    // 不可能再折回或被吞；继续积分只是白白走满 56 步。直接跳出，背景像素省掉大半步数，
    // 方向误差 < 0.5°，肉眼不可辨。（外面那圈广域背景 + 星云占屏幕面积最大，这是主要省法）
    '    if (r > 9.15 && dot(p, v) > 0.0) break;',
    // 远场步长放宽（近洞区 r<5 仍是 0.078*r，精度不变）：原先硬夹 0.40 让背景光线 56 步都走不出 30
    '    float dt = clamp(0.078 * r, 0.026, 0.95);',
    '    vec3 a = -1.5 * h2 * p / (r2 * r2 * r + 1e-4);',
    '    vec3 vn = v + a * dt;',
    '    vec3 pn = p + vn * dt;',
    '    if (p.y * pn.y < 0.0) {',
    '      float f = p.y / (p.y - pn.y);',
    '      vec3 hit = mix(p, pn, f);',
    '      float rr = length(hit.xz);',
    '      if (rr > DISK_IN && rr < DISK_OUT + 2.6) {',
    '        vec4 e = diskEmission(hit, vn);',
    // 二次/三次穿越是被压成细弧的焦散像：按光学深度衰减，避免硬白边把主盘切断
    '        float k = hits == 0 ? 1.0 : (hits == 1 ? 0.24 * smoothstep(1.50, 2.85, rmin) : 0.09);',
    '        acc += trans * e.rgb * 0.54 * k;',
    '        trans *= 1.0 - e.a * k;',
    '        hits++;',
    '      }',
    '    }',
    '    p = pn; v = vn;',
    '  }',
    '',
    '  vec3 col = acc;',
    '  if (!captured) {',
    '    vec3 dd = normalize(v);',
    '    col += trans * (starfield(dd) + nebula(dd) + galaxy(dd));',
    '  }',
    // 光子环：分层 —— 极细白热内线 + 金白主环 + 暖色柔晕 + 冰蓝外缘（第 10 轮：更有层次、不过曝）
    '  float ringInner = exp(-pow((rmin - 1.498) * 26.0, 2.0));',
    '  float ringCore  = exp(-pow((rmin - 1.505) * 11.0, 2.0));',
    '  float ringHalo  = exp(-pow((rmin - 1.545) * 3.0, 2.0));',
    '  float ringCool  = exp(-pow((rmin - 1.66) * 3.4, 2.0));',
    // 宽而柔的暖色桥接光晕：填平薄盘左右焦散尖角，让上下两道弧自然连成一整圈
    '  float ringBridge = exp(-pow((rmin - 1.82) * 2.0, 2.0)) * smoothstep(1.48, 1.66, rmin);',
    '  col += ringInner * vec3(1.0, 0.98, 0.93) * (0.32 + 0.55 * uFlash) * (0.55 + 0.45 * uMotion);',
    '  col += ringCore * vec3(1.0, 0.88, 0.66) * (0.48 + 0.95 * uFlash) * (0.55 + 0.45 * uMotion);',
    '  col += ringHalo * vec3(1.0, 0.65, 0.34) * (0.075 + 0.16 * uFlash) * (captured ? 0.32 : 1.0);',
    '  col += ringCool * vec3(0.62, 0.81, 1.0) * (0.052 + 0.05 * uFlash) * (captured ? 0.40 : 1.0);',
    '  col += ringBridge * vec3(1.0, 0.70, 0.40) * 0.10 * (captured ? 0.15 : 1.0);',
    '  if (!captured) col += vec3(1.0, 0.58, 0.26) * 0.085 * exp(-max(rmin - 1.5, 0.0) * 1.4);',
    // 极区喷流微光
    '  vec2 pc = frag - 0.5 * uRes - uShift;',
    '  float py = pc.y / uRes.y, px = abs(pc.x) / uRes.y;',
    '  float jets = exp(-abs(px) * 26.0) * smoothstep(0.06, 0.34, abs(py)) * smoothstep(0.75, 0.42, abs(py));',
    '  col += jets * vec3(0.45, 0.62, 1.0) * (0.06 + 0.10 * uConflict);',
    '',
    // 冲突：整体偏琥珀红；闪光：暖白脉冲
    '  col = mix(col, col * vec3(1.30, 0.70, 0.34) + vec3(0.07, 0.02, 0.0), uConflict * 0.78);',
    '  col += uFlash * vec3(1.0, 0.86, 0.64) * 0.16 * (ringCore + ringHalo);',
    '  col *= uTint;',
    '',
    '  vec2 vv = frag / uRes - 0.5;',
    '  col *= 1.0 - dot(vv, vv) * 0.48;',
    '  col = col / (1.0 + col * 0.36);',
    '  col = pow(max(col, 0.0), vec3(0.88));',
    // 细颗粒抖动：暗部星云渐变很容易出现 8bit 色阶断带，加 ±1/255 级噪声打散
    '  col += (hash21(frag + 3.7) - 0.5) * 0.007;',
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

    var prog = null, loc = null, buf = null, contextLost = false;
    // 着色器/缓冲重建：WebGL 上下文丢失恢复后必须重来一次，否则会永久黑屏
    function initGL() {
      var p;
      try {
        p = gl.createProgram();
        gl.attachShader(p, compile(gl, gl.VERTEX_SHADER, VERT));
        gl.attachShader(p, compile(gl, gl.FRAGMENT_SHADER, FRAG));
        gl.linkProgram(p);
        if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
          throw new Error('link: ' + gl.getProgramInfoLog(p));
        }
      } catch (err) {
        if (window.console) console.warn('[blackhole] WebGL 初始化失败：', err.message);
        return false;
      }
      prog = p;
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
        uMouseK: gl.getUniformLocation(prog, 'uMouseK'),
        uSteps: gl.getUniformLocation(prog, 'uSteps')
      };
      buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
      gl.useProgram(prog);
      gl.enableVertexAttribArray(loc.aPos);
      gl.vertexAttribPointer(loc.aPos, 2, gl.FLOAT, false, 0, 0);
      return true;
    }
    if (!initGL()) return null;

    var cssW = 1, cssH = 1, dpr = 1;
    // 渲染分辨率：quality 是相对「目标宽度」的系数（自适应 0.34–0.9），不是绝对像素。
    // 旧写法 bufW = min(maxWidth, cssW*dpr*quality) 在 2560×1600@1.5 下 cssW*dpr*quality=2380
    // 永远被 maxWidth=1280 截断 —— quality 怎么降都不变，自适应画质形同虚设。
    // 但反过来，把截断修好之后如果还从 quality=0.62 起步，首屏就是 1152*0.62=714 宽（比改前
    // 的 1280 还糊，用户一眼就看出来「画质怎么降低了」）。所以：初始就给满档（1.0 = MAX_GL_WIDTH），
    // 只有真的慢（slowPct > 35%）才降；而且降的是着色器步数 STEPS（不糊）优先，最后才降分辨率。
    var MAX_GL_WIDTH = 1440;     // 渲染缓冲宽度上限（第 12 轮 1280→1440，更锐利且帧率稳）
    // 分辨率锁死满档：用户明确要求「不要降低画质」——绝不为了帧率把缓冲改小（也不会闪黑帧）；
    // 性能只能从着色器本身省（早退 / 远场大步长）和去掉无谓重绘（SVG 动画）里挤。
    var quality = 1.0;
    var STEPS_HI = 64, STEPS_LO = 56, steps = STEPS_HI;   // 光线步数（56 步以下上半盘会被硬切）
    var frameAcc = 0, frameN = 0, lastT = 0, lastDraw = 0, draws = 0;
    var forceDraw = true;        // 尺寸变化 / 切回标签页 / 上下文恢复后立刻重画，杜绝黑帧
    var wasSheet = false;        // 全屏抽屉遮挡时暂停 GL，关闭瞬间补画，省掉点击卡顿
    // 启动预热：首屏要编译着色器、灌预置历史、建 SVG 节点，帧间隔必然抖动，不计入 slowPct。
    var bootAt = 0, WARM_MS = 1400;
    // 黑洞着色器限帧：36fps 起，慢时最低 30fps（不再掉到 24 那种肉眼可见的卡）。
    // 分辨率与步数下限都不动画质：真正的提速靠着色器早退与去掉 SVG 动画的抢带宽
    var GL_FPS = 36, GL_FPS_MIN = 30, glFps = 36;
    // 帧间隔直方图：只看「慢帧占比」，不看平均值 —— 实测 2560×1600 集成显卡上
    // 平均值只有 16ms（被大量 8ms 快帧拉平），但 46% 的帧 >20ms，肉眼看就是卡；
    // 用平均值判断会让画质一路升到 0.9 不再下降（旧版的坑）。这里改成：
    //   slow% = 帧间隔 >20ms 的占比，slow% > 35% 就降画质 + 降帧，<8% 才敢升。
    var SLOW_MS = 20, slowN = 0, slowAcc = 0;
    var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var motion = !reduced;
    var mood = { conflict: 0, tConflict: 0, flash: 0, tint: [1, 1, 1], tTint: [1, 1, 1] };
    var pointer = { x: 0, y: 0, tx: 0, ty: 0 };
    // 鼠标引力透镜状态：鼠标 CSS 坐标（屏幕像素）、是否在窗口内、当前强度（0..1 平滑）
    var mouse = { cx: 0, cy: 0, tx: 0, ty: 0, on: false, k: 0, tk: 0 };
    var zoom = 1, cx = 0, cy = 0, shiftX = 0, shiftY = 0, tShiftX = 0, tShiftY = 0;
    // 镜头聚焦：选中 Agent 时穿过轨道推近并让镜头跟着该星体走，关闭后平滑回总览
    var focus = { on: false, k: 0, ux: 0, uy: 0, tx: 0, ty: 0 };
    var camZoom = 1, camZoomT = 1;
    var time = 0;
    var raf = 0;
    var frameHook = null;   // 每画完一帧回调（app.js 用它把 SVG 行星摆到与本帧完全同一份镜头位移上）

    function measure() {
      cssW = canvas.clientWidth || window.innerWidth;
      cssH = canvas.clientHeight || window.innerHeight;
      dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    }

    function baseZoom() {
      var isNarrow = cssW < 900;
      return isNarrow ? Math.max(0.30, Math.min(0.46, cssW / 1700)) : Math.max(0.5, Math.min(0.62, cssW / 2500));
    }

    function targetCenter() {
      // 与页面布局一致：宽屏黑洞偏右；选中节点打开右侧详情面板时，镜头平滑左移让出空间
      var w = cssW, h = cssH;
      var isNarrow = w < 900;
      var panel = document.body.classList.contains('panel-open');
      // 2.0 构图：黑洞位于左右两列之间的中央视觉区；打开 Agent 详情时整体左移让位
      var nx = isNarrow ? 0.50 : (panel ? 0.42 : 0.50);
      var ny = isNarrow ? 0.40 : 0.48;
      var x = w * nx, y = h * ny;
      if (focus.k > 0.001) {
        // 把黑洞中心往目标行星的反方向挪，让行星落进左侧视觉焦点区（右侧留给详情面板）；
        // 位移有上下限，黑洞始终留在画内，不会突然甩出视口。
        var sh = FOCAL * h * (SHADOW_B / CAM_D) * baseZoom() * 0.985;
        var aimX = w * (isNarrow ? 0.50 : 0.37);
        var aimY = h * (isNarrow ? 0.32 : 0.46);
        var fx = aimX - focus.ux * sh * 0.50;
        var fy = aimY - focus.uy * sh * 0.50;
        fx = Math.max(w * 0.28, Math.min(w * 0.60, fx));
        fy = Math.max(h * 0.28, Math.min(h * 0.66, fy));
        x += (fx - x) * focus.k;
        y += (fy - y) * focus.k;
      }
      return { x: x, y: y };
    }

    function layoutNow() {
      // 黑洞占比：宽屏阴影半径约屏高 1/5，节点轨道全部在阴影之外；聚焦时整体推近
      zoom = baseZoom() * camZoom;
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
      if (contextLost) return;
      measure();
      var targetW = Math.min(MAX_GL_WIDTH, cssW * dpr);
      var bufW = Math.max(320, Math.round(targetW * quality));
      var bufH = Math.round(bufW * cssH / cssW);
      if (canvas.width !== bufW || canvas.height !== bufH) {
        canvas.width = bufW;
        canvas.height = bufH;
        // 改尺寸会立刻清空绘图缓冲；标记下一帧无条件重画，避免限帧等待期间闪黑
        forceDraw = true;
      }
      gl.viewport(0, 0, bufW, bufH);
      gl.useProgram(prog);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.enableVertexAttribArray(loc.aPos);
      gl.vertexAttribPointer(loc.aPos, 2, gl.FLOAT, false, 0, 0);
      var c = targetCenter();
      if (!cx && !cy) { cx = c.x; cy = c.y; }
    }

    function draw(dt) {
      if (contextLost || !prog) return;
      var d = Math.min(0.08, dt || 1 / 40);
      // 聚焦平滑：帧率无关、无回弹，关掉后立即按同一条曲线退回总览
      var fk = motion ? 1 - Math.exp(-d * 2.8) : 1;
      var fp = motion ? 1 - Math.exp(-d * 2.4) : 1;
      focus.k += ((focus.on ? 1 : 0) - focus.k) * fk;
      focus.ux += (focus.tx - focus.ux) * fp;
      focus.uy += (focus.ty - focus.uy) * fp;
      camZoomT = focus.on ? 1.14 : 1.0;
      camZoom += (camZoomT - camZoom) * (motion ? 1 - Math.exp(-d * 2.6) : 1);
      var t = targetCenter();
      // 镜头缓动：帧率无关，并按距离动态收敛，节奏比第 10 轮略快，点行星回位更利落
      var dist = Math.hypot(t.x - cx, t.y - cy);
      var camF = motion ? 1 - Math.exp(-d * (9.5 + Math.min(12, dist * 0.05))) : 1;
      cx += (t.x - cx) * camF;
      cy += (t.y - cy) * camF;
      var pf = 1 - Math.exp(-d * 1.8);
      pointer.x += (pointer.tx - pointer.x) * pf;
      pointer.y += (pointer.ty - pointer.y) * pf;
      tShiftX = (cx - cssW / 2) - pointer.x * 3;
      tShiftY = (cssH / 2 - cy) + pointer.y * 2;
      var shF = motion ? 1 - Math.exp(-d * 3.0) : 1;
      shiftX += (tShiftX - shiftX) * shF;
      shiftY += (tShiftY - shiftY) * shF;

      mood.conflict += (mood.tConflict - mood.conflict) * (1 - Math.exp(-d * 2.7));
      var mf = 1 - Math.exp(-d * 2.1);
      for (var i = 0; i < 3; i++) mood.tint[i] += (mood.tTint[i] - mood.tint[i]) * mf;

      // 鼠标引力透镜：位置平滑跟随 + 强度渐入渐出（帧率无关）
      var mpf = 1 - Math.exp(-d * 5.4);
      mouse.cx += (mouse.tx - mouse.cx) * mpf;
      mouse.cy += (mouse.ty - mouse.cy) * mpf;
      mouse.k += (mouse.tk - mouse.k) * (1 - Math.exp(-d * 2.1));

      gl.useProgram(prog);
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
      gl.uniform1f(loc.uSteps, steps);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }

    function tick(now) {
      raf = requestAnimationFrame(tick);
      if (!bootAt) bootAt = now;
      if (!lastT) lastT = now;
      var rawDt = (now - lastT) / 1000;
      var dt = Math.min(0.08, rawDt);
      lastT = now;
      if (motion) time += dt;
      mood.flash *= Math.exp(-dt * 2.6);
      if (mood.flash < 0.002) mood.flash = 0;

      var sheet = document.body.classList.contains('sheet-open');
      if (sheet) {
        // 抽屉不透明，后台暂停绘制并把统计清零，避免点击打开时合成器过载、也避免误判慢帧
        wasSheet = true; lastDraw = 0; frameAcc = 0; frameN = 0; slowN = 0;
        return;
      }
      if (wasSheet) { wasSheet = false; forceDraw = true; frameAcc = 0; frameN = 0; slowN = 0; }
      if (document.hidden || contextLost) { lastDraw = 0; return; }
      var due = !lastDraw || (now - lastDraw) >= (1000 / glFps - 1.5);
      if (forceDraw || due || (!motion && draws < 4)) {
        draw(dt); lastDraw = now; draws++; forceDraw = false;
        if (frameHook) frameHook(dt);
      }

      // 启动预热期内不统计
      if (now - bootAt < WARM_MS) { return; }

      // 自适应：只调步数与帧率，绝不改分辨率（画质满档；分辨率变动 = 闪黑帧 + 变糊）
      frameAcc += rawDt; frameN++;
      if (rawDt * 1000 > SLOW_MS) slowN++;
      if (frameN >= 36) {
        var avg = frameAcc / frameN * 1000;
        var slowPct = slowN / frameN * 100;
        slowAcc = slowPct;
        frameAcc = 0; frameN = 0; slowN = 0;
        if (slowPct > 32) {
          if (steps > STEPS_LO) steps = Math.max(STEPS_LO, steps - 4);
          else if (glFps > GL_FPS_MIN) glFps = Math.max(GL_FPS_MIN, glFps - 3);
        } else if (slowPct < 10 && avg < 14) {
          if (glFps < GL_FPS) glFps = Math.min(GL_FPS, glFps + 3);
          else if (steps < STEPS_HI) steps = Math.min(STEPS_HI, steps + 2);
        }
      }
    }

    // WebGL 上下文丢失恢复 + 窗口尺寸防抖 + 切回标签页补画，三处防黑屏
    canvas.addEventListener('webglcontextlost', function (e) {
      e.preventDefault(); contextLost = true; lastDraw = 0;
    });
    canvas.addEventListener('webglcontextrestored', function () {
      if (initGL()) { contextLost = false; resize(); forceDraw = true; }
    });
    var resizeT = 0;
    window.addEventListener('resize', function () {
      clearTimeout(resizeT);
      resizeT = setTimeout(resize, 100);
    });
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) { lastDraw = 0; forceDraw = true; }
    });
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
      // 聚焦目标行星：ux/uy 是该行星相对黑洞中心的归一化偏移（单位为阴影半径），on=false 回总览
      setFocus: function (ux, uy, on) {
        if (typeof ux === 'number' && typeof uy === 'number') {
          focus.tx = Math.max(-4, Math.min(4, ux));
          focus.ty = Math.max(-4, Math.min(4, uy));
        }
        var was = focus.on;
        focus.on = !!on;
        // 只在进出聚焦时补画一帧；每帧追踪目标不强制重绘，保持 36fps 帧率上限
        if (was !== focus.on) forceDraw = true;
      },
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
      // 每画完一帧就回调一次（同一帧内、用刚写进 GL 的 shiftX/shiftY 去摆行星）：
      // 行星位置与黑洞镜头永远同一拍，点击推近时不会再「镜头走了、星体慢半拍」
      setFrameHook: function (fn) { frameHook = typeof fn === 'function' ? fn : null; },
      _debug: function () { return { quality: quality, steps: steps, w: canvas.width, h: canvas.height, time: time, zoom: zoom, camZoom: camZoom, focusK: focus.k, draws: draws, sx: shiftX, sy: shiftY, cx: cx, cy: cy, tint: mood.tint, conflict: mood.conflict, flash: mood.flash, motion: motion, fps: glFps, slowPct: slowAcc, lost: gl.isContextLost() }; }
    };
  }

  window.BlackHole = { create: create };
})();
