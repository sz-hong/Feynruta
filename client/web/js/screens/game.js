/* 遊戲畫面（規則 v8）：築橋類（築橋對戰、速橋）是兩座島、兩座拱橋，5 步：押、講、挑戰、揭曉、修復；
 * 抓冒牌句與每日一橋是單人的卷軸畫面。右側卷軸是本步驟的操作，石頭在 3D 場景中點選。
 * 所有送出都經 APP.api.send → Python 合法性檢查 → Server（interfaces §6.9）。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui, F = window.FEYN;
  APP.screens = APP.screens || {};

  const STEPS = [["BET", "押"], ["EXPLAIN", "講"], ["CHALLENGE", "挑戰"], ["MARK", "揭曉"], ["REPAIR", "修復"], ["SUMMARY", "結算"]];
  const MODE_NAMES = { bridge: "🌉 築橋對戰", solo: "🧭 速橋", hunt: "🕵️ 抓冒牌句", daily: "📅 每日一橋", fib: "🎭 真假大考驗" };
  const DIFF_NAMES = { easy: "簡單", normal: "普通", hard: "困難" };
  const SQUARES = { ok: "🟩", partial: "🟨", wrong: "🟥" };
  const VERDICT_NAMES = { ok: "✔ 正確", partial: "◐ 不完整", wrong: "✖ 錯誤", irrelevant: "無關", pending: "暫定" };
  const STAGE_NAMES = { novice: "新手", transition: "過渡", expert: "熟練" };
  const TIERS = { bronze: "銅", silver: "銀", gold: "金", single: "達成" };
  const STEP_MS = 900;

  // ---------------------------------------------------------------- 狀態（本畫面）
  let root = null, avatars = null, stones = new Map(), stoneGroup = null, markers = null, myFlag = null, betCrates = null;
  let refs = {}, drafts = {}, selected = { opp: null, flag: null, pick: "question", question: null }, revealedFor = null, revealTimers = [];
  let tick = null, celebration = null, lastStatus = "";
  // Server 在「先做別的、修復、結算」時 concept_id 為 null，所以畫面自己記住目前的概念與最近一次揭曉
  let concept = null, lastResult = null;
  const S = () => APP.store.state;
  const me = () => S().user;
  const myTeam = () => S().my_team || "A";
  const oppTeam = () => (myTeam() === "A" ? "B" : "A");
  const isActor = () => (S().actors || []).includes(me());
  const draft = (key, init) => { const k = `${concept}|${key}`; if (!(k in drafts)) drafts[k] = init; return { get: () => drafts[k], set: v => { drafts[k] = v; } }; };
  const pointName = pid => {
    const st = S();
    const fromAssign = ((st.assignment || {})[st.concept_id || concept] || []).find(p => p.point_id === pid);
    const fromCard = ((st.answer_card || {}).points || []).find(p => p.point_id === pid);
    return (fromAssign && fromAssign.name) || (fromCard && fromCard.name) || `重點 ${pid}`;
  };
  const titleOf = cid => { const c = (S().concepts || []).find(c => c.concept_id === cid); return c ? c.title : ""; };
  const conceptTitle = () => titleOf(concept);
  const mode = () => S().mode || "bridge";
  const isBridge = () => ["bridge", "solo"].includes(mode());

  function status(text) {
    lastStatus = text;
    if (refs.status) refs.status.innerHTML = text;
  }

  /** 送出遊戲動作；不合法時顯示 Python 回傳的原因。 */
  async function send(action, payload, okText) {
    const problem = await APP.api.send(action, payload);
    if (problem) { ui.toast(problem, "error"); status("⚠ " + ui.esc(problem)); return false; }
    if (okText) status(okText);
    return true;
  }

  // ---------------------------------------------------------------- 3D：小人、石頭、旗子、問題標記
  function buildAvatars() {
    if (avatars) APP.world.scene.remove(avatars);
    const teams = S().teams || {};
    avatars = APP.buildAvatars(teams, 0, me());
    paintActors();
  }
  function paintActors() {
    if (!avatars) return;
    const actors = new Set(S().actors || []);
    Object.entries(avatars.userData.byName).forEach(([name, a]) => a.userData.setActive(actors.has(name) && S().step !== "SUMMARY"));
  }

  function stoneList(team) { return ((S().bridges || {})[team] || []); }

  const archSlots = items => APP.world.archSlots(items);
  const displayList = team => APP.world.orderStones(stoneList(team));
  function verdictMap() { const m = {}; ((S().reveal || {}).verdicts || []).forEach(v => { m[v.stone_id] = v; }); return m; }

  function placeStone(stoneInfo, team, slot, verdict, opts = {}) {
    const W = APP.world;
    const t = slot.t;
    const target = W.archPoint(t, W.ARCH.z[team]);
    const obj = verdict ? F.createStone({ verdict: verdict.verdict, chain: stoneInfo.chain }) : F.createStone({ neutral: true, chain: stoneInfo.chain });
    obj.scale.setScalar(slot.k);
    obj.position.copy(target);
    obj.rotation.z = W.archAngle(t);
    obj.userData.stone = stoneInfo;
    obj.userData.team = team;
    obj.userData.target = target.clone();
    obj.userData.angle = W.archAngle(t);
    if (opts.drop) { obj.userData.drop = { born: performance.now() + (opts.delay || 0), burst: !!verdict }; obj.position.y += 7; obj.visible = !opts.delay; }
    if (verdict) obj.userData.setGlow(0.7);
    if (verdict && verdict.flag_count > 0) {
      const flag = F.createFlag({ height: 1.4 });
      flag.position.y = obj.userData.size.h / 2 + 0.05;
      flag.rotation.z = -obj.userData.angle;
      obj.add(flag);
    }
    stoneGroup.add(obj);
    stones.set(stoneInfo.stone_id, obj);
    makePickable(obj);
    return obj;
  }

  function makePickable(obj) {
    const team = obj.userData.team;
    APP.world.pickable(obj, () => onStoneClick(obj), on => {
      obj.userData.hover = on;
      if (on) status(`${team === myTeam() ? "我們" : "對方"}的石頭：「${ui.esc(obj.userData.stone.text)}」${obj.userData.stone.chain ? "（因果鏈句）" : ""}`);
      else status(lastStatusBase());
      refreshStoneGlow();
    });
  }

  function rebuildStones(animateNew) {
    revealTimers.forEach(clearTimeout);
    revealTimers = [];
    if (stoneGroup) { stoneGroup.children.forEach(o => APP.world.unpickable(o)); APP.world.scene.remove(stoneGroup); }
    stones.clear();
    stoneGroup = new THREE.Group();
    APP.world.scene.add(stoneGroup);
    const vm = verdictMap(), hasReveal = !!S().reveal;
    for (const team of ["A", "B"]) {
      const list = displayList(team), slots = archSlots(list);
      if (list.length) stoneGroup.add(APP.world.bridgeFill(list, APP.world.ARCH.z[team]));   // 兩端補一般石材，接上岸
      list.forEach((s, i) => placeStone(s, team, slots[i], hasReveal && revealedFor === concept ? vm[s.stone_id] : null,
        { drop: animateNew, delay: animateNew ? i * 120 + (team === "B" ? 60 : 0) : 0 }));
    }
    buildMarkers();
    placeMyFlag();
    refreshStoneGlow();
  }

  /** 依 REVEAL.order 逐句把石頭換成判定後的樣子。 */
  function playReveal() {
    const st = S(), reveal = st.reveal;
    if (!reveal || revealedFor === concept) return;
    revealedFor = concept;
    snapshotResult();
    if (myFlag) { myFlag.parent && myFlag.parent.remove(myFlag); myFlag = null; }
    const vm = verdictMap();
    const order = (reveal.order && reveal.order.length ? reveal.order : reveal.verdicts.map(v => v.stone_id)).filter(id => vm[id]);
    status("🔔 揭曉開始……");
    order.forEach((id, i) => revealTimers.push(setTimeout(() => {
      const old = stones.get(id);
      if (!old) return;
      const team = old.userData.team, list = displayList(team), idx = list.findIndex(s => s.stone_id === id);
      APP.world.unpickable(old);
      stoneGroup.remove(old);
      placeStone(old.userData.stone, team, archSlots(list)[idx], vm[id], { drop: true });
      const v = vm[id];
      const extra = v.correction ? `<br>更正：${ui.esc(v.correction)}` : v.note ? `<br>${ui.esc(v.note)}` : "";
      status(`${team === myTeam() ? "我們" : "對方"} <span class="tag v-${v.verdict}">${VERDICT_NAMES[v.verdict] || v.verdict}</span> 「${ui.esc(old.userData.stone.text)}」${extra}`);
    }, 400 + i * STEP_MS)));
    revealTimers.push(setTimeout(() => {
      const ok = reveal.verdicts.filter(v => v.verdict === "ok").length;
      status(`揭曉完成：${ok} / ${reveal.verdicts.length} 句正確。`);
      showCorrections();
      celebrateStones();
    }, 600 + order.length * STEP_MS));
  }

  function celebrateStones() {
    [...stones.values()].filter(s => s.userData.verdict === "ok").sort((a, b) => a.position.x - b.position.x)
      .forEach((s, i) => revealTimers.push(setTimeout(() => {
        s.userData.pulse = performance.now();
        const b = F.createBurst(F.VERDICT_COLORS.ok, { count: 18, life: 1.1, size: 0.22 });
        b.position.copy(s.position);
        APP.world.scene.add(b);
      }, i * 90)));
  }

  function refreshStoneGlow() {
    const st = S(), step = st.step;
    const selectable = isActor() && ["CHALLENGE", "MARK"].includes(step);
    stones.forEach((obj, id) => {
      if (obj.userData.verdict && obj.userData.verdict !== "neutral") return;
      const opp = obj.userData.team === oppTeam();
      let k = 0;
      if (selectable && opp) k = 0.25;
      if (obj.userData.hover) k = 0.7;
      if (selected.opp === id || selected.flag === id) k = 1;
      obj.userData.setGlow(k);
    });
  }

  function placeMyFlag() {
    if (myFlag && myFlag.parent) myFlag.parent.remove(myFlag);
    myFlag = null;
    const st = S();
    if (st.step !== "CHALLENGE" || !selected.flag || revealedFor === concept) return;
    const obj = stones.get(selected.flag);
    if (!obj) return;
    myFlag = F.createFlag({ height: 1.4 });
    myFlag.position.y = obj.userData.size.h / 2 + 0.05;
    myFlag.rotation.z = -obj.userData.angle;
    obj.add(myFlag);
  }

  function buildMarkers() {
    if (markers) APP.world.scene.remove(markers);
    markers = new THREE.Group();
    APP.world.scene.add(markers);
    const byStone = {};
    Object.values(S().questions || {}).forEach(q => { (byStone[q.target_stone_id] = byStone[q.target_stone_id] || []).push(q); });
    Object.entries(byStone).forEach(([sid, qs]) => {
      const obj = stones.get(sid);
      if (!obj) return;
      const done = qs.every(q => q.answer);
      const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: F.labelTexture(done ? "✓" : "?" + (qs.length > 1 ? qs.length : ""), { w: 64, h: 64, size: 44, color: done ? "#8ff0b0" : "#ffd77a" }), transparent: true, depthWrite: false }));
      sp.scale.set(0.9, 0.9, 1);
      sp.position.copy(obj.userData.target).add(new THREE.Vector3(0, 1.4, 0));
      const base = sp.position.y, ph = Math.random() * 6;
      sp.userData.update = t => { sp.position.y = base + Math.sin(t * 2.2 + ph) * 0.12; };
      markers.add(sp);
    });
  }

  function showBetCrates(level) {
    if (betCrates) betCrates.parent && betCrates.parent.remove(betCrates);
    betCrates = null;
    const a = avatars && avatars.userData.byName[me()];
    if (!a || !level) return;
    betCrates = F.createCrateStack(level, { size: 0.42 });
    betCrates.position.copy(a.position).add(new THREE.Vector3(myTeam() === "A" ? 0.9 : -0.9, 0, 0.8));
    APP.world.scene.add(betCrates);
  }

  function onStoneClick(obj) {
    const st = S(), id = obj.userData.stone.stone_id, opp = obj.userData.team === oppTeam();
    if (!isActor()) return;
    if (["CHALLENGE", "MARK"].includes(st.step)) {
      if (!opp) { ui.toast("請點對方橋上的石頭。"); return; }
      if (st.step === "CHALLENGE" && selected.pick === "flag") selected.flag = selected.flag === id ? null : id;
      else selected.opp = selected.opp === id ? null : id;
      refreshStoneGlow();
      placeMyFlag();
      renderPanel();
    }
  }

  // ---------------------------------------------------------------- HUD
  function renderTop() {
    const { el, button } = ui;
    const st = S(), idx = STEPS.findIndex(([k]) => k === st.step || (st.step === "AI_PENDING" && k === "MARK"));
    let steps;
    if (isBridge()) steps = el("div.steps", STEPS.map(([k, name], i) => el("div.buoy" + (i === idx ? ".now" : i < idx ? ".done" : ""), [el("i"), name])));
    else if (mode() === "hunt") {
      const r = st.hunt_round || {}, total = r.total || Object.keys(st.hunt_results || {}).length;
      steps = el("div.chip", st.step === "SUMMARY" ? "結算" : `第 ${r.round || 1} / ${total || "?"} 輪・${DIFF_NAMES[r.difficulty] || ""}`);
    } else if (mode() === "fib") {
      const r = st.fib_round || {};
      steps = el("div.chip", st.step === "SUMMARY" ? "結算" : `第 ${r.round || 1} / ${r.total || "?"} 輪・${st.step === "FIB_VOTE" ? "投票" : "寫說法"}`);
    } else {
      const n = (st.daily_items || []).length, done = Object.keys(st.daily_results || {}).length;
      steps = el("div.chip", st.step === "SUMMARY" ? "結算" : `已完成 ${done} / ${n} 題`);
    }
    if (refs.top) refs.top.remove();
    refs.top = ui.mount(el("div.topbar", [
      el("div.chip", { html: `${MODE_NAMES[mode()] || ""}　<b style="color:#ffd77a">${ui.esc(isBridge() ? conceptTitle() : "")}</b>` }),
      steps, el("div.grow"), APP.lantern(),
      button("規則", APP.showRules, "small ghost"),
      button("離開", () => ui.modal("離開場次？", "<p>離開後就不能回到這一場。</p>",
        [{ text: "留下", cls: "ghost" }, { text: "離開", onclick: () => APP.api.leaveRoom() }]), "small ghost"),
    ]));
  }

  function panelShell(title, sub, body) {
    const { el } = ui;
    if (refs.panel) refs.panel.remove();
    refs.panel = ui.mount(el("div.scroll.fade-in.centerpanel", { style: { width: "min(480px, 92vw)", maxHeight: "calc(100vh - 160px)", display: "flex", flexDirection: "column" } }, [
      el("h3", title), sub ? el("div.sub", { html: sub }) : null, el("div.body", body),
    ]));
    APP.world.setViewShift(0);
    return refs.panel;
  }

  function lastStatusBase() {
    const st = S();
    if (st.step === "AI_PENDING") return aiText();
    if (!isActor() && st.step !== "SUMMARY") return "⏳ 等待其他人完成這一步…";
    return {
      BET: "押：一張卡一個重點，點箱子表示你有多確定。押得準最划算。",
      EXPLAIN: "講：不看資料，一張卡寫一塊石頭，最後嵌上拱心石。",
      CHALLENGE: "問：挑石頭 → 抽問題卡 → 寫問題 → 要不要插紅旗。送出後回答對方的漂流瓶。",
      MARK: "拆：先讀答案卡，再一句一張卡標記你寫的每一句。", REPAIR: "修：一張卡一塊裂開的石頭，翻面重講。",
      HUNT: "抓冒牌句：找出錯的那句，說出為什麼錯。", DAILY: "每日一橋：不看資料，每題用 1–2 句講清楚。",
      FIB_WRITE: "真假大考驗：寫一個聽起來很對、其實錯的說法。", FIB_VOTE: "真假大考驗：在所有說法中找出真的那一個。",
      SUMMARY: "結算。",
    }[st.step] || "";
  }
  function aiText() {
    const a = S().ai_status;
    if (!a) return "🌫 判定中……";
    if (a.state === "fallback") return "AI 暫時無法使用，改為對照模式。";
    if (a.state === "retrying") return `🌫 AI 判定中（第 ${a.attempt} 次嘗試）…`;
    return "🌫 AI 正在逐句判定……";
  }

  function waitingPanel() {
    const { el } = ui;
    const st = S();
    const names = (st.actors || []).filter(n => n !== me());
    panelShell(st.step === "AI_PENDING" ? "迷霧籠罩海峽" : "等待中", null, [
      el("p", st.step === "AI_PENDING" ? aiText() : "等待其他人完成這一步……"),
      names.length ? el("p.sub", "還在進行：" + names.join("、")) : null,
      st.step === "AI_PENDING" ? el("p.sub", "判定在背景進行，最多約 15 秒；AI 不可用時會改為對照模式，場次不會卡住。") : null,
    ]);
  }

  // ---------------------------------------------------------------- 卡片面板（押、講、修、結算）
  /** 卡片面板的外框：不是卷軸，而是一疊卡片。 */
  function deckShell(title, sub, node) {
    const { el } = ui;
    if (refs.panel) refs.panel.remove();
    refs.panel = ui.mount(el("div.deckpanel.fade-in", [
      el("div.decktitle", title), sub ? el("div.decksub", { html: sub }) : null, node,
    ]));
    APP.world.setViewShift(0);
    return refs.panel;
  }

  /** 送出後的那張卡：告訴玩家接下來在等什麼。 */
  function doneCard(icon, title, text, extra) {
    const { el } = ui;
    return el("div.deck", [el("div.stack", [el("div.cardx.gold.in", [
      el("div.cardhead", [el("span.cardicon", icon), el("div", [el("div.kicker", "已送出"), el("div.cardtitle", title)])]),
      el("div.cardhint", { html: text }), extra || null,
    ])])]);
  }

  // ----- 3D：講的時候，每完成一張卡，就有一塊石頭從空中落到我們的橋上
  let preview = null, pendingHint = null, previewKeys = new Set();
  const DROP_MS = 1400;
  /** list：[{key, chain}]（卡片順序）；dropKeys 裡的石頭會播放落下動畫。 */
  function showPreview(list, dropKeys) {
    if (preview && preview.parent) preview.parent.remove(preview);
    preview = null;
    list = list || [];
    if (!isBridge() || !list.length) { previewKeys = new Set(list.map(x => x.key)); return; }
    const W = APP.world, team = myTeam(), now = performance.now();
    preview = new THREE.Group();
    const items = W.orderStones(list), slots = archSlots(items);
    preview.add(W.bridgeFill(items, W.ARCH.z[team]));
    items.forEach((it, i) => {
      const { t, k } = slots[i];
      const s = F.createStone({ neutral: true, chain: it.chain });
      s.scale.setScalar(k);
      s.position.copy(W.archPoint(t, W.ARCH.z[team]));
      s.rotation.z = W.archAngle(t);
      s.userData.target = s.position.clone();
      s.userData.setGlow(0.35);
      if (dropKeys && dropKeys.has(it.key)) {
        s.userData.drop = { born: now + 280, burst: true, color: 0xffd27a };
        s.position.y += 7;
        s.visible = false;
      }
      preview.add(s);
    });
    previewKeys = new Set(list.map(x => x.key));
    W.scene.add(preview);
  }

  /** 卡片先讓開，讓玩家看到橋上的動畫；ms 後卡片回來。 */
  function stageDrop(ms) {
    const panel = refs.panel;
    if (!panel) return;
    panel.classList.remove("fade-in");          // 淡入動畫的 fill-mode 會鎖住 opacity／transform
    void panel.offsetWidth;
    panel.classList.add("away");
    setTimeout(() => panel.classList.remove("away"), ms);
  }

  /** 每一幀：讓有 drop 的石頭從空中落下（彈跳），落地時冒出光點。 */
  function animateDrop(s, now) {
    const d = s.userData.drop;
    if (!d || now < d.born) return;
    s.visible = true;
    const k = Math.min(1, (now - d.born) / 800);
    const n = 7.5625, dd = 2.75; let x = k, e;
    if (x < 1 / dd) e = n * x * x; else if (x < 2 / dd) e = n * (x -= 1.5 / dd) * x + 0.75; else if (x < 2.5 / dd) e = n * (x -= 2.25 / dd) * x + 0.9375; else e = n * (x -= 2.625 / dd) * x + 0.984375;
    s.position.y = s.userData.target.y + 7 * (1 - e);
    if (k >= 1) {
      s.userData.drop = null;
      s.position.copy(s.userData.target);
      if (d.burst) {
        const b = F.createBurst(d.color || F.VERDICT_COLORS[s.userData.verdict] || 0xffd27a);
        b.position.copy(s.position);
        APP.world.scene.add(b);
      }
      if (d.after) d.after(s);
    }
  }

  // ----- 押：每個重點一張押注卡，點箱子就翻到下一張
  const BET_LEVELS = [
    { n: 1, name: "不太確定", pay: "對 +1・錯 0" },
    { n: 2, name: "大概懂", pay: "對 +2・錯 −1" },
    { n: 3, name: "非常確定", pay: "對 +3・錯 −3" },
  ];
  function betPanel() {
    const { el } = ui;
    const st = S(), meta = st.meta || {}, cid = st.concept_id;
    const done = (st.submitted_steps || []).includes(st.step);
    const pts = (st.assignment || {})[cid] || [];
    const single = meta.bet_mode === "single";
    const rows = single ? [{ point_id: "*", name: null }] : pts;
    const d = draft("bet", { levels: {}, deck: {} });
    const v = d.get();
    if (done) {
      const lv = Object.values(v.levels);
      deckShell("押：你有多確定？", null, doneCard("📦", "押注已送出", "等其他人押完，就要開始講了。<br>押得準比押得高划算：講得出來的才押高。",
        lv.length ? el("div.tray", lv.map(n => el("span", "📦".repeat(n)))) : null));
      return;
    }
    const crates = n => el("div.crates", [el("div.crate", Array.from({ length: n }, () => el("b")))]);
    const cards = [];
    if (meta.primer && st.step === "BET") cards.push({
      key: "primer", icon: "📜", kicker: "先讀一下", title: "預習短文", hint: "只出現這一次，讀完再押。",
      body: () => [el("div", { style: { lineHeight: 1.7, fontSize: "15px" } }, meta.primer)], filled: () => true, summary: () => "已讀",
    });
    rows.forEach((p, i) => cards.push({
      key: p.point_id, icon: "📦", kicker: single ? "只押一次" : `押注 ${i + 1} / ${rows.length}`,
      title: single ? "你有多確定能把<b>這個概念</b>講對？" : `你有多確定能講對<br><b>「${ui.esc(p.name || "（自由講解）")}」</b>？`,
      hint: single ? (meta.sampled ? "系統會抽查：" + meta.sampled.map(pointName).map(ui.esc).join("、") : "系統會抽查 2 條重點，揭曉時才告訴你是哪 2 條。") : "押注直接算進你的分數。",
      body: () => [el("div.choices", BET_LEVELS.map(L => el("div.choice" + (v.levels[p.point_id] === L.n ? ".sel" : ""), {
        onclick: () => {
          v.levels[p.point_id] = L.n; d.set(v); showBetCrates(L.n);
          node.refresh();
          setTimeout(() => node.go(v.deck.i + 1, 1), 280);
        },
      }, [crates(L.n), el("div.ctext", [el("b", `${L.n} 箱・${L.name}`), el("small", L.pay)])])))],
      ready: () => (v.levels[p.point_id] ? true : "先選一個箱數。"),
      filled: () => !!v.levels[p.point_id],
      summary: () => (v.levels[p.point_id] ? `${"📦".repeat(v.levels[p.point_id])} ${BET_LEVELS[v.levels[p.point_id] - 1].name}` : ""),
      nextText: () => (v.levels[p.point_id] ? "下一張 ▶" : "選一個箱數"),
    }));
    const node = APP.deck({
      state: v.deck, cards,
      review: { title: "確認押注", sub: "點任一張卡可以改。" },
      submit: { text: "📦 押下去", onclick: async () => {
        const bets = rows.map(p => ({ point_id: p.point_id, level: v.levels[p.point_id] }));
        const ok = await send("BET", { concept_id: cid, bets }, "📦 押注已送出。");
        if (ok) showBetCrates(Math.round(bets.reduce((a, b) => a + b.level, 0) / bets.length));
        return ok;
      } },
    });
    deckShell("押：你有多確定？", "押 1 箱對 +1；押 3 箱對 +3、錯 −3。押得準最划算。", node);
  }

  // ----- 講：每個重點一張卡（1–2 句），最後一張拱心石（因果鏈句），攤開檢查後一次鋪上橋
  const EXPLAIN_STARTERS = ["簡單說，", "也就是說，", "舉例來說，", "因為", "所以", "常見的誤會是", "跟……不同的是"];
  const FREE_PROMPTS = ["先講它是什麼", "再講它為什麼會這樣", "舉一個生活中的例子", "最容易搞錯的地方", "它跟什麼有關", "還有什麼要補充"];
  function explainPanel() {
    const { el, button } = ui;
    const st = S(), cid = st.concept_id, pts = (st.assignment || {})[cid] || [];
    const done = (st.submitted_steps || []).includes("EXPLAIN");
    const expert = pts.length > 0 && pts.every(p => p.name == null);
    const slots = pts.length ? pts.map((p, i) => ({ key: p.point_id, point_id: expert ? null : p.point_id, name: expert ? null : p.name, prompt: expert ? FREE_PROMPTS[i % FREE_PROMPTS.length] : null }))
      : [{ key: "free0", prompt: FREE_PROMPTS[0] }, { key: "free1", prompt: FREE_PROMPTS[1] }];
    const d = draft("explain", { lines: {}, extra: {}, chain: "", pasted: {}, hints: {}, deck: {} });
    const v = d.get();
    const lineOf = k => (v.lines[k] || "").trim();
    const extraOf = k => (v.extra[k] || "").trim();
    const filledCount = () => slots.filter(s => lineOf(s.key)).length + (v.chain.trim() ? 1 : 0);
    if (done) {
      showPreview([]);
      deckShell("講：把概念講成一座橋", null, doneCard("🪨", "石頭已經運往橋上", "等隊友也講完，就會看到兩座橋。<br>接下來要互相挑戰。",
        el("div.tray", stoneTray(slots.length, slots.length + 1))));
      return;
    }
    const field = (kind, key, placeholder) => {
      const store = kind === "line" ? v.lines : v.extra;
      const input = el("input", { value: store[key] || "", placeholder, maxLength: 120 });
      input.addEventListener("input", () => { store[key] = input.value; d.set(v); });
      input.addEventListener("paste", () => { v.pasted[kind + ":" + key] = true; d.set(v); });
      return input;
    };
    function stoneTray(have, total) {
      return [el("span", "橋："), ...Array.from({ length: total }, (_, i) =>
        el("span.pebble" + (i === total - 1 ? ".key" : "") + (i < have ? "" : ".empty"))), el("span", ` ${have} / ${total}`)];
    }
    const total = slots.length + 1;
    const cards = slots.map((s, i) => ({
      key: s.key, icon: "🪨", kicker: `石頭 ${i + 1} / ${slots.length}`,
      title: s.name ? `用自己的話講<br><b>「${ui.esc(s.name)}」</b>` : `${expert ? "自由講解" : "講解"}：<b>${ui.esc(s.prompt)}</b>`,
      hint: "不看資料。一句話，像講給朋友聽。" + (expert ? `（熟練：共 ${pts.length} 條重點，揭曉時抽查 2 條）` : ""),
      body: () => {
        const main = field("line", s.key, "例如：地球的自轉軸是傾斜的。");
        const nodes = [main, APP.cards.meter(main, 80), APP.cards.starters(EXPLAIN_STARTERS, main)];
        if (v.extra[s.key] !== undefined) {
          const ex = field("extra", s.key, "再補一句（例如舉個例子），可以留空");
          nodes.push(el("label", "再補一句"), ex, APP.cards.meter(ex, 80));
        } else nodes.push(el("span.addline", { onclick: () => { v.extra[s.key] = ""; d.set(v); node.refresh(); } }, "＋ 再補一句（舉例或說明原因）"));
        if (s.point_id) {
          const used = v.hints[s.point_id];
          const hb = button(used ? "🗼 已點燈" : `🗼 燈塔提示（剩 ${st.hints_left}）`, () => { pendingHint = s.point_id; send("USE_HINT", { concept_id: cid, point_id: s.point_id }); }, "small");
          hb.disabled = !!used || st.hints_left <= 0;
          nodes.push(el("div.row", { style: { marginTop: "4px" } }, [hb, el("span.muted", "不扣分，但這個重點最多拿 2 分")]));
          if (used) nodes.push(el("div.item.static", "🗼 " + used));
        }
        nodes.push(el("div.tray", { style: { marginTop: "6px" } }, stoneTray(filledCount(), total)));
        return nodes;
      },
      ready: () => (lineOf(s.key).length > 80 || extraOf(s.key).length > 80 ? "一句最多 80 字，太長就拆成兩句。" : true),
      filled: () => !!lineOf(s.key),
      nextText: () => (lineOf(s.key) ? "放上橋 ▶" : "跳過這張 ▶"),
      summary: () => [lineOf(s.key), extraOf(s.key)].filter(Boolean).map(ui.esc).join("<br>"),
    }));
    const names = pts.filter(p => p.name).map(p => p.name);
    cards.push({
      key: "chain", icon: "🔑", tone: "gold", kicker: "拱心石", title: "用<b>因為……所以……</b>把重點串起來",
      hint: "拱心石是橋中間最重要的那塊：說明重點之間的因果。點下面的詞可以直接放進句子。",
      body: () => {
        const input = el("input", { value: v.chain, placeholder: "因為……，所以……", maxLength: 160 });
        input.addEventListener("input", () => { v.chain = input.value; d.set(v); });
        return [input, APP.cards.meter(input, 120, 8),
          APP.cards.starters(["因為", "，所以", "，因此", "，於是", "，結果"], input),
          names.length ? el("label", "重點詞") : null,
          names.length ? el("div.starters", names.map(n => el("span.starter.name", { onmousedown: e => e.preventDefault(), onclick: () => APP.cards.insertAtCursor(n, input) }, n))) : null,
          el("div.tray", { style: { marginTop: "6px" } }, stoneTray(filledCount(), total))];
      },
      ready: () => (v.chain.trim() ? true : "拱心石不能空白：用「因為……所以……」寫一句。"),
      filled: () => !!v.chain.trim(),
      nextText: () => "嵌上拱心石 ▶",
      summary: () => ui.esc(v.chain.trim()),
    });
    const node = APP.deck({
      state: v.deck, cards,
      review: { title: "攤開你的橋", sub: "點任一張可以回去改。送出後就不能再改。" },
      submit: { text: "🪨 把石頭鋪上橋", onclick: async () => {
        const stonesOut = [], pasted = [];
        slots.forEach(s => [["line", lineOf(s.key)], ["extra", extraOf(s.key)]].forEach(([kind, text]) => {
          if (!text) return;
          if (v.pasted[kind + ":" + s.key]) pasted.push(stonesOut.length);
          stonesOut.push({ kind: "text", text });
        }));
        if (!stonesOut.length) { ui.toast("至少要寫一塊石頭。", "error"); return false; }
        return send("SUBMIT_STONES", { concept_id: cid, stones: stonesOut, chain: v.chain.trim(), input: { pasted_stones: pasted } }, "🪨 講解已送出，石頭正在運往橋上……");
      } },
      onAdvance: c => {
        if (!c.filled() || previewKeys.has(c.key)) { paintPreview(); return 0; }
        stageDrop(DROP_MS);                       // 卡片讓開，看石頭落到橋上
        paintPreview(new Set([c.key]));
        status(c.key === "chain" ? "🔑 拱心石嵌上橋了！" : "🪨 一塊石頭放上橋了！");
        return DROP_MS - 200;
      },
    });
    function previewList() {
      const list = slots.filter(s => lineOf(s.key)).map(s => ({ key: s.key, chain: false }));
      if (v.chain.trim()) list.push({ key: "chain", chain: true });
      return list;
    }
    function paintPreview(dropKeys) { showPreview(previewList(), dropKeys); }
    paintPreview();
    deckShell("講：把概念講成一座橋", "一張卡一塊石頭。寫完的石頭會鋪上你們的橋。", node);
  }

  // ----- 問：選石頭 → 抽問題卡 → 寫問題 → 要不要插紅旗 → 攤開送出；送出後一張一張回答對方的問題
  const QCARDS = [
    { k: "explain", name: "說明", icon: "💬", desc: "請對方把這句講清楚", tpl: t => `「${t}」是什麼意思？可以講得更清楚嗎？` },
    { k: "why", name: "為什麼", icon: "❓", desc: "問背後的原因（深層問題，答得好 +2）", tpl: t => `為什麼「${t}」會成立？` },
    { k: "example", name: "舉例", icon: "🔎", desc: "請對方舉一個例子", tpl: t => `可以舉一個例子說明「${t}」嗎？` },
  ];
  const clip = (t, n = 18) => (t.length > n ? t.slice(0, n) + "…" : t);
  function challengePanel() {
    const { el, button } = ui;
    const st = S(), cid = st.concept_id, done = !!st.challenged;
    const d = draft("challenge", { card: null, text: "", answers: {}, deck: {}, answerDeck: {}, flagWanted: null });
    const v = d.get();
    const stoneText = id => { const o = stones.get(id); return o ? o.userData.stone.text : id; };
    const mine = new Set(stoneList(myTeam()).map(s => s.stone_id));
    const incoming = Object.values(st.questions || {}).filter(x => mine.has(x.target_stone_id));
    const outgoing = Object.values(st.questions || {}).filter(x => !mine.has(x.target_stone_id));
    const oppStones = stoneList(oppTeam());
    const stoneChips = (kind, current) => el("div.choices", oppStones.map(s => el("div.choice" + (current === s.stone_id ? ".sel" : ""), {
      onclick: () => { if (kind === "flag") selected.flag = selected.flag === s.stone_id ? null : s.stone_id; else selected.opp = s.stone_id; refreshStoneGlow(); placeMyFlag(); node && node.refresh(); },
    }, [el("span", s.chain ? "🔑" : "🪨"), el("div.ctext", s.text)])));
    let node = null;

    if (done) {
      // 回答對方的問題：一題一張卡
      const open = incoming.filter(x => !x.answer);
      const answered = incoming.filter(x => x.answer);
      const extra = el("div.sidecard", [
        answered.length ? el("label", `已回答 ${answered.length} 題`) : null,
        ...answered.map(x => el("div.item.static", { html: `${ui.esc(x.text)}<br><b>答</b>：${ui.esc(x.answer)}` })),
        outgoing.length ? el("label", "我們問的問題") : null,
        ...outgoing.map(x => el("div.item.static", { html: `${ui.esc(x.text)}${x.answer ? `<br><b>回答</b>：${ui.esc(x.answer)}` : "<br><span class='muted'>等待回答…</span>"}` })),
      ]);
      if (!open.length) {
        deckShell("問：挑戰對方", null, doneCard("⚔", incoming.length ? "對方的問題都回答完了" : "挑戰已送出", "等大家完成挑戰與回答，就會揭曉。", extra));
        renderChat();
        return;
      }
      const cards = open.map((x, i) => {
        const card = QCARDS.find(c => c.k === x.card) || QCARDS[0];
        return {
          key: x.question_id, icon: "🍾", kicker: `漂流瓶 ${i + 1} / ${open.length}・${card.name}${x.card === "why" ? "★" : ""}`,
          title: ui.esc(x.text), hint: `問的是你們的這句：「${ui.esc(stoneText(x.target_stone_id))}」`,
          body: () => {
            const input = el("input", { value: v.answers[x.question_id] || "", placeholder: "用一兩句回答", maxLength: 160 });
            input.addEventListener("input", () => { v.answers[x.question_id] = input.value; d.set(v); });
            const send1 = button("回答 ▶", async () => {
              const text = input.value.trim();
              if (!text) { ui.toast("先寫下回答。", "error"); return; }
              send1.disabled = true;
              if (!(await send("ANSWER", { question_id: x.question_id, text }, "已回答。"))) send1.disabled = false;
            }, "wide");
            return [input, APP.cards.meter(input, 80, 4),
              APP.cards.starters(x.card === "why" ? ["因為", "原因是", "這是因為"] : x.card === "example" ? ["舉例來說，", "像是", "比如"] : ["意思是", "也就是說，", "簡單說，"], input),
              el("div", { style: { height: "4px" } }), send1];
          },
          noNext: true,
        };
      });
      node = APP.deck({ state: v.answerDeck, cards, review: null });
      deckShell("問：回答對方的問題", "對方丟來了漂流瓶。一題一張，回答完就換下一題。", el("div", [node, extra]));
      renderChat();
      return;
    }

    selected.pick = (v.deck.i || 0) === 3 ? "flag" : "question";
    const tgt = () => (selected.opp ? stoneText(selected.opp) : null);
    const qc = () => QCARDS.find(c => c.k === v.card);
    const cards = [{
      key: "target", icon: "🎯", kicker: "第 1 步", title: "挑一塊對方的石頭",
      hint: "在 3D 橋上點對方的石頭，或直接點下面的句子。挑你覺得最可疑、最想追問的那句。",
      body: () => { selected.pick = "question"; return [stoneChips("question", selected.opp)]; },
      ready: () => (selected.opp ? true : "先挑一塊對方的石頭。"),
      filled: () => !!selected.opp,
      summary: () => (tgt() ? "🎯 " + ui.esc(tgt()) : ""),
    }, {
      key: "card", icon: "🃏", kicker: "第 2 步", title: "抽一張問題卡",
      hint: () => (selected.opp ? `你要問：「${ui.esc(clip(tgt(), 30))}」` : ""),
      body: () => [el("div.choices", QCARDS.map(c => el("div.choice" + (v.card === c.k ? ".sel" : ""), {
        onclick: () => {
          const target = tgt(), old = qc();
          const prevTpl = old && target ? old.tpl(clip(target)) : null;
          v.card = c.k;
          if (target && (!v.text.trim() || v.text === prevTpl)) v.text = c.tpl(clip(target));
          d.set(v); node.refresh(); setTimeout(() => node.go(2, 1), 260);
        },
      }, [el("span.cardicon", c.icon), el("div.ctext", [el("b", c.name + (c.k === "why" ? " ★" : "")), el("small", c.desc)])])))],
      ready: () => (v.card ? true : "選一張問題卡。"),
      filled: () => !!v.card,
      summary: () => (qc() ? qc().icon + " " + qc().name : ""),
    }, {
      key: "text", icon: "✍️", kicker: "第 3 步", title: "把問題寫清楚",
      hint: "已經幫你起了個頭，改成你自己的話。至少 8 個字。",
      body: () => {
        if (!v.text.trim() && qc() && tgt()) { v.text = qc().tpl(clip(tgt())); d.set(v); }
        const input = el("input", { value: v.text, placeholder: "問題（至少 8 個字）", maxLength: 120 });
        input.addEventListener("input", () => { v.text = input.value; d.set(v); });
        return [input, APP.cards.meter(input, 60, 8), APP.cards.starters(["為什麼", "如果……會怎樣？", "這和……有什麼不同？", "可以舉例嗎？"], input)];
      },
      ready: () => (v.text.trim().length >= 8 ? true : "問題至少要 8 個字。"),
      filled: () => v.text.trim().length >= 8,
      summary: () => ui.esc(v.text.trim()),
    }, {
      key: "flag", icon: "🚩", kicker: "第 4 步（可以不插）", title: "要插一面紅旗嗎？",
      hint: "覺得對方哪句是錯的就插旗：插中 +2，插在對的句子 −1，不插不扣。揭曉前對方看不到。",
      body: () => {
        selected.pick = "flag";
        return [el("div.choices", [el("div.choice" + (!selected.flag ? ".sel" : ""), { onclick: () => { selected.flag = null; refreshStoneGlow(); placeMyFlag(); node.refresh(); } },
          [el("span", "🏳"), el("div.ctext", [el("b", "不插"), el("small", "沒有把握就不插")])])]),
          el("label", "或插在這一句（也可以點 3D 橋上的石頭）"), stoneChips("flag", selected.flag)];
      },
      filled: () => true,
      summary: () => (selected.flag ? "🚩 " + ui.esc(stoneText(selected.flag)) : "🏳 不插"),
    }];
    node = APP.deck({
      state: v.deck, cards,
      onMove: () => { selected.pick = v.deck.i === 3 ? "flag" : "question"; refreshStoneGlow(); },
      review: { title: "確認挑戰", sub: incoming.length ? `對方已經問了你們 ${incoming.length} 題，送出挑戰後就可以回答。` : "點任一張卡可以改。挑戰只能送一次。" },
      submit: { text: "⚔ 送出挑戰", onclick: () => send("CHALLENGE", { concept_id: cid, target_stone_id: selected.opp, card: v.card, text: v.text.trim(), flag_stone_id: selected.flag || null },
        selected.flag ? "挑戰已送出，紅旗已插下（揭曉前對方看不到）。" : "挑戰已送出。") },
    });
    deckShell("問：挑戰對方", "問一題，可以插一面紅旗；送出後回答對方的問題。", node);
    renderChat();
  }

  function renderChat() {
    const { el, button } = ui;
    const st = S();
    if (!refs.chat) {
      const input = el("input", { placeholder: "說點什麼（Enter 送出）", maxLength: 200 });
      const sendChat = async () => { const text = input.value.trim(); if (!text) return; if (await send("CHAT", { text })) input.value = ""; };
      input.addEventListener("keydown", e => { if (e.key === "Enter") sendChat(); });
      refs.chatLog = el("div.chat");
      refs.chat = ui.mount(el("div.scroll.fade-in", { style: { left: "18px", bottom: "80px", width: "min(340px, 36vw)" } }, [
        el("div.row.between", [el("h3", { style: { margin: 0 } }, "💬 聊天")]), refs.chatLog, el("div.row", [input, button("送出", sendChat, "small")]),
      ]));
    }
    refs.chatLog.innerHTML = "";
    (st.chat || []).forEach(c => refs.chatLog.appendChild(el("div", { html: `<b>${ui.esc(c.from)}</b>：${ui.esc(c.text)}` })));
    refs.chatLog.scrollTop = 1e6;
  }

  // ----- 拆（對照模式自評）：先讀答案卡，再一句一張卡：對應哪個重點、對不對；可以質疑對方一句
  const MARK_CHOICES = [
    { k: "ok", icon: "✔", name: "正確", desc: "和答案卡說的一樣" },
    { k: "partial", icon: "◐", name: "不完整", desc: "方向對，但少了關鍵" },
    { k: "wrong", icon: "✖", name: "錯誤", desc: "和答案卡矛盾" },
    { k: "irrelevant", icon: "…", name: "無關", desc: "沒有講到任何重點" },
  ];
  function markPanel() {
    const { el, button } = ui;
    const st = S(), cid = st.concept_id, card = st.answer_card || { points: [] };
    const d = draft("mark", { marks: {}, deck: {}, sent: false, disputed: null });
    const v = d.get();
    const mine = stoneList(myTeam()).filter(s => s.author === me());
    if (v.sent || (st.submitted_steps || []).includes("MARK")) {
      deckShell("拆：對照答案卡", null, doneCard("🔍", "自評已送出", "等大家都對照完，就會揭曉。對方也可能質疑你的標記。"));
      renderChat();
      return;
    }
    mine.forEach(s => { if (!v.marks[s.stone_id]) v.marks[s.stone_id] = { point_id: s.chain ? null : undefined, verdict: null }; });
    let node = null;
    const cards = [{
      key: "answer", icon: "📜", kicker: "先讀答案卡", title: "答案卡",
      hint: "對照模式：AI 沒有參與。讀完再一句一句誠實標記。",
      body: () => [el("div.list", card.points.map(p => el("div.item.static", { html: `<b>${ui.esc(p.name)}</b><br>${ui.esc(p.content)}` })))],
      filled: () => true, summary: () => `${card.points.length} 條重點`,
    }];
    mine.forEach((s, i) => {
      const m = v.marks[s.stone_id];
      cards.push({
        key: s.stone_id, icon: s.chain ? "🔑" : "🪨", kicker: `我的石頭 ${i + 1} / ${mine.length}`, title: ui.esc(s.text),
        hint: s.chain ? "這是拱心石（因果鏈句），直接判斷對不對。" : "先選它講的是哪個重點，再判斷對不對。",
        body: () => [
          s.chain ? null : el("label", "講的是哪個重點？"),
          s.chain ? null : el("div.starters", [...card.points.map(p => el("span.starter" + (m.point_id === p.point_id ? ".name" : ""), {
            onclick: () => { m.point_id = p.point_id; d.set(v); node.refresh(); } }, p.name)),
            el("span.starter" + (m.point_id === null ? ".name" : ""), { onclick: () => { m.point_id = null; d.set(v); node.refresh(); } }, "都不是")]),
          el("label", "對不對？"),
          el("div.choices.grid2", MARK_CHOICES.map(c => el("div.choice" + (m.verdict === c.k ? ".sel" : ""), {
            onclick: () => {
              m.verdict = c.k; if (m.point_id === undefined) m.point_id = null; d.set(v); node.refresh();
              setTimeout(() => node.go(i + 2, 1), 260);
            },
          }, [el("span.tag.v-" + c.k, c.icon), el("div.ctext", [el("b", c.name), el("small", c.desc)])]))),
        ],
        ready: () => (!m.verdict ? "選一個判定。" : !s.chain && m.point_id === undefined ? "選它對應的重點（或「都不是」）。" : true),
        filled: () => !!m.verdict,
        summary: () => (m.verdict ? `<span class="tag v-${m.verdict}">${VERDICT_NAMES[m.verdict]}</span> ${ui.esc(clip(s.text, 24))}` : ""),
      });
    });
    const oppStones = stoneList(oppTeam());
    cards.push({
      key: "dispute", icon: "⚖️", kicker: "可以跳過", title: "要質疑對方的哪一句嗎？",
      hint: "覺得對方自評太寬鬆，可以質疑一句（點下面的句子或 3D 橋上的石頭）。",
      body: () => [el("div.choices", oppStones.map(s => el("div.choice" + (v.disputed === s.stone_id ? ".sel" : ""), {
        onclick: async () => {
          if (v.disputed) return;
          if (await send("DISPUTE", { stone_id: s.stone_id }, "已送出質疑。")) { v.disputed = s.stone_id; d.set(v); node.refresh(); }
        },
      }, [el("span", v.disputed === s.stone_id ? "⚖️" : s.chain ? "🔑" : "🪨"), el("div.ctext", s.text)])))],
      filled: () => true,
      summary: () => (v.disputed ? "⚖️ 已質疑一句" : "不質疑"),
    });
    node = APP.deck({
      state: v.deck, cards,
      review: { title: "確認自評", sub: "點任一張卡可以改。" },
      submit: { text: "🔍 送出自評", onclick: async () => {
        const ok = await send("SELF_MARK", { concept_id: cid, marks: mine.map(s => ({ stone_id: s.stone_id, point_id: v.marks[s.stone_id].point_id ?? null, verdict: v.marks[s.stone_id].verdict })) }, "自評已送出。");
        if (ok) { v.sent = true; d.set(v); markPanel(); }
        return ok;
      } },
    });
    deckShell("拆：對照答案卡", "一句一張卡，誠實標記；對方可以質疑。", node);
    renderChat();
  }

  /** 待修項目對應到我們橋上的哪一塊石頭（依揭曉時的重點，因果鏈句找拱心石）。 */
  function repairStone(item) {
    const vm = verdictMap(), team = myTeam();
    const mine = displayList(team).filter(s => !(vm[s.stone_id] && vm[s.stone_id].verdict === "ok"));
    const hit = item.chain ? mine.find(s => s.chain) : mine.find(s => vm[s.stone_id] && vm[s.stone_id].point_id === item.point_id);
    const pick = hit || mine.find(s => s.author === me()) || null;
    return pick ? stones.get(pick.stone_id) : null;
  }

  // ----- 修：每塊裂開的石頭一張卡；正面是原句，翻面後重新講對
  function repairPanel() {
    const { el, button } = ui;
    const st = S(), todo = st.repair_todo || { items: [] };
    const d = draft("repair", { items: {}, flipped: {}, deck: {}, sent: false, dropped: {} });
    const v = d.get();
    v.dropped = v.dropped || {};
    const key = it => (it.chain ? "chain" : it.point_id);
    const itemOf = it => (v.items[key(it)] = v.items[key(it)] || { text: "", why: "" });
    if (v.sent || (st.submitted_steps || []).includes("REPAIR")) {
      deckShell("修：把裂開的石頭補好", null, doneCard("🔧", "修好的石頭送出去了", "等大家修完就會結算，修好的石頭會重新亮起來。"));
      return;
    }
    if (!todo.items.length) {
      deckShell("修：把裂開的石頭補好", null, doneCard("✨", "沒有裂開的石頭", "這一輪你講的都對，等其他人修完。"));
      return;
    }
    const cards = todo.items.map((it, i) => {
      const r = itemOf(it), k = key(it);
      return {
        key: k, icon: it.chain ? "🔑" : "🧱", tone: "crack", kicker: `裂開的石頭 ${i + 1} / ${todo.items.length}`,
        title: it.chain ? "因果鏈句（拱心石）" : `<b>${ui.esc(pointName(it.point_id))}</b>`,
        hint: it.original ? "這塊石頭裂開了。先想想哪裡不對，再翻面重講。" : "這個重點漏講了，翻面把它補上。",
        body: () => {
          const flipped = !!v.flipped[k];
          const text = el("input", { value: r.text, placeholder: "不看資料，重新講對", maxLength: 120 });
          text.addEventListener("input", () => { r.text = text.value; d.set(v); });
          const why = it.needs_why ? el("input", { value: r.why, placeholder: "原本的說法錯在哪裡", maxLength: 120 }) : null;
          if (why) why.addEventListener("input", () => { r.why = why.value; d.set(v); });
          const front = el("div.flipface.front", [
            el("div.kicker", it.original ? "原本的說法" : "漏掉的重點"),
            el("div.cracked", it.original || "（這個重點沒有講到）"),
            it.needs_why ? el("div", { style: { marginTop: "6px" } }, [el("span.tag.v-wrong", "要說為什麼錯")]) : null,
            el("div", { style: { height: "8px" } }),
            button("↻ 翻面修好", () => { v.flipped[k] = true; d.set(v); flipBox.classList.add("on"); setTimeout(() => text.focus(), 450); }, "small"),
          ]);
          const back = el("div.flipface.back", [
            el("label", "重新講對"), text, APP.cards.meter(text, 80),
            APP.cards.starters(["其實", "正確來說，", "也就是說，", "舉例來說，"], text),
            why ? el("label", "原本為什麼錯") : null, why,
            why ? APP.cards.starters(["原本的說法錯在", "它把……和……搞混了", "其實不是……而是……"], why) : null,
            el("span.addline", { onclick: () => { v.flipped[k] = false; d.set(v); flipBox.classList.remove("on"); } }, "↺ 翻回去看原句"),
          ]);
          const flipBox = el("div.flip" + (flipped ? ".on" : ""), [el("div.flipinner", [front, back])]);
          return [flipBox];
        },
        ready: () => (r.text.trim().length > 80 ? "一句最多 80 字。" : it.needs_why && r.text.trim() && !r.why.trim() ? "講錯的要說為什麼錯。" : true),
        filled: () => !!r.text.trim(),
        nextText: () => (r.text.trim() ? "修好了 ▶" : v.flipped[k] ? "先跳過 ▶" : "先跳過 ▶"),
        summary: () => (r.text.trim() ? "✏️ " + ui.esc(r.text.trim()) + (r.why.trim() ? `<br><span class="muted">錯在：${ui.esc(r.why.trim())}</span>` : "") : ""),
      };
    });
    const node = APP.deck({
      state: v.deck, cards,
      review: { title: "檢查修好的石頭", sub: "空白的卡不會送出。點任一張可以回去改。" },
      submit: { text: "🔧 送出修復", onclick: async () => {
        const ok = await send("REPAIR", {
          items: todo.items.filter(it => itemOf(it).text.trim()).map(it => ({ point_id: it.point_id, chain: it.chain, text: itemOf(it).text.trim(),
            why_wrong: it.needs_why ? itemOf(it).why.trim() : null })),
        }, "修復已送出。");
        if (ok) { v.sent = true; d.set(v); repairPanel(); }
        return ok;
      } },
      onAdvance: (c, i) => {
        if (!c.filled() || v.dropped[c.key]) return 0;
        const obj = repairStone(todo.items[i]);
        if (!obj) return 0;
        v.dropped[c.key] = true; d.set(v);
        stageDrop(DROP_MS);
        obj.userData.target = obj.userData.target || obj.position.clone();
        obj.position.y += 7;
        obj.userData.drop = { born: performance.now() + 280, burst: true, color: 0xffd27a,
          after: s => { s.userData.setGlow(1.2); s.userData.pulse = performance.now(); } };
        status("✨ 修好的石頭重新嵌回橋上！");
        return DROP_MS - 200;
      },
    });
    deckShell("修：把裂開的石頭補好", "不看資料，重講錯的和漏的；講錯的要說為什麼錯。", node);
  }

  // ----- 結算
  function learningLines() {
    const lu = S().learning_update, luLines = [];
    if (!lu) return luLines;
    (lu.new_badges || []).forEach(b => luLines.push(`🏅 新獎章：${b.name}（${TIERS[b.tier] || b.tier}）`));
    (lu.xp_awarded || []).forEach(a => luLines.push(`複習加給 +${a.amount}`));
    if (lu.lesson_added) luLines.push(`錯題本新增 ${lu.lesson_added} 筆，第 1 天與第 7 天會出現在每日一橋。`);
    (lu.stage_changes || []).forEach(c => luLines.push(`章節 ${c.chapter_id}：${STAGE_NAMES[c.from] || c.from} → ${STAGE_NAMES[c.to] || c.to}`));
    return luLines;
  }

  function soloSummary() {
    const { el, button } = ui;
    const st = S(), sc = st.score || {};
    if (refs.panel) refs.panel.remove();
    APP.world.setViewShift(0);
    const lines = learningLines();
    const fibRounds = Object.values(st.fib_results || {}).sort((a, b) => a.round - b.round);
    const body = mode() === "fib" ? [
      el("h3", { style: { textAlign: "center", fontSize: "26px" } }, "真假大考驗結束！"),
      el("div.row.between", [el("b", "選中真的"), el("span", `${sc.truth_hits ?? 0} / ${sc.rounds ?? 0} 輪`)]),
      el("div.row.between", [el("b", "騙到"), el("span", `${sc.fooled ?? 0} 人次`)]),
      el("div.row.between", [el("b", "分數"), el("b", String(sc.xp ?? 0))]),
      el("label", "每一輪的正確說法"),
      ...fibRounds.map(res => el("div.item.static", { html: `${res.my_vote === res.truth_option_id ? "🎯" : "・"} ${ui.esc(res.correction.name)}：${ui.esc(res.correction.content)}` })),
    ] : mode() === "hunt" ? [
      el("h3", { style: { textAlign: "center", fontSize: "26px" } }, "冒牌句抓完了！"),
      el("div.row.between", [el("b", "命中"), el("span", `${sc.hits ?? 0}（共 ${sc.rounds ?? 0} 輪）`)]),
      el("div.row.between", [el("b", "分數"), el("b", String(sc.xp ?? 0))]),
      el("label", "每一輪"),
      ...Object.values(st.hunt_results || {}).sort((a, b) => a.round - b.round).map(res => el("div.item.static", { html:
        `第 ${res.round} 輪　<b>${res.points >= 0 ? "+" : ""}${res.points}</b>` + (res.corrections || []).filter(c => c.correct).map(c => `<br>✏️ ${ui.esc(c.correct)}`).join("") })),
    ] : [
      el("h3", { style: { textAlign: "center", fontSize: "26px" } }, "今天的橋完成了！"),
      refs.grid = el("div", { style: { textAlign: "center", fontSize: "34px", letterSpacing: "4px" } }, sc.grid || ""),
      el("div.row.between", [el("b", "分數"), el("b", String(sc.xp ?? 0))]),
      button("📋 複製成績（不洩漏答案）", () => { try { navigator.clipboard.writeText(`拱心群島 每日一橋 ${sc.grid || ""}`); ui.toast("已複製。"); } catch (e) { ui.toast("無法複製。", "error"); } }, "small ghost"),
    ];
    refs.panel = ui.mount(el("div.scroll.fade-in", { style: { left: "50%", top: "50%", transform: "translate(-50%, -50%)", width: "min(480px, 92vw)", maxHeight: "82vh", overflowY: "auto" } }, [
      ...body,
      lines.length ? el("label", "學習紀錄") : null,
      lines.length ? el("div.item.static", { html: lines.map(ui.esc).join("<br>") }) : null,
      el("div", { style: { height: "10px" } }), button("⚓ 回到港口", () => APP.api.leaveRoom(), "wide"),
    ]));
  }

  function summaryPanel() {
    const { el, button } = ui;
    const st = S(), sc = st.score || {};
    if (!isBridge()) { soloSummary(); return; }
    if (refs.panel) refs.panel.remove();
    APP.world.setViewShift(0);
    showPreview([]);
    if (refs.corrections) { refs.corrections.remove(); refs.corrections = null; }
    const pct = sc.max ? Math.round((sc.brightness / sc.max) * 100) : 0;
    const sums = new Map();   // 同一種來源合併，原因碼翻成白話
    (sc.xp_items || []).forEach(i => sums.set(i.reason, (sums.get(i.reason) || 0) + i.amount));
    const items = [...sums].map(([reason, amount]) => el("div.row.between", [el("span", (APP.REASON_NAMES || {})[reason] || reason),
      el("b", (amount > 0 ? "+" : "") + amount)]));
    const luLines = learningLines();
    // 「回」：把這一場講錯的句子做成翻牌卡，正面是原句、背面是正確說法
    const learned = [];
    if (lastResult && lastResult.reveal) lastResult.reveal.verdicts.filter(v => v.correction && v.team === lastResult.team)
      .forEach(v => learned.push({ front: lastResult.text[v.stone_id] || "", back: v.correction, verdict: v.verdict }));
    (st.answer_card ? st.answer_card.points || [] : []).forEach(p => { if (learned.length < 6 && p.content) learned.push({ front: p.name, back: p.content, verdict: "ok" }); });
    const d = draft("summary", { deck: {}, flipped: {} });
    const v = d.get();
    const home = button("⚓ 回到港口", () => APP.api.leaveRoom(), "wide");
    const cards = [{
      key: "stars", icon: "🌟", tone: "gold", kicker: "這一場", title: "群島點亮了！",
      body: () => {
        const n = sc.stars || 0;
        const bar = el("i", { style: { width: "0%" } });
        setTimeout(() => { bar.style.width = pct + "%"; }, 150);
        return [el("div.bigstars", [0, 1, 2].map(i => el("span", { style: { animationDelay: (300 + i * 350) + "ms" } }, i < n ? "★" : "☆"))),
          el("div.row.between", [el("b", "全場亮度"), el("span", `${Math.round(sc.brightness || 0)} / ${sc.max || 0}`)]), el("div.bar", [bar])];
      },
    }, {
      key: "xp", icon: "🪙", kicker: "只有你看得到", title: `我的分數：<b>${sc.xp ?? 0}</b>`,
      hint: "押得準、講得對、問得好、修得好都會加分。",
      body: () => [el("div.item.static", items.length ? items : [el("span.muted", "這一場沒有分數明細。")])],
    }];
    if (learned.length) cards.push({
      key: "learned", icon: "🃏", kicker: "回顧", title: "今天學到的",
      hint: "點卡片翻面：正面是題目或你原本的說法，背面是正確說法。",
      body: () => [el("div.fan", learned.map((c, i) => {
        const box = el("div.flip" + (v.flipped[i] ? ".on" : ""), { style: { cursor: "pointer" }, onclick: () => { v.flipped[i] = !v.flipped[i]; d.set(v); box.classList.toggle("on"); } }, [
          el("div.flipinner", [
            el("div.flipface.front", [el("div.kicker", c.verdict === "ok" ? "重點" : "原本說"), el("div", c.front)]),
            el("div.flipface.back", [el("div.kicker", "正確說法"), el("div", c.back)]),
          ])]);
        return box;
      }))],
    });
    cards.push({
      key: "record", icon: "📖", kicker: "學習紀錄", title: luLines.length ? "記下來了" : "下次見",
      hint: luLines.length ? "錯的地方會進錯題本，之後在每日一橋複習。" : "這一場的紀錄已經存好。",
      body: () => [luLines.length ? el("div.item.static", { html: luLines.map(ui.esc).join("<br>") }) : null, el("div", { style: { height: "6px" } }), home],
    });
    const node = APP.deck({ state: v.deck, cards, review: null });
    refs.panel = ui.mount(el("div.deckpanel.fade-in", [el("div.decktitle", "🏝 結算"), node]));
    if (!celebration) celebrate(sc.stars || 0);
  }

  function celebrate(stars) {
    celebration = new THREE.Group();
    APP.world.scene.add(celebration);
    for (let i = 0; i < stars; i++) {
      const s = F.createGlow(0xffe08a, 3.2, 0.95);
      const x = (i - (stars - 1) / 2) * 3.2, born = performance.now() + i * 600;
      s.position.set(x, 3, -2);
      s.userData.update = () => { const k = Math.min(1, Math.max(0, (performance.now() - born) / 1800)); s.position.y = 3 + k * 8; s.material.opacity = k > 0 ? 0.95 : 0; };
      celebration.add(s);
    }
    stones.forEach(s => s.userData.setGlow && s.userData.setGlow(1));
  }

  function snapshotResult() {
    const text = {};
    ["A", "B"].forEach(team => stoneList(team).forEach(s => { text[s.stone_id] = s.text; }));
    lastResult = { concept, title: conceptTitle(), reveal: S().reveal, text, team: myTeam(), shown: false };
  }

  /** 更正卡：最近一次揭曉的錯句與不完整的句子（換到下一個概念後仍保留上一個概念的結果）。 */
  function showCorrections() {
    const { el, button } = ui;
    const src = lastResult;
    if (!src || !src.reveal || refs.corrections || S().step === "SUMMARY") return;
    const lines = [];
    src.reveal.verdicts.filter(v => v.correction || v.verdict === "partial" || v.verdict === "wrong").forEach(v => {
      lines.push(el("div.item.static", { html: `<span class="tag v-${v.verdict}">${VERDICT_NAMES[v.verdict]}</span> ${v.team === src.team ? "我們" : "對方"}：「${ui.esc(src.text[v.stone_id] || v.stone_id)}」`
        + (v.correction ? `<br>✏️ 更正：${ui.esc(v.correction)}` : "") + (v.note ? `<br><span class="muted">${ui.esc(v.note)}</span>` : "") }));
    });
    if (!lines.length) return;
    src.shown = true;
    const close = button("收起", () => { refs.corrections.remove(); refs.corrections = null; }, "small ghost");
    const previous = src.concept !== concept;
    refs.corrections = ui.mount(el("div.scroll.fade-in", { style: { left: "18px", top: "70px", width: "min(360px, 36vw)", maxHeight: "calc(100vh - 170px)", overflowY: "auto" } }, [
      el("div.row.between", [el("h3", { style: { margin: 0 } }, previous ? `更正卡：${src.title}` : "更正卡"), close]),
      el("div.sub", (previous ? "上一個概念的揭曉結果。" : "") + "錯誤說法 → 正確說法。之後修復時不會再顯示。"), el("div.list", lines)]));
  }

  // ----- 抓冒牌句：（上一輪揭曉卡）→ 找出冒牌句 → 為什麼錯 → 揭曉
  function huntRevealCard(prev) {
    const { el } = ui;
    const res = prev.res, errors = new Set(res.error_sentence_ids || []);
    return {
      key: "reveal" + prev.round, icon: res.points > 0 ? "🎉" : "🎭", tone: res.points > 0 ? "gold" : "crack", kicker: `第 ${prev.round} 輪揭曉`,
      title: `${res.points >= 0 ? "+" : ""}${res.points} 分` + (!res.error_sentence_ids.length ? "・這段沒有冒牌句！" : ""),
      body: () => [
        el("div.list", (prev.sentences || []).map((s, i) => el("div.item.static.reveal-row", {
          style: { animationDelay: (i * 160) + "ms", ...(errors.has(s.sentence_id) ? { borderColor: "#c0392b", color: "#8e2318", fontWeight: 700 } : {}) },
        }, (errors.has(s.sentence_id) ? "🎭 冒牌：" : "✔ ") + s.text + ((prev.picked || []).includes(s.sentence_id) ? "　← 你點的" : "")))),
        ...(res.corrections || []).filter(c => c.correct).map(c => el("div.item.static", { style: { background: "#f2fbf4" } }, "✏️ 正確說法：" + c.correct)),
        res.correct_choice != null && (prev.choices || [])[res.correct_choice] ? el("div.muted", "原因：" + prev.choices[res.correct_choice]) : null,
      ],
      filled: () => true,
    };
  }
  function huntPanel() {
    const { el } = ui;
    const st = S(), r = st.hunt_round || {}, results = st.hunt_results || {};
    const prevRes = results[String((r.round || 1) - 1)] || results[(r.round || 1) - 1];
    const prevDraft = drafts["huntmemo|" + ((r.round || 1) - 1)];
    const memoKey = "huntmemo|" + r.round;
    if (!drafts[memoKey]) drafts[memoKey] = { picked: [], choice: null, text: "", deck: {}, sentences: r.sentences, choices: r.reason_choices };
    const v = drafts[memoKey];
    const d = { set: () => {} };
    const marked = r.marked_sentence_id, hard = r.difficulty === "hard", normal = r.difficulty === "normal";
    let node = null;
    const cards = [];
    if (prevRes && prevDraft) cards.push(huntRevealCard({ ...prevDraft, res: prevRes, round: r.round - 1 }));
    const help = { easy: "標紅的那句就是冒牌句。", normal: "有 1 句是冒牌的。點錯扣 1 分，不確定可以不點。",
                   hard: "可能有 0–2 句冒牌句。點錯扣分；沒有錯句時都不點反而加分。" }[r.difficulty] || "";
    cards.push({
      key: "find", icon: "🕵️", kicker: `第 ${r.round || 1} / ${r.total || 1} 輪・${DIFF_NAMES[r.difficulty] || ""}`, title: marked ? "這句是冒牌的" : "哪一句是冒牌的？", hint: help,
      body: () => [el("div.choices", (r.sentences || []).map(s => {
        const on = v.picked.includes(s.sentence_id) || s.sentence_id === marked;
        return el("div.choice" + (on ? ".sel" : ""), {
          style: s.sentence_id === marked ? { borderColor: "#c0392b" } : {},
          onclick: () => {
            if (marked) return;
            if (v.picked.includes(s.sentence_id)) v.picked = v.picked.filter(x => x !== s.sentence_id);
            else if (normal) v.picked = [s.sentence_id];
            else if (v.picked.length < 2) v.picked.push(s.sentence_id);
            d.set(v); node.refresh();
          },
        }, [el("span", on ? "🚩" : "📄"), el("div.ctext", s.text)]);
      }))],
      nextText: () => (hard ? "🔍 揭曉" : "下一步 ▶"),
      filled: () => !!(marked || v.picked.length),
    });
    if (!hard) cards.push({
      key: "why", icon: "❓", kicker: "說出為什麼", title: "它為什麼是錯的？",
      hint: normal ? "選一個原因，或自己寫。沒選冒牌句也可以直接揭曉。" : "選出正確的原因。",
      body: () => {
        const nodes = [el("div.choices", (r.reason_choices || []).map((text, i) => el("div.choice" + (v.choice === i ? ".sel" : ""), {
          onclick: () => { v.choice = v.choice === i ? null : i; d.set(v); node.refresh(); },
        }, [el("span", String.fromCharCode(65 + i)), el("div.ctext", text)])))];
        if (normal) {
          const input = el("input", { value: v.text, placeholder: "或自己寫為什麼錯", maxLength: 120 });
          input.addEventListener("input", () => { v.text = input.value; d.set(v); });
          nodes.push(el("label", "自己寫"), input, APP.cards.starters(["其實", "它把……搞錯了", "正確來說，"], input));
        }
        return nodes;
      },
      filled: () => v.choice != null || !!v.text.trim(),
    });
    node = APP.deck({
      state: v.deck, cards, review: null, noBack: false,
      finish: { text: "🔍 揭曉", onclick: () => send("HUNT", { round: r.round, sentence_ids: marked ? [] : v.picked,
        reason: v.choice != null || v.text.trim() ? { choice: v.choice, text: v.text.trim() || null } : null }) },
    });
    deckShell("🕵️ 抓冒牌句", "先找出冒牌句，再說出為什麼錯；送出後立刻揭曉。", node);
  }

  // ----- 每日一橋：一題一張卡；寫完翻面看答案，結果方塊落進方格
  function dailyPanel() {
    const { el, button } = ui;
    const st = S(), items = st.daily_items || [], results = st.daily_results || {}, checks = st.recall_checks || {};
    const d = draft("daily", { answers: {}, sent: {}, deck: {} });
    const v = d.get();
    const KIND = { lesson: ["🔁", "錯題再挑戰"], concept: ["📅", "到期複習"], practice: ["🌱", "練習"] };
    const grid = items.map(it => SQUARES[(results[it.item_id] || {}).verdict] || "⬜").join("");
    if (!items.length) { deckShell("📅 每日一橋", null, doneCard("🌤", "今天沒有題目", "今天沒有到期的複習，明天再來。")); return; }
    let node = null;
    const cards = items.map((it, i) => {
      const res = results[it.item_id], check = checks[it.item_id], sent = !!v.sent[it.item_id];
      const [icon, kind] = KIND[it.kind] || ["📝", it.kind];
      return {
        key: it.item_id, icon, kicker: `第 ${i + 1} / ${items.length} 題・${kind}`, title: ui.esc(it.prompt), tone: res ? (res.verdict === "ok" ? "gold" : res.verdict === "wrong" ? "crack" : null) : null,
        hint: res || check ? null : "不看資料，用 1–2 句講清楚。",
        body: () => {
          if (res) return [
            el("div", { style: { textAlign: "center", fontSize: "44px" } }, [el("span.pop", SQUARES[res.verdict] || "")]),
            el("div", { style: { textAlign: "center", fontWeight: 700 } }, `${VERDICT_NAMES[res.verdict] || res.verdict}　+${res.points}`),
            v.answers[it.item_id] ? el("div.item.static", "你寫的：" + v.answers[it.item_id]) : null,
            res.correction ? el("div.item.static", { style: { background: "#f2fbf4" } }, "✏️ " + res.correction) : null,
          ];
          if (check) return [
            el("div.flip.on", [el("div.flipinner", [
              el("div.flipface.front", [el("div.kicker", "你寫的"), el("div", v.answers[it.item_id] || "")]),
              el("div.flipface.back", [el("div.kicker", "答案卡：" + (check.name || "")), el("div", check.content), el("div.muted", check.source || "")]),
            ])]),
            el("label", "和答案卡比，你寫得怎麼樣？"),
            el("div.choices", ["ok", "partial", "wrong"].map(k => el("div.choice", { onclick: () => send("RECALL_MARK", { item_id: it.item_id, verdict: k }) },
              [el("span", SQUARES[k]), el("div.ctext", [el("b", VERDICT_NAMES[k]), el("small", { ok: "意思都對", partial: "對一半，漏了關鍵", wrong: "講錯或講不出來" }[k])])]))),
          ];
          if (sent) return [el("div.item.static", "你寫的：" + (v.answers[it.item_id] || "")), el("p.sub", "🌫 判定中……")];
          const area = el("textarea", { rows: 3, value: v.answers[it.item_id] || "", placeholder: "用自己的話講", maxLength: 160 });
          area.addEventListener("input", () => { v.answers[it.item_id] = area.value; d.set(v); });
          const go = button("📝 寫好了，翻面看答案", async () => {
            const text = area.value.trim();
            if (!text) { ui.toast("先寫一點，講不出來也可以寫「不知道」。", "error"); return; }
            go.disabled = true;
            if (await send("RECALL", { item_id: it.item_id, text }, "已送出。")) { v.sent[it.item_id] = true; d.set(v); dailyPanel(); } else go.disabled = false;
          }, "wide");
          return [area, APP.cards.meter(area, 160, 6), APP.cards.starters(["簡單說，", "因為", "所以", "舉例來說，"], area), go];
        },
        noNext: !res || i === items.length - 1, nextText: () => "下一題 ▶",
        ready: () => (res ? true : "先完成這一題。"),
        filled: () => !!res,
      };
    });
    node = APP.deck({ state: v.deck, cards, review: null });
    deckShell("📅 每日一橋", `<span style="font-size:20px;letter-spacing:3px">${grid}</span>`, node);
  }

  // ----- 真假大考驗：（上一輪揭曉卡）→ 題目卡 → 寫假說法；投票時選項像發牌一樣翻開
  function fibRevealCard(res) {
    const { el } = ui;
    const hit = res.my_vote === res.truth_option_id;
    return {
      key: "reveal" + res.round, icon: hit ? "🎯" : "🎭", tone: hit ? "gold" : null, kicker: `第 ${res.round} 輪揭曉`,
      title: `+${res.points} 分` + (hit ? "・你選中了真的！" : "") + (res.fooled ? `・騙到 ${res.fooled} 人` : ""),
      body: () => [
        el("div.choices", (res.options || []).map((o, i) => el("div.choice.dealt" + (o.is_truth ? ".sel" : ""), { style: { animationDelay: (i * 140) + "ms", cursor: "default" } }, [
          el("span", o.is_truth ? "✅" : "🎭"), el("div.ctext", [o.text, el("small", (o.option_id === res.my_vote ? "← 你的選擇　" : ""))]),
          el("b", "🪙".repeat(Math.min(o.votes, 6)) || "0 票")]))),
        el("div.item.static", { style: { background: "#f2fbf4" } }, [el("b", "正確說法："), res.correction.content, el("div.muted", res.correction.source || "")]),
      ],
      filled: () => true,
    };
  }

  function fibWritePanel() {
    const { el } = ui;
    const st = S(), r = st.fib_round || {}, sent = !!drafts["fibsent|" + r.round];
    const prev = (st.fib_results || {})[String((r.round || 1) - 1)];
    const d = draft("fib" + r.round, { text: "", deck: {} });
    const v = d.get();
    if (sent) { deckShell("🎭 真假大考驗", null, doneCard("🎭", "你的說法已經混進牌堆", "等其他人也寫好，就要開始找真的了。")); return; }
    const cards = [];
    if (prev) cards.push(fibRevealCard(prev));
    cards.push({
      key: "prompt", icon: "🎴", kicker: `第 ${r.round || 1} / ${r.total || 1} 輪`, title: ui.esc(r.prompt || ""),
      hint: "你的任務：寫一個<b>聽起來很對、其實是錯的</b>說法，混進真的答案裡騙別人。每騙到 1 人 +1；之後找出真的 +2。",
      body: () => [el("div.item.static", "💡 好的假說法：用對的詞、講錯的關係。例如把原因和結果顛倒，或把「主要」換成「唯一」。")],
      filled: () => true, nextText: () => "開始寫 ▶",
    }, {
      key: "write", icon: "✍️", kicker: "以假亂真", title: "寫你的假說法",
      hint: "4–80 字。太接近正確答案會被擋下。",
      body: () => {
        const area = el("textarea", { rows: 3, value: v.text, placeholder: "寫一個聽起來很對、其實錯的說法", maxLength: 80 });
        area.addEventListener("input", () => { v.text = area.value; d.set(v); });
        return [area, APP.cards.meter(area, 80, 4), APP.cards.starters(["其實主要是因為", "只有在……的時候", "剛好相反，", "一定會"], area)];
      },
      ready: () => (v.text.trim().length >= 4 ? true : "至少寫 4 個字。"),
    });
    const node = APP.deck({
      state: v.deck, cards, review: null,
      finish: { text: "🎭 混進牌堆", onclick: async () => {
        const ok = await send("FIB_WRITE", { round: r.round, text: v.text.trim() }, "已送出，等待其他人……");
        if (ok) { drafts["fibsent|" + r.round] = true; fibWritePanel(); }
        return ok;
      } },
    });
    deckShell("🎭 真假大考驗", "每一輪：寫假說法 → 混在一起 → 找出真的。", node);
  }

  function fibVotePanel() {
    const { el, button } = ui;
    const st = S(), r = st.fib_round || {}, opts = (st.fib_options || {}).options || [], voted = drafts["fibvote|" + r.round];
    const d = draft("fibvote" + r.round, { pick: null, deck: {} });
    const v = d.get();
    if (voted) {
      const o = opts.find(x => x.option_id === voted);
      deckShell("🎭 真假大考驗", null, doneCard("🗳", "已投票", "等其他人投完就揭曉。", o ? el("div.item.static", "你選的：" + o.text) : null));
      return;
    }
    let node = null;
    const cards = [{
      key: "vote", icon: "🃏", kicker: `第 ${r.round || 1} / ${r.total || 1} 輪`, title: ui.esc(r.prompt || "") ,
      hint: "牌桌上只有一張是真的。點一張翻起來，確定後按「就是它」。不能選自己寫的。",
      body: () => [el("div.choices", opts.map((o, i) => el("div.choice.dealt" + (v.pick === o.option_id ? ".sel" : ""), {
        style: { animationDelay: (i * 120) + "ms", ...(o.mine ? { opacity: 0.5, cursor: "not-allowed" } : {}) },
        onclick: () => { if (o.mine) { ui.toast("這張是你寫的。"); return; } v.pick = o.option_id; d.set(v); node.refresh(); },
      }, [el("span", o.mine ? "✍" : v.pick === o.option_id ? "👉" : "🂠"), el("div.ctext", [o.text, o.mine ? el("small", "你寫的") : null])])))],
      ready: () => (v.pick ? true : "先選一張。"),
    }];
    node = APP.deck({
      state: v.deck, cards, review: null,
      finish: { text: "🗳 就是它！", onclick: async () => {
        const ok = await send("FIB_VOTE", { round: r.round, option_id: v.pick }, "已投票，等待其他人……");
        if (ok) { drafts["fibvote|" + r.round] = v.pick; fibVotePanel(); }
        return ok;
      } },
    });
    deckShell("🎭 哪一個是真的？", "選中真的 +2。", node);
  }

  // ---------------------------------------------------------------- 分派
  function renderPanel() {
    const st = S();
    if (!["CHALLENGE", "MARK"].includes(st.step) && refs.chat) { refs.chat.remove(); refs.chat = null; }
    if (st.step === "SUMMARY") { summaryPanel(); return; }
    if (st.step === "HUNT") { huntPanel(); return; }
    if (st.step === "DAILY") { dailyPanel(); return; }
    if (st.step === "FIB_WRITE") { fibWritePanel(); return; }
    if (st.step === "FIB_VOTE") { fibVotePanel(); return; }
    if (!isActor() || st.step === "AI_PENDING") { waitingPanel(); return; }
    ({ BET: betPanel, EXPLAIN: explainPanel, CHALLENGE: challengePanel, MARK: markPanel, REPAIR: repairPanel }[st.step] || waitingPanel)();
  }

  function renderVeil() {
    const st = S(), conn = APP.store.conn;
    if (conn === "reconnecting") ui.veil("🏮 與伺服器的連線中斷<br><span style='font-size:15px;opacity:.8'>正在重新連線，已輸入的內容會保留……</span>");
    else if (st.paused) {
      const p = st.pause || {};
      ui.veil(`⏸ 場次暫停<br><span style='font-size:15px;opacity:.8'>${p.user ? ui.esc(p.user) + " 離線了，" : "有人離線，"}等待重新連線${p.grace_sec ? `（寬限 ${p.grace_sec} 秒）` : ""}……</span>`);
    } else ui.veil(null);
  }

  function fullRender(animate) {
    buildAvatars();
    if (S().reveal && revealedFor !== concept && !animate) { revealedFor = concept; snapshotResult(); }   // 重新進入：直接顯示結果
    rebuildStones(animate);
    if (S().reveal && revealedFor === concept) showCorrections();
    renderTop();
    renderPanel();
    renderVeil();
    if (refs.status) refs.status.remove();
    refs.status = ui.mount(ui.el("div.status", { html: lastStatusBase() }));
    APP.world.setMist(S().step === "AI_PENDING");
  }

  APP.screens.game = {
    /** 除錯與測試用：點選某顆石頭（等同在 3D 場景中點它）。 */
    debugPick(stoneId) { const o = stones.get(stoneId); if (o) onStoneClick(o); return !!o; },
    /** 除錯與測試用：講解預覽石頭離落點的高度（落下動畫中 > 0）、卡片面板是否讓開。 */
    debugDrop() {
      return { heights: preview ? preview.children.filter(c => c.userData.target).map(c => +(c.position.y - c.userData.target.y).toFixed(2)) : [],
               away: !!(refs.panel && refs.panel.classList.contains("away")) };
    },
    enter() {
      refs = {}; selected = { opp: null, flag: null, pick: "question", question: null }; celebration = null;
      concept = S().concept_id || concept; lastResult = null;
      APP.world.flyTo("game", 2200, { orbit: true });
      APP.world.setBridgeVisible(isBridge());
      fullRender(false);
      this._unframe = APP.world.onFrame((t, now) => {
        stones.forEach(s => {
          animateDrop(s, now);
          if (s.userData.pulse && s.userData.verdict !== "neutral") {
            const p = Math.max(0, 1 - (now - s.userData.pulse) / 700);
            s.userData.setGlow(0.7 + p * 0.9);
          }
        });
        if (preview) preview.children.forEach(s => animateDrop(s, now));
      });
    },
    exit() {
      clearInterval(tick);
      revealTimers.forEach(clearTimeout);
      if (this._unframe) this._unframe();
      showPreview([]);
      [avatars, stoneGroup, markers, celebration, betCrates].forEach(o => o && o.parent && o.parent.remove(o));
      stones.forEach(o => APP.world.unpickable(o));
      stones.clear();
      avatars = stoneGroup = markers = celebration = betCrates = myFlag = null;
      revealedFor = null; concept = null; lastResult = null;
      drafts = {};
      APP.world.setMist(false);
      APP.world.setViewShift(0);
    },
    update(changed) {
      const st = S();
      if (changed.has("all")) { fullRender(false); return; }
      const switched = !!st.concept_id && st.concept_id !== concept;
      if (switched) {
        const prev = concept;
        concept = st.concept_id;
        revealTimers.forEach(clearTimeout); revealTimers = [];
        revealedFor = null; selected = { opp: null, flag: null, pick: "question", question: null };
        if (celebration && celebration.parent) celebration.parent.remove(celebration);
        celebration = null; showBetCrates(0);
        if (refs.corrections) { refs.corrections.remove(); refs.corrections = null; }
        if (prev && lastResult && lastResult.concept === prev) showCorrections();   // 上一個概念剛揭曉就換概念：保留結果
        renderTop();
      }
      if (changed.has("mode")) { APP.world.setBridgeVisible(isBridge()); renderTop(); }
      if (changed.has("teams")) buildAvatars();
      if (changed.has("bridges") || switched) rebuildStones(changed.has("bridges"));
      if (changed.has("questions")) buildMarkers();
      if (changed.has("reveal") && st.reveal) playReveal();
      if (changed.has("step") || changed.has("actors")) {
        if (changed.has("step")) { selected.opp = null; if (st.step !== "CHALLENGE") selected.flag = null; if (st.step !== "EXPLAIN") showPreview([]); }
        paintActors(); renderTop(); refreshStoneGlow(); placeMyFlag();
        status(lastStatusBase());
        APP.world.setMist(st.step === "AI_PENDING");
      }
      const panelKeys = ["step", "actors", "answer_card", "repair_todo", "score", "assignment", "local", "learning_update", "concept_id", "ai_status",
                         "challenged", "hunt_round", "hunt_results", "daily_items", "daily_results", "recall_checks",
                         "fib_round", "fib_options", "fib_results"];
      if (panelKeys.some(k => changed.has(k)) || (changed.has("questions") && st.step === "CHALLENGE")) { renderPanel(); if (!isBridge()) renderTop(); }
      else if (changed.has("chat") && ["CHALLENGE", "MARK"].includes(st.step)) renderChat();
      if (changed.has("ai_status")) status(lastStatusBase());
      if (changed.has("paused") || changed.has("pause") || changed.has("conn")) renderVeil();
    },
    onReply(ev) {
      if (ev.action === "USE_HINT" && ev.ok) {
        const hint = (ev.payload || {}).hint || "";
        const d = draft("explain", { lines: {}, extra: {}, chain: "", pasted: {}, hints: {}, deck: {} }); const v = d.get();
        v.hints = v.hints || {};
        if (pendingHint) v.hints[pendingHint] = hint;
        d.set(v);
        pendingHint = null;
        if (S().step === "EXPLAIN") explainPanel();
        ui.modal("燈塔的提示", ui.el("p", hint));
      }
    },
  };
})();
