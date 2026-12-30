/* 事件分派與畫面切換。Python 推送的 state 事件決定目前畫面（login／lobby／room／game／learning）。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui;

  APP.store = { state: {}, screen: null, conn: "disconnected", server: APP.params.get("server") || "http://127.0.0.1:8000",
                packs: [], rooms: [], learning: {}, exp: null, naval: null };
  let current = null;

  /** 海上砲戰：把最新的船位、船員與血量記進開場資料，畫面重建時才不會回到開場的樣子。 */
  function keep(start, ev) {
    const p = ev.payload || {};
    if (ev.type === "SEA_SHIP" && start.ships[p.team]) Object.assign(start.ships[p.team], { x: p.x, z: p.z, heading: p.heading });
    else if (ev.type === "SEA_CREW") {
      start.crews = Object.assign({}, start.crews, { [p.team]: p });
      if (start.ships[p.team]) start.ships[p.team].captain = p.captain;
    } else if (ev.type === "SEA_EVENT" && p.hp) for (const t of ["A", "B"]) if (start.ships[t] && p.hp[t] != null) start.ships[t].hp = p.hp[t];
  }

  function switchTo(name) {
    if (current && APP.screens[current] && APP.screens[current].exit) APP.screens[current].exit();
    ui.clear();
    ui.clearLabels();
    ui.veil(null);
    if (APP.hints) APP.hints.hide();
    ui.closeBubble();
    current = name;
    APP.store.screen = name;
    if (APP.sound) APP.sound.music({ lobby: "harbor", explore: "explore" }[name] || null);   // 環境音樂（client-ui §1.6 F3）
    const s = APP.screens[name];
    if (s) s.enter();
  }

  /** 每個畫面右上角的連線燈籠。 */
  const CONN_TEXT = { connected: "已連線", reconnecting: "重新連線中…", disconnected: "未連線" };
  APP.lantern = function () {
    const node = ui.el("div.chip", { "data-lantern": "1" });
    const paint = () => {
      node.innerHTML = `<span class="lantern ${APP.store.conn}"></span>${CONN_TEXT[APP.store.conn] || APP.store.conn}`;
      node.classList.toggle("conn-ok", APP.store.conn === "connected");   // 新帳號引導時，連線正常就不佔一個文字區塊（G2）
    };
    paint();
    node._paint = paint;
    return node;
  };
  const repaintLanterns = () => document.querySelectorAll("[data-lantern]").forEach(n => n._paint && n._paint());

  /** 規則卡（client-ui §1.5 G11）：最上面一句主軸，依目前畫面只顯示該模式的那一節；港口等其他畫面顯示全部。 */
  const RULE_FOR = { explore: "島嶼探險", naval: "海上砲戰", fib: "吹牛大會", daily: "每日一橋" };
  APP.showRules = async function () {
    const html = (await APP.api.rules()) || "";
    const st = APP.store, mode = st.screen === "game" || st.screen === "room" ? (st.state.mode || (st.state.lobby || {}).mode) : st.screen;
    const want = RULE_FOR[mode];
    const box = ui.el("div", { html, className: "rulecard" });
    if (want) {
      const kids = [...box.children];
      let keep = false;
      kids.forEach(n => {
        if (n.tagName === "H3") keep = n.textContent.includes(want);
        else if (n.tagName === "P" && n.classList.contains("rule-core")) return;
        if (!keep) n.remove();
      });
    }
    ui.modal(want ? `規則卡：${want}` : "規則卡", box);
  };

  function onEvent(ev) {
    const st = APP.store;
    switch (ev.kind) {
      case "state": {
        const prevConn = st.conn;
        st.state = ev.state || {};
        if (ev.screen !== "explore") st.exp = null;
        if (ev.screen !== "naval") st.naval = null;
        st.conn = ev.conn || st.conn;
        if (ev.server) st.server = ev.server;
        const changed = new Set(ev.changed || []);
        if (ev.screen !== current) switchTo(ev.screen);
        else if (APP.screens[current] && APP.screens[current].update) APP.screens[current].update(changed);
        if (prevConn !== st.conn) repaintLanterns();
        break;
      }
      case "packs":
        st.packs = ev.packs || [];
        call("onPacks");
        break;
      case "rooms":
        st.rooms = ev.rooms || [];
        call("onRooms");
        break;
      case "learning":
        Object.assign(st.learning, ev);
        call("onLearning");
        break;
      case "replay":
        call("onReplay", ev.data);
        break;
      case "reply":
        if (APP.expPort && APP.expPort.onReply(ev)) break;     // W5：EXP_PORT_CHOICE／EXP_PORT_CHECK
        call("onReply", ev);
        break;
      case "harbor":
        call("onHarbor", ev);
        break;
      case "port":                     // W5-1：回港卡（只給本人；港口裡才顯示）
        if (APP.expPort) APP.expPort.onCard(ev.card);
        break;
      case "boat":
        call("onBoat", ev);
        break;
      case "exp":                      // 島嶼探險（specs/expedition.md §11）：保留最近的島與狀態，畫面重建時用
        if (ev.type === "EXP_WORLD") st.exp = { world: ev.payload, state: null };
        else if (ev.type === "EXP_STATE" && st.exp) st.exp.state = ev.payload;
        call("onExp", ev);
        break;
      case "naval":                    // 海上砲戰（specs/naval.md）：保留開場與結算，畫面重建時用
        if (ev.type === "SEA_START") st.naval = { start: ev.payload, end: null, at: performance.now() };
        else if (ev.type === "SEA_END" && st.naval) st.naval.end = ev.payload;
        else if (st.naval && st.naval.start && (ev.type === "SEA_SHIP" || ev.type === "SEA_CREW" || ev.type === "SEA_EVENT")) keep(st.naval.start, ev);
        call("onNaval", ev);
        break;
      case "voice":                    // G11：語音能力與狀態（只在島上）
        if (APP.expVoice) APP.expVoice.onEvent(ev);
        break;
      case "voicepack":                // G11（PM-15）：語音套件的安裝畫面（只有 FEYNRUTA_VOICE 開著才會來）
        if (APP.voicePack) APP.voicePack.onEvent(ev);
        break;
      case "toast":
        ui.toast(ev.text, ev.level);
        break;
      case "notice":
        ui.modal(ev.title, ui.el("p", ev.text));
        break;
    }
  }
  function call(fn, arg) {
    const s = APP.screens[current];
    if (s && typeof s[fn] === "function") s[fn](arg);
  }

  if (!APP.world.hasWebGL) {
    ui.toast("此電腦無法顯示 3D，畫面會以文字為主。", "error", 8000);
  }
  APP.connect(onEvent);
  window.__feynReady = true;           // index.html 的載入守門：之後的錯誤不再顯示錯誤卡
})();
