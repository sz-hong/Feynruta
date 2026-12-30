/* W5 G08 關主「講」回合：選作答方式、證據組句、未作答（docs/plans/w5-g08-contract.md §G；protocol「EAI W5（G08）」）。
 *
 *   APP.expBoss.modeBody(o)      選方式：兩個一樣大、一樣顯眼的按鈕（自由講解／證據組句）＋「這回合先跳過」＋倒數。
 *                                o = {offer, at, onPick(mode), onReady()}；畫面可以操作時呼叫一次 onReady（送 ready）。
 *                                不顯示題目、重點、概念或選題原因（先選再看題，G.2）。
 *   APP.expBoss.composeBody(q, placed, onChange)
 *                                組句：上方空格、下方證據卡；滑鼠、觸控、鍵盤都用按鈕操作（放入、拿回、上移、下移），
 *                                每個按鈕有可讀的名稱；狀態用文字寫出，不只靠顏色。
 *   APP.expBoss.composeReady(q, placed)  每格都放了才可以送出（回錯誤字串或 null）。
 *   APP.expBoss.unansweredText(reason)   未作答的中性說明：跳過、時間到、離線（從不說「錯」）。
 *   APP.expBoss.leftNow(offer, at)       倒數剩幾秒（left_s 減去收到之後經過的秒數；null＝不限時或尚未起算）。
 *   APP.expBoss.roundTimer(get)          結果卡、未作答卡上「下一回合」旁的倒數（文字；10、5 秒時有禮貌地唸一次）。
 *                                        get() → {offer, at, spoken:Set} 或 null；與選方式畫面共用同一個倒數。
 */
(function () {
  "use strict";
  const REASON = {                       // 中性說法：不扣分、不說「錯」（§G.3）
    skipped: "這回合你先跳過了，不扣分。",
    timeout: "這回合時間到了，還沒選作答方式，不扣分。",
    disconnected: "這回合你剛好離線，沒有作答，不扣分。",
  };
  const MODE = {
    free: { icon: "💬", name: "自由講解", desc: "用自己的話講給關主聽" },
    compose: { icon: "🧩", name: "證據組句", desc: "選出證據卡，排成一段說明" },
  };

  function leftNow(offer, at) {
    if (!offer || typeof offer.left_s !== "number") return null;
    return Math.max(0, Math.min(offer.left_s, offer.left_s - Math.floor((performance.now() - at) / 1000)));   // 倒數只往下走
  }

  function modeBody(o) {
    const { el } = APP.ui;
    const offer = o.offer;
    const timer = el("div.exp-modetimer", { role: "timer", "aria-live": "off" });
    const say = el("div.sr-only", { "aria-live": "polite" });     // 只在 10、5 秒時唸一次，不每秒打擾
    const picks = offer.options.map(m => {
      const d = MODE[m];
      const b = el("button.btn.exp-modepick", { type: "button", onclick: () => pick(m) },
        [el("span.exp-modeicon", { "aria-hidden": "true" }, d.icon), el("b", d.name), el("small", d.desc)]);
      b.dataset.mode = m;
      b.setAttribute("aria-label", `${d.name}：${d.desc}`);
      return b;
    });
    const skip = offer.can_skip ? el("button.btn.small.ghost", { type: "button", onclick: () => pick("skip") }, "這回合先跳過") : null;
    if (skip) skip.dataset.mode = "skip";
    const buttons = [...picks, skip].filter(Boolean);
    let done = false, iv = null;
    const spoken = o.spoken || new Set();                // 從結果卡打開時沿用：同一秒數不再唸第二次
    function pick(m) {
      if (done) return;
      done = true;
      buttons.forEach(b => { b.disabled = true; });
      o.onPick(m);
    }
    function paint() {
      const cur = o.get ? o.get() : null;               // ready 的回覆會把 left_s 從 null 換成剩餘秒數
      const left = cur && cur.offer ? leftNow(cur.offer, cur.at) : leftNow(offer, o.at);
      if (left === null) { timer.textContent = ""; timer.hidden = true; return; }
      timer.hidden = false;
      timer.textContent = left > 0 ? `⏳ 還有 ${left} 秒可以選` : "⏳ 時間到了";
      timer.classList.toggle("low", left <= 10);
      if ((left === 10 || left === 5) && !spoken.has(left)) { spoken.add(left); say.textContent = `還有 ${left} 秒`; }
      if (left === 0) { buttons.forEach(b => { b.disabled = true; }); done = true; }
    }
    // 焦點放在整組（不是其中一個按鈕），兩種方式看起來一樣顯眼；Tab 再進到按鈕
    const group = el("div.exp-modepicks", { role: "group", "aria-label": "作答方式：自由講解或證據組句", tabIndex: -1 }, picks);
    const root = el("div.cardbody.exp-modebody", [
      el("div.cardhint", "這回合要講給關主聽。先選一種作答方式，選好才會看到題目；兩種方式一樣算數。"),
      group,
      el("div.row.exp-moderow", [timer, skip]), say,
    ]);
    paint();
    iv = setInterval(() => { if (!root.isConnected) { clearInterval(iv); return; } paint(); }, 250);
    // 畫面真的可以操作了（掛上、看得見、按鈕可按）才送 ready：Server 從這時起算倒數（G.1）
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (!root.isConnected || done || !picks.length) return;
      const r = picks[0].getBoundingClientRect();
      if (r.width > 0 && r.height > 0) o.onReady();
      if (!root.contains(document.activeElement)) group.focus({ preventScroll: true });
    }));
    return root;
  }

  function roundTimer(get) {
    const { el } = APP.ui;
    const t = el("span.exp-modetimer.exp-nexttimer", { role: "timer", "aria-live": "off" });
    const say = el("span.sr-only", { "aria-live": "polite" });
    const root = el("span.exp-nextround-timer", [t, say]);
    const paint = () => {
      const cur = get();
      const left = cur ? leftNow(cur.offer, cur.at) : null;
      if (left === null) { t.hidden = true; t.textContent = ""; return; }
      t.hidden = false;
      t.textContent = left > 0 ? `⏳ 下一回合：${left} 秒內選作答方式` : "⏳ 下一回合的時間到了";
      t.classList.toggle("low", left <= 10);
      if ((left === 10 || left === 5) && cur.spoken && !cur.spoken.has(left)) { cur.spoken.add(left); say.textContent = `下一回合還有 ${left} 秒可以選作答方式`; }
    };
    paint();
    const iv = setInterval(() => { if (!root.isConnected) { clearInterval(iv); return; } paint(); }, 250);
    return root;
  }

  function composeReady(q, placed) {
    return Array.isArray(placed) && placed.length === q.slots && placed.every(Boolean) && new Set(placed).size === q.slots
      ? null : `請把 ${q.slots} 格都放上證據卡。`;
  }

  /** placed：長度 = slots 的陣列（evidence_id 或 null）。onChange(newPlaced, focusKey) 由呼叫端重畫並把焦點放回。 */
  function composeBody(q, placed, onChange) {
    const { el } = APP.ui;
    const byId = Object.fromEntries(q.evidence.map(e => [e.evidence_id, e]));
    const set = (next, focus) => onChange(next, focus);
    const filled = placed.filter(Boolean).length;
    const slots = el("ol.exp-compose-slots", { "aria-label": `你的說明（${filled} / ${q.slots} 格）` }, placed.map((id, i) => {
      const c = id && byId[id];
      if (!c) return el("li.exp-cslot.empty", [el("span.n", String(i + 1)), el("span.ctext", "（空格）")]);
      const up = el("button.btn.small.ghost", { type: "button", disabled: i === 0, "aria-label": `第 ${i + 1} 格「${c.text}」上移`,
        onclick: () => { const n = placed.slice(); [n[i - 1], n[i]] = [n[i], n[i - 1]]; set(n, `up:${id}`); } }, "↑");
      const down = el("button.btn.small.ghost", { type: "button", disabled: i === placed.length - 1, "aria-label": `第 ${i + 1} 格「${c.text}」下移`,
        onclick: () => { const n = placed.slice(); [n[i + 1], n[i]] = [n[i], n[i + 1]]; set(n, `down:${id}`); } }, "↓");
      const out = el("button.btn.small.ghost", { type: "button", "aria-label": `把第 ${i + 1} 格「${c.text}」拿回`,
        onclick: () => { const n = placed.slice(); n[i] = null; set(n, `add:${id}`); } }, "拿回");
      up.dataset.cmove = "up"; down.dataset.cmove = "down"; out.dataset.cmove = "out";
      [up, down, out].forEach(b => { b.dataset.eid = id; });
      const li = el("li.exp-cslot.full", [el("span.n", String(i + 1)), el("span.ctext", c.text), el("span.exp-cslot-tools", [up, down, out])]);
      li.dataset.eid = id;
      return li;
    }));
    const pool = el("div.exp-compose-pool", { role: "group", "aria-label": "證據卡" }, q.evidence.map(e => {
      const used = placed.includes(e.evidence_id);
      const b = el("button.btn.small.exp-ccard" + (used ? ".used" : ""), { type: "button", disabled: used,
        "aria-label": used ? `「${e.text}」已放進說明` : `把「${e.text}」放進下一個空格`,
        onclick: () => {
          const i = placed.indexOf(null);
          if (i < 0) return;
          const n = placed.slice(); n[i] = e.evidence_id; set(n, `add:${e.evidence_id}`);
        } }, [e.text, used ? el("small", "（已放入）") : null]);
      b.dataset.eid = e.evidence_id;
      b.dataset.cadd = "1";
      return b;
    }));
    return el("div.cardbody.exp-compose", [
      el("div.cardhint.exp-composehint", `挑 ${q.slots} 張證據卡照因果排好（有的用不到）；放好的可以上移、下移或拿回。`),
      el("label", `你的說明（已放 ${filled} / ${q.slots} 格）`), slots, el("label", "證據卡"), pool,
    ]);
  }

  /** 送出後的結果：你排的順序（文字），不顯示正解順序（Server 沒給）。 */
  function composeAnswerList(q, ids) {
    const { el } = APP.ui;
    const byId = Object.fromEntries((q.evidence || []).map(e => [e.evidence_id, e.text]));
    return el("ol.list.exp-compose-answer", (ids || []).map(id => el("li.item.static", byId[id] || "")));
  }

  /** PR #82／G04 compose_reveal → {diff, label, list}；和玩家送出的不一致（或沒有）→ null，照舊不顯示。
   *  diff：一句規則寫成的「最關鍵的一處」（干擾卡附審過的理由）；list：對到的或最接近的排法，每張卡的出處收起來。 */
  function revealFor(rv, answer, q) {
    const { el } = APP.ui;
    if (!rv || !Array.isArray(rv.order) || !rv.order.length || !Array.isArray(answer)) return null;
    const text = Object.fromEntries([...((q && q.evidence) || []).map(e => [e.evidence_id, e.text]), ...rv.order.map(c => [c.evidence_id, c.text])]);
    const d = rv.difference;
    if (rv.matched ? d : !d || answer[d.slot] !== d.evidence_id || (rv.order[d.slot] || {}).evidence_id !== d.expected_id) return null;
    let diff = null;
    if (d) {
      const mine = el("b", `「${text[d.evidence_id] || ""}」`);
      diff = el("div.item.static.exp-cdiff", d.kind === "distractor"
        ? [`第 ${d.slot + 1} 格放了`, mine, "，這張卡用不到。", d.reason ? el("div", d.reason) : null]
        : [`第 ${d.slot + 1} 格應該是`, el("b", `「${text[d.expected_id]}」`), "，你放的是", mine, "。"]);
    }
    const list = el("ol.list.exp-creveal", rv.order.map(c => el("li.item.static", [c.text,
      c.source ? el("details.exp-source", [el("summary", "出處"), el("div.muted", c.source)]) : null])));
    return { diff, label: rv.one_of_several ? "其中一種排法" : rv.matched ? "你排的就是這樣" : "可以這樣排", list };
  }
  APP.expBoss = { modeBody, composeBody, composeReady, composeAnswerList, unansweredText: r => REASON[r] || REASON.skipped, leftNow, roundTimer, revealFor, MODE };
})();
