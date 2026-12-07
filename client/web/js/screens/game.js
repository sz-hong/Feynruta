/* 遊戲畫面：每日一橋（單人）與海盜酒館吹牛大會（真假大考驗，多人）的卡片面板與結算。
 * 築橋對戰與速橋已在 v9 移除、抓冒牌句在 v10 移除（specs/expedition.md §15）；島嶼探險在 screens/explore.js。
 * 所有送出都經 APP.api.send → Python 合法性檢查 → Server（interfaces §6.9）。 */
(function () {
  "use strict";
  /** 吹牛大會寫說法階段的標題（uxredesign R7）：投票階段才問「哪一個是對的」。 */
  const writeTitle = prompt => {
    const m = String(prompt || "").match(/「(.+?)」/);
    return m ? `關於「${m[1]}」，編一段以假亂真的說法` : "編一段以假亂真的說法";
  };
  const APP = window.APP;
  const ui = APP.ui;
  APP.screens = APP.screens || {};

  const MODE_NAMES = { daily: "📅 每日一橋", fib: "🍺 海盜酒館吹牛大會" };
  const STAGE_NAMES = { novice: "新手", transition: "過渡", expert: "熟練" };
  const TIERS = { bronze: "銅", silver: "銀", gold: "金", single: "達成" };
  const SQUARES = { ok: "🟩", partial: "🟨", wrong: "🟥" };
  const VERDICT_NAMES = { ok: "✔ 正確", partial: "◐ 不完整", wrong: "✖ 錯誤" };

  // ---------------------------------------------------------------- 狀態（本畫面）
  let avatars = null, refs = {}, drafts = {}, lastStatus = "", concept = null;
  const S = () => APP.store.state;
  const me = () => S().user;
  const isActor = () => (S().actors || []).includes(me());
  const draft = (key, init) => { const k = `${concept}|${key}`; if (!(k in drafts)) drafts[k] = init; return { get: () => drafts[k], set: v => { drafts[k] = v; } }; };
  const mode = () => S().mode || "";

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

  // ---------------------------------------------------------------- 3D：酒館與船長們（吹牛大會）
  let tavern = null, seenResults = 0, seenDaily = null;     // seenDaily：已經播過回饋的每日一橋題目
  function buildAvatars() {
    if (avatars) APP.world.scene.remove(avatars);
    if (!tavern) { tavern = APP.buildTavernScene(); APP.world.scene.add(tavern); APP.enterTavern(tavern); }
    avatars = APP.buildAvatars(S().teams || {}, 0, me(), { tavern, bots: S().bots || [] });
    paintActors();
  }
  /** 揭曉時在自己的小人頭上：押中航海日誌或騙到人 → 金幣噴發；自己的牛皮沒騙到人 → 冒一陣煙。 */
  function revealFx(res) {
    APP.sound.play(res.my_vote === res.truth_option_id ? "correct" : "wrong");      // 答題回饋（client-ui §1.6 F4）
    if (res.points > 0) setTimeout(() => APP.sound.play("lantern"), 300);
    const a = avatars && avatars.userData.byName[me()];
    if (!a || !window.FEYN) return;
    const at = a.getWorldPosition(new THREE.Vector3());
    const burst = (color, count, dy) => { const b = window.FEYN.createBurst(color, { count }); b.position.set(at.x, at.y + dy, at.z); APP.world.scene.add(b); };
    if (res.points > 0) burst(0xffd27a, 30 + 12 * res.points, 2.6);
    if (!res.fooled) burst(0x8a8a8a, 40, 2.2);
  }
  function paintActors() {
    if (!avatars) return;
    const actors = new Set(S().actors || []);
    Object.entries(avatars.userData.byName).forEach(([name, a]) => a.userData.setActive(actors.has(name) && S().step !== "SUMMARY"));
  }

  // ---------------------------------------------------------------- HUD
  function renderTop() {
    const { el, button } = ui;
    const st = S();
    let steps;
    if (mode() === "fib") {
      const r = st.fib_round || {};
      steps = el("div.chip", st.step === "SUMMARY" ? "結算" : `第 ${r.round || 1} / ${r.total || "?"} 輪・${st.step === "FIB_VOTE" ? "投票" : "寫說法"}`);
    } else {
      const n = (st.daily_items || []).length, done = Object.keys(st.daily_results || {}).length;
      steps = el("div.chip", st.step === "SUMMARY" ? "結算" : `已完成 ${done} / ${n} 題`);
    }
    if (refs.top) refs.top.remove();
    refs.top = ui.mount(el("div.topbar", [
      el("div.chip", { html: MODE_NAMES[mode()] || "" }),
      steps, el("div.grow"), APP.lantern(), APP.sound.button(),
      button("規則", APP.showRules, "small ghost"),
      button("回港口", () => ui.modal("回港口？", "<p>離開後就不能回到這一場。</p>",
        [{ text: "留下", cls: "ghost" }, { text: "回港口", danger: true, onclick: () => APP.api.leaveRoom() }]), "small ghost"),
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
      DAILY: "每日一橋：不看資料，每題用 1–2 句講清楚。",
      FIB_WRITE: "", FIB_VOTE: "",                 // 作答時不重複規則（client-ui §1.5 G8）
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
    panelShell(st.step === "AI_PENDING" ? "迷霧籠罩群島" : "等待中", null, [
      el("p", st.step === "AI_PENDING" ? aiText() : "等待其他人完成這一步……"),
      names.length ? el("p.sub", "還在進行：" + names.join("、")) : null,
      st.step === "AI_PENDING" ? el("p.sub", "判定在背景進行，最多約 15 秒；AI 不可用時會改為對照模式，場次不會卡住。") : null,
    ]);
  }

  // ---------------------------------------------------------------- 卡片面板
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

  function summaryPanel() {
    const { el, button } = ui;
    const st = S(), sc = st.score || {};
    if (refs.panel) refs.panel.remove();
    APP.world.setViewShift(0);
    const lines = learningLines();
    const fibRounds = Object.values(st.fib_results || {}).sort((a, b) => a.round - b.round);
    // 獎勵時刻（client-ui §1.6 F5）：第一行是這一場講對了什麼，數字在後；新獎章各有一段小演出（只播一次）
    const said = mode() === "fib"
      ? fibRounds.filter(res => res.my_vote === res.truth_option_id).map(res => res.correction && res.correction.name)
      : (st.daily_items || []).filter(it => ((st.daily_results || {})[it.item_id] || {}).verdict === "ok").map(it => ((it.prompt || "").match(/「(.+?)」/) || [])[1] || it.prompt);   // 題目是「用 1–2 句講清楚「重點」。」：只列重點
    const lu = st.learning_update || {};
    if (!refs.celebrated && (lu.new_badges || []).length) {
      refs.celebrated = true;
      lu.new_badges.forEach(b => APP.fx.celebrate("🏅", `新獎章：${b.name}`, TIERS[b.tier] || b.tier, "badge"));
    }
    const body = mode() === "fib" ? [
      el("h3", { style: { textAlign: "center", fontSize: "26px" } }, "🍻 吹牛大會散場！"),
      APP.fx.saidRight(said),
      el("div.row.between", [el("b", "📜 押中航海日誌"), el("span", `${sc.truth_hits ?? 0} / ${sc.rounds ?? 0} 輪`)]),
      el("div.row.between", [el("b", "🎣 騙到船長"), el("span", `${sc.fooled ?? 0} 人次`)]),
      el("div.row.between", [el("b", "🪙 贏得金幣（分數）"), el("b", String(sc.xp ?? 0))]),
      ...((sc.ranking || []).length > 1 ? [
        el("label", "🏆 今晚的吹牛榜（你和 AI 船長）"),
        ...sc.ranking.map((r, i) => el("div.row.between", { style: { padding: "2px 6px", background: r.me ? "rgba(255,215,122,.25)" : "transparent" } }, [
          el("span", `${["🥇", "🥈", "🥉"][i] || "　"} ${r.bot ? "🤖 " : ""}${r.name}${r.me ? "（你）" : ""}`),
          el("span.muted", `押中 ${r.truth_hits}・騙到 ${r.fooled}・${r.points} 枚金幣`)])),
      ] : []),
      el("label", "老船長的航海日誌（每一輪的正確說法）"),
      ...fibRounds.map(res => el("div.item.static", { html: `${res.my_vote === res.truth_option_id ? "🎯" : "📜"} ${ui.esc(res.correction.name)}：${ui.esc(res.correction.content)}` })),
    ] : [
      el("h3", { style: { textAlign: "center", fontSize: "26px" } }, "今天的橋完成了！"),
      APP.fx.saidRight(said),
      refs.grid = el("div", { style: { textAlign: "center", fontSize: "34px", letterSpacing: "4px" } }, sc.grid || ""),
      el("div.row.between", [el("b", "分數"), el("b", String(sc.xp ?? 0))]),
      button("📋 複製成績（不洩漏答案）", () => { try { navigator.clipboard.writeText(`拱心群島 每日一橋 ${sc.grid || ""}`); ui.toast("已複製。"); } catch (e) { ui.toast("無法複製。", "error"); } }, "small ghost"),
    ];
    refs.panel = ui.mount(el("div.scroll.fade-in", { style: { left: "50%", top: "50%", transform: "translate(-50%, -50%)", width: "min(480px, 92vw)", maxHeight: "82vh", overflowY: "auto" } }, [
      ...body,
      lines.length ? el("label", "學習紀錄") : null,
      lines.length ? el("div.item.static", { html: lines.map(ui.esc).join("<br>") }) : null,
      el("div", { style: { height: "10px" } }), button("回港口", () => APP.api.leaveRoom(), "wide"),
    ]));
  }

  // ----- 每日一橋：一題一張卡；寫完翻面看答案，結果方塊落進方格
  function dailyPanel() {
    const { el, button } = ui;
    const st = S(), items = st.daily_items || [], results = st.daily_results || {};
    // Server 先送 STEP=DAILY，下一則才送 DAILY_ITEMS：還沒收到（null）是「準備中」，收到空清單才是「今天沒有題目」
    if (!Array.isArray(st.daily_items)) {
      deckShell("📅 每日一橋", null, ui.el("div.deck", [ui.el("div.stack", [ui.el("div.cardx.in", [
        ui.el("div.cardhead", [ui.el("span.cardicon", "📅"), ui.el("div", [ui.el("div.cardtitle", "準備今天的題目……")])]),
      ])])]));
      return;
    }
    const d = draft("daily", { answers: {}, sent: {}, deck: {} });
    const v = d.get();
    const KIND = { lesson: ["🔁", "錯題再挑戰"], concept: ["📅", "到期複習"], practice: ["🌱", "練習"] };
    const grid = items.map(it => SQUARES[(results[it.item_id] || {}).verdict] || "⬜").join("");
    if (!items.length) { deckShell("📅 每日一橋", null, doneCard("🌤", "今天沒有題目", "今天沒有到期的複習，明天再來。")); return; }
    let node = null;
    const cards = items.map((it, i) => {
      const res = results[it.item_id], sent = !!v.sent[it.item_id];
      const [icon, kind] = KIND[it.kind] || ["📝", it.kind];
      return {
        key: it.item_id, icon, kicker: `第 ${i + 1} / ${items.length} 題・${kind}`, title: ui.esc(it.prompt), tone: res ? (res.verdict === "ok" ? "gold" : res.verdict === "wrong" ? "crack" : null) : null,
        hint: res ? null : "不看資料，用 1–2 句講清楚。",
        body: () => {
          if (res) return [
            el("div", { style: { textAlign: "center", fontSize: "44px" } }, [el("span.pop", SQUARES[res.verdict] || "")]),
            el("div", { style: { textAlign: "center", fontWeight: 700 } }, `${VERDICT_NAMES[res.verdict] || res.verdict}　+${res.points}`),
            v.answers[it.item_id] ? el("div.item.static", "你寫的：" + v.answers[it.item_id]) : null,
            // 不讓玩家自評：由 AI 判定，AI 連不上時由 Server 自動比對（v11.3）
            res.judge ? el("div.muted", { style: { textAlign: "center" } }, res.judge === "ai" ? "🤖 AI 判定" : `🔎 自動比對${res.feedback ? "：" + res.feedback : ""}`) : null,
            res.correction ? el("div.item.static", { style: { background: "#f2fbf4" } }, "✏️ " + res.correction) : null,
          ];
          if (sent) return [el("div.item.static", "你寫的：" + (v.answers[it.item_id] || "")), el("p.sub", "🌫 判定中……")];
          const area = el("textarea", { rows: 3, value: v.answers[it.item_id] || "", placeholder: "用自己的話講", maxLength: 160 });
          area.addEventListener("input", () => { v.answers[it.item_id] = area.value; d.set(v); });
          const go = button("📝 寫好了，送出", async () => {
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

  // ----- 吹牛大會：（上一輪揭曉卡）→ 酒館老闆出題 → 編冒險傳說；押金幣時傳說像發牌一樣攤在桌上
  /** 金幣：n 枚依序落下（.coin-drop），用在押注數與自己贏得的金幣。 */
  function coins(n, shift = 0) {
    return ui.el("span.coins", Array.from({ length: Math.min(n, 8) }, (_, i) =>
      ui.el("span.coin-drop", { style: { animationDelay: (500 + i * 110 - shift) + "ms" } }, "🪙")));
  }
  const revealAt = {};
  function fibRevealCard(res) {
    const { el } = ui;
    // 第一次畫出揭曉卡的時間；之後原地重畫時把經過的時間從動畫延遲扣掉，特效才不會被打斷或重播
    if (!revealAt[res.round]) revealAt[res.round] = performance.now();
    const shift = performance.now() - revealAt[res.round];
    const hit = res.my_vote === res.truth_option_id;
    const gain = [hit ? "押中航海日誌 +2" : null, res.fooled ? `騙到 ${res.fooled} 位船長 +${res.fooled}` : null].filter(Boolean);
    return {
      key: "reveal" + res.round, icon: hit ? "🎯" : res.fooled ? "🎣" : "💨", tone: res.points ? "gold" : null, kicker: `第 ${res.round} 輪揭曉`,
      title: res.points ? `贏得 ${res.points} 枚金幣` : "這一輪沒有贏到金幣",
      body: () => [
        res.points ? el("div.tav-gain", [coins(res.points, shift), el("span", gain.join("・"))]) : el("div.muted", "下一輪換個更像真的牛皮吧！"),
        el("div.choices", (res.options || []).map((o, i) => el("div.choice.dealt" + (o.is_truth ? ".tav-truth" : ".tav-busted"),
          { style: { animationDelay: `${i * 140 - shift}ms, ${700 + i * 140 - shift}ms`, cursor: "default", "--d": (700 + i * 140 - shift) + "ms" } }, [
            el("span", o.is_truth ? "📜" : "🍺"),
            el("div.ctext", [o.text, el("small", (o.is_truth ? "老船長的航海日誌" : o.votes ? `吹牛成功，騙到 ${o.votes} 枚金幣` : "牛皮吹破了")
              + ((o.ai_authors || []).length ? `・🤖 ${o.ai_authors.join("、")} 吹的` : "")
              + (o.option_id === res.my_vote ? "・你押的" : "")),
              o.is_truth || !o.why_wrong ? null : el("div.fib-why", `錯在哪：${o.why_wrong}`)]),      // uxredesign C5
            o.votes ? coins(o.votes, shift - 300) : el("b.muted", "0"),
            o.is_truth ? null : el("span.puffs", [0, 1, 2].map(k => el("i", { style: { animationDelay: `calc(var(--d) + ${k * 160}ms)` } }))),
          ]))),
        el("div.item.static", { style: { background: "#f2fbf4" } }, [el("b", "📜 航海日誌原文："), res.correction.content, el("div.muted", res.correction.source || "")]),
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
    if (sent) { deckShell("🍺 海盜酒館吹牛大會", null, doneCard("🍻", "你的傳說講完了", "等其他船長也吹完牛，大家就要押金幣了。")); return; }
    const cards = [];
    if (prev) cards.push(fibRevealCard(prev));
    // 出題與編傳說合成一張卡（client-ui §1.5 G8）：規則只在這裡說一句
    cards.push({
      key: "write", icon: "🏴‍☠️", kicker: `第 ${r.round || 1} / ${r.total || 1} 輪・你的冒險傳說`, title: ui.esc(writeTitle(r.prompt)),
      hint: "編一段<b>聽起來對、其實錯</b>的說法，騙到一位船長 +1。",
      body: () => {
        const area = el("textarea", { rows: 3, value: v.text, placeholder: "編一段聽起來很對、其實錯的說法", maxLength: 80 });
        const primer = r.primer ? el("div.fib-primer", `📖 ${r.primer}`) : null;      // 開場先給 2 句入門說明（uxredesign C5）
        area.addEventListener("input", () => { v.text = area.value; d.set(v); });
        return [primer, area, APP.cards.meter(area, 80, 4), APP.cards.starters(["其實主要是因為", "只有在……的時候", "剛好相反，", "一定會"], area)].filter(Boolean);
      },
      ready: () => (v.text.trim().length >= 4 ? true : "至少寫 4 個字。"),
    });
    const node = APP.deck({
      state: v.deck, cards, review: null,
      finish: { text: "🍺 拍桌講出來", onclick: async () => {
        const ok = await send("FIB_WRITE", { round: r.round, text: v.text.trim() }, "傳說講完了，等其他船長……");
        if (ok) { drafts["fibsent|" + r.round] = true; fibWritePanel(); }
        return ok;
      } },
    });
    deckShell("🍺 海盜酒館吹牛大會", null, node);
  }

  function fibVotePanel() {
    const { el } = ui;
    const st = S(), r = st.fib_round || {}, opts = (st.fib_options || {}).options || [], voted = drafts["fibvote|" + r.round];
    const d = draft("fibvote" + r.round, { pick: null, deck: {} });
    const v = d.get();
    if (voted) {
      const o = opts.find(x => x.option_id === voted);
      deckShell("🍺 海盜酒館吹牛大會", null, doneCard("🪙", "金幣押下去了", "等大家都押完就揭曉。", o ? el("div.item.static", "你押的：" + o.text) : null));
      return;
    }
    let node = null;
    const cards = [{
      key: "vote", icon: "📜", kicker: `第 ${r.round || 1} / ${r.total || 1} 輪・押金幣`, title: ui.esc(r.prompt || ""),
      hint: "只有一段是老船長的航海日誌，押中 +2。",
      body: () => [el("div.choices", opts.map((o, i) => el("div.choice.dealt" + (v.pick === o.option_id ? ".sel" : ""), {
        style: { animationDelay: (i * 120) + "ms", ...(o.mine ? { opacity: 0.5, cursor: "not-allowed" } : {}) },
        onclick: () => { if (o.mine) { ui.toast("這段是你吹的牛。"); return; } v.pick = o.option_id; d.set(v); node.refresh(); },
      }, [el("span", o.mine ? "🍺" : v.pick === o.option_id ? "🪙" : "📜"), el("div.ctext", [o.text, o.mine ? el("small", "你吹的") : null])])))],
      ready: () => (v.pick ? true : "先選一段。"),
    }];
    node = APP.deck({
      state: v.deck, cards, review: null,
      finish: { text: "🪙 押下金幣！", onclick: async () => {
        const ok = await send("FIB_VOTE", { round: r.round, option_id: v.pick }, "金幣押下去了，等其他船長……");
        if (ok) { drafts["fibvote|" + r.round] = v.pick; fibVotePanel(); }
        return ok;
      } },
    });
    deckShell("🪙 哪一段才是航海日誌？", null, node);
  }

  // ---------------------------------------------------------------- 分派
  function renderPanel() {
    const st = S();
    if (st.step === "SUMMARY") { summaryPanel(); return; }
    if (st.step === "DAILY") { dailyPanel(); return; }
    if (st.step === "FIB_WRITE") { fibWritePanel(); return; }
    if (st.step === "FIB_VOTE") { fibVotePanel(); return; }
    waitingPanel();
  }

  function renderVeil() {
    const st = S(), conn = APP.store.conn;
    if (conn === "reconnecting") ui.veil("🏮 與伺服器的連線中斷<br><span style='font-size:15px;opacity:.8'>正在重新連線，已輸入的內容會保留……</span>");
    else if (st.paused) {
      const p = st.pause || {};
      ui.veil(`⏸ 場次暫停<br><span style='font-size:15px;opacity:.8'>${p.user ? ui.esc(p.user) + " 離線了，" : "有人離線，"}等待重新連線${p.grace_sec ? `（寬限 ${p.grace_sec} 秒）` : ""}……</span>`);
    } else ui.veil(null);
  }

  /** 下一步提示（client-ui §1.5 G3）。 */
  function nextText() {
    const st = S();
    if (st.step === "SUMMARY") return "看看結算，再回港口";
    if (st.step === "AI_PENDING") return "等判定結果";
    if (!isActor()) return "等其他船長";
    return { DAILY: "每題用 1–2 句講清楚", FIB_WRITE: "編一段以假亂真的說法", FIB_VOTE: "押中老船長的航海日誌" }[st.step] || "";
  }

  function fullRender() {
    if (mode() === "fib") buildAvatars();
    renderTop();
    renderPanel();
    renderVeil();
    if (refs.status) refs.status.remove();
    refs.status = ui.mount(ui.el("div.status", { html: lastStatusBase() }));
    APP.world.setMist(S().step === "AI_PENDING");
    ui.nextStep(nextText());
  }

  APP.screens.game = {
    enter() {
      refs = {};
      concept = S().concept_id || concept;
      seenResults = Object.keys(S().fib_results || {}).length;     // 重新整理時不重播揭曉特效
      seenDaily = new Set(Object.keys(S().daily_results || {}));
      if (mode() !== "fib") APP.world.flyTo("game", 2200, { orbit: true });      // 吹牛大會：buildAvatars() 會走進酒館
      fullRender();
    },
    exit() {
      if (avatars && avatars.parent) avatars.parent.remove(avatars);
      if (tavern && tavern.parent) { tavern.parent.remove(tavern); APP.world.setIndoor(false); }
      avatars = null; tavern = null; concept = null; drafts = {}; seenResults = 0; seenDaily = null;
      APP.world.setMist(false);
      APP.world.setViewShift(0);
    },
    update(changed) {
      const st = S();
      if (changed.has("all")) { fullRender(); return; }
      if (changed.has("mode")) renderTop();
      if (changed.has("teams") && mode() === "fib") buildAvatars();
      if (changed.has("daily_results") && seenDaily) {               // 每日一橋：新的判定結果播答對／答錯（client-ui §1.6 F4）
        Object.entries(st.daily_results || {}).forEach(([id, r]) => {
          if (seenDaily.has(id)) return;
          seenDaily.add(id);
          APP.sound.play(r.verdict === "ok" ? "correct" : r.verdict === "wrong" ? "wrong" : "click");
        });
      }
      if (changed.has("fib_results") && mode() === "fib") {
        const all = Object.values(st.fib_results || {}).sort((a, b) => a.round - b.round);
        if (all.length > seenResults) { seenResults = all.length; revealFx(all[all.length - 1]); }
      }
      if (changed.has("step") || changed.has("actors")) {
        paintActors(); renderTop();
        status(lastStatusBase());
        APP.world.setMist(st.step === "AI_PENDING");
      }
      const panelKeys = ["step", "actors", "score", "learning_update", "ai_status",
                         "daily_items", "daily_results",
                         "fib_round", "fib_options", "fib_results"];
      if (panelKeys.some(k => changed.has(k))) { renderPanel(); renderTop(); }
      if (changed.has("ai_status")) status(lastStatusBase());
      ui.nextStep(nextText());
      if (changed.has("paused") || changed.has("pause") || changed.has("conn")) renderVeil();
    },
  };
})();
