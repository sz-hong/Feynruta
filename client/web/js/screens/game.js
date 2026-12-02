/* 遊戲畫面：抓冒牌句、每日一橋（單人）與真假大考驗（多人）的卡片面板與結算。
 * 築橋對戰與速橋已在 v9 移除（specs/expedition.md §15）；島嶼探險在 screens/explore.js。
 * 所有送出都經 APP.api.send → Python 合法性檢查 → Server（interfaces §6.9）。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui;
  APP.screens = APP.screens || {};

  const MODE_NAMES = { hunt: "🕵️ 抓冒牌句", daily: "📅 每日一橋", fib: "🎭 真假大考驗" };
  const DIFF_NAMES = { easy: "簡單", normal: "普通", hard: "困難" };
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

  // ---------------------------------------------------------------- 3D：島上的小人（真假大考驗）
  function buildAvatars() {
    if (avatars) APP.world.scene.remove(avatars);
    avatars = APP.buildAvatars(S().teams || {}, 0, me());
    paintActors();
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
    if (mode() === "hunt") {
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
      el("div.chip", { html: MODE_NAMES[mode()] || "" }),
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
    if (st.step === "SUMMARY") { summaryPanel(); return; }
    if (st.step === "HUNT") { huntPanel(); return; }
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

  function fullRender() {
    if (mode() === "fib") buildAvatars();
    renderTop();
    renderPanel();
    renderVeil();
    if (refs.status) refs.status.remove();
    refs.status = ui.mount(ui.el("div.status", { html: lastStatusBase() }));
    APP.world.setMist(S().step === "AI_PENDING");
  }

  APP.screens.game = {
    enter() {
      refs = {};
      concept = S().concept_id || concept;
      APP.world.flyTo("game", 2200, { orbit: true });
      fullRender();
    },
    exit() {
      if (avatars && avatars.parent) avatars.parent.remove(avatars);
      avatars = null; concept = null; drafts = {};
      APP.world.setMist(false);
      APP.world.setViewShift(0);
    },
    update(changed) {
      const st = S();
      if (changed.has("all")) { fullRender(); return; }
      if (changed.has("mode")) renderTop();
      if (changed.has("teams") && mode() === "fib") buildAvatars();
      if (changed.has("step") || changed.has("actors")) {
        paintActors(); renderTop();
        status(lastStatusBase());
        APP.world.setMist(st.step === "AI_PENDING");
      }
      const panelKeys = ["step", "actors", "score", "learning_update", "ai_status",
                         "hunt_round", "hunt_results", "daily_items", "daily_results", "recall_checks",
                         "fib_round", "fib_options", "fib_results"];
      if (panelKeys.some(k => changed.has(k))) { renderPanel(); renderTop(); }
      if (changed.has("ai_status")) status(lastStatusBase());
      if (changed.has("paused") || changed.has("pause") || changed.has("conn")) renderVeil();
    },
  };
})();
