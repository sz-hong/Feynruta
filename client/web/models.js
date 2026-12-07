/* 拱心群島 3D 模型庫（全部以程式建模，不需外部模型檔）
 *
 * 需要先載入 three.min.js（r160，全域 THREE）。所有模型掛在 window.FEYN 底下：
 *
 *   const env = FEYN.createEnvironment(scene);   // 天空、海面、光源、霧
 *   const stone = FEYN.createStone({ verdict: "ok", chain: false });
 *   scene.add(stone);
 *   // 每一幀：FEYN.animate(scene, 秒數)  ← 呼叫所有模型的 userData.update(t)
 *
 * 風格：低多邊形（flatShading）＋黃昏光線，判定顏色與遊戲畫面的圖例一致。
 * 詳細說明見 client/web/MODELS.md。
 */
(function (global) {
  "use strict";
  const T = global.THREE;

  // ------------------------------------------------------------------ 共用工具
  const VERDICT_COLORS = { ok: 0x3fbf6f, partial: 0xe8c547, wrong: 0xe05555, pending: 0x9aa3ad, irrelevant: 0x8fc4e8 };
  const TEAM_COLORS = { A: 0x5b6ee1, B: 0xe07b39 };

  function rng(seed) {
    let a = (seed >>> 0) || 1;
    return function () {
      a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  function hash2(x, y, seed) {
    let h = Math.imul(x | 0, 374761393) ^ Math.imul(y | 0, 668265263) ^ Math.imul(seed | 0, 982451653);
    h = Math.imul(h ^ (h >>> 13), 1274126177);
    h ^= h >>> 16;
    return (h >>> 0) / 4294967295;
  }
  function noise2(x, y, seed) {
    const xi = Math.floor(x), yi = Math.floor(y), xf = x - xi, yf = y - yi;
    const u = xf * xf * (3 - 2 * xf), v = yf * yf * (3 - 2 * yf);
    const a = hash2(xi, yi, seed), b = hash2(xi + 1, yi, seed), c = hash2(xi, yi + 1, seed), d = hash2(xi + 1, yi + 1, seed);
    return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v;
  }
  function fbm(x, y, seed) {
    return noise2(x, y, seed) * 0.6 + noise2(x * 2.1, y * 2.1, seed + 7) * 0.3 + noise2(x * 4.3, y * 4.3, seed + 13) * 0.1;
  }
  const lerp = (a, b, k) => a + (b - a) * k;
  const smooth = (e0, e1, x) => { const k = Math.min(1, Math.max(0, (x - e0) / (e1 - e0))); return k * k * (3 - 2 * k); };

  function mat(color, opts) {
    return new T.MeshStandardMaterial(Object.assign({ color, flatShading: true, roughness: 0.85, metalness: 0 }, opts || {}));
  }
  function shadow(obj, cast = true, receive = true) {
    obj.traverse(o => { if (o.isMesh) { o.castShadow = cast; o.receiveShadow = receive; } });
    return obj;
  }
  function makeCanvasTexture(w, h, draw) {
    const c = document.createElement("canvas");
    c.width = w; c.height = h;
    draw(c.getContext("2d"), w, h);
    const tex = new T.CanvasTexture(c);
    tex.colorSpace = T.SRGBColorSpace;
    tex.anisotropy = 4;
    return tex;
  }
  const cssHex = hex => "#" + hex.toString(16).padStart(6, "0");

  let _glowTex = null;
  function glowTexture() {
    if (!_glowTex) {
      _glowTex = makeCanvasTexture(128, 128, (ctx, s) => {
        const g = ctx.createRadialGradient(s / 2, s / 2, 0, s / 2, s / 2, s / 2);
        g.addColorStop(0, "rgba(255,255,255,1)");
        g.addColorStop(0.25, "rgba(255,255,255,0.55)");
        g.addColorStop(1, "rgba(255,255,255,0)");
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, s, s);
      });
    }
    return _glowTex;
  }
  function createGlow(color, size, opacity) {
    const sp = new T.Sprite(new T.SpriteMaterial({
      map: glowTexture(), color, transparent: true, opacity, depthWrite: false, blending: T.AdditiveBlending,
    }));
    sp.scale.setScalar(size);
    return sp;
  }

  /** 每一幀呼叫：走訪 root，執行所有 userData.update(t)。 */
  function animate(root, t) {
    // 先收集再執行：update 內可能把自己從場景移除（例如光點爆發結束）
    const fns = [];
    root.traverse(o => { if (o.userData && typeof o.userData.update === "function") fns.push(o.userData.update); });
    for (const fn of fns) fn(t);
  }

  // ------------------------------------------------------------------ 環境：天空、海、光
  function createSky(opts = {}) {
    const sunDir = (opts.sunDir || new T.Vector3(-0.55, 0.1, -0.83)).clone().normalize();
    const uniforms = {
      top: { value: new T.Color(opts.top ?? 0x0b1631) },
      mid: { value: new T.Color(opts.mid ?? 0x2d4f86) },
      horizon: { value: new T.Color(opts.horizon ?? 0xf0a46c) },
      haze: { value: new T.Color(opts.haze ?? 0x8c90a8) },
      sunColor: { value: new T.Color(0xffd7a0) },
      sunDir: { value: sunDir },
    };
    const m = new T.ShaderMaterial({
      uniforms, side: T.BackSide, depthWrite: false, fog: false,
      vertexShader: `varying vec3 vDir;
        void main(){ vDir = normalize(position); gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
      fragmentShader: `uniform vec3 top, mid, horizon, haze, sunColor; uniform vec3 sunDir; varying vec3 vDir;
        void main(){
          vec3 d = normalize(vDir); float h = d.y;
          vec3 c = mix(haze, horizon, smoothstep(-0.02, 0.06, h));
          c = mix(c, mid, smoothstep(0.06, 0.35, h));
          c = mix(c, top, smoothstep(0.35, 0.9, h));
          float s = max(dot(d, normalize(sunDir)), 0.0);
          c += sunColor * (pow(s, 10.0) * 0.45 + pow(s, 90.0) * 0.6 + smoothstep(0.9993, 0.9996, s) * 2.0);
          gl_FragColor = vec4(c, 1.0);
          #include <tonemapping_fragment>
          #include <colorspace_fragment>
        }`,
    });
    const sky = new T.Mesh(new T.SphereGeometry(190, 32, 16), m);
    sky.renderOrder = -10;

    // 星星：只在上半天空
    const r = rng(42), pts = [];
    for (let i = 0; i < 380; i++) {
      const u = r() * Math.PI * 2, v = 0.25 + r() * 0.75;
      const y = v, rr = Math.sqrt(1 - y * y);
      pts.push(Math.cos(u) * rr * 170, y * 170, Math.sin(u) * rr * 170);
    }
    const sg = new T.BufferGeometry();
    sg.setAttribute("position", new T.Float32BufferAttribute(pts, 3));
    const stars = new T.Points(sg, new T.PointsMaterial({
      color: 0xffffff, size: 1.6, sizeAttenuation: false, transparent: true, opacity: 0.75, fog: false, depthWrite: false,
    }));
    sky.add(stars);
    sky.userData.update = t => { stars.material.opacity = 0.6 + Math.sin(t * 0.7) * 0.15; };
    return sky;
  }

  /**
   * 水面材質：平滑的波浪法線＋細小漣漪（片段著色器擾動法線），反射環境貼圖（天空）與太陽。
   * opts.waves：頂點起伏的高度（湖面 0）；opts.ripple：漣漪強度；其他欄位照 MeshStandardMaterial。
   */
  const waterTime = { value: 0 };
  function waterMaterial(opts = {}) {
    const { waves = 1, ripple = 1, ...rest } = opts;
    const m = new T.MeshStandardMaterial(Object.assign({
      color: 0x0d5876, roughness: 0.16, metalness: 0, transparent: true, opacity: 0.92, envMapIntensity: 0.45,
    }, rest));
    m.onBeforeCompile = sh => {
      sh.uniforms.uTime = waterTime;
      sh.uniforms.uWaves = { value: waves };
      sh.uniforms.uRipple = { value: ripple };
      sh.vertexShader = "uniform float uTime; uniform float uWaves; varying vec3 vWPos;\n" + sh.vertexShader
        .replace("#include <beginnormal_vertex>", `#include <beginnormal_vertex>
          float a1 = position.x * 0.35 + uTime * 1.2, a2 = position.z * 0.5 + uTime * 0.9, a3 = (position.x + position.z) * 0.9 + uTime * 1.7;
          float dx = (cos(a1) * 0.35 * 0.12 + cos(a3) * 0.9 * 0.05) * uWaves;
          float dz = (cos(a2) * 0.5 * 0.10 + cos(a3) * 0.9 * 0.05) * uWaves;
          objectNormal = normalize(vec3(-dx, 1.0, -dz));`)
        .replace("#include <begin_vertex>", `#include <begin_vertex>
          transformed.y += (sin(a1) * 0.12 + sin(a2) * 0.10 + sin(a3) * 0.05) * uWaves;`)
        .replace("#include <worldpos_vertex>", `#include <worldpos_vertex>
          vWPos = (modelMatrix * vec4(transformed, 1.0)).xyz;`);
      sh.fragmentShader = "uniform float uTime; uniform float uRipple; varying vec3 vWPos;\n" + sh.fragmentShader
        .replace("#include <normal_fragment_maps>", `#include <normal_fragment_maps>
          vec2 p = vWPos.xz;
          vec2 g = vec2(cos(p.x * 2.3 + p.y * 0.7 + uTime * 2.1), cos(p.y * 2.9 - p.x * 0.5 + uTime * 1.7)) * 0.55
                 + vec2(cos(p.x * 5.1 - p.y * 3.3 - uTime * 2.9), cos(p.y * 6.3 + p.x * 2.1 + uTime * 2.4)) * 0.3
                 + vec2(cos(p.x * 11.0 + p.y * 7.0 + uTime * 3.7), cos(p.y * 13.0 - p.x * 5.0 - uTime * 3.1)) * 0.15;
          float fade = 1.0 - smoothstep(25.0, 90.0, length(vWPos - cameraPosition));   // 遠處不要閃
          normal = normalize(normal - (viewMatrix * vec4(g.x, 0.0, g.y, 0.0)).xyz * 0.16 * uRipple * fade);`);
    };
    m.customProgramCacheKey = () => "feyn-water";
    return m;
  }

  function createOcean(opts = {}) {
    const size = opts.size ?? 240, seg = opts.segments ?? 150;
    const geo = new T.PlaneGeometry(size, size, seg, seg);
    geo.rotateX(-Math.PI / 2);
    const sea = new T.Mesh(geo, waterMaterial({ color: opts.color ?? 0x0f5a78 }));
    sea.receiveShadow = true;
    sea.userData.update = t => { waterTime.value = t; };
    return sea;
  }

  /** 一次建好天空、海、光、霧，回傳 { sky, ocean, sun, hemi }。 */
  function createEnvironment(scene, opts = {}) {
    const haze = 0x8c90a8;
    scene.fog = new T.Fog(haze, opts.fogNear ?? 40, opts.fogFar ?? 140);
    scene.background = new T.Color(haze);
    const sky = createSky({ haze });
    scene.add(sky);
    const hemi = new T.HemisphereLight(0xc4d6ff, 0x3a4636, 1.25);
    scene.add(hemi);
    const sun = new T.DirectionalLight(0xffdcb4, 2.4);
    sun.position.set(-14, 18, 9);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    const sc = sun.shadow.camera;
    sc.left = -24; sc.right = 24; sc.top = 20; sc.bottom = -20; sc.near = 1; sc.far = 70;
    sun.shadow.bias = -0.0006;
    sun.shadow.normalBias = 0.02;
    scene.add(sun);
    const rim = new T.DirectionalLight(0xffb07a, 0.9);   // 背後的夕陽輪廓光
    rim.position.set(-20, 6, -30);
    scene.add(rim);
    let ocean = null;
    if (opts.ocean !== false) {
      // 有 env_realistic.js 時用 three.js 的反射海面，否則用原本的波浪海面
      const real = global.FEYN && global.FEYN.createRealWater;
      ocean = (real && real()) || createOcean();
      scene.add(ocean);
    }
    return { sky, ocean, sun, hemi, rim, sunOffset: sun.position.clone() };
  }

  // ------------------------------------------------------------------ Kenney Nature Kit（CC0）
  // kenney_nature.js 由 GLB 轉成的資料（window.FEYN_KENNEY_DATA）。沒載入時 kenney() 回傳 null，
  // 島嶼會改用下方程式建模的植物與石頭。
  const KENNEY_TINT = {   // 把 Kenney 的配色調成與場景一致（null＝保留原色）
    leafsGreen: 0x3f9a45, grass: 0x6aa64c, leafs: 0x4a9a42, woodBark: 0x8b6a45, dirt: 0x8b6a45,
  };
  const _kenneyCache = {}, _kenneyMats = {};
  function b64ToArray(str, Type) {
    const bin = atob(str), buf = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
    return new Type(buf.buffer);
  }
  function kenneyAvailable(name) {
    const d = global.FEYN_KENNEY_DATA;
    return !!d && (name === undefined || !!d[name]);
  }
  function kenneyNames() { return Object.keys(global.FEYN_KENNEY_DATA || {}); }
  /**
   * 取得一個 Kenney 模型（新的 Group，幾何與材質共用）。
   * opts.height：等比縮放到指定高度；opts.tint === false：保留原始配色。
   */
  function kenney(name, opts = {}) {
    if (!kenneyAvailable(name)) return null;
    if (!_kenneyCache[name]) {
      _kenneyCache[name] = global.FEYN_KENNEY_DATA[name].map(p => {
        const geo = new T.BufferGeometry();
        geo.setAttribute("position", new T.BufferAttribute(b64ToArray(p.pos, Float32Array), 3));
        geo.setAttribute("normal", new T.BufferAttribute(b64ToArray(p.nrm, Float32Array), 3));
        geo.setIndex(new T.BufferAttribute(b64ToArray(p.idx, p.i32 ? Uint32Array : Uint16Array), 1));
        return { geo, mat: p.mat, color: p.color };
      });
    }
    const g = new T.Group();
    for (const part of _kenneyCache[name]) {
      const tint = opts.tint === false ? null : KENNEY_TINT[part.mat];
      const key = part.mat + "|" + (tint ?? part.color.join(","));
      if (!_kenneyMats[key]) {
        const c = tint != null ? new T.Color(tint) : new T.Color().setRGB(...part.color, T.SRGBColorSpace);
        _kenneyMats[key] = mat(c, { flatShading: true, roughness: 0.9, metalness: 0, side: /leaf|grass|flower|plant/i.test(part.mat) ? T.DoubleSide : T.FrontSide });
      }
      g.add(new T.Mesh(part.geo, _kenneyMats[key]));
    }
    if (opts.height) {
      const box = new T.Box3().setFromObject(g), h = box.max.y - box.min.y;
      if (h > 0) g.scale.setScalar(opts.height / h);
    }
    g.name = "kenney:" + name;
    return shadow(g);
  }
  /** 讓樹木隨風擺動（以底部為支點）。 */
  function swaying(obj, amount = 0.035) {
    const pivot = new T.Group(), ph = Math.random() * 10;
    pivot.add(obj);
    pivot.userData.update = t => {
      pivot.rotation.z = Math.sin(t * 1.1 + ph) * amount;
      pivot.rotation.x = Math.sin(t * 0.8 + ph * 1.7) * amount * 0.6;
    };
    return pivot;
  }
  // createIsland 的寫實樹：[模型名稱, 相對椰子樹高度的倍率]
  const REAL_TREES = [["island_tree_01", 0.8], ["island_tree_02", 0.75], ["tree_small_02", 0.8], ["jacaranda_tree", 0.9]];
  const KENNEY_SETS = {
    palms: ["tree_palmDetailedTall", "tree_palmDetailedShort", "tree_palmBend", "tree_palmTall"],
    bushes: ["plant_bushDetailed", "plant_bushLarge", "plant_bushSmall"],
    ground: ["grass_large", "grass", "flower_redA", "flower_yellowA", "flower_purpleA", "mushroom_redGroup"],
    rocks: ["rock_smallA", "rock_smallC", "stone_smallA", "rock_tallA"],
  };

  // ------------------------------------------------------------------ 地形與植物
  function createRock(size = 0.5, seed = 1, color = 0x8d8478) {
    const geo = new T.DodecahedronGeometry(size, 0);
    const pos = geo.attributes.position, cache = {}, r = rng(seed);
    for (let i = 0; i < pos.count; i++) {
      const k = pos.getX(i).toFixed(3) + "," + pos.getY(i).toFixed(3) + "," + pos.getZ(i).toFixed(3);
      if (cache[k] === undefined) cache[k] = 0.72 + r() * 0.5;
      const s = cache[k];
      pos.setXYZ(i, pos.getX(i) * s, pos.getY(i) * s * 0.7, pos.getZ(i) * s);
    }
    geo.computeVertexNormals();
    const c = new T.Color(color).offsetHSL(0, 0, (r() - 0.5) * 0.08);
    return shadow(new T.Mesh(geo, mat(c)));
  }

  function leafGeometry(len, width, droop) {
    const n = 8, pos = [];
    const pt = (s, side) => {
      const w = width * Math.sin(Math.PI * Math.pow(s, 0.75)) * 0.5;
      const x = len * s, y = len * (0.35 * s - droop * s * s);
      return [x, y + (side === 0 ? w * 0.25 : 0), side * w];
    };
    for (let i = 0; i < n; i++) {
      const s0 = i / n, s1 = (i + 1) / n;
      for (const side of [-1, 1]) {
        const a = pt(s0, 0), b = pt(s1, 0), c = pt(s0, side), d = pt(s1, side);
        pos.push(...a, ...c, ...b, ...b, ...c, ...d);
      }
    }
    const g = new T.BufferGeometry();
    g.setAttribute("position", new T.Float32BufferAttribute(pos, 3));
    g.computeVertexNormals();
    return g;
  }

  function createPalm(opts = {}) {
    const seed = opts.seed ?? 1, r = rng(seed), height = opts.height ?? 2.2;
    const g = new T.Group();
    const lean = (r() - 0.3) * 0.7, segN = 7;
    const pts = [];
    for (let i = 0; i <= segN; i++) { const t = i / segN; pts.push(new T.Vector3(lean * t * t * height * 0.55, height * t, 0)); }
    const barkA = mat(0x8b6a45), barkB = mat(0x74573a), up = new T.Vector3(0, 1, 0);
    for (let i = 0; i < segN; i++) {
      const a = pts[i], b = pts[i + 1], t = i / segN;
      const len = a.distanceTo(b);
      const rb = 0.13 * (1 - 0.4 * t), rt = rb * 0.8;
      const seg = new T.Mesh(new T.CylinderGeometry(rt, rb, len * 1.04, 7), i % 2 ? barkA : barkB);
      seg.position.copy(a).add(b).multiplyScalar(0.5);
      seg.quaternion.setFromUnitVectors(up, b.clone().sub(a).normalize());
      g.add(seg);
    }
    const crown = new T.Group();
    crown.position.copy(pts[segN]);
    g.add(crown);
    const leafMats = [mat(0x3f8f3a, { side: T.DoubleSide }), mat(0x4fa043, { side: T.DoubleSide }), mat(0x5aa94a, { side: T.DoubleSide })];
    const leaves = 7 + Math.floor(r() * 2);
    for (let i = 0; i < leaves; i++) {
      const leaf = new T.Mesh(leafGeometry(1.0 + r() * 0.45, 0.42, 0.75 + r() * 0.35), leafMats[i % 3]);
      leaf.rotation.y = (i / leaves) * Math.PI * 2 + r() * 0.3;
      leaf.rotation.z = (r() - 0.5) * 0.3;
      crown.add(leaf);
    }
    const nutMat = mat(0x5a3d22);
    for (let i = 0; i < 3; i++) {
      const nut = new T.Mesh(new T.IcosahedronGeometry(0.09, 0), nutMat);
      nut.position.set(Math.cos(i * 2.1) * 0.12, -0.1, Math.sin(i * 2.1) * 0.12);
      crown.add(nut);
    }
    g.rotation.y = r() * Math.PI * 2;
    const phase = r() * 10;
    crown.userData.update = t => {
      crown.rotation.z = Math.sin(t * 1.2 + phase) * 0.06;
      crown.rotation.x = Math.sin(t * 0.9 + phase * 1.3) * 0.04;
    };
    return shadow(g);
  }

  function createBush(seed = 1) {
    const r = rng(seed), g = new T.Group();
    const greens = [0x4e8f3c, 0x5d9e45, 0x3f7d33];
    for (let i = 0; i < 3 + Math.floor(r() * 2); i++) {
      const s = 0.22 + r() * 0.18;
      const m = new T.Mesh(new T.IcosahedronGeometry(s, 0), mat(greens[i % 3]));
      m.position.set((r() - 0.5) * 0.4, s * 0.7, (r() - 0.5) * 0.4);
      g.add(m);
    }
    if (r() < 0.6) {   // 小花
      const fc = [0xf2d24b, 0xf08aa0, 0xffffff][Math.floor(r() * 3)];
      for (let i = 0; i < 4; i++) {
        const f = new T.Mesh(new T.OctahedronGeometry(0.05, 0), mat(fc, { emissive: fc, emissiveIntensity: 0.15 }));
        f.position.set((r() - 0.5) * 0.5, 0.35 + r() * 0.2, (r() - 0.5) * 0.5);
        g.add(f);
      }
    }
    return shadow(g);
  }

  // 岸邊（createIsland 的 finishIsland）：aR = 0 在岸線、1 在外緣。近岸是淺綠松石色的沙洲（越往外越透明，
  // 蓋住水下島身的暗色），上面有一條條往外推的白浪，岸線本身一圈碎浪。
  const _shoreTime = { value: 0 };
  let _shoreMat = null;
  function shoreMaterial() {
    if (_shoreMat) return _shoreMat;
    _shoreMat = new T.ShaderMaterial({
      uniforms: { uTime: _shoreTime, uShoal: { value: new T.Color(0x8fd6c4) }, uFoam: { value: new T.Color(0xf4fbff) } },
      vertexShader: `attribute float aR; varying float vR; varying vec2 vXZ;
        void main(){ vR = aR; vec4 w = modelMatrix * vec4(position, 1.0); vXZ = w.xz; gl_Position = projectionMatrix * viewMatrix * w; }`,
      fragmentShader: `uniform float uTime; uniform vec3 uShoal, uFoam; varying float vR; varying vec2 vXZ;
        float h(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
        float n(vec2 p){ vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
          return mix(mix(h(i), h(i + vec2(1, 0)), f.x), mix(h(i + vec2(0, 1)), h(i + 1.0), f.x), f.y); }
        void main(){
          float t = vR;
          float shoal = 0.5 * (1.0 - smoothstep(0.25, 1.0, t));
          float wob = n(vXZ * 1.1 + uTime * 0.04);
          float band = fract(t * 2.4 - uTime * 0.16 + wob * 0.45);
          float line = smoothstep(0.0, 0.05, band) * (1.0 - smoothstep(0.05, 0.2, band)) * (1.0 - smoothstep(0.1, 0.5, t));
          float shore = 1.0 - smoothstep(0.02, 0.12, t);
          float grain = n(vXZ * 7.0 + vec2(0.0, uTime * 0.35));
          float foam = clamp((shore * 0.95 + line * 0.75) * (0.45 + 0.55 * grain), 0.0, 1.0);
          gl_FragColor = vec4(mix(uShoal, uFoam, foam), clamp(shoal + foam * 0.8, 0.0, 0.92));
          #include <tonemapping_fragment>
          #include <colorspace_fragment>
        }`,
      transparent: true, depthWrite: false, side: T.DoubleSide,
    });
    return _shoreMat;
  }

  /**
   * 低多邊形島嶼。中央有小丘、外圍是平台、沙灘，再往外沒入海中。
   * opts: radius, height(平台高度), hill, seed, palms, bushes, rocks, avoid(x,z)→true 表示該處不放植物
   * 回傳的 group.userData.heightAt(x, z) 可查詢本地座標的地面高度。
   */
  function createIsland(opts = {}) {
    const R = opts.radius ?? 4.5, H = opts.height ?? 1.2, hill = opts.hill ?? 0.9, seed = opts.seed ?? 1;
    const r = rng(seed), outer = 1.45, rings = 24, segs = 60;
    // 網格只畫到岸外一點點（約 1.15 R，水深約 0.3）：更外面的水下島身透過半透明海面看是一圈黑影，
    // 改由岸邊的沙洲漸層（shoreMaterial）表現淺灘。heightAt 仍照完整的剖面。
    const meshRings = Math.ceil(rings * 1.12 / outer);
    const jitter = a => 1 + (noise2(Math.cos(a) * 1.4 + 5, Math.sin(a) * 1.4 + 5, seed) - 0.5) * 0.32;
    function profile(rn, x, z) {
      const bump = (fbm(x * 0.45 + seed * 3.1, z * 0.45, seed) - 0.5);
      const plateau = H + bump * 0.3;
      if (rn < 0.68) return plateau + hill * Math.pow(1 - rn / 0.68, 2) + bump * 0.5 * (1 - rn / 0.68);
      if (rn < 0.84) return lerp(plateau, 0.3, smooth(0.68, 0.84, rn));
      if (rn < 1.0) return lerp(0.3, 0.02, smooth(0.84, 1.0, rn));
      return lerp(0.02, -1.7, smooth(1.0, outer, rn));
    }
    function heightAt(x, z) {
      const a = Math.atan2(z, x), rn = Math.hypot(x, z) / (R * jitter(a));
      return profile(rn, x, z);
    }
    // 極座標網格
    const grid = [];
    for (let i = 0; i <= rings; i++) {
      const row = [];
      const rn = (i / rings) * outer;
      const n = i === 0 ? 1 : segs;
      for (let j = 0; j < n; j++) {
        const a = (j / segs) * Math.PI * 2 + (i > 0 && i < rings ? (hash2(i, j, seed) - 0.5) * 0.06 : 0);
        const rr = rn * R * jitter(a) * (i > 0 && i < rings ? 1 + (hash2(j, i, seed + 1) - 0.5) * 0.05 : 1);
        const x = Math.cos(a) * rr, z = Math.sin(a) * rr;
        row.push(new T.Vector3(x, profile(rn, x, z), z));
      }
      grid.push(row);
    }
    const terrainMat = opts.realistic !== false && global.FEYN && global.FEYN.terrainMaterial;
    if (terrainMat) {
      // 寫實版：頂點共用（平滑法線），依高度與坡度混合沙、草、森林、岩的貼圖（env_realistic.js）
      const g0 = new T.Group(), idx = [], verts = [];
      grid.forEach(row => row.forEach(v => verts.push(v.x, v.y, v.z)));
      const id = (i, j) => (i === 0 ? 0 : 1 + (i - 1) * segs + (j % segs));
      for (let j = 0; j < segs; j++) idx.push(0, id(1, j + 1), id(1, j));
      for (let i = 1; i < meshRings; i++) {
        for (let j = 0; j < segs; j++) idx.push(id(i, j), id(i, j + 1), id(i + 1, j), id(i, j + 1), id(i + 1, j + 1), id(i + 1, j));
      }
      const geo = new T.BufferGeometry();
      geo.setAttribute("position", new T.Float32BufferAttribute(verts, 3));
      geo.setIndex(idx);
      geo.computeVertexNormals();
      const deep = new T.Color(0x7cc2b4), white = new T.Color(1, 1, 1), green = new T.Color(0xcfe6a6);
      global.FEYN.applyTerrainWeights(geo, (x, y, z, ny) => {
        const sand = smooth(0.52, 0.3, y), rock = smooth(0.82, 0.62, ny) * (1 - sand);
        const rest = 1 - sand - rock, forest = smooth(0.35, 0.75, fbm(x * 0.5 + seed, z * 0.5, seed + 3)) * 0.8;
        const tint = white.clone().lerp(green, rest).lerp(deep, smooth(-0.1, -1.3, y));   // 草地偏綠、水下偏藍綠
        return { w: [rest * (1 - forest), rest * forest, sand, 0, rock, 0], tint };
      });
      const ground = new T.Mesh(geo, terrainMat());
      ground.receiveShadow = true; ground.castShadow = true;
      g0.add(ground);
      return finishIsland(g0);
    }
    const pos = [];
    const tri = (a, b, c) => pos.push(a.x, a.y, a.z, b.x, b.y, b.z, c.x, c.y, c.z);
    for (let j = 0; j < segs; j++) tri(grid[0][0], grid[1][(j + 1) % segs], grid[1][j]);
    for (let i = 1; i < meshRings; i++) {
      for (let j = 0; j < segs; j++) {
        const a = grid[i][j], b = grid[i][(j + 1) % segs], c = grid[i + 1][j], d = grid[i + 1][(j + 1) % segs];
        tri(a, b, c); tri(b, d, c);
      }
    }
    const geo = new T.BufferGeometry();
    geo.setAttribute("position", new T.Float32BufferAttribute(pos, 3));
    geo.computeVertexNormals();
    // 每個三角形依高度與坡度上色
    const nrm = geo.attributes.normal, cols = [], c = new T.Color(), A = new T.Vector3(), B = new T.Vector3(), C = new T.Vector3();
    const P = {
      deep: new T.Color(0x6fb8aa), wet: new T.Color(0xc9b47e), sand: [0xf0dca4, 0xe7d095, 0xf4e3b2],
      rock: [0x9b8f80, 0x857a6e, 0xa59a88], grass: [0x7cb85a, 0x6aa64c, 0x8cc466, 0x74b052], top: [0x5f9a45, 0x6ba84d],
    };
    for (let f = 0; f < pos.length / 9; f++) {
      A.fromArray(pos, f * 9); B.fromArray(pos, f * 9 + 3); C.fromArray(pos, f * 9 + 6);
      const h = (A.y + B.y + C.y) / 3;
      const ny = Math.abs((nrm.getY(f * 3) + nrm.getY(f * 3 + 1) + nrm.getY(f * 3 + 2)) / 3);
      const pick = arr => arr[Math.floor(hash2(f, 3, seed) * arr.length)];
      if (h < -0.12) c.copy(P.wet).lerp(P.deep, smooth(-0.12, -1.3, h));
      else if (h < 0.38) c.setHex(pick(P.sand));
      else if (ny < 0.72) c.setHex(pick(P.rock));
      else if (h > H + hill * 0.45) c.setHex(pick(P.top));
      else c.setHex(pick(P.grass));
      for (let k = 0; k < 3; k++) cols.push(c.r, c.g, c.b);
    }
    geo.setAttribute("color", new T.Float32BufferAttribute(cols, 3));
    const ground = new T.Mesh(geo, new T.MeshStandardMaterial({ vertexColors: true, flatShading: true, roughness: 0.95 }));
    ground.receiveShadow = true; ground.castShadow = true;
    const g1 = new T.Group();
    g1.add(ground);
    return finishIsland(g1);

    function finishIsland(g) {
    // 島與海的交界：淺色水下沙洲漸層＋往外推的白浪（一個網格、一個 draw call；材質所有島共用）
    const foamPos = [], foamR = [], fsegs = 90, BAND = [0.94, 1.42];
    for (let j = 0; j < fsegs; j++) {
      const a0 = (j / fsegs) * Math.PI * 2, a1 = ((j + 1) / fsegs) * Math.PI * 2;
      const p = (a, k) => [Math.cos(a) * R * jitter(a) * k, 0, Math.sin(a) * R * jitter(a) * k];
      const i0 = p(a0, BAND[0]), o0 = p(a0, BAND[1]), i1 = p(a1, BAND[0]), o1 = p(a1, BAND[1]);
      foamPos.push(...i0, ...o0, ...i1, ...i1, ...o0, ...o1);
      foamR.push(0, 1, 0, 0, 1, 1);
    }
    const fg = new T.BufferGeometry();
    fg.setAttribute("position", new T.Float32BufferAttribute(foamPos, 3));
    fg.setAttribute("aR", new T.Float32BufferAttribute(foamR, 1));
    const foam = new T.Mesh(fg, shoreMaterial());
    foam.position.y = 0.04;
    foam.renderOrder = 1;                 // 畫在海面之後
    g.add(foam);
    foam.userData.update = t => { _shoreTime.value = t; };
    r();                                  // 原本浪花的相位用掉一個亂數；保留，島上植物的位置才不會變

    // 植物與石頭
    const avoid = opts.avoid || (() => false);
    function scatter(count, rnMin, rnMax, make, tries = 40) {
      let placed = 0;
      for (let k = 0; k < count * tries && placed < count; k++) {
        const a = r() * Math.PI * 2, rn = lerp(rnMin, rnMax, Math.sqrt(r()));
        const rr = rn * R * jitter(a), x = Math.cos(a) * rr, z = Math.sin(a) * rr;
        if (avoid(x, z)) continue;
        const o = make(placed);
        o.position.set(x, heightAt(x, z) - 0.05, z);
        g.add(o);
        placed++;
      }
    }
    const useKenney = opts.kenney !== false && kenneyAvailable();
    const pick = arr => arr[Math.floor(r() * arr.length)];
    const spin = o => { o.rotation.y = r() * Math.PI * 2; return o; };
    if (useKenney) {
      // 樹：有寫實模型（env_realistic.js）時換成 Poly Haven 的闊葉樹，載入前先放 Kenney 的椰子樹
      const FX = global.FEYN || {}, realTrees = opts.realTrees !== false && FX.realSlot && FX.realModel;
      scatter(opts.palms ?? 4, 0.35, 0.82, () => {
        const h = 2.3 + r() * 1.0, palm = kenney(pick(KENNEY_SETS.palms), { height: h });
        const [name, k] = REAL_TREES[Math.floor((h - 2.3) * 997) % REAL_TREES.length];   // 不多抽亂數，島上其他東西的位置不變
        const tree = realTrees ? FX.realSlot(() => FX.realModel(name, { height: h * k }), palm) : palm;
        return spin(swaying(tree, realTrees ? 0.02 : 0.035));
      });
      // 中／高畫質（models_hq.js）：灌木、地被、石頭也換成寫實的；亂數照樣抽，島上的配置不變
      const hqOn = !!(FX.hq && FX.hq.wanted());
      const GROUND = [["fern_02", 1.6], ["flower_gazania", 1.4], ["shrub_03", 1.5], ["nettle_plant", 1.8]];
      scatter(opts.bushes ?? 6, 0.15, 0.8, i => {
        const name = pick(KENNEY_SETS.bushes), h = 0.45 + r() * 0.35;
        return spin(hqOn ? FX.createBush(seed * 17 + i) : kenney(name, { height: h }));
      });
      scatter(opts.decor ?? 12, 0.1, 0.8, i => {
        const name = pick(KENNEY_SETS.ground), h = 0.22 + r() * 0.18;
        if (!hqOn) return spin(kenney(name, { height: h }));
        const [real, k] = GROUND[i % GROUND.length];
        const fb = FX.createBush(seed * 19 + i);
        return spin(FX.realSlot ? FX.realSlot(() => FX.realModel(real, { variant: i, height: h * k }), fb) : fb);
      });
      scatter(opts.rocks ?? 6, 0.82, 1.05, i => {
        const name = pick(KENNEY_SETS.rocks), h = 0.3 + r() * 0.45;
        return spin(hqOn ? FX.createRock(h * 0.6, seed * 13 + i) : kenney(name, { height: h }));
      });
    } else {
      const FX = global.FEYN || {};   // 經過 FEYN 呼叫：models_hq.js 換掉的寫實版本也會用到
      scatter(opts.palms ?? 4, 0.35, 0.82, i => (FX.createPalm || createPalm)({ seed: seed * 31 + i, height: 1.8 + r() * 0.9 }));
      scatter(opts.bushes ?? 6, 0.15, 0.8, i => (FX.createBush || createBush)(seed * 17 + i));
      scatter(opts.rocks ?? 6, 0.82, 1.05, i => { const k = (FX.createRock || createRock)(0.22 + r() * 0.35, seed * 13 + i); k.rotation.y = r() * 6; return k; });
    }

    g.userData.heightAt = heightAt;
    g.userData.radius = R;
    return g;
    }
  }

  // ------------------------------------------------------------------ 燈塔（提示）
  function beamMaterial(color) {
    return new T.ShaderMaterial({
      uniforms: { color: { value: new T.Color(color) }, opacity: { value: 0.28 } },
      transparent: true, depthWrite: false, blending: T.AdditiveBlending, side: T.DoubleSide,
      vertexShader: `varying float vK; uniform float dummy;
        void main(){ vK = position.y; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
      fragmentShader: `uniform vec3 color; uniform float opacity; varying float vK;
        void main(){ float k = clamp(vK / 9.0 + 0.5, 0.0, 1.0); gl_FragColor = vec4(color, opacity * pow(k, 2.2)); }`,
    });
  }

  function createLighthouse(opts = {}) {
    const g = new T.Group();
    const stone = mat(0x8e877c), red = mat(0xc8302c), white = mat(0xf4efe6), dark = mat(0x2b2f36, { metalness: 0.5, roughness: 0.5 });
    const plinth = new T.Mesh(new T.CylinderGeometry(0.95, 1.12, 0.5, 8), stone);
    plinth.position.y = 0.25;
    g.add(plinth);
    const steps = new T.Mesh(new T.BoxGeometry(0.6, 0.18, 0.5), stone);
    steps.position.set(0, 0.09, 1.1);
    g.add(steps);
    const bands = 6, towerH = 3.6, rBot = 0.74, rTop = 0.46, bh = towerH / bands;
    for (let i = 0; i < bands; i++) {
      const r0 = lerp(rBot, rTop, i / bands), r1 = lerp(rBot, rTop, (i + 1) / bands);
      const band = new T.Mesh(new T.CylinderGeometry(r1, r0, bh, 20), i % 2 ? red : white);
      band.position.y = 0.5 + bh * (i + 0.5);
      g.add(band);
    }
    // 門與窗
    const door = new T.Mesh(new T.BoxGeometry(0.34, 0.55, 0.1), mat(0x5a3a22));
    door.position.set(0, 0.78, rBot - 0.02);
    g.add(door);
    const winMat = mat(0x1c2633, { emissive: 0xffc46b, emissiveIntensity: 0.9 });
    for (let i = 1; i < 5; i++) {
      const rr = lerp(rBot, rTop, (i + 0.5) / bands);
      const w = new T.Mesh(new T.BoxGeometry(0.16, 0.24, 0.08), winMat);
      const a = i * 1.7;
      w.position.set(Math.sin(a) * rr, 0.5 + bh * (i + 0.5), Math.cos(a) * rr);
      w.rotation.y = a;
      g.add(w);
    }
    // 瞭望台與欄杆
    const topY = 0.5 + towerH;
    const deck = new T.Mesh(new T.CylinderGeometry(0.8, 0.66, 0.14, 20), stone);
    deck.position.y = topY + 0.07;
    g.add(deck);
    const rail = new T.Mesh(new T.TorusGeometry(0.76, 0.022, 6, 32), dark);
    rail.rotation.x = Math.PI / 2;
    rail.position.y = topY + 0.42;
    g.add(rail);
    for (let i = 0; i < 14; i++) {
      const a = (i / 14) * Math.PI * 2;
      const p = new T.Mesh(new T.CylinderGeometry(0.015, 0.015, 0.3, 4), dark);
      p.position.set(Math.cos(a) * 0.76, topY + 0.28, Math.sin(a) * 0.76);
      g.add(p);
    }
    // 燈室
    const lampY = topY + 0.5;
    const glass = new T.Mesh(new T.CylinderGeometry(0.4, 0.4, 0.66, 8, 1, true),
      new T.MeshStandardMaterial({ color: 0xfff2c8, emissive: 0xffd27a, emissiveIntensity: 1.6, transparent: true, opacity: 0.55, side: T.DoubleSide, flatShading: true }));
    glass.position.y = lampY;
    g.add(glass);
    for (let i = 0; i < 8; i++) {
      const a = (i / 8) * Math.PI * 2 + Math.PI / 8;
      const p = new T.Mesh(new T.BoxGeometry(0.04, 0.7, 0.04), dark);
      p.position.set(Math.cos(a) * 0.4, lampY, Math.sin(a) * 0.4);
      g.add(p);
    }
    const core = new T.Mesh(new T.IcosahedronGeometry(0.17, 1), new T.MeshBasicMaterial({ color: 0xfff4d0, toneMapped: false }));
    core.position.y = lampY;
    g.add(core);
    const glow = createGlow(0xffd88a, 3.2, 0.8);
    glow.position.y = lampY;
    g.add(glow);
    const roof = new T.Mesh(new T.ConeGeometry(0.56, 0.6, 8), red);
    roof.position.y = lampY + 0.63;
    g.add(roof);
    const finial = new T.Mesh(new T.SphereGeometry(0.08, 8, 6), mat(0xd4a640, { metalness: 0.8, roughness: 0.3 }));
    finial.position.y = lampY + 0.98;
    g.add(finial);
    // 旋轉光束
    const beamLen = 9;
    const pivot = new T.Group();
    pivot.position.y = lampY;
    g.add(pivot);
    const bm = beamMaterial(0xfff1b8);
    for (const s of [1, -1]) {
      const cone = new T.Mesh(new T.ConeGeometry(1.5, beamLen, 24, 1, true), bm);
      cone.rotation.z = s * Math.PI / 2;
      cone.position.x = s * beamLen / 2;
      pivot.add(cone);
    }
    const light = new T.PointLight(0xffc977, 8, 14, 1.6);
    light.position.y = lampY;
    g.add(light);
    const speed = opts.speed ?? 0.7;
    pivot.userData.update = t => {
      pivot.rotation.y = t * speed;
      glow.material.opacity = 0.7 + Math.sin(t * 3.1) * 0.08;
    };
    shadow(g);
    glass.castShadow = false;
    pivot.traverse(o => { o.castShadow = false; o.receiveShadow = false; });
    return g;
  }

  // ------------------------------------------------------------------ 句子石、拱心石
  function trapShape(wb, wt, h) {
    const s = new T.Shape();
    s.moveTo(-wb / 2, -h / 2); s.lineTo(wb / 2, -h / 2); s.lineTo(wt / 2, h / 2); s.lineTo(-wt / 2, h / 2); s.closePath();
    return s;
  }
  function voussoirGeometry(wb, wt, h, d, bevel) {
    const geo = new T.ExtrudeGeometry(trapShape(wb, wt, h), {
      depth: d - 2 * bevel, bevelEnabled: true, bevelThickness: bevel, bevelSize: bevel, bevelSegments: 2,
    });
    geo.translate(0, 0, -(d - 2 * bevel) / 2);
    geo.computeVertexNormals();
    return geo;
  }

  function drawSymbol(ctx, s, verdict, hex) {
    const css = cssHex(hex);
    ctx.clearRect(0, 0, s, s);
    ctx.beginPath(); ctx.arc(s / 2, s / 2, s * 0.43, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(18,22,30,0.62)"; ctx.fill();
    ctx.lineWidth = s * 0.05; ctx.strokeStyle = css; ctx.stroke();
    ctx.lineCap = "round"; ctx.lineJoin = "round"; ctx.strokeStyle = css; ctx.fillStyle = css;
    ctx.shadowColor = css; ctx.shadowBlur = s * 0.08; ctx.lineWidth = s * 0.11;
    const p = (x, y) => [x * s, y * s];
    ctx.beginPath();
    switch (verdict) {
      case "ok": ctx.moveTo(...p(0.3, 0.52)); ctx.lineTo(...p(0.45, 0.67)); ctx.lineTo(...p(0.71, 0.36)); ctx.stroke(); break;
      case "wrong": ctx.moveTo(...p(0.34, 0.34)); ctx.lineTo(...p(0.66, 0.66)); ctx.moveTo(...p(0.66, 0.34)); ctx.lineTo(...p(0.34, 0.66)); ctx.stroke(); break;
      case "partial":
        ctx.lineWidth = s * 0.07; ctx.arc(s / 2, s / 2, s * 0.2, 0, Math.PI * 2); ctx.stroke();
        ctx.beginPath(); ctx.arc(s / 2, s / 2, s * 0.2, Math.PI / 2, Math.PI * 1.5); ctx.closePath(); ctx.fill(); break;
      case "irrelevant":
        ctx.lineWidth = s * 0.08; ctx.moveTo(...p(0.27, 0.5));
        ctx.bezierCurveTo(...p(0.37, 0.3), ...p(0.46, 0.3), ...p(0.5, 0.5));
        ctx.bezierCurveTo(...p(0.54, 0.7), ...p(0.63, 0.7), ...p(0.73, 0.5)); ctx.stroke(); break;
      default:
        ctx.font = `bold ${Math.round(s * 0.5)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        ctx.fillText("?", s / 2, s / 2 + s * 0.03);
    }
  }
  let _carved = null;
  /** 還沒判定的石頭上刻的拱心紋（淡淡的刻痕）。 */
  function carvedTexture() {
    if (!_carved) _carved = makeCanvasTexture(128, 128, (ctx, s) => {
      ctx.strokeStyle = "rgba(92,62,30,0.55)"; ctx.lineWidth = s * 0.05; ctx.lineCap = "round";
      ctx.beginPath(); ctx.arc(s / 2, s * 0.62, s * 0.26, Math.PI, 0); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(s * 0.24, s * 0.62); ctx.lineTo(s * 0.24, s * 0.78); ctx.moveTo(s * 0.76, s * 0.62); ctx.lineTo(s * 0.76, s * 0.78); ctx.stroke();
      ctx.fillStyle = "rgba(92,62,30,0.6)";
      ctx.beginPath(); ctx.moveTo(s * 0.44, s * 0.3); ctx.lineTo(s * 0.56, s * 0.3); ctx.lineTo(s * 0.54, s * 0.42); ctx.lineTo(s * 0.46, s * 0.42); ctx.closePath(); ctx.fill();
    });
    return _carved;
  }
  const _symCache = {};
  function symbolTexture(verdict) {
    if (!_symCache[verdict]) _symCache[verdict] = makeCanvasTexture(128, 128, (ctx, s) => drawSymbol(ctx, s, verdict, VERDICT_COLORS[verdict]));
    return _symCache[verdict];
  }

  /**
   * 句子石（楔形拱石）。chain=true 時是因果鏈句的「拱心石」：較大、金框、常駐光暈。
   * 本地座標：X 沿拱橋切線、Y 朝拱外、Z 為橋寬。
   * neutral=true：還沒判定的石頭（砂岩色、沒有符號，發光為金色，用於點選提示）。
   * group.userData.setGlow(0..1) 控制發光；userData.size = { w, h, d }。
   */
  function createStone(opts = {}) {
    const neutral = !!opts.neutral;
    const verdict = neutral ? "neutral" : VERDICT_COLORS[opts.verdict] !== undefined ? opts.verdict : "pending";
    const chain = !!opts.chain;
    const vc = new T.Color(neutral ? 0xffc96b : VERDICT_COLORS[verdict]);
    const g = new T.Group();
    const D = chain ? { wb: 0.85, wt: 1.4, h: 1.2, d: 1.6 } : { wb: 0.98, wt: 1.2, h: 0.74, d: 1.4 };
    const base = neutral ? new T.Color(chain ? 0xe3d3b0 : 0xd6c6a4)
      : new T.Color(chain ? 0xdccdae : 0xc9c0ae).lerp(vc, verdict === "pending" ? 0.04 : 0.3);
    const bodyMat = mat(base, { roughness: 0.88, emissive: vc.clone(), emissiveIntensity: 0 });
    const body = new T.Mesh(voussoirGeometry(D.wb, D.wt, D.h, D.d, 0.07), bodyMat);
    g.add(body);
    const decalSize = chain ? 0.78 : 0.52;
    const decalMat = neutral ? new T.MeshStandardMaterial({ map: carvedTexture(), transparent: true, depthWrite: false, roughness: 0.9,
      polygonOffset: true, polygonOffsetFactor: -2 }) : new T.MeshBasicMaterial({
      map: symbolTexture(verdict), transparent: true, depthWrite: false, toneMapped: false,
      polygonOffset: true, polygonOffsetFactor: -2,
    });
    for (const s of [1, -1]) {
      const d = new T.Mesh(new T.PlaneGeometry(decalSize, decalSize), decalMat);
      d.position.z = s * (D.d / 2 + 0.004);
      if (s < 0) d.rotation.y = Math.PI;
      g.add(d);
    }
    if (chain) {
      const gold = mat(0xd4a640, { metalness: 0.85, roughness: 0.3, emissive: 0x6b4a10, emissiveIntensity: 0.4 });
      const frame = trapShape(D.wb + 0.16, D.wt + 0.16, D.h + 0.16);
      frame.holes.push(trapShape(D.wb - 0.06, D.wt - 0.06, D.h - 0.08));
      for (const s of [1, -1]) {
        const f = new T.Mesh(new T.ExtrudeGeometry(frame, { depth: 0.05, bevelEnabled: false }), gold);
        f.position.z = s > 0 ? D.d / 2 - 0.02 : -D.d / 2 - 0.03;
        g.add(f);
      }
      const cap = new T.Mesh(new T.BoxGeometry(D.wt + 0.05, 0.08, D.d + 0.1), gold);
      cap.position.y = D.h / 2 + 0.1;
      g.add(cap);
      const gem = new T.Mesh(new T.OctahedronGeometry(0.13, 0), new T.MeshStandardMaterial({ color: vc, emissive: vc, emissiveIntensity: 1.2, flatShading: true, metalness: 0.2, roughness: 0.2 }));
      gem.position.y = D.h / 2 + 0.28;
      g.add(gem);
      gem.userData.update = t => { gem.rotation.y = t * 1.5; gem.position.y = D.h / 2 + 0.28 + Math.sin(t * 2) * 0.04; };
    }
    const halo = createGlow(vc, chain ? 3.4 : 2.4, 0);
    g.add(halo);
    shadow(g);
    halo.castShadow = false;
    g.userData.size = { w: D.wt, h: D.h, d: D.d };
    g.userData.verdict = verdict;
    g.userData.setGlow = k => {
      bodyMat.emissiveIntensity = (verdict === "pending" ? 0.05 : neutral ? 0.75 : 0.38) * k;
      halo.material.opacity = (verdict === "pending" ? 0.05 : chain ? 0.6 : 0.42) * k;
    };
    g.userData.setGlow(opts.glow ?? 0);
    return g;
  }

  // ------------------------------------------------------------------ 旗子
  function wavingCloth(w, h, material, amp) {
    const geo = new T.PlaneGeometry(w, h, 14, 7);
    geo.translate(w / 2, 0, 0);
    const base = geo.attributes.position.array.slice();
    const mesh = new T.Mesh(geo, material);
    const phase = Math.random() * 6;
    mesh.userData.update = t => {
      const p = geo.attributes.position;
      for (let i = 0; i < p.count; i++) {
        const x = base[i * 3], y = base[i * 3 + 1], k = x / w;
        p.setZ(i, Math.sin(x * 7 - t * 6 + phase + y * 1.5) * amp * k);
        p.setY(i, y - k * k * 0.05);
      }
      p.needsUpdate = true;
      geo.computeVertexNormals();
    };
    return mesh;
  }

  /** 紅旗：「我覺得這句是錯的」。 */
  function createFlag(opts = {}) {
    const g = new T.Group(), H = opts.height ?? 1.5;
    const pole = new T.Mesh(new T.CylinderGeometry(0.03, 0.04, H, 6), mat(0xe8e2d6, { metalness: 0.4, roughness: 0.4 }));
    pole.position.y = H / 2;
    g.add(pole);
    const finial = new T.Mesh(new T.SphereGeometry(0.07, 10, 8), mat(0xd4a640, { metalness: 0.85, roughness: 0.3 }));
    finial.position.y = H + 0.04;
    g.add(finial);
    const tex = makeCanvasTexture(128, 80, (ctx, w, h) => {
      const gr = ctx.createLinearGradient(0, 0, w, h);
      gr.addColorStop(0, "#e2302f"); gr.addColorStop(1, "#a8161a");
      ctx.fillStyle = gr; ctx.fillRect(0, 0, w, h);
      ctx.fillStyle = "rgba(255,255,255,0.9)";
      ctx.font = "bold 58px sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText("!", w * 0.45, h * 0.54);
    });
    const cloth = wavingCloth(0.78, 0.5, new T.MeshStandardMaterial({ map: tex, side: T.DoubleSide, roughness: 0.75 }), 0.07);
    cloth.position.set(0.03, H - 0.28, 0);
    g.add(cloth);
    return shadow(g);
  }

  /** 隊伍旗幟（A 藍、B 橘）。 */
  function createTeamBanner(team = "A", opts = {}) {
    const g = new T.Group(), H = opts.height ?? 2.4, color = TEAM_COLORS[team] ?? 0x888888;
    const wood = mat(0x6e4a2a);
    const pole = new T.Mesh(new T.CylinderGeometry(0.05, 0.06, H, 6), wood);
    pole.position.y = H / 2;
    g.add(pole);
    const bar = new T.Mesh(new T.CylinderGeometry(0.03, 0.03, 0.9, 6), wood);
    bar.rotation.z = Math.PI / 2;
    bar.position.set(0.42, H - 0.08, 0);
    g.add(bar);
    const tex = makeCanvasTexture(128, 192, (ctx, w, h) => {
      ctx.fillStyle = cssHex(color);
      ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(w, 0); ctx.lineTo(w, h); ctx.lineTo(w / 2, h * 0.8); ctx.lineTo(0, h); ctx.closePath(); ctx.fill();
      ctx.strokeStyle = "rgba(255,240,200,0.9)"; ctx.lineWidth = 6;
      ctx.beginPath(); ctx.moveTo(8, 8); ctx.lineTo(w - 8, 8); ctx.lineTo(w - 8, h - 14); ctx.lineTo(w / 2, h * 0.8 - 8); ctx.lineTo(8, h - 14); ctx.closePath(); ctx.stroke();
      ctx.fillStyle = "#fff8e8"; ctx.font = "bold 96px sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(team, w / 2, h * 0.4);
    });
    // 直式旗：上緣掛在橫桿，往下擺動
    const geo = new T.PlaneGeometry(0.8, 1.2, 6, 12);
    geo.translate(0, -0.6, 0);
    const base = geo.attributes.position.array.slice();
    const cloth = new T.Mesh(geo, new T.MeshStandardMaterial({ map: tex, side: T.DoubleSide, transparent: true, alphaTest: 0.5, roughness: 0.8 }));
    cloth.position.set(0.45, H - 0.1, 0);
    g.add(cloth);
    const phase = Math.random() * 6;
    cloth.userData.update = t => {
      const p = geo.attributes.position;
      for (let i = 0; i < p.count; i++) {
        const y = base[i * 3 + 1], x = base[i * 3], k = -y / 1.2;
        p.setZ(i, Math.sin(t * 2.4 + phase - y * 3 + x * 2) * 0.08 * k);
      }
      p.needsUpdate = true;
      geo.computeVertexNormals();
    };
    return shadow(g);
  }

  // ------------------------------------------------------------------ 押注箱
  function createCrate(size = 0.6, seed = 1) {
    const g = new T.Group(), r = rng(seed);
    const wood = new T.Color(0xb98550).offsetHSL((r() - 0.5) * 0.03, 0, (r() - 0.5) * 0.08);
    g.add(new T.Mesh(new T.BoxGeometry(size * 0.94, size * 0.94, size * 0.94), mat(wood)));
    const dark = mat(0x6e4a2a), t = size * 0.13, L = size, o = L / 2 - t / 2;
    for (const a of [-1, 1]) for (const b of [-1, 1]) {
      const ex = new T.Mesh(new T.BoxGeometry(L, t, t), dark); ex.position.set(0, a * o, b * o); g.add(ex);
      const ey = new T.Mesh(new T.BoxGeometry(t, L, t), dark); ey.position.set(a * o, 0, b * o); g.add(ey);
      const ez = new T.Mesh(new T.BoxGeometry(t, t, L), dark); ez.position.set(a * o, b * o, 0); g.add(ez);
    }
    for (const s of [-1, 1]) {
      const br = new T.Mesh(new T.BoxGeometry(L * 1.0, t * 0.75, t * 0.4), dark);
      br.rotation.z = (Math.PI / 4) * s;
      br.position.z = s * L * 0.47;
      g.add(br);
    }
    const metal = mat(0x3a3f46, { metalness: 0.7, roughness: 0.4 });
    for (const a of [-1, 1]) for (const b of [-1, 1]) for (const c of [-1, 1]) {
      const corner = new T.Mesh(new T.BoxGeometry(t * 1.05, t * 1.05, t * 1.05), metal);
      corner.position.set(a * o, b * o, c * o);
      g.add(corner);
    }
    return shadow(g);
  }

  /** 押 1–3 箱：n 個箱子疊成小金字塔，頂端有金色光點。 */
  function createCrateStack(n = 1, opts = {}) {
    const g = new T.Group(), s = opts.size ?? 0.6;
    const layout = n <= 1 ? [[0, 0]] : n === 2 ? [[-0.52, 0], [0.52, 0]] : [[-0.52, 0], [0.52, 0], [0, 1]];
    layout.forEach(([x, row], i) => {
      const c = createCrate(s, 7 + i);
      c.position.set(x * s, s / 2 + row * s, 0);
      c.rotation.y = (i - 1) * 0.08;
      g.add(c);
    });
    const topY = (n >= 3 ? 2 : 1) * s;
    const coin = new T.Mesh(new T.CylinderGeometry(0.16, 0.16, 0.05, 16), mat(0xf0c24a, { metalness: 0.9, roughness: 0.25, emissive: 0x7a5410, emissiveIntensity: 0.5 }));
    coin.rotation.x = Math.PI / 2;
    coin.position.y = topY + 0.35;
    g.add(coin);
    const glow = createGlow(0xffd27a, 0.9, 0.55);
    glow.position.y = topY + 0.35;
    g.add(glow);
    coin.userData.update = t => { coin.rotation.z = t * 2; coin.position.y = topY + 0.35 + Math.sin(t * 2.2) * 0.05; glow.position.y = coin.position.y; };
    return g;
  }

  // ------------------------------------------------------------------ 橋頭堡、燈柱、拱橋虛線
  function createLanternPost(opts = {}) {
    const g = new T.Group(), H = opts.height ?? 1.1;
    const iron = mat(0x2e3238, { metalness: 0.6, roughness: 0.45 });
    const post = new T.Mesh(new T.CylinderGeometry(0.045, 0.07, H, 6), iron);
    post.position.y = H / 2;
    g.add(post);
    const cage = new T.Mesh(new T.BoxGeometry(0.24, 0.28, 0.24), mat(0x1d2128, { emissive: 0xffc46b, emissiveIntensity: 1.4, transparent: true, opacity: 0.85 }));
    cage.position.y = H + 0.14;
    g.add(cage);
    const cap = new T.Mesh(new T.ConeGeometry(0.21, 0.16, 4), iron);
    cap.rotation.y = Math.PI / 4;
    cap.position.y = H + 0.36;
    g.add(cap);
    const glow = createGlow(0xffc46b, 1.5, 0.7);
    glow.position.y = H + 0.14;
    g.add(glow);
    const ph = Math.random() * 6;
    glow.userData.update = t => { glow.material.opacity = 0.62 + Math.sin(t * 7 + ph) * 0.05 + Math.sin(t * 13 + ph) * 0.03; };
    shadow(g);
    glow.castShadow = false;
    return g;
  }

  /** 橋頭堡：石塊砌成的橋墩，兩端有燈柱。depth 是沿 Z 的長度。 */
  function createBridgehead(opts = {}) {
    const depth = opts.depth ?? 7, rows = opts.rows ?? 3, bh = 0.3, r = rng(opts.seed ?? 3);
    const g = new T.Group();
    for (let row = 0; row < rows; row++) {
      const w = 1.5 - row * 0.14;
      let z = -depth / 2 + (row % 2) * 0.3;
      if (row % 2) {
        const b = new T.Mesh(new T.BoxGeometry(w, bh - 0.03, 0.26), mat(0xa39a8b));
        b.position.set(0, row * bh + bh / 2, -depth / 2 + 0.15);
        g.add(b);
      }
      while (z < depth / 2 - 0.02) {
        let len = 0.55 + r() * 0.5;
        if (z + len > depth / 2) len = depth / 2 - z;
        const c = new T.Color(0xa39a8b).offsetHSL(0, 0, (r() - 0.5) * 0.1);
        const b = new T.Mesh(new T.BoxGeometry(w - 0.05 * r(), bh - 0.03, len - 0.04), mat(c));
        b.position.set((r() - 0.5) * 0.04, row * bh + bh / 2, z + len / 2);
        g.add(b);
        z += len;
      }
    }
    const slab = new T.Mesh(new T.BoxGeometry(1.35, 0.1, depth + 0.1), mat(0xbab09f));
    slab.position.y = rows * bh + 0.05;
    g.add(slab);
    shadow(g);
    for (const s of [-1, 1]) {
      const post = ((global.FEYN && global.FEYN.createLanternPost) || createLanternPost)();
      post.position.set(0, rows * bh + 0.1, s * (depth / 2 - 0.25));
      g.add(post);
    }
    g.userData.topY = rows * bh + 0.1;
    return g;
  }

  /** 拱橋的虛線藍圖：提示橋會蓋在哪裡。pointAt(t)→Vector3。 */
  function createArchGuide(pointAt, color = 0x9fd8ff) {
    const pts = [];
    for (let i = 0; i <= 64; i++) pts.push(pointAt(i / 64));
    const geo = new T.BufferGeometry().setFromPoints(pts);
    const line = new T.Line(geo, new T.LineDashedMaterial({ color, dashSize: 0.35, gapSize: 0.25, transparent: true, opacity: 0.55 }));
    line.computeLineDistances();
    return line;
  }

  // ------------------------------------------------------------------ 迷霧、帆船、海鷗
  let _fogTex = null;
  function fogTexture() {
    if (!_fogTex) {
      _fogTex = makeCanvasTexture(256, 256, (ctx, s) => {
        const r = rng(5);
        for (let i = 0; i < 14; i++) {
          const x = s * (0.25 + r() * 0.5), y = s * (0.3 + r() * 0.4), rad = s * (0.12 + r() * 0.2);
          const g = ctx.createRadialGradient(x, y, 0, x, y, rad);
          g.addColorStop(0, "rgba(255,255,255,0.35)");
          g.addColorStop(1, "rgba(255,255,255,0)");
          ctx.fillStyle = g;
          ctx.fillRect(0, 0, s, s);
        }
      });
    }
    return _fogTex;
  }
  /** 迷霧：象徵「迷霧講法」，一團緩慢飄動的霧。 */
  function createFogBank(opts = {}) {
    const g = new T.Group(), r = rng(opts.seed ?? 9), n = opts.count ?? 9, spread = opts.spread ?? 6;
    const parts = [];
    for (let i = 0; i < n; i++) {
      const sp = new T.Sprite(new T.SpriteMaterial({ map: fogTexture(), color: opts.color ?? 0xdfe4f0, transparent: true, opacity: opts.opacity ?? 0.5, depthWrite: false }));
      const s = (opts.size ?? 4) * (0.7 + r() * 0.7);
      sp.scale.set(s * 1.6, s, 1);
      sp.position.set((r() - 0.5) * spread, r() * 1.2, (r() - 0.5) * spread * 0.4);
      parts.push({ sp, x: sp.position.x, ph: r() * 6, sp2: 0.1 + r() * 0.2 });
      g.add(sp);
    }
    g.userData.update = t => {
      parts.forEach(p => {
        p.sp.position.x = p.x + Math.sin(t * p.sp2 + p.ph) * 0.8;
        p.sp.material.rotation = Math.sin(t * 0.05 + p.ph) * 0.2;
      });
    };
    return g;
  }

  // Kenney Pirate Kit 的船（kenney_pirate.js）。船頭在 +z，轉成跟程式建模的船一樣朝 +x；
  // 等比縮放到 opts.length 長；opts.color 會把白帆染成那個顏色（分辨每個玩家的船）。
  const _sailMats = {};
  function pirateShip(name, opts = {}) {
    const m = kenney(name, { tint: false });
    if (!m) return null;
    m.rotation.y = Math.PI / 2;
    m.traverse(x => { if (x.isMesh) x.material.side = T.DoubleSide; });   // 帆與旗是單面的，從背後看也要看得到
    const box = new T.Box3().setFromObject(m), len = box.max.x - box.min.x;
    m.scale.setScalar((opts.length ?? 2.2) / len);
    if (opts.color != null) {
      const want = new T.Color(opts.color);
      m.traverse(x => {
        if (!x.isMesh) return;
        const hsl = x.material.color.getHSL({});
        if (hsl.l < 0.72) return;                      // 只染帆與旗（淺色），船身的木頭不動
        const key = x.material.uuid + "|" + want.getHexString();
        if (!_sailMats[key]) {
          _sailMats[key] = x.material.clone();
          _sailMats[key].color = x.material.color.clone().multiply(new T.Color(0xffffff).lerp(want, 0.75));
        }
        x.material = _sailMats[key];
      });
    }
    return m;
  }

  function createBoat(opts = {}) {
    const ship = pirateShip(opts.ship ?? "ship-small", { length: opts.length, color: opts.color });
    if (ship) {
      const g = new T.Group();
      g.add(ship);
      g.userData.kenney = true;           // 帆色已在 pirateShip 染好
      const ph = Math.random() * 6, baseY = opts.y ?? 0;
      ship.position.y = -0.18 * (opts.length ?? 2.2) / 2.2;          // 吃水
      g.userData.update = t => {
        g.position.y = baseY + Math.sin(t * 1.5 + ph) * 0.07;
        g.rotation.x = Math.sin(t * 1.1 + ph) * 0.05;
        g.rotation.z = Math.sin(t * 0.9 + ph) * 0.04;
      };
      return g;
    }
    const g = new T.Group();
    const s = new T.Shape();
    s.moveTo(-1.0, 0.35); s.lineTo(1.15, 0.35);
    s.quadraticCurveTo(0.95, -0.15, 0.55, -0.28); s.lineTo(-0.75, -0.28);
    s.quadraticCurveTo(-0.98, -0.12, -1.0, 0.35);
    const hullGeo = new T.ExtrudeGeometry(s, { depth: 0.5, bevelEnabled: true, bevelThickness: 0.08, bevelSize: 0.06, bevelSegments: 2, curveSegments: 6 });
    hullGeo.translate(0, 0, -0.25);
    const hull = new T.Mesh(hullGeo, mat(opts.color ?? 0x9c4f2c));
    g.add(hull);
    const stripe = new T.Mesh(new T.BoxGeometry(2.2, 0.06, 0.68), mat(0xf2ece0));
    stripe.position.y = 0.3;
    g.add(stripe);
    const deck = new T.Mesh(new T.BoxGeometry(2.0, 0.05, 0.56), mat(0xd9b98a));
    deck.position.y = 0.37;
    g.add(deck);
    const wood = mat(0x6e4a2a);
    const mast = new T.Mesh(new T.CylinderGeometry(0.03, 0.04, 2.0, 6), wood);
    mast.position.set(0.1, 1.35, 0);
    g.add(mast);
    const boom = new T.Mesh(new T.CylinderGeometry(0.025, 0.025, 0.95, 6), wood);
    boom.rotation.z = Math.PI / 2;
    boom.position.set(-0.36, 0.56, 0);
    g.add(boom);
    const sailMat = mat(0xf5efe0, { side: T.DoubleSide });
    const tri = (pts, m) => {
      const sh = new T.Shape(); sh.moveTo(...pts[0]); sh.lineTo(...pts[1]); sh.lineTo(...pts[2]); sh.closePath();
      return new T.Mesh(new T.ShapeGeometry(sh), m);
    };
    g.add(tri([[0.06, 0.6], [0.06, 2.2], [-0.82, 0.6]], sailMat));
    g.add(tri([[0.16, 0.5], [0.16, 1.95], [1.05, 0.42]], mat(0xe8dcc0, { side: T.DoubleSide })));
    const pennant = tri([[0.1, 2.3], [0.1, 2.18], [0.42, 2.24]], mat(0xd8282a, { side: T.DoubleSide }));
    g.add(pennant);
    shadow(g);
    const ph = Math.random() * 6, baseY = opts.y ?? 0;
    g.userData.update = t => {
      g.position.y = baseY + Math.sin(t * 1.5 + ph) * 0.07;
      g.rotation.x = Math.sin(t * 1.1 + ph) * 0.05;
      hull.parent.rotation.z = Math.sin(t * 0.9 + ph) * 0.04;
    };
    return g;
  }

  function createSeagull() {
    const g = new T.Group(), white = mat(0xf4f4f0, { side: T.DoubleSide }), grey = mat(0x7c8590, { side: T.DoubleSide });
    const body = new T.Mesh(new T.CapsuleGeometry(0.06, 0.22, 2, 6), white);
    body.rotation.z = Math.PI / 2;
    g.add(body);
    const head = new T.Mesh(new T.SphereGeometry(0.055, 6, 5), white);
    head.position.set(0.17, 0.03, 0);
    g.add(head);
    const beak = new T.Mesh(new T.ConeGeometry(0.02, 0.08, 4), mat(0xf0a020));
    beak.rotation.z = -Math.PI / 2;
    beak.position.set(0.25, 0.02, 0);
    g.add(beak);
    const tail = new T.Mesh(new T.ConeGeometry(0.05, 0.12, 3), white);
    tail.rotation.z = Math.PI / 2;
    tail.position.set(-0.19, 0, 0);
    g.add(tail);
    const wings = [];
    for (const s of [1, -1]) {
      const pivot = new T.Group();
      const inner = new T.BufferGeometry();
      inner.setAttribute("position", new T.Float32BufferAttribute([0.08, 0, 0, -0.08, 0, 0, -0.02, 0, 0.28 * s, 0.08, 0, 0, -0.02, 0, 0.28 * s, 0.05, 0, 0.26 * s], 3));
      inner.computeVertexNormals();
      pivot.add(new T.Mesh(inner, white));
      const tip = new T.BufferGeometry();
      tip.setAttribute("position", new T.Float32BufferAttribute([0.05, 0, 0.26 * s, -0.02, 0, 0.28 * s, -0.08, 0, 0.5 * s], 3));
      tip.computeVertexNormals();
      pivot.add(new T.Mesh(tip, grey));
      pivot.position.y = 0.03;
      g.add(pivot);
      wings.push({ pivot, s });
    }
    const ph = Math.random() * 6;
    g.userData.update = t => {
      const f = Math.sin(t * 7 + ph) * 0.55 + 0.1;
      wings.forEach(w => { w.pivot.rotation.x = -f * w.s; });
    };
    return g;
  }

  /** 一群在 center 上空盤旋的海鷗。 */
  function createGullFlock(opts = {}) {
    const g = new T.Group(), r = rng(opts.seed ?? 21), n = opts.count ?? 4;
    const birds = [];
    for (let i = 0; i < n; i++) {
      const pivot = new T.Group(), bird = createSeagull();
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

  // ------------------------------------------------------------------ 玩家小人、圖書塔、碼頭
  function labelTexture(text, opts = {}) {
    const w = opts.w ?? 256, h = opts.h ?? 64;
    return makeCanvasTexture(w, h, (ctx) => {
      ctx.font = `bold ${opts.size ?? 30}px "Noto Sans TC","Microsoft JhengHei",sans-serif`;
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.lineWidth = 6; ctx.strokeStyle = "rgba(0,0,0,0.75)"; ctx.strokeText(text, w / 2, h / 2);
      ctx.fillStyle = opts.color ?? "#fff6e0"; ctx.fillText(text, w / 2, h / 2);
    });
  }

  /** 低多邊形玩家小人。ghost=true 為空位的半透明人影。userData.setActive(bool) 讓頭上的光環亮起。 */
  function createAvatar(opts = {}) {
    const g = new T.Group(), color = new T.Color(opts.color ?? 0x5b6ee1), ghost = !!opts.ghost, r = rng(opts.seed ?? 3);
    const skin = [0xf1c9a0, 0xe0b088, 0xc68e62, 0xf6d7b8][Math.floor(r() * 4)];
    const extra = ghost ? { transparent: true, opacity: 0.35, depthWrite: false } : {};
    const body = new T.Mesh(new T.CylinderGeometry(0.2, 0.32, 0.7, 8), mat(color, extra));
    body.position.y = 0.55;
    g.add(body);
    const legs = new T.Mesh(new T.CylinderGeometry(0.22, 0.2, 0.25, 8), mat(0x3a3f4a, extra));
    legs.position.y = 0.12;
    g.add(legs);
    const head = new T.Mesh(new T.IcosahedronGeometry(0.22, 1), mat(ghost ? 0xdddddd : skin, extra));
    head.position.y = 1.1;
    g.add(head);
    if (!ghost) {
      const hair = new T.Mesh(new T.SphereGeometry(0.235, 8, 6, 0, Math.PI * 2, 0, Math.PI / 2.1),
        mat([0x2a1c12, 0x5a3a20, 0x111111, 0x8a5a2a][Math.floor(r() * 4)]));
      hair.position.y = 1.13;
      hair.rotation.x = -0.25;
      g.add(hair);
      const scarf = new T.Mesh(new T.TorusGeometry(0.2, 0.06, 6, 12), mat(color.clone().offsetHSL(0, 0, 0.15)));
      scarf.rotation.x = Math.PI / 2;
      scarf.position.y = 0.88;
      g.add(scarf);
      for (const s of [-1, 1]) {
        const eye = new T.Mesh(new T.SphereGeometry(0.03, 5, 4), mat(0x1a1a1a));
        eye.position.set(s * 0.08, 1.12, 0.19);
        g.add(eye);
      }
      if (opts.hat === "pirate") {                      // 海盜帽（三角帽）＋眼罩：吹牛大會的 AI 船長
        const hatM = mat(0x1d1a1e), trim = mat(0xd4a640, { metalness: 0.6, roughness: 0.4 });
        const brim = new T.Mesh(new T.CylinderGeometry(0.34, 0.36, 0.05, 3), hatM);
        brim.position.y = 1.3;
        brim.rotation.y = Math.PI / 6 + Math.PI;
        g.add(brim);
        const crown = new T.Mesh(new T.CylinderGeometry(0.17, 0.22, 0.2, 8), hatM);
        crown.position.y = 1.42;
        g.add(crown);
        const band = new T.Mesh(new T.CylinderGeometry(0.225, 0.225, 0.04, 8), trim);
        band.position.y = 1.34;
        g.add(band);
        const skull = new T.Mesh(new T.SphereGeometry(0.045, 6, 5), mat(0xf2eee4));
        skull.position.set(0, 1.42, 0.2);
        g.add(skull);
        const patch = new T.Mesh(new T.CylinderGeometry(0.055, 0.055, 0.02, 8), mat(0x111111));
        patch.rotation.x = Math.PI / 2;
        patch.position.set(0.08, 1.12, 0.205);
        g.add(patch);
        const strap = new T.Mesh(new T.TorusGeometry(0.222, 0.012, 4, 16), mat(0x111111));
        strap.rotation.set(0.35, 0, 0.5);
        strap.position.y = 1.14;
        g.add(strap);
      }
    }
    const ring = new T.Mesh(new T.TorusGeometry(0.28, 0.035, 6, 24), new T.MeshBasicMaterial({ color: 0xffd77a, transparent: true, opacity: 0 }));
    ring.rotation.x = Math.PI / 2;
    ring.position.y = 1.55;
    g.add(ring);
    if (opts.name) {
      const sp = new T.Sprite(new T.SpriteMaterial({ map: labelTexture(opts.name), transparent: true, depthWrite: false }));
      sp.scale.set(1.6, 0.4, 1);
      sp.position.y = 1.85;
      g.add(sp);
    }
    const ph = r() * 6;
    let active = false;
    g.userData.setActive = v => { active = v; };
    g.userData.update = t => {
      body.position.y = 0.55 + Math.sin(t * 2 + ph) * 0.02;
      head.position.y = 1.1 + Math.sin(t * 2 + ph) * 0.03;
      ring.material.opacity += ((active ? 0.9 : 0) - ring.material.opacity) * 0.1;
      ring.rotation.z = t * 2;
    };
    if (!ghost) shadow(g);
    return g;
  }

  /** 圖書塔（學習歷程）。 */
  function createLibraryTower() {
    const g = new T.Group(), stone = mat(0xb9ad97), dark = mat(0x8a7d68), roof = mat(0x3d5a8a), wood = mat(0x6e4a2a);
    const base = new T.Mesh(new T.CylinderGeometry(1.15, 1.3, 0.4, 10), dark);
    base.position.y = 0.2;
    g.add(base);
    const tower = new T.Mesh(new T.CylinderGeometry(0.85, 1.0, 2.8, 10), stone);
    tower.position.y = 1.8;
    g.add(tower);
    const band = new T.Mesh(new T.CylinderGeometry(1.0, 1.0, 0.18, 10), dark);
    band.position.y = 3.25;
    g.add(band);
    const cone = new T.Mesh(new T.ConeGeometry(1.15, 1.5, 10), roof);
    cone.position.y = 4.1;
    g.add(cone);
    const flagPole = new T.Mesh(new T.CylinderGeometry(0.025, 0.025, 0.7, 4), wood);
    flagPole.position.y = 5.1;
    g.add(flagPole);
    const winMat = mat(0x1c2633, { emissive: 0xffc46b, emissiveIntensity: 1.1 });
    for (let i = 0; i < 5; i++) {
      const a = i * 1.25 + 0.3, y = 1.2 + (i % 2) * 1.1;
      const w = new T.Mesh(new T.BoxGeometry(0.22, 0.36, 0.08), winMat);
      w.position.set(Math.sin(a) * 0.9, y, Math.cos(a) * 0.9);
      w.rotation.y = a;
      g.add(w);
    }
    const door = new T.Mesh(new T.BoxGeometry(0.45, 0.75, 0.1), wood);
    door.position.set(0, 0.75, 0.97);
    g.add(door);
    const bookColors = [0xb03a2e, 0x2e6fb0, 0x3f8f3a, 0xd4a640];
    for (let i = 0; i < 4; i++) {
      const b = new T.Mesh(new T.BoxGeometry(0.42, 0.09, 0.3), mat(bookColors[i]));
      b.position.set(0.75, 0.45 + i * 0.09, 0.95);
      b.rotation.y = i * 0.25;
      g.add(b);
    }
    const glow = createGlow(0xffc46b, 2.2, 0.35);
    glow.position.set(0, 1.6, 1.1);
    g.add(glow);
    shadow(g);
    glow.castShadow = false;
    return g;
  }

  /** 木棧碼頭（建立場次）。 */
  function createDock(opts = {}) {
    const g = new T.Group(), plank = [mat(0x9a6b3f), mat(0x8a5d35), mat(0xa77845)], post = mat(0x5a3d22);
    const L = opts.length ?? 3.2;
    for (let i = 0; i < Math.round(L / 0.32); i++) {
      const p = new T.Mesh(new T.BoxGeometry(0.3, 0.06, 1.1), plank[i % 3]);
      p.position.set(i * 0.32, 0.5, 0);
      p.rotation.y = (hash2(i, 3, 9) - 0.5) * 0.06;
      g.add(p);
    }
    for (let i = 0; i <= L / 1.0; i++) for (const s of [-1, 1]) {
      const pp = new T.Mesh(new T.CylinderGeometry(0.06, 0.07, 1.2, 6), post);
      pp.position.set(i * 1.0, 0.05, s * 0.5);
      g.add(pp);
    }
    shadow(g);
    const lantern = createLanternPost({ height: 0.9 });
    lantern.position.set(L - 0.2, 0.53, 0.45);
    g.add(lantern);
    return g;
  }

  // ------------------------------------------------------------------ 光點爆發（揭曉特效）
  /** 回傳一個 Points；加進場景後會自己播放並在結束時從父節點移除。 */
  function createBurst(color, opts = {}) {
    const n = opts.count ?? 46, r = rng(opts.seed ?? Math.floor(Math.random() * 1e6));
    const pos = new Float32Array(n * 3), vel = [];
    for (let i = 0; i < n; i++) {
      const a = r() * Math.PI * 2, up = 1.5 + r() * 2.5, out = 0.6 + r() * 1.6;
      vel.push([Math.cos(a) * out, up, Math.sin(a) * out]);
    }
    const geo = new T.BufferGeometry();
    geo.setAttribute("position", new T.BufferAttribute(pos, 3));
    const m = new T.PointsMaterial({ color, size: opts.size ?? 0.28, map: glowTexture(), transparent: true, depthWrite: false, blending: T.AdditiveBlending, opacity: 1 });
    const pts = new T.Points(geo, m);
    let start = null;
    const life = opts.life ?? 1.4;
    pts.userData.update = t => {
      if (start === null) start = t;
      const e = t - start, k = e / life;
      if (k >= 1) { if (pts.parent) pts.parent.remove(pts); geo.dispose(); m.dispose(); return; }
      for (let i = 0; i < n; i++) {
        pos[i * 3] = vel[i][0] * e;
        pos[i * 3 + 1] = vel[i][1] * e - 2.2 * e * e;
        pos[i * 3 + 2] = vel[i][2] * e;
      }
      geo.attributes.position.needsUpdate = true;
      m.opacity = 1 - k * k;
    };
    return pts;
  }

  // ------------------------------------------------------------------ 海盜酒館（吹牛大會，specs/game-rules.md §5.5）
  /** 酒桶：箍著兩圈鐵環的木桶。 */
  function createBarrel(size = 0.5, seed = 1) {
    const g = new T.Group(), r = rng(seed);
    const wood = new T.Color(0x9a6a3c).offsetHSL((r() - 0.5) * 0.03, 0, (r() - 0.5) * 0.08);
    const body = new T.Mesh(new T.CylinderGeometry(size * 0.42, size * 0.42, size, 10), mat(wood));
    body.position.y = size / 2;
    g.add(body);
    const bulge = new T.Mesh(new T.CylinderGeometry(size * 0.5, size * 0.5, size * 0.5, 10), mat(wood));
    bulge.position.y = size / 2;
    g.add(bulge);
    const iron = mat(0x34383e, { metalness: 0.6, roughness: 0.5 });
    for (const y of [0.18, 0.82]) {
      const hoop = new T.Mesh(new T.CylinderGeometry(size * 0.46, size * 0.46, size * 0.06, 10), iron);
      hoop.position.y = y * size;
      g.add(hoop);
    }
    return shadow(g);
  }

  /** 啤酒杯：木杯身、白色泡沫。 */
  function createMug(size = 0.18) {
    const g = new T.Group();
    const cup = new T.Mesh(new T.CylinderGeometry(size * 0.45, size * 0.4, size, 8), mat(0x8a5a30));
    cup.position.y = size / 2;
    g.add(cup);
    const foam = new T.Mesh(new T.CylinderGeometry(size * 0.48, size * 0.48, size * 0.22, 8), mat(0xfff4dc));
    foam.position.y = size * 1.02;
    g.add(foam);
    const handle = new T.Mesh(new T.TorusGeometry(size * 0.22, size * 0.06, 4, 8, Math.PI), mat(0x6e4a2a));
    handle.rotation.z = -Math.PI / 2;
    handle.position.set(size * 0.45, size * 0.5, 0);
    g.add(handle);
    return shadow(g);
  }

  /** 海盜酒館：木屋、斜屋頂、亮著暖光的窗、門口掛著招牌與骷髏旗，旁邊堆著酒桶。
   *  opts.sign：招牌文字（預設「吹牛酒館」）。屋前（+z）是門。高約 3.2。 */
  function createTavern(opts = {}) {
    const g = new T.Group(), r = rng(opts.seed ?? 5);
    const W = 3.2, D = 2.4, H = 1.7;
    const plank = mat(0x8b5a33), dark = mat(0x5a3820), roofM = mat(0x6b2f24), stone = mat(0x7d7a74);
    const base = new T.Mesh(new T.BoxGeometry(W + 0.3, 0.3, D + 0.3), stone);
    base.position.y = 0.15;
    g.add(base);
    const walls = new T.Mesh(new T.BoxGeometry(W, H, D), plank);
    walls.position.y = 0.3 + H / 2;
    g.add(walls);
    for (let i = 0; i < 6; i++) {                       // 木板的橫紋
      const band = new T.Mesh(new T.BoxGeometry(W + 0.02, 0.04, D + 0.02), dark);
      band.position.y = 0.45 + i * 0.28;
      g.add(band);
    }
    for (const x of [-1, 1]) for (const z of [-1, 1]) {  // 四角的柱子
      const post = new T.Mesh(new T.BoxGeometry(0.16, H + 0.1, 0.16), dark);
      post.position.set(x * (W / 2), 0.3 + H / 2, z * (D / 2));
      g.add(post);
    }
    // 斜屋頂（兩片）＋屋脊
    for (const s of [-1, 1]) {
      const roof = new T.Mesh(new T.BoxGeometry(W + 0.5, 0.12, D / 2 + 0.45), roofM);
      roof.rotation.x = s * 0.62;
      roof.position.set(0, 0.3 + H + 0.42, s * (D / 4 + 0.05));
      g.add(roof);
    }
    const ridge = new T.Mesh(new T.BoxGeometry(W + 0.6, 0.12, 0.16), dark);
    ridge.position.y = 0.3 + H + 0.78;
    g.add(ridge);
    const gable = new T.Shape();                         // 山牆（三角形）
    gable.moveTo(-D / 2, 0); gable.lineTo(D / 2, 0); gable.lineTo(0, 0.72); gable.lineTo(-D / 2, 0);
    for (const s of [-1, 1]) {
      const gm = new T.Mesh(new T.ShapeGeometry(gable), plank);
      gm.rotation.y = s * Math.PI / 2;
      gm.position.set(s * (W / 2 + 0.001), 0.3 + H, 0);
      g.add(gm);
    }
    const chimney = new T.Mesh(new T.BoxGeometry(0.34, 0.9, 0.34), stone);
    chimney.position.set(W * 0.3, 0.3 + H + 0.75, -D * 0.2);
    g.add(chimney);
    // 門與亮著的窗
    const door = new T.Mesh(new T.BoxGeometry(0.62, 1.05, 0.06), dark);
    door.position.set(0, 0.3 + 0.52, D / 2 + 0.03);
    g.add(door);
    const warm = mat(0xffcf7a, { emissive: 0xffa94d, emissiveIntensity: 1.3 });
    const glows = [];
    for (const x of [-0.95, 0.95]) {
      const win = new T.Mesh(new T.BoxGeometry(0.55, 0.45, 0.05), warm);
      win.position.set(x, 0.3 + 1.05, D / 2 + 0.03);
      g.add(win);
      const bar = new T.Mesh(new T.BoxGeometry(0.06, 0.48, 0.07), dark);
      bar.position.copy(win.position);
      g.add(bar);
      const gl = createGlow(0xffb35c, 1.4, 0.55);
      gl.position.set(x, 0.3 + 1.05, D / 2 + 0.25);
      g.add(gl);
      glows.push(gl);
    }
    // 招牌：從屋簷伸出的橫桿吊著
    const arm = new T.Mesh(new T.BoxGeometry(0.06, 0.06, 0.9), dark);
    arm.position.set(-W / 2 + 0.25, 0.3 + H - 0.05, D / 2 + 0.4);
    g.add(arm);
    const signTex = makeCanvasTexture(256, 128, (c, w, h) => {
      c.fillStyle = "#5a3820"; c.fillRect(0, 0, w, h);
      c.strokeStyle = "#e8c070"; c.lineWidth = 8; c.strokeRect(6, 6, w - 12, h - 12);
      c.fillStyle = "#ffe2a0"; c.font = "bold 46px sans-serif"; c.textAlign = "center"; c.textBaseline = "middle";
      c.fillText(opts.sign || "吹牛酒館", w / 2, h / 2 + 2);
    });
    const sign = new T.Mesh(new T.BoxGeometry(0.9, 0.45, 0.05), [dark, dark, dark, dark,
      new T.MeshStandardMaterial({ map: signTex, roughness: 0.8 }), new T.MeshStandardMaterial({ map: signTex, roughness: 0.8 })]);
    const signPivot = new T.Group();
    signPivot.position.set(-W / 2 + 0.25, 0.3 + H - 0.08, D / 2 + 0.75);
    sign.position.y = -0.3;
    signPivot.add(sign);
    signPivot.rotation.y = Math.PI / 2;
    g.add(signPivot);
    // 屋頂的骷髏旗
    const pole = new T.Mesh(new T.CylinderGeometry(0.03, 0.03, 1.2, 5), dark);
    pole.position.set(-W * 0.32, 0.3 + H + 1.1, 0);
    g.add(pole);
    const flagTex = makeCanvasTexture(128, 96, (c, w, h) => {
      c.fillStyle = "#16161a"; c.fillRect(0, 0, w, h);
      c.fillStyle = "#f2eee4";
      c.beginPath(); c.arc(w / 2, h * 0.42, 18, 0, Math.PI * 2); c.fill();
      c.fillRect(w / 2 - 11, h * 0.5, 22, 14);
      c.fillStyle = "#16161a";
      c.beginPath(); c.arc(w / 2 - 7, h * 0.42, 5, 0, Math.PI * 2); c.arc(w / 2 + 7, h * 0.42, 5, 0, Math.PI * 2); c.fill();
      c.strokeStyle = "#f2eee4"; c.lineWidth = 7; c.lineCap = "round";
      c.beginPath(); c.moveTo(w / 2 - 34, h * 0.78); c.lineTo(w / 2 + 34, h * 0.9); c.moveTo(w / 2 + 34, h * 0.78); c.lineTo(w / 2 - 34, h * 0.9); c.stroke();
    });
    const flagGeo = new T.PlaneGeometry(0.75, 0.52, 6, 1);
    const flag = new T.Mesh(flagGeo, new T.MeshStandardMaterial({ map: flagTex, side: T.DoubleSide, roughness: 0.9 }));
    flag.position.set(-W * 0.32 + 0.39, 0.3 + H + 1.48, 0);
    g.add(flag);
    const fpos = flagGeo.attributes.position, fx0 = Array.from({ length: fpos.count }, (_, i) => fpos.getX(i));
    // 門口的酒桶與燈
    const barrels = [[W / 2 + 0.35, D / 2 - 0.1, 0.55], [W / 2 + 0.38, D / 2 - 0.7, 0.5], [W / 2 + 0.36, D / 2 - 0.4, 0.45]];
    barrels.forEach(([x, z, s], i) => {
      const b = createBarrel(s, 11 + i);
      b.position.set(x, i === 2 ? 0.5 : 0, z);
      if (i === 2) b.rotation.z = Math.PI / 2;
      g.add(b);
    });
    const lamp = createLanternPost({ height: 1.2 });
    lamp.position.set(W / 2 - 0.1, 0, D / 2 + 0.6);
    g.add(lamp);
    shadow(g);
    const ph = r() * 6;
    g.userData.update = t => {
      glows.forEach((gl, i) => { gl.material.opacity = 0.5 + Math.sin(t * 6 + ph + i) * 0.06 + Math.sin(t * 11 + i) * 0.04; });
      signPivot.rotation.z = Math.sin(t * 1.3 + ph) * 0.06;
      for (let i = 0; i < fpos.count; i++) {
        const x = fx0[i] + 0.375;
        fpos.setZ(i, Math.sin(t * 4 + x * 6) * 0.06 * x);
      }
      fpos.needsUpdate = true;
    };
    return g;
  }

  /** 海盜酒館的室內（吹牛大會的等候室與遊戲畫面）：木地板、木牆與屋樑、吧台與酒架、壁爐、掛燈、
   *  兩張長桌（左桌 A、右桌 B）、畫著海景的窗、藏寶圖、骷髏旗與船舵。原點在地板中央，+z 是門口（相機那一側）。
   *  userData.seat(team, i, n) → { x, z, ry }：長桌外側的位置與面向；userData.view：建議的相機（相對原點）。 */
  function createTavernInterior(opts = {}) {
    const g = new T.Group(), r = rng(opts.seed ?? 9);
    const W = 17, D0 = -8, D1 = 9.5, H = 6;
    const plankTex = (base, line, vertical) => {
      const tex = makeCanvasTexture(256, 256, (c, w, h) => {
        c.fillStyle = base; c.fillRect(0, 0, w, h);
        for (let i = 0; i < 8; i++) {
          const shade = 0.88 + ((i * 37) % 11) / 50;
          c.fillStyle = `rgba(0,0,0,${(1 - shade).toFixed(2)})`;
          if (vertical) c.fillRect(i * 32, 0, 32, h); else c.fillRect(0, i * 32, w, 32);
          c.fillStyle = line;
          if (vertical) c.fillRect(i * 32, 0, 3, h); else c.fillRect(0, i * 32, w, 3);
        }
        c.fillStyle = "rgba(40,20,10,0.35)";
        for (let k = 0; k < 14; k++) { c.beginPath(); c.arc((k * 73) % w, (k * 131) % h, 2 + (k % 3), 0, Math.PI * 2); c.fill(); }
      });
      tex.wrapS = tex.wrapT = T.RepeatWrapping;
      return tex;
    };
    const floorTex = plankTex("#7a4f2c", "#3b2412", false);
    floorTex.repeat.set(4, 4);
    const wallTex = plankTex("#8f6238", "#4a2e18", true);
    wallTex.repeat.set(5, 1.5);
    const floorM = new T.MeshStandardMaterial({ map: floorTex, roughness: 0.9 });
    const wallM = new T.MeshStandardMaterial({ map: wallTex, roughness: 0.92 });
    const dark = mat(0x4a2e18), wood = mat(0x8b5e36), stone = mat(0x6f6a63), iron = mat(0x2b2b30, { metalness: 0.6, roughness: 0.5 });
    const gold = mat(0xe0b040, { metalness: 0.8, roughness: 0.35, emissive: 0x3a2800, emissiveIntensity: 0.5 });
    const box = (w, h, d, m, x, y, z) => { const o = new T.Mesh(new T.BoxGeometry(w, h, d), m); o.position.set(x, y, z); g.add(o); return o; };

    // 地板、天花板、四面牆
    box(W, 0.2, D1 - D0, floorM, 0, -0.1, (D0 + D1) / 2);
    box(W, 0.25, D1 - D0, dark, 0, H + 0.12, (D0 + D1) / 2);
    box(W, H, 0.3, wallM, 0, H / 2, D0 - 0.15);
    box(W, H, 0.3, wallM, 0, H / 2, D1 + 0.15);
    for (const s of [-1, 1]) box(0.3, H, D1 - D0, wallM, s * (W / 2 + 0.15), H / 2, (D0 + D1) / 2);
    // 屋樑與柱子、牆腳
    for (let z = D0 + 1.5; z < D1; z += 3) box(W, 0.35, 0.3, dark, 0, H - 0.2, z);
    for (const s of [-1, 1]) {
      box(0.3, 0.35, D1 - D0, dark, s * (W / 2 - 0.2), H - 0.2, (D0 + D1) / 2);
      for (let z = D0 + 0.3; z < D1; z += 3.6) box(0.3, H, 0.3, dark, s * (W / 2 - 0.15), H / 2, z);
      box(0.12, 0.3, D1 - D0, dark, s * (W / 2 - 0.06), 0.15, (D0 + D1) / 2);
    }
    for (const x of [-W / 2 + 0.3, -2.6, 2.6, W / 2 - 0.3]) box(0.3, H, 0.3, dark, x, H / 2, D0 + 0.15);
    box(W, 0.3, 0.12, dark, 0, 0.15, D0 + 0.06);

    // 吧台與酒架
    box(7.2, 1.1, 0.9, wood, 0, 0.55, D0 + 1.6);
    box(7.5, 0.12, 1.1, dark, 0, 1.16, D0 + 1.6);
    for (let i = -3; i <= 3; i++) box(0.08, 1.0, 0.04, dark, i * 1.05, 0.55, D0 + 2.07);
    const bottleCols = [0x3f7a3a, 0x7a2e2a, 0x2e4f7a, 0x8a6a2a, 0x5a3a7a, 0x2f6f6a];
    for (const y of [2.0, 2.9]) {
      box(6.4, 0.08, 0.45, dark, 0, y, D0 + 0.3);
      for (let i = 0; i < 13; i++) {
        const col = bottleCols[Math.floor(r() * bottleCols.length)], h = 0.32 + r() * 0.16;
        const glass = mat(col, { emissive: col, emissiveIntensity: 0.25, roughness: 0.25, metalness: 0.1 });
        const b = new T.Mesh(new T.CylinderGeometry(0.09, 0.1, h, 7), glass);
        b.position.set(-2.95 + i * 0.49 + r() * 0.08, y + 0.04 + h / 2, D0 + 0.3);
        g.add(b);
        const neck = new T.Mesh(new T.CylinderGeometry(0.035, 0.05, 0.13, 6), glass);
        neck.position.set(b.position.x, y + 0.04 + h + 0.06, b.position.z);
        g.add(neck);
      }
    }
    for (let i = 0; i < 4; i++) {                          // 吧台上的酒杯
      const m = createMug(0.22);
      m.position.set(-2.4 + i * 1.5 + r() * 0.3, 1.22, D0 + 1.5 + r() * 0.2);
      m.rotation.y = r() * 6;
      g.add(m);
    }
    const signTex = makeCanvasTexture(512, 160, (c, w, h) => {
      c.fillStyle = "#4a2c16"; c.fillRect(0, 0, w, h);
      c.strokeStyle = "#e8c070"; c.lineWidth = 10; c.strokeRect(8, 8, w - 16, h - 16);
      c.fillStyle = "#ffe2a0"; c.font = "bold 84px sans-serif"; c.textAlign = "center"; c.textBaseline = "middle";
      c.fillText(opts.sign || "吹牛酒館", w / 2, h / 2 + 4);
    });
    const sign = box(3.4, 1.05, 0.1, new T.MeshStandardMaterial({ map: signTex, roughness: 0.8, emissive: 0x332211, emissiveIntensity: 0.4 }), 0, 4.05, D0 + 0.12);
    sign.castShadow = false;

    // 牆上的骷髏旗、船舵、藏寶圖
    const flagTex = makeCanvasTexture(160, 112, (c, w, h) => {
      c.fillStyle = "#16161a"; c.fillRect(0, 0, w, h);
      c.fillStyle = "#f2eee4"; c.beginPath(); c.arc(w / 2, h * 0.4, 22, 0, Math.PI * 2); c.fill(); c.fillRect(w / 2 - 13, h * 0.48, 26, 16);
      c.fillStyle = "#16161a"; c.beginPath(); c.arc(w / 2 - 8, h * 0.4, 6, 0, Math.PI * 2); c.arc(w / 2 + 8, h * 0.4, 6, 0, Math.PI * 2); c.fill();
      c.strokeStyle = "#f2eee4"; c.lineWidth = 8; c.lineCap = "round";
      c.beginPath(); c.moveTo(w / 2 - 40, h * 0.76); c.lineTo(w / 2 + 40, h * 0.9); c.moveTo(w / 2 + 40, h * 0.76); c.lineTo(w / 2 - 40, h * 0.9); c.stroke();
    });
    const flag = box(1.6, 1.12, 0.03, new T.MeshStandardMaterial({ map: flagTex, roughness: 0.95 }), -5.2, 3.6, D0 + 0.05);
    flag.rotation.z = 0.04;
    const wheel = new T.Group();
    wheel.add(new T.Mesh(new T.TorusGeometry(0.62, 0.06, 6, 20), wood));
    for (let i = 0; i < 8; i++) {
      const sp = new T.Mesh(new T.CylinderGeometry(0.035, 0.035, 1.6, 5), wood);
      sp.rotation.z = (i / 8) * Math.PI;
      wheel.add(sp);
    }
    wheel.add(new T.Mesh(new T.CylinderGeometry(0.14, 0.14, 0.12, 8), dark).rotateX(Math.PI / 2));
    wheel.position.set(5.2, 3.5, D0 + 0.12);
    g.add(wheel);
    const mapTex = makeCanvasTexture(256, 192, (c, w, h) => {
      c.fillStyle = "#e7d3a3"; c.fillRect(0, 0, w, h);
      c.fillStyle = "#b8955b"; c.fillRect(0, 0, w, 6); c.fillRect(0, h - 6, w, 6);
      c.fillStyle = "#8fa86a";
      for (const [x, y, s] of [[60, 70, 30], [170, 60, 22], [130, 140, 34]]) { c.beginPath(); c.ellipse(x, y, s, s * 0.7, 0.4, 0, Math.PI * 2); c.fill(); }
      c.strokeStyle = "#7a2e2a"; c.lineWidth = 4; c.setLineDash([8, 6]);
      c.beginPath(); c.moveTo(60, 70); c.quadraticCurveTo(120, 30, 170, 60); c.quadraticCurveTo(200, 120, 130, 140); c.stroke();
      c.setLineDash([]); c.lineWidth = 6;
      c.beginPath(); c.moveTo(120, 130); c.lineTo(140, 150); c.moveTo(140, 130); c.lineTo(120, 150); c.stroke();
    });
    box(0.03, 1.2, 1.6, new T.MeshStandardMaterial({ map: mapTex, roughness: 0.95 }), -W / 2 + 0.03, 2.8, 2.4);

    // 窗（右牆）：外面是黃昏的海
    const seaTex = makeCanvasTexture(256, 256, (c, w, h) => {
      const sky = c.createLinearGradient(0, 0, 0, h * 0.62);
      sky.addColorStop(0, "#27355e"); sky.addColorStop(0.6, "#c86a4a"); sky.addColorStop(1, "#f2b26b");
      c.fillStyle = sky; c.fillRect(0, 0, w, h * 0.62);
      const sea = c.createLinearGradient(0, h * 0.62, 0, h);
      sea.addColorStop(0, "#2d5f7a"); sea.addColorStop(1, "#10324a");
      c.fillStyle = sea; c.fillRect(0, h * 0.62, w, h);
      c.fillStyle = "rgba(255,210,150,0.55)";
      for (let k = 0; k < 12; k++) c.fillRect(w * 0.45 + (k % 3) * 8 - 12, h * 0.64 + k * 7, 30 - k * 2, 2);
      c.fillStyle = "#1d2a33"; c.beginPath(); c.ellipse(w * 0.22, h * 0.62, 40, 14, 0, Math.PI, 0); c.fill();
      c.fillStyle = "#fff2c4"; c.beginPath(); c.arc(w * 0.75, h * 0.2, 12, 0, Math.PI * 2); c.fill();
    });
    const paneM = new T.MeshBasicMaterial({ map: seaTex });
    const windows = [];
    for (const z of [-3.6, 2.6]) {
      const pane = new T.Mesh(new T.PlaneGeometry(1.8, 1.6), paneM);
      pane.rotation.y = -Math.PI / 2;
      pane.position.set(W / 2 - 0.02, 2.6, z);
      g.add(pane);
      windows.push(pane);
      box(0.14, 0.12, 2.0, dark, W / 2 - 0.08, 3.44, z);
      box(0.14, 0.16, 2.0, dark, W / 2 - 0.08, 1.76, z);
      for (const dz of [-0.95, 0, 0.95]) box(0.14, 1.7, 0.1, dark, W / 2 - 0.08, 2.6, z + dz);
      box(0.14, 0.08, 1.9, dark, W / 2 - 0.08, 2.6, z);
    }

    // 壁爐（左牆）
    const fx = -W / 2 + 0.6, fz = -3.2;
    box(1.0, 2.4, 2.6, stone, fx, 1.2, fz);
    box(1.2, 0.25, 3.0, dark, fx + 0.1, 2.45, fz);
    box(0.9, 2.9, 1.4, stone, fx - 0.1, 4.0, fz);
    const hole = box(0.4, 1.2, 1.5, mat(0x120a06), fx + 0.32, 0.7, fz);
    hole.castShadow = false;
    const flames = [];
    for (let i = 0; i < 5; i++) {
      const fm = new T.MeshBasicMaterial({ color: i % 2 ? 0xffb347 : 0xff6a2a, transparent: true, opacity: 0.9 });
      const f = new T.Mesh(new T.ConeGeometry(0.16 + r() * 0.08, 0.6 + r() * 0.3, 6), fm);
      f.position.set(fx + 0.45, 0.4, fz - 0.5 + i * 0.25);
      g.add(f);
      flames.push(f);
    }
    for (let i = 0; i < 3; i++) {
      const log = new T.Mesh(new T.CylinderGeometry(0.08, 0.08, 1.1, 6), dark);
      log.rotation.x = Math.PI / 2; log.rotation.z = (i - 1) * 0.3;
      log.position.set(fx + 0.45, 0.12 + (i === 1 ? 0.1 : 0), fz);
      g.add(log);
    }
    const fireGlow = createGlow(0xff8a3a, 3.2, 0.6);
    fireGlow.position.set(fx + 0.9, 0.8, fz);
    g.add(fireGlow);
    const fireLight = new T.PointLight(0xff8a3a, 14, 9, 1.6);
    fireLight.position.set(fx + 1.2, 1.0, fz);
    g.add(fireLight);

    // 兩張長桌（左 A、右 B）與長凳、桌上的酒杯、蠟燭、金幣
    const TX = 3.1, TZ = -2.4, TL = 4.6;
    const candles = [];
    for (const s of [-1, 1]) {
      const t = new T.Group();
      const top = new T.Mesh(new T.BoxGeometry(1.3, 0.14, TL), wood);
      top.position.y = 0.95;
      t.add(top);
      for (const dx of [-0.5, 0.5]) for (const dz of [-TL / 2 + 0.3, TL / 2 - 0.3]) {
        const leg = new T.Mesh(new T.BoxGeometry(0.14, 0.9, 0.14), dark);
        leg.position.set(dx, 0.45, dz);
        t.add(leg);
      }
      const bench = new T.Mesh(new T.BoxGeometry(0.45, 0.1, TL - 0.3), dark);
      bench.position.set(-s * 1.05, 0.5, 0);
      t.add(bench);
      for (let i = 0; i < 5; i++) {
        const m = createMug(0.24);
        m.position.set((r() - 0.5) * 0.6, 1.02, -TL / 2 + 0.5 + i * 0.9);
        m.rotation.y = r() * 6;
        t.add(m);
      }
      for (let i = 0; i < 3; i++) {                     // 金幣堆
        const pile = new T.Group();
        for (let k = 0; k < 4 + Math.floor(r() * 4); k++) {
          const coin = new T.Mesh(new T.CylinderGeometry(0.09, 0.09, 0.025, 10), gold);
          coin.position.set((r() - 0.5) * 0.05, k * 0.026, (r() - 0.5) * 0.05);
          pile.add(coin);
        }
        pile.position.set(s * 0.35 * (i % 2 ? 1 : -1), 1.03, -1.4 + i * 1.3);
        t.add(pile);
      }
      const candle = new T.Mesh(new T.CylinderGeometry(0.05, 0.05, 0.22, 6), mat(0xf4e8c8));
      candle.position.set(0, 1.13, 0.2);
      t.add(candle);
      const cg = createGlow(0xffc070, 0.9, 0.8);
      cg.position.set(0, 1.32, 0.2);
      t.add(cg);
      candles.push(cg);
      t.position.set(s * TX, 0, TZ);
      g.add(t);
    }

    // 掛燈：兩張長桌上方各一盞
    const lamps = [];
    for (const s of [-1, 1]) {
      const lamp = new T.Group();
      const chain = new T.Mesh(new T.CylinderGeometry(0.02, 0.02, 1.3, 4), iron);
      chain.position.y = 0.65;
      lamp.add(chain);
      const brass = mat(0x9a7438, { metalness: 0.7, roughness: 0.4, emissive: 0x3a2408, emissiveIntensity: 0.6 });
      for (const y of [0.22, -0.22]) {
        const ring = new T.Mesh(new T.CylinderGeometry(y > 0 ? 0.14 : 0.2, y > 0 ? 0.2 : 0.16, 0.08, 6), brass);
        ring.position.y = y;
        lamp.add(ring);
      }
      for (let k = 0; k < 4; k++) {
        const bar = new T.Mesh(new T.BoxGeometry(0.025, 0.44, 0.025), brass);
        bar.position.set(Math.cos(k * Math.PI / 2) * 0.17, 0, Math.sin(k * Math.PI / 2) * 0.17);
        lamp.add(bar);
      }
      const flame = new T.Mesh(new T.SphereGeometry(0.13, 8, 6), new T.MeshBasicMaterial({ color: 0xffd38a }));
      lamp.add(flame);
      const gl = createGlow(0xffb35c, 2.4, 0.7);
      lamp.add(gl);
      const light = new T.PointLight(0xffb35c, 16, 11, 1.5);
      light.position.y = -0.25;
      lamp.add(light);
      lamp.position.set(s * TX, H - 1.5, TZ);
      g.add(lamp);
      lamps.push({ lamp, gl, light });
    }

    // 角落的酒桶
    [[6.6, -6.2, 0.75, 0], [5.7, -6.3, 0.7, 0], [6.2, -6.2, 0.62, 1], [-6.7, 5.6, 0.7, 0], [6.8, 6.4, 0.7, 0], [-6.6, 6.5, 0.65, 0]]
      .forEach(([x, z, s, stack], i) => {
        const b = createBarrel(s, 30 + i);
        b.position.set(x, stack ? s * 1.25 : 0, z);
        g.add(b);
      });

    shadow(g);
    [...windows, sign].forEach(o => { o.castShadow = false; });
    const ph = r() * 6;
    g.userData.update = t => {
      flames.forEach((f, i) => {
        const k = 1 + Math.sin(t * 9 + i * 1.7) * 0.18 + Math.sin(t * 17 + i) * 0.08;
        f.scale.set(1, k, 1);
        f.position.y = 0.3 + 0.3 * k * 0.5;
      });
      const flick = 1 + Math.sin(t * 7 + ph) * 0.08 + Math.sin(t * 13.3) * 0.05;
      fireLight.intensity = 14 * flick;
      fireGlow.material.opacity = 0.55 * flick;
      lamps.forEach(({ lamp, gl, light }, i) => {
        lamp.rotation.z = Math.sin(t * 0.9 + i * 2) * 0.03;
        const k = 1 + Math.sin(t * 5 + i * 3 + ph) * 0.05;
        light.intensity = 16 * k;
        gl.material.opacity = 0.65 * k;
      });
      candles.forEach((c, i) => { c.material.opacity = 0.7 + Math.sin(t * 8 + i * 2) * 0.12; });
    };
    /** 座位：長桌外側（左桌 A、右桌 B），面向桌子、稍微轉向門口的相機。 */
    g.userData.seat = (team, i, n) => {
      const s = team === "A" ? -1 : 1, step = Math.min(1.6, (TL - 0.6) / Math.max(1, n));
      return { x: s * (TX + 1.05), z: TZ + (i - (n - 1) / 2) * step, ry: s < 0 ? Math.PI / 2 - 0.45 : -Math.PI / 2 + 0.45 };
    };
    g.userData.view = { target: [0, 1.6, -2.9], r: 10.2, az: 0, pol: 1.24 };
    return g;
  }

  global.FEYN = {
    VERDICT_COLORS, TEAM_COLORS,
    rng, noise2, animate, createGlow,
    kenney, kenneyAvailable, kenneyNames, KENNEY_SETS,
    createEnvironment, createSky, createOcean, waterMaterial,
    createIsland, createRock, createPalm, createBush,
    createLighthouse,
    createStone, createFlag, createTeamBanner,
    createCrate, createCrateStack,
    createBridgehead, createLanternPost, createArchGuide,
    createFogBank, createBoat, createSeagull, createGullFlock,
    createBurst, createAvatar, createLibraryTower, createDock, labelTexture,
    createBarrel, createMug, createTavern, createTavernInterior,
  };
})(window);
