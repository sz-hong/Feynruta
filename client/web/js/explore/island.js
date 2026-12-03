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
 * 全部程式建模（加上 Kenney 的植物與石頭），不需要外部模型檔。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const F = window.FEYN;
  const T = THREE;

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
  function makeTerrain(world) {
    const zones = world.zones, n = zones.length, b = world.bounds;
    const zoneH = i => 0.8 + i * 1.8 + (i >= n ? 0.6 : 0);
    const summitZ = world.summit.south - 9;
    const path = z => Math.sin(z * 0.11) * 3.5 + Math.sin(z * 0.27 + 1) * 1.2;
    const halfW = z => b.x1 + 1.5 + (F.noise2(z * 0.09, 3.3, 5) - 0.5) * 5;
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
      // 道路與遭遇點附近壓平一點，讓人物站得穩
      const p = Math.abs(x - path(z));
      if (p < 2.2) h = lerp(base(z), h, smooth(0.6, 2.2, p));
      return h;
    }
    function height(x, z) {
      const d = Math.min(halfW(z) - Math.abs(x), z - (b.z0 - 3), b.z1 + 1 - z);
      const k = smooth(-3, 2.2, d);
      return lerp(-1.8, landHeight(x, z), k);
    }
    const zoneAt = z => { for (const zn of zones) if (z > zn.north) return zn.index; return n; };
    const theme = i => (i >= n ? SUMMIT : THEMES[i % THEMES.length]);

    const X0 = b.x0 - 12, X1 = b.x1 + 12, Z0 = b.z0 - 10, Z1 = b.z1 + 8;
    const sx = 80, sz = Math.round((Z1 - Z0) / (X1 - X0) * sx);
    const geo = new T.PlaneGeometry(X1 - X0, Z1 - Z0, sx, sz).toNonIndexed();
    geo.rotateX(-Math.PI / 2);
    geo.translate((X0 + X1) / 2, 0, (Z0 + Z1) / 2);
    const pos = geo.attributes.position;
    for (let i = 0; i < pos.count; i++) pos.setY(i, height(pos.getX(i), pos.getZ(i)));
    geo.computeVertexNormals();
    const cols = [], c = new T.Color(), nrm = geo.attributes.normal;
    for (let f = 0; f < pos.count / 3; f++) {
      let x = 0, y = 0, z = 0, ny = 0;
      for (let k = 0; k < 3; k++) { x += pos.getX(f * 3 + k) / 3; y += pos.getY(f * 3 + k) / 3; z += pos.getZ(f * 3 + k) / 3; ny += nrm.getY(f * 3 + k) / 3; }
      const zi = zoneAt(z), th = theme(zi), r = F.noise2(x * 3.1, z * 3.1, 2);
      if (y < -0.15) c.setHex(0xc9b47e).lerp(new T.Color(0x2f8c8c), smooth(-0.15, -1.5, y));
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
    return { ground, height, zoneAt, path, theme, zoneH, summitZ, extent: { X0, X1, Z0, Z1 } };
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

  function villagerModel(seed) {
    const r = F.rng(seed);
    const g = new T.Group();
    const av = F.createAvatar({ color: new T.Color().setHSL(r(), 0.55, 0.5).getHex(), seed });
    g.add(av);
    const hat = mesh(new T.ConeGeometry(0.42, 0.22, 10), mat(0xd9b46a), 0, 1.33, 0);
    g.add(hat);
    return g;
  }

  function monsterModel(seed) {
    const r = F.rng(seed), g = new T.Group();
    const color = [0x7a4bc2, 0x4b6fc2, 0x3a8a7a][Math.floor(r() * 3)];
    const body = mesh(new T.IcosahedronGeometry(0.75, 1), mat(color, { roughness: 0.5 }), 0, 0.8, 0);
    body.scale.set(1, 0.85, 1);
    g.add(body);
    for (const s of [-1, 1]) {
      const eye = mesh(new T.SphereGeometry(0.17, 8, 6), mat(0xffffff), s * 0.27, 1.05, 0.58);
      const pupil = mesh(new T.SphereGeometry(0.08, 6, 5), mat(0x101010), s * 0.27, 1.05, 0.72);
      const horn = mesh(new T.ConeGeometry(0.12, 0.4, 6), mat(0xf0e0c0), s * 0.4, 1.55, 0);
      horn.rotation.z = -s * 0.4;
      g.add(eye, pupil, horn);
    }
    const mouth = mesh(new T.TorusGeometry(0.18, 0.04, 5, 10, Math.PI), mat(0x1a1020), 0, 0.72, 0.66);
    mouth.rotation.z = Math.PI;
    g.add(mouth);
    const fog = F.createFogBank({ seed, count: 5, spread: 1.6, size: 1.4, opacity: 0.35 });
    fog.position.y = 0.4;
    g.add(fog);
    const ph = r() * 6;
    g.userData.update = t => { body.position.y = 0.8 + Math.sin(t * 2.4 + ph) * 0.12; body.rotation.y = Math.sin(t * 0.8 + ph) * 0.3; };
    return g;
  }

  /** 遺跡（內部代號 cliff）：倒塌的石門。修好時散落的石塊一塊塊飛回去，疊成兩根石柱與門楣。 */
  function ruinModel() {
    const g = new T.Group();
    const stone = [0xb3a894, 0xa1967f, 0xc2b8a3];
    g.add(mesh(new T.BoxGeometry(3.4, 0.16, 1.4), mat(0x8f8676), 0, 0.08, 0));          // 石台
    for (const s of [-1, 1]) g.add(mesh(new T.BoxGeometry(0.62, 0.34, 0.62), mat(0x9a9080), s * 1.15, 0.33, 0));   // 柱腳
    const rubble = new T.Group();       // 修好前：散落的石塊
    [[1.9, 0.9, 0.5], [-1.8, -0.8, 1.2], [0.4, 1.0, 2.1], [-0.7, 1.15, 0.3], [2.1, -0.6, 2.6]].forEach(([x, z, ry], i) => {
      const b = mesh(new T.BoxGeometry(0.5, 0.32, 0.5), mat(stone[i % 3]), x, 0.16, z);
      b.rotation.set(0.25 * (i % 2 ? 1 : -1), ry, 0.15);
      rubble.add(b);
    });
    g.add(rubble);
    const blocks = new T.Group();       // 修好後：一塊塊疊回去的石柱與門楣
    for (const s of [-1, 1]) for (let i = 0; i < 3; i++)
      blocks.add(mesh(new T.BoxGeometry(0.5, 0.52, 0.5), mat(stone[(i + (s > 0 ? 1 : 0)) % 3]), s * 1.15, 0.76 + i * 0.54, 0));
    blocks.add(mesh(new T.BoxGeometry(3.0, 0.4, 0.66), mat(0xb8ad97), 0, 2.48, 0));
    const rune = mesh(new T.BoxGeometry(0.5, 0.22, 0.04), mat(0x8fe6ff, { emissive: 0x5fd0ff, emissiveIntensity: 0.9 }), 0, 2.48, 0.35);
    blocks.add(rune);
    blocks.children.forEach(b => { b.visible = false; b.userData.home = b.position.clone(); });
    g.add(blocks);
    g.userData.rubble = rubble;
    g.userData.blocks = blocks;
    return g;
  }

  function flowerModel(seed) {
    const r = F.rng(seed), g = new T.Group();
    const color = [0xff7ab8, 0xffd25a, 0x9a7aff][Math.floor(r() * 3)];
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
    const glow = F.createGlow(color, 2.2, 0.55);
    glow.position.y = 1.05;
    g.add(glow);
    const ph = r() * 6;
    g.userData.update = t => { head.rotation.y = t * 0.6 + ph; glow.material.opacity = 0.45 + Math.sin(t * 2 + ph) * 0.15; };
    return g;
  }

  function chestModel() {
    const g = new T.Group();
    g.add(mesh(new T.BoxGeometry(1.6, 0.5, 1.3), mat(0x9b8f80), 0, 0.25, 0));
    g.add(mesh(new T.BoxGeometry(1.8, 0.12, 1.5), mat(0x857a6e), 0, 0.52, 0));
    const box = mesh(new T.BoxGeometry(0.9, 0.5, 0.6), mat(0x7a5a3a), 0, 0.83, 0);
    g.add(box);
    const trim = mat(0xd4a640, { metalness: 0.6, roughness: 0.35 });
    g.add(mesh(new T.BoxGeometry(0.94, 0.08, 0.64), trim, 0, 0.62, 0));
    const lidPivot = new T.Group();
    lidPivot.position.set(0, 1.08, -0.3);
    const lid = mesh(new T.BoxGeometry(0.94, 0.2, 0.64), mat(0x6e4a2a), 0, 0.1, 0.3);
    lidPivot.add(lid);
    lidPivot.add(mesh(new T.BoxGeometry(0.16, 0.14, 0.06), trim, 0, 0.04, 0.63));
    g.add(lidPivot);
    for (const s of [-1, 1]) {
      const rune = mesh(new T.BoxGeometry(0.2, 0.2, 0.04), mat(0x3a5a8a, { emissive: 0x6fa8ff, emissiveIntensity: 0.8 }), s * 0.55, 0.28, 0.66);
      g.add(rune);
    }
    g.userData.lid = lidPivot;
    return g;
  }

  function scholarModel() {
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
  function bossModel(zone) {
    const g = new T.Group(), body = new T.Group();
    g.add(body);
    let kind = zone < 0 ? "guardian" : ["crab", "owl", "statue", "wolf"][zone % 4];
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
    const g = new T.Group();
    const color = GATE_COLORS[zone.gate] || 0x8a5d35;
    const post = mat(0x5a3d22), stone = mat(0x857a6e);
    for (const s of [-1, 1]) {
      g.add(mesh(new T.BoxGeometry(0.7, 3.4, 0.7), stone, s * 3.0, 1.7, 0));
      g.add(mesh(new T.ConeGeometry(0.55, 0.6, 4), post, s * 3.0, 3.7, 0));
    }
    g.add(mesh(new T.BoxGeometry(6.6, 0.4, 0.5), post, 0, 3.3, 0));
    const doors = [];
    for (const s of [-1, 1]) {
      const pivot = new T.Group();
      pivot.position.set(s * 2.6, 0, 0);
      const d = mesh(new T.BoxGeometry(2.6, 2.8, 0.22), mat(color), -s * 1.3, 1.45, 0);
      pivot.add(d);
      for (let k = 0; k < 3; k++) pivot.add(mesh(new T.BoxGeometry(2.5, 0.12, 0.26), post, -s * 1.3, 0.5 + k * 0.95, 0));
      g.add(pivot);
      doors.push({ pivot, s });
    }
    // 兩側的岩壁（擋住關卡以外的地方）
    const wall = new T.Group();
    const r = F.rng(zone.index * 13 + 7);
    for (const s of [-1, 1]) {
      for (let x = 3.9; x < 26; x += 1.5) {
        const xx = s * x, rock = F.createRock(0.9 + r() * 0.6, zone.index * 50 + Math.round(x * 3) + (s > 0 ? 1 : 0), 0x857a6e);
        rock.scale.set(1, 1.6 + r() * 0.8, 1);
        rock.position.set(xx, height(xx, zone.north) - 0.2, zone.north + (r() - 0.5) * 0.6);
        wall.add(rock);
      }
    }
    let target = 0, now = 0;
    g.userData.update = () => {
      now += (target - now) * 0.05;
      doors.forEach(d => { d.pivot.rotation.y = d.s * now * 1.6; });
    };
    return { obj: g, wall, open(animate) { target = 1; if (!animate) now = 1; } };
  }

  // ------------------------------------------------------------------ 組裝
  function build(world) {
    const terr = makeTerrain(world), group = new T.Group();
    group.add(terr.ground);
    const H = terr.height;
    const encs = new Map();
    const avoidPts = world.encounters.map(e => [e.x, e.z]);
    const rnd = F.rng(world.pack_id.length * 97 + 13);

    // 遭遇
    world.encounters.forEach((e, i) => {
      let obj;
      if (e.kind === "villager") obj = villagerModel(i + 3);
      else if (e.kind === "monster") obj = monsterModel(i + 5);
      else if (e.kind === "cliff") obj = ruinModel();
      else if (e.kind === "flower") obj = flowerModel(i + 7);
      else if (e.kind === "chest") obj = chestModel();
      else if (e.kind === "scholar") obj = scholarModel();
      else obj = bossModel(e.zone);
      obj.position.set(e.x, H(e.x, e.z) - 0.02, e.z);
      if (e.kind !== "cliff") obj.rotation.y = Math.atan2(-e.x * 0.3, 1);      // 大致面向道路與南方
      const ring = glowRing(e.kind === "boss" ? 0xff7a5a : 0xffd77a);
      obj.add(ring);
      group.add(obj);
      const info = KIND_INFO[e.kind] || KIND_INFO.boss;
      const name = e.kind === "boss" ? (e.zone < 0 ? world.summit.boss_name : world.zones[e.zone].boss_name) : info.name;
      const icon = e.kind === "boss" ? (e.zone < 0 ? "🔥" : BOSS_ICONS[e.zone % 4]) : info.icon;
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
    const tryPlace = (x, z, minD) => {
      if (H(x, z) < 0.5 || nearEnc(x, z, minD) || nearGate(z) || Math.abs(x - terr.path(z)) < 2.4) return false;
      if (Math.hypot(x, z - (world.zones[0].south - 2)) < 4) return false;
      return true;
    };
    const b = world.bounds;
    for (let k = 0; k < 520; k++) {
      const x = b.x0 + 1 + rnd() * (b.x1 - b.x0 - 2), z = b.z0 + 2 + rnd() * (b.z1 - b.z0 - 4);
      if (!tryPlace(x, z, 3.2)) continue;
      const zi = terr.zoneAt(z), th = zi >= world.zones.length ? null : THEMES[zi % THEMES.length];
      let o = null, rr = 0.5;
      const flora = th ? th.flora : "rock";
      if (flora === "palm") {
        if (rnd() < 0.35) o = F.kenney(["tree_palmDetailedTall", "tree_palmBend", "tree_palmTall"][Math.floor(rnd() * 3)], { height: 2.6 + rnd() });
        else o = F.kenney(["plant_bushDetailed", "plant_bushLarge", "grass_large", "flower_redA", "flower_yellowA"][Math.floor(rnd() * 5)], { height: 0.4 + rnd() * 0.3 });
        rr = 0.4;
      } else if (flora === "pine" || flora === "snowpine") {
        o = rnd() < 0.75 ? pine(rnd, flora === "snowpine") : F.kenney("mushroom_redGroup", { height: 0.3 });
        rr = 0.6;
      } else {
        o = F.kenney(["rock_tallA", "rock_largeA", "rock_largeB", "stone_largeA", "rock_smallA"][Math.floor(rnd() * 5)], { height: 0.6 + rnd() * 1.4 });
        rr = 0.8;
      }
      if (!o) o = F.createRock(0.5 + rnd() * 0.4, k + 3);
      o.position.set(x, H(x, z) - 0.05, z);
      o.rotation.y = rnd() * Math.PI * 2;
      group.add(o);
      props.push({ x, z, r: rr, obj: o });
    }
    // 第一區的村莊：幾間小屋
    const village = { x: -10, z: world.zones[0].south - 7 };
    for (let k = 0, placed = 0; k < 60 && placed < 3; k++) {
      const x = village.x + (rnd() - 0.5) * 14, z = village.z + (rnd() - 0.5) * 9;
      if (!tryPlace(x, z, 4) || props.some(p => Math.hypot(p.x - x, p.z - z) < 3)) continue;
      const hs = house(rnd, [0xb03a2e, 0x3d5a8a, 0x3f8f3a][placed % 3]);
      hs.position.set(x, H(x, z) - 0.05, z);
      hs.rotation.y = (rnd() - 0.5) * 0.8;
      group.add(hs);
      props.push({ x, z, r: 1.4, obj: hs });
      placed++;
    }
    // 第三區以上：飄霧
    world.zones.forEach((zn, i) => {
      if (THEMES[i % THEMES.length].name !== "mist") return;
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

    return {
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
  function renderMap(world, terr) {
    const { X0, X1, Z0, Z1 } = terr.extent, S = 3;
    const w = Math.round((X1 - X0) * S), h = Math.round((Z1 - Z0) * S);
    const c = document.createElement("canvas");
    c.width = w; c.height = h;
    const ctx = c.getContext("2d"), img = ctx.createImageData(w, h), col = new T.Color();
    for (let py = 0; py < h; py++) {
      for (let px = 0; px < w; px++) {
        const x = X0 + px / S, z = Z0 + py / S, y = terr.height(x, z);
        if (y < 0.05) col.setHex(0x1f5f7c).lerp(new T.Color(0x2a7c96), Math.max(0, Math.min(1, y + 1.8)) / 1.8);
        else {
          const zi = terr.zoneAt(z), th = terr.theme(zi);
          if (y < 0.5 && zi === 0) col.setHex(0xe7d095);
          else if (Math.abs(x - terr.path(z)) < 1.0) col.setHex(th.dirt);
          else col.setHex(th.grass[0]);
          col.offsetHSL(0, 0, (y - 2) * 0.015);
        }
        const i = (py * w + px) * 4;
        img.data[i] = col.r * 255; img.data[i + 1] = col.g * 255; img.data[i + 2] = col.b * 255; img.data[i + 3] = 255;
      }
    }
    ctx.putImageData(img, 0, 0);
    return { canvas: c, X0, Z0, S };
  }

  APP.expIsland = { build, KIND_INFO };
})();
