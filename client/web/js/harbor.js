/* 港口裡的船（client-ui §1.1、protocol §4.4）。
 *
 * 每個在大廳的玩家有一艘船：自己的船用 WASD／方向鍵操控，位置每 0.1 秒同步給 Server；
 * 別人的船由 Server 推送（BOAT_UPDATE 進港、BOAT_BATCH 每 0.1 秒合併的位置），在這裡平滑地移過去。靠近島時按 Enter 登島。
 *
 *   APP.harbor.start({ obstacles: () => [{x, z, r, name, act}] })   進入大廳
 *   APP.harbor.stop()                                               離開大廳
 *   APP.harbor.onHarbor(ev) / onBoat(ev)                            Server 事件
 * 右下角的航海地圖顯示海面、所有島（點一下前往）、自己（金色箭頭）與其他船。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const F = window.FEYN;

  // 海面範圍（與 backend/game/harbor.py 一致）
  const SEA = { x0: -50, x1: 50, z0: -50, z1: 24 };
  const MAIN_ISLANDS = [{ x: -11.5, z: 0, r: 5.6 }, { x: 11.5, z: 0, r: 5.6 }];
  const BOAT_R = 1.1, SEND_MS = 100, NEAR = 3.2;
  // 開船手感（client-ui §1.6 F1）：依鏡頭方向移動；放開後以固定減速度停下（最高速時 v²/2·BRAKE ≈ 2.8 ≤ NEAR，0.56 秒停住）
  const MAX_SPEED = 10, ACCEL = 12, BRAKE = 18, TURN_RATE = 4.2, SLOW_NEAR = NEAR + 6, SLOW_K = 0.5;
  const COLORS = [0x3b6fd1, 0x2f9e6e, 0x9b59b6, 0xd35400, 0x16a085, 0xc0392b, 0x7f8c8d, 0x8e6b3a];

  let lean = null;          // 新帳號引導的目標島（v12.3：不再偏移相機，改用邊緣箭頭）
  const GUIDE_AHEAD = 3.2;  // 引導中相機往前看的距離：船落在畫面垂直中間偏下（client-ui §1.5.3）
  let guideArrow = null;
  const _gv = new THREE.Vector3();
  /** 引導箭頭：目標島（光柱底部）不在畫面安全區內時，貼著畫面邊緣指向它；在畫面裡時藏起來（看得到發光的島與光柱）。 */
  function paintGuide() {
    if (!lean || !me) { if (guideArrow) guideArrow.style.display = "none"; return; }
    if (!guideArrow || !guideArrow.isConnected) {
      guideArrow = APP.ui.mount(APP.ui.el("div.guide-arrow", { html: `<span class="ga-tip">➤</span><span class="ga-name">往 🧭 探險港</span>` }));
    }
    const W = window.innerWidth, H = window.innerHeight;
    _gv.set(lean.x, 0, lean.z).project(APP.world.camera);
    let sx = (_gv.x + 1) / 2 * W, sy = (1 - _gv.y) / 2 * H;
    const behind = _gv.z > 1;
    if (behind) { sx = W - sx; sy = H - sy; }
    // 島的中心或它的木牌在畫面裡（頂列以下）：看得到島本身、光柱和木牌，不再疊一個箭頭
    const sign = [...document.querySelectorAll("#labels .label3d")].find(n => n.textContent.includes("探險港") && n.style.visibility !== "hidden" && n.style.display !== "none");
    const sr = sign && sign.getBoundingClientRect();
    const signIn = sr && sr.width && sr.right > 0 && sr.left < W && sr.bottom > 60 && sr.top < H;
    if (signIn || (!behind && sx > 30 && sx < W - 30 && sy > 60 && sy < H - 30)) { guideArrow.style.display = "none"; return; }
    const L = 44, R = W - 44, T = 96, B = H - 90;
    const cx = W / 2, cy = H / 2, dx = sx - cx, dy = sy - cy;
    const k = Math.min(dx ? ((dx > 0 ? R : L) - cx) / dx : Infinity, dy ? ((dy > 0 ? B : T) - cy) / dy : Infinity);
    guideArrow.style.display = "";
    const hw = guideArrow.offsetWidth / 2 + 8, hh = guideArrow.offsetHeight / 2 + 8;   // 整個箭頭（含文字）留在畫面裡
    guideArrow.style.left = Math.round(Math.min(W - hw, Math.max(hw, cx + dx * k))) + "px";
    guideArrow.style.top = Math.round(Math.min(H - hh, Math.max(hh, cy + dy * k))) + "px";
    guideArrow.firstChild.style.transform = `rotate(${Math.atan2(dy, dx)}rad)`;
  }
  let group = null, me = null, others = new Map(), keys = new Set(), unframe = null, lastT = 0, lastSent = 0, sentAt = null;
  let opts = null, prompt = null, near = null, help = null, active = false, map = null, mapAt = 0;
  const harbored = new Set();                  // 這次開啟 Client 後進過港口的帳號（回港時不再套用引導的船頭朝向）
  let sailFrom = null, faceAt = null, firstSpawn = false;          // 情境式提示（client-ui §1.5 G5）：開出 3 單位就算學會開船；faceAt＝第一次登入時船頭朝向的點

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

  /** 有沒有可登島的島在 range 以內（量到岸邊）。 */
  function nearIsle(range) {
    if (!opts || !opts.obstacles) return false;
    return opts.obstacles().some(o => o.act && Math.hypot(me.x - o.x, me.z - o.z) - o.r - BOAT_R < range);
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
    if (opts && opts.onNear) opts.onNear(n);
    if (n && APP.hints.seen("sail")) APP.hints.show("enter", `<kbd>Enter</kbd> 登島`);
    else if (!n) APP.hints.hide("enter");
    if (prompt) { prompt.remove(); prompt = null; }
    if (n) prompt = APP.ui.mount(APP.ui.el("div.chip.harbor-prompt", { html: `⚓ 靠近 <b>${n.name}</b>　按 <kbd>Enter</kbd> 登島`, onclick: () => near && near.act() }));
  }

  function frame(t, now) {
    const dt = Math.min(0.1, lastT ? (now - lastT) / 1000 : 0.016);
    lastT = now;
    if (me) {
      let dx = 0, dz = 0;                      // 畫面座標：右 +x、下 +z
      if (keys.has("w") || keys.has("arrowup")) dz -= 1;
      if (keys.has("s") || keys.has("arrowdown")) dz += 1;
      if (keys.has("a") || keys.has("arrowleft")) dx -= 1;
      if (keys.has("d") || keys.has("arrowright")) dx += 1;
      let steer = 0, target = 0;
      if (dx || dz) {
        const az = APP.world.viewAzimuth(), c = Math.cos(az), s = Math.sin(az);
        [dx, dz] = [dx * c + dz * s, -dx * s + dz * c];          // 轉成世界方向（和探險島走路一樣）
        const want = Math.atan2(-dz, dx), diff = Math.atan2(Math.sin(want - me.h), Math.cos(want - me.h));
        const turn = Math.sign(diff) * Math.min(Math.abs(diff), TURN_RATE * dt);
        me.h += turn;
        steer = turn / Math.max(1e-6, TURN_RATE * dt);
        target = MAX_SPEED * Math.max(0.15, Math.cos(Math.min(Math.abs(diff), Math.PI / 2)));   // 要大轉彎時先放慢
        if (nearIsle(SLOW_NEAR)) target *= SLOW_K;                                           // 靠近可登島的島：減速
      }
      if (me.speed < target) me.speed = Math.min(target, me.speed + ACCEL * dt);
      else me.speed = Math.max(target, me.speed - BRAKE * dt);
      me.x += Math.cos(me.h) * me.speed * dt;
      me.z += -Math.sin(me.h) * me.speed * dt;
      collide(me);
      if (sailFrom && Math.hypot(me.x - sailFrom.x, me.z - sailFrom.z) > 3) { sailFrom = null; APP.hints.done("sail"); }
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
    if (now - mapAt > 100) { mapAt = now; drawMap(); }
    const k = 1 - Math.exp(-dt * 8);
    others.forEach(b => {
      b.x += (b.tx - b.x) * k;
      b.z += (b.tz - b.z) * k;
      b.h = angleLerp(b.h, b.th, k);
      b.obj.position.set(b.x, 0, b.z);
      b.obj.rotation.y = b.h;
    });
    paintGuide();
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
      APP.hints.done("enter");
      near.act();
    }
  }
  const onBlur = () => keys.clear();

  // ---------------------------------------------------------------- 航海地圖（畫面右下角）
  const MAP_W = 230, MAP_H = Math.round(MAP_W * (SEA.z1 - SEA.z0) / (SEA.x1 - SEA.x0));
  const toMap = (x, z) => [(x - SEA.x0) / (SEA.x1 - SEA.x0) * MAP_W, (z - SEA.z0) / (SEA.z1 - SEA.z0) * MAP_H];
  const fromMap = (px, py) => [SEA.x0 + px / MAP_W * (SEA.x1 - SEA.x0), SEA.z0 + py / MAP_H * (SEA.z1 - SEA.z0)];
  const iconOf = name => Array.from(String(name || ""))[0] || "";

  function buildMap() {
    const { el } = APP.ui;
    const canvas = el("canvas", { width: MAP_W * 2, height: MAP_H * 2 });
    canvas.style.width = MAP_W + "px";
    canvas.style.height = MAP_H + "px";
    const tip = el("div.maptip");
    const node = el("div.seamap", [el("div.maptitle", "🧭 航海地圖"), canvas, tip]);
    const hit = e => {
      const r = canvas.getBoundingClientRect();
      const [x, z] = fromMap(e.clientX - r.left, e.clientY - r.top);
      return (opts && opts.obstacles ? opts.obstacles() : []).find(o => o.act && Math.hypot(o.x - x, o.z - z) < o.r + 2.5);
    };
    canvas.addEventListener("mousemove", e => { const o = hit(e); tip.textContent = o ? o.name + "（點一下前往）" : ""; canvas.style.cursor = o ? "pointer" : "default"; });
    canvas.addEventListener("mouseleave", () => { tip.textContent = ""; });
    canvas.addEventListener("click", e => { const o = hit(e); if (o) o.act(); });
    return { node: APP.ui.mount(node), canvas, ctx: canvas.getContext("2d") };
  }

  /** 航海地圖：畫在羊皮紙上的海圖——水彩的海、墨線畫的島與海岸波紋、經緯線、羅盤（v13）。 */
  function drawMap() {
    if (!map) return;
    const c = map.ctx;
    c.setTransform(2, 0, 0, 2, 0, 0);
    const g = c.createRadialGradient(MAP_W / 2, MAP_H / 2, 10, MAP_W / 2, MAP_H / 2, MAP_W * 0.75);
    g.addColorStop(0, "#c9d6c2"); g.addColorStop(1, "#a9bfb6");
    c.fillStyle = g;
    c.fillRect(0, 0, MAP_W, MAP_H);
    // 經緯線（褐色細墨）
    c.strokeStyle = "rgba(90,60,30,.22)";
    c.lineWidth = 0.8;
    for (let x = -40; x <= 40; x += 20) { const [px] = toMap(x, 0); c.beginPath(); c.moveTo(px, 0); c.lineTo(px, MAP_H); c.stroke(); }
    for (let z = -40; z <= 20; z += 20) { const [, py] = toMap(0, z); c.beginPath(); c.moveTo(0, py); c.lineTo(MAP_W, py); c.stroke(); }
    // 幾道浪花記號（位置固定）
    c.strokeStyle = "rgba(60,80,78,.35)"; c.lineWidth = 0.9;
    for (let i = 0; i < 14; i++) {
      const wx = (i * 73.13 % 1) * MAP_W, wy = (i * 41.71 % 1) * MAP_H;
      c.beginPath(); c.moveTo(wx - 5, wy); c.quadraticCurveTo(wx - 2.5, wy - 3, wx, wy); c.quadraticCurveTo(wx + 2.5, wy - 3, wx + 5, wy); c.stroke();
    }
    const scale = MAP_W / (SEA.x1 - SEA.x0);
    const obs = opts && opts.obstacles ? opts.obstacles() : [];
    c.textAlign = "center"; c.textBaseline = "middle";
    obs.forEach(o => {
      const [px, py] = toMap(o.x, o.z), r = Math.max(3, o.r * scale);
      const room = o.name && o.name.startsWith("場次");
      // 海岸外的兩圈波紋線
      c.strokeStyle = "rgba(60,80,78,.4)"; c.lineWidth = 0.7;
      for (const d of [3, 6]) { c.beginPath(); c.arc(px, py, r + d, 0, Math.PI * 2); c.stroke(); }
      c.fillStyle = room ? "#e8c766" : "#e6d6a6";
      c.strokeStyle = "#3a2410";
      c.lineWidth = room ? 1.6 : 1.2;
      c.beginPath(); c.arc(px, py, r, 0, Math.PI * 2); c.fill(); c.stroke();
      if (!room) { c.fillStyle = "#3a2410"; c.font = `${Math.max(9, r * 1.2)}px sans-serif`; c.fillText(iconOf(o.name), px, py + 0.5); }
    });
    if (near) {
      const [px, py] = toMap(near.x, near.z);
      c.strokeStyle = "#b0302a"; c.lineWidth = 1.6; c.setLineDash([3, 2]);
      c.beginPath(); c.arc(px, py, near.r * scale + 4, 0, Math.PI * 2); c.stroke();
      c.setLineDash([]);
    }
    // 羅盤（左下角）
    c.save();
    c.translate(18, MAP_H - 18);
    c.strokeStyle = "rgba(58,36,16,.7)"; c.lineWidth = 0.8;
    c.beginPath(); c.arc(0, 0, 11, 0, Math.PI * 2); c.stroke();
    for (let i = 0; i < 4; i++) {
      c.rotate(Math.PI / 2);
      c.fillStyle = i % 2 ? "rgba(58,36,16,.75)" : "rgba(176,48,42,.8)";
      c.beginPath(); c.moveTo(0, -13); c.lineTo(3, 0); c.lineTo(-3, 0); c.closePath(); c.fill();
    }
    c.restore();
    c.fillStyle = "#3a2410"; c.font = "bold 8px serif"; c.fillText("N", 18, MAP_H - 35);
    const arrow = (b, color, size) => {
      const [px, py] = toMap(b.x, b.z);
      c.save();
      c.translate(px, py);
      c.rotate(-b.h);                       // 地圖 +x 向右、+y 向南；船頭方向 (cos h, -sin h)
      c.fillStyle = color; c.strokeStyle = "#2a1808"; c.lineWidth = 1;
      c.beginPath(); c.moveTo(size, 0); c.lineTo(-size * 0.7, size * 0.6); c.lineTo(-size * 0.35, 0); c.lineTo(-size * 0.7, -size * 0.6); c.closePath();
      c.fill(); c.stroke();
      c.restore();
    };
    others.forEach(b => arrow(b, "#f6eedc", 4.5));
    if (me) arrow(me, "#d8392b", 6.5);
    // 古地圖的雙線框
    c.strokeStyle = "rgba(58,36,16,.85)"; c.lineWidth = 1.5;
    c.strokeRect(1.5, 1.5, MAP_W - 3, MAP_H - 3);
    c.strokeStyle = "rgba(58,36,16,.45)"; c.lineWidth = 0.8;
    c.strokeRect(4.5, 4.5, MAP_W - 9, MAP_H - 9);
  }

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
      map = buildMap();
      help = APP.ui.mount(APP.ui.el("div.chip.harbor-help", { html: "⛵ <kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd>／方向鍵 開船・靠近島按 <kbd>Enter</kbd> 登島" }));
      APP.hints.show("sail", `<span class="keys"><kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd></span> 開船`);
      const at = new THREE.Vector3();
      // 相機以較低的角度跟著自己的船。新帳號引導時（G2，v12.3 RUN-uxredesign-006）：相機不再往目標島偏（出生點靠東時船會被推到右下角），
      // 改成沿視線方向往前看一點，讓船在畫面水平中間、垂直中間偏下；目標島不在畫面裡時，畫面邊緣的箭頭指向它（paintGuide）
      APP.world.follow(() => {
        if (!me) return null;
        if (!lean) return at.set(me.x, 0, me.z);
        const cam = APP.world.camera.position, fx = me.x - cam.x, fz = me.z - cam.z, fl = Math.hypot(fx, fz) || 1;
        return at.set(me.x + fx / fl * GUIDE_AHEAD, 0, me.z + fz / fl * GUIDE_AHEAD);
      });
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
      [prompt, help, map && map.node, guideArrow].forEach(n => n && n.remove());
      guideArrow = null;
      prompt = help = near = map = null;
      sentAt = null; sailFrom = null; faceAt = null;
    },
    /** HARBOR_ENTER 的回覆：自己的船與所有船的快照。 */
    onHarbor(ev) {
      if (!active || !group) return;
      const user = (ev.me || {}).user;
      if (!me && ev.me) {
        me = makeBoat(user, true);
        // 引導的船頭朝向只用在這次登入第一次進港（出生點）；之後是從島上回來，照 Server 給的朝外方向（protocol §5.1，v12.2）
        firstSpawn = !harbored.has(user);
        harbored.add(user);
        place(me, ev.me.x, ev.me.z, faceAt && firstSpawn ? Math.atan2(-(faceAt.z - ev.me.z), faceAt.x - ev.me.x) : ev.me.heading);
        sailFrom = { x: me.x, z: me.z };
      }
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
      if (ev.type === "BOAT_BATCH") {        // Server 每 0.1 秒把動過的船合成一則（含自己的船，下面會略過）
        (ev.boats || []).forEach(b => APP.harbor.onBoat({ ...b, type: "BOAT_UPDATE" }));
        return;
      }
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
    /** 第一次登入的引導（client-ui §1.5 G2）：船頭朝向某一點（船還沒出現時，出現後再轉）。 */
    /** 相機往 (x, z) 偏（新帳號引導）；傳 null 取消。 */
    lean(x, z) { lean = x == null ? null : { x, z }; },
    faceTo(x, z) {
      faceAt = { x, z };
      if (me && firstSpawn && sailFrom && Math.hypot(me.x - sailFrom.x, me.z - sailFrom.z) < 0.5) {
        me.h = Math.atan2(-(z - me.z), x - me.x);
        me.obj.rotation.y = me.h;
      }
    },
    /** 測試與除錯用。 */
    debug() { return { me: me && { x: me.x, z: me.z, h: me.h, speed: me.speed }, others: [...others.keys()], near: near && near.name }; },
  };
})();
