/* 場次大廳：A 隊站在左島、B 隊站在右島，空位是半透明人影；顯示還缺幾人，建立者到齊才能開始。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui, F = window.FEYN;
  APP.screens = APP.screens || {};

  let avatars = null, panel = null;

  /** 在島上排隊的位置（也給遊戲畫面用）。 */
  APP.teamSpot = function (team, i, n) {
    const x = team === "A" ? -10.4 : 10.4, z = (i - (n - 1) / 2) * 1.5 + (team === "A" ? -0.4 : 0.4);
    return new THREE.Vector3(x - (team === "A" ? 0.4 : -0.4) * Math.abs(i - (n - 1) / 2), APP.world.ground(x, z), z);
  };

  /** 依隊伍建立小人（遊戲畫面也用）。回傳 Group，userData.byName 可找到每個人。 */
  APP.buildAvatars = function (teams, capacityPerTeam, me) {
    const g = new THREE.Group();
    g.userData.byName = {};
    for (const team of ["A", "B"]) {
      const members = (teams && teams[team]) || [];
      const n = Math.max(capacityPerTeam || 0, members.length);
      for (let i = 0; i < n; i++) {
        const name = members[i];
        const a = F.createAvatar({ color: F.TEAM_COLORS[team], ghost: !name, name: name ? (name === me ? `${name}（你）` : name) : null,
          seed: name ? name.length * 7 + i : 1 });
        a.position.copy(APP.teamSpot(team, i, n));
        a.scale.setScalar(1.45);
        a.rotation.y = team === "A" ? Math.PI / 2 - 0.3 : -Math.PI / 2 + 0.3;
        g.add(a);
        if (name) g.userData.byName[name] = a;
      }
    }
    APP.world.scene.add(g);
    return g;
  };

  function rebuild() {
    const lobby = APP.store.state.lobby;
    if (avatars) APP.world.scene.remove(avatars);
    let teams = lobby && lobby.teams;
    if (lobby && lobby.mode === "race") {          // 競速島不分隊：輪流站在兩座小島上
      const all = lobby.teams.A || [];
      teams = { A: all.filter((_, i) => i % 2 === 0), B: all.filter((_, i) => i % 2 === 1) };
    }
    avatars = lobby ? APP.buildAvatars(teams, lobby.capacity / 2, APP.store.state.user) : null;
    renderPanel();
  }

  function renderPanel() {
    const { el, button } = ui;
    const st = APP.store.state, lobby = st.lobby || { teams: { A: [], B: [] }, missing: 0 };
    if (panel) panel.remove();
    const isCreator = lobby.creator === st.user;
    let msg;
    if (lobby.missing === 0) msg = "人數到齊，可以出航！";
    else msg = `還缺 ${lobby.missing} 人才能開始`;
    const teamCol = (team, cls) => el("div.grow", [
      el("div", { style: { fontWeight: 700, color: team === "A" ? "#a9b6ff" : "#ffbe94", marginBottom: "4px" } }, `${team} 隊`),
      ...((lobby.teams || {})[team] || []).map(u => el("div", u + (u === lobby.creator ? " ⚓" : "") + (u === st.user ? "（你）" : ""))),
    ]);
    const race = lobby.mode === "race";            // 寶藏競速島：不分隊，列出所有人
    const people = race
      ? el("div", { style: { padding: "0 10px" } }, [
          el("div", { style: { fontWeight: 700, color: "#ffd77a", marginBottom: "4px" } }, `🏆 寶藏競速島・各自為戰（${lobby.teams.A.length}/${lobby.capacity}）`),
          el("div.row.wrap", { style: { gap: "6px 16px" } }, lobby.teams.A.map(u => el("span", u + (u === lobby.creator ? " ⚓" : "") + (u === st.user ? "（你）" : "")))),
        ])
      : el("div.row", { style: { alignItems: "flex-start", gap: "24px", padding: "0 10px" } }, [teamCol("A"), teamCol("B")]);
    panel = ui.mount(el("div.board.fade-in", { style: { left: "50%", bottom: "20px", transform: "translateX(-50%)", width: "min(520px, 92vw)" } }, [
      el("h2", `場次代號　${lobby.code || ""}`),
      el("div", { style: { textAlign: "center", fontSize: "20px", fontWeight: 700, color: lobby.missing ? "#ffd77a" : "#8ff0b0", marginBottom: "10px" } }, msg),
      people,
      el("div.row.between", { style: { marginTop: "14px" } }, [
        button("離開", () => APP.api.leaveRoom(), "ghost"),
        el("div.muted", isCreator ? "" : "等建立者按下開始……"),
        isCreator ? (() => { const b = button("⚓ 開始", () => APP.api.startGame()); b.disabled = !lobby.can_start; return b; })() : el("span"),
      ]),
    ]));
  }

  APP.screens.room = {
    enter() {
      APP.world.flyTo("room", 2200, { sway: true });
      const { el, button } = ui;
      ui.mount(el("div.topbar", [
        el("div.chip", "🏝 場次大廳"), el("div.grow"), APP.lantern(), button("規則", APP.showRules, "small ghost"),
      ]));
      rebuild();
    },
    exit() { if (avatars) APP.world.scene.remove(avatars); avatars = null; panel = null; },
    update(changed) { if (changed.has("lobby") || changed.has("all")) rebuild(); },
  };
})();
