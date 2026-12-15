/* 學習歷程：圖書塔。分頁：歷史（點選後看那一場的紀錄）、歷程（信心校準、分數來源、章節階段）、獎章、複習（再挑戰）。
 * 築橋對戰與速橋已移除（v9）：過去的築橋場次仍可查看文字紀錄，但不再重播 3D 的橋。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui;
  APP.screens = APP.screens || {};

  const TIERS = { bronze: ["銅", "#c98a4b"], silver: ["銀", "#c7ced6"], gold: ["金", "#f0c24a"], single: ["達成", "#8ff0b0"] };
  const STAGE_NAMES = { novice: "新手", transition: "新手", expert: "熟練" };
  const MODE_NAMES = { expedition: "🏝️ 島嶼探險", hunt: "🕵️ 抓冒牌句（舊）", daily: "📅 每日一橋", fib: "🍺 海盜酒館吹牛大會", naval: "⚓ 海上砲戰", race: "🏆 寶藏競速（舊）",
                       bridge: "🌉 築橋對戰（舊）", solo: "🧭 速橋（舊）", group: "🌉 讀書會（舊）" };
  // 分數來源：現行的模式各一行；築橋時代（v9 前）的各種來源合成一行「舊紀錄」
  const REASONS = { expedition: "🏮 島嶼探險的燈火", hunt: "🕵️ 抓冒牌句（舊）", daily: "📅 每日一橋",
    fib_truth: "🍺 吹牛大會：押中航海日誌", fib_fool: "🍺 吹牛大會：騙到別的船長", naval: "⚓ 海上砲戰：命中＋修船", naval_win: "⚓ 海上砲戰獲勝",
    race: "🏆 寶藏競速的分數（舊）", race_win: "🏆 寶藏競速第一名（舊）",
    review: "📚 複習加給", floor: "整場最低為 0" };
  const LEGACY = "🌉 築橋時代的分數（舊紀錄）";
  const OLD_REASONS = { point_ok: "一次講對", point_hint_ok: "用提示後講對", bet: "押注", chain: "因果鏈句", question: "提問", flag: "紅旗",
    repair: "修復", fog: "迷霧講法", fog_clear: "迷霧沒有錯句", lesson: "錯題再挑戰", lesson_flip: "錯題翻轉", session: "場次" };
  const BADGE_HINTS = {
    sharpshooter: "信心選得準：最近幾題的信心校準平均 ≥ 1.5", architect: "村民的委託一次就答對", causal: "遺跡一次就修好（因果順序排對）",
    digger: "互問時出「為什麼」題，而且對方答對", hawkeye: "一次就驅散迷霧怪（指出錯句）", flag_accuracy: "關主戰選信心 3 的題目答對率",
    rebuilder: "在老學者那裡修正錯題", fog_hunter: "吹牛大會押中老船長的航海日誌（含舊的抓冒牌句命中）", daily: "完成每日一橋的天數（同一天只算一次）",
    guardian: "概念的複習間隔拉長到 14 天", flipper: "錯題第 7 天再挑戰仍然正確", all_lit: "三星通關一座島" };
  const SQUARES = { ok: "🟩", partial: "🟨", wrong: "🟥" };
  APP.REASON_NAMES = REASONS;
  const VERDICT_NAMES = { ok: "✔ 正確", partial: "◐ 不完整", wrong: "✖ 錯誤", irrelevant: "無關", pending: "暫定" };
  const DUE = { waiting: "未到期", d1: "第 1 天再挑戰", d7: "第 7 天再挑戰" };

  let tab = "history", panel = null, replay = null;

  // 主題包、章節、概念的名稱（GET /packs）；拿不到時退回代號
  const packOf = id => (APP.store.packs || []).find(p => p.pack_id === id);
  const packTitle = id => (packOf(id) || {}).title || id;
  const conceptTitle = (pid, cid) => (((packOf(pid) || {}).concepts || []).find(c => c.concept_id === cid) || {}).title || cid;
  const chapterTitle = (pid, ch) => (((packOf(pid) || {}).chapters || []).find(c => c.chapter_id === ch) || {}).title || ch;

  /** 獎章進度：準星是「最近 N 題的平均」，插旗準確是答對率，其他是次數。 */
  function badgeProgress(b) {
    const v = b.value ?? 0;
    if (b.code === "sharpshooter") return `最近平均 ${v}${b.next != null ? `／下一階：最近 ${b.next} 題平均 ≥ 1.5` : ""}`;
    if (b.code === "flag_accuracy") return `答對率 ${Math.round(v * 100)}%${b.next != null ? `／下一階 ${Math.round(b.next * 100)}%` : ""}`;
    return `目前 ${v}${b.next != null ? `／下一階 ${b.next}` : ""}`;
  }

  function calibrationChart(points) {
    const c = document.createElement("canvas");
    c.width = 680; c.height = 220;
    c.style.width = "100%";
    const ctx = c.getContext("2d"), W = c.width, H = c.height, pad = 34;
    const y = v => pad + (3 - v) / 6 * (H - pad * 2);
    ctx.fillStyle = "rgba(255,255,255,.45)"; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = "rgba(90,52,16,.25)"; ctx.fillStyle = "#5b4630"; ctx.font = "14px sans-serif";
    for (let v = -3; v <= 3; v++) { ctx.beginPath(); ctx.moveTo(pad, y(v)); ctx.lineTo(W - 10, y(v)); ctx.stroke(); ctx.fillText(String(v), 8, y(v) + 5); }
    ctx.setLineDash([6, 5]); ctx.strokeStyle = "#3f8f3a"; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(pad, y(1.5)); ctx.lineTo(W - 10, y(1.5)); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = "#3f8f3a"; ctx.fillText("準星門檻 1.5", pad + 6, y(1.5) - 6);
    if (!points.length) { ctx.fillStyle = "#5b4630"; ctx.font = "18px sans-serif"; ctx.fillText("還沒有紀錄，玩一場就會出現。", W / 2 - 120, H / 2); return c; }
    const x = i => pad + (points.length === 1 ? (W - pad * 2) / 2 : i / (points.length - 1) * (W - pad - 30));
    ctx.strokeStyle = "#b5651d"; ctx.lineWidth = 3; ctx.beginPath();
    points.forEach((v, i) => (i ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v)))); ctx.stroke();
    points.forEach((v, i) => { ctx.fillStyle = v >= 1.5 ? "#3f8f3a" : "#b5651d"; ctx.beginPath(); ctx.arc(x(i), y(v), 6, 0, Math.PI * 2); ctx.fill(); });
    return c;
  }

  // ------------------------------------------------------------------ 開放式學習者模型（expedition §9.2）
  // 學生看得到系統怎麼看自己：每個概念掌握到哪裡、六種題型各自的答對率（Bull & Kay, 2007、2013；Sailer et al., 2017 的表現圖表）
  const LEVELS = {
    new: { name: "還沒探索", color: "#b9b2a3", icon: "🌫️" }, sprout: { name: "萌芽", color: "#e0894a", icon: "🌱" },
    growing: { name: "成長中", color: "#e8c04a", icon: "🌿" }, mastered: { name: "掌握", color: "#4fa35a", icon: "🌳" },
  };
  const SKILL_NAMES = { talk: "講", fog: "拆", chain: "因果鏈", quiz: "快問快答", scenario: "應用", peer: "互問" };

  function conceptMap(model) {
    const { el } = ui;
    const rows = (model && model.concepts) || [];
    const byKey = new Map(rows.map(c => [c.pack_id + "|" + c.concept_id, c]));
    // 玩過的主題包：把整包的概念都列出來，沒答過的顯示「還沒探索」
    const packIds = [...new Set(rows.map(c => c.pack_id))];
    if (!packIds.length) return el("div.muted", "還沒有紀錄，去島上答幾題，地圖就會亮起來。");
    const tile = (pid, c) => {
      const m = byKey.get(pid + "|" + c.concept_id) || { answered: 0, rate: 0, level: "new", open_lessons: 0, interval_level: 0 };
      const lv = LEVELS[m.level] || LEVELS.new;
      const tip = m.answered
        ? [`答過 ${m.answered} 題，答對 ${Math.round(m.rate * 100)}%`,
           m.next_due ? (m.due ? "現在就該複習" : `下次複習 ${String(m.next_due).slice(5, 10).replace("-", "/")}`) : null,
           m.open_lessons ? `錯題本裡還有 ${m.open_lessons} 題` : null].filter(Boolean).join("・")
        : "還沒答過這個概念";
      return el("div.lm-tile", { style: { borderColor: lv.color }, title: tip }, [
        el("div.lm-isle", { style: { background: lv.color } }, [el("span", lv.icon), m.due ? el("i.lm-due", "複習") : null]),
        el("b", conceptTitle(pid, c.concept_id)),
        el("div.lm-meta", m.answered ? `${lv.name}・${Math.round(m.rate * 100)}%` : lv.name),
        el("div.lm-tip", tip),
      ]);
    };
    return el("div", packIds.map(pid => {
      const pk = packOf(pid);
      const all = pk && pk.concepts ? pk.concepts : rows.filter(c => c.pack_id === pid);
      const chapters = pk && pk.chapters ? pk.chapters : [{ chapter_id: null, title: "" }];
      return el("div.lm-pack", [
        el("div.lm-packname", packTitle(pid)),
        ...chapters.map(ch => {
          const list = all.filter(c => !ch.chapter_id || c.chapter_id === ch.chapter_id);
          return list.length ? el("div", [ch.title ? el("div.muted", ch.title) : null, el("div.lm-grid", list.map(c => tile(pid, c)))]) : null;
        }),
      ]);
    }));
  }

  /** 六種題型的雷達圖：答過的題型畫答對率，沒答過的畫成灰點。 */
  function skillRadar(model) {
    const skills = (model && model.skills) || [];
    const c = document.createElement("canvas");
    c.width = 440; c.height = 340;
    c.style.width = "min(100%, 440px)";
    c.className = "lm-radar";
    const ctx = c.getContext("2d"), cx = 220, cy = 172, R = 118, n = skills.length || 6;
    const ang = i => -Math.PI / 2 + i * 2 * Math.PI / n;
    const pt = (i, r) => [cx + Math.cos(ang(i)) * r, cy + Math.sin(ang(i)) * r];
    ctx.fillStyle = "rgba(255,255,255,.45)"; ctx.fillRect(0, 0, c.width, c.height);
    ctx.strokeStyle = "rgba(90,52,16,.22)"; ctx.lineWidth = 1;
    [0.25, 0.5, 0.75, 1].forEach(k => {
      ctx.beginPath();
      for (let i = 0; i <= n; i++) { const [x, y] = pt(i % n, R * k); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); }
      ctx.stroke();
    });
    ctx.font = "600 15px sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    skills.forEach((s, i) => {
      const [x, y] = pt(i, R);
      ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(x, y); ctx.stroke();
      const [lx, ly] = pt(i, R + 26);
      ctx.fillStyle = s.answered ? "#5b4630" : "#a99c88";
      ctx.fillText(SKILL_NAMES[s.qtype] || s.qtype, lx, ly - 7);
      ctx.font = "13px sans-serif";
      ctx.fillText(s.answered ? `${Math.round(s.rate * 100)}%・${s.answered} 題` : "還沒答過", lx, ly + 10);
      ctx.font = "600 15px sans-serif";
    });
    const done = skills.map((s, i) => [s, i]).filter(([s]) => s.answered);
    if (done.length >= 3) {
      ctx.beginPath();
      skills.forEach((s, i) => { const [x, y] = pt(i, R * (s.answered ? s.rate : 0)); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
      ctx.closePath();
      ctx.fillStyle = "rgba(181,101,29,.28)"; ctx.fill();
      ctx.strokeStyle = "#b5651d"; ctx.lineWidth = 2.5; ctx.stroke();
    }
    done.forEach(([s, i]) => { const [x, y] = pt(i, R * s.rate); ctx.fillStyle = "#b5651d"; ctx.beginPath(); ctx.arc(x, y, 5, 0, Math.PI * 2); ctx.fill(); });
    if (done.length < 3) {
      ctx.fillStyle = "#5b4630"; ctx.font = "15px sans-serif";
      ctx.fillText("答過三種以上的題型，就會畫出你的形狀", cx, cy);
    }
    return c;
  }

  function weakest(model) {
    const s = ((model && model.skills) || []).filter(k => k.answered >= 3).sort((a, b) => a.rate - b.rate)[0];
    const c = ((model && model.concepts) || []).filter(k => k.answered && k.level !== "mastered").sort((a, b) => a.rate - b.rate)[0];
    const tips = [];
    if (c) tips.push(`下一步可以多練「${conceptTitle(c.pack_id, c.concept_id)}」（答對 ${Math.round(c.rate * 100)}%）`);
    if (s && s.rate < 0.7) tips.push(`「${SKILL_NAMES[s.qtype] || s.qtype}」這種題型目前最弱（${Math.round(s.rate * 100)}%）`);
    return tips.length ? ui.el("div.lm-next", "🧭 " + tips.join("；") + "。") : null;
  }

  /** 圖書塔「歷程」：跨趟、依主題包的個人分析（GET /me/profile → learner_model.expedition_analysis，SPEC-EXP-LEARN §6）。
   * 沒有這個欄位（舊 Server、沒玩過擴充房）就不顯示；跨趟沒有「全島成果」，不列。 */
  function expeditionAnalysis(lm) {
    const all = lm && lm.expedition_analysis;
    if (!all || typeof all !== "object" || !APP.expAnalysis) return null;
    const parts = Object.entries(all).map(([pk, a]) => {
      const n = APP.expAnalysis.render(a, { conceptName: cid => conceptTitle(pk, cid) });
      return n ? ui.el("div.an-pack", [ui.el("div.an-title", `🏝️ ${packTitle(pk)}`), n]) : null;
    }).filter(Boolean);
    return parts.length ? ui.el("div", [ui.el("label", "探險個人分析（跨趟；只有你看得到）"), ...parts]) : null;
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
        el("div.muted", `${MODE_NAMES[r.mode] || r.mode}　${packTitle(r.pack_id)}　${r.mode === "expedition" ? "燈火 +" : "分數 "}${r.xp ?? 0}　▸ 點我看紀錄`),
      ]))) : el("p", "還沒有玩過的場次。");
    } else if (tab === "profile") {
      const p = L.profile || {};
      const merged = {};
      Object.entries(p.xp_by_reason || {}).forEach(([k, v]) => {
        const name = REASONS[k] || (k in OLD_REASONS ? LEGACY : k);
        merged[name] = (merged[name] || 0) + v;
      });
      const reasons = Object.entries(merged).filter(([, v]) => v).sort((a, b) => b[1] - a[1]);
      const max = Math.max(1, ...reasons.map(r => Math.abs(r[1])));
      const played = Object.entries(p.mode_counts || {}).sort((a, b) => b[1] - a[1])
        .map(([m, n]) => `${MODE_NAMES[m] || m} ${n} ${m === "expedition" ? "趟" : "場"}`).join("　");
      body = el("div", [
        el("div.row.between", [el("b", `累計分數 ${p.total_xp ?? 0}`), el("span", `待複習 ${p.due_reviews ?? 0} 項`)]),
        played ? el("div.muted", `玩過：${played}`) : null,
        el("label", "我的概念地圖（系統眼中你對每個概念掌握到哪裡；滑過看細節）"),
        el("div.muted", "🌫️ 還沒探索　🌱 萌芽（答對 < 50%）　🌿 成長中　🌳 掌握（答對 ≥ 80%、答過 3 題、通過一次間隔複習）"),
        conceptMap(p.learner_model),
        weakest(p.learner_model),
        expeditionAnalysis(p.learner_model),
        el("label", "題型雷達（島上六種題型各自的答對率）"),
        skillRadar(p.learner_model),
        el("label", "信心校準（每一趟的平均；只有你看得到，不作為成績）"),
        el("div.muted", "每一題答完都會選信心 1–3：答對得 +1／+2／+3，答錯得 0／−1／−3。平均 ≥ 1.5 代表你知道自己會什麼、不會什麼。"),
        calibrationChart((p.calibration_curve || []).map(c => c.average)),
        el("label", "分數來源"),
        el("div.list", reasons.length ? reasons.map(([k, v]) => el("div", [el("div.row.between", [el("span", k), el("b", (v > 0 ? "+" : "") + v)]),
          el("div.bar", [el("i", { style: { width: `${Math.abs(v) / max * 100}%` } })])])) : [el("div.muted", "還沒有分數，去島上答幾題吧。")]),
        el("label", "各章節階段（同一章最近 3 個概念答對 70% 以上升為熟練）"),
        el("div.list", (p.stages || []).length ? p.stages.map(s => el("div.item.static.row.between", [
          el("span", `${packTitle(s.pack_id)}・${chapterTitle(s.pack_id, s.chapter_id)}`),
          el("b", `${s.stage === "expert" ? "🌟 " : "🌱 "}${STAGE_NAMES[s.stage] || s.stage}${s.probe_passed ? "（已通過探測）" : ""}`)]))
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
          el("b", b.name), BADGE_HINTS[b.code] ? el("div", { style: { fontSize: "12px", margin: "2px 0" } }, BADGE_HINTS[b.code]) : null,
          el("div.muted", `${tierName}　${badgeProgress(b)}`)]);
      }));
      if (!badges.length) body = el("p", "還沒有獎章資料。");
    } else {
      const r = L.review || {};
      const items = [
        ...(r.lessons || []).map(e => ({ text: `[${DUE[e.due] || e.due}] ${conceptTitle(e.pack_id, e.concept_id)}：你當時答「${e.quote || "（沒寫到）"}」${e.bet_level ? `（信心 ${e.bet_level}）` : ""}`,
          pack: e.pack_id, cid: e.concept_id, due: e.due })),
        ...(r.concepts_due || []).map(c => ({ text: `[到期複習] ${conceptTitle(c.pack_id, c.concept_id)}`, pack: c.pack_id, cid: c.concept_id, due: "due" })),
      ];
      body = el("div", [
        el("p.sub", "錯題本：信心選 2–3 卻答錯的題目，第 1、7 天再挑戰。到期的概念依 1→3→7→14→30 天複習。按「再挑戰」會開一場每日一橋。"),
        items.length ? el("div.list", items.map(it => el("div.item.static.row.between", [el("span.grow", it.text),
          it.due === "waiting" ? el("span.muted", "還沒到期") : button("再挑戰", () => APP.dailyDialog(), "small")]))) : el("p", "目前沒有要複習的項目。"),
      ]);
    }
    panel = ui.mount(el("div.scroll" + (firstOpen ? ".fade-in" : ""), { style: { left: "18px", top: "100px", width: "min(560px, 54vw)", maxHeight: "calc(100vh - 120px)", display: "flex", flexDirection: "column" } }, [
      el("div.row.between", [el("h3", { style: { margin: 0 } }, "📚 圖書塔"), button("← 回港口", () => APP.api.showScreen("lobby"), "small ghost")]),
      tabs, el("div.body", body)]));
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

  const TALK_TAGS = { retell: "修・再講一次", followup: "被問・村民反問" };      // expedition §4.2
  /** 島嶼探險：那座島上每一趟的探險紀錄（expedition §9）。 */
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
      // 當趟的個人分析（visits[].expedition.analysis；已結算的保留當時結果）。舊報告沒有就略過
      const an = APP.expAnalysis && APP.expAnalysis.render(e.analysis, { conceptName: cid => conceptTitle(data.pack_id, cid) });
      if (an) lines.push(an);
      (v.log || []).forEach(r => lines.push(el("div.item.static", { html:
        `${SQUARES[r.verdict] || "⬜"} <small>${TALK_TAGS[r.qtype] ? TALK_TAGS[r.qtype] : `信心 ${r.level}`}</small>`
        + (r.repaired ? ' <b style="color:#2f8a4f">✨ 已修正</b>' : "") + ` ${ui.esc(r.prompt || "")}`
        + (r.original ? `<br><span class="muted">你原本說的：${ui.esc(r.original)}</span>` : "")
        + (r.answer ? `<br><span class="muted">${r.original ? "你現在說的" : "你的回答"}：${ui.esc(r.answer)}</span>` : "")
        + (r.verdict !== "ok" && r.correction ? `<br>✏️ ${ui.esc(r.correction)}${r.source ? `<span class="muted">（${ui.esc(r.source)}）</span>` : ""}` : "") })));
    });
    panel = ui.mount(el("div.scroll.fade-in", { style: { right: "18px", top: "70px", width: "min(440px, 46vw)", maxHeight: "calc(100vh - 100px)", display: "flex", flexDirection: "column" } }, [
      el("h3", "🏝️ 探險紀錄"), el("div.body", el("div.list", lines.length ? lines : [el("p", "沒有紀錄。")])),
      el("div", { style: { height: "10px" } }),
      button("📚 回圖書塔", () => { replay = null; renderPanel(); }, "wide"),
    ]));
    APP.world.setViewShift(Math.min(440, window.innerWidth * 0.46) / 2 + 9);
  }

  /** 每日一橋、海上砲戰與舊的抓冒牌句、寶藏競速沒有橋，顯示各輪或各題的結果。 */
  function showSoloRecord(data) {
    const { el, button } = ui;
    replay = { data, index: 0 };
    if (panel) { panel.remove(); panel = null; }
    let lines;
    if (data.mode === "naval") {
      const SHIP = { A: "🟥 紅帆號", B: "🟦 藍鯨號" }, ships = data.ships || {};
      const reason = { sunk: "打沉了對方", time: "時間到比血量", forfeit: "對方全員離開" }[data.reason] || "";
      lines = [el("div.item.static", { html: `<b>${data.winner ? `${SHIP[data.winner]}獲勝` : "平手"}</b>　${reason}<br>`
        + ["A", "B"].map(t => `${SHIP[t]} ❤️ ${(ships[t] || {}).hp ?? "?"}/${(ships[t] || {}).max_hp ?? "?"}`).join("　") })];
      (data.leaderboard || []).forEach(r => lines.push(el("div.item.static",
        `${SHIP[r.team] || ""}　${r.user}　💥${r.damage}・🔧${r.healed}・🔥−${r.self_damage}・答對 ${r.correct}/${r.answers}`)));
      const KIND = { shot: "💥 命中", repair: "🔧 修船", misfire: "🔥 炸膛" };
      const ev = (data.events || []).filter(e => e.amount);
      if (ev.length) lines.push(el("div.item.static", { html: "<b>戰況</b><br>" + ev.slice(0, 40).map(e =>
        `${SHIP[e.team] ? SHIP[e.team].slice(0, 2) : ""} ${ui.esc(e.user)} ${KIND[e.kind] || e.kind} ${e.kind === "repair" ? "+" : "−"}${e.amount}${e.volley ? "（齊射）" : ""}`).join("<br>") }));
    } else if (data.mode === "race") {
      const medal = r => ["🥇", "🥈", "🥉"][r - 1] || `${r}.`;
      lines = (data.leaderboard || []).map(r => el("div.item.static", `${medal(r.rank)} ${r.user}　${r.score} 分・📦 ${r.chests}・答對 ${r.correct}/${r.answers}`));
      (data.chests || []).filter(c => c.by).forEach(c => lines.push(el("div.item.static", { html:
        `📦 <small>${ui.esc(c.by)} 拿到</small> ${ui.esc(c.prompt || "")}${c.correction ? `<br>✏️ ${ui.esc(c.correction)}` : ""}` })));
    } else if (data.mode === "hunt") {                // 舊紀錄（v10 移除這個模式）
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
        APP.lantern(), APP.sound.button(), button("規則", APP.showRules, "small ghost"), button("回港口", () => APP.api.showScreen("lobby"), "small"),
      ]));
      renderPanel();
      ui.nextStep("點一場紀錄，看你講過什麼");
      APP.api.loadLearning();
    },
    exit() { panel = null; APP.world.setViewShift(0); },
    onLearning() { if (!replay) renderPanel(); },
    /** Esc：看紀錄時回到圖書塔，否則回港口（client-ui §1.5 G9）。 */
    onEscape() { if (replay) { replay = null; renderPanel(); } else APP.api.showScreen("lobby"); },
    onReplay(data) {
      if (data && data.mode === "expedition") showExpeditionRecord(data);
      else if (data && ["hunt", "daily", "race", "naval"].includes(data.mode)) showSoloRecord(data);
      else if (data && (data.concepts || []).length) showBridgeRecord(data, 0);
      else ui.toast("這一場沒有可以重播的內容。", "error");
    },
    update() {},
  };
})();
