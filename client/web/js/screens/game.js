/* 遊戲畫面：兩座島、兩座拱橋。右側卷軸是本步驟的操作，石頭在 3D 場景中點選。
 * 所有送出都經 APP.api.send → Python 合法性檢查 → Server（client-ui §2、§3）。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui, F = window.FEYN;
  APP.screens = APP.screens || {};

  const STEPS = [["BET", "押"], ["EXPLAIN", "講"], ["QA", "問答"], ["REBET", "再押"], ["FLAG", "插旗"], ["DISCUSS", "討論"],
                 ["MARK", "揭曉"], ["INTERLEAVE", "先做別的"], ["REPAIR", "修復"], ["SUMMARY", "結算"]];
  const CARDS = [["must", "必問"], ["example", "舉例"], ["rephrase", "換句話說"], ["define", "定義"], ["cause", "因果"],
                 ["consequence", "後果"], ["compare", "比較"], ["counter", "反例"], ["link", "連結"]];
  const DEEP = new Set(["cause", "consequence", "compare", "counter", "link"]);
  const VERDICT_NAMES = { ok: "✔ 正確", partial: "◐ 不完整", wrong: "✖ 錯誤", irrelevant: "無關", pending: "暫定" };
  const STAGE_NAMES = { novice: "新手", transition: "過渡", expert: "熟練" };
  const TIERS = { bronze: "銅", silver: "銀", gold: "金", single: "達成" };
  const STEP_MS = 900;

  // ---------------------------------------------------------------- 狀態（本畫面）
  let root = null, avatars = null, stones = new Map(), stoneGroup = null, markers = null, myFlag = null, betCrates = null;
  let refs = {}, drafts = {}, selected = { opp: null, question: null, fogSentence: null }, revealedFor = null, revealTimers = [];
  let discussStart = 0, tick = null, celebration = null, lastStatus = "";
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
    const selectable = isActor() && ["QA", "FLAG", "DISCUSS", "MARK"].includes(step);
    stones.forEach((obj, id) => {
      if (obj.userData.verdict && obj.userData.verdict !== "neutral") return;
      const opp = obj.userData.team === oppTeam();
      let k = 0;
      if (selectable && opp) k = 0.25;
      if (obj.userData.hover) k = 0.7;
      if (selected.opp === id) k = 1;
      obj.userData.setGlow(k);
    });
  }

  function placeMyFlag() {
    if (myFlag && myFlag.parent) myFlag.parent.remove(myFlag);
    myFlag = null;
    const st = S();
    if (!["FLAG", "DISCUSS"].includes(st.step) || !selected.opp || revealedFor === concept) return;
    const obj = stones.get(selected.opp);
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
    if (["QA", "FLAG", "DISCUSS", "MARK"].includes(st.step)) {
      if (!opp) { ui.toast("請點對方橋上的石頭。"); return; }
      selected.opp = selected.opp === id ? null : id;
      refreshStoneGlow();
      placeMyFlag();
      renderPanel();
    }
  }

  // ---------------------------------------------------------------- HUD
  function renderTop() {
    const { el, button } = ui;
    const st = S(), idx = STEPS.findIndex(([k]) => k === st.step || (st.step === "AI_PENDING" && k === "MARK"));
    const steps = el("div.steps", STEPS.map(([k, name], i) => el("div.buoy" + (i === idx ? ".now" : i < idx ? ".done" : ""), [el("i"), name])));
    if (refs.top) refs.top.remove();
    refs.top = ui.mount(el("div.topbar", [
      el("div.chip", { html: `🏝 <b style="color:#ffd77a">${ui.esc(conceptTitle())}</b>` }),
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
      BET: "押：你有多確定能講對？押得準最划算。", REBET: "再押：被問過後，還一樣確定嗎？",
      EXPLAIN: "講：不看資料，一行一句把橋蓋起來。", QA: "問答：點對方的石頭提問，也回答對方的問題。",
      FLAG: "插旗：點對方你覺得錯的那句插紅旗；也可以不插。", DISCUSS: "討論 1 分鐘，紅旗可以移動一次。",
      MARK: "對照答案卡，標記你寫的每一句。", INTERLEAVE: "先做別的：回答一題複習題。", REPAIR: "修復：不看資料，重講錯的和漏的。",
      SUMMARY: "結算：看看群島亮了多少。",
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

  // ----- 押／再押
  function betPanel() {
    const { el, button } = ui;
    const st = S(), meta = st.meta || {}, cid = st.concept_id, stage = st.step === "BET" ? "pre" : "post";
    const done = (st.submitted_steps || []).includes(st.step);
    const pts = (st.assignment || {})[cid] || [];
    const single = meta.bet_mode === "single";
    const rows = single ? [{ point_id: "*", name: "這個概念" }] : pts.filter(p => stage === "pre" || !(st.hinted_points || []).includes(p.point_id));
    const d = draft("bet" + stage, {});
    const levels = d.get();
    const LV = ["1 箱：不太確定", "2 箱：大概懂", "3 箱：非常確定"];
    const body = [];
    if (meta.primer && st.step === "BET") body.push(el("div.item.static", { style: { marginBottom: "10px" }, html: `<b>預習短文</b>（只出現這一次）<br>${ui.esc(meta.primer)}` }));
    if (single) {
      const sampled = meta.sampled;
      body.push(el("p.sub", (sampled ? "系統會抽查：" + sampled.map(pointName).join("、") : "系統會抽查 2 條重點，揭曉時才告訴你是哪 2 條。") + "　只押一次。"));
    }
    if (stage === "post" && (st.hinted_points || []).length) body.push(el("p.sub", "用過燈塔的重點不再押注（最多拿 2 分）。"));
    rows.forEach(p => {
      if (!(p.point_id in levels)) levels[p.point_id] = 2;
      const crates = el("div.crates", [1, 2, 3].map(n => el("div.crate" + (levels[p.point_id] === n ? ".sel" : ""), {
        title: LV[n - 1], onclick: () => { levels[p.point_id] = n; d.set(levels); betPanel(); if (rows.length === 1 || p.point_id === rows[0].point_id) showBetCrates(n); },
      }, Array.from({ length: n }, () => el("b")))));
      body.push(el("div.item.static", { style: { display: "flex", alignItems: "center", gap: "10px", marginBottom: "6px" } },
        [el("div.grow", [el("b", single ? "押注" : (p.name || "（自由講解）")), el("div.muted", LV[levels[p.point_id] - 1])]), crates]));
    });
    d.set(levels);
    const go = button(done ? "已送出 ✔" : "送出押注", async () => {
      const bets = rows.map(p => ({ point_id: p.point_id, level: levels[p.point_id] }));
      if (await send("BET", { concept_id: cid, stage, bets }, "📦 押注已送出。")) showBetCrates(Math.round(bets.reduce((a, b) => a + b.level, 0) / bets.length));
    }, "wide");
    go.disabled = done;
    body.push(el("div", { style: { height: "8px" } }), go);
    panelShell(stage === "pre" ? "押：你有多確定？" : "再押：還一樣確定嗎？", "押 1 箱：對 +1、錯 0；押 2 箱：對 +2、錯 −1；押 3 箱：對 +3、錯 −3。<br>押得準比押得高划算，只有你看得到。", body);
  }

  // ----- 講
  function explainPanel() {
    const { el, button } = ui;
    const st = S(), cid = st.concept_id, pts = (st.assignment || {})[cid] || [];
    const done = (st.submitted_steps || []).includes("EXPLAIN");
    const d = draft("explain", { text: "", chain: "", pasted: [], kw: "", hintPoint: pts[0] ? pts[0].point_id : null });
    const v = d.get();
    const expert = pts.length && pts.every(p => p.name == null);
    const sub = expert ? `熟練：自由講解這個概念（共 ${pts.length} 條重點，揭曉時抽查 2 條）` : "你負責的重點：" + pts.map(p => `<b>${ui.esc(p.name)}</b>`).join("、");
    const area = el("textarea", { rows: 7, placeholder: "每一行是一塊石頭（一句話，最多 80 字）\n例如：地球的自轉軸是傾斜的。", value: v.text, disabled: done });
    const counter = el("div.muted", { style: { textAlign: "right", marginTop: "2px" } });
    const paint = () => {
      const lines = area.value.split("\n").map(s => s.trim()).filter(Boolean);
      const long = lines.filter(s => s.length > 80).length;
      counter.textContent = `${lines.length} 塊石頭` + (long ? `　⚠ 有 ${long} 句超過 80 字` : "");
    };
    area.addEventListener("input", () => { v.text = area.value; d.set(v); paint(); });
    area.addEventListener("paste", () => {
      const before = area.value.slice(0, area.selectionStart).split("\n").length - 1;
      setTimeout(() => {
        const after = area.value.slice(0, area.selectionStart).split("\n").length - 1;
        for (let i = before; i <= after; i++) if (!v.pasted.includes(i)) v.pasted.push(i);
        d.set(v);
      }, 0);
    });
    paint();
    const chain = el("input", { placeholder: "因為……所以……（把重點連起來）", value: v.chain, disabled: done, oninput: () => { v.chain = chain.value; d.set(v); } });
    const insert = word => { chain.value += word; v.chain = chain.value; d.set(v); chain.focus(); };
    const hintSel = el("select", pts.map(p => el("option", { value: p.point_id, selected: p.point_id === v.hintPoint }, p.name || p.point_id)));
    if (v.hintPoint) hintSel.value = v.hintPoint;
    hintSel.onchange = () => { v.hintPoint = hintSel.value; d.set(v); };
    const kw = el("input", { placeholder: "先猜一個關鍵詞", value: v.kw, oninput: () => { v.kw = kw.value; d.set(v); } });
    const hintBtn = button(`🗼 點燈塔（剩 ${st.hints_left} 次）`, () => send("USE_HINT", { concept_id: cid, point_id: hintSel.value, predicted_keyword: kw.value.trim() }), "small");
    hintBtn.disabled = done || st.hints_left <= 0;
    const go = button(done ? "已送出 ✔ 等待隊友" : "🪨 送出講解", async () => {
      const lines = area.value.split("\n").map(s => s.trim());
      const stonesOut = [], pasted = [];
      let index = 0;
      lines.forEach((ln, i) => { if (!ln) return; stonesOut.push({ kind: "text", text: ln }); if (v.pasted.includes(i)) pasted.push(index); index++; });
      await send("SUBMIT_STONES", { concept_id: cid, stones: stonesOut, chain: chain.value.trim(), input: { pasted_stones: pasted } }, "🪨 講解已送出，石頭正在運往橋上……");
    }, "wide");
    go.disabled = done;
    panelShell("講：把概念講成一座橋", sub + "<br>不看資料。講的時候看不到隊友寫什麼。", [
      el("label", "石頭（一行一句）"), area, counter,
      el("label", "因果鏈句（拱心石）"), chain,
      el("div.row", { style: { marginTop: "6px" } }, [button("因為", () => insert("因為"), "small ghost"), button("所以", () => insert("，所以"), "small ghost")]),
      pts.length && !expert ? el("div.item.static", { style: { marginTop: "12px" } }, [
        el("div", { style: { fontWeight: 700, marginBottom: "6px" } }, "燈塔提示（不扣分，那個重點最多拿 2 分）"),
        el("div.row", [hintSel, kw]), el("div", { style: { height: "6px" } }), hintBtn, refs.hint = el("div.sub", { style: { marginTop: "6px" } }, v.hintText || ""),
      ]) : null,
      el("div", { style: { height: "12px" } }), go,
    ]);
  }

  // ----- 問答
  function qaPanel() {
    const { el, button } = ui;
    const st = S(), cid = st.concept_id;
    const d = draft("qa", { card: st.must_asked ? "cause" : "must", text: "", answer: {} });
    const v = d.get();
    const target = selected.opp && stones.get(selected.opp);
    const cards = el("div.cards", CARDS.map(([k, name]) => el("div.qcard" + (k === "must" ? ".must" : "") + (DEEP.has(k) ? ".deep" : "") + (v.card === k ? ".sel" : ""),
      { onclick: () => { v.card = k; d.set(v); qaPanel(); } }, name + (DEEP.has(k) ? "★" : "") + (k === "must" && st.must_asked ? " ✔" : ""))));
    const q = el("input", { placeholder: "問題（至少 8 個字）", value: v.text, oninput: () => { v.text = q.value; d.set(v); } });
    const ask = button("📜 提問", async () => {
      if (!selected.opp) { ui.toast("先在 3D 場景點選對方的一顆石頭。", "error"); return; }
      if (await send("ASK", { concept_id: cid, target_stone_id: selected.opp, card: v.card, text: q.value.trim() }, "問題已送出。")) {
        v.text = ""; v.card = "cause"; d.set(v); selected.opp = null; refreshStoneGlow();
      }
    }, "wide");
    const mine = new Set(stoneList(myTeam()).map(s => s.stone_id));
    const incoming = Object.values(st.questions || {}).filter(x => mine.has(x.target_stone_id));
    const outgoing = Object.values(st.questions || {}).filter(x => !mine.has(x.target_stone_id));
    const stoneText = id => { const o = stones.get(id); return o ? o.userData.stone.text : id; };
    const inList = el("div.list", incoming.length ? incoming.map(x => {
      const box = el("div.item" + (selected.question === x.question_id ? ".sel" : ""), { onclick: () => { selected.question = x.question_id; qaPanel(); } }, [
        el("div", { html: `🍾 <b>${ui.esc(CARDS.find(c => c[0] === x.card)?.[1] || x.card)}</b>　${ui.esc(x.text)}` }),
        el("div.muted", "問的是：「" + stoneText(x.target_stone_id) + "」"),
        x.answer ? el("div", { html: `<b>回答</b>：${ui.esc(x.answer)}` }) : null,
      ]);
      return box;
    }) : [el("div.muted", "對方還沒有提問。")]);
    const selQ = incoming.find(x => x.question_id === selected.question && !x.answer);
    const ans = el("input", { placeholder: selQ ? "回答選取的問題" : "先點一個還沒回答的問題", value: (selQ && v.answer[selQ.question_id]) || "", disabled: !selQ,
      oninput: () => { if (selQ) { v.answer[selQ.question_id] = ans.value; d.set(v); } } });
    const answer = button("回答", async () => {
      if (await send("ANSWER", { question_id: selQ.question_id, text: ans.value.trim() }, "已回答。")) { selected.question = null; }
    }, "small");
    answer.disabled = !selQ;
    panelShell("問答：追問與回答", `必問 1 題 ${st.must_asked ? "✔" : "◯"}　自選 1 題 ${st.asked_own ? "✔" : "◯"}　★ 是深層問題`, [
      el("label", "1. 在場景中點選對方的石頭"),
      el("div.item.static", target ? `🎯「${target.userData.stone.text}」` : "（還沒選）"),
      el("label", "2. 選問題卡"), cards,
      el("label", "3. 寫下問題"), q, el("div", { style: { height: "6px" } }), ask,
      el("label", { style: { marginTop: "16px" } }, `對方問我們的問題（${incoming.filter(x => x.answer).length}/${incoming.length} 已回答）`), inList,
      el("div.row", { style: { marginTop: "6px" } }, [ans, answer]),
      outgoing.length ? el("label", "我們問過的問題") : null,
      outgoing.length ? el("div.list", outgoing.map(x => el("div.item.static", { html: `${ui.esc(x.text)}${x.answer ? `<br><b>回答</b>：${ui.esc(x.answer)}` : "<br><span class='muted'>等待回答…</span>"}` }))) : null,
    ]);
  }

  // ----- 插旗／討論
  function flagPanel() {
    const { el, button } = ui;
    const st = S(), cid = st.concept_id, final = st.step === "DISCUSS", fog = st.fog || {};
    const doneFlag = !final && (st.submitted_steps || []).includes("FLAG");
    const doneFinal = final && st.flags_moved;
    const d = draft("flag", { none: false, choice: null, text: "" });
    const v = d.get();
    const target = selected.opp && stones.get(selected.opp);
    const marked = fog.marked_sentence_id;
    const fogList = el("div.list", (fog.sentences || []).map(s => el("div.item" + (s.sentence_id === marked ? ".static" : "") + (selected.fogSentence === s.sentence_id ? ".sel" : ""), {
      style: s.sentence_id === marked ? { borderColor: "#c0392b", color: "#8e2318", fontWeight: 700 } : {},
      onclick: () => { if (marked) return; selected.fogSentence = selected.fogSentence === s.sentence_id ? null : s.sentence_id; flagPanel(); },
    }, (s.sentence_id === marked ? "🚩 " : "") + s.text)));
    const help = marked ? "標紅的那句是錯的，選出原因。" : fog.stage === "expert" ? "可能有 0–2 句錯。點選你認為錯的一句，沒把握就不要選。" : "有一句錯。點選那一句，再選原因或自己寫為什麼錯。";
    const reasons = (fog.reason_choices || []).map((text, i) => el("label.item", { style: { display: "flex", gap: "8px", alignItems: "center", fontWeight: 400, margin: "0 0 6px" } }, [
      el("input", { type: "radio", name: "reason", checked: v.choice === i, style: { width: "auto" }, onchange: () => { v.choice = i; d.set(v); } }), text]));
    const why = fog.stage === "transition" ? el("input", { placeholder: "或自己寫為什麼錯", value: v.text, oninput: () => { v.text = why.value; d.set(v); } }) : null;
    const none = el("input", { type: "checkbox", checked: v.none, style: { width: "auto", marginRight: "8px" },
      onchange: () => { v.none = none.checked; d.set(v); if (v.none) { selected.opp = null; refreshStoneGlow(); placeMyFlag(); } flagPanel(); } });
    const go = button(final ? (doneFinal ? "已確認 ✔" : "🚩 移動並確認紅旗") : (doneFlag ? "已暗插 ✔" : "🚩 暗插紅旗"), () => {
      const reason = v.choice != null || v.text ? { choice: v.choice, text: v.text || null } : null;
      const payload = { concept_id: cid, final, opponent_stone_id: v.none ? null : selected.opp, fog_reason: reason };
      if (!marked && selected.fogSentence) payload.fog_sentence_id = selected.fogSentence;
      send("PLACE_FLAGS", payload, final ? "紅旗已確認。" : "紅旗已暗插，等待其他人……");
    }, "wide");
    go.disabled = doneFlag || doneFinal;
    const body = [
      el("label", "對方的橋：在場景中點你覺得錯的那一句"),
      el("div.item.static", v.none ? "（不插對方的橋）" : target ? `🚩「${target.userData.stone.text}」` : "（還沒選）"),
      el("label", { style: { display: "flex", alignItems: "center", fontWeight: 400 } }, [none, "不插對方的橋（不插不扣分）"]),
      el("label", "迷霧講法"), el("div.sub", help), fogList,
      reasons.length ? el("label", "為什麼錯") : null, ...reasons, why,
      el("div", { style: { height: "10px" } }), go,
    ];
    panelShell(final ? "討論：還要移動紅旗嗎？" : "插旗：找出錯的那句", final ? "可以移動一次，按下確認後就不能再改。" : "旗插在正確或無關的句子上會扣分，不插不扣。", body);
    if (final) renderChat(); else if (refs.chat) { refs.chat.remove(); refs.chat = null; }
  }

  function renderChat() {
    const { el, button } = ui;
    const st = S();
    if (!refs.chat) {
      const input = el("input", { placeholder: "說點什麼（Enter 送出）", maxLength: 200 });
      const sendChat = async () => { const text = input.value.trim(); if (!text) return; if (await send("CHAT", { text })) input.value = ""; };
      input.addEventListener("keydown", e => { if (e.key === "Enter") sendChat(); });
      refs.chatLog = el("div.chat");
      refs.timer = el("div", { style: { fontWeight: 700, color: "#5a3410" } });
      refs.chat = ui.mount(el("div.scroll.fade-in", { style: { left: "18px", bottom: "80px", width: "min(340px, 36vw)" } }, [
        el("div.row.between", [el("h3", { style: { margin: 0 } }, "💬 討論"), refs.timer]), refs.chatLog, el("div.row", [input, button("送出", sendChat, "small")]),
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
  }

  // ----- 先做別的
  function interleavePanel() {
    const { el, button } = ui;
    const st = S(), item = st.interleave_item || {};
    const done = (st.submitted_steps || []).includes("INTERLEAVE") || drafts["done|INTERLEAVE|" + item.item_id];
    const d = draft("interleave", "");
    const area = el("textarea", { rows: 5, value: d.get(), oninput: () => d.set(area.value), disabled: done });
    const go = button(done ? "已送出 ✔" : "送出", async () => {
      if (await send("INTERLEAVE_ANSWER", { item_id: item.item_id, text: area.value.trim() }, "已送出。")) { drafts["done|INTERLEAVE|" + item.item_id] = true; interleavePanel(); }
    }, "wide");
    go.disabled = done;
    panelShell("支線任務：先做別的", "隔一下再回來修復，記得更牢。", [el("div.item.static", { html: `<b>${ui.esc(item.prompt || "")}</b>` }), el("div", { style: { height: "8px" } }), area, el("div", { style: { height: "8px" } }), go]);
  }

  // ----- 修復
  function repairPanel() {
    const { el, button } = ui;
    const st = S(), todo = st.repair_todo || { items: [], flags_on_me: [] };
    const d = draft("repair", { items: {}, flags: {} });
    const v = d.get();
    const key = it => (it.chain ? "chain" : it.point_id);
    const rows = todo.items.map(it => {
      const r = v.items[key(it)] = v.items[key(it)] || { text: "", why: "" };
      const t = el("input", { placeholder: "重新講對", value: r.text, oninput: () => { r.text = t.value; d.set(v); } });
      const w = it.needs_why ? el("input", { placeholder: "為什麼原本的說法是錯的", value: r.why, style: { marginTop: "6px" }, oninput: () => { r.why = w.value; d.set(v); } }) : null;
      return el("div.item.static", { style: { marginBottom: "8px" } }, [
        el("div", { html: `<b>${it.chain ? "因果鏈句" : ui.esc(pointName(it.point_id))}</b>${it.needs_why ? ' <span class="tag v-wrong">要說為什麼錯</span>' : ""}` }),
        it.original ? el("div.muted", "原本：" + it.original) : null, t, w]);
    });
    const flags = (todo.flags_on_me || []).map(f => {
      const s = stones.get(f.stone_id);
      const cb = el("input", { type: "checkbox", checked: !!v.flags[f.flag_id], style: { width: "auto", marginRight: "8px" }, onchange: () => { v.flags[f.flag_id] = cb.checked; d.set(v); } });
      return el("label.item", { style: { display: "flex", alignItems: "center", fontWeight: 400, margin: "0 0 6px" } }, [cb, `同意對方在「${s ? s.userData.stone.text : f.stone_id}」插的紅旗`]);
    });
    d.set(v);
    const go = button("🔧 送出修復", () => send("REPAIR", {
      items: todo.items.filter(it => v.items[key(it)].text.trim()).map(it => ({ point_id: it.point_id, chain: it.chain, text: v.items[key(it)].text.trim(),
        why_wrong: it.needs_why ? v.items[key(it)].why.trim() : null })),
      flag_responses: (todo.flags_on_me || []).map(f => ({ flag_id: f.flag_id, agree: !!v.flags[f.flag_id] })),
    }, "修復已送出。"), "wide");
    panelShell("修復：把裂開的石頭補好", "不看資料，重講錯的和漏的；講錯的要說為什麼錯。", [
      todo.items.length ? null : el("p", "沒有需要修復的地方，直接送出即可。"), ...rows,
      flags.length ? el("label", "被插的紅旗") : null, ...flags, el("div", { style: { height: "8px" } }), go,
    ]);
  }

  // ----- 結算
  function summaryPanel() {
    const { el, button } = ui;
    const st = S(), sc = st.score || {}, lu = st.learning_update;
    if (refs.panel) refs.panel.remove();
    APP.world.setViewShift(0);
    if (refs.corrections) { refs.corrections.remove(); refs.corrections = null; }
    const pct = sc.max ? Math.round((sc.brightness / sc.max) * 100) : 0;
    const sums = new Map();   // 同一種來源合併，原因碼翻成白話
    (sc.xp_items || []).forEach(i => sums.set(i.reason, (sums.get(i.reason) || 0) + i.amount));
    const items = [...sums].map(([reason, amount]) => el("div.row.between", [el("span", (APP.REASON_NAMES || {})[reason] || reason),
      el("b", (amount > 0 ? "+" : "") + amount)]));
    const luLines = [];
    if (lu) {
      (lu.new_badges || []).forEach(b => luLines.push(`🏅 新獎章：${b.name}（${TIERS[b.tier] || b.tier}）`));
      (lu.xp_awarded || []).forEach(a => luLines.push(`複習光點 +${a.amount}`));
      if (lu.lesson_added) luLines.push(`錯題本新增 ${lu.lesson_added} 筆，明天與第 7 天會提醒你再挑戰。`);
      (lu.stage_changes || []).forEach(c => luLines.push(`章節 ${c.chapter_id}：${STAGE_NAMES[c.from] || c.from} → ${STAGE_NAMES[c.to] || c.to}`));
    }
    const compare = el("textarea", { rows: 2, placeholder: "（選填）兩座橋哪裡講得不一樣？" });
    refs.panel = ui.mount(el("div.scroll.fade-in", { style: { left: "50%", top: "50%", transform: "translate(-50%, -50%)", width: "min(520px, 92vw)", maxHeight: "82vh", overflowY: "auto" } }, [
      el("h3", { style: { textAlign: "center", fontSize: "26px" } }, "群島點亮了！"),
      el("div", { style: { textAlign: "center", fontSize: "38px", color: "#d49a1c", textShadow: "0 2px 0 #6b4510", letterSpacing: "6px" } },
        "★".repeat(sc.stars || 0) + "☆".repeat(Math.max(0, 3 - (sc.stars || 0)))),
      el("div.row.between", { style: { marginTop: "6px" } }, [el("b", "全場亮度"), el("span", `${Math.round(sc.brightness || 0)} / ${sc.max || 0}`)]),
      el("div.bar", [refs.brightBar = el("i", { style: { width: "0%" } })]),
      el("label", "我的光點（只有你看得到）"),
      el("div.item.static", [el("div.row.between", [el("b", "光點"), el("b", String(sc.xp ?? 0))]), ...items,
        el("div.row.between", { style: { marginTop: "6px", borderTop: "1px dashed #b48e55", paddingTop: "6px" } }, [el("span", "校準得分"), el("b", String(sc.calibration ?? 0))])]),
      luLines.length ? el("label", "學習紀錄") : null,
      luLines.length ? el("div.item.static", { html: luLines.map(ui.esc).join("<br>") }) : null,
      el("label", "比較任務"), compare,
      el("div.row.between", { style: { marginTop: "10px" } }, [
        button("送出比較", () => send("COMPARE", { text: compare.value.trim() }, "已送出。"), "small ghost"),
        button("⚓ 回到港口", () => APP.api.leaveRoom()),
      ]),
    ]));
    setTimeout(() => { if (refs.brightBar) refs.brightBar.style.width = pct + "%"; }, 100);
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
    ((src.reveal.fog || {}).sentences || []).filter(s => s.is_error).forEach(s => lines.push(el("div.item.static", { html: `🌫 迷霧講法的錯句：${ui.esc(s.correction || "")}` })));
    if (!lines.length) return;
    src.shown = true;
    const close = button("收起", () => { refs.corrections.remove(); refs.corrections = null; }, "small ghost");
    const previous = src.concept !== concept;
    refs.corrections = ui.mount(el("div.scroll.fade-in", { style: { left: "18px", top: "70px", width: "min(360px, 36vw)", maxHeight: "calc(100vh - 170px)", overflowY: "auto" } }, [
      el("div.row.between", [el("h3", { style: { margin: 0 } }, previous ? `更正卡：${src.title}` : "更正卡"), close]),
      el("div.sub", (previous ? "上一個概念的揭曉結果。" : "") + "錯誤說法 → 正確說法。之後修復時不會再顯示。"), el("div.list", lines)]));
  }

  // ---------------------------------------------------------------- 分派
  function renderPanel() {
    const st = S();
    if (st.step !== "DISCUSS" && refs.chat) { refs.chat.remove(); refs.chat = null; }
    if (st.step === "SUMMARY") { summaryPanel(); return; }
    if (!isActor() || st.step === "AI_PENDING") { waitingPanel(); return; }
    ({ BET: betPanel, REBET: betPanel, EXPLAIN: explainPanel, QA: qaPanel, FLAG: flagPanel, DISCUSS: flagPanel, MARK: markPanel,
       INTERLEAVE: interleavePanel, REPAIR: repairPanel }[st.step] || waitingPanel)();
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
      refs = {}; selected = { opp: null, question: null, fogSentence: null }; celebration = null;
      concept = S().concept_id || concept; lastResult = null;
      APP.world.flyTo("game", 2200, { orbit: true });
      APP.world.setBridgeVisible(true);
      fullRender(false);
      if (S().step === "DISCUSS") discussStart = performance.now();
      tick = setInterval(() => {
        if (S().step === "DISCUSS" && refs.timer) {
          const left = Math.max(0, 60 - Math.floor((performance.now() - discussStart) / 1000));
          refs.timer.textContent = `⏳ ${left} 秒`;
        }
      }, 500);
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
        revealedFor = null; selected = { opp: null, question: null, fogSentence: null };
        if (celebration && celebration.parent) celebration.parent.remove(celebration);
        celebration = null; showBetCrates(0);
        if (refs.corrections) { refs.corrections.remove(); refs.corrections = null; }
        if (prev && lastResult && lastResult.concept === prev) showCorrections();   // 上一個概念剛揭曉就換概念：保留結果
        renderTop();
      }
      if (changed.has("teams")) buildAvatars();
      if (changed.has("bridges") || switched) rebuildStones(changed.has("bridges"));
      if (changed.has("questions")) buildMarkers();
      if (changed.has("reveal") && st.reveal) playReveal();
      if (changed.has("step") || changed.has("actors")) {
        if (st.step === "DISCUSS" && changed.has("step")) discussStart = performance.now();
        if (changed.has("step")) selected.opp = ["DISCUSS"].includes(st.step) ? selected.opp : null;
        paintActors(); renderTop(); refreshStoneGlow(); placeMyFlag();
        status(lastStatusBase());
        APP.world.setMist(st.step === "AI_PENDING");
      }
      const panelKeys = ["step", "actors", "fog", "answer_card", "interleave_item", "repair_todo", "score", "assignment", "local", "learning_update", "concept_id", "ai_status"];
      if (panelKeys.some(k => changed.has(k)) || (changed.has("questions") && st.step === "QA")) renderPanel();
      else if (changed.has("chat") && st.step === "DISCUSS") renderChat();
      if (changed.has("ai_status")) status(lastStatusBase());
      if (changed.has("paused") || changed.has("pause") || changed.has("conn")) renderVeil();
    },
    onReply(ev) {
      if (ev.action === "USE_HINT" && ev.ok) {
        const hint = (ev.payload || {}).hint || "";
        const d = draft("explain", {}); const v = d.get(); v.hintText = "🗼 " + hint; d.set(v);
        if (refs.hint) refs.hint.textContent = v.hintText;
        ui.modal("燈塔的提示", ui.el("p", hint));
      }
    },
  };
})();
