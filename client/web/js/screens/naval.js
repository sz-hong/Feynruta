/* 海上砲戰（specs/naval.md）：兩隊各坐一艘帆船對戰。
 * 船長用 WASD 開船；每個人（含船長）在砲位選「開砲」或「修船」拿一題，作答並選信心：
 * 開砲答對 → 砲彈裝填，敵船進入側舷射界時自動開火；答錯 → 炸膛傷到自己的船。
 *
 * 畫面只顯示 Server 推送的狀態（SEA_*）：船長的位置以 SEA_STEER 送出，Server 會限制速度與範圍。
 * 題目卡沿用島嶼探險的樣式（.deckpanel.exp-panel、.choices、.exp-bet……）。
 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui, F = window.FEYN, T = THREE;
  APP.screens = APP.screens || {};

  const GUN_X = [-0.55, -0.05, 0.45], GUN_Y = 0.48;
  const MAX_SPEED = 8, REVERSE = 3, ACCEL = 4.5, DRAG = 2.2, TURN = 0.8, SEND_MS = 100, SHIP_GAP = 8, SHIP_SCALE = 3.2;
  const CAM = { r: 44, az: 0, pol: 0.95 };
  const TEAM = {
    A: { name: "紅帆號", icon: "🟥", hull: 0x8c3b2a, sail: 0xf3d6c8, flag: 0xd8342a, css: "#e0574a" },
    B: { name: "藍鯨號", icon: "🟦", hull: 0x2d4f7a, sail: 0xd2e2f3, flag: 0x2f6fd8, css: "#4f8ee8" },
  };
  const QTYPE = {
    fog: { name: "拆", desc: "找出錯的那一句" }, chain: { name: "因果鏈", desc: "把步驟排成正確順序" },
    quiz: { name: "快問快答", desc: "是非或選擇" }, scenario: { name: "應用", desc: "新情境的選擇題" },
  };
  const BETS = {
    fire: [
      { level: 1, title: "不太確定", gain: "答對：砲彈威力 1", loss: "答錯不炸膛" },
      { level: 2, title: "大概懂", gain: "答對：砲彈威力 2", loss: "答錯炸膛 −1" },
      { level: 3, title: "非常確定", gain: "答對：砲彈威力 3", loss: "答錯炸膛 −3" },
    ],
    repair: [
      { level: 1, title: "不太確定", gain: "答對：修船 +1", loss: "答錯不炸膛" },
      { level: 2, title: "大概懂", gain: "答對：修船 +1", loss: "答錯炸膛 −1" },
      { level: 3, title: "非常確定", gain: "答對：修船 +2", loss: "答錯炸膛 −3" },
    ],
  };
  const STATUS = { ready: "✅ 待命", answering: "✍️ 答題中", loaded: "💣 已裝填", reload: "⏳ 裝填中" };
  const RULES = [
    "兩隊各坐一艘船：船的血量是 10 × 對方人數。先打沉對方獲勝；時間到時比剩下的血量比例。",
    "船長用 W／S 前進後退、A／D 轉向。誰都可以按「掌舵」接手沒人開的船，船長也可以放開舵。",
    "每個人（含船長）在砲位選「開砲」或「修船」，拿一題作答並選信心 1–3。",
    "開砲答對：砲彈裝填（威力＝信心 1／2／3）。敵船在射程內、在船的側面（綠色扇形）時自動開火。",
    "修船答對：補自己的船 1／1／2。部分正確或逾時是啞彈。",
    "答錯會炸膛：自己的船受 0／1／3 傷害。沒把握就押 1，照實選信心最划算。",
    "齊射：同一隊所有人 5 秒內都開火，最後一發 +2。每次作答後要裝填 3 秒。",
  ];

  let info = null, myTeam = "A", ships = {}, crews = { A: null, B: null }, keys = new Set(), decor = [];
  let unframe = null, lastT = 0, lastSent = 0, sentAt = null, active = false, open = null, final = null;
  let endAt = 0, hud = {}, pending = [], fx = null, readyAt = 0, myStatus = "ready", myLoaded = null;

  const myName = () => (info && info.me) || (APP.store.state || {}).user;
  const other = t => (t === "A" ? "B" : "A");
  const typing = () => { const a = document.activeElement; return a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName); };
  const modalOpen = () => document.getElementById("modal").classList.contains("open");
  const angleLerp = (a, b, k) => { const d = Math.atan2(Math.sin(b - a), Math.cos(b - a)); return a + d * k; };
  const later = (ms, fn) => pending.push(setTimeout(fn, ms));
  const mmss = s => { s = Math.max(0, Math.ceil(s)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
  const amCaptain = () => !final && ships[myTeam] && ships[myTeam].data.captain === myName();

  function inArc(s, t) {
    const dx = t.x - s.x, dz = t.z - s.z, d = Math.hypot(dx, dz);
    if (!info || d > info.range || d < 1e-6) return false;
    const cos = (Math.cos(s.h) * dx - Math.sin(s.h) * dz) / d;
    return Math.abs(cos) <= Math.sin(info.arc * Math.PI / 180);
  }

  // ================================================================== 3D
  function mat(color, o) { return new T.MeshStandardMaterial(Object.assign({ color, flatShading: true, roughness: 0.7 }, o || {})); }

  function shipModel(team) {
    const t = TEAM[team], holder = new T.Group(), body = new T.Group();
    if (F.hq && F.hq.wanted()) {     // 中/高畫質：寫實的三桅戰船（Poly Haven 模型＋真的砲管）
      const ship = F.hq.warship({ sail: t.sail, flag: t.flag, scale: SHIP_SCALE, gunX: GUN_X, gunY: GUN_Y });
      body.add(ship.obj);
      holder.add(body);
      holder.userData = { body, flag: ship.flag };
      APP.world.scene.add(holder);
      return holder;
    }
    const boat = F.createBoat({ y: 0, ship: "ship-large", color: t.flag });   // 低畫質：Kenney 海盜船（白帆染成隊伍色）
    if (!boat.userData.kenney) boat.traverse(o => {      // 程式建模的船：帆換成隊伍的顏色
      if (o.isMesh && o.material && o.material.side === T.DoubleSide && o.material.color && o.material.color.getHex() !== 0xd8282a) {
        o.material = o.material.clone(); o.material.color.setHex(t.sail);
      }
    });
    boat.scale.setScalar(SHIP_SCALE);
    body.add(boat);
    const iron = mat(0x2a2a2e, { metalness: 0.6, roughness: 0.4 });
    for (const side of [1, -1]) {
      for (const x of GUN_X) {
        const gun = new T.Mesh(new T.CylinderGeometry(0.07, 0.09, 0.42, 8), iron);
        gun.rotation.x = Math.PI / 2;
        gun.position.set(x * SHIP_SCALE, GUN_Y * SHIP_SCALE, side * 0.34 * SHIP_SCALE);
        body.add(gun);
      }
    }
    const flag = new T.Mesh(new T.PlaneGeometry(1.4, 0.8), mat(t.flag, { side: T.DoubleSide }));
    flag.position.set(0.1 * SHIP_SCALE + 0.7, 2.45 * SHIP_SCALE, 0);
    body.add(flag);
    holder.add(body);
    holder.userData = { body, flag };
    APP.world.scene.add(holder);
    return holder;
  }

  function arcModel() {
    const g = new T.Group(), a = (info.arc || 40) * Math.PI / 180, r = info.range || 30;
    const m = new T.MeshBasicMaterial({ color: 0x7dffb0, transparent: true, opacity: 0.1, depthWrite: false, side: T.DoubleSide });
    for (const c of [Math.PI / 2, -Math.PI / 2]) {
      const sector = new T.Mesh(new T.CircleGeometry(r, 24, c - a, 2 * a), m);
      sector.rotation.x = -Math.PI / 2;        // 平放在海面：角度 a 的方向是 (cos a, −sin a)，和船頭方向相同
      g.add(sector);
    }
    g.position.y = 0.25;
    g.userData.mat = m;
    return g;
  }

  function buildDecor() {
    const ring = info.arena || 45;
    for (let i = 0; i < 28; i++) {
      const a = i / 28 * Math.PI * 2, b = new T.Group();
      const pole = new T.Mesh(new T.CylinderGeometry(0.35, 0.5, 1.4, 8), mat(i % 2 ? 0xf2f2f2 : 0xd8342a));
      pole.position.y = 0.4;
      b.add(pole);
      b.position.set(ring * Math.cos(a), 0, -ring * Math.sin(a));
      const ph = i * 1.7;
      b.userData.update = t => { b.position.y = Math.sin(t * 1.4 + ph) * 0.15; b.rotation.z = Math.sin(t * 1.1 + ph) * 0.08; };
      APP.world.scene.add(b);
      decor.push(b);
    }
    for (const [x, z, r, s] of [[-62, 30, 7, 11], [58, -40, 6, 23], [10, 66, 5, 37], [-48, -58, 8, 51]]) {
      const isle = F.createIsland({ radius: r, height: 0.6, hill: 1.4, seed: s + (info.seed % 97), palms: 4, bushes: 6, rocks: 5, decor: 6 });
      isle.position.set(x, 0, z);
      APP.world.scene.add(isle);
      decor.push(isle);
    }
    for (let i = 0; i < 14; i++) {
      const a = Math.random() * Math.PI * 2, d = ring + 4 + Math.random() * 10;
      const k = F.createRock(0.8 + Math.random() * 1.4, i + 5);
      k.position.set(d * Math.cos(a), -0.2, d * Math.sin(a));
      APP.world.scene.add(k);
      decor.push(k);
    }
  }

  function build(p) {
    teardown();
    info = p;
    myTeam = p.team || "A";
    APP.world.setHomeVisible(false);
    APP.world.sunFollow(true);
    buildDecor();
    if (!fx && APP.createNavalFx) fx = APP.createNavalFx(APP.world.scene);
    for (const t of ["A", "B"]) {
      const d = p.ships[t], obj = shipModel(t);
      const s = { team: t, obj, data: d, x: d.x, z: d.z, h: d.heading, tx: d.x, tz: d.z, th: d.heading, speed: 0, recoil: 0, hit: 0, sink: 0, steer: 0 };
      if (t !== myTeam) {                             // 我方的船永遠在畫面中央，只標敵船
        s.label = ui.label3d(obj, "", { offset: 10 });
        s.label.node.classList.add("exp-label", "naval-label");
      }
      if (t === myTeam) { s.arcs = arcModel(); obj.add(s.arcs); }
      ships[t] = s;
      place(s);
    }
    crews = { A: p.crews ? p.crews.A : null, B: p.crews ? p.crews.B : null };
    myLoaded = p.loaded || null;
    endAt = performance.now() + (p.remaining || 0) * 1000;
    follow();
    paintAll();
    if (p.current) openPanel(p.current);
    const t = TEAM[myTeam];
    banner(`⚓ 海上砲戰`, `你在 ${t.icon} ${t.name}・${amCaptain() ? "你是船長，用 WASD 開船" : "你是砲手，答對就開砲"}`);
  }

  function teardown() {
    Object.values(ships).forEach(s => { if (s.label) s.label.remove(); APP.world.scene.remove(s.obj); });
    ships = {};
    decor.forEach(o => APP.world.scene.remove(o));
    decor = [];
    if (fx) fx.clear();
    info = null;
  }

  function place(s) {
    s.obj.position.set(s.x, 0, s.z);
    s.obj.rotation.y = s.h;
  }

  function shipLabel(s) {
    const t = TEAM[s.team], cap = s.data.captain;
    const pct = s.data.max_hp ? s.data.hp / s.data.max_hp : 0;
    return `${t.icon} <b>${t.name}</b><br><small>❤️ ${s.data.hp}/${s.data.max_hp}・⚓ ${cap ? ui.esc(cap) : "沒人掌舵"}</small>`
      + `<div class="naval-hpbar"><i style="width:${Math.round(pct * 100)}%;background:${t.css}"></i></div>`;
  }

  // ================================================================== 特效（js/naval_fx.js）
  function burstAt(x, y, z, color, count = 40) {
    const b = F.createBurst(color, { count });
    b.position.set(x, y, z);
    APP.world.scene.add(b);
  }

  /** 船身座標 (lx, ly, lz) 轉成世界座標（船頭是 +x，右舷是 +z）。 */
  function toWorld(s, lx, ly, lz) {
    const c = Math.cos(s.h), n = Math.sin(s.h);
    return { x: s.x + lx * c + lz * n, y: ly + (s.obj.userData.body.position.y || 0), z: s.z - lx * n + lz * c };
  }
  /** 目標在哪一舷：+1 是 (sin h, cos h) 那一側。 */
  function sideToward(s, t) {
    return Math.sign((t.x - s.x) * Math.sin(s.h) + (t.z - s.z) * Math.cos(s.h)) || 1;
  }

  /** 開火：砲口火光與硝煙、船身後座，砲彈飛到敵船，落點才扣血與爆炸。 */
  function fireShot(team, p) {
    const s = ships[team], e = ships[other(team)];
    if (!s || !e || !fx) { applyHp(p.hp); return; }
    const side = sideToward(s, e), dir = { x: Math.sin(s.h) * side, z: Math.cos(s.h) * side };
    const guns = p.volley ? [0, 1, 2] : [Math.floor(Math.random() * 3)];
    guns.forEach((g, i) => later(i * 110, () => {
      if (!fx || !ships[team]) return;
      const at = toWorld(s, GUN_X[g] * SHIP_SCALE, GUN_Y * SHIP_SCALE, side * 0.52 * SHIP_SCALE);
      fx.muzzle(at, dir, { volley: p.volley });
      s.recoil = Math.min(1, (s.recoil || 0) + 0.7);
      s.recoilSide = side;
      if (team === myTeam) APP.world.shake(0.12, 260);          // 自己開砲：小小的後座
      const last = i === guns.length - 1;
      const hitAt = { x: e.x + (s.x - e.x) * 0.06 + (Math.random() - 0.5) * 1.6, y: 1.3,
                      z: e.z + (s.z - e.z) * 0.06 + (Math.random() - 0.5) * 1.6 };
      fx.ball(at, hitAt, { volley: p.volley }, () => {
        if (!fx || !ships[e.team]) return;
        const d = Math.hypot(e.x - s.x, e.z - s.z) || 1, away = { x: (e.x - s.x) / d, z: (e.z - s.z) / d };
        fx.impact({ x: hitAt.x, y: hitAt.y + (e.obj.userData.body.position.y || 0), z: hitAt.z }, away, { volley: p.volley, amount: p.amount });
        e.hit = Math.min(1.4, (e.hit || 0) + (p.volley ? 1.2 : 0.6 + 0.15 * p.amount));
        e.hitDir = sideToward(e, s);
        if (last) applyHp(p.hp);
        if (e.team === myTeam) hurt(p.volley ? 1 : 0.45 + 0.15 * p.amount);
      });
    }));
  }

  /** 我方的船受傷：畫面震動＋紅色暈影。 */
  function hurt(k) {
    APP.world.shake(0.35 + 0.45 * k, 420 + 380 * k);
    if (!hud.hurt) return;
    hud.hurt.style.transition = "none";
    hud.hurt.style.opacity = String(Math.min(0.85, 0.35 + 0.4 * k));
    void hud.hurt.offsetWidth;
    hud.hurt.style.transition = "opacity .9s ease-out";
    hud.hurt.style.opacity = "0";
  }

  function applyHp(hp) {
    if (!hp || final) return;
    for (const t of ["A", "B"]) if (ships[t] && hp[t] != null) ships[t].data.hp = hp[t];
    paintShips();
  }

  /** 受損的船持續冒煙、起火：甲板上的兩個點，血量越低越大。 */
  function burnShips(dt) {
    Object.values(ships).forEach(s => {
      const pct = s.data.max_hp ? s.data.hp / s.data.max_hp : 1;
      if (s.sink > 0.85 || pct >= 0.7) return;
      const intensity = Math.min(1, (0.7 - pct) / 0.6);
      s.fires = s.fires || [{ lx: -0.5, lz: 0.15 }, { lx: 0.35, lz: -0.12 }];
      s.fires.forEach((f, i) => {
        if (i === 1 && intensity < 0.5) return;
        const w = toWorld(s, f.lx * SHIP_SCALE, 0.45 * SHIP_SCALE, f.lz * SHIP_SCALE);
        f.x = w.x; f.y = w.y; f.z = w.z;
        fx.burn(f, intensity, dt);
      });
    });
  }

  // ================================================================== 每一幀
  function frame(t, now) {
    const dt = Math.min(0.1, lastT ? (now - lastT) / 1000 : 0.016);
    lastT = now;
    if (!info) return;
    const mine = ships[myTeam], foe = ships[other(myTeam)];
    if (amCaptain() && mine) steer(mine, foe, dt, now);
    const k = 1 - Math.exp(-dt * 6);
    Object.values(ships).forEach(s => {
      if (!(s === mine && amCaptain())) {
        s.x += (s.tx - s.x) * k; s.z += (s.tz - s.z) * k; s.h = angleLerp(s.h, s.th, k);
      }
      place(s);
      const body = s.obj.userData.body, pct = s.data.max_hp ? s.data.hp / s.data.max_hp : 1;
      // 搖晃：海浪、受損的傾斜、開砲的後座（往反方向傾）、中彈的劇烈搖晃（阻尼振盪）
      s.recoil = Math.max(0, (s.recoil || 0) - dt * 2.2);
      s.hit = Math.max(0, (s.hit || 0) - dt * 0.9);
      const hitRoll = s.hit > 0 ? Math.sin(s.hit * 18) * s.hit * 0.16 * (s.hitDir || 1) : 0;
      body.position.y = Math.sin(t * 1.3 + (s.team === "A" ? 0 : 2)) * 0.18 - s.sink * 6 - s.hit * 0.15;
      body.rotation.x = Math.sin(t * 0.9) * 0.04 + (1 - pct) * 0.12 + s.sink * 0.5
        - s.recoil * 0.12 * (s.recoilSide || 1) + hitRoll;
      body.rotation.z = Math.sin(t * 1.1 + 1) * 0.03 + (s === mine && amCaptain() ? -s.steer * 0.06 : 0) + s.sink * 0.35
        + (s.hit > 0 ? Math.cos(s.hit * 13) * s.hit * 0.05 : 0);
      s.obj.userData.flag.rotation.y = Math.sin(t * 4 + s.x) * 0.25;
      if (final && final.winner && s.team !== final.winner && final.reason === "sunk") s.sink = Math.min(1, s.sink + dt * 0.25);
      if (s.label) s.label.node.style.opacity = s.sink > 0.6 ? "0" : "1";
    });
    if (mine && mine.arcs && foe) {
      const hot = inArc(mine, foe);
      mine.arcs.visible = !final;
      mine.arcs.userData.mat.opacity = hot ? 0.26 + Math.sin(t * 6) * 0.06 : 0.08;
      mine.arcs.userData.mat.color.setHex(hot ? 0x7dffb0 : 0xbfe2ff);
      if (hud.aim) {
        const text = !foe ? "" : hot ? "🎯 敵船在側舷射界內：裝填好的砲彈會立刻開火！"
          : Math.hypot(foe.x - mine.x, foe.z - mine.z) > info.range ? "🧭 敵船太遠：靠近到射程 30 以內" : "🧭 把船轉到側面對著敵船（綠色扇形）";
        if (hud.aim._t !== text) { hud.aim.textContent = text; hud.aim._t = text; hud.aim.classList.toggle("hot", hot); }
      }
    }
    if (fx) { burnShips(dt); fx.update(dt); }
    paintTimer();
    paintReload(now);
    if (open && hud.left && open.phase === "question") {
      const s = Math.max(0, (open.deadline - now) / 1000);
      hud.left.textContent = `⏳ ${Math.ceil(s)} 秒`;
      hud.left.classList.toggle("urgent", s < 8);
    }
  }

  function steer(s, foe, dt, now) {
    const fwd = keys.has("w") || keys.has("arrowup"), back = keys.has("s") || keys.has("arrowdown");
    const left = keys.has("a") || keys.has("arrowleft"), right = keys.has("d") || keys.has("arrowright");
    if (fwd) s.speed = Math.min(MAX_SPEED, s.speed + ACCEL * dt);
    else if (back) s.speed = Math.max(-REVERSE, s.speed - ACCEL * dt);
    else s.speed -= Math.sign(s.speed) * Math.min(Math.abs(s.speed), DRAG * dt);
    s.steer = (left ? 1 : 0) - (right ? 1 : 0);
    if (s.steer) s.h += s.steer * TURN * dt * (s.speed < 0 ? -1 : 1) * Math.min(1, 0.3 + Math.abs(s.speed) / MAX_SPEED);
    let nx = s.x + Math.cos(s.h) * s.speed * dt, nz = s.z - Math.sin(s.h) * s.speed * dt;
    const r = Math.hypot(nx, nz), lim = (info.arena || 45) - 0.3;
    if (r > lim) { nx = nx * lim / r; nz = nz * lim / r; s.speed *= 0.5; }
    if (foe && Math.hypot(nx - foe.x, nz - foe.z) < SHIP_GAP) { nx = s.x; nz = s.z; s.speed *= 0.2; }
    s.x = nx; s.z = nz; s.tx = nx; s.tz = nz; s.th = s.h;
    if (now - lastSent > SEND_MS) {
      const moved = !sentAt || Math.abs(sentAt.x - s.x) > 0.04 || Math.abs(sentAt.z - s.z) > 0.04 || Math.abs(sentAt.h - s.h) > 0.02;
      if (moved) {
        lastSent = now;
        sentAt = { x: s.x, z: s.z, h: s.h };
        APP.api.seaSteer(+s.x.toFixed(2), +s.z.toFixed(2), +s.h.toFixed(3));
      }
    }
  }

  // ================================================================== 相機、輸入
  const camAt = new T.Vector3();
  function follow() {
    const s = () => ships[myTeam];
    APP.world.follow(() => (s() ? camAt.set(s().x, 1.5, s().z) : null));
    APP.world.flyTo({ target: [s().x, 1.5, s().z], ...CAM }, 1200, { sway: false, orbit: true });
  }

  function onKey(e) {
    if (!active || typing() || modalOpen()) return;
    const k = e.key.toLowerCase();
    if (["w", "a", "s", "d", "arrowup", "arrowdown", "arrowleft", "arrowright"].includes(k)) {
      if (!amCaptain()) return;
      e.preventDefault();
      if (e.type === "keydown") keys.add(k); else keys.delete(k);
    } else if (e.type === "keydown" && k === "escape" && open && open.phase === "question") {
      e.preventDefault();
      giveUp();
    }
  }
  const onBlur = () => keys.clear();

  function banner(title, sub, ms = 2800) {
    const node = ui.mount(ui.el("div.title.exp-banner", [ui.el("h1", title), sub ? ui.el("p", sub) : null]));
    later(ms, () => { node.style.transition = "opacity .8s"; node.style.opacity = "0"; });
    later(ms + 900, () => node.remove());
  }

  // ================================================================== HUD
  function paintAll() {
    paintShips();
    paintHelm();
    renderPanel();
  }

  function paintShips() {
    Object.values(ships).forEach(s => { if (s.label) s.label.set(shipLabel(s)); });
    paintCrew();
  }

  function paintCrew() {
    if (!hud.crew) return;
    const { el } = ui;
    hud.crew.innerHTML = "";
    for (const t of [myTeam, other(myTeam)]) {
      const c = crews[t], d = ships[t] && ships[t].data;
      if (!c) continue;
      hud.crew.append(el("div.race-boardtitle", `${TEAM[t].icon} ${TEAM[t].name}${t === myTeam ? "（我方）" : ""}`));
      if (d) {
        const pct = d.max_hp ? d.hp / d.max_hp : 0;
        hud.crew.append(el("div.naval-hp", [
          el("div.naval-hpbar", [el("i", { style: { width: `${Math.round(pct * 100)}%`, background: pct < 0.3 ? "#e8463a" : TEAM[t].css } })]),
          el("b", `❤️ ${d.hp}/${d.max_hp}`),
        ]));
      }
      c.crew.forEach(m => hud.crew.append(el("div.exp-teamrow" + (m.user === myName() ? ".me" : ""), [
        el("span", `${c.captain === m.user ? "⚓ " : ""}${m.user}${m.online === false ? " 💤" : ""}`),
        el("small", t === myTeam ? (STATUS[m.status] || "") + (m.status === "loaded" && m.loaded ? ` ${m.loaded}` : "") : (m.status === "loaded" ? "💣" : "")),
      ])));
    }
    const mine = crews[myTeam] && crews[myTeam].crew.find(m => m.user === myName());
    if (mine) {
      myStatus = mine.status;
      myLoaded = mine.loaded || null;
      if (mine.status === "reload") readyAt = performance.now() + (mine.reload || 0) * 1000;
    }
  }

  function paintHelm() {
    if (!hud.helm || !info) return;
    const s = ships[myTeam], cap = s && s.data.captain;
    hud.helm.textContent = cap === myName() ? "🛞 放開舵" : cap ? `⚓ 船長：${cap}` : "🛞 接手掌舵";
    hud.helm.disabled = !!(cap && cap !== myName()) || !!final;
    hud.helm.style.display = final ? "none" : "";
    if (hud.help) {
      hud.help.style.display = final ? "none" : "";
      hud.help.innerHTML = amCaptain()
        ? "🛞 你是船長：<kbd>W</kbd>/<kbd>S</kbd> 前進後退・<kbd>A</kbd>/<kbd>D</kbd> 轉向・把敵船轉到側面（綠色扇形）就會開砲・拖曳環視"
        : "💣 你是砲手：在右邊的砲位答題；船長負責把敵船轉到側舷・拖曳環視";
    }
    if (hud.aim) hud.aim.style.display = final ? "none" : "";
    ui.nextStep(final ? "看看結算，再回港口" : amCaptain() ? "把敵船轉到船的側面" : "在右邊砲位答題開砲");
  }

  function toggleHelm() {
    const s = ships[myTeam];
    if (!s || final) return;
    const take = s.data.captain !== myName();
    APP.api.send("SEA_HELM", { take }).then(err => { if (err) ui.toast(err, "error"); });
  }

  function paintTimer() {
    if (!hud.timer || !info) return;
    const s = final ? 0 : (endAt - performance.now()) / 1000;
    const text = `⏱ ${mmss(s)}`;
    if (hud.timer._t !== text) { hud.timer.textContent = text; hud.timer._t = text; hud.timer.classList.toggle("urgent", s < 60); }
  }

  function paintReload(now) {
    if (!hud.reload) return;
    const s = Math.max(0, (readyAt - now) / 1000);
    const text = myStatus === "reload" && s > 0 ? `⏳ 裝填中… ${s.toFixed(1)} 秒` : "";
    if (hud.reload._t !== text) { hud.reload.textContent = text; hud.reload._t = text; }
    if (myStatus === "reload" && s <= 0) { myStatus = "ready"; if (!open) renderPanel(); }
  }

  // ================================================================== 砲位：開砲、修船
  function draw(action) {
    if (open || final) return;
    APP.api.send("SEA_DRAW", { action }).then(err => { if (err) ui.toast(err, "error"); });
  }

  function openPanel(v) {
    open = { qid: v.qid, action: v.action, q: v.question, deadline: performance.now() + (v.seconds || 30) * 1000,
             answer: null, level: 0, phase: "question" };
    renderPanel();
  }

  function closeResult() {
    open = null;
    hud.cardKey = null;
    renderPanel();
  }

  function giveUp() {
    if (!open || open.phase !== "question") return;
    const qid = open.qid;
    open = null;
    APP.api.send("SEA_CANCEL", { qid });
    renderPanel();
  }

  function renderPanel() {
    const { el, button } = ui;
    if (!hud.panel || final) return;
    const panel = hud.panel;
    const idleKey = open ? null : `${myStatus}|${myLoaded}`;
    if (idleKey && hud.idleKey === idleKey && panel.firstChild) return;   // 沒變就不重建，免得按鈕在點下去時被換掉
    hud.idleKey = idleKey;
    panel.innerHTML = "";
    if (!open) {
      hud.cardKey = null;
      panel.appendChild(el("div.decktitle", [el("span", "💣"), "你的砲位"]));
      const card = el("div.cardx.still");
      const ready = myStatus === "ready";
      const loadedLine = myLoaded ? el("div.naval-loaded", `💣 砲彈已裝填（威力 ${myLoaded}）：敵船進入側舷射界時自動開火。`) : null;
      card.append(...[
        el("div.cardhint", "選一個動作拿題目。答對才有效，答錯會炸膛傷到自己的船。"),
        loadedLine,
        el("div.naval-actions", [
          button("🔥 開砲", () => draw("fire"), "naval-act" + (ready && !myLoaded ? "" : " disabled")),
          button("🔧 修船", () => draw("repair"), "naval-act ghost" + (ready ? "" : " disabled")),
        ]),
        hud.reload = el("div.muted.naval-reload"),
      ].filter(Boolean));
      card.querySelectorAll("button.disabled").forEach(b => { b.disabled = true; });
      panel.appendChild(card);
      return;
    }
    const isFire = open.action === "fire";
    const q = open.q, qt = q && QTYPE[q.type];
    panel.appendChild(el("div.decktitle", [el("span", isFire ? "🔥" : "🔧"), isFire ? "開砲" : "修船", qt ? el("span.tag.v-pending", `${qt.name}・${qt.desc}`) : null]));
    const key = `${open.qid}|${open.phase}`, same = hud.cardKey === key;
    hud.cardKey = key;
    const card = el(same ? "div.cardx.still" : "div.cardx.in");
    panel.appendChild(card);
    const head = (kicker, title) => el("div.cardhead", [el("div.cardicon", isFire ? "💣" : "🔧"), el("div", [el("div.kicker", kicker), el("div.cardtitle", title)])]);
    const nav = (...btns) => el("div.cardnav", btns);
    if (open.phase === "result") return renderResult(card, head, nav);
    if (open.phase === "wait") { card.append(head("判定中", "裝填中……"), el("div.exp-spinner")); return; }
    renderQuestion(card, head, nav);
  }

  function renderQuestion(card, head, nav) {
    const { el, button } = ui;
    const q = open.q, kind = q.type;
    card.append(head(QTYPE[kind] ? QTYPE[kind].name : "題目", kind === "fog" ? "這段話裡有一句是錯的，把它找出來" : (q.prompt || "")));
    let body;
    if (kind === "fog") {
      open.answer = open.answer || { sentence_id: null, choice: null };
      body = el("div.cardbody", [el("div.choices", q.sentences.map(s => el("div.choice" + (open.answer.sentence_id === s.sentence_id ? ".sel" : ""), {
        onclick: () => { open.answer.sentence_id = s.sentence_id; renderPanel(); } }, [el("div.ctext", s.text)])))]);
      if (q.reason_choices && q.reason_choices.length && open.answer.sentence_id) {
        body.append(el("label", "它錯在哪裡？"), el("div.choices", q.reason_choices.map((r, i) => el("div.choice" + (open.answer.choice === i ? ".sel" : ""), {
          onclick: () => { open.answer.choice = i; renderPanel(); } }, [el("div.ctext", r)]))));
      }
    } else if (kind === "chain") {
      if (!Array.isArray(open.answer) || open.answer.length !== q.cards.length) open.answer = q.cards.map(() => null);
      const placed = open.answer, byId = Object.fromEntries(q.cards.map(c => [c.card_id, c]));
      const slots = el("div.exp-slots", q.cards.map((_, i) => {
        const c = placed[i] && byId[placed[i]];
        return el("div.exp-slot" + (c ? ".full" : ""), { onclick: () => { if (c) { placed[i] = null; renderPanel(); } } },
          [el("span.n", String(i + 1)), c ? c.text : "（空位）"]);
      }));
      const left = q.cards.filter(c => !placed.includes(c.card_id));
      const pool = el("div.fan.exp-pool" + (left.length ? "" : ".exp-pool-empty"), left.map((c, k) =>
        el("div.mini", { style: { "--k": (k % 3) - 1 }, onclick: () => { placed[placed.indexOf(null)] = c.card_id; renderPanel(); } }, c.text)));
      body = el("div.cardbody", [el("div.cardhint", "從原因到結果：點下方的卡片依序放上去，點已放的卡片可以拿回來。"), slots, pool]);
    } else {
      const grid = q.choices.every(c => c.length <= 6);
      body = el("div.cardbody", [el("div.choices" + (grid ? ".grid2" : ""), q.choices.map((c, i) =>
        el("div.choice" + (open.answer === i ? ".sel" : ""), { onclick: () => { open.answer = i; renderPanel(); } }, [el("div.ctext", c)])))]);
    }
    card.append(body, betRow());
    const problem = el("div.problem");
    hud.left = el("span.count.race-left");
    card.append(problem, nav(el("div.row", [button("放棄", giveUp, "small ghost"), hud.left]),
      button(open.action === "fire" ? "裝填 ▸" : "修船 ▸", () => submit(problem), "small")));
  }

  function betRow() {
    const { el } = ui;
    const bets = BETS[open.action] || BETS.fire, cur = bets.find(b => b.level === open.level);
    const boxes = bets.map(b => el("button.exp-bet" + (open.level === b.level ? ".sel" : ""), {
      type: "button", title: `${b.gain}・${b.loss}`, onclick: () => { open.level = b.level; renderPanel(); },
    }, [el("b", String(b.level)), b.title]));
    return el("div.exp-betbox", [
      el("div.exp-betrow", [el("span.exp-betlabel", "信心"), el("div.exp-bets", boxes)]),
      el("div.exp-betinfo", cur ? `${cur.gain}・${cur.loss}` : "越有把握，答對效果越大，答錯炸膛也越嚴重。照實選最划算。"),
    ]);
  }

  function readyToSend() {
    const q = open.q, a = open.answer;
    if (![1, 2, 3].includes(open.level)) return "請先選信心（1–3）。";
    if (q.type === "fog") {
      if (!a || !a.sentence_id) return "請先點出錯的那一句。";
      if (q.reason_choices && q.reason_choices.length && a.choice == null) return "請選它錯在哪裡。";
      return null;
    }
    if (q.type === "chain") return a && a.every(Boolean) ? null : "請把每一張步驟卡都排上去。";
    return Number.isInteger(a) ? null : "請選一個答案。";
  }

  function submit(problem) {
    const why = readyToSend();
    if (why) { problem.textContent = why; return; }
    const payload = { qid: open.qid, level: open.level, answer: open.answer };
    open.phase = "wait";
    renderPanel();
    APP.api.send("SEA_ANSWER", payload).then(err => {
      if (err && open) { open.phase = "question"; renderPanel(); ui.toast(err, "error"); }
    });
  }

  function onResult(r) {
    if (r.verdict === "closed") return;
    if (!open || open.qid !== r.qid) {
      if (r.verdict === "timeout") ui.toast("⏰ 作答時間到了：啞彈");
      return;
    }
    open.result = r;
    open.phase = "result";
    if (r.effect === "loaded") myLoaded = r.level || myLoaded;
    renderPanel();
    later(6000, () => { if (open && open.result === r) closeResult(); });
  }

  function renderResult(card, head, nav) {
    const { el, button } = ui;
    const r = open.result, q = open.q;
    const lines = {
      loaded: ["💣", `裝填完成！砲彈威力 ${r.amount}`, "gold"],
      repaired: ["🔧", r.amount ? `修好了，船 +${r.amount}` : "答對了（船已經是滿血）", "gold"],
      misfire: ["💥", r.amount ? `炸膛！自己的船 −${r.amount}` : "答錯了（信心 1：沒有炸膛）", "crack"],
      dud: ["🟨", r.verdict === "timeout" ? "時間到：啞彈" : "部分正確：啞彈", "x"],
    }[r.effect] || ["❌", "不對喔", "crack"];
    card.classList.add(lines[2]);
    if (r.effect === "misfire") card.classList.add("shake");
    const bets = BETS[open.action] || BETS.fire;
    card.append(head(open.level ? `信心 ${open.level}・${bets[open.level - 1].title}` : "", `${lines[0]} ${lines[1]}`));
    if (r.effect === "loaded") card.append(el("div.naval-loaded", "敵船在側舷射界內（綠色扇形）時會自動開火；告訴船長把船轉過去！"));
    const d = r.detail || {};
    if (q && q.type === "fog" && d.error_id) {
      const s = q.sentences.find(x => x.sentence_id === d.error_id);
      card.append(el("label", "錯的那一句"), el("div.cracked", s ? s.text : ""));
    } else if (q && q.type === "chain" && d.order) {
      const byId = Object.fromEntries(q.cards.map(c => [c.card_id, c.text]));
      card.append(el("label", "正確的順序"), el("div.list", d.order.map((id, i) => el("div.item.static" + (d.correct_positions && d.correct_positions[i] ? "" : ".exp-miss"), `${i + 1}. ${byId[id]}`))));
    } else if (q && q.choices && d.answer != null) {
      card.append(el("label", "正確答案"), el("div.item.static", q.choices[d.answer]));
    }
    if (r.verdict !== "ok" && r.correction) {
      card.append(el("label", "正確說法"), el("div.item.static", [r.correction, r.source ? el("div.muted", `出處：${r.source}`) : null]));
    }
    if (r.verdict === "wrong" && open.level >= 2) card.append(el("div.muted", { style: { marginTop: "6px" } }, "📜 這題記進錯題本了，之後可以在圖書塔複習。"));
    card.append(nav(el("span"), button("回到砲位 ▸", closeResult, "small")));
  }

  // ================================================================== 事件
  function onEvent(p) {
    if (p.kind !== "shot") applyHp(p.hp);                   // 開砲的血量等砲彈落下才扣
    const who = p.user === myName() ? "你" : p.user, t = TEAM[p.team];
    if (p.kind === "shot") {
      fireShot(p.team, p);
      if (p.volley) banner("齊射！", `${t.icon} ${t.name}全員開火，最後一發 +2`, 1800);
      else if (p.team !== myTeam) ui.toast(`💥 ${t.name}的 ${p.user} 開砲命中，我方 −${p.amount}`);
    } else if (p.kind === "misfire") {
      const s = ships[p.team];
      if (s && fx) {                                          // 炸膛：自己的甲板上爆炸
        const g = Math.floor(Math.random() * 3), side = Math.random() < 0.5 ? 1 : -1;
        fx.blast(toWorld(s, GUN_X[g] * SHIP_SCALE, GUN_Y * SHIP_SCALE, side * 0.3 * SHIP_SCALE), { amount: p.amount });
        s.hit = Math.min(1.4, (s.hit || 0) + 0.4 + 0.15 * p.amount); s.hitDir = side;
        if (p.team === myTeam && p.amount) hurt(0.3 + 0.15 * p.amount);
      }
      if (p.user !== myName()) ui.toast(`💥 ${t.name}的 ${who} 炸膛了${p.amount ? `（−${p.amount}）` : ""}`);
    } else if (p.kind === "repair") {
      const s = ships[p.team];
      if (s && fx) fx.repair({ x: s.x, y: 1.6, z: s.z });
      if (p.user !== myName() && p.team === myTeam) ui.toast(`🔧 ${p.user} 修好了船 +${p.amount}`);
    }
    if (p.kind !== "shot") paintShips();
  }

  function showEnd(p) {
    final = p;
    open = null;
    keys.clear();
    if (hud.panel) { hud.panel.remove(); hud.panel = null; }
    if (p.ships) for (const t of ["A", "B"]) if (ships[t] && p.ships[t]) ships[t].data = p.ships[t];
    paintShips();
    paintHelm();
    const { el, button } = ui;
    const won = p.winner && p.winner === p.team, draw = !p.winner;
    if (won && ships[myTeam]) for (let i = 0; i < 4; i++) later(i * 350, () => burstAt(ships[myTeam].x + (i - 1.5) * 2, 6, ships[myTeam].z, [0xffe27a, 0x7fd4ff, 0xff9a9a, 0x9affc0][i], 60));
    if (hud.end) hud.end.remove();
    const reason = { sunk: "打沉了對方", time: "時間到，比剩下的血量", forfeit: "對方全員離開" }[p.reason] || "";
    const title = draw ? "🤝 平手" : won ? `🏆 ${TEAM[p.winner].name}獲勝！` : `⚓ ${TEAM[p.winner].name}獲勝`;
    const teams = ["A", "B"].map(t => {
      const rows = (p.leaderboard || []).filter(r => r.team === t);
      const sh = (p.ships || {})[t] || ships[t].data;
      return el("div.naval-final", [
        el("div.naval-finalhead", [el("b", `${TEAM[t].icon} ${TEAM[t].name}${t === p.winner ? " 🏆" : ""}`), el("span.muted", `❤️ ${sh.hp}/${sh.max_hp}`)]),
        ...rows.map(r => el("div.race-finalrow" + (r.user === myName() ? ".me" : ""), [
          el("span.rk", r.user === myName() ? "⭐" : "・"), el("span.nm", r.user + (r.left ? "（已離開）" : "")),
          el("span", `💥${r.damage}　🔧${r.healed}　🔥−${r.self_damage}`), el("span.muted", `答對 ${r.correct}/${r.answers}`),
        ])),
      ]);
    });
    const parts = [el("h2", title), el("p.muted", { style: { textAlign: "center" } }, reason), ...teams];
    if ((p.feedback || []).length) parts.push(el("label", "這一場"), el("ul.race-feedback", p.feedback.map(t => el("li", t))));
    if ((p.mistakes || []).length) {
      parts.push(el("details.race-mistakes", [el("summary", `📜 答錯的 ${p.mistakes.length} 題（看正確說法）`),
        ...p.mistakes.map(m => el("div.item.static", [el("div.muted", m.prompt || ""), el("div", `✔ ${m.correction || ""}`), m.source ? el("div.muted", `出處：${m.source}`) : null]))]));
    }
    parts.push(el("div.row.between", { style: { marginTop: "12px" } }, [
      el("span.muted", p.xp ? `獲得 ${p.xp} 光點` : ""), button("回港口 ▸", () => APP.api.leaveRoom()),
    ]));
    hud.end = ui.mount(el("div.board.race-end.fade-in", parts));
  }

  // ================================================================== Server 訊息
  function onNaval(ev) {
    const p = ev.payload || {};
    switch (ev.type) {
      case "SEA_START":
        final = null; open = null;
        if (hud.end) { hud.end.remove(); hud.end = null; }
        ui.veil(null);
        if (!hud.panel && active) hud.panel = ui.mount(ui.el("div.deckpanel.exp-panel.exp-side.naval-panel"));
        build(p);
        break;
      case "SEA_SHIP": {
        const s = ships[p.team];
        if (!s || (p.team === myTeam && amCaptain())) break;
        s.tx = p.x; s.tz = p.z; s.th = p.heading;
        break;
      }
      case "SEA_CREW": {
        const wasCaptain = amCaptain();
        crews[p.team] = p;
        if (ships[p.team]) ships[p.team].data.captain = p.captain;
        paintShips();
        paintHelm();
        if (!open) renderPanel();
        if (p.team === myTeam && wasCaptain !== amCaptain()) {
          keys.clear();
          const s = ships[myTeam];
          if (s) { s.speed = 0; s.tx = s.x; s.tz = s.z; s.th = s.h; }
          ui.toast(amCaptain() ? "🛞 你現在是船長：用 WASD 開船" : "💣 你現在是砲手");
        }
        break;
      }
      case "SEA_EVENT": onEvent(p); break;
      case "SEA_RESULT": onResult(p); break;
      case "SEA_END": showEnd(p); break;
    }
  }

  function onReply(ev) {
    if (ev.action === "SEA_DRAW" && ev.ok) openPanel(ev.payload);
  }

  // ================================================================== 畫面
  function render() {
    const { el, button } = ui;
    ui.mount(el("div.chip.exp-zone", { html: "⚓ <b>海上砲戰</b>" }));
    hud.timer = ui.mount(el("div.chip.race-timer", "⏱ --:--"));
    hud.crew = ui.mount(el("div.exp-team.race-board.naval-crew"));
    hud.aim = ui.mount(el("div.chip.race-prompt.naval-aim"));
    hud.panel = ui.mount(el("div.deckpanel.exp-panel.exp-side.naval-panel"));
    hud.helm = button("🛞 接手掌舵", toggleHelm, "small");
    ui.mount(el("div.exp-buttons", [
      hud.helm,
      APP.lantern(), APP.sound.button(),
      APP.gfx ? APP.gfx.button() : null,
      button("規則", showRules, "small ghost"),
      button("回港口", confirmLeave, "small ghost"),
    ]));
    hud.help = ui.mount(el("div.chip.exp-help"));
    hud.hurt = ui.mount(el("div.naval-hurt"));             // 我方中彈時的紅色暈影
  }

  function showRules() {
    ui.modal("規則卡：海上砲戰", ui.el("ol", { style: { lineHeight: 1.8, paddingLeft: "20px" } }, RULES.map(r => ui.el("li", r))));
  }
  function confirmLeave() {
    if (final) return APP.api.leaveRoom();
    ui.modal("回港口？", ui.el("p", "砲戰還在進行；離開後不能再回來。如果你的船上只剩你，就等於投降。"),
      [{ text: "留下來", cls: "ghost" }, { text: "回港口", danger: true, onclick: () => APP.api.leaveRoom() }]);
  }

  APP.screens.naval = {
    enter() {
      active = true;
      render();
      window.addEventListener("keydown", onKey);
      window.addEventListener("keyup", onKey);
      window.addEventListener("blur", onBlur);
      unframe = APP.world.onFrame(frame);
      const cached = APP.store.naval;
      if (cached && cached.start) {
        const passed = cached.at ? (performance.now() - cached.at) / 1000 : 0;
        onNaval({ type: "SEA_START", payload: Object.assign({}, cached.start, { remaining: Math.max(0, (cached.start.remaining || 0) - passed) }) });
        if (cached.end) onNaval({ type: "SEA_END", payload: cached.end });
      } else ui.veil("⚓ 正在駛向砲戰海域……");
    },
    exit() {
      active = false;
      pending.forEach(clearTimeout);
      pending = [];
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("keyup", onKey);
      window.removeEventListener("blur", onBlur);
      if (unframe) { unframe(); unframe = null; }
      keys.clear();
      open = null; final = null; sentAt = null; hud = {}; crews = { A: null, B: null }; myLoaded = null; myStatus = "ready";
      teardown();
      if (fx) { fx.dispose(); fx = null; }
      APP.world.follow(null);
      APP.world.sunFollow(false);
      APP.world.setHomeVisible(true);
    },
    onNaval,
    onReply,
    update() {},
    /** 測試與除錯用。 */
    debug() {
      const s = t => ships[t] && { x: ships[t].x, z: ships[t].z, h: ships[t].h, hp: ships[t].data.hp, max_hp: ships[t].data.max_hp, captain: ships[t].data.captain };
      return {
        team: myTeam, captain: amCaptain(), status: myStatus, loaded: myLoaded, ships: { A: s("A"), B: s("B") }, crews,
        inArc: !!(ships.A && ships.B && inArc(ships[myTeam], ships[other(myTeam)])),
        open: open && { qid: open.qid, action: open.action, phase: open.phase, type: open.q && open.q.type, result: open.result || null },
        final, remaining: (endAt - performance.now()) / 1000,
      };
    },
    /** 測試用：把我方的船擺到敵船側面（相距 18）。 */
    debugAim() {
      const s = ships[myTeam], e = ships[other(myTeam)];
      if (!s || !e || !amCaptain()) return false;
      s.x = e.x; s.z = e.z + 18; s.h = 0; s.speed = 0;
      s.tx = s.x; s.tz = s.z; s.th = s.h;
      lastSent = 0; sentAt = null;
      APP.api.seaSteer(+s.x.toFixed(2), +s.z.toFixed(2), 0);
      return true;
    },
  };
})();
