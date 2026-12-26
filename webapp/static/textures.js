/* MemoraX · 记忆黑洞 —— 程序化星球纹理（零依赖）
 * ImageData 逐像素画球体：高分辨率、多倍频噪声、陨石坑/条带/云层/冰裂，多光源球面光照。
 * 对外：PlanetTex.planet(id, r) / PlanetTex.rock(hex, r, dark)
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
  function ridged(x, y, seed, oct) {
    var v = 0, a = 0.5, f = 1.0, s = 0;
    for (var i = 0; i < oct; i++) {
      var n = 1 - Math.abs(2 * vnoise(x * f, y * f, seed + i * 13.7) - 1);
      v += a * n * n; s += a; f *= 2.07; a *= 0.5;
    }
    return v / s;
  }
  function sm(a, b, x) { var t = Math.max(0, Math.min(1, (x - a) / (b - a))); return t * t * (3 - 2 * t); }
  function mix(a, b, t) { return a + (b - a) * t; }
  function mix3(c1, c2, t) { return [mix(c1[0], c2[0], t), mix(c1[1], c2[1], t), mix(c1[2], c2[2], t)]; }
  function hx(hex) { var n = parseInt(hex.slice(1), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }
  function clampc(c) { return [Math.max(0, Math.min(255, c[0])), Math.max(0, Math.min(255, c[1])), Math.max(0, Math.min(255, c[2]))]; }

  // 三颗星统一在冰蓝（调研）/ 蓝绿（产品）/ 香槟金（写作）体系内，保留身份辨识但不跳色
  var PAL = {
    ice:   { a: [10, 30, 50],  b: [44, 112, 148],  c: [204, 234, 244], atmo: [128, 192, 228], deep: [5, 15, 28] },
    ocean: { a: [8, 32, 42],   b: [32, 112, 102],   c: [212, 238, 228], atmo: [116, 190, 178], deep: [4, 15, 21] },
    gas:   { a: [68, 42, 20],  b: [178, 126, 64],  c: [246, 226, 190], atmo: [224, 180, 126], deep: [44, 26, 12] }
  };

  // 18 个球面陨石坑（大中小混排），保证不同朝向都有坑
  var CRATERS = (function () {
    var out = [], i;
    for (i = 0; i < 18; i++) {
      var u = h2(i * 1.7, 3.1, 1) * 2 - 1, th = h2(i * 2.3, 7.7, 2) * Math.PI * 2;
      var s = Math.sqrt(1 - u * u);
      out.push({ x: Math.cos(th) * s, y: u, z: Math.sin(th) * s, r: 0.09 + h2(i, 9.2, 3) * 0.17 });
    }
    return out;
  })();

  function craterAt(nx, ny, nz) {
    var out = 0;
    for (var i = 0; i < CRATERS.length; i++) {
      var c = CRATERS[i];
      var d = nx * c.x + ny * c.y + nz * c.z;
      if (d < 0.45) continue;
      var ang = Math.acos(Math.max(-1, Math.min(1, d)));
      if (ang > c.r * 1.7) continue;
      var rim = Math.exp(-Math.pow((ang - c.r) / (c.r * 0.18), 2));
      var bowl = ang < c.r ? (1 - (ang / c.r) * (ang / c.r)) : 0;
      out += rim * 0.62 - bowl * 0.46;
    }
    return out;
  }

  function drawSphere(kind, hex, r) {
    // 分辨率：行星 8x（r=34 → 272px，1.5 倍屏上仍锐利），岩石 ≥54px，生成一次缓存
    var S = kind === 'rock' ? Math.max(54, Math.round(r * 6)) : Math.round(r * 8);
    var cv = document.createElement('canvas');
    cv.width = S; cv.height = S;
    var ctx = cv.getContext('2d');
    var img = ctx.createImageData(S, S);
    var px = img.data;
    var R = S / 2;
    // 主光（左上）+ 补光（右下，来自吸积盘暖光）
    var Lx = -0.50, Ly = -0.58, Lz = 0.64;
    var ll = Math.hypot(Lx, Ly, Lz); Lx /= ll; Ly /= ll; Lz /= ll;
    var P = kind === 'ice' ? PAL.ice : kind === 'ocean' ? PAL.ocean : kind === 'gas' ? PAL.gas : null;
    var rockCol = hex ? hx(hex) : [128, 124, 118];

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
          // 气态巨行星：多频纬向条带 + 湍流扭曲 + 风暴 + 丝缕
          var warp = (fbm(lon * 1.7 + 3.0, lat * 5.0, 11, 4) - 0.5) * 1.8;
          var w2 = (fbm(lon * 3.4, lat * 11.0, 17, 3) - 0.5) * 0.9;
          var b1 = 0.5 + 0.5 * Math.sin(lat * 13.0 + warp + w2 * 0.8 + 0.4);
          var b2 = 0.5 + 0.5 * Math.sin(lat * 33.0 + warp * 2.2 + 1.7);
          var b3 = 0.5 + 0.5 * Math.sin(lat * 5.5 + warp * 0.6 + 2.3);
          col = mix3(P.a, P.b, sm(0.15, 0.80, b1));
          col = mix3(col, P.c, sm(0.68, 0.98, b1) * (0.55 + 0.35 * b3));
          col = mix3(col, P.deep, sm(0.55, 0.95, b2) * 0.42);
          var sw = fbm(lon * 2.4 + lat * 1.6, lat * 7.5, 5, 4);
          var fil = ridged(lon * 5.0 + warp, lat * 16.0, 23, 3);
          col = mix3(col, [242, 216, 174], fil * 0.22 * (0.4 + 0.6 * sw));
          // 大红斑 + 小白斑
          var sx1 = lon - 0.85, sy1 = (lat + 0.30) * 2.1;
          var spot = Math.exp(-(sx1 * sx1 * 2.4 + sy1 * sy1 * 5.0));
          col = mix3(col, [138, 74, 42], spot * 0.62);
          col = mix3(col, [246, 222, 186], Math.exp(-(sx1 * sx1 * 7 + sy1 * sy1 * 14)) * 0.30);
          var sx2 = lon + 1.7, sy2 = (lat - 0.42) * 2.4;
          col = mix3(col, [255, 232, 196], Math.exp(-(sx2 * sx2 * 6 + sy2 * sy2 * 12)) * 0.5);
          // 极区压暗
          col = mix3(col, P.deep, sm(0.9, 1.4, Math.abs(lat)) * 0.55);
          var sh = 0.86 + 0.30 * sw;
          col = [col[0] * sh, col[1] * sh, col[2] * sh];
        } else if (kind === 'ocean') {
          // 海洋行星：深海 + 大陆（含浅海海岸线）+ 扭曲云层 + 极冠
          var cont = fbm(lon * 1.5 + 2.0, lat * 2.0, 23, 6);
          var cont2 = fbm(lon * 4.0, lat * 5.0, 29, 4);
          var land = sm(0.54, 0.585, cont + (cont2 - 0.5) * 0.10);
          var deepSea = mix3(P.deep, P.a, fbm(lon * 1.2, lat * 2.6, 31, 4));
          var sea = mix3(deepSea, P.b, sm(0.40, 0.56, cont) * 0.75);
          // 大陆：偏蓝绿的沉稳色块（产品 Agent 的「结构与秩序」）
          var ld = mix3([26, 84, 74], [102, 134, 112], fbm(lon * 3.2, lat * 3.4, 39, 5));
          ld = mix3(ld, [158, 156, 128], sm(0.60, 0.72, cont2) * 0.52);
          ld = mix3(ld, [204, 214, 196], sm(0.58, 0.70, cont) * 0.32);
          col = mix3(sea, ld, land);
          // 海岸浅水
          var coast = sm(0.52, 0.545, cont) * (1 - land);
          col = mix3(col, [92, 184, 176], coast * 0.55);
          // 云：扭曲 fbm，两层
          var cw = fbm(lon * 1.4 + 5.0, lat * 3.6 + 2.0, 41, 4) - 0.5;
          var cl = fbm(lon * 2.4 + cw * 3.0, lat * 5.2 + cw * 1.6, 43, 5);
          var cl2 = fbm(lon * 6.0, lat * 10.0, 47, 3);
          var ca = sm(0.48, 0.70, cl) * 0.86 + sm(0.62, 0.82, cl2) * 0.30;
          col = mix3(col, [238, 244, 255], Math.min(0.95, ca));
          // 极冠
          var ice = sm(1.02, 1.26, Math.abs(lat));
          col = mix3(col, [226, 240, 252], ice * 0.92);
        } else if (kind === 'ice') {
          // 冰巨星：青蓝底 + 两套冰裂纹 + 霜斑 + 极冠 + 暗海
          var base = mix3(P.a, P.b, fbm(lon * 1.3, lat * 2.6, 7, 5));
          var sea = fbm(lon * 2.0 + 9.0, lat * 2.4, 29, 4);
          base = mix3(base, P.deep, sm(0.52, 0.80, sea) * 0.5);
          var r1 = ridged(lon * 2.8 + 4.0, lat * 3.4, 13, 4);
          var crack = sm(0.76, 0.95, r1);
          var r2 = ridged(lon * 5.6, lat * 6.6 + 3.0, 19, 3);
          crack = Math.max(crack, sm(0.80, 0.97, r2) * 0.75);
          col = mix3(base, P.c, crack * 0.82);
          // 霜斑
          var frost = fbm(lon * 3.0 + 12.0, lat * 3.2, 53, 4);
          col = mix3(col, [222, 252, 250], sm(0.66, 0.86, frost) * 0.42);
          // 极冠
          col = mix3(col, P.c, sm(0.98, 1.24, Math.abs(lat)) * 0.85);
          var dk = fbm(lon * 2.2 + 9.0, lat * 2.4, 29, 3);
          col = [col[0] * (0.84 + 0.30 * dk), col[1] * (0.84 + 0.30 * dk), col[2] * (0.84 + 0.30 * dk)];
        } else {
          // 岩石：灰褐基底（保留 26% 作者色相）+ 多频斑驳 + 山脊 + 陨石坑
          var tint = rockCol;
          var hueK = 0.26;
          var grayBase = [148, 140, 130];
          var baseC = [mix(grayBase[0], tint[0], hueK), mix(grayBase[1], tint[1], hueK), mix(grayBase[2], tint[2], hueK)];
          var m1 = fbm(lon * 2.0 + 1.0, lat * 2.4, 3, 6);
          var m2 = fbm(lon * 7.0, lat * 7.0, 8, 4);
          var m3 = fbm(lon * 20.0, lat * 20.0, 21, 3);
          var rg = ridged(lon * 4.5, lat * 4.5, 33, 3);
          var lum = 0.72 + 0.42 * m1 + (m2 - 0.5) * 0.50 + (m3 - 0.5) * 0.26 + (rg - 0.5) * 0.40;
          baseC = [baseC[0] * lum, baseC[1] * lum, baseC[2] * lum];
          var cr = craterAt(nx, ny, nz);
          var csh = 1 + cr * 1.55;
          col = [baseC[0] * csh, baseC[1] * csh, baseC[2] * csh];
        }

        // ---- 球面光照：明确的昼夜分界 + 晨昏线散射 + 大气边缘 + 夜面灯光 ----
        var lit = sm(-0.04, 0.56, diff);          // 更硬的晨昏线：夜面真的暗下去
        var amb = 0.045;
        var limb = 0.78 + 0.22 * Math.pow(nz, 0.55);   // 临边昏暗
        var k = (amb + 1.0 * lit) * limb;
        var rr = col[0] * k, gg = col[1] * k, bb = col[2] * k;
        if (P) {
          // 大气边缘辉光（受光侧更亮）
          var rim = Math.pow(1 - nz, 3.4);
          var rl = rim * (0.10 + 0.90 * lit);
          rr += P.atmo[0] * rl * 0.78; gg += P.atmo[1] * rl * 0.78; bb += P.atmo[2] * rl * 0.78;
          // 晨昏线散射：一圈很淡的过渡带
          var term = Math.exp(-Math.pow((diff - 0.01) * 7.0, 2));
          rr += P.atmo[0] * term * 0.16; gg += P.atmo[1] * term * 0.16; bb += P.atmo[2] * term * 0.16;
          // 高光（海面更锐更亮，冰面次之，气态最柔）
          var sp = Math.pow(Math.max(0, diff), kind === 'ocean' ? 46 : kind === 'ice' ? 22 : 9) *
            (kind === 'ocean' ? 0.75 : kind === 'ice' ? 0.26 : 0.16);
          rr += 255 * sp; gg += 255 * sp; bb += 255 * sp;
          // 夜面城市灯（海洋行星的大陆上）
          if (kind === 'ocean') {
            var night = sm(0.08, -0.22, diff);
            var city = sm(0.64, 0.82, fbm(lon * 8.0, lat * 8.0, 71, 3)) * land * night;
            rr += 150 * city * 0.58; gg += 236 * city * 0.58; bb += 224 * city * 0.52;
          }
          // 极光（冰巨星极区夜侧）
          if (kind === 'ice') {
            var aur = sm(0.62, 1.02, Math.abs(lat)) * sm(0.0, -0.35, diff) *
              (0.55 + 0.45 * Math.sin(lon * 9.0 + lat * 5.0));
            rr += 110 * aur * 0.65; gg += 180 * aur * 0.65; bb += 205 * aur * 0.65;
          }
        } else {
          var sp2 = Math.pow(Math.max(0, diff), 9) * 0.20;
          rr += 255 * sp2; gg += 255 * sp2; bb += 255 * sp2;
        }
        var c3 = clampc([rr, gg, bb]);
        var edge = Math.min(1, (1 - Math.sqrt(d2)) * R * 0.85);
        px[idx] = c3[0]; px[idx + 1] = c3[1]; px[idx + 2] = c3[2];
        px[idx + 3] = Math.round(255 * edge);
      }
    }
    ctx.putImageData(img, 0, 0);
    return cv.toDataURL('image/png');
  }

  window.PlanetTex = {
    planet: function (id, r) {
      var key = 'p:' + id + ':' + r;
      var kind = id === 'researcher' ? 'ice' : id === 'pm' ? 'ocean' : 'gas';
      if (!cache[key]) cache[key] = drawSphere(kind, null, r);
      return cache[key];
    },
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
