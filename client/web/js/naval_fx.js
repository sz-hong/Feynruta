/* 海上砲戰的特效（specs/naval.md §8）：砲口火光與硝煙、砲彈與煙跡、命中的火球、木屑、水花、船上起火。
 *
 * APP.createNavalFx(scene) → {
 *   muzzle(origin, dir, opts)        砲口火光、硝煙、火星
 *   ball(from, to, opts, onHit)      砲彈弧線（拖著煙跡），落點呼叫 onHit()
 *   impact(at, away, opts)           命中：火球、黑煙、木屑、水花、閃光
 *   blast(at, opts)                  炸膛：甲板上的爆炸
 *   repair(at)                       修船：木板與綠色光點
 *   burn(at, intensity)              船上持續的火與煙（每一幀呼叫，intensity 0–1）
 *   update(dt)                       每一幀
 *   clear()                          移除全部
 * }
 * 粒子都是 Sprite／小方塊，數量有上限；閃光用兩盞重複使用的點光源（不新增光源，避免材質重新編譯）。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const T = window.THREE;
  const MAX_PARTS = 420, G = 9.8, WIND = { x: 0.6, z: 0.25 };

  let smokeTex = null, fireTex = null;
  function radial(stops) {
    const c = document.createElement("canvas");
    c.width = c.height = 64;
    const g = c.getContext("2d"), grd = g.createRadialGradient(32, 32, 0, 32, 32, 32);
    stops.forEach(([k, col]) => grd.addColorStop(k, col));
    g.fillStyle = grd;
    g.fillRect(0, 0, 64, 64);
    const tex = new T.CanvasTexture(c);
    if ("colorSpace" in tex) tex.colorSpace = T.SRGBColorSpace;
    return tex;
  }
  function textures() {
    if (smokeTex) return;
    // 煙：邊緣柔和、中間不透明的灰白圓；火：中心白熱、外圈橘紅
    smokeTex = radial([[0, "rgba(255,255,255,0.95)"], [0.45, "rgba(255,255,255,0.55)"], [1, "rgba(255,255,255,0)"]]);
    fireTex = radial([[0, "rgba(255,255,240,1)"], [0.25, "rgba(255,220,120,0.95)"], [0.6, "rgba(255,110,30,0.5)"], [1, "rgba(255,60,0,0)"]]);
  }

  APP.createNavalFx = function (scene) {
    textures();
    const parts = [], balls = [], rings = [];
    const lights = [0, 1].map(() => {
      const l = new T.PointLight(0xffa040, 0, 40, 2);
      l.position.set(0, -50, 0);
      scene.add(l);
      return { light: l, t: 0, life: 1, peak: 0 };
    });
    const debrisGeo = new T.BoxGeometry(0.22, 0.08, 0.6);
    const woodMats = [0x6e4a2a, 0x8a5c33, 0x4a3220].map(c => new T.MeshStandardMaterial({ color: c, roughness: 0.9, flatShading: true }));
    const ringGeo = new T.RingGeometry(0.7, 1, 32);
    const ballGeo = new T.SphereGeometry(1, 12, 10);
    const ballMat = new T.MeshStandardMaterial({ color: 0x18181a, metalness: 0.6, roughness: 0.35 });
    const rnd = (a, b) => a + Math.random() * (b - a);

    // ---------------------------------------------------------------- 粒子
    function sprite(o) {
      if (parts.length >= MAX_PARTS) {          // 太多時先丟掉最舊的
        const old = parts.shift();
        kill(old);
      }
      const add = o.additive;
      const m = new T.SpriteMaterial({ map: add ? fireTex : smokeTex, color: o.color, transparent: true, depthWrite: false,
                                       opacity: o.opacity ?? 1, blending: add ? T.AdditiveBlending : T.NormalBlending });
      const s = new T.Sprite(m);
      s.position.set(o.x, o.y, o.z);
      s.scale.setScalar(o.size0);
      s.material.rotation = Math.random() * Math.PI * 2;
      scene.add(s);
      const p = Object.assign({ obj: s, t: 0, vx: 0, vy: 0, vz: 0, drag: 1.5, grav: 0, rise: 0, spin: rnd(-0.6, 0.6),
                                fadeIn: 0.05, opacity: 1, wind: 0 }, o);
      parts.push(p);
      return p;
    }
    function kill(p) {
      scene.remove(p.obj);
      if (p.obj.material && p.obj.isSprite) p.obj.material.dispose();
    }
    function debris(at, n, power) {
      for (let i = 0; i < n; i++) {
        const m = new T.Mesh(debrisGeo, woodMats[i % woodMats.length]);
        const sc = rnd(0.5, 1.4);
        m.scale.set(sc, sc, sc * rnd(0.6, 1.5));
        m.position.set(at.x, at.y, at.z);
        m.rotation.set(rnd(0, 6), rnd(0, 6), rnd(0, 6));
        scene.add(m);
        const a = rnd(0, Math.PI * 2), out = rnd(2, 6) * power;
        parts.push({ obj: m, mesh: true, t: 0, life: 4, vx: Math.cos(a) * out + (at.ax || 0) * out, vy: rnd(4, 9) * power,
                     vz: Math.sin(a) * out + (at.az || 0) * out, drag: 0.2, grav: G, spinV: [rnd(-9, 9), rnd(-9, 9), rnd(-9, 9)], splash: true });
      }
    }
    function flash(at, color, peak, life) {
      const l = lights.find(x => x.t >= x.life) || lights[0];
      l.light.color.setHex(color);
      l.light.position.set(at.x, at.y + 1, at.z);
      l.t = 0; l.life = life; l.peak = peak;
    }
    function ring(at, size, life) {
      const m = new T.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.7, depthWrite: false, side: T.DoubleSide });
      const r = new T.Mesh(ringGeo, m);
      r.rotation.x = -Math.PI / 2;
      r.position.set(at.x, 0.12, at.z);
      r.scale.setScalar(0.3);
      scene.add(r);
      rings.push({ obj: r, t: 0, life, size });
    }
    function splash(at, power) {
      ring(at, 3.5 * power, 1.4);
      for (let i = 0; i < 14 * power; i++) {
        const a = rnd(0, Math.PI * 2), out = rnd(0.5, 2.2);
        sprite({ x: at.x, y: 0.2, z: at.z, color: 0xf2f8ff, size0: rnd(0.4, 0.8), size1: rnd(0.9, 1.6), life: rnd(0.8, 1.3),
                 vx: Math.cos(a) * out, vy: rnd(4, 8) * power, vz: Math.sin(a) * out, grav: G, drag: 0.4, opacity: 0.9 });
      }
      for (let i = 0; i < 4; i++) {
        sprite({ x: at.x + rnd(-0.6, 0.6), y: 0.3, z: at.z + rnd(-0.6, 0.6), color: 0xe8f2ff, size0: 1.2, size1: 3.2, life: 1.6,
                 vy: 0.6, drag: 1, opacity: 0.45, wind: 0.5 });
      }
    }
    function smokePuff(at, o) {
      return sprite(Object.assign({ x: at.x, y: at.y, z: at.z, color: 0x9a948c, size0: 1.2, size1: 5, life: rnd(2.2, 3.4),
                                    vx: rnd(-0.5, 0.5), vy: rnd(0.6, 1.4), vz: rnd(-0.5, 0.5), drag: 1.2, opacity: 0.75, wind: 1 }, o));
    }

    // ---------------------------------------------------------------- 開火
    function muzzle(at, dir, o = {}) {
      const k = o.volley ? 1.3 : 1;
      flash(at, 0xffb050, 9 * k, 0.22);
      sprite({ x: at.x + dir.x * 0.6, y: at.y, z: at.z + dir.z * 0.6, additive: true, color: 0xffe0a0, size0: 1.6 * k, size1: 3.4 * k, life: 0.14, opacity: 1, fadeIn: 0 });
      sprite({ x: at.x + dir.x * 1.6, y: at.y, z: at.z + dir.z * 1.6, additive: true, color: 0xff8a30, size0: 1.0 * k, size1: 2.6 * k, life: 0.2, opacity: 0.9, fadeIn: 0,
               vx: dir.x * 8, vz: dir.z * 8, drag: 6 });
      for (let i = 0; i < 7; i++) {                 // 往外噴的硝煙，之後隨風飄散
        const sp = rnd(3, 9);
        smokePuff({ x: at.x + dir.x * 0.8, y: at.y + rnd(-0.1, 0.3), z: at.z + dir.z * 0.8 }, {
          color: i % 2 ? 0xd8d4cc : 0xb8b2a8, size0: rnd(0.8, 1.4) * k, size1: rnd(3.5, 6) * k, life: rnd(2.5, 4),
          vx: dir.x * sp + rnd(-0.6, 0.6), vy: rnd(0.2, 1.2), vz: dir.z * sp + rnd(-0.6, 0.6), drag: 2.4, opacity: 0.8 });
      }
      for (let i = 0; i < 10; i++) {
        const sp = rnd(6, 14);
        sprite({ x: at.x, y: at.y, z: at.z, additive: true, color: 0xffc060, size0: 0.18, size1: 0.05, life: rnd(0.3, 0.7), fadeIn: 0,
                 vx: dir.x * sp + rnd(-2, 2), vy: rnd(0, 3), vz: dir.z * sp + rnd(-2, 2), grav: G * 0.6, drag: 0.6 });
      }
    }

    function ball(from, to, o, onHit) {
      const m = new T.Mesh(ballGeo, ballMat);
      m.scale.setScalar(o.volley ? 0.34 : 0.26);
      m.position.set(from.x, from.y, from.z);
      scene.add(m);
      const d = Math.hypot(to.x - from.x, to.z - from.z);
      balls.push({ obj: m, from, to, t: 0, dur: 0.45 + d / 34, h: 1.2 + d * 0.12, onHit, trail: 0 });
    }

    // ---------------------------------------------------------------- 命中、炸膛、修船
    function impact(at, away, o = {}) {
      const k = o.volley ? 1.4 : 1 + Math.min(2, (o.amount || 1) - 1) * 0.2;
      flash(at, 0xff7a30, 14 * k, 0.4);
      for (let i = 0; i < 9; i++) {                 // 火球
        sprite({ x: at.x + rnd(-0.4, 0.4), y: at.y + rnd(-0.2, 0.4), z: at.z + rnd(-0.4, 0.4), additive: true,
                 color: i < 3 ? 0xfff0c0 : 0xff8a2a, size0: rnd(0.8, 1.4) * k, size1: rnd(2.8, 4.2) * k, life: rnd(0.35, 0.6), fadeIn: 0,
                 vx: rnd(-2, 2) + away.x * 2, vy: rnd(1, 3), vz: rnd(-2, 2) + away.z * 2, drag: 3 });
      }
      for (let i = 0; i < 9; i++) {                 // 黑煙往上竄
        smokePuff({ x: at.x + rnd(-0.5, 0.5), y: at.y + rnd(0, 0.6), z: at.z + rnd(-0.5, 0.5) }, {
          color: i % 3 ? 0x2e2a28 : 0x4a4440, size0: rnd(1, 1.6) * k, size1: rnd(4.5, 7) * k, life: rnd(2.8, 4.2),
          vx: rnd(-1, 1) + away.x, vy: rnd(1.5, 3.2), vz: rnd(-1, 1) + away.z, drag: 1.1, opacity: 0.85, delay: rnd(0, 0.15) });
      }
      for (let i = 0; i < 18; i++) {                // 火星
        const a = rnd(0, Math.PI * 2), sp = rnd(4, 12);
        sprite({ x: at.x, y: at.y, z: at.z, additive: true, color: 0xffb040, size0: 0.2, size1: 0.04, life: rnd(0.5, 1.1), fadeIn: 0,
                 vx: Math.cos(a) * sp, vy: rnd(2, 9), vz: Math.sin(a) * sp, grav: G, drag: 0.4 });
      }
      debris({ x: at.x, y: at.y, z: at.z, ax: away.x * 0.4, az: away.z * 0.4 }, Math.round(8 * k), k);
      splash({ x: at.x + away.x * 1.2, z: at.z + away.z * 1.2 }, 0.8 * k);
    }

    function blast(at, o = {}) {
      const k = o.amount ? 0.9 + o.amount * 0.15 : 0.6;
      flash(at, 0xff6a20, 11 * k, 0.35);
      for (let i = 0; i < 7; i++) {
        sprite({ x: at.x + rnd(-0.3, 0.3), y: at.y, z: at.z + rnd(-0.3, 0.3), additive: true, color: i < 2 ? 0xfff0c0 : 0xff7a20,
                 size0: rnd(0.8, 1.2) * k, size1: rnd(2.4, 3.6) * k, life: rnd(0.3, 0.5), fadeIn: 0, vy: rnd(1, 3), drag: 3 });
      }
      for (let i = 0; i < 10; i++) {
        smokePuff({ x: at.x + rnd(-0.4, 0.4), y: at.y + 0.3, z: at.z + rnd(-0.4, 0.4) }, {
          color: 0x1e1c1b, size0: rnd(1, 1.5) * k, size1: rnd(4, 6.5) * k, life: rnd(3, 4.5), vy: rnd(1.6, 3.4), opacity: 0.9, delay: rnd(0, 0.2) });
      }
      if (o.amount) debris(at, Math.round(4 + o.amount * 2), k);
    }

    function repair(at) {
      for (let i = 0; i < 6; i++) {                 // 新木板從上面落到甲板（往回收）
        sprite({ x: at.x + rnd(-1.5, 1.5), y: at.y + rnd(0.5, 2), z: at.z + rnd(-1.5, 1.5), additive: true, color: 0x8affb4,
                 size0: 0.5, size1: 1.4, life: 1.2, vy: rnd(0.5, 1.5), drag: 1 });
      }
      for (let i = 0; i < 4; i++) {
        smokePuff({ x: at.x + rnd(-1, 1), y: at.y, z: at.z + rnd(-1, 1) }, { color: 0xe8e4dc, size0: 0.6, size1: 2.4, life: 1.6, opacity: 0.5 });
      }
    }

    // ---------------------------------------------------------------- 船上起火（受損越重越大）
    function burn(at, intensity, dt) {
      if (intensity <= 0) return;
      at._acc = (at._acc || 0) + dt * (4 + intensity * 14);
      while (at._acc >= 1) {
        at._acc -= 1;
        const fire = intensity > 0.45 && Math.random() < 0.55;
        if (fire) {
          sprite({ x: at.x + rnd(-0.9, 0.9), y: at.y + rnd(0, 0.4), z: at.z + rnd(-0.9, 0.9), additive: true, color: Math.random() < 0.5 ? 0xff9a3a : 0xffc860,
                   size0: rnd(0.6, 1.1), size1: rnd(0.2, 0.5), life: rnd(0.45, 0.8), vy: rnd(1.5, 2.8), drag: 0.6, fadeIn: 0.05, opacity: 0.95 });
        } else {
          smokePuff({ x: at.x + rnd(-0.7, 0.7), y: at.y + 0.6, z: at.z + rnd(-0.7, 0.7) }, {
            color: intensity > 0.45 ? 0x2a2725 : 0x5a5652, size0: rnd(0.8, 1.3), size1: rnd(3.5, 5.5), life: rnd(2.5, 3.8),
            vy: rnd(1.2, 2.4), opacity: 0.55 + intensity * 0.3 });
        }
      }
    }

    // ---------------------------------------------------------------- 每一幀
    function update(dt) {
      for (let i = balls.length - 1; i >= 0; i--) {
        const b = balls[i];
        b.t += dt;
        const k = Math.min(1, b.t / b.dur);
        const x = b.from.x + (b.to.x - b.from.x) * k, z = b.from.z + (b.to.z - b.from.z) * k;
        const y = b.from.y + (b.to.y - b.from.y) * k + 4 * b.h * k * (1 - k);
        b.obj.position.set(x, y, z);
        b.trail += dt;
        if (b.trail > 0.03) {                      // 淡淡的煙跡
          b.trail = 0;
          sprite({ x, y, z, color: 0xcfcac2, size0: 0.35, size1: 1.4, life: 0.9, opacity: 0.45, drag: 2, wind: 0.6 });
        }
        if (k >= 1) {
          scene.remove(b.obj);
          balls.splice(i, 1);
          if (b.onHit) b.onHit();
        }
      }
      for (let i = parts.length - 1; i >= 0; i--) {
        const p = parts[i];
        if (p.delay > 0) { p.delay -= dt; p.obj.visible = false; continue; }
        p.obj.visible = true;
        p.t += dt;
        const k = p.t / p.life;
        if (k >= 1) { kill(p); parts.splice(i, 1); continue; }
        const damp = Math.exp(-p.drag * dt);
        p.vx = p.vx * damp + WIND.x * (p.wind || 0) * dt;
        p.vz = p.vz * damp + WIND.z * (p.wind || 0) * dt;
        p.vy = p.vy * damp - p.grav * dt;
        p.obj.position.x += p.vx * dt; p.obj.position.y += p.vy * dt; p.obj.position.z += p.vz * dt;
        if (p.mesh) {
          p.obj.rotation.x += p.spinV[0] * dt; p.obj.rotation.y += p.spinV[1] * dt; p.obj.rotation.z += p.spinV[2] * dt;
          if (p.obj.position.y < 0.05) {          // 木屑掉進海裡：小水花，慢慢沉下去
            if (p.splash) { p.splash = false; splash({ x: p.obj.position.x, z: p.obj.position.z }, 0.25); p.grav = 0.6; p.vx *= 0.1; p.vz *= 0.1; p.vy = -0.2; p.drag = 3; }
          }
          continue;
        }
        const ease = 1 - Math.pow(1 - k, 2);
        p.obj.scale.setScalar(p.size0 + (p.size1 - p.size0) * ease);
        p.obj.material.rotation += p.spin * dt;
        const fin = p.fadeIn > 0 ? Math.min(1, p.t / p.fadeIn) : 1;
        p.obj.material.opacity = p.opacity * fin * (1 - k) * (1 - k * 0.3);
      }
      for (let i = rings.length - 1; i >= 0; i--) {
        const r = rings[i];
        r.t += dt;
        const k = r.t / r.life;
        if (k >= 1) { scene.remove(r.obj); r.obj.material.dispose(); rings.splice(i, 1); continue; }
        r.obj.scale.setScalar(0.3 + r.size * (1 - Math.pow(1 - k, 3)));
        r.obj.material.opacity = 0.7 * (1 - k);
      }
      lights.forEach(l => {
        if (l.t >= l.life) { l.light.intensity = 0; return; }
        l.t += dt;
        const k = Math.min(1, l.t / l.life);
        l.light.intensity = l.peak * (1 - k) * (1 - k);
      });
    }

    function clear() {
      parts.forEach(kill); parts.length = 0;
      balls.forEach(b => scene.remove(b.obj)); balls.length = 0;
      rings.forEach(r => { scene.remove(r.obj); r.obj.material.dispose(); }); rings.length = 0;
      lights.forEach(l => { l.light.intensity = 0; l.t = l.life; });
    }
    function dispose() {
      clear();
      lights.forEach(l => scene.remove(l.light));
    }

    return { muzzle, ball, impact, blast, repair, burn, update, clear, dispose, count: () => parts.length + balls.length };
  };
})();
