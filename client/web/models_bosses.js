/**
 * 島嶼探索的寫實關主與遭遇模型（中、高畫質；畫質低時 island.js 用原本的低多邊形）。
 *
 * 需要 models_hq.js（FEYN.hq 的材質、幾何工具）。全部是程式建模，部分道具用 Poly Haven 模型（kite_shield、
 * ornate_war_hammer、treasure_chest…，沒載入時先放程式建模的替代品）。
 *
 *   FEYN.hq.boss(zone, theme)       關主：巨蟹、夜梟、石像、風之狼（theme % 4），zone < 0 是山頂的守塔者
 *   FEYN.hq.monster(seed, variant)  迷霧怪：0 長角的霧魔、1 霧幽靈、2 刺刺史萊姆
 *   FEYN.hq.villager(seed, variant) 村民：0 農夫、1 漁夫、2 行商
 *   FEYN.hq.scholar()               學者與小屋
 *   FEYN.hq.ruin(variant)           遺跡：0 方石門、1 圓柱神殿（userData.rubble、blocks，同 island.js）
 *   FEYN.hq.flower(seed, variant)   奇花：0 發光的花、1 水晶叢、2 螢光菇
 *   FEYN.hq.chest(variant)          寶箱：0 石台機關箱、1 古陶罐（userData.lid）；2 交給 island.js 的寫實寶箱
 *   FEYN.hq.gate(zone)              關卡城門 → { obj, open(animate) }
 *   FEYN.hq.house(r, roofColor)     村莊小屋
 *
 * 關主的共同約定：正面朝 +z，原點在腳下；userData.update(t) 每幀呼叫，userData.hit() 受擊時閃光、震一下。
 */
(function (global) {
  "use strict";
  const T = global.THREE, F = global.FEYN, HQ = F && F.hq;
  if (!T || !HQ) return;
  const { pbr, std, phys, GOLD, canvasTex, normalFromHeight, mesh, lathe, rbox, tube, displace, shadowAll, glow, sparkles,
    R, slot, cloth, clothMat, boxUV, uvScale, planarUV, STONE, BRICK, OLDWOOD, WOOD, PLASTER, DARKIRON, archWindow, plankDoor, pole } = HQ;
  const rng = F.rng, lerp = (a, b, k) => a + (b - a) * k;
  const TAU = Math.PI * 2;

  // ================================================================== 共用：魔法陣、光點、受擊閃光
  const _circles = {};
  function runeCircleTex(hex) {
    if (_circles[hex]) return _circles[hex];
    const css = "#" + new T.Color(hex).getHexString();
    return (_circles[hex] = canvasTex(1024, 1024, (c, w, h) => {
      const r = rng(hex % 997);
      c.translate(w / 2, h / 2);
      c.strokeStyle = css; c.fillStyle = css; c.shadowColor = css; c.shadowBlur = 18; c.lineCap = "round";
      const ring = (rad, lw) => { c.lineWidth = lw; c.beginPath(); c.arc(0, 0, rad, 0, TAU); c.stroke(); };
      ring(492, 6); ring(470, 3); ring(350, 5); ring(330, 2); ring(140, 4);
      for (let i = 0; i < 48; i++) {               // 外圈的符文
        c.save(); c.rotate(i / 48 * TAU); c.translate(0, -431);
        c.lineWidth = 4; c.beginPath();
        const n = 2 + Math.floor(r() * 3);
        for (let k = 0; k < n; k++) { const x = (r() - 0.5) * 22, y = (r() - 0.5) * 26; k ? c.lineTo(x, y) : c.moveTo(x, y); }
        c.stroke();
        if (r() < 0.4) { c.beginPath(); c.arc((r() - 0.5) * 12, (r() - 0.5) * 12, 4, 0, TAU); c.fill(); }
        c.restore();
      }
      c.lineWidth = 5;                              // 七芒星
      c.beginPath();
      for (let i = 0; i <= 7; i++) { const a = (i * 3 / 7) * TAU - Math.PI / 2; i ? c.lineTo(Math.cos(a) * 330, Math.sin(a) * 330) : c.moveTo(Math.cos(a) * 330, Math.sin(a) * 330); }
      c.stroke();
      for (let i = 0; i < 7; i++) { const a = i / 7 * TAU - Math.PI / 2; c.beginPath(); c.arc(Math.cos(a) * 350, Math.sin(a) * 350, 22, 0, TAU); c.stroke(); }
      for (let i = 0; i < 24; i++) { c.save(); c.rotate(i / 24 * TAU); c.lineWidth = 3; c.beginPath(); c.moveTo(0, -150); c.lineTo(0, i % 2 ? -190 : -230); c.stroke(); c.restore(); }
    }));
  }
  function runeCircle(hex, radius) {
    const m = new T.MeshBasicMaterial({ map: runeCircleTex(hex), color: 0xffffff, transparent: true, opacity: 0.85, blending: T.AdditiveBlending,
      depthWrite: false, toneMapped: false, side: T.DoubleSide });
    const p = new T.Mesh(new T.PlaneGeometry(radius * 2, radius * 2), m);
    p.rotation.x = -Math.PI / 2;
    p.position.y = 0.04;
    p.renderOrder = 2;
    return p;
  }
  /** 會升起的光柱（關主腳下）。 */
  function lightPillar(hex, radius, height) {
    const geo = new T.CylinderGeometry(radius, radius * 1.05, height, 48, 1, true);
    geo.translate(0, height / 2, 0);
    const m = new T.ShaderMaterial({
      uniforms: { color: { value: new T.Color(hex) }, t: { value: 0 }, flash: { value: 0 } },
      transparent: true, depthWrite: false, blending: T.AdditiveBlending, side: T.DoubleSide,
      vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
      fragmentShader: `uniform vec3 color; uniform float t; uniform float flash; varying vec2 vUv;
        void main(){
          float fade = pow(1.0 - vUv.y, 2.2);
          float streak = 0.55 + 0.45 * sin(vUv.x * 62.83 + t * 1.5) * sin(vUv.x * 25.13 - t * 0.7 + vUv.y * 6.0);
          gl_FragColor = vec4(color * (1.0 + flash * 2.0), fade * streak * (0.16 + flash * 0.3));
        }`,
    });
    return new T.Mesh(geo, m);
  }
  /**
   * 關主共同的外框：魔法陣、光柱、光點、點光源、光暈，受擊時身上的材質閃白、身體震一下。
   * animate(t, flash) 是各關主自己的動作。
   */
  function finishBoss(g, body, o, animate) {
    const hex = o.color;
    body.traverse(m => {               // 材質複製一份，閃光才不會影響場景裡共用材質的其他東西
      if (!m.isMesh) return;
      m.material = Array.isArray(m.material) ? m.material.map(x => x.clone()) : m.material.clone();
    });
    const flashMats = [];
    body.traverse(m => {
      if (!m.isMesh) return;
      [].concat(m.material).forEach(x => {
        if (x.emissive && !x.userData.noFlash) flashMats.push({ m: x, e: x.emissive.clone(), k: x.emissiveIntensity ?? 1 });
      });
    });
    const circle = runeCircle(hex, o.radius ?? 3.2);
    const pillar = lightPillar(hex, (o.radius ?? 3.2) * 0.78, o.pillar ?? 5);
    const sp = sparkles({ count: 90, radius: o.radius ?? 3.2, height: o.pillar ?? 5, color: hex, size: 0.09, rise: 0.4, swirl: 0.25, seed: hex % 89 });
    const aura = glow(hex, (o.radius ?? 3.2) * 2.2, 0.22);
    aura.position.y = 1.6;
    const light = new T.PointLight(hex, 10, 12, 1.6);
    light.position.y = 2.2;
    g.add(circle, pillar, sp, aura, light);
    let flash = 0;
    const white = new T.Color(1, 1, 1);
    g.userData.update = t => {
      circle.rotation.z = t * 0.15;
      circle.material.opacity = 0.7 + Math.sin(t * 2) * 0.12 + flash * 0.3;
      pillar.material.uniforms.t.value = t;
      pillar.material.uniforms.flash.value = flash;
      sp.userData.update(t);
      aura.material.opacity = 0.2 + Math.sin(t * 2) * 0.06 + flash * 0.6;
      light.intensity = 10 + Math.sin(t * 3) * 1.5 + flash * 30;
      if (flash > 0.01 || flashMats.dirty) {
        flashMats.forEach(f => { f.m.emissive.copy(f.e).lerp(white, Math.min(1, flash)); f.m.emissiveIntensity = Math.max(f.k, flash * 1.4); });
        flashMats.dirty = flash > 0.01;
      }
      const shake = flash * 0.08;
      body.position.x = (Math.random() - 0.5) * shake;
      body.position.z = (Math.random() - 0.5) * shake;
      animate(t, flash);
      flash *= 0.88;
    };
    g.userData.hit = () => { flash = 1; flashMats.dirty = true; };
    shadowAll(body);
    [circle, pillar, sp, aura].forEach(x => { x.castShadow = false; x.receiveShadow = false; });
    return g;
  }

  /** 沿 +x 的錐形段（腳、手臂）：長 len，半徑 r0 → r1，原點在根部。 */
  function seg(len, r0, r1, material, radial = 14) {
    const geo = new T.CylinderGeometry(r1, r0, len, radial, 4);
    geo.translate(0, len / 2, 0);
    geo.rotateZ(-Math.PI / 2);
    return mesh(geo, material);
  }
  /** 關節：group 放在 parent 的 (x, 0, 0)，可轉動。 */
  function joint(parent, x, rz = 0, ry = 0) {
    const j = new T.Group();
    j.position.x = x;
    j.rotation.set(0, ry, rz);
    parent.add(j);
    return j;
  }
  /** 斑點雜訊高度圖畫筆。 */
  function bumps(n, rmin, rmax, seed, dark = "#000", light = "#fff") {
    return (c, w, h) => {
      const r = rng(seed);
      c.fillStyle = dark; c.fillRect(0, 0, w, h);
      for (let i = 0; i < n; i++) {
        const x = r() * w, y = r() * h, rad = rmin + r() * (rmax - rmin);
        const g = c.createRadialGradient(x, y, 0, x, y, rad);
        g.addColorStop(0, light); g.addColorStop(1, "rgba(255,255,255,0)");
        c.fillStyle = g; c.beginPath(); c.arc(x, y, rad, 0, TAU); c.fill();
      }
    };
  }
  /** 會發光的眼睛：亮面的眼球＋發光虹膜＋光暈。 */
  function glowEye(radius, hex, slit = false) {
    const g = new T.Group();
    const tex = canvasTex(128, 128, (c, w, h) => {
      const css = "#" + new T.Color(hex).getHexString();
      const gr = c.createRadialGradient(w / 2, h / 2, 4, w / 2, h / 2, w / 2);
      gr.addColorStop(0, "#fff8e0"); gr.addColorStop(0.35, css); gr.addColorStop(0.85, "#" + new T.Color(hex).multiplyScalar(0.35).getHexString()); gr.addColorStop(1, "#000");
      c.fillStyle = gr; c.fillRect(0, 0, w, h);
      c.fillStyle = "#050505";
      c.beginPath();
      if (slit) c.ellipse(w / 2, h / 2, 7, 40, 0, 0, TAU); else c.arc(w / 2, h / 2, 20, 0, TAU);
      c.fill();
    });
    const eye = mesh(new T.SphereGeometry(radius, 32, 24), new T.MeshPhysicalMaterial({ map: tex, emissiveMap: tex, emissive: 0xffffff, emissiveIntensity: 1.4,
      roughness: 0.05, clearcoat: 1, clearcoatRoughness: 0.02, toneMapped: false }));
    eye.rotation.y = -Math.PI / 2;     // 球的 UV 中心（u=0.5）轉到 +z
    eye.material.userData.noFlash = true;
    g.add(eye);
    const gl = glow(hex, radius * 9, 0.55);
    gl.position.z = radius * 0.4;
    g.add(gl);
    g.userData.glow = gl;
    return g;
  }

  // ================================================================== 巨蟹
  function crabShellTex() {
    return canvasTex(1024, 512, (c, w, h) => {
      const gr = c.createLinearGradient(0, 0, 0, h);
      gr.addColorStop(0, "#5a1408"); gr.addColorStop(0.25, "#a8301c"); gr.addColorStop(0.48, "#d8552e"); gr.addColorStop(0.56, "#f0b080"); gr.addColorStop(1, "#f6d8b8");
      c.fillStyle = gr; c.fillRect(0, 0, w, h);
      const r = rng(4);
      for (let i = 0; i < 900; i++) {
        const y = r() * h * 0.52, x = r() * w, rad = 1 + r() * 5;
        c.fillStyle = `rgba(${60 + r() * 40},${10 + r() * 10},0,${0.25 + r() * 0.35})`;
        c.beginPath(); c.arc(x, y, rad, 0, TAU); c.fill();
      }
      c.strokeStyle = "rgba(40,6,0,0.45)"; c.lineWidth = 5;
      for (let i = 0; i < 6; i++) { c.beginPath(); c.moveTo(0, h * (0.1 + i * 0.07)); for (let x = 0; x <= w; x += 32) c.lineTo(x, h * (0.1 + i * 0.07) + Math.sin(x * 0.02 + i) * 8); c.stroke(); }
    });
  }
  function crab() {
    const g = new T.Group(), body = new T.Group();
    g.add(body);
    const shellNor = normalFromHeight(512, 256, bumps(500, 2, 9, 11), 3);
    const shell = new T.MeshPhysicalMaterial({ map: crabShellTex(), normalMap: shellNor, normalScale: new T.Vector2(0.8, 0.8), roughness: 0.42,
      clearcoat: 0.9, clearcoatRoughness: 0.25, emissive: 0x000000 });
    const limb = new T.MeshPhysicalMaterial({ color: 0xb8401f, normalMap: shellNor, roughness: 0.4, clearcoat: 0.8, clearcoatRoughness: 0.3, emissive: 0x000000 });
    const tip = new T.MeshPhysicalMaterial({ color: 0x2a0c06, roughness: 0.25, clearcoat: 1, emissive: 0x000000 });
    const bone = new T.MeshPhysicalMaterial({ color: 0xf0e2c8, roughness: 0.5, clearcoat: 0.4, emissive: 0x000000 });
    // 甲殼：扁球，前緣壓低、長一排尖刺
    const cg = new T.SphereGeometry(1, 96, 64), p = cg.attributes.position, v = new T.Vector3();
    for (let i = 0; i < p.count; i++) {
      v.fromBufferAttribute(p, i);
      const front = Math.max(0, v.z), y = v.y;
      v.x *= 1.55; v.z *= 1.15; v.y *= y > 0 ? 0.6 - front * 0.12 : 0.32;
      v.y += Math.sin(Math.atan2(v.z, v.x) * 7) * 0.025 * Math.max(0, 1 - Math.abs(y) * 4);   // 邊緣的波紋
      v.y += Math.max(0, 0.18 - Math.abs(v.x) * 0.16) * (y > 0 ? 1 : 0) * 0.6;               // 中央的脊
      p.setXYZ(i, v.x, v.y, v.z);
    }
    displace(cg, 0.04, 3, 9);
    const carapace = mesh(cg, shell, 0, 1.05, 0);
    body.add(carapace);
    for (let i = 0; i < 9; i++) {                  // 前緣的尖刺
      const a = lerp(0.35, Math.PI - 0.35, i / 8), x = Math.cos(a) * 1.5, z = Math.sin(a) * 1.12;
      const sp = mesh(new T.ConeGeometry(0.07, 0.34 - Math.abs(i - 4) * 0.025, 12), tip, x, 1.06, z);
      sp.lookAt(x * 3, 1.15, z * 3);
      sp.rotateX(Math.PI / 2);
      body.add(sp);
    }
    for (let i = 0; i < 14; i++) {                 // 背上的疣與藤壺
      const r = rng(i + 3), a = r() * TAU, d = 0.3 + r() * 0.8;
      const x = Math.cos(a) * d * 1.3, z = Math.sin(a) * d * 0.9 - 0.15;
      const yy = 1.05 + 0.58 * Math.sqrt(Math.max(0, 1 - (x / 1.55) ** 2 - (z / 1.15) ** 2)) - 0.02;
      if (i < 8) body.add(mesh(new T.SphereGeometry(0.05 + r() * 0.05, 12, 10), tip, x, yy, z));
      else {
        const b = mesh(lathe([[0.09, 0], [0.07, 0.06], [0.035, 0.1], [0.02, 0.06], [0.001, 0.05]], 16), bone, x, yy - 0.02, z);
        body.add(b);
      }
    }
    // 眼柄與發光的眼
    const eyes = [];
    for (const s of [-1, 1]) {
      body.add(mesh(tube([[s * 0.32, 1.35, 0.85], [s * 0.36, 1.6, 0.95], [s * 0.42, 1.82, 0.98]], 0.045, 12, 10), limb));
      const e = glowEye(0.1, 0xffd23a, true);
      e.position.set(s * 0.42, 1.88, 1.0);
      body.add(e);
      eyes.push(e);
    }
    // 口器
    for (let i = 0; i < 3; i++) {
      const m = mesh(rbox(0.36 - i * 0.08, 0.12, 0.05, 0.02), limb, 0, 0.88 - i * 0.07, 1.1 - i * 0.02);
      m.rotation.x = -0.4;
      body.add(m);
    }
    // 步足：每側四隻，三節，前後交錯走動
    const legs = [];
    const side = s => { const sg = new T.Group(); sg.scale.x = s; body.add(sg); return sg; };
    const sides = [side(1), side(-1)];
    sides.forEach((sg, si) => {
      for (let i = 0; i < 4; i++) {
        const hip = new T.Group();
        const a = lerp(-0.45, 0.85, i / 3);
        hip.position.set(Math.cos(a) * 1.25, 0.85, -Math.sin(a) * 0.85 + 0.15);
        hip.rotation.y = a;
        sg.add(hip);
        const up = joint(hip, 0, 0.62);
        up.add(seg(0.85, 0.12, 0.1, limb));
        const knee = joint(up, 0.85, -1.55);
        knee.add(seg(1.0, 0.1, 0.07, limb));
        const ankle = joint(knee, 1.0, -0.45);
        ankle.add(seg(0.5, 0.065, 0.01, tip));
        legs.push({ hip, up, knee, a, ph: i * 1.4 + si * Math.PI });
      }
    });
    // 螯：右邊的大一號；動指可以開合
    const claws = [];
    sides.forEach((sg, si) => {
      const k = si === 0 ? 1.35 : 1.0;
      const root = new T.Group();
      root.position.set(1.0, 0.95, 0.75);
      root.rotation.y = -0.85;
      root.scale.setScalar(k);
      sg.add(root);
      const sh = joint(root, 0, 0.5);
      sh.add(seg(0.7, 0.13, 0.11, limb));
      const el = joint(sh, 0.7, -0.35, -1.25);
      el.add(seg(0.55, 0.12, 0.16, limb));
      for (let t = 0; t < 4; t++) { const sp = mesh(new T.ConeGeometry(0.03, 0.12, 8), tip, 0.12 + t * 0.12, 0.13, 0); el.add(sp); }
      const wr = joint(el, 0.55, 0.15);
      const palm = mesh(displace(new T.SphereGeometry(0.3, 40, 28), 0.03, 6, 2), limb, 0.32, 0, 0);
      palm.scale.set(1.25, 0.95, 0.75);
      wr.add(palm);
      const fixed = mesh(tube([[0.55, -0.08, 0], [0.8, -0.1, 0], [1.0, -0.02, 0], [1.1, 0.1, 0]], t => 0.11 * (1 - t) + 0.012, 24, 12), tip);
      wr.add(fixed);
      const hinge = new T.Group();
      hinge.position.set(0.5, 0.14, 0);
      wr.add(hinge);
      hinge.add(mesh(tube([[0, 0, 0], [0.25, 0.06, 0], [0.48, 0.02, 0], [0.62, -0.1, 0]], t => 0.09 * (1 - t) + 0.01, 24, 12), tip));
      for (let t = 0; t < 5; t++) {
        const tooth = mesh(new T.ConeGeometry(0.022, 0.07, 8), bone, 0.12 + t * 0.09, -0.06, 0);
        tooth.rotation.z = Math.PI;
        hinge.add(tooth);
        const t2 = mesh(new T.ConeGeometry(0.022, 0.07, 8), bone, 0.6 + t * 0.09, -0.04 + t * 0.02, 0);
        wr.add(t2);
      }
      claws.push({ sh, el, hinge, ph: si * 1.7 });
    });
    // 水花、氣泡
    const bubbles = sparkles({ count: 40, radius: 1.4, height: 2.4, color: 0x9fe6ff, size: 0.07, rise: 0.5, swirl: 0.2, seed: 12 });
    bubbles.position.y = 0.4;
    g.add(bubbles);
    body.scale.setScalar(1.1);
    return finishBoss(g, body, { color: 0xff5a3a, radius: 3.4, pillar: 4.5 }, (t, flash) => {
      bubbles.userData.update(t);
      body.position.y = Math.sin(t * 2.2) * 0.04;
      body.rotation.y = Math.sin(t * 0.7) * 0.18;
      legs.forEach(l => {
        const w = Math.sin(t * 3 + l.ph);
        l.hip.rotation.y = l.a + w * 0.12;
        l.up.rotation.z = 0.62 + Math.max(0, w) * 0.25;
      });
      claws.forEach(c => {
        const snap = Math.pow(Math.max(0, Math.sin(t * 1.3 + c.ph)), 8);
        c.hinge.rotation.z = 0.55 - snap * 0.6 + flash * 0.3;
        c.sh.rotation.z = 0.5 + Math.sin(t * 0.9 + c.ph) * 0.12 + flash * 0.4;
        c.el.rotation.z = -0.35 + Math.sin(t * 1.1 + c.ph) * 0.1;
      });
      eyes.forEach((e, i) => { e.rotation.y = Math.sin(t * 0.8 + i) * 0.4; e.userData.glow.material.opacity = 0.5 + Math.sin(t * 4 + i) * 0.1; });
    });
  }

  // ================================================================== 夜梟
  const _feathers = {};
  /** 一根羽毛的貼圖（有透明度）：羽軸、橫斑、尖端較深。 */
  function featherTex(base, bar, tipHex) {
    const key = base + bar + tipHex;
    if (_feathers[key]) return _feathers[key];
    return (_feathers[key] = canvasTex(128, 512, (c, w, h) => {
      c.clearRect(0, 0, w, h);
      c.save();
      c.beginPath();
      c.moveTo(w / 2, h - 4);
      c.bezierCurveTo(w * 0.05, h * 0.75, w * 0.02, h * 0.2, w / 2, 4);
      c.bezierCurveTo(w * 0.98, h * 0.2, w * 0.95, h * 0.75, w / 2, h - 4);
      c.clip();
      const gr = c.createLinearGradient(0, h, 0, 0);
      gr.addColorStop(0, base); gr.addColorStop(0.8, base); gr.addColorStop(1, tipHex);
      c.fillStyle = gr; c.fillRect(0, 0, w, h);
      c.strokeStyle = bar; c.lineWidth = 16;
      for (let y = 40; y < h - 30; y += 52) { c.beginPath(); c.moveTo(0, y + 18); c.quadraticCurveTo(w / 2, y - 10, w, y + 18); c.stroke(); }
      c.strokeStyle = "rgba(0,0,0,0.25)"; c.lineWidth = 1;
      for (let y = 0; y < h; y += 5) { c.beginPath(); c.moveTo(w / 2, y); c.lineTo(0, y + 22); c.moveTo(w / 2, y); c.lineTo(w, y + 22); c.stroke(); }
      c.restore();
      c.strokeStyle = "rgba(240,230,210,0.85)"; c.lineWidth = 3;
      c.beginPath(); c.moveTo(w / 2, h); c.lineTo(w / 2, 8); c.stroke();
    }));
  }
  /** 羽毛卡：長 len、寬 wid，沿 +x 長出去，稍微彎曲。 */
  function featherCard(len, wid, material, curl = 0.12) {
    const geo = new T.PlaneGeometry(wid, len, 2, 8);
    geo.translate(0, len / 2, 0);
    const p = geo.attributes.position;
    for (let i = 0; i < p.count; i++) { const y = p.getY(i) / len, x = p.getX(i) / wid; p.setZ(i, curl * len * y * y - Math.abs(x) * wid * 0.25); }
    geo.rotateZ(-Math.PI / 2);
    geo.computeVertexNormals();
    const m = new T.Mesh(geo, material);
    m.castShadow = true;
    return m;
  }
  function owlBodyTex(light) {
    return canvasTex(1024, 1024, (c, w, h) => {
      c.fillStyle = light ? "#c8a878" : "#5e4128"; c.fillRect(0, 0, w, h);
      const r = rng(light ? 3 : 8);
      for (let row = 0; row < 40; row++) for (let col = 0; col < 34; col++) {
        const x = col * 31 + (row % 2) * 15, y = row * 27;
        const shade = light ? 190 + r() * 40 : 70 + r() * 40;
        c.fillStyle = light ? `rgb(${shade},${shade * 0.82},${shade * 0.6})` : `rgb(${shade},${shade * 0.72},${shade * 0.45})`;
        c.beginPath(); c.ellipse(x, y, 17, 22, 0, 0, Math.PI); c.fill();
        c.strokeStyle = light ? "rgba(80,50,20,0.5)" : "rgba(20,10,0,0.55)"; c.lineWidth = 2; c.stroke();
        if (light && r() < 0.7) { c.fillStyle = "rgba(70,40,15,0.75)"; c.fillRect(x - 2, y + 2, 4, 14 + r() * 8); }
        if (!light && r() < 0.35) { c.fillStyle = "rgba(230,210,170,0.6)"; c.beginPath(); c.arc(x, y + 10, 3, 0, TAU); c.fill(); }
      }
    });
  }
  function owl() {
    const g = new T.Group(), body = new T.Group();
    g.add(body);
    const bark = pbr("palm_tree_bark", { color: 0x8a7a68, normal: 1.4 });
    // 棲木：彎曲的枯樹幹＋橫枝
    const trunk = mesh(displace(tube([[-0.4, 0, -0.5], [-0.3, 0.5, -0.45], [-0.45, 0.9, -0.3], [-0.2, 1.1, -0.1]], t => 0.28 - t * 0.1, 40, 18), 0.05, 4, 3), bark);
    body.add(trunk);
    const branch = mesh(displace(tube([[-1.6, 0.95, -0.15], [-0.6, 1.08, -0.05], [0.4, 1.02, 0.0], [1.5, 1.12, -0.1], [2.0, 1.35, -0.2]], t => 0.16 - t * 0.08, 48, 14), 0.03, 5, 4), bark);
    body.add(branch);
    for (const [a, b] of [[[1.2, 1.1, -0.1], [1.6, 1.6, 0.1]], [[-1.2, 1.0, -0.1], [-1.7, 1.4, 0.2]]]) body.add(mesh(tube([a, [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + 0.05, (a[2] + b[2]) / 2], b], t => 0.06 * (1 - t) + 0.01, 16, 8), bark));
    const owlG = new T.Group();
    owlG.position.y = 1.12;
    body.add(owlG);
    const dark = new T.MeshStandardMaterial({ map: owlBodyTex(false), normalMap: normalFromHeight(256, 256, bumps(400, 3, 8, 5), 2), normalScale: new T.Vector2(0.25, 0.25), roughness: 0.9, emissive: 0x000000 });
    const light = new T.MeshStandardMaterial({ map: owlBodyTex(true), roughness: 0.95, emissive: 0x000000 });
    // 身體：蛋形；胸前淺色
    const torso = mesh(lathe([[0.001, 0], [0.32, 0.04], [0.56, 0.25], [0.7, 0.62], [0.68, 1.0], [0.58, 1.3], [0.5, 1.45], [0.001, 1.52]], 64, 0.85, [2, 1.4]), dark);
    owlG.add(torso);
    const chest = mesh(new T.SphereGeometry(0.6, 48, 32, Math.PI / 2 - 1.1, 2.2, 0.45, 2.2), light, 0, 0.72, 0.1);
    chest.scale.set(1, 1.15, 0.9);
    owlG.add(chest);
    // 頭：扁圓，臉盤、眼、喙、眉、耳羽
    const head = new T.Group();
    head.position.set(0, 1.68, 0.04);
    owlG.add(head);
    const skull = mesh(new T.SphereGeometry(0.58, 64, 48), dark);
    skull.scale.set(1.05, 0.88, 0.9);
    head.add(skull);
    const discTex = canvasTex(512, 512, (c, w, h) => {
      const gr = c.createRadialGradient(w / 2, h / 2, 20, w / 2, h / 2, w / 2);
      gr.addColorStop(0, "#3a2614"); gr.addColorStop(0.25, "#d8b888"); gr.addColorStop(0.85, "#c09a68"); gr.addColorStop(0.92, "#2a1808"); gr.addColorStop(1, "#4a3018");
      c.fillStyle = gr; c.fillRect(0, 0, w, h);
      c.strokeStyle = "rgba(90,60,30,0.45)"; c.lineWidth = 2;
      for (let i = 0; i < 160; i++) { const a = i / 160 * TAU; c.beginPath(); c.moveTo(w / 2 + Math.cos(a) * 50, h / 2 + Math.sin(a) * 50); c.lineTo(w / 2 + Math.cos(a) * 225, h / 2 + Math.sin(a) * 225); c.stroke(); }
    });
    const discM = new T.MeshStandardMaterial({ map: discTex, roughness: 0.95, emissive: 0x000000 });
    const eyes = [];
    for (const s of [-1, 1]) {
      const disc = mesh(lathe([[0.001, -0.06], [0.12, -0.05], [0.24, 0.0], [0.3, 0.06], [0.29, 0.08]], 40), discM, s * 0.25, 0.0, 0.33);
      disc.rotation.x = Math.PI / 2;
      disc.rotation.z = s * 0.15;
      planarUV(disc.geometry, "x", "z");
      head.add(disc);
      const e = glowEye(0.14, 0xffa21a);
      e.position.set(s * 0.25, 0.02, 0.4);
      head.add(e);
      eyes.push(e);
      // 怒眉：一排往內下斜的羽毛
      const brow = new T.Group();
      brow.position.set(s * 0.28, 0.2, 0.46);
      brow.rotation.z = s * -0.35;
      for (let k = 0; k < 5; k++) {
        const f = featherCard(0.28, 0.07, new T.MeshStandardMaterial({ map: featherTex("#2a1a0c", "#5a3a1a", "#120a04"), transparent: true, alphaTest: 0.4, side: T.DoubleSide, emissive: 0x000000 }), 0.1);
        f.position.x = (k - 2) * 0.05 * -s;
        f.rotation.set(-1.2, 0, s > 0 ? Math.PI - 0.3 + k * 0.05 : 0.3 - k * 0.05);
        brow.add(f);
      }
      head.add(brow);
      // 耳羽
      for (let k = 0; k < 5; k++) {
        const f = featherCard(0.5 - k * 0.05, 0.1, new T.MeshStandardMaterial({ map: featherTex("#4a3018", "#2a180a", "#1a1008"), transparent: true, alphaTest: 0.4, side: T.DoubleSide, emissive: 0x000000 }), 0.15);
        f.position.set(s * (0.38 + k * 0.03), 0.38, 0.05 - k * 0.04);
        f.rotation.set(0, s > 0 ? 0 : Math.PI, 1.15 - k * 0.1);
        head.add(f);
      }
    }
    for (let k = 0; k < 22; k++) {            // 頸部的一圈羽毛，把頭和身體接起來
      const a = k / 22 * TAU, f = featherCard(0.42, 0.2, new T.MeshStandardMaterial({ map: featherTex("#6a4a2c", "#4a3018", "#3a2412"), transparent: true, alphaTest: 0.4, side: T.DoubleSide, emissive: 0x000000 }), 0.2);
      const piv = new T.Group();
      piv.position.y = -0.28;
      piv.rotation.y = a;
      f.position.set(0.42, 0, 0);
      f.rotation.z = -1.2;
      piv.add(f);
      head.add(piv);
    }
    const beak = mesh(tube([[0, 0.06, 0.45], [0, -0.02, 0.56], [0, -0.14, 0.55], [0, -0.2, 0.48]], t => 0.06 * (1 - t * 0.85), 20, 10),
      new T.MeshPhysicalMaterial({ color: 0x2a2622, roughness: 0.3, clearcoat: 1, emissive: 0x000000 }));
    head.add(beak);
    // 翅膀：覆羽、次級飛羽、初級飛羽，半張開；慢慢拍
    const fMat = (b, bar, tp) => new T.MeshStandardMaterial({ map: featherTex(b, bar, tp), transparent: true, alphaTest: 0.4, side: T.DoubleSide, roughness: 0.85, emissive: 0x000000 });
    const primM = fMat("#4a3018", "#8a6a40", "#1a0e06"), secM = fMat("#5e4128", "#a88458", "#2a1808"), covM = fMat("#6a4a2c", "#3a2412", "#4a3018");
    const wings = [];
    for (const s of [-1, 1]) {
      const sideG = new T.Group();
      sideG.scale.x = s;
      owlG.add(sideG);
      const sh = new T.Group();
      sh.position.set(0.5, 1.25, -0.1);
      sideG.add(sh);
      const arm = new T.Group();
      sh.add(arm);
      for (let k = 0; k < 10; k++) {            // 次級飛羽：沿著上臂往下垂
        const f = featherCard(0.95 - k * 0.02, 0.28, secM, 0.08);
        f.position.set(0.08 + k * 0.08, 0, -0.02 - k * 0.006);
        f.rotation.z = -1.5 - k * 0.04;
        arm.add(f);
      }
      for (let k = 0; k < 12; k++) {            // 覆羽
        const f = featherCard(0.45, 0.18, covM, 0.06);
        f.position.set(0.05 + k * 0.07, 0.05, 0.02);
        f.rotation.z = -1.2 - k * 0.05;
        arm.add(f);
      }
      const hand = new T.Group();
      hand.position.x = 0.85;
      arm.add(hand);
      for (let k = 0; k < 12; k++) {            // 初級飛羽：從翼尖往外下方扇形展開，互相重疊
        const f = featherCard(1.3 - k * 0.04, 0.3, primM, 0.1);
        f.position.set(-k * 0.035, -k * 0.01, -0.03 - k * 0.008);
        f.rotation.z = 0.05 - k * 0.11;
        hand.add(f);
      }
      wings.push({ sh, hand, arm });
    }
    // 尾羽
    for (let k = 0; k < 9; k++) {
      const f = featherCard(0.8, 0.18, secM, 0.05);
      f.position.set(0, 0.2, -0.45);
      f.rotation.set(0.4, Math.PI / 2, -Math.PI / 2 + (k - 4) * 0.09);
      owlG.add(f);
    }
    // 爪：抓著橫枝
    const claw = new T.MeshPhysicalMaterial({ color: 0x1a1612, roughness: 0.3, clearcoat: 1, emissive: 0x000000 });
    for (const s of [-1, 1]) {
      owlG.add(mesh(new T.SphereGeometry(0.16, 20, 16), light, s * 0.22, 0.03, 0.18));
      for (let k = 0; k < 4; k++) {
        const a = (k - 1.5) * 0.35;
        owlG.add(mesh(tube([[s * 0.22, 0.0, 0.2], [s * 0.22 + Math.sin(a) * 0.08, 0.0, 0.32], [s * 0.22 + Math.sin(a) * 0.12, -0.1, 0.36], [s * 0.22 + Math.sin(a) * 0.12, -0.18, 0.3]],
          t => 0.035 * (1 - t) + 0.006, 16, 8), claw));
      }
    }
    const motes = sparkles({ count: 50, radius: 2.4, height: 4, color: 0xb89aff, size: 0.06, rise: 0.15, swirl: 0.35, seed: 31 });
    g.add(motes);
    body.scale.setScalar(1.3);
    return finishBoss(g, body, { color: 0x9a6aff, radius: 3.3, pillar: 5 }, (t, flash) => {
      motes.userData.update(t);
      const flap = Math.sin(t * 1.4) * 0.5 + 0.5;
      wings.forEach(w => {
        w.sh.rotation.z = 0.05 + flap * 0.45 + flash * 0.4;
        w.sh.rotation.y = -0.3 + flap * 0.2;
        w.hand.rotation.z = 0.15 + flap * 0.3;
      });
      // 頭偶爾轉向一邊再轉回來（貓頭鷹的招牌動作）
      const cyc = (t * 0.12) % 1, turn = cyc < 0.15 ? Math.sin(cyc / 0.15 * Math.PI) : 0;
      head.rotation.y = turn * 1.3 + Math.sin(t * 0.7) * 0.08;
      head.rotation.z = Math.sin(t * 0.5) * 0.12;
      owlG.position.y = 1.12 + Math.sin(t * 1.4) * 0.03;
      eyes.forEach(e => { e.userData.glow.material.opacity = 0.55 + Math.sin(t * 3) * 0.12 + flash * 0.4; });
    });
  }

  // ================================================================== 石像（浮空石塊組成的魔像）
  let _runeTex = null;
  function runeCrackTex() {
    if (_runeTex) return _runeTex;
    return (_runeTex = canvasTex(512, 512, (c, w, h) => {
      c.fillStyle = "#000"; c.fillRect(0, 0, w, h);
      const r = rng(21);
      c.strokeStyle = "#fff"; c.shadowColor = "#fff"; c.shadowBlur = 6; c.lineCap = "round";
      for (let k = 0; k < 9; k++) {           // 裂縫
        let x = r() * w, y = r() * h;
        c.lineWidth = 2 + r() * 2;
        c.beginPath(); c.moveTo(x, y);
        for (let i = 0; i < 14; i++) { x += (r() - 0.5) * 60; y += (r() - 0.3) * 40; c.lineTo(x, y); }
        c.stroke();
      }
      for (let k = 0; k < 10; k++) {          // 符文
        const x = 40 + r() * (w - 80), y = 40 + r() * (h - 80);
        c.lineWidth = 4; c.beginPath();
        c.moveTo(x - 12, y - 16); c.lineTo(x + 10, y - 16); c.lineTo(x - 8, y + 2); c.lineTo(x + 12, y + 18);
        if (r() < 0.5) { c.moveTo(x, y - 22); c.lineTo(x, y + 22); }
        c.stroke();
      }
    }, false));
  }
  function runeStone(name, color, hex) {
    const m = pbr(name, { color, normal: 1.3 }).clone();
    m.emissiveMap = runeCrackTex();
    m.emissive = new T.Color(hex);
    m.emissiveIntensity = 1.6;
    return m;
  }
  function statue() {
    const g = new T.Group(), body = new T.Group();
    g.add(body);
    const HEX = 0x3fd0ff;
    const stone = runeStone("stone_wall_04", 0xb8b0a0, HEX), marble = runeStone("marble_01", 0xd8d2c8, HEX);
    const block = (w, h, d, m, x, y, z, seed = 1) => {
      const geo = displace(rbox(w, h, d, Math.min(w, h, d) * 0.12, 3), Math.min(w, h, d) * 0.06, 2.2, seed);
      boxUV(geo, 0.9);
      return mesh(geo, m, x, y, z);
    };
    const parts = [];
    const float = (o, amp, ph) => { parts.push({ o, y: o.position.y, amp, ph }); return o; };
    const energy = (x, y, z, s = 1) => { const e = glow(HEX, 1.1 * s, 0.75); e.position.set(x, y, z); body.add(e); return e; };
    // 腿
    for (const s of [-1, 1]) {
      body.add(float(block(0.75, 0.28, 1.0, stone, s * 0.48, 0.14, 0.08, 2 + s), 0, 0));
      body.add(float(block(0.6, 0.95, 0.66, stone, s * 0.48, 0.82, 0, 4 + s), 0.03, s));
      body.add(float(block(0.66, 0.8, 0.7, marble, s * 0.5, 1.78, 0, 6 + s), 0.04, s + 1));
      energy(s * 0.48, 1.33, 0.2, 0.8);
    }
    body.add(float(block(1.4, 0.45, 0.85, stone, 0, 2.38, 0, 9), 0.05, 2));
    // 軀幹：胸甲般的大石塊，中央鑲著發光的核心
    const chest = float(block(2.1, 1.35, 1.15, marble, 0, 3.35, 0, 11), 0.07, 3);
    body.add(chest);
    const core = mesh(new T.OctahedronGeometry(0.26, 0), new T.MeshPhysicalMaterial({ color: 0xbff4ff, emissive: HEX, emissiveIntensity: 2.5,
      roughness: 0.05, clearcoat: 1, toneMapped: false }), 0, 3.35, 0.62);
    core.scale.set(1, 1.5, 1);
    core.material.userData.noFlash = true;
    body.add(core);
    const coreGlow = energy(0, 3.35, 0.75, 2.4);
    for (let k = 0; k < 6; k++) { const a = k / 6 * TAU; body.add(mesh(new T.ConeGeometry(0.06, 0.3, 6), stone, Math.cos(a) * 0.42, 3.35 + Math.sin(a) * 0.42, 0.6).rotateZ(a - Math.PI / 2)); }
    energy(0, 2.75, 0.1, 1.5);
    // 頭：方石塊＋發光的眼縫、石刺頭冠
    const head = new T.Group();
    head.position.set(0, 4.35, 0.05);
    body.add(head);
    head.add(block(0.78, 0.66, 0.72, stone, 0, 0, 0, 13));
    const eyeM = new T.MeshBasicMaterial({ color: 0xcff8ff, toneMapped: false });
    for (const s of [-1, 1]) {
      const e = mesh(new T.BoxGeometry(0.2, 0.05, 0.04), eyeM, s * 0.17, 0.06, 0.37);
      e.rotation.z = s * -0.18;
      head.add(e);
      const eg = glow(HEX, 0.9, 0.8);
      eg.position.set(s * 0.17, 0.06, 0.42);
      head.add(eg);
    }
    for (let k = 0; k < 5; k++) { const sp = mesh(new T.ConeGeometry(0.08, 0.35 + (k === 2 ? 0.2 : 0), 6), marble, (k - 2) * 0.17, 0.42 + (k === 2 ? 0.1 : 0), -0.05); sp.rotation.z = (k - 2) * -0.15; head.add(sp); }
    energy(0, 3.95, 0, 1.2);
    // 肩上的巨石、手臂（浮空的石塊）、左手的盾
    const arms = [];
    for (const s of [-1, 1]) {
      const sh = new T.Group();
      sh.position.set(s * 1.3, 3.75, 0);
      body.add(sh);
      const boulder = mesh(displace(new T.IcosahedronGeometry(0.5, 4), 0.12, 2.5, 7 + s), stone);
      boulder.scale.set(1.1, 0.9, 1);
      sh.add(boulder);
      const upper = block(0.5, 0.85, 0.5, marble, s * 0.05, -0.85, 0, 15 + s);
      sh.add(upper);
      const el = new T.Group();
      el.position.set(s * 0.05, -1.4, 0);
      sh.add(el);
      const eg = glow(HEX, 0.9, 0.7);
      el.add(eg);
      el.add(block(0.62, 0.9, 0.62, stone, 0, -0.55, 0, 17 + s));
      el.add(block(0.7, 0.6, 0.66, marble, 0, -1.3, 0.05, 19 + s));
      arms.push({ sh, el, s });
    }
    const shield = slot(() => R("kite_shield", { height: 1.9 }), (() => {
      const f = new T.Group();
      const sh = new T.Shape(); sh.moveTo(0, -0.95); sh.quadraticCurveTo(0.6, -0.2, 0.55, 0.85); sh.lineTo(-0.55, 0.85); sh.quadraticCurveTo(-0.6, -0.2, 0, -0.95);
      f.add(mesh(new T.ExtrudeGeometry(sh, { depth: 0.08, bevelEnabled: true, bevelThickness: 0.03, bevelSize: 0.03 }), phys(0x2a4a7a, { metalness: 0.6, roughness: 0.4 })));
      f.children[0].position.y = 0.95;
      return f;
    })());
    shield.position.set(0.15, -1.6, 0.42);
    shield.rotation.y = 0.25;
    arms[0].el.add(shield);
    // 繞著身體轉的碎石
    const orbit = new T.Group();
    body.add(orbit);
    const shards = [];
    for (let k = 0; k < 10; k++) {
      const r = rng(k + 40), sz = 0.12 + r() * 0.2;
      const sh = mesh(displace(new T.IcosahedronGeometry(sz, 2), sz * 0.3, 3, k), k % 2 ? stone : marble);
      orbit.add(sh);
      shards.push({ sh, a: k / 10 * TAU, rad: 2.0 + r() * 0.7, y: 1.2 + r() * 3, sp: 0.4 + r() * 0.4 });
    }
    const dust = sparkles({ count: 60, radius: 2.6, height: 5, color: 0x9feaff, size: 0.06, rise: 0.25, swirl: 0.3, seed: 77 });
    g.add(dust);
    body.scale.setScalar(0.95);
    return finishBoss(g, body, { color: HEX, radius: 3.4, pillar: 6 }, (t, flash) => {
      dust.userData.update(t);
      parts.forEach(p => { p.o.position.y = p.y + Math.sin(t * 1.5 + p.ph) * p.amp; });
      head.position.y = 4.35 + Math.sin(t * 1.5 + 4) * 0.09;
      head.rotation.y = Math.sin(t * 0.4) * 0.35;
      arms.forEach(a => {
        a.sh.position.y = 3.75 + Math.sin(t * 1.5 + a.s) * 0.08;
        a.sh.rotation.z = a.s * (0.12 + Math.sin(t * 0.9 + a.s) * 0.06) + a.s * flash * 0.3;
        a.el.rotation.x = -0.35 + Math.sin(t * 1.1 + a.s) * 0.1;
      });
      core.rotation.y = t * 1.5;
      const pulse = 1 + Math.sin(t * 3) * 0.12 + flash;
      core.scale.set(pulse, 1.5 * pulse, pulse);
      coreGlow.material.opacity = 0.6 + Math.sin(t * 3) * 0.15 + flash * 0.4;
      shards.forEach(s => {
        const a = s.a + t * s.sp;
        s.sh.position.set(Math.cos(a) * s.rad, s.y + Math.sin(t * 1.2 + s.a) * 0.25, Math.sin(a) * s.rad);
        s.sh.rotation.set(t * s.sp, t * 0.7, 0);
      });
    });
  }

  // ================================================================== 風之狼（毛皮殼層）
  let _furNoise = null;
  function furNoise() {
    if (_furNoise) return _furNoise;
    _furNoise = canvasTex(256, 256, (c, w, h) => {
      c.fillStyle = "#000"; c.fillRect(0, 0, w, h);
      const r = rng(5), img = c.createImageData(w, h);
      for (let i = 0; i < w * h; i++) { const v = Math.floor(Math.pow(r(), 0.8) * 255); img.data[i * 4] = img.data[i * 4 + 1] = img.data[i * 4 + 2] = v; img.data[i * 4 + 3] = 255; }
      c.putImageData(img, 0, 0);
    }, false);
    _furNoise.magFilter = _furNoise.minFilter = T.NearestFilter;   // 不用 mipmap：遠看時雜訊平均掉，毛就變成實心
    _furNoise.generateMipmaps = false;
    _furNoise.repeat.set(4, 4);
    return _furNoise;
  }
  /** 毛：底層網格＋layers 層往法線方向推出去的殼，殼用雜訊貼圖的 alphaTest 越外層越稀疏。
   *  顏色用頂點色（背深腹淺）。回傳 Group。 */
  function furry(geo, o = {}) {
    const g = new T.Group(), layers = o.layers ?? 16, len = o.len ?? 0.08;
    geo.computeVertexNormals();
    const p = geo.attributes.position, n = geo.attributes.normal, col = new Float32Array(p.count * 3);
    const top = new T.Color(o.top ?? 0x2a323c), bottom = new T.Color(o.bottom ?? 0xb8c2cc), tmp = new T.Color();
    for (let i = 0; i < p.count; i++) {
      tmp.copy(bottom).lerp(top, T.MathUtils.smoothstep(n.getY(i), -0.35, 0.45));
      col[i * 3] = tmp.r; col[i * 3 + 1] = tmp.g; col[i * 3 + 2] = tmp.b;
    }
    geo.setAttribute("color", new T.BufferAttribute(col, 3));
    const baseM = new T.MeshStandardMaterial({ vertexColors: true, roughness: 1, color: 0x8a8a8a, emissive: 0x000000 });
    g.add(mesh(geo, baseM));
    for (let i = 1; i <= layers; i++) {
      const k = i / layers, sg = geo.clone(), sp = sg.attributes.position;
      for (let j = 0; j < sp.count; j++) {
        sp.setXYZ(j, p.getX(j) + n.getX(j) * len * k, p.getY(j) + n.getY(j) * len * k - len * 0.35 * k * k, p.getZ(j) + n.getZ(j) * len * k + (o.flow ?? 0) * len * k * k);
      }
      const m = new T.MeshStandardMaterial({ vertexColors: true, color: new T.Color().setScalar(0.55 + 0.45 * k), alphaMap: furNoise(), alphaTest: 0.15 + 0.75 * k, side: T.DoubleSide,
        roughness: 1, emissive: 0x000000 });
      m.userData.noFlash = i % 4 !== 0;
      const sm = new T.Mesh(sg, m);
      sm.castShadow = i < 3;
      sm.receiveShadow = true;
      g.add(sm);
    }
    return g;
  }
  /** 沿著曲線、半徑由 fn 決定的管子，兩端封起來（狼的軀幹、腿、尾巴）。 */
  function limbGeo(points, radius, segs = 40, radial = 20) {
    const geo = tube(points, radius, segs, radial);
    return geo;
  }
  function wolf() {
    const g = new T.Group(), body = new T.Group();
    g.add(body);
    const HEX = 0x7fe8ff;
    const pts = (...a) => a;
    // 軀幹：從臀部到胸口，胸深
    const torso = limbGeo(pts([0, 1.45, -1.05], [0, 1.5, -0.6], [0, 1.52, 0], [0, 1.6, 0.55], [0, 1.7, 0.85]),
      t => 0.34 + Math.sin(t * Math.PI) * 0.12 + t * 0.14, 48, 28);
    torso.scale(1, 1.15, 1);
    torso.translate(0, -0.22, 0);
    body.add(furry(torso, { len: 0.09, layers: 18, flow: -0.6 }));
    body.add(furry(new T.SphereGeometry(0.42, 32, 24).translate(0, 1.32, -1.0), { len: 0.09, layers: 18 }));
    // 頸部的鬃毛（較長的毛）
    const ruff = limbGeo(pts([0, 1.55, 0.55], [0, 1.85, 0.95], [0, 2.05, 1.2]), t => 0.44 - t * 0.12, 24, 24);
    body.add(furry(ruff, { len: 0.2, layers: 22, top: 0x1e242c, bottom: 0xd8e0e8, flow: -1.2 }));
    // 頭：頭骨＋口鼻＋下顎、耳朵、發光的眼、牙
    const head = new T.Group();
    head.position.set(0, 2.1, 1.3);
    head.scale.setScalar(1.3);
    body.add(head);
    const skullGeo = new T.SphereGeometry(0.3, 40, 30);
    skullGeo.scale(1, 0.9, 1.1);
    head.add(furry(skullGeo, { len: 0.05, layers: 12 }));
    const snout = limbGeo(pts([0, -0.04, 0.15], [0, -0.07, 0.4], [0, -0.1, 0.62]), t => 0.15 - t * 0.08, 20, 20);
    head.add(furry(snout, { len: 0.03, layers: 8, top: 0x606a76, bottom: 0xe8ecf0 }));
    head.add(mesh(new T.SphereGeometry(0.045, 20, 14), new T.MeshPhysicalMaterial({ color: 0x0a0a0c, roughness: 0.2, clearcoat: 1, emissive: 0x000000 }), 0, -0.07, 0.68));
    const jaw = new T.Group();
    jaw.position.set(0, -0.15, 0.15);
    head.add(jaw);
    jaw.add(furry(limbGeo(pts([0, 0, 0], [0, -0.04, 0.25], [0, -0.06, 0.42]), t => 0.12 - t * 0.06, 16, 16), { len: 0.025, layers: 6, top: 0xd8dde2, bottom: 0xf0f2f4 }));
    const tooth = new T.MeshPhysicalMaterial({ color: 0xf4f0e6, roughness: 0.3, clearcoat: 0.5, emissive: 0x000000 });
    for (const s of [-1, 1]) {
      head.add(mesh(new T.ConeGeometry(0.022, 0.12, 8).rotateX(Math.PI), tooth, s * 0.07, -0.2, 0.55));
      jaw.add(mesh(new T.ConeGeometry(0.018, 0.09, 8), tooth, s * 0.06, 0.03, 0.36));
      const ear = new T.ConeGeometry(0.11, 0.3, 16, 3);
      ear.scale(1, 1, 0.5);
      const e = furry(ear, { len: 0.03, layers: 6, top: 0x3a424c, bottom: 0x8a929a });
      e.position.set(s * 0.17, 0.3, -0.06);
      e.rotation.set(-0.2, 0, -s * 0.25);
      head.add(e);
      const eye = glowEye(0.055, HEX, true);
      eye.userData.glow.scale.multiplyScalar(1.8);
      eye.position.set(s * 0.14, 0.06, 0.28);
      eye.rotation.y = s * 0.35;
      head.add(eye);
    }
    // 腿：前腿直、後腿有跗關節；腳掌
    const legs = [];
    const paw = new T.MeshStandardMaterial({ color: 0x3a3e44, roughness: 0.9, emissive: 0x000000 });
    for (const [x, z, back] of [[-0.28, 0.65, 0], [0.28, 0.65, 0], [-0.3, -0.95, 1], [0.3, -0.95, 1]]) {
      const hip = new T.Group();
      hip.position.set(x, 1.35, z);
      body.add(hip);
      const path = back ? pts([0, 0, 0], [0, -0.45, 0.18], [0, -0.85, -0.12], [0, -1.32, -0.02]) : pts([0, 0, 0], [0, -0.5, 0.05], [0, -0.95, 0], [0, -1.32, 0.04]);
      hip.add(furry(limbGeo(path, t => (back ? 0.27 : 0.21) * (1 - t * 0.55) * (t < 0.3 ? 1.25 - t * 0.8 : 1), 28, 18), { len: 0.06, layers: 12 }));
      const p = mesh(new T.SphereGeometry(0.11, 20, 14), paw, 0, -1.32, 0.1);
      p.scale.set(1, 0.55, 1.4);
      hip.add(p);
      legs.push({ hip, ph: (x > 0 ? 0 : Math.PI) + back * 1.5 });
    }
    // 尾巴：蓬鬆
    const tailPivot = new T.Group();
    tailPivot.position.set(0, 1.5, -1.25);
    body.add(tailPivot);
    tailPivot.add(furry(limbGeo(pts([0, 0, 0], [0, -0.1, -0.45], [0, -0.45, -0.8], [0, -0.85, -0.9]), t => 0.1 + Math.sin(t * Math.PI) * 0.12, 32, 16), { len: 0.14, layers: 18, flow: -0.4 }));
    // 風：繞著狼轉的半透明風帶＋雪花
    const winds = [];
    const windM = new T.ShaderMaterial({
      uniforms: { t: { value: 0 }, color: { value: new T.Color(0xdff8ff) } }, transparent: true, depthWrite: false, blending: T.AdditiveBlending, side: T.DoubleSide,
      vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }",
      fragmentShader: `uniform float t; uniform vec3 color; varying vec2 vUv;
        void main(){ float a = sin(vUv.y * 3.1416) * smoothstep(0.0, 0.3, vUv.x) * smoothstep(1.0, 0.6, vUv.x);
          float streak = 0.5 + 0.5 * sin(vUv.x * 40.0 - t * 8.0 + vUv.y * 4.0);
          gl_FragColor = vec4(color, a * streak * 0.35); }`,
    });
    for (let k = 0; k < 3; k++) {
      const geo = new T.PlaneGeometry(1, 1, 64, 1), p = geo.attributes.position;
      for (let i = 0; i < p.count; i++) {
        const u = p.getX(i) + 0.5, v = p.getY(i);
        const a = u * Math.PI * 1.6, rad = 2.0 + k * 0.35;
        p.setXYZ(i, Math.cos(a) * rad, 0.6 + k * 0.9 + u * 0.8 + v * 0.35, Math.sin(a) * rad);
      }
      const w = new T.Mesh(geo, windM);
      w.renderOrder = 3;
      g.add(w);
      winds.push({ w, sp: 0.9 + k * 0.3, ph: k * 2.1 });
    }
    const snow = sparkles({ count: 120, radius: 2.8, height: 4, color: 0xeaf8ff, size: 0.05, rise: 0.1, swirl: 1.2, seed: 9 });
    g.add(snow);
    body.scale.setScalar(1.05);
    return finishBoss(g, body, { color: HEX, radius: 3.3, pillar: 5 }, (t, flash) => {
      snow.userData.update(t);
      windM.uniforms.t.value = t;
      winds.forEach(w => { w.w.rotation.y = -t * w.sp + w.ph; });
      body.scale.y = 1.05 * (1 + Math.sin(t * 2.2) * 0.012);
      const howl = Math.max(0, Math.sin(t * 0.35)) ** 12;
      head.rotation.x = -0.15 - howl * 0.7 + Math.sin(t * 1.3) * 0.04;
      head.rotation.y = Math.sin(t * 0.6) * 0.25 * (1 - howl);
      jaw.rotation.x = 0.15 + howl * 0.45 + flash * 0.3;
      tailPivot.rotation.y = Math.sin(t * 2.4) * 0.3;
      tailPivot.rotation.x = 0.1 + Math.sin(t * 1.1) * 0.08;
      legs.forEach(l => { l.hip.rotation.x = Math.sin(t * 1.2 + l.ph) * 0.05; });
    });
  }

  // ================================================================== 守塔者（山頂）
  function guardian() {
    const g = new T.Group(), body = new T.Group();
    g.add(body);
    const HEX = 0xff8a2a;
    const steel = pbr("metal_plate", { color: 0xb8c4dc, metal: 0.85, roughness: 0.42, normal: 0.8 }).clone();
    steel.emissive = new T.Color(0x000000);
    const dark = pbr("metal_plate", { color: 0x5a6070, metal: 0.8, roughness: 0.55, normal: 1 }).clone();
    dark.emissive = new T.Color(0x000000);
    const gold = GOLD();
    gold.emissive = new T.Color(0x000000);
    const leatherM = pbr("brown_leather", { color: 0x4a3020, normal: 1 }).clone();
    leatherM.emissive = new T.Color(0x000000);
    const L = (pts, m, x, y, z, sz = 1, segs = 48) => mesh(lathe(pts, segs, sz), m, x, y, z);
    const trim = (r, y, z = 0, tube_ = 0.025, sz = 1) => { const t = mesh(new T.TorusGeometry(r, tube_, 10, 64), gold, 0, y, z); t.rotation.x = Math.PI / 2; t.scale.y = sz; return t; };
    // 腿：脛甲、膝甲、鐵靴
    for (const s of [-1, 1]) {
      const leg = new T.Group();
      leg.position.x = s * 0.3;
      body.add(leg);
      const boot = mesh(rbox(0.32, 0.22, 0.6, 0.06), dark, 0, 0.11, 0.08);
      leg.add(boot);
      leg.add(L([[0.001, 0], [0.16, 0], [0.17, 0.2], [0.2, 0.55], [0.18, 0.8], [0.15, 0.85], [0.001, 0.86]], steel, 0, 0.18, 0, 0.9));
      leg.add(mesh(new T.SphereGeometry(0.17, 32, 24), steel, 0, 1.08, 0.04));
      const fan = mesh(new T.SphereGeometry(0.2, 32, 16, -Math.PI / 2 - 0.9, 1.8, 0.6, 1.2), gold, 0, 1.08, 0.04);
      leg.add(fan);
      leg.add(L([[0.001, 0], [0.18, 0], [0.22, 0.4], [0.24, 0.72], [0.001, 0.74]], steel, 0, 1.18, 0, 0.92));
      leg.add(trim(0.165, 1.02, 0, 0.018, 0.9));
    }
    // 腰甲（裙甲）
    for (let k = 0; k < 7; k++) {
      const a = (k / 7) * TAU;
      const plate = mesh(rbox(0.34, 0.5, 0.03, 0.012), k % 2 ? steel : dark, Math.sin(a) * 0.42, 1.72, Math.cos(a) * 0.32);
      plate.rotation.set(0.18 * Math.cos(a), a, 0);
      body.add(plate);
    }
    // 軀幹：胸甲（中央有脊）、腰帶、領口
    const torso = L([[0.001, 0], [0.42, 0], [0.4, 0.2], [0.48, 0.5], [0.6, 0.85], [0.62, 1.05], [0.5, 1.2], [0.25, 1.28], [0.001, 1.3]], steel, 0, 1.9, 0, 0.68, 64);
    body.add(torso);
    const ridge = mesh(tube([[0, 2.05, 0.3], [0, 2.4, 0.35], [0, 2.8, 0.43], [0, 3.05, 0.38]], 0.025, 24, 8), gold);
    body.add(ridge);
    body.add(trim(0.43, 1.97, 0, 0.04, 0.68));
    body.add(mesh(rbox(0.16, 0.12, 0.04, 0.01), gold, 0, 1.97, 0.3));
    const sunTex = canvasTex(256, 256, (c, w, h) => {
      c.translate(w / 2, h / 2); c.fillStyle = "#ffd27a"; c.shadowColor = "#ff8a2a"; c.shadowBlur = 20;
      for (let i = 0; i < 12; i++) { c.rotate(TAU / 12); c.beginPath(); c.moveTo(-10, 30); c.lineTo(0, 110); c.lineTo(10, 30); c.fill(); }
      c.beginPath(); c.arc(0, 0, 34, 0, TAU); c.fill();
    });
    const emblem = mesh(new T.CircleGeometry(0.22, 40), new T.MeshStandardMaterial({ map: sunTex, transparent: true, emissive: 0xff8a2a, emissiveMap: sunTex, emissiveIntensity: 1.4, metalness: 0.8, roughness: 0.3 }), 0, 2.7, 0.425);
    emblem.rotation.x = -0.18;
    body.add(emblem);
    body.add(mesh(new T.CylinderGeometry(0.2, 0.26, 0.18, 32), dark, 0, 3.22, 0));
    // 頭盔：大頭盔，發光的眼縫、金冠、彎角、羽飾
    const head = new T.Group();
    head.position.set(0, 3.3, 0.02);
    body.add(head);
    head.add(L([[0.001, 0], [0.24, 0], [0.27, 0.12], [0.28, 0.35], [0.26, 0.48], [0.2, 0.58], [0.1, 0.63], [0.001, 0.64]], steel, 0, 0, 0, 1, 64));
    head.add(mesh(tube([[0, 0.02, 0.28], [0, 0.3, 0.3], [0, 0.55, 0.22], [0, 0.66, 0.0], [0, 0.6, -0.22]], 0.02, 24, 8), gold));
    const visor = mesh(new T.BoxGeometry(0.4, 0.035, 0.1), new T.MeshBasicMaterial({ color: 0xffd8a0, toneMapped: false }), 0, 0.32, 0.25);
    head.add(visor);
    const visorGlow = glow(HEX, 1.4, 0.85);
    visorGlow.position.set(0, 0.32, 0.36);
    head.add(visorGlow);
    for (let k = 0; k < 6; k++) head.add(mesh(new T.CylinderGeometry(0.012, 0.012, 0.03, 8).rotateX(Math.PI / 2), dark, (k % 3 - 1) * 0.06, 0.13 - Math.floor(k / 3) * 0.05, 0.28));
    head.add(trim(0.285, 0.42, 0, 0.03));
    for (let k = 0; k < 7; k++) { const a = (k - 3) * 0.32; const sp = mesh(new T.ConeGeometry(0.035, 0.18, 8), gold, Math.sin(a) * 0.28, 0.5, Math.cos(a) * 0.28); head.add(sp); }
    const horn = new T.MeshPhysicalMaterial({ color: 0x1a1612, roughness: 0.35, clearcoat: 0.8, emissive: 0x000000 });
    for (const s of [-1, 1]) head.add(mesh(tube([[s * 0.26, 0.38, 0], [s * 0.5, 0.5, -0.05], [s * 0.62, 0.8, 0.0], [s * 0.55, 1.05, 0.12]], t => 0.07 * (1 - t) + 0.008, 32, 12), horn));
    const plume = new T.Group();
    plume.position.set(0, 0.62, -0.05);
    head.add(plume);
    const plumeM = new T.MeshStandardMaterial({ map: featherTex("#b01818", "#801010", "#ff5a2a"), transparent: true, alphaTest: 0.4, side: T.DoubleSide, roughness: 0.8, emissive: 0x000000 });
    for (let k = 0; k < 9; k++) { const f = featherCard(0.7, 0.16, plumeM, 0.3); f.rotation.set(0, Math.PI / 2, 0.9 + (k - 4) * 0.12); f.position.z = -k * 0.03; plume.add(f); }
    // 肩甲：三層甲片，金邊
    const arms = [];
    for (const s of [-1, 1]) {
      const side = new T.Group();
      side.scale.x = s;
      body.add(side);
      for (let k = 0; k < 3; k++) {
        const lame = mesh(new T.SphereGeometry(0.36 - k * 0.04, 40, 20, 0, TAU, 0, 1.3), k ? dark : steel, 0.78 + k * 0.08, 3.12 - k * 0.14, 0);
        lame.rotation.z = -0.5 - k * 0.15;
        lame.scale.set(1, 0.7, 1);
        side.add(lame);
        const edge = mesh(new T.TorusGeometry((0.36 - k * 0.04) * Math.sin(1.3), 0.018, 8, 48), gold, 0, (0.36 - k * 0.04) * Math.cos(1.3), 0);
        edge.rotation.x = Math.PI / 2;
        lame.add(edge);
      }
      const sh = new T.Group();
      sh.position.set(0.8, 2.95, 0);
      side.add(sh);
      sh.add(L([[0.001, 0], [0.15, 0], [0.16, -0.3], [0.14, -0.62], [0.001, -0.64]].map(([r, y]) => [r, y]), steel, 0, 0, 0, 1, 32));
      const el = new T.Group();
      el.position.y = -0.7;
      sh.add(el);
      el.add(mesh(new T.SphereGeometry(0.15, 28, 20), dark));
      el.add(mesh(new T.SphereGeometry(0.19, 32, 16, -0.9, 1.8, 0.7, 1.2), gold));
      const fore = new T.Group();
      el.add(fore);
      fore.add(L([[0.001, 0], [0.14, 0], [0.17, -0.3], [0.18, -0.55], [0.001, -0.56]], steel, 0, -0.02, 0, 1, 32));
      fore.add(trim(0.18, -0.5, 0, 0.02));
      const hand = mesh(rbox(0.2, 0.24, 0.18, 0.05), dark, 0, -0.72, 0);
      fore.add(hand);
      arms.push({ sh, el, fore, s });
    }
    // 右手：戰鎚（燃著火）；左手：鳶形盾
    const hammer = slot(() => R("ornate_war_hammer", { height: 2.7 }), (() => {
      const f = new T.Group();
      f.add(mesh(new T.CylinderGeometry(0.04, 0.04, 2.4, 12), leatherM, 0, 1.2, 0));
      f.add(mesh(rbox(0.6, 0.3, 0.3, 0.04), dark, 0, 2.45, 0));
      return f;
    })());
    const grip = new T.Group();          // 握把：抵銷手臂的角度，讓戰鎚直立
    grip.position.set(0, -0.72, 0.05);
    grip.rotation.x = 1.4;
    arms[1].fore.add(grip);
    hammer.position.set(0, -0.9, 0);
    grip.add(hammer);
    const fireAt = new T.Group();
    fireAt.position.set(0, 1.62, 0);
    grip.add(fireAt);
    const fire = sparkles({ count: 70, radius: 0.28, height: 1.3, color: 0xff8a2a, size: 0.12, rise: 0.9, swirl: 1.4, seed: 3, funnel: true });
    fireAt.add(fire);
    const fireGlow = glow(0xff7a1a, 2.2, 0.8);
    fireGlow.position.y = 0.2;
    fireAt.add(fireGlow);
    const fireLight = new T.PointLight(0xff7a1a, 6, 6, 1.6);
    fireLight.position.y = 0.3;
    fireAt.add(fireLight);
    const shield = slot(() => R("kite_shield", { height: 1.7 }), new T.Group());
    const strap = new T.Group();
    strap.position.set(0, -0.35, 0.12);
    strap.rotation.set(1.45, 0.35, 0);
    arms[0].fore.add(strap);
    shield.position.set(0, -0.95, 0.06);
    strap.add(shield);
    // 披風：從肩後垂下，邊緣金線
    const capeTex = canvasTex(256, 512, (c, w, h) => {
      const gr = c.createLinearGradient(0, 0, 0, h);
      gr.addColorStop(0, "#7a0e12"); gr.addColorStop(1, "#3a0608");
      c.fillStyle = gr; c.fillRect(0, 0, w, h);
      c.strokeStyle = "#d9a441"; c.lineWidth = 10; c.strokeRect(6, -10, w - 12, h - 2);
      c.fillStyle = "rgba(217,164,65,0.6)"; c.translate(w / 2, h * 0.35);
      for (let i = 0; i < 12; i++) { c.rotate(TAU / 12); c.fillRect(-4, 20, 8, 50); }
    });
    const cape = cloth(1.35, 2.7, clothMat({ map: capeTex, rep: 6 }), { hang: true, amp: 0.18, speed: 2.6, sx: 16, sy: 28 });
    cape.position.set(0, 3.1, -0.4);
    cape.rotation.x = 0.08;
    body.add(cape);
    const embers = sparkles({ count: 80, radius: 2.6, height: 5, color: 0xffa040, size: 0.07, rise: 0.6, swirl: 0.3, seed: 15 });
    g.add(embers);
    body.scale.setScalar(1.05);
    return finishBoss(g, body, { color: HEX, radius: 3.6, pillar: 6.5 }, (t, flash) => {
      embers.userData.update(t);
      fire.userData.update(t);
      cape.userData.update(t);
      const br = Math.sin(t * 1.8);
      torso.scale.set(1 + br * 0.01, 1, 0.68 * (1 + br * 0.015));
      head.rotation.y = Math.sin(t * 0.45) * 0.25;
      head.position.y = 3.3 + br * 0.01;
      // 右手把戰鎚斜舉在身前；左手持盾
      arms[1].sh.rotation.set(-0.5 + Math.sin(t * 0.8) * 0.05 - flash * 0.4, 0, 0.15);
      arms[1].el.rotation.set(-0.9, 0, 0);
      arms[1].fore.rotation.set(0, 0, 0);
      arms[0].sh.rotation.set(-0.35, 0, 0.2);
      arms[0].el.rotation.set(-1.1 + Math.sin(t * 0.9) * 0.05, 0, 0);
      visorGlow.material.opacity = 0.75 + Math.sin(t * 5) * 0.1 + flash * 0.3;
      fireGlow.material.opacity = 0.7 + Math.sin(t * 9) * 0.1;
      fireLight.intensity = 6 + Math.sin(t * 11) * 1.2;
    });
  }

  function boss(zone, theme) {
    const kind = zone < 0 ? "guardian" : ["crab", "owl", "statue", "wolf"][theme % 4];
    const g = { crab, owl, statue, wolf, guardian }[kind]();
    g.userData.kind = kind;
    return g;
  }

  // ================================================================== 村民、學者、小屋
  function villager(seed, variant = 0) {
    const r = rng(seed);
    const cloth_ = [new T.Color().setHSL(r(), 0.55, 0.5).getHex(), 0x3d6fa8, 0x8a5a2a][variant % 3];
    return HQ.human({ seed, color: cloth_, outfit: ["farmer", "fisher", "merchant"][variant % 3] });
  }
  /** 小屋：石基、白灰泥牆與深色木構架、陶瓦屋頂（顏色偏向 roofColor）、煙囪、亮著的窗、花台。
   *  r() 只取兩次（和低多邊形版一樣），島上其他東西的位置才不會變。 */
  function house(r, roofColor = 0xb03a2e) {
    const w = 1.6 + r() * 0.6, d = 1.4 + r() * 0.4, rr = rng(Math.floor(w * 1000 + d * 7)), H = 1.1, B = 0.16;
    const g = new T.Group();
    const stone = STONE({ color: 0xb0a898 }), plaster = PLASTER({ color: 0xf0e4cc, normal: 1.2 }), beam = OLDWOOD({ color: 0x5a3e2a, normal: 1.2 });
    const roofM = pbr("clay_roof_tiles_02", { color: new T.Color(0xd8a08a).lerp(new T.Color(roofColor), 0.45).getHex(), normal: 1.4 });
    g.add(mesh(boxUV(new T.BoxGeometry(w + 0.12, B, d + 0.12), 1.2), stone, 0, B / 2, 0));
    g.add(mesh(boxUV(new T.BoxGeometry(w, H, d), 0.9), plaster, 0, B + H / 2, 0));
    const timber = (bw, bh, bd, x, y, z, rz = 0) => { const m = mesh(boxUV(new T.BoxGeometry(bw, bh, bd), 1.5), beam, x, y, z); m.rotation.z = rz; g.add(m); };
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) timber(0.1, H, 0.1, sx * w / 2, B + H / 2, sz * d / 2);
    for (const y of [B + 0.04, B + H - 0.04]) for (const sz of [-1, 1]) timber(w + 0.02, 0.08, 0.05, 0, y, sz * (d / 2 + 0.015));
    for (const sz of [-1, 1]) for (const x of [-w * 0.3, w * 0.3]) timber(0.06, H * 0.9, 0.04, x, B + H / 2, sz * (d / 2 + 0.02), x < 0 ? -0.35 : 0.35);
    const pitch = 0.6, slope = (d / 2 + 0.3) / Math.cos(pitch);
    for (const s of [-1, 1]) {
      const roof = mesh(boxUV(new T.BoxGeometry(w + 0.4, 0.08, slope), 1.1), roofM);
      roof.rotation.x = s * pitch;
      roof.position.set(0, B + H + Math.sin(pitch) * slope / 2 - 0.1, s * (Math.cos(pitch) * slope / 2 - 0.17));
      g.add(roof);
    }
    const ridgeY = B + H + Math.sin(pitch) * slope - 0.08;
    const ridge = mesh(new T.CylinderGeometry(0.07, 0.07, w + 0.45, 16, 1, false, 0, Math.PI), roofM, 0, ridgeY, 0);
    ridge.rotation.z = Math.PI / 2;
    g.add(ridge);
    const gable = new T.Shape(), gh = Math.tan(pitch) * d / 2;
    gable.moveTo(-d / 2, 0); gable.lineTo(d / 2, 0); gable.lineTo(0, gh); gable.lineTo(-d / 2, 0);
    for (const s of [-1, 1]) {
      const gm = mesh(uvScale(new T.ShapeGeometry(gable), 0.8, 0.8), plaster);
      gm.rotation.y = s * Math.PI / 2;
      gm.position.set(s * (w / 2 + 0.002), B + H, 0);
      g.add(gm);
    }
    g.add(mesh(boxUV(new T.BoxGeometry(0.3, 0.9, 0.3), 1.6), BRICK({ color: 0xb89a88 }), w * 0.28 * (rr() < 0.5 ? -1 : 1), B + H + 0.4, -d * 0.18));
    const door = plankDoor(0.42, 0.72);
    door.position.set(0, B, d / 2 + 0.005);
    g.add(door);
    for (const x of [-w * 0.3, w * 0.3]) {
      const win = archWindow(0.32, 0.36, { frame: beam });
      win.position.set(x, B + 0.45, d / 2 + 0.005);
      g.add(win);
      g.add(mesh(boxUV(new T.BoxGeometry(0.4, 0.08, 0.12), 2), beam, x, B + 0.4, d / 2 + 0.07));
      for (let k = 0; k < 4; k++) g.add(mesh(new T.SphereGeometry(0.03, 10, 8), std([0xd8342a, 0xf2c14e, 0xe86fa0, 0xffffff][(k + Math.floor(x * 10)) & 3], { roughness: 0.6 }), x - 0.14 + k * 0.095, B + 0.46, d / 2 + 0.08));
    }
    const gl = glow(0xffb35c, 1.0, 0.35);
    gl.position.set(0, B + 0.6, d / 2 + 0.25);
    g.add(gl);
    return shadowAll(g);
  }
  function scholar() {
    const g = new T.Group();
    const h = house(rng(5), 0x6a4a8a);
    h.position.set(0, 0, -1.6);
    g.add(h);
    g.add(HQ.human({ color: 0x6a4a8a, seed: 11, outfit: "scholar" }));
    const books = slot(() => {
      const s = new T.Group();
      for (let i = 0; i < 5; i++) {
        const b = R("book_encyclopedia_set_01", { variant: i * 3, height: 0.24 });
        if (!b) return null;
        b.rotation.set(0, i * 0.4, Math.PI / 2);
        b.position.y = 0.03 + i * 0.05;
        s.add(b);
      }
      return s;
    }, null);
    books.position.set(0.7, 0, 0.3);
    g.add(books);
    return g;
  }

  // ================================================================== 迷霧怪
  function monster(seed, variant = 0) {
    const r = rng(seed), g = new T.Group(), body = new T.Group(), ph = r() * 6;
    g.add(body);
    let update;
    if (variant % 3 === 1) {
      // 霧幽靈：破爛的斗篷、空洞的兜帽裡兩點鬼火、骨手提著綠色燈籠
      const tatter = canvasTex(256, 256, (c, w, h) => {
        c.fillStyle = "#fff"; c.fillRect(0, 0, w, h);
        c.fillStyle = "#000";
        const rr = rng(seed + 3);
        // 破洞與鋸齒在下襬（畫布底部＝lathe 的 v=0）
        for (let x = 0; x < w; x += 6) { const d = (20 + rr() * 60) * (0.5 + rr()); c.fillRect(x, h - d, 6 + rr() * 4, d); }
        for (let i = 0; i < 30; i++) { c.beginPath(); c.arc(rr() * w, h - 20 - rr() * 80, 2 + rr() * 6, 0, TAU); c.fill(); }
      }, false);
      const cloakM = new T.MeshPhysicalMaterial({ color: 0x3a3450, roughness: 0.85, sheen: 1, sheenColor: new T.Color(0x9a8ac8), alphaMap: tatter, alphaTest: 0.5,
        side: T.DoubleSide, emissive: 0x1a1030, emissiveIntensity: 0.6 });
      const cloakGeo = lathe([[0.95, 0], [0.82, 0.3], [0.68, 0.65], [0.55, 1.0], [0.44, 1.35], [0.36, 1.65]], 96);
      {
        // 垂墜的皺褶：越往下擺動越大
        const pa = cloakGeo.attributes.position;
        for (let i = 0; i < pa.count; i++) {
          const x = pa.getX(i), y = pa.getY(i), z = pa.getZ(i), a = Math.atan2(z, x), k = 1 - y / 1.65;
          const f = 1 + (Math.sin(a * 9 + seed) * 0.07 + Math.sin(a * 17 + seed * 2) * 0.03) * k;
          pa.setXYZ(i, x * f, y, z * f);
        }
        cloakGeo.computeVertexNormals();
      }
      const cloak = mesh(cloakGeo, cloakM, 0, 0.2, 0);
      body.add(cloak);
      const hoodGeo = new T.SphereGeometry(0.42, 48, 32, 0, TAU, 0, Math.PI * 0.62);
      {
        // 兜帽：後面拉出尖角、表面起皺，不再像頭盔
        const pa = hoodGeo.attributes.position;
        for (let i = 0; i < pa.count; i++) {
          let x = pa.getX(i), y = pa.getY(i), z = pa.getZ(i);
          const back = Math.max(0, -z / 0.42) * Math.max(0, y / 0.42);
          z -= back * back * 0.22; y += back * back * 0.12;
          const w = 1 + Math.sin(Math.atan2(z, x) * 7 + y * 9) * 0.04;
          pa.setXYZ(i, x * w, y, z * w);
        }
        hoodGeo.computeVertexNormals();
      }
      const hood = mesh(hoodGeo, cloakM, 0, 1.95, -0.02);
      hood.scale.set(1, 1.08, 1.12);
      hood.rotation.x = -0.5;
      body.add(hood);
      body.add(mesh(new T.SphereGeometry(0.3, 24, 18), std(0x020204, { roughness: 1 }), 0, 1.92, 0.12));
      for (const s of [-1, 1]) {
        const e = HQ.__boss.glowEye(0.045, 0x8affc0, false);
        e.position.set(s * 0.1, 1.95, 0.38);
        body.add(e);
        const arm = mesh(tube([[s * 0.35, 1.45, 0.1], [s * 0.5, 1.2, 0.35], [s * 0.45, 1.05, 0.65]], t => 0.12 - t * 0.04, 20, 12), cloakM);
        body.add(arm);
        const bone = std(0xe8e0cc, { roughness: 0.6 });
        for (let k = 0; k < 4; k++) body.add(mesh(tube([[s * 0.45, 1.05, 0.7], [s * (0.45 + (k - 1.5) * 0.04), 1.0, 0.82], [s * (0.45 + (k - 1.5) * 0.05), 0.92, 0.86]], 0.012, 10, 6), bone));
      }
      const lanternG = new T.Group();
      lanternG.position.set(0.45, 0.6, 0.85);
      lanternG.add(slot(() => R("Lantern_01", { height: 0.34 }), null));
      const fl = HQ.flame(0.03, 0x7affb0);
      fl.position.y = 0.15;
      lanternG.add(fl);
      const ll = new T.PointLight(0x7affb0, 3, 4, 1.8);
      ll.position.y = 0.15;
      lanternG.add(ll);
      body.add(lanternG);
      const wisps = sparkles({ count: 40, radius: 0.8, height: 1.4, color: 0xb8a8ff, size: 0.08, rise: -0.2, swirl: 0.6, seed });
      body.add(wisps);
      update = t => {
        body.position.y = 0.35 + Math.sin(t * 1.6 + ph) * 0.15;
        body.rotation.y = Math.sin(t * 0.6 + ph) * 0.3;
        cloak.rotation.y = Math.sin(t * 1.3) * 0.05;
        lanternG.rotation.z = Math.sin(t * 2 + ph) * 0.15;
        fl.userData.update(t);
        wisps.userData.update(t);
      };
    } else if (variant % 3 === 2) {
      // 刺刺史萊姆：半透明的膠體、身體裡一顆大眼珠和氣泡
      const tint = [0x3fd06a, 0x4ab8e8, 0xc860e0][Math.floor(r() * 3)];
      const goo = new T.MeshPhysicalMaterial({ color: tint, roughness: 0.05, transmission: 0.75, thickness: 1.2, ior: 1.35, clearcoat: 1,
        attenuationColor: new T.Color(tint).multiplyScalar(0.5), attenuationDistance: 1.2, emissive: tint, emissiveIntensity: 0.12, transparent: true, opacity: 0.95 });
      const dome = new T.SphereGeometry(0.9, 64, 40, 0, TAU, 0, Math.PI * 0.62);
      displace(dome, 0.08, 2, seed);
      const blob = mesh(dome, goo, 0, 0.05, 0);
      blob.scale.set(1.1, 0.95, 1.1);
      body.add(blob);
      const spikeM = new T.MeshPhysicalMaterial({ color: 0xe8f080, roughness: 0.3, clearcoat: 1 });
      for (let k = 0; k < 11; k++) {
        const a = (k / 11) * TAU, tilt = 0.5 + (k % 3) * 0.3;
        const x = Math.cos(a) * Math.sin(tilt) * 0.95, y = Math.cos(tilt) * 0.85 + 0.05, z = Math.sin(a) * Math.sin(tilt) * 0.95;
        const sp = mesh(new T.ConeGeometry(0.07, 0.42, 16), spikeM, x, y, z);
        sp.lookAt(x * 3, y * 3 - 0.5, z * 3);
        sp.rotateX(Math.PI / 2);
        body.add(sp);
      }
      const eyeball = new T.Group();
      eyeball.position.set(0, 0.5, 0.62);
      body.add(eyeball);
      eyeball.add(mesh(new T.SphereGeometry(0.3, 40, 30), new T.MeshPhysicalMaterial({ color: 0xf4efe8, roughness: 0.15, clearcoat: 1 })));
      const iris = HQ.__boss.glowEye(0.16, 0xff3a2a, true);
      iris.position.z = 0.17;
      eyeball.add(iris);
      for (let k = 0; k < 10; k++) {
        const b = mesh(new T.SphereGeometry(0.03 + r() * 0.05, 12, 10), new T.MeshPhysicalMaterial({ color: 0xffffff, transmission: 1, roughness: 0, thickness: 0.1, transparent: true, opacity: 0.6 }),
          (r() - 0.5) * 1.1, 0.15 + r() * 0.5, (r() - 0.5) * 1.1);
        body.add(b);
      }
      update = t => {
        const k = Math.sin(t * 3 + ph);
        body.scale.set(1 + k * 0.05, 1 - k * 0.07, 1 + k * 0.05);
        eyeball.rotation.y = Math.sin(t * 0.9 + ph) * 0.5;
        eyeball.rotation.x = Math.sin(t * 0.7) * 0.2;
      };
    } else {
      // 霧魔：煙霧般的紫黑身體、彎角、裂開的大嘴、兩點紅光
      const smokeTex = normalFromHeight(256, 256, bumps(300, 6, 26, seed), 2.5);
      const skin = new T.MeshPhysicalMaterial({ color: [0x3a2a5a, 0x2a3a5a, 0x2a4a48][Math.floor(r() * 3)], normalMap: smokeTex, roughness: 0.35, clearcoat: 0.6,
        sheen: 1, sheenColor: new T.Color(0xa080ff), emissive: 0x200a40, emissiveIntensity: 0.8 });
      const bg = new T.SphereGeometry(0.78, 64, 48);
      displace(bg, 0.12, 1.6, seed);
      const blob = mesh(bg, skin, 0, 0.85, 0);
      blob.scale.set(1, 0.92, 0.95);
      body.add(blob);
      const horn = new T.MeshPhysicalMaterial({ color: 0xe8dcc0, roughness: 0.4, clearcoat: 0.6 });
      for (const s of [-1, 1]) {
        body.add(mesh(tube([[s * 0.35, 1.45, 0.05], [s * 0.6, 1.75, -0.05], [s * 0.62, 2.05, 0.15], [s * 0.45, 2.15, 0.35]], t => 0.1 * (1 - t) + 0.01, 32, 12), horn));
        const e = HQ.__boss.glowEye(0.09, 0xff2a4a, true);
        e.position.set(s * 0.25, 1.1, 0.66);
        e.rotation.z = s * 0.3;
        body.add(e);
      }
      const mouth = mesh(new T.SphereGeometry(0.32, 32, 16, 0, TAU, Math.PI * 0.5, Math.PI * 0.5), std(0x120008, { roughness: 1 }), 0, 0.78, 0.62);
      mouth.scale.set(1.2, 0.5, 0.4);
      body.add(mouth);
      for (let k = 0; k < 7; k++) {
        const tooth = mesh(new T.ConeGeometry(0.035, 0.12, 10), horn, -0.27 + k * 0.09, 0.76, 0.72 - Math.abs(k - 3) * 0.02);
        tooth.rotation.x = Math.PI;
        body.add(tooth);
      }
      const inner = glow(0x9a5aff, 2.4, 0.4);
      inner.position.y = 0.9;
      body.add(inner);
      const smoke = sparkles({ count: 50, radius: 0.9, height: 2.2, color: 0x6a4aa0, size: 0.3, opacity: 0.35, rise: 0.4, swirl: 0.5, seed });
      smoke.material.blending = T.NormalBlending;
      g.add(smoke);
      update = t => {
        body.position.y = Math.sin(t * 2.4 + ph) * 0.12;
        body.rotation.y = Math.sin(t * 0.8 + ph) * 0.3;
        blob.scale.set(1 + Math.sin(t * 3 + ph) * 0.03, 0.92 + Math.sin(t * 3 + ph + 1) * 0.03, 0.95);
        inner.material.opacity = 0.35 + Math.sin(t * 4) * 0.08;
        smoke.userData.update(t);
      };
    }
    const fog = F.createFogBank({ seed, count: 5, spread: 1.6, size: 1.4, opacity: 0.35 });
    fog.position.y = 0.4;
    g.add(fog);
    shadowAll(body);
    g.userData.update = update;
    return g;
  }

  // ================================================================== 遺跡
  function ruin(variant = 0) {
    const g = new T.Group(), round = variant % 2 === 1;
    const stoneM = round ? pbr("marble_01", { color: 0xe8e2d6, normal: 1 }) : STONE({ color: 0xc2b8a3, normal: 1.3 });
    const darkM = round ? pbr("marble_01", { color: 0xc8c0b0 }) : STONE({ color: 0x9a9080, normal: 1.3 });
    const carve = (geo, s = 1.2, seed = 1) => boxUV(displace(geo, 0.015, 4, seed), s);
    g.add(mesh(carve(rbox(3.4, 0.16, 1.4, 0.03), 1, 2), darkM, 0, 0.08, 0));
    for (const s of [-1, 1]) g.add(round
      ? mesh(lathe([[0.42, 0], [0.42, 0.08], [0.36, 0.12], [0.36, 0.26], [0.32, 0.3], [0.3, 0.34], [0.001, 0.34]], 40, 1, [2, 0.5]), darkM, s * 1.15, 0.16, 0)
      : mesh(carve(rbox(0.66, 0.34, 0.66, 0.04), 1.2, 3 + s), darkM, s * 1.15, 0.33, 0));
    let seedN = 10;
    const drum = () => {                 // 有凹槽的鼓形石柱
      const geo = new T.CylinderGeometry(0.27, 0.27, 0.5, 48, 4), p = geo.attributes.position;
      for (let i = 0; i < p.count; i++) { const a = Math.atan2(p.getZ(i), p.getX(i)), k = 1 - 0.06 * Math.max(0, Math.cos(a * 20)); p.setX(i, p.getX(i) * k); p.setZ(i, p.getZ(i) * k); }
      geo.computeVertexNormals();
      uvScale(geo, 2, 0.5);
      return displace(geo, 0.01, 5, seedN++);
    };
    const piece = (i, x, y, z) => mesh(round ? drum() : carve(rbox(0.5, 0.52, 0.5, 0.04), 1.2, seedN++), i % 2 ? darkM : stoneM, x, y, z);
    const rubble = new T.Group();
    [[1.9, 0.9, 0.5], [-1.8, -0.8, 1.2], [0.4, 1.0, 2.1], [-0.7, 1.15, 0.3], [2.1, -0.6, 2.6]].forEach(([x, z, ry], i) => {
      const b = piece(i, x, 0.2, z);
      if (round) b.rotation.set(Math.PI / 2, ry, 0); else b.rotation.set(0.25 * (i % 2 ? 1 : -1), ry, 0.15);
      b.scale.setScalar(0.8);
      rubble.add(b);
    });
    for (let k = 0; k < 8; k++) {            // 碎石
      const rr = rng(k + 3), sz = 0.06 + rr() * 0.08;
      rubble.add(mesh(displace(new T.IcosahedronGeometry(sz, 2), sz * 0.3, 3, k), darkM, (rr() - 0.5) * 4, sz * 0.6, (rr() - 0.5) * 2 + 0.8));
    }
    g.add(rubble);
    const blocks = new T.Group();
    for (const s of [-1, 1]) for (let i = 0; i < 3; i++) blocks.add(piece(i + (s > 0 ? 1 : 0), s * 1.15, 0.76 + i * 0.54, 0));
    if (round) {
      const cap = new T.Group();
      cap.position.set(0, 2.42, 0);
      cap.add(mesh(carve(rbox(3.0, 0.3, 0.8, 0.03), 1, 30), stoneM));
      for (let k = 0; k < 9; k++) cap.add(mesh(new T.BoxGeometry(0.12, 0.1, 0.06), darkM, -1.3 + k * 0.325, -0.1, 0.42));
      blocks.add(cap);
      const pg = new T.CylinderGeometry(0.62, 0.62, 3.0, 3).rotateZ(Math.PI / 2).rotateX(-Math.PI / 2);
      boxUV(pg, 1);
      const pedi = mesh(pg, stoneM, 0, 2.72, 0);
      pedi.scale.set(1, 0.55, 1);
      blocks.add(pedi);
      const orb = new T.Group();
      orb.position.set(0, 2.78, 0.36);
      orb.add(mesh(new T.SphereGeometry(0.14, 32, 24), new T.MeshPhysicalMaterial({ color: 0xffe8a0, emissive: 0xffc040, emissiveIntensity: 2, roughness: 0.1, clearcoat: 1, toneMapped: false })));
      orb.add(glow(0xffd27a, 1.4, 0.7));
      blocks.add(orb);
    } else {
      const lintel = new T.Group();
      lintel.position.set(0, 2.48, 0);
      lintel.add(mesh(carve(rbox(3.0, 0.4, 0.66, 0.04), 1, 31), stoneM));
      const rune = mesh(new T.BoxGeometry(0.5, 0.22, 0.04), new T.MeshPhysicalMaterial({ color: 0x8fe6ff, emissive: 0x5fd0ff, emissiveIntensity: 1.6, roughness: 0.1, toneMapped: false }), 0, 0, 0.33);
      lintel.add(rune);
      lintel.add(glow(0x5fd0ff, 1.2, 0.6).translateZ(0.4));
      for (const s of [-1, 1]) {
        const lion = slot(() => R("lion_head", { height: 0.34 }), null);
        lion.position.set(s * 0.95, -0.17, 0.3);
        lintel.add(lion);
      }
      blocks.add(lintel);
    }
    blocks.children.forEach(b => { b.visible = false; b.userData.home = b.position.clone(); });
    g.add(blocks);
    g.userData.rubble = rubble;
    g.userData.blocks = blocks;
    return shadowAll(g);
  }

  // ================================================================== 奇花
  function flower(seed, variant = 0) {
    const r = rng(seed), g = new T.Group(), ph = r() * 6;
    const color = [0xff7ab8, 0xffd25a, 0x9a7aff][Math.floor(r() * 3)];
    let update, gl;
    if (variant % 3 === 1) {
      // 水晶叢：六角柱、尖端、虹彩與透光
      const tint = [0x7ae0ff, 0xff8ad8, 0xa8ff9a][Math.floor(r() * 3)];
      const rock = slot(() => R("boulder_01", { width: 1.1 }), F.createRock(0.5, seed, 0x8a8478));
      rock.position.y = -0.15;
      g.add(rock);
      const cm = new T.MeshPhysicalMaterial({ color: tint, emissive: tint, emissiveIntensity: 0.35, roughness: 0.05, transmission: 0.85, thickness: 0.6, ior: 1.6,
        iridescence: 1, iridescenceIOR: 1.4, clearcoat: 1, flatShading: true, transparent: true, opacity: 0.95 });
      const cluster = new T.Group();
      cluster.position.y = 0.35;
      for (let k = 0; k < 9; k++) {
        const h = k === 0 ? 1.2 : 0.4 + r() * 0.6, rad = k === 0 ? 0.16 : 0.06 + r() * 0.08;
        const c = mesh(lathe([[rad, 0], [rad, h], [0.001, h + rad * 1.8]], 6), cm);
        const a = r() * TAU, tilt = k === 0 ? 0.05 : 0.3 + r() * 0.6;
        c.position.set(Math.cos(a) * (k ? 0.18 : 0), 0, Math.sin(a) * (k ? 0.18 : 0));
        c.rotation.set(Math.sin(a) * tilt, r(), -Math.cos(a) * tilt);
        cluster.add(c);
      }
      g.add(cluster);
      const sp = sparkles({ count: 30, radius: 0.7, height: 1.8, color: tint, size: 0.06, rise: 0.3, seed });
      g.add(sp);
      gl = glow(tint, 2.6, 0.55);
      gl.position.y = 0.9;
      const ll = new T.PointLight(tint, 2.5, 4, 1.8);
      ll.position.y = 1;
      g.add(ll);
      update = t => { cluster.rotation.y = Math.sin(t * 0.3 + ph) * 0.2; gl.material.opacity = 0.45 + Math.sin(t * 2.4 + ph) * 0.15; sp.userData.update(t); };
    } else if (variant % 3 === 2) {
      // 螢光菇
      const tint = [0x6affd0, 0x8ab8ff, 0xffb86a][Math.floor(r() * 3)];
      const capTex = canvasTex(256, 256, (c, w, h) => {
        const css = "#" + new T.Color(tint).multiplyScalar(0.6).getHexString();
        c.fillStyle = css; c.fillRect(0, 0, w, h);
        const rr = rng(seed);
        for (let i = 0; i < 26; i++) { c.fillStyle = "rgba(255,255,240,0.9)"; c.beginPath(); c.arc(rr() * w, rr() * h * 0.7, 4 + rr() * 9, 0, TAU); c.fill(); }
      });
      const caps = new T.Group(), stem = new T.MeshPhysicalMaterial({ color: 0xf0e8d8, roughness: 0.6, sheen: 0.5 });
      [[0, 0, 1], [0.38, 0.18, 0.6], [-0.3, 0.22, 0.5], [0.12, -0.3, 0.42]].forEach(([x, z, k]) => {
        caps.add(mesh(lathe([[0.12 * k, 0], [0.08 * k, 0.2 * k], [0.07 * k, 0.6 * k], [0.09 * k, 0.78 * k], [0.001, 0.8 * k]], 24), stem, x, 0, z));
        caps.add(mesh(new T.TorusGeometry(0.085 * k, 0.015 * k, 8, 24).rotateX(Math.PI / 2), stem, x, 0.55 * k, z));
        const cap = mesh(lathe([[0.001, 0], [0.42 * k, 0], [0.44 * k, 0.04 * k], [0.36 * k, 0.2 * k], [0.2 * k, 0.32 * k], [0.001, 0.36 * k]], 40),
          new T.MeshPhysicalMaterial({ map: capTex, emissive: tint, emissiveMap: capTex, emissiveIntensity: 0.9, roughness: 0.35, clearcoat: 0.6, sheen: 0.4 }), x, 0.74 * k, z);
        caps.add(cap);
        const gill = mesh(new T.CircleGeometry(0.4 * k, 40).rotateX(Math.PI / 2), new T.MeshBasicMaterial({ color: tint, toneMapped: false, side: T.DoubleSide }), x, 0.74 * k + 0.005, z);
        caps.add(gill);
      });
      g.add(caps);
      const spores = sparkles({ count: 40, radius: 0.8, height: 1.6, color: tint, size: 0.05, rise: 0.2, swirl: 0.3, seed });
      g.add(spores);
      gl = glow(tint, 2.4, 0.5);
      gl.position.y = 0.8;
      update = t => { gl.material.opacity = 0.4 + Math.sin(t * 1.6 + ph) * 0.15; caps.scale.y = 1 + Math.sin(t * 2 + ph) * 0.03; spores.userData.update(t); };
    } else {
      // 發光的花：彎莖、葉片、八瓣花冠與發光的花心
      const petalTex = canvasTex(128, 256, (c, w, h) => {
        const css = "#" + new T.Color(color).getHexString();
        c.clearRect(0, 0, w, h);
        c.beginPath(); c.moveTo(w / 2, h); c.bezierCurveTo(-w * 0.2, h * 0.5, w * 0.1, 0, w / 2, 4); c.bezierCurveTo(w * 0.9, 0, w * 1.2, h * 0.5, w / 2, h); c.closePath();
        const gr = c.createLinearGradient(0, h, 0, 0); gr.addColorStop(0, "#fff8e0"); gr.addColorStop(0.35, css); gr.addColorStop(1, css);
        c.fillStyle = gr; c.fill();
        c.strokeStyle = "rgba(255,255,255,0.35)"; c.lineWidth = 2;
        for (let i = -3; i <= 3; i++) { c.beginPath(); c.moveTo(w / 2, h); c.quadraticCurveTo(w / 2 + i * 8, h / 2, w / 2 + i * 12, 20); c.stroke(); }
      });
      const petalM = new T.MeshPhysicalMaterial({ map: petalTex, emissive: color, emissiveMap: petalTex, emissiveIntensity: 0.7, side: T.DoubleSide, alphaTest: 0.4,
        roughness: 0.5, sheen: 1, sheenColor: new T.Color(0xffffff) });
      const stemM = new T.MeshStandardMaterial({ color: 0x3f8a3a, roughness: 0.6 });
      g.add(mesh(tube([[0, 0, 0], [0.05, 0.4, 0.02], [-0.02, 0.8, 0.05], [0, 1.05, 0]], t => 0.04 - t * 0.015, 24, 10), stemM));
      for (const s of [-1, 1]) {
        const leaf = HQ.__boss.featherCard(0.45, 0.16, new T.MeshStandardMaterial({ map: HQ.__boss.featherTex("#3f8a3a", "#4f9a45", "#2f7a2a"), alphaTest: 0.4, side: T.DoubleSide }), 0.3);
        leaf.position.set(0, 0.3 + (s > 0 ? 0.1 : 0), 0);
        leaf.rotation.set(0, s > 0 ? 0 : Math.PI, 0.5);
        g.add(leaf);
      }
      const head = new T.Group();
      head.position.y = 1.05;
      g.add(head);
      for (let ring = 0; ring < 2; ring++) for (let i = 0; i < 8; i++) {
        const p = HQ.__boss.featherCard(0.32 - ring * 0.08, 0.16, petalM, -0.35);
        const piv = new T.Group();
        piv.rotation.y = (i + ring * 0.5) / 8 * TAU;
        p.rotation.z = 0.35 + ring * 0.45;
        piv.add(p);
        head.add(piv);
      }
      head.add(mesh(new T.SphereGeometry(0.08, 24, 18), new T.MeshBasicMaterial({ color: 0xffe9a0, toneMapped: false })));
      for (let k = 0; k < 12; k++) { const a = k / 12 * TAU; head.add(mesh(new T.SphereGeometry(0.012, 8, 6), new T.MeshBasicMaterial({ color: 0xfff4c0, toneMapped: false }), Math.cos(a) * 0.1, 0.06, Math.sin(a) * 0.1)); }
      const pollen = sparkles({ count: 30, radius: 0.6, height: 1.6, color, size: 0.05, rise: 0.25, seed });
      g.add(pollen);
      gl = glow(color, 2.2, 0.55);
      gl.position.y = 1.05;
      update = t => { head.rotation.y = t * 0.4 + ph; head.rotation.z = Math.sin(t * 1.2 + ph) * 0.08; gl.material.opacity = 0.45 + Math.sin(t * 2 + ph) * 0.15; pollen.userData.update(t); };
    }
    g.add(gl);
    shadowAll(g);
    gl.castShadow = false;
    g.userData.update = update;
    return g;
  }

  // ================================================================== 寶箱
  function chest(variant = 0) {
    const g = new T.Group(), v = variant % 3;
    if (v === 2) return null;           // 半埋的寶箱：island.js 本來就用寫實模型
    const stoneM = STONE({ color: 0xa8a090, normal: 1.3 });
    if (v === 0) {
      // 石台上的機關箱：刻紋石台、四顆發光寶石，上面是寫實寶箱
      g.add(mesh(boxUV(displace(rbox(1.7, 0.5, 1.4, 0.05), 0.012, 4, 3), 1.2), stoneM, 0, 0.25, 0));
      g.add(mesh(boxUV(rbox(1.85, 0.12, 1.55, 0.03), 1.2), STONE({ color: 0x8a8070 }), 0, 0.52, 0));
      for (const s of [-1, 1]) for (const z of [-1, 1]) {
        const gem = mesh(new T.OctahedronGeometry(0.08, 0), new T.MeshPhysicalMaterial({ color: 0x6fa8ff, emissive: 0x3a7aff, emissiveIntensity: 1.6, roughness: 0.05, clearcoat: 1, flatShading: true }),
          s * 0.6, 0.3, z * 0.71);
        g.add(gem);
      }
      const gl = glow(0x6fa8ff, 2.4, 0.4);
      gl.position.y = 0.6;
      g.add(gl);
      const fallback = new T.Group(), lidPivot = new T.Group();
      fallback.add(mesh(boxUV(rbox(0.9, 0.5, 0.6, 0.03), 1.4), OLDWOOD({ color: 0x8a5a36 }), 0, 0.25, 0));
      lidPivot.position.set(0, 0.5, -0.3);
      lidPivot.add(mesh(boxUV(rbox(0.94, 0.2, 0.64, 0.03), 1.4), OLDWOOD({ color: 0x7a4a2a }), 0, 0.1, 0.3));
      fallback.add(lidPivot);
      g.userData.lid = lidPivot;
      const real = slot(() => {
        const c = R("treasure_chest", { width: 1.05 }), lid = c && c.getObjectByName("treasure_chest_lid");
        if (!lid) return null;
        lid.rotation.x = g.userData.lid.rotation.x;
        g.userData.lid = lid;
        return c;
      }, fallback);
      real.position.y = 0.58;
      g.add(real);
    } else {
      // 古陶罐：赤陶、黑繪的回紋與海浪、兩耳、蓋子
      const potTex = canvasTex(1024, 512, (c, w, h) => {
        c.fillStyle = "#c0683a"; c.fillRect(0, 0, w, h);
        c.fillStyle = "#1a100a";
        c.fillRect(0, h * 0.18, w, 10); c.fillRect(0, h * 0.32, w, 10); c.fillRect(0, h * 0.62, w, 8); c.fillRect(0, h * 0.78, w, 8);
        c.strokeStyle = "#1a100a"; c.lineWidth = 7;
        for (let x = 0; x < w; x += 48) { c.beginPath(); c.moveTo(x, h * 0.3); c.lineTo(x, h * 0.21); c.lineTo(x + 34, h * 0.21); c.lineTo(x + 34, h * 0.28); c.lineTo(x + 14, h * 0.28); c.lineTo(x + 14, h * 0.25); c.stroke(); }
        for (let x = 0; x < w; x += 64) { c.beginPath(); c.arc(x + 32, h * 0.72, 22, Math.PI, TAU * 0.98); c.stroke(); }
        for (let k = 0; k < 4; k++) {          // 船
          const x = 120 + k * 256, y = h * 0.47;
          c.beginPath(); c.moveTo(x - 60, y); c.quadraticCurveTo(x, y + 30, x + 60, y); c.closePath(); c.fill();
          c.fillRect(x - 2, y - 60, 4, 60);
          c.beginPath(); c.moveTo(x + 2, y - 58); c.lineTo(x + 40, y - 20); c.lineTo(x + 2, y - 10); c.fill();
        }
      });
      const clay = new T.MeshPhysicalMaterial({ map: potTex, roughness: 0.6, clearcoat: 0.25, normalMap: normalFromHeight(256, 256, bumps(200, 2, 6, 3), 1), normalScale: new T.Vector2(0.3, 0.3) });
      g.add(mesh(boxUV(displace(new T.CylinderGeometry(0.9, 1.0, 0.2, 40), 0.02, 3, 2), 1), stoneM, 0, 0.1, 0));
      const pts = [[0.001, 0.2], [0.22, 0.2], [0.28, 0.3], [0.5, 0.55], [0.58, 0.8], [0.55, 1.0], [0.42, 1.18], [0.27, 1.3], [0.25, 1.42], [0.3, 1.47], [0.28, 1.5], [0.22, 1.48]];
      g.add(mesh(lathe(pts, 64), clay));
      for (const s of [-1, 1]) g.add(mesh(tube([[s * 0.3, 1.38, 0], [s * 0.52, 1.36, 0], [s * 0.56, 1.15, 0], [s * 0.5, 1.0, 0]], 0.04, 20, 10), clay));
      const lidPivot = new T.Group();
      lidPivot.position.set(0, 1.49, -0.28);
      lidPivot.add(mesh(lathe([[0.001, 0.1], [0.12, 0.08], [0.26, 0.03], [0.3, 0], [0.24, -0.04], [0.001, -0.04]], 40), clay, 0, 0, 0.28));
      lidPivot.add(mesh(new T.SphereGeometry(0.06, 20, 14), GOLD(), 0, 0.14, 0.28));
      g.add(lidPivot);
      g.userData.lid = lidPivot;
    }
    return shadowAll(g);
  }

  // ================================================================== 關卡城門
  const GATE_TINT = { 木門: 0x9a6a40, 吊橋: 0x7a5232, 石階: 0x8a8070, 雲梯: 0xc8d8e8 };
  function gate(zone) {
    const g = new T.Group(), brick = BRICK({ color: 0xc8b8a4, normal: 1.3 }), stone = STONE({ color: 0xb0a898 });
    const tint = GATE_TINT[zone.gate] ?? 0x9a6a40;
    const flames = [];
    for (const s of [-1, 1]) {
      const tw = new T.CylinderGeometry(0.62, 0.72, 3.6, 40, 1);
      uvScale(tw, 3, 2.4);
      g.add(mesh(tw, brick, s * 3.1, 1.8, 0));
      const top = new T.CylinderGeometry(0.78, 0.7, 0.3, 40);
      uvScale(top, 3, 0.3);
      g.add(mesh(top, stone, s * 3.1, 3.72, 0));
      for (let k = 0; k < 8; k++) {
        const a = k / 8 * TAU;
        g.add(mesh(boxUV(rbox(0.26, 0.3, 0.2, 0.02), 2), stone, s * 3.1 + Math.cos(a) * 0.66, 4.02, Math.sin(a) * 0.66).rotateY(-a));
      }
      const slit = mesh(new T.BoxGeometry(0.07, 0.5, 0.1), std(0x0a0808, { roughness: 1 }), s * 3.1, 2.6, 0.66);
      g.add(slit);
      // 火把
      const torch = new T.Group();
      torch.position.set(s * 2.45, 2.1, 0.45);
      torch.add(mesh(new T.CylinderGeometry(0.035, 0.025, 0.45, 10), OLDWOOD({ color: 0x5a3e2a }), 0, 0, 0));
      torch.add(mesh(new T.CylinderGeometry(0.06, 0.04, 0.1, 12), DARKIRON(), 0, 0.22, 0));
      const fl = HQ.flame(0.05, 0xff9a3c);
      fl.position.y = 0.36;
      torch.add(fl);
      const fire = sparkles({ count: 16, radius: 0.06, height: 0.45, color: 0xff8a2a, size: 0.08, rise: 0.8, swirl: 1, seed: s + 3, funnel: true });
      fire.position.y = 0.28;
      torch.add(fire);
      g.add(torch);
      flames.push(fl, fire);
    }
    // 拱門
    const arch = new T.Shape();
    arch.moveTo(-3.0, 3.0); arch.lineTo(3.0, 3.0); arch.lineTo(3.0, 3.75); arch.lineTo(-3.0, 3.75); arch.lineTo(-3.0, 3.0);
    const hole = new T.Path();
    hole.moveTo(-2.6, 3.0); hole.lineTo(2.6, 3.0); hole.lineTo(2.6, 3.05); hole.quadraticCurveTo(0, 3.5, -2.6, 3.05); hole.lineTo(-2.6, 3.0);
    const archGeo = new T.ExtrudeGeometry(arch, { depth: 0.6, bevelEnabled: true, bevelThickness: 0.04, bevelSize: 0.04, bevelSegments: 2 });
    archGeo.translate(0, 0, -0.3);
    boxUV(archGeo, 0.8);
    g.add(mesh(archGeo, brick));
    g.add(mesh(boxUV(rbox(6.4, 0.18, 0.75, 0.03), 1), stone, 0, 3.84, 0));
    const keystone = mesh(boxUV(rbox(0.5, 0.7, 0.7, 0.04), 1.4), stone, 0, 3.4, 0.05);
    g.add(keystone);
    // 兩扇大木門：直木板、鐵帶、鉚釘、門環
    const doors = [];
    const wood = OLDWOOD({ color: tint, normal: 1.2 }), iron = DARKIRON();
    for (const s of [-1, 1]) {
      const pivot = new T.Group();
      pivot.position.set(s * 2.6, 0, 0);
      const d = new T.Group();
      d.position.x = -s * 1.3;
      for (let k = 0; k < 8; k++) {
        const pl = mesh(HQ.uvShift(boxUV(rbox(0.32, 2.8, 0.16, 0.02), 0.9), k * 0.37, 0), wood, -1.12 + k * 0.32, 1.42, 0);
        d.add(pl);
      }
      for (const y of [0.45, 1.42, 2.4]) {
        d.add(mesh(new T.BoxGeometry(2.55, 0.12, 0.04), iron, 0, y, 0.1));
        for (let k = 0; k < 9; k++) d.add(mesh(new T.SphereGeometry(0.03, 10, 8), iron, -1.2 + k * 0.3, y, 0.13));
      }
      const ring = mesh(new T.TorusGeometry(0.12, 0.02, 10, 28), HQ.BRASS ? HQ.BRASS() : GOLD(), -s * 0.95, 1.25, 0.15);
      d.add(ring);
      pivot.add(d);
      g.add(pivot);
      doors.push({ pivot, s });
    }
    // 中央的旗幟
    const bannerTex = canvasTex(256, 384, (c, w, h) => {
      c.fillStyle = "#1f3a6a"; c.fillRect(0, 0, w, h);
      c.strokeStyle = "#e9c46a"; c.lineWidth = 10; c.strokeRect(10, 10, w - 20, h - 20);
      c.fillStyle = "#f6efe0"; c.font = "bold 120px serif"; c.textAlign = "center"; c.textBaseline = "middle";
      c.fillText(String((zone.index ?? 0) + 1), w / 2, h * 0.45);
    });
    for (const s of [-1, 1]) {
      const b = cloth(0.7, 1.4, clothMat({ map: bannerTex, rep: 5 }), { hang: true, amp: 0.06, sx: 8, sy: 16 });
      b.position.set(s * 3.1, 3.4, 0.75);
      g.add(b);
      flames.push(b);
    }
    shadowAll(g);
    let target = 0, now = 0;
    g.userData.update = t => {
      now += (target - now) * 0.05;
      doors.forEach(d => { d.pivot.rotation.y = d.s * now * 1.6; });
      flames.forEach(f => f.userData.update && f.userData.update(t));
    };
    return { obj: g, open(animate) { target = 1; if (!animate) now = 1; } };
  }


  // ================================================================== 島上小物：火盆、蘆葦、睡蓮
  /** 登島處的鐵火盆：三腳架＋鑄鐵盆＋炭。userData.flame 是點燃時要顯示的火焰群組。 */
  function brazier() {
    const g = new T.Group(), iron = DARKIRON(), stone = STONE({ color: 0x8a8078, normal: 1.2 });
    g.add(mesh(rbox(0.8, 0.14, 0.8, 0.03), stone, 0, 0.07, 0));
    for (let k = 0; k < 3; k++) {
      const a = (k / 3) * TAU, c = Math.cos(a), sn = Math.sin(a);
      g.add(mesh(tube([[c * 0.3, 0.12, sn * 0.3], [c * 0.2, 0.5, sn * 0.2], [c * 0.16, 0.8, sn * 0.16], [c * 0.3, 0.95, sn * 0.3]], 0.028, 24, 8), iron));
      g.add(mesh(new T.SphereGeometry(0.045, 12, 10), iron, c * 0.3, 0.14, sn * 0.3));
    }
    const ring = mesh(new T.TorusGeometry(0.17, 0.02, 8, 32), iron, 0, 0.62, 0);
    ring.rotation.x = Math.PI / 2;
    g.add(ring);
    g.add(mesh(lathe([[0.001, 0.88], [0.18, 0.9], [0.34, 0.98], [0.44, 1.1], [0.46, 1.14], [0.43, 1.14], [0.33, 1.03], [0.001, 1.0]], 48), iron));
    const ember = new T.MeshStandardMaterial({ color: 0x1a1210, roughness: 0.9, emissive: 0xff4a10, emissiveIntensity: 0.0 });
    const coals = new T.Group();
    const r = rng(7);
    for (let k = 0; k < 14; k++) {
      const a = r() * TAU, d = r() * 0.3, geo = new T.IcosahedronGeometry(0.05 + r() * 0.04, 1);
      displace(geo, 0.015, 3, k);
      coals.add(mesh(geo, ember, Math.cos(a) * d, 1.06 + r() * 0.04, Math.sin(a) * d));
    }
    g.add(coals);
    const flame = new T.Group();
    const f1 = HQ.flame(0.085, 0xff8a2a); f1.position.y = 1.16; flame.add(f1);
    const f2 = HQ.flame(0.06, 0xffb050); f2.position.set(0.13, 1.13, 0.05); flame.add(f2);
    const f3 = HQ.flame(0.055, 0xff7020); f3.position.set(-0.11, 1.13, -0.07); flame.add(f3);
    const light = new T.PointLight(0xff8a3a, 6, 7, 1.8);
    light.position.y = 1.5;
    flame.add(light);
    const smoke = sparkles({ count: 18, radius: 0.18, height: 1.2, color: 0xffc070, size: 0.05, rise: 0.8, swirl: 0.4, seed: 3 });
    smoke.position.y = 1.15;
    flame.add(smoke);
    flame.visible = false;
    g.add(flame);
    shadowAll(g);
    flame.traverse(o => { o.castShadow = false; });
    g.userData.flame = flame;
    g.userData.update = t => {
      ember.emissiveIntensity = flame.visible ? 1.2 + Math.sin(t * 5) * 0.3 : 0;
      if (!flame.visible) return;
      f1.userData.update(t); f2.userData.update(t + 1); f3.userData.update(t + 2);
      smoke.userData.update(t);
      light.intensity = 5 + Math.sin(t * 11) * 0.8 + Math.sin(t * 7.3) * 0.6;
    };
    return g;
  }

  /** 一叢蘆葦／香蒲：細長彎曲的葉片＋幾根褐色的香蒲穗，會隨風擺。 */
  const _reedMat = {};
  function reeds(seed = 1, height = 0.7) {
    const r = rng(seed * 13 + 1), g = new T.Group();
    const leaf = _reedMat.leaf || (_reedMat.leaf = new T.MeshStandardMaterial({ color: 0x5f8a3a, roughness: 0.7, side: T.DoubleSide, vertexColors: true }));
    const head = _reedMat.head || (_reedMat.head = new T.MeshStandardMaterial({ color: 0x5a3a20, roughness: 0.95 }));
    const stem = _reedMat.stem || (_reedMat.stem = new T.MeshStandardMaterial({ color: 0x6a7a3a, roughness: 0.8 }));
    const blades = [];
    for (let k = 0; k < 16; k++) {
      const a = r() * TAU, h = height * (0.6 + r() * 0.6), bend = 0.1 + r() * 0.35, w = 0.025 + r() * 0.015;
      const geo = new T.PlaneGeometry(w, h, 1, 8);
      geo.translate(0, h / 2, 0);
      const pa = geo.attributes.position, col = [];
      for (let i = 0; i < pa.count; i++) {
        const y = pa.getY(i), t = y / h;
        pa.setX(i, pa.getX(i) * (1 - t * 0.85));
        pa.setZ(i, bend * t * t * h);
        const c = new T.Color(0x3a5a22).lerp(new T.Color(0xa8b860), t * 0.8);
        col.push(c.r, c.g, c.b);
      }
      geo.setAttribute("color", new T.Float32BufferAttribute(col, 3));
      geo.computeVertexNormals();
      const b = new T.Mesh(geo, leaf);
      b.position.set(Math.cos(a) * r() * 0.12, 0, Math.sin(a) * r() * 0.12);
      b.rotation.y = a;
      g.add(b);
      blades.push([b, r() * 6]);
    }
    for (let k = 0; k < 3; k++) {
      const h = height * (1.0 + r() * 0.4), x = (r() - 0.5) * 0.15, z = (r() - 0.5) * 0.15;
      g.add(mesh(new T.CylinderGeometry(0.006, 0.01, h, 6), stem, x, h / 2, z));
      g.add(mesh(new T.CapsuleGeometry(0.022, 0.12, 4, 10), head, x, h - 0.08, z));
    }
    g.userData.update = t => { for (const [b, ph] of blades) b.rotation.x = Math.sin(t * 1.7 + ph) * 0.06; };
    return g;
  }

  /** 睡蓮葉：有缺口、有葉脈的圓葉，偶爾開一朵花。 */
  function lilyPad(seed = 1, radius = 0.28) {
    const r = rng(seed * 7 + 3), g = new T.Group();
    const tex = canvasTex(128, 128, (c, w, h) => {
      const grd = c.createRadialGradient(w / 2, h / 2, 2, w / 2, h / 2, w / 2);
      grd.addColorStop(0, "#4f7f38"); grd.addColorStop(1, "#2c5a26");
      c.fillStyle = grd; c.fillRect(0, 0, w, h);
      c.strokeStyle = "rgba(200,230,150,0.45)"; c.lineWidth = 1.2;
      for (let k = 0; k < 14; k++) { const a = (k / 14) * TAU; c.beginPath(); c.moveTo(w / 2, h / 2); c.lineTo(w / 2 + Math.cos(a) * w / 2, h / 2 + Math.sin(a) * h / 2); c.stroke(); }
    }, true);
    const notch = 0.35;
    const geo = new T.CircleGeometry(radius, 40, notch / 2, TAU - notch);
    geo.rotateX(-Math.PI / 2);
    const pa = geo.attributes.position;
    for (let i = 0; i < pa.count; i++) { const x = pa.getX(i), z = pa.getZ(i), d = Math.hypot(x, z) / radius; pa.setY(i, d * d * 0.02); }
    geo.computeVertexNormals();
    g.add(new T.Mesh(geo, new T.MeshPhysicalMaterial({ map: tex, roughness: 0.35, clearcoat: 0.8, clearcoatRoughness: 0.2, side: T.DoubleSide })));
    if (r() < 0.5) {
      const petal = new T.MeshPhysicalMaterial({ color: r() < 0.5 ? 0xffd6e8 : 0xfff6f0, roughness: 0.5, sheen: 1, side: T.DoubleSide });
      const fl = new T.Group();
      for (let ring = 0; ring < 2; ring++) for (let k = 0; k < 8; k++) {
        const pg = new T.SphereGeometry(0.05, 10, 8, 0, Math.PI, 0, Math.PI);
        pg.scale(0.6, 1, 0.25);
        const p = new T.Mesh(pg, petal);
        const a = (k / 8) * TAU + ring * 0.4;
        p.position.set(Math.cos(a) * 0.03, 0.03, Math.sin(a) * 0.03);
        p.rotation.set(0, -a + Math.PI / 2, 0);
        p.rotateX(-(0.5 + ring * 0.5));
        fl.add(p);
      }
      fl.add(mesh(new T.SphereGeometry(0.018, 10, 8), std(0xf0c030, { emissive: 0x806000, emissiveIntensity: 0.3 }), 0, 0.04, 0));
      fl.position.set(radius * 0.2, 0.01, -radius * 0.15);
      g.add(fl);
    }
    g.rotation.y = r() * TAU;
    return g;
  }

  Object.assign(HQ, { brazier, reeds, lilyPad });


  // ================================================================== 港口小物：營火、柴堆
  const _endGrain = () => _reedMat.grain || (_reedMat.grain = canvasTex(128, 128, (c, w, h) => {
    c.fillStyle = "#c8a070"; c.fillRect(0, 0, w, h);
    for (let k = 14; k > 0; k--) { c.strokeStyle = k % 2 ? "rgba(120,80,40,0.55)" : "rgba(160,110,60,0.35)"; c.lineWidth = 2.5; c.beginPath(); c.arc(w / 2 + k * 0.4, h / 2, k * 4.3, 0, TAU); c.stroke(); }
    c.strokeStyle = "#4a3018"; c.lineWidth = 6; c.beginPath(); c.arc(w / 2, h / 2, 60, 0, TAU); c.stroke();
  }, true));
  function log(len, rad, seed, bark) {
    const g = new T.Group();
    g.add(mesh(displace(new T.CylinderGeometry(rad, rad * 1.05, len, 16, 4, true), rad * 0.12, 6, seed), bark));
    const capM = new T.MeshStandardMaterial({ map: _endGrain(), roughness: 0.85 });
    for (const s of [-1, 1]) { const c = mesh(new T.CircleGeometry(rad * 1.02, 20), capM, 0, s * len / 2, 0); c.rotation.x = s * -Math.PI / 2; g.add(c); }
    return g;
  }
  const _stoneN = () => _reedMat.stoneN || (_reedMat.stoneN = normalFromHeight(128, 128, bumps(120, 2, 8, 11), 2));
  /** 營火：一圈石頭、交叉的木柴、炭火與火焰（會閃）。o.lit === false 時不點火。 */
  function campfire(o = {}) {
    const g = new T.Group(), r = rng(o.seed ?? 5), stone = new T.MeshStandardMaterial({ color: 0x6e6a64, roughness: 0.95, normalMap: _stoneN(), normalScale: new T.Vector2(1.2, 1.2) });
    const bark = pbr("palm_tree_bark", { color: 0x6a4a30, normal: 1.2 });
    for (let k = 0; k < 10; k++) {
      const a = (k / 10) * TAU + r() * 0.2, geo = new T.IcosahedronGeometry(0.07 + r() * 0.03, 2);
      displace(geo, 0.02, 3, k);
      const st = mesh(geo, stone, Math.cos(a) * 0.3, 0.04, Math.sin(a) * 0.3);
      st.scale.set(1.2, 0.75, 1);
      st.rotation.y = a;
      g.add(st);
    }
    for (let k = 0; k < 5; k++) {
      const a = (k / 5) * TAU, l = log(0.42, 0.032, k, bark);
      l.position.set(Math.cos(a) * 0.08, 0.1, Math.sin(a) * 0.08);
      l.rotation.set(0, -a, 0);
      l.rotateZ(Math.PI / 2 - 0.55);
      g.add(l);
    }
    const ember = new T.MeshStandardMaterial({ color: 0x1a1210, roughness: 0.9, emissive: 0xff4a10, emissiveIntensity: 1.4 });
    for (let k = 0; k < 12; k++) { const a = r() * TAU, d = r() * 0.15; g.add(mesh(new T.IcosahedronGeometry(0.02 + r() * 0.02, 1), ember, Math.cos(a) * d, 0.02, Math.sin(a) * d)); }
    const fl = [HQ.flame(0.06, 0xff8a2a), HQ.flame(0.045, 0xffb050), HQ.flame(0.04, 0xff7020)];
    fl[0].position.set(0, 0.16, 0); fl[1].position.set(0.06, 0.13, 0.03); fl[2].position.set(-0.05, 0.13, -0.04);
    const light = new T.PointLight(0xff8a3a, 4, 6, 1.8);
    light.position.y = 0.4;
    const sparks = sparkles({ count: 14, radius: 0.12, height: 0.9, color: 0xffb060, size: 0.035, rise: 0.9, swirl: 0.5, seed: 9 });
    sparks.position.y = 0.15;
    if (o.lit !== false) { fl.forEach(f => g.add(f)); g.add(light, sparks); }
    shadowAll(g);
    g.traverse(x => { if (x.isPointLight || fl.includes(x)) x.castShadow = false; });
    g.userData.update = t => {
      if (o.lit === false) return;
      fl.forEach((f, i) => f.userData.update(t + i));
      sparks.userData.update(t);
      ember.emissiveIntensity = 1.2 + Math.sin(t * 6) * 0.3;
      light.intensity = 3.5 + Math.sin(t * 11) * 0.6 + Math.sin(t * 7.3) * 0.5;
    };
    return g;
  }
  /** 柴堆：3-2-1 疊起來的原木，看得到年輪。 */
  function logStack(o = {}) {
    const g = new T.Group(), r = rng(o.seed ?? 3), bark = pbr("palm_tree_bark", { color: 0x7a5a3a, normal: 1.2 }), rad = 0.07;
    [3, 2, 1].forEach((n, row) => {
      for (let k = 0; k < n; k++) {
        const l = log(0.7 + r() * 0.12, rad * (0.9 + r() * 0.2), row * 3 + k, bark);
        l.rotation.x = Math.PI / 2;
        l.position.set((k - (n - 1) / 2) * rad * 2.05, rad + row * rad * 1.75, (r() - 0.5) * 0.06);
        g.add(l);
      }
    });
    shadowAll(g);
    return g;
  }
  Object.assign(HQ, { campfire, logStack });

  Object.assign(HQ, { villager, house, scholar, monster, ruin, flower, chest, gate });

  HQ.__boss = { finishBoss, runeCircle, lightPillar, seg, joint, bumps, glowEye, featherTex, featherCard };
  Object.assign(HQ, { boss, bossCrab: crab, bossOwl: owl, bossStatue: statue, bossWolf: wolf, bossGuardian: guardian });
})(window);
