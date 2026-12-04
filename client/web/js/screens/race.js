/* 寶藏競速島（specs/race.md）：2–6 人各自為戰。島上每隔幾秒冒出寶箱，走過去按 Enter 打開、答題並選信心；
 * 第一個答對的人拿走寶箱，答錯依信心扣分。10 分鐘後看排行榜。
 *
 * 畫面只顯示 Server 推送的狀態（RACE_*）：位置以 RACE_MOVE 送出，Server 會限制速度與範圍。
 * 題目卡沿用島嶼探險的樣式（.deckpanel.exp-panel、.choices、.exp-bet……）。
 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui, F = window.FEYN, T = THREE;
  APP.screens = APP.screens || {};

  const SPEED = 7.5, SEND_MS = 100, ISLE_R = 30;
  const CAM = { r: 21, az: 0, pol: 0.92 };
  const COLORS = [0x3b6fd1, 0x2f9e6e, 0x9b59b6, 0xd35400, 0x16a085, 0xc0392b];
  const TIER = {
    wood: { name: "木箱", icon: "📦", body: 0x9a6a3a, trim: 0x4a2e16, glow: 0xffc870 },
    silver: { name: "銀箱", icon: "🥈", body: 0xb9c3cc, trim: 0x5d6873, glow: 0xbfe2ff },
    gold: { name: "金箱", icon: "👑", body: 0xe3b23c, trim: 0x7a4c0c, glow: 0xffe27a },
  };
  const QTYPE = {
    fog: { name: "拆", desc: "找出錯的那一句" }, chain: { name: "因果鏈", desc: "把步驟排成正確順序" },
    quiz: { name: "快問快答", desc: "是非或選擇" }, scenario: { name: "應用", desc: "新情境的選擇題" },
  };
  const BETS = [
    { level: 1, title: "不太確定", gain: "答對：寶箱分 +1", loss: "答錯不扣" },
    { level: 2, title: "大概懂", gain: "答對：寶箱分 +2", loss: "答錯 −1" },
    { level: 3, title: "非常確定", gain: "答對：寶箱分 +3", loss: "答錯 −3" },
  ];
  const VERDICT = {
    ok: { icon: "🏆", text: "答對了，寶箱是你的！", color: 0x3fbf6f },
    partial: { icon: "🟨", text: "部分正確（寶箱沒拿到）", color: 0xe8c547 },
    wrong: { icon: "❌", text: "不對喔", color: 0xe05555 },
    taken: { icon: "💨", text: "被別人搶先答對了", color: 0x9aa3ad },
    timeout: { icon: "⏰", text: "時間到了", color: 0x9aa3ad },
    gone: { icon: "🌫️", text: "寶箱不見了", color: 0x9aa3ad },
  };
  const RULES = [
    "島上每隔幾秒會冒出一個寶箱：📦 木箱 1 分、🥈 銀箱 2 分、👑 金箱 3 分（題目也比較難）。",
    "走到寶箱旁邊按 Enter 打開，30 秒內作答，並選信心 1–3。",
    "第一個答對的人拿走寶箱：寶箱分＋信心分（1／2／3）。",
    "答錯依信心扣分（0／−1／−3），而且不能再開這個寶箱；被別人先答對，你這題不加不扣。",
    "照實選信心最划算：沒把握押 1，扣分最少。",
    "10 分鐘後依分數排名；答錯的題目會在結算時給你正確說法。",
  ];

  let info = null, isle = null, heightAt = () => 0, me = null, others = new Map(), chests = new Map(), keys = new Set();
  let unframe = null, lastT = 0, lastSent = 0, sentAt = null, active = false, near = null, open = null, final = null;
  let scores = [], endAt = 0, hud = {}, locked = new Set(), pending = [];

  const hash = s => { let h = 7; for (const c of String(s)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h; };
  const myName = () => (info && info.me) || (APP.store.state || {}).user;
  const typing = () => { const a = document.activeElement; return a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName); };
  const modalOpen = () => document.getElementById("modal").classList.contains("open");
  const angleLerp = (a, b, k) => { const d = Math.atan2(Math.sin(b - a), Math.cos(b - a)); return a + d * k; };
  const signed = n => (n > 0 ? `+${n}` : n < 0 ? `−${-n}` : "±0");
  const later = (ms, fn) => pending.push(setTimeout(fn, ms));
  const mmss = s => { s = Math.max(0, Math.ceil(s)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
  const busy = () => !!open || !!final;

  // ================================================================== 3D
  function mat(color, o) { return new T.MeshStandardMaterial(Object.assign({ color, flatShading: true, roughness: 0.7 }, o || {})); }

  function chestModel(tier) {
    const t = TIER[tier] || TIER.wood, g = new T.Group(), s = tier === "gold" ? 1.25 : tier === "silver" ? 1.1 : 1;
    const metal = tier === "wood" ? {} : { metalness: 0.65, roughness: 0.35 };
    const body = new T.Mesh(new T.BoxGeometry(1.0, 0.6, 0.7), mat(t.body, metal));
    body.position.y = 0.3;
    body.castShadow = true;
    g.add(body);
    for (const y of [0.12, 0.48]) {
      const band = new T.Mesh(new T.BoxGeometry(1.04, 0.07, 0.74), mat(t.trim, { metalness: 0.5 }));
      band.position.y = y;
      g.add(band);
    }
    const lid = new T.Group();
    lid.position.set(0, 0.6, -0.35);
    const top = new T.Mesh(new T.CylinderGeometry(0.35, 0.35, 1.0, 12, 1, false, 0, Math.PI), mat(t.body, metal));
    top.rotation.z = Math.PI / 2;
    top.position.z = 0.35;
    top.castShadow = true;
    lid.add(top);
    const lock = new T.Mesh(new T.BoxGeometry(0.16, 0.2, 0.06), mat(0xd4a640, { metalness: 0.8, roughness: 0.3 }));
    lock.position.set(0, -0.05, 0.71);
    lid.add(lock);
    g.add(lid);
    const glow = F.createGlow(t.glow, 2.6, 0.55);
    glow.position.y = 0.7;
    g.add(glow);
    const beam = new T.Mesh(new T.CylinderGeometry(0.09, 0.22, 9, 8, 1, true),
      new T.MeshBasicMaterial({ color: t.glow, transparent: true, opacity: 0.28, depthWrite: false, blending: T.AdditiveBlending }));
    beam.position.y = 5;
    g.add(beam);
    g.scale.setScalar(s);
    g.userData.lid = lid;
    g.userData.glow = glow;
    return g;
  }

  function makeAvatar(user, mine) {
    const color = mine ? 0xe2a73c : COLORS[hash(user) % COLORS.length];
    const av = F.createAvatar({ color, seed: hash(user) % 97, name: mine ? `${user}（你）` : user });
    av.userData.setActive && av.userData.setActive(mine);
    av.scale.setScalar(1.25);
    APP.world.scene.add(av);
    return { user, obj: av, x: 0, z: 0, h: 0, tx: 0, tz: 0, th: 0, walk: 0 };
  }

  function build(p) {
    teardown();
    info = p;
    isle = F.createIsland({ radius: ISLE_R, height: 0.7, hill: 1.1, seed: (p.seed % 997) + 3, palms: 16, bushes: 26, rocks: 18, decor: 40 });
    heightAt = isle.userData.heightAt || (() => 0);
    APP.world.scene.add(isle);
    APP.world.setHomeVisible(false);
    APP.world.sunFollow(true);
    const mine = (p.players || []).find(x => x.user === p.me) || { x: 0, z: 0, heading: 0 };
    me = makeAvatar(p.me, true);
    place(me, mine.x, mine.z, mine.heading);
    scores = p.players || [];
    scores.forEach(o => upsertOther(o));
    (p.chests || []).forEach(c => upsertChest(c, false));
    endAt = performance.now() + (p.remaining || 0) * 1000;
    followMe();
    paintBoard();
    if (p.current) openPanel(p.current);
    banner("🏆 寶藏競速島", `${p.pack_title || ""}・${Math.round((p.duration || 600) / 60)} 分鐘，先答對的人拿走寶箱！`);
  }

  function teardown() {
    chests.forEach(c => { c.label.remove(); APP.world.scene.remove(c.obj); });
    chests.clear();
    others.forEach(o => APP.world.scene.remove(o.obj));
    others.clear();
    if (me) APP.world.scene.remove(me.obj);
    if (isle) APP.world.scene.remove(isle);
    isle = null; me = null; info = null;
  }

  function place(p, x, z, h) {
    p.x = p.tx = x; p.z = p.tz = z; p.h = p.th = h || 0;
    p.obj.position.set(x, heightAt(x, z), z);
    p.obj.rotation.y = p.h;
  }

  function upsertOther(p) {
    if (!isle || p.user === myName()) return;
    let o = others.get(p.user);
    if (!o) {
      o = makeAvatar(p.user, false);
      others.set(p.user, o);
      place(o, p.x, p.z, p.heading);
    } else { o.tx = p.x; o.tz = p.z; o.th = p.heading; }
    o.obj.visible = p.online !== false;
  }

  function chestLabel(c) {
    const t = TIER[c.data.tier] || TIER.wood, who = (c.data.opened_by || []).filter(u => u !== myName());
    const lock = locked.has(c.data.chest_id) ? "🔒 " : "";
    return `${lock}${t.icon} <b>${t.name}</b> +${c.data.value}${who.length ? `<br><small>🔓 ${who.map(ui.esc).join("、")} 在答</small>` : ""}`;
  }

  function upsertChest(data, animate = true) {
    if (!isle) return;
    let c = chests.get(data.chest_id);
    if (!c) {
      const obj = chestModel(data.tier);
      obj.position.set(data.x, heightAt(data.x, data.z) - (animate ? 1.2 : 0), data.z);
      obj.rotation.y = (hash(data.chest_id) % 628) / 100;
      APP.world.scene.add(obj);
      c = { obj, data, rise: animate ? 0 : 1, label: ui.label3d(obj, "", { offset: 2.0 }) };
      c.label.node.classList.add("exp-label");
      chests.set(data.chest_id, c);
      if (animate && me && Math.hypot(data.x - me.x, data.z - me.z) < 20) burstAt(data.x, data.z, TIER[data.tier].glow, 0.6);
    }
    c.data = data;
    c.label.set(chestLabel(c));
  }

  function removeChest(id, by) {
    const c = chests.get(id);
    if (!c) return;
    if (by) burstAt(c.data.x, c.data.z, TIER[c.data.tier].glow, 1);
    c.label.remove();
    APP.world.scene.remove(c.obj);
    chests.delete(id);
  }

  function burstAt(x, z, color, dy = 1.2) {
    const b = F.createBurst(color, { count: 40 });
    b.position.set(x, heightAt(x, z) + dy, z);
    APP.world.scene.add(b);
  }

  // ================================================================== 每一幀
  function frame(t, now) {
    const dt = Math.min(0.1, lastT ? (now - lastT) / 1000 : 0.016);
    lastT = now;
    if (!isle || !me) return;
    if (!busy()) {
      let dx = 0, dz = 0;
      if (keys.has("w") || keys.has("arrowup")) dz -= 1;
      if (keys.has("s") || keys.has("arrowdown")) dz += 1;
      if (keys.has("a") || keys.has("arrowleft")) dx -= 1;
      if (keys.has("d") || keys.has("arrowright")) dx += 1;
      if (dx || dz) {
        const len = Math.hypot(dx, dz), step = SPEED * dt;
        let nx = me.x + dx / len * step, nz = me.z + dz / len * step;
        const r = Math.hypot(nx, nz), lim = (info.radius || 26) - 0.2;
        if (r > lim) { nx = nx * lim / r; nz = nz * lim / r; }
        me.x = nx; me.z = nz;
        me.h = angleLerp(me.h, Math.atan2(dx, dz), 1 - Math.exp(-dt * 14));
        me.walk += dt * 11;
      } else me.walk = 0;
      if (now - lastSent > SEND_MS) {
        const moved = !sentAt || Math.abs(sentAt.x - me.x) > 0.04 || Math.abs(sentAt.z - me.z) > 0.04 || Math.abs(sentAt.h - me.h) > 0.05;
        if (moved) {
          lastSent = now;
          sentAt = { x: me.x, z: me.z, h: me.h };
          APP.api.raceMove(+me.x.toFixed(2), +me.z.toFixed(2), +me.h.toFixed(3));
        }
      }
    }
    me.obj.position.set(me.x, heightAt(me.x, me.z) + Math.abs(Math.sin(me.walk)) * 0.12, me.z);
    me.obj.rotation.y = me.h;
    const k = 1 - Math.exp(-dt * 8);
    others.forEach(o => {
      const moving = Math.hypot(o.tx - o.x, o.tz - o.z) > 0.05;
      o.x += (o.tx - o.x) * k; o.z += (o.tz - o.z) * k; o.h = angleLerp(o.h, o.th, k);
      o.walk = moving ? o.walk + dt * 11 : 0;
      o.obj.position.set(o.x, heightAt(o.x, o.z) + Math.abs(Math.sin(o.walk)) * 0.12, o.z);
      o.obj.rotation.y = o.h;
    });
    chests.forEach(c => {
      c.rise = Math.min(1, c.rise + dt * 1.5);
      const y = heightAt(c.data.x, c.data.z) - (1 - c.rise) * 1.2;
      c.obj.position.y = y + Math.sin(t * 2 + c.obj.rotation.y) * 0.05;
      const opened = (c.data.opened_by || []).length > 0;
      c.obj.userData.lid.rotation.x += ((opened ? -1.1 : 0) - c.obj.userData.lid.rotation.x) * k;
      c.obj.userData.glow.material.opacity = 0.4 + Math.sin(t * 3 + c.obj.rotation.y) * 0.15;
      const d = Math.hypot(c.data.x - me.x, c.data.z - me.z);
      c.label.node.style.opacity = d < 22 ? "1" : "0.35";
    });
    paintPrompt();
    paintTimer();
    if (open && hud.left) {
      const s = Math.max(0, (open.deadline - now) / 1000);
      hud.left.textContent = `⏳ ${Math.ceil(s)} 秒`;
      hud.left.classList.toggle("urgent", s < 8);
    }
  }

  function nearest() {
    if (!me || busy()) return null;
    let best = null, bd = (info.reach || 3) - 0.2;
    chests.forEach(c => {
      if (locked.has(c.data.chest_id)) return;
      const d = Math.hypot(c.data.x - me.x, c.data.z - me.z);
      if (d < bd) { bd = d; best = c; }
    });
    return best;
  }

  function paintPrompt() {
    near = nearest();
    const html = near ? `${TIER[near.data.tier].icon} 按 <kbd>Enter</kbd> 打開${TIER[near.data.tier].name}（+${near.data.value}）` : "";
    if (!hud.prompt) return;
    if (hud.prompt._html !== html) { hud.prompt.innerHTML = html; hud.prompt._html = html; }
    hud.prompt.style.display = html ? "" : "none";
  }

  function paintTimer() {
    if (!hud.timer || !info) return;
    const s = final ? 0 : (endAt - performance.now()) / 1000;
    const text = `⏱ ${mmss(s)}`;
    if (hud.timer._t !== text) { hud.timer.textContent = text; hud.timer._t = text; hud.timer.classList.toggle("urgent", s < 60); }
  }

  // ================================================================== 相機、輸入
  const camAt = new T.Vector3();
  function followMe() {
    APP.world.follow(() => (me ? camAt.set(me.x, heightAt(me.x, me.z) + 0.8, me.z) : null));
    APP.world.flyTo({ target: [me.x, 1, me.z], ...CAM }, 1200, { sway: false, orbit: true });
  }

  function onKey(e) {
    if (!active || typing() || modalOpen()) return;
    const k = e.key.toLowerCase();
    if (["w", "a", "s", "d", "arrowup", "arrowdown", "arrowleft", "arrowright"].includes(k)) {
      if (busy()) return;
      e.preventDefault();
      if (e.type === "keydown") keys.add(k); else keys.delete(k);
    } else if (e.type === "keydown" && k === "enter" && !busy() && near) {
      e.preventDefault();
      keys.clear();
      openChest(near.data.chest_id);
    } else if (e.type === "keydown" && k === "escape" && open && open.phase === "question") {
      e.preventDefault();
      giveUp();
    }
  }
  const onBlur = () => keys.clear();

  function banner(title, sub, ms = 2600) {
    const node = ui.mount(ui.el("div.title.exp-banner", [ui.el("h1", title), sub ? ui.el("p", sub) : null]));
    later(ms, () => { node.style.transition = "opacity .8s"; node.style.opacity = "0"; });
    later(ms + 900, () => node.remove());
  }

  // ================================================================== 寶箱題目
  function openChest(id) {
    APP.api.send("RACE_OPEN", { chest_id: id }).then(err => { if (err) ui.toast(err, "error"); });
  }

  function openPanel(v) {
    keys.clear();
    open = { chest_id: v.chest_id, tier: v.tier, value: v.value, q: v.question, deadline: performance.now() + (v.seconds || 30) * 1000,
             answer: null, level: 0, phase: "question" };
    renderPanel();
  }

  function closePanel() {
    open = null;
    hud.cardKey = null;
    if (hud.panel) { hud.panel.remove(); hud.panel = null; }
    hud.left = null;
  }

  function giveUp() {
    if (!open) return;
    const id = open.chest_id;
    locked.add(id);
    closePanel();
    APP.api.send("RACE_CLOSE", { chest_id: id });
    const c = chests.get(id);
    if (c) c.label.set(chestLabel(c));
  }

  function renderPanel() {
    const { el, button } = ui;
    if (!open) return;
    if (!hud.panel) hud.panel = ui.mount(el("div.deckpanel.exp-panel.exp-side.race-panel"));
    const panel = hud.panel, t = TIER[open.tier] || TIER.wood;
    panel.innerHTML = "";
    const q = open.q, qt = q && QTYPE[q.type];
    panel.appendChild(el("div.decktitle", [el("span", t.icon), `${t.name}（+${open.value}）`, qt ? el("span.tag.v-pending", `${qt.name}・${qt.desc}`) : null]));
    const key = `${open.chest_id}|${open.phase}`, same = hud.cardKey === key;
    hud.cardKey = key;
    const card = el(same ? "div.cardx.still" : "div.cardx.in");
    panel.appendChild(card);
    const head = (kicker, title) => el("div.cardhead", [el("div.cardicon", t.icon), el("div", [el("div.kicker", kicker), el("div.cardtitle", title)])]);
    const nav = (...btns) => el("div.cardnav", btns);
    if (open.phase === "result") return renderResult(card, head, nav);
    if (open.phase === "wait") {
      card.append(head("判定中", "鑰匙轉動中……"), el("div.exp-spinner"));
      return;
    }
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
    card.append(problem, nav(el("div.row", [button("放棄", giveUp, "small ghost"), hud.left]), button("開箱 ▸", () => submit(problem), "small")));
  }

  function betRow() {
    const { el } = ui;
    const cur = BETS.find(b => b.level === open.level);
    const boxes = BETS.map(b => el("button.exp-bet" + (open.level === b.level ? ".sel" : ""), {
      type: "button", title: `${b.gain}・${b.loss}`, onclick: () => { open.level = b.level; renderPanel(); },
    }, [el("b", String(b.level)), b.title]));
    return el("div.exp-betbox", [
      el("div.exp-betrow", [el("span.exp-betlabel", "信心"), el("div.exp-bets", boxes)]),
      el("div.exp-betinfo", cur ? `${cur.gain}・${cur.loss}` : "越有把握，答對拿越多分，答錯也扣越多。照實選最划算。"),
    ]);
  }

  function ready() {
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
    const why = ready();
    if (why) { problem.textContent = why; return; }
    const payload = { chest_id: open.chest_id, level: open.level, answer: open.answer };
    open.phase = "wait";
    renderPanel();
    APP.api.send("RACE_ANSWER", payload).then(err => {
      if (err && open) { open.phase = "question"; renderPanel(); ui.toast(err, "error"); }
    });
  }

  function onResult(r) {
    if (r.verdict === "closed") return;
    if (r.verdict !== "taken" && r.verdict !== "ok") locked.add(r.chest_id);
    const c = chests.get(r.chest_id);
    if (c) c.label.set(chestLabel(c));
    if (!open || open.chest_id !== r.chest_id) {
      if (r.verdict === "taken" || r.verdict === "timeout") ui.toast(`${VERDICT[r.verdict].icon} ${VERDICT[r.verdict].text}`);
      return;
    }
    open.result = r;
    open.phase = "result";
    if (r.verdict === "ok" && me) burstAt(me.x, me.z, 0xffe27a, 1.6);
    renderPanel();
  }

  function renderResult(card, head, nav) {
    const { el, button } = ui;
    const r = open.result, v = VERDICT[r.verdict] || VERDICT.wrong, q = open.q;
    card.classList.add(r.verdict === "ok" ? "gold" : r.verdict === "wrong" ? "crack" : "x");
    if (r.verdict === "wrong") card.classList.add("shake");
    card.append(head(open.level ? `信心 ${open.level}・${BETS[open.level - 1].title}` : "", `${v.icon} ${v.text}`));
    if (["ok", "partial", "wrong"].includes(r.verdict)) {
      card.append(el("div.row.wrap", { style: { margin: "4px 0 8px" } }, [
        el("span.exp-gain.pop" + (r.points < 0 ? ".loss" : ""), `${signed(r.points)} 分`), el("span.muted", `目前 ${r.score} 分`)]));
    }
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
    if (r.verdict !== "ok" && r.verdict !== "taken" && r.correction) {
      card.append(el("label", "正確說法"), el("div.item.static", [r.correction, r.source ? el("div.muted", `出處：${r.source}`) : null]));
    }
    if (r.verdict === "wrong" && open.level >= 2) card.append(el("div.muted", { style: { marginTop: "6px" } }, "📜 這題記進錯題本了，之後可以在圖書塔複習。"));
    card.append(nav(el("span"), button("繼續尋寶 ▸", closePanel, "small")));
  }

  // ================================================================== 排行榜、結算
  function paintBoard() {
    if (!hud.board) return;
    const { el } = ui;
    const rows = [...scores].sort((a, b) => b.score - a.score || b.chests - a.chests || a.user.localeCompare(b.user));
    hud.board.innerHTML = "";
    hud.board.append(el("div.race-boardtitle", "🏆 排行"), ...rows.map((p, i) => el("div.exp-teamrow" + (p.user === myName() ? ".me" : ""), [
      el("span", `${["🥇", "🥈", "🥉"][i] || `${i + 1}.`} ${p.user}${p.online === false ? " 💤" : ""}`),
      el("span", [el("b", String(p.score)), el("small", `　📦${p.chests}`)]),
    ])));
    const mine = rows.find(p => p.user === myName());
    if (hud.score && mine) hud.score.innerHTML = `💰 <b>${mine.score}</b> 分・📦 ${mine.chests}`;
  }

  function showEnd(p) {
    final = p;
    closePanel();
    keys.clear();
    const { el, button } = ui;
    const board = p.leaderboard || [];
    const mine = board.find(r => r.user === myName());
    if (mine && mine.rank === 1 && me) for (let i = 0; i < 4; i++) later(i * 350, () => burstAt(me.x + (i - 1.5), me.z, [0xffe27a, 0x7fd4ff, 0xff9a9a, 0x9affc0][i], 2));
    if (hud.end) hud.end.remove();
    const medal = r => ["🥇", "🥈", "🥉"][r - 1] || `${r}.`;
    const table = el("div.race-final", board.map(r => el("div.race-finalrow" + (r.user === myName() ? ".me" : ""), [
      el("span.rk", medal(r.rank)), el("span.nm", r.user + (r.left ? "（已離開）" : "")),
      el("span", `${r.score} 分`), el("span.muted", `📦 ${r.chests}・答對 ${r.correct}/${r.answers}`),
    ])));
    const parts = [el("h2", mine ? `${medal(mine.rank)} 第 ${mine.rank} 名・${mine.score} 分` : "比賽結束"), table];
    if ((p.feedback || []).length) parts.push(el("label", "這一場"), el("ul.race-feedback", p.feedback.map(t => el("li", t))));
    if ((p.mistakes || []).length) {
      parts.push(el("details.race-mistakes", [el("summary", `📜 答錯的 ${p.mistakes.length} 題（看正確說法）`),
        ...p.mistakes.map(m => el("div.item.static", [el("div.muted", m.prompt || ""), el("div", `✔ ${m.correction || ""}`), m.source ? el("div.muted", `出處：${m.source}`) : null]))]));
    }
    parts.push(el("div.row.between", { style: { marginTop: "12px" } }, [
      el("span.muted", p.xp ? `獲得 ${p.xp} 光點` : ""), button("回到港口 ▸", () => APP.api.leaveRoom()),
    ]));
    hud.end = ui.mount(el("div.board.race-end.fade-in", parts));
  }

  // ================================================================== Server 訊息
  function onRace(ev) {
    const p = ev.payload || {};
    switch (ev.type) {
      case "RACE_START":
        final = null; locked = new Set(); closePanel();
        if (hud.end) { hud.end.remove(); hud.end = null; }
        ui.veil(null);
        build(p);
        break;
      case "RACE_POS": {
        const o = others.get(p.user);
        if (o) { o.tx = p.x; o.tz = p.z; o.th = p.heading; }
        else upsertOther({ ...p, online: true });
        break;
      }
      case "RACE_CHEST": upsertChest(p.chest); break;
      case "RACE_CHEST_GONE": {
        removeChest(p.chest_id, p.by);
        if (p.by && p.by !== myName()) {
          const c = TIER[p.tier] || TIER.wood;
          ui.toast(`${c.icon} ${p.by} 拿走了${c.name}（${signed(p.points)}）`);
        }
        if (open && open.chest_id === p.chest_id && open.phase === "question" && !p.by) {
          open.result = { chest_id: p.chest_id, verdict: "gone" }; open.phase = "result"; renderPanel();
        }
        break;
      }
      case "RACE_RESULT": onResult(p); break;
      case "RACE_SCORES":
        scores = p.players || [];
        scores.forEach(o => upsertOther(o));
        others.forEach((o, u) => { if (!scores.find(s => s.user === u)) { APP.world.scene.remove(o.obj); others.delete(u); } });
        paintBoard();
        break;
      case "RACE_END":
        if (p.leaderboard) scores = p.leaderboard.map(r => ({ user: r.user, score: r.score, chests: r.chests, online: !r.left }));
        paintBoard();
        showEnd(p);
        break;
    }
  }

  function onReply(ev) {
    if (ev.action === "RACE_OPEN" && ev.ok) openPanel(ev.payload);
  }

  // ================================================================== 畫面
  function render() {
    const { el, button } = ui;
    ui.mount(el("div.chip.exp-zone", { html: "🏆 <b>寶藏競速島</b>" }));
    hud.timer = ui.mount(el("div.chip.race-timer", "⏱ --:--"));
    hud.score = ui.mount(el("div.chip.race-score", "💰 0 分"));
    hud.board = ui.mount(el("div.exp-team.race-board"));
    hud.prompt = ui.mount(el("div.chip.race-prompt"));
    hud.prompt.style.display = "none";
    ui.mount(el("div.exp-buttons", [
      APP.lantern(),
      APP.gfx ? APP.gfx.button() : null,
      button("規則", showRules, "small ghost"),
      button("離開", confirmLeave, "small ghost"),
    ]));
    ui.mount(el("div.chip.exp-help", { html: "🧭 <kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd>／方向鍵 移動・靠近寶箱按 <kbd>Enter</kbd>・<kbd>Esc</kbd> 放棄・拖曳環視" }));
  }

  function showRules() {
    ui.modal("規則卡：寶藏競速島", ui.el("ol", { style: { lineHeight: 1.8, paddingLeft: "20px" } }, RULES.map(r => ui.el("li", r))));
  }
  function confirmLeave() {
    if (final) return APP.api.leaveRoom();
    ui.modal("離開寶藏島？", ui.el("p", "比賽還在進行；離開後不能再回來，這一場也不會計分。"),
      [{ text: "留下來", cls: "ghost" }, { text: "離開", onclick: () => APP.api.leaveRoom() }]);
  }

  APP.screens.race = {
    enter() {
      active = true;
      render();
      window.addEventListener("keydown", onKey);
      window.addEventListener("keyup", onKey);
      window.addEventListener("blur", onBlur);
      unframe = APP.world.onFrame(frame);
      const cached = APP.store.race;
      if (cached && cached.start) {
        onRace({ type: "RACE_START", payload: cached.start });
        if (cached.end) onRace({ type: "RACE_END", payload: cached.end });
      } else ui.veil("🏆 正在駛向寶藏島……");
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
      closePanel();
      final = null; near = null; sentAt = null; hud = {}; locked = new Set(); scores = [];
      teardown();
      APP.world.follow(null);
      APP.world.sunFollow(false);
      APP.world.setHomeVisible(true);
    },
    onRace,
    onReply,
    update() {},
    /** 測試與除錯用。 */
    debug() {
      return {
        me: me && { x: me.x, z: me.z }, near: near && near.data.chest_id, open: open && { chest_id: open.chest_id, phase: open.phase, type: open.q && open.q.type, result: open.result || null },
        chests: [...chests.values()].map(c => c.data), scores, final, locked: [...locked], remaining: (endAt - performance.now()) / 1000,
      };
    },
    /** 測試用：瞬間移動到某個寶箱旁邊。 */
    debugWarp(id) {
      const c = chests.get(id);
      if (!c || !me) return false;
      place(me, c.data.x, c.data.z + 1.5, Math.PI);
      lastSent = 0; sentAt = null;
      APP.api.raceMove(+me.x.toFixed(2), +me.z.toFixed(2), +me.h.toFixed(3));
      return true;
    },
  };
})();
