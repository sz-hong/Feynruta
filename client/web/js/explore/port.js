/* 回港與再登島（W5 G10；docs/plans/w5-g10.md、protocol「EAI W5（G10）」、w4-rulings W5-1..W5-13、SPEC-JOURNEY §3）。
 *
 *   APP.expPort.NAMES                 訊息名稱（G01 g01-w5 af16cdc 定案）：網頁端只在這裡改；Python 端在 client/rules/port.py
 *   APP.expPort.onCard(card)          收到回港卡（main.js 的 kind: "port"）；以 card_id 去重，kind none 不顯示
 *   APP.expPort.attach() / detach()   進出港口（lobby.js）：只有在港口才顯示卡片
 *   APP.expPort.onReply(ev)           EXP_PORT_CHOICE 的回覆（港口）
 *   APP.expPort.createIsleCheck()     島上「檢查學徒的做法」面板（登島目標是學徒檢查時；EXP_PORT_CHECK 在房內）
 *   APP.expPort.landing(goal)         登島目標：Server 給的 state（landed／swapped／free，W5-17）＋學徒檢查 teach
 *   APP.expPort.recapBox(recap)       EXP_LOG／EXP_CLEAR 的回顧（只有文字，每行是本人的一件事）
 *   APP.expPort.aiRecap(p)／replaceRecap(box, recap)  W5-16：EXP_RECAP 就地取代同一則開著的規則回顧
 *
 * 一次只一張私人卡；只有明確按「先不要這個」才算拒絕，按「回大廳」什麼都不送。沒有每日登入、過期、分數之類的催促（SPEC-JOURNEY §3）。
 * 所有 Server 文字一律 textContent（ui.el 的字串子節點）。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});

  const NAMES = { CARD: "EXP_PORT_CARD", CHOICE: "EXP_PORT_CHOICE", CHECK: "EXP_PORT_CHECK", RECAP: "EXP_RECAP" };
  const TC_LABEL = { change_condition: "換個條件", missing_evidence: "指出缺少的證據", finish: "結束" };

  let card = null;            // 眼前的卡
  let phase = "offer";        // offer → done（接受後的提示）
  let attached = false, box = null, sending = false, note = null;
  const closed = new Set();   // 這次開著畫面時已處理或收起的 card_id（Server 補送同一張不再跳出）

  const ui = () => APP.ui;

  function onCard(c) {
    if (!c || typeof c !== "object" || c.kind === "none" || !c.card_id) return;   // 沒有卡：不假裝有
    if (closed.has(c.card_id) || (card && card.card_id === c.card_id && phase !== "offer")) return;
    if (!card || card.card_id !== c.card_id) { phase = "offer"; note = null; }
    card = c;
    paint();
  }

  function attach() { attached = true; paint(); }
  function detach() { attached = false; if (box) { box.remove(); box = null; } }

  function close() {
    if (card) closed.add(card.card_id);
    card = null; phase = "offer"; note = null;
    if (box) { box.remove(); box = null; }
  }

  function send(action, payload) {
    if (sending) return;
    sending = true;
    APP.api.send(action, payload).then(err => {
      if (err) { sending = false; ui().toast(err, "error"); paint(); }
    });
    paint();
  }

  function onReply(ev) {
    if (!ev || ev.action !== NAMES.CHOICE) return false;
    sending = false;
    const p = ev.payload || {};
    if (!card || p.card_id !== card.card_id || !ev.ok) { paint(); return true; }   // 別張卡的遲到回覆：不換畫面
    if (p.state === "declined") { close(); return true; }
    phase = "done";
    note = card.kind === "teach_check" ? "好，下次登島時可以檢查學徒的做法。" : "好，下次登島時「下一步」會指出這個目標。";
    paint();
    return true;
  }


  // ------------------------------------------------------------------ 畫面
  function paint() {
    if (!attached || !card) { if (box) { box.remove(); box = null; } return; }
    const { el } = ui();
    const body = offerView();
    const n = el("section.port-card.fade-in", { role: "region", "aria-label": "回港卡", "data-card": card.card_id }, body);
    if (box) box.replaceWith(n); else document.body.appendChild(n);
    box = n;
  }

  function offerView() {
    const { el, button } = ui();
    const out = [el("b.port-title", "🧭 回港卡"), el("p.port-text", card.text)];
    if (phase === "done") {
      out.push(el("p.port-note", { role: "status" }, note || ""));
      out.push(el("div.row.end", [button("知道了", close, "small")]));
      return out;
    }
    const acc = button("去做這個", () => send(NAMES.CHOICE, { card_id: card.card_id, action: "accept" }), "small");
    const dec = button("先不要這個", () => send(NAMES.CHOICE, { card_id: card.card_id, action: "decline" }), "small ghost");
    const back = button("回大廳", close, "small ghost");          // 只收起，不送任何選擇（W5-2）
    acc.setAttribute("data-port", "accept"); dec.setAttribute("data-port", "decline"); back.setAttribute("data-port", "close");
    if (sending) { acc.disabled = true; dec.disabled = true; }
    out.push(el("div.row.port-actions", [acc, dec, back]));
    return out;
  }

  /** 檢查學徒的做法（apprentice.TeachCheck.public()）：規則、情境、學徒的說法、學徒拿出的一張證據。
   *  v：view；ctl：{pick, sending, setPick(id), act(action, choice_id)}。 */
  function checkView(v, ctl) {
    const { el, button } = ui();
    const can = a => (v.actions || []).includes(a);
    const out = [el("b.port-title", "🧑‍🎓 檢查學徒的做法"),
      el("div.tc-rule", [el("small", "學徒學過的規則"), el("div", [el("b", v.rule.name), "：", v.rule.content]),
        v.rule.source ? el("small.exp-cite", `出處：${v.rule.source}`) : null]),
      el("div.tc-scene", [el("small", "這次的情境"), el("div", v.scene.prompt)]),
      el("div.tc-claim", [el("small", "學徒說"), el("div", `「${v.claim.text}」`)]),
      el("div.tc-shown", [el("small", "學徒拿出的證據"), ...(v.shown || []).slice(0, 1).map(c => el("div.tc-card", c.text))]),
    ];
    if (v.result) {
      out.push(el("div.tc-result", { role: "status" }, [
        el("div", ["學徒缺少的證據：", el("b", v.result.missing.text)]),
        el("div.exp-logfix", ["正確說法：", v.result.correction]),
        v.result.source ? el("small.exp-cite", `出處：${v.result.source}`) : null,
      ]));
    }
    if (can("missing_evidence")) {
      out.push(el("small", "學徒還缺哪一張證據？"), el("div.tc-choices", { role: "radiogroup", "aria-label": "缺少哪一張證據" },
        (v.evidence_choices || []).map(c => el("button.tc-choice" + (ctl.pick === c.card_id ? ".on" : ""), { type: "button", role: "radio",
          "aria-checked": ctl.pick === c.card_id ? "true" : "false", "data-tc-choice": c.card_id, onclick: () => ctl.setPick(c.card_id) }, c.text))));
    }
    const acts = [];
    if (!v.done) {
      const mk = (a, cls, fn, off) => { const b = button(TC_LABEL[a], fn, cls); b.setAttribute("data-tc", a); if (off || ctl.sending) b.disabled = true; return b; };
      acts.push(mk("change_condition", "small ghost", () => ctl.act("change_condition"), !can("change_condition")));
      if (can("missing_evidence")) acts.push(mk("missing_evidence", "small", () => ctl.act("missing_evidence", ctl.pick), !ctl.pick));
      acts.push(mk("finish", "small ghost", () => ctl.act("finish"), false));
    }
    out.push(el("div.row.port-actions", acts));
    if (v.no_more_conditions && !v.done) out.push(el("small.tc-note", "沒有別的條件可以換了。"));
    return out;
  }

  /** 島上的學徒檢查面板（W5-4、W5-13）：先邀請，按下才送 EXP_PORT_CHECK {}（開始或重送同一畫面）。
   *  RESULT teach_check null＝沒有可檢查的：不開面板，登島目標不變。 */
  function createIsleCheck(goalText) {
    const { el, button } = ui();
    let node = null, view = null, pick = null, sending = false, done = false;
    function send(payload) {
      if (sending) return;
      sending = true;
      APP.api.send(NAMES.CHECK, payload).then(err => { if (err) { sending = false; ui().toast(err, "error"); paint(); } });
      paint();
    }
    function remove() { if (node) { node.remove(); node = null; } document.body.classList.remove("tc-open"); }
    function paint() {
      if (done) { remove(); return; }
      const open = !!(view && !view.done);          // 檢查中：面板較高，先收起對話框（村長的登島說明等），檢查完再恢復
      if (open && !document.body.classList.contains("tc-open")) ui().closeBubble();
      document.body.classList.toggle("tc-open", open);
      let body;
      if (!view) {
        const start = button("檢查學徒的做法", () => send({}), "small");
        start.setAttribute("data-tc", "start");
        if (sending) start.disabled = true;
        body = [el("b.port-title", "🧑‍🎓 學徒"), el("p.port-text", goalText), el("div.row.port-actions", [start])];
      } else if (view.done) {
        body = [el("b.port-title", "🧑‍🎓 檢查學徒的做法"), el("p.port-note", { role: "status" }, "檢查完了。"),
          el("div.row.end", [button("收起", () => { done = true; remove(); }, "small")])];
      } else {
        body = checkView(view, { pick, sending, setPick: id => { pick = id; paint(); },
          act: (action, choice_id) => send(choice_id ? { action, choice_id } : { action }) });
      }
      const n = el("section.port-card.port-check.fade-in" + (view ? "" : ".invite"), { role: "region", "aria-label": "檢查學徒的做法" }, body);
      if (node) node.replaceWith(n); else document.body.appendChild(n);
      node = n;
    }
    function onReply(ev) {
      sending = false;
      if (done) return;
      if (ev.ok) {
        const v = (ev.payload || {}).teach_check;
        if (!v) { done = true; remove(); ui().toast("學徒這次沒有新的情境可以示範。"); return; }
        view = v; pick = null;
      }
      paint();
    }
    paint();
    return { onReply, destroy: () => { done = true; remove(); }, debug: () => ({ view, done }) };
  }

  // ------------------------------------------------------------------ 再登島：目標（W5-3，同趟凍結；只指方向，不自動移動）
  /** goal：EXP_STATE.private.landing_goal（W5-17：state 由 Server 依重查結果填，Client 只讀不推）。
   *  回傳 {state: landed|swapped|teach|free, goal, encounter_id, zone} 或 null。學徒檢查的目標不綁遭遇，顯示為 teach。 */
  function landing(goal) {
    if (!goal || typeof goal !== "object") return null;
    if (goal.state === "free") return { state: "free", goal: null, encounter_id: null, zone: null };
    if (!["landed", "swapped"].includes(goal.state) || !goal.text) return null;
    if (goal.kind === "teach_check" || !goal.encounter_id) return { state: "teach", goal, encounter_id: null, zone: goal.zone };
    return { state: goal.state, goal, encounter_id: goal.encounter_id, zone: goal.zone };
  }

  /** 「下一步」的文字（HTML，包在一個 span 裡，不被 flex 拆成好幾欄；Server 文字一律跳脫）。zoneName：區域名稱（學徒卡用）。 */
  function landingText(L, zoneName, fallback) {
    const esc = ui().esc;
    if (!L) return fallback;
    if (L.state === "free") return `<span>這次島上沒有同一個目標的任務，自由探索吧・${fallback}</span>`;
    if (L.state === "swapped") return `<span>🎯 原活動不在，換成同一個重點的任務：<b>${esc(L.goal.text)}</b>・看地圖上的金色圈</span>`;
    if (L.state === "teach") return `<span>🎯 <b>${esc(L.goal.text)}</b>${zoneName ? `・在〈${esc(zoneName)}〉` : ""}</span>`;
    return `<span>🎯 <b>${esc(L.goal.text)}</b>・看地圖上的金色圈</span>`;
  }

  // ------------------------------------------------------------------ 回顧（AC-JNY-08）
  function recapBox(recap) {
    if (!recap || !Array.isArray(recap.facts) || !recap.facts.length) return null;
    const { el } = ui();
    return el("div.exp-feedback.exp-recap", [el("b", "🧭 這一趟你做到的"),
      el("ul", recap.facts.slice(0, 3).map(f => el("li", { "data-fact": f.fact_id }, String(f.text || ""))))]);
  }

  /** W5-16：AI 回顧（EXP_RECAP）的形狀；不合就 null（Client 已驗，這裡再守一次）。 */
  function aiRecap(p) {
    const r = p && typeof p === "object" && p.recap;
    if (!r || r.source !== "ai" || typeof p.visit_id !== "string" || !Array.isArray(r.facts) || !r.facts.length || r.facts.length > 3) return null;
    if (!r.facts.every(f => f && typeof f.text === "string" && f.text && f.text.length <= 200)) return null;
    return r;
  }

  /** AI 版只換說法：事實 ID（含趟次）要和規則回顧一模一樣，否則是別趟或別則的，不換。 */
  function sameFacts(ids, recap) {
    return ids.length === recap.facts.length && recap.facts.every((f, i) => String(f.fact_id || "") === ids[i]);
  }

  /** W5-16：就地換掉開著的回顧框裡的句子（只換 li 的文字；框、視窗、焦點、捲動都不動）。 */
  function replaceRecap(box, recap) {
    const ul = box && box.querySelector("ul");
    if (!ul || !sameFacts([...ul.children].map(li => li.dataset.fact), recap)) return false;
    const sc = box.closest(".scroll"), top = sc ? sc.scrollTop : 0, focus = document.activeElement;
    ul.replaceChildren(...recap.facts.map(f => ui().el("li", { "data-fact": String(f.fact_id || "") }, String(f.text))));
    box.dataset.source = "ai";
    if (sc) sc.scrollTop = top;
    if (focus && focus !== document.activeElement && document.contains(focus)) focus.focus({ preventScroll: true });
    return true;
  }

  APP.expPort = { NAMES, onCard, attach, detach, onReply, landing, landingText, recapBox, aiRecap, sameFacts, replaceRecap, createIsleCheck,
    debug: () => ({ card, phase, sending }) };
})();
