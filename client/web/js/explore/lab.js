/* 日影盤（SPEC-UI §7.1；SPEC-EXP-LAB §2–§3；SPEC-PACK §1.2–§1.5）：擴充房村民的「放旗預測 → 轉太陽 → 挑證據 → 變式」。
 *
 * APP.expLab.logic   純函式：播報文字、晨線判定、組隊倒數、action_id（測試直接呼叫）
 * APP.expLab.create({root, me, send, reducedMotion}) → 控制器
 *   update({lab, priv, hp, items})  以 Server 快照（EXP_LAB.lab、EXP_STATE.private）重畫
 *   onKey(KeyboardEvent) → 有處理就回 true（盤面開著時，方向鍵與 WASD 只操作盤面，SPEC-UI §7.1「按鍵」）
 *   onReply({action, ok, payload, request})  STALE_REVISION 的「直接看正午」自動重送一次；
 *                                            RATE_LIMITED（SPEC-EXP-SYNC §4.3）：移動不提示，送出／提示卷／看正午約 1 秒後同一 action_id 重送一次
 *   destroy()
 *
 * 安全：所有文字（玩家名稱、題目、選項、台詞）一律經 textContent（APP.ui.el 的子節點字串），不用 innerHTML。
 * 隱私：成員列只讀 {user, status, online}；他人的選項、信心、判定永遠不畫（SPEC-UI §7.1 文末）。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});

  const IDLE_S = 15;              // lab_control_idle_s 預設（SPEC-EXP-LAB §4；Client 依 idle_ms 自行倒數，L13）
  const MOVE_DEBOUNCE_MS = 250;   // 停止 250 ms 後才送一則 move（SPEC-UI §7.1）
  const LIVE_MIN_MS = 500;        // aria-live 最快每 500 ms 一則
  const TICK_MS = 200;
  const RATE_RETRY_MS = 1000;     // RATE_LIMITED 後重送前的等待（SPEC-EXP-SYNC §4.3：每人每秒 20 則）
  const SLOW_TEXT = "動作有點太快了，等一下再試一次。";
  const STATUS = { joined: "已加入", predicting: "預測中", locked: "🚩 已放旗", observing: "這輪先看", working: "實驗中" };
  const LEVELS = [{ level: 1, text: "1・不太確定" }, { level: 2, text: "2・大概懂" }, { level: 3, text: "3・非常確定" }];

  // ================================================================== 純函式
  const fmt = n => (Math.round(n * 100) / 100).toFixed(2);
  function geo(item) {
    const p = (item && item.parameters) || {};
    const deg = id => ((p.angles || []).find(a => a.angle_id === id) || {}).deg;
    const pole = id => (p.poles || []).find(x => x.pole_id === id) || { pole_id: id, label: id, height: 1 };
    const len = (pid, aid) => pole(pid).height / Math.tan((deg(aid) * Math.PI) / 180);
    const subject = p.subject_pole;
    const R = len(subject, p.morning);
    const eps = (p.on_tolerance || 0) * pole(subject).height;
    return { p, deg, pole, len, subject, R, eps, path: p.path || [], noon: p.noon, morning: p.morning };
  }
  /** SPEC-PACK §1.4：|L − R| ≤ ε 在晨線上；L < R − ε 內；否則外。 */
  function relation(item, L) {
    const g = geo(item);
    if (Math.abs(L - g.R) <= g.eps) return "在晨線上";
    return L < g.R ? "在晨線內" : "在晨線外";
  }
  function announceProblem(item) {
    const g = geo(item);
    return `早晨，太陽高度 ${g.deg(g.morning)} 度。${g.pole(g.subject).label}影長 ${fmt(g.len(g.subject, g.morning))}，晨線半徑 ${fmt(g.R)}。`;
  }
  function announceSun(item, valueId, revealed) {
    const g = geo(item);
    const L = g.len(g.subject, valueId);
    let t = `太陽高度 ${g.deg(valueId)} 度。${g.pole(g.subject).label}影長 ${fmt(L)}，${relation(item, L)}。`;
    if (revealed) (g.p.poles || []).filter(x => x.pole_id !== g.subject).forEach(x => { t += `${x.label}影長 ${fmt(g.len(x.pole_id, valueId))}。`; });
    return t;
  }
  function announceReveal(item, choiceId, verdict) {
    const g = geo(item);
    const L = g.len(g.subject, g.noon);
    const c = ((item.predict_choices || []).find(x => x.choice_id === choiceId) || {}).text || "";
    return `正午，太陽高度 ${g.deg(g.noon)} 度。${g.pole(g.subject).label}影長 ${fmt(L)}，${relation(item, L)}。你的旗：${c}，${verdict === "ok" ? "答對" : "答錯"}。`;
  }
  function announceControl(sun, me, canTake, act = "操作太陽") {
    if (sun.noon_any) return "可以直接看正午";
    if (sun.holder && sun.holder === me) return `你在${act}`;
    if (canTake) return "現在可以接手";
    return sun.holder ? `${sun.holder}在${act}` : `沒有人在${act}`;
  }
  /** W4 P1-A：EXP_LAB.lab.view 的 renderer 登錄（protocol §3 `view`、shared/protocol.py LabView）。
   *  control：這個模型的主控制項（LAB_CONTROL_IDS）；不認得的 model 一律退回文字入口，不猜畫法。 */
  const VIEWS = { evidence_cards: { control: "page", act: "翻卡片", label: "史料卡片" } };
  /** SPEC-EXP-LAB §3.1 start：依快照的 open_in_ms 本機倒數；到 0 改為「大家都能開始」（L04）。 */
  function startText(start, elapsedMs) {
    if (!start) return "大家都能開始";
    const left = Math.ceil(((start.open_in_ms || 0) - elapsedMs) / 1000);
    return left > 0 ? `${start.initiator}可以開始；${left} 秒後大家都能開始` : "大家都能開始";
  }
  /** 多人 predict 倒數：每 10 秒播報一次，最後 5 秒每秒（SPEC-UI §7.1 P0 新增畫面表）。 */
  const predictCue = left => left > 0 && (left <= 5 || left % 10 === 0);
  /** SPEC-PROTO EAI：idle_ms 是快照當下已閒置的毫秒；Client 以 lab_control_idle_s × 1000 − idle_ms 倒數。 */
  // SPEC-EXP-LAB §3.1（W2 補）：門檻用 Server 給的 controls.sun.idle_limit_ms；舊 Server 沒給時退回 15 秒
  const idleLimitMs = sun => (typeof sun.idle_limit_ms === "number" && sun.idle_limit_ms >= 0 ? sun.idle_limit_ms : IDLE_S * 1000);
  const idleLeftMs = (sun, elapsedMs) => (sun.idle_ms == null ? 0 : idleLimitMs(sun) - sun.idle_ms - elapsedMs);
  /** action_id：每個邏輯動作一個，1–64 字元 [A-Za-z0-9_-]（SPEC-EXP-SYNC §1）。 */
  function newActionId() {
    const b = new Uint8Array(12);
    (window.crypto || {}).getRandomValues ? window.crypto.getRandomValues(b) : b.forEach((_, i) => { b[i] = Math.random() * 256; });
    return "a" + Array.from(b, x => x.toString(16).padStart(2, "0")).join("");
  }

  // ================================================================== 控制器
  function create(opts) {
    const root = opts.root, me = opts.me;
    const ui = APP.ui, el = ui.el;
    const reduced = opts.reducedMotion || (() => (APP.reducedMotion ? APP.reducedMotion() : false));
    const body = el("div.lab-body");
    const live = el("div.lab-live", { "aria-live": "polite", role: "status" });
    live.style.cssText = "position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)";
    root.innerHTML = "";
    root.append(body, live);

    let snap = { lab: null, priv: null, hp: null, items: {} };
    let labAt = Date.now();                  // 收到這份 lab 快照的時間（start、idle、predict 倒數的起點）
    const local = { choice: null, level: null, charm: false, preview: null, ev: [], cards: [], variant: null,
                    hint: null, lineHidden: null, note: null,
                    // 草稿（protocol §3 EAI P1-A aa5a347）：未送出前只在本機；myDraft＝自己送出的；viewed＝展開過的組員草稿（只來自 draft_view 回覆）
                    draft: "", myDraft: null, draftClosed: false, viewed: {},
                    // 探針（SPEC-EXP-LAB §2.4；探針文字版入口）：opts.probe 表示從文字入口的「換個情境試試」進來，直接顯示探針
                    probeOpen: !!opts.probe, probeChoice: null, probeLevel: null, probeResult: null };
    let moveTimer = null, noonReq = null, sig = "", prev = {};
    const rateRetried = new Set();           // 已因 RATE_LIMITED 重送過的 action_id（只重送一次）
    const retryTimers = new Set();
    let hintReq = null;                      // 提示卷：{retried}
    function later(ms, fn) { const t = setTimeout(() => { retryTimers.delete(t); if (!dead) fn(); }, ms); retryTimers.add(t); }
    let liveAt = -Infinity, livePending = null, liveTimer = null;
    const ticker = setInterval(tick, TICK_MS);
    let dead = false;

    function say(text) {                       // 最快每 500 ms 一則，排隊時只留最新的
      if (!text || dead) return;
      const now = Date.now();
      if (now - liveAt >= LIVE_MIN_MS && !liveTimer) { live.textContent = text; liveAt = now; return; }
      livePending = text;
      if (!liveTimer) liveTimer = setTimeout(() => {
        liveTimer = null;
        if (livePending) { live.textContent = livePending; liveAt = Date.now(); livePending = null; }
      }, Math.max(0, LIVE_MIN_MS - (now - liveAt)));
    }

    const L = () => snap.lab || {};
    const P = () => snap.priv || {};
    const viewOf = () => { const v = L().view; return v && typeof v.model === "string" ? v : null; };
    const viewSpec = () => { const v = viewOf(); return v ? VIEWS[v.model] || null : null; };
    const unknownView = () => !!(viewOf() && !viewSpec());
    const ctlId = () => (viewSpec() ? viewSpec().control : "sun");
    const actText = () => (viewSpec() ? viewSpec().act : "操作太陽");
    const sunOf = () => (L().controls && L().controls[ctlId()]) || {};     // 主控制項（日影盤是 sun；史料卡片是 page）
    const item = () => P().item;
    const isDial = it => !!(it && it.parameters && Array.isArray(it.parameters.angles));    // evidence_cards 的 parameters 只有 cards
    const choiceItem = it => !!(it && Array.isArray(it.predict_choices) && (isDial(it) || viewSpec()));
    const myMember = () => (L().members || []).find(m => m.user === me) || null;
    // role_yield 只在 Server 提供時出現：lab_roles 開啟（role_set_id）、我有當值角色、且握有任一控制項（protocol §3 EAI P1-A）
    const DRAFT_MAX = 200;
    const noticeOf = () => { const v = viewOf(), it = item(); const n = (v && v.notice) || (it && it.notice);
      return n && typeof n.label === "string" && n.label ? n : null; };
    // 送出草稿：lab_roles（role_set_id）、我有當值角色、查證／講解步驟（揭曉後的 evidence）、還沒送過；其餘情形 Server 回 WRONG_STEP 時就收起
    const canDraft = () => !!(L().role_set_id && myMember() && myMember().role && P().stage === "evidence"
      && !myMember().has_draft && !local.myDraft && !local.draftClosed);
    // PM-4：展開只在「我已送出這一步」且「原組共同揭曉」之後；個人提前揭曉（continues）不算
    const mySubmitted = () => !!((myMember() && myMember().has_draft) || local.myDraft || ["variant", "retry_later", "done"].includes(P().stage));
    const canExpand = () => L().phase === "revealed" && !L().continues && mySubmitted();
    const canRoleYield = () => !!(L().role_set_id && myMember() && myMember().role
      && Object.values(L().controls || {}).some(c => c && c.holder === me));
    const multi = () => L().path === "group_lab" && (L().members || []).length >= 2;
    const elapsed = () => Date.now() - labAt;
    const memberOnline = u => { const m = (L().members || []).find(x => x.user === u); return !!(m && m.online); };
    function canTake() {
      const s = sunOf();
      if (L().phase !== "operate" || s.holder === me) return false;
      return !s.holder || !memberOnline(s.holder) || idleLeftMs(s, elapsed()) <= 0;
    }
    function predictLeft() {
      const s = L().predict_left_s;
      return typeof s === "number" && L().phase === "predict" ? Math.max(0, s - Math.floor(elapsed() / 1000)) : null;
    }

    function send(action, extra, actionId) {
      const payload = { lab_id: L().lab_id, action_id: actionId || newActionId(), action, ...extra };
      return Promise.resolve(opts.send("EXP_LAB", payload)).then(err => { if (err && ui.toast) ui.toast(err, "error"); return payload; });
    }

    // ---------------------------------------------------------------- 快照
    function update(next) {
      const before = snap;
      if (next.lab !== undefined && next.lab !== before.lab) labAt = Date.now();
      snap = { ...snap, ...next };
      const lab = L(), pv = P(), s = sunOf(), it = item();
      if (pv.stage !== prev.stage) { local.ev = []; local.cards = []; local.variant = null; }
      if (pv.stage === "predicting" && prev.stage !== "predicting" && isDial(it)) say(announceProblem(it));
      if (lab.phase === "operate") {
        if (local.preview && s.value_id === local.preview) local.preview = null;
        if (prev.value && s.value_id !== prev.value && isDial(it)) say(announceSun(it, s.value_id, false));
        if (prev.value && s.value_id !== prev.value && viewSpec()) say(cardCue(s.value_id));
        if (s.holder !== prev.holder || s.noon_any !== prev.noonAny || prev.phase !== "operate") say(announceControl(s, me, canTake(), actText()));
      }
      if (lab.phase === "revealed" && pv.result && pv.result.verdict && pv.locked && isDial(it) && prev.verdictFor !== pv.attempt_id) {
        say(announceReveal(it, pv.locked.choice_id, pv.result.verdict));
        prev.verdictFor = pv.attempt_id;
      }
      prev = { ...prev, stage: pv.stage, value: lab.phase === "operate" ? s.value_id : null, holder: s.holder, noonAny: s.noon_any,
               phase: lab.phase, left: predictLeft(), canTake: canTake() };
      render();
    }

    function tick() {
      if (dead || !snap.lab) return;
      const left = predictLeft();
      if (left !== null && left !== prev.left) { prev.left = left; if (predictCue(left)) say(`還有 ${left} 秒`); }
      const ct = canTake();
      if (ct && !prev.canTake) say("現在可以接手");
      prev.canTake = ct;
      const nsig = JSON.stringify([left, ct, L().phase === "forming" ? startText(L().start, elapsed()) : ""]);
      if (nsig !== sig) render();
    }

    // ---------------------------------------------------------------- 畫面
    function button(text, tab, onclick, o = {}) {
      const b = el("button.btn.small" + (o.ghost ? ".ghost" : ""), { type: "button", onclick }, text);
      b.dataset.tab = tab;
      b.dataset.k = o.k || tab;
      if (o.primary) b.dataset.primary = "1";
      if (o.disabled) b.disabled = true;
      return b;
    }
    function radio(group, value, text, checked, onpick, extra = {}) {
      const b = el("button.btn.small.lab-opt" + (checked ? ".on" : ".ghost"), { type: "button", role: "radio", onclick: onpick }, text);
      b.setAttribute("aria-checked", checked ? "true" : "false");
      b.dataset.tab = group; b.dataset.k = group + ":" + value;
      Object.entries(extra).forEach(([k, v]) => { b.dataset[k] = v; });
      return b;
    }
    function memberBar() {
      const lab = L(), s = sunOf();
      const rows = (lab.members || []).slice(0, 4).map(m => {
        const u = typeof m.user === "string" ? m.user : "";
        const st = lab.phase === "revealed" ? STATUS.working : (STATUS[m.status] || STATUS.joined);
        const other = u !== me && m.has_draft === true;
        const ex = other && canExpand() && !local.viewed[u] ? el("button.btn.small.ghost", { type: "button", onclick: () => send("draft_view", { user: u }) }, "展開") : null;
        if (ex) { ex.dataset.tab = "draftview"; ex.dataset.user = u; ex.dataset.k = "draftview:" + u; ex.setAttribute("aria-label", `展開${u}的草稿`); }
        return el("div.lab-member", { role: "listitem" }, [el("b", u + (u === me ? "（你）" : "")), " ", st, m.online === false ? "・離線" : "",
          s.holder && s.holder === u && lab.phase === "operate" ? (viewSpec() ? "・📜 翻卡片" : "・☀ 操作太陽") : "",
          other ? "・📝 有草稿" : "", ex ? " " : "", ex]);           // 只標示「有草稿」，內容只經展開取得（protocol §3）
      });
      const alone = L().phase !== "forming" && (lab.members || []).every(m => m.user === me);       // 只有自己：名字與狀態不用再說一次（SPEC-UI §7.1 資訊層次 4）
      const drafts = Object.values(local.viewed).map(d => el("div.lab-draft", `${d.author}的草稿：${d.text}`));
      return el("div", [alone ? null : el("div.lab-members", { role: "list", "aria-label": "實驗成員" }, rows), ...drafts]);
    }
    function dial() {
      const it = item(), lab = L(), s = sunOf();
      if (!isDial(it)) return null;
      const g = geo(it);
      const value = local.preview || (lab.phase === "predict" ? g.morning : s.value_id || g.morning);
      const NS = "http://www.w3.org/2000/svg";
      const mk = (tag, attrs) => { const n = document.createElementNS(NS, tag); Object.entries(attrs).forEach(([k, v]) => n.setAttribute(k, v)); return n; };
      const shadows = lab.phase === "predict" ? (lab.shadows || []).map(x => ({ pole_id: x.pole_id, length: x.length }))
        : local.preview ? (g.p.poles || []).map(x => ({ pole_id: x.pole_id, length: g.len(x.pole_id, value) }))
          : (lab.shadows || []);
      const maxLen = Math.max(g.R * 1.15, ...shadows.map(x => x.length));
      const scale = 110 / maxLen, cx = 130, cy = 120;
      const svg = mk("svg", { viewBox: "0 0 260 240", width: 260, height: 240, class: "lab-dial", role: "img",
                              "aria-label": "日影盤：桿底、影子與晨線（只比長度，不表示方位）" });
      svg.dataset.scale = String(scale);
      svg.appendChild(mk("circle", { cx, cy, r: g.R * scale, class: "lab-morning", fill: "none", stroke: "#e8c547", "stroke-dasharray": "5 4" }));
      shadows.forEach((x, i) => {
        const y = cy + i * 14;
        const bar = mk("line", { x1: cx, y1: y, x2: cx + x.length * scale, y2: y, class: i ? "lab-shadow alt" : "lab-shadow", stroke: i ? "#6b4b8c" : "#3a2410", "stroke-width": 6 });
        bar.dataset.pole = x.pole_id; bar.dataset.length = String(x.length);
        svg.appendChild(bar);
        svg.appendChild(mk("circle", { cx: cx + x.length * scale, cy: y, r: 4, fill: "#c0392b", class: "lab-tip" }));
      });
      svg.appendChild(mk("circle", { cx, cy, r: 3, fill: "#000" }));
      if (!reduced()) svg.classList.add("animated");
      const ticks = el("div.lab-ticks", { role: "group", "aria-label": "太陽高度" }, g.path.map(a => {
        const on = a === value;
        const b = el("button.btn.small" + (on ? "" : ".ghost"), { type: "button", onclick: () => stepTo(a) }, `${g.deg(a)}°${a === g.noon ? " 正午" : ""}`);
        b.dataset.tick = a; b.dataset.tab = "tick"; b.dataset.k = "tick:" + a;
        b.setAttribute("aria-current", on ? "true" : "false");
        b.tabIndex = on ? 0 : -1;
        b.disabled = lab.phase !== "operate";
        return b;
      }));
      const lengths = el("div.lab-lengths", shadows.map((x, i) => {       // 放在圖外：圖縮小時字不跟著變小
        const key = el("i"); key.style.background = i ? "#6b4b8c" : "#2a3550";
        return el("span", [key, `${g.pole(x.pole_id).label}影長 `, el("b", fmt(x.length))]);
      }));
      return el("div.lab-dialbox", [svg, el("div.lab-side", [lengths, ticks])]);
    }
    function lineBox() {
      const r = P().result, ln = r && r.line;
      if (!ln || !ln.text) return null;
      const key = `${P().stage}|${ln.template_id}|${JSON.stringify(r).length}`;
      if (local.lineHidden === key) return null;
      return el("div.lab-line", [el("span", `「${ln.text}」`), " ", el("button.btn.small.ghost.lab-skip", { type: "button", onclick: () => { local.lineHidden = key; render(); } }, "略過")]);
    }

    function render() {
      if (dead) return;
      const a = document.activeElement, k = a && root.contains(a) && a.dataset ? a.dataset.k : null;
      sig = JSON.stringify([predictLeft(), canTake(), L().phase === "forming" ? startText(L().start, elapsed()) : ""]);
      body.innerHTML = "";
      const lab = L(), pv = P(), it = item(), s = sunOf();
      const parts = [];
      const cont = !!lab.continues;
      const p30 = cont && lab.phase === "revealed";
      const nt = noticeOf();                                          // PM-3：進場、卡片、回顧都標「虛構練習」
      if (nt) parts.push(el("div.lab-notice", { role: "note" }, [el("span.tag.lab-fiction", nt.label), nt.text ? ` ${nt.text}` : ""]));
      // 一次一題（SPEC-UI §7.1 資訊層次）：進到證據、變式題或完成後，原題是淡色的前情；打開探針後只留探針
      const probing = (pv.stage === "done" || pv.stage === "retry_later") && !!pv.probe && Array.isArray(pv.probe.choices);
      const focus = probing && local.probeOpen;
      const answered = ["evidence", "variant", "retry_later", "done"].includes(pv.stage) || lab.phase === "revealed";
      if (it && it.prompt && !focus) parts.push(el(answered ? "div.lab-context" : "div.lab-prompt", it.prompt));
      parts.push(memberBar());
      if (cont && lab.phase !== "revealed") parts.push(el("div.lab-note", "原組還沒揭曉，你可以自己轉到正午看結果"));    // P24
      const nav = [];
      const leaveBtn = () => button("離開", "leave", leaveLab, { ghost: true });

      if (unknownView()) {                                            // 不認得的 renderer：退回文字入口（W4 P1-A）
        parts.push(el("div.lab-note", "這個實驗的畫面在這裡還不能操作。請離開，再從村民那裡選「用自己的話講」。"));
        nav.push(leaveBtn());
      } else if (lab.phase === "forming") {                                  // L04
        const st = lab.start, open = startText(st, elapsed());
        const mayStart = !st || st.initiator === me || open === "大家都能開始";
        const why = el("div.lab-note", { id: "lab-start-why" }, open);
        parts.push(why);
        const b = button("開始", "start", () => send("start", {}), { primary: true, disabled: !mayStart });
        if (!mayStart) b.setAttribute("aria-describedby", "lab-start-why");
        nav.push(b, leaveBtn());
      } else if (pv.stage === "predicting" && lab.phase === "predict" && choiceItem(it)) {   // P04、P05
        // Tab 順序（W2b 裁定由 Client 決定）：提示卷放在日晷與選項「之前」——卡住的人先遇到求助，
        // 已有想法的人按一次 Tab 就跳過；提示文字緊接在按鈕後，螢幕報讀順序與畫面一致。
        if (snap.items && snap.items.hint > 0) parts.push(button("💡 提示卷", "hint", () => { hintReq = { retried: false }; opts.send("EXP_USE_ITEM", { item: "hint" }); }, { ghost: true }));
        if (local.hint) parts.push(el("div.lab-hint", local.hint));
        parts.push(dial() || cardsView());
        const flags = el("div.lab-group", { role: "radiogroup", "aria-label": "旗位" }, it.predict_choices.map((c, i) =>
          radio("flag", c.choice_id, c.text, local.choice === c.choice_id, () => { local.choice = c.choice_id; render(); }, { choice: c.choice_id })));
        const levels = el("div.lab-group.lab-levels", { role: "radiogroup", "aria-label": "信心" }, LEVELS.map(l =>
          radio("level", l.level, l.text, local.level === l.level, () => { local.level = l.level; render(); }, { level: String(l.level) })));
        rove(flags); rove(levels);
        parts.push(step_("你的答案"), flags, step_("你有多確定？"), levels);
        if (snap.items && snap.items.charm > 0) {
          const c = button(`🧿 護符${local.charm ? "：用" : "：不用"}`, "charm", () => { local.charm = !local.charm; render(); }, { ghost: !local.charm });
          c.setAttribute("aria-pressed", local.charm ? "true" : "false");
          nav.push(c);                                                  // 和「放旗」同一列：答題區不多佔一行
        }
        const left = predictLeft();
        if (left !== null && multi()) parts.push(el("div.lab-count", `倒數 ${left} 秒`));
        nav.push(button("🚩 放旗", "lock", lockFlag, { primary: true, disabled: !(local.choice && local.level) }));
        if (multi()) nav.push(button("這輪先看", "observe", () => send("observe", {}), { ghost: true }));
        nav.push(leaveBtn());
      } else if (lab.phase === "predict") {                           // 已放旗或觀摩，等其他人
        parts.push(dial() || cardsView());
        const ms = lab.members || [];
        const done = ms.filter(m => m.status === "locked" || m.status === "observing").length;
        parts.push(el("div.lab-note", pv.stage === "observing" ? `這輪先看，等大家放好旗（${done}/${ms.length} 已表態）`
          : `🚩 已放旗，等其他人（${done}/${ms.length} 已表態）`));
        const left = predictLeft();
        if (left !== null) parts.push(el("div.lab-count", `倒數 ${left} 秒`));
        nav.push(leaveBtn());
      } else if (lab.phase === "operate") {                           // L08–L14
        parts.push(dial() || cardsView());
        parts.push(el("div.lab-note", announceControl(s, me, canTake(), actText())));
        if (local.note) parts.push(el("div.lab-note.lab-warn", local.note));
        if (s.holder === me) nav.push(button("讓出", "yield", () => send("yield", {}), { ghost: true }));
        else nav.push(button("接手", "take", () => send("take", { control_id: ctlId(), rev: s.rev }), { disabled: !canTake() }));
        if (canRoleYield()) nav.push(button("讓出角色", "role_yield", () => send("role_yield", {}), { ghost: true }));
        if (s.noon_any) nav.push(button("直接看正午", "noon", goNoon));
        nav.push(leaveBtn());
      } else if (lab.phase === "revealed" || pv.stage === "evidence" || pv.stage === "variant" || pv.stage === "retry_later" || pv.stage === "done") {
        if (!focus) resultCard(parts);
        if (viewSpec() && !focus) parts.push(cardsView());
        const ln = focus ? null : lineBox();
        if (ln) parts.push(ln);
        if (pv.stage === "evidence") evidence(parts, nav, !p30);
        else if (pv.stage === "variant" && variantItem()) variant(parts, nav, !p30);
        else if (focus) { /* 只留探針，答完再顯示 */ }
        else if (pv.stage === "retry_later") {
          const r = pv.result || {};
          if (r.correction) parts.push(el("div.lab-correction", [r.correction, r.source ? el("small", `（${r.source}）`) : null]));
          parts.push(el("div.lab-note", pv.variant_left === 0 ? "換一座島再試" : "先回島上探索，之後再回來試另一題"));
        } else if (pv.stage === "done") parts.push(el("div.lab-note.lab-done", "委託完成！"));
        if (local.probeResult) probeResult(parts);
        if (focus) probeView(parts, nav);
        else if (probing) nav.push(button("換個情境試試", "probe", () => { local.probeOpen = true; render(); }, { ghost: true }));   // 原回饋卡上一次可選
        else if (lab.phase === "revealed" && !pv.locked) parts.push(dial(), el("div.lab-note", "正午的影子在這裡，下次換你先放旗。"));
        if (p30) {                                                      // P30、§2.5 收尾點 ②
          const notices = Array.isArray(pv.notices) ? pv.notices.filter(n => typeof n === "string") : [];
          if (notices.length) notices.forEach(n => parts.push(el("div.lab-note", n)));      // Server 的 private.notices 優先
          else {
            parts.push(el("div.lab-note", "你的燈火已記下，隊友還能預測時，島上進度會稍後更新。"));
            if (snap.hp === 0) parts.push(el("div.lab-note", "體力耗盡：離開這位村民時會回到區域入口並回滿體力"));
          }
          parts.push(el("div.lab-note", "離開後你的證據進度會保留，可以之後回到這位村民接著做；你的貢獻會在離開且隊友完成預測後公布。"));
          nav.push(button(snap.hp === 0 ? "回到入口，繼續探索" : "離開，繼續探索", "finish", () => send("leave", {}), { primary: true }));
        } else nav.push(button("離開", "leave", () => send("leave", {}), { ghost: true, primary: !focus && (pv.stage === "done" || pv.stage === "retry_later") }));
      } else {
        parts.push(el("div.lab-note", "實驗準備中……"));
        nav.push(leaveBtn());
      }
      // 離組續做（I-14）：只在 Server 的 private.can_continue_solo === true 時出現，不自行推斷
      if (pv.can_continue_solo === true) nav.unshift(button("離組續做", "continue_solo", () => send("continue_solo", {}), { ghost: true }));
      body.append(...parts.filter(Boolean), el("div.cardnav.lab-nav", nav));
      if (k) { const n = body.querySelector(`[data-k="${CSS.escape(k)}"]`); if (n && !n.disabled) n.focus(); }
    }
    function rove(group) {                    // 單選組只有選中的（或第一個）在 Tab 順序裡
      const opts2 = [...group.children];
      const on = opts2.find(b => b.getAttribute("aria-checked") === "true") || opts2[0];
      opts2.forEach(b => { b.tabIndex = b === on ? 0 : -1; });
    }
    const step_ = text => el("div.lab-step", text);                   // 一組選項上方的小標題
    function resultCard(parts) {
      const pv = P(), r = pv.result, it = item();
      if (!r || !r.verdict || !pv.locked || !choiceItem(it)) return;
      const c = (it.predict_choices.find(x => x.choice_id === pv.locked.choice_id) || {}).text || "";
      const ok = r.verdict === "ok", n = r.lights;
      const delta = (text, good) => el("span.lab-delta" + (good ? ".up" : ".down"), text);
      parts.push(el("div.lab-result", [el("span.lab-verdict" + (ok ? ".ok" : ".wrong"), ok ? "✓ 答對" : "✕ 答錯"), el("span", `你的旗：${c}`),
        typeof n === "number" && n !== 0 ? delta(`燈火 ${n > 0 ? "+" : "−"}${Math.abs(n)}`, n > 0) : null,
        r.hp_loss ? delta(`體力 −${r.hp_loss}`, false) : null]));
    }
    function evidence(parts, nav, primary) {
      const pv = P(), it = item(), lab = L();
      if (!it || !it.evidence) return;
      const dm = pv.demo || (pv.result && pv.result.demo);            // P18：Server 放在 private.demo
      const demo = dm && Array.isArray(dm.choice_ids) ? dm.choice_ids : null;
      parts.push(el("div.lab-prompt", it.evidence.prompt || ""));
      if (demo) parts.push(el("span.tag.lab-demo", "示範"));
      // 學徒求助（protocol §3 EXP_GUIDE help；w4-rulings §3 PM：按鈕寫明會記為受助，不另外確認）
      else if (typeof opts.onHelp === "function") parts.push(button("看示範，這次會記為受助", "guidehelp", () => opts.onHelp(), { ghost: true }));
      draftBox(parts);
      if (!isDial(it)) { sequence(parts, nav, primary, demo); return; }
      const g = geo(it);
      const label = id => { const [pole, ang] = id.split("@"); return `${g.pole(pole).label}・太陽 ${g.deg(ang)} 度`; };
      const pick = (kind, id) => {
        const list = kind === "obs" ? local.ev : local.cards;
        const i = list.indexOf(id);
        if (i >= 0) list.splice(i, 1); else if (list.length < 2) list.push(id);
        render();
      };
      const btn = (kind, id, text) => {
        const list = kind === "obs" ? local.ev : local.cards;
        const n = list.indexOf(id);
        const b = el("button.btn.small.lab-pick" + (n >= 0 ? ".on" : ".ghost") + (demo && demo.includes(id) ? ".lab-demo-pick" : ""),
          { type: "button", onclick: () => pick(kind, id) }, (n >= 0 ? `${"①②"[n]} ` : "") + text);
        b.dataset.ev = id; b.dataset.k = "ev:" + id;
        b.setAttribute("aria-pressed", n >= 0 ? "true" : "false");
        if (demo && !demo.includes(id)) b.disabled = true;
        return b;
      };
      const obs = (lab.observations || []).map(o => btn("obs", o.obs_id, `${label(o.obs_id)}：影長 ${fmt(o.length)}`));
      parts.push(step_("選兩次觀察"), el("div.lab-group.lab-obs", { role: "group", "aria-label": "觀察卡" }, obs));
      const cards = (it.evidence.cards || []).map(c => btn("card", c.card_id, c.text));
      parts.push(step_("選原因和結果"), el("div.lab-group.lab-cards", { role: "group", "aria-label": "原因 → 結果" }, cards));
      nav.push(button("送出", "submit", () => send("evidence", { item_id: it.evidence.item_id, choice_ids: [...local.ev, ...local.cards] }),
        { primary, disabled: local.ev.length !== 2 || local.cards.length !== 2 }));
    }
    /** 草稿（protocol §3 EAI P1-A aa5a347）：1–200 字（去頭尾空白），送出前只在本機；送出後只顯示自己的。 */
    function draftBox(parts) {
      if (local.myDraft) { parts.push(el("div.lab-draft.mine", `你的草稿：${local.myDraft.text}`)); return; }
      if (!canDraft()) return;
      const ok = () => { const n = local.draft.trim().length; return n >= 1 && n <= DRAFT_MAX; };
      const count = el("small.lab-draftcount", `${local.draft.trim().length}/${DRAFT_MAX}`);
      const go = button("送出草稿", "draftsend", () => { if (ok()) send("draft", { text: local.draft.trim() }); }, { ghost: true, disabled: !ok() });
      const ta = el("textarea.lab-draftinput", { rows: 2, maxlength: DRAFT_MAX, "aria-label": `你的草稿（1–${DRAFT_MAX} 字，送出前只留在這台電腦）`,
        oninput: () => { local.draft = ta.value; go.disabled = !ok(); count.textContent = `${local.draft.trim().length}/${DRAFT_MAX}`; } });
      ta.value = local.draft;
      ta.dataset.tab = "draft"; ta.dataset.k = "draft";
      parts.push(el("div.lab-draftbox", [el("label", "📝 先寫下你的想法（送出後組員只會看到「有草稿」）"), ta, el("div.row", [count, " ", go])]));
    }
    /** 史料卡片的證據：依序點卡（①②③…），再點一次取消；送出 choice_ids 的順序就是排列（evidence_cards G-5）。 */
    function sequence(parts, nav, primary, demo) {
      const it = item(), v = viewOf();
      const ids = (it.evidence.card_ids || []).filter(x => typeof x === "string");
      const title = id => ((v && v.cards) || []).concat((it.parameters && it.parameters.cards) || []).find(c => c.card_id === id)?.title || id;
      const marks = "①②③④⑤⑥";
      const btns = ids.map(id => {
        const n = local.cards.indexOf(id);
        const b = el("button.btn.small.lab-pick" + (n >= 0 ? ".on" : ".ghost") + (demo && demo.includes(id) ? ".lab-demo-pick" : ""), { type: "button", onclick: () => {
          const i = local.cards.indexOf(id);
          if (i >= 0) local.cards.splice(i, 1); else if (local.cards.length < ids.length) local.cards.push(id);
          render();
        } }, (n >= 0 ? `${marks[n] || n + 1} ` : "") + title(id));
        b.dataset.ev = id; b.dataset.k = "ev:" + id;
        b.setAttribute("aria-pressed", n >= 0 ? "true" : "false");
        if (demo && !demo.includes(id)) b.disabled = true;
        return b;
      });
      parts.push(el("div.lab-group.lab-cards", { role: "group", "aria-label": "依先後排列" }, btns));
      nav.push(button("送出", "submit", () => send("evidence", { item_id: it.evidence.item_id, choice_ids: [...local.cards] }),
        { primary, disabled: !local.cards.length }));
    }
    /** evidence_cards 的公開卡片（LabView.cards）：predict 只有標題；operate 只有翻過的有內容；revealed 全部。文字一律 textContent。 */
    function cardsView() {
      const v = viewOf(), spec = viewSpec();
      if (!v || !spec || !Array.isArray(v.cards)) return null;
      const lab = L(), c = sunOf(), cur = lab.phase === "operate" ? c.value_id : null;
      const rows = v.cards.map((cd, i) => {
        const on = cd.card_id === cur;
        const meta = [cd.seen && "date" in cd ? `日期：${cd.date || "沒有寫日期"}` : null, cd.source ? `出處：${cd.source}` : null].filter(Boolean).join("　");
        const n = el("div.lab-card" + (on ? ".current" : "") + (cd.seen ? ".seen" : ""), { role: "listitem" }, [
          noticeOf() ? el("span.tag.lab-fiction", noticeOf().label) : null, " ",
          el("b", `${i + 1}. ${cd.title || ""}`), cd.seen ? null : el("small.muted", "　還沒翻開"),
          cd.text ? el("div.lab-cardtext", cd.text) : null, meta ? el("small.lab-cardmeta", meta) : null]);
        n.dataset.card = cd.card_id; n.dataset.seen = cd.seen ? "1" : "0";
        if (on) n.setAttribute("aria-current", "true");
        return n;
      });
      const box = [el("div.lab-cardlist", { role: "list", "aria-label": spec.label }, rows)];
      if (lab.phase === "operate") {
        const mine = c.holder === me;
        box.push(el("div.lab-pager", { role: "group", "aria-label": "翻卡" }, [
          button("‹ 上一張", "pageprev", () => flip(-1), { ghost: true, disabled: !mine }),
          button("下一張 ›", "pagenext", () => flip(1), { ghost: true, disabled: !mine })]));
      }
      return el("div.lab-cardsview", box);
    }
    function cardCue(id) {
      const cards = (viewOf() && viewOf().cards) || [];
      const i = cards.findIndex(c => c.card_id === id);
      return i < 0 ? "" : `第 ${i + 1} 張：${cards[i].title || ""}`;
    }
    /** 翻卡：每一下是一個離散動作，立即送 move {control_id: page, value_id, rev}（不像太陽要等停手）。 */
    function flip(dir) {
      const s = sunOf(), cards = (viewOf() && viewOf().cards) || [];
      if (L().phase !== "operate" || !cards.length) return;
      if (s.holder !== me) { local.note = s.holder ? `${s.holder}在${actText()}` : `沒有人在${actText()}，先按「接手」`; render(); return; }
      const i = cards.findIndex(c => c.card_id === s.value_id);
      const j = Math.max(0, Math.min(cards.length - 1, (i < 0 ? 0 : i) + dir));
      if (j === i) return;
      say(cardCue(cards[j].card_id));
      send("move", { control_id: ctlId(), value_id: cards[j].card_id, rev: s.rev });
    }
    function variantItem() {                  // Server 放在 private.variant；item 仍是日影盤題目
      const pv = P(), v = pv.variant;
      if (v && Array.isArray(v.choices)) return v;
      const it = item();
      return it && Array.isArray(it.choices) ? it : null;
    }
    function probeView(parts, nav) {          // 三選一＋信心，不能用護符、不給提示、不計分（SPEC-PACK §1.10）
      const pr = P().probe;
      parts.push(el("div.lab-note", [el("span.tag.lab-free", "不計分"), " 換個情境看看"]), el("div.lab-prompt", pr.prompt || ""));
      const g = el("div.lab-group", { role: "radiogroup", "aria-label": "探針選項" }, pr.choices.map(c =>
        radio("probe_choice", c.choice_id, c.text, local.probeChoice === c.choice_id, () => { local.probeChoice = c.choice_id; render(); }, { probe: c.choice_id })));
      const levels = el("div.lab-group.lab-levels", { role: "radiogroup", "aria-label": "信心" }, LEVELS.map(l =>
        radio("level", l.level, l.text, local.probeLevel === l.level, () => { local.probeLevel = l.level; render(); }, { level: String(l.level) })));
      rove(g); rove(levels);
      parts.push(step_("你的答案"), g, step_("你有多確定？"), levels);
      nav.push(button("送出", "probe_submit", () => send("predict", { choice_id: local.probeChoice, level: local.probeLevel }),
        { primary: true, disabled: !(local.probeChoice && local.probeLevel) }));
    }
    function probeResult(parts) {
      const r = local.probeResult;
      const ok = r.verdict === "ok";
      parts.push(el("div.lab-result", [el("span.lab-verdict" + (ok ? ".ok" : ".wrong"), ok ? "✓ 答對" : "✕ 答錯"),
        el("span", ok ? "換個情境也想得通！" : "這個情境不太一樣，看看重點：")]));
      if (r.correction) parts.push(el("div.lab-correction", [r.correction, r.source ? el("small", `（${r.source}）`) : null]));
      parts.push(el("div.lab-note", "探針不計分，只是看看換個情境還想得通嗎。"));
    }
    function variant(parts, nav, primary) {
      const it = variantItem();
      if (it.prompt && it !== item()) parts.push(el("div.lab-prompt", it.prompt));
      const g = el("div.lab-group", { role: "radiogroup", "aria-label": "選項" }, it.choices.map(c =>
        radio("variant", c.choice_id, c.text, local.variant === c.choice_id, () => { local.variant = c.choice_id; render(); }, { variant: c.choice_id })));
      rove(g);
      parts.push(step_("你的答案"), g);
      nav.push(button("送出", "submit", () => send("transfer", { item_id: it.item_id, choice_ids: [local.variant] }), { primary, disabled: !local.variant }));
    }

    // ---------------------------------------------------------------- 動作
    function lockFlag() {
      if (!local.choice || !local.level) return;
      const extra = { choice_id: local.choice, level: local.level };
      if (local.charm) extra.use_charm = true;          // 不用護符就省略欄位（SPEC-EXP-SYNC §4.2：不送 null）
      send("predict", extra);
    }
    function leaveLab() {
      if (P().stage === "locked" && !L().continues) {
        ui.modal("離開實驗？", el("p", "離開不會撤銷已放的旗，揭曉時會照原本的旗結算。"),
          [{ text: "留下來", cls: "ghost" }, { text: "離開", primary: true, onclick: () => { send("leave", {}); } }]);
        return;
      }
      send("leave", {});
    }
    function stepTo(valueId) {                // 每格立即預覽；停止 250 ms 後送最後一格（SPEC-UI §7.1）
      const s = sunOf();
      if (L().phase !== "operate") return;
      if (s.holder !== me) { local.note = s.holder ? `${s.holder}在操作太陽` : "沒有人在操作太陽，先按「接手」"; render(); return; }
      local.preview = valueId;
      clearTimeout(moveTimer);
      moveTimer = setTimeout(() => { moveTimer = null; if (!dead) send("move", { control_id: "sun", value_id: local.preview, rev: sunOf().rev }); }, MOVE_DEBOUNCE_MS);
      render();
    }
    function step(dir) {
      const it = item(); if (!isDial(it)) return;
      const path = geo(it).path, cur = local.preview || sunOf().value_id;
      const i = Math.max(0, Math.min(path.length - 1, path.indexOf(cur) + dir));
      stepTo(path[i]);
    }
    function goNoon() {
      const g = geo(item());
      send("move", { control_id: "sun", value_id: g.noon, rev: sunOf().rev }).then(p => { noonReq = { action_id: p.action_id, retried: false }; });
    }
    function onReply(ev) {
      if (!ev || dead) return;
      const p = ev.payload || {};
      if (ev.action === "EXP_USE_ITEM" && ev.ok && p.hint) { hintReq = null; local.hint = p.hint; render(); return; }
      if (ev.action === "EXP_USE_ITEM" && !ev.ok && p.code === "RATE_LIMITED" && hintReq) {
        if (hintReq.retried) { hintReq = null; if (ui.toast) ui.toast(SLOW_TEXT, "info"); return; }
        hintReq.retried = true;
        later(RATE_RETRY_MS, () => opts.send("EXP_USE_ITEM", { item: "hint" }));
        return;
      }
      if (ev.action === "EXP_LAB") {                                  // 草稿只從回覆取得，而且作者要對得上（縱深防禦）
        const req = ev.request || {}, d = ev.ok && p.private && p.private.draft;
        const good = x => x && typeof x.author === "string" && typeof x.text === "string";
        if (req.action === "draft_view") {
          if (good(d) && d.author === req.user && req.user !== me) { local.viewed[req.user] = { author: d.author, text: d.text }; render(); }
          return;                                                      // WRONG_STEP 等：什麼都不顯示
        }
        if (req.action === "draft") {
          if (ev.ok) { local.myDraft = good(d) && d.author === me ? { author: me, text: d.text } : { author: me, text: String(req.text || "") }; local.draft = ""; render(); return; }
          if (p.code === "WRONG_STEP" || p.code === "ALREADY_SUBMITTED") { local.draftClosed = true; render(); return; }
        } else if (good(d) && d.author === me && !local.myDraft) { local.myDraft = { author: me, text: d.text }; render(); }   // 重連：自己的草稿
      }
      if (ev.action === "EXP_LAB" && ev.ok) {
        const req = ev.request || {}, res = p.result || {};
        if (req.action === "predict" && res.probe && typeof res.probe === "object") {      // 探針的判定只在回覆裡
          local.probeResult = { verdict: res.probe.verdict, correction: res.probe.correction, source: res.probe.source };
          local.probeOpen = false;
          say(local.probeResult.verdict === "ok" ? "換個情境也想得通" : "探針作答完成");
          render();
        }
        return;
      }
      if (ev.action !== "EXP_LAB") return;
      if (p.code === "RATE_LIMITED") {        // Server 什麼都沒寫：回到 Server 快照；移動不提示也不重送
        const req = ev.request || {};
        local.preview = null;
        const isNoon = noonReq && req.action_id === noonReq.action_id;
        if (req.action_id && (req.action !== "move" || isNoon)) {
          if (rateRetried.has(req.action_id)) { if (ui.toast) ui.toast(SLOW_TEXT, "info"); }
          else {
            rateRetried.add(req.action_id);
            const { lab_id, action_id, action, ...extra } = req;
            if (action === "move") extra.rev = sunOf().rev;              // 看正午：用目前的 rev
            later(RATE_RETRY_MS, () => send(action, extra, action_id));
          }
        }
        render();
        return;
      }
      if (p.code === "STALE_REVISION") {
        const req = ev.request || {};
        if (noonReq && req.action_id === noonReq.action_id && !noonReq.retried && typeof p.rev === "number") {
          noonReq.retried = true;            // 只有「直接看正午」以新 rev 自動重送一次（同一 action_id，AC-SYNC-18）
          send("move", { control_id: "sun", value_id: req.value_id, rev: p.rev }, req.action_id);
        }
        local.preview = null;                // 以 Server 推送的快照重畫，不跳錯誤提示
        render();
      }
    }
    function moveFocus(sel, dir) {
      const list = [...body.querySelectorAll(sel)].filter(n => !n.disabled);
      if (!list.length) return;
      const i = list.indexOf(document.activeElement);
      const n = list[Math.max(0, Math.min(list.length - 1, (i < 0 ? 0 : i + dir)))];
      n.focus();
      return n;
    }
    function onKey(e) {
      if (dead) return false;
      const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      const dir = { ArrowUp: -1, w: -1, ArrowLeft: -1, a: -1, ArrowDown: 1, s: 1, ArrowRight: 1, d: 1 }[k];
      const pv = P(), lab = L();
      if (dir !== undefined) {
        e.preventDefault && e.preventDefault();
        const horiz = ["ArrowLeft", "ArrowRight", "a", "d"].includes(k);
        if (lab.phase === "operate") { if (horiz) (viewSpec() ? flip(dir) : step(dir)); return true; }
        if (pv.stage === "predicting" && lab.phase === "predict") {
          const a = document.activeElement;
          const grp = a && a.dataset && (a.dataset.tab === "level" ? "level" : "flag");
          const n = moveFocus(`[data-tab=${grp}]`, dir);
          if (n) n.click();
          return true;
        }
        if (pv.stage === "evidence") { moveFocus("[data-ev]", dir); return true; }
        if (pv.stage === "variant") { const n = moveFocus("[data-variant]", dir); if (n) n.click(); return true; }
        return true;                         // 盤面開著時方向鍵永不移動角色
      }
      if (k === "Escape") {
        e.preventDefault && e.preventDefault();
        const ln = body.querySelector(".lab-line button");
        if (ln) { ln.click(); return true; }   // 台詞可 Esc 略過，不送任何訊息（AC-LAB-18）
        const fin = body.querySelector("[data-tab=finish]");
        if (fin) { fin.click(); return true; }
        leaveLab();
        return true;
      }
      if (k === "Enter") {
        const a = document.activeElement;
        if (a && root.contains(a) && a !== root) return false;     // 焦點在按鈕：交給瀏覽器
        const main = body.querySelector("[data-primary]");
        if (main && !main.disabled) { e.preventDefault && e.preventDefault(); main.click(); return true; }
        return false;
      }
      return false;
    }
    function destroy() {
      dead = true;
      clearInterval(ticker); clearTimeout(moveTimer); clearTimeout(liveTimer);
      retryTimers.forEach(clearTimeout); retryTimers.clear();
      root.innerHTML = "";
    }
    return { update, onKey, onReply, destroy, live };
  }

  APP.expLab = {
    logic: { announceProblem, announceSun, announceReveal, announceControl, relation, startText, predictCue, idleLeftMs, newActionId },
    create,
  };
})();
