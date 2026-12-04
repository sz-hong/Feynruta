/* 連到 Python 的 GameBridge（QWebChannel 物件 `game`）。沒有 Qt 時（瀏覽器預覽）改用 mock.js 的假伺服器。
 * 畫面只透過 APP.api 呼叫 Python；Python 以 event 推送狀態（interfaces §3.3）。 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const params = new URLSearchParams(location.search);
  const hasQt = typeof QWebChannel !== "undefined" && typeof qt !== "undefined" && qt.webChannelTransport;
  APP.isMock = !hasQt || params.has("mock");
  APP.params = params;

  let target = null;          // 有 game 方法的物件（真的 QWebChannel 物件或 mock）
  const queue = [];
  const call = (name, ...args) => new Promise(resolve => {
    const run = () => {
      if (APP.isMock) resolve(target[name](...args));
      else target[name](...args, resolve);
    };
    if (target) run(); else queue.push(run);
  });

  APP.api = {
    login: (server, user, pw) => call("login", server, user, pw),
    register: (server, user, pw) => call("register", server, user, pw),
    logout: () => call("logout"),
    listRooms: () => call("listRooms"),
    createRoom: payload => call("createRoom", JSON.stringify(payload)),
    joinRoom: (code, team) => call("joinRoom", code, team),
    single: payload => call("single", JSON.stringify(payload)),     // 單人模式：抓冒牌句、每日一橋
    startGame: () => call("startGame"),
    leaveRoom: () => call("leaveRoom"),
    /** 回傳 Promise<string>：空字串＝已送出；否則是 Python 合法性檢查的錯誤說明。 */
    send: (action, payload) => call("send", action, JSON.stringify(payload || {})),
    showScreen: name => call("showScreen", name),
    loadLearning: () => call("loadLearning"),
    replay: id => call("replay", id),
    rules: () => call("rules"),
    // 港口裡的船（protocol §4.4）
    harborEnter: () => call("harborEnter"),
    harborLeave: () => call("harborLeave"),
    boatMove: (x, z, heading) => call("boatMove", x, z, heading),
    // 島嶼探險（specs/expedition.md §11）
    expedition: payload => call("expedition", JSON.stringify(payload)),
    expMove: (x, z, heading) => call("expMove", x, z, heading),
    // 寶藏競速島（specs/race.md）
    raceMove: (x, z, heading) => call("raceMove", x, z, heading),
  };

  APP.connect = function (onEvent) {
    if (APP.isMock) {
      target = APP.createMock(onEvent, params);
      queue.splice(0).forEach(f => f());
      target.ready();
      return;
    }
    new QWebChannel(qt.webChannelTransport, channel => {
      target = channel.objects.game;
      target.event.connect(text => {
        try { onEvent(JSON.parse(text)); } catch (e) { console.error("bad event", e, text); }
      });
      queue.splice(0).forEach(f => f());
      target.ready();
    });
  };
})();
