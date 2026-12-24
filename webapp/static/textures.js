/* MemoraX · 记忆黑洞 —— 程序化星球纹理（零依赖）
 * 用 ImageData 逐像素画球体：三颗 Agent 行星各一种地貌（冰巨星 / 海洋行星 / 气态巨行星），
 * 小行星与私有卫星是带陨石坑的岩石；统一按「左上受光 + 右下晨昏」做球面光照，输出 dataURL。
 * 对外：PlanetTex.planet(id, r) / PlanetTex.rock(id, r, dark)
 */
(function () {
  'use strict';

  var cache = {};

  function h2(a, b, seed) {
    var n = Math.sin(a * 127.1 + b * 311.7 + seed * 74.7) * 43758.5453;
    return n - Math.floor(n);
  }
  function vnoise(x, y, seed) {
    var xi = Math.floor(x), yi = Math.floor(y), xf = x - xi, yf = y - yi;
    var u = xf * xf * (3 - 2 * xf), v = yf * yf * (3 - 2 * yf);
    return h2(xi, yi, seed) * (1 - u) * (1 - v) + h2(xi + 1, yi, seed) * u * (1 - v) +
      h2(xi, yi + 1, seed) * (1 - u) * v + h2(xi + 1, yi + 1, seed) * u * v;
  }
  function fbm(x, y, seed, oct) {
    var v = 0, a = 0.5, f = 1.0, s = 0;
    for (var i = 0; i < oct; i++) { v += a * vnoise(x * f, y * f, seed + i * 17.3); s += a; f *= 2.03; a *= 0.5; }
    return v / s;
  }
  function sm(a, b, x) { var t = Math.max(0, Math.min(1, (x - a) / (b - a))); return t * t * (3 - 2 * t); }
  function mix(a, b, t) { return a + (b - a) * t; }
  function mix3(c1, c2, t) { return [mix(c1[0], c2[0], t), mix(c1[1], c2[1], t), mix(c1[2], c2[2], t)]; }
  function hx(hex) { var n = parseInt(hex.slice(1), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }

  // 三颗行星的配色（取自参考图：冰蓝、深海蓝、金橙气态）
  var PAL = {
    researcher: { a: [16, 62, 74], b: [64, 190, 186], c: [196, 250, 240], atmo: [110, 230, 220] },   // 冰巨星
    pm:         { a: [14, 44, 108], b: [52, 118, 214], c: [225, 240, 255], atmo: [110, 150, 255] },  // 海洋行星
    writer:     { a: [92, 30, 8],  b: [214, 116, 34], c: [255, 232, 180], atmo: [255, 170, 80] }     // 气态巨行星
  };

  // 岩石类陨石坑：固定一组球面坑心（单位向量）与角半径
  var CRATERS = [];
  (function () {
    var seeds = [[0.3, -0.4, 0.86], [-0.5, 0.25, 0.82], [0.15, 0.62, 0.76], [-0.62, -0.5, 0.6], [0.7, -0.15, 0.69], [0.0, -0.85, 0.52], [-0.25, -0.1, 0.94], [0.55, 0.55, 0.62], [-0.15, -0.55, 0.82]];
    seeds.forEach(function (s, i) {
      var l = Math.hypot(s[0], s[1], s[2]);
      CRATERS.push({ x: s[0] / l, y: s[1] / l, z: s[2] / l, r: 0.20 + (i % 3) * 0.08 });
    });
  })();

  function craterAt(nx, ny, nz) {
    // 返回 [-1..1]：坑内暗、坑缘亮
    var out = 0;
    for (var i = 0; i < CRATERS.length; i++) {
      var c = CRATERS[i];
      var d = nx * c.x + ny * c.y + nz * c.z;
      var ang = Math.acos(Math.max(-1, Math.min(1, d)));
      if (ang < c.r * 1.35) {
        var rim = sm(c.r * 1.35, c.r, ang) * (1 - sm(c.r * 0.72, c.r * 0.35, ang));
        var bowl = 1 - sm(0.0, c.r * 0.75, ang);
        out += rim * 0.55 - bowl * 0.45;
      }
    }
    return out;
  }

  function drawSphere(kind, hex, r) {
    var S = Math.max(24, Math.round(r * 4));
    var cv = document.createElement('canvas');
    cv.width = S; cv.height = S;
    var ctx = cv.getContext('2d');
    var img = ctx.createImageData(S, S);
    var px = img.data;
    var R = S / 2;
    var Lx = -0.50, Ly = -0.58, Lz = 0.64;
    var ll = Math.hypot(Lx, Ly, Lz); Lx /= ll; Ly /= ll; Lz /= ll;
    var P = kind === 'ice' ? PAL.researcher : kind === 'ocean' ? PAL.pm : kind === 'gas' ? PAL.writer : null;
    var rockCol = hex ? hx(hex) : [130, 130, 140];
    for (var y = 0; y < S; y++) {
      for (var x = 0; x < S; x++) {
        var nx = (x + 0.5 - R) / R, ny = (y + 0.5 - R) / R;
        var d2 = nx * nx + ny * ny;
        var idx = (y * S + x) * 4;
        if (d2 >= 1) { px[idx + 3] = 0; continue; }
        var nz = Math.sqrt(1 - d2);
        var lat = Math.asin(Math.max(-1, Math.min(1, -ny)));
        var lon = Math.atan2(nx, nz);
        var diff = nx * Lx + ny * Ly + nz * Lz;
        var col;
        if (kind === 'gas') {
          // 气态巨行星：纬向条带 + 湍流涡旋（参考图里的金橙木星）
          var warp = fbm(lon * 1.6 + 3.0, lat * 4.4, 11, 4) - 0.5;
          var band = Math.sin(lat * 10.5 + warp * 6.0 + 0.7 * Math.sin(lon * 2.0 + 1.3));
          var band2 = Math.sin(lat * 22.0 + warp * 9.0 + 2.0);
          var sw = fbm(lon * 2.6 + lat * 1.4, lat * 6.0, 5, 4);
          var bt = 0.5 + 0.5 * band;
          col = mix3(P.a, P.b, sm(0.18, 0.72, bt));
          col = mix3(col, P.c, sm(0.72, 1.0, bt) * 0.75);
          col = mix3(col, P.a, sm(0.55, 0.95, 0.5 + 0.5 * band2) * 0.35);
          var sh = 0.82 + 0.36 * sw;
          // 大红斑
          var sx2 = lon - 0.85, sy2 = (lat + 0.28) * 1.9;
          var spot = Math.exp(-(sx2 * sx2 * 2.2 + sy2 * sy2 * 4.0));
          col = mix3(col, [180, 62, 18], spot * 0.55);
          col = [col[0] * sh, col[1] * sh, col[2] * sh];
        } else if (kind === 'ocean') {
          // 海洋行星：深蓝海面 + 大陆 + 白色云涡 + 极冠（参考图里的地球）
          var land = fbm(lon * 1.4 + 2.0, lat * 1.9, 23, 5);
          var isLand = sm(0.54, 0.60, land);
          var oc = mix3(P.a, P.b, fbm(lon * 1.1, lat * 2.2, 31, 3));
          var ld = mix3([44, 96, 62], [128, 132, 78], fbm(lon * 3.0, lat * 3.0, 39, 4));
          ld = mix3(ld, [150, 140, 110], sm(0.62, 0.72, land) * 0.5);
          col = mix3(oc, ld, isLand);
          var cl = fbm(lon * 2.1 + 5.0, lat * 4.4 + 2.0, 41, 4);
          var ca = sm(0.50, 0.72, cl) * 0.9;
          col = mix3(col, [236, 243, 255], ca);
          var ice = sm(1.05, 1.30, Math.abs(lat));
          col = mix3(col, [232, 244, 255], ice * 0.9);
        } else if (kind === 'ice') {
          // 冰巨星：青蓝底 + 冰裂纹（ridged noise）+ 极冠
          var base = mix3(P.a, P.b, fbm(lon * 1.2, lat * 2.4, 7, 4));
          var r1 = 1 - Math.abs(2 * fbm(lon * 2.4 + 4.0, lat * 3.0, 13, 4) - 1);
          var crack = sm(0.90, 0.995, r1);
          var r2 = 1 - Math.abs(2 * fbm(lon * 4.2, lat * 5.4 + 3.0, 19, 3) - 1);
          crack = Math.max(crack, sm(0.92, 0.995, r2) * 0.7);
          col = mix3(base, P.c, crack * 0.72);
          col = mix3(col, P.c, sm(1.02, 1.28, Math.abs(lat)) * 0.65);
          var dk = fbm(lon * 2.0 + 9.0, lat * 2.2, 29, 3);
          col = [col[0] * (0.86 + 0.26 * dk), col[1] * (0.86 + 0.26 * dk), col[2] * (0.86 + 0.26 * dk)];
        } else {
          // 岩石 / 小行星：灰褐岩石 + 斑驳 + 陨石坑（参考图里的水星/月球质感）
          var tint = hx(hex);                         // 来自 agent 的色相，用来给岩石一点色调（不是纯灰）
          var hueK = 0.28;                            // 只保留 28% 的色相，其余归灰
          var gray = 0.62 + 0.38 * fbm(lon * 2.2 + 1.0, lat * 2.6, 3, 5);
          var baseC = [
            mix3([120, 116, 110], [tint[0], tint[1], tint[2]], hueK)[0] * gray,
            mix3([116, 112, 106], [tint[0], tint[1], tint[2]], hueK)[1] * gray,
            mix3([110, 106, 100], [tint[0], tint[1], tint[2]], hueK)[2] * gray
          ];
          var m2 = fbm(lon * 8.0, lat * 8.0, 8, 4);
          var m3 = fbm(lon * 18.0, lat * 18.0, 21, 2);
          baseC = [baseC[0] * (0.78 + 0.5 * m2), baseC[1] * (0.78 + 0.5 * m2), baseC[2] * (0.78 + 0.5 * m2)];
          var cr = craterAt(nx, ny, nz);
          var csh = 1 + cr * 0.9 + (m3 - 0.5) * 0.25;
          col = [baseC[0] * csh, baseC[1] * csh, baseC[2] * csh];
        }
        // 球面光照：受光面亮、晨昏线附近压暗、背面只剩环境光
        var lit = sm(-0.18, 0.62, diff);
        var amb = 0.10;
        var k = amb + 0.98 * lit;
        var rr = col[0] * k, gg = col[1] * k, bb = col[2] * k;
        if (P) {
          // 大气边缘辉光（参考图里行星边缘那圈亮边）
          var rim = Math.pow(1 - nz, 2.6);
          var rl = rim * (0.25 + 0.75 * lit);
          rr += P.atmo[0] * rl * 0.60; gg += P.atmo[1] * rl * 0.60; bb += P.atmo[2] * rl * 0.60;
          // 高光
          var sp = Math.pow(Math.max(0, diff), kind === 'ocean' ? 22 : 14) * (kind === 'ocean' ? 0.55 : 0.22);
          rr += 255 * sp; gg += 255 * sp; bb += 255 * sp;
        } else {
          var sp2 = Math.pow(Math.max(0, diff), 10) * 0.22;
          rr += 255 * sp2; gg += 255 * sp2; bb += 255 * sp2;
        }
        // 边缘柔化（抗锯齿）
        var edge = Math.min(1, (1 - Math.sqrt(d2)) * R * 0.9);
        px[idx] = Math.max(0, Math.min(255, rr));
        px[idx + 1] = Math.max(0, Math.min(255, gg));
        px[idx + 2] = Math.max(0, Math.min(255, bb));
        px[idx + 3] = Math.round(255 * edge);
      }
    }
    ctx.putImageData(img, 0, 0);
    return cv.toDataURL('image/png');
  }

  window.PlanetTex = {
    // 三颗 Agent 行星
    planet: function (id, r) {
      var key = 'p:' + id + ':' + r;
      var kind = id === 'researcher' ? 'ice' : id === 'pm' ? 'ocean' : 'gas';
      if (!cache[key]) cache[key] = drawSphere(kind, null, r);
      return cache[key];
    },
    // 小行星 / 私有卫星（岩石）
    rock: function (hex, r, dark) {
      var key = 'r:' + hex + ':' + r + ':' + (dark ? 1 : 0);
      if (!cache[key]) {
        var c = hx(hex);
        var f = dark ? 0.55 : 1;
        var col = '#' + [0, 1, 2].map(function (i) { return ('0' + Math.round(Math.min(255, c[i] * f))).toString(16).slice(-2); }).join('');
        cache[key] = drawSphere('rock', col, r);
      }
      return cache[key];
    }
  };
})();
