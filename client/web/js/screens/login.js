/* 開場與登入：夜晚的燈塔、標題、木牌上的登入／註冊表單。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui;
  APP.screens = APP.screens || {};

  let mode = "login", busy = false, first = true, refs = {};

  function render() {
    const { el, button } = ui;
    ui.clear();
    ui.mount(el("div.title.fade-in", [el("h1", "拱心群島"), el("p", "把一個概念，講成一座橋")]));
    const field = (key, labelText, type = "text", value = "") => {
      const input = el("input", { type, value, autocomplete: type === "password" ? "current-password" : "off", spellcheck: false,
        onkeydown: e => { if (e.key === "Enter") submit(); } });
      refs[key] = input;
      return [el("label", labelText), input];
    };
    const remembered = refs.user ? refs.user.value : (APP.params.get("user") || "");
    refs = {};
    const tabs = el("div.row", { style: { marginBottom: "6px" } }, [
      button("登入", () => { mode = "login"; render(); }, mode === "login" ? "small" : "small ghost"),
      button("註冊新帳號", () => { mode = "register"; render(); }, mode === "register" ? "small" : "small ghost"),
    ]);
    refs.go = button(mode === "login" ? "出航" : "建立帳號", submit, "wide");
    refs.msg = el("div.muted", { style: { minHeight: "1.4em", marginTop: "8px", textAlign: "center" } });
    const board = el("div.board.fade-in", { style: { right: "6vw", top: "50%", transform: "translateY(-38%)", width: "min(340px, 86vw)" } }, [
      el("h2", mode === "login" ? "登船" : "新水手報到"),
      tabs,
      field("server", "伺服器", "text", APP.store.server),
      field("user", "帳號", "text", remembered),
      field("pw", "密碼", "password"),
      mode === "register" ? field("pw2", "再輸入一次密碼", "password") : null,
      el("div", { style: { height: "14px" } }),
      refs.go,
      refs.msg,
      el("div.row.between", { style: { marginTop: "6px" } }, [APP.lantern(), el("div.row", { style: { gap: "6px" } }, [APP.gfx ? APP.gfx.button() : null, ui.button("規則", APP.showRules, "small ghost")])]),
    ]);
    ui.mount(board);
    setTimeout(() => (refs.user.value ? refs.pw : refs.user).focus(), 50);
  }

  function submit() {
    if (busy) return;
    const server = refs.server.value.trim(), user = refs.user.value.trim(), pw = refs.pw.value;
    if (!user || !pw) { refs.msg.textContent = "請輸入帳號與密碼。"; return; }
    if (mode === "register") {
      if (user.length < 3) { refs.msg.textContent = "帳號至少 3 個字元。"; return; }
      if (pw.length < 8) { refs.msg.textContent = "密碼至少 8 個字元。"; return; }
      if (pw !== refs.pw2.value) { refs.msg.textContent = "兩次輸入的密碼不一樣。"; return; }
    }
    busy = true;
    refs.go.disabled = true;
    refs.msg.textContent = mode === "login" ? "連線中……" : "建立帳號中……";
    if (mode === "login") APP.api.login(server, user, pw);
    else APP.api.register(server, user, pw);
    setTimeout(() => { if (busy) { busy = false; if (refs.go) refs.go.disabled = false; } }, 8000);
  }

  APP.screens.login = {
    enter() {
      APP.world.flyTo("login", first ? 1 : 2200, { sway: true });
      first = false;
      busy = false;
      render();
    },
    onReply(ev) {
      if (ev.action === "LOGIN" && !ev.ok) { busy = false; refs.go.disabled = false; refs.msg.textContent = ""; }
      if (ev.action === "REGISTER") {
        busy = false;
        refs.go.disabled = false;
        refs.msg.textContent = "";
        if (ev.ok) { const pw = refs.pw.value; mode = "login"; render(); refs.pw.value = pw; }
      }
    },
  };
})();
