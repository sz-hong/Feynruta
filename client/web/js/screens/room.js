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

  /** 吹牛大會的場景：海盜酒館的室內（房間與遊戲畫面共用）。蓋在群島北方的高空，四面有牆，外面的東西看不進來。 */
  APP.TAVERN_AT = new THREE.Vector3(0, 40, -90);
  APP.buildTavernScene = function () {
    const g = F.createTavernInterior({ sign: "吹牛酒館", seed: 9 });
    g.position.copy(APP.TAVERN_AT);
    return g;
  };
  /** 走進酒館：相機移到室內、天光調暗。 */
  APP.enterTavern = function (tavern, ms = 1600) {
    const v = tavern.userData.view, at = tavern.position;
    APP.world.flyTo({ target: [at.x + v.target[0], at.y + v.target[1], at.z + v.target[2]], r: v.r, az: v.az, pol: v.pol }, ms, { sway: true });
    APP.world.setIndoor(true);
  };

  /** 依隊伍建立小人（遊戲畫面也用）。回傳 Group，userData.byName 可找到每個人。 */
  APP.buildAvatars = function (teams, capacityPerTeam, me, opts = {}) {
    const g = new THREE.Group(), bots = new Set(opts.bots || []), tav = opts.tavern;
    g.userData.byName = {};
    for (const team of ["A", "B"]) {
      const members = (teams && teams[team]) || [];
      const n = Math.max(capacityPerTeam || 0, members.length);
      for (let i = 0; i < n; i++) {
        const name = members[i], bot = bots.has(name);
        const label = !name ? opts.ghostLabel || null : bot ? `🤖 ${name}` : name === me ? `${name}（你）` : name;
        const a = F.createAvatar({ color: bot ? 0x6b4a8a : F.TEAM_COLORS[team], ghost: !name, name: label,
          seed: name ? name.length * 7 + i : 1, hat: bot ? "pirate" : null });
        if (tav) {                                   // 酒館裡：站在長桌外側（左桌 A、右桌 B）
          const seat = tav.userData.seat(team, i, n);
          a.position.set(tav.position.x + seat.x, tav.position.y, tav.position.z + seat.z);
          a.scale.setScalar(1.2);
          a.rotation.y = seat.ry;
          const tag = a.children.find(o => o.isSprite);           // 前後相鄰的名牌錯開高度，才不會疊在一起
          if (tag) { tag.position.y += (n - 1 - i) * 0.42; tag.scale.multiplyScalar(0.85); }      // 越後面的越高
          if (name) g.userData.byName[name] = a;
          g.add(a);
          continue;
        }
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
    // 一個人練習（client-ui §1.5 G8）：建立者可以開始時，代替建立者按「開始」，不停在等候室
    if (APP.fibAutoStart && lobby && lobby.mode === "fib" && lobby.creator === APP.store.state.user && lobby.can_start) {
      APP.fibAutoStart = false;
      ui.veil("🍺 推開酒館的門……");
      APP.api.startGame();
      return;
    }
    if (avatars) APP.world.scene.remove(avatars);
    const wantTavern = !!(lobby && lobby.mode === "fib");
    if (wantTavern && !tavern) { tavern = APP.buildTavernScene(); APP.world.scene.add(tavern); APP.enterTavern(tavern); }
    if (!wantTavern && tavern) { APP.world.scene.remove(tavern); tavern = null; APP.world.setIndoor(false); APP.world.flyTo("room", 1600, { sway: true }); }
    const teams = lobby && lobby.teams;
    avatars = lobby ? APP.buildAvatars(teams, lobby.capacity / 2, APP.store.state.user,
      wantTavern ? { tavern, ghostLabel: lobby.ai_fill ? "🤖 AI 船長" : null } : {}) : null;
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
    if (lobby.missing === 0) msg = fib ? (lobby.ai_seats ? `隨時可以開始吹牛！空著的 ${lobby.ai_seats} 個座位由 🤖 AI 船長補上` : "船長們到齊了，可以開始吹牛！")
      : "人數到齊，可以出航！";
    else msg = naval ? "兩艘船都要有人才能開始" : fib ? `還缺 ${lobby.missing} 位船長才能開始` : `還缺 ${lobby.missing} 人才能開始`;
    const NAVAL_TEAM = { A: ["🟥 紅帆號", "#ff9a8a"], B: ["🟦 藍鯨號", "#8fb8ff"] };
    const teamCol = team => el("div.grow", [
      el("div", { style: { fontWeight: 700, color: naval ? NAVAL_TEAM[team][1] : team === "A" ? "#a9b6ff" : "#ffbe94", marginBottom: "4px" } },
        naval ? `${NAVAL_TEAM[team][0]}（${((lobby.teams || {})[team] || []).length}/${lobby.capacity / 2}）`
          : fib ? `🪑 ${team === "A" ? "左邊" : "右邊"}的長桌` : `${team} 隊`),
      ...((lobby.teams || {})[team] || []).map(u => el("div", u + (u === lobby.creator ? " ⚓" : "") + (u === st.user ? "（你）" : ""))),
    ]);
    ui.nextStep(lobby.missing ? "等其他人加入" : isCreator ? "按「開始」" : "等建立者開始");
    const people = el("div.row", { style: { alignItems: "flex-start", gap: "24px", padding: "0 10px" } }, [teamCol("A"), teamCol("B")]);
    panel = ui.mount(el("div.board.fade-in", { style: { left: "50%", bottom: "20px", transform: "translateX(-50%)", width: "min(520px, 92vw)" } }, [
      el("h2", fib ? `🍺 海盜酒館　${lobby.code || ""}` : `場次代號　${lobby.code || ""}`),
      el("div", { style: { textAlign: "center", fontSize: "20px", fontWeight: 700, color: lobby.missing ? "#ffd77a" : "#8ff0b0", marginBottom: "10px" } }, msg),
      people,
      el("div.row.between", { style: { marginTop: "14px" } }, [
        button("回港口", () => APP.api.leaveRoom(), "ghost"),
        el("div.muted", isCreator ? "" : "等建立者按下開始……"),
        isCreator ? (() => { const b = button(fib ? "🍺 開始吹牛" : "⚓ 開始", () => APP.api.startGame()); b.disabled = !lobby.can_start; return b; })() : el("span"),
      ]),
    ]));
  }

  APP.screens.room = {
    enter() {
      const lb = APP.store.state.lobby;
      if (!(lb && lb.mode === "fib")) APP.world.flyTo("room", 2200, { sway: true });     // 吹牛大會：rebuild() 會走進酒館
      const { el, button } = ui;
      ui.mount(el("div.topbar", [
        el("div.chip", lb && lb.mode === "fib" ? "🍺 海盜酒館" : "🏝 場次大廳"), el("div.grow"), APP.lantern(), APP.sound.button(), button("規則", APP.showRules, "small ghost"),
      ]));
      rebuild();
    },
    exit() {
      if (avatars) APP.world.scene.remove(avatars);
      if (tavern) { APP.world.scene.remove(tavern); APP.world.setIndoor(false); }
      avatars = null; tavern = null; panel = null;
    },
    update(changed) { if (changed.has("lobby") || changed.has("all")) rebuild(); },
  };
})();
