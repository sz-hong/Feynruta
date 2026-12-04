/* 寫實模型庫（v12）：把 models.js 剩下的低多邊形模型換成寫實的版本。
 *
 * 載入順序：three.min.js → models.js → three 範例 → env_realistic.js → models_hq.js → models_bosses.js。
 * 畫質「中」「高」時取代 FEYN.createAvatar、createBoat、createDock、createLanternPost、createLighthouse、
 * createLibraryTower、createCrate、createBarrel、createFlag、createSeagull、createPalm、createRock、createTavern……；
 * 畫質「低」或沒有 WebGL 時照舊用 models.js 的低多邊形（測試環境用軟體繪圖，會自動是低畫質）。
 *
 * 做法：
 *   - Poly Haven 有的東西直接用寫實模型（船、碼頭、燈籠、酒館家具、雕像、城門、武器；見 env_realistic.js 的 MODELS）。
 *   - Poly Haven 沒有的（人物、房子、燈塔、圖書塔、椰子樹、海鷗、關主）用 three.js 程式建模：平滑曲面、
 *     PBR 材質（Poly Haven 的木板、陶瓦、灰泥、石磚、布料、皮革、金屬貼圖，assets/textures/pbr/）、
 *     程式畫的法線貼圖（羽毛、毛皮、皮膚、符文）與動畫。
 *
 *   FEYN.hq.wanted()                 現在要不要用寫實模型
 *   FEYN.hq.pbr(name, opts)          Poly Haven 材質（顏色、法線、AO／粗糙度／金屬度）
 *   FEYN.hq.human(opts)              寫實人物（createAvatar 用；opts.outfit：player／pirate／farmer／fisher／merchant／scholar）
 *   FEYN.hq.house(seed, opts)        村屋（灰泥木骨牆、陶瓦或茅草屋頂、煙囪、亮著的窗）
 *   FEYN.hq.ship(kind, opts)         帆船（Poly Haven 的荷蘭商船、小艇；帆染成隊伍顏色）
 *   FEYN.hq.villager / scholar / …   探險島的遭遇模型（models_bosses.js 補上關主與怪物）
 */
(function (global) {
  "use strict";
  const T = global.THREE, F = global.FEYN;
  if (!T || !F || !global.document) return;

  const HQ = (F.hq = F.hq || {});
  const ORIG = {};               // 原本的低多邊形版本（畫質低時用）
  const wanted = () => !(global.APP && global.APP.gfx && global.APP.gfx.level === "low");
  const R = (name, opts) => (F.realModel ? F.realModel(name, opts) : null);
  const slot = (make, fallback) => (F.realSlot ? F.realSlot(make, fallback) : fallback);
  const rng = F.rng;
  const lerp = (a, b, k) => a + (b - a) * k;
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  const smooth = (e0, e1, x) => { const k = clamp((x - e0) / (e1 - e0), 0, 1); return k * k * (3 - 2 * k); };

  // ================================================================== 材質
  const TEX = "assets/textures/pbr/";
  const loader = new T.TextureLoader();
  const _tex = {}, _mats = {}, _loads = [];
  /** 等所有貼圖載完（截圖、測試用）。 */
  F.hqReady = async () => { let n; do { n = _loads.length; await Promise.all(_loads); } while (n !== _loads.length); };
  function ptex(name, kind) {
    const k = name + "_" + kind;
    if (!_tex[k]) {
      let done;
      _loads.push(new Promise(res => (done = res)));
      const t = loader.load(TEX + k + ".jpg", done, undefined, done);
      t.wrapS = t.wrapT = T.RepeatWrapping;
      t.colorSpace = kind === "diff" ? T.SRGBColorSpace : T.NoColorSpace;
      t.anisotropy = 8;
      _tex[k] = t;
    }
    return _tex[k];
  }

  /** 同一張貼圖但另外設定重複次數（另外載一次，才能有自己的 repeat）。 */
  function ptexRep(name, kind, rx, ry = rx) {
    const k = name + "_" + kind + "@" + rx + "x" + ry;
    if (!_tex[k]) {
      let done;
      _loads.push(new Promise(res => (done = res)));
      const t = loader.load(TEX + name + "_" + kind + ".jpg", done, undefined, done);
      t.wrapS = t.wrapT = T.RepeatWrapping;
      t.colorSpace = kind === "diff" ? T.SRGBColorSpace : T.NoColorSpace;
      t.anisotropy = 8;
      t.repeat.set(rx, ry);
      _tex[k] = t;
    }
    return _tex[k];
  }

  /**
   * Poly Haven 材質。opts：color（乘上貼圖）、noMap（只用法線與粗糙度，顏色用 color）、metal（金屬度）、
   * roughness（乘上粗糙度貼圖）、normal（法線強度）、physical（MeshPhysicalMaterial 的額外屬性）、emissive、side。
   */
  function pbr(name, o = {}) {
    const key = name + JSON.stringify(o);
    if (_mats[key]) return _mats[key];
    const arm = ptex(name, "arm");
    const P = {
      color: new T.Color(o.color ?? 0xffffff), roughness: o.roughness ?? 1, metalness: o.metal ?? 0,
      normalMap: ptex(name, "nor"), normalScale: new T.Vector2(o.normal ?? 1, o.normal ?? 1),
      roughnessMap: arm, aoMap: arm, aoMapIntensity: o.ao ?? 0.85,
    };
    if (!o.noMap) P.map = ptex(name, "diff");
    if (o.metal) P.metalnessMap = arm;
    if (o.side) P.side = o.side;
    if (o.emissive != null) { P.emissive = new T.Color(o.emissive); P.emissiveIntensity = o.emissiveIntensity ?? 1; }
    const m = o.physical ? new T.MeshPhysicalMaterial(Object.assign(P, o.physical)) : new T.MeshStandardMaterial(P);
    return (_mats[key] = m);
  }
  const std = (color, o) => new T.MeshStandardMaterial(Object.assign({ color, roughness: 0.6, metalness: 0 }, o || {}));
  const phys = (color, o) => new T.MeshPhysicalMaterial(Object.assign({ color, roughness: 0.5, metalness: 0 }, o || {}));
  const GOLD = () => phys(0xd9a441, { metalness: 1, roughness: 0.28, clearcoat: 0.4 });
  const IRON = () => pbr("rusty_metal_02", { color: 0x8a8a8a, metal: 1, roughness: 0.9, noMap: false });
  const BRASS = () => phys(0xc8973a, { metalness: 1, roughness: 0.35 });

  function canvasTex(w, h, draw, srgb = true) {
    const c = document.createElement("canvas");
    c.width = w; c.height = h;
    draw(c.getContext("2d"), w, h);
    const t = new T.CanvasTexture(c);
    t.colorSpace = srgb ? T.SRGBColorSpace : T.NoColorSpace;
    t.wrapS = t.wrapT = T.RepeatWrapping;
    t.anisotropy = 8;
    t.userData.canvas = c;
    return t;
  }

  /** 由灰階高度圖（draw 畫在畫布上，白＝高）算出法線貼圖。 */
  function normalFromHeight(w, h, draw, strength = 2) {
    const c = document.createElement("canvas");
    c.width = w; c.height = h;
    const ctx = c.getContext("2d");
    draw(ctx, w, h);
    const src = ctx.getImageData(0, 0, w, h).data, out = ctx.createImageData(w, h), d = out.data;
    const H = (x, y) => src[(((y + h) % h) * w + ((x + w) % w)) * 4] / 255;
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const dx = (H(x + 1, y) - H(x - 1, y)) * strength, dy = (H(x, y + 1) - H(x, y - 1)) * strength;
      const l = Math.hypot(dx, dy, 1), i = (y * w + x) * 4;
      d[i] = (-dx / l * 0.5 + 0.5) * 255; d[i + 1] = (dy / l * 0.5 + 0.5) * 255; d[i + 2] = (1 / l * 0.5 + 0.5) * 255; d[i + 3] = 255;
    }
    ctx.putImageData(out, 0, 0);
    const t = new T.CanvasTexture(c);
    t.colorSpace = T.NoColorSpace;
    t.wrapS = t.wrapT = T.RepeatWrapping;
    t.anisotropy = 8;
    return t;
  }

  // ================================================================== 幾何工具
  function mesh(geo, mat, x = 0, y = 0, z = 0) {
    const m = new T.Mesh(geo, mat);
    m.position.set(x, y, z);
    m.castShadow = true; m.receiveShadow = true;
    return m;
  }
  /** 依面法線把 UV 換成世界尺寸（每公尺 s 次），木板、石磚的紋路才不會被拉長。 */
  function boxUV(geo, s = 1) {
    const p = geo.attributes.position, n = geo.attributes.normal, uv = geo.attributes.uv;
    for (let i = 0; i < p.count; i++) {
      const ax = Math.abs(n.getX(i)), ay = Math.abs(n.getY(i)), az = Math.abs(n.getZ(i));
      const x = p.getX(i), y = p.getY(i), z = p.getZ(i);
      if (ay >= ax && ay >= az) uv.setXY(i, x * s, z * s);
      else if (ax >= az) uv.setXY(i, z * s, y * s);
      else uv.setXY(i, x * s, y * s);
    }
    uv.needsUpdate = true;
    return geo;
  }
  function uvScale(geo, su, sv) {
    const uv = geo.attributes.uv;
    for (let i = 0; i < uv.count; i++) uv.setXY(i, uv.getX(i) * su, uv.getY(i) * sv);
    uv.needsUpdate = true;
    return geo;
  }
  /** 旋轉曲面：pts = [[半徑, y], ...]，sz 壓扁前後方向（身體的橫截面是橢圓）。 */
  function lathe(pts, segs = 32, sz = 1, uvRepeat) {
    const geo = new T.LatheGeometry(pts.map(([r, y]) => new T.Vector2(Math.max(r, 1e-4), y)), segs);
    geo.rotateY(-Math.PI / 2);                // 接縫轉到背後
    if (sz !== 1) geo.scale(1, 1, sz);
    if (uvRepeat) uvScale(geo, uvRepeat[0], uvRepeat[1]);
    geo.computeVertexNormals();
    return geo;
  }
  /** 有圓角的方塊（石磚、木箱、門板）。 */
  function rbox(w, h, d, r = 0.02, seg = 3) {
    const s = new T.Shape(), x = w / 2 - r, y = h / 2 - r;
    s.moveTo(-x, -h / 2); s.lineTo(x, -h / 2); s.quadraticCurveTo(w / 2, -h / 2, w / 2, -y); s.lineTo(w / 2, y);
    s.quadraticCurveTo(w / 2, h / 2, x, h / 2); s.lineTo(-x, h / 2); s.quadraticCurveTo(-w / 2, h / 2, -w / 2, y);
    s.lineTo(-w / 2, -y); s.quadraticCurveTo(-w / 2, -h / 2, -x, -h / 2);
    const geo = new T.ExtrudeGeometry(s, { depth: Math.max(1e-3, d - 2 * r), bevelEnabled: true, bevelThickness: r, bevelSize: r * 0.999, bevelSegments: seg, curveSegments: seg });
    geo.translate(0, 0, -(d - 2 * r) / 2);
    geo.computeVertexNormals();
    return geo;
  }
  /** 沿曲線的管子（眉毛、嘴唇、繩子、觸手）。radius 可以是函式 t→r。 */
  function tube(points, radius, segs = 24, radial = 8) {
    const curve = new T.CatmullRomCurve3(points.map(p => (p.isVector3 ? p : new T.Vector3(...p))));
    if (typeof radius !== "function") return new T.TubeGeometry(curve, segs, radius, radial, false);
    const geo = new T.TubeGeometry(curve, segs, 1, radial, false), pos = geo.attributes.position;
    const frames = curve.computeFrenetFrames(segs, false);
    for (let i = 0; i <= segs; i++) {
      const c = curve.getPointAt(i / segs), r = radius(i / segs);
      for (let j = 0; j <= radial; j++) {
        const k = i * (radial + 1) + j, v = new T.Vector3(pos.getX(k), pos.getY(k), pos.getZ(k)).sub(c);
        pos.setXYZ(k, c.x + v.x * r, c.y + v.y * r, c.z + v.z * r);
      }
    }
    geo.computeVertexNormals();
    return geo;
  }
  /** 用雜訊推動頂點（岩石、樹皮、殼）。 */
  function displace(geo, amp, freq = 2, seed = 1) {
    const p = geo.attributes.position, v = new T.Vector3();
    const n3 = (x, y, z) => F.noise2(x * freq + seed, z * freq - y * 0.7 * freq, seed) * 0.6 + F.noise2(y * freq * 2.1 + 3, x * freq * 2.1, seed + 9) * 0.4;
    const cache = new Map();
    for (let i = 0; i < p.count; i++) {
      v.set(p.getX(i), p.getY(i), p.getZ(i));
      const key = v.x.toFixed(4) + "," + v.y.toFixed(4) + "," + v.z.toFixed(4);
      let k = cache.get(key);
      if (k === undefined) { k = (n3(v.x, v.y, v.z) - 0.5) * amp; cache.set(key, k); }
      const l = v.length() || 1;
      p.setXYZ(i, v.x + v.x / l * k, v.y + v.y / l * k, v.z + v.z / l * k);
    }
    geo.computeVertexNormals();
    return geo;
  }
  function shadowAll(obj, cast = true) { obj.traverse(o => { if (o.isMesh) { o.castShadow = cast; o.receiveShadow = true; } }); return obj; }
  function glow(color, size, opacity) { const g = F.createGlow(color, size, opacity); g.castShadow = false; return g; }

  /** 一團會飄的光點（關主、遺跡、水晶）：additive 的 Points，userData.update 自己動。 */
  function sparkles(opts = {}) {
    const n = opts.count ?? 60, r = rng(opts.seed ?? 3), pos = new Float32Array(n * 3), seeds = [];
    for (let i = 0; i < n; i++) seeds.push([r() * Math.PI * 2, r() * (opts.radius ?? 1.5), r() * (opts.height ?? 2), 0.3 + r() * 0.8, r()]);
    const geo = new T.BufferGeometry();
    geo.setAttribute("position", new T.BufferAttribute(pos, 3));
    const m = new T.PointsMaterial({ color: opts.color ?? 0xffd27a, size: opts.size ?? 0.08, map: F.createGlow(0xffffff, 1, 1).material.map,
      transparent: true, opacity: opts.opacity ?? 0.9, depthWrite: false, blending: T.AdditiveBlending, sizeAttenuation: true });
    const pts = new T.Points(geo, m);
    pts.frustumCulled = false;
    const H = opts.height ?? 2, rise = opts.rise ?? 0.25, swirl = opts.swirl ?? 0.4;
    pts.userData.update = t => {
      for (let i = 0; i < n; i++) {
        const [a, rad, y0, sp, ph] = seeds[i];
        const y = (y0 + t * rise * sp) % H, ang = a + t * swirl * sp;
        const rr = rad * (opts.funnel ? (1 - y / H * 0.6) : 1);
        pos[i * 3] = Math.cos(ang) * rr; pos[i * 3 + 1] = y + Math.sin(t * 2 + ph * 6) * 0.05; pos[i * 3 + 2] = Math.sin(ang) * rr;
      }
      geo.attributes.position.needsUpdate = true;
    };
    return pts;
  }

  // ================================================================== 人物
  const SKINS = [0xf1c9a0, 0xe3b48d, 0xc68e62, 0xf6d7b8, 0x9a6a46, 0xd9a47a];
  const HAIRS = [0x2a1c12, 0x5a3a20, 0x151110, 0x8a5a2a, 0xb8865a, 0x6e6a66];
  let _skinNrm = null, _hairTex = null, _hairNrm = null, _strawTex = null;
  const irisTex = {};

  function skinMat(hex) {
    _skinNrm = _skinNrm || normalFromHeight(256, 256, (ctx, w, h) => {
      ctx.fillStyle = "#808080"; ctx.fillRect(0, 0, w, h);
      const r = rng(5);
      for (let i = 0; i < 2600; i++) { ctx.fillStyle = `rgba(0,0,0,${0.08 + r() * 0.1})`; ctx.fillRect(r() * w, r() * h, 1 + r(), 1 + r()); }
    }, 1.2);
    return phys(hex, { roughness: 0.52, normalMap: _skinNrm, normalScale: new T.Vector2(0.25, 0.25),
      sheen: 0.5, sheenRoughness: 0.5, sheenColor: new T.Color(0xff8f70), clearcoat: 0.08, clearcoatRoughness: 0.6 });
  }
  function hairMat(hex) {
    _hairTex = _hairTex || canvasTex(256, 256, (ctx, w, h) => {
      ctx.fillStyle = "#b8b8b8"; ctx.fillRect(0, 0, w, h);
      const r = rng(8);
      for (let i = 0; i < 900; i++) {
        const x = r() * w, l = 30 + r() * 90, c = 120 + r() * 135;
        ctx.strokeStyle = `rgba(${c},${c},${c},0.55)`; ctx.lineWidth = 0.6 + r();
        ctx.beginPath(); ctx.moveTo(x, r() * h); ctx.bezierCurveTo(x + (r() - 0.5) * 10, r() * h, x + (r() - 0.5) * 14, r() * h, x + (r() - 0.5) * 8, r() * h + l); ctx.stroke();
      }
    });
    _hairNrm = _hairNrm || normalFromHeight(256, 256, (ctx, w, h) => {
      ctx.fillStyle = "#808080"; ctx.fillRect(0, 0, w, h);
      const r = rng(9);
      for (let i = 0; i < 700; i++) { const x = r() * w, c = r() * 255; ctx.fillStyle = `rgb(${c},${c},${c})`; ctx.fillRect(x, 0, 1 + r() * 2, h); }
    }, 3);
    return phys(hex, { map: _hairTex, normalMap: _hairNrm, normalScale: new T.Vector2(0.6, 0.6), roughness: 0.45,
      sheen: 1, sheenRoughness: 0.35, sheenColor: new T.Color(hex).offsetHSL(0, 0, 0.25) });
  }
  function eyeIris(hex) {
    if (!irisTex[hex]) irisTex[hex] = canvasTex(64, 64, (ctx, w) => {
      const c = new T.Color(hex), g = ctx.createRadialGradient(w / 2, w / 2, 2, w / 2, w / 2, w / 2);
      g.addColorStop(0, "#050505"); g.addColorStop(0.3, "#050505"); g.addColorStop(0.34, "#" + c.clone().offsetHSL(0, 0, 0.15).getHexString());
      g.addColorStop(0.85, "#" + c.getHexString()); g.addColorStop(0.95, "#1a1410"); g.addColorStop(1, "#f4f0ea");
      ctx.fillStyle = "#f4f0ea"; ctx.fillRect(0, 0, w, w);
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(w / 2, w / 2, w / 2, 0, Math.PI * 2); ctx.fill();
      const r = rng(hex & 255);
      for (let i = 0; i < 40; i++) { const a = r() * Math.PI * 2; ctx.strokeStyle = "rgba(255,255,255,0.15)"; ctx.beginPath(); ctx.moveTo(w / 2 + Math.cos(a) * 11, w / 2 + Math.sin(a) * 11); ctx.lineTo(w / 2 + Math.cos(a) * 27, w / 2 + Math.sin(a) * 27); ctx.stroke(); }
    });
    return irisTex[hex];
  }
  function strawMat() {
    _strawTex = _strawTex || canvasTex(256, 256, (ctx, w, h) => {
      ctx.fillStyle = "#d8b66a"; ctx.fillRect(0, 0, w, h);
      const r = rng(4);
      for (let y = 0; y < h; y += 4) for (let x = 0; x < w; x += 8) {
        const c = 150 + r() * 90;
        ctx.fillStyle = `rgba(${c},${c * 0.8},${c * 0.45},0.7)`;
        ctx.fillRect(x + ((y / 4) % 2) * 4, y, 7, 3);
      }
    });
    return std(0xffffff, { map: _strawTex, roughness: 0.85 });
  }
  /** 布料：顏色＋布紋法線（Poly Haven 的布料貼圖只取法線與粗糙度，顏色自己給）。 */
  const fabric = (hex, name = "fabric_pattern_07", n = 0.7) => pbr(name, { color: hex, noMap: true, normal: n, roughness: 0.95, ao: 0.6 });
  const leather = (hex = 0x6a4428) => pbr("brown_leather", { color: hex, normal: 0.8, roughness: 0.8 });
  const wool = hex => pbr("wool_boucle", { color: hex, noMap: true, normal: 0.6, roughness: 1 });

  /** 頭：變形的球（下巴收窄往前）、眼睛（眼白、虹膜、眼皮）、鼻子、嘴唇、耳朵、眉毛、頭髮。 */
  function buildHead(o, r) {
    const head = new T.Group(), skin = o.skinMat, RAD = 0.118;
    const geo = new T.SphereGeometry(RAD, 48, 36), p = geo.attributes.position;
    for (let i = 0; i < p.count; i++) {
      let x = p.getX(i), y = p.getY(i), z = p.getZ(i);
      const low = smooth(0.0, -RAD, y);                 // 0（上半）→ 1（下巴）
      x *= 1 - low * 0.28; z *= 1 - low * 0.12;
      if (z > 0) z += low * 0.018 * smooth(0, RAD, z);   // 下巴往前
      if (y > 0) { x *= 1 + smooth(0, RAD, y) * 0.04; }
      if (z > 0.05 && Math.abs(y + 0.01) < 0.04) z -= 0.006 * (1 - Math.abs(x) / RAD);   // 眼窩
      p.setXYZ(i, x, y * 1.12, z * 1.02);
    }
    geo.computeVertexNormals();
    head.add(mesh(geo, skin));
    // 耳朵
    for (const s of [-1, 1]) {
      const ear = mesh(new T.SphereGeometry(0.03, 16, 12), skin, s * 0.112, 0.0, -0.005);
      ear.scale.set(0.35, 1, 0.65);
      head.add(ear);
    }
    // 鼻子
    const bridge = mesh(new T.SphereGeometry(0.02, 20, 14), skin, 0, -0.012, 0.106);
    bridge.scale.set(0.62, 1.45, 0.9);
    bridge.rotation.x = -0.35;
    head.add(bridge);
    head.add(mesh(new T.SphereGeometry(0.0145, 16, 12), skin, 0, -0.034, 0.117));
    for (const s of [-1, 1]) head.add(mesh(new T.SphereGeometry(0.0105, 12, 10), skin, s * 0.0125, -0.037, 0.108));
    // 眼睛
    const white = phys(0xf6f2ec, { roughness: 0.08, clearcoat: 1, clearcoatRoughness: 0.05 });
    const lids = [];
    for (const s of [-1, 1]) {
      const eye = new T.Group();
      eye.position.set(s * 0.041, 0.012, 0.09);
      const ball = mesh(new T.SphereGeometry(0.021, 24, 18), white);
      eye.add(ball);
      const iris = mesh(new T.CircleGeometry(0.0125, 24), new T.MeshPhysicalMaterial({ map: eyeIris(o.eyes), roughness: 0.1, clearcoat: 1 }), 0, 0, 0.0206);
      eye.add(iris);
      const lid = new T.Group();
      const upper = mesh(new T.SphereGeometry(0.0225, 24, 12, 0, Math.PI * 2, 0, Math.PI * 0.42), skin);
      upper.rotation.x = 0.55;
      lid.add(upper);
      const lower = mesh(new T.SphereGeometry(0.0223, 24, 10, 0, Math.PI * 2, Math.PI * 0.68, Math.PI * 0.32), skin);
      lower.rotation.x = -0.2;
      eye.add(lid, lower);
      lids.push(lid);
      head.add(eye);
      // 眉毛
      head.add(mesh(tube([[s * 0.018, 0.04, 0.112], [s * 0.04, 0.046, 0.11], [s * 0.062, 0.04, 0.098]], t => 0.0045 * (1 - Math.abs(t - 0.4) * 0.9), 12, 6), o.hairMat));
    }
    // 嘴唇
    const lip = phys(new T.Color(o.skin).lerp(new T.Color(0xb0504a), 0.45), { roughness: 0.35, clearcoat: 0.3 });
    head.add(mesh(tube([[-0.024, -0.062, 0.1], [-0.01, -0.058, 0.109], [0, -0.059, 0.111], [0.01, -0.058, 0.109], [0.024, -0.062, 0.1]], t => 0.0052 * Math.sin(Math.PI * (0.15 + t * 0.7)), 16, 8), lip));
    head.add(mesh(tube([[-0.02, -0.066, 0.1], [0, -0.069, 0.108], [0.02, -0.066, 0.1]], t => 0.006 * Math.sin(Math.PI * (0.1 + t * 0.8)), 12, 8), lip));
    // 頭髮（依 seed 不同髮型）
    const style = o.hairStyle ?? Math.floor(r() * 4);
    if (style !== 3 || !o.hat) {
      const cap = mesh(new T.SphereGeometry(RAD * 1.08, 40, 24, 0, Math.PI * 2, 0, Math.PI * 0.5), o.hairMat, 0, 0.012, -0.006);
      cap.scale.set(1.02, 1.14, 1.04);
      cap.rotation.x = -0.32;
      head.add(cap);
      // 後腦與兩側的頭髮：球面去掉前面的臉（SphereGeometry 的 phi = π/2 是 +z）
      const gap = Math.PI * 0.78;
      const back = mesh(new T.SphereGeometry(RAD * 1.06, 40, 24, Math.PI / 2 + gap / 2, Math.PI * 2 - gap, Math.PI * 0.2, Math.PI * (style === 1 ? 0.62 : 0.42)), o.hairMat, 0, 0.004, -0.012);
      back.scale.set(1.02, 1.12, 1.04);
      head.add(back);
      if (style === 1) {          // 長髮：垂到肩膀
        const fall = mesh(lathe([[0.11, 0.02], [0.125, -0.06], [0.12, -0.15], [0.09, -0.2], [0.0, -0.205]], 32, 0.78), o.hairMat, 0, 0, -0.03);
        fall.scale.set(1, 1, 1);
        head.add(fall);
      } else if (style === 2) {   // 髮髻
        head.add(mesh(new T.SphereGeometry(0.045, 20, 14), o.hairMat, 0, 0.1, -0.1));
      }
      // 瀏海
      head.add(mesh(tube([[-0.07, 0.085, 0.085], [-0.02, 0.07, 0.115], [0.03, 0.08, 0.108], [0.075, 0.09, 0.08]], t => 0.014 * Math.sin(Math.PI * (0.1 + t * 0.8)), 16, 8), o.hairMat));
    }
    if (o.beard) {
      const L = Math.PI * 0.85;
      const beard = mesh(new T.SphereGeometry(RAD * 1.02, 32, 20, Math.PI / 2 - L / 2, L, Math.PI * 0.6, Math.PI * 0.38), o.hairMat, 0, -0.005, 0.004);
      beard.scale.set(1.0, 1.15, 1.1);
      head.add(beard);
      head.add(mesh(tube([[-0.03, -0.05, 0.106], [0, -0.046, 0.116], [0.03, -0.05, 0.106]], t => 0.007 * Math.sin(Math.PI * (0.1 + t * 0.8)), 12, 6), o.hairMat));   // 八字鬍
    }
    head.userData.lids = lids;
    return head;
  }

  /** 手：手掌、四指併攏、拇指。 */
  function buildHand(skin, s) {
    const g = new T.Group();
    const palm = mesh(new T.SphereGeometry(0.036, 20, 14), skin, 0, -0.035, 0);
    palm.scale.set(0.75, 1.15, 0.42);
    g.add(palm);
    const fingers = mesh(new T.CapsuleGeometry(0.019, 0.04, 6, 12), skin, 0, -0.085, 0.006);
    fingers.scale.set(1.25, 1, 0.75);
    fingers.rotation.x = 0.25;
    g.add(fingers);
    const thumb = mesh(new T.CapsuleGeometry(0.011, 0.03, 6, 10), skin, -s * 0.024, -0.045, 0.018);
    thumb.rotation.set(0.5, 0, -s * 0.5);
    g.add(thumb);
    return g;
  }

  /**
   * 寫實人物（高約 1.46 公尺，臉朝 +z）。o：skin, hair, eyes, shirt, pants, outfit, hat, beard, seed。
   * 回傳 { root, parts }；root.userData.update(t) 做呼吸、眨眼、看四周，位置改變時自動走路。
   */
  function buildHuman(o) {
    const r = rng(o.seed ?? 3);
    const skinHex = o.skin ?? SKINS[Math.floor(r() * SKINS.length)];
    const hairHex = o.hair ?? HAIRS[Math.floor(r() * HAIRS.length)];
    const q = Object.assign({ skin: skinHex, eyes: [0x5a3a1e, 0x3a5a7a, 0x4a6a3a, 0x2a1a10][Math.floor(r() * 4)] }, o);
    q.skinMat = skinMat(skinHex);
    q.hairMat = hairMat(hairHex);
    const shirt = fabric(o.shirt ?? 0x5b6ee1), pants = fabric(o.pants ?? 0x3a3f4a, "denim_fabric", 0.9);
    const boots = leather(o.boots ?? 0x3e2818);
    const root = new T.Group(), body = new T.Group();
    root.add(body);

    // ---- 腿（髖關節 y=0.8；膝蓋往後彎＝rotation.x 正）
    const legs = [];
    for (const s of [-1, 1]) {
      const hip = new T.Group();
      hip.position.set(s * 0.086, 0.8, 0);
      const thigh = mesh(lathe([[0.072, 0.02], [0.078, -0.04], [0.07, -0.2], [0.056, -0.36], [0.05, -0.39]], 24, 0.95, [3, 2]), pants);
      hip.add(thigh);
      const knee = new T.Group();
      knee.position.y = -0.38;
      hip.add(knee);
      knee.add(mesh(lathe([[0.052, 0.02], [0.05, -0.08], [0.046, -0.18], [0.038, -0.3], [0.036, -0.33]], 24, 0.95, [3, 2]), pants));
      // 靴子
      const boot = new T.Group();
      boot.position.y = -0.33;
      knee.add(boot);
      boot.add(mesh(lathe([[0.046, 0.04], [0.047, -0.02], [0.05, -0.06], [0.0, -0.062]], 20, 1, [2, 1]), boots));
      const foot = mesh(new T.SphereGeometry(0.05, 24, 14, 0, Math.PI * 2, 0, Math.PI / 2), boots, 0, -0.068, 0.04);
      foot.scale.set(0.95, 0.75, 2.0);
      boot.add(foot);
      const sole = mesh(new T.CylinderGeometry(0.05, 0.05, 0.016, 24), leather(0x1e140c), 0, -0.068, 0.04);
      sole.scale.set(0.95, 1, 2.0);
      boot.add(sole);
      body.add(hip);
      legs.push({ hip, knee, s });
    }
    // ---- 骨盆、軀幹
    const torso = new T.Group();
    body.add(torso);
    torso.add(mesh(lathe([[0.0, 0.73], [0.12, 0.745], [0.155, 0.8], [0.158, 0.87], [0.15, 0.91]], 32, 0.68, [4, 1]), pants));
    const chest = new T.Group();
    chest.position.y = 0.9;
    torso.add(chest);
    const chestGeo = lathe([[0.148, 0.0], [0.142, 0.06], [0.158, 0.14], [0.172, 0.2], [0.168, 0.25], [0.13, 0.285], [0.07, 0.31], [0.0, 0.318]], 40, 0.64, [4, 1.5]);
    chest.add(mesh(chestGeo, shirt));
    // 腰帶
    const belt = mesh(new T.TorusGeometry(0.153, 0.016, 10, 48), leather(0x2a1a10), 0, 0.005, 0);
    belt.rotation.x = Math.PI / 2; belt.scale.set(1, 0.66, 1.3);
    chest.add(belt);
    const buckle = mesh(rbox(0.04, 0.032, 0.012, 0.004), BRASS(), 0, 0.005, 0.104);
    chest.add(buckle);
    // 脖子、頭
    const neck = mesh(lathe([[0.042, 0], [0.04, 0.06], [0.044, 0.1]], 20, 1), q.skinMat, 0, 0.29, 0.0);
    chest.add(neck);
    const headPivot = new T.Group();
    headPivot.position.set(0, 0.43, 0.008);
    chest.add(headPivot);
    const head = buildHead(q, r);
    headPivot.add(head);
    // 衣領／圍巾（隊伍顏色的提示）
    if (o.scarf !== false) {
      const sc = fabric(o.scarf ?? new T.Color(o.shirt ?? 0x5b6ee1).offsetHSL(0, 0.05, 0.18).getHex(), "wool_boucle", 0.8);
      const ring = mesh(new T.TorusGeometry(0.06, 0.026, 12, 32), sc, 0, 0.3, 0.0);
      ring.rotation.x = Math.PI / 2 + 0.25; ring.scale.set(1.1, 1, 1);
      chest.add(ring);
      chest.add(mesh(tube([[0.03, 0.29, 0.06], [0.045, 0.22, 0.1], [0.05, 0.12, 0.112]], t => 0.018 * (1 - t * 0.3), 12, 8), sc));
    }
    // ---- 手臂（肩膀 y=chest+0.25）
    const arms = [];
    for (const s of [-1, 1]) {
      const delt = mesh(new T.SphereGeometry(0.052, 24, 18), shirt, s * 0.158, 0.228, 0);
      delt.scale.set(1, 0.85, 0.85);
      chest.add(delt);
      const sh = new T.Group();
      sh.position.set(s * 0.18, 0.24, 0);
      sh.rotation.z = s * 0.1;
      const upper = mesh(lathe([[0.052, 0.01], [0.054, -0.06], [0.046, -0.2], [0.042, -0.27], [0.04, -0.28]], 20, 0.95, [3, 2]), shirt);
      sh.add(upper);
      const elbow = new T.Group();
      elbow.position.y = -0.27;
      sh.add(elbow);
      elbow.add(mesh(lathe([[0.042, 0.02], [0.043, -0.05], [0.036, -0.17], [0.03, -0.24], [0.028, -0.245]], 20, 0.9, [3, 2]), o.sleeves === "short" ? q.skinMat : shirt));
      const cuff = mesh(new T.TorusGeometry(0.031, 0.008, 8, 20), shirt, 0, -0.235, 0);
      cuff.rotation.x = Math.PI / 2;
      elbow.add(cuff);
      const hand = buildHand(q.skinMat, s);
      hand.position.y = -0.245;
      elbow.add(hand);
      chest.add(sh);
      arms.push({ sh, elbow, hand, s });
    }
    const parts = { root, body, torso, chest, headPivot, head, legs, arms, q, r, shirt, pants };
    return parts;
  }

  // ---------------------------------------------------------------- 服裝與配件
  function tricorn(color = 0x1d1a1e) {
    const g = new T.Group(), felt = wool(color);
    const geo = lathe([[0.0, 0.0], [0.1, 0.0], [0.2, 0.005], [0.215, 0.012]], 48, 1), p = geo.attributes.position;
    for (let i = 0; i < p.count; i++) {      // 三邊往上翻、三個角朝外
      const x = p.getX(i), z = p.getZ(i), rr = Math.hypot(x, z), a = Math.atan2(z, x) + Math.PI / 2;
      const up = smooth(0.1, 0.2, rr) * 0.085 * (0.5 - 0.5 * Math.cos(3 * a));
      p.setY(i, p.getY(i) + up);
    }
    geo.computeVertexNormals();
    const brim = mesh(geo, felt);
    brim.material = felt.clone(); brim.material.side = T.DoubleSide;
    g.add(brim);
    g.add(mesh(lathe([[0.115, 0], [0.112, 0.06], [0.095, 0.1], [0.05, 0.118], [0, 0.12]], 32, 1), felt));
    const trim = GOLD();
    const edge = mesh(new T.TorusGeometry(0.212, 0.005, 6, 96), trim, 0, 0.012, 0);
    edge.rotation.x = Math.PI / 2;
    const ep = edge.geometry.attributes.position;
    for (let i = 0; i < ep.count; i++) {
      const x = ep.getX(i), yy = ep.getY(i), a = Math.atan2(yy, x) + Math.PI / 2;
      ep.setZ(i, ep.getZ(i) - 0.085 * (0.5 - 0.5 * Math.cos(3 * a)));
    }
    edge.geometry.computeVertexNormals();
    g.add(edge);
    const skull = mesh(new T.SphereGeometry(0.022, 16, 12), std(0xf2eee4, { roughness: 0.4 }), 0, 0.07, 0.17);
    g.add(skull);
    return g;
  }
  function strawHat() {
    const g = new T.Group(), m = strawMat();
    g.add(mesh(lathe([[0, 0.002], [0.24, 0], [0.255, -0.018]], 48, 1, [6, 1]), m));
    g.add(mesh(lathe([[0.11, 0], [0.105, 0.07], [0.08, 0.1], [0, 0.105]], 40, 1, [5, 1]), m));
    const band = mesh(new T.TorusGeometry(0.108, 0.01, 8, 40), fabric(0x8a2a22), 0, 0.02, 0);
    band.rotation.x = Math.PI / 2;
    g.add(band);
    g.children[0].material = m.clone(); g.children[0].material.side = T.DoubleSide;
    return g;
  }
  function wizardHat(color) {
    const g = new T.Group(), m = wool(color);
    const brim = mesh(lathe([[0, 0], [0.2, -0.005], [0.21, -0.012]], 40, 1), m.clone());
    brim.material.side = T.DoubleSide;
    g.add(brim);
    const cone = new T.ConeGeometry(0.115, 0.36, 40, 12, true), p = cone.attributes.position;
    for (let i = 0; i < p.count; i++) { const y = p.getY(i) + 0.18, k = y / 0.36; p.setZ(i, p.getZ(i) - k * k * 0.12); p.setY(i, y - k * k * k * 0.05); }
    cone.computeVertexNormals();
    const c = mesh(cone, m.clone());
    c.material.side = T.DoubleSide;
    g.add(c);
    const band = mesh(new T.TorusGeometry(0.11, 0.012, 8, 40), GOLD(), 0, 0.015, 0);
    band.rotation.x = Math.PI / 2;
    g.add(band);
    return g;
  }
  function turban(color) {
    const g = new T.Group(), m = fabric(color, "wool_boucle", 0.8);
    for (let i = 0; i < 4; i++) {
      const t = mesh(new T.TorusGeometry(0.105 - i * 0.012, 0.03, 12, 40), m, 0, 0.02 + i * 0.026, -0.01);
      t.rotation.x = Math.PI / 2 + (i % 2 ? 0.12 : -0.08);
      g.add(t);
    }
    g.add(mesh(new T.SphereGeometry(0.09, 24, 16, 0, Math.PI * 2, 0, Math.PI / 2), m, 0, 0.05, -0.01));
    g.add(mesh(new T.SphereGeometry(0.016, 12, 10), phys(0x2a8a5a, { roughness: 0.05, clearcoat: 1, metalness: 0.2 }), 0, 0.06, 0.11));
    return g;
  }
  /** 長外套或長袍的下擺：從腰往下展開的旋轉曲面（前面開口）。 */
  function skirt(material, top, bottom, rTop, rBottom, open = 0.5) {
    const len = top - bottom;
    const geo = new T.LatheGeometry([[rTop, 0], [rTop * 1.05, -len * 0.3], [rBottom, -len]].map(([a, b]) => new T.Vector2(a, b)), 40, open / 2, Math.PI * 2 - open);
    geo.rotateY(Math.PI / 2);
    geo.scale(1, 1, 0.72);
    uvScale(geo, 4, 2);
    geo.computeVertexNormals();
    const m = mesh(geo, material, 0, top, 0);
    m.material = material.clone(); m.material.side = T.DoubleSide;
    return m;
  }

  /** 依 outfit 加上帽子、外套、道具。 */
  function dress(P, o) {
    const { headPivot, chest, arms, q } = P, outfit = o.outfit || "player";
    const headTop = (obj, y = 0.1, z = -0.004, tilt = -0.08) => { obj.position.set(0, y, z); obj.rotation.x = tilt; headPivot.add(obj); return obj; };
    if (outfit === "pirate" || o.hat === "pirate") {
      headTop(tricorn(), 0.098);
      const patch = mesh(new T.CylinderGeometry(0.022, 0.022, 0.006, 20), leather(0x111111), 0.041, 0.012, 0.112);
      patch.rotation.x = Math.PI / 2;
      headPivot.add(patch);
      const strap = mesh(new T.TorusGeometry(0.121, 0.003, 6, 64), leather(0x111111), 0, 0.03, 0.0);
      strap.rotation.set(0.3, 0, 0.55);
      headPivot.add(strap);
      const coat = fabric(o.coat ?? 0x5a1a1e, "wool_boucle", 0.7);
      chest.add(skirt(coat, 0.02, -0.5, 0.162, 0.25, 0.45));
      for (let i = 0; i < 4; i++) chest.add(mesh(new T.SphereGeometry(0.009, 12, 10), GOLD(), 0.04, 0.03 + i * 0.05, 0.11));
    }
    if (outfit === "farmer") headTop(strawHat(), 0.08, -0.004, -0.1);
    if (outfit === "fisher") {
      const hat = slot(() => R("fishermans_hat", { width: 0.3 }), wizardHat(0xd8b030));
      headTop(hat, 0.07, -0.004, -0.12);
      const rod = new T.Group();
      rod.add(mesh(tube([[0, -0.1, 0], [0, 0.6, 0.15], [0, 1.25, 0.55]], t => 0.012 * (1 - t * 0.7), 24, 8), pbr("old_planks_02", { color: 0xa07a4a, normal: 0.4 })));
      const line = mesh(tube([[0, 1.25, 0.55], [0, 0.9, 0.85], [0, 0.4, 0.95]], 0.0015, 16, 4), std(0xeeeeee));
      rod.add(line);
      rod.add(mesh(new T.SphereGeometry(0.03, 16, 12), phys(0xe0453a, { clearcoat: 1, roughness: 0.2 }), 0, 0.4, 0.95));
      arms[1].hand.add(rod);
      rod.position.set(0, -0.06, 0.03);
      rod.rotation.x = -0.2;
      P.prop = rod;
    }
    if (outfit === "merchant") {
      headTop(turban(o.turban ?? 0xd9a640), 0.065, -0.004, -0.05);
      const pack = new T.Group();
      pack.position.set(0, 0.12, -0.17);
      pack.add(mesh(rbox(0.3, 0.36, 0.16, 0.03), leather(0x7a5232)));
      pack.add(mesh(rbox(0.31, 0.08, 0.17, 0.02), leather(0x5a3d22), 0, 0.15, 0.002));
      const roll = mesh(new T.CylinderGeometry(0.06, 0.06, 0.38, 24), fabric(0xb03a2e, "wool_boucle"), 0, 0.24, 0);
      roll.rotation.z = Math.PI / 2;
      pack.add(roll);
      for (const s of [-1, 1]) chest.add(mesh(tube([[s * 0.09, 0.27, 0.07], [s * 0.12, 0.15, 0.1], [s * 0.12, 0.02, 0.1]], 0.012, 12, 6), leather(0x3a2414)));
      chest.add(pack);
    }
    if (outfit === "scholar") {
      headTop(wizardHat(o.shirt ?? 0x4a3070), 0.085, -0.004, -0.08);
      const robe = fabric(o.shirt ?? 0x4a3070, "wool_boucle", 0.7);
      chest.add(skirt(robe, 0.02, -0.86, 0.16, 0.3, 0.0));
      const glasses = new T.Group();
      for (const s of [-1, 1]) {
        const lens = mesh(new T.TorusGeometry(0.019, 0.0025, 8, 24), GOLD(), s * 0.041, 0.012, 0.118);
        glasses.add(lens);
        glasses.add(mesh(new T.CircleGeometry(0.018, 20), phys(0xffffff, { transmission: 1, roughness: 0, transparent: true, opacity: 0.25 }), s * 0.041, 0.012, 0.117));
      }
      glasses.add(mesh(tube([[-0.022, 0.016, 0.12], [0, 0.022, 0.123], [0.022, 0.016, 0.12]], 0.002, 8, 4), GOLD()));
      headPivot.add(glasses);
      const book = new T.Group();
      book.add(mesh(rbox(0.2, 0.03, 0.15, 0.006), leather(0x8a2a22)));
      book.add(mesh(new T.BoxGeometry(0.19, 0.022, 0.14), std(0xf0e6cc, { roughness: 0.9 }), 0.004, 0, 0));
      book.position.set(0, -0.11, 0.06);
      book.rotation.set(-0.9, 0, 0.1);
      arms[1].hand.add(book);
      arms[1].sh.rotation.set(-0.45, 0, 0.12); arms[1].elbow.rotation.x = -1.1;
      P.pose = true;
    }
  }

  /**
   * 取代 createAvatar：寫實人物。保留原本的介面：userData.setActive(bool)（頭上的光環）、名字標籤（y=1.85）、ghost（空位的人影）。
   * 額外的 opts.outfit：player（預設，衣服是 color）／pirate（AI 船長）／farmer／fisher／merchant／scholar。
   */
  function human(opts = {}) {
    const color = new T.Color(opts.color ?? 0x5b6ee1).getHex(), seed = opts.seed ?? 3, outfit = opts.hat === "pirate" ? "pirate" : (opts.outfit || "player");
    const r = rng(seed * 7 + 1);
    const pantsHex = outfit === "fisher" ? 0x2f3a4a : outfit === "farmer" ? 0x4a5a7a : [0x3a3f4a, 0x4a3a2a, 0x2e3440, 0x5a4a36][Math.floor(r() * 4)];
    const P = buildHuman({
      seed, shirt: color, pants: pantsHex, beard: opts.beard ?? (outfit === "pirate" || (outfit !== "player" && r() < 0.35)),
      outfit, hat: opts.hat, sleeves: outfit === "farmer" ? "short" : null,
      hairStyle: outfit === "pirate" ? 0 : undefined, scarf: outfit === "scholar" || outfit === "pirate" ? false : undefined,
    });
    dress(P, Object.assign({}, opts, { outfit, shirt: color }));
    const g = P.root;
    if (opts.ghost) {
      const gm = new T.MeshStandardMaterial({ color: 0xdddddd, transparent: true, opacity: 0.35, depthWrite: false, roughness: 0.6 });
      g.traverse(o => { if (o.isMesh) { o.material = gm; o.castShadow = false; } });
    }
    const ring = new T.Mesh(new T.TorusGeometry(0.26, 0.022, 10, 48), new T.MeshBasicMaterial({ color: 0xffd77a, transparent: true, opacity: 0, toneMapped: false }));
    ring.rotation.x = Math.PI / 2;
    ring.position.y = 1.62;
    g.add(ring);
    if (opts.name) {
      const sp = new T.Sprite(new T.SpriteMaterial({ map: F.labelTexture(opts.name), transparent: true, depthWrite: false }));
      sp.scale.set(1.6, 0.4, 1);
      sp.position.y = 1.9;
      g.add(sp);
    }
    // ---- 動畫：呼吸、眨眼、看四周；位置改變時走路
    const { legs, arms, chest, headPivot, body, head } = P, ph = r() * 6, lids = head.userData.lids;
    const last = new T.Vector3(), now = new T.Vector3();
    let prevT = null, speed = 0, phase = 0, active = false, blinkAt = 2 + r() * 3, blinkStart = -9, started = false;
    g.userData.setActive = v => { active = v; };
    g.userData.update = t => {
      const dt = prevT == null ? 0 : Math.min(0.1, Math.max(0, t - prevT));
      prevT = t;
      g.getWorldPosition(now);
      if (started && dt > 0) {
        const v = Math.hypot(now.x - last.x, now.z - last.z) / dt;
        speed += (Math.min(v, 6) - speed) * Math.min(1, dt * 8);
      }
      started = true;
      last.copy(now);
      const w = smooth(0.15, 1.2, speed);
      phase += dt * (3 + speed * 2.6);
      const sw = Math.sin(phase);
      legs.forEach(L => {
        const k = L.s < 0 ? sw : -sw;
        L.hip.rotation.x = -k * 0.55 * w;
        L.knee.rotation.x = Math.max(0, Math.sin(phase + (L.s < 0 ? 0 : Math.PI) - 1.2)) * 0.95 * w;
      });
      if (!P.pose) arms.forEach(A => {
        const k = A.s < 0 ? -sw : sw;
        A.sh.rotation.x = -k * 0.45 * w + Math.sin(t * 1.3 + ph) * 0.02;
        A.elbow.rotation.x = -0.12 - w * 0.35;
      });
      else arms[0].sh.rotation.x = -sw * 0.3 * w;
      body.position.y = Math.abs(Math.cos(phase)) * 0.028 * w - 0.012 * w;
      body.rotation.x = 0.06 * w;
      const breathe = 1 + Math.sin(t * 2 + ph) * 0.012;
      chest.scale.set(breathe, 1, breathe);
      headPivot.rotation.y = Math.sin(t * 0.45 + ph) * 0.22 * (1 - w);
      headPivot.rotation.x = Math.sin(t * 0.3 + ph * 2) * 0.05;
      if (t > blinkAt) { blinkStart = t; blinkAt = t + 2.5 + r() * 3.5; }
      const closed = Math.max(0, 1 - Math.abs(t - blinkStart - 0.07) * 14);
      lids.forEach(l => { l.rotation.x = closed * 0.9; });
      ring.material.opacity += ((active ? 0.9 : 0) - ring.material.opacity) * 0.1;
      ring.rotation.z = t * 2;
      if (P.prop) P.prop.rotation.z = Math.sin(t * 0.8 + ph) * 0.05;
    };
    if (opts.ghost) g.traverse(o => { if (o.isMesh) o.castShadow = false; });
    return g;
  }

  Object.assign(HQ, {
    wanted, pbr, ptex, ptexRep: (...a) => ptexRep(...a), skinMat, hairMat, eyeIris, buildHead, buildHand, rng, lerp, clamp, smooth, std, phys, fabric, leather, wool, GOLD, IRON, BRASS, canvasTex, normalFromHeight,
    mesh, boxUV, uvScale, lathe, rbox, tube, displace, shadowAll, glow, sparkles, R, slot,
    human, buildHuman, dress, tricorn, strawHat, wizardHat, turban, skirt,
  });

  // ================================================================== 取代 FEYN.create*（畫質低時用原本的）
  function override(name, fn) {
    ORIG[name] = F[name];
    F[name] = function () { return wanted() ? fn.apply(null, arguments) : ORIG[name].apply(null, arguments); };
  }
  HQ.override = override;
  HQ.orig = ORIG;
  override("createAvatar", human);

  // ================================================================== 共用材質、UV
  const WOOD = (o = {}) => pbr("brown_planks_03", o);
  const OLDWOOD = (o = {}) => pbr("old_planks_02", o);
  const STONE = (o = {}) => pbr("stone_wall_04", o);
  const BRICK = (o = {}) => pbr("castle_brick_01", o);
  const PLASTER = (o = {}) => pbr("plastered_wall_02", o);
  const DARKIRON = () => pbr("rusty_metal_02", { color: 0x2c2e33, noMap: true, metal: 1, roughness: 0.75, normal: 0.6 });
  function uvShift(geo, du, dv) {
    const uv = geo.attributes.uv;
    for (let i = 0; i < uv.count; i++) uv.setXY(i, uv.getX(i) + du, uv.getY(i) + dv);
    uv.needsUpdate = true;
    return geo;
  }
  function uvSwap(geo, su = 1, sv = 1) {
    const uv = geo.attributes.uv;
    for (let i = 0; i < uv.count; i++) { const u = uv.getX(i), v = uv.getY(i); uv.setXY(i, v * su, u * sv); }
    uv.needsUpdate = true;
    return geo;
  }
  /** 平面幾何（Shape、Plane）的 UV 換成包圍盒 0–1。 */
  function planarUV(geo, ax = "x", ay = "y") {
    geo.computeBoundingBox();
    const b = geo.boundingBox, p = geo.attributes.position, uv = geo.attributes.uv;
    const get = (i, a) => (a === "x" ? p.getX(i) : a === "y" ? p.getY(i) : p.getZ(i));
    for (let i = 0; i < p.count; i++) uv.setXY(i, (get(i, ax) - b.min[ax]) / (b.max[ax] - b.min[ax] || 1), (get(i, ay) - b.min[ay]) / (b.max[ay] - b.min[ay] || 1));
    uv.needsUpdate = true;
    return geo;
  }
  /** 布料：法線用 fabric_pattern_07（重複 rep 次），顏色用 map 或 color。 */
  function clothMat(o = {}) {
    const n = ptexRep("fabric_pattern_07", "nor", o.rep ?? 6);
    return new T.MeshPhysicalMaterial({ color: o.color ?? 0xffffff, map: o.map || null, normalMap: n, normalScale: new T.Vector2(0.6, 0.6),
      roughness: 0.92, sheen: 0.6, sheenRoughness: 0.8, sheenColor: new T.Color(0xffffff), side: T.DoubleSide,
      transparent: !!o.alpha, alphaTest: o.alpha ? 0.5 : 0 });
  }
  /** 會飄的布。預設左緣（x=0）綁在旗桿上往 +x 飄；hang=true 是上緣掛著往下垂；taper 讓尾端變尖（三角旗）。 */
  function cloth(w, h, material, o = {}) {
    const geo = new T.PlaneGeometry(w, h, o.sx ?? 24, o.sy ?? 14);
    if (o.hang) geo.translate(0, -h / 2, 0); else geo.translate(w / 2, 0, 0);
    if (o.taper) { const p = geo.attributes.position; for (let i = 0; i < p.count; i++) p.setY(i, p.getY(i) * (1 - (p.getX(i) / w) * o.taper)); }
    const base = geo.attributes.position.array.slice();
    const m = new T.Mesh(geo, material);
    m.castShadow = true;
    const ph = o.phase ?? Math.random() * 6, amp = o.amp ?? 0.06, sp = o.speed ?? 5;
    m.userData.update = t => {
      const p = geo.attributes.position;
      for (let i = 0; i < p.count; i++) {
        const x = base[i * 3], y = base[i * 3 + 1];
        if (o.hang) {
          const k = -y / h;
          p.setZ(i, (Math.sin(t * sp * 0.5 + ph - y * 3 + x * 2) * 0.7 + Math.sin(t * sp * 0.9 + x * 5 + ph) * 0.3) * amp * k);
          p.setX(i, x + Math.sin(t * sp * 0.4 + ph) * amp * 0.4 * k);
        } else {
          const k = x / w;
          p.setZ(i, (Math.sin(x / w * 7 - t * sp + ph + y * 1.5) + 0.35 * Math.sin(x / w * 13 - t * sp * 1.7 + y * 4)) * amp * k);
          p.setY(i, y - k * k * 0.06 * h);
        }
      }
      p.needsUpdate = true;
      geo.computeVertexNormals();
    };
    return m;
  }
  /** 木桿（有木紋）。 */
  function pole(r0, r1, h, material) {
    const geo = new T.CylinderGeometry(r1, r0, h, 14, 1);
    geo.translate(0, h / 2, 0);
    uvSwap(geo, 1, 1.5);
    return mesh(geo, material || OLDWOOD({ color: 0x9a8064 }));
  }
  /** 麻繩材質：斜紋。 */
  let _rope = null;
  function ropeMat() {
    if (_rope) return _rope;
    const nmap = normalFromHeight(64, 64, (c, w, h) => {
      c.fillStyle = "#000"; c.fillRect(0, 0, w, h);
      for (let i = -4; i < 8; i++) {
        const g = c.createLinearGradient(i * 16, 0, i * 16 + 16, 0);
        g.addColorStop(0, "#111"); g.addColorStop(0.5, "#fff"); g.addColorStop(1, "#111");
        c.save(); c.transform(1, 0, -0.6, 1, 0, 0); c.fillStyle = g; c.fillRect(i * 16, 0, 16, h); c.restore();
      }
    }, 3);
    return (_rope = new T.MeshStandardMaterial({ color: 0xb49a6c, roughness: 0.95, normalMap: nmap }));
  }
  function rope(points, r = 0.015) {
    const geo = tube(points, r, Math.max(8, points.length * 6), 6);
    let len = 0;
    for (let i = 1; i < points.length; i++) len += new T.Vector3(...points[i]).distanceTo(new T.Vector3(...points[i - 1]));
    uvScale(geo, len / (r * 6), 1);
    return mesh(geo, ropeMat());
  }
  /** 兩點之間下垂的繩子。 */
  function sagRope(a, b, sag = 0.12, r = 0.015) {
    const pts = [];
    for (let i = 0; i <= 8; i++) {
      const k = i / 8;
      pts.push([lerp(a[0], b[0], k), lerp(a[1], b[1], k) - Math.sin(k * Math.PI) * sag, lerp(a[2], b[2], k)]);
    }
    return rope(pts, r);
  }
  /** 會閃的火光：發光核心＋光暈。 */
  function flame(size = 0.06, color = 0xffc46b) {
    const g = new T.Group();
    const core = new T.Mesh(new T.SphereGeometry(size, 12, 10), new T.MeshBasicMaterial({ color: 0xfff0c0, toneMapped: false }));
    core.scale.y = 1.5;
    g.add(core);
    const gl = glow(color, size * 22, 0.7);
    g.add(gl);
    const ph = Math.random() * 6;
    g.userData.update = t => {
      const k = 1 + Math.sin(t * 9 + ph) * 0.08 + Math.sin(t * 17 + ph * 2) * 0.05;
      core.scale.set(k, 1.5 * k, k);
      gl.material.opacity = 0.62 * k;
    };
    return g;
  }

  // ================================================================== 帆船
  /** 模型最高的頂點（桅杆頂），用模型自己的座標（含縮放）。 */
  function topPoint(obj) {
    obj.updateMatrixWorld(true);
    const v = new T.Vector3();
    let best = null;
    obj.traverse(o => {
      if (!o.isMesh) return;
      const p = o.geometry.attributes.position;
      for (let i = 0; i < p.count; i++) { v.fromBufferAttribute(p, i).applyMatrix4(o.matrixWorld); if (!best || v.y > best.y) best = v.clone(); }
    });
    return best || new T.Vector3();
  }
  function boat(opts = {}) {
    const g = new T.Group(), L = opts.length ?? 2.6, color = new T.Color(opts.color ?? 0xc0392b);
    const pennant = cloth(L * 0.3, L * 0.05, clothMat({ color, rep: 2 }), { amp: L * 0.025, taper: 0.9, sx: 16, sy: 4 });
    const ship = slot(() => {
      const m = R("dutch_ship_medium", { width: L });
      if (!m) return null;
      m.position.y = -L * 0.06;
      const top = topPoint(m);
      pennant.position.set(top.x, top.y - L * 0.035, top.z);
      return m;
    }, ORIG.createBoat({ y: 0, color: opts.color }));
    if (!pennant.position.y) pennant.position.set(0.1 * L / 2.2, 2.25 * L / 2.2, 0);
    g.add(ship, pennant);
    const ph = Math.random() * 6, baseY = opts.y ?? 0;
    g.userData.update = t => {
      g.position.y = baseY + Math.sin(t * 1.5 + ph) * 0.06;
      g.rotation.x = Math.sin(t * 1.1 + ph) * 0.04;
      g.rotation.z = Math.sin(t * 0.9 + ph) * 0.03;
    };
    return g;
  }

  /** 海戰的戰艦：荷蘭大帆船＋兩舷大砲、隊伍顏色的帆與旗。o = { sail, flag, scale, gunX, gunY }。
   *  回傳 { obj, flag }；flag 是會飄的隊旗（naval.js 會轉它）。 */
  function warship(o = {}) {
    const S = o.scale ?? 3.2, L = 2.4 * S, g = new T.Group();
    const sail = new T.Color(o.sail ?? 0xffffff);
    const tint = m => {
      m.traverse(x => {
        if (!x.isMesh) return;
        x.material = [].concat(x.material).map(mt => {
          if (!/sail|cloth|fabric|flag/i.test(mt.name || "")) return mt;
          const c = mt.clone();
          c.color = new T.Color(0xffffff).lerp(sail, 0.8);
          return c;
        });
        if (x.material.length === 1) x.material = x.material[0];
      });
      return m;
    };
    const flag = cloth(1.6, 0.95, clothMat({ color: o.flag ?? 0xffffff, rep: 4 }), { amp: 0.12, sx: 20, sy: 10 });
    flag.position.set(0.1 * S + 0.05, 2.5 * S, 0);
    g.add(flag);
    const ship = slot(() => {
      const m = R("dutch_ship_large_01", { width: L });
      if (!m) return null;
      m.position.y = -L * 0.07;
      const top = topPoint(m);               // 隊旗掛在主桅頂端
      flag.position.set(top.x, top.y - 0.55, top.z);
      return tint(m);
    }, (() => { const b = ORIG.createBoat({ y: 0 }); b.scale.setScalar(S); return b; })());
    g.add(ship);
    for (const side of [1, -1]) for (const x of o.gunX || []) {
      const gun = slot(() => {
        const m = R("cannon_01", { width: 0.2 * S });
        if (m) m.rotation.y = side > 0 ? 0 : Math.PI;
        return m;
      }, new T.Mesh(new T.CylinderGeometry(0.07 * S, 0.09 * S, 0.42 * S, 12).rotateX(Math.PI / 2), DARKIRON()));
      gun.position.set(x * S, (o.gunY ?? 0.48) * S - 0.2 * S, side * 0.25 * S);   // 砲架藏在船殼裡、只露出砲口
      g.add(gun);
    }

    return { obj: g, flag };
  }

  // ================================================================== 碼頭、燈柱
  function lanternPost(opts = {}) {
    const g = new T.Group(), H = opts.height ?? 1.1, iron = DARKIRON();
    const post = mesh(lathe([[0.11, 0], [0.11, 0.05], [0.085, 0.075], [0.075, 0.14], [0.06, 0.17], [0.05, 0.3], [0.042, H - 0.08],
      [0.06, H - 0.06], [0.06, H - 0.02], [0.09, H], [0.09, H + 0.012], [0.001, H + 0.012]], 24), iron);
    g.add(post);
    for (const y of [0.22, H * 0.55]) { const ring = mesh(new T.TorusGeometry(0.052, 0.012, 8, 24), iron, 0, y, 0); ring.rotation.x = Math.PI / 2; g.add(ring); }
    const LH = 0.36;
    const fallback = new T.Group();
    {
      const frame = DARKIRON(), glass = phys(0xfff3d6, { transparent: true, opacity: 0.35, roughness: 0.1, emissive: 0xffb35c, emissiveIntensity: 0.6 });
      fallback.add(mesh(new T.CylinderGeometry(0.11, 0.11, 0.02, 8), frame, 0, 0.01, 0));
      fallback.add(mesh(new T.CylinderGeometry(0.1, 0.1, 0.24, 8, 1, true), glass, 0, 0.14, 0));
      fallback.add(mesh(new T.ConeGeometry(0.15, 0.1, 8), frame, 0, 0.31, 0));
    }
    const lamp = slot(() => R("wooden_lantern_01", { height: LH }), fallback);
    lamp.position.y = H + 0.012;
    g.add(lamp);
    const fl = flame(0.028);
    fl.position.y = H + 0.012 + LH * 0.42;
    g.add(fl);
    shadowAll(g);
    fl.traverse(o => { o.castShadow = false; });
    return g;
  }

  function dock(opts = {}) {
    const g = new T.Group(), L = opts.length ?? 3.2, Wd = 1.1, deckY = 0.5, r = rng(opts.seed ?? 4);
    const plank = OLDWOOD({ normal: 1.3 }), dark = OLDWOOD({ color: 0x7a6650 });
    const n = Math.round(L / 0.3);
    for (let i = 0; i < n; i++) {
      const w = 0.27 + r() * 0.02, d = Wd + (r() - 0.5) * 0.1;
      const geo = uvShift(boxUV(new T.BoxGeometry(w, 0.055, d), 0.9), r(), r());
      const p = mesh(geo, plank, i * 0.3 + 0.15, deckY + (r() - 0.5) * 0.012, (r() - 0.5) * 0.04);
      p.rotation.y = (r() - 0.5) * 0.04;
      p.rotation.x = (r() - 0.5) * 0.025;
      g.add(p);
    }
    for (const s of [-1, 1]) g.add(mesh(boxUV(new T.BoxGeometry(L, 0.12, 0.1), 0.9), dark, L / 2, deckY - 0.088, s * 0.42));
    const posts = [];
    for (let i = 0; i <= Math.floor(L); i++) for (const s of [-1, 1]) {
      const x = Math.min(i * 1.0 + 0.08, L - 0.08), top = deckY + 0.28 + r() * 0.05;
      const p = pole(0.075, 0.068, top + 0.9, dark);
      p.position.set(x, -0.9, s * 0.55);
      g.add(p);
      g.add(mesh(new T.CylinderGeometry(0.076, 0.076, 0.03, 14), DARKIRON(), x, top - 0.12, s * 0.55));
      posts.push([x, top - 0.05, s * 0.55]);
    }
    for (let i = 0; i + 2 < posts.length; i++) if (posts[i][2] === posts[i + 2][2]) {
      const a = posts[i], b = posts[i + 2];
      g.add(sagRope([a[0], a[1], a[2]], [b[0], b[1], b[2]], 0.1, 0.014));
    }
    // 繩圈與小桶
    const coil = new T.Group();
    for (let k = 0; k < 4; k++) { const t = mesh(new T.TorusGeometry(0.13 - k * 0.012, 0.018, 8, 28), ropeMat(), 0, 0.018 + k * 0.03, 0); t.rotation.x = Math.PI / 2; coil.add(t); }
    coil.position.set(L * 0.35, deckY + 0.03, -0.3);
    g.add(coil);
    const bucket = slot(() => R("wooden_bucket_01", { height: 0.26 }), null);
    bucket.position.set(L * 0.62, deckY + 0.028, -0.32);
    g.add(bucket);
    shadowAll(g);
    const lantern = lanternPost({ height: 0.9 });
    lantern.position.set(L - 0.2, deckY + 0.03, 0.42);
    g.add(lantern);
    return g;
  }

  // ================================================================== 箱子、酒桶、酒杯、旗子
  /** 木箱：倒角的木框、三片內凹木板、斜撐、鐵包角與鉚釘。原點在中心（和低多邊形版一樣）。 */
  function crate(size = 0.6, seed = 1) {
    const g = new T.Group(), r = rng(seed), s = size, t = s * 0.13, o = s / 2 - t / 2;
    const tone = 0.85 + r() * 0.25;
    const board = OLDWOOD({ color: new T.Color(0xe0b080).multiplyScalar(tone).getHex(), normal: 1.2 });
    const frame = OLDWOOD({ color: 0x8a6444, normal: 1.3 }), iron = DARKIRON();
    const put = (geo, m, x, y, z) => { boxUV(geo, 1.1); uvShift(geo, r(), r()); g.add(mesh(geo, m, x, y, z)); };
    for (const a of [-1, 1]) for (const b of [-1, 1]) {
      put(rbox(s, t, t, t * 0.14, 2), frame, 0, a * o, b * o);
      put(rbox(s - 2 * t, t, t, t * 0.14, 2).rotateZ(Math.PI / 2), frame, a * o, 0, b * o);
      put(rbox(s - 2 * t, t, t, t * 0.14, 2).rotateY(Math.PI / 2), frame, a * o, b * o, 0);
    }
    const inner = s - 2 * t, bw = inner / 3, dep = s / 2 - t * 0.3;
    for (const sg of [-1, 1]) for (let k = 0; k < 3; k++) {
      const v = -inner / 2 + bw * (k + 0.5);
      put(rbox(inner + t * 0.4, bw * 0.93, t * 0.35, t * 0.05, 1), board, 0, v, sg * dep);
      put(rbox(inner + t * 0.4, bw * 0.93, t * 0.35, t * 0.05, 1).rotateY(Math.PI / 2), board, sg * dep, v, 0);
      put(rbox(inner + t * 0.4, bw * 0.93, t * 0.35, t * 0.05, 1).rotateX(Math.PI / 2), board, 0, sg * dep, v);
    }
    for (const sg of [-1, 1]) {
      put(rbox(inner * 1.38, t * 0.75, t * 0.3, t * 0.06, 1).rotateZ(sg * Math.PI / 4), frame, 0, 0, sg * (s / 2 - t * 0.05));
      put(rbox(inner * 1.38, t * 0.75, t * 0.3, t * 0.06, 1).rotateZ(-sg * Math.PI / 4).rotateY(Math.PI / 2), frame, sg * (s / 2 - t * 0.05), 0, 0);
    }
    const cap = new T.BoxGeometry(t * 1.18, t * 1.18, t * 1.18);
    for (const a of [-1, 1]) for (const b of [-1, 1]) for (const c of [-1, 1]) {
      g.add(mesh(cap, iron, a * o, b * o, c * o));
      for (const [dx, dy, dz] of [[a, 0, 0], [0, b, 0], [0, 0, c]]) {
        g.add(mesh(new T.SphereGeometry(t * 0.08, 8, 6), iron, a * o + dx * t * 0.6, b * o + dy * t * 0.6, c * o + dz * t * 0.6));
      }
    }
    return shadowAll(g);
  }
  function crateStack(n = 1, opts = {}) {
    const g = new T.Group(), s = opts.size ?? 0.6;
    const layout = n <= 1 ? [[0, 0]] : n === 2 ? [[-0.52, 0], [0.52, 0]] : [[-0.52, 0], [0.52, 0], [0, 1]];
    layout.forEach(([x, row], i) => {
      const c = crate(s, 7 + i);
      c.position.set(x * s, s / 2 + row * s, 0);
      c.rotation.y = (i - 1) * 0.08;
      g.add(c);
    });
    const topY = (n >= 3 ? 2 : 1) * s;
    const coinGeo = new T.CylinderGeometry(0.16, 0.16, 0.035, 48);
    const coin = mesh(coinGeo, phys(0xf0c24a, { metalness: 1, roughness: 0.22, clearcoat: 0.6, emissive: 0x6a4408, emissiveIntensity: 0.35 }), 0, topY + 0.35, 0);
    coin.rotation.x = Math.PI / 2;
    const rim = mesh(new T.TorusGeometry(0.155, 0.012, 8, 48), GOLD());
    coin.add(rim);
    rim.rotation.x = Math.PI / 2;
    g.add(coin);
    const gl = glow(0xffd27a, 0.9, 0.55);
    gl.position.y = topY + 0.35;
    g.add(gl);
    const sp = sparkles({ count: 24, radius: 0.35, height: 0.7, color: 0xffe08a, size: 0.05, seed: n });
    sp.position.y = topY + 0.05;
    g.add(sp);
    coin.userData.update = t => { coin.rotation.z = t * 2; coin.position.y = topY + 0.35 + Math.sin(t * 2.2) * 0.05; gl.position.y = coin.position.y; };
    return g;
  }
  function barrel(size = 0.5, seed = 1) {
    return slot(() => {
      const b = R("wine_barrel_01", { height: size });
      if (b) b.rotation.y = seed * 1.3;
      return b;
    }, ORIG.createBarrel(size, seed));
  }
  /** 木製啤酒杯：木條杯身、鐵箍、把手、滿出來的泡沫。 */
  function mug(size = 0.18) {
    const g = new T.Group(), s = size;
    const wood = WOOD({ color: 0xd8a878, normal: 0.8 }), iron = DARKIRON();
    const body = mesh(lathe([[0.001, 0], [0.4 * s, 0], [0.43 * s, 0.03 * s], [0.42 * s, 0.5 * s], [0.4 * s, 0.97 * s], [0.38 * s, s], [0.35 * s, 0.96 * s], [0.001, 0.9 * s]], 32, 1, [2, 0.5]), wood);
    g.add(body);
    for (const y of [0.14, 0.84]) { const h = mesh(new T.TorusGeometry((y < 0.5 ? 0.432 : 0.413) * s, 0.022 * s, 6, 40), iron, 0, y * s, 0); h.rotation.x = Math.PI / 2; g.add(h); }
    g.add(mesh(tube([[0.4 * s, 0.78 * s, 0], [0.62 * s, 0.74 * s, 0], [0.66 * s, 0.5 * s, 0], [0.6 * s, 0.26 * s, 0], [0.41 * s, 0.22 * s, 0]], 0.05 * s, 16, 8), wood));
    const foamM = phys(0xfff6e2, { roughness: 0.85, sheen: 1, sheenColor: new T.Color(0xffffff) });
    const foam = mesh(displace(new T.SphereGeometry(0.4 * s, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2), 0.06 * s, 30 / s * 0.02, 3), foamM, 0, 0.93 * s, 0);
    foam.scale.y = 0.45;
    g.add(foam);
    g.add(mesh(tube([[0.39 * s, 0.98 * s, 0.1 * s], [0.43 * s, 0.9 * s, 0.12 * s], [0.435 * s, 0.78 * s, 0.13 * s]], t => 0.035 * s * (1 - t * 0.6), 8, 6), foamM));
    return shadowAll(g);
  }
  function flag(opts = {}) {
    const g = new T.Group(), H = opts.height ?? 1.5;
    g.add(pole(0.035, 0.026, H));
    const fin = mesh(new T.SphereGeometry(0.06, 20, 14), GOLD(), 0, H + 0.04, 0);
    g.add(fin);
    g.add(mesh(new T.CylinderGeometry(0.035, 0.04, 0.04, 16), GOLD(), 0, H - 0.02, 0));
    const tex = canvasTex(512, 320, (c, w, h) => {
      const gr = c.createLinearGradient(0, 0, w, h);
      gr.addColorStop(0, "#d9302d"); gr.addColorStop(1, "#9b1418");
      c.fillStyle = gr; c.fillRect(0, 0, w, h);
      c.strokeStyle = "rgba(255,220,160,0.85)"; c.lineWidth = 10; c.strokeRect(14, 14, w - 28, h - 28);
      c.fillStyle = "rgba(255,248,232,0.95)"; c.font = "bold 230px serif"; c.textAlign = "center"; c.textBaseline = "middle";
      c.fillText("!", w * 0.47, h * 0.54);
    });
    const cl = cloth(0.8, 0.52, clothMat({ map: tex, rep: 5 }), { amp: 0.07 });
    cl.position.set(0.03, H - 0.28, 0);
    g.add(cl);
    return shadowAll(g);
  }
  function teamBanner(team = "A", opts = {}) {
    const g = new T.Group(), H = opts.height ?? 2.4, color = (F.TEAM_COLORS || {})[team] ?? 0x888888;
    g.add(pole(0.055, 0.045, H));
    const bar = pole(0.03, 0.03, 0.95);
    bar.rotation.z = -Math.PI / 2;
    bar.position.set(-0.02, H - 0.08, 0);
    g.add(bar);
    for (const x of [-0.02, 0.93]) g.add(mesh(new T.SphereGeometry(0.045, 16, 12), GOLD(), x, H - 0.08, 0));
    g.add(mesh(new T.ConeGeometry(0.06, 0.16, 16), GOLD(), 0, H + 0.08, 0));
    const hex = "#" + new T.Color(color).getHexString();
    const tex = canvasTex(256, 384, (c, w, h) => {
      c.beginPath(); c.moveTo(0, 0); c.lineTo(w, 0); c.lineTo(w, h); c.lineTo(w / 2, h * 0.8); c.lineTo(0, h); c.closePath();
      const gr = c.createLinearGradient(0, 0, w, h); gr.addColorStop(0, hex); gr.addColorStop(1, "#" + new T.Color(color).multiplyScalar(0.6).getHexString());
      c.fillStyle = gr; c.fill();
      c.strokeStyle = "#e9c46a"; c.lineWidth = 12;
      c.beginPath(); c.moveTo(16, 16); c.lineTo(w - 16, 16); c.lineTo(w - 16, h - 28); c.lineTo(w / 2, h * 0.8 - 16); c.lineTo(16, h - 28); c.closePath(); c.stroke();
      c.fillStyle = "#fff8e8"; c.font = "bold 190px serif"; c.textAlign = "center"; c.textBaseline = "middle";
      c.shadowColor = "rgba(0,0,0,0.4)"; c.shadowBlur = 8; c.fillText(team, w / 2, h * 0.4);
    });
    const cl = cloth(0.8, 1.2, clothMat({ map: tex, alpha: true, rep: 5 }), { hang: true, amp: 0.08, sx: 12, sy: 20 });
    cl.position.set(0.45, H - 0.1, 0);
    g.add(cl);
    return shadowAll(g);
  }

  // ================================================================== 海鷗
  let _gullTex = null;
  function gullWingTex() {
    if (_gullTex) return _gullTex;
    return (_gullTex = canvasTex(256, 128, (c, w, h) => {
      const g = c.createLinearGradient(0, 0, w, 0);
      g.addColorStop(0, "#f4f4f2"); g.addColorStop(0.45, "#c9ced4"); g.addColorStop(0.72, "#9aa3ad"); g.addColorStop(0.8, "#1c1d20"); g.addColorStop(1, "#111");
      c.fillStyle = g; c.fillRect(0, 0, w, h);
      c.strokeStyle = "rgba(255,255,255,0.35)"; c.lineWidth = 2;
      for (let i = 0; i < 18; i++) { c.beginPath(); c.moveTo(i * 14, h); c.lineTo(i * 14 + 30, 0); c.stroke(); }
      c.fillStyle = "#f6f6f4";
      for (let i = 0; i < 3; i++) { c.beginPath(); c.arc(w * 0.86 + i * 10, h * 0.5, 4, 0, Math.PI * 2); c.fill(); }
    }));
  }
  function seagull() {
    const g = new T.Group(), white = std(0xf6f6f2, { roughness: 0.85 });
    const body = mesh(lathe([[0.001, -0.2], [0.018, -0.19], [0.032, -0.16], [0.047, -0.11], [0.058, -0.05], [0.064, 0.01], [0.062, 0.06], [0.055, 0.1], [0.042, 0.14], [0.022, 0.17], [0.001, 0.18]], 32), white);
    body.rotation.z = -Math.PI / 2;
    body.scale.set(1, 1, 0.9);
    g.add(body);
    const head = mesh(new T.SphereGeometry(0.048, 18, 14), white, 0.19, 0.035, 0);
    head.scale.set(1.15, 1, 0.92);
    g.add(head);
    const beakM = std(0xf2b51e, { roughness: 0.4 });
    const beak = mesh(new T.ConeGeometry(0.014, 0.07, 10), beakM, 0.26, 0.028, 0);
    beak.rotation.z = -Math.PI / 2;
    g.add(beak);
    g.add(mesh(new T.SphereGeometry(0.006, 8, 6), std(0xd2281e), 0.252, 0.02, 0));
    for (const s of [1, -1]) g.add(mesh(new T.SphereGeometry(0.008, 10, 8), phys(0x111111, { roughness: 0.1, clearcoat: 1 }), 0.215, 0.05, s * 0.038));
    const tailSh = new T.Shape();
    tailSh.moveTo(0, -0.03); tailSh.lineTo(-0.12, -0.055); tailSh.quadraticCurveTo(-0.14, 0, -0.12, 0.055); tailSh.lineTo(0, 0.03);
    const tail = mesh(planarUV(new T.ShapeGeometry(tailSh)).rotateX(Math.PI / 2), std(0xe6e8ea, { side: T.DoubleSide, roughness: 0.85 }), -0.17, 0.01, 0);
    g.add(tail);
    const wingM = new T.MeshStandardMaterial({ map: gullWingTex(), side: T.DoubleSide, roughness: 0.85 });
    const wingGeo = (pts) => { const sh = new T.Shape(); sh.moveTo(...pts[0]); pts.slice(1).forEach(p => sh.lineTo(...p)); return planarUV(new T.ShapeGeometry(sh, 6), "y", "x").rotateX(Math.PI / 2); };
    // 內翼：根部（z=0）到肘部（z=0.2）；外翼：肘部到翼尖，往後掠
    const innerG = wingGeo([[0.07, 0], [0.06, 0.2], [-0.06, 0.2], [-0.08, 0]]);
    const outerG = wingGeo([[0.06, 0], [0.02, 0.18], [-0.1, 0.33], [-0.07, 0.15], [-0.06, 0]]);
    const shiftUV = (geo, a, b) => { const uv = geo.attributes.uv; for (let i = 0; i < uv.count; i++) uv.setX(i, a + uv.getX(i) * (b - a)); uv.needsUpdate = true; return geo; };
    shiftUV(innerG, 0, 0.42); shiftUV(outerG, 0.42, 1);
    const wings = [];
    for (const s of [1, -1]) {
      const root = new T.Group(), elbow = new T.Group();
      root.position.set(0.02, 0.04, s * 0.03);
      const inner = mesh(innerG, wingM);
      const outer = mesh(outerG, wingM);
      elbow.position.z = 0.2;
      if (s < 0) { root.scale.z = -1; }
      elbow.add(outer);
      root.add(inner, elbow);
      g.add(root);
      wings.push({ root, elbow, s });
    }
    const ph = Math.random() * 6;
    g.userData.update = t => {
      const cyc = ((t * 0.22 + ph) % 1), flap = cyc < 0.45 ? 1 : 0.15;
      const f = Math.sin(t * 7 + ph) * 0.55 * flap + 0.08;
      wings.forEach(w => { w.root.rotation.x = -f * w.s; w.elbow.rotation.x = -Math.sin(t * 7 + ph - 0.6) * 0.35 * flap * w.s; });
    };
    return shadowAll(g);
  }
  function gullFlock(opts = {}) {
    const g = new T.Group(), r = rng(opts.seed ?? 21), n = opts.count ?? 4, birds = [];
    for (let i = 0; i < n; i++) {
      const pivot = new T.Group(), bird = seagull();
      const rad = (opts.radius ?? 8) * (0.7 + r() * 0.6);
      bird.position.set(rad, (r() - 0.5) * 2, 0);
      bird.rotation.y = Math.PI / 2;
      bird.rotation.x = -0.35;
      bird.scale.setScalar(1.6);
      pivot.add(bird);
      g.add(pivot);
      birds.push({ pivot, sp: 0.18 + r() * 0.12, ph: r() * 6 });
    }
    g.userData.update = t => { birds.forEach(b => { b.pivot.rotation.y = t * b.sp + b.ph; }); };
    return g;
  }

  // ================================================================== 岩石、灌木、椰子樹
  const BOULDERS = ["boulder_01", "namaqualand_boulder_02", "rock_07"];
  function rock(size = 0.5, seed = 1, color = 0x8d8478) {
    return slot(() => {
      const m = R(BOULDERS[seed % BOULDERS.length], { width: size * 2.1 });
      if (m) { m.position.y = -size * 0.3; m.rotation.y = seed * 2.4; }
      return m;
    }, ORIG.createRock(size, seed, color));
  }
  const SHRUBS = ["shrub_02", "shrub_03", "fern_02"];
  function bush(seed = 1) {
    return slot(() => R(SHRUBS[seed % SHRUBS.length], { variant: seed, height: 0.55 + (seed % 5) * 0.06 }), ORIG.createBush(seed));
  }
  let _frondTex = null;
  function frondTex() {
    if (_frondTex) return _frondTex;
    return (_frondTex = canvasTex(512, 128, (c, w, h) => {
      c.clearRect(0, 0, w, h);
      for (let i = 0; i < 70; i++) {
        const x = 12 + i * (w - 24) / 70, k = x / w, len = h * 0.47 * Math.sin(Math.min(1, k * 1.15) * Math.PI * 0.95 + 0.12);
        const hue = 95 + (i % 5) * 3, li = 26 + (i % 3) * 4 + k * 6;
        c.strokeStyle = `hsl(${hue},55%,${li}%)`; c.lineWidth = 4.5; c.lineCap = "round";
        for (const s of [-1, 1]) { c.beginPath(); c.moveTo(x, h / 2); c.quadraticCurveTo(x + len * 0.35, h / 2 + s * len * 0.5, x + len * 0.55, h / 2 + s * len); c.stroke(); }
      }
      c.strokeStyle = "#8a7d3a"; c.lineWidth = 5; c.beginPath(); c.moveTo(0, h / 2); c.lineTo(w, h / 2); c.stroke();
    }));
  }
  function palm(opts = {}) {
    const seed = opts.seed ?? 1, r = rng(seed), H = opts.height ?? 2.2, g = new T.Group(), body = new T.Group();
    g.add(body);
    const lean = (r() - 0.3) * 0.7, dir = r() * Math.PI * 2;
    const pts = [];
    for (let i = 0; i <= 10; i++) { const t = i / 10; pts.push([lean * t * t * H * 0.55, H * t, 0]); }
    const rings = Math.round(H * 9);
    const trunkGeo = tube(pts, t => (0.085 - t * 0.03) * (H / 2.2) * (1 + 0.08 * Math.pow(Math.abs(Math.sin(t * rings * Math.PI)), 0.5)) * (t < 0.06 ? 1.35 - t * 6 : 1), 60, 14);
    uvSwap(trunkGeo, 1.5, H * 2.2);
    body.add(mesh(trunkGeo, pbr("palm_tree_bark", { normal: 1.4 })));
    const top = new T.Vector3(...pts[pts.length - 1]);
    const crown = new T.Group();
    crown.position.copy(top);
    body.add(crown);
    const leafM = new T.MeshStandardMaterial({ map: frondTex(), side: T.DoubleSide, alphaTest: 0.45, roughness: 0.7 });
    const n = 10 + Math.floor(r() * 3), fronds = [];
    for (let i = 0; i < n; i++) {
      const len = (0.95 + r() * 0.35) * H * 0.5, droop = 0.45 + r() * 0.4;
      const geo = new T.PlaneGeometry(len, len * 0.3, 18, 2);
      geo.translate(len / 2, 0, 0);
      geo.rotateX(Math.PI / 2);
      const p = geo.attributes.position;
      for (let k = 0; k < p.count; k++) {
        const x = p.getX(k), z = p.getZ(k), u = x / len;
        p.setY(k, -droop * len * u * u + Math.abs(z) * 0.5 - z * z * 0.2);
        p.setZ(k, z * (u < 0.05 ? u / 0.05 : 1));
      }
      geo.computeVertexNormals();
      const f = new T.Mesh(geo, leafM);
      f.castShadow = true;
      const piv = new T.Group();
      piv.rotation.y = (i / n) * Math.PI * 2 + r() * 0.3;
      f.rotation.z = 0.35 + r() * 0.35 - (i % 3 === 0 ? 0.3 : 0);
      piv.add(f);
      crown.add(piv);
      fronds.push({ f, base: f.rotation.z, ph: r() * 6 });
    }
    for (let i = 0; i < 4; i++) {
      const a = i * 1.7 + r();
      crown.add(mesh(new T.SphereGeometry(0.055 * H / 2.2, 14, 10), pbr("palm_tree_bark", { color: 0x6a4a2a, normal: 0.5 }), Math.cos(a) * 0.07, -0.08, Math.sin(a) * 0.07));
    }
    body.rotation.y = dir;
    const ph = r() * 6;
    g.userData.update = t => {
      body.rotation.z = Math.sin(t * 0.8 + ph) * 0.015;
      fronds.forEach(fr => { fr.f.rotation.z = fr.base + Math.sin(t * 1.6 + fr.ph) * 0.05; });
    };
    return shadowAll(g);
  }

  // ================================================================== 建築零件
  const GLASSWARM = () => phys(0x2a2016, { emissive: 0xffb35c, emissiveIntensity: 1.6, roughness: 0.15, clearcoat: 1 });
  /** 圓拱窗：石框、木窗櫺、亮著暖光的玻璃。面向 +z，底部中心在原點。 */
  function archWindow(w = 0.3, h = 0.45, o = {}) {
    const g = new T.Group(), fr = o.frame || STONE({ color: 0xd8d0c0 }), wood = OLDWOOD({ color: 0x5a4030 });
    const sh = new T.Shape(), r = w / 2;
    sh.moveTo(-r, 0); sh.lineTo(r, 0); sh.lineTo(r, h - r); sh.absarc(0, h - r, r, 0, Math.PI, false); sh.lineTo(-r, 0);
    const pane = mesh(new T.ShapeGeometry(sh, 16), o.glass || GLASSWARM(), 0, 0, 0.005);
    g.add(pane);
    const outer = new T.Shape(), R2 = r + w * 0.18;
    outer.moveTo(-R2, -w * 0.12); outer.lineTo(R2, -w * 0.12); outer.lineTo(R2, h - r); outer.absarc(0, h - r, R2, 0, Math.PI, false); outer.lineTo(-R2, -w * 0.12);
    outer.holes.push(sh);
    const frameGeo = new T.ExtrudeGeometry(outer, { depth: w * 0.12, bevelEnabled: true, bevelThickness: w * 0.03, bevelSize: w * 0.03, bevelSegments: 2, curveSegments: 16 });
    boxUV(frameGeo, 2);
    g.add(mesh(frameGeo, fr));
    g.add(mesh(new T.BoxGeometry(w * 0.06, h - 0.01, w * 0.08), wood, 0, h / 2, 0.02));
    g.add(mesh(new T.BoxGeometry(w, w * 0.06, w * 0.08), wood, 0, (h - r) * 0.62, 0.02));
    g.add(mesh(boxUV(new T.BoxGeometry(w * 1.5, w * 0.12, w * 0.38), 2), fr, 0, -w * 0.12, w * 0.12));
    return g;
  }
  /** 木門：直木板、鐵鉸鏈與鉚釘、門環。面向 +z，底部中心在原點。 */
  function plankDoor(w = 0.4, h = 0.7, arch = true) {
    const g = new T.Group(), wood = OLDWOOD({ color: 0x7a5236, normal: 1.2 }), iron = DARKIRON();
    const sh = new T.Shape(), r = w / 2;
    sh.moveTo(-r, 0); sh.lineTo(r, 0);
    if (arch) { sh.lineTo(r, h - r); sh.absarc(0, h - r, r, 0, Math.PI, false); } else { sh.lineTo(r, h); sh.lineTo(-r, h); }
    sh.lineTo(-r, 0);
    const geo = new T.ExtrudeGeometry(sh, { depth: 0.04, bevelEnabled: true, bevelThickness: 0.008, bevelSize: 0.008, bevelSegments: 1, curveSegments: 16 });
    uvSwap(boxUV(geo, 1.4), 1, 1);
    g.add(mesh(geo, wood));
    for (const y of [0.18, 0.62]) {
      g.add(mesh(new T.BoxGeometry(w * 0.9, 0.035, 0.012), iron, 0, h * y, 0.052));
      for (let i = 0; i < 4; i++) g.add(mesh(new T.SphereGeometry(0.008, 8, 6), iron, -w * 0.38 + i * w * 0.25, h * y, 0.058));
    }
    const ring = mesh(new T.TorusGeometry(0.03, 0.006, 8, 20), BRASS(), w * 0.25, h * 0.45, 0.06);
    g.add(ring);
    return g;
  }
  /** 拷貝 models.js 的光束材質（從燈塔往外的光錐）。 */
  function beamMaterial(color) {
    return new T.ShaderMaterial({
      uniforms: { color: { value: new T.Color(color) }, opacity: { value: 0.3 } },
      transparent: true, depthWrite: false, blending: T.AdditiveBlending, side: T.DoubleSide,
      vertexShader: "varying float vK; void main(){ vK = position.y; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
      fragmentShader: "uniform vec3 color; uniform float opacity; varying float vK; void main(){ float k = clamp(vK / 9.0 + 0.5, 0.0, 1.0); gl_FragColor = vec4(color, opacity * pow(k, 2.2)); }",
    });
  }

  // ================================================================== 燈塔
  function lighthouse(opts = {}) {
    const g = new T.Group(), stone = STONE({ color: 0xc9c0b0 }), iron = DARKIRON();
    const plinth = new T.CylinderGeometry(0.98, 1.14, 0.5, 8, 1);
    uvScale(plinth, 3, 0.5);
    g.add(mesh(plinth, stone, 0, 0.25, 0));
    g.add(mesh(new T.CylinderGeometry(1.0, 1.0, 0.06, 8), STONE({ color: 0xb8b0a2 }), 0, 0.53, 0));
    for (let i = 0; i < 3; i++) g.add(mesh(boxUV(new T.BoxGeometry(0.7, 0.12, 0.26), 2), stone, 0, 0.06 + i * 0.12, 1.32 - i * 0.18));
    const bands = 6, towerH = 3.6, rBot = 0.74, rTop = 0.46, bh = towerH / bands;
    const white = PLASTER({ color: 0xf4efe6, normal: 1.2 }), red = PLASTER({ color: 0xb02c26, normal: 1.2 });
    for (let i = 0; i < bands; i++) {
      const r0 = lerp(rBot, rTop, i / bands), r1 = lerp(rBot, rTop, (i + 1) / bands);
      const geo = new T.CylinderGeometry(r1, r0, bh, 64, 1, true);
      uvScale(geo, 4, bh * 1.4);
      g.add(mesh(geo, i % 2 ? red : white, 0, 0.56 + bh * (i + 0.5), 0));
      if (i) { const t = mesh(new T.TorusGeometry(r0 + 0.004, 0.012, 6, 64), STONE({ color: 0xa8a090 }), 0, 0.56 + bh * i, 0); t.rotation.x = Math.PI / 2; g.add(t); }
    }
    // 門與窗（沿著塔面）
    const door = plankDoor(0.36, 0.62);
    door.position.set(0, 0.56, rBot - 0.02);
    g.add(door);
    const doorArch = archWindow(0.42, 0.7, { glass: std(0x000000, { visible: false }) });
    doorArch.position.set(0, 0.56, rBot - 0.05);
    g.add(doorArch);
    for (let i = 1; i < 5; i++) {
      const rr = lerp(rBot, rTop, (i + 0.5) / bands), a = i * 1.7;
      const w = archWindow(0.13, 0.22);
      w.position.set(Math.sin(a) * (rr - 0.02), 0.56 + bh * (i + 0.5) - 0.11, Math.cos(a) * (rr - 0.02));
      w.rotation.y = a;
      g.add(w);
    }
    // 瞭望台：托架、石台、鐵欄杆
    const topY = 0.56 + towerH;
    for (let i = 0; i < 16; i++) {
      const a = (i / 16) * Math.PI * 2;
      const c = mesh(boxUV(new T.BoxGeometry(0.08, 0.2, 0.16), 3), stone, Math.sin(a) * (rTop + 0.06), topY - 0.08, Math.cos(a) * (rTop + 0.06));
      c.rotation.y = a;
      g.add(c);
    }
    const deck = new T.CylinderGeometry(0.82, 0.7, 0.14, 48);
    uvScale(deck, 4, 0.2);
    g.add(mesh(deck, stone, 0, topY + 0.07, 0));
    for (const y of [0.24, 0.44]) { const rail = mesh(new T.TorusGeometry(0.78, 0.016, 8, 64), iron, 0, topY + y, 0); rail.rotation.x = Math.PI / 2; g.add(rail); }
    for (let i = 0; i < 24; i++) {
      const a = (i / 24) * Math.PI * 2;
      g.add(mesh(new T.CylinderGeometry(0.012, 0.012, 0.32, 8), iron, Math.cos(a) * 0.78, topY + 0.29, Math.sin(a) * 0.78));
    }
    // 燈室：玻璃、銅框、綠銅圓頂、風向標
    const lampY = topY + 0.52;
    g.add(mesh(new T.CylinderGeometry(0.46, 0.48, 0.16, 32), PLASTER({ color: 0xf0ebe0 }), 0, topY + 0.22, 0));
    const glass = new T.Mesh(new T.CylinderGeometry(0.4, 0.4, 0.62, 16, 1, true),
      new T.MeshPhysicalMaterial({ color: 0xfff6dc, emissive: 0xffd27a, emissiveIntensity: 0.9, transparent: true, opacity: 0.35, roughness: 0.05, side: T.DoubleSide, depthWrite: false }));
    glass.position.y = lampY;
    g.add(glass);
    const bronze = phys(0x5c8f7e, { metalness: 0.7, roughness: 0.45, clearcoat: 0.2 });
    for (let i = 0; i < 8; i++) {
      const a = (i / 8) * Math.PI * 2 + Math.PI / 8;
      g.add(mesh(new T.BoxGeometry(0.035, 0.66, 0.035), bronze, Math.cos(a) * 0.4, lampY, Math.sin(a) * 0.4));
    }
    for (const y of [lampY - 0.33, lampY + 0.33]) { const t = mesh(new T.TorusGeometry(0.41, 0.025, 8, 48), bronze, 0, y, 0); t.rotation.x = Math.PI / 2; g.add(t); }
    // 菲涅耳透鏡（一圈圈的玻璃環）與光源
    const lens = new T.Group();
    const lensM = phys(0xfff8e0, { emissive: 0xffe2a0, emissiveIntensity: 2.2, roughness: 0.05, transmission: 0, transparent: true, opacity: 0.9, toneMapped: false });
    for (let k = -3; k <= 3; k++) { const ring = mesh(new T.TorusGeometry(0.17 - Math.abs(k) * 0.012, 0.018, 8, 32), lensM, 0, k * 0.045, 0); ring.rotation.x = Math.PI / 2; lens.add(ring); }
    lens.add(new T.Mesh(new T.SphereGeometry(0.1, 20, 16), new T.MeshBasicMaterial({ color: 0xfff6d8, toneMapped: false })));
    lens.position.y = lampY;
    g.add(lens);
    const gl = glow(0xffd88a, 3.4, 0.8);
    gl.position.y = lampY;
    g.add(gl);
    const dome = mesh(lathe([[0.5, 0], [0.48, 0.04], [0.4, 0.14], [0.28, 0.3], [0.14, 0.44], [0.06, 0.52], [0.04, 0.6], [0.001, 0.62]], 48), bronze, 0, lampY + 0.33, 0);
    g.add(dome);
    g.add(mesh(new T.SphereGeometry(0.06, 20, 14), GOLD(), 0, lampY + 1.0, 0));
    const vane = new T.Group();
    vane.position.y = lampY + 1.06;
    vane.add(mesh(new T.CylinderGeometry(0.008, 0.008, 0.3, 8), iron, 0, 0.15, 0));
    const arrow = new T.Shape();
    arrow.moveTo(-0.18, 0); arrow.lineTo(0.12, 0); arrow.lineTo(0.12, 0.03); arrow.lineTo(0.2, 0); arrow.lineTo(0.12, -0.03); arrow.lineTo(0.12, 0); arrow.lineTo(-0.18, 0);
    vane.add(mesh(new T.ExtrudeGeometry((() => { const s = new T.Shape(); s.moveTo(-0.2, -0.01); s.lineTo(0.12, -0.01); s.lineTo(0.12, -0.035); s.lineTo(0.2, 0); s.lineTo(0.12, 0.035); s.lineTo(0.12, 0.01); s.lineTo(-0.14, 0.01); s.lineTo(-0.2, 0.05); s.lineTo(-0.2, -0.05); s.lineTo(-0.14, -0.01); return s; })(), { depth: 0.006, bevelEnabled: false }), iron, 0, 0.26, 0));
    g.add(vane);
    // 旋轉光束
    const beamLen = 9, pivot = new T.Group();
    pivot.position.y = lampY;
    g.add(pivot);
    const bm = beamMaterial(0xfff1b8);
    for (const s of [1, -1]) {
      const cone = new T.Mesh(new T.ConeGeometry(1.5, beamLen, 32, 1, true), bm);
      cone.rotation.z = s * Math.PI / 2;
      cone.position.x = s * beamLen / 2;
      pivot.add(cone);
    }
    const light = new T.PointLight(0xffc977, 9, 16, 1.6);
    light.position.y = lampY;
    g.add(light);
    const speed = opts.speed ?? 0.7;
    pivot.userData.update = t => {
      pivot.rotation.y = t * speed;
      lens.rotation.y = t * speed;
      vane.rotation.y = Math.sin(t * 0.3) * 0.6;
      gl.material.opacity = 0.7 + Math.sin(t * 3.1) * 0.08;
    };
    shadowAll(g);
    glass.castShadow = false;
    lens.traverse(o => { o.castShadow = false; });
    pivot.traverse(o => { o.castShadow = false; o.receiveShadow = false; });
    return g;
  }

  // ================================================================== 圖書塔
  function libraryTower() {
    const g = new T.Group(), brick = BRICK({ color: 0xe0d6c4, normal: 1.3 }), stone = STONE({ color: 0xb8ae9c });
    const base = new T.CylinderGeometry(1.15, 1.3, 0.4, 40);
    uvScale(base, 6, 0.4);
    g.add(mesh(base, stone, 0, 0.2, 0));
    const tower = new T.CylinderGeometry(0.85, 1.0, 2.8, 64);
    uvScale(tower, 5, 2.4);
    g.add(mesh(tower, brick, 0, 1.8, 0));
    // 簷口：托架與一圈石帶、城垛
    const band = new T.CylinderGeometry(1.04, 1.0, 0.16, 64);
    uvScale(band, 6, 0.2);
    g.add(mesh(band, stone, 0, 3.24, 0));
    for (let i = 0; i < 20; i++) {
      const a = (i / 20) * Math.PI * 2;
      const c = mesh(boxUV(new T.BoxGeometry(0.1, 0.16, 0.14), 3), stone, Math.sin(a) * 0.93, 3.1, Math.cos(a) * 0.93);
      c.rotation.y = a;
      g.add(c);
    }
    // 石板屋頂（略微外翻的圓錐）
    const roofGeo = lathe([[1.2, 0], [1.08, 0.08], [0.85, 0.4], [0.55, 0.85], [0.25, 1.3], [0.06, 1.62], [0.001, 1.68]], 64, 1, [8, 2]);
    g.add(mesh(roofGeo, pbr("roof_slates_02", { color: 0x9fb0c8, normal: 1.4 }), 0, 3.3, 0));
    g.add(mesh(new T.SphereGeometry(0.07, 20, 14), GOLD(), 0, 5.0, 0));
    g.add(pole(0.02, 0.018, 0.75).translateY(5.0));
    const bannerTex = canvasTex(256, 160, (c, w, h) => {
      c.fillStyle = "#2c4a7a"; c.fillRect(0, 0, w, h);
      c.strokeStyle = "#e9c46a"; c.lineWidth = 8; c.strokeRect(10, 10, w - 20, h - 20);
      c.fillStyle = "#f6efe0"; c.beginPath(); c.moveTo(w / 2, 50); c.lineTo(w / 2 - 60, 40); c.lineTo(w / 2 - 60, 120); c.lineTo(w / 2, 130); c.lineTo(w / 2 + 60, 120); c.lineTo(w / 2 + 60, 40); c.closePath(); c.fill();
      c.strokeStyle = "#2c4a7a"; c.lineWidth = 3; c.beginPath(); c.moveTo(w / 2, 50); c.lineTo(w / 2, 130); c.stroke();
    });
    const banner = cloth(0.5, 0.32, clothMat({ map: bannerTex, rep: 4 }), { amp: 0.05 });
    banner.position.set(0.02, 5.6, 0);
    g.add(banner);
    // 窗、門、門口的書
    for (let i = 0; i < 5; i++) {
      const a = i * 1.25 + 0.3, y = 1.0 + (i % 2) * 1.1, rr = lerp(1.0, 0.85, (y - 0.4) / 2.8);
      const w = archWindow(0.22, 0.42);
      w.position.set(Math.sin(a) * (rr - 0.01), y, Math.cos(a) * (rr - 0.01));
      w.rotation.y = a;
      g.add(w);
    }
    const door = plankDoor(0.48, 0.82);
    door.position.set(0, 0.4, 0.96);
    g.add(door);
    const doorFrame = archWindow(0.52, 0.86, { glass: std(0x000000, { visible: false }) });
    doorFrame.position.set(0, 0.4, 0.93);
    g.add(doorFrame);
    const books = slot(() => {
      const s = new T.Group();
      for (let i = 0; i < 6; i++) {
        const b = R("book_encyclopedia_set_01", { variant: i * 2, height: 0.26 });
        if (!b) return null;
        b.rotation.z = Math.PI / 2;
        b.rotation.y = i * 0.35;
        b.position.set(0, 0.03 + i * 0.05, 0);
        s.add(b);
      }
      return s;
    }, null);
    books.position.set(0.8, 0.4, 0.95);
    g.add(books);
    const gl = glow(0xffc46b, 2.2, 0.3);
    gl.position.set(0, 1.6, 1.1);
    g.add(gl);
    return shadowAll(g);
  }

  // ================================================================== 海盜酒館（外觀）
  function jollyRoger(w = 256, h = 176) {
    return canvasTex(w, h, (c) => {
      c.fillStyle = "#121216"; c.fillRect(0, 0, w, h);
      c.fillStyle = "rgba(255,255,255,0.04)";
      for (let i = 0; i < 30; i++) c.fillRect(Math.random() * w, Math.random() * h, 30, 2);
      const cx = w / 2, cy = h * 0.42, s = h / 110;
      c.fillStyle = "#efe9dc";
      c.beginPath(); c.arc(cx, cy, 22 * s, 0, Math.PI * 2); c.fill(); c.fillRect(cx - 13 * s, cy + 8 * s, 26 * s, 16 * s);
      c.fillStyle = "#121216";
      c.beginPath(); c.arc(cx - 8 * s, cy, 6 * s, 0, Math.PI * 2); c.arc(cx + 8 * s, cy, 6 * s, 0, Math.PI * 2); c.fill();
      c.beginPath(); c.moveTo(cx, cy + 6 * s); c.lineTo(cx - 3 * s, cy + 12 * s); c.lineTo(cx + 3 * s, cy + 12 * s); c.fill();
      for (let i = -2; i <= 2; i++) c.fillRect(cx + i * 5 * s - 1, cy + 17 * s, 2, 7 * s);
      c.strokeStyle = "#efe9dc"; c.lineWidth = 8 * s; c.lineCap = "round";
      c.beginPath(); c.moveTo(cx - 40 * s, cy + 36 * s); c.lineTo(cx + 40 * s, cy + 50 * s); c.moveTo(cx + 40 * s, cy + 36 * s); c.lineTo(cx - 40 * s, cy + 50 * s); c.stroke();
    });
  }
  function signTexture(text, w = 512, h = 256) {
    return canvasTex(w, h, c => {
      c.fillStyle = "#4a2c16"; c.fillRect(0, 0, w, h);
      for (let i = 0; i < 40; i++) { c.strokeStyle = `rgba(0,0,0,${0.05 + Math.random() * 0.1})`; c.lineWidth = 1 + Math.random() * 2; c.beginPath(); const y = Math.random() * h; c.moveTo(0, y); c.bezierCurveTo(w / 3, y + 6, w * 2 / 3, y - 6, w, y); c.stroke(); }
      c.strokeStyle = "#d9b062"; c.lineWidth = 14; c.strokeRect(14, 14, w - 28, h - 28);
      c.fillStyle = "#ffe2a0"; c.font = `bold ${Math.round(h * 0.36)}px serif`; c.textAlign = "center"; c.textBaseline = "middle";
      c.shadowColor = "rgba(0,0,0,0.6)"; c.shadowBlur = 6; c.fillText(text, w / 2, h / 2 + 4);
    });
  }
  function tavern(opts = {}) {
    const g = new T.Group(), r = rng(opts.seed ?? 5);
    const W = 3.2, D = 2.4, H = 1.7, B = 0.3;
    const stone = STONE({ color: 0xb0a898 }), plaster = PLASTER({ color: 0xece0c8, normal: 1.2 }), beam = OLDWOOD({ color: 0x5a3e2a, normal: 1.2 });
    const roofM = pbr("clay_roof_tiles_02", { color: 0xd08a70, normal: 1.4 });
    g.add(mesh(boxUV(new T.BoxGeometry(W + 0.3, B, D + 0.3), 1.2), stone, 0, B / 2, 0));
    g.add(mesh(boxUV(new T.BoxGeometry(W, H, D), 0.9), plaster, 0, B + H / 2, 0));
    // 木構架：角柱、橫樑、斜撐
    const timber = (w, h, d, x, y, z, rz = 0, ry = 0) => { const m = mesh(boxUV(new T.BoxGeometry(w, h, d), 1.5), beam, x, y, z); m.rotation.set(0, ry, rz); g.add(m); };
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) timber(0.14, H, 0.14, sx * W / 2, B + H / 2, sz * D / 2);
    for (const y of [B + 0.05, B + H * 0.55, B + H - 0.05]) {
      for (const sz of [-1, 1]) timber(W + 0.02, 0.1, 0.06, 0, y, sz * (D / 2 + 0.02));
      for (const sx of [-1, 1]) timber(0.06, 0.1, D + 0.02, sx * (W / 2 + 0.02), y, 0);
    }
    for (const sz of [-1, 1]) for (const x of [-1.25, 1.25]) {
      timber(0.08, H * 0.55, 0.06, x, B + H * 0.27, sz * (D / 2 + 0.02));
      timber(0.07, H * 0.5, 0.05, x + (x < 0 ? 0.25 : -0.25), B + H * 0.78, sz * (D / 2 + 0.025), x < 0 ? -0.6 : 0.6);
    }
    for (const sx of [-1, 1]) for (const z of [-0.7, 0.7]) timber(0.06, H, 0.08, sx * (W / 2 + 0.02), B + H / 2, z);
    // 屋頂：兩片陶瓦＋屋脊、山牆
    const pitch = 0.62, slope = (D / 2 + 0.35) / Math.cos(pitch);
    for (const s of [-1, 1]) {
      const geo = boxUV(new T.BoxGeometry(W + 0.5, 0.1, slope), 1.1);
      const roof = mesh(geo, roofM);
      roof.rotation.x = s * pitch;
      roof.position.set(0, B + H + Math.sin(pitch) * slope / 2 - 0.12, s * (Math.cos(pitch) * slope / 2 - 0.2));
      g.add(roof);
    }
    const ridgeY = B + H + Math.sin(pitch) * slope - 0.1;
    const ridge = mesh(new T.CylinderGeometry(0.09, 0.09, W + 0.55, 16, 1, false, 0, Math.PI), roofM, 0, ridgeY, 0);
    ridge.rotation.z = Math.PI / 2;
    g.add(ridge);
    const gable = new T.Shape(), gh = Math.tan(pitch) * D / 2;
    gable.moveTo(-D / 2, 0); gable.lineTo(D / 2, 0); gable.lineTo(0, gh); gable.lineTo(-D / 2, 0);
    for (const s of [-1, 1]) {
      const gm = mesh(uvScale(new T.ShapeGeometry(gable), 0.8, 0.8), plaster);
      gm.rotation.y = s * Math.PI / 2;
      gm.position.set(s * (W / 2 + 0.002), B + H, 0);
      g.add(gm);
      const kb = mesh(boxUV(new T.BoxGeometry(0.06, 0.08, D), 1.5), beam, s * (W / 2 + 0.03), B + H + 0.05, 0);
      g.add(kb);
      const kp = mesh(boxUV(new T.BoxGeometry(0.06, gh, 0.08), 1.5), beam, s * (W / 2 + 0.03), B + H + gh / 2, 0);
      g.add(kp);
    }
    // 石煙囪＋煙
    const chim = mesh(boxUV(new T.BoxGeometry(0.4, 1.3, 0.4), 1.6), BRICK({ color: 0xb89a88 }), W * 0.3, B + H + 0.55, -D * 0.2);
    g.add(chim);
    g.add(mesh(boxUV(new T.BoxGeometry(0.48, 0.08, 0.48), 2), stone, W * 0.3, B + H + 1.22, -D * 0.2));
    const smoke = sparkles({ count: 26, radius: 0.12, height: 1.6, color: 0x9a9690, size: 0.35, opacity: 0.25, rise: 0.35, swirl: 0.2, seed: 7 });
    smoke.material.blending = T.NormalBlending;
    smoke.position.set(W * 0.3, B + H + 1.26, -D * 0.2);
    g.add(smoke);
    // 門、窗
    const door = plankDoor(0.62, 1.05);
    door.position.set(0, B, D / 2 + 0.005);
    g.add(door);
    const glows = [];
    for (const x of [-0.95, 0.95]) {
      const w = archWindow(0.5, 0.55, { frame: beam });
      w.position.set(x, B + 0.78, D / 2 + 0.005);
      g.add(w);
      const gl = glow(0xffb35c, 1.4, 0.55);
      gl.position.set(x, B + 1.05, D / 2 + 0.25);
      g.add(gl);
      glows.push(gl);
      const box = mesh(boxUV(new T.BoxGeometry(0.62, 0.12, 0.16), 2), beam, x, B + 0.68, D / 2 + 0.08);
      g.add(box);
      for (let k = 0; k < 5; k++) {
        const f = mesh(new T.SphereGeometry(0.04, 10, 8), std([0xd8342a, 0xf2c14e, 0xe86fa0][k % 3], { roughness: 0.6 }), x - 0.24 + k * 0.12, B + 0.77, D / 2 + 0.1);
        g.add(f);
      }
    }
    // 招牌：鐵架吊著，左右擺
    const arm = mesh(new T.BoxGeometry(0.05, 0.05, 0.9), DARKIRON(), -W / 2 + 0.25, B + H - 0.05, D / 2 + 0.4);
    g.add(arm);
    const signTex = signTexture(opts.sign || "吹牛酒館");
    const signPivot = new T.Group();
    signPivot.position.set(-W / 2 + 0.25, B + H - 0.08, D / 2 + 0.75);
    const board = mesh(rbox(0.9, 0.45, 0.05, 0.015), [new T.MeshStandardMaterial({ map: signTex, roughness: 0.75 }), OLDWOOD({ color: 0x5a3820 })], 0, -0.3, 0);
    board.geometry.groups.forEach((gr, i) => { gr.materialIndex = i === 0 ? 0 : 1; });
    planarUV(board.geometry);
    signPivot.add(board);
    for (const x of [-0.35, 0.35]) signPivot.add(mesh(new T.CylinderGeometry(0.006, 0.006, 0.1, 6), DARKIRON(), x, -0.03, 0));
    signPivot.rotation.y = Math.PI / 2;
    g.add(signPivot);
    // 屋頂的骷髏旗
    const fp = pole(0.03, 0.024, 1.3);
    fp.position.set(-W * 0.32, ridgeY - 0.1, 0);
    g.add(fp);
    const jr = cloth(0.78, 0.54, clothMat({ map: jollyRoger(), rep: 4 }), { amp: 0.07 });
    jr.position.set(-W * 0.32 + 0.02, ridgeY + 0.95, 0);
    g.add(jr);
    // 門口：酒桶、木箱、燈
    [[W / 2 + 0.38, D / 2 - 0.1, 0.55], [W / 2 + 0.4, D / 2 - 0.7, 0.5]].forEach(([x, z, s], i) => {
      const b = barrel(s, 11 + i);
      b.position.set(x, 0, z);
      g.add(b);
    });
    const cr = crate(0.42, 3);
    cr.position.set(W / 2 + 0.42, 0.21, -D / 2 + 0.5);
    g.add(cr);
    const lamp = lanternPost({ height: 1.2 });
    lamp.position.set(W / 2 - 0.1, 0, D / 2 + 0.6);
    g.add(lamp);
    shadowAll(g);
    smoke.castShadow = false;
    const ph = r() * 6;
    g.userData.update = t => {
      glows.forEach((gl, i) => { gl.material.opacity = 0.5 + Math.sin(t * 6 + ph + i) * 0.06 + Math.sin(t * 11 + i) * 0.04; });
      signPivot.rotation.z = Math.sin(t * 1.3 + ph) * 0.06;
    };
    return g;
  }

  // ================================================================== 海盜酒館（室內）
  function tavernInterior(opts = {}) {
    const g = new T.Group(), r = rng(opts.seed ?? 9);
    const W = 17, D0 = -8, D1 = 9.5, H = 6, DL = D1 - D0, CZ = (D0 + D1) / 2;
    const floorM = WOOD({ color: 0xb08868, normal: 1.3 }), wallM = OLDWOOD({ color: 0xa88866, normal: 1.2 });
    const beamM = OLDWOOD({ color: 0x5a3e2a, normal: 1.3 }), stone = STONE({ color: 0xa8a090 }), brick = BRICK({ color: 0x9a8070 });
    const tableM = WOOD({ color: 0x9a6a44, normal: 1.1 });
    const box = (w, h, d, m, x, y, z, s = 0.5) => { const o = mesh(boxUV(new T.BoxGeometry(w, h, d), s), m, x, y, z); g.add(o); return o; };
    const put = (name, o, x, y, z, ry = 0, fb = null) => { const s = slot(() => R(name, o), fb); s.position.set(x, y, z); s.rotation.y = ry; g.add(s); return s; };

    // 地板、天花板、牆
    box(W, 0.2, DL, floorM, 0, -0.1, CZ, 0.45);
    box(W, 0.25, DL, wallM, 0, H + 0.12, CZ, 0.45);
    box(W, H, 0.3, wallM, 0, H / 2, D0 - 0.15, 0.45);
    box(W, H, 0.3, wallM, 0, H / 2, D1 + 0.15, 0.45);
    for (const s of [-1, 1]) box(0.3, H, DL, wallM, s * (W / 2 + 0.15), H / 2, CZ, 0.45);
    // 下半截石牆（牆裙）
    for (const s of [-1, 1]) box(0.12, 1.0, DL, stone, s * (W / 2 - 0.05), 0.5, CZ, 0.8);
    box(W, 1.0, 0.12, stone, 0, 0.5, D0 + 0.05, 0.8);
    // 屋樑、柱子、斜撐
    for (let z = D0 + 1.5; z < D1; z += 3) {
      box(W, 0.36, 0.32, beamM, 0, H - 0.2, z, 1);
      for (const s of [-1, 1]) { const b = box(0.2, 1.4, 0.2, beamM, s * (W / 2 - 0.7), H - 0.85, z, 1); b.rotation.z = s * 0.7; }
    }
    for (const s of [-1, 1]) {
      box(0.3, 0.36, DL, beamM, s * (W / 2 - 0.2), H - 0.2, CZ, 1);
      for (let z = D0 + 0.3; z < D1; z += 3.6) box(0.32, H, 0.32, beamM, s * (W / 2 - 0.15), H / 2, z, 1);
    }
    for (const x of [-W / 2 + 0.3, -2.6, 2.6, W / 2 - 0.3]) box(0.32, H, 0.32, beamM, x, H / 2, D0 + 0.15, 1);

    // 吧台：木面板、厚檯面、銅踏桿
    box(7.2, 1.1, 0.9, tableM, 0, 0.55, D0 + 1.6, 1.2);
    box(7.5, 0.12, 1.15, WOOD({ color: 0x6a4428, normal: 0.8 }), 0, 1.16, D0 + 1.6, 1);
    for (let i = -3; i <= 3; i++) box(0.1, 1.0, 0.05, beamM, i * 1.05, 0.55, D0 + 2.07, 1);
    const rail = mesh(new T.CylinderGeometry(0.03, 0.03, 7.2, 16), BRASS(), 0, 0.2, D0 + 2.2);
    rail.rotation.z = Math.PI / 2;
    g.add(rail);
    // 吧台椅
    for (let i = 0; i < 5; i++) put("bar_chair_round_01", { height: 1.05 }, -2.8 + i * 1.4, 0, D0 + 2.65, r() * 6);
    // 酒架：兩層木架，上面放真的酒瓶與酒杯
    for (const y of [2.0, 2.9]) {
      box(6.4, 0.08, 0.5, beamM, 0, y, D0 + 0.32, 1);
      for (const x of [-3.0, 0, 3.0]) box(0.06, 0.25, 0.4, beamM, x, y - 0.14, D0 + 0.3, 1);
      for (let i = 0; i < 8; i++) put("wine_bottles_01", { variant: i, height: 0.38 + r() * 0.1 }, -2.8 + i * 0.8 + r() * 0.1, y + 0.04, D0 + 0.32, r() * 6);
    }
    for (let i = 0; i < 4; i++) put("brass_goblets", { variant: i, height: 0.2 }, -2.4 + i * 1.5 + r() * 0.3, 1.22, D0 + 1.5 + r() * 0.2, r() * 6);
    put("jug_01", { height: 0.32 }, 2.9, 1.22, D0 + 1.45, 0.4);
    // 招牌
    const sign = mesh(rbox(3.4, 1.05, 0.1, 0.03), [new T.MeshStandardMaterial({ map: signTexture(opts.sign || "吹牛酒館", 768, 240), roughness: 0.7, emissive: 0x332211, emissiveIntensity: 0.35 }), beamM], 0, 4.05, D0 + 0.12);
    sign.geometry.groups.forEach((gr, i) => { gr.materialIndex = i === 0 ? 0 : 1; });
    planarUV(sign.geometry);
    sign.castShadow = false;
    g.add(sign);
    // 牆上的骷髏旗、船舵、藏寶圖、盾與劍
    const jr = cloth(1.6, 1.12, clothMat({ map: jollyRoger(320, 224), rep: 6 }), { amp: 0.03, speed: 1.2 });
    jr.position.set(-6.0, 3.6, D0 + 0.08);
    g.add(jr);
    const wheel = new T.Group(), wheelM = WOOD({ color: 0x8a5a36 });
    wheel.add(mesh(new T.TorusGeometry(0.62, 0.06, 12, 48), wheelM));
    wheel.add(mesh(new T.TorusGeometry(0.42, 0.035, 10, 40), wheelM));
    for (let i = 0; i < 8; i++) {
      const sp = mesh(lathe([[0.03, -0.82], [0.045, -0.78], [0.035, -0.7], [0.028, -0.62], [0.028, 0.62], [0.035, 0.7], [0.045, 0.78], [0.03, 0.82], [0.001, 0.83]], 12), wheelM);
      sp.rotation.z = (i / 8) * Math.PI;
      wheel.add(sp);
    }
    wheel.add(mesh(new T.CylinderGeometry(0.14, 0.14, 0.14, 24).rotateX(Math.PI / 2), BRASS()));
    wheel.position.set(5.2, 3.5, D0 + 0.14);
    g.add(wheel);
    const mapTex = canvasTex(512, 384, (c, w, h) => {
      const gr = c.createRadialGradient(w / 2, h / 2, 30, w / 2, h / 2, w * 0.7);
      gr.addColorStop(0, "#efdcae"); gr.addColorStop(1, "#b8955b");
      c.fillStyle = gr; c.fillRect(0, 0, w, h);
      c.strokeStyle = "rgba(90,60,30,0.25)"; c.lineWidth = 1;
      for (let i = 0; i < 10; i++) { c.beginPath(); c.moveTo(0, i * 40); c.lineTo(w, i * 40); c.moveTo(i * 52, 0); c.lineTo(i * 52, h); c.stroke(); }
      c.fillStyle = "#8fa86a"; c.strokeStyle = "#5a4a2a"; c.lineWidth = 3;
      for (const [x, y, s] of [[120, 140, 60], [340, 120, 44], [260, 280, 68]]) { c.beginPath(); c.ellipse(x, y, s, s * 0.7, 0.4, 0, Math.PI * 2); c.fill(); c.stroke(); }
      c.strokeStyle = "#7a2e2a"; c.lineWidth = 6; c.setLineDash([14, 10]);
      c.beginPath(); c.moveTo(120, 140); c.quadraticCurveTo(240, 60, 340, 120); c.quadraticCurveTo(400, 240, 260, 280); c.stroke();
      c.setLineDash([]); c.lineWidth = 10;
      c.beginPath(); c.moveTo(240, 260); c.lineTo(280, 300); c.moveTo(280, 260); c.lineTo(240, 300); c.stroke();
      c.fillStyle = "#5a4a2a"; c.font = "bold 28px serif"; c.fillText("N", 460, 50);
    });
    const mapM = new T.MeshStandardMaterial({ map: mapTex, roughness: 0.95, side: T.DoubleSide });
    const mp = mesh(new T.PlaneGeometry(1.6, 1.2, 8, 6), mapM, -W / 2 + 0.04, 2.8, 2.4);
    { const p = mp.geometry.attributes.position; for (let i = 0; i < p.count; i++) p.setZ(i, Math.sin(p.getX(i) * 4) * 0.02 + Math.cos(p.getY(i) * 5) * 0.015); mp.geometry.computeVertexNormals(); }
    mp.rotation.y = Math.PI / 2;
    g.add(mp);
    const shield = put("kite_shield", { height: 1.1 }, W / 2 - 0.08, 3.3, -0.4, -Math.PI / 2);
    shield.rotation.x = 0;
    for (const s of [-1, 1]) {
      const sw = put("antique_estoc", { height: 1.2 }, W / 2 - 0.1, 3.1, -0.4 + s * 0.15, -Math.PI / 2);
      sw.rotation.x = s * 0.5;
    }
    // 窗（右牆）：外面是黃昏的海
    const seaTex = canvasTex(512, 512, (c, w, h) => {
      const sky = c.createLinearGradient(0, 0, 0, h * 0.62);
      sky.addColorStop(0, "#27355e"); sky.addColorStop(0.6, "#c86a4a"); sky.addColorStop(1, "#f2b26b");
      c.fillStyle = sky; c.fillRect(0, 0, w, h * 0.62);
      const sea = c.createLinearGradient(0, h * 0.62, 0, h);
      sea.addColorStop(0, "#2d5f7a"); sea.addColorStop(1, "#10324a");
      c.fillStyle = sea; c.fillRect(0, h * 0.62, w, h);
      c.fillStyle = "rgba(255,210,150,0.55)";
      for (let k = 0; k < 24; k++) c.fillRect(w * 0.45 + (k % 3) * 16 - 24, h * 0.64 + k * 7, 60 - k * 2, 2);
      c.fillStyle = "#1d2a33"; c.beginPath(); c.ellipse(w * 0.22, h * 0.62, 80, 28, 0, Math.PI, 0); c.fill();
      c.fillStyle = "#fff2c4"; c.beginPath(); c.arc(w * 0.75, h * 0.2, 24, 0, Math.PI * 2); c.fill();
    });
    const paneM = new T.MeshBasicMaterial({ map: seaTex });
    const windows = [];
    for (const z of [-3.6, 2.6]) {
      const pane = new T.Mesh(new T.PlaneGeometry(1.8, 1.6), paneM);
      pane.rotation.y = -Math.PI / 2;
      pane.position.set(W / 2 - 0.02, 2.6, z);
      g.add(pane);
      windows.push(pane);
      box(0.16, 0.14, 2.1, beamM, W / 2 - 0.08, 3.45, z, 1);
      box(0.24, 0.12, 2.2, beamM, W / 2 - 0.12, 1.75, z, 1);
      for (const dz of [-0.95, 0, 0.95]) box(0.14, 1.7, 0.1, beamM, W / 2 - 0.08, 2.6, z + dz, 1);
      box(0.14, 0.07, 1.9, beamM, W / 2 - 0.08, 2.6, z, 1);
      const glass = mesh(new T.PlaneGeometry(1.8, 1.6), phys(0xffffff, { transparent: true, opacity: 0.12, roughness: 0.05, clearcoat: 1 }), W / 2 - 0.05, 2.6, z);
      glass.rotation.y = -Math.PI / 2;
      glass.castShadow = false;
      g.add(glass);
      put("Lantern_01", { height: 0.4 }, W / 2 - 0.25, 1.82, z + 0.6, 0);
    }

    // 壁爐（左牆）：磚砌、石框、火、柴架
    const fx = -W / 2 + 0.6, fz = -3.2;
    box(1.0, 2.4, 2.6, brick, fx, 1.2, fz, 1.2);
    box(1.25, 0.25, 3.0, stone, fx + 0.12, 2.45, fz, 1);
    box(0.9, 3.4, 1.5, brick, fx - 0.1, 4.25, fz, 1.2);
    const hole = box(0.42, 1.2, 1.5, std(0x0c0604, { roughness: 1 }), fx + 0.32, 0.7, fz);
    hole.castShadow = false;
    box(0.5, 0.08, 1.9, stone, fx + 0.55, 0.04, fz, 1);
    const flames = [];
    const fireM = (c, o) => new T.MeshBasicMaterial({ color: c, transparent: true, opacity: o, blending: T.AdditiveBlending, depthWrite: false, toneMapped: false });
    for (let i = 0; i < 7; i++) {
      const f = new T.Mesh(displace(new T.ConeGeometry(0.14 + r() * 0.08, 0.6 + r() * 0.35, 12, 4), 0.04, 6, i), fireM(i % 2 ? 0xffb347 : 0xff6a2a, 0.75));
      f.position.set(fx + 0.45, 0.4, fz - 0.55 + i * 0.18);
      g.add(f);
      flames.push(f);
    }
    for (let i = 0; i < 4; i++) {
      const log = mesh(displace(new T.CylinderGeometry(0.08, 0.09, 1.1, 12, 4), 0.015, 8, i), pbr("palm_tree_bark", { color: 0x5a4030 }), fx + 0.45, 0.13 + (i === 1 ? 0.1 : 0), fz);
      log.rotation.x = Math.PI / 2; log.rotation.z = (i - 1.5) * 0.25;
      g.add(log);
    }
    const embers = sparkles({ count: 40, radius: 0.35, height: 1.6, color: 0xff9a3c, size: 0.04, rise: 0.6, swirl: 0.6, seed: 5, funnel: true });
    embers.position.set(fx + 0.45, 0.2, fz);
    g.add(embers);
    const fireGlow = glow(0xff8a3a, 3.2, 0.6);
    fireGlow.position.set(fx + 0.9, 0.8, fz);
    g.add(fireGlow);
    const fireLight = new T.PointLight(0xff8a3a, 16, 10, 1.6);
    fireLight.position.set(fx + 1.2, 1.0, fz);
    fireLight.castShadow = true;
    fireLight.shadow.mapSize.set(1024, 1024);
    g.add(fireLight);
    put("wooden_bucket_01", { height: 0.4 }, fx + 0.9, 0, fz + 1.6, 0.3);
    put("wicker_basket_01", { height: 0.45 }, fx + 0.9, 0, fz - 1.6, 1.2);

    // 兩張長桌（左 A、右 B）與長凳、桌上的酒杯、蠟燭、金幣
    const TX = 3.1, TZ = -2.4, TL = 4.6;
    const candles = [];
    const gold = phys(0xe8b84a, { metalness: 1, roughness: 0.25, clearcoat: 0.5 });
    for (const s of [-1, 1]) {
      const t = new T.Group();
      const top = mesh(boxUV(rbox(1.3, 0.12, TL, 0.03), 0.7), tableM, 0, 0.95, 0);
      t.add(top);
      for (const dz of [-TL / 2 + 0.4, TL / 2 - 0.4]) {
        for (const dx of [-0.45, 0.45]) { const leg = mesh(boxUV(new T.BoxGeometry(0.12, 0.9, 0.12), 1), beamM, dx, 0.45, dz); leg.rotation.z = dx > 0 ? -0.08 : 0.08; t.add(leg); }
        t.add(mesh(boxUV(new T.BoxGeometry(1.0, 0.1, 0.1), 1), beamM, 0, 0.22, dz));
      }
      t.add(mesh(boxUV(new T.BoxGeometry(0.1, 0.1, TL - 0.8), 1), beamM, 0, 0.22, 0));
      const bench = mesh(boxUV(rbox(0.45, 0.09, TL - 0.3, 0.02), 0.7), tableM, -s * 1.05, 0.5, 0);
      t.add(bench);
      for (const dz of [-TL / 2 + 0.4, 0, TL / 2 - 0.4]) for (const dx of [-0.15, 0.15]) t.add(mesh(new T.BoxGeometry(0.08, 0.48, 0.08), beamM, -s * 1.05 + dx, 0.24, dz));
      for (let i = 0; i < 5; i++) {
        const m = mug(0.24);
        m.position.set((r() - 0.5) * 0.6, 1.01, -TL / 2 + 0.5 + i * 0.9);
        m.rotation.y = r() * 6;
        t.add(m);
      }
      for (let i = 0; i < 3; i++) {
        const pile = new T.Group();
        for (let k = 0; k < 4 + Math.floor(r() * 5); k++) {
          const coin = mesh(new T.CylinderGeometry(0.085, 0.085, 0.022, 28), gold, (r() - 0.5) * 0.04, k * 0.023, (r() - 0.5) * 0.04);
          coin.rotation.set((r() - 0.5) * 0.08, 0, (r() - 0.5) * 0.08);
          pile.add(coin);
        }
        pile.position.set(s * 0.35 * (i % 2 ? 1 : -1), 1.02, -1.4 + i * 1.3);
        t.add(pile);
      }
      // 蠟燭：燭台＋滴下的蠟
      const holder = mesh(lathe([[0.1, 0], [0.1, 0.015], [0.03, 0.03], [0.025, 0.09], [0.06, 0.1], [0.06, 0.115], [0.001, 0.115]], 24), BRASS(), 0, 1.01, 0.2);
      t.add(holder);
      const wax = mesh(lathe([[0.04, 0], [0.041, 0.12], [0.038, 0.2], [0.02, 0.215], [0.001, 0.21]], 20), phys(0xf4ead0, { roughness: 0.5, sheen: 0.5 }), 0, 1.125, 0.2);
      t.add(wax);
      const fl = flame(0.02);
      fl.position.set(0, 1.37, 0.2);
      t.add(fl);
      candles.push(fl);
      t.position.set(s * TX, 0, TZ);
      g.add(t);
    }

    // 掛燈：兩張長桌上方各一盞吊燈（真模型），鐵鍊
    const lamps = [];
    for (const s of [-1, 1]) {
      const lamp = new T.Group();
      for (let k = 0; k < 10; k++) {
        const link = mesh(new T.TorusGeometry(0.035, 0.009, 6, 12), DARKIRON(), 0, 0.2 + k * 0.11, 0);
        link.rotation.y = k % 2 ? Math.PI / 2 : 0;
        lamp.add(link);
      }
      const ch = slot(() => R("lantern_chandelier_01", { height: 0.9 }), null);
      ch.position.y = -0.75;
      lamp.add(ch);
      const fl = flame(0.05);
      fl.position.y = -0.4;
      lamp.add(fl);
      const light = new T.PointLight(0xffb35c, 18, 12, 1.5);
      light.position.y = -0.45;
      lamp.add(light);
      lamp.position.set(s * TX, H - 1.4, TZ);
      g.add(lamp);
      lamps.push({ lamp, fl, light });
    }

    // 角落：酒桶、木箱、書架、紡車
    [[6.6, -6.2, 0.75], [5.7, -6.4, 0.7], [-6.7, 5.6, 0.7], [6.8, 6.4, 0.7], [-6.6, 6.6, 0.65]].forEach(([x, z, s], i) => {
      const b = barrel(s, 30 + i);
      b.position.set(x, 0, z);
      g.add(b);
    });
    for (const [x, z, s, k] of [[6.2, -5.2, 0.55, 1], [6.25, -5.2, 0.45, 2], [-6.9, 4.6, 0.5, 3]]) {
      const c = crate(s, k);
      c.position.set(x, s / 2 + (k === 2 ? 0.55 : 0), z);
      g.add(c);
    }
    put("wooden_bookshelf_worn", { height: 2.4 }, -W / 2 + 0.35, 0, 6.0, Math.PI / 2);
    put("spinning_wheel_01", { height: 1.1 }, W / 2 - 1.0, 0, 6.2, -2.2);
    put("wooden_stool_01", { height: 0.55 }, W / 2 - 1.8, 0, 5.4, 0.6);

    shadowAll(g);
    [...windows, sign].forEach(o => { o.castShadow = false; });
    flames.forEach(f => { f.castShadow = false; });
    embers.castShadow = false;
    const ph = r() * 6;
    g.userData.update = t => {
      flames.forEach((f, i) => {
        const k = 1 + Math.sin(t * 9 + i * 1.7) * 0.2 + Math.sin(t * 17 + i) * 0.08;
        f.scale.set(1 - (k - 1) * 0.5, k, 1 - (k - 1) * 0.5);
        f.position.y = 0.3 + 0.3 * k * 0.5;
        f.rotation.y = t * (i % 2 ? 1 : -1);
      });
      const flick = 1 + Math.sin(t * 7 + ph) * 0.08 + Math.sin(t * 13.3) * 0.05;
      fireLight.intensity = 16 * flick;
      fireGlow.material.opacity = 0.55 * flick;
      lamps.forEach(({ lamp, light }, i) => {
        lamp.rotation.z = Math.sin(t * 0.9 + i * 2) * 0.03;
        light.intensity = 18 * (1 + Math.sin(t * 5 + i * 3 + ph) * 0.05);
      });
    };
    g.userData.seat = (team, i, n) => {
      const s = team === "A" ? -1 : 1, step = Math.min(1.6, (TL - 0.6) / Math.max(1, n));
      return { x: s * (TX + 1.05), z: TZ + (i - (n - 1) / 2) * step, ry: s < 0 ? Math.PI / 2 - 0.45 : -Math.PI / 2 + 0.45 };
    };
    g.userData.view = { target: [0, 1.6, -2.9], r: 10.2, az: 0, pol: 1.24 };
    return g;
  }

  Object.assign(HQ, { boat, warship, dock, lanternPost, crate, crateStack, barrel, mug, flag, teamBanner, seagull, gullFlock,
    rock, bush, palm, lighthouse, libraryTower, tavern, tavernInterior, archWindow, plankDoor, cloth, clothMat, rope, sagRope, pole,
    flame, jollyRoger, signTexture, WOOD, OLDWOOD, STONE, BRICK, PLASTER, DARKIRON, uvShift, uvSwap, planarUV });
  [["createBoat", boat], ["createDock", dock], ["createLanternPost", lanternPost], ["createCrate", crate], ["createCrateStack", crateStack],
    ["createBarrel", barrel], ["createMug", mug], ["createFlag", flag], ["createTeamBanner", teamBanner], ["createSeagull", seagull],
    ["createGullFlock", gullFlock], ["createRock", rock], ["createBush", bush], ["createPalm", palm], ["createLighthouse", lighthouse],
    ["createLibraryTower", libraryTower], ["createTavern", tavern], ["createTavernInterior", tavernInterior]].forEach(([n, f]) => override(n, f));
})(window);
