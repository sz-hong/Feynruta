/* 港口裡的船（client-ui §1.1、protocol §4.4）。
 *
 * 每個在大廳的玩家有一艘船：自己的船用 WASD／方向鍵操控，位置每 0.1 秒同步給 Server；
 * 別人的船由 Server 推送 BOAT_UPDATE，在這裡平滑地移過去。靠近島時按 Enter 登島。
 *
 *   APP.harbor.start({ obstacles: () => [{x, z, r, name, act}] })   進入大廳
 *   APP.harbor.stop()                                               離開大廳
 *   APP.harbor.onHarbor(ev) / onBoat(ev)                            Server 事件
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const F = window.FEYN;

  // 海面範圍（與 backend/game/harbor.py 一致）
  const SEA = { x0: -50, x1: 50, z0: -50, z1: 24 };
  const MAIN_ISLANDS = [{ x: -11.5, z: 0, r: 5.6 }, { x: 11.5, z: 0, r: 5.6 }];
  const MAX_SPEED = 10, REVERSE = 4, ACCEL = 9, DRAG = 3.5, TURN = 1.9, BOAT_R = 1.1, SEND_MS = 100, NEAR = 3.2;
  const COLORS = [0x3b6fd1, 0x2f9e6e, 0x9b59b6, 0xd35400, 0x16a085, 0xc0392b, 0x7f8c8d, 0x8e6b3a];

  let group = null, me = null, others = new Map(), keys = new Set(), unframe = null, lastT = 0, lastSent = 0, sentAt = null;
  let opts = null, prompt = null, near = null, help = null, active = false;

  const hash = s => { let h = 7; for (const c of String(s)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h; };
  const typing = () => { const a = document.activeElement; return a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName); };
  const modalOpen = () => document.getElementById("modal").classList.contains("open");
  const angleLerp = (a, b, k) => { const d = Math.atan2(Math.sin(b - a), Math.cos(b - a)); return a + d * k; };

  function makeBoat(user, mine) {
    const boat = F.createBoat({ y: 0.05, color: mine ? 0xe2a73c : COLORS[hash(user) % COLORS.length] });
    boat.scale.setScalar(1.35);
    const holder = new THREE.Group();
    holder.add(boat);
    if (mine) {
      const ring = F.createGlow(0xffd77a, 3.4, 0.35);
      ring.position.y = 0.2;
      holder.add(ring);
    }
    group.add(holder);
    const label = APP.ui.label3d(holder, mine ? `⛵ <b>${APP.ui.esc(user)}</b>（你）` : `⛵ ${APP.ui.esc(user)}`, { offset: 3.6 });
    if (mine) label.node.style.borderColor = "#e2b44c";
    return { obj: holder, label, x: 0, z: 0, h: 0, tx: 0, tz: 0, th: 0, speed: 0 };
  }

  function place(b, x, z, h) {
    b.x = b.tx = x; b.z = b.tz = z; b.h = b.th = h;
    b.obj.position.set(x, 0, z);
    b.obj.rotation.y = h;
  }

  function removeBoat(b) {
    if (!b) return;
    b.label.remove();
    group && group.remove(b.obj);
  }

  /** 把船推出島與海面邊界。 */
  function collide(b) {
    const obs = MAIN_ISLANDS.concat(opts && opts.obstacles ? opts.obstacles() : []);
    for (const o of obs) {
      const dx = b.x - o.x, dz = b.z - o.z, d = Math.hypot(dx, dz), min = o.r + BOAT_R;
      if (d < min) {
        const k = d > 1e-4 ? min / d : 1;
        b.x = o.x + (d > 1e-4 ? dx : 1) * k;
        b.z = o.z + (d > 1e-4 ? dz : 0) * k;
        b.speed *= 0.3;
      }
    }
    const cx = Math.max(SEA.x0, Math.min(SEA.x1, b.x)), cz = Math.max(SEA.z0, Math.min(SEA.z1, b.z));
    if (cx !== b.x || cz !== b.z) { b.x = cx; b.z = cz; b.speed *= 0.3; }
  }

  function nearest() {
    if (!me || !opts || !opts.obstacles) return null;
    let best = null, bd = Infinity;
    for (const o of opts.obstacles()) {
      if (!o.act) continue;
      const d = Math.hypot(me.x - o.x, me.z - o.z) - o.r - BOAT_R;
      if (d < NEAR && d < bd) { bd = d; best = o; }
    }
    return best;
  }

  function paintPrompt() {
    const n = nearest();
    if ((n && n.name) === (near && near.name)) { near = n; return; }   // obstacles() 每次產生新物件，用名字比較
    near = n;
    if (prompt) { prompt.remove(); prompt = null; }
    if (n) prompt = APP.ui.mount(APP.ui.el("div.chip.harbor-prompt", { html: `⚓ 靠近 <b>${n.name}</b>　按 <kbd>Enter</kbd> 登島`, onclick: () => near && near.act() }));
  }

  function frame(t, now) {
    const dt = Math.min(0.1, lastT ? (now - lastT) / 1000 : 0.016);
    lastT = now;
    if (me) {
      const fwd = keys.has("w") || keys.has("arrowup"), back = keys.has("s") || keys.has("arrowdown");
      const left = keys.has("a") || keys.has("arrowleft"), right = keys.has("d") || keys.has("arrowright");
      if (fwd) me.speed = Math.min(MAX_SPEED, me.speed + ACCEL * dt);
      else if (back) me.speed = Math.max(-REVERSE, me.speed - ACCEL * dt);
      else me.speed -= Math.sign(me.speed) * Math.min(Math.abs(me.speed), DRAG * dt);
      const steer = (left ? 1 : 0) - (right ? 1 : 0);
      if (steer) me.h += steer * TURN * dt * (me.speed < 0 ? -1 : 1) * Math.min(1, 0.35 + Math.abs(me.speed) / MAX_SPEED);
      me.x += Math.cos(me.h) * me.speed * dt;
      me.z += -Math.sin(me.h) * me.speed * dt;
      collide(me);
      me.obj.position.set(me.x, 0, me.z);
      me.obj.rotation.y = me.h;
      me.obj.rotation.z = -steer * Math.min(0.18, Math.abs(me.speed) * 0.02);   // 轉彎時船身傾斜
      if (now - lastSent > SEND_MS) {
        const moved = !sentAt || Math.abs(sentAt.x - me.x) > 0.05 || Math.abs(sentAt.z - me.z) > 0.05 || Math.abs(sentAt.h - me.h) > 0.02;
        if (moved) {
          lastSent = now;
          sentAt = { x: me.x, z: me.z, h: me.h };
          APP.api.boatMove(+me.x.toFixed(2), +me.z.toFixed(2), +me.h.toFixed(3));
        }
      }
      paintPrompt();
    }
    const k = 1 - Math.exp(-dt * 8);
    others.forEach(b => {
      b.x += (b.tx - b.x) * k;
      b.z += (b.tz - b.z) * k;
      b.h = angleLerp(b.h, b.th, k);
      b.obj.position.set(b.x, 0, b.z);
      b.obj.rotation.y = b.h;
    });
  }

  function onKey(e) {
    if (!active || typing() || modalOpen()) return;
    const k = e.key.toLowerCase();
    if (["w", "a", "s", "d", "arrowup", "arrowdown", "arrowleft", "arrowright"].includes(k)) {
      e.preventDefault();
      if (e.type === "keydown") keys.add(k); else keys.delete(k);
    } else if (k === "enter" && e.type === "keydown" && near) {
      e.preventDefault();
      keys.clear();
      near.act();
    }
  }
  const onBlur = () => keys.clear();

  APP.harbor = {
    SEA,
    start(o) {
      opts = o || {};
      active = true;
      if (!group) { group = new THREE.Group(); APP.world.scene.add(group); }
      window.addEventListener("keydown", onKey);
      window.addEventListener("keyup", onKey);
      window.addEventListener("blur", onBlur);
      if (!unframe) unframe = APP.world.onFrame(frame);
      help = APP.ui.mount(APP.ui.el("div.chip.harbor-help", { html: "⛵ <kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd>／方向鍵 開船・靠近島按 <kbd>Enter</kbd> 登島" }));
      const at = new THREE.Vector3();
      APP.world.follow(() => (me ? at.set(me.x, 0, me.z) : null));   // 相機以較低的角度跟著自己的船
      APP.api.harborEnter();
    },
    stop() {
      if (!active) return;
      active = false;
      APP.world.follow(null);
      APP.api.harborLeave();
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("keyup", onKey);
      window.removeEventListener("blur", onBlur);
      if (unframe) { unframe(); unframe = null; }
      keys.clear();
      removeBoat(me); me = null;
      others.forEach(removeBoat); others.clear();
      if (group) { APP.world.scene.remove(group); group = null; }
      [prompt, help].forEach(n => n && n.remove());
      prompt = help = near = null;
      sentAt = null;
    },
    /** HARBOR_ENTER 的回覆：自己的船與所有船的快照。 */
    onHarbor(ev) {
      if (!active || !group) return;
      const user = (ev.me || {}).user;
      if (!me && ev.me) { me = makeBoat(user, true); place(me, ev.me.x, ev.me.z, ev.me.heading); }
      const seen = new Set();
      (ev.boats || []).forEach(b => {
        if (b.user === user) return;
        seen.add(b.user);
        if (!others.has(b.user)) { const o = makeBoat(b.user, false); place(o, b.x, b.z, b.heading); others.set(b.user, o); }
        else Object.assign(others.get(b.user), { tx: b.x, tz: b.z, th: b.heading });
      });
      others.forEach((b, u) => { if (!seen.has(u)) { removeBoat(b); others.delete(u); } });
    },
    /** 別人的船出現、移動或離開。 */
    onBoat(ev) {
      if (!active || !group || (me && ev.user === (APP.store.state || {}).user)) return;
      if (ev.type === "BOAT_LEFT") { removeBoat(others.get(ev.user)); others.delete(ev.user); return; }
      let b = others.get(ev.user);
      if (!b) {
        b = makeBoat(ev.user, false);
        place(b, ev.x, ev.z, ev.heading);
        others.set(ev.user, b);
        if (ev.joined) APP.ui.toast(`⛵ ${ev.user} 駛進了港口`);
        return;
      }
      Object.assign(b, { tx: ev.x, tz: ev.z, th: ev.heading });
    },
    /** 測試與除錯用。 */
    debug() { return { me: me && { x: me.x, z: me.z, h: me.h, speed: me.speed }, others: [...others.keys()], near: near && near.name }; },
  };
})();
