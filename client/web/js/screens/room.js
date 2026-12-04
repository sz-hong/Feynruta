/* 場次大廳：A 隊站在左島、B 隊站在右島，空位是半透明人影；顯示還缺幾人，建立者到齊才能開始。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui, F = window.FEYN;
  APP.screens = APP.screens || {};

  let avatars = null, panel = null, tavern = null;

  /** 在島上排隊的位置（也給遊戲畫面用）。 */
  APP.teamSpot = function (team, i, n) {
    const x = team === "A" ? -10.4 : 10.4, z = (i - (n - 1) / 2) * 1.5 + (team === "A" ? -0.4 : 0.4);
    return new THREE.Vector3(x - (team === "A" ? 0.4 : -0.4) * Math.abs(i - (n - 1) / 2), APP.world.ground(x, z), z);
  };

  /** 吹牛大會的場景：兩座主島之間的海上棧台，棧台上有海盜酒館、長桌與啤酒杯（房間與遊戲畫面共用）。 */
  APP.buildTavernScene = function () {
    const g = new THREE.Group(), T = THREE;
    const wood = new T.MeshStandardMaterial({ color: 0x8b5e36, flatShading: true, roughness: 0.9 });
    const dark = new T.MeshStandardMaterial({ color: 0x5a3820, flatShading: true, roughness: 0.9 });
    const deck = new T.Mesh(new T.BoxGeometry(10, 0.3, 7.5), wood);
    deck.position.set(0, 0.35, -7);
    deck.receiveShadow = true;
    g.add(deck);
    for (const x of [-4.6, 0, 4.6]) for (const z of [-10.4, -3.6]) {        // 棧台的木樁
      const pile = new T.Mesh(new T.CylinderGeometry(0.18, 0.2, 2.2, 6), dark);
      pile.position.set(x, -0.5, z);
      g.add(pile);
    }
    const tav = F.createTavern({ sign: "吹牛酒館", seed: 3 });
    tav.scale.setScalar(1.5);
    tav.position.set(0, 0.5, -8.6);
    g.add(tav);
    const table = new T.Group();                                             // 門口的長桌
    const top = new T.Mesh(new T.BoxGeometry(4.2, 0.14, 1.0), wood);
    top.position.y = 0.85;
    table.add(top);
    for (const x of [-1.8, 1.8]) for (const z of [-0.35, 0.35]) {
      const leg = new T.Mesh(new T.BoxGeometry(0.12, 0.85, 0.12), dark);
      leg.position.set(x, 0.42, z);
      table.add(leg);
    }
    for (let i = 0; i < 6; i++) {
      const m = F.createMug(0.24);
      m.position.set(-1.6 + i * 0.64, 0.92, (i % 2 ? 0.22 : -0.18));
      m.rotation.y = i * 1.3;
      table.add(m);
    }
    table.position.set(0, 0.5, -4.6);
    table.traverse(o => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });
    g.add(table);
    for (const [x, z, s] of [[-4.2, -5.0, 0.7], [-3.6, -4.3, 0.6], [4.1, -4.6, 0.7]]) {
      const b = F.createBarrel(s, Math.round(x * 10));
      b.position.set(x, 0.5, z);
      g.add(b);
    }
    for (const x of [-4.6, 4.6]) {
      const post = F.createLanternPost({ height: 1.6 });
      post.position.set(x, 0.5, -3.6);
      g.add(post);
    }
    g.scale.setScalar(1.6);                // 放在兩座主島後方的海上，從卡片面板上方看得到酒館
    g.position.set(0, 0, -24);
    return g;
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
    const wantTavern = !!(lobby && lobby.mode === "fib");
    if (wantTavern && !tavern) { tavern = APP.buildTavernScene(); APP.world.scene.add(tavern); }
    if (!wantTavern && tavern) { APP.world.scene.remove(tavern); tavern = null; }
    const teams = lobby && lobby.teams;
    avatars = lobby ? APP.buildAvatars(teams, lobby.capacity / 2, APP.store.state.user) : null;
    renderPanel();
  }

  function renderPanel() {
    const { el, button } = ui;
    const st = APP.store.state, lobby = st.lobby || { teams: { A: [], B: [] }, missing: 0 };
    if (panel) panel.remove();
    const isCreator = lobby.creator === st.user;
    let msg;
    const naval = lobby.mode === "naval";          // 海上砲戰：A 隊是紅帆號、B 隊是藍鯨號
    const fib = lobby.mode === "fib";              // 吹牛大會：兩張長桌只是座位，人人各自計分
    if (lobby.missing === 0) msg = fib ? "船長們到齊了，可以開始吹牛！" : "人數到齊，可以出航！";
    else msg = naval ? "兩艘船都要有人才能開始" : fib ? `還缺 ${lobby.missing} 位船長才能開始` : `還缺 ${lobby.missing} 人才能開始`;
    const NAVAL_TEAM = { A: ["🟥 紅帆號", "#ff9a8a"], B: ["🟦 藍鯨號", "#8fb8ff"] };
    const teamCol = team => el("div.grow", [
      el("div", { style: { fontWeight: 700, color: naval ? NAVAL_TEAM[team][1] : team === "A" ? "#a9b6ff" : "#ffbe94", marginBottom: "4px" } },
        naval ? `${NAVAL_TEAM[team][0]}（${((lobby.teams || {})[team] || []).length}/${lobby.capacity / 2}）`
          : fib ? `🪑 ${team === "A" ? "左邊" : "右邊"}的長桌` : `${team} 隊`),
      ...((lobby.teams || {})[team] || []).map(u => el("div", u + (u === lobby.creator ? " ⚓" : "") + (u === st.user ? "（你）" : ""))),
    ]);
    const people = el("div.row", { style: { alignItems: "flex-start", gap: "24px", padding: "0 10px" } }, [teamCol("A"), teamCol("B")]);
    panel = ui.mount(el("div.board.fade-in", { style: { left: "50%", bottom: "20px", transform: "translateX(-50%)", width: "min(520px, 92vw)" } }, [
      el("h2", fib ? `🍺 海盜酒館　${lobby.code || ""}` : `場次代號　${lobby.code || ""}`),
      el("div", { style: { textAlign: "center", fontSize: "20px", fontWeight: 700, color: lobby.missing ? "#ffd77a" : "#8ff0b0", marginBottom: "10px" } }, msg),
      people,
      el("div.row.between", { style: { marginTop: "14px" } }, [
        button("離開", () => APP.api.leaveRoom(), "ghost"),
        el("div.muted", isCreator ? "" : "等建立者按下開始……"),
        isCreator ? (() => { const b = button(fib ? "🍺 開始吹牛" : "⚓ 開始", () => APP.api.startGame()); b.disabled = !lobby.can_start; return b; })() : el("span"),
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
    exit() {
      if (avatars) APP.world.scene.remove(avatars);
      if (tavern) APP.world.scene.remove(tavern);
      avatars = null; tavern = null; panel = null;
    },
    update(changed) { if (changed.has("lobby") || changed.has("all")) rebuild(); },
  };
})();
