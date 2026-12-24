/* 語音套件的安裝畫面（G11，PM-15；ADR-0002 §11）。
 *
 *   APP.voicePack.onEvent(ev)   main.js 的 kind: "voicepack"（只有 Client 設定 FEYNRUTA_VOICE 開著才會來）：
 *                               {installed, school, download_bytes, install_bytes, need_bytes, free_bytes, partial_bytes,
 *                                source, version, env, machine_dir, files, leftover, phase, done, total, error, error_text}
 *   APP.voicePack.entry()       港口選單裡的入口按鈕（沒有事件時藏起來）
 *   APP.voicePack.open()        打開安裝畫面
 *
 * 安裝前先說清楚：下載多大、需要多少空間、這台電腦還有多少、沒有網路時怎麼裝（學校預先部署）。
 * 只有按「安裝」才下載；可以取消（不留東西）、失敗後繼續下載、移除。安裝不使用麥克風。
 * 全部用 textContent（來源網址、錯誤說明都不當 HTML）。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const ui = () => APP.ui;
  let st = null, body = null, entryBtn = null;

  const GB = 1073741824;
  // 1 GB 以上用 GB（一位小數），以下用 MB（G11 審查 7）
  const mb = n => (typeof n !== "number" || !(n >= 0) ? "不明" : n >= GB ? `${(n / GB).toFixed(1)} GB` : `${Math.round(n / 1048576)} MB`);
  const RUNNING = ["starting", "download", "verify", "extract", "removing"];
  const PHASE = { starting: "準備下載……", download: "下載中", verify: "檢查下載的檔案……", extract: "解開並逐一檢查……",
    removing: "移除中……" };

  function onEvent(ev) {
    if (!ev || typeof ev !== "object") return;
    st = ev;
    if (entryBtn) entryBtn.hidden = false;
    paint();
  }

  function entry() {
    entryBtn = ui().button("🎤 語音套件（選用）", open, "small wide");
    entryBtn.dataset.voicepack = "entry";
    entryBtn.hidden = !st;
    return entryBtn;
  }

  function open() {
    const { el, modal } = ui();
    body = el("div.vpack");
    const close = modal("🎤 語音套件（選用）", body, [{ text: "關閉", primary: true }]);
    const m = document.getElementById("modal");
    if (m) m.querySelector(".scroll").classList.add("vpack-modal");
    if (APP.api.voicePackInfo) APP.api.voicePackInfo();
    paint();
    return close;
  }

  function row(label, value, id) {
    const { el } = ui();
    return el("div.vpack-row", [el("span.vpack-k", label), el("b.vpack-v", { "data-vp": id }, value)]);
  }

  function paint() {
    if (!body || !document.contains(body) || !st) return;
    const { el, button } = ui();
    const running = RUNNING.includes(st.phase);
    const parts = [];
    parts.push(el("p.vpack-why", "裝了以後，可以按住按鈕用說的講解。聲音只在這台電腦上轉成文字，不會傳出去，也不會存檔。不裝也能照常玩，用打字就好。"));
    if (st.installed) {
      parts.push(el("div.vpack-ok", { role: "status" }, st.school ? "✅ 已由學校預先安裝（唯讀）。" : "✅ 已安裝。在島上講解時就會出現「語音輸入」。"));
    }
    parts.push(el("div.vpack-facts", [
      row("下載量", mb(st.download_bytes), "download"),
      row("安裝時需要的空間", mb(st.need_bytes), "need"),
      row("裝好後佔用", mb(st.install_bytes), "install"),
      row("這台電腦可用", mb(st.free_bytes), "free"),
    ]));
    const short = typeof st.free_bytes === "number" && typeof st.need_bytes === "number"
      && st.free_bytes < st.need_bytes - (st.partial_bytes || 0) && !st.installed;
    if (short) parts.push(el("div.vpack-warn", { role: "alert" }, "這台電腦的空間不夠，請先清出空間。"));
    if (st.phase === "removing") {
      parts.push(el("div.vpack-phase", { role: "status", "aria-live": "polite" }, PHASE.removing));
    } else if (running) {
      const pct = st.total > 0 ? Math.min(100, Math.floor((st.done / st.total) * 100)) : 0;
      const bar = el("div.bar.vpack-bar", { role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(pct),
        "aria-label": "語音套件安裝進度" }, [el("i", { style: { width: `${pct}%`, transition: "none" } })]);
      parts.push(el("div.vpack-progress", [bar,
        el("div.vpack-phase", { role: "status", "aria-live": "polite" },
          st.phase === "download" ? `下載中　${mb(st.done)} / ${mb(st.total)}（${pct}%）` : PHASE[st.phase] || "")]));
    }
    if (st.error_text) parts.push(el("div.vpack-err", { role: "alert" }, st.error_text));
    const btns = [];
    if (st.phase === "removing") {
      // 移除在背景進行：這時候不給任何按鈕
    } else if (running) {
      const c = button("取消安裝", () => APP.api.voicePackCancel(), "small ghost");
      c.dataset.voicepack = "cancel";
      btns.push(c);
    } else if (st.leftover && !st.installed) {
      const r = button("移除語音套件", () => APP.api.voicePackRemove(), "small ghost");
      r.dataset.voicepack = "remove";
      btns.push(r);
    } else if (!st.installed) {
      const again = (st.partial_bytes || 0) > 0;
      const b = button(again ? `繼續下載（已下載 ${mb(st.partial_bytes)}）` : `安裝（下載 ${mb(st.download_bytes)}）`, () => APP.api.voicePackInstall(), "small");
      b.dataset.voicepack = "install";
      b.disabled = short;
      btns.push(b);
      if (again) {
        const d = button("清掉重新下載", () => APP.api.voicePackRemove(), "small ghost");
        d.dataset.voicepack = "restart";
        btns.push(d);
      }
    } else if (!st.school) {
      const r = button("移除語音套件", () => APP.api.voicePackRemove(), "small ghost");
      r.dataset.voicepack = "remove";
      btns.push(r);
    }
    parts.push(el("div.row.vpack-actions", btns));
    parts.push(el("p.vpack-note", "安裝不會使用麥克風；第一次在島上按住說話時，系統才會問你能不能用麥克風。"));
    const files = Array.isArray(st.files) ? st.files.filter(f => typeof f === "string") : [];
    parts.push(el("details.vpack-offline", [
      el("summary", "沒有網路？學校預先安裝的方法"),
      el("p", `請老師先在有網路的電腦下載官方檔案，解開後把下面 ${files.length} 個檔放進同一個資料夾（可以設成唯讀）。`
        + "遊戲使用前一樣會檢查每個檔的雜湊值，不符就不使用。"),
      el("ul", files.map(f => el("li", f))),
      st.machine_dir ? el("p", "放在這台電腦的固定位置（所有使用者共用，不需要設定什麼）：") : null,
      st.machine_dir ? el("code.vpack-path", String(st.machine_dir)) : null,
      el("p", `也可以放在別的資料夾，再把環境變數 ${String(st.env || "")} 設成那個資料夾（各系統的設法見部署說明）。`),
      el("p.muted", `來源：${String(st.source || "")}`),
      el("p.muted", `版本：${String(st.version || "")}`),
    ]));
    const had = document.activeElement && body.contains(document.activeElement) ? document.activeElement.dataset.voicepack : null;
    const openOff = body.querySelector("details.vpack-offline");
    const wasOpen = openOff ? openOff.open : false;
    body.replaceChildren(...parts);
    if (wasOpen) body.querySelector("details.vpack-offline").open = true;
    if (had) { const n = body.querySelector(`[data-voicepack="${had}"]`); if (n) n.focus({ preventScroll: true }); }   // 進度更新不搶走焦點
  }

  APP.voicePack = { onEvent, entry, open, state: () => st };
})();
