/* 島嶼探險（specs/expedition.md §14）：在探險島上自由走動，走到遭遇點按 Enter 出題。
 *
 * Server 訊息（main.js 以 "exp" 事件轉來）：
 *   EXP_WORLD   島的配置、自己與其他玩家的位置 → 建島、登島過場
 *   EXP_STATE   體力、燈火、等級、道具、進度 → HUD、關卡
 *   EXP_PLAYERS／EXP_PLAYER_LEFT  其他玩家的位置
 *   EXP_PLAYERS_BATCH  其他玩家移動的合併位置（W5m；Client 宣告 pos_batch_v1 才會收到）
 *   EXP_ENCOUNTER_UPDATE  誰正在用某個遭遇、遭遇完成
 *   EXP_RESULT  AI 判定的結果（或改為自評）
 *   EXP_CLEAR   通關 → 點亮燈塔過場 → 探險紀錄
 *   EXP_RALLY   集合（合作關主戰、拼圖遺跡）開始、更新、解散 → 標籤、地圖、集合面板
 *   EXP_BATTLE  合作關主戰：開打、隊友答完、回合結算（下一題／勝利／撤退）
 *   EXP_JIGSAW  拼圖遺跡：手上的石塊、空位、誰同意了、判定結果、中止
 *   EXP_LAB／EXP_SCENE  擴充房日影盤（SPEC-UI §7.1）：組的快照只給組員；場景只有公開的「某某 實驗中／可加入」
 *               盤面本身在 js/explore/lab.js（APP.expLab）
 * 送出：APP.api.send("EXP_INTERACT"|"EXP_ANSWER"|"EXP_LEAVE_ENCOUNTER"|"EXP_USE_ITEM")，
 *       位置用 APP.api.expMove（不需回覆）。
 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui, F = window.FEYN;
  APP.screens = APP.screens || {};

  const SPEED = 6.5, SEND_MS = 100, NEAR = 3.0, PLAYER_R = 0.45;
  // 走路手感（client-ui §1.6 F2）：起步／停止約 0.15 秒（時間常數 WALK_TAU，3τ ≈ 95%）；鏡頭往前進方向看前 LOOK_AHEAD
  const WALK_TAU = 0.05, LOOK_AHEAD = 1.2, LOOK_TAU = 0.35;
  const CAM = { r: 17, az: 0, pol: 0.95 };
  const COLORS = [0x3b6fd1, 0x2f9e6e, 0x9b59b6, 0xd35400, 0x16a085, 0xc0392b];
  const ITEMS = [
    { key: "hint", icon: "💡", name: "提示卷", desc: "答題時看一條提示（這題最多拿 2 燈火）" },
    { key: "charm", icon: "🧿", name: "護符", desc: "答錯時不扣體力也不扣燈火（選信心時勾選）" },
    { key: "map", icon: "🗺️", name: "地圖碎片", desc: "在地圖上標出這一區還沒去過的事件" },
    { key: "honey", icon: "🍯", name: "蜂蜜", desc: "立刻補 3 點體力" },
  ];
  const QTYPE = {
    talk: { name: "講", desc: "用自己的話解釋" }, fog: { name: "拆", desc: "找出錯的那一句" },
    chain: { name: "因果鏈", desc: "把步驟排成正確順序" }, quiz: { name: "快問快答", desc: "是非或選擇" },
    scenario: { name: "應用", desc: "新情境的選擇題" },
    peer: { name: "互問", desc: "隊友出的題目" },
    retell: { name: "修", desc: "當場再講一次" }, followup: { name: "被問", desc: "村民反問" },     // §4.2
  };
  // 信心按鈕直接標得失（uxredesign C4；規則不變，expedition §5）：short 是按鈕上的「對 +N／錯 −N」
  const BETS = [
    { level: 1, title: "不太確定", short: "對 +1／錯 0", gain: "答對 +1 燈火", loss: "答錯不扣" },
    { level: 2, title: "大概懂", short: "對 +2／錯 −1", gain: "答對 +2 燈火", loss: "答錯 −1 燈火 −1 體力" },
    { level: 3, title: "非常確定", short: "對 +3／錯 −3", gain: "答對 +3 燈火（關主扣 2 格血）", loss: "答錯 −3 燈火 −3 體力" },
  ];
  const VERDICT = {
    ok: { icon: "✅", text: "答對了！", color: 0x3fbf6f, cls: "v-ok" },
    partial: { icon: "🟨", text: "部分正確", color: 0xe8c547, cls: "v-partial" },
    wrong: { icon: "❌", text: "不對喔", color: 0xe05555, cls: "v-wrong" },
  };

  let world = null, st = null, isle = null, me = null, others = new Map(), keys = new Set();
  let unframe = null, lastT = 0, lastSent = 0, sentAt = null, active = false, cutscene = false;
  let near = null, prompt = null, hud = {}, labels = new Map(), revealed = new Set(), enc = null, mapAt = 0;
  let pendingOps = [];
  let bossDraft = null;       // W6-8：關主自由講解寫到一半的字 {key, text}；頁面沒重新載入時，重連、重啟還原回到同一題就放回框裡
  let shared = null;          // 全島共同燈火（expedition §7.1）：{total, goals, reached, next}
  let peer = null, peerDraft = {}, peerShown = null;     // 互問（expedition §7）：最近一次的 EXP_PEER 與本機草稿
  let labCtl = null, labSnap = { lab: null, priv: null }, sceneLabs = [], rallyChip = null;   // 日影盤（SPEC-UI §7.1）
  let labProbeIntent = false;
  // W4 P1-A（protocol §3 EAI P1-A）：導演建議卡與本趟的選題原因、學徒、閒置指路；全部只來自本人的私人訊息
  let directorCard = null, directorHeld = null, directorLog = [], guide = null, guideLineHidden = null, guidePending = null, idle = null, idleHint = null;
  // W5（G10）：再登島的目標（同趟凍結；只指方向，不自動移動）與「這次接受過的卡」（沒有目標時＝自由探索）
  let visitSeq = 0, aiRecapDone = false, clearAiRecap = null;   // W5-16：這一次登島、AI 回顧換過了沒、通關畫面還沒開時先收著
  let landGoal = null, landingDone0 = 0, clearShown = false, isleCheck = null;
  let rallySkipping = null;                     // 剛送出「先不參戰」的集合；Server 拒絕（例如 RATE_LIMITED）時把小條放回來                   // 文字入口的「換個情境試試」：下一個開啟的實例直接顯示探針
  let effects = new Set(), effectObjs = [];     // 場景成果（SPEC-EXP-SYNC §1 effect_id）
  const EFFECT_ID = /^[a-z0-9_-]{1,48}$/;
  let rallies = new Map();                               // 合作（expedition §4.1、§6.1）：遭遇 id → 正在集合的 EXP_RALLY
  const RALLY_EXTRA = 3.0;                               // 集合可以站遠一點加入（Server 6 單位）
  const busy = () => !!(enc || cutscene || (peer && peer.status === "active"));
  // 分階段出現的 HUD（client-ui §1.5 G7）：出現過就記住（localStorage feyn.hud.<帳號>）
  let hudFlags = {}, prevItems = null, chatWoke = false, walkFrom = null, results = 0, resumeTalk = false;
  // 這一趟：登島時已講懂的重點（M2 回港總結用）、修正過的重點、最近講過的村民（R4：下一步指回他）
  let visitStart = null, visitRepaired = [], lastVillager = null;
  const hudKey = () => `feyn.hud.${myName()}`;
  function loadHudFlags() { try { hudFlags = JSON.parse(localStorage.getItem(hudKey()) || "{}") || {}; } catch (e) { hudFlags = {}; } }
  function flag(k) {
    if (hudFlags[k]) return;
    hudFlags[k] = 1;
    try { localStorage.setItem(hudKey(), JSON.stringify(hudFlags)); } catch (e) { /* 無法記住就算了 */ }
  }
  /** 第一次發生某件事時，村長說一句（client-ui §1.5 G6）；每個帳號只說一次。 */
  let tipQueue = [];
  function tip(key, html) {
    if (APP.hints.seen("tip." + key)) return;
    if (elderClose || cutscene || busy() || document.querySelector(".bubble")) {      // 等村長說完、過場或事件結束再說
      if (!tipQueue.some(t => t[0] === key)) tipQueue.push([key, html]);
      return;
    }
    APP.hints.done("tip." + key);
    ui.bubble("🧓 村長", html, { ms: 6500 });
  }

  const signed = n => (n > 0 ? `+${n}` : n < 0 ? `−${-n}` : "0");
  const hash = s => { let h = 7; for (const c of String(s)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h; };
  const myName = () => (APP.store.state || {}).user;
  const typing = () => { const a = document.activeElement; return a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName); };
  const modalOpen = () => document.getElementById("modal").classList.contains("open");
  const angleLerp = (a, b, k) => { const d = Math.atan2(Math.sin(b - a), Math.cos(b - a)); return a + d * k; };
  // W5m：EXP_PLAYERS_BATCH 的位置帶 age_ms（Server 收到那次移動到送出的時間），依時間內插、畫在 POS_DELAY 之前，
  // 合併頻率和移動頻率錯開時速度也均勻。逐則的 EXP_PLAYERS 照舊用指數平滑（舊 Server 與非移動的位置）。
  const POS_DELAY = 250, POS_KEEP = 2000, POS_GAP = 300, POS_SEED = 100;
  const later = (ms, fn) => { const id = setTimeout(fn, ms); pendingOps.push(id); return id; };
  const zoneName = i => (!world ? "" : i >= world.zones.length ? "🗼 山頂" : `第 ${i + 1} 區・${world.zones[i].name}`);
  const doneSet = () => new Set([...((st && st.done) || []), ...((st && st.bosses) || [])]);

  // ================================================================== 3D：建島、角色
  function makeAvatar(user, mine) {
    const color = mine ? 0xe2a73c : COLORS[hash(user) % COLORS.length];
    const av = F.createAvatar({ color, seed: hash(user) % 97, name: mine ? `${user}（你）` : user });
    av.userData.setActive && av.userData.setActive(mine);
    APP.world.scene.add(av);
    return { obj: av, x: 0, z: 0, h: 0, tx: 0, tz: 0, th: 0, walk: 0 };
  }
  function place(p, x, z, h) {
    p.x = p.tx = x; p.z = p.tz = z; p.h = p.th = h || 0;
    p.obj.position.set(x, isle.height(x, z), z);
    p.obj.rotation.y = p.h;
  }

  function buildWorld(w) {
    teardownWorld();
    if (enc) { enc = null; if (hud.panel) { hud.panel.remove(); hud.panel = null; } focusMode(false); }   // 重連：舊的卡片不留（R3，之後照 EXP_STATE.talk 重畫）
    directorHeld = null;               // 重連：被擋下的建議卡不再補出（AC-JNY-03）
    visitStart = null; visitRepaired = []; lastVillager = null;
    cutscene = true;                   // 登島過場（landing）前先擋住第一次提示，等過場結束再說
    world = w;
    chatLog = (w.chat || []).map(m => ({ user: m.user, text: m.text }));
    paintChat();
    shared = w.shared || null;
    rallies = new Map((w.rallies || []).map(r => [r.encounter_id, r]));
    isle = APP.expIsland.build(w);
    isle.fresh = true;
    APP.world.scene.add(isle.group);
    APP.world.setHomeVisible(false);
    APP.world.sunFollow(true);
    me = makeAvatar(w.me.user, true);
    place(me, w.me.x, w.me.z, w.me.heading);
    (w.players || []).forEach(p => upsertOther(p, false));
    isle.encounters.forEach((e, id) => {
      const lb = ui.label3d(e.obj, "", { offset: e.data.kind === "boss" ? 4.4 : e.data.kind === "scholar" ? 2.6 : 2.2 });
      lb.node.classList.add("exp-label");
      labels.set(id, lb);
    });
    Object.entries(w.busy || {}).forEach(([id, user]) => { const e = isle.encounters.get(id); if (e) e.busyBy = user; });
    applyState();
    paintLabels();
    paintShared();
    effects = new Set(validEffects(w.effects));     // 重連：已套用的成果照畫，不再提示
    paintEffects();
    landing(!!w.first_visit);
  }

  function teardownWorld() {
    document.body.classList.remove("exp-bossfight");
    if (APP.expLantern && APP.expLantern.active()) { APP.expLantern.hide(); APP.world.setViewShift(0); }
    labels.forEach(l => l.remove());
    labels.clear();
    if (me) APP.world.scene.remove(me.obj);
    others.forEach(o => APP.world.scene.remove(o.obj));
    others.clear();
    if (isle) { APP.world.scene.remove(isle.group); isle.dispose(); }
    isle = null; me = null; world = null; revealed.clear(); effectObjs = [];
  }

  function upsertOther(p, toast) {
    if (!isle || p.user === myName()) return;
    let o = others.get(p.user);
    if (!o) {
      o = makeAvatar(p.user, false);
      place(o, p.x, p.z, p.heading);
      others.set(p.user, o);
      if (toast) { ui.toast(`🧭 ${p.user} 登上了島`); addChat({ sys: `${p.user} 登上了島` }); }
      tip("peer", `走到 ${ui.esc(p.user)} 旁邊按 Enter，可以互問。`);
      paintTeam();
      paintStage();
      paintGuide();                                   // 有別人在島上：不再畫學徒（SPEC-EXP-AI §5）
      return;
    }
    Object.assign(o, { tx: p.x, tz: p.z, th: p.heading });
    o.hist = null;                                      // 逐則位置（例如被浪打回入口）：回到指數平滑
  }

  /** W5m：合併的位置：每筆記成 (時間, 位置) 樣本，畫面在 POS_DELAY 之前內插。自己的那筆略過。 */
  function onPlayersBatch(p) {
    const now = performance.now();
    for (const q of (Array.isArray(p.players) ? p.players : [])) {
      if (!q || q.user === myName() || !isle) continue;
      const o = others.get(q.user);
      if (!o) { upsertOther(q, false); continue; }
      const t = now - Math.max(0, Math.min(1000, +q.age_ms || 0));
      const h = o.hist || (o.hist = []);
      // 第一筆、或停了一陣子再走：先以畫面上的位置補一個起點（新樣本前 POS_SEED），否則會先往回跳或一步跨完
      if (!h.length || t - h[h.length - 1].t > POS_GAP) {
        const st = h.length ? Math.max(t - POS_SEED, h[h.length - 1].t + 1) : t - POS_SEED;
        h.push({ t: st, x: o.x, z: o.z, h: o.h });
      }
      if (h.length && t <= h[h.length - 1].t) h[h.length - 1] = { t, x: q.x, z: q.z, h: q.heading };
      else h.push({ t, x: q.x, z: q.z, h: q.heading });
      while (h.length > 2 && h[1].t < now - POS_KEEP) h.shift();
      Object.assign(o, { tx: q.x, tz: q.z, th: q.heading });
    }
  }

  /** 依時間內插的位置（rt 落在樣本之間；早於第一筆時停在第一筆）；沒有樣本回 null（照指數平滑追最新位置）。 */
  function sampleAt(o, rt) {
    const h = o.hist;
    if (!h || !h.length) return null;
    if (rt < h[0].t) return h[0];
    let i = h.length - 1;
    while (i > 0 && h[i].t > rt) i--;
    if (i === h.length - 1) return h[i];
    const a = h[i], b = h[i + 1], f = (rt - a.t) / Math.max(1, b.t - a.t);
    return { x: a.x + (b.x - a.x) * f, z: a.z + (b.z - a.z) * f, h: angleLerp(a.h, b.h, f) };
  }

  // ================================================================== 進度
  function applyState() {
    if (!isle || !st) return;
    const done = doneSet();
    isle.encounters.forEach((e, id) => { if (done.has(id) && !e.done) e.setDone(false); });
    // 剛登島：已打開的關卡直接打開；之後打倒關主時由過場動畫打開（gateCutscene）
    const inBoss = enc && enc.e.data.kind === "boss";
    isle.gates.forEach((g, i) => {
      if (i < st.frontier && !g.isOpen && !inBoss) { g.isOpen = true; g.open(!isle.fresh); if (!isle.fresh) APP.sound.play("door"); }
    });
    isle.fresh = false;
    if (st.frontier >= 1 && APP.guideDone) APP.guideDone();      // 打倒第一位關主：港口的引導結束（client-ui §1.5 G2）
    paintHud();
    paintLabels();
  }

  function unlocked(e) {
    if (!st) return false;
    if (e.data.zone === -1) return st.frontier >= world.zones.length;
    return e.data.zone <= st.frontier;
  }

  function labelHtml(e, id) {
    const done = doneSet().has(id);
    const d = e.data;
    const r = rallies.get(id);
    if (r) return `${e.icon} <b>${ui.esc(e.name)}</b><br><span style="color:#7fe3ff">🚩 集合中 ${r.ready.length}/${r.need.length}</span>`;
    if (d.kind === "boss") {
      if (done) return `${e.icon} <b>${ui.esc(e.name)}</b><br><span style="color:#9fe0b0">已打倒</span>`;
      const ready = d.zone < 0 ? st && st.frontier >= world.zones.length : st && st.boss_ready && st.boss_ready[d.zone];
      return `${e.icon} <b>${ui.esc(e.name)}</b><br>${ready ? "<span style='color:#ffd77a'>可以挑戰！</span>" : `<span style='opacity:.8'>再完成 ${needMore(d.zone)} 件事</span>`}`;
    }
    if (done) return d.kind === "villager" ? `✓ ${e.name}` : `✓`;
    const sl = sceneLabs.find(l => l.encounter_id === id && !(l.members || []).includes(myName()));
    if (sl && d.kind === "villager") {          // SPEC-UI §7「合作（P0）」：未加入者只見「某某 實驗中」「可加入」（來自 labs，不用 busy）
      return `${e.icon} ${ui.esc(e.name)}<br><span style="opacity:.85">${ui.esc((sl.members || []).join("、"))} 實驗中</span>${sl.joinable ? "<br><span style='color:#7fe3ff'>可加入</span>" : ""}`;
    }
    if (e.busyBy && e.busyBy !== myName()) return `${e.icon} ${e.name}<br><span style="opacity:.8">${ui.esc(e.busyBy)} 進行中</span>`;
    if (d.kind === "villager") return `<b style="color:#ffd77a">！</b> ${e.icon} 想聽你講的村民`;      // uxredesign C1
    return `${e.icon} ${e.name}`;
  }
  function paintLabels() {
    if (!isle) return;
    labels.forEach((lb, id) => lb.set(labelHtml(isle.encounters.get(id), id)));
  }

  // ================================================================== 每幀：移動、碰撞、提示
  function blocked(x, z) {
    if (!isle) return true;
    const b = world.bounds;
    if (x < b.x0 + 0.5 || x > b.x1 - 0.5 || z < b.z0 + 0.5 || z > b.z1 - 0.3) return true;
    if (isle.height(x, z) < 0.2) return true;                         // 海
    const fr = st ? st.frontier : 0;
    if (fr < world.zones.length && z < world.zones[fr].north + 1.0) return true;   // 關卡還沒開
    for (const zn of world.zones) if (Math.abs(z - zn.north) < 1.0 && Math.abs(x) > 2.4) return true;  // 岩壁
    for (const p of isle.props) if (!p.soft && Math.hypot(p.x - x, p.z - z) < p.r + PLAYER_R) return true;   // 草、小植物、小石頭可以走過去
    for (const e of isle.encounters.values()) {
      if (!e.obj.visible) continue;
      if (e.data.kind === "cliff") {        // 遺跡：中間可以穿過，兩根石柱擋路
        if ([-1.15, 1.15].some(dx => Math.hypot(e.data.x + dx - x, e.data.z - z) < 0.4 + PLAYER_R)) return true;
        continue;
      }
      const r = e.data.kind === "boss" ? 1.6 : e.data.kind === "scholar" ? 1.0 : 0.6;
      if (Math.hypot(e.data.x - x, e.data.z - z) < r + PLAYER_R) return true;
    }
    return false;
  }

  function nearest() {
    if (!me || !isle) return null;
    const done = doneSet();
    let best = null, bd = NEAR;
    isle.encounters.forEach((e, id) => {
      if (!e.obj.visible && !done.has(id)) return;
      const r = rallies.get(id), joinable = r && !r.ready.includes(myName());
      const d = Math.hypot(me.x - e.data.x, me.z - e.data.z) - (e.data.kind === "boss" ? 1.2 : 0) - (joinable ? RALLY_EXTRA : 0);
      if (d < bd && !(done.has(id) && e.data.kind !== "scholar" && !joinable)) { bd = d; best = { id, e }; }
    });
    others.forEach((o, u) => {                         // 其他探險家：可以邀請互問
      const d = Math.hypot(me.x - o.x, me.z - o.z);
      if (d < bd) { bd = d; best = { id: "peer:" + u, peer: u }; }
    });
    return best;
  }

  function paintPrompt() {
    const n = busy() ? null : nearest();
    if ((n && n.id) === (near && near.id) && (!n || prompt)) { near = n; return; }
    if (near && isle.encounters.get(near.id)) isle.encounters.get(near.id).setNear(false);
    near = n;
    if (prompt) { prompt.remove(); prompt = null; }
    if (!n) { APP.hints.hide("enc"); return; }
    if (n.peer) {
      prompt = ui.mount(ui.el("div.chip.harbor-prompt", { html: `🧭 按 <kbd>Enter</kbd> 邀請 <b>${ui.esc(n.peer)}</b> 互問`, onclick: () => interact() }));
      return;
    }
    n.e.setNear(true);
    if (APP.hints.seen("walk")) APP.hints.show("enc", "<kbd>Enter</kbd> 開始");
    const verb = { villager: "和村民說話", monster: "驅散迷霧怪", cliff: "修復遺跡", flower: "採奇花", chest: "解開寶箱機關",
                   scholar: "找老學者修正錯題", boss: `挑戰 ${n.e.name}` }[n.e.data.kind] || "互動";
    const r = rallies.get(n.id);
    const text = r ? `🚩 加入集合：${verb}（${r.ready.length}/${r.need.length}）` : verb;
    prompt = ui.mount(ui.el("div.chip.harbor-prompt", { html: `${n.e.icon} 按 <kbd>Enter</kbd> ${text}`, onclick: () => interact() }));
  }

  function frame(t, now) {
    const dt = Math.min(0.1, lastT ? (now - lastT) / 1000 : 0.016);
    lastT = now;
    if (!isle || !me) return;
    if (keys.size && idle) idle.activity();          // 走動＝互動，閒置計時歸零（AC-EAI-08）
    if (!busy()) {
      let dx = 0, dz = 0;
      if (keys.has("w") || keys.has("arrowup")) dz -= 1;
      if (keys.has("s") || keys.has("arrowdown")) dz += 1;
      if (keys.has("a") || keys.has("arrowleft")) dx -= 1;
      if (keys.has("d") || keys.has("arrowright")) dx += 1;
      let tx = 0, tz = 0;
      if (dx || dz) {
        // 移動方向跟著視角：W 是畫面的前方、D 是畫面的右邊（轉動視角後方向也跟著轉）
        const az = APP.world.viewAzimuth(), c = Math.cos(az), s = Math.sin(az);
        [dx, dz] = [dx * c + dz * s, -dx * s + dz * c];
        const len = Math.hypot(dx, dz);
        tx = dx / len * SPEED; tz = dz / len * SPEED;
        me.h = angleLerp(me.h, Math.atan2(dx, dz), 1 - Math.exp(-dt * 14));
        if (elderClose) { elderClose(); elderClose = null; }
      }
      const kv = reduced() ? 1 : 1 - Math.exp(-dt / WALK_TAU);
      vel.x += (tx - vel.x) * kv; vel.z += (tz - vel.z) * kv;
      if (!tx && !tz && Math.hypot(vel.x, vel.z) < 0.05) { vel.x = 0; vel.z = 0; }
      const sp = Math.hypot(vel.x, vel.z);
      if (sp > 0) {
        const nx = me.x + vel.x * dt, nz = me.z + vel.z * dt;
        if (!blocked(nx, nz)) { me.x = nx; me.z = nz; }
        else if (!blocked(nx, me.z)) { me.x = nx; vel.z = 0; }         // 沿著障礙物滑過去
        else if (!blocked(me.x, nz)) { me.z = nz; vel.x = 0; }
        else { vel.x = 0; vel.z = 0; }
        me.walk += dt * 10 * Math.min(1, sp / SPEED);
        if (walkFrom && Math.hypot(me.x - walkFrom.x, me.z - walkFrom.z) > 3) { walkFrom = null; APP.hints.done("walk"); }
      } else me.walk = 0;
      const kl = reduced() ? 1 : 1 - Math.exp(-dt / LOOK_TAU);
      look.x += (vel.x / SPEED * LOOK_AHEAD - look.x) * kl; look.z += (vel.z / SPEED * LOOK_AHEAD - look.z) * kl;
      if (now - lastSent > SEND_MS) {
        const moved = !sentAt || Math.abs(sentAt.x - me.x) > 0.04 || Math.abs(sentAt.z - me.z) > 0.04 || Math.abs(sentAt.h - me.h) > 0.05;
        if (moved) sendPos(now);
      }
    } else { vel.x = vel.z = 0; look.x = look.z = 0; me.walk = 0; }
    me.obj.position.set(me.x, isle.height(me.x, me.z) + Math.abs(Math.sin(me.walk)) * 0.12, me.z);
    me.obj.rotation.y = me.h;
    const k = 1 - Math.exp(-dt * 8);
    const rt = now - POS_DELAY;
    others.forEach(o => {
      const s = sampleAt(o, rt);
      const px = o.x, pz = o.z;
      if (s) { o.x = s.x; o.z = s.z; o.h = s.h; }
      else { o.x += (o.tx - o.x) * k; o.z += (o.tz - o.z) * k; o.h = angleLerp(o.h, o.th, k); }
      const moving = s ? Math.hypot(o.x - px, o.z - pz) > 0.002 : Math.hypot(o.tx - o.x, o.tz - o.z) > 0.05;
      o.walk = moving ? o.walk + dt * 10 : 0;
      o.obj.position.set(o.x, isle.height(o.x, o.z) + Math.abs(Math.sin(o.walk)) * 0.12, o.z);
      o.obj.rotation.y = o.h;
    });
    // 標籤只顯示附近的
    labels.forEach((lb, id) => {
      const e = isle.encounters.get(id), d = Math.hypot(e.data.x - me.x, e.data.z - me.z);
      const show = d < (e.data.kind === "boss" ? 26 : 15) || revealed.has(id);
      lb.node.style.opacity = show ? "1" : "0";
    });
    paintPrompt();
    if (now - mapAt > 120) {
      mapAt = now; drawMap(); paintZone(); unblockView();
      if (tipQueue.length && !elderClose && !busy() && !document.querySelector(".bubble")) { const [k, h] = tipQueue.shift(); tip(k, h); }
    }
  }

  /** 擋在相機與焦點（自己，或遭遇時兩人中間）之間的樹與房子先藏起來。 */
  const camPos = new THREE.Vector3();
  function unblockView() {
    if (!isle) return;
    APP.world.camera.getWorldPosition(camPos);
    const fx = enc ? (me.x + enc.e.data.x) / 2 : me.x, fz = enc ? (me.z + enc.e.data.z) / 2 : me.z;
    const dx = fx - camPos.x, dz = fz - camPos.z, len2 = dx * dx + dz * dz || 1;
    isle.props.forEach(p => {
      if (!p.obj) return;
      const t = ((p.x - camPos.x) * dx + (p.z - camPos.z) * dz) / len2;
      let hide = Math.hypot(p.x - camPos.x, p.z - camPos.z) < p.r + 4.5;      // 緊貼相機的
      if (!hide && t > 0 && t < 0.97) {
        const cx = camPos.x + dx * t, cz = camPos.z + dz * t;
        hide = Math.hypot(p.x - cx, p.z - cz) < p.r + 1.6;
      }
      p.obj.visible = !hide;
    });
  }

  function sendPos(now) {
    lastSent = now || performance.now();
    sentAt = { x: me.x, z: me.z, h: me.h };
    APP.api.expMove(+me.x.toFixed(2), +me.z.toFixed(2), +me.h.toFixed(3));
  }

  function onKey(e) {
    if (!active || typing() || modalOpen()) return;
    const k = e.key.toLowerCase();
    if (e.type === "keydown" && idle) idle.activity();
    if (enc && enc.phase === "lab" && labCtl) {      // SPEC-UI §7.1：盤面開著時方向鍵與 WASD 只操作盤面，角色永不移動
      keys.clear();
      if (e.type === "keydown" && labCtl.onKey(e)) e.preventDefault();
      return;
    }
    if (enc && enc.phase === "labchoice" && e.type === "keydown" && k === "escape") { e.preventDefault(); closeEncounter(false); return; }
    if (e.type === "keydown" && k === "escape" && !enc && (directorCard || idleHint)) {   // 建議卡與指路先關，不擋其他鍵
      e.preventDefault();
      if (directorCard) dismissDirector(); else dismissIdle();
      return;
    }
    if (["w", "a", "s", "d", "arrowup", "arrowdown", "arrowleft", "arrowright"].includes(k)) {
      if (busy()) return;
      e.preventDefault();
      if (e.type === "keydown") keys.add(k); else keys.delete(k);
    } else if (e.type === "keydown" && k === "enter" && !busy() && near) {
      e.preventDefault();
      keys.clear();
      interact();
    } else if (e.type === "keydown" && k === "t" && hud.chat) {
      e.preventDefault();
      openChat();
    } else if (e.type === "keydown" && k === "l" && !busy()) {
      e.preventDefault();
      openLog();
    } else if (e.type === "keydown" && k === "escape" && enc && ["intro", "question", "info", "result", "talk", "talkresult"].includes(enc.phase)) {
      e.preventDefault();
      if (enc.phase === "talk") skipTalk(); else closeEncounter(true);
    }
  }
  const onBlur = () => keys.clear();
  /** 在 3D 畫面上拖曳超過 40 px：學會轉動視角（G5）。 */
  function onDragStart(e) {
    if (idle) idle.activity();
    if (e.target.tagName !== "CANVAS" || !e.target.closest("#scene")) return;
    const sx = e.clientX, sy = e.clientY;
    const move = ev => { if (Math.hypot(ev.clientX - sx, ev.clientY - sy) > 40) { APP.hints.done("drag"); up(); } };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }

  // ================================================================== 相機
  const camAt = new THREE.Vector3();
  const vel = { x: 0, z: 0 }, look = { x: 0, z: 0 };        // 自己的速度（加減速）與鏡頭看前的偏移
  const reduced = () => APP.reducedMotion();
  function followMe() {
    APP.world.follow(() => (me ? camAt.set(me.x + look.x, isle.height(me.x, me.z) + 0.8, me.z + look.z) : null));
    APP.world.flyTo({ target: [me.x, 1, me.z], ...CAM }, 1200, { sway: false, orbit: true });
  }
  function lookAt(x, z, opts = {}) {
    const v = new THREE.Vector3(x, isle.height(x, z) + (opts.dy ?? 1.2), z);
    APP.world.follow(() => v);
    APP.world.flyTo({ target: [v.x, v.y, v.z], r: opts.r ?? 10, az: opts.az ?? 0.35, pol: opts.pol ?? 1.15 }, opts.ms ?? 1200, { sway: false, orbit: !!opts.orbit });
  }

  // ================================================================== 過場
  function banner(title, sub, ms = 2600) {
    const node = ui.mount(ui.el("div.title.exp-banner", [ui.el("h1", title), sub ? ui.el("p", sub) : null]));
    later(ms, () => { node.style.transition = "opacity .8s"; node.style.opacity = "0"; });
    later(ms + 900, () => node.remove());
  }

  function landing(firstVisit) {
    cutscene = true;
    const b = world.bounds;
    // 從海上看著船靠岸，再拉到自己身上
    APP.world.follow(null);
    APP.world.flyTo({ target: [0, 0, b.z1 + 6], r: 46, az: 0.5, pol: 1.15 }, 1);
    const boat = isle.boat, from = new THREE.Vector3(14, 0.05, b.z1 + 22), to = boat.position.clone(), t0 = performance.now();
    boat.position.copy(from);
    const sail = () => {
      const k = Math.min(1, (performance.now() - t0) / 2400), e = 1 - Math.pow(1 - k, 3);
      boat.position.lerpVectors(from, to, e);
      if (k < 1 && isle) requestAnimationFrame(sail);
      else if (isle) APP.sound.play("land");             // 船靠岸
    };
    requestAnimationFrame(sail);
    banner(`🏝️ ${world.title}`, world.map ? `這次登上的是「${world.map.name}」` : "探險島", 2400);
    later(900, () => APP.world.flyTo({ target: [0, 1, b.z1 - 4], r: 24, az: 0.2, pol: 1.05 }, 1700, { sway: false }));
    later(2700, () => {
      cutscene = false;
      followMe();
      if (firstVisit && !enc) elderIntro();               // 重新載入回到關主戰等遭遇時：不蓋在卡片上
      walkFrom = me ? { x: me.x, z: me.z } : null;
      APP.hints.show("walk", `<span class="keys"><kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd></span> 走路`);
    });
  }

  /** 第一次登島：村長用兩句話說主線（client-ui §1.5 G6）；規則在第一次用到時才說。開始走路就收起。 */
  let elderClose = null;
  function elderIntro() {
    const z0 = world.zones[0];
    const u0 = understoodOf(0), n = u0 ? u0.total : 0;
    elderClose = ui.bubble("🧓 村長", n
      ? `這裡有 ${n} 位村民想聽你講〈<b>${ui.esc(z0.title || z0.name)}</b>〉，每人想聽一個重點。<br>講給他們聽，就能挑戰北邊的${ui.esc(z0.boss_name)}。`
      : `大家都想聽你講「<b>${ui.esc(z0.title || z0.name)}</b>」。<br>講給村民聽，就能挑戰北邊的${ui.esc(z0.boss_name)}。`, { ms: 0, ok: "好" });
  }

  function gateCutscene(zoneIdx) {
    const g = isle.gates[zoneIdx];
    if (!g) return;
    cutscene = true;
    lookAt(g.x, g.z, { r: 13, az: 0.25, pol: 1.1, ms: 1400 });
    later(1400, () => {
      g.isOpen = true;
      g.open(true);
      APP.sound.play("door");
      const burst = F.createBurst(0xffd77a, { count: 60 });
      burst.position.set(g.x, isle.height(g.x, g.z) + 2, g.z);
      APP.world.scene.add(burst);
      const next = world.zones[zoneIdx + 1];
      banner(`${g.zone.gate}打開了！`, next ? `前往 第 ${zoneIdx + 2} 區・${next.name}` : "前往山頂", 2000);
    });
    later(3600, () => { cutscene = false; followMe(); });
  }

  function knockout(pos) {
    const wave = ui.mount(ui.el("div.exp-wave"));
    cutscene = true;
    later(700, () => {
      place(me, pos.x, pos.z, Math.PI);
      sentAt = null;
      followMe();   // 回到一般的跟隨視角（不能只換跟隨目標，否則會停在關主戰的鏡頭距離與角度）
    });
    later(1500, () => { wave.remove(); cutscene = false; ui.bubble("🧓 村長", "體力歸零會回到入口，體力回滿，東西都還在。", { ms: 6000 }); });
  }

  function flashRed() {
    const f = ui.mount(ui.el("div.exp-flash"));
    later(500, () => f.remove());
    if (me) {
      const t0 = performance.now();
      const wob = () => { const k = (performance.now() - t0) / 400; if (!me) return; me.obj.rotation.z = k < 1 ? Math.sin(k * 20) * 0.2 * (1 - k) : 0; if (k < 1) requestAnimationFrame(wob); };
      requestAnimationFrame(wob);
    }
  }

  function burstAt(x, z, color, dy = 1.4) {
    const b = F.createBurst(color, { count: 40 });
    b.position.set(x, isle.height(x, z) + dy, z);
    APP.world.scene.add(b);
  }

  function clearCutscene(payload) {
    cutscene = true;
    closeEncounter(false);
    const lz = isle.lighthouse.position.z;
    lookAt(0, lz, { r: 22, az: 0.3, pol: 1.15, dy: 4, ms: 1800 });
    later(1800, () => {
      isle.lightUp();
      for (let i = 0; i < 6; i++) later(i * 300, () => burstAt((i - 2.5) * 3, lz + 2, [0xffd77a, 0xff9a3c, 0x9fe0b0][i % 3], 8));
      banner("燈塔點亮了！", `${world.title}　探險完成`, 2600);
    });
    later(3800, () => {
      const mid = (world.bounds.z0 + world.bounds.z1) / 2;
      APP.world.follow(null);
      APP.world.flyTo({ target: [0, 2, mid], r: 95, az: 0.4, pol: 0.9 }, 2400, { sway: true });
    });
    later(6400, () => { cutscene = false; logFilter = "all"; logbook(payload, { clear: true }); });
  }

  /** 探險紀錄（§9）：每一題的題目、你的回答、信心、結果與正確說法（含出處），還有錯題本。
   *  p：EXP_LOG 的回覆或 EXP_CLEAR；opts.clear＝通關後（顯示星等、「回港口」）。 */
  const KIND_ICON = { villager: "🧑‍🌾", monster: "👾", cliff: "🏛️", flower: "🌸", chest: "🏺", scholar: "📜", boss: "👑", peer: "🧭" };
  let logFilter = "all";
  function logbook(p, opts = {}) {
    const { el } = ui;
    const log = (p.log || []).slice().reverse();
    const mistakes = p.mistakes || [];
    const counts = { all: log.length, miss: log.filter(r => r.verdict !== "ok").length, book: mistakes.length };
    const body = el("div", { "data-logbook": opts.clear ? "clear" : "log" });
    const head = [];
    if (opts.clear) {
      head.push(visitSummary());                     // 通關總結第一行：講懂了幾個重點（M2）
      head.push(el("div.bigstars", Array.from({ length: 3 }, (_, i) => el("span", { style: { animationDelay: `${i * 0.25}s`, opacity: i < p.stars ? 1 : 0.2 } }, "★"))));
      head.push(el("p.sub", { style: { textAlign: "center" } }, "★ 通關　★ 探索度 ≥ 70%　★ 信心選得準（信心校準平均 ≥ 1.5）"));
    }
    const held = opts.clear && clearAiRecap && p.recap && Array.isArray(p.recap.facts)
      && APP.expPort.sameFacts(p.recap.facts.map(f => String(f.fact_id || "")), clearAiRecap);
    const recap = APP.expPort && APP.expPort.recapBox(held ? clearAiRecap : p.recap);   // AC-JNY-08：回顧只有文字，每行是本人的一件事
    if (recap) { recap.dataset.visit = String(visitSeq); head.push(recap); }
    head.push(el("div.exp-logstats", [
      el("div", [el("b", `${p.exploration.done}/${p.exploration.total}`), el("small", "探索度")]),
      el("div", [el("b", String(p.lights)), el("small", "燈火")]),
      el("div", [el("b", `Lv ${p.level}`), el("small", "等級")]),
      el("div", [el("b", String(log.length)), el("small", "已答題數")]),
    ]));
    // 個人學習分析（SPEC-UI §7「回港與圖書塔」、SPEC-EXP-LEARN §6）：首屏三行、展開看分母；全島成果另列。舊報告沒有 analysis 不顯示
    const an = APP.expAnalysis && APP.expAnalysis.render(p.analysis, {
      conceptName: cid => ((world && world.zones) || []).map(z => z).find(z => z.concept_id === cid)?.title || cid,
      island: shared,
    });
    if (an) head.push(an);
    if (directorLog.length) {             // 本人日誌的「選題原因」（SPEC-EXP-LEARN §3.5；只描述行為，未知鍵用通用句）
      const why = [...new Set(directorLog.map(k => APP.expAssist.reasonText(k)))];
      head.push(el("div.exp-feedback.exp-reasons", [el("b", "🧭 選題原因"), el("ul", why.map(t => el("li", t)))]));
    }
    if ((p.feedback || []).length) {      // 說明性回饋（§9）：每個概念的信心和結果對不對得上、下一步
      head.push(el("div.exp-feedback", [el("b", "🧭 這一趟的回顧"), el("ul", p.feedback.map(t => el("li", t)))]));
    }
    const tabs = el("div.tabs");
    const list = el(opts.clear ? "div.list.exp-loglist.clear" : "div.list.exp-loglist");
    const paint = () => {
      tabs.innerHTML = "";
      [["all", "全部"], ["miss", "答錯與部分"], ["book", "錯題本"]].forEach(([k, name]) =>
        tabs.appendChild(el("div.tab" + (logFilter === k ? ".on" : ""), { onclick: () => { logFilter = k; paint(); } }, `${name}（${counts[k]}）`)));
      list.innerHTML = "";
      if (logFilter === "book") {
        if (!mistakes.length) list.appendChild(el("div.muted", "錯題本是空的。信心 2–3 卻答錯的題目會記在這裡。"));
        mistakes.forEach(m => list.appendChild(el("div.item.static", [
          el("b", m.prompt || ""),
          m.wrong ? el("div.exp-logans", `你說：${m.wrong}`) : null,
          el("div.exp-logfix", [`正確：${m.correction || ""}`, m.source ? el("span.muted", `　出處：${m.source}`) : null]),
        ])));
        if (mistakes.length) list.appendChild(el("div.cardhint", "📜 找第一區村莊的老學者重講，講對就補體力並修正錯題；還沒修正的會在第 1、7 天出現在每日一橋。"));
        return;
      }
      const rows = logFilter === "miss" ? log.filter(r => r.verdict !== "ok") : log;
      if (!rows.length) list.appendChild(el("div.muted", logFilter === "miss" ? "全部答對！" : "還沒有答過題目。走到事件旁邊按 Enter 開始吧。"));
      rows.slice(0, 120).forEach(r => {
        const v = VERDICT[r.verdict] || VERDICT.wrong;
        const qt = QTYPE[r.qtype] ? QTYPE[r.qtype].name : r.qtype;
        const delta = [r.lights ? `${signed(r.lights)} 🏮` : null, r.hp_loss ? `−${r.hp_loss} ❤` : null].filter(Boolean).join("　");
        list.appendChild(el("div.item.static.exp-logrow." + v.cls, [
          el("div.row.between", [el("span", [`${KIND_ICON[r.kind] || "•"} `, el("span.tag." + v.cls, v.text), r.level ? ` 信心 ${r.level}・${qt}` : ` ${qt}`,
            r.repaired ? el("b", { style: { color: "#2f8a4f" } }, "　✨ 已修正") : null, r.origin === "ai" ? " " : null, aiTag(r.origin)]), el("small", delta)]),
          el("div.exp-logq", r.prompt || ""),
          r.original ? el("div.exp-logans", `你原本說的：${r.original}`) : null,
          r.answer ? el("div.exp-logans", `${r.original ? "你現在說的" : "你的回答"}：${r.answer}`) : null,
          r.correction ? el("div.exp-logfix" + (r.verdict === "ok" ? ".ok" : ""), [`${r.verdict === "ok" ? "重點" : "正確說法"}：${r.correction}`,
            r.source ? el("span.muted", `　出處：${r.source}`) : null]) : null,
        ]));
      });
    };
    paint();
    body.append(...head, tabs, list);
    const buttons = opts.clear
      ? [{ text: "繼續逛逛", cls: "ghost", onclick: () => followMe() }, { text: "回港口", onclick: () => APP.api.leaveRoom() }]
      : [{ text: "關閉" }];
    ui.modal(opts.clear ? "📔 探險紀錄：探險完成！" : "📔 探險紀錄", body, buttons);
  }

  function openLog() {
    APP.hints.done("log");
    if (enc || (peer && peer.status === "active")) { ui.toast("先完成目前的事件，再打開探險紀錄。"); return; }
    keys.clear();
    APP.api.send("EXP_LOG", {}).then(err => { if (err) ui.toast(err, "error"); });
  }

  // ================================================================== 遭遇
  function interact() {
    if (!near || busy()) return;
    APP.hints.done("enc");
    if (near.peer) { invitePeer(near.peer); return; }
    const { id, e } = near;
    if (e.data.kind === "boss") {
      const ready = e.data.zone < 0 || (st && st.boss_ready && st.boss_ready[e.data.zone]);
      if (!ready) { ui.toast(`還不能挑戰${e.name}：再完成 ${needMore(e.data.zone)} 件事（或這一區拿到 6 點燈火）。`, "error"); return; }
    }
    keys.clear();
    if (labCapable(e, id)) { openLabChoice(id, e); return; }
    if (me) sendPos();                       // 先讓 Server 知道最新位置（Server 會確認距離）
    later(80, () => APP.api.send("EXP_INTERACT", { encounter_id: id }).then(err => { if (err) ui.toast(err, "error"); }));
  }

  // ================================================================== 日影盤（SPEC-UI §7.1；SPEC-EXP-LAB）
  /** 擴充房裡掛了活動的村民。EXP_WORLD.encounters[].lab 是待 Server 確認的欄位（見交付報告）；場景已有實驗時也算。 */
  function labCapable(e, id) {
    // SPEC-PROTO（W2 補）：只依 Server 的 EXP_WORLD.encounters[].lab === true；場景的 labs 只用來標「實驗中／可加入」
    return !!(world && world.exp_ai === 1 && e.data.kind === "villager" && !doneSet().has(id) && e.data.lab === true);
  }
  /** SPEC-JOURNEY §1「接近村民」：操作版並列「自己試」「一起試」「用自己的話講」。 */
  function openLabChoice(id, e) {
    enc = { id, e, pub: {}, q: null, phase: "labchoice", level: 0, charm: false, battle: null, result: null };
    faceEncounter(e);
  }
  function labEnter(path) {
    const id = enc && enc.id;
    if (!id) return;
    if (me) sendPos();
    const payload = { encounter_id: id };
    if (path) payload.path = path;
    if (!path) { closeEncounter(false); }
    later(80, () => APP.api.send("EXP_INTERACT", payload).then(err => { if (err) ui.toast(err, "error"); }));
  }
  function renderLabChoice(card, head, nav) {
    const { el, button } = ui;
    const sl = sceneLabs.find(l => l.encounter_id === enc.id && l.joinable);
    card.append(head("日影委託", `${enc.e.name}想請你幫忙看影子`),
      el("div.cardhint", "可以自己試、和島上的人一起試，或直接用自己的話講。"));
    const solo = button("自己試", () => labEnter("solo_lab"), "small"), group = button(sl ? `一起試（加入 ${sl.members.join("、")}）` : "一起試", () => labEnter("group_lab"), "small ghost"),
          talk = button("用自己的話講", () => labEnter(null), "small ghost");
    solo.setAttribute("data-primary", "1");
    [solo, group, talk].forEach((b, i) => b.setAttribute("data-labpath", ["solo_lab", "group_lab", "talk"][i]));
    card.append(nav(button("離開", () => closeEncounter(false), "small ghost"), el("div.row", [solo, group, talk])));
  }
  function openLab(lab, priv) {
    const e = isle && lab && isle.encounters.get(lab.encounter_id);
    if (!e) return;
    labSnap = { lab, priv: priv !== undefined ? priv : labSnap.priv };
    if (labCtl && enc && enc.phase === "lab") { labCtl.update(labSnapshot()); return; }
    if (enc && enc.phase !== "labchoice" && enc.phase !== "lab") return;           // 正在別的遭遇：不搶畫面
    enc = { id: lab.encounter_id, e, pub: {}, q: null, phase: "lab", level: 0, charm: false, battle: null, result: null };
    faceEncounter(e);
  }
  const labSnapshot = () => ({ lab: labSnap.lab, priv: labSnap.priv, hp: st ? st.hp : null, items: (st && st.items) || {} });
  function renderLab(card) {
    if (labCtl) labCtl.destroy();
    const root = ui.el("div.lab-root");
    card.append(root);
    labCtl = APP.expLab.create({ root, me: myName(), send: (a, pl) => APP.api.send(a, pl), reducedMotion: () => APP.reducedMotion(), probe: labProbeIntent,
      onHelp: guide ? () => sendGuide("help") : undefined });
    labProbeIntent = false;
    labCtl.update(labSnapshot());
  }
  function closeLab() {
    if (labCtl) { labCtl.destroy(); labCtl = null; }
    labSnap = { lab: null, priv: labSnap.priv };
    if (enc && enc.phase === "lab") closeEncounter(false);
  }
  function onLab(p) {
    const lab = p.lab;
    if (!lab) return;
    if (Array.isArray(lab.chat)) { chatLog = lab.chat.map(c => ({ user: c.user, text: c.text })); paintChat(); }   // 揭曉時一次補上，不逐則補送（§3.5）
    if (lab.phase === "closed" || !(lab.members || []).some(m => m.user === myName())) {
      if (labSnap.lab && labSnap.lab.lab_id === lab.lab_id) closeLab();
      return;
    }
    openLab(lab);
  }
  /** SPEC-EXP-SYNC §1：effect_id 只收 ^[a-z0-9_-]{1,48}$。 */
  function validEffects(list) {
    return (Array.isArray(list) ? list : []).filter(e => typeof e === "string" && EFFECT_ID.test(e));
  }
  /** 場景成果：在掛活動的村民旁點一盞燈（SPEC-PACK §1.9 第 5 條：不畫影長對照）。 */
  function paintEffects() {
    if (!isle || !window.THREE) return;
    effectObjs.forEach(o => isle.group.remove(o));
    effectObjs = [];
    const host = [...isle.encounters.values()].find(e => e.data.lab === true)
      || [...isle.encounters.values()].find(e => sceneLabs.some(l => l.encounter_id === e.data.encounter_id))
      || [...isle.encounters.values()].find(e => e.data.kind === "villager");
    if (!host) return;
    [...effects].forEach((id, i) => {
      const g = new THREE.Group();
      const lamp = new THREE.Mesh(new THREE.SphereGeometry(0.22, 12, 8), new THREE.MeshBasicMaterial({ color: 0xffd36b }));
      lamp.position.set(0, 2.6 + i * 0.5, 0);
      const light = new THREE.PointLight(0xffd36b, 1.4, 7);
      light.position.copy(lamp.position);
      g.add(lamp, light);
      g.position.set(host.data.x + 1.2, 0, host.data.z);
      g.name = "effect:" + id;
      isle.group.add(g);
      effectObjs.push(g);
    });
  }
  function onSceneEffects(list) {
    const fresh = validEffects(list).filter(e => !effects.has(e));
    if (!fresh.length) return;
    fresh.forEach(e => effects.add(e));
    paintEffects();
    ui.toast("✨ 大家的燈火把村民那裡點亮了！");
  }
  /** SPEC-EXP-LAB §3.7：擴充房的關主集合，未到場者可以「先不參戰」。 */
  function paintRallyChip(r) {
    const mine = myName();
    const show = r && !r.closed && world && world.exp_ai === 1 && r.kind === "boss" && (r.need || []).includes(mine)
      && !(r.ready || []).includes(mine) && !(r.excused || []).includes(mine);
    if (!show) { if (rallyChip && (!r || rallyChip.dataset.id === r.encounter_id)) { rallyChip.remove(); rallyChip = null; } return; }
    if (rallyChip) rallyChip.remove();
    const e = isle && isle.encounters.get(r.encounter_id);
    rallyChip = ui.mount(ui.el("div.chip.lab-rally", [
      `🚩 ${r.by || ""} 在集合挑戰${e ? e.name : "關主"}：走過去加入${labCtl ? "（加入會離開實驗，已放的旗照常結算）" : ""}　`,
      ui.button("先不參戰", () => { rallySkipping = r; return APP.api.send("EXP_RALLY_SKIP", { encounter_id: r.encounter_id }).then(err => {
        if (err) ui.toast(err, "error"); else if (rallyChip) { rallyChip.remove(); rallyChip = null; }
      }); }, "small ghost")]));
    rallyChip.dataset.id = r.encounter_id;
  }

  function openEncounter(pub, own) {
    const e = isle && isle.encounters.get(pub.encounter_id);
    if (!e) return;
    // 關主先有開場卡；其他遭遇直接出題，台詞放在題目卡上方（client-ui §1.5 G1：一次一件事、少按一次）
    const phase = !pub.question ? "info" : e.data.kind === "boss" ? "intro" : "question";
    enc = { id: pub.encounter_id, e, pub, q: pub.question, phase, level: 0, charm: false,
            answer: null, hint: null, battle: pub.battle || null, result: null };
    // W5 G08：關主「講」回合先選作答方式（選方式的畫面就是第一個可操作的畫面）；重連、重新載入回到原本那一步
    if (e.data.kind === "boss" && hasOwner(own)) applyRound(own);
    faceEncounter(e);
  }

  // ================================================================== W5 G08 關主作答方式（contract §G；Python 已白名單）
  const hasOwner = p => !!(p && (p.mode_offer || p.my_mode || p.unanswered || p.sitting_out));   // W6-2：sitting_out
  const draftKey = () => (enc && enc.q ? `${enc.id}|${enc.myMode || ""}|${enc.q.concept_id || ""}|${enc.q.prompt || ""}` : null);
  function resetAnswer() { enc.answer = null; enc.hint = null; enc.result = null; enc.level = 0; enc.charm = false; enc.next = null; enc.pend = null; enc.passed = null; }
  /* 審查第 1 項：下一回合的方式選擇在結果卡（或未作答卡）上收到時先收著（enc.pend）。多人回合 Server 送出 5 秒後就自己開始倒數：
   * 5 秒內還沒打開選方式就送一次 ready，用回覆的 left_s 在「下一回合」旁顯示倒數；打開選方式沿用同一個倒數。
   * 那一回合在卡片開著時過了 → 丟掉舊的選擇，用中性的話說「這一回合過去了」；之後的回合照常。單人不限時。 */
  const READY_AFTER_MS = 5000;
  const multiRound = () => !!(enc && enc.battle && Array.isArray(enc.battle.members) && enc.battle.members.length >= 2);
  const readyKey = offer => `${enc.id}:${offer.round}`;
  /** 同一回合的新副本：已知的倒數不被「還沒起算」（left_s null）的副本蓋掉（實機 2 人 600 寬時遇到；G.1 倒數只往下走）。 */
  const staleNull = (old, offer) => !!(old && old.round === offer.round && typeof old.left_s === "number" && offer.left_s == null);
  function setOffer(offer) {
    if (staleNull(enc.modeOffer, offer)) return;
    enc.modeOffer = offer; enc.offerAt = performance.now();
  }
  function holdOffer(offer, at) {
    if (!enc) return;
    if (enc.pend && staleNull(enc.pend.mode_offer, offer)) return;
    const same = !!(enc.pend && enc.pend.mode_offer.round === offer.round);
    enc.pend = { mode_offer: offer, at: at || performance.now(), spoken: same ? enc.pend.spoken : new Set() };
    // 過了的那一回合的說明留著（隊友都答完時下一回合馬上就來，不留就看不到）；按「下一回合」才收起
    if (same || !multiRound() || enc.readySent === readyKey(offer)) return;
    const id = enc.id, round = offer.round;
    later(READY_AFTER_MS, () => {
      if (!enc || enc.id !== id || !enc.pend || enc.pend.mode_offer.round !== round || enc.phase === "mode") return;
      sendMode("ready", enc.pend.mode_offer);
    });
  }
  function roundPassed(u) {
    enc.pend = null; enc.passed = u.round;
  }
  const passedNote = () => (enc && enc.passed ? ui.el("div.cardhint.exp-roundpassed", { role: "status" },
    `第 ${enc.passed} 回合的時間過了，這回合沒有作答，不扣分。${enc.pend ? "" : "隊友答完就會開始下一回合。"}`) : null);
  /** 依本人欄位決定這一回合的畫面：選方式、題面或未作答。at：收到 mode_offer 的時刻（倒數從這裡往下算）。 */
  function applyRound(p, at) {
    if (p.mode_offer) {
      resetAnswer();
      enc.modeOffer = p.mode_offer; enc.offerAt = at || performance.now(); enc.myMode = null; enc.unanswered = null;
      enc.q = null; enc.phase = "mode"; enc.spoken = new Set();
    } else if (p.unanswered) {
      enc.myMode = p.my_mode || null; enc.unanswered = p.unanswered; enc.modeOffer = null; enc.phase = "unanswered";
      const b = enc.battle, me = myName();                // 跳過的回覆不帶 battle：自己這格先標成「已定」，隊友名單不含自己
      if (b && !p.battle && Array.isArray(b.members)) enc.battle = { ...b, members: b.members.map(m => (m.user === me ? { ...m, answered: true } : m)),
        waiting: (b.waiting || []).filter(u => u !== me) };
    } else if (p.my_mode && p.next_question) {
      resetAnswer();
      enc.myMode = p.my_mode; enc.modeOffer = null; enc.unanswered = null; enc.q = p.next_question; enc.phase = "question";
      if (bossDraft && bossDraft.key === draftKey() && enc.q.mode !== "compose") enc.answer = bossDraft.text;   // W6-8：同一題，草稿放回去
    } else if (p.sitting_out) {                           // W6-2：開回合時不在線上：這回合看隊友答，下一回合輪到自己
      resetAnswer();
      enc.myMode = null; enc.modeOffer = null; enc.unanswered = null; enc.q = null; enc.phase = "sitout";
    }
  }
  function renderSitOut(card, head, nav, leave) {
    card.classList.add("x");
    card.append(head("關主戰・你回來了", "這一回合開始時你不在線上，先看隊友作答，下一回合就輪到你。"),
      ui.el("div.cardhint", "不扣分，也不用作答。"));
    card.append(nav(leave(), ui.el("span.count", "等待下一回合……")));
  }
  function sendMode(mode, held) {
    const offer = held || (enc && enc.modeOffer);
    if (!enc || !offer) return;
    const key = readyKey(offer);
    if (mode === "ready") { if (enc.readySent === key) return; enc.readySent = key; }
    APP.api.send("EXP_BOSS_MODE", { encounter_id: enc.id, round: offer.round, mode }).then(err => {
      if (!err) return;
      if (mode !== "ready") ui.toast(err, "info");
      if (enc && enc.phase === "mode" && mode !== "ready") renderPanel();          // 沒送出：按鈕回來
    });
  }
  function renderMode(card, head, nav, leave) {
    const { el } = ui;
    card.append(head("關主戰・講給關主聽", `${enc.pub.boss_name || enc.e.name}：先選一種作答方式`));
    card.append(APP.expBoss.modeBody({ offer: enc.modeOffer, at: enc.offerAt, spoken: enc.spoken, get: () => ({ offer: enc && enc.modeOffer, at: enc && enc.offerAt }),
      onPick: m => sendMode(m), onReady: () => sendMode("ready") }));
    card.append(nav(leave(), el("span.count", `❤ ${st ? st.hp : "?"} / ${st ? st.hp_max : "?"}`)));
  }
  function nextRoundButton() {
    const pend = enc.pend, n = pend || enc.next;
    if (!n) return null;
    const b = ui.button("下一回合 ▸", () => {
      const cur = enc.pend;                                  // 按下去那一刻的（ready 的回覆會換掉 enc.pend，不用畫卡片時的舊值）
      if (cur) { const sp = cur.spoken; applyRound({ mode_offer: cur.mode_offer }, cur.at); enc.spoken = sp; }   // 倒數接著走
      else { applyRound(n); if (n.next_question && !n.my_mode) { resetAnswer(); enc.q = n.next_question; enc.phase = "question"; } }
      renderPanel();
    }, "small");
    if (!pend) return b;
    const timer = APP.expBoss.roundTimer(() => (enc && enc.pend ? { offer: enc.pend.mode_offer, at: enc.pend.at, spoken: enc.pend.spoken } : null));
    return ui.el("span.exp-nextround", [timer, b]);
  }
  function renderUnanswered(card, head, nav, leave) {
    const { el, button } = ui;
    card.classList.add("x");
    card.append(head("關主戰・這回合沒有作答", APP.expBoss.unansweredText(enc.unanswered && enc.unanswered.reason)));
    const b = enc.battle;
    let next = nextRoundButton();
    if (!next && b && (b.won || b.retreat)) next = button(b.won ? "🏆 勝利！" : "回去", () => closeEncounter(false), "small");
    const pn = passedNote();
    if (!next) {
      const mates = b && b.waiting ? b.waiting.filter(u => u !== myName()) : [];
      if (mates.length) card.append(el("div.cardhint", `⏳ 等隊友作答：${mates.join("、")}`));
      next = button("等待中……", null, "small ghost");
      next.disabled = true;
    }
    const nv = nav(leave(), next);
    if (pn) nv.prepend(pn);
    card.append(nv);
  }

  function faceEncounter(e) {
    keys.clear();
    ui.closeBubble(); elderClose = null;
    if (prompt) { prompt.remove(); prompt = null; }
    // 鏡頭推近：角色與對象面對面
    me.h = Math.atan2(e.data.x - me.x, e.data.z - me.z);
    lookAt((me.x + e.data.x) / 2, (me.z + e.data.z) / 2, { r: e.data.kind === "boss" ? 13 : 10, az: 0.45, pol: 1.05, ms: 900 });
    focusMode(true);
    renderPanel();
  }

  function closeEncounter(notify) {
    if (!enc) return;
    if (enc.phase === "lab" && labCtl) { labCtl.destroy(); labCtl = null; }
    if (notify) APP.api.send("EXP_LEAVE_ENCOUNTER", {});
    const r = enc.result;
    enc = null;
    paintStep();
    labels.forEach(lb => lb.node.classList.remove("hidden"));
    if (APP.expLantern && APP.expLantern.active()) { APP.expLantern.hide(); APP.world.setViewShift(0); }
    if (hud.panel) { hud.panel.remove(); hud.panel = null; }
    focusMode(false);
    if (r && r.knocked_out) { knockout(r.knocked_out); return; }
    if (r && r.gate_opened && r.battle && r.battle.won) { gateCutscene(isle.encounters.get(r.encounter_id).data.zone); return; }
    if (!cutscene) followMe();
    if (directorHeld) { const d = directorHeld; directorHeld = null; showDirector(d); }   // 卡片關了才補出一次
    if (r) later(400, () => {
      if (enc) return;
      if (!APP.hints.seen("drag")) APP.hints.show("drag", "拖曳畫面，轉動視角");
      else if (results >= 2) APP.hints.show("log", "<kbd>L</kbd> 看探險紀錄");
    });
  }

  function typeLine(node, text) {
    let i = 0;
    node.textContent = "";
    const tick = () => {
      if (!node.isConnected) return;
      i = Math.min(text.length, i + 2);
      node.textContent = text.slice(0, i);
      if (i < text.length) setTimeout(tick, 22);
    };
    tick();
    node.onclick = () => { i = text.length; node.textContent = text; };
  }

  /**
   * 因果鏈的步驟卡可以拖曳（滑鼠與觸控都用 pointer 事件）：拖到哪個位置就放在那個位置；
   * 那裡已經有卡時：從卡堆拖來的會把它換回卡堆，在位置之間拖曳則兩張互換。拖回下方卡堆就拿回來；
   * 拖到別處放開則不變。沒有拖動時仍當作點選。placed 的長度固定等於卡片數，空位是 null。
   * from：卡堆為 "pool"，已排上的為它的位置。
   */
  let dragEndedAt = 0;
  function chainDrag(node, cardId, from, placed, onDrop) {
    node.style.touchAction = "none";
    node.addEventListener("pointerdown", ev => {
      if (ev.button !== 0) return;
      const sx = ev.clientX, sy = ev.clientY;
      let ghost = null, target = null, dx = 0, dy = 0;
      const pick = (x, y) => {
        const hit = document.elementFromPoint(x, y), t = hit && hit.closest(".exp-slot, .exp-pool");
        if (t === target) return;
        if (target) target.classList.remove("drop");
        target = t;
        if (t) t.classList.add("drop");
      };
      const move = e => {
        if (!ghost) {
          if (Math.hypot(e.clientX - sx, e.clientY - sy) < 6) return;
          const r = node.getBoundingClientRect();
          dx = sx - r.left; dy = sy - r.top;
          ghost = node.cloneNode(true);
          ghost.classList.add("exp-ghost");
          ghost.style.width = r.width + "px";
          document.body.append(ghost);
          node.classList.add("dragging");
        }
        ghost.style.transform = `translate(${e.clientX - dx}px, ${e.clientY - dy}px) rotate(-2deg)`;
        pick(e.clientX, e.clientY);
      };
      const up = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        window.removeEventListener("pointercancel", up);
        if (!ghost) return;                                   // 沒拖動：交給 onclick（點選）
        ghost.remove();
        node.classList.remove("dragging");
        dragEndedAt = performance.now();
        if (target) target.classList.remove("drop");
        if (!target) return;                                  // 放在別處：不變
        if (onDrop) { onDrop(target.classList.contains("exp-slot") ? +target.dataset.i : -1); return; }   // 拼圖遺跡：交給 Server
        if (target.classList.contains("exp-slot")) {
          const i = +target.dataset.i;
          if (from === "pool") placed[i] = cardId;             // 原本的卡（如果有）回到卡堆
          else [placed[i], placed[from]] = [cardId, placed[i] || null];
        } else if (from !== "pool") placed[from] = null;       // 拖回卡堆
        renderPanel();
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
      window.addEventListener("pointercancel", up);
    });
    return node;
  }
  const justDragged = () => performance.now() - dragEndedAt < 300;

  /**
   * 只有畫面真的換了（換遭遇、換階段、換題目、互問換步驟）才播卡片進場動畫；
   * 點選項、選信心、拖卡片等原地重畫用 .still，不重播動畫。
   */
  let vidSeq = 0;
  const vid = o => (o ? (o.__vid || (o.__vid = ++vidSeq)) : 0);
  const viewKeys = new WeakMap();
  function cardFor(panel, key) {
    const same = viewKeys.get(panel) === key;
    viewKeys.set(panel, key);
    return ui.el(same ? "div.cardx.still" : "div.cardx.in");
  }

  /**
   * 拆（迷霧怪、關主戰裡的拆）：怪物說的每一句話飄在牠身邊，點一下就用燈籠照過去（= 選那一句）。
   * 題目卡移到右邊，畫面往左移，讓霧裡的句子看得到（內在整合：Habgood & Ainsworth, 2011）。
   */
  function syncLantern(panel) {
    const L = APP.expLantern;
    const on = !!(L && enc && enc.q && enc.q.type === "fog" && ["question", "wait", "result"].includes(enc.phase));
    panel.classList.toggle("exp-side", on);
    if (!on) {
      if (L && L.active()) { L.hide(); APP.world.setViewShift(0); }
      return;
    }
    APP.world.setViewShift(Math.min(420, window.innerWidth * 0.4) / 2 + 12);
    const first = !L.active();
    const ed = enc.e.data;
    L.show({
      sentences: enc.q.sentences,
      selected: enc.answer && enc.answer.sentence_id,
      anchor: () => new THREE.Vector3(ed.x, isle.height(ed.x, ed.z), ed.z),
      from: () => new THREE.Vector3(me.x, isle.height(me.x, me.z) + 1.15, me.z),
      onPick: id => {
        if (!enc || enc.phase !== "question") return;
        enc.answer = enc.answer || { sentence_id: null, choice: null };
        enc.answer.sentence_id = id;
        renderPanel();
      },
    });
    if (first) lookAt(ed.x * 0.75 + me.x * 0.25, ed.z * 0.75 + me.z * 0.25, { r: 12.5, az: 0.5, pol: 1.15, dy: 2.6, ms: 800 });
  }

  /** 審查第 2、3 項：關主戰（集合到結算）期間收起「下一步」（卡片自己說要做什麼，也不會蓋到回合、關主名稱）；
   *  選方式時島名列不顯示主題計量器（選之前不露題目）。 */
  const inBoss = () => !!(enc && enc.e && enc.e.data.kind === "boss");
  function paintStep() {
    ui.nextStep(inBoss() ? "" : questText()); paintZone();
    document.body.classList.toggle("exp-bossfight", inBoss());   // 關主戰期間島上的浮動名牌收起來，不蓋到回合、關主名稱
  }
  function renderPanel() {
    renderPanelCard();
    paintStep();
    // 這次畫面沒有語音列（換到結果、下一題等）：舊的語音作廢（PM-17）。「判定中」不算：同一題的答案正在送出，
    // 被拒時回到同一題，預覽要留著（ADR §6 T3）
    if (APP.expVoice && !(enc && (enc.phase === "wait" || enc.phase === "talkwait"))) APP.expVoice.settle();
  }
  function renderPanelCard() {
    const { el, button } = ui;
    if (!enc) return;
    if (!hud.panel) hud.panel = ui.mount(el("div.deckpanel.exp-panel"));
    const panel = hud.panel;
    if (enc.phase === "lab" && labCtl && panel.querySelector(".lab-root")) { labCtl.update(labSnapshot()); return; }
    panel.innerHTML = "";
    labels.forEach((lb, id) => lb.node.classList.toggle("hidden", id === enc.id));     // 卡片打開時藏起這個對象的頭頂標籤（R11）
    const e = enc.e, q = enc.q;
    const qt = q && QTYPE[q.type];
    syncLantern(panel);
    panel.appendChild(el("div.decktitle", [el("span", e.icon), e.name, qt ? el("span.tag.v-pending", `${qt.name}・${qt.desc}`) : null]));
    if (enc.battle) panel.appendChild(hud.bossbar = bossBar(enc.battle));
    if (enc.battle && enc.restored) panel.appendChild(el("div.exp-restored", { role: "status" },     // W6-1：伺服器重啟後還原
      "伺服器重新啟動過，這場關主戰接著打：題目、作答方式和剩下的時間都和剛才一樣。"));
    if (enc.battle && enc.pickReason && enc.phase !== "mode") panel.appendChild(pickReasonNode());   // G08：選方式時不給選題原因
    const card = cardFor(panel, `${vid(enc)}|${enc.phase}|${vid(enc.q)}`);
    panel.appendChild(card);
    const head = (kicker, title) => el("div.cardhead", [el("div.cardicon", e.icon), el("div", [el("div.kicker", kicker), el("div.cardtitle", title)])]);
    const nav = (...btns) => el("div.cardnav", btns);
    const leave = () => button("離開", () => closeEncounter(true), "small ghost");

    if (enc.phase === "rally") return renderRally(card, head, nav);
    if (enc.phase === "labchoice") return renderLabChoice(card, head, nav);
    if (enc.phase === "lab") { card.append(head("日影委託", e.name)); return renderLab(card); }
    if (enc.phase === "jigsaw") return renderJigsaw(card, head, nav, leave);
    if (enc.phase === "info" || enc.phase === "intro") {
      const line = el("div.exp-line");
      card.append(head(e.data.kind === "boss" ? "關主戰" : "遭遇", e.name), line);
      typeLine(line, enc.pub.line || "……");
      if (enc.phase === "info") card.append(nav(el("span"), button("好", () => closeEncounter(true), "small")));
      else card.append(nav(leave(), button(e.data.kind === "boss" ? "⚔️ 應戰" : "接受挑戰 ▸", () => { enc.phase = "question"; renderPanel(); }, "small")));
      return;
    }
    if (enc.phase === "mode") return renderMode(card, head, nav, leave);
    if (enc.phase === "unanswered") { card.classList.add("exp-stickynav"); return renderUnanswered(card, head, nav, leave); }
    if (enc.phase === "sitout") return renderSitOut(card, head, nav, leave);
    if (enc.phase === "submitted") {                       // W6-1：答案已經在 Server（重送時才知道），等這一回合結算
      card.append(head("關主戰・答案已經交出", "答案已經交出，等這一回合結算。"), ui.el("div.cardhint", "結果出來會直接顯示在這裡。"));
      card.append(nav(leave(), ui.el("span.count", "等待結算……")));
      return;
    }
    if (enc.phase === "question") { renderQuestion(card, head, nav, leave); if (enc.q && (enc.q.mode === "compose" || enc.q.type === "fog")) moreCue(card); return; }
    if (enc.phase === "wait") {
      const villager = e.data.kind === "villager";       // 村民題：聽眾的反應，不出現老學者（M1）
      card.append(head("判定中", villager ? `🧑‍🌾 ${e.name}正在想你說的話……` : "🌫️ 老學者正在看你的說法……"),
        el("div.cardhint", "AI 判定通常只要幾秒；如果 AI 連不上，會改用自動比對。"), el("div.exp-spinner"));
      return;
    }
    if (enc.phase === "result") { if (enc.battle) card.classList.add("exp-stickynav"); return renderResult(card, head, nav); }   // 審查第 1 項：倒數在「下一回合」旁，看得到
    if (enc.phase === "talk") return renderTalk(card, head, nav);
    if (enc.phase === "talkwait") {
      card.append(head("判定中", `🧑‍🌾 ${e.name}正在想你說的話……`), el("div.exp-spinner"),
        nav(button("先離開", skipTalk, "small ghost"), el("span.muted", "Esc 也可以先離開")));     // 判定中也有出口（R3）
      return;
    }
    if (enc.phase === "talkresult") return renderTalkResult(card, head, nav);
  }

  /** 審查第 5 項：卡片底下還有東西（信心、送出）時，底部有一行看得到的提示；捲到底就收起來。 */
  function moreCue(card, text) {
    const cue = ui.el("div.exp-morecue", { "aria-hidden": "true" }, text || "▼ 往下還有信心和送出");
    if (card.parentElement) card.after(cue); else card.append(cue);       // 複審第 3 項：掛在卡片外面、緊貼底邊，不蓋到卡片裡的東西
    const upd = () => { cue.hidden = card.scrollHeight - card.clientHeight - card.scrollTop <= 4; };
    card.addEventListener("scroll", upd, { passive: true });
    requestAnimationFrame(upd);
  }

  // ================================================================== 村民的「講 → 被問 → 修」（expedition §4.2）
  /** 打開再講一次或反問的卡（結果卡的下一步，或重連時照 EXP_STATE.talk）。 */
  function openTalk(t) {
    if (!t) return;
    if (!enc || enc.id !== t.encounter_id) {
      const e = isle && isle.encounters.get(t.encounter_id);
      if (!e) return;
      enc = { id: t.encounter_id, e, pub: { line: "" }, q: null, phase: "talk", level: 0, charm: false, answer: null,
              hint: null, battle: null, result: null };
      enc.talk = t; enc.talkDraft = "";
      faceEncounter(e);
      if (t.awaiting) { enc.phase = "talkwait"; renderPanel(); }
      return;
    }
    enc.talk = t; enc.talkDraft = ""; enc.talkResult = null; enc.talkChoice = null; enc.talkSkipping = false;
    enc.phase = t.awaiting ? "talkwait" : "talk";
    renderPanel();
  }
  function skipTalk() {
    if (enc && enc.talk && enc.talk.stage === "followup") {     // I-12、SPEC-EXP-AI §3.1：略過（或判定中離開）也要看到更正與出處
      const t = enc.talk;
      enc.talkSkipping = true;
      enc.phase = "talkwait";
      renderPanel();
      APP.api.send("EXP_TALK", { encounter_id: t.encounter_id, stage: t.stage, skip: true }).then(err => {
        if (err && enc && enc.talkSkipping) closeEncounter(false);
      });
      return;
    }
    if (enc && enc.talk) APP.api.send("EXP_TALK", { encounter_id: enc.talk.encounter_id, stage: enc.talk.stage, skip: true });
    closeEncounter(false);
  }
  // 追問的類型（companion apprentice.INTENTS；I-12）與發問者：學徒只在單人時出現（SPEC-EXP-AI §5），多人一律是村民
  const FOLLOWUP_KIND = { new_condition: "換個條件", causal_link: "補上原因", counterexample: "找反例", original: "回到原題", observe: "觀察看看" };
  const byApprentice = f => !!(f && f.asker === "apprentice" && others.size === 0);
  const SHORTAGE_TEXT = "這位關主的題目暫時用完了，這次先回去。燈火和進度都保留，之後可以再來挑戰。";
  const byMonster = f => !!(f && f.asker === "monster");                 // G08 §C：迷霧怪的證據追問
  const askerShort = f => (byApprentice(f) ? "學徒" : byMonster(f) ? "迷霧怪" : "村民");
  /** talk_result 的更正：I-12 的 {correction, source} 物件，或舊版平鋪的 correction／source 字串。 */
  function correctionOf(r) {
    const c = r && r.correction;
    if (c && typeof c === "object") return typeof c.correction === "string" ? oneSource(c.correction, typeof c.source === "string" ? c.source : "") : null;
    return typeof c === "string" && c ? oneSource(c, typeof r.source === "string" ? r.source : "") : null;
  }
  /** 審查第 6 項：出處只出現一次。更正句尾已經用括號附了出處 → 拿掉括號那段，留下「出處：」；句子裡別處提到 → 不再另列。 */
  function oneSource(text, source) {
    if (!source) return { correction: text, source };
    const t = String(text).trim();
    for (const [l, r] of [["（", "）"], ["(", ")"]]) {
      const tail = `${l}${source}${r}`;
      if (t.endsWith(tail)) return { correction: t.slice(0, -tail.length).trim(), source };
      if (t.endsWith(tail + "。")) return { correction: t.slice(0, -(tail.length + 1)).trim() + "。", source };
    }
    return t.includes(source) ? { correction: t, source: "" } : { correction: t, source };
  }
  function renderFollowup(card, head, nav) {
    const { el, button } = ui;
    const t = enc.talk, f = t.followup;
    const who = byApprentice(f) ? "🐣 學徒" : byMonster(f) ? `🌫️ ${enc.e.name}` : `🧑‍🌾 ${enc.e.name}`;
    const pn = f.point_name || t.point_name;           // 迷霧追問沒有重點名稱（G08）
    card.append(head(`被問・${FOLLOWUP_KIND[f.intent] || "追問"}`, pn ? `關於〈${pn}〉，${askerShort(f)}想問你` : `${askerShort(f)}想問你`));
    card.append(el("div.exp-say", [el("b", who), "：", f.prompt || ""]));
    card.append(el("div.muted", f.bonus_eligible ? "答對 +1 燈火・跳過不扣分" : "這一題不加燈火・跳過不扣分"));
    const problem = el("div.problem");
    const choice = f.modality === "choice" && Array.isArray(f.choices) && f.choices.length;
    let input;
    if (choice) {
      const pick = id => { enc.talkChoice = id; enc.talkDraft = ""; renderPanel(); };
      const btns = f.choices.map((c, i) => {
        const on = enc.talkChoice === c.choice_id;
        const b = el("button.btn.small" + (on ? "" : ".ghost"), { type: "button", role: "radio", onclick: () => pick(c.choice_id) }, c.text);
        b.dataset.fchoice = c.choice_id;
        b.setAttribute("aria-checked", on ? "true" : "false");
        b.tabIndex = on || (!enc.talkChoice && i === 0) ? 0 : -1;
        return b;
      });
      input = el("div.exp-fchoices", { role: "radiogroup", "aria-label": "你的答案", onkeydown: ev => {      // 方向鍵在選項間移動並選取
        const d = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[ev.key];
        if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); skipTalk(); return; }
        if (!d) return;
        ev.preventDefault(); ev.stopPropagation();
        const i = Math.max(0, f.choices.findIndex(c => c.choice_id === enc.talkChoice));
        const n = f.choices[(i + d + f.choices.length) % f.choices.length];
        pick(n.choice_id);
        setTimeout(() => { const x = hud.panel && hud.panel.querySelector(`[data-fchoice="${CSS.escape(n.choice_id)}"]`); if (x) x.focus(); }, 0);
      } }, btns);
      card.append(el("label", "你的答案"), input);
      if (f.allow_text) {                                   // G08：選項之外也可以用自己的話回應（擇一）
        const alt = el("textarea", { rows: 2, maxLength: 160, placeholder: "或用自己的話回應……", value: enc.talkDraft || "",
          "aria-label": "或用自己的話回應", oninput: ev => { enc.talkDraft = ev.target.value; if (ev.target.value.trim() && enc.talkChoice) { enc.talkChoice = null; renderPanel(); } },
          onkeydown: ev => { if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); skipTalk(); } } });
        alt.dataset.followText = "1";
        card.append(el("label", "或用自己的話回應"), alt);
      }
      setTimeout(() => { const x = input.querySelector("[tabindex='0']"); if (x && !card.contains(document.activeElement)) x.focus(); }, 50);
    } else {
      input = el("textarea", { rows: 3, maxLength: 160, placeholder: "用 1–2 句回答……", value: enc.talkDraft || "",
        oninput: ev => { enc.talkDraft = ev.target.value; },
        onkeydown: ev => { if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); skipTalk(); } } });
      card.append(el("label", "你的回答"), input);
      const vb = APP.expVoice && APP.expVoice.bar(text => { enc.talkDraft = text; input.value = text; return send(APP.api.voiceConfirm); },
        `${enc.id}:followup:${f.question || ""}`);
      if (vb) card.append(vb);
      setTimeout(() => input.focus(), 50);
    }
    const send = via => {
      let payload;
      const typed = choice && f.allow_text && !enc.talkChoice ? (enc.talkDraft || "").trim() : "";
      if (typed) {
        if (typed.length > 160) { problem.textContent = "請先寫下你的說法（1–160 字）。"; return Promise.resolve(problem.textContent); }
        enc.talkText = typed;
        payload = { encounter_id: t.encounter_id, stage: t.stage, text: typed };
      } else if (choice) {
        const c = f.choices.find(x => x.choice_id === enc.talkChoice);
        if (!c) { problem.textContent = f.allow_text ? "請選一個答案，或寫下你的說法。" : "請先選一個答案。"; return Promise.resolve(problem.textContent); }
        enc.talkText = c.text;
        payload = { encounter_id: t.encounter_id, stage: t.stage, choice_id: c.choice_id };
      } else {
        const text = (enc.talkDraft || "").trim();
        if (!text || text.length > 160) { problem.textContent = "請先寫下你的說法（1–160 字）。"; return Promise.resolve(problem.textContent); }
        enc.talkText = text;
        payload = { encounter_id: t.encounter_id, stage: t.stage, text };
      }
      enc.phase = "talkwait";
      renderPanel();
      return (typeof via === "function" ? via : APP.api.send)("EXP_TALK", payload).then(err => {
        if (err && enc && enc.phase === "talkwait") { enc.phase = "talk"; renderPanel(); ui.toast(err, "error"); }
        return err;
      });
    };
    const go = button("回答 ▸", send, "small");
    go.dataset.talkSend = "1";
    card.append(problem, nav(button("先跳過（不扣分）", skipTalk, "small ghost"), go));
  }
  function renderTalk(card, head, nav) {
    const { el, button } = ui;
    const t = enc.talk, retell = t.stage === "retell";
    if (!retell && t.followup && typeof t.followup === "object") return renderFollowup(card, head, nav);
    card.append(head(retell ? "修・再講一次" : "被問・村民反問", retell ? `再講一次「${t.point_name}」` : `關於〈${t.point_name}〉，村民想問你`));
    if (retell) card.append(el("label", "你原本說的"), el("div.cracked", t.original || "（沒有寫）"));
    else card.append(el("div.exp-say", `🧑‍🌾 ${t.question}`));
    const problem = el("div.problem");
    const ta = el("textarea", { rows: 3, maxLength: 160, placeholder: retell ? "看過正確說法了，用自己的話再講一次……" : "用 1–2 句回答村民……",
      value: enc.talkDraft || "", oninput: ev => { enc.talkDraft = ev.target.value; },
      onkeydown: ev => { if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); skipTalk(); } } });      // Esc：先不回答（R13）
    card.append(el("label", retell ? "你現在說的" : "你的回答"), ta);
    const vb = APP.expVoice && APP.expVoice.bar(text => { enc.talkDraft = text; ta.value = text; return send(APP.api.voiceConfirm); },
      `${enc.id}:talk:${t.stage}:${t.question || t.point_name || ""}`);
    if (vb) card.append(vb);
    if (!retell && APP.expVoice) APP.expVoice.say(t.question);     // 朗讀開著才唸；字幕（上面的文字）永遠都在
    setTimeout(() => ta.focus(), 50);
    if (!retell && t.peer_hint) card.append(el("div.muted", { style: { marginTop: "6px" } }, "🧭 也可以找隊友互問"));
    const send = via => {
      const text = (enc.talkDraft || "").trim();
      if (!text || text.length > 160) { problem.textContent = "請先寫下你的說法（1–160 字）。"; return Promise.resolve(problem.textContent); }
      enc.talkText = text;
      enc.phase = "talkwait";
      renderPanel();
      return (typeof via === "function" ? via : APP.api.send)("EXP_TALK", { encounter_id: t.encounter_id, stage: t.stage, text }).then(err => {
        if (err && enc && enc.phase === "talkwait") { enc.phase = "talk"; renderPanel(); ui.toast(err, "error"); }
        return err;
      });
    };
    card.append(problem, nav(button("先不回答", skipTalk, "small ghost"), button(retell ? "再講一次 ▸" : "回答 ▸", send, "small")));
  }
  function showTalkResult(r) {
    if (!enc || !enc.talk || r.encounter_id !== enc.id) return;
    enc.talkResult = r;
    enc.phase = "talkresult";
    const e = enc.e, v = r.verdict;
    if (v === "ok") { APP.sound.play("correct"); burstAt(e.data.x, e.data.z, VERDICT.ok.color); }
    else APP.sound.play(v === "wrong" ? "wrong" : "click");
    results++;
    renderPanel();
    if (r.lights > 0 && r.followed_explanation !== true) later(260, () => { APP.sound.play("lantern"); APP.fx.fly(".exp-panel .exp-gain", ".exp-lv", "🏮", r.lights); });
    if (r.repaired && !visitRepaired.includes(r.point_name)) visitRepaired.push(r.point_name);   // 「講對了」寫在卡片上方的橫幅，不再蓋住內容（R12）
    lastVillager = r.encounter_id;
    if (r.level_up) later(900, () => APP.fx.celebrate("🎉", `升到 Lv ${r.level_up}`, "體力上限 +1", "levelup"));
  }
  function renderTalkResult(card, head, nav) {
    const { el, button } = ui;
    const r = enc.talkResult, v = VERDICT[r.verdict] || VERDICT.wrong, retell = r.stage === "retell";
    const corr = correctionOf(r);
    if (r.skipped) {                                         // 略過或離開：不扣分，仍呈現更正與出處（SPEC-EXP-AI §3.1）
      card.classList.add("x");
      card.append(head("被問・先跳過", "沒關係，跳過不扣分。"));
      if (corr) card.append(el("label", "正確說法"), el("div.item.static.fix-in", [corr.correction, corr.source ? el("div.muted", `出處：${corr.source}`) : null]));
      card.append(nav(el("span.muted", "Esc 也可以關閉"), button("繼續探索", () => closeEncounter(false), "small")));
      return;
    }
    const monster = !retell && byMonster(enc.talk && enc.talk.followup);
    card.classList.add(r.verdict === "ok" ? "gold" : r.verdict === "wrong" ? "crack" : "x");
    card.append(head(retell ? "修・再講一次" : monster ? "被問・迷霧怪追問" : "被問・村民反問",
      monster ? (r.verdict === "ok" ? "🌫️ 霧又散開了一些。" : "🌫️ 霧還在，看看下面是哪條證據推翻了錯的說法。") : villagerLine(r.verdict, corr && corr.correction)));
    if (r.repaired) card.append(el("div.exp-fixbanner", `✨ 你把〈${r.point_name}〉講對了・記進探險紀錄（已修正）`));
    if (r.followed_explanation === true) card.append(el("div.exp-minor.exp-followed", "已跟著說明完成"));   // W6-3：不加燈火
    else if (r.lights > 0) card.append(el("div.exp-minor", [el("span.exp-gain.pop", `${signed(r.lights)} 🏮`), " 回答得好"]));
    if (retell) {
      card.append(el("div.exp-compare", [
        el("div", [el("label", "你原本說的"), el("div.cracked", r.original || "（沒有寫）")]),
        el("div", [el("label", "你現在說的"), el("div" + (r.verdict === "wrong" ? ".cracked" : ".item.static"), r.text)]),
      ]));
    } else card.append(el("label", "你的回答"), el("div" + (r.verdict === "wrong" ? ".cracked" : ".item.static"), r.text || enc.talkText || ""));
    const d = r.detail || {};
    card.append(el("div.exp-judge", d.judge === "ai" ? "🤖 AI 判定" : `🔎 自動比對${d.feedback ? "：" + d.feedback : ""}`));
    if (corr) card.append(el("label", monster ? "這次的重點" : r.verdict === "ok" ? "村民記下的重點" : "正確說法"), el("div.item.static" + (r.verdict === "ok" ? "" : ".fix-in"), [corr.correction, corr.source ? el("div.muted", `出處：${corr.source}`) : null]));
    const pending = !monster && !doneSet().has(r.encounter_id);   // 委託還沒完成：要再正式講一次（規則不變；迷霧追問不適用）
    if (retell && r.repaired) card.append(el("div.muted", { style: { marginTop: "6px" } }, "委託要再找村民正式講一次才算完成。"));
    if (!retell && r.verdict !== "ok") card.append(el("div.muted", { style: { marginTop: "6px" } }, monster ? "追問答錯不扣體力，看看重點就好。" : "反問答錯不扣體力，看看重點就好。"));
    let left = el("span.count", `❤ ${st ? st.hp : "?"} / ${st ? st.hp_max : "?"}　🏮 ${st ? st.lights : "?"}`), next;
    if (r.talk) { next = button(r.talk.stage === "retell" ? "再講一次 ▸" : `${askerShort(r.talk.followup)}想問你 ▸`, () => openTalk(r.talk), "small"); next.dataset.talkOpen = "1"; }
    else if (pending) {                                      // R4：主按鈕直接開同一位村民的正式題
      left = button("先去別處", () => closeEncounter(false), "small ghost");
      next = button("正式講一次 ▸", () => formalTalk(r.encounter_id), "small");
    } else next = button("繼續探索", () => closeEncounter(false), "small");
    card.append(nav(left, next));
  }

  function bossBar(b) {
    const { el } = ui;
    const pips = Array.from({ length: b.hp_max }, (_, i) => el("i" + (i < b.hp ? ".on" : "")));
    const bar = el("div.exp-bossbar", [el("span", `回合 ${Math.min(b.round, b.max_rounds)} / ${b.max_rounds}`), el("div.pips", pips)]);
    const ms = b.members || [];
    if (ms.length < 2 || b.won || b.retreat) return bar;
    // 合作關主戰：每位隊友這一回合答了沒（✅ 答完、⏳ 還在想、💫 退出）
    // W6-2：離線的隊友（📴）、等他回來的秒數（Server 給；兩則訊息之間本機倒數，到 0 停住，不自己結算）
    const mates = el("div.exp-mates", ms.map(m => el("span.exp-mate" + (!m.alive ? ".down" : m.offline ? ".off" : m.answered ? ".ok" : ""),
      `${!m.alive ? "💫" : m.offline ? "📴" : m.answered ? "✅" : "⏳"} ${m.user}${m.user === myName() ? "（你）" : m.offline ? "（離線）" : ""}`)));
    return el("div", [bar, mates, offlineWait(b.offline_wait)]);
  }
  let offWaitSeen = null;                 // {sig, at}：同一份 offline_wait 重畫時倒數接著走
  function offlineWait(w) {
    if (!w || !Array.isArray(w.users) || !w.users.length) { offWaitSeen = null; return null; }
    const sig = JSON.stringify(w);
    if (!offWaitSeen || offWaitSeen.sig !== sig) offWaitSeen = { sig, at: performance.now() };
    const at = offWaitSeen.at, who = w.users.join("、");
    const text = () => {
      const left = w.running ? Math.max(0, w.left_s - Math.floor((performance.now() - at) / 1000)) : w.left_s;
      return w.running ? `📴 等 ${who} 回來：最多再 ${left} 秒` : `📴 ${who} 暫時離線，大家答完後最多再等 ${left} 秒`;
    };
    const n = ui.el("div.exp-offwait", { role: "status" }, text());
    if (w.running) {
      const t = setInterval(() => { if (!n.isConnected) { clearInterval(t); return; } n.textContent = text(); }, 250);
    }
    return n;
  }
  /** 關主為你挑這一題的原因（AC-EAI-07）：只讀本人 EXP_BATTLE 頂層的 pick_reason，從不讀公開的 battle 快照。 */
  function pickReasonNode() {
    return ui.el("div.exp-pickreason", { role: "note" }, `🎯 ${APP.expAssist.reasonText(enc.pickReason.reason_key)}`);
  }
  function paintPickReason() {
    const panel = hud.panel;
    if (!enc || !panel) return;
    const old = panel.querySelector(".exp-pickreason");
    const nb = enc.battle && enc.pickReason ? pickReasonNode() : null;
    if (old && nb) old.replaceWith(nb);
    else if (old) old.remove();
    else if (nb && hud.bossbar && hud.bossbar.isConnected) hud.bossbar.after(nb);
  }

  function paintBossBar() {
    if (!enc || !enc.battle || !hud.bossbar || !hud.bossbar.isConnected) return renderPanel();
    const nb = bossBar(enc.battle);
    hud.bossbar.replaceWith(nb);
    hud.bossbar = nb;
  }

  /** 上一回合每個人的結果（合作關主戰）。 */
  function lastRound(b) {
    const { el } = ui;
    if (!b || !b.last || !b.last.length || !b.members || b.members.length < 2) return null;
    return el("div.exp-mates", b.last.map(a => el("span.exp-mate" + (a.verdict === "ok" ? ".ok" : ""),
      `${a.verdict == null ? "·" : (VERDICT[a.verdict] || VERDICT.wrong).icon} ${a.user}${a.damage ? ` ⚔️${a.damage}` : ""}`)));   // 未作答不是答錯
  }

  function renderQuestion(card, head, nav, leave) {
    const { el, button } = ui;
    const q = enc.q, kind = q.type || q.qtype, compose = q.mode === "compose";
    const title = kind === "talk" ? (q.prompt || "") : kind === "fog" ? "怪物說的話裡有一句是錯的，用燈籠照出來" : (q.prompt || "");
    // 講給村民聽：題卡寫出「〈概念〉・重點」，玩家知道這一題是哪個概念的哪一個重點（M6）
    const zt = kind === "talk" && world.zones[enc.e.data.zone] ? world.zones[enc.e.data.zone].title : "";
    card.append(head(zt && q.point_name ? `${QTYPE[kind].name}・〈${zt}〉・${q.point_name}` : QTYPE[kind].name, title));
    if (q.origin === "ai") card.append(aiTag(q.origin));
    if (enc.pub.line && e_kind() !== "boss" && !enc.battle) {
      card.append(el("div.exp-say", enc.pub.line));
      if (APP.expVoice) APP.expVoice.say(enc.pub.line);       // 朗讀開著才唸；字幕永遠都在
    }
    if (q.original) card.append(el("label", "你之前的說法"), el("div.cracked", q.original));
    const problem = el("div.problem");
    let body;
    if (compose) {                                     // G08：證據組句（操作推理；不顯示語音列）
      if (!Array.isArray(enc.answer) || enc.answer.length !== q.slots) enc.answer = Array.from({ length: q.slots }, () => null);
      body = APP.expBoss.composeBody(q, enc.answer, (next, focus) => {
        enc.answer = next;
        renderPanel();
        const [what, id] = focus.split(":");
        const pnl = hud.panel;
        if (!pnl) return;
        let t = null;
        if (what === "up" || what === "down") t = pnl.querySelector(`[data-cmove="${what}"][data-eid="${CSS.escape(id)}"]:not([disabled])`)
          || pnl.querySelector(`[data-cmove][data-eid="${CSS.escape(id)}"]:not([disabled])`);
        else if (what === "add" && next.includes(id)) t = pnl.querySelector("[data-cadd]:not([disabled])") || pnl.querySelector("[data-compose-send]");
        else t = pnl.querySelector(`[data-cadd][data-eid="${CSS.escape(id)}"]`);
        if (t) t.focus();
      });
    } else if (kind === "talk") {
      const ta = el("textarea", { rows: 3, maxLength: 160, placeholder: "用 1–2 句、自己的話說說看……", value: enc.answer || "",
        oninput: ev => { enc.answer = ev.target.value; meter(); if (enc.e.data.kind === "boss") bossDraft = { key: draftKey(), text: enc.answer }; } });
      const bar = el("div.meterbar", [el("i")]), m = el("div.meter", [bar, el("span")]);
      const meter = () => {
        const n = (enc.answer || "").trim().length;
        m.className = "meter " + (n > 160 ? "over" : n >= 12 ? "good" : n ? "short" : "");
        bar.firstChild.style.width = Math.min(100, n / 1.6) + "%";
        m.lastChild.textContent = `${n} / 160`;
      };
      meter();
      // G11：語音列（有轉寫器才出現）；確認後走同一個 submitAnswer，只是改由 Python 送一次
      const vb = APP.expVoice && APP.expVoice.bar(text => { enc.answer = text; ta.value = text; meter(); return submitAnswer(problem, APP.api.voiceConfirm); },
        `${enc.id}:question:${(enc.q && (enc.q.id || enc.q.question_id || enc.q.prompt)) || ""}`, { above: () => betRow({ compact: true }) });
      body = el("div.cardbody", vb ? [ta, m, vb] : [ta, m]);
      setTimeout(() => ta.focus(), 50);
    } else if (kind === "fog") {
      enc.answer = enc.answer || { sentence_id: null, choice: null };
      const list = el("div.choices", q.sentences.map(s => el("div.choice" + (enc.answer.sentence_id === s.sentence_id ? ".sel" : ""), {
        onclick: () => { enc.answer.sentence_id = s.sentence_id; renderPanel(); } }, [el("div.ctext", s.text)])));
      body = el("div.cardbody", [el("div.cardhint", "🏮 點霧裡飄著的句子，用燈籠照出錯的那一句（也可以直接點下面的句子）。"), list]);
      if (q.reason_choices && q.reason_choices.length && enc.answer.sentence_id) {
        body.append(el("label", "它錯在哪裡？"), el("div.choices", q.reason_choices.map((r, i) => el("div.choice" + (enc.answer.choice === i ? ".sel" : ""), {
          onclick: () => { enc.answer.choice = i; renderPanel(); } }, [el("div.ctext", r)]))));
      }
    } else if (kind === "chain") {
      if (!Array.isArray(enc.answer) || enc.answer.length !== q.cards.length) enc.answer = q.cards.map(() => null);
      const placed = enc.answer, byId = Object.fromEntries(q.cards.map(c => [c.card_id, c]));
      const slots = el("div.exp-slots", q.cards.map((_, i) => {
        const c = placed[i] && byId[placed[i]];
        const slot = el("div.exp-slot" + (c ? ".full" : ""), { "data-i": String(i),
          onclick: () => { if (c && !justDragged()) { placed[i] = null; renderPanel(); } } },
          [el("span.n", String(i + 1)), c ? c.text : "（空位）"]);
        return c ? chainDrag(slot, c.card_id, i, placed) : slot;
      }));
      const pool = el("div.fan.exp-pool", q.cards.filter(c => !placed.includes(c.card_id)).map((c, k) =>
        chainDrag(el("div.mini", { style: { "--k": (k % 3) - 1 },
          onclick: () => { if (!justDragged()) { placed[placed.indexOf(null)] = c.card_id; renderPanel(); } } }, c.text), c.card_id, "pool", placed)));
      body = el("div.cardbody", [el("div.cardhint", "從原因到結果排好步驟卡：可以拖曳到任一個位置、在位置之間拖曳調換順序，拖回下方就拿回來；也可以直接點選。"), slots, pool]);
    } else {
      const grid = q.choices.every(c => c.length <= 6);
      body = el("div.cardbody", [el("div.choices" + (grid ? ".grid2" : ""), q.choices.map((c, i) =>
        el("div.choice" + (enc.answer === i ? ".sel" : ""), { onclick: () => { enc.answer = i; renderPanel(); } }, [el("div.ctext", c)])))]);
    }
    card.append(body);
    if (enc.hint) card.append(el("div.sidecard", [el("label", "💡 提示卷"), el("div", enc.hint)]));
    const hints = (st && st.items && st.items.hint) || 0;
    const hintBtn = !enc.hint && hints > 0 ? button(`💡 提示卷（${hints}）`, () => useItem("hint"), "small ghost") : null;
    card.append(betRow());
    const submit = button("送出 ▸", () => submitAnswer(problem), "small");
    submit.dataset.answerSend = "1";
    if (compose) {
      submit.dataset.composeSend = "1";
      if (APP.expBoss.composeReady(q, enc.answer)) { submit.disabled = true; submit.title = APP.expBoss.composeReady(q, enc.answer); }
    }
    card.append(problem, nav(el("div.row", [leave(), hintBtn]), submit));
  }

  /** 信心（押）：題目卡下方的三個選項 1–3，送出前一定要選。 */
  function betRow(opts = {}) {
    const { el } = ui;
    const cur = BETS.find(b => b.level === enc.level);
    const boxes = BETS.map(b => el("button.exp-bet" + (enc.level === b.level ? ".sel" : ""), {
      type: "button", title: `${b.gain}・${b.loss}`,
      onclick: () => { enc.level = b.level; renderPanel(); },
    }, [el("b", String(b.level)), el("span.exp-betname", [b.title, el("small.exp-betpts", b.short)])]));
    const charms = (st && st.items && st.items.charm) || 0;
    const charm = charms > 0 && opts.charm !== false ? el("label.exp-charm", [
      el("input", { type: "checkbox", checked: enc.charm, onchange: ev => { enc.charm = ev.target.checked; } }), `🧿 護符（${charms}）`]) : null;
    return el("div.exp-betbox", [
      el("div.exp-betrow", [el("span.exp-betlabel", "信心"), el("div.exp-bets", boxes), charm]),
      // 第一次出現時一句提示，之後只在選了以後顯示這一格的得失（C4）
      opts.compact ? null                                   // 語音預覽：省一行，「送出這段話」不必捲動就看得到（得失寫在按鈕上）
        : cur ? el("div.exp-betinfo", `${cur.gain}・${cur.loss}`)
        : !hudFlags.bet ? el("div.exp-betinfo", "越有把握，答對拿越多，答錯也扣越多。照實選最划算。") : null,
    ]);
  }

  function answerReady() {
    const q = enc.q, a = enc.answer;
    if (![1, 2, 3].includes(enc.level)) return "請先選信心（1–3）。";
    if (q.mode === "compose") return APP.expBoss.composeReady(q, a);
    if (q.type === "talk") return typeof a === "string" && a.trim().length > 0 && a.trim().length <= 160 ? null : "請先寫下你的說法（1–160 字）。";
    if (q.type === "fog") {
      if (!a || !a.sentence_id) return "請先點出錯的那一句。";
      if (q.reason_choices && q.reason_choices.length && a.choice == null) return "請選它錯在哪裡。";
      return null;
    }
    if (q.type === "chain") return a && a.length === q.cards.length && a.every(Boolean) ? null : "請把每一張步驟卡都排上去。";
    return Number.isInteger(a) ? null : "請選一個答案。";
  }

  function submitAnswer(problem, via) {
    const why = answerReady();
    if (why) { problem.textContent = why; return Promise.resolve(why); }
    const a = enc.q.type === "talk" ? enc.answer.trim() : enc.answer;
    const payload = { encounter_id: enc.id, level: enc.level, answer: a, use_charm: !!enc.charm };
    bossDraft = null;                           // 交出去了：以 Server 的 answered 為準
    flag("bet");                                // 信心的提示只說一次（C4）
    enc.phase = "wait";
    renderPanel();
    return (typeof via === "function" ? via : APP.api.send)("EXP_ANSWER", payload)
      .then(err => { if (err && enc) { enc.phase = "question"; renderPanel(); ui.toast(err, "error"); } return err; });
  }

  function useItem(item) {
    APP.api.send("EXP_USE_ITEM", { item }).then(err => { if (err) ui.toast(err, "error"); });
  }

  function showResult(res) {
    if (!enc || res.encounter_id !== enc.id) return;
    enc.result = res;
    enc.phase = "result";
    const e = enc.e, v = res.verdict;
    if (res.battle) enc.battle = res.battle;
    if (res.mode_offer) holdOffer(res.mode_offer);                       // G08：下一回合先選方式（先收著）
    if (enc.q && enc.q.type === "fog" && APP.expLantern) APP.expLantern.resolve(v, (res.detail || {}).error_id);
    if (v === "wrong") flashRed();
    else burstAt(e.data.x, e.data.z, VERDICT[v].color);
    if (e.data.kind === "boss" && v === "ok") e.hit();
    if (res.completed) e.setDone(true);
    if (res.reward && res.reward.item) flag("items");
    if (res.completed) flag("items");
    if (v === "wrong" && enc.level >= 2 && e.data.kind !== "scholar") tip("scholar", "答錯的題目，可以找<b>老學者</b>重講。");
    results++;
    // 答題回饋（client-ui §1.6 F4）：答對的音效＋燈火飛進計數器；答錯的音效＋卡片輕震＋更正卡滑入；信心 3 答錯鏡頭略拉近
    if (v === "ok") APP.sound.play("correct");
    else if (v === "wrong") APP.sound.play("wrong");
    if (res.lights > 0 && !hudFlags.lv) { flag("lv"); paintHud(); }     // 第一次得到燈火：計數器先出現，燈火才有地方飛
    renderPanel();
    if (res.lights > 0) {
      later(260, () => { APP.sound.play("lantern"); APP.fx.fly(".exp-panel .exp-gain", ".exp-lv", "🏮", Math.min(5, res.lights)); });
    }
    if (v === "wrong" && enc.level >= 3 && !APP.reducedMotion()) {
      lookAt((me.x + e.data.x) / 2, (me.z + e.data.z) / 2, { r: (e.data.kind === "boss" ? 13 : 10) * 0.78, az: 0.45, pol: 1.0, ms: 700 });
    }
    if (res.level_up) later(900, () => APP.fx.celebrate("🎉", `升到 Lv ${res.level_up}`, "體力上限 +1", "levelup"));      // 獎勵時刻（F5）
  }

  function renderResult(card, head, nav) {
    const { el, button } = ui;
    const r = enc.result, v = VERDICT[r.verdict] || VERDICT.wrong, q = enc.q;
    card.classList.add(r.verdict === "ok" ? "gold" : r.verdict === "wrong" ? "crack" : "x");
    if (r.verdict === "wrong") card.classList.add("shake");
    const villager = q && q.type === "talk" && e_kind() === "villager";
    const bet = BETS[enc.level - 1];                     // 重新載入後才到的判定：這個畫面不知道當時選的信心，就不寫
    card.append(head(bet ? `信心 ${enc.level}・${bet.title}` : "判定結果", villager ? villagerLine(r.verdict, r.correction) : `${v.icon} ${v.text}`));
    if (villager) lastVillager = enc.id;
    if (r.origin === "ai" || (r.origin === undefined && q && q.origin === "ai")) card.append(aiTag("ai"));
    const gains = [];
    if (r.lights) gains.push(el("span.exp-gain.pop" + (r.lights < 0 ? ".loss" : ""), `${signed(r.lights)} 🏮`));
    if (r.hp_loss) gains.push(el("span.exp-gain.loss.pop", `−${r.hp_loss} ❤`));
    if (r.charm_used) gains.push(el("span.exp-gain.pop", "🧿 護符擋下了傷害"));
    if (r.reward && r.reward.heal) gains.push(el("span.exp-gain.pop", `+${r.reward.heal} ❤`));
    if (r.reward && r.reward.hp_max) gains.push(el("span.exp-gain.pop", `🏛️ 遺跡修好了：體力上限 +${r.reward.hp_max}`));
    if (r.reward && r.reward.item) { const it = ITEMS.find(i => i.key === r.reward.item); gains.push(el("span.exp-gain.pop", `得到 ${it ? it.icon + " " + it.name : r.reward.item}`)); }
    if (gains.length) card.append(el(villager ? "div.row.wrap.exp-minor" : "div.row.wrap", { style: { margin: "4px 0 8px" } }, gains));     // 村民題：燈火、道具是次要的一行（M1）
    // 依題型顯示正解
    const d = r.detail || {};
    if (q && q.type === "fog" && d.error_id) {
      const s = q.sentences.find(x => x.sentence_id === d.error_id);
      card.append(el("label", "錯的那一句"), el("div.cracked", s ? s.text : ""));
    } else if (q && q.type === "chain" && d.order) {
      const byId = Object.fromEntries(q.cards.map(c => [c.card_id, c.text]));
      card.append(el("label", "正確的順序"), el("div.list", d.order.map((id, i) => el("div.item.static" + (d.correct_positions && d.correct_positions[i] ? "" : ".exp-miss"), `${i + 1}. ${byId[id]}`))));
    } else if (q && (q.type === "quiz" || q.type === "scenario") && d.answer != null) {
      card.append(el("label", "正確答案"), el("div.item.static", q.choices[d.answer]));
    } else if (q && q.mode === "compose") {
      const rv = APP.expBoss.revealFor(r.compose_reveal, enc.answer, q);      // PR #82：先講最關鍵的一處不同
      if (rv && rv.diff) card.append(el("label", "最關鍵的一處"), rv.diff);
      card.append(el("label", "你排的說明"), APP.expBoss.composeAnswerList(q, enc.answer));
      if (rv) card.append(el("label", rv.label), rv.list);
    } else if (q && q.type === "talk" && d.judge) {
      // 講給村民聽：由 AI 判定（AI 連不上時自動比對），不讓玩家自評
      card.append(el("label", "你的說法"), el("div" + (r.verdict === "wrong" ? ".cracked" : ".item.static"), enc.answer || ""),
        el("div.exp-judge", d.judge === "ai" ? "🤖 AI 判定" : `🔎 自動比對${d.feedback ? "：" + d.feedback : ""}`));
    }
    const composeQ = !!(q && q.mode === "compose");
    // PR #82：組句的出處收起來（按了才展開），先看重點本身
    const srcNode = () => (!r.source ? null : composeQ
      ? el("details.exp-source", [el("summary", "出處"), el("div.muted", r.source)]) : el("div.muted", `出處：${r.source}`));
    if (r.verdict !== "ok" && r.correction) card.append(el("label", villager ? "村民記下的重點" : "正確說法"), el("div.item.static.fix-in" + (r.verdict === "wrong" && enc.level >= 3 ? ".fix-hot" : ""), [r.correction, srcNode()]));
    else if (r.verdict === "ok" && r.correction && villager) card.append(el("label", "村民記下的重點"), el("div.item.static", [r.correction, r.source ? el("div.muted", `出處：${r.source}`) : null]));
    else if (r.verdict === "ok" && r.correction && composeQ) card.append(el("label", "重點"), el("div.item.static", [r.correction, srcNode()]));
    else if (r.verdict === "ok" && r.correction && q && q.type === "talk") card.append(el("div.muted", { style: { marginTop: "6px" } }, `重點：${r.correction}`));
    if (r.verdict === "wrong" && enc.level >= 2 && e_kind() !== "scholar") card.append(el("div.muted", { style: { marginTop: "6px" } }, "📜 這題記進錯題本了，可以找老學者重講。"));
    // 下一步
    const b = r.battle;
    let next;
    const foot = [];                                                     // 放進黏住的底列：不必捲就看得到（複審第 1 項）
    if (r.next_question || enc.pend || enc.passed || (b && (b.won || b.retreat))) { const lr = lastRound(b); if (lr) card.append(el("label", "這一回合"), lr); }
    if (b && b.won) next = button("🏆 勝利！", () => closeEncounter(false), "small");
    else if (b && b.retreat && b.reason === "material_shortage") {       // G08 G.3：題目用完（不是錯誤）
      card.append(el("div.cardhint", SHORTAGE_TEXT)); next = button("回去", () => closeEncounter(false), "small");
    }
    else if (b && b.retreat) { card.append(el("div.cardhint", "回合用完了，先撤退整理一下，再來挑戰。")); next = button("撤退", () => closeEncounter(false), "small"); }
    else if (r.knocked_out) next = button("……", () => closeEncounter(false), "small");
    else if (enc.passed && !enc.pend && !r.next_question) {             // 收著的那一回合過了：等下一回合（審查第 1 項）
      foot.push(passedNote());
      const mates = b && b.waiting ? b.waiting.filter(u => u !== myName()) : [];
      if (mates.length) card.append(el("div.cardhint", `⏳ 等隊友作答：${mates.join("、")}`));
      next = button("等待中……", null, "small ghost");
      next.disabled = true;
    }
    else if (b && b.waiting && b.waiting.length && !r.next_question && !enc.pend) {       // 合作關主戰：等隊友答完才結算
      const mates = b.waiting.filter(u => u !== myName());
      card.append(el("div.cardhint", `⏳ 等隊友作答：${(mates.length ? mates : b.waiting).join("、")}`));
      next = button("等待中……", null, "small ghost");
      next.disabled = true;
    }
    else if (r.talk) {                                                   // 村民的下一步：再講一次或反問（expedition §4.2）
      next = button(r.talk.stage === "retell" ? "再講一次 ▸" : `${askerShort(r.talk.followup)}想問你 ▸`, () => openTalk(r.talk), "small");
      next.dataset.talkOpen = "1";
    }
    else if (enc.pend) { const pn = passedNote(); if (pn) foot.push(pn); next = nextRoundButton(); }
    else if (r.next_question) next = button("下一回合 ▸", () => { enc.q = r.next_question; enc.answer = null; enc.hint = null; enc.result = null; enc.level = 0; enc.charm = false; enc.phase = "question"; renderPanel(); }, "small");
    else next = button("繼續探索", () => closeEncounter(false), "small");
    // 探針文字版入口（SPEC-EXP-LAB §2.4；SPEC-PROTO W2 補）：只在 Server 給 probe_available === true 時提供，不自行推斷
    if (r.probe_available === true) {
      const id = enc.id;
      const pb = button("換個情境試試", () => {
        labProbeIntent = true;
        closeEncounter(false);
        later(80, () => APP.api.send("EXP_INTERACT", { encounter_id: id, path: "solo_lab" }).then(err => { if (err) { labProbeIntent = false; ui.toast(err, "error"); } }));
      }, "small ghost");
      pb.setAttribute("data-probe-entry", "1");
      card.append(el("div.row", { style: { margin: "6px 0" } }, [pb]));
    }
    const nv = nav(el("span.count", `❤ ${st ? st.hp : "?"} / ${st ? st.hp_max : "?"}　🏮 ${st ? st.lights : "?"}`), next);
    if (foot.length) nv.prepend(...foot);
    card.append(nv);
  }
  const e_kind = () => (enc ? enc.e.data.kind : "");
  /** SPEC-AI §1.1 第 1 條：origin 為 "ai" 的段落標「AI 練習段落」；其他值（含缺少、未知）一律當主題包，不顯示。 */
  const aiTag = origin => (origin === "ai" ? ui.el("span.tag.ai-origin", "AI 練習段落") : null);


  // ================================================================== 合作（expedition §4.1、§6.1）：集合、合作關主戰、拼圖遺跡
  function openRally(r) {
    const e = isle && isle.encounters.get(r.encounter_id);
    if (!e) return;
    enc = { id: r.encounter_id, e, pub: {}, q: null, phase: "rally", rally: r, level: 0, charm: false, battle: null, result: null };
    faceEncounter(e);
  }

  function renderRally(card, head, nav) {
    const { el, button } = ui;
    const r = enc.rally, boss = r.kind === "boss", mine = myName();
    card.append(head(boss ? "合作關主戰・集合" : "拼圖遺跡・集合", boss ? `🚩 大家到${enc.e.name}前集合` : "🚩 一起修復遺跡"),
      el("div.cardhint", boss
        ? "島上的每一位探險家都到齊才會開打。關主的體力會隨人數變多；每回合每個人各答一題，大家都答完才結算。"
        : "2–4 人一起修：每個人只拿到幾塊石塊，要用聊天討論，一起排出因果順序。島上的人都到齊會自動開始，也可以 2 人以上先開始。"),
      el("div.exp-mates", r.need.map(u => el("span.exp-mate" + (r.ready.includes(u) ? ".ok" : ""),
        `${r.ready.includes(u) ? "✅" : "⏳"} ${u}${u === mine ? "（你）" : ""}`))));
    const missing = r.need.filter(u => !r.ready.includes(u));
    if (missing.length) card.append(el("div.muted", { style: { marginTop: "6px" } }, `還在等：${missing.join("、")}（可以按 T 在聊天叫他們過來）`));
    const start = !boss && r.ready.length >= r.min
      ? button("先開始修復 ▸", () => APP.api.send("EXP_RALLY_START", { encounter_id: enc.id }).then(err => { if (err) ui.toast(err, "error"); }), "small")
      : el("span.count", `${r.ready.length} / ${r.need.length}`);
    card.append(nav(button("離開", () => closeEncounter(true), "small ghost"), start));
  }

  function onRally(r) {
    const id = r.encounter_id, e = isle && isle.encounters.get(id);
    if (!e) return;
    if (r.closed) {
      rallies.delete(id);
      // 集合結束可能是開打（接著會收到 EXP_BATTLE／EXP_JIGSAW），也可能是解散：等一下再看
      if (enc && enc.phase === "rally" && enc.id === id) {
        later(500, () => { if (enc && enc.phase === "rally" && enc.id === id) { ui.toast("集合解散了。"); closeEncounter(false); } });
      }
    } else {
      const fresh = !rallies.has(id);
      rallies.set(id, r);
      if (fresh) tip("coop", "關主要大家到齊，一起打。");
      if (fresh && r.by !== myName()) {
        const what = r.kind === "boss" ? `挑戰${e.name}，要大家一起打` : `修復${e.name}，需要幫手`;
        ui.toast(`🚩 ${r.by} 在集合：${what}！`, "info", 4500);
        addChat({ sys: `🚩 ${r.by} 在集合：${what}` });
      }
      if (enc && enc.phase === "rally" && enc.id === id) { enc.rally = r; renderPanel(); }
    }
    paintLabels();
  }

  function onBattle(p) {
    if (p.start) {
      if (!enc || enc.id !== p.encounter_id || enc.phase === "rally") openEncounter(p.encounter, p);
      if (enc && enc.id === p.encounter_id) { enc.pickReason = p.pick_reason || null; paintPickReason(); }
      return;
    }
    // G08：重連、重新載入：本人欄位帶著遭遇回來，回到原本那一步（倒數不重來）
    if (hasOwner(p) && p.encounter && (!enc || enc.id !== p.encounter_id || enc.phase === "rally")) {
      openEncounter(p.encounter, p);
      if (enc && enc.id === p.encounter_id) { if (p.restored) enc.restored = true; if (p.battle) enc.battle = p.battle; renderPanel(); }
      return;
    }
    if (enc && enc.id === p.encounter_id && p.restored && !enc.restored) enc.restored = true;   // 同一場已經開著：不另開卡
    if (enc && enc.id === p.encounter_id && "pick_reason" in p) enc.pickReason = p.pick_reason || null;
    if (!enc || enc.id !== p.encounter_id || !enc.battle) {
      if (p.battle && p.battle.won) ui.toast("🏆 隊友打倒了關主！", "info", 4000);    // 被擊倒、已經回到入口的人
      else if (p.battle && p.battle.retreat && p.battle.reason === "material_shortage") {   // 開戰就沒有題目（G.3）
        ui.toast(SHORTAGE_TEXT, "info", 5000);
        if (enc && enc.id === p.encounter_id && enc.phase === "rally") closeEncounter(false);
      }
      return;
    }
    const wasSubmitted = enc.phase === "submitted";
    if (hasOwner(p)) {                                      // G08：本人這一回合的方式、未作答，或下一回合的選擇
      const sameRound = enc.modeOffer && p.mode_offer && p.mode_offer.round === enc.modeOffer.round;
      if (p.unanswered && enc.pend && p.unanswered.round === enc.pend.mode_offer.round) roundPassed(p.unanswered);   // 收著的那一回合過了
      else if (p.unanswered && (enc.phase === "mode" || enc.phase === "unanswered")) applyRound(p);       // 時間到、離線
      else if (sameRound) setOffer(p.mode_offer);                                                // 同一回合（ready 的回覆、重送）
      else if (p.mode_offer && (enc.phase === "unanswered" || enc.result)) holdOffer(p.mode_offer);
      else if (p.mode_offer && enc.phase !== "mode") applyRound(p);
      else if (p.my_mode && p.next_question && enc.phase === "mode") applyRound(p);              // 選定的回覆沒收到（重連）
      else if (p.sitting_out && enc.phase !== "sitout") applyRound(p);                           // W6-2
    } else if (p.next_question && enc.phase === "unanswered") enc.next = { next_question: p.next_question };
    else if (p.next_question && enc.phase === "submitted") { resetAnswer(); enc.q = p.next_question; enc.phase = "question"; }   // 結算了：下一題
    const before = enc.battle.hp;
    enc.battle = p.battle;
    if (p.battle.hp < before) { enc.e.hit(); burstAt(enc.e.data.x, enc.e.data.z, VERDICT.ok.color); }
    if (enc.result) {
      Object.assign(enc.result, { battle: p.battle });
      if (p.next_question) enc.result.next_question = p.next_question;
      if (p.gate_opened != null) enc.result.gate_opened = p.gate_opened;
      if (p.battle.won) { enc.result.completed = true; enc.e.setDone(true); }
    } else if (p.battle.won || p.battle.retreat) {
      enc.result = { encounter_id: enc.id, verdict: "ok", lights: 0, battle: p.battle, gate_opened: p.gate_opened };
    }
    if (enc.phase === "submitted" && enc.result && (p.battle.won || p.battle.retreat)) enc.phase = "result";
    if (wasSubmitted && enc.phase !== "submitted") renderPanel();                    // W6-1：結算了，換成下一題或結果
    else if (enc.phase === "question" || enc.phase === "mode") paintBossBar();
    else if (enc.phase === "result" || enc.phase === "intro" || enc.phase === "unanswered" || enc.phase === "sitout" || enc.phase === "submitted") renderPanel();
    paintPickReason();
  }

  // ================================================================== W4 P1-A：導演、學徒、閒置指路
  function onDirector(p) {                    // SPEC-EXP-AI §3.4：可忽略；不改島、題、關卡或移動權
    if (!p || typeof p.text !== "string") return;
    directorLog.push(typeof p.reason_key === "string" ? p.reason_key : "");
    if (directorLog.length > 20) directorLog.shift();
    if (enc) { directorHeld = p; return; }   // SPEC-JOURNEY §1、AC-JNY-03：修正、追問、探針開著時不疊卡；只留最新一張
    showDirector(p);
  }
  function showDirector(p) {
    if (directorCard) directorCard.remove();
    directorCard = ui.mount(APP.expAssist.directorCard(p, dismissDirector));
  }
  function dismissDirector() { if (directorCard) { directorCard.remove(); directorCard = null; } }

  function setGuide(g) {
    if (!g || typeof g.mode !== "string") return;
    const key = g.line ? `${g.turn_id}|${g.line.template_id}` : null;
    if (key !== guideLineHidden) guideLineHidden = null;
    guide = g;
    paintGuide();
  }
  function paintGuide() {
    if (hud.guide) { hud.guide.remove(); hud.guide = null; }
    if (!guide || !active) return;
    const lineKey = guide.line ? `${guide.turn_id}|${guide.line.template_id}` : null;
    const node = APP.expAssist.guideBox(guide, { multi: others.size > 0, pending: guidePending, lineHidden: !!lineKey && guideLineHidden === lineKey,
      send: sendGuide, onSkip: () => { guideLineHidden = lineKey; paintGuide(); } });
    if (node) hud.guide = ui.mount(node);
  }
  function sendGuide(action) {
    if (others.size > 0 && action !== "help") return;
    if (action !== "help") { guidePending = action; paintGuide(); }
    APP.api.send("EXP_GUIDE", { action }).then(err => { if (err) { guidePending = null; paintGuide(); ui.toast(err, "error"); } });
  }

  const IDLE_MS = 45000;                       // AC-EAI-08：自由探索 45 秒沒有移動或互動，送一次 EXP_IDLE
  function idlePaused() {                      // 作答／集合／實驗（enc）、過場、互問、選單或日誌（modal）、聊天輸入、背景頁都暫停
    return !active || !world || !world.exp_ai || !me || busy() || !!labCtl || modalOpen() || typing() || document.hidden;
  }
  function startIdle() {
    if (idle) idle.destroy();
    idle = APP.expAssist.createIdle({ limitMs: IDLE_MS, paused: idlePaused,
      send: () => APP.api.send("EXP_IDLE", {}) });             // 失敗（WRONG_STEP 等）不提示：這是背景動作
  }
  function showIdleHint(lm) {
    if (!lm || typeof lm.zone !== "number" || !idle || idle.state().off) return;
    if (idleHint) idleHint.remove();
    const { el } = ui;
    idleHint = ui.mount(el("div.exp-idlehint", { role: "status" }, [
      `🧭 不知道往哪走嗎？${zoneName(lm.zone) || "附近"}有個地方值得去看看。`, " ",
      el("button.btn.small.ghost", { type: "button", onclick: dismissIdle }, "知道了，不用再提醒")]));
  }
  function dismissIdle() {                     // 點掉之後這一趟不再催（AC-EAI-08）
    if (idle) idle.dismiss();
    if (idleHint) { idleHint.remove(); idleHint = null; }
  }

  function openJigsaw(v) {
    const e = isle && isle.encounters.get(v.encounter_id);
    if (!e) return;
    enc = { id: v.encounter_id, e, pub: {}, q: null, phase: "jigsaw", jig: v, level: 0, charm: false, battle: null, result: null };
    faceEncounter(e);
  }

  function jigsawPlace(cardId, slot) {
    APP.api.send("EXP_JIGSAW_PLACE", { encounter_id: enc.id, card_id: cardId, slot }).then(err => { if (err) ui.toast(err, "error"); });
  }

  function renderJigsaw(card, head, nav, leave) {
    const { el, button } = ui;
    const v = enc.jig, mine = myName();
    const agreed = new Set(v.agreed || []);
    card.append(head("拼圖遺跡", "一起排出因果順序"));
    if (!v.full) card.append(el("div.cardhint", v.prompt));
    card.append(el("div.exp-mates", v.members.map(u => el("span.exp-mate" + (agreed.has(u) ? ".ok" : ""),
      `${agreed.has(u) ? "✅" : "🧱"} ${u}${u === mine ? "（你）" : ""}`))));
    const slots = el("div.exp-slots", v.slots.map((s, i) => {
      const own = s && s.owner === mine;
      const slot = el("div.exp-slot" + (s ? ".full" : "") + (s && !own ? ".theirs" : ""), { "data-i": String(i),
        title: s && !own ? `${s.owner} 放的石塊（只有他能移動）` : "",
        onclick: () => { if (own && !justDragged()) jigsawPlace(s.card_id, -1); } },
        [el("span.n", String(i + 1)), s ? s.text : "（空位）", s ? el("span.exp-owner", s.owner === mine ? "你" : s.owner) : null]);
      return own ? chainDrag(slot, s.card_id, i, null, to => jigsawPlace(s.card_id, to)) : slot;
    }));
    const pool = el("div.fan.exp-pool", v.hand.map((c, k) => chainDrag(el("div.mini", { style: { "--k": (k % 3) - 1 },
      onclick: () => { if (justDragged()) return; const i = v.slots.indexOf(null); if (i >= 0) jigsawPlace(c.card_id, i); } }, c.text),
      c.card_id, "pool", null, to => { if (to >= 0) jigsawPlace(c.card_id, to); })));
    // 手上沒有石塊時只留一條細細的區域（還是可以把自己的石塊拖回來）
    if (!v.hand.length) pool.classList.add("exp-pool-empty");
    card.append(el("div.cardbody", [slots, el("label", v.hand.length ? `你手上的石塊（${v.hand.length}）` : "你的石塊都放上去了（點一下自己的石塊可以拿回來）"), pool]));
    const problem = el("div.problem");
    let act;
    if (!v.full) {
      card.append(el("div.cardhint", `還有 ${v.slots.filter(s => !s).length} 個空位。看不到別人的石塊：用聊天說說你手上有什麼，一起決定順序。`));
      act = el("span.count", "放滿才能同意");
    } else if (agreed.has(mine)) {
      const wait = v.members.filter(u => !agreed.has(u));
      card.append(el("div.cardhint", `✅ 你同意了（信心 ${enc.level}）。等待：${wait.join("、")}。有人移動石塊就要重新同意。`));
      act = el("span.count", `${agreed.size} / ${v.members.length}`);
    } else {
      card.append(betRow({ charm: false }));
      act = button("同意這個順序 ▸", () => {
        if (![1, 2, 3].includes(enc.level)) { problem.textContent = "請先選信心（1–3）。"; return; }
        APP.api.send("EXP_JIGSAW_AGREE", { encounter_id: enc.id, level: enc.level }).then(err => { if (err) ui.toast(err, "error"); });
      }, "small");
    }
    card.append(problem, nav(leave(), act));
  }

  function onJigsaw(v) {
    if (v.cancelled) {
      if (enc && enc.id === v.encounter_id && enc.phase === "jigsaw") { ui.toast("修復的人不到 2 位，遺跡修復中止了。"); closeEncounter(false); }
      return;
    }
    const here = enc && enc.id === v.encounter_id;
    if (!here || enc.phase === "rally") {
      if (!here && !v.start && !v.result) return;
      openJigsaw(v);
    } else if (enc.phase !== "jigsaw") return;
    enc.jig = v;
    if (v.result) {                 // 全部同意了：每個人用自己的信心計分，畫面和單人的因果鏈結果一樣
      enc.q = { type: "chain", cards: v.slots.map(s => ({ card_id: s.card_id, text: s.text })) };
      if (![1, 2, 3].includes(enc.level)) enc.level = 1;
      showResult(v.result);
      return;
    }
    renderPanel();
  }

  // ================================================================== 互問（expedition §7）
  // 問題卡以 King (1992) 的提問句幹改寫；★＝深層推理問題（Graesser & Person, 1994：因果前因、因果結果），對方答對出題者多 +1
  const CARD_INFO = {
    explain: { name: "說明", hint: "請對方說明一件事", tpl: n => `請用自己的話說明「${n}」是什麼？` },
    example: { name: "舉例", hint: "請對方舉例", tpl: n => `可以舉一個和「${n}」有關的例子嗎？` },
    compare: { name: "比較", hint: "請對方比較兩個重點的異同",
               tpl: (n, o) => (o ? `「${n}」和「${o}」有什麼相同和不同？` : `「${n}」和生活中的什麼很像？哪裡不一樣？`) },
    why: { name: "為什麼 ★", hint: "問原因（對方答對，你多 +1 燈火）", tpl: n => `為什麼「${n}」會這樣？請說出原因。` },
    whatif: { name: "如果 ★", hint: "問「如果改變了會怎樣」（對方答對，你多 +1 燈火）", tpl: n => `如果「${n}」改變了，會發生什麼事？為什麼？` },
  };
  const PEER_VERDICT = { ok: "✔ 答對", partial: "◐ 部分", wrong: "✖ 不對" };

  function invitePeer(user) {
    if (peer && (peer.status === "invited" || peer.status === "active")) { ui.toast("你已經在一個互問裡了。", "error"); return; }
    keys.clear();
    if (me) sendPos();
    later(80, () => APP.api.send("EXP_PEER_INVITE", { user }).then(err => { if (err) ui.toast(err, "error"); }));
  }

  function peerSend(action, payload) {
    return APP.api.send(action, { peer_id: peer.peer_id, ...payload }).then(err => { if (err) ui.toast(err, "error"); return !err; });
  }

  function closePeerUi() {
    [hud.peerPanel, hud.peerChip].forEach(n => n && n.remove());
    hud.peerPanel = hud.peerChip = null;
    focusMode(false);
  }

  function onPeer(v) {
    const was = peer && peer.peer_id === v.peer_id ? peer.status : null;
    peer = v;
    if (peerDraft.pid !== v.peer_id) peerDraft = { pid: v.peer_id, level: 0 };
    if (v.status === "cancelled" || v.status === "declined") {
      closePeerUi();
      if (v.by && v.by !== myName()) ui.toast(v.status === "declined" ? `${v.partner} 婉拒了互問邀請。` : `${v.partner} 結束了互問。`);
      peer = null;
      if (was === "active" && !cutscene) followMe();
      return;
    }
    if (v.status === "active" && was !== "active") {
      keys.clear();
      const o = others.get(v.partner);
      if (o && me) { me.h = Math.atan2(o.x - me.x, o.z - me.z); lookAt((me.x + o.x) / 2, (me.z + o.z) / 2, { r: 10, az: 0.45, pol: 1.05, ms: 900 }); }
      ui.toast(`🧭 和 ${v.partner} 開始互問！`);
    }
    renderPeer();
  }

  function renderPeer() {
    const { el, button } = ui;
    const v = peer;
    if (!v) return;
    if (v.status === "invited" && v.role === "inviter") {             // 等對方回覆：畫面下方一個小提示
      if (hud.peerPanel) { hud.peerPanel.remove(); hud.peerPanel = null; }
      if (!hud.peerChip) hud.peerChip = ui.mount(el("div.chip.exp-peerchip", [
        `🧭 已邀請 ${v.partner} 互問，等待回覆……`, button("取消", () => peerSend("EXP_PEER_CANCEL", {}), "small ghost")]));
      return;
    }
    if (hud.peerChip) { hud.peerChip.remove(); hud.peerChip = null; }
    if (!hud.peerPanel) hud.peerPanel = ui.mount(el("div.deckpanel.exp-panel.exp-peer"));
    focusMode(true);
    const panel = hud.peerPanel;
    panel.innerHTML = "";
    panel.appendChild(el("div.decktitle", [el("span", "🧭"), `互問・${v.partner}`, el("span.tag.v-pending", v.concept.title)]));
    const card = cardFor(panel, [v.peer_id, v.status, v.asked, v.answered, v.graded, !!v.question, !!v.to_grade, !!v.result].join("|"));
    panel.appendChild(card);
    const head = (kicker, title) => el("div.cardhead", [el("div.cardicon", "🧭"), el("div", [el("div.kicker", kicker), el("div.cardtitle", title)])]);
    const nav = (...btns) => el("div.cardnav", btns);
    const quit = () => button("離開", () => peerSend("EXP_PEER_CANCEL", {}), "small ghost");
    if (v.status === "invited") {
      card.append(head("邀請", `${v.partner} 邀請你互問`),
        el("div.cardhint", `主題：${v.concept.title}（第 ${v.zone + 1} 區）。兩人各出一題、各答一題，再看著答案卡互相評分。答題照信心計燈火與體力；出題的人另得 +1 燈火。`),
        nav(button("婉拒", () => peerSend("EXP_PEER_REPLY", { accept: false }), "small ghost"),
            button("接受 ▸", () => peerSend("EXP_PEER_REPLY", { accept: true }), "small")));
      return;
    }
    if (v.status === "done") {
      const r = v.result || {}, vv = VERDICT[r.verdict] || VERDICT.wrong;
      card.classList.add("gold");
      card.append(head("互問完成", `${v.partner} 評你：${vv.icon} ${vv.text}`));
      const gains = [];
      if (r.lights) gains.push(el("span.exp-gain.pop" + (r.lights < 0 ? ".loss" : ""), `${signed(r.lights)} 🏮`));
      if (r.hp_loss) gains.push(el("span.exp-gain.loss.pop", `−${r.hp_loss} ❤`));
      if (v.bonus) gains.push(el("span.exp-gain.pop", `出題 +${v.bonus} 🏮`));
      if (gains.length) card.append(el("div.row.wrap", { style: { margin: "4px 0 8px" } }, gains));
      if (r.correction) card.append(el("label", "答案卡"), el("div.item.static", [r.correction, r.source ? el("div.muted", `出處：${r.source}`) : null]));
      if (r.level_up) card.append(el("div.muted", `🎉 升到 Lv ${r.level_up}！`));
      card.append(nav(el("span.count", `❤ ${st ? st.hp : "?"} / ${st ? st.hp_max : "?"}　🏮 ${st ? st.lights : "?"}`),
        button("完成", () => { closePeerUi(); peer = null; if (r.knocked_out) knockout(r.knocked_out); else if (!cutscene) followMe(); }, "small")));
      return;
    }
    const d = peerDraft;
    if (!v.asked) {                                                   // 1. 出題
      const pts = v.concept.points;
      const pname = (pts.find(p => p.point_id === d.point_id) || {}).name;
      const tplFor = (cardKey, n) => CARD_INFO[cardKey].tpl(n, (pts.find(p => p.name !== n) || {}).name);
      card.append(head("出題", `從「${v.concept.title}」挑一個重點，出一題給 ${v.partner}`));
      card.append(el("label", "重點"), el("div.choices", pts.map(p => el("div.choice" + (d.point_id === p.point_id ? ".sel" : ""), {
        onclick: () => { const old = d.card && pname ? tplFor(d.card, pname) : null; d.point_id = p.point_id; if (d.card && (!d.text || d.text === old)) d.text = tplFor(d.card, p.name); renderPeer(); },
      }, [el("div.ctext", p.name)]))));
      card.append(el("label", "問題卡"), el("div.exp-bets", Object.entries(CARD_INFO).map(([k, c]) => el("button.exp-bet" + (d.card === k ? ".sel" : ""), {
        type: "button", title: c.hint,
        onclick: () => { const old = d.card && pname ? tplFor(d.card, pname) : null; d.card = k; if (pname && (!d.text || d.text === old)) d.text = tplFor(k, pname); renderPeer(); },
      }, c.name))));
      const ta = el("textarea", { rows: 2, maxLength: 120, placeholder: "至少 8 個字", value: d.text || "", oninput: ev => { d.text = ev.target.value; count.textContent = `${d.text.trim().length} / 120`; } });
      const count = el("span.count", `${(d.text || "").trim().length} / 120`);
      const problem = el("div.problem");
      card.append(el("label", "問題"), ta, el("div.cardhint", "★ 深層問題（為什麼、如果）：對方答對，你多拿 1 燈火。"), problem,
        nav(el("div.row", [quit(), count]), button("送出問題 ▸", () => {
          if (!d.point_id) { problem.textContent = "請先選一個重點。"; return; }
          if (!d.card) { problem.textContent = "請選一張問題卡。"; return; }
          if ((d.text || "").trim().length < 8) { problem.textContent = "問題至少 8 個字。"; return; }
          peerSend("EXP_PEER_ASK", { point_id: d.point_id, card: d.card, text: d.text.trim() });
        }, "small")));
      return;
    }
    if (v.question && !v.answered) {                                  // 2. 回答對方的題目
      const q = v.question;
      card.append(head(`回答・${CARD_INFO[q.card] ? CARD_INFO[q.card].name : q.card}`, `${v.partner} 問你：${q.text}`),
        el("div.cardhint", `關於「${q.point_name}」。不看資料，用 1–2 句回答；${v.partner} 會看著答案卡評分。`));
      const ta = el("textarea", { rows: 3, maxLength: 160, placeholder: "用自己的話回答……", value: d.answer || "", oninput: ev => { d.answer = ev.target.value; } });
      const cur = BETS.find(b => b.level === d.level);
      const bets = el("div.exp-betbox", [el("div.exp-betrow", [el("span.exp-betlabel", "信心"), el("div.exp-bets", BETS.map(b => el("button.exp-bet" + (d.level === b.level ? ".sel" : ""), {
        type: "button", onclick: () => { d.level = b.level; renderPeer(); } }, [el("b", String(b.level)), b.title])))]),
        el("div.exp-betinfo", cur ? `${cur.gain.replace("（關主扣 2 格血）", "")}・${cur.loss}` : "越有把握，答對拿越多燈火，答錯也扣越多體力。")]);
      const problem = el("div.problem");
      card.append(ta, bets, problem, nav(quit(), button("送出回答 ▸", () => {
        if (![1, 2, 3].includes(d.level)) { problem.textContent = "請先選信心（1–3）。"; return; }
        if (!(d.answer || "").trim()) { problem.textContent = "請先寫下你的回答。"; return; }
        peerSend("EXP_PEER_ANSWER", { level: d.level, text: d.answer.trim() });
      }, "small")));
      setTimeout(() => ta.focus(), 50);
      return;
    }
    if (v.to_grade && !v.graded) {                                    // 3. 評分
      const g = v.to_grade, c = g.answer_card;
      card.append(head("評分", `${v.partner} 的回答（信心 ${g.level}）`),
        el("label", "你的問題"), el("div.item.static", g.question),
        el("label", `${v.partner} 回答`), el("div.cracked", g.text),
        el("label", `答案卡：${c.name}`), el("div.item.static", [c.content, c.source ? el("div.muted", `出處：${c.source}`) : null]),
        el("div.cardhint", { style: { marginTop: "8px" } }, "公平評分：講到關鍵、意思正確就算答對。評分會套用到對方的燈火與體力。"),
        el("div.row.wrap", [
          button("✔ 答對", () => peerSend("EXP_PEER_GRADE", { verdict: "ok" }), "small grow"),
          button("◐ 部分", () => peerSend("EXP_PEER_GRADE", { verdict: "partial" }), "small ghost grow"),
          button("✖ 不對", () => peerSend("EXP_PEER_GRADE", { verdict: "wrong" }), "small ghost grow"),
        ]));
      return;
    }
    // 4. 等對方
    const step = (ok, text) => el("div.exp-peerstep" + (ok ? ".ok" : ""), [ok ? "✓ " : "… ", text]);
    card.append(head("互問中", `等 ${v.partner}……`), el("div.list", [
      step(v.asked, "你出了題"), step(!!v.question, `${v.partner} 出了題`),
      step(v.answered, "你回答了"), step(!!v.result, `${v.partner} 評了你的回答`),
      step(v.graded, `你評了 ${v.partner} 的回答`),
    ]));
    if (v.result) {
      const vv = VERDICT[v.result.verdict] || VERDICT.wrong;
      card.append(el("div.cardhint", { style: { marginTop: "8px" } }, `${v.partner} 評你：${vv.icon} ${vv.text}　${signed(v.result.lights)} 🏮${v.result.hp_loss ? `　−${v.result.hp_loss} ❤` : ""}`));
    }
    card.append(el("div.exp-spinner"), nav(quit(), el("span")));
  }

  // ================================================================== HUD
  function render() {
    const { el, button } = ui;
    hud.zone = ui.mount(el("div.chip.exp-zone"));
    hud.stats = ui.mount(el("div.exp-stats"));
    hud.shared = ui.mount(el("div.exp-shared", { title: "島上每個人拿到的燈火都會加進來；每到一個里程碑，登島處點亮一座火盆，島上每個人得到一張 💡 提示卷。" }));
    hud.team = ui.mount(el("div.exp-team"));
    hud.chat = ui.mount(chatBox());
    paintChat();
    ui.mount(el("div.exp-buttons", [
      APP.lantern(), APP.sound.button(),
      button("📔 紀錄", openLog, "small ghost"),
      APP.gfx ? APP.gfx.button() : null,
      button("規則", APP.showRules, "small ghost"),
      button("回港口", confirmLeave, "small ghost"),
    ]));
    ui.mount(el("div.chip.exp-help", { html: "🧭 <kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd>／方向鍵 移動・靠近按 <kbd>Enter</kbd>・<kbd>L</kbd> 探險紀錄・<kbd>T</kbd> 聊天・拖曳環視" }));
    const canvas = el("canvas", { width: MAP.w * 2, height: MAP.h * 2 });
    canvas.style.width = MAP.w + "px";
    canvas.style.height = MAP.h + "px";
    hud.map = ui.mount(el("div.seamap.exp-map", [el("div.maptitle", "🗺️ 探險地圖"), canvas]));
    hud.mapCtx = canvas.getContext("2d");
  }

  function confirmLeave() {
    ui.modal("回港口？", ui.el("div", [visitSummary(), ui.el("p", "進度已經自動存檔，下次用同一個主題包出航會從這裡接續。")]),
      [{ text: "留下來", cls: "ghost" }, { text: "回港口", onclick: () => APP.api.leaveRoom() }]);
  }

  function paintZone() {
    if (!hud.zone || !me || !isle) return;
    const zi = isle.zoneAt(me.z);
    const u = understoodOf(zi >= 0 && zi < world.zones.length ? zi : Math.min(st ? st.frontier : 0, world.zones.length - 1));
    const meter = u && !(enc && enc.phase === "mode") ? `　<span class="exp-meter">💬 〈${ui.esc(world.zones[u.zone].title)}〉講懂了 <b>${u.points.length}/${u.total}</b></span>` : "";   // 主軸計量器（M2）
    const html = `🏝️ <b>${ui.esc(world.title)}</b>${world.map ? `・${ui.esc(world.map.name)}` : ""}　${zoneName(zi)}${meter}`;
    if (hud.zone._html !== html) { hud.zone.innerHTML = html; hud.zone._html = html; }
    const mt = hud.map && hud.map.querySelector(".maptitle");            // 探索度移到地圖標題（M2）
    if (mt && st) mt.textContent = `🗺️ 探險地圖・探索 ${st.exploration.done}/${st.exploration.total}`;
  }

  /** 下一步提示（client-ui §1.5 G3）：一句話，關主名稱另外加粗。 */
  /** 「下一步」：再登島的目標（W5-3）先講，做完（或通關）後回到主線。 */
  function questText() {
    const base = mainQuest(), L = activeLanding();
    if (!L) return base;
    const zn = world && world.zones && L.zone !== null && L.zone !== undefined ? (world.zones[L.zone] || {}).title : null;
    return APP.expPort.landingText(L, zn, base);
  }
  function activeLanding() {
    if (!landGoal || !st || st.cleared) return null;
    const done = st.done || [];
    if (landGoal.encounter_id) return done.includes(landGoal.encounter_id) ? null : landGoal;
    return done.length > landingDone0 ? null : landGoal;             // 自由探索／學徒：做完第一件事就回到主線
  }
  function mainQuest() {
    if (!st || !world) return "";
    if (st.cleared) return "已通關！可以繼續逛逛";
    const fr = st.frontier, n = world.zones.length;
    if (fr >= n) return `登上山頂，挑戰<b>${ui.esc(world.summit.boss_name)}</b>`;
    const zn = world.zones[fr];
    const zdone = (st.done || []).filter(id => id.startsWith(`z${fr}-`)).length;
    if (st.boss_ready && st.boss_ready[fr]) return `到北邊的${ui.esc(zn.gate)}挑戰<b>${ui.esc(zn.boss_name)}</b>`;
    // 主線引導（uxredesign C1、M3、M6）：講 → 修 → 拆 → 還差幾件事；只是引導，開門條件不變（任 3 個事件或區域燈火 ≥ 6）
    const gv = guideVillager();
    if (gv) {
      const u = understoodOf(fr), pt = u && u.villagers ? u.villagers[gv] : "";
      return `去找村民，講<b>〈${ui.esc(zn.title)}〉${pt ? "・" + ui.esc(pt) : ""}</b>`;
    }
    if (st.mistakes_open > 0) return `去找老學者，把<b>〈${ui.esc(zn.title)}〉</b>再講一次`;
    const done = doneSet();
    for (const [id, e] of isle.encounters) if (e.data.kind === "monster" && e.data.zone === fr && !done.has(id)) return "去<b>拆穿怪物</b>的說法";
    void zdone;
    return `再完成 ${needMore(fr)} 件事，就能挑戰<b>${ui.esc(zn.boss_name)}</b>`;
  }

  /** 下一步要指向的村民：目前這一區還沒講過的村民（沒有時是 null）。 */
  function guideVillager() {
    if (!isle || !st || st.cleared || st.frontier >= world.zones.length) return null;
    const done = doneSet();
    if (lastVillager && !done.has(lastVillager)) {                     // 剛講過還沒完成的村民優先（R4）
      const lv = isle.encounters.get(lastVillager);
      if (lv && lv.data.zone === st.frontier) return lastVillager;
    }
    for (const [id, e] of isle.encounters) if (e.data.kind === "villager" && e.data.zone === st.frontier && !done.has(id)) return id;
    return null;
  }
  /** EXP_STATE.understood 裡第 zi 區的「講懂了」（M2）。 */
  function understoodOf(zi) { return st && st.understood ? st.understood.find(u => u.zone === zi) || null : null; }
  /** 這一區還要完成幾件事才能挑戰關主（顯示用；開門條件在 Server）。 */
  function needMore(zi) {
    const n = (st && st.done || []).filter(id => id.startsWith(`z${zi}-`)).length;
    return Math.max(1, 3 - n);
  }
  /** 這一趟的總結（M2）：第一行是講懂了幾個重點，下面列出修正過的重點。 */
  function visitSummary() {
    const { el } = ui;
    const now = new Set((st && st.understood || []).flatMap(u => u.points.map(pid => `${u.concept_id}|${pid}`)));
    const n = visitStart ? [...now].filter(k => !visitStart.has(k)).length : 0;
    return el("div.exp-visit", [
      el("b", `💬 這趟你把 ${n} 個重點講到別人懂`),
      visitRepaired.length ? el("div", visitRepaired.map(x => el("div.muted", `✨ 修正過：〈${x}〉`))) : null,
    ]);
  }
  /** 正式講一次（R4）：關掉結果卡，直接開同一位村民的正式題。 */
  function formalTalk(id) {
    closeEncounter(false);
    if (me) sendPos();
    later(80, () => APP.api.send("EXP_INTERACT", { encounter_id: id }).then(err => { if (err) ui.toast(err, "error"); }));
  }
  /** 村民的反應（M1）：取代「答對了／不對」的批改。 */
  function villagerLine(verdict, correction) {
    if (verdict === "ok") {
      const s = String(correction || "").split(/[。；！？]/)[0];
      return `🧑‍🌾「我懂了！原來是${s ? s : "這樣"}。」`;
    }
    return verdict === "partial" ? "🧑‍🌾「好像懂一點，可是……」" : "🧑‍🌾「嗯……我還是不太懂」";
  }

  function paintHud() {
    if (!st || !hud.stats) return;
    const { el } = ui;
    ui.nextStep(inBoss() ? "" : questText());                             // 關主戰期間收起（審查第 2 項）
    const hearts = Array.from({ length: st.hp_max }, (_, i) => el("span" + (i < st.hp ? ".on" : ""), "❤"));
    const items = ITEMS.filter(it => ((st.items || {})[it.key] || 0) > 0).map(it => {      // 只顯示有的道具（M5）
      const n = (st.items || {})[it.key] || 0, usable = (it.key === "map" || it.key === "honey") && n > 0;
      return el("div.exp-item" + (n ? "" : ".empty") + (usable ? ".use" : ""), {
        title: `${it.name}：${it.desc}${usable ? "（點一下使用）" : ""}`,
        onclick: () => { if (usable) useItem(it.key); },
      }, [it.icon, el("b", String(n))]);
    });
    if (st.lights > 0 || st.level > 1) flag("lv");
    const total = Object.values(st.items || {}).reduce((a, b) => a + b, 0);
    if (prevItems != null && total > prevItems) flag("items");
    prevItems = total;
    hud.stats.innerHTML = "";
    hud.stats.append(...[
      el("div.exp-hearts", hearts),
      hudFlags.lv ? el("div.exp-lv", [el("b", `Lv ${st.level}`), `　🏮 ${st.lights}`]) : null,
      hudFlags.items ? el("div.exp-items", items) : null,
    ].filter(Boolean));
    paintTeam();
    paintStage();
  }

  /** 全島燈火、探險家名單、聊天室：單人時收起（client-ui §1.5 G7）。 */
  function paintStage() {
    const solo = others.size === 0;
    if (!solo) flag("shared");
    if (hud.shared) hud.shared.style.display = hudFlags.shared ? "" : "none";
    if (hud.team) hud.team.style.display = solo ? "none" : "";
    if (hud.chat) hud.chat.classList.toggle("solo", solo && !chatWoke);
    if (!solo && !APP.hints.current()) APP.hints.show("chat", "<kbd>T</kbd> 聊天");
  }

  // ---------------------------------------------------------------- 全島共同燈火（expedition §7.1；Slavin, 1996：團體目標 + 個人責任）
  function paintShared() {
    if (isle && shared) isle.setShared(shared.reached || 0);
    if (!hud.shared) return;
    const { el } = ui;
    hud.shared.innerHTML = "";
    if (!shared) return;
    const goal = shared.next || shared.goals[shared.goals.length - 1];
    const prev = shared.reached ? shared.goals[shared.reached - 1] : 0;
    const k = shared.next ? Math.max(0, Math.min(1, (shared.total - prev) / (goal - prev))) : 1;
    hud.shared.append(
      el("div.row.between", [el("span", "🔥 全島燈火"), el("b", shared.next ? `${shared.total} / ${goal}` : `${shared.total}・全部點亮`)]),
      el("div.bar", [el("i", { style: { width: `${k * 100}%` } })]),
      el("small", shared.next ? `大家一起答對就會增加・火盆 ${shared.reached}/${shared.goals.length}` : "三座火盆都點亮了！"),
    );
  }

  function onShared(p) {
    shared = p;
    if (p && p.reached > 0) { flag("shared"); paintStage(); }      // 第一次點亮火盆才出現（M5）
    paintShared();
    if (p.milestone) {
      ui.toast(`🔥 全島燈火達到 ${p.milestone}！登島處點亮一座火盆，島上每個人都得到一張 💡 提示卷。`);
      addChat({ sys: `全島燈火達到 ${p.milestone}，每個人得到一張提示卷` });
    }
  }

  // ---------------------------------------------------------------- 聊天（expedition §7）：左下角，島上所有人都看得到
  // 遭遇與互問進行中（exp-focus）聊天室收成一行，只顯示新訊息數，避免作答時分心（Harp & Mayer, 1998）
  let chatLog = [], chatSentAt = 0, chatUnread = 0;

  function focusMode(on) {
    document.body.classList.toggle("exp-focus", !!on);
    if (hud.chat) hud.chat.classList.remove("peek");
    if (!on) chatUnread = 0;
    paintChatTitle();
  }

  /** 作答中收起的聊天室：點標題或按 T 暫時打開，輸入框失焦就再收起。 */
  function openChat() {
    if (!hud.chat) return;
    APP.hints.done("chat");
    hud.chat.classList.add("peek");
    chatUnread = 0;
    paintChatTitle();
    hud.chat.input.focus();
  }

  function paintChatTitle() {
    if (!hud.chat) return;
    const focus = document.body.classList.contains("exp-focus");
    hud.chat.head.textContent = focus
      ? (chatUnread ? `💬 ${chatUnread} 則新訊息（作答完再看，或按 T）` : "💬 聊天室已收起，作答完再看")
      : "💬 島上聊天（T）";
  }
  const CHAT_SHOW = 50;

  function chatBox() {
    const { el } = ui;
    const list = el("div.exp-chatlist");
    const input = el("input.exp-chatinput", {
      type: "text", maxLength: 100, placeholder: "按 T 輸入，Enter 送出",
      onfocus: () => keys.clear(),                           // 正在移動時切到聊天，避免角色一直走
      onkeydown: ev => {
        ev.stopPropagation();
        if (ev.key === "Enter" && !ev.isComposing) { ev.preventDefault(); sendChat(input); }
        else if (ev.key === "Escape") { ev.preventDefault(); input.blur(); }
      },
      onblur: () => setTimeout(() => { if (hud.chat && !hud.chat.contains(document.activeElement)) hud.chat.classList.remove("peek"); }, 0),
    });
    const title = el("div.maptitle", { onclick: () => openChat(), style: { cursor: "pointer" } }, "💬 島上聊天（T）");
    const box = el("div.exp-chat", [title, list, input]);
    box.head = title;
    box.list = list;
    box.input = input;
    return box;
  }

  function addChat(entry) {
    chatLog.push(entry);
    if (entry.user && entry.user !== myName() && !chatWoke) { chatWoke = true; paintStage(); }
    if (document.body.classList.contains("exp-focus") && entry.user && entry.user !== myName()) { chatUnread++; paintChatTitle(); }
    if (chatLog.length > CHAT_SHOW) chatLog = chatLog.slice(-CHAT_SHOW);
    paintChat();
  }

  function paintChat() {
    if (!hud.chat) return;
    const { el } = ui, mine = myName();
    hud.chat.list.innerHTML = "";
    if (!chatLog.length) hud.chat.list.append(el("div.exp-chatline.sys", "還沒有人說話。打個招呼吧！"));
    chatLog.forEach(m => hud.chat.list.append(m.sys
      ? el("div.exp-chatline.sys", m.sys)
      : el("div.exp-chatline" + (m.user === mine ? ".me" : ""), [el("b", m.user), "：", m.text])));
    hud.chat.list.scrollTop = hud.chat.list.scrollHeight;
  }

  function sendChat(input) {
    const text = input.value.trim();
    if (!text) { input.blur(); return; }
    if (performance.now() - chatSentAt < 800) { ui.toast("訊息傳太快了，等一下再傳。"); return; }
    chatSentAt = performance.now();
    APP.api.send("EXP_CHAT", { text }).then(err => {
      if (err) ui.toast(err, "error");
      else input.value = "";
    });
  }

  function paintTeam() {
    if (!hud.team || !world || !isle) return;
    const { el } = ui;
    const rows = [el("div.exp-teamrow.me", [`🧭 ${myName() || ""}（你）`, el("small", me ? zoneName(isle.zoneAt(me.z)) : "")])];
    others.forEach((o, u) => rows.push(el("div.exp-teamrow", [`🧭 ${u}`, el("small", zoneName(isle.zoneAt(o.tz)))])));
    hud.team.innerHTML = "";
    hud.team.append(el("div.maptitle", `👥 島上的探險家 ${others.size + 1}`), ...rows);
  }

  // ---------------------------------------------------------------- 小地圖（以自己為中心的一塊，含區域、事件、玩家）
  const MAP = { w: 170, h: 220, span: 52 };          // span：地圖寬度對應幾個單位
  function drawMap() {
    if (!hud.mapCtx || !isle || !me) return;
    const c = hud.mapCtx, img = isle.mapImage, k = MAP.w / MAP.span, H = MAP.h / k;
    const b = world.bounds;
    const cx = 0, cz = Math.max(b.z0 + H / 2 - 4, Math.min(b.z1 + 6 - H / 2, me.z - 4));
    const x0 = cx - MAP.span / 2, z0 = cz - H / 2;
    const toMap = (x, z) => [(x - x0) * k, (z - z0) * k];
    c.setTransform(2, 0, 0, 2, 0, 0);
    c.fillStyle = "#9db8b2";        // 畫面外的海：和紙上的海同色（v13：地圖畫在紙上）
    c.fillRect(0, 0, MAP.w, MAP.h);
    c.imageSmoothingEnabled = true;
    c.drawImage(img.canvas, (x0 - img.X0) * img.S, (z0 - img.Z0) * img.S, MAP.span * img.S, H * img.S, 0, 0, MAP.w, MAP.h);
    // 關卡
    world.zones.forEach((zn, i) => {
      const [, py] = toMap(0, zn.north);
      c.strokeStyle = i < (st ? st.frontier : 0) ? "rgba(40,110,60,.85)" : "rgba(160,40,30,.85)";
      c.lineWidth = 1.6;
      c.setLineDash([4, 3]);
      c.beginPath(); c.moveTo(0, py); c.lineTo(MAP.w, py); c.stroke();
      c.setLineDash([]);
      c.fillStyle = "#3a2410";
      c.font = "bold 10px 'Noto Serif TC', serif"; c.textAlign = "left"; c.textBaseline = "bottom";
      const label = i + 1 < world.zones.length ? world.zones[i + 1].name : "山頂";
      c.fillText(`▲ ${label}`, 4, py - 2);
    });
    // 事件
    const done = doneSet();
    isle.encounters.forEach((e, id) => {
      const [px, py] = toMap(e.data.x, e.data.z);
      if (px < -6 || py < -6 || px > MAP.w + 6 || py > MAP.h + 6) return;
      const isDone = done.has(id), boss = e.data.kind === "boss";
      c.beginPath();
      c.arc(px, py, boss ? 5 : 3.2, 0, Math.PI * 2);
      c.fillStyle = isDone ? "rgba(200,200,200,.6)" : boss ? "#ff7a5a" : e.data.kind === "scholar" ? "#c9a0ff" : "#ffd77a";
      c.fill();
      c.strokeStyle = "#3a2410"; c.lineWidth = 1; c.stroke();
      if (isDone && e.data.kind === "villager") { c.fillStyle = "#2f8a4f"; c.font = "bold 11px sans-serif"; c.textAlign = "center"; c.textBaseline = "middle"; c.fillText("✓", px, py - 7); }   // 講過的村民（M2）
      if (revealed.has(id) && !isDone) { c.strokeStyle = "#3a2410"; c.lineWidth = 1.5; c.beginPath(); c.arc(px, py, 6.5, 0, Math.PI * 2); c.stroke(); }
    });
    // 正在集合的地方（合作關主戰、拼圖遺跡）：一閃一閃的青色圈
    const pulse = 7 + 2 * Math.sin(performance.now() / 250);
    const lg = activeLanding(), le = lg && lg.encounter_id && isle.encounters.get(lg.encounter_id);
    if (le) {                                                               // W5-3：登島目標也是金色圈（只指方向）
      const [px, py] = toMap(le.data.x, le.data.z);
      c.strokeStyle = "#c98a12"; c.lineWidth = 2.5;
      c.beginPath(); c.arc(px, py, pulse + 2, 0, Math.PI * 2); c.stroke();
    }
    const gv = guideVillager() && isle.encounters.get(guideVillager());      // 下一步的村民：金色圈（C1）
    if (gv) {
      const [px, py] = toMap(gv.data.x, gv.data.z);
      c.strokeStyle = "#c98a12"; c.lineWidth = 2;
      c.beginPath(); c.arc(px, py, pulse, 0, Math.PI * 2); c.stroke();
    }
    rallies.forEach((r, id) => {
      const e = isle.encounters.get(id);
      if (!e) return;
      const [px, py] = toMap(e.data.x, e.data.z);
      c.strokeStyle = "#1f8a9c"; c.lineWidth = 2;
      c.beginPath(); c.arc(px, py, pulse, 0, Math.PI * 2); c.stroke();
      c.fillStyle = "#14606e"; c.font = "bold 10px sans-serif"; c.textAlign = "center"; c.textBaseline = "bottom";
      c.fillText(`🚩${r.ready.length}/${r.need.length}`, px, py - pulse - 1);
    });
    const arrow = (p, color, size) => {
      const [px, py] = toMap(p.x, p.z);
      c.save(); c.translate(px, py); c.rotate(-p.h + Math.PI);
      c.fillStyle = color; c.strokeStyle = "rgba(0,0,0,.7)"; c.lineWidth = 1;
      c.beginPath(); c.moveTo(0, -size); c.lineTo(size * 0.6, size * 0.7); c.lineTo(0, size * 0.35); c.lineTo(-size * 0.6, size * 0.7); c.closePath();
      c.fill(); c.stroke(); c.restore();
    };
    others.forEach(o => arrow(o, "#f6eedc", 5));
    arrow(me, "#d8392b", 7);
    // 古地圖的雙線框
    c.strokeStyle = "rgba(58,36,16,.85)"; c.lineWidth = 1.5;
    c.strokeRect(1.5, 1.5, MAP.w - 3, MAP.h - 3);
    c.strokeStyle = "rgba(58,36,16,.45)"; c.lineWidth = 0.8;
    c.strokeRect(4.5, 4.5, MAP.w - 9, MAP.h - 9);
  }

  // ================================================================== Server 事件
  /** W5-16：AI 回顧只換「這一次登島、現在還開著」的那一則回顧；一趟一次。關掉了就不理（不重開）；
   *  通關動畫還在跑（通關畫面還沒開）就先收著，打開時直接顯示 AI 版。 */
  function onAiRecap(p) {
    const recap = APP.expPort && APP.expPort.aiRecap(p);
    if (!active || aiRecapDone || !recap) return;
    const box = document.querySelector(`#modal.open .exp-recap[data-visit="${visitSeq}"]`);
    if (box) { aiRecapDone = APP.expPort.replaceRecap(box, recap); return; }
    if (clearShown && cutscene && !document.querySelector('#modal.open [data-logbook="clear"]')) { clearAiRecap = recap; aiRecapDone = true; }
  }

  function onExp(ev) {
    const p = ev.payload || {};
    switch (ev.type) {
      case "EXP_WORLD":
        sceneLabs = Array.isArray(p.labs) ? p.labs : [];
        if (labCtl) closeLab();                     // SPEC-EXP-SYNC §6.1：之後的 EXP_LAB 會重開
        if (active) buildWorld(p);
        resumeTalk = true;
        break;
      case "EXP_TALK":
        showTalkResult(p);
        break;
      case "EXP_STATE": {
        st = p;
        if (!landGoal && APP.expPort && world) {                                     // W5-3：第一次就定下來，之後（含重連）不變
          landGoal = APP.expPort.landing(p.private && p.private.landing_goal);
          landingDone0 = (p.done || []).length;
          if (landGoal && landGoal.state === "teach" && active && !isleCheck)        // W5-4：學徒檢查的邀請（按下才送 EXP_PORT_CHECK）
            isleCheck = APP.expPort.createIsleCheck(landGoal.goal.text);
        }
        if (!visitStart) visitStart = new Set((p.understood || []).flatMap(u => u.points.map(pid => `${u.concept_id}|${pid}`)));
        applyState();
        if ("private" in p) labSnap.priv = p.private;
        if (enc && enc.phase === "lab" && labCtl) labCtl.update(labSnapshot());
        else if (enc && !["wait", "result", "talk", "talkwait", "talkresult", "labchoice"].includes(enc.phase)) renderPanel();
        if (resumeTalk) {                    // 重連（或重新載入）：回到村民的同一步（expedition §4.2，uxredesign AC6）
          resumeTalk = false;
          if (p.talk && !enc) later(600, () => { if (!enc && st && st.talk) openTalk(st.talk); });
        }
        break;
      }
      case "EXP_PLAYERS":
        if (p.user === myName()) {          // 只有被浪打回入口時會收到自己的位置
          if (me && Math.hypot(me.x - p.x, me.z - p.z) > 2 && !(enc && enc.result && enc.result.knocked_out)) place(me, p.x, p.z, p.heading);
          return;
        }
        upsertOther(p, !!p.joined);
        break;
      case "EXP_PLAYERS_BATCH":                         // W5m：其他人的移動，每房每 0.1 秒一則
        onPlayersBatch(p);
        break;
      case "EXP_PLAYER_LEFT": {
        const o = others.get(p.user);
        if (o) { APP.world.scene.remove(o.obj); others.delete(p.user); ui.toast(`🧭 ${p.user} 離開了島`); addChat({ sys: `${p.user} 離開了島` }); paintTeam(); paintStage(); paintGuide(); }
        break;
      }
      case "EXP_CHAT":
        addChat({ user: p.user, text: p.text });
        break;
      case "EXP_SHARED":
        onShared(p);
        break;
      case "EXP_ENCOUNTER_UPDATE": {
        const e = isle && isle.encounters.get(p.encounter_id);
        if (!e) return;
        if ("busy_by" in p) e.busyBy = p.busy_by;
        if (p.completed) e.setDone(true);
        paintLabels();
        break;
      }
      case "EXP_RESULT":
        if (!enc || p.encounter_id !== enc.id) return;
        showResult(p);
        break;
      case "EXP_RECAP":
        onAiRecap(p);
        break;
      case "EXP_CLEAR":
        if (clearShown) break;                                             // 遲到的結果不換畫面（AC-JNY-08）
        clearShown = true;
        clearCutscene(p);
        break;
      case "EXP_PEER":
        onPeer(p);
        break;
      case "EXP_RALLY":
        onRally(p);
        paintRallyChip(p);
        break;
      case "EXP_BATTLE":
        onBattle(p);
        break;
      case "EXP_JIGSAW":
        onJigsaw(p);
        break;
      case "EXP_LAB":
        onLab(p);
        break;
      case "EXP_DIRECTOR":
        onDirector(p);
        break;
      case "EXP_GUIDE":
        guidePending = null;
        setGuide(p);
        break;
      case "EXP_SCENE":
        sceneLabs = Array.isArray(p.labs) ? p.labs : [];
        paintLabels();
        onSceneEffects(p.effects);
        break;
    }
  }

  function onReply(ev) {
    const p = ev.payload || {};
    if (APP.expPort && ev.action === APP.expPort.NAMES.CHECK) { if (isleCheck) isleCheck.onReply(ev); return; }
    if (labCtl) labCtl.onReply(ev);
    if (ev.action === "EXP_INTERACT" && ev.ok && p.lab) { if ("private" in p) labSnap.priv = p.private; openLab(p.lab, p.private); return; }
    if (ev.action === "EXP_INTERACT" && !ev.ok) labProbeIntent = false;          // 沒開成（例如 RATE_LIMITED）：下一個實驗不能誤開成探針
    if (ev.action === "EXP_INTERACT" && !ev.ok && enc && enc.phase === "labchoice") { closeEncounter(false); return; }
    if (ev.action === "EXP_RALLY_SKIP") {                                     // SPEC-EXP-SYNC §4.3：被拒時「先不參戰」要回來
      const r = rallySkipping; rallySkipping = null;
      if (!ev.ok && r) paintRallyChip(rallies.get(r.encounter_id) || r);
      return;
    }
    if (ev.action === "EXP_LAB") {
      if (!ev.ok) return;
      const draftReq = ev.request && (ev.request.action === "draft" || ev.request.action === "draft_view");
      if ("private" in p && !draftReq) labSnap.priv = p.private;      // 草稿回覆的 private 只交給盤面控制器（labCtl.onReply），不當成快照
      if (ev.request && ev.request.action === "leave") { closeLab(); return; }
      if (p.lab) onLab({ lab: p.lab });
      return;
    }
    if (ev.action === "EXP_GUIDE") {                                          // 失敗時按鈕留在原本的模式
      guidePending = null;
      if (ev.ok && p.guide) setGuide(p.guide); else paintGuide();
      return;
    }
    if (ev.action === "EXP_IDLE") { if (ev.ok) showIdleHint(p.landmark); return; }
    if (ev.action === "EXP_USE_ITEM" && labCtl) return;
    if (ev.action === "EXP_BOSS_MODE") {                                      // G08：選定（或 ready 的回覆）
      if (!ev.ok || !enc) return;
      if (p.mode_offer && enc.phase === "mode") { if (enc.modeOffer && enc.modeOffer.round === p.mode_offer.round) setOffer(p.mode_offer); return; }
      if (enc.pend && p.mode_offer && p.mode_offer.round === enc.pend.mode_offer.round) { holdOffer(p.mode_offer); return; }   // 結果卡上的 ready 回覆：倒數換成 Server 的
      if (enc.pend && p.unanswered && p.unanswered.round === enc.pend.mode_offer.round) { roundPassed(p.unanswered); renderPanel(); return; }
      if (enc.phase === "mode") { applyRound(p); renderPanel(); }
      return;
    }
    if (ev.action === "EXP_INTERACT" || ev.action === "EXP_RALLY_START") {
      if (!ev.ok) return;
      if (p.encounter && !(enc && enc.id === p.encounter.encounter_id && enc.battle && enc.phase !== "rally")) openEncounter(p.encounter, p);
      else if (p.rally) { rallies.set(p.rally.encounter_id, p.rally); openRally(p.rally); paintLabels(); }
      else if (p.jigsaw) onJigsaw({ ...p.jigsaw, start: true });
    } else if ((ev.action === "EXP_JIGSAW_PLACE" || ev.action === "EXP_JIGSAW_AGREE") && ev.ok && p.jigsaw) {
      onJigsaw(p.jigsaw);
    } else if (ev.action === "EXP_ANSWER") {
      if (!enc) return;
      if (!ev.ok && p.accepted === true) { if (enc.phase === "wait") { enc.phase = "submitted"; renderPanel(); } return; }   // W6-1：已收下
      if (!ev.ok) { enc.phase = "question"; renderPanel(); return; }
      if (p.pending) { enc.phase = "wait"; renderPanel(); }
      else if (p.result) showResult(p.result);
    } else if (ev.action === "EXP_TALK") {
      if (!enc || enc.phase !== "talkwait") return;
      if (enc.talkSkipping) {                                                 // 略過的回覆：有更正就顯示，沒有就關卡
        enc.talkSkipping = false;
        if (ev.ok && p.talk_result && p.talk_result.encounter_id === enc.id) showTalkResult({ ...p.talk_result, skipped: true });
        else closeEncounter(false);
        return;
      }
      if (!ev.ok) { enc.phase = "talk"; renderPanel(); return; }
      if (p.talk_result) showTalkResult(p.talk_result);
    } else if (ev.action === "EXP_LOG" && ev.ok) {
      if (document.querySelector("#modal.open [data-logbook]")) return;   // 紀錄已經開著：遲到的回覆不換畫面（AC-JNY-08）
      logbook(p);
    } else if (ev.action === "EXP_USE_ITEM" && ev.ok) {
      if (p.hint && enc) { enc.hint = p.hint; renderPanel(); }
      if (p.revealed) {
        p.revealed.forEach(id => revealed.add(id));
        ui.toast(`🗺️ 地圖碎片標出了這一區 ${p.revealed.length} 個還沒去過的事件。`);
      }
      if (!p.hint && !p.revealed) ui.toast("🍯 吃了蜂蜜，補了 3 點體力。");
    }
  }

  // ================================================================== 畫面
  APP.screens.explore = {
    enter() {
      active = true;
      st = null;
      loadHudFlags();
      prevItems = null; chatWoke = false; walkFrom = null; results = 0; tipQueue = [];
      landGoal = null; clearShown = false;
      visitSeq++; aiRecapDone = false; clearAiRecap = null;
      render();
      window.addEventListener("keydown", onKey);
      window.addEventListener("keyup", onKey);
      window.addEventListener("blur", onBlur);
      window.addEventListener("pointerdown", onDragStart);
      unframe = APP.world.onFrame(frame);
      startIdle();
      const cached = APP.store.exp;
      if (cached && cached.world) {
        st = cached.state;
        buildWorld(cached.world);
      } else {
        ui.veil("🧭 正在駛向探險島……");
      }
    },
    exit() {
      active = false;
      pendingOps.forEach(clearTimeout);
      pendingOps = [];
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("keyup", onKey);
      window.removeEventListener("blur", onBlur);
      window.removeEventListener("pointerdown", onDragStart);
      if (unframe) { unframe(); unframe = null; }
      if (elderClose) { elderClose(); elderClose = null; }
      keys.clear();
      if (labCtl) { labCtl.destroy(); labCtl = null; }
      labSnap = { lab: null, priv: null }; sceneLabs = [];
      if (rallyChip) { rallyChip.remove(); rallyChip = null; }
      if (idle) { idle.destroy(); idle = null; }
      landGoal = null; clearShown = false; aiRecapDone = false; clearAiRecap = null;
      if (isleCheck) { isleCheck.destroy(); isleCheck = null; }
      dismissDirector(); directorHeld = null; directorLog = []; guide = null; guidePending = null; guideLineHidden = null; idleHint = null;
      enc = null; near = null; prompt = null; cutscene = false; sentAt = null;
      peer = null; peerDraft = {}; peerShown = null; bossDraft = null;   // W6-Q2：離開場次，草稿不留
      rallies = new Map();
      hud = {};
      focusMode(false);
      teardownWorld();
      st = null;
      APP.world.follow(null);
      APP.world.sunFollow(false);
      APP.world.setHomeVisible(true);
    },
    onExp(ev) {
      if (ev.type === "EXP_WORLD") ui.veil(null);
      onExp(ev);
    },
    onReply,
    update() {},
    /** 測試與除錯用。 */
    debug() {
      return {
        me: me && { x: me.x, z: me.z, h: me.h, speed: Math.hypot(vel.x, vel.z) }, near: near && near.id, enc: enc && { id: enc.id, phase: enc.phase, type: enc.q && enc.q.type,
          compose: !!(enc.q && enc.q.mode === "compose"), modeOffer: enc.modeOffer || null, myMode: enc.myMode || null, unanswered: enc.unanswered || null, answer: enc.answer, q: enc.q || null },
        others: [...others.keys()], othersAt: Object.fromEntries([...others].map(([u, o]) => [u, { x: o.x, z: o.z, h: o.h, walk: o.walk }])), state: st, cutscene, lab: labSnap, labOpen: !!labCtl, sceneLabs, rallies: [...rallies.values()],
        effects: [...effects], effectLights: effectObjs.length, probeIntent: labProbeIntent,
        coop: enc && { rally: enc.rally || null, jigsaw: enc.jig || null, battle: enc.battle || null, result: enc.result || null }, peer: peer && { status: peer.status, peer_id: peer.peer_id, asked: peer.asked,
          answered: peer.answered, graded: peer.graded, question: !!peer.question, to_grade: !!peer.to_grade, result: peer.result },
        world, isle, mapCanvas: isle && isle.mapImage.canvas, height: isle && isle.height,
        landing: activeLanding() && { state: landGoal.state, encounter_id: landGoal.encounter_id, goal_id: landGoal.goal && landGoal.goal.goal_id },
      };
    },
    /** 測試用：直接邀請某人互問（不必走過去）。 */
    debugInvite(user) { invitePeer(user); },
    /** 測試用：瞬間移動到某個遭遇旁邊。 */
    debugWarp(id) {
      const e = isle && isle.encounters.get(id);
      if (!e) return false;
      const z = e.data.z + 1.8;
      place(me, e.data.x, z, Math.PI);
      sendPos();
      return true;
    },
  };
})();
