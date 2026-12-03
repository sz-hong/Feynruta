/* 卡片引導器：一次只出現一張卡，一步一步完成（參考 Duolingo 一題一畫面、Brilliant 把大問題拆小、CER 句型鷹架）。
 *
 *   const node = APP.deck({
 *     state,            // 持久化的物件（放在草稿裡），記住目前在第幾張：{ i, review }
 *     cards: [{ key, icon, kicker, title, hint, body: () => Node, ready: () => true | "還缺什麼",
 *               summary: () => "攤開檢查時顯示的文字", tone: "crack" | "gold" | undefined }],
 *     review: { title, sub } | null,   // 最後攤開全部卡片檢查；null 表示沒有檢查桌（例如結算）
 *     submit: { text, done, doneText, onclick: async () => bool },
 *     onAdvance(card, index, el),       // 完成一張卡時（給 3D 動畫用）；回傳毫秒數會等動畫播完再出下一張
 *     onMove(),                         // 換卡後（給外部更新狀態用）
 *     finish: { text, onclick: async () => bool },   // 沒有檢查桌時，最後一張按下去就送出
 *   });
 *
 * 卡片只在客戶端收集答案，最後一次送出，因此協定不變。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});

  /** 把一個詞插入目前（或最近）聚焦的輸入框游標處。 */
  let lastField = null;
  document.addEventListener("focusin", e => { if (e.target.matches && e.target.matches(".cardx input, .cardx textarea")) lastField = e.target; });
  function insertAtCursor(text, fallback) {
    const f = (lastField && document.body.contains(lastField) && !lastField.disabled) ? lastField : fallback;
    if (!f) return;
    const s = f.selectionStart ?? f.value.length, e = f.selectionEnd ?? f.value.length;
    f.value = f.value.slice(0, s) + text + f.value.slice(e);
    f.focus();
    const pos = s + text.length;
    try { f.setSelectionRange(pos, pos); } catch (err) { /* select 等元素沒有游標 */ }
    f.dispatchEvent(new Event("input", { bubbles: true }));
  }

  /** 句型詞塊：點一下插入輸入框。 */
  function starters(words, fallback) {
    const { el } = APP.ui;
    return el("div.starters", words.map(w => el("span.starter", { onmousedown: e => e.preventDefault(), onclick: () => insertAtCursor(w, typeof fallback === "function" ? fallback() : fallback) }, w)));
  }

  /** 字數條：太短、剛好、太長。 */
  function meter(input, max, min = 6) {
    const { el } = APP.ui;
    const fill = el("i"), txt = el("span");
    const node = el("div.meter", [el("div.meterbar", [fill]), txt]);
    const paint = () => {
      const n = input.value.trim().length;
      fill.style.width = Math.min(100, (n / max) * 100) + "%";
      node.className = "meter " + (n === 0 ? "empty" : n > max ? "over" : n < min ? "short" : "good");
      txt.textContent = n === 0 ? `0 / ${max}` : n > max ? `${n} / ${max}・太長了，拆成兩句` : n < min ? `${n} / ${max}・再多講一點` : `${n} / ${max}・剛好`;
    };
    input.addEventListener("input", paint);
    paint();
    return node;
  }

  function deck(opts) {
    const { el, button, esc } = APP.ui;
    const cards = opts.cards || [];
    const state = opts.state || {};
    if (typeof state.i !== "number") state.i = 0;
    state.i = Math.max(0, Math.min(state.i, cards.length - 1));
    const host = el("div.deck");
    let dir = 0;

    const val = x => (typeof x === "function" ? x() : x);
    const readyOf = c => { const r = c.ready ? c.ready() : true; return r === true || r === undefined ? true : r; };

    function go(i, d) {
      dir = d;
      if (i >= cards.length) { if (opts.review) { state.review = true; paint(); opts.onMove && opts.onMove(); return; } i = cards.length - 1; }
      state.review = false;
      state.i = Math.max(0, Math.min(i, cards.length - 1));
      paint();
      opts.onMove && opts.onMove();
    }

    async function advance(cardEl, btn) {
      const c = cards[state.i];
      const r = readyOf(c);
      if (r !== true) { APP.ui.toast(r, "error"); cardEl.classList.remove("shake"); void cardEl.offsetWidth; cardEl.classList.add("shake"); return; }
      if (state.i === cards.length - 1 && !opts.review && opts.finish) {
        if (btn) btn.disabled = true;
        const ok = await opts.finish.onclick();
        if (!ok && btn) btn.disabled = false;
        return;
      }
      const wait = opts.onAdvance ? (opts.onAdvance(c, state.i, cardEl) || 0) : 0;   // 可回傳毫秒數：先播 3D 動畫再出下一張
      cardEl.classList.add("out");
      setTimeout(() => go(state.i + 1, 1), Math.max(220, wait));
    }

    function dots() {
      return el("div.dots", [
        ...cards.map((c, i) => el("span.dot" + (i === state.i && !state.review ? ".now" : "") + (readyOf(c) === true && c.filled && c.filled() ? ".done" : ""),
          { title: c.title, onclick: () => go(i, i < state.i ? -1 : 1) })),
        opts.review ? el("span.dot.review" + (state.review ? ".now" : ""), { title: opts.review.title, onclick: () => go(cards.length, 1) }) : null,
      ]);
    }

    function cardView() {
      const c = cards[state.i];
      const last = state.i === cards.length - 1;
      const body = c.body();
      const nextText = c.nextText ? c.nextText() : last ? (opts.review ? "完成，攤開檢查 ▶" : opts.finish ? opts.finish.text : "完成") : "下一張 ▶";
      const nextBtn = (last && !opts.review && !opts.finish && !c.nextText) || c.noNext ? el("span") : button(nextText, () => advance(view, nextBtn), "small");
      const nav = el("div.cardnav", [
        state.i > 0 && !opts.noBack ? button("◀", () => go(state.i - 1, -1), "small ghost") : el("span"),
        el("span.count", `${state.i + 1} / ${cards.length}`),
        nextBtn,
      ]);
      const anim = dir === null ? ".still" : dir > 0 ? ".in-r" : dir < 0 ? ".in-l" : ".in";   // 原地重畫（refresh）不播進場動畫
      const view = el("div.cardx" + (c.tone ? "." + c.tone : "") + anim, [
        el("div.cardhead", [c.icon ? el("span.cardicon", c.icon) : null, el("div", [
          c.kicker ? el("div.kicker", c.kicker) : null, el("div.cardtitle", { html: val(c.title) })])]),
        val(c.hint) ? el("div.cardhint", { html: val(c.hint) }) : null,
        el("div.cardbody", body),
        nav,
      ]);
      view.addEventListener("keydown", e => {
        if (e.key === "Enter" && !e.shiftKey && e.target.tagName !== "TEXTAREA" && e.target.tagName !== "BUTTON" && !c.noNext) { e.preventDefault(); advance(view, nextBtn); }
      });
      return view;
    }

    function reviewView() {
      const s = opts.submit || {};
      const problems = cards.map(readyOf).filter(r => r !== true);
      const fan = el("div.fan", cards.map((c, i) => el("div.mini" + (c.tone ? "." + c.tone : ""), {
        style: { "--k": String(i - (cards.length - 1) / 2), animationDelay: (i * 60) + "ms" },
        title: "點一下回去修改", onclick: () => go(i, -1),
      }, [el("div.minititle", [c.icon ? c.icon + " " : "", el("span", { html: val(c.title) })]),
        el("div.minibody", { html: (c.summary ? c.summary() : "") || "<span class='muted'>（空白）</span>" })])));
      const submit = button(s.done ? (s.doneText || "已送出 ✔") : (s.text || "送出"), async () => {
        if (problems.length) { APP.ui.toast(problems[0], "error"); return; }
        submit.disabled = true;
        const ok = await s.onclick();
        if (!ok) submit.disabled = false;
      }, "wide");
      submit.disabled = !!s.done;
      return el("div.cardx.review" + (dir === null ? ".still" : ".in-r"), [
        el("div.cardhead", [el("span.cardicon", "🗂"), el("div", [el("div.kicker", "最後一步"), el("div.cardtitle", opts.review.title || "攤開檢查")])]),
        opts.review.sub ? el("div.cardhint", { html: opts.review.sub }) : null,
        fan,
        problems.length ? el("div.problem", "⚠ " + problems[0]) : null,
        el("div", { style: { height: "8px" } }), submit,
        el("div.cardnav", [button("◀ 回到上一張", () => go(cards.length - 1, -1), "small ghost"), el("span"), el("span")]),
      ]);
    }

    function paint() {
      host.innerHTML = "";
      const remaining = state.review ? 0 : cards.length - state.i - 1;
      host.appendChild(dots());
      host.appendChild(el("div.stack", { style: { "--left": String(Math.min(3, remaining)) } }, [
        ...Array.from({ length: Math.min(3, remaining) }, (_, k) => el("div.ghostcard", { style: { "--n": String(k + 1) } })),
        state.review && opts.review ? reviewView() : cardView(),
      ]));
      const first = host.querySelector(".cardx input:not([disabled]), .cardx textarea:not([disabled])");
      if (first && dir) setTimeout(() => first.focus({ preventScroll: true }), 260);
    }

    paint();
    host.refresh = () => { dir = null; paint(); };   // 同一張卡內容變了（例如點了選項）：重畫但不重播動畫
    host.go = go;
    return host;
  }

  /** 從畫面上的元素飛出一個小東西到螢幕座標（例如石頭飛上橋）。 */
  function flyToken(fromEl, to, html, cls = "") {
    const { el } = APP.ui;
    if (!fromEl || !to) return;
    const r = fromEl.getBoundingClientRect();
    const tok = el("div.flytoken" + (cls ? "." + cls : ""), { html });
    tok.style.left = (r.left + r.width / 2) + "px";
    tok.style.top = (r.top + r.height / 2) + "px";
    document.body.appendChild(tok);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      tok.style.left = to.x + "px";
      tok.style.top = to.y + "px";
      tok.classList.add("go");
    }));
    setTimeout(() => tok.remove(), 900);
  }

  /** 3D 世界座標 → 螢幕座標。 */
  function screenOf(vec3) {
    const W = APP.world;
    if (!W || !W.camera) return null;
    const v = vec3.clone().project(W.camera);
    return { x: (v.x + 1) / 2 * window.innerWidth, y: (1 - v.y) / 2 * window.innerHeight };
  }

  APP.deck = deck;
  APP.cards = { starters, meter, insertAtCursor, flyToken, screenOf };
})();
