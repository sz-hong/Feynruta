/* W4 P1-A 的探險輔助（protocol §3「EAI P1-A（W4）」；SPEC-EXP-AI §3.4、§5；SPEC-EXP-LEARN §3.5；AC-EAI-07、08）。
 *
 * APP.expAssist.reasonText(reason_key)          選題原因的行為描述（未知鍵用通用句，不顯示鍵名）
 * APP.expAssist.directorCard(msg, onDismiss)    EXP_DIRECTOR 的私人建議卡：非模態、可忽略、Esc／按鈕關閉
 * APP.expAssist.guideBox(guide, {multi, send, onSkip})   EXP_GUIDE：台詞（跟隨＝學徒說；隱藏或多人＝村民說）＋本人的控制
 * APP.expAssist.createIdle({limitMs, paused, send})  45 秒閒置計時：暫停時不累計；到點送一次；dismiss() 之後不再催
 *
 * 安全：所有 Server 文字一律走 textContent（APP.ui.el 的子節點字串），不用 innerHTML。
 * 隱私：這裡只畫本人收到的私人訊息；不讀也不畫任何其他人的欄位。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});

  // backend/learning/director.py REASON_TEMPLATES（同文字；只描述行為，不評論能力，SPEC-EXP-LEARN §3.5）
  const REASON_TEXT = {
    "director.sure_wrong": "上次你很有把握的一題結果和預想不同，先找一個能驗證它的反例。",
    "director.two_not_ok": "最近兩題都還沒完全答對，換成教具或一次只改一個條件來看。",
    "director.two_skips": "最近兩次反問都先跳過了，這次改用不必打字的證據或排列任務。",
    "director.two_indep_ok": "最近兩題都自己答對了，換一個不同的場景用同一個道理。",
    "director.fallback": "依你目前的紀錄，沿用下一步建議。",
    "boss.sure_wrong_new_context": "這一回合給你換了新情境，驗證你上次很有把握的那個想法。",
    "boss.sure_wrong_new_item": "換個例子，看看上次的想法還適用嗎？",   // W5v（W4-SEC-8）：不是新情境；W6-8 PM 2026-12-26 核可
  };
  const reasonText = key => REASON_TEXT[key] || REASON_TEXT["director.fallback"];

  function directorCard(msg, onDismiss) {
    const { el } = APP.ui;
    const close = el("button.btn.small.ghost", { type: "button", "aria-label": "關閉這個建議", onclick: () => onDismiss() }, "知道了");
    return el("div.exp-director", { role: "status", "aria-live": "polite" },
      [el("div.exp-director-head", "🧭 可以試試"), el("div.exp-director-text", String(msg.text || "")), close]);
  }

  const GUIDE_BTNS = [["follow", "跟著我"], ["hidden", "隱藏學徒"], ["muted", "關閉主動示範"], ["help", "💡 求助"]];
  function guideBox(guide, o) {
    const { el } = APP.ui;
    const villager = o.multi || guide.mode === "hidden";            // 隱藏＝同樣內容改由村民說；多人沒有學徒實體（SPEC-EXP-AI §5）
    const parts = [];
    if (guide.line && guide.line.text && !o.lineHidden) {
      const demo = guide.line.intent_id === "demo";                  // I-13：探索中的示範句，附出處（cite）
      parts.push(el("div.exp-guideline", [demo ? el("span.tag.exp-demo", "示範") : null, demo ? " " : null,
        el("b.exp-speaker", villager ? "🧑‍🌾 村民" : "🐣 學徒"), "：", guide.line.text,
        demo && typeof guide.line.cite === "string" && guide.line.cite ? el("small.exp-cite", `出處：${guide.line.cite}`) : null,
        " ", el("button.btn.small.ghost", { type: "button", onclick: () => o.onSkip() }, "略過")]));
    }
    if (!o.multi) {
      parts.push(el("div.exp-guidectl", { role: "group", "aria-label": "學徒" }, GUIDE_BTNS.map(([a, t]) => {
        const b = el("button.btn.small" + (guide.mode === a ? "" : ".ghost"), { type: "button", onclick: () => o.send(a) }, t);
        b.dataset.guide = a;
        if (a !== "help") b.setAttribute("aria-pressed", guide.mode === a ? "true" : "false");
        if (o.pending && o.pending !== a && a !== "help") b.disabled = true;
        return b;
      })));
    }
    if (!parts.length) return null;
    return el("div.exp-guide", { role: "region", "aria-label": villager ? "村民" : "學徒" }, parts);
  }

  /** 閒置計時（AC-EAI-08）：每 tickMs 取樣一次；取樣時若在暫停狀態，這一段不累計（暫停不歸零）。 */
  function createIdle(o) {
    const limit = o.limitMs || 45000, now = o.now || (() => performance.now());
    let ms = 0, last = now(), sent = false, off = false;
    const timer = setInterval(tick, o.tickMs || 500);
    function tick() {
      const t = now(), dt = t - last;
      last = t;
      if (off || sent || o.paused()) return;
      ms += dt;
      if (ms >= limit) { sent = true; o.send(); }
    }
    return {
      activity() { ms = 0; last = now(); sent = false; },
      dismiss() { off = true; },
      destroy() { clearInterval(timer); },
      state: () => ({ ms, sent, off }),
    };
  }

  APP.expAssist = { REASON_TEXT, reasonText, directorCard, guideBox, createIdle };
})();
