/* 事件分派與畫面切換。Python 推送的 state 事件決定目前畫面（login／lobby／room／game／learning）。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui;

  APP.store = { state: {}, screen: null, conn: "disconnected", server: APP.params.get("server") || "http://127.0.0.1:8000",
                packs: [], rooms: [], learning: {}, exp: null, race: null };
  let current = null;

  function switchTo(name) {
    if (current && APP.screens[current] && APP.screens[current].exit) APP.screens[current].exit();
    ui.clear();
    ui.clearLabels();
    ui.veil(null);
    current = name;
    APP.store.screen = name;
    const s = APP.screens[name];
    if (s) s.enter();
  }

  /** 每個畫面右上角的連線燈籠。 */
  const CONN_TEXT = { connected: "已連線", reconnecting: "重新連線中…", disconnected: "未連線" };
  APP.lantern = function () {
    const node = ui.el("div.chip", { "data-lantern": "1" });
    const paint = () => { node.innerHTML = `<span class="lantern ${APP.store.conn}"></span>${CONN_TEXT[APP.store.conn] || APP.store.conn}`; };
    paint();
    node._paint = paint;
    return node;
  };
  const repaintLanterns = () => document.querySelectorAll("[data-lantern]").forEach(n => n._paint && n._paint());

  APP.showRules = async function () {
    const html = await APP.api.rules();
    ui.modal("規則卡", html || "");
  };

  function onEvent(ev) {
    const st = APP.store;
    switch (ev.kind) {
      case "state": {
        const prevConn = st.conn;
        st.state = ev.state || {};
        if (ev.screen !== "explore") st.exp = null;
        if (ev.screen !== "race") st.race = null;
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
        call("onReply", ev);
        break;
      case "harbor":
        call("onHarbor", ev);
        break;
      case "boat":
        call("onBoat", ev);
        break;
      case "exp":                      // 島嶼探險（specs/expedition.md §11）：保留最近的島與狀態，畫面重建時用
        if (ev.type === "EXP_WORLD") st.exp = { world: ev.payload, state: null };
        else if (ev.type === "EXP_STATE" && st.exp) st.exp.state = ev.payload;
        call("onExp", ev);
        break;
      case "race":                     // 寶藏競速島（specs/race.md）：保留開場與結算，畫面重建時用
        if (ev.type === "RACE_START") st.race = { start: ev.payload, end: null };
        else if (ev.type === "RACE_END" && st.race) st.race.end = ev.payload;
        call("onRace", ev);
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
})();
