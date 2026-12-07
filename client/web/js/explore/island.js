/* 探險島的 3D 場景（specs/expedition.md §14）。
 *
 *   const isle = APP.expIsland.build(world)   world＝EXP_WORLD 的內容
 *   isle.group                                 加進場景的根節點
 *   isle.height(x, z)                          地面高度（< 0.15 表示海）
 *   isle.encounters.get(id) → { obj, data, setDone(animate), setNear(on), hit(), defeat() }
 *   isle.gates[i] → { x, z, obj, open(animate) }
 *   isle.mapImage                              小地圖用的俯視圖（canvas）
 *   isle.lightUp()                             通關時點亮山頂燈塔
 *
 * 座標與 Server 一致：x 向東、z 向南；第一區在南邊的海灘，越往北越高，最北是山頂燈塔。
 * 地形照 world.map（Server 抽的地圖範本）：道路的彎法、海岸線、湖泊、山丘、村莊位置；各區風景照 zone.theme。
 * 遭遇模型依 encounter.variant 換樣式（村民、怪物、遺跡、奇花、寶箱各有 2–3 種）。
 * 全部程式建模（加上 Kenney 的植物與石頭），不需要外部模型檔。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const F = window.FEYN;
  const T = THREE;
  // 寫實模型（env_realistic.js，Poly Haven）：R() 取模型（沒有時 null），real() 先放低多邊形、載入後換掉
  const R = (name, opts) => (F.realModel ? F.realModel(name, opts) : null);
  const real = (make, fallback) => (F.realSlot ? F.realSlot(make, fallback) : fallback);
  /** 寫實版（models_hq.js、models_bosses.js；畫質低時沒有）：有就用，沒有回傳 null。 */
  const hq = (name, ...args) => (F.hq && F.hq[name] && F.hq.wanted() ? F.hq[name](...args) : null);

  // 每一區的配色與植物（依區域順序循環）
  const THEMES = [
    { name: "beach", grass: [0x7cb85a, 0x6aa64c, 0x8cc466], dirt: 0xc9a46a, flora: "palm" },
    { name: "forest", grass: [0x3f7d3a, 0x4a8a40, 0x356f33], dirt: 0x7a5a3a, flora: "pine" },
    { name: "canyon", grass: [0xc98b52, 0xd49a5e, 0xb97a45], dirt: 0xe0b77a, flora: "rock" },
    { name: "mist", grass: [0x7f9a8c, 0x8aa596, 0x74907f], dirt: 0x9a9a8a, flora: "snowpine" },
  ];
  const SUMMIT = { grass: [0x8f8a80, 0x9a968c, 0x857f74], dirt: 0xb8b0a0 };
  const KIND_INFO = {
    villager: { icon: "🧑‍🌾", name: "村民" }, monster: { icon: "👾", name: "迷霧怪" }, cliff: { icon: "🏛️", name: "遺跡" },
    flower: { icon: "🌸", name: "奇花" }, chest: { icon: "🏺", name: "寶箱" }, scholar: { icon: "📜", name: "老學者" },
    boss: { icon: "👑", name: "關主" },
  };
  const BOSS_ICONS = ["🦀", "🦉", "🗿", "🐺"];

  const mat = (color, o) => new T.MeshStandardMaterial(Object.assign({ color, flatShading: true, roughness: 0.85 }, o || {}));
  const mesh = (geo, m, x = 0, y = 0, z = 0) => { const o = new T.Mesh(geo, m); o.position.set(x, y, z); o.castShadow = true; o.receiveShadow = true; return o; };
  const smooth = (e0, e1, x) => { const k = Math.min(1, Math.max(0, (x - e0) / (e1 - e0))); return k * k * (3 - 2 * k); };
  const lerp = (a, b, k) => a + (b - a) * k;

  // ------------------------------------------------------------------ 地形
  const DEFAULT_MAP = { path: [3.5, 0.11, 0, 1.2, 0.27, 1], coast: [5, 3.3], lakes: [], hills: [], seed: 1 };
  const mapOf = world => Object.assign({}, DEFAULT_MAP, world.map || {});
  const themeIndex = (world, i) => { const z = world.zones[i]; return z && z.theme != null ? z.theme : i % THEMES.length; };

  function makeTerrain(world) {
    const zones = world.zones, n = zones.length, b = world.bounds, M = mapOf(world);
    const zoneH = i => 0.8 + i * 1.8 + (i >= n ? 0.6 : 0);
    const summitZ = world.summit.south - 9;
    const [a1, f1, p1, a2, f2, p2] = M.path;
    const path = z => a1 * Math.sin(z * f1 + p1) + a2 * Math.sin(z * f2 + p2);
    const halfW = z => b.x1 + 1.5 + (F.noise2(z * 0.09, M.coast[1], 5) - 0.5) * M.coast[0];
    const lakes = M.lakes.map(l => ({ ...l }));
    const lakeAt = (x, z, pad = 0) => lakes.find(l => Math.hypot(x - l.x, z - l.z) < l.r + pad);
    function base(z) {
      let h = zoneH(0);
      zones.forEach((zn, i) => { h += (zoneH(i + 1) - zoneH(i)) * smooth(zn.north + 1.5, zn.north - 2.5, z); });
      const beach = smooth(zones[0].south - 4, b.z1 - 0.5, z);      // 第一區南邊的沙灘往海裡降
      return lerp(h, 0.3, beach);
    }
    function landHeight(x, z) {
      let h = base(z) + (F.noise2(x * 0.18 + 7, z * 0.18, 9) - 0.5) * 0.55 + (F.noise2(x * 0.5, z * 0.5, 4) - 0.5) * 0.18;
      const d = Math.hypot(x, z - summitZ);
      if (d < 13) h += 1.6 * Math.pow(1 - d / 13, 2);                 // 山頂的小丘
      for (const hl of M.hills) {                                        // 地圖範本的山丘
        const k = Math.hypot(x - hl.x, z - hl.z) / hl.r;
        if (k < 1) h += hl.h * Math.pow(1 - k * k, 2);
      }
      // 道路與遭遇點附近壓平一點，讓人物站得穩
      const p = Math.abs(x - path(z));
      if (p < 2.2) h = lerp(base(z), h, smooth(0.6, 2.2, p));
      for (const l of lakes) {                                           // 湖：往下挖成碗，水面在 l.level
        const k = Math.hypot(x - l.x, z - l.z);
        if (k < l.r + 1.6) h = lerp(l.level - 0.7, h, smooth(l.r - 1.0, l.r + 1.6, k));
      }
      return h;
    }
    function height(x, z) {
      const d = Math.min(halfW(z) - Math.abs(x), z - (b.z0 - 3), b.z1 + 1 - z);
      const k = smooth(-3, 2.2, d);
      return lerp(-1.8, landHeight(x, z), k);
    }
    lakes.forEach(l => { l.level = base(l.z) - 0.3; });
    const zoneAt = z => { for (const zn of zones) if (z > zn.north) return zn.index; return n; };
    const theme = i => (i >= n ? SUMMIT : THEMES[themeIndex(world, i)]);

    const X0 = b.x0 - 12, X1 = b.x1 + 12, Z0 = b.z0 - 10, Z1 = b.z1 + 8;
    const sx = 80, sz = Math.round((Z1 - Z0) / (X1 - X0) * sx);
    const TM = F.terrainMaterial;          // env_realistic.js：寫實貼圖地形；沒有時用原本的低多邊形配色
    let geo = new T.PlaneGeometry(X1 - X0, Z1 - Z0, TM ? sx * 2 : sx, TM ? sz * 2 : sz);
    if (!TM) geo = geo.toNonIndexed();
    geo.rotateX(-Math.PI / 2);
    geo.translate((X0 + X1) / 2, 0, (Z0 + Z1) / 2);
    const pos = geo.attributes.position;
    for (let i = 0; i < pos.count; i++) pos.setY(i, height(pos.getX(i), pos.getZ(i)));
    geo.computeVertexNormals();
    if (TM) {
      // 各區的地面：[草, 森林, 沙, 路, 岩, 雪] 的比例與色調
      const LOOK = {
        beach: { w: [1, 0.15, 0, 0, 0, 0], tint: 0xd8ecb8 },
        forest: { w: [0.3, 1, 0, 0, 0, 0], tint: 0xe8f0e0 },
        canyon: { w: [0, 0, 0.2, 1, 0.55, 0], tint: 0xffd8b0 },
        mist: { w: [0.7, 0.5, 0, 0, 0.15, 0], tint: 0xc8d6d0 },
        summit: { w: [0.35, 0, 0, 0, 1, 0], tint: 0xe0e0e0 },
      };
      const lookAt = z => { const zi = zoneAt(z); return LOOK[zi >= n ? "summit" : THEMES[themeIndex(world, zi)].name]; };
      const tint = new T.Color(), tmp = new T.Color(), deep = new T.Color(0x3d8a8a);
      F.applyTerrainWeights(geo, (x, y, z, ny) => {
        const w = [0, 0, 0, 0, 0, 0];
        tint.setRGB(0, 0, 0);
        for (const dz of [-1.4, 0, 1.4]) {                // 區域交界處漸變
          const L = lookAt(z + dz);
          L.w.forEach((v, k) => { w[k] += v / 3; });
          tint.add(tmp.setHex(L.tint).multiplyScalar(1 / 3));
        }
        const noise = F.noise2(x * 0.45, z * 0.45, 11);
        w[0] *= 0.6 + noise * 0.8; w[1] *= 1.4 - noise * 0.8;           // 草與森林交錯成塊
        const put = (k, a) => { for (let j = 0; j < 6; j++) w[j] *= 1 - a; w[k] += a; };
        if (zoneAt(z) >= n) put(5, smooth(zoneH(n) + 0.6, zoneH(n) + 1.6, y));    // 山頂的雪
        put(3, smooth(1.4, 0.7, Math.abs(x - path(z))) * 0.9);                       // 道路
        const lk = lakeAt(x, z, 1.4);
        if (lk) put(3, smooth(lk.r + 1.4, lk.r - 0.4, Math.hypot(x - lk.x, z - lk.z)) * 0.8);   // 湖岸泥地
        if (zoneAt(z) === 0 || y < 0.2) put(2, smooth(0.75, 0.35, y));                // 沙灘（含海岸）
        put(4, smooth(0.8, 0.62, ny));                                                // 陡坡露出岩石
        tint.lerp(deep, smooth(-0.15, -1.4, y));                                    // 水下變暗、偏藍綠
        return { w, tint };
      });
      const ground = new T.Mesh(geo, TM({ scale: 0.5 }));
      ground.receiveShadow = true;
      const hillAt0 = (x, z) => M.hills.reduce((h, hl) => { const k = Math.hypot(x - hl.x, z - hl.z) / hl.r; return k < 1 ? h + hl.h * Math.pow(1 - k * k, 2) : h; }, 0);
      return { ground, height, zoneAt, path, theme, zoneH, summitZ, lakes, lakeAt, hillAt: hillAt0, extent: { X0, X1, Z0, Z1 } };
    }
    const cols = [], c = new T.Color(), nrm = geo.attributes.normal;
    for (let f = 0; f < pos.count / 3; f++) {
      let x = 0, y = 0, z = 0, ny = 0;
      for (let k = 0; k < 3; k++) { x += pos.getX(f * 3 + k) / 3; y += pos.getY(f * 3 + k) / 3; z += pos.getZ(f * 3 + k) / 3; ny += nrm.getY(f * 3 + k) / 3; }
      const zi = zoneAt(z), th = theme(zi), r = F.noise2(x * 3.1, z * 3.1, 2);
      const lk = lakeAt(x, z, 0.9);
      if (lk) c.setHex(0xb9a874).lerp(new T.Color(0x5f7f5a), smooth(lk.r + 0.9, lk.r - 0.6, Math.hypot(x - lk.x, z - lk.z)));
      else if (y < -0.15) c.setHex(0xc9b47e).lerp(new T.Color(0x2f8c8c), smooth(-0.15, -1.5, y));
      else if (y < 0.5 && zi === 0) c.setHex([0xf0dca4, 0xe7d095, 0xf4e3b2][Math.floor(r * 3)]);
      else if (ny < 0.72) c.setHex([0x9b8f80, 0x857a6e, 0xa59a88][Math.floor(r * 3)]);
      else if (Math.abs(x - path(z)) < 1.1) c.setHex(th.dirt).offsetHSL(0, 0, (r - 0.5) * 0.06);
      else if (zi >= n && y > zoneH(n) + 1.0) c.setHex(0xf2f4f6);      // 山頂的雪
      else c.setHex(th.grass[Math.floor(r * 3)]);
      for (let k = 0; k < 3; k++) cols.push(c.r, c.g, c.b);
    }
    geo.setAttribute("color", new T.Float32BufferAttribute(cols, 3));
    const ground = new T.Mesh(geo, new T.MeshStandardMaterial({ vertexColors: true, flatShading: true, roughness: 0.95 }));
    ground.receiveShadow = true;
    const hillAt = (x, z) => M.hills.reduce((h, hl) => { const k = Math.hypot(x - hl.x, z - hl.z) / hl.r; return k < 1 ? h + hl.h * Math.pow(1 - k * k, 2) : h; }, 0);
    return { ground, height, zoneAt, path, theme, zoneH, summitZ, lakes, lakeAt, hillAt, extent: { X0, X1, Z0, Z1 } };
  }

  // ------------------------------------------------------------------ 植物、房子
  function pine(r, snow) {
    const g = new T.Group(), h = 2.2 + r() * 1.6;
    g.add(mesh(new T.CylinderGeometry(0.1, 0.16, h * 0.35, 6), mat(0x6e4a2a), 0, h * 0.17, 0));
    const leaf = mat(snow ? 0x4f6f5f : [0x2f6a3a, 0x3a7a42, 0x285e33][Math.floor(r() * 3)]);
    for (let i = 0; i < 3; i++) {
      const cone = mesh(new T.ConeGeometry(h * (0.34 - i * 0.08), h * 0.42, 7), leaf, 0, h * (0.38 + i * 0.2), 0);
      g.add(cone);
      if (snow) g.add(mesh(new T.ConeGeometry(h * (0.2 - i * 0.05), h * 0.16, 7), mat(0xf4f6f8), 0, h * (0.52 + i * 0.2), 0));
    }
    return g;
  }
  function house(r, roofColor) {
    const h = hq("house", r, roofColor);
    if (h) return h;
    const g = new T.Group();
    const w = 1.6 + r() * 0.6, d = 1.4 + r() * 0.4;
    g.add(mesh(new T.BoxGeometry(w, 1.1, d), mat(0xe9d8b4), 0, 0.55, 0));
    const roof = mesh(new T.ConeGeometry(Math.max(w, d) * 0.78, 0.9, 4), mat(roofColor), 0, 1.55, 0);
    roof.rotation.y = Math.PI / 4;
    g.add(roof);
    g.add(mesh(new T.BoxGeometry(0.36, 0.62, 0.06), mat(0x6e4a2a), 0, 0.31, d / 2 + 0.02));
    const win = mat(0x1c2633, { emissive: 0xffc46b, emissiveIntensity: 0.9 });
    g.add(mesh(new T.BoxGeometry(0.3, 0.26, 0.05), win, w * 0.28, 0.66, d / 2 + 0.02));
    return g;
  }

  // ------------------------------------------------------------------ 遭遇模型
  function glowRing(color) {
    const glow = F.createGlow(color, 3.2, 0);
    glow.position.y = 0.6;
    return glow;
  }

  /** 村民：0 農夫（草帽）、1 漁夫（帽子與釣竿）、2 行商（頭巾與背包）。 */
  function villagerModel(seed, variant = 0) {
    const hqModel = hq("villager", seed, variant);
    if (hqModel) return hqModel;
    const r = F.rng(seed);
    const g = new T.Group();
    const cloth = [new T.Color().setHSL(r(), 0.55, 0.5).getHex(), 0x3d6fa8, 0x8a5a2a][variant % 3];
    g.add(F.createAvatar({ color: cloth, seed }));
    if (variant % 3 === 1) {
      g.add(mesh(new T.CylinderGeometry(0.24, 0.25, 0.16, 10), mat(0x2f4f7a), 0, 1.3, 0));
      g.add(mesh(new T.BoxGeometry(0.3, 0.04, 0.2), mat(0x2f4f7a), 0, 1.24, 0.24));
      const rod = mesh(new T.CylinderGeometry(0.02, 0.03, 1.8, 5), mat(0x6e4a2a), 0.34, 1.2, 0.1);
      rod.rotation.z = -0.55;
      g.add(rod);
      g.add(mesh(new T.CylinderGeometry(0.006, 0.006, 0.9, 3), mat(0xeeeeee), 0.83, 1.5, 0.1));
      g.add(mesh(new T.SphereGeometry(0.05, 6, 5), mat(0xe0453a), 0.83, 1.04, 0.1));
    } else if (variant % 3 === 2) {
      const band = mesh(new T.TorusGeometry(0.22, 0.07, 6, 12), mat(0xd9a640), 0, 1.22, 0);
      band.rotation.x = Math.PI / 2;
      g.add(band);
      g.add(mesh(new T.BoxGeometry(0.46, 0.5, 0.26), mat(0x7a5a3a), 0, 0.68, -0.3));
      g.add(mesh(new T.BoxGeometry(0.5, 0.12, 0.3), mat(0x5a3d22), 0, 0.98, -0.3));
      g.add(mesh(new T.CylinderGeometry(0.09, 0.09, 0.5, 8), mat(0xb03a2e), 0, 1.06, -0.3).rotateZ(Math.PI / 2));
    } else {
      g.add(mesh(new T.ConeGeometry(0.42, 0.22, 10), mat(0xd9b46a), 0, 1.33, 0));
    }
    return g;
  }

  /** 迷霧怪：0 長角的霧團、1 霧幽靈（飄在空中）、2 刺刺史萊姆（一隻大眼睛）。 */
  function monsterModel(seed, variant = 0) {
    const hqModel = hq("monster", seed, variant);
    if (hqModel) return hqModel;
    const r = F.rng(seed), g = new T.Group(), ph = r() * 6;
    const body = new T.Group();
    g.add(body);
    if (variant % 3 === 1) {
      const sheet = mat(0xd8d0f0, { transparent: true, opacity: 0.88, roughness: 0.4, emissive: 0x6a5aa0, emissiveIntensity: 0.25 });
      body.add(mesh(new T.SphereGeometry(0.62, 12, 10, 0, Math.PI * 2, 0, Math.PI / 2), sheet, 0, 1.25, 0));
      body.add(mesh(new T.CylinderGeometry(0.62, 0.78, 0.8, 12, 1, true), sheet, 0, 0.85, 0));
      for (let k = 0; k < 8; k++) {
        const a = (k / 8) * Math.PI * 2;
        body.add(mesh(new T.ConeGeometry(0.17, 0.32, 5), sheet, Math.cos(a) * 0.7, 0.35, Math.sin(a) * 0.7).rotateX(Math.PI));
      }
      for (const s of [-1, 1]) {
        body.add(mesh(new T.SphereGeometry(0.12, 8, 6), mat(0x1a1030), s * 0.22, 1.35, 0.55));
        const arm = mesh(new T.SphereGeometry(0.2, 8, 6), sheet, s * 0.78, 1.0, 0.1);
        arm.scale.set(0.6, 1, 0.6);
        body.add(arm);
      }
      body.add(mesh(new T.SphereGeometry(0.09, 8, 6), mat(0x1a1030), 0, 1.12, 0.6));
      g.userData.update = t => { body.position.y = 0.35 + Math.sin(t * 1.8 + ph) * 0.18; body.rotation.y = Math.sin(t * 0.6 + ph) * 0.4; };
    } else if (variant % 3 === 2) {
      const goo = mat(0x3f8a4a, { roughness: 0.35, emissive: 0x1f4a25, emissiveIntensity: 0.3 });
      const dome = mesh(new T.SphereGeometry(0.85, 12, 9), goo, 0, 0.5, 0);
      dome.scale.set(1.1, 0.75, 1.1);
      body.add(dome);
      for (let k = 0; k < 9; k++) {
        const a = (k / 9) * Math.PI * 2, tilt = 0.6 + (k % 2) * 0.35;
        const sp = mesh(new T.ConeGeometry(0.1, 0.45, 5), mat(0xc9d860), Math.cos(a) * 0.62 * Math.sin(tilt), 0.5 + Math.cos(tilt) * 0.62, Math.sin(a) * 0.62 * Math.sin(tilt));
        sp.lookAt(sp.position.x * 3, sp.position.y * 3 - 1, sp.position.z * 3);
        sp.rotateX(Math.PI / 2);
        body.add(sp);
      }
      body.add(mesh(new T.SphereGeometry(0.3, 10, 8), mat(0xffffff), 0, 0.72, 0.62));
      body.add(mesh(new T.SphereGeometry(0.15, 8, 6), mat(0xb02020, { emissive: 0x801010, emissiveIntensity: 0.6 }), 0, 0.72, 0.86));
      g.userData.update = t => { const k = Math.sin(t * 3 + ph); body.scale.set(1 + k * 0.05, 1 - k * 0.07, 1 + k * 0.05); };
    } else {
      const color = [0x7a4bc2, 0x4b6fc2, 0x3a8a7a][Math.floor(r() * 3)];
      const blob = mesh(new T.IcosahedronGeometry(0.75, 1), mat(color, { roughness: 0.5 }), 0, 0.8, 0);
      blob.scale.set(1, 0.85, 1);
      body.add(blob);
      for (const s of [-1, 1]) {
        const eye = mesh(new T.SphereGeometry(0.17, 8, 6), mat(0xffffff), s * 0.27, 1.05, 0.58);
        const pupil = mesh(new T.SphereGeometry(0.08, 6, 5), mat(0x101010), s * 0.27, 1.05, 0.72);
        const horn = mesh(new T.ConeGeometry(0.12, 0.4, 6), mat(0xf0e0c0), s * 0.4, 1.55, 0);
        horn.rotation.z = -s * 0.4;
        body.add(eye, pupil, horn);
      }
      const mouth = mesh(new T.TorusGeometry(0.18, 0.04, 5, 10, Math.PI), mat(0x1a1020), 0, 0.72, 0.66);
      mouth.rotation.z = Math.PI;
      body.add(mouth);
      g.userData.update = t => { body.position.y = Math.sin(t * 2.4 + ph) * 0.12; body.rotation.y = Math.sin(t * 0.8 + ph) * 0.3; };
    }
    const fog = F.createFogBank({ seed, count: 5, spread: 1.6, size: 1.4, opacity: 0.35 });
    fog.position.y = 0.4;
    g.add(fog);
    return g;
  }

  /** 遺跡（內部代號 cliff）：倒塌的石門。修好時散落的石塊一塊塊飛回去，疊成兩根石柱與門楣。
   *  0 方石門（門楣上有發光符文）、1 圓柱神殿（鼓形石柱與三角山牆）。兩種的石柱都在 x = ±1.15（碰撞一樣）。 */
  function ruinModel(variant = 0) {
    const hqModel = hq("ruin", variant);
    if (hqModel) return hqModel;
    const g = new T.Group(), round = variant % 2 === 1;
    const stone = round ? [0xd8d2c2, 0xcbc4b2, 0xe2ddd0] : [0xb3a894, 0xa1967f, 0xc2b8a3];
    g.add(mesh(new T.BoxGeometry(3.4, 0.16, 1.4), mat(round ? 0xb8b2a2 : 0x8f8676), 0, 0.08, 0));          // 石台
    for (const s of [-1, 1]) g.add(round
      ? mesh(new T.CylinderGeometry(0.36, 0.4, 0.34, 10), mat(0xb8b2a2), s * 1.15, 0.33, 0)
      : mesh(new T.BoxGeometry(0.62, 0.34, 0.62), mat(0x9a9080), s * 1.15, 0.33, 0));                   // 柱腳
    const piece = (i, x, y, z) => (round
      ? mesh(new T.CylinderGeometry(0.27, 0.27, 0.5, 10), mat(stone[i % 3]), x, y, z)
      : mesh(new T.BoxGeometry(0.5, 0.52, 0.5), mat(stone[i % 3]), x, y, z));
    const rubble = new T.Group();       // 修好前：散落的石塊
    [[1.9, 0.9, 0.5], [-1.8, -0.8, 1.2], [0.4, 1.0, 2.1], [-0.7, 1.15, 0.3], [2.1, -0.6, 2.6]].forEach(([x, z, ry], i) => {
      const b = piece(i, x, 0.2, z);
      if (round) b.rotation.set(Math.PI / 2, ry, 0); else b.rotation.set(0.25 * (i % 2 ? 1 : -1), ry, 0.15);
      b.scale.setScalar(0.8);
      rubble.add(b);
    });
    g.add(rubble);
    const blocks = new T.Group();       // 修好後：一塊塊疊回去的石柱與門楣
    for (const s of [-1, 1]) for (let i = 0; i < 3; i++) blocks.add(piece(i + (s > 0 ? 1 : 0), s * 1.15, 0.76 + i * 0.54, 0));
    if (round) {
      blocks.add(mesh(new T.BoxGeometry(3.0, 0.3, 0.8), mat(0xe2ddd0), 0, 2.42, 0));
      const pg = new T.CylinderGeometry(0.62, 0.62, 3.0, 3).rotateZ(Math.PI / 2).rotateX(-Math.PI / 2);   // 三角柱橫放、尖端朝上
      const pedi = mesh(pg, mat(0xd8d2c2), 0, 2.72, 0);
      pedi.scale.set(1, 0.55, 1);
      blocks.add(pedi);
      blocks.add(mesh(new T.SphereGeometry(0.14, 8, 6), mat(0xffe08a, { emissive: 0xffc040, emissiveIntensity: 1 }), 0, 2.78, 0.36));
    } else {
      blocks.add(mesh(new T.BoxGeometry(3.0, 0.4, 0.66), mat(0xb8ad97), 0, 2.48, 0));
      blocks.add(mesh(new T.BoxGeometry(0.5, 0.22, 0.04), mat(0x8fe6ff, { emissive: 0x5fd0ff, emissiveIntensity: 0.9 }), 0, 2.48, 0.35));
    }
    blocks.children.forEach(b => { b.visible = false; b.userData.home = b.position.clone(); });
    g.add(blocks);
    g.userData.rubble = rubble;
    g.userData.blocks = blocks;
    return g;
  }

  /** 奇花：0 發光的花、1 水晶花（一叢會轉的水晶）、2 螢光菇。 */
  function flowerModel(seed, variant = 0) {
    const hqModel = hq("flower", seed, variant);
    if (hqModel) return hqModel;
    const r = F.rng(seed), g = new T.Group(), ph = r() * 6;
    const color = [0xff7ab8, 0xffd25a, 0x9a7aff][Math.floor(r() * 3)];
    let glow;
    if (variant % 3 === 1) {
      const tint = [0x7ae0ff, 0xff8ad8, 0xa8ff9a][Math.floor(r() * 3)];
      g.add(F.createRock(0.5, seed, 0x8a8478));
      const cluster = new T.Group();
      cluster.position.y = 0.35;
      [[0, 0.55, 0, 0.32, 0], [0.28, 0.35, 0.1, 0.2, 0.5], [-0.25, 0.32, -0.08, 0.22, -0.45], [0.05, 0.28, 0.3, 0.16, 0.3]].forEach(([x, y, z, sz, tz]) => {
        const c = mesh(new T.OctahedronGeometry(sz, 0), mat(tint, { emissive: tint, emissiveIntensity: 0.6, roughness: 0.2, metalness: 0.1 }), x, y, z);
        c.scale.set(0.6, 1.8, 0.6);
        c.rotation.z = tz;
        cluster.add(c);
      });
      g.add(cluster);
      glow = F.createGlow(tint, 2.4, 0.55);
      glow.position.y = 0.9;
      g.userData.update = t => { cluster.rotation.y = t * 0.5 + ph; glow.material.opacity = 0.45 + Math.sin(t * 2.4 + ph) * 0.15; };
    } else if (variant % 3 === 2) {
      const tint = [0x6affd0, 0x8ab8ff, 0xffb86a][Math.floor(r() * 3)];
      const caps = new T.Group();
      [[0, 0, 0, 1], [0.38, 0, 0.18, 0.6], [-0.3, 0, 0.22, 0.5]].forEach(([x, , z, k]) => {
        caps.add(mesh(new T.CylinderGeometry(0.07 * k, 0.1 * k, 0.8 * k, 6), mat(0xf0e8d8), x, 0.4 * k, z));
        const cap = mesh(new T.SphereGeometry(0.42 * k, 10, 8, 0, Math.PI * 2, 0, Math.PI / 2), mat(tint, { emissive: tint, emissiveIntensity: 0.55 }), x, 0.78 * k, z);
        caps.add(cap);
        for (let d = 0; d < 3; d++) caps.add(mesh(new T.SphereGeometry(0.05 * k, 5, 4), mat(0xffffff, { emissive: 0xffffff, emissiveIntensity: 0.5 }),
          x + Math.cos(d * 2.1) * 0.24 * k, 0.78 * k + 0.26 * k, z + Math.sin(d * 2.1) * 0.24 * k));
      });
      g.add(caps);
      glow = F.createGlow(tint, 2.4, 0.5);
      glow.position.y = 0.8;
      g.userData.update = t => { glow.material.opacity = 0.4 + Math.sin(t * 1.6 + ph) * 0.15; caps.scale.y = 1 + Math.sin(t * 2 + ph) * 0.03; };
    } else {
      g.add(mesh(new T.CylinderGeometry(0.04, 0.06, 1.0, 5), mat(0x3f8a3a), 0, 0.5, 0));
      const head = new T.Group();
      head.position.y = 1.05;
      for (let i = 0; i < 6; i++) {
        const pet = mesh(new T.SphereGeometry(0.2, 6, 5), mat(color, { emissive: color, emissiveIntensity: 0.45 }));
        pet.scale.set(1, 0.35, 0.6);
        const a = (i / 6) * Math.PI * 2;
        pet.position.set(Math.cos(a) * 0.22, 0, Math.sin(a) * 0.22);
        pet.rotation.y = -a;
        head.add(pet);
      }
      head.add(mesh(new T.SphereGeometry(0.11, 8, 6), mat(0xffe9a0, { emissive: 0xffd060, emissiveIntensity: 0.8 })));
      g.add(head);
      for (const s of [-1, 1]) {
        const leaf = mesh(new T.SphereGeometry(0.18, 6, 4), mat(0x4a9a42), s * 0.16, 0.35, 0);
        leaf.scale.set(1, 0.25, 0.5);
        g.add(leaf);
      }
      glow = F.createGlow(color, 2.2, 0.55);
      glow.position.y = 1.05;
      g.userData.update = t => { head.rotation.y = t * 0.6 + ph; glow.material.opacity = 0.45 + Math.sin(t * 2 + ph) * 0.15; };
    }
    g.add(glow);
    return g;
  }

  /** 寶箱：0 石台上的機關箱、1 古陶罐（蓋子會掀開）、2 半埋在沙裡的鐵框寶箱。都有 userData.lid（打開的動畫）。 */
  function chestModel(variant = 0) {
    const hqModel = hq("chest", variant);
    if (hqModel) return hqModel;
    const g = new T.Group();
    const trim = mat(0xd4a640, { metalness: 0.6, roughness: 0.35 });
    if (variant % 3 === 1) {
      g.add(mesh(new T.CylinderGeometry(0.9, 1.0, 0.2, 8), mat(0x857a6e), 0, 0.1, 0));
      const clay = mat(0xb8643a);
      const belly = mesh(new T.SphereGeometry(0.55, 12, 10), clay, 0, 0.72, 0);
      belly.scale.set(1, 1.1, 1);
      g.add(belly);
      g.add(mesh(new T.CylinderGeometry(0.26, 0.36, 0.34, 12), clay, 0, 1.3, 0));
      const band = mesh(new T.TorusGeometry(0.52, 0.04, 6, 16), mat(0x2a1c12), 0, 0.8, 0);
      band.rotation.x = Math.PI / 2;
      g.add(band);
      for (const s of [-1, 1]) {
        const handle = mesh(new T.TorusGeometry(0.14, 0.04, 6, 10), clay, s * 0.5, 1.12, 0);
        handle.rotation.y = Math.PI / 2;
        g.add(handle);
      }
      const lidPivot = new T.Group();
      lidPivot.position.set(0, 1.47, -0.28);
      lidPivot.add(mesh(new T.CylinderGeometry(0.3, 0.3, 0.08, 12), mat(0x8a4a2a), 0, 0.04, 0.28));
      lidPivot.add(mesh(new T.SphereGeometry(0.08, 8, 6), trim, 0, 0.12, 0.28));
      g.add(lidPivot);
      g.userData.lid = lidPivot;
    } else if (variant % 3 === 2) {
      // 寫實版（Poly Haven treasure_chest，中／高畫質）：蓋子是獨立節點，絞鍊在後緣；模型還沒載完就先放低多邊形，載完換掉
      const realChest = () => {
        const chest = R("treasure_chest", { width: 1.2 }), lid = chest && chest.getObjectByName("treasure_chest_lid");
        if (!lid) return false;
        const was = g.userData.lid ? g.userData.lid.rotation.x : 0;
        g.clear();
        g.add(mesh(new T.CylinderGeometry(1.1, 1.3, 0.16, 10), mat(0xe2cc94), 0, 0.02, 0));
        chest.position.y = 0.08;
        chest.rotation.z = 0.06;
        g.add(chest);
        lid.rotation.x = was;
        g.userData.lid = lid;
        return true;
      };
      if (realChest()) return g;
      if (F.loadModels && F.realModelsWanted && F.realModelsWanted()) F.loadModels().then(realChest);
      g.add(mesh(new T.CylinderGeometry(1.1, 1.3, 0.16, 10), mat(0xe2cc94), 0, 0.02, 0));
      const box = mesh(new T.BoxGeometry(1.1, 0.55, 0.7), mat(0x5a3d22), 0, 0.3, 0);
      box.rotation.z = 0.08;
      g.add(box);
      const iron = mat(0x4a4f58, { metalness: 0.6, roughness: 0.4 });
      for (const x of [-0.38, 0.38]) g.add(mesh(new T.BoxGeometry(0.08, 0.58, 0.74), iron, x, 0.32, 0));
      const lidPivot = new T.Group();
      lidPivot.position.set(0, 0.58, -0.35);
      const lid = mesh(new T.CylinderGeometry(0.35, 0.35, 1.1, 10, 1, false, 0, Math.PI), mat(0x6e4a2a), 0, 0, 0.35);
      lid.rotation.set(0, 0, Math.PI / 2);
      lidPivot.add(lid);
      for (const x of [-0.38, 0.38]) { const b = mesh(new T.TorusGeometry(0.36, 0.04, 5, 10, Math.PI), iron, x, 0, 0.35); b.rotation.y = Math.PI / 2; lidPivot.add(b); }
      lidPivot.add(mesh(new T.BoxGeometry(0.16, 0.16, 0.06), trim, 0, 0.05, 0.72));
      g.add(lidPivot);
      for (let k = 0; k < 5; k++) g.add(mesh(new T.CylinderGeometry(0.09, 0.09, 0.03, 8), trim, -0.7 + k * 0.32, 0.1, 0.62 + (k % 2) * 0.12));
      g.userData.lid = lidPivot;
    } else {
      g.add(mesh(new T.BoxGeometry(1.6, 0.5, 1.3), mat(0x9b8f80), 0, 0.25, 0));
      g.add(mesh(new T.BoxGeometry(1.8, 0.12, 1.5), mat(0x857a6e), 0, 0.52, 0));
      g.add(mesh(new T.BoxGeometry(0.9, 0.5, 0.6), mat(0x7a5a3a), 0, 0.83, 0));
      g.add(mesh(new T.BoxGeometry(0.94, 0.08, 0.64), trim, 0, 0.62, 0));
      const lidPivot = new T.Group();
      lidPivot.position.set(0, 1.08, -0.3);
      lidPivot.add(mesh(new T.BoxGeometry(0.94, 0.2, 0.64), mat(0x6e4a2a), 0, 0.1, 0.3));
      lidPivot.add(mesh(new T.BoxGeometry(0.16, 0.14, 0.06), trim, 0, 0.04, 0.63));
      g.add(lidPivot);
      for (const s of [-1, 1]) g.add(mesh(new T.BoxGeometry(0.2, 0.2, 0.04), mat(0x3a5a8a, { emissive: 0x6fa8ff, emissiveIntensity: 0.8 }), s * 0.55, 0.28, 0.66));
      g.userData.lid = lidPivot;
    }
    return g;
  }

  function scholarModel() {
    const hqModel = hq("scholar");
    if (hqModel) return hqModel;
    const g = new T.Group();
    const h = house(F.rng(5), 0x6a4a8a);
    h.position.set(0, 0, -1.6);
    g.add(h);
    const av = F.createAvatar({ color: 0x6a4a8a, seed: 11 });
    g.add(av);
    const hat = mesh(new T.ConeGeometry(0.3, 0.5, 8), mat(0x4a3070), 0, 1.5, 0);
    g.add(hat);
    const book = mesh(new T.BoxGeometry(0.34, 0.06, 0.26), mat(0xb03a2e), 0.28, 0.75, 0.25);
    book.rotation.z = 0.3;
    g.add(book);
    return g;
  }

  /** 各區關主：巨蟹、夜梟、石像、風之狼；山頂是守塔者。 */
  function bossModel(zone, theme) {
    const hqModel = hq("boss", zone, theme);
    if (hqModel) return hqModel;
    const g = new T.Group(), body = new T.Group();
    g.add(body);
    let kind = zone < 0 ? "guardian" : ["crab", "owl", "statue", "wolf"][theme % 4];
    if (kind === "crab") {
      const shell = mat(0xd8553a), dark = mat(0x9a2f1f);
      const b = mesh(new T.SphereGeometry(1, 10, 8), shell, 0, 0.9, 0);
      b.scale.set(1.5, 0.7, 1.1);
      body.add(b);
      for (const s of [-1, 1]) {
        const stalk = mesh(new T.CylinderGeometry(0.06, 0.06, 0.5, 5), dark, s * 0.4, 1.6, 0.6);
        const eye = mesh(new T.SphereGeometry(0.16, 8, 6), mat(0x101010), s * 0.4, 1.9, 0.6);
        const arm = mesh(new T.CylinderGeometry(0.14, 0.14, 1.0, 6), shell, s * 1.6, 1.0, 0.7);
        arm.rotation.z = s * 1.0;
        const claw = mesh(new T.SphereGeometry(0.45, 8, 6), shell, s * 2.1, 1.5, 1.0);
        claw.scale.set(1, 0.7, 0.7);
        body.add(stalk, eye, arm, claw);
        for (let k = 0; k < 3; k++) {
          const leg = mesh(new T.CylinderGeometry(0.07, 0.05, 1.0, 5), dark, s * 1.3, 0.4, -0.4 + k * 0.4);
          leg.rotation.z = s * 0.9;
          body.add(leg);
        }
      }
    } else if (kind === "owl") {
      const feather = mat(0x7a5a3a), light = mat(0xc9a77a);
      body.add(mesh(new T.CylinderGeometry(0.7, 0.4, 0.6, 8), mat(0x5a3d22), 0, 0.3, 0));
      const b = mesh(new T.SphereGeometry(1, 10, 8), feather, 0, 1.6, 0);
      b.scale.set(0.95, 1.2, 0.85);
      body.add(b);
      body.add(mesh(new T.SphereGeometry(0.62, 10, 8), light, 0, 1.5, 0.35));
      for (const s of [-1, 1]) {
        body.add(mesh(new T.SphereGeometry(0.3, 10, 8), mat(0xfff2c0, { emissive: 0xffd060, emissiveIntensity: 0.6 }), s * 0.35, 2.15, 0.62));
        body.add(mesh(new T.SphereGeometry(0.14, 8, 6), mat(0x101010), s * 0.35, 2.15, 0.88));
        const tuft = mesh(new T.ConeGeometry(0.18, 0.55, 5), feather, s * 0.55, 2.85, 0);
        tuft.rotation.z = -s * 0.35;
        const wing = mesh(new T.SphereGeometry(0.6, 8, 6), mat(0x5e4228), s * 0.85, 1.5, -0.05);
        wing.scale.set(0.35, 1.0, 0.8);
        body.add(tuft, wing);
      }
      body.add(mesh(new T.ConeGeometry(0.1, 0.3, 5), mat(0xe0a030), 0, 1.92, 0.85));
    } else if (kind === "statue") {
      const stone = mat(0x9b8f80), dark = mat(0x7a6f62);
      for (const s of [-1, 1]) {
        body.add(mesh(new T.BoxGeometry(0.55, 1.0, 0.6), dark, s * 0.4, 0.5, 0));
        body.add(mesh(new T.BoxGeometry(0.45, 1.3, 0.5), stone, s * 1.05, 1.8, 0));
      }
      body.add(mesh(new T.BoxGeometry(1.6, 1.4, 0.9), stone, 0, 1.7, 0));
      body.add(mesh(new T.BoxGeometry(0.9, 0.8, 0.8), stone, 0, 2.85, 0));
      for (const s of [-1, 1]) body.add(mesh(new T.BoxGeometry(0.16, 0.1, 0.05), mat(0x40c0ff, { emissive: 0x40c0ff, emissiveIntensity: 1.5 }), s * 0.2, 2.95, 0.41));
      body.add(mesh(new T.BoxGeometry(0.5, 0.5, 0.05), mat(0x40c0ff, { emissive: 0x2080c0, emissiveIntensity: 1 }), 0, 1.8, 0.46));
    } else if (kind === "wolf") {
      const fur = mat(0x8a929a), dark = mat(0x5a626a);
      const b = mesh(new T.BoxGeometry(1.0, 0.9, 2.0), fur, 0, 1.2, 0);
      body.add(b);
      const head = mesh(new T.BoxGeometry(0.8, 0.75, 0.8), fur, 0, 1.75, 1.1);
      body.add(head);
      body.add(mesh(new T.BoxGeometry(0.42, 0.35, 0.5), dark, 0, 1.6, 1.65));
      for (const s of [-1, 1]) {
        const ear = mesh(new T.ConeGeometry(0.15, 0.4, 4), dark, s * 0.25, 2.3, 1.0);
        body.add(ear);
        body.add(mesh(new T.SphereGeometry(0.07, 6, 5), mat(0xffe070, { emissive: 0xffc030, emissiveIntensity: 1.2 }), s * 0.2, 1.9, 1.51));
        for (const zz of [-0.7, 0.7]) body.add(mesh(new T.BoxGeometry(0.25, 0.85, 0.25), dark, s * 0.35, 0.42, zz));
      }
      const tail = mesh(new T.ConeGeometry(0.2, 1.0, 5), fur, 0, 1.4, -1.3);
      tail.rotation.x = -1.0;
      body.add(tail);
    } else {
      const armor = mat(0x2a3a5a, { metalness: 0.5, roughness: 0.4 }), gold = mat(0xd4a640, { metalness: 0.7, roughness: 0.3 });
      body.add(mesh(new T.CylinderGeometry(0.55, 0.8, 2.2, 8), armor, 0, 1.1, 0));
      body.add(mesh(new T.SphereGeometry(0.45, 10, 8), armor, 0, 2.5, 0));
      body.add(mesh(new T.ConeGeometry(0.5, 0.8, 8), gold, 0, 3.1, 0));
      body.add(mesh(new T.BoxGeometry(0.5, 0.08, 0.05), mat(0xff9a3c, { emissive: 0xff7a1c, emissiveIntensity: 2 }), 0, 2.55, 0.43));
      for (const s of [-1, 1]) body.add(mesh(new T.SphereGeometry(0.3, 8, 6), gold, s * 0.7, 2.0, 0));
      body.add(mesh(new T.CylinderGeometry(0.05, 0.05, 3.2, 5), gold, 1.0, 1.6, 0.3));
      const flame = F.createGlow(0xff9a3c, 1.6, 0.9);
      flame.position.set(1.0, 3.3, 0.3);
      body.add(flame);
      body.add(mesh(new T.SphereGeometry(0.22, 8, 6), mat(0xff9a3c, { emissive: 0xff7a1c, emissiveIntensity: 2 }), 0, 1.5, 0.6));
    }
    body.scale.setScalar(zone < 0 ? 1.3 : 1.15);
    const aura = F.createGlow(zone < 0 ? 0xff9a3c : 0xff5a5a, 6, 0.25);
    aura.position.y = 1.5;
    g.add(aura);
    let flash = 0;
    g.userData.update = t => {
      body.position.y = Math.abs(Math.sin(t * 1.6)) * 0.12;
      body.rotation.y = Math.sin(t * 0.5) * 0.15;
      aura.material.opacity = 0.2 + Math.sin(t * 2) * 0.08 + flash;
      flash *= 0.9;
    };
    g.userData.hit = () => { flash = 0.8; };
    return g;
  }

  // ------------------------------------------------------------------ 關卡
  const GATE_COLORS = { 木門: 0x8a5d35, 吊橋: 0x6e4a2a, 石階: 0x9b8f80, 雲梯: 0xcfe0f0 };
  function gateModel(zone, height) {
    const hqGate = hq("gate", zone);
    const g = hqGate ? hqGate.obj : new T.Group();
    const doors = [];
    if (!hqGate) {
      const color = GATE_COLORS[zone.gate] || 0x8a5d35;
      const post = mat(0x5a3d22), stone = mat(0x857a6e);
      for (const s of [-1, 1]) {
        g.add(mesh(new T.BoxGeometry(0.7, 3.4, 0.7), stone, s * 3.0, 1.7, 0));
        g.add(mesh(new T.ConeGeometry(0.55, 0.6, 4), post, s * 3.0, 3.7, 0));
      }
      g.add(mesh(new T.BoxGeometry(6.6, 0.4, 0.5), post, 0, 3.3, 0));
      for (const s of [-1, 1]) {
        const pivot = new T.Group();
        pivot.position.set(s * 2.6, 0, 0);
        const d = mesh(new T.BoxGeometry(2.6, 2.8, 0.22), mat(color), -s * 1.3, 1.45, 0);
        pivot.add(d);
        for (let k = 0; k < 3; k++) pivot.add(mesh(new T.BoxGeometry(2.5, 0.12, 0.26), post, -s * 1.3, 0.5 + k * 0.95, 0));
        g.add(pivot);
        doors.push({ pivot, s });
      }
    }
    // 兩側的岩壁（擋住關卡以外的地方）
    const wall = new T.Group();
    const r = F.rng(zone.index * 13 + 7);
    for (const s of [-1, 1]) {
      for (let x = 3.9; x < 26; x += 1.5) {
        const xx = s * x, size = 0.9 + r() * 0.6, seed = zone.index * 50 + Math.round(x * 3) + (s > 0 ? 1 : 0), sy = 1.6 + r() * 0.8;
        const low = F.createRock(size, seed, 0x857a6e);
        low.scale.set(1, sy, 1);
        const kind = seed % 3, rh = size * sy * 0.95;
        const rock = real(() => kind === 0 ? R("boulder_01", { height: rh }) : kind === 1 ? R("namaqualand_boulder_02", { height: rh })
          : R("rock_moss_set_01", { variant: seed, height: rh }), low);
        rock.rotation.y = seed * 1.7;
        rock.position.set(xx, height(xx, zone.north) - 0.2, zone.north + (r() - 0.5) * 0.6);
        wall.add(rock);
      }
    }
    if (hqGate) return { obj: g, wall, open: hqGate.open };
    let target = 0, now = 0;
    g.userData.update = () => {
      now += (target - now) * 0.05;
      doors.forEach(d => { d.pivot.rotation.y = d.s * now * 1.6; });
    };
    return { obj: g, wall, open(animate) { target = 1; if (!animate) now = 1; } };
  }

  // ------------------------------------------------------------------ 組裝
  /**
   * 草地（中、高畫質）：一叢叢的草，用 InstancedMesh 一次畫完；顏色照各區的草色，草尖較亮，
   * 頂點著色器讓草尖隨風擺動（越高擺越多）。避開道路、沙灘、湖、陡坡、山頂的雪、遭遇點與房子樹木。
   */
  function makeGrass(world, terr, density, props, avoidPts) {
    const n = world.zones.length, b = world.bounds, H = terr.height, r = F.rng(991 + (mapOf(world).seed % 9973));
    // 一叢 = 5 片細長的三角形葉片，朝不同方向微微外傾
    const pos = [], col = [], nrm = [];
    for (let i = 0; i < 5; i++) {
      const a = (i / 5) * Math.PI * 2 + r() * 0.6, w = 0.035 + r() * 0.02, h = 0.26 + r() * 0.16, lean = 0.06 + r() * 0.08;
      const cx = Math.cos(a), cz = Math.sin(a), px = -cz * w, pz = cx * w, ox = cx * 0.04, oz = cz * 0.04;
      pos.push(ox - px, 0, oz - pz, ox + px, 0, oz + pz, ox + cx * lean, h, oz + cz * lean);
      col.push(0.55, 0.55, 0.55, 0.55, 0.55, 0.55, 1.15, 1.15, 1.0);
      for (let k = 0; k < 3; k++) nrm.push(0, 1, 0);                // 法線朝上：受光和地面一致
    }
    const geo = new T.BufferGeometry();
    geo.setAttribute("position", new T.Float32BufferAttribute(pos, 3));
    geo.setAttribute("normal", new T.Float32BufferAttribute(nrm, 3));
    geo.setAttribute("color", new T.Float32BufferAttribute(col, 3));
    const uTime = { value: 0 };
    const m = new T.MeshStandardMaterial({ vertexColors: true, side: T.DoubleSide, roughness: 0.9 });
    m.onBeforeCompile = sh => {
      sh.uniforms.uTime = uTime;
      sh.vertexShader = "uniform float uTime;\n" + sh.vertexShader.replace("#include <begin_vertex>", `#include <begin_vertex>
        vec3 ip = (modelMatrix * instanceMatrix * vec4(0.0, 0.0, 0.0, 1.0)).xyz;
        float bend = position.y * position.y * 4.0;
        float gust = sin(ip.x * 0.35 + ip.z * 0.22 + uTime * 1.6) * 0.6 + sin(ip.x * 1.7 - ip.z * 1.3 + uTime * 3.1) * 0.25;
        transformed.x += gust * 0.09 * bend;
        transformed.z += gust * 0.05 * bend;`);
    };
    m.customProgramCacheKey = () => "feyn-grass";
    const max = Math.round(9000 * density);
    const mesh = new T.InstancedMesh(geo, m, max);
    const mtx = new T.Matrix4(), q = new T.Quaternion(), s = new T.Vector3(), p = new T.Vector3(), c = new T.Color(), up = new T.Vector3(0, 1, 0);
    let count = 0;
    for (let k = 0; k < max * 6 && count < max; k++) {
      const x = b.x0 - 2 + r() * (b.x1 - b.x0 + 4), z = b.z0 + r() * (b.z1 - b.z0);
      const y = H(x, z), zi = terr.zoneAt(z);
      if (zi >= n || (zi === 0 && y < 0.6) || y < 0.2) continue;             // 山頂、沙灘、海
      if (Math.abs(x - terr.path(z)) < 1.3 || terr.lakeAt(x, z, 0.8)) continue;
      if (Math.abs(H(x + 0.4, z) - H(x - 0.4, z)) > 0.45 || Math.abs(H(x, z + 0.4) - H(x, z - 0.4)) > 0.45) continue;   // 陡坡是岩石
      if (avoidPts.some(([ex, ez]) => Math.hypot(ex - x, ez - z) < 1.1)) continue;
      if (props.some(pp => pp.r > 0.9 && Math.hypot(pp.x - x, pp.z - z) < pp.r)) continue;
      // 一片一片長：雜訊決定這裡是草叢還是空地
      if (F.noise2(x * 0.45, z * 0.45, 31) < 0.38) continue;
      const th = terr.theme(zi);
      c.setHex(th.grass[Math.floor(r() * 3)]).offsetHSL((r() - 0.5) * 0.03, 0.05, (r() - 0.5) * 0.08);
      q.setFromAxisAngle(up, r() * Math.PI * 2);
      const sc = 0.7 + r() * 0.7;
      s.set(sc, sc * (0.8 + r() * 0.5), sc);
      p.set(x, y - 0.02, z);
      mtx.compose(p, q, s);
      mesh.setMatrixAt(count, mtx);
      mesh.setColorAt(count, c);
      count++;
    }
    mesh.count = count;
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    mesh.receiveShadow = true;
    mesh.castShadow = false;
    mesh.frustumCulled = false;
    mesh.userData.update = t => { uTime.value = t; };
    return mesh;
  }

  function build(world) {
    const terr = makeTerrain(world), group = new T.Group();
    group.add(terr.ground);
    const H = terr.height;
    const encs = new Map();
    const avoidPts = world.encounters.map(e => [e.x, e.z]);
    const M = mapOf(world);
    const rnd = F.rng((M.seed % 100000) * 7 + world.pack_id.length * 97 + 13);

    // 遭遇
    world.encounters.forEach((e, i) => {
      let obj;
      const v = e.variant || 0;
      if (e.kind === "villager") obj = villagerModel(i + 3, v);
      else if (e.kind === "monster") obj = monsterModel(i + 5, v);
      else if (e.kind === "cliff") obj = ruinModel(v);
      else if (e.kind === "flower") obj = flowerModel(i + 7, v);
      else if (e.kind === "chest") obj = chestModel(v);
      else if (e.kind === "scholar") obj = scholarModel();
      else obj = bossModel(e.zone, e.zone < 0 ? 0 : themeIndex(world, e.zone));
      obj.position.set(e.x, H(e.x, e.z) - 0.02, e.z);
      if (e.kind !== "cliff") obj.rotation.y = Math.atan2(-e.x * 0.3, 1);      // 大致面向道路與南方
      const ring = glowRing(e.kind === "boss" ? 0xff7a5a : 0xffd77a);
      obj.add(ring);
      group.add(obj);
      const info = KIND_INFO[e.kind] || KIND_INFO.boss;
      const name = e.kind === "boss" ? (e.zone < 0 ? world.summit.boss_name : world.zones[e.zone].boss_name) : info.name;
      const icon = e.kind === "boss" ? (e.zone < 0 ? "🔥" : BOSS_ICONS[themeIndex(world, e.zone) % 4]) : info.icon;
      let done = false;
      const entry = {
        data: e, obj, name, icon,
        get done() { return done; },
        setNear(on) { ring.material.opacity = on ? 0.55 : 0; },
        setDone(animate) {
          if (done) return;
          done = true;
          const k = e.kind;
          if (k === "villager" || k === "scholar") return;
          if (k === "cliff") {                 // 遺跡：石塊從地上飛回原位
            obj.userData.rubble.visible = false;
            obj.userData.blocks.children.forEach((b, j) => {
              if (!animate) { b.visible = true; return; }
              setTimeout(() => {
                const home = b.userData.home, t0 = performance.now();
                b.visible = true;
                const rise = () => {
                  const kk = Math.min(1, (performance.now() - t0) / 380);
                  b.position.set(home.x, 0.2 + (home.y - 0.2) * (1 - (1 - kk) * (1 - kk)), home.z);
                  if (kk < 1) requestAnimationFrame(rise);
                  else { const fx = F.createBurst(0xffe6a0, { count: 10, size: 0.18, life: 0.6 }); fx.position.copy(home); obj.add(fx); }
                };
                requestAnimationFrame(rise);
              }, 200 + j * 170);
            });
            return;
          }
          if (!animate) { obj.visible = false; return; }
          if (k === "chest") obj.userData.lid.rotation.x = -1.6;
          const t0 = performance.now(), s0 = obj.scale.x, delay = k === "chest" ? 900 : 250;
          const shrink = () => {
            const kk = Math.min(1, (performance.now() - t0 - delay) / 600);
            if (kk > 0) obj.scale.setScalar(s0 * (1 - kk));
            if (kk < 1) requestAnimationFrame(shrink); else obj.visible = false;
          };
          requestAnimationFrame(shrink);
        },
        hit() { if (obj.userData.hit) obj.userData.hit(); },
      };
      encs.set(e.encounter_id, entry);
    });

    // 關卡
    const gates = world.zones.map(zn => {
      const gm = gateModel(zn, H);
      gm.obj.position.set(0, H(0, zn.north), zn.north);
      group.add(gm.obj, gm.wall);
      return { x: 0, z: zn.north, zone: zn, ...gm };
    });

    // 植物與房子
    const nearEnc = (x, z, d) => avoidPts.some(([ex, ez]) => Math.hypot(ex - x, ez - z) < d);
    const nearGate = z => world.zones.some(zn => Math.abs(z - zn.north) < 2.5);
    const props = [];        // 碰撞用：{x, z, r}
    // 湖：水面、岸邊的蘆葦；湖本身擋路（碰撞用圓形）
    terr.lakes.forEach((l, k) => {
      const water = new T.Mesh(new T.CircleGeometry(l.r + 0.35, 28), F.waterMaterial({
        color: 0x2f8ea6, opacity: 0.86, waves: 0, ripple: 0.7, emissive: 0x0f3a48, emissiveIntensity: 0.35 }));
      water.rotation.x = -Math.PI / 2;
      water.position.set(l.x, l.level, l.z);
      water.receiveShadow = true;
      group.add(water);
      const lr = F.rng(k * 31 + 5);
      for (let j = 0; j < 7; j++) {
        const a = lr() * Math.PI * 2, d = l.r + 0.2 + lr() * 0.5, rx = l.x + Math.cos(a) * d, rz = l.z + Math.sin(a) * d;
        const rh = 0.5 + lr() * 0.3;
        const reed = hq("reeds", k * 7 + j, rh + 0.2) || F.kenney("grass_large", { height: rh }) || mesh(new T.ConeGeometry(0.1, 0.6, 4), mat(0x5f8a3a));
        reed.position.set(rx, H(rx, rz) - 0.05, rz);
        group.add(reed);
      }
      for (let j = 0; j < 2; j++) {
        const a = lr() * Math.PI * 2, d = lr() * l.r * 0.5;
        const px = l.x + Math.cos(a) * d, pz = l.z + Math.sin(a) * d;
        const hqPad = hq("lilyPad", k * 5 + j);
        const pad = hqPad || mesh(new T.CylinderGeometry(0.28, 0.28, 0.03, 9), mat(0x4f9a4a));
        pad.position.set(px, l.level + (hqPad ? 0.01 : 0.03), pz);
        pad.castShadow = false;
        group.add(pad);
      }
      props.push({ x: l.x, z: l.z, r: l.r - 0.1 });
    });
    const tryPlace = (x, z, minD) => {
      if (H(x, z) < 0.5 || nearEnc(x, z, minD) || nearGate(z) || Math.abs(x - terr.path(z)) < 2.4) return false;
      if (terr.lakeAt(x, z, 1.4)) return false;
      if (Math.hypot(x, z - (world.zones[0].south - 2)) < 4) return false;
      return true;
    };
    const b = world.bounds;
    for (let k = 0; k < 520; k++) {
      const x = b.x0 + 1 + rnd() * (b.x1 - b.x0 - 2), z = b.z0 + 2 + rnd() * (b.z1 - b.z0 - 4);
      if (!tryPlace(x, z, 3.2)) continue;
      const zi = terr.zoneAt(z), th = zi >= world.zones.length ? null : THEMES[themeIndex(world, zi)];
      let o = null, rr = 0.5, soft = false;   // soft：草、小植物、小石頭，玩家可以直接走過去
      const flora = th ? th.flora : "rock";
      // 寫實模型（env_realistic.js，中／高畫質）：先放低多邊形，模型載入後自動換掉
      const pick = n => Math.floor(rnd() * n);
      if (flora === "palm") {
        if (rnd() < 0.35) {
          // 寫實版沒有椰子樹（Poly Haven 沒有），改用海島的闊葉樹與箭袋樹
          o = F.kenney(["tree_palmDetailedTall", "tree_palmBend", "tree_palmTall"][pick(3)], { height: 2.6 + rnd() });
          const tree = [["island_tree_01", 4.2], ["island_tree_02", 3.4], ["tree_small_02", 3.8], ["quiver_tree_02", 2.8], ["jacaranda_tree", 5.0]][pick(5)];
          const h = tree[1] * (0.85 + rnd() * 0.3);
          // 中／高畫質：一半換成程式建模的寫實椰子樹（不多抽亂數，島的配置跟低畫質一樣）
          const hqPalm = k % 2 === 0 ? hq("palm", { seed: k, height: 2.4 + (h % 1.4) }) : null;
          o = hqPalm || real(() => R(tree[0], { height: h }), o);
          rr = 0.6;
        } else {
          const plant = [["fern_02", 0.7], ["shrub_02", 0.9], ["flower_gazania", 0.35], ["shrub_03", 0.6]][pick(4)];
          const v = pick(8), h = plant[1] * (0.8 + rnd() * 0.5);
          o = real(() => R(plant[0], { variant: v, height: h }),
            F.kenney(["plant_bushDetailed", "plant_bushLarge", "grass_large", "flower_redA", "flower_yellowA"][pick(5)], { height: 0.4 + rnd() * 0.3 }));
          rr = 0.4; soft = true;
        }
      } else if (flora === "pine" || flora === "snowpine") {
        if (rnd() < 0.75) {
          const low = pine(rnd, flora === "snowpine"), v = pick(3);
          const h = new T.Box3().setFromObject(low).max.y * 1.3;
          o = real(() => R("fir_sapling_medium", { variant: v, height: h }), low);
        }
        else {
          const kind = [["fern_02", 0.6], ["nettle_plant", 0.7], ["tree_stump_01", 0.45], ["dead_tree_trunk", 0.35]][pick(4)];
          const v = pick(8), h = kind[1] * (0.8 + rnd() * 0.5);
          o = real(() => R(kind[0], { variant: v, height: h }), F.kenney("mushroom_redGroup", { height: 0.3 }));
          soft = true;
        }
        rr = 0.6;
      } else {
        const h = 0.6 + rnd() * 1.4, rock = [["boulder_01"], ["namaqualand_boulder_02"], ["rock_moss_set_01", pick(6)], ["rock_07"]][pick(4)];
        o = real(() => R(rock[0], { variant: rock[1], height: h }),
          F.kenney(["rock_tallA", "rock_largeA", "rock_largeB", "stone_largeA", "rock_smallA"][pick(5)], { height: h }));
        rr = 0.8;
        soft = h < 1.0;          // 小石頭不擋路，大岩石照樣擋
      }
      if (!o || (o.isGroup && !o.children.length)) { o = F.createRock(0.5 + rnd() * 0.4, k + 3); soft = true; }
      o.position.set(x, H(x, z) - 0.05, z);
      o.rotation.y = rnd() * Math.PI * 2;
      group.add(o);
      props.push({ x, z, r: rr, obj: o, soft });
    }
    // 第一區的村莊：幾間小屋
    const village = M.village || { x: -10, z: world.zones[0].south - 7 };
    for (let k = 0, placed = 0; k < 60 && placed < 3; k++) {
      const x = village.x + (rnd() - 0.5) * 14, z = village.z + (rnd() - 0.5) * 9;
      if (!tryPlace(x, z, 4) || props.some(p => Math.hypot(p.x - x, p.z - z) < 3)) continue;
      const hs = house(rnd, [0xb03a2e, 0x3d5a8a, 0x3f8f3a][placed % 3]);
      hs.position.set(x, H(x, z) - 0.05, z);
      hs.rotation.y = (rnd() - 0.5) * 0.8;
      group.add(hs);
      props.push({ x, z, r: 1.4, obj: hs });
      // 屋旁的木桶、木箱（寫實模型；畫質低或沒載入時不放）
      const side = rnd() < 0.5 ? -1 : 1, kind = placed % 2, ca = Math.cos(hs.rotation.y), sa = Math.sin(hs.rotation.y);
      const px = x + ca * side * 1.5 + sa * 0.4, pz = z - sa * side * 1.5 + ca * 0.4;
      const deco = real(() => kind ? R("wooden_crate_01", { width: 0.75 }) : R("wooden_barrels_01", { variant: 0, height: 0.85 }), null);
      deco.position.set(px, H(px, pz) - 0.03, pz);
      deco.rotation.y = hs.rotation.y + side * 0.4;
      group.add(deco);
      placed++;
    }
    // 草地：只在中、高畫質（js/gfx.js）
    const grassDensity = APP.gfx ? APP.gfx.spec.grass : 0;
    if (grassDensity > 0) group.add(makeGrass(world, terr, grassDensity, props, avoidPts));
    // 第三區以上：飄霧
    world.zones.forEach((zn, i) => {
      if (THEMES[themeIndex(world, i)].name !== "mist") return;
      const fog = F.createFogBank({ seed: 50 + i, count: 10, spread: 18, size: 5, opacity: 0.3 });
      fog.position.set(0, H(0, (zn.south + zn.north) / 2) + 1.5, (zn.south + zn.north) / 2);
      group.add(fog);
    });

    // 登島的碼頭與船、山頂燈塔
    const dock = F.createDock({ length: 4.2 });
    dock.position.set(1.6, -0.15, b.z1 - 3.2);
    dock.rotation.y = -Math.PI / 2;
    group.add(dock);
    const boat = F.createBoat({ y: 0.05 });
    boat.scale.setScalar(1.35);
    boat.position.set(3.6, 0.05, b.z1 + 2.5);
    boat.rotation.y = Math.PI / 2;
    group.add(boat);
    const lh = F.createLighthouse();
    const lz = world.summit.north + 4.5;
    lh.position.set(0, H(0, lz) - 0.1, lz);
    lh.scale.setScalar(1.5);
    group.add(lh);
    const beacon = F.createGlow(0xffe08a, 14, 0);
    beacon.position.set(0, H(0, lz) + 6.5, lz);
    group.add(beacon);
    props.push({ x: 0, z: lz, r: 2.2 });

    // 全島共同燈火（§7.1）：登島處的三座火盆，每到一個里程碑點亮一座
    const s0 = world.zones[0].south;
    const braziers = [[-3.3, s0 - 0.8], [3.3, s0 - 0.8], [-3.3, s0 - 3.6]].map(([x, z]) => {
      const hqB = hq("brazier");
      const g = hqB || new T.Group();
      let flame;
      if (hqB) flame = hqB.userData.flame;
      else {
        g.add(mesh(new T.CylinderGeometry(0.16, 0.22, 0.9, 7), mat(0x6b5a48), 0, 0.45, 0));
        g.add(mesh(new T.CylinderGeometry(0.45, 0.25, 0.32, 8), mat(0x8a7560), 0, 1.02, 0));
        flame = mesh(new T.ConeGeometry(0.3, 0.75, 7), mat(0xffa23a, { emissive: 0xff7a1a, emissiveIntensity: 1.2 }), 0, 1.5, 0);
        flame.castShadow = false;
        flame.visible = false;
        g.add(flame);
      }
      const glow = F.createGlow(0xff9a3c, 2.2, 0);
      glow.position.y = 1.5;
      g.add(glow);
      g.position.set(x, H(x, z) - 0.05, z);
      group.add(g);
      props.push({ x, z, r: 0.5 });
      return { flame, glow };
    });

    return {
      /** 點亮前 n 座火盆（全島共同燈火達到的里程碑數）。 */
      setShared(n) {
        braziers.forEach((b, i) => { b.flame.visible = i < n; b.glow.material.opacity = i < n ? 0.75 : 0; });
      },
      group, height: H, zoneAt: terr.zoneAt, encounters: encs, gates, props, boat, lighthouse: lh, kindInfo: KIND_INFO,
      mapImage: renderMap(world, terr),
      lightUp() {
        const t0 = performance.now();
        const step = () => { const k = Math.min(1, (performance.now() - t0) / 1500); beacon.material.opacity = 0.85 * k; if (k < 1) requestAnimationFrame(step); };
        requestAnimationFrame(step);
      },
      dispose() { group.traverse(o => { if (o.geometry) o.geometry.dispose(); }); },
    };
  }

  /** 小地圖的底圖：每單位 3 像素的俯視圖。 */
  /** 小地圖：像畫在羊皮紙上的古地圖——淡淡的水彩、墨線海岸、海岸外兩圈波紋線（v13）。 */
  function renderMap(world, terr) {
    const { X0, X1, Z0, Z1 } = terr.extent, S = 3;
    const w = Math.round((X1 - X0) * S), h = Math.round((Z1 - Z0) * S);
    const c = document.createElement("canvas");
    c.width = w; c.height = h;
    const ctx = c.getContext("2d"), img = ctx.createImageData(w, h), col = new T.Color();
    const PAPER = new T.Color(0xeadcb6), SEA_DEEP = new T.Color(0x8fb0ad), SEA_SHALLOW = new T.Color(0xbfcfb8);
    const land = new Uint8Array(w * h);
    for (let py = 0; py < h; py++) {
      for (let px = 0; px < w; px++) {
        const x = X0 + px / S, z = Z0 + py / S, y = terr.height(x, z), k = py * w + px;
        if (terr.lakeAt(x, z)) col.copy(SEA_DEEP).lerp(PAPER, 0.25);
        else if (y < 0.05) col.copy(SEA_DEEP).lerp(SEA_SHALLOW, Math.max(0, Math.min(1, y + 1.8)) / 1.8);
        else {
          land[k] = 1;
          const zi = terr.zoneAt(z), th = terr.theme(zi);
          if (y < 0.5 && zi === 0) col.setHex(0xead7a4);
          else if (Math.abs(x - terr.path(z)) < 1.0) col.setHex(0xc4a274);
          else col.copy(PAPER).lerp(new T.Color(th.grass[0]), 0.3);
          col.offsetHSL(0, 0, (y - 2) * 0.012 + terr.hillAt(x, z) * 0.05);   // 山丘亮一點
        }
        const i = k * 4;
        img.data[i] = col.r * 255; img.data[i + 1] = col.g * 255; img.data[i + 2] = col.b * 255; img.data[i + 3] = 255;
      }
    }
    // 到陸地的距離（海上，最多 9 格）：畫墨線海岸與兩圈波紋
    const dist = new Uint8Array(w * h).fill(255);
    let front = [];
    for (let k = 0; k < w * h; k++) if (land[k]) { dist[k] = 0; front.push(k); }
    for (let d = 1; d <= 9 && front.length; d++) {
      const next = [];
      for (const k of front) {
        const x = k % w, y = (k / w) | 0;
        for (const n of [x > 0 ? k - 1 : -1, x < w - 1 ? k + 1 : -1, y > 0 ? k - w : -1, y < h - 1 ? k + w : -1]) {
          if (n >= 0 && dist[n] === 255) { dist[n] = d; next.push(n); }
        }
      }
      front = next;
    }
    const ink = (k, r, g, b, a) => {
      const i = k * 4;
      img.data[i] = img.data[i] * (1 - a) + r * a; img.data[i + 1] = img.data[i + 1] * (1 - a) + g * a; img.data[i + 2] = img.data[i + 2] * (1 - a) + b * a;
    };
    for (let k = 0; k < w * h; k++) {
      const d = dist[k];
      if (d === 1) ink(k, 70, 46, 22, 0.9);                       // 海岸墨線
      else if (d === 2) ink(k, 70, 46, 22, 0.35);
      else if (d === 5 || d === 9) ink(k, 70, 90, 88, 0.35);      // 波紋線
    }
    ctx.putImageData(img, 0, 0);
    return { canvas: c, X0, Z0, S };
  }

  APP.expIsland = { build, KIND_INFO };
})();
