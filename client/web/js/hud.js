/* HUD：疊在 3D 場景上的遊戲介面元件（木牌、卷軸、按鈕、提示訊息、對話卷軸）。 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});

  /** el("div.board.fade-in", {style:{...}, onclick}, [children 或文字]) */
  function el(spec, attrs, children) {
    const [tag, ...classes] = spec.split(".");
    const node = document.createElement(tag || "div");
    if (classes.length) node.className = classes.join(" ");
    if (attrs && (typeof attrs !== "object" || Array.isArray(attrs) || attrs instanceof Node)) { children = attrs; attrs = null; }
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "style" && typeof v === "object") Object.entries(v).forEach(([sk, sv]) => { if (sk.startsWith("--")) node.style.setProperty(sk, sv); else node.style[sk] = sv; });
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else if (k === "html") node.innerHTML = v;
      else if (k in node && k !== "list") node[k] = v;
      else node.setAttribute(k, v === true ? "" : v);
    }
    const add = c => {
      if (c === null || c === undefined || c === false) return;
      if (Array.isArray(c)) c.forEach(add);
      else node.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
    };
    add(children);
    return node;
  }

  const hud = document.getElementById("hud");
  // 單引號也要跳脫（QA 安全審查 Low）：字串可能放進單引號屬性
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function clear() { hud.innerHTML = ""; }
  function mount(node) { hud.appendChild(node); return node; }
  function button(text, onclick, cls = "") { return el("button.btn" + (cls ? "." + cls.split(" ").join(".") : ""), { onclick, type: "button" }, text); }

  function toast(text, level = "info", ms = 3200) {
    const box = document.getElementById("toasts");
    const t = el("div.toast" + (level === "error" ? ".error" : ""), text);
    box.appendChild(t);
    setTimeout(() => { t.style.transition = "opacity .4s"; t.style.opacity = "0"; }, ms);
    setTimeout(() => t.remove(), ms + 450);
  }

  /** 對話卷軸。buttons: [{text, cls, onclick → 回傳 false 不關閉, primary, danger}]
   *  Enter 按的主要按鈕：標了 primary 的那顆；沒標時是最後一顆，但有 danger（破壞性）按鈕時改成第一顆不是 danger 的（返回）。 */
  function modal(title, content, buttons) {
    const m = document.getElementById("modal");
    m.innerHTML = "";
    const close = () => { m.classList.remove("open"); m.innerHTML = ""; };
    const list = buttons && buttons.length ? buttons : [{ text: "知道了" }];
    let pi = list.findIndex(b => b.primary);
    if (pi < 0) pi = list.some(b => b.danger) ? list.findIndex(b => !b.danger) : list.length - 1;
    const btns = list.map((b, i) => {
      const n = button(b.text, () => { if (!b.onclick || b.onclick() !== false) close(); }, b.cls || "");
      if (i === pi) n.setAttribute("data-primary", "1");
      if (b.danger) n.setAttribute("data-danger", "1");
      return n;
    });
    const body = typeof content === "string" ? el("div", { html: content }) : content;
    m.appendChild(el("div.scroll.fade-in", [el("h3", title), body, el("div.row.end", { style: { marginTop: "14px" } }, btns)]));
    m.classList.add("open");
    m.onclick = e => { if (e.target === m) close(); };
    return close;
  }

  /**
   * 鍵盤（client-ui §1.5 G9）：Esc 關閉最上層的對話卷軸，沒有卷軸時交給目前畫面的 onEscape（圖書塔回港口等）；
   * Enter 按下對話卷軸的主要按鈕（data-primary；破壞性的確認框是「返回」），正在選字時不攔截；
   * 焦點在對話卷軸裡的按鈕、<summary>、輸入框、連結時交給瀏覽器（按下的就是焦點那顆，uxredesign R8）。
   * 用捕獲階段先處理，處理過就停止傳遞，各畫面自己的按鍵（探險、港口）才不會同時觸發。
   */
  function onKey(e) {
    if (e.isComposing || e.repeat) return;
    const m = document.getElementById("modal");
    const open = m.classList.contains("open");
    const a = document.activeElement;
    if (e.key === "Escape") {
      if (open) { e.preventDefault(); e.stopImmediatePropagation(); m.classList.remove("open"); m.innerHTML = ""; return; }
      if (a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName)) return;      // 輸入框自己處理（例如聊天室 Esc 離開輸入框）
      const s = APP.screens && APP.screens[APP.store && APP.store.screen];
      if (s && typeof s.onEscape === "function" && s.onEscape() !== false) { e.preventDefault(); e.stopImmediatePropagation(); }
      return;
    }
    if (e.key === "Enter" && open) {
      if (a && m.contains(a) && /^(BUTTON|SUMMARY|SELECT|A|INPUT|TEXTAREA)$/.test(a.tagName)) return;
      const main = m.querySelector(".scroll > .row.end > button[data-primary]");
      e.preventDefault(); e.stopImmediatePropagation();      // 焦點在背後的按鈕時也不能讓它再被按一次
      if (main && !main.disabled) main.click();
    }
  }
  window.addEventListener("keydown", onKey, true);

  function veil(html) {
    const v = document.getElementById("veil");
    if (!html) { v.classList.remove("open"); v.innerHTML = ""; return; }
    v.innerHTML = html;
    v.classList.add("open");
  }

  /** 3D 物件上方的 HTML 標籤（跟著物件移動）。 */
  const labelLayer = document.getElementById("labels");
  const labels = new Set();
  function label3d(object, html, opts = {}) {
    const node = el("div.label3d" + (opts.onclick ? "" : ".passive"), { html, onclick: opts.onclick });
    labelLayer.appendChild(node);
    const entry = { object, node, offset: opts.offset || 1.2 };
    labels.add(entry);
    return { node, remove() { node.remove(); labels.delete(entry); }, set(html2) { node.innerHTML = html2; entry.w = 0; } };
  }
  function clearLabels() { labels.forEach(l => l.node.remove()); labels.clear(); }
  const _v = new THREE.Vector3();
  // 名牌的安全區（client-ui §1.4）：上方留給頂部資訊列，其餘三邊留一點邊距
  const SAFE = { top: 100, side: 8, bottom: 8 };      // 上方：頂部資訊列＋「下一步」提示列（G3）
  // 名牌互相重疊時（uxredesign R11）：離鏡頭近的先放，遠的那個和已放的重疊就先藏起來（依距離只顯示一個）
  function updateLabels(camera, w, h) {
    const shown = [];
    labels.forEach(l => {
      if (!l.object.parent || l.node.classList.contains("hidden")) { l.node.style.display = "none"; return; }
      l.object.getWorldPosition(_v);
      _v.y += l.offset;
      _v.project(camera);
      // 名牌錨點在物件上方，所以上緣多容許一點：物件還在畫面裡時名牌貼著安全區上緣；物件出了畫面就不顯示
      const visible = _v.z < 1 && _v.x > -1.05 && _v.x < 1.05 && _v.y > -1.05 && _v.y < 1.3;
      if (!visible) { l.node.style.display = "none"; return; }
      l.node.style.display = "";
      if (!l.w) { l.w = l.node.offsetWidth; l.h = l.node.offsetHeight; }   // 名牌大小只在內容變了才重新量
      const x = (_v.x + 1) / 2 * w, y = (1 - _v.y) / 2 * h;               // 名牌底邊中點（translate(-50%, -100%)）
      const hw = Math.min(l.w / 2, w / 2 - SAFE.side);
      const cx = Math.min(w - SAFE.side - hw, Math.max(SAFE.side + hw, x)), by = Math.min(h - SAFE.bottom, Math.max(SAFE.top + l.h, y));
      l.node.style.left = cx + "px";
      l.node.style.top = by + "px";
      shown.push({ l, z: _v.z, x0: cx - hw, x1: cx + hw, y0: by - l.h, y1: by });
    });
    shown.sort((a, b) => a.z - b.z);
    const kept = [];
    for (const r of shown) {
      if (kept.some(k => r.x0 < k.x1 - 2 && r.x1 > k.x0 + 2 && r.y0 < k.y1 - 2 && r.y1 > k.y0 + 2)) r.l.node.style.display = "none";
      else kept.push(r);
    }
  }

  /**
   * 「下一步」提示列（client-ui §1.5 G3）：每個畫面左上固定一行，由畫面依狀態更新。
   * html 是一句不超過 15 個中文字的提示（可含 <b>、<kbd>）；傳空字串就收起來。
   */
  let nextNode = null;
  function nextStep(html) {
    if (!html) { if (nextNode) nextNode.remove(); nextNode = null; return; }
    if (!nextNode || !nextNode.isConnected) nextNode = mount(el("div.chip.nextstep", { "aria-live": "polite" }));
    const h = `<span class="nextk">下一步</span>${html}`;
    if (nextNode._h !== h) { nextNode.innerHTML = h; nextNode._h = h; nextNode.classList.remove("pulse"); void nextNode.offsetWidth; nextNode.classList.add("pulse"); }
  }

  /**
   * 情境式按鍵提示（client-ui §1.5 G5）：第一次需要某個操作時，在畫面中下方顯示大的按鍵圖示；
   * 玩家做過一次（done）就消失並記住（localStorage feyn.hint.<帳號>.<key>）。一次只顯示一個；
   * 顯示時 body 加上 .has-keyhint，角落的小字說明先藏起來。
   */
  const hintKey = k => `feyn.hint.${(APP.store && APP.store.state && APP.store.state.user) || "_"}.${k}`;
  let hintNode = null, hintCur = null;
  const hints = {
    seen(k) { try { return localStorage.getItem(hintKey(k)) === "1"; } catch (e) { return false; } },
    show(k, html) {
      if (hints.seen(k) || hintCur === k) return;
      if (hintNode) hintNode.remove();
      hintCur = k;
      hintNode = el("div.keyhint", { html });
      document.body.appendChild(hintNode);
      document.body.classList.add("has-keyhint");
    },
    done(k) {
      try { localStorage.setItem(hintKey(k), "1"); } catch (e) { /* 無法記住就算了 */ }
      if (hintCur === k) hints.hide();
    },
    hide(k) {
      if (k && hintCur !== k) return;
      if (hintNode) hintNode.remove();
      hintNode = null; hintCur = null;
      document.body.classList.remove("has-keyhint");
    },
    current: () => hintCur,
  };
  APP.hints = hints;

  /**
   * 對話泡泡（client-ui §1.5 G6）：畫面下方一位角色說一兩句話，不擋操作。
   * opts.ms 之後自動收起（0＝不自動收起）；opts.ok 顯示一顆「好」。回傳收起的函式。一次只有一個。
   */
  let bubbleNode = null, bubbleTimer = null;
  function bubble(who, html, opts = {}) {
    closeBubble();
    const ok = opts.ok ? button(opts.ok, () => closeBubble(), "small") : null;
    bubbleNode = el("div.bubble", [el("div.bubblewho", who), el("div.bubbletext", { html }), ok]);
    document.body.appendChild(bubbleNode);
    if (opts.ms !== 0) bubbleTimer = setTimeout(closeBubble, opts.ms || 6000);
    return closeBubble;
  }
  function closeBubble() {
    clearTimeout(bubbleTimer);
    if (bubbleNode) bubbleNode.remove();
    bubbleNode = null;
  }

  /** 系統設定「減少動態效果」（client-ui §1.6）：動畫只留結果。 */
  const RM = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  APP.reducedMotion = () => !!(RM && RM.matches);

  APP.ui = { el, esc, clear, mount, button, toast, modal, veil, label3d, clearLabels, updateLabels, nextStep, bubble, closeBubble };
})();
