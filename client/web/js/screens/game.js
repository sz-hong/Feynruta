/* 遊戲畫面（規則 v8）：築橋類（築橋對戰、速橋）是兩座島、兩座拱橋，5 步：押、講、挑戰、揭曉、修復；
 * 抓冒牌句與每日一橋是單人的卷軸畫面。右側卷軸是本步驟的操作，石頭在 3D 場景中點選。
 * 所有送出都經 APP.api.send → Python 合法性檢查 → Server（interfaces §6.9）。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui, F = window.FEYN;
  APP.screens = APP.screens || {};

  const STEPS = [["BET", "押"], ["EXPLAIN", "講"], ["CHALLENGE", "挑戰"], ["MARK", "揭曉"], ["REPAIR", "修復"], ["SUMMARY", "結算"]];
  const CARDS = [["explain", "說明"], ["why", "為什麼"], ["example", "舉例"]];
  const DEEP = new Set(["why"]);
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
  function verdictMap() { const m = {}; ((S().reveal || {}).verdicts || []).forEach(v => { m[v.stone_id] = v; }); return m; }

  function placeStone(stoneInfo, team, index, total, verdict, opts = {}) {
    const W = APP.world;
    const t = total <= 1 ? 0.5 : index / (total - 1);
    const target = W.archPoint(t, W.ARCH.z[team]);
    const obj = verdict ? F.createStone({ verdict: verdict.verdict, chain: stoneInfo.chain }) : F.createStone({ neutral: true, chain: stoneInfo.chain });
    obj.scale.setScalar(Math.min(1.45, Math.max(0.55, W.ARCH_LEN / (Math.max(total, 1) * 1.25) * 0.5)));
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
      const list = stoneList(team);
      list.forEach((s, i) => placeStone(s, team, i, list.length, hasReveal && revealedFor === concept ? vm[s.stone_id] : null,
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
      const team = old.userData.team, list = stoneList(team), idx = list.findIndex(s => s.stone_id === id);
      APP.world.unpickable(old);
      stoneGroup.remove(old);
      placeStone(old.userData.stone, team, idx, list.length, vm[id], { drop: true });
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
    refs.panel = ui.mount(el("div.scroll.fade-in", { style: { right: "18px", top: "70px", width: "min(400px, 42vw)", maxHeight: "calc(100vh - 160px)", display: "flex", flexDirection: "column" } }, [
      el("h3", title), sub ? el("div.sub", { html: sub }) : null, el("div.body", body),
    ]));
    APP.world.setViewShift(Math.min(400, window.innerWidth * 0.42) / 2 + 9);
    return refs.panel;
  }

  function lastStatusBase() {
    const st = S();
    if (st.step === "AI_PENDING") return aiText();
    if (!isActor() && st.step !== "SUMMARY") return "⏳ 等待其他人完成這一步…";
    return {
      BET: "押：一張卡一個重點，點箱子表示你有多確定。押得準最划算。",
      EXPLAIN: "講：不看資料，一張卡寫一塊石頭，最後嵌上拱心石。",
      CHALLENGE: "挑戰：點對方的石頭提一個問題；覺得哪句錯就插紅旗（可以不插）。也要回答對方的問題。",
      MARK: "對照答案卡，標記你寫的每一句。", REPAIR: "修：一張卡一塊裂開的石頭，翻面重講。",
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
    APP.world.setViewShift(Math.min(420, window.innerWidth * 0.44) / 2 + 9);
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

  // ----- 3D：講的時候，每完成一張卡，就有一塊預覽石頭鋪上我們的橋
  let preview = null, pendingHint = null;
  function showPreview(count, total, keystone) {
    if (preview && preview.parent) preview.parent.remove(preview);
    preview = null;
    if (!isBridge() || !count) return;
    const W = APP.world, team = myTeam();
    preview = new THREE.Group();
    const n = Math.max(total, count);
    for (let i = 0; i < count; i++) {
      const t = (i + 1) / (n + 1);
      const chain = keystone && i === count - 1;
      const s = F.createStone({ neutral: true, chain });
      s.scale.setScalar(chain ? 0.8 : 0.7);
      s.position.copy(W.archPoint(t, W.ARCH.z[team]));
      s.rotation.z = W.archAngle(t);
      s.userData.setGlow(0.35);
      preview.add(s);
    }
    W.scene.add(preview);
  }
  function previewTarget(index, total) {
    const W = APP.world;
    return APP.cards.screenOf(W.archPoint((index + 1) / (Math.max(total, index + 1) + 1), W.ARCH.z[myTeam()]));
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
      showPreview(0);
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
      onAdvance: (c, i, cardEl) => {
        if (!c.filled()) return;
        const idx = c.key === "chain" ? total - 1 : slots.findIndex(s => s.key === c.key);
        APP.cards.flyToken(cardEl, previewTarget(idx, total), c.key === "chain" ? "🔑" : "🪨");
        setTimeout(paintPreview, 650);
      },
    });
    function paintPreview() { showPreview(filledCount(), total, !!v.chain.trim()); }
    paintPreview();
    deckShell("講：把概念講成一座橋", "一張卡一塊石頭。寫完的石頭會鋪上你們的橋。", node);
  }

  // ----- 挑戰（問一題＋可選紅旗；回答對方的問題）
  function challengePanel() {
    const { el, button } = ui;
    const st = S(), cid = st.concept_id, done = !!st.challenged;
    const d = draft("challenge", { card: "why", text: "", answer: {} });
    const v = d.get();
    const target = selected.opp && stones.get(selected.opp);
    const flag = selected.flag && stones.get(selected.flag);
    const pickBtn = (kind, label) => button(label, () => { selected.pick = kind; challengePanel(); }, "small" + (selected.pick === kind ? "" : " ghost"));
    const cards = el("div.cards", CARDS.map(([k, name]) => el("div.qcard" + (DEEP.has(k) ? ".deep" : "") + (v.card === k ? ".sel" : ""),
      { onclick: () => { v.card = k; d.set(v); challengePanel(); } }, name + (DEEP.has(k) ? "★" : ""))));
    const q = el("input", { placeholder: "問題（至少 8 個字）", value: v.text, disabled: done, oninput: () => { v.text = q.value; d.set(v); } });
    const go = button(done ? "已送出挑戰 ✔" : "⚔ 送出挑戰", async () => {
      if (!selected.opp) { ui.toast("先在 3D 場景點選要提問的那句（對方的石頭）。", "error"); return; }
      if (await send("CHALLENGE", { concept_id: cid, target_stone_id: selected.opp, card: v.card, text: q.value.trim(), flag_stone_id: selected.flag || null },
        selected.flag ? "挑戰已送出，紅旗已插下（揭曉前對方看不到）。" : "挑戰已送出。")) { v.text = ""; d.set(v); }
    }, "wide");
    go.disabled = done;
    const mine = new Set(stoneList(myTeam()).map(s => s.stone_id));
    const incoming = Object.values(st.questions || {}).filter(x => mine.has(x.target_stone_id));
    const outgoing = Object.values(st.questions || {}).filter(x => !mine.has(x.target_stone_id));
    const stoneText = id => { const o = stones.get(id); return o ? o.userData.stone.text : id; };
    const cardName = k => (CARDS.find(c => c[0] === k) || [k, k])[1];
    const inList = el("div.list", incoming.length ? incoming.map(x => el("div.item" + (selected.question === x.question_id ? ".sel" : ""),
      { onclick: () => { selected.question = x.question_id; challengePanel(); } }, [
        el("div", { html: `🍾 <b>${ui.esc(cardName(x.card))}</b>　${ui.esc(x.text)}` }),
        el("div.muted", "問的是：「" + stoneText(x.target_stone_id) + "」"),
        x.answer ? el("div", { html: `<b>回答</b>：${ui.esc(x.answer)}` }) : null,
      ])) : [el("div.muted", "對方還沒有提問。")]);
    const selQ = incoming.find(x => x.question_id === selected.question && !x.answer);
    const ans = el("input", { placeholder: selQ ? "回答選取的問題" : "先點一個還沒回答的問題", value: (selQ && v.answer[selQ.question_id]) || "", disabled: !selQ,
      oninput: () => { if (selQ) { v.answer[selQ.question_id] = ans.value; d.set(v); } } });
    const answer = button("回答", async () => {
      if (await send("ANSWER", { question_id: selQ.question_id, text: ans.value.trim() }, "已回答。")) selected.question = null;
    }, "small");
    answer.disabled = !selQ;
    panelShell("挑戰：問一題，插一面旗", `${done ? "✔ 你的挑戰已送出" : "◯ 送出一次挑戰"}　・回答對方的問題　・★ 是深層問題<br>紅旗插在對的句子上扣分，不插不扣；揭曉前對方看不到。`, done ? [
      el("label", `對方問我們的問題（${incoming.filter(x => x.answer).length}/${incoming.length} 已回答）`), inList,
      el("div.row", { style: { marginTop: "6px" } }, [ans, answer]),
      outgoing.length ? el("label", "我們問的問題") : null,
      outgoing.length ? el("div.list", outgoing.map(x => el("div.item.static", { html: `${ui.esc(x.text)}${x.answer ? `<br><b>回答</b>：${ui.esc(x.answer)}` : "<br><span class='muted'>等待回答…</span>"}` }))) : null,
    ] : [
      el("label", "1. 在場景中點對方的石頭"),
      el("div.row", [pickBtn("question", "🎯 選提問的句子"), pickBtn("flag", "🚩 選插旗的句子")]),
      el("div.item.static", { style: { marginTop: "6px" } }, [
        el("div", target ? `🎯 提問：「${target.userData.stone.text}」` : "🎯 提問：（還沒選）"),
        el("div", flag ? `🚩 紅旗：「${flag.userData.stone.text}」` : "🚩 紅旗：不插"),
        flag ? button("取消紅旗", () => { selected.flag = null; refreshStoneGlow(); placeMyFlag(); challengePanel(); }, "small ghost") : null,
      ]),
      el("label", "2. 選問題卡"), cards,
      el("label", "3. 寫下問題"), q, el("div", { style: { height: "6px" } }), go,
      el("label", { style: { marginTop: "16px" } }, `對方問我們的問題（${incoming.filter(x => x.answer).length}/${incoming.length} 已回答）`), inList,
      el("div.row", { style: { marginTop: "6px" } }, [ans, answer]),
    ]);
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

  // ----- 自評（對照模式）
  function markPanel() {
    const { el, button } = ui;
    const st = S(), cid = st.concept_id, card = st.answer_card || { points: [] };
    const d = draft("mark", {});
    const v = d.get();
    const mine = stoneList(myTeam()).filter(s => s.author === me());
    const rows = mine.map(s => {
      if (!v[s.stone_id]) v[s.stone_id] = { point_id: s.chain ? null : (card.points[0] || {}).point_id || null, verdict: "ok" };
      const r = v[s.stone_id];
      const sel = el("select", [el("option", { value: "" }, "（不對應任何重點）"), ...card.points.map(p => el("option", { value: p.point_id, selected: r.point_id === p.point_id }, p.name))]);
      sel.value = r.point_id || "";
      sel.onchange = () => { r.point_id = sel.value || null; d.set(v); };
      const vb = el("div.row.wrap", { style: { marginTop: "6px" } }, ["ok", "partial", "wrong", "irrelevant"].map(k =>
        el("span.tag.v-" + k, { style: { cursor: "pointer", opacity: r.verdict === k ? 1 : 0.35, padding: "3px 10px" }, onclick: () => { r.verdict = k; d.set(v); markPanel(); } }, VERDICT_NAMES[k])));
      return el("div.item.static", { style: { marginBottom: "6px" } }, [el("div", (s.chain ? "⛓ " : "") + s.text), sel, vb]);
    });
    d.set(v);
    const target = selected.opp && stones.get(selected.opp);
    panelShell("對照答案卡自評", "對照模式：AI 沒有參與，請誠實標記自己寫的每一句；對方可以質疑。", [
      el("div.item.static", { html: "<b>答案卡</b><br>" + card.points.map(p => `・<b>${ui.esc(p.name)}</b>：${ui.esc(p.content)}`).join("<br>") }),
      el("label", "我寫的句子"), ...rows,
      el("label", "質疑對方：在場景中點對方的一句"),
      el("div.row", [el("div.grow.muted", target ? `「${target.userData.stone.text}」` : "（還沒選）"),
        button("質疑", () => send("DISPUTE", { stone_id: selected.opp }, "已送出質疑。"), "small ghost")]),
      el("div", { style: { height: "10px" } }),
      button("送出自評", () => send("SELF_MARK", { concept_id: cid, marks: mine.map(s => ({ stone_id: s.stone_id, ...v[s.stone_id] })) }, "自評已送出。"), "wide"),
    ]);
    renderChat();
  }

  // ----- 修：每塊裂開的石頭一張卡；正面是原句，翻面後重新講對
  function repairPanel() {
    const { el, button } = ui;
    const st = S(), todo = st.repair_todo || { items: [] };
    const d = draft("repair", { items: {}, flipped: {}, deck: {}, sent: false });
    const v = d.get();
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
      onAdvance: (c, i, cardEl) => { if (c.filled()) APP.cards.flyToken(cardEl, previewTarget(i, todo.items.length), "✨"); },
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
    showPreview(0);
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
    refs.panel = ui.mount(el("div.deckpanel.fade-in", { style: { left: "50%", right: "auto", top: "50%", transform: "translate(-50%, -50%)", width: "min(520px, 92vw)" } }, [
      el("div.decktitle", { style: { justifyContent: "center" } }, "🏝 結算"), node]));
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

  // ----- 抓冒牌句
  function huntPanel() {
    const { el, button } = ui;
    const st = S(), r = st.hunt_round || {}, res = (st.hunt_results || {})[String(r.round)] || (st.hunt_results || {})[r.round];
    const d = draft("hunt" + r.round, { picked: [], choice: null, text: "" });
    const v = d.get();
    const marked = r.marked_sentence_id, errors = new Set(res ? res.error_sentence_ids : []);
    const toggle = sid => {
      if (res || marked) return;
      if (v.picked.includes(sid)) v.picked = v.picked.filter(x => x !== sid);
      else if (r.difficulty === "normal") v.picked = [sid];
      else if (v.picked.length < 2) v.picked.push(sid);
      d.set(v); huntPanel();
    };
    const list = el("div.list", (r.sentences || []).map(s => {
      const isPicked = v.picked.includes(s.sentence_id) || s.sentence_id === marked;
      let style = {};
      if (res) style = errors.has(s.sentence_id) ? { borderColor: "#c0392b", color: "#8e2318", fontWeight: 700 } : { opacity: 0.8 };
      else if (s.sentence_id === marked) style = { borderColor: "#c0392b", color: "#8e2318", fontWeight: 700 };
      return el("div.item" + (isPicked && !res ? ".sel" : ""), { style, onclick: () => toggle(s.sentence_id) },
        (res && errors.has(s.sentence_id) ? "🎭 " : isPicked ? "🚩 " : "") + s.text);
    }));
    const help = { easy: "標紅的那句是冒牌句，選出它為什麼錯。", normal: "有 1 句是冒牌的：點出那一句，再選原因或自己寫。點錯會扣分，不確定可以不選。",
                   hard: "可能有 0–2 句冒牌句。點出你確定錯的句子（最多 2 句）；點錯扣分，沒有錯句時不點反而加分。" }[r.difficulty] || "";
    const reasons = (r.reason_choices || []).map((text, i) => el("label.item", { style: { display: "flex", gap: "8px", alignItems: "center", fontWeight: 400, margin: "0 0 6px" } }, [
      el("input", { type: "radio", name: "hreason", checked: v.choice === i, disabled: !!res, style: { width: "auto" }, onchange: () => { v.choice = i; d.set(v); } }), text]));
    const why = r.difficulty === "normal" ? el("input", { placeholder: "或自己寫為什麼錯", value: v.text, disabled: !!res, oninput: () => { v.text = why.value; d.set(v); } }) : null;
    const go = button("🔍 送出這一輪", () => send("HUNT", { round: r.round, sentence_ids: marked ? [] : v.picked,
      reason: v.choice != null || v.text.trim() ? { choice: v.choice, text: v.text.trim() || null } : null }), "wide");
    go.disabled = !!res;
    const result = res ? el("div.item.static", { style: { marginTop: "8px" }, html: `<b>${res.points >= 0 ? "+" : ""}${res.points} 分</b>` +
      (res.corrections || []).map(c => `<br>✏️ 正確說法：${ui.esc(c.correct || "")}`).join("") +
      (res.correct_choice != null && (r.reason_choices || [])[res.correct_choice] ? `<br>原因：${ui.esc(r.reason_choices[res.correct_choice])}` : "") +
      (!res.error_sentence_ids.length ? "<br>這一段沒有冒牌句！" : "") }) : null;
    panelShell(`抓冒牌句：第 ${r.round || 1} / ${r.total || 1} 輪`, help, [list, reasons.length ? el("label", "為什麼錯") : null, ...reasons, why,
      el("div", { style: { height: "8px" } }), go, result]);
  }

  // ----- 每日一橋
  function dailyPanel() {
    const { el, button } = ui;
    const st = S(), items = st.daily_items || [], results = st.daily_results || {}, checks = st.recall_checks || {};
    const d = draft("daily", {});
    const v = d.get();
    const KIND = { lesson: "錯題再挑戰", concept: "到期複習", practice: "練習" };
    const rows = items.map(it => {
      const res = results[it.item_id], check = checks[it.item_id];
      const area = el("textarea", { rows: 2, value: v[it.item_id] || "", disabled: !!res || !!check || drafts["sent|" + it.item_id],
        oninput: () => { v[it.item_id] = area.value; d.set(v); } });
      const sendBtn = button("送出", async () => {
        if (await send("RECALL", { item_id: it.item_id, text: area.value.trim() }, "已送出。")) { drafts["sent|" + it.item_id] = true; dailyPanel(); }
      }, "small");
      sendBtn.disabled = !!res || !!check || drafts["sent|" + it.item_id];
      const parts = [el("div", { html: `<span class="tag" style="background:#8a5a2b;color:#fff">${KIND[it.kind] || it.kind}</span> <b>${ui.esc(it.prompt)}</b>` }), area];
      if (res) parts.push(el("div", { html: `${SQUARES[res.verdict] || ""} ${VERDICT_NAMES[res.verdict] || res.verdict}　+${res.points}` + (res.correction ? `<br>✏️ ${ui.esc(res.correction)}` : "") }));
      else if (check) parts.push(el("div.item.static", { html: `<b>答案卡</b>：${ui.esc(check.content)}<br><span class="muted">${ui.esc(check.source || "")}</span>` }),
        el("div.row.wrap", ["ok", "partial", "wrong"].map(k => button(VERDICT_NAMES[k], () => send("RECALL_MARK", { item_id: it.item_id, verdict: k }), "small ghost"))));
      else parts.push(el("div.row", [el("div.grow"), sendBtn]));
      return el("div.item.static", { style: { marginBottom: "8px" } }, parts);
    });
    const grid = items.map(it => SQUARES[(results[it.item_id] || {}).verdict] || "⬜").join("");
    panelShell("📅 每日一橋", `不看資料，每題用 1–2 句講清楚。　${grid}`, rows.length ? rows : [el("p", "今天沒有題目。")]);
  }

  // ----- 真假大考驗
  function fibResultBox(res) {
    const { el } = ui;
    if (!res) return null;
    const rows = (res.options || []).map(o => `${o.is_truth ? "✅" : "🎭"} ${ui.esc(o.text)}　<b>${o.votes} 票</b>${o.option_id === res.my_vote ? "　← 你的選擇" : ""}`);
    return el("div.item.static", { style: { marginBottom: "10px" }, html: `<b>第 ${res.round} 輪結果　+${res.points}</b>` +
      (res.my_vote === res.truth_option_id ? "　🎯 你選中了真的！" : "") + (res.fooled ? `　🎭 你騙到 ${res.fooled} 人` : "") +
      "<br>" + rows.join("<br>") + `<br>✏️ 正確說法：${ui.esc(res.correction.content)}<br><span class="muted">${ui.esc(res.correction.source || "")}</span>` });
  }

  function fibWritePanel() {
    const { el, button } = ui;
    const st = S(), r = st.fib_round || {}, sent = !!drafts["fibsent|" + r.round];
    const prev = (st.fib_results || {})[String((r.round || 1) - 1)];
    const d = draft("fib" + r.round, "");
    const area = el("textarea", { rows: 3, maxLength: 80, value: d.get(), disabled: sent, placeholder: "寫一個聽起來很對、其實錯的說法（4–80 字）",
      oninput: () => d.set(area.value) });
    const go = button(sent ? "已送出 ✔ 等待其他人" : "🎭 送出我的說法", async () => {
      if (await send("FIB_WRITE", { round: r.round, text: area.value.trim() }, "已送出，等待其他人……")) { drafts["fibsent|" + r.round] = true; fibWritePanel(); }
    }, "wide");
    go.disabled = sent;
    panelShell(`🎭 第 ${r.round || 1} / ${r.total || 1} 輪：寫說法`, "你的說法會和真正的答案混在一起讓大家投票；每騙到一人 +1。太接近正確答案的說法會被擋下。",
      [fibResultBox(prev), el("div.item.static", { html: `<b>${ui.esc(r.prompt || "")}</b>` }), el("div", { style: { height: "8px" } }), area,
       el("div", { style: { height: "8px" } }), go]);
  }

  function fibVotePanel() {
    const { el, button } = ui;
    const st = S(), r = st.fib_round || {}, opts = (st.fib_options || {}).options || [], voted = drafts["fibvote|" + r.round];
    const list = el("div.list", opts.map(o => el("div.item" + (voted === o.option_id ? ".sel" : ""), {
      style: o.mine ? { opacity: 0.55 } : {},
      onclick: async () => {
        if (o.mine || voted) return;
        if (await send("FIB_VOTE", { round: r.round, option_id: o.option_id }, "已投票，等待其他人……")) { drafts["fibvote|" + r.round] = o.option_id; fibVotePanel(); }
      },
    }, (o.mine ? "✍ 你寫的：" : "") + o.text)));
    panelShell(`🎭 第 ${r.round || 1} / ${r.total || 1} 輪：哪一個是真的？`, `<b>${ui.esc(r.prompt || "")}</b><br>點一個你認為正確的說法（不能投自己寫的）。選中真的 +2。`,
      [list, voted ? el("p.sub", "已投票，等待其他人……") : null]);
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
    enter() {
      refs = {}; selected = { opp: null, flag: null, pick: "question", question: null }; celebration = null;
      concept = S().concept_id || concept; lastResult = null;
      APP.world.flyTo("game", 2200, { orbit: true });
      APP.world.setBridgeVisible(isBridge());
      fullRender(false);
      this._unframe = APP.world.onFrame((t, now) => {
        stones.forEach(s => {
          const d = s.userData.drop;
          if (d) {
            if (now < d.born) return;
            s.visible = true;
            const k = Math.min(1, (now - d.born) / 800);
            const n = 7.5625, dd = 2.75; let x = k, e;
            if (x < 1 / dd) e = n * x * x; else if (x < 2 / dd) e = n * (x -= 1.5 / dd) * x + 0.75; else if (x < 2.5 / dd) e = n * (x -= 2.25 / dd) * x + 0.9375; else e = n * (x -= 2.625 / dd) * x + 0.984375;
            s.position.y = s.userData.target.y + 7 * (1 - e);
            if (k >= 1) {
              s.userData.drop = null;
              s.position.copy(s.userData.target);
              if (d.burst) { const b = F.createBurst(F.VERDICT_COLORS[s.userData.verdict] || 0xffd27a); b.position.copy(s.position); APP.world.scene.add(b); }
            }
          }
          if (s.userData.pulse && s.userData.verdict !== "neutral") {
            const p = Math.max(0, 1 - (now - s.userData.pulse) / 700);
            s.userData.setGlow(0.7 + p * 0.9);
          }
        });
      });
    },
    exit() {
      clearInterval(tick);
      revealTimers.forEach(clearTimeout);
      if (this._unframe) this._unframe();
      showPreview(0);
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
        if (changed.has("step")) { selected.opp = null; if (st.step !== "CHALLENGE") selected.flag = null; if (st.step !== "EXPLAIN") showPreview(0); }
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
