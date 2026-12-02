/* 學習歷程：圖書塔。分頁：歷史（點選後看那一場的紀錄）、歷程（校準曲線）、獎章、複習（再挑戰）。
 * 築橋對戰與速橋已移除（v9）：過去的築橋場次仍可查看文字紀錄，但不再重播 3D 的橋。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui;
  APP.screens = APP.screens || {};

  const TIERS = { bronze: ["銅", "#c98a4b"], silver: ["銀", "#c7ced6"], gold: ["金", "#f0c24a"], single: ["達成", "#8ff0b0"] };
  const STAGE_NAMES = { novice: "新手", transition: "新手", expert: "熟練" };
  const MODE_NAMES = { expedition: "🏝️ 島嶼探險", hunt: "🕵️ 抓冒牌句", daily: "📅 每日一橋", fib: "🎭 真假大考驗",
                       bridge: "🌉 築橋對戰（舊）", solo: "🧭 速橋（舊）", group: "🌉 讀書會（舊）" };
  const REASONS = { point_ok: "一次講對", point_hint_ok: "用提示後講對", bet: "押注", chain: "因果鏈句", question: "提問", flag: "紅旗",
    repair: "修復", hunt: "抓冒牌句", daily: "每日一橋", review: "複習加給", fog: "迷霧講法（舊）", fog_clear: "迷霧沒有錯句（舊）",
    lesson: "錯題再挑戰（舊）", lesson_flip: "錯題翻轉（舊）", floor: "整場最低為 0", session: "場次（舊紀錄）" };
  const SQUARES = { ok: "🟩", partial: "🟨", wrong: "🟥" };
  APP.REASON_NAMES = REASONS;
  const VERDICT_NAMES = { ok: "✔ 正確", partial: "◐ 不完整", wrong: "✖ 錯誤", irrelevant: "無關", pending: "暫定" };
  const DUE = { waiting: "未到期", d1: "第 1 天再挑戰", d7: "第 7 天再挑戰" };

  let tab = "history", panel = null, replay = null;

  function calibrationChart(points) {
    const c = document.createElement("canvas");
    c.width = 680; c.height = 260;
    c.style.width = "100%";
    const ctx = c.getContext("2d"), W = c.width, H = c.height, pad = 34;
    const y = v => pad + (3 - v) / 6 * (H - pad * 2);
    ctx.fillStyle = "rgba(255,255,255,.45)"; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = "rgba(90,52,16,.25)"; ctx.fillStyle = "#5b4630"; ctx.font = "14px sans-serif";
    for (let v = -3; v <= 3; v++) { ctx.beginPath(); ctx.moveTo(pad, y(v)); ctx.lineTo(W - 10, y(v)); ctx.stroke(); ctx.fillText(String(v), 8, y(v) + 5); }
    ctx.setLineDash([6, 5]); ctx.strokeStyle = "#3f8f3a"; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(pad, y(1.5)); ctx.lineTo(W - 10, y(1.5)); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = "#3f8f3a"; ctx.fillText("準星門檻 1.5", W - 110, y(1.5) - 6);
    if (!points.length) { ctx.fillStyle = "#5b4630"; ctx.font = "18px sans-serif"; ctx.fillText("還沒有紀錄，玩一場就會出現。", W / 2 - 120, H / 2); return c; }
    const x = i => pad + (points.length === 1 ? (W - pad * 2) / 2 : i / (points.length - 1) * (W - pad - 30));
    ctx.strokeStyle = "#b5651d"; ctx.lineWidth = 3; ctx.beginPath();
    points.forEach((v, i) => (i ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v)))); ctx.stroke();
    points.forEach((v, i) => { ctx.fillStyle = v >= 1.5 ? "#3f8f3a" : "#b5651d"; ctx.beginPath(); ctx.arc(x(i), y(v), 6, 0, Math.PI * 2); ctx.fill(); });
    return c;
  }

  function renderPanel() {
    const { el, button } = ui;
    const L = APP.store.learning || {};
    const firstOpen = !panel;
    if (panel) panel.remove();
    const tabs = el("div.tabs", [["history", "歷史"], ["profile", "歷程"], ["badges", "獎章"], ["review", "複習"]].map(([k, name]) =>
      el("div.tab" + (tab === k ? ".on" : ""), { onclick: () => { tab = k; renderPanel(); } }, name)));
    let body;
    if (tab === "history") {
      const rows = L.history || [];
      body = rows.length ? el("div.list", rows.map(r => el("div.item", { onclick: () => { ui.toast("正在取出這一場的紀錄……"); APP.api.replay(r.session_id); } }, [
        el("div.row.between", [el("b", (r.ended_at || "").slice(0, 16).replace("T", " ")),
          el("span", ["expedition", "bridge", "solo", "group"].includes(r.mode) ? "★".repeat(r.stars || 0) + "☆".repeat(Math.max(0, 3 - (r.stars || 0))) : "")]),
        el("div.muted", `${MODE_NAMES[r.mode] || r.mode}　${r.pack_id}　分數 ${r.xp ?? 0}　▸ 點我看紀錄`),
      ]))) : el("p", "還沒有玩過的場次。");
    } else if (tab === "profile") {
      const p = L.profile || {};
      const reasons = Object.entries(p.xp_by_reason || {}).sort((a, b) => b[1] - a[1]);
      const max = Math.max(1, ...reasons.map(r => Math.abs(r[1])));
      body = el("div", [
        el("div.row.between", [el("b", `累計光點 ${p.total_xp ?? 0}`), el("span", `待複習 ${p.due_reviews ?? 0} 項`)]),
        el("label", "校準曲線（每場平均；只有你看得到，不作為成績）"), calibrationChart((p.calibration_curve || []).map(c => c.average)),
        el("label", "光點來源"),
        el("div.list", reasons.length ? reasons.map(([k, v]) => el("div", [el("div.row.between", [el("span", REASONS[k] || k), el("b", (v > 0 ? "+" : "") + v)]),
          el("div.bar", [el("i", { style: { width: `${Math.abs(v) / max * 100}%` } })])])) : [el("div.muted", "尚無")]),
        el("label", "各章節階段"),
        el("div.list", (p.stages || []).length ? p.stages.map(s => el("div.item.static", `${s.pack_id} / ${s.chapter_id}：${STAGE_NAMES[s.stage] || s.stage}${s.probe_passed ? "（已通過探測）" : ""}`))
          : [el("div.muted", "全部為新手")]),
      ]);
    } else if (tab === "badges") {
      const badges = (L.profile || {}).badges || [];
      body = el("div", { style: { display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(140px, 1fr))", gap: "10px" } }, badges.map(b => {
        const [tierName, color] = TIERS[b.tier] || ["未獲得", "#9a8f80"];
        return el("div.item.static", { style: { textAlign: "center", opacity: b.tier ? 1 : 0.6 } }, [
          el("div", { style: { width: "54px", height: "54px", margin: "2px auto 6px", borderRadius: "50%", border: "4px solid #6b4510",
            background: `radial-gradient(circle at 35% 35%, #fff8, ${color} 45%, #0003)`, boxShadow: b.tier ? `0 0 14px ${color}` : "none",
            display: "flex", alignItems: "center", justifyContent: "center", fontSize: "22px" } }, b.tier ? "🏅" : "🔒"),
          el("b", b.name), el("div.muted", `${tierName}　目前 ${b.value ?? 0}${b.next != null ? `／下一階 ${b.next}` : ""}`)]);
      }));
      if (!badges.length) body = el("p", "還沒有獎章資料。");
    } else {
      const r = L.review || {};
      const items = [
        ...(r.lessons || []).map(e => ({ text: `[${DUE[e.due] || e.due}] ${e.concept_id} / ${e.point_id}：${e.quote || "（沒寫到）"}`, pack: e.pack_id, cid: e.concept_id })),
        ...(r.concepts_due || []).map(c => ({ text: `[到期複習] ${c.concept_id}`, pack: c.pack_id, cid: c.concept_id })),
      ];
      body = el("div", [
        el("p.sub", "錯題本：押 2–3 箱卻沒講對的重點，第 1、7 天再挑戰。到期的概念依 1→3→7→14→30 天複習。"),
        items.length ? el("div.list", items.map(it => el("div.item.static.row.between", [el("span.grow", it.text),
          button("再挑戰", () => APP.dailyDialog(), "small")]))) : el("p", "目前沒有要複習的項目。"),
      ]);
    }
    panel = ui.mount(el("div.scroll" + (firstOpen ? ".fade-in" : ""), { style: { left: "18px", top: "70px", width: "min(560px, 54vw)", maxHeight: "calc(100vh - 100px)", display: "flex", flexDirection: "column" } }, [
      el("h3", "📚 圖書塔：學習歷程"), tabs, el("div.body", body)]));
    APP.world.setViewShift(-(Math.min(560, window.innerWidth * 0.54) / 2 + 9));
  }

  // ---------------------------------------------------------------- 舊的築橋場次：文字紀錄（不再重播 3D 的橋）
  function showBridgeRecord(data, index) {
    const { el, button } = ui;
    replay = { data, index };
    const c = data.concepts[index];
    if (!c) return;
    if (panel) { panel.remove(); panel = null; }
    const vm = {}; (c.verdicts || []).forEach(v => { vm[v.stone_id] = v; });
    const lines = [];
    for (const team of ["A", "B"]) {
      ((c.bridges || {})[team] || []).forEach(s => {
        const v = vm[s.stone_id] || { verdict: "pending" };
        lines.push(el("div.item.static", { html: `${team} 隊 <span class="tag v-${v.verdict}">${VERDICT_NAMES[v.verdict] || v.verdict}</span> ${s.chain ? "⛓ " : ""}${ui.esc(s.text)}`
          + (s.author ? `<span class="muted">（${ui.esc(s.author)}）</span>` : "") + (v.correction ? `<br>✏️ 更正：${ui.esc(v.correction)}` : "") }));
      });
    }
    const sc = data.score || {};
    panel = ui.mount(el("div.scroll.fade-in", { style: { right: "18px", top: "70px", width: "min(420px, 44vw)", maxHeight: "calc(100vh - 100px)", display: "flex", flexDirection: "column" } }, [
      el("h3", `築橋紀錄：${c.title || c.concept_id}`),
      el("div.sub", `亮度 ${Math.round(sc.brightness || 0)} / ${sc.max || 0}　${"★".repeat(sc.stars || 0)}　（築橋對戰已停止；這是過去的紀錄）`),
      data.concepts.length > 1 ? el("div.tabs", data.concepts.map((cc, i) => el("div.tab" + (i === index ? ".on" : ""), { onclick: () => showBridgeRecord(data, i) }, cc.title || cc.concept_id))) : null,
      el("div.body", el("div.list", lines.length ? lines : [el("p", "沒有紀錄。")])),
      el("div", { style: { height: "10px" } }),
      button("📚 回圖書塔", () => { replay = null; renderPanel(); }, "wide"),
    ]));
    APP.world.setViewShift(Math.min(420, window.innerWidth * 0.44) / 2 + 9);
  }

  /** 島嶼探險：那座島上每一趟的航海日誌（expedition §9）。 */
  function showExpeditionRecord(data) {
    const { el, button } = ui;
    replay = { data, index: 0 };
    if (panel) { panel.remove(); panel = null; }
    const lines = [];
    (data.visits || []).forEach((v, i) => {
      const e = v.expedition || {}, ex = e.exploration || {};
      lines.push(el("div.item.static", { style: { background: "rgba(120,80,20,.12)" } }, [
        el("b", `第 ${i + 1} 趟　${(v.ended_at || "").slice(0, 16).replace("T", " ")}`),
        el("div.muted", `${e.cleared ? "🏆 通關　" + "★".repeat(v.stars || 0) : "探索中"}　探索 ${ex.done ?? "?"}/${ex.total ?? "?"}　燈火 +${v.xp ?? 0}　答了 ${e.answers ?? (v.log || []).length} 題`)]));
      (v.log || []).forEach(r => lines.push(el("div.item.static", { html:
        `${SQUARES[r.verdict] || "⬜"} <small>信心 ${r.level}</small> ${ui.esc(r.prompt || "")}`
        + (r.answer ? `<br><span class="muted">你的回答：${ui.esc(r.answer)}</span>` : "")
        + (r.verdict !== "ok" && r.correction ? `<br>✏️ ${ui.esc(r.correction)}${r.source ? `<span class="muted">（${ui.esc(r.source)}）</span>` : ""}` : "") })));
    });
    panel = ui.mount(el("div.scroll.fade-in", { style: { right: "18px", top: "70px", width: "min(440px, 46vw)", maxHeight: "calc(100vh - 100px)", display: "flex", flexDirection: "column" } }, [
      el("h3", "🏝️ 航海日誌"), el("div.body", el("div.list", lines.length ? lines : [el("p", "沒有紀錄。")])),
      el("div", { style: { height: "10px" } }),
      button("📚 回圖書塔", () => { replay = null; renderPanel(); }, "wide"),
    ]));
    APP.world.setViewShift(Math.min(440, window.innerWidth * 0.46) / 2 + 9);
  }

  /** 抓冒牌句與每日一橋沒有橋，顯示各輪或各題的結果。 */
  function showSoloRecord(data) {
    const { el, button } = ui;
    replay = { data, index: 0 };
    if (panel) { panel.remove(); panel = null; }
    let lines;
    if (data.mode === "hunt") {
      lines = (data.rounds || []).map(r => el("div.item.static", { html: `<b>第 ${r.round} 輪</b>　${r.points >= 0 ? "+" : ""}${r.points}<br>` +
        r.sentences.map(s => `${s.is_error ? "🎭" : "・"} ${ui.esc(s.text)}${(r.picked || []).includes(s.sentence_id) ? " 🚩" : ""}`).join("<br>") }));
    } else {
      lines = (data.items || []).map(it => {
        const res = it.result || {};
        return el("div.item.static", { html: `${SQUARES[res.verdict] || "⬜"} <b>${ui.esc(it.prompt || "")}</b><br>${ui.esc(it.answer || "")}`
          + (res.correction ? `<br>✏️ ${ui.esc(res.correction)}` : "") });
      });
    }
    panel = ui.mount(el("div.scroll.fade-in", { style: { right: "18px", top: "70px", width: "min(400px, 42vw)", maxHeight: "calc(100vh - 100px)", display: "flex", flexDirection: "column" } }, [
      el("h3", MODE_NAMES[data.mode] || data.mode), el("div.body", el("div.list", lines.length ? lines : [el("p", "沒有紀錄。")])),
      el("div", { style: { height: "10px" } }),
      button("📚 回圖書塔", () => { replay = null; renderPanel(); }, "wide"),
    ]));
  }

  APP.screens.learning = {
    enter() {
      const { el, button } = ui;
      tab = APP.learningTabNext || "history"; APP.learningTabNext = null; replay = null;
      APP.world.flyTo("learning", 2200);
      ui.mount(el("div.topbar", [
        el("div.chip", { html: `📚 圖書塔　<b style="color:#ffd77a">${ui.esc(APP.store.state.user || "")}</b>` }), el("div.grow"),
        APP.lantern(), button("規則", APP.showRules, "small ghost"), button("⚓ 回港口", () => APP.api.showScreen("lobby"), "small"),
      ]));
      renderPanel();
      APP.api.loadLearning();
    },
    exit() { panel = null; APP.world.setViewShift(0); },
    onLearning() { if (!replay) renderPanel(); },
    onReplay(data) {
      if (data && data.mode === "expedition") showExpeditionRecord(data);
      else if (data && ["hunt", "daily"].includes(data.mode)) showSoloRecord(data);
      else if (data && (data.concepts || []).length) showBridgeRecord(data, 0);
      else ui.toast("這一場沒有可以重播的內容。", "error");
    },
    update() {},
  };
})();
