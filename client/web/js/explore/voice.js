/* 裝置端選用語音（G11，ADR-0002；client-ui §7「語音選用」）。
 *
 *   APP.expVoice.onEvent(ev)      main.js 的 kind: "voice"：{caps:{stt,tts}, on, read_aloud, state, text, error, error_text}
 *   APP.expVoice.bar(confirm, turn, opts) 講解文字欄位下方的語音列（同一個元素，換卡片時搬過去）；confirm(text) 回 Promise<錯誤字串>
 *                                 ＝與鍵入同一個送出函式，只是改走 APP.api.voiceConfirm（Python 只送一次）
 *                                 opts.above()：預覽時放在「送出這段話」上方的元素（題目卡的信心）；預覽時鍵入框與卡片上的信心收起，
 *                                 玩家送出的信心一定是預覽裡看得到的那一個
 *   APP.expVoice.say(text)        朗讀開著時唸 NPC 的話；字幕（卡片上的文字）永遠都在
 *
 * 預設全部關閉；Python 說沒有轉寫器（caps.stt false）就不顯示任何語音按鈕，畫面與鍵入完全照舊。
 * 網頁不碰麥克風：只送「按下／放開／取消／確認」，收預覽文字（textContent／value，不當 HTML）。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const ui = () => APP.ui;

  const st = { caps: { stt: false, tts: false }, on: false, read: false, state: "idle", text: "", error: null, error_text: "" };
  let root = null, parts = null, confirmFn = null, holding = false, lastState = "idle", sending = false;

  function onEvent(ev) {
    if (!ev || typeof ev !== "object") return;
    const caps = ev.caps && typeof ev.caps === "object" ? ev.caps : st.caps;
    st.caps = { stt: caps.stt === true, tts: caps.tts === true };
    st.on = ev.on === true && st.caps.stt;
    st.read = ev.read_aloud === true && st.caps.tts;
    st.state = typeof ev.state === "string" ? ev.state : "idle";
    st.text = typeof ev.text === "string" ? ev.text : "";
    st.error = typeof ev.error === "string" ? ev.error : null;
    st.error_text = typeof ev.error_text === "string" ? ev.error_text : "";
    if (st.state !== "listening") holding = false;
    paint();
  }

  // ---------------------------------------------------------------- 語音列（只建一次，之後只更新）
  function build() {
    const { el, button } = ui();
    const mic = button("", () => APP.api.voiceEnable(!st.on), "small ghost");
    mic.dataset.voice = "toggle";
    const read = button("", () => APP.api.readAloud(!st.read), "small ghost");
    read.dataset.voice = "read";
    const hold = button("🎤 按住說話", null, "small");
    hold.dataset.voice = "hold";
    hold.setAttribute("aria-describedby", "voice-hint");
    const start = ev => { if (ev) ev.preventDefault(); if (holding || !st.on) return; holding = true; APP.api.voicePress(); };
    const stop = ev => { if (ev) ev.preventDefault(); if (!holding) return; holding = false; APP.api.voiceRelease(); };
    hold.addEventListener("pointerdown", ev => { if (ev.button === 0) { try { hold.setPointerCapture(ev.pointerId); } catch (e) { /* 沒有指標 */ } start(ev); } });
    hold.addEventListener("pointerup", stop);
    hold.addEventListener("pointercancel", ev => { if (holding) { holding = false; APP.api.voiceCancel("user"); } });
    hold.addEventListener("lostpointercapture", stop);
    hold.addEventListener("keydown", ev => {
      ev.stopPropagation();                                 // 不讓島上的 Enter（互動）或移動鍵吃掉
      if (ev.key === "Escape") { ev.preventDefault(); holding = false; APP.api.voiceCancel("user"); return; }
      if ((ev.key === " " || ev.key === "Enter") && !ev.repeat) start(ev);
      else if (ev.key === " " || ev.key === "Enter") ev.preventDefault();
    });
    hold.addEventListener("keyup", ev => { ev.stopPropagation(); if (ev.key === " " || ev.key === "Enter") stop(ev); });
    hold.addEventListener("click", ev => ev.preventDefault());
    const hint = el("span.voice-hint", { id: "voice-hint" }, "按住滑鼠或空白鍵說話，放開就停（最多 30 秒）；Esc 取消。");
    const status = el("div.voice-status", { role: "status", "aria-live": "polite" });
    const cancel = button("取消", () => { holding = false; APP.api.voiceCancel("user"); }, "small ghost");
    cancel.dataset.voice = "cancel";
    const preview = el("textarea.voice-preview", { rows: 2, maxLength: 160, "aria-label": "你說的話（可以修改）" });
    const plabel = el("label.voice-plabel", "你說的話（可以修改，確認後才送出）");
    const send = button("送出這段話 ▸", () => confirm(), "small");
    send.dataset.voice = "confirm";
    const drop = button("取消，不送出", () => APP.api.voiceCancel("user"), "small ghost");
    drop.dataset.voice = "cancelpv";
    preview.addEventListener("keydown", ev => {
      ev.stopPropagation();
      if (ev.key === "Escape") { ev.preventDefault(); APP.api.voiceCancel("user"); }
    });
    const err = el("div.voice-err", { role: "status" });
    const row1 = el("div.voice-row", [mic, read]);
    const row2 = el("div.voice-row", [hold, cancel, status]);
    const above = el("div.voice-above");
    const box = el("div.voice-preview-box", [plabel, preview, above, el("div.voice-row", [drop, send])]);
    root = el("div.voicebar", { role: "group", "aria-label": "語音" }, [row1, row2, hint, box, err]);
    parts = { mic, read, hold, hint, status, cancel, preview, send, err, row2, box, above };
  }

  function show(n, on) { n.hidden = !on; }

  function paint() {
    if (!root) return;
    const p = parts, s = st.state, any = st.caps.stt || st.caps.tts;
    show(root, any);
    show(p.mic, st.caps.stt);
    p.mic.textContent = st.on ? "🎤 語音輸入：開" : "🎤 語音輸入：關";
    p.mic.setAttribute("aria-pressed", String(st.on));
    show(p.read, st.caps.tts);
    p.read.textContent = st.read ? "🔊 朗讀：開" : "🔊 朗讀：關";
    p.read.setAttribute("aria-pressed", String(st.read));
    const live = st.caps.stt && st.on;
    show(p.row2, live && s !== "preview");
    show(p.hint, live && s !== "preview");
    p.hold.classList.toggle("on", s === "listening");
    p.hold.setAttribute("aria-pressed", String(s === "listening"));
    show(p.cancel, live && (s === "listening" || s === "transcribing"));
    p.status.textContent = !live ? "" : s === "listening" ? "正在聽……放開就停" : s === "transcribing" ? "正在轉成文字……" : "";
    show(p.box, live && s === "preview");
    root.classList.toggle("previewing", live && s === "preview");     // CSS 依此收起鍵入框與卡片上的信心
    if ((s === "preview") !== (lastState === "preview")) fillAbove();
    if (s === "preview" && lastState !== "preview") {
      p.preview.value = st.text;                            // value＝純文字
      setTimeout(() => {
        if (!document.contains(p.preview) || p.box.hidden) return;
        p.send.scrollIntoView({ block: "nearest" });       // 「取消」「送出」都要看得到
        p.preview.focus({ preventScroll: true });
      }, 0);
    }
    if (lastState === "preview" && s !== "preview" && document.activeElement === p.preview && !p.hold.hidden) p.hold.focus();
    p.err.textContent = st.error_text;
    show(p.err, !!p.err.textContent);
    lastState = s;
  }

  function fillAbove() {
    const n = aboveFn && st.state === "preview" && st.on ? aboveFn() : null;       // 只在預覽時才有第二份信心
    parts.above.replaceChildren(...(n ? [n] : []));
    show(parts.above, !!n);
  }

  function confirm() {
    if (sending || st.state !== "preview" || !confirmFn) return;
    const text = parts.preview.value;
    sending = true;
    Promise.resolve(confirmFn(text)).then(err => {
      sending = false;
      if (err) { parts.err.textContent = String(err); show(parts.err, true); }
    }, () => { sending = false; });
  }

  /** confirm(text)：把 text 放進講解欄位，照鍵入的送出流程檢查，最後經 APP.api.voiceConfirm 送出；回 Promise<錯誤字串|空>。 */
  function bar(confirm, turn, opts) {
    if (!st.caps.stt && !st.caps.tts) return null;          // 沒有語音能力：畫面完全照舊
    if (typeof turn === "string" && turn !== lastTurn) {     // 換題：Python 讓進行中的語音作廢（PM-17）
      lastTurn = turn;
      if (APP.api.voiceTurn) APP.api.voiceTurn(turn);
    }
    if (!root) build();
    confirmFn = typeof confirm === "function" ? confirm : null;
    aboveFn = opts && typeof opts.above === "function" ? opts.above : null;
    paint();
    fillAbove();
    return root;
  }

  let lastSaid = "", lastTurn = null, aboveFn = null;
  function settle() {                                       // 畫面重畫後：語音列不在畫面上 → 告訴 Python 沒有題目
    if (root && document.contains(root)) return;
    if (lastTurn !== null && lastTurn !== "") { lastTurn = ""; if (APP.api.voiceTurn) APP.api.voiceTurn(""); }
  }
  function say(text) {                                      // 同一句不重唸（畫面重畫時）
    if (!st.read || typeof text !== "string" || !text.trim() || text === lastSaid) return;
    lastSaid = text;
    APP.api.say(text);
  }

  window.addEventListener("blur", () => { if (st.state === "listening" || holding) { holding = false; APP.api.voiceCancel("blur"); } });

  APP.expVoice = { onEvent, bar, say, settle, debug: () => ({ ...st, holding, mounted: !!(root && document.contains(root)) }) };
})();
