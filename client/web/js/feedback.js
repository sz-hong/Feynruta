/* 答題回饋與獎勵時刻（client-ui §1.6 F4、F5）。
 *
 *   APP.fx.fly(from, to, glyph, n)        燈火（或其他圖示）從 from 飛進 to（元素或選擇器）
 *   APP.fx.celebrate(icon, title, sub, s)  置中的小演出（≤ 1.5 秒，點擊或按任意鍵跳過），s 是音效名稱
 *   APP.fx.saidRight(items)                結算第一行「這一場你講對了什麼」
 *
 * 系統設定「減少動態效果」時不播放動畫：飛行直接略過，演出只顯示靜態的文字。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const FLY_MS = 700, SHOW_MS = 1500;

  const node = x => (typeof x === "string" ? document.querySelector(x) : x);
  const center = n => { const r = n.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; };

  function fly(from, to, glyph = "🏮", n = 3) {
    const a = node(from), b = node(to);
    if (!a || !b || APP.reducedMotion()) return;
    const p = center(a), q = center(b);
    for (let i = 0; i < n; i++) {
      const s = document.createElement("div");
      s.className = "fx-fly";
      s.textContent = glyph;
      s.style.left = `${p.x + (i - (n - 1) / 2) * 18}px`;
      s.style.top = `${p.y}px`;
      document.body.appendChild(s);
      setTimeout(() => {
        s.style.transition = `transform ${FLY_MS}ms cubic-bezier(.5,-0.3,.7,1), opacity ${FLY_MS}ms ease-in`;
        s.style.transform = `translate(${q.x - p.x - (i - (n - 1) / 2) * 18}px, ${q.y - p.y}px) scale(.6)`;
        s.style.opacity = "0.2";
      }, 20 + i * 90);
      setTimeout(() => s.remove(), FLY_MS + 140 + i * 90);
    }
    setTimeout(() => { b.classList.remove("fx-bump"); void b.offsetWidth; b.classList.add("fx-bump"); }, FLY_MS + 60);
  }

  let showing = null;
  const queue = [];
  function celebrate(icon, title, sub, sound) {
    queue.push([icon, title, sub, sound]);
    if (!showing) next();
  }
  function next() {
    const item = queue.shift();
    if (!item) { showing = null; return; }
    const [icon, title, sub, sound] = item;
    if (sound && APP.sound) APP.sound.play(sound);
    const box = document.createElement("div");
    box.className = "fx-celebrate" + (APP.reducedMotion() ? " still" : "");
    box.setAttribute("role", "status");
    box.innerHTML = `<div class="fx-card"><div class="fx-icon">${icon}</div><div class="fx-title"></div><div class="fx-sub"></div></div>`;
    box.querySelector(".fx-title").textContent = title;
    box.querySelector(".fx-sub").textContent = sub || "";
    document.body.appendChild(box);
    let done = false;
    const close = () => {
      if (done) return;
      done = true;
      window.removeEventListener("keydown", skip, true);
      box.removeEventListener("pointerdown", close);
      box.classList.add("out");
      setTimeout(() => { box.remove(); next(); }, APP.reducedMotion() ? 0 : 200);
    };
    const skip = () => close();         // 任意鍵跳過（不攔截按鍵本身）
    box.addEventListener("pointerdown", close);
    window.addEventListener("keydown", skip, true);
    showing = { close };
    setTimeout(close, SHOW_MS);
  }

  /** 結算第一行：「這一場你講對了什麼」，列出講對的概念；一個都沒有時鼓勵再試一次。 */
  function saidRight(items) {
    const el = APP.ui.el;
    const uniq = [...new Set(items.filter(Boolean))];
    return el("div.fx-said", [
      el("div.fx-said-h", "這一場你講對了什麼"),
      uniq.length ? el("div.fx-said-list", uniq.map(t => el("span.fx-said-item", `✅ ${t}`)))
        : el("div.muted", "這一場還沒有講對的，看看下面的正確說法，下一場再試一次。"),
    ]);
  }

  APP.fx = { fly, celebrate, saidRight, get showing() { return !!showing; } };
})();
