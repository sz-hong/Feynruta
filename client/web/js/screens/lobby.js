/* 大廳：從空中俯瞰群島。每個場次是一座小島；碼頭＝築橋對戰、小船＝速橋、圖書塔＝學習歷程；
 * 航海日誌另有「抓冒牌句」與「每日一橋」兩個單人模式（規則 v8 §0）。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui, F = window.FEYN;
  APP.screens = APP.screens || {};

  let isles = new Map(), group = null, spots = [], timer = null;

  function hashCode(s) { let h = 7; for (const c of s) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h; }
  const STEP_NAMES = { BET: "押", EXPLAIN: "講", CHALLENGE: "挑戰", MARK: "揭曉", REPAIR: "修復", SUMMARY: "結算",
                       AI_PENDING: "判定中", HUNT: "抓冒牌句", DAILY: "每日一橋" };

  function islePosition(i) {
    const perRow = 4, row = Math.floor(i / perRow), col = i % perRow;
    const x = (col - (perRow - 1) / 2) * 15 + (row % 2) * 6, z = -24 - row * 13;
    return new THREE.Vector3(x, 0, z);
  }

  function roomLabel(r) {
    const open = r.status === "LOBBY" && r.members < r.capacity;
    const status = r.status === "LOBBY" ? (open ? `還缺 ${r.capacity - r.members} 人` : "已滿") : `進行中・${STEP_NAMES[r.current_step] || r.current_step || ""}`;
    return `<b>${ui.esc(r.code)}</b>　${ui.esc(r.pack_title)}<br>👥 ${r.members}/${r.capacity}　${status}` + (open ? "<br><span style='color:#ffd77a'>點我加入 ▸</span>" : "");
  }

  function buildIsles(rooms) {
    const codes = rooms.map(r => r.code).join(",");
    if (group && group.userData.codes === codes) {
      rooms.forEach(r => { const it = isles.get(r.code); if (it) { it.label.set(roomLabel(r)); it.room = r; it.glow.material.color.set(glowColor(r)); } });
      return;
    }
    clearIsles();
    group = new THREE.Group();
    group.userData.codes = codes;
    APP.world.scene.add(group);
    rooms.slice(0, 12).forEach((r, i) => {
      const seed = hashCode(r.code) % 1000 + 3;
      const isle = F.createIsland({ radius: 2.6, height: 0.8, hill: 0.55, seed, palms: 2, bushes: 2, rocks: 3, decor: 4 });
      isle.position.copy(islePosition(i));
      const post = F.createLanternPost({ height: 1.3 });
      post.position.set(0.3, isle.userData.heightAt(0.3, 0.4), 0.4);
      isle.add(post);
      const glow = F.createGlow(glowColor(r), 7, 0.35);
      glow.position.y = 0.4;
      isle.add(glow);
      group.add(isle);
      const entry = { isle, glow, room: r };
      entry.label = ui.label3d(post, roomLabel(r), { offset: 2.2, onclick: () => joinDialog(entry.room) });
      APP.world.pickable(isle, () => joinDialog(entry.room), on => { glow.material.opacity = on ? 0.7 : 0.35; });
      isles.set(r.code, entry);
    });
  }
  const glowColor = r => (r.status !== "LOBBY" ? 0x6fa8ff : r.members < r.capacity ? 0xffd27a : 0x9aa3ad);
  function clearIsles() {
    isles.forEach(e => { e.label.remove(); APP.world.unpickable(e.isle); });
    isles.clear();
    if (group) { APP.world.scene.remove(group); group = null; }
  }

  // ---------------------------------------------------------------- 對話卷軸
  function joinDialog(r) {
    if (r.status !== "LOBBY" || r.members >= r.capacity) { ui.toast(r.status !== "LOBBY" ? "這個場次已經開始了。" : "這個場次已經滿了。", "error"); return; }
    const { el } = ui;
    ui.modal(`加入場次 ${r.code}`, el("div", [
      el("p.sub", `${r.pack_title}　目前 ${r.members}/${r.capacity} 人。選一隊上船：`),
      el("div.row", [ui.button("A 隊（藍）", () => { APP.api.joinRoom(r.code, "A"); closeModal(); }, "blue grow"),
                     ui.button("B 隊（橘）", () => { APP.api.joinRoom(r.code, "B"); closeModal(); }, "orange grow")]),
    ]), [{ text: "取消", cls: "ghost" }]);
  }
  const closeModal = () => { const m = document.getElementById("modal"); m.classList.remove("open"); m.innerHTML = ""; };

  function conceptPicker(multi) {
    const { el } = ui;
    const packs = APP.store.packs || [];
    const packSel = el("select", packs.map(p => el("option", { value: p.pack_id }, p.title)));
    const box = el("div.list");
    const fill = () => {
      box.innerHTML = "";
      const pack = packs.find(p => p.pack_id === packSel.value) || packs[0];
      (pack ? pack.concepts : []).forEach((c, i) => {
        const input = el("input", { type: multi ? "checkbox" : "radio", name: "concept", value: c.concept_id, checked: i === 0,
          style: { width: "auto", marginRight: "8px" } });
        box.appendChild(el("label.item", { style: { display: "flex", alignItems: "center", margin: 0, fontWeight: 400 } }, [input, c.title]));
      });
    };
    packSel.onchange = fill;
    fill();
    return { packSel, box, selected: () => [...box.querySelectorAll("input:checked")].map(i => i.value) };
  }

  function createDialog() {
    if (!(APP.store.packs || []).length) { ui.toast("尚未取得主題包，請稍候再試。", "error"); return; }
    const { el } = ui;
    const pick = conceptPicker(false);
    const size = el("select", [el("option", { value: 1 }, "1 對 1"), el("option", { value: 2 }, "2 對 2")]);
    const ai = el("input", { type: "checkbox", style: { width: "auto", marginRight: "8px" } });
    ui.modal("🌉 建立築橋對戰", el("div", [
      el("p.sub", "選主題與要練習的 1 個概念。押 → 講 → 挑戰 → 揭曉 → 修復，約 12 分鐘。建立者會在 A 隊。"),
      el("label", "主題包"), pick.packSel,
      el("label", "概念"), pick.box,
      el("label", "每隊人數"), size,
      el("label", { style: { display: "flex", alignItems: "center", fontWeight: 400 } }, [ai, "人數不足時由 AI 學徒補位"]),
    ]), [
      { text: "取消", cls: "ghost" },
      { text: "建立", onclick: () => {
        const ids = pick.selected();
        if (ids.length !== 1) { ui.toast("請選 1 個概念。", "error"); return false; }
        APP.api.createRoom({ mode: "bridge", pack_id: pick.packSel.value, concept_ids: ids, team_size: Number(size.value), ai_fill: ai.checked });
      } },
    ]);
  }

  APP.soloDialog = function (preset) {
    if (!(APP.store.packs || []).length) { ui.toast("尚未取得主題包，請稍候再試。", "error"); return; }
    const { el } = ui;
    const pick = conceptPicker(false);
    if (preset) {
      pick.packSel.value = preset.pack_id;
      pick.packSel.onchange();
      const r = pick.box.querySelector(`input[value="${preset.concept_id}"]`);
      if (r) r.checked = true;
    }
    ui.modal("🧭 速橋：和 AI 學徒對練（約 8 分鐘）", el("div", [
      el("p.sub", "和築橋對戰一樣的 5 步。學徒會問你 1 題；學徒的橋裡藏了 1 句錯，挑戰時把它找出來。"),
      el("label", "主題包"), pick.packSel,
      el("label", "概念"), pick.box,
    ]), [
      { text: "取消", cls: "ghost" },
      { text: "出航", onclick: () => {
        const ids = pick.selected();
        if (ids.length !== 1) { ui.toast("請選 1 個概念。", "error"); return false; }
        APP.api.solo({ pack_id: pick.packSel.value, concept_ids: ids, team_size: 1, mode: "solo" });
        ui.toast("出航中……");
      } },
    ]);
  };

  APP.huntDialog = function () {
    if (!(APP.store.packs || []).length) { ui.toast("尚未取得主題包，請稍候再試。", "error"); return; }
    const { el } = ui;
    const pick = conceptPicker(true);
    const diff = el("select", [el("option", { value: "easy" }, "簡單：錯句已標出，選原因"),
                               el("option", { value: "normal", selected: true }, "普通：找出 1 句錯句"),
                               el("option", { value: "hard" }, "困難：可能有 0–2 句錯")]);
    ui.modal("🕵️ 抓冒牌句（約 4 分鐘）", el("div", [
      el("p.sub", "每一輪是一段講解，裡面混了冒牌的錯句。找出來並說出為什麼錯；每輪立即揭曉。"),
      el("label", "主題包"), pick.packSel,
      el("label", "題目來源（1–3 個概念）"), pick.box,
      el("label", "難度"), diff,
    ]), [
      { text: "取消", cls: "ghost" },
      { text: "開始", onclick: () => {
        const ids = pick.selected();
        if (ids.length < 1 || ids.length > 3) { ui.toast("請選 1 到 3 個概念。", "error"); return false; }
        APP.api.solo({ mode: "hunt", pack_id: pick.packSel.value, concept_ids: ids, difficulty: diff.value });
      } },
    ]);
  };

  APP.dailyDialog = function () {
    const packs = APP.store.packs || [];
    if (!packs.length) { ui.toast("尚未取得主題包，請稍候再試。", "error"); return; }
    const { el } = ui;
    const packSel = el("select", packs.map(p => el("option", { value: p.pack_id }, p.title)));
    ui.modal("📅 每日一橋（約 3 分鐘）", el("div", [
      el("p.sub", "今天到期的錯題與概念，每題不看資料寫 1–2 句。結果是一排 🟩🟨🟥，可以分享、不洩漏答案。"),
      el("label", "主題包"), packSel,
    ]), [
      { text: "取消", cls: "ghost" },
      { text: "開始", onclick: () => APP.api.solo({ mode: "daily", pack_id: packSel.value, concept_ids: [] }) },
    ]);
  };

  // ---------------------------------------------------------------- 畫面
  function spot(object, html, offset, action) {
    spots.push(ui.label3d(object, html, { offset, onclick: action }));
    APP.world.pickable(object, action);
  }

  function render() {
    const { el, button } = ui;
    const st = APP.store.state;
    ui.mount(el("div.topbar", [
      el("div.chip", { html: `⚓ 港口大廳　<b style="color:#ffd77a">${ui.esc(st.user || "")}</b>` }),
      el("div.grow"),
      APP.lantern(),
      button("規則", APP.showRules, "small ghost"),
      button("登出", () => APP.api.logout(), "small ghost"),
    ]));
    const code = el("input", { placeholder: "場次代號", maxLength: 8, style: { textTransform: "uppercase" },
      onkeydown: e => { if (e.key === "Enter") join("A"); } });
    const join = team => {
      const c = code.value.trim().toUpperCase();
      if (!c) { ui.toast("請輸入場次代號。", "error"); return; }
      APP.api.joinRoom(c, team);
    };
    ui.mount(el("div.board.fade-in", { style: { left: "16px", top: "64px", width: "min(280px, 80vw)" } }, [
      el("h2", "航海日誌"),
      button("🌉 建立築橋對戰", createDialog, "wide"),
      el("div", { style: { height: "10px" } }),
      button("🧭 速橋（單人）", () => APP.soloDialog(), "wide"),
      el("div", { style: { height: "10px" } }),
      button("🕵️ 抓冒牌句", () => APP.huntDialog(), "wide"),
      el("div", { style: { height: "10px" } }),
      button("📅 每日一橋", () => APP.dailyDialog(), "wide"),
      el("div", { style: { height: "10px" } }),
      button("📚 學習歷程", () => APP.api.showScreen("learning"), "wide"),
      el("label", { style: { marginTop: "16px" } }, "以代號加入"),
      code,
      el("div.row", { style: { marginTop: "8px" } }, [button("A 隊", () => join("A"), "small blue grow"), button("B 隊", () => join("B"), "small orange grow")]),
      el("div.muted", { style: { marginTop: "12px", lineHeight: 1.6 } }, "點海上發光的小島加入場次。金色＝等人中，藍色＝進行中。"),
    ]));
    spot(APP.world.dock, "⚓ <b>碼頭</b><br>建立築橋對戰", 1.6, createDialog);
    spot(APP.world.boat, "⛵ <b>速橋</b><br>和 AI 學徒對練", 2.6, () => APP.soloDialog());
    spot(APP.world.library, "📚 <b>圖書塔</b><br>學習歷程", 5.4, () => APP.api.showScreen("learning"));
    if (!(APP.store.rooms || []).length) ui.mount(el("div.status", "海上還沒有場次，到碼頭建立一個吧！"));
  }

  APP.screens.lobby = {
    enter() {
      APP.world.flyTo("lobby", 2600, { sway: true });
      APP.world.setBridgeVisible(false);
      render();
      buildIsles(APP.store.rooms || []);
      APP.api.listRooms();
      timer = setInterval(() => APP.api.listRooms(), 5000);
    },
    exit() {
      clearInterval(timer);
      clearIsles();
      spots.forEach(s => s.remove());
      spots = [];
      [APP.world.dock, APP.world.boat, APP.world.library].forEach(o => APP.world.unpickable(o));
    },
    onRooms() {
      buildIsles(APP.store.rooms || []);
      const empty = document.querySelector("#hud .status");
      if ((APP.store.rooms || []).length && empty) empty.remove();
    },
    update() {},
  };
})();
