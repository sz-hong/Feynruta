/* 大廳：從空中俯瞰群島（client-ui §1）。每個模式與功能是一座島：
 *   探險港（島嶼探險，specs/expedition.md §2）、海盜酒館（吹牛大會，舊名真假大考驗）、
 *   每日一橋、獎章島（獎章）、圖書塔（學習歷程，在右側主島）。
 * 場次是主群島外圍一圈的島：探險島（較大，可隨時登島）與等人中的吹牛大會、海上砲戰小島。
 * 島上的看板顯示即時資訊（到期題數、獎章數、場次數）。 */
(function () {
  "use strict";
  const APP = window.APP;
  const ui = APP.ui, F = window.FEYN;
  APP.screens = APP.screens || {};

  let isles = new Map(), group = null, spots = [], timer = null;

  function hashCode(s) { let h = 7; for (const c of s) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h; }
  const STEP_NAMES = { SUMMARY: "結算", AI_PENDING: "判定中", DAILY: "每日一橋", FIB_WRITE: "編傳說", FIB_VOTE: "押金幣",
                       EXPLORE: "探索中", NAVAL: "砲戰中" };
  const MODE_ICON = { fib: "🍺", daily: "📅", expedition: "🏝️", naval: "⚓" };
  let archipelago = null, signs = new Map(), beacon = null, nearName = null;

  // ---------------------------------------------------------------- 第一次登入的引導（client-ui §1.5 G2）
  const userName = () => (APP.store.state || {}).user || "";
  /** 新帳號：這台電腦沒有記錄，而且圖書塔沒有任何歷史場次（學習紀錄還沒回來前當作不是）。 */
  function guided() {
    try { if (localStorage.getItem(`feyn.guide.${userName()}`) === "1") return false; } catch (e) { /* 無法讀取就照歷史判斷 */ }
    const h = (APP.store.learning || {}).history;
    return Array.isArray(h) && h.length === 0;
  }
  /** 完成第一座探險島的第一區後呼叫（explore.js）：之後港口全部顯示。 */
  APP.guideDone = function () { try { localStorage.setItem(`feyn.guide.${userName()}`, "1"); } catch (e) { /* 忽略 */ } };

  function setBeacon(on) {
    const ex = ISLANDS[0];
    if (on && !beacon && ex.isle) {
      beacon = new THREE.Group();
      const mat = new THREE.MeshBasicMaterial({ color: 0xffe08a, transparent: true, opacity: 0.32, depthWrite: false,
        blending: THREE.AdditiveBlending, side: THREE.DoubleSide });
      const col = new THREE.Mesh(new THREE.CylinderGeometry(2.0, 3.0, 60, 24, 1, true), mat);
      col.position.y = 30;
      beacon.add(col);
      const glow = F.createGlow(0xffd77a, 10, 0.55);
      glow.position.y = 1.4;
      beacon.add(glow);
      beacon.position.set(ex.pos[0], 0, ex.pos[1]);
      beacon.userData.update = t => { mat.opacity = 0.42 + Math.sin(t * 2.2) * 0.12; };
      APP.world.scene.add(beacon);
    } else if (!on && beacon) { APP.world.scene.remove(beacon); beacon = null; }
  }

  function applyGuide() {
    const g = guided();
    document.body.classList.toggle("guided", g);
    placeNext();
    ISLANDS.forEach(it => { const s = signs.get(it.key); if (s) s.node.style.visibility = g && it.key !== "expedition" ? "hidden" : ""; });
    spots.forEach(s => { s.node.style.visibility = g ? "hidden" : ""; });
    isles.forEach(e => { e.label.node.style.visibility = g ? "hidden" : ""; });
    setBeacon(g);
    if (g) APP.harbor.faceTo(ISLANDS[0].pos[0], ISLANDS[0].pos[1]);
    APP.harbor.lean(g ? ISLANDS[0].pos[0] : null, ISLANDS[0].pos[1]);
    ui.nextStep(lobbyNext());
  }

  /** 多人場次的小島：排在主群島外圍的一圈（橢圓），從北邊開始左右交替；南邊是港口出生點，不放。 */
  const RING = { cx: 0, cz: -12, rx: 44, rz: 37 };
  // 避開西北的海盜酒館、東北的空位（約 ±42°、±138°）與南邊的港口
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
    rooms.filter(r => ["fib", "expedition", "naval"].includes(r.mode)).slice(0, 12).forEach((r, i) => {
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
      const choice = saveChoice(r.pack_id);
      ui.modal(`🏝️ 登上探險島 ${r.code}`, ui.el("div", [
        ui.el("p.sub", `${r.pack_title}　島上目前 ${r.members}/${r.capacity} 人。登島後就可以開始探索，進度各自存檔。`),
        choice.node,
      ]), [{ text: "取消", cls: "ghost" }, { text: "登島 ▸", onclick: () => {
        if (choice.fresh()) return confirmFresh(() => APP.api.expedition({ code: r.code, fresh: true }));
        APP.api.expedition({ code: r.code, fresh: false });
      } }]);
      return;
    }
    if (r.status !== "LOBBY" || r.members >= r.capacity) { ui.toast(r.status !== "LOBBY" ? "這個場次已經開始了。" : "這個場次已經滿了。", "error"); return; }
    const { el } = ui;
    if (r.mode === "naval") {
      ui.modal(`⚓ 加入海上砲戰 ${r.code}`, el("div", [
        el("p.sub", `${r.pack_title}　目前 ${r.members}/${r.capacity} 人。兩隊各坐一艘船，答對才能開砲。選一艘船：`),
        el("div.row", [ui.button("🟥 紅帆號", () => { APP.api.joinRoom(r.code, "A"); closeModal(); }, "orange grow"),
                       ui.button("🟦 藍鯨號", () => { APP.api.joinRoom(r.code, "B"); closeModal(); }, "blue grow")]),
      ]), [{ text: "取消", cls: "ghost" }]);
      return;
    }
    ui.modal(`🍺 推開酒館的門 ${r.code}`, el("p.sub", `${r.pack_title}　酒館裡有 ${r.members}/${r.capacity} 位船長。`),
      [{ text: "取消", cls: "ghost" }, { text: "坐下 ▸", onclick: () => APP.api.joinRoom(r.code, seatFor(r)) }]);
  }
  /** 吹牛大會不分隊，但 Server 仍用 A／B 兩格記人數（每格上限 capacity / 2）：先坐滿 A 再坐 B。 */
  /** 出航框的目的（uxredesign M4）：一句 ≤15 字。 */
  const purpose = text => ui.el("p.purpose", `🎯 ${text}`);
  const seatFor = r => (r && r.members >= r.capacity / 2 ? "B" : "A");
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
    const size = el("select", [el("option", { value: 2 }, "最多 4 位船長"), el("option", { value: 3 }, "最多 6 位船長")]);
    const aiFill = el("input", { type: "checkbox", checked: true });
    // 吹牛大會（舊名真假大考驗，client-ui §1.5 G8）：主要按鈕是一個人練習（空位由 AI 船長補上、不經過等候室直接開始）
    const open = solo => {
      const ids = pick.selected();
      if (ids.length < 1 || ids.length > 3) { ui.toast("請選 1 到 3 個概念。", "error"); return false; }
      APP.fibAutoStart = solo;
      APP.api.createRoom({ mode: "fib", pack_id: pick.packSel.value, concept_ids: ids, team_size: solo ? 2 : Number(size.value),
                           ai_fill: solo ? true : aiFill.checked });
    };
    ui.modal("🍺 海盜酒館吹牛大會", el("div", [
      purpose("分辨真說法和吹牛"),
      el("p.sub", "編一段以假亂真的說法，騙過其他船長。"),
      el("label", "主題包"), pick.packSel,
      el("label", "話題（1–3 個概念）"), pick.box,
      el("details", [el("summary", { style: { cursor: "pointer", marginTop: "8px" } }, "開一桌等朋友的設定"),
        el("label", "酒館座位"), size,
        el("label.item", { style: { display: "flex", alignItems: "center", gap: "6px", fontWeight: 400 } },
          [aiFill, "🤖 開始時空位由 AI 船長補上"])]),
    ]), [
      { text: "開一桌等朋友", cls: "ghost", onclick: () => open(false) },
      { text: "🍺 練習場（AI 船長）", onclick: () => open(true) },      // uxredesign C5
    ]);
  }

  function navalDialog() {
    if (!(APP.store.packs || []).length) { ui.toast("尚未取得主題包，請稍候再試。", "error"); return; }
    const { el } = ui;
    const pick = conceptPicker(true);
    pick.box.querySelectorAll("input").forEach(i => { i.checked = false; });
    const size = el("select", [el("option", { value: 1 }, "1 對 1"), el("option", { value: 2 }, "每艘船最多 2 人"),
                               el("option", { value: 3, selected: true }, "每艘船最多 3 人")]);
    ui.modal("⚓ 建立海上砲戰（8 分鐘）", el("div", [
      purpose("答對才開砲，打沉對方"),
      el("p.sub", "兩隊各坐一艘船。船長開船，每個人答題：答對才能開砲或修船，答錯會炸膛傷到自己的船。先打沉對方獲勝。兩艘船都有人就能開始。"),
      el("label", "主題包"), pick.packSel,
      el("label", "題目範圍（不選＝整個主題包；最多 3 個概念）"), pick.box,
      el("label", "人數"), size,
    ]), [
      { text: "取消", cls: "ghost" },
      { text: "建立", onclick: () => {
        const ids = pick.selected();
        if (ids.length > 3) { ui.toast("最多選 3 個概念（不選就是整個主題包）。", "error"); return false; }
        APP.api.createRoom({ mode: "naval", pack_id: pick.packSel.value, concept_ids: ids, team_size: Number(size.value) });
      } },
    ]);
  }
  APP.navalDialog = navalDialog;

  /** 探險存檔（specs/expedition.md §10）：有存檔時讓玩家選「繼續上次進度」或「開新的一局」。 */
  function saveOf(packId) {
    const p = (APP.store.learning || {}).profile || {};
    return (p.expedition_saves || []).find(s => s.pack_id === packId) || null;
  }
  function saveChoice(packId) {
    const { el } = ui;
    const node = el("div.exp-save");
    let fresh = false;
    const paint = id => {
      packId = id || packId;
      const save = saveOf(packId), pack = (APP.store.packs || []).find(p => p.pack_id === packId);
      node.innerHTML = "";
      fresh = false;
      if (!save) { node.append(el("div.muted", "這個主題包還沒有存檔：從第一區開始。")); return; }
      const zones = pack ? pack.concepts.length : "?";
      const when = (save.updated_at || "").slice(0, 10);
      const opt = (val, title, sub) => el("label.item.exp-saveopt", { style: { display: "flex", gap: "10px", alignItems: "flex-start", margin: "4px 0", fontWeight: 400 } }, [
        el("input", { type: "radio", name: "exp-save", value: val, checked: val === "continue", style: { width: "auto", marginTop: "4px" },
                      onchange: () => { fresh = val === "fresh"; } }),
        el("div", [el("b", title), el("div.muted", sub)]),
      ]);
      node.append(el("label", "進度"),
        opt("continue", "▶ 繼續上次進度", `${save.cleared ? "已經通關過・" : ""}打倒 ${save.bosses}/${zones} 區關主・燈火 ${save.lights}${when ? `・${when} 存檔` : ""}`),
        opt("fresh", "✨ 開新的一局", "清除這個主題包的探險存檔（燈火、道具、進度）。學習歷程、錯題本與獎章不受影響。"));
    };
    paint(packId);
    return { node, fresh: () => fresh, repaint: paint };
  }
  function confirmFresh(go) {
    ui.modal("確定開新的一局？", ui.el("p", "這個主題包的探險存檔會被清除，不能復原。學習歷程、錯題本與獎章都會保留。"),
      [{ text: "返回", cls: "ghost" }, { text: "清除並出航 ▸", danger: true, onclick: () => { go(); ui.toast("⛵ 出航中……"); } }]);
    return false;
  }

  function expDialog() {
    const packs = APP.store.packs || [];
    if (!packs.length) { ui.toast("尚未取得主題包，請稍候再試。", "error"); return; }
    const { el } = ui;
    const packSel = el("select", packs.map(p => el("option", { value: p.pack_id }, `${p.title}（${p.concepts.length} 區）${saveOf(p.pack_id) ? "・有存檔" : ""}`)));
    const size = el("select", [1, 2, 3, 4].map(n => el("option", { value: n, selected: n === 1 }, n === 1 ? "單人探險" : `最多 ${n} 人`)));
    const choice = saveChoice(packSel.value);
    // 目的句（M4、v12.2 P6）：知道要去的區域就寫出真正的概念名稱；不知道時用不帶括號的通用句，不讓佔位字出現在畫面上
    const goal = purpose("");
    const paintGoal = () => {
      const pack = packs.find(p => p.pack_id === packSel.value), save = saveOf(packSel.value);
      const idx = !save || choice.fresh() ? 0 : (save.cleared ? -1 : save.bosses);
      const c = pack && idx >= 0 ? (pack.concepts || [])[idx] : null;
      goal.textContent = `🎯 ${c && c.title ? `把〈${c.title}〉講給島民聽` : "把一個概念講給島民聽"}`;
    };
    packSel.onchange = () => { choice.repaint(packSel.value); paintGoal(); };
    choice.node.addEventListener("change", paintGoal);
    paintGoal();
    const first = guided();            // 第一次出航（client-ui §1.5 G2）：只問主題包（只有一個就不問），一個人出發
    ui.modal("🧭 出航：島嶼探險", first ? el("div", [
      goal,
      packs.length > 1 ? el("label", "主題包") : null, packs.length > 1 ? packSel : null,
    ]) : el("div", [
      goal,
      el("p.sub", "選主題包，外圍會出現一座探險島。進度自動存檔。"),
      el("label", "主題包"), packSel,
      choice.node,
      el("label", "人數上限（其他人可以隨時登島）"), size,
    ]), [
      { text: "取消", cls: "ghost" },
      { text: "出航 ▸", onclick: () => {
        const go = fresh => APP.api.expedition({ pack_id: packSel.value, team_size: first ? 1 : Number(size.value), fresh });
        if (!first && choice.fresh()) return confirmFresh(() => go(true));
        go(false); ui.toast("⛵ 出航中……");
      } },
    ]);
  }
  APP.expDialog = expDialog;

  APP.dailyDialog = function () {
    const packs = APP.store.packs || [];
    if (!packs.length) { ui.toast("尚未取得主題包，請稍候再試。", "error"); return; }
    const { el } = ui;
    const packSel = el("select", packs.map(p => el("option", { value: p.pack_id }, p.title)));
    ui.modal("📅 每日一橋（約 3 分鐘）", el("div", [
      purpose("把快忘的重點再講一次"),
      el("p.sub", "今天到期的錯題與概念，每題不看資料寫 1–2 句。結果是一排 🟩🟨🟥，可以分享、不洩漏答案。"),
      el("label", "主題包"), packSel,
    ]), [
      { text: "取消", cls: "ghost" },
      { text: "開始", onclick: () => APP.api.single({ mode: "daily", pack_id: packSel.value, concept_ids: [] }) },
    ]);
  };

  // ---------------------------------------------------------------- 群島：每個模式與功能一座島
  const ISLANDS = [
    { key: "expedition", pos: [-29, -12], name: "🧭 探險港", desc: "島嶼探險・1–4 人", act: () => expDialog() },
    { key: "fib", pos: [-23, -33], name: "🍺 海盜酒館", desc: "吹牛大會・1–6 人（AI 補位）", act: () => fibDialog() },
    { key: "daily", pos: [29, -12], name: "📅 每日一橋", desc: "今天的複習・約 3 分鐘", act: () => APP.dailyDialog() },
    { key: "badges", pos: [26, 9], name: "🏅 獎章島", desc: "12 枚獎章", act: () => openLearning("badges") },
    { key: "naval", pos: [-26, 9], name: "⚓ 砲戰海域", desc: "海上砲戰・2–6 人", act: () => navalDialog() },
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
    } else if (key === "fib") {                       // 港邊的海盜酒館：木屋、酒桶、門口的長桌
      const tav = F.createTavern({ sign: "吹牛酒館", seed: 9 });
      tav.scale.setScalar(0.62);
      tav.position.set(-0.2, h(-0.2, -0.5) - 0.08, -0.5);
      tav.rotation.y = 0.5;                           // 門朝東南，從港口看得到招牌
      g.add(tav);
      const dock = F.createDock({ length: 2.2 });
      dock.position.set(1.6, -0.1, 1.5);
      dock.rotation.y = -Math.PI / 4;
      g.add(dock);
      for (const [x, z] of [[1.1, 1.0], [0.6, 1.5]]) {
        const m = F.createMug(0.22);
        m.position.set(x, h(x, z) - 0.02, z);
        g.add(m);
      }
      const glow = F.createGlow(0xffb35c, 4, 0.4);
      glow.position.y = h(0, 0) + 0.9;
      glow.userData.update = t => { glow.material.opacity = 0.32 + Math.sin(t * 2.3) * 0.1; };
      g.add(glow);
    } else if (key === "daily") {
      const lh = F.createLighthouse();
      lh.scale.setScalar(0.55);
      lh.position.set(0, h(0, 0) - 0.05, 0);
      g.add(lh);
      const beam = F.createGlow(0xffe08a, 4.5, 0);
      beam.position.y = h(0, 0) + 2.4;
      beam.userData.update = t => { beam.material.opacity = g.userData.due ? 0.55 + Math.sin(t * 3) * 0.25 : 0.12; };
      g.add(beam);
    } else if (key === "naval") {
      for (const [x, z, s] of [[-0.4, 0.1, 0.36], [0.3, -0.35, 0.3]]) {
        const c = F.createCrate(s, Math.round(x * 10 + 20));
        c.position.set(x, h(x, z) - 0.02, z);
        g.add(c);
      }
      for (const [x, color, rot] of [[-2.6, 0x8c3b2a, 0], [2.6, 0x2d4f7a, Math.PI]]) {      // 兩艘對峙的船
        const b = F.createBoat({ y: 0, color });
        b.scale.setScalar(0.55);
        const holder = new THREE.Group();
        holder.position.set(x, 0, 1.6);
        holder.rotation.y = rot;
        holder.add(b);
        g.add(holder);
      }
      const glow = F.createGlow(0xffb36b, 3.6, 0.45);
      glow.position.y = h(0, 0) + 0.7;
      glow.userData.update = t => { glow.material.opacity = 0.35 + Math.sin(t * 2.6) * 0.18; };
      g.add(glow);
      const flag = F.createFlag({ height: 1.5 });
      flag.position.set(0.9, h(0.9, 0.5) - 0.05, 0.5);
      g.add(flag);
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
    } else if (it.key === "fib" || it.key === "naval") {
      const open = rooms.filter(r => r.mode === it.key && r.status === "LOBBY").length;
      info = open ? `<span style="color:#ffd77a">${open} 個場次等人中</span>` : "點我建立場次";
    } else if (it.key === "daily") {
      const due = p.due_reviews;
      info = due == null ? "今天的複習" : due ? `<span style="color:#ffd77a">今天有 ${due} 項到期</span>` : "今天沒有到期，可以練習";
    } else if (it.key === "badges") {
      const got = (p.badges || []).filter(b => b.tier).length;
      info = p.badges ? `已獲得 ${got} / ${p.badges.length} 枚` : "看看你的獎章";
    }
    return nearName === it.name ? `<b>${it.name}</b><br><span style="opacity:.85">${it.desc}</span><br>${info}` : `<b>${it.name}</b>`;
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
    list.push({ x: -11.5, z: 0, r: 5.6, name: "🗼 規則燈塔", act: () => APP.showRules() });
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
      el("div.chip.who", { html: `⚓ 群島港口　<b style="color:#ffd77a">${ui.esc(st.user || "")}</b>` }),
      el("div.grow"),
      APP.lantern(), APP.sound.button(),
      APP.gfx ? Object.assign(APP.gfx.button(), { className: "btn small ghost gfxbtn" }) : null,
      button("規則", APP.showRules, "small ghost"),
      button("登出", () => APP.api.logout(), "small ghost"),
    ]));
    const code = el("input", { placeholder: "場次代號", maxLength: 8, style: { textTransform: "uppercase" },
      onkeydown: e => { if (e.key === "Enter") join(); } });
    // 以代號加入（client-ui §1.5 G12）：清單上有這個房間就照它的模式問（砲戰選船、酒館與探險直接加入）；找不到就直接送出
    const join = () => {
      const c = code.value.trim().toUpperCase();
      if (!c) { ui.toast("請輸入場次代號。", "error"); return; }
      const r = (APP.store.rooms || []).find(x => x.code === c);
      if (r) joinDialog(r); else APP.api.joinRoom(c, "A");
    };
    // 港口選單：島上點不到時的備用入口與代號加入
    // 港口選單：可以收折（記住上次的選擇），收起來只剩標題列，讓出海面
    let folded = true;                 // 預設收起（client-ui §1.5 G4）
    try { folded = localStorage.getItem("feyn.logbook.folded") !== "0"; } catch (e) { /* 無法使用 localStorage 時收起 */ }
    const logBody = el("div.logbody", [
      ...ISLANDS.map(it => el("div", { style: { marginBottom: "6px" } }, [button(it.name, it.act, "small wide")])),
      el("div", { style: { marginBottom: "6px" } }, [button("📚 圖書塔（學習歷程）", () => openLearning("history"), "small wide")]),
      APP.voicePack ? el("div", { style: { marginBottom: "6px" } }, [APP.voicePack.entry()]) : null,
      el("label", { style: { marginTop: "10px" } }, "以代號加入"),
      code,
      el("div.row", { style: { marginTop: "8px" } }, [button("加入 ▸", join, "small grow")])
    ]);
    const arrow = el("span.fold", folded ? "▸" : "▾");
    const book = ui.mount(el("div.board.fade-in.logbook" + (folded ? ".folded" : ""), { style: { width: "min(250px, 80vw)" } }, [
      el("h2", { style: { fontSize: "20px", cursor: "pointer" }, title: "點一下收折／展開", onclick: () => {
        folded = !folded;
        book.classList.toggle("folded", folded);
        arrow.textContent = folded ? "▸" : "▾";
        try { localStorage.setItem("feyn.logbook.folded", folded ? "1" : "0"); } catch (e) { /* 忽略 */ }
      } }, [arrow, " 港口選單"]),
      logBody,
    ]));

    layoutTopLeft();

    buildArchipelago();
    ISLANDS.forEach(it => {
      signs.set(it.key, ui.label3d(it.isle, signHtml(it), { offset: 4.2, onclick: it.act }));
      APP.world.pickable(it.isle, it.act, on => { it.isle.scale.setScalar(on ? 1.06 : 1); });
    });
    spot(APP.world.library, "📚 <b>圖書塔</b>", 5.4, () => openLearning("history"));
    spot(APP.world.lighthouse, "🗼 <b>規則燈塔</b>", 5.2, () => APP.showRules());
    paintSigns();
    applyGuide();
  }
  /** 左上角（RUN-uxredesign-005 P4）：「下一步」接在玩家名稱右邊 12px 的同一列；名稱藏起來（引導中）時從左緣開始。
   *  同一列放不下（窄視窗，例如 600 px；G11 審查 7）：改放第二列、港口選單的右邊，不擠到「已連線」後面。 */
  const NEXT_MIN = 220;
  let whoObs = null;
  function placeNext() {
    const who = document.querySelector(".topbar .who");
    const r = who && who.offsetParent ? Math.round(who.getBoundingClientRect().right) : 0;
    const left = r ? r + 12 : 12;
    const grow = document.querySelector(".topbar .grow");
    let edge = innerWidth - 12;                         // 右邊那排按鈕的左緣
    for (let n = grow ? grow.nextElementSibling : null; n; n = n.nextElementSibling) {
      const b = n.getBoundingClientRect();
      if (b.width > 0) { edge = Math.round(b.left); break; }
    }
    const s = document.body.style;
    if (edge - 12 - left >= NEXT_MIN) {
      s.setProperty("--next-left", left + "px"); s.setProperty("--next-top", "10px");
      s.setProperty("--next-max", Math.min(520, edge - 12 - left) + "px");
    } else {
      const lb = document.querySelector(".logbook");
      const l2 = lb ? Math.round(lb.getBoundingClientRect().right) + 12 : 12;
      s.setProperty("--next-left", l2 + "px"); s.setProperty("--next-top", "58px");
      s.setProperty("--next-max", Math.max(NEXT_MIN, innerWidth - l2 - 12) + "px");
    }
  }
  function layoutTopLeft() {
    document.body.classList.add("harbor-top");
    const who = document.querySelector(".topbar .who"), place = placeNext;
    place();
    if (whoObs) whoObs.disconnect();
    whoObs = window.ResizeObserver && who ? new ResizeObserver(place) : null;
    if (whoObs) { whoObs.observe(who); whoObs.observe(document.body); }
  }

  /** 港口的下一步（client-ui §1.5 G3）。 */
  function lobbyNext() { return guided() ? "開船到<b>發光的島</b>" : "開船到島邊，挑一種玩法"; }

  APP.screens.lobby = {
    enter() {
      APP.world.flyTo("lobby", 2600, { sway: false, orbit: true });   // 可拖曳環視、滾輪縮放
      render();
      buildIsles(APP.store.rooms || []);
      APP.api.listRooms();
      APP.api.loadLearning();          // 看板上的到期題數與獎章數
      timer = setInterval(() => APP.api.listRooms(), 5000);
      // 每個在大廳的玩家一艘船，可以開船到島邊登島；靠近哪座島，那座島的看板才多一行說明（G4）
      APP.harbor.start({ obstacles, onNear: n => { nearName = n ? n.name : null; paintSigns(); } });
      if (APP.expPort) APP.expPort.attach();          // W5-1：回港卡只在港口顯示
    },
    exit() {
      if (APP.expPort) APP.expPort.detach();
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
      setBeacon(false);
      APP.harbor.lean(null);
      document.body.classList.remove("guided", "harbor-top");
      if (whoObs) { whoObs.disconnect(); whoObs = null; }
      nearName = null;
      APP.world.setViewShift(0);
    },
    onRooms() {
      buildIsles(APP.store.rooms || []);
      paintSigns();
      applyGuide();
    },
    onLearning() { paintSigns(); applyGuide(); },
    onHarbor(ev) { APP.harbor.onHarbor(ev); },
    onBoat(ev) { APP.harbor.onBoat(ev); },
    update() {},
  };
})();
