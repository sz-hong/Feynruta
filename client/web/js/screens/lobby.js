/* 大廳：從空中俯瞰群島（client-ui §1）。每個模式與功能是一座島：
 *   探險港（島嶼探險，specs/expedition.md §2）、假面島（真假大考驗）、迷霧島（抓冒牌句）、
 *   每日燈塔（每日一橋）、獎章島（獎章）、圖書塔（學習歷程，在右側主島）。
 * 場次是主群島外圍一圈的島：探險島（較大，可隨時登島）與等人中的真假大考驗小島。
 * 島上的看板顯示即時資訊（到期題數、獎章數、場次數）。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui, F = window.FEYN;
  APP.screens = APP.screens || {};

  let isles = new Map(), group = null, spots = [], timer = null;

  function hashCode(s) { let h = 7; for (const c of s) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h; }
  const STEP_NAMES = { BET: "押", EXPLAIN: "講", CHALLENGE: "挑戰", MARK: "揭曉", REPAIR: "修復", SUMMARY: "結算",
                       AI_PENDING: "判定中", HUNT: "抓冒牌句", DAILY: "每日一橋", FIB_WRITE: "寫說法", FIB_VOTE: "投票" };
  const MODE_ICON = { bridge: "🌉", fib: "🎭", solo: "🧭", hunt: "🕵️", daily: "📅", expedition: "🏝️" };
  let archipelago = null, signs = new Map();

  /** 多人場次的小島：排在主群島外圍的一圈（橢圓），從北邊開始左右交替；南邊是港口出生點，不放。 */
  const RING = { cx: 0, cz: -12, rx: 44, rz: 37 };
  // 避開西北的假面島、東北的迷霧島（約 ±42°、±138°）與南邊的港口
  const RING_ANGLES = [-90, -60, -120, -14, -166, 9, 171, 32, 148, -75, -105, -26, -154].map(d => d * Math.PI / 180);
  function islePosition(i) {
    const a = RING_ANGLES[i % RING_ANGLES.length], lap = Math.floor(i / RING_ANGLES.length);
    const k = 1 + lap * 0.12;           // 超過一圈就往外再排一圈
    return new THREE.Vector3(RING.cx + Math.cos(a) * RING.rx * k, 0, RING.cz + Math.sin(a) * RING.rz * k);
  }

  const expOpen = r => r.mode === "expedition" && r.members < r.capacity;
  function roomLabel(r) {
    if (r.mode === "expedition") {
      return `🏝️ <b>${ui.esc(r.pack_title || "探險島")}</b><br>代號 ${ui.esc(r.code)}・👥${r.members}/${r.capacity}・${expOpen(r) ? "<span style='color:#ffd77a'>登島 ▸</span>" : "已滿"}`;
    }
    const open = r.status === "LOBBY" && r.members < r.capacity;
    const status = r.status === "LOBBY" ? (open ? `還缺 ${r.capacity - r.members} 人` : "已滿") : `進行中・${STEP_NAMES[r.current_step] || r.current_step || ""}`;
    return `${MODE_ICON[r.mode] || ""} <b>${ui.esc(r.code)}</b> 👥${r.members}/${r.capacity}・${open ? "<span style='color:#ffd77a'>加入 ▸</span>" : status}`;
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
    rooms.filter(r => ["bridge", "fib", "expedition", undefined].includes(r.mode)).slice(0, 12).forEach((r, i) => {
      const seed = hashCode(r.code) % 1000 + 3, exp = r.mode === "expedition";
      const isle = exp
        ? F.createIsland({ radius: 2.6, height: 1.0, hill: 1.6, seed, palms: 2, bushes: 3, rocks: 3, decor: 3, avoid: (x, z) => Math.hypot(x, z + 0.6) < 1.1 })
        : F.createIsland({ radius: 1.9, height: 0.7, hill: 0.45, seed, palms: 1, bushes: 2, rocks: 2, decor: 2 });
      isle.position.copy(islePosition(i));
      isle.scale.setScalar(exp ? 1.5 : 1.35);
      const post = F.createLanternPost({ height: 1.3 });
      post.position.set(0.3, isle.userData.heightAt(0.3, 0.4), 0.4);
      isle.add(post);
      if (exp) {                       // 探險島：山頂有一座小燈塔
        const lh = F.createLighthouse();
        lh.scale.setScalar(0.32);
        lh.position.set(0, isle.userData.heightAt(0, -0.6) - 0.05, -0.6);
        isle.add(lh);
      }
      const glow = F.createGlow(glowColor(r), 7, 0.35);
      glow.position.y = 0.4;
      isle.add(glow);
      group.add(isle);
      const entry = { isle, glow, room: r };
      entry.label = ui.label3d(post, roomLabel(r), { offset: exp ? 2.6 : 1.2, onclick: () => joinDialog(entry.room) });
      APP.world.pickable(isle, () => joinDialog(entry.room), on => { glow.material.opacity = on ? 0.7 : 0.35; });
      isles.set(r.code, entry);
    });
  }
  const glowColor = r => (r.mode === "expedition" ? (expOpen(r) ? 0x9fe0b0 : 0x9aa3ad)
    : r.status !== "LOBBY" ? 0x6fa8ff : r.members < r.capacity ? 0xffd27a : 0x9aa3ad);
  function clearIsles() {
    isles.forEach(e => { e.label.remove(); APP.world.unpickable(e.isle); });
    isles.clear();
    if (group) { APP.world.scene.remove(group); group = null; }
  }

  // ---------------------------------------------------------------- 對話卷軸
  function joinDialog(r) {
    if (r.mode === "expedition") {
      if (!expOpen(r)) { ui.toast("這座探險島的人數已經滿了。", "error"); return; }
      ui.modal(`🏝️ 登上探險島 ${r.code}`, ui.el("p.sub", `${r.pack_title}　島上目前 ${r.members}/${r.capacity} 人。登島後就可以開始探索，進度各自存檔。`),
        [{ text: "取消", cls: "ghost" }, { text: "登島 ▸", onclick: () => APP.api.joinRoom(r.code, "A") }]);
      return;
    }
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

  function fibDialog() {
    if (!(APP.store.packs || []).length) { ui.toast("尚未取得主題包，請稍候再試。", "error"); return; }
    const { el } = ui;
    const pick = conceptPicker(true);
    const size = el("select", [el("option", { value: 2 }, "最多 4 人"), el("option", { value: 3 }, "最多 6 人")]);
    ui.modal("🎭 建立真假大考驗（約 8 分鐘）", el("div", [
      el("p.sub", "每人寫一個以假亂真的說法，和真正的重點混在一起，大家投票找真的。選中真的 +2、每騙到一人 +1。2 人以上就能開始。"),
      el("label", "主題包"), pick.packSel,
      el("label", "題目來源（1–3 個概念）"), pick.box,
      el("label", "人數上限"), size,
    ]), [
      { text: "取消", cls: "ghost" },
      { text: "建立", onclick: () => {
        const ids = pick.selected();
        if (ids.length < 1 || ids.length > 3) { ui.toast("請選 1 到 3 個概念。", "error"); return false; }
        APP.api.createRoom({ mode: "fib", pack_id: pick.packSel.value, concept_ids: ids, team_size: Number(size.value) });
      } },
    ]);
  }

  function expDialog() {
    const packs = APP.store.packs || [];
    if (!packs.length) { ui.toast("尚未取得主題包，請稍候再試。", "error"); return; }
    const { el } = ui;
    const packSel = el("select", packs.map(p => el("option", { value: p.pack_id }, `${p.title}（${p.concepts.length} 區）`)));
    const size = el("select", [1, 2, 3, 4].map(n => el("option", { value: n, selected: n === 1 }, n === 1 ? "單人探險" : `最多 ${n} 人`)));
    ui.modal("🧭 出航：島嶼探險", el("div", [
      el("p.sub", "選一個主題包，群島外圍會出現一座新的探險島。每個概念是一區，打倒每一區的關主、登上山頂點亮燈塔就通關。進度會自動存檔，下次可以接續。"),
      el("label", "主題包"), packSel,
      el("label", "人數上限（其他人可以隨時登島）"), size,
    ]), [
      { text: "取消", cls: "ghost" },
      { text: "出航 ▸", onclick: () => { APP.api.expedition({ pack_id: packSel.value, team_size: Number(size.value) }); ui.toast("⛵ 出航中……"); } },
    ]);
  }
  APP.expDialog = expDialog;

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

  // ---------------------------------------------------------------- 群島：每個模式與功能一座島
  const ISLANDS = [
    { key: "expedition", pos: [-29, -12], name: "🧭 探險港", desc: "島嶼探險・1–4 人", act: () => expDialog() },
    { key: "fib", pos: [-23, -33], name: "🎭 假面島", desc: "真假大考驗・2–6 人", act: () => fibDialog() },
    { key: "hunt", pos: [23, -33], name: "🕵️ 迷霧島", desc: "抓冒牌句・單人", act: () => APP.huntDialog() },
    { key: "daily", pos: [29, -12], name: "📅 每日燈塔", desc: "每日一橋・約 3 分鐘", act: () => APP.dailyDialog() },
    { key: "badges", pos: [26, 9], name: "🏅 獎章島", desc: "12 枚獎章", act: () => openLearning("badges") },
  ];

  function openLearning(tab) {
    APP.learningTabNext = tab;
    APP.api.showScreen("learning");
  }

  function landmark(key, isle) {
    const g = new THREE.Group(), h = (x, z) => isle.userData.heightAt(x, z);
    if (key === "expedition") {
      const dock = F.createDock({ length: 2.6 });
      dock.position.set(1.4, -0.1, 0.8);
      dock.rotation.y = -Math.PI / 2;
      g.add(dock);
      const boat = F.createBoat({ y: 0.05 });
      boat.position.set(3.6, 0.05, 2.0);
      boat.rotation.y = Math.PI / 2;
      g.add(boat);
      const flag = F.createFlag({ height: 1.6 });
      flag.position.set(-0.6, h(-0.6, -0.4) - 0.05, -0.4);
      g.add(flag);
      const av = F.createAvatar({ color: 0xe2a73c, seed: 9 });
      av.position.set(0.4, h(0.4, 0.2) - 0.02, 0.2);
      av.rotation.y = 0.8;
      g.add(av);
    } else if (key === "bridge") {
      const n = 7;
      for (let i = 0; i < n; i++) {
        const t = i / (n - 1), stone = F.createStone({ verdict: ["ok", "ok", "partial", "ok", "ok", "ok", "ok"][i], chain: i === 3, glow: 0.4 });
        stone.scale.setScalar(0.42);
        stone.position.set(-1.6 + 3.2 * t, h(0, 0) + 0.35 + Math.sin(Math.PI * t) * 1.1, 0);
        stone.rotation.z = Math.atan2(Math.PI * 1.1 * Math.cos(Math.PI * t), 3.2);
        g.add(stone);
      }
      for (const [team, x] of [["A", -1.9], ["B", 1.9]]) {
        const b = F.createTeamBanner(team, { height: 1.3 });
        b.position.set(x, h(x, 0.9) - 0.05, 0.9);
        g.add(b);
      }
    } else if (key === "fib") {
      for (let i = 0; i < 6; i++) {
        const a = (i / 6) * Math.PI * 2, x = Math.cos(a) * 1.4, z = Math.sin(a) * 1.4;
        const post = F.createLanternPost({ height: 1.0 });
        post.position.set(x, h(x, z) - 0.05, z);
        g.add(post);
      }
      const glow = F.createGlow(0xc77dff, 4, 0.55);
      glow.position.y = h(0, 0) + 0.6;
      glow.userData.update = t => { glow.material.opacity = 0.4 + Math.sin(t * 2) * 0.15; };
      g.add(glow);
      const flag = F.createFlag({ height: 1.5 });
      flag.position.set(0, h(0, 0) - 0.05, 0);
      g.add(flag);
    } else if (key === "solo") {
      const dock = F.createDock({ length: 2.4 });
      dock.position.set(1.6, -0.1, 0.6);
      dock.rotation.y = -Math.PI / 2;
      g.add(dock);
      const boat = F.createBoat({ y: 0.05 });
      boat.position.set(3.4, 0.05, 1.8);
      boat.rotation.y = Math.PI / 2;
      g.add(boat);
    } else if (key === "hunt") {
      const post = F.createLanternPost({ height: 1.4 });
      post.position.set(0, h(0, 0) - 0.05, 0);
      g.add(post);
      const fog = F.createFogBank({ seed: 31, count: 10, spread: 4.5, size: 2.6, opacity: 0.55 });
      fog.position.y = 0.8;
      g.add(fog);
    } else if (key === "daily") {
      const lh = F.createLighthouse();
      lh.scale.setScalar(0.55);
      lh.position.set(0, h(0, 0) - 0.05, 0);
      g.add(lh);
      const beam = F.createGlow(0xffe08a, 4.5, 0);
      beam.position.y = h(0, 0) + 2.4;
      beam.userData.update = t => { beam.material.opacity = g.userData.due ? 0.55 + Math.sin(t * 3) * 0.25 : 0.12; };
      g.add(beam);
    } else if (key === "badges") {
      const crates = F.createCrateStack(3, { size: 0.45 });
      crates.position.set(-0.4, h(-0.4, 0) - 0.02, 0);
      g.add(crates);
      const glow = F.createGlow(0xffd27a, 4, 0.5);
      glow.position.y = h(0, 0) + 0.8;
      g.add(glow);
      for (const [x, z] of [[0.9, 0.6], [0.7, -0.8]]) {
        const fl = F.createFlag({ height: 1.1 });
        fl.position.set(x, h(x, z) - 0.05, z);
        g.add(fl);
      }
    }
    return g;
  }

  function buildArchipelago() {
    if (archipelago) { archipelago.visible = true; return; }
    archipelago = new THREE.Group();
    ISLANDS.forEach((it, i) => {
      const isle = F.createIsland({ radius: 3.2, height: 0.9, hill: 0.5, seed: 40 + i * 7, palms: 2, bushes: 3, rocks: 2, decor: 2,
        avoid: (x, z) => Math.hypot(x, z) < 2.2 });
      isle.position.set(it.pos[0], 0, it.pos[1]);
      const lm = landmark(it.key, isle);
      isle.add(lm);
      isle.userData.landmark = lm;
      archipelago.add(isle);
      it.isle = isle;
    });
    APP.world.scene.add(archipelago);
  }

  function signHtml(it) {
    const L = APP.store.learning || {}, p = L.profile || {}, rooms = APP.store.rooms || [];
    let info = "";
    if (it.key === "expedition") {
      const open = rooms.filter(r => r.mode === "expedition" && r.members < r.capacity).length;
      info = open ? `<span style="color:#ffd77a">外圍有 ${open} 座探險島可以登島</span>` : "點我出航，建立探險島";
    } else if (it.key === "bridge" || it.key === "fib") {
      const open = rooms.filter(r => r.mode === it.key && r.status === "LOBBY").length;
      info = open ? `<span style="color:#ffd77a">${open} 個場次等人中</span>` : "點我建立場次";
    } else if (it.key === "daily") {
      const due = p.due_reviews;
      info = due == null ? "今天的複習" : due ? `<span style="color:#ffd77a">今天有 ${due} 項到期</span>` : "今天沒有到期，可以練習";
    } else if (it.key === "badges") {
      const got = (p.badges || []).filter(b => b.tier).length;
      info = p.badges ? `已獲得 ${got} / ${p.badges.length} 枚` : "看看你的獎章";
    } else if (it.key === "solo") info = "一個人也能築橋";
    else if (it.key === "hunt") info = "找出講解裡的錯句";
    return `<b>${it.name}</b><br><span style="opacity:.85">${it.desc}</span><br>${info}`;
  }

  function paintSigns() {
    ISLANDS.forEach(it => { const s = signs.get(it.key); if (s) s.set(signHtml(it)); });
    const daily = ISLANDS.find(it => it.key === "daily");
    if (daily && daily.isle) daily.isle.userData.landmark.userData.due = ((APP.store.learning || {}).profile || {}).due_reviews > 0;
  }

  /** 船不能穿過的島（模式島與等人中的場次小島）；有 act 的島靠近後可以按 Enter 登島。 */
  function obstacles() {
    const list = ISLANDS.filter(it => it.isle).map(it => ({ x: it.pos[0], z: it.pos[1], r: 3.9, name: it.name, act: it.act }));
    isles.forEach(e => list.push({ x: e.isle.position.x, z: e.isle.position.z, r: e.room.mode === "expedition" ? 4.2 : 3.0,
      name: `場次 ${e.room.code}`, act: () => joinDialog(e.room) }));
    list.push({ x: 11.5, z: 0, r: 5.6, name: "📚 圖書塔", act: () => openLearning("history") });
    list.push({ x: -11.5, z: 0, r: 5.6, name: "🗼 拱心燈塔", act: () => APP.showRules() });
    return list;
  }

  function spot(object, html, offset, action) {
    spots.push(ui.label3d(object, html, { offset, onclick: action }));
    APP.world.pickable(object, action);
  }

  function render() {
    const { el, button } = ui;
    const st = APP.store.state;
    ui.mount(el("div.topbar", [
      el("div.chip", { html: `⚓ 群島港口　<b style="color:#ffd77a">${ui.esc(st.user || "")}</b>` }),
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
    // 小型航海日誌：島上點不到時的備用入口與代號加入
    // 航海日誌：可以收折（記住上次的選擇），收起來只剩標題列，讓出海面
    let folded = false;
    try { folded = localStorage.getItem("feyn.logbook.folded") === "1"; } catch (e) { /* 無法使用 localStorage 時預設展開 */ }
    const logBody = el("div.logbody", [
      el("div.muted", { style: { marginBottom: "8px", lineHeight: 1.6 } }, "開船（WASD／方向鍵）到島邊按 Enter，或直接點島選擇玩法。外圍一圈的島是進行中的探險島與等人中的場次；海上的其他船是在線的玩家。"),
      ...ISLANDS.map(it => el("div", { style: { marginBottom: "6px" } }, [button(it.name, it.act, "small wide")])),
      el("div", { style: { marginBottom: "6px" } }, [button("📚 圖書塔（學習歷程）", () => openLearning("history"), "small wide")]),
      el("label", { style: { marginTop: "10px" } }, "以代號加入"),
      code,
      el("div.row", { style: { marginTop: "8px" } }, [button("A 隊", () => join("A"), "small blue grow"), button("B 隊", () => join("B"), "small orange grow")])
    ]);
    const arrow = el("span.fold", folded ? "▸" : "▾");
    const book = ui.mount(el("div.board.fade-in.logbook" + (folded ? ".folded" : ""), { style: { left: "16px", top: "64px", width: "min(250px, 80vw)" } }, [
      el("h2", { style: { fontSize: "20px", cursor: "pointer" }, title: "點一下收折／展開", onclick: () => {
        folded = !folded;
        book.classList.toggle("folded", folded);
        arrow.textContent = folded ? "▸" : "▾";
        try { localStorage.setItem("feyn.logbook.folded", folded ? "1" : "0"); } catch (e) { /* 忽略 */ }
      } }, [arrow, " 航海日誌"]),
      logBody,
    ]));

    buildArchipelago();
    ISLANDS.forEach(it => {
      signs.set(it.key, ui.label3d(it.isle, signHtml(it), { offset: 4.2, onclick: it.act }));
      APP.world.pickable(it.isle, it.act, on => { it.isle.scale.setScalar(on ? 1.06 : 1); });
    });
    spot(APP.world.library, "📚 <b>圖書塔</b><br>學習歷程・歷史與重播・複習", 5.4, () => openLearning("history"));
    spot(APP.world.lighthouse, "🗼 <b>拱心燈塔</b><br>規則卡", 5.2, () => APP.showRules());
    paintSigns();
    if (!(APP.store.rooms || []).length) ui.mount(el("div.status", "外圍海面還沒有探險島。到探險港出航，或到假面島建立場次吧！"));
  }

  APP.screens.lobby = {
    enter() {
      APP.world.flyTo("lobby", 2600, { sway: false, orbit: true });   // 可拖曳環視、滾輪縮放
      APP.world.setBridgeVisible(false);
      APP.world.setViewShift(-Math.min(250, window.innerWidth * 0.8) / 2 - 8);   // 左側有航海日誌，畫面中心往右移
      render();
      buildIsles(APP.store.rooms || []);
      APP.api.listRooms();
      APP.api.loadLearning();          // 看板上的到期題數與獎章數
      timer = setInterval(() => APP.api.listRooms(), 5000);
      APP.harbor.start({ obstacles });   // 每個在大廳的玩家一艘船，可以開船到島邊登島
    },
    exit() {
      APP.harbor.stop();
      clearInterval(timer);
      clearIsles();
      spots.forEach(s => s.remove());
      spots = [];
      signs.forEach(s => s.remove());
      signs.clear();
      ISLANDS.forEach(it => it.isle && APP.world.unpickable(it.isle));
      [APP.world.library, APP.world.lighthouse].forEach(o => APP.world.unpickable(o));
      if (archipelago) archipelago.visible = false;
      APP.world.setViewShift(0);
    },
    onRooms() {
      buildIsles(APP.store.rooms || []);
      paintSigns();
      const empty = document.querySelector("#hud .status");
      if ((APP.store.rooms || []).length && empty) empty.remove();
    },
    onLearning() { paintSigns(); },
    onHarbor(ev) { APP.harbor.onHarbor(ev); },
    onBoat(ev) { APP.harbor.onBoat(ev); },
    update() {},
  };
})();
