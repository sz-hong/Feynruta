/* 日影盤（client/web/js/explore/lab.js）的瀏覽器案例：SPEC-UI §7.1、SPEC-EXP-LAB §2–§3、SPEC-EXP-SYNC §4。
 * 用法：node lab_cases.js → stdout 一行 JSON {案例名: {ok, detail}}；由 client/tests/test_lab_web.py 逐案斷言。
 * 每個案例在全新頁面執行，時間用 Playwright 的假時鐘（page.clock）注入，不真的等待。 */
"use strict";
const path = require("path");

const HARNESS = "file://" + path.resolve(__dirname, "lab_harness.html");

// SPEC-PACK §1.2 範例活動的公開部分（solar.Lab.public_item 的形狀）
const ITEM = {
  item_id: "sa-p2-flagpole", prompt: "正午時，影子的尖端會在哪裡？",
  parameters: {
    poles: [{ pole_id: "std", label: "旗桿", height: 1, show_from: "predict" }],
    angles: [{ angle_id: "a15", deg: 15 }, { angle_id: "a30", deg: 30 }, { angle_id: "a45", deg: 45 },
             { angle_id: "a60", deg: 60 }, { angle_id: "a75", deg: 75 }],
    subject_pole: "std", morning: "a30", noon: "a60", path: ["a15", "a30", "a45", "a60"], on_tolerance: 0.05,
  },
  predict_choices: [{ choice_id: "inside", text: "晨線內" }, { choice_id: "on", text: "剛好在晨線上" }, { choice_id: "outside", text: "晨線外" }],
  evidence: { item_id: "sa-p2-ev", prompt: "挑兩次可以公平比較的觀察，再排出「原因 → 結果」。",
              observation_ids: ["std@a30", "std@a60", "tall@a30", "tall@a60"],
              cards: [{ card_id: "c_sun_higher", text: "太陽比較高" }, { card_id: "c_shadow_shorter", text: "影子比較短" },
                      { card_id: "c_pole_taller", text: "桿子比較高" }, { card_id: "c_shadow_longer", text: "影子比較長" }] },
};
const ITEM_REVEALED = JSON.parse(JSON.stringify(ITEM));
ITEM_REVEALED.parameters.poles.push({ pole_id: "tall", label: "高桿", height: 2, show_from: "revealed" });
const OBS = [{ obs_id: "std@a30", length: 1.73 }, { obs_id: "std@a60", length: 0.58 },
             { obs_id: "tall@a30", length: 3.46 }, { obs_id: "tall@a60", length: 1.15 }];
const sun = (o = {}) => ({ holder: null, value_id: "a30", rev: 0, idle_ms: null, noon_any: false, ...o });
const lab = (o = {}) => ({ lab_id: "L1", encounter_id: "z2-villager-1", path: "group_lab", phase: "predict",
  members: [{ user: "alice", status: "predicting", online: true }, { user: "乙", status: "locked", online: true }],
  controls: { sun: sun() }, predict_left_s: 30, shadows: [{ pole_id: "std", length: 1.73 }], ...o });
const priv = (o = {}) => ({ lab_id: "L1", attempt_id: "t1", stage: "predicting", item: ITEM, locked: null, result: null,
  assist: [], variant_left: 2, guide: null, ...o });

// W4 P1-A：evidence_cards（港史片段）的公開題目（evidence_cards.public_item）與 EXP_LAB.lab.view（shared/protocol.py LabView）
const ITEM_EC = { item_id: "hh-p1", prompt: "哪一件事先發生？",
  parameters: { cards: [{ card_id: "c1", title: "碼頭帳簿" }, { card_id: "c2", title: "燈塔日誌" }, { card_id: "c3", title: "無日期的信" }] },
  predict_choices: [{ choice_id: "first_c1", text: "帳簿先" }, { choice_id: "first_c2", text: "日誌先" }, { choice_id: "unknown", text: "看不出來" }],
  evidence: { item_id: "hh-p1-ev", prompt: "依時間先後排出卡片。", card_ids: ["c1", "c2", "c3"] } };
const VIEW_TITLES = { model: "evidence_cards", cards: [{ card_id: "c1", title: "碼頭帳簿", seen: false }, { card_id: "c2", title: "燈塔日誌", seen: false },
  { card_id: "c3", title: "無日期的信", seen: false }] };
const VIEW_OP = { model: "evidence_cards", cards: [{ card_id: "c1", title: "碼頭帳簿", seen: true, text: "帳簿記到 1890 年三月。", date: "1890-03-01", source: "港務檔案" },
  { card_id: "c2", title: "燈塔日誌", seen: false }, { card_id: "c3", title: "無日期的信", seen: false }], seen: ["c1"] };
const page_ = (o = {}) => ({ holder: "alice", value_id: "c1", rev: 3, idle_ms: 0, idle_limit_ms: 15000, ...o });
const labEC = (o = {}) => lab({ path: "solo_lab", members: [{ user: "alice", status: "working", online: true }], controls: { page: page_() }, shadows: undefined, ...o });

/** 頁面裡建一個控制器；sent 收集送出的訊息；回傳 handle。 */
async function setup(page, snap, extra = {}) {
  await page.evaluate(([s, x]) => {
    window.sent = [];
    if (x.help) { delete x.help; x.onHelp = () => { window.helped = (window.helped || 0) + 1; }; }   // 函式不能跨 evaluate 傳
    window.ctl = APP.expLab.create({
      root: document.getElementById("root"), me: "alice",
      send: (action, payload) => { window.sent.push({ action, payload }); return Promise.resolve(""); },
      reducedMotion: () => true, ...x,
    });
    window.ctl.update(s);
  }, [snap, extra]);
}
const key = (page, k, opts = {}) => page.evaluate(([k, o]) => {
  const ev = new KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true, ...o });
  return window.ctl.onKey(ev);
}, [k, opts]);
const text = page => page.evaluate(() => document.getElementById("root").textContent);
const live = page => page.evaluate(() => (document.querySelector("#root [aria-live]") || {}).textContent || "");
const sent = page => page.evaluate(() => window.sent);
const ID_RE = /^[A-Za-z0-9_-]{1,64}$/;

const CASES = {
  // ---------------------------------------------------------------- 播報格式（SPEC-UI §7.1 aria-live 表）
  async ann_problem(page) {
    const t = await page.evaluate(i => APP.expLab.logic.announceProblem(i), ITEM);
    return [t === "早晨，太陽高度 30 度。旗桿影長 1.73，晨線半徑 1.73。", t];
  },
  async ann_sun(page) {
    const r = await page.evaluate(([i, ir]) => [
      APP.expLab.logic.announceSun(i, "a45", false),
      APP.expLab.logic.announceSun(ir, "a45", true)], [ITEM, ITEM_REVEALED]);
    return [r[0] === "太陽高度 45 度。旗桿影長 1.00，在晨線內。" && r[1] === "太陽高度 45 度。旗桿影長 1.00，在晨線內。高桿影長 2.00。", r];
  },
  async ann_reveal(page) {
    const t = await page.evaluate(i => APP.expLab.logic.announceReveal(i, "outside", "wrong"), ITEM_REVEALED);
    return [t === "正午，太陽高度 60 度。旗桿影長 0.58，在晨線內。你的旗：晨線外，答錯。", t];
  },
  async ann_control(page) {
    const r = await page.evaluate(() => {
      const L = APP.expLab.logic;
      return [L.announceControl({ holder: "alice", noon_any: false }, "alice", false),
              L.announceControl({ holder: "乙", noon_any: false }, "alice", false),
              L.announceControl({ holder: null, noon_any: false }, "alice", true),
              L.announceControl({ holder: "乙", noon_any: true }, "alice", false)];
    });
    return [JSON.stringify(r) === JSON.stringify(["你在操作太陽", "乙在操作太陽", "現在可以接手", "可以直接看正午"]), r];
  },
  async relation_tolerance(page) {
    // SPEC-PACK §1.4：ε = on_tolerance × height = 0.05；R = 1/tan30°
    const r = await page.evaluate(i => {
      const R = 1 / Math.tan(Math.PI / 6);
      return [APP.expLab.logic.relation(i, R), APP.expLab.logic.relation(i, R + 0.049), APP.expLab.logic.relation(i, R - 0.06),
              APP.expLab.logic.relation(i, R + 0.06)];
    }, ITEM);
    return [JSON.stringify(r) === JSON.stringify(["在晨線上", "在晨線上", "在晨線內", "在晨線外"]), r];
  },
  async start_text(page) {
    const r = await page.evaluate(() => [APP.expLab.logic.startText({ initiator: "甲", open_in_ms: 12000 }, 0),
      APP.expLab.logic.startText({ initiator: "甲", open_in_ms: 12000 }, 2500),
      APP.expLab.logic.startText({ initiator: "甲", open_in_ms: 12000 }, 12000),
      APP.expLab.logic.startText({ initiator: "甲", open_in_ms: 0 }, 0)]);
    return [JSON.stringify(r) === JSON.stringify(["甲可以開始；12 秒後大家都能開始", "甲可以開始；10 秒後大家都能開始", "大家都能開始", "大家都能開始"]), r];
  },
  async predict_cue(page) {
    const r = await page.evaluate(() => [30, 25, 20, 10, 7, 5, 4, 1, 0].map(APP.expLab.logic.predictCue));
    return [JSON.stringify(r) === JSON.stringify([true, false, true, true, false, true, true, true, false]), r];
  },
  async action_id_format(page) {
    const ids = await page.evaluate(() => Array.from({ length: 500 }, () => APP.expLab.logic.newActionId()));
    return [ids.every(i => ID_RE.test(i)) && new Set(ids).size === 500, ids.slice(0, 3)];
  },

  // ---------------------------------------------------------------- 預測（P04、P05；SPEC-UI §7.1 按鍵表）
  async predict_tab_order(page) {
    await setup(page, { lab: lab(), priv: priv(), hp: 10, items: { charm: 1 } });
    await page.click("#root [data-choice=inside]");      // 放旗在選好旗位與信心前停用，不在 Tab 順序裡
    await page.click("#root [data-level='2']");
    const order = await page.evaluate(() => [...document.querySelectorAll("#root [data-tab]")]
      .filter(n => !n.disabled && n.tabIndex >= 0).map(n => n.dataset.tab));
    const want = ["flag", "level", "charm", "lock", "observe", "leave"];
    const dedup = order.filter((x, i) => x !== order[i - 1]);
    return [JSON.stringify(dedup) === JSON.stringify(want), order];
  },
  async predict_sends_lock(page) {
    await setup(page, { lab: lab(), priv: priv(), hp: 10, items: {} });
    await page.click("#root [data-choice=inside]");
    await page.click("#root [data-level='2']");
    await page.click("#root [data-tab=lock]");
    const s = await sent(page);
    const p = s[0] && s[0].payload;
    return [s.length === 1 && s[0].action === "EXP_LAB" && ID_RE.test(p.action_id) && p.lab_id === "L1" && p.action === "predict"
      && p.choice_id === "inside" && p.level === 2 && !("use_charm" in p) && Object.keys(p).length === 5, s];
  },
  async predict_arrow_keys_move_within_group(page) {
    await setup(page, { lab: lab(), priv: priv(), hp: 10, items: {} });
    await page.focus("#root [data-choice=inside]");
    await key(page, "ArrowDown");
    await key(page, "s");
    const sel = await page.evaluate(() => [...document.querySelectorAll("#root [data-choice]")].filter(n => n.getAttribute("aria-checked") === "true").map(n => n.dataset.choice));
    const focus = await page.evaluate(() => document.activeElement.dataset.choice);
    return [sel[0] === "outside" && focus === "outside", { sel, focus }];
  },
  async lock_needs_flag_and_level(page) {
    await setup(page, { lab: lab(), priv: priv(), hp: 10, items: {} });
    const dis = await page.evaluate(() => document.querySelector("#root [data-tab=lock]").disabled);
    return [dis === true, dis];
  },
  async solo_has_no_observe(page) {
    await setup(page, { lab: lab({ path: "solo_lab", members: [{ user: "alice", status: "predicting", online: true }], predict_left_s: undefined }),
      priv: priv(), hp: 10, items: {} });
    const n = await page.evaluate(() => document.querySelectorAll("#root [data-tab=observe]").length);
    return [n === 0, n];
  },
  async observe_sends(page) {
    await setup(page, { lab: lab(), priv: priv(), hp: 10, items: {} });
    await page.click("#root [data-tab=observe]");
    const s = await sent(page);
    return [s.length === 1 && s[0].payload.action === "observe" && Object.keys(s[0].payload).length === 3, s];
  },
  async locked_feedback(page) {
    await setup(page, { lab: lab({ members: [{ user: "alice", status: "locked", online: true }, { user: "乙", status: "predicting", online: true }] }),
      priv: priv({ stage: "locked", locked: { choice_id: "inside", level: 2, use_charm: false } }), hp: 10, items: {} });
    const t = await text(page);
    return [t.includes("已放旗") && t.includes("1/2"), t];
  },

  // ---------------------------------------------------------------- 成員列、隱私、XSS
  async member_bar_statuses(page) {
    await setup(page, { lab: lab({ members: [
      { user: "alice", status: "predicting", online: true }, { user: "乙", status: "locked", online: false },
      { user: "丙", status: "observing", online: true }, { user: "丁", status: "joined", online: true }] }), priv: priv(), hp: 10, items: {} });
    const rows = await page.evaluate(() => [...document.querySelectorAll("#root .lab-member")].map(n => n.textContent));
    return [rows.length === 4 && rows[1].includes("🚩 已放旗") && rows[1].includes("離線") && rows[2].includes("這輪先看"), rows];
  },
  async member_bar_ignores_private_fields(page) {
    const L = lab({ members: [{ user: "乙", status: "locked", online: true, choice_id: "CANARY-a7f3", level: 3, verdict: "CANARY-v" }] });
    await setup(page, { lab: L, priv: priv(), hp: 10, items: {} });
    const html = await page.evaluate(() => document.getElementById("root").innerHTML);
    return [!html.includes("CANARY"), html.length];
  },
  async xss_names_and_text_render_as_text(page) {
    const evil = "<script>window.__pwned=1</script><img src=x onerror=window.__pwned=2>";
    const it = JSON.parse(JSON.stringify(ITEM)); it.prompt = evil; it.predict_choices[0].text = evil;
    await setup(page, { lab: lab({ members: [{ user: evil, status: "locked", online: true }], controls: { sun: sun({ holder: evil }) } }),
      priv: priv({ item: it }), hp: 10, items: {} });
    const r = await page.evaluate(() => ({ pwned: window.__pwned, scripts: document.querySelectorAll("#root script, #root img").length,
      text: document.getElementById("root").textContent }));
    return [r.pwned === undefined && r.scripts === 0 && r.text.includes("<script>window.__pwned=1</script>"), r];
  },
  async revealed_members_all_working(page) {
    await setup(page, { lab: lab({ phase: "revealed", members: [{ user: "乙", status: "working", online: true }], observations: OBS,
      shadows: [{ pole_id: "std", length: 0.58 }, { pole_id: "tall", length: 1.15 }], controls: { sun: sun({ value_id: "a60", rev: 3 }) } }),
      priv: priv({ stage: "evidence", item: ITEM_REVEALED, result: { verdict: "ok", lights: 2, hp_loss: 0, line: null } }), hp: 10, items: {} });
    const rows = await page.evaluate(() => [...document.querySelectorAll("#root .lab-member")].map(n => n.textContent));
    return [rows.length === 1 && rows[0].includes("實驗中") && !/放旗|答對|答錯/.test(rows[0]), rows];
  },

  // ---------------------------------------------------------------- 操作：按鍵、250 ms 送一次、播報節流（SPEC-UI §7.1）
  async operate_debounced_move(page) {
    await setup(page, { lab: lab({ phase: "operate", members: [{ user: "alice", status: "locked", online: true }],
      controls: { sun: sun({ holder: "alice", idle_ms: 0 }) } }), priv: priv({ stage: "locked" }), hp: 10, items: {} });
    const liveBefore = await live(page);
    await key(page, "ArrowRight");
    await page.clock.runFor(100);
    await key(page, "d");
    const preview = await page.evaluate(() => document.querySelector("#root [data-tick][aria-current=true]").dataset.tick);
    await page.clock.runFor(200);
    const mid = (await sent(page)).length;
    const liveMid = await live(page);
    await page.clock.runFor(100);
    const s = await sent(page);
    const p = s[0] && s[0].payload;
    return [preview === "a60" && mid === 0 && liveMid === liveBefore && s.length === 1 && p.action === "move" && p.control_id === "sun"
      && p.value_id === "a60" && p.rev === 0 && ID_RE.test(p.action_id), { preview, mid, s, liveBefore, liveMid }];
  },
  async operate_non_holder_cannot_move(page) {
    await setup(page, { lab: lab({ phase: "operate", controls: { sun: sun({ holder: "乙", idle_ms: 0 }) } }),
      priv: priv({ stage: "locked" }), hp: 10, items: {} });
    await key(page, "ArrowRight");
    await page.clock.runFor(1000);
    const t = await text(page);
    return [(await sent(page)).length === 0 && t.includes("乙在操作太陽"), t];
  },
  async aria_live_only_confirmed_and_throttled(page) {
    const op = (v, rev) => ({ lab: lab({ phase: "operate", controls: { sun: sun({ holder: "乙", value_id: v, rev, idle_ms: 0 }) },
      shadows: [{ pole_id: "std", length: v === "a45" ? 1.0 : 1.73 }] }), priv: priv({ stage: "locked" }), hp: 10, items: {} });
    await setup(page, op("a30", 0));
    await page.clock.runFor(1000);
    await page.evaluate(s => window.ctl.update(s), op("a45", 1));
    const a = await live(page);
    await page.clock.runFor(100);
    await page.evaluate(s => window.ctl.update(s), op("a15", 2));
    const b = await live(page);
    await page.clock.runFor(450);
    const c = await live(page);
    return [a === "太陽高度 45 度。旗桿影長 1.00，在晨線內。" && b === a && c.startsWith("太陽高度 15 度"), { a, b, c }];
  },
  async take_button_local_countdown(page) {
    await setup(page, { lab: lab({ phase: "operate", controls: { sun: sun({ holder: "乙", idle_ms: 12000, rev: 1 }) } }),
      priv: priv({ stage: "locked" }), hp: 10, items: {} });
    const before = await page.evaluate(() => document.querySelector("#root [data-tab=take]").disabled);
    await page.clock.runFor(3100);
    const after = await page.evaluate(() => document.querySelector("#root [data-tab=take]").disabled);
    const l = await live(page);
    await page.click("#root [data-tab=take]");
    const s = await sent(page);
    return [before === true && after === false && l === "現在可以接手" && s[0].payload.action === "take" && s[0].payload.rev === 1
      && s[0].payload.control_id === "sun", { before, after, l, s }];
  },
  async take_button_uses_server_idle_limit(page) {      // SPEC-EXP-LAB §3.1（W2 補）：idle_limit_ms 取代寫死的 15 秒
    await setup(page, { lab: lab({ phase: "operate", controls: { sun: sun({ holder: "乙", idle_ms: 2000, idle_limit_ms: 5000, rev: 1 }) } }),
      priv: priv({ stage: "locked" }), hp: 10, items: {} });
    const dis = () => page.evaluate(() => document.querySelector("#root [data-tab=take]").disabled);
    const a = await dis();
    await page.clock.runFor(2600);
    const b = await dis();
    await page.clock.runFor(600);
    const c = await dis();
    const logic = await page.evaluate(() => [APP.expLab.logic.idleLeftMs({ idle_ms: 1000, idle_limit_ms: 4000 }, 0), APP.expLab.logic.idleLeftMs({ idle_ms: 1000 }, 0)]);
    return [a === true && b === true && c === false && logic[0] === 3000 && logic[1] === 14000, { a, b, c, logic }];
  },
  async yield_for_holder(page) {
    await setup(page, { lab: lab({ phase: "operate", controls: { sun: sun({ holder: "alice", idle_ms: 0 }) } }), priv: priv({ stage: "locked" }), hp: 10, items: {} });
    await page.click("#root [data-tab=yield]");
    const s = await sent(page);
    return [s.length === 1 && s[0].payload.action === "yield" && Object.keys(s[0].payload).length === 3, s];
  },
  async noon_any_stale_resends_once(page) {
    await setup(page, { lab: lab({ phase: "operate", controls: { sun: sun({ holder: "乙", idle_ms: 0, noon_any: true, rev: 9 }) } }),
      priv: priv({ stage: "locked" }), hp: 10, items: {} });
    await page.click("#root [data-tab=noon]");
    const first = (await sent(page))[0];
    await page.evaluate(f => window.ctl.onReply({ action: "EXP_LAB", ok: false, payload: { code: "STALE_REVISION", control_id: "sun", rev: 10 }, request: f.payload }), first);
    let s = await sent(page);
    const second = s[1];
    await page.evaluate(f => window.ctl.onReply({ action: "EXP_LAB", ok: false, payload: { code: "STALE_REVISION", control_id: "sun", rev: 11 }, request: f.payload }), second);
    s = await sent(page);
    return [first.payload.value_id === "a60" && first.payload.rev === 9 && s.length === 2 && second.payload.rev === 10
      && second.payload.action_id === first.payload.action_id && second.payload.value_id === "a60", s];
  },
  async stale_on_normal_move_no_resend_no_text(page) {
    await setup(page, { lab: lab({ phase: "operate", controls: { sun: sun({ holder: "alice", idle_ms: 0 }) } }), priv: priv({ stage: "locked" }), hp: 10, items: {} });
    await key(page, "ArrowRight");
    await page.clock.runFor(300);
    const f = (await sent(page))[0];
    await page.evaluate(f => window.ctl.onReply({ action: "EXP_LAB", ok: false, payload: { code: "STALE_REVISION", rev: 2 }, request: f.payload }), f);
    await page.clock.runFor(1000);
    const t = await text(page);
    return [(await sent(page)).length === 1 && !/錯誤|STALE/.test(t), t];
  },
  // ---------------------------------------------------------------- SPEC-EXP-SYNC §4.3／AC-SYNC-44：每人每秒 20 則的流量上限
  async rate_limited_move_clears_preview_silently(page) {
    await setup(page, { lab: lab({ phase: "operate", controls: { sun: sun({ holder: "alice", idle_ms: 0 }) } }), priv: priv({ stage: "locked" }), hp: 10, items: {} });
    await key(page, "ArrowRight");
    await page.clock.runFor(300);
    const f = (await sent(page))[0];
    const during = await page.evaluate(() => document.querySelector("#root [data-tick][aria-current=true]").dataset.tick);
    await page.evaluate(f => window.ctl.onReply({ action: "EXP_LAB", ok: false, payload: { code: "RATE_LIMITED" }, request: f.payload }), f);
    const after = await page.evaluate(() => document.querySelector("#root [data-tick][aria-current=true]").dataset.tick);
    await page.clock.runFor(3000);
    const n = (await sent(page)).length, toasts = await page.evaluate(() => document.querySelectorAll("#toasts .toast").length);
    return [during === "a45" && after === "a30" && n === 1 && toasts === 0, { during, after, n, toasts }];
  },
  async rate_limited_submit_retried_once_same_action_id(page) {
    await setup(page, { lab: lab({ phase: "revealed", observations: OBS }), priv: priv({ stage: "evidence", item: ITEM_REVEALED }), hp: 10, items: {} });
    for (const id of ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"]) await page.click(`#root [data-ev="${id}"]`);
    await page.click("#root [data-tab=submit]");
    const RL = f => page.evaluate(f => window.ctl.onReply({ action: "EXP_LAB", ok: false, payload: { code: "RATE_LIMITED" }, request: f.payload }), f);
    const first = (await sent(page))[0];
    await RL(first);
    await page.clock.runFor(700);
    const early = (await sent(page)).length;
    await page.clock.runFor(600);
    const s = await sent(page), second = s[1];
    const toastAfterFirst = await page.evaluate(() => document.querySelectorAll("#toasts .toast").length);
    if (second) await RL(second);
    await page.clock.runFor(3000);
    const n = (await sent(page)).length;
    const toast = await page.evaluate(() => [...document.querySelectorAll("#toasts .toast")].map(t => t.textContent).join("|"));
    const btn = await page.evaluate(() => { const b = document.querySelector("#root [data-tab=submit]"); return b && !b.disabled; });
    return [early === 1 && !!second && second.payload.action_id === first.payload.action_id
      && JSON.stringify(second.payload.choice_ids) === JSON.stringify(first.payload.choice_ids)
      && toastAfterFirst === 0 && n === 2 && /太快/.test(toast) && !/RATE|錯誤/.test(toast) && btn,
      { early, first: first.payload, second: second && second.payload, n, toast, toastAfterFirst, btn }];
  },
  async rate_limited_noon_retried_once(page) {
    await setup(page, { lab: lab({ phase: "operate", controls: { sun: sun({ holder: "乙", idle_ms: 0, noon_any: true, rev: 9 }) } }),
      priv: priv({ stage: "locked" }), hp: 10, items: {} });
    await page.click("#root [data-tab=noon]");
    const first = (await sent(page))[0];
    await page.evaluate(f => window.ctl.onReply({ action: "EXP_LAB", ok: false, payload: { code: "RATE_LIMITED" }, request: f.payload }), first);
    await page.clock.runFor(1300);
    const s = await sent(page);
    return [s.length === 2 && s[1].payload.action_id === first.payload.action_id && s[1].payload.value_id === "a60", s.map(x => x.payload)];
  },
  async rate_limited_hint_retried_once(page) {
    await setup(page, { lab: lab(), priv: priv(), hp: 10, items: { hint: 1 } });
    await page.click("#root [data-tab=hint]");
    const RL = () => page.evaluate(() => window.ctl.onReply({ action: "EXP_USE_ITEM", ok: false, payload: { code: "RATE_LIMITED" } }));
    await RL();
    await page.clock.runFor(1300);
    const n1 = (await sent(page)).filter(x => x.action === "EXP_USE_ITEM").length;
    await RL();
    await page.clock.runFor(3000);
    const n2 = (await sent(page)).filter(x => x.action === "EXP_USE_ITEM").length;
    const hintBtn = await page.evaluate(() => { const b = document.querySelector("#root [data-tab=hint]"); return b && !b.disabled; });
    return [n1 === 2 && n2 === 2 && hintBtn, { n1, n2, hintBtn }];
  },
  async held_arrow_stays_under_rate_cap(page) {     // 按住方向鍵（自動重複約 30 ms 一次）與連點都不會超過每秒 20 則
    await setup(page, { lab: lab({ phase: "operate", controls: { sun: sun({ holder: "alice", idle_ms: 0, value_id: "a15" }) } }), priv: priv({ stage: "locked" }), hp: 10, items: {} });
    const times = [];
    await page.evaluate(() => { const o = window.ctl; window.__t = []; const s = window.sent; s.push = function (x) { window.__t.push(Date.now()); return Array.prototype.push.call(this, x); }; });
    for (let i = 0; i < 100; i++) { await key(page, i % 2 ? "ArrowRight" : "ArrowLeft", { repeat: i > 0 }); await page.clock.runFor(30); }
    await page.clock.runFor(400);
    for (let i = 0; i < 12; i++) { await key(page, i % 2 ? "ArrowRight" : "ArrowLeft"); await page.clock.runFor(260); }
    await page.clock.runFor(400);
    const t = await page.evaluate(() => window.__t);
    let maxPerSec = 0;
    for (const a of t) maxPerSec = Math.max(maxPerSec, t.filter(b => b >= a && b < a + 1000).length);
    return [t.length >= 2 && maxPerSec <= 5 && maxPerSec < 20, { sends: t.length, maxPerSec }];
  },
  async dial_geometry(page) {
    await setup(page, { lab: lab({ phase: "operate", controls: { sun: sun({ holder: "alice", value_id: "a45", idle_ms: 0 }) },
      shadows: [{ pole_id: "std", length: 1.0 }] }), priv: priv({ stage: "locked" }), hp: 10, items: {} });
    const g = await page.evaluate(() => {
      const ring = document.querySelector("#root svg .lab-morning"), bar = document.querySelector("#root svg .lab-shadow[data-pole=std]");
      return { r: +ring.getAttribute("r"), len: +bar.dataset.length, scale: +document.querySelector("#root svg").dataset.scale };
    });
    // 晨線半徑＝早晨影長 1/tan30°；影長＝1/tan45°
    return [Math.abs(g.r / g.scale - 1.7320508) < 0.01 && Math.abs(g.len - 1.0) < 0.01, g];
  },

  // ---------------------------------------------------------------- 組隊與倒數（L04、多人 predict）
  async forming_start_button(page) {
    await setup(page, { lab: lab({ phase: "forming", members: [{ user: "甲", status: "joined", online: true }, { user: "alice", status: "joined", online: true }],
      start: { initiator: "甲", open_in_ms: 12000 }, predict_left_s: undefined }), priv: priv({ stage: "idle", item: null }), hp: 10, items: {} });
    const a = await page.evaluate(() => {
      const b = document.querySelector("#root [data-tab=start]");
      const why = document.getElementById(b.getAttribute("aria-describedby"));
      return { dis: b.disabled, why: why && why.textContent, primary: b.dataset.primary };
    });
    await page.clock.runFor(12000);
    const b = await page.evaluate(() => ({ dis: document.querySelector("#root [data-tab=start]").disabled, t: document.getElementById("root").textContent }));
    await page.click("#root [data-tab=start]");
    const s = await sent(page);
    return [a.dis && a.why.includes("甲可以開始；12 秒後大家都能開始") && a.primary === "1" && !b.dis && b.t.includes("大家都能開始")
      && s.length === 1 && s[0].payload.action === "start" && Object.keys(s[0].payload).length === 3, { a, b, s }];
  },
  async forming_initiator_can_start(page) {
    await setup(page, { lab: lab({ phase: "forming", members: [{ user: "alice", status: "joined", online: true }], start: null, predict_left_s: undefined }),
      priv: priv({ stage: "idle", item: null }), hp: 10, items: {} });
    const dis = await page.evaluate(() => document.querySelector("#root [data-tab=start]").disabled);
    return [dis === false, dis];
  },
  async predict_countdown_cues(page) {
    await setup(page, { lab: lab(), priv: priv(), hp: 10, items: {} });
    await page.clock.runFor(10050);
    const a = await live(page);
    await page.clock.runFor(15000);
    const b = await live(page);
    await page.clock.runFor(1000);
    const c = await live(page);
    return [a === "還有 20 秒" && b === "還有 5 秒" && c === "還有 4 秒", { a, b, c }];
  },

  // ---------------------------------------------------------------- Esc、Enter（SPEC-UI §7.1、G9）
  async esc_locked_confirms(page) {
    await setup(page, { lab: lab({ phase: "operate", controls: { sun: sun({ holder: "乙", idle_ms: 0 }) } }), priv: priv({ stage: "locked" }), hp: 10, items: {} });
    const handled = await key(page, "Escape");
    const m = await page.evaluate(() => document.getElementById("modal").textContent);
    const before = (await sent(page)).length;
    await page.click("#modal [data-primary]");
    const s = await sent(page);
    return [handled && m.includes("離開不會撤銷已放的旗") && before === 0 && s.length === 1 && s[0].payload.action === "leave", { m, s }];
  },
  async esc_predicting_leaves(page) {
    await setup(page, { lab: lab(), priv: priv(), hp: 10, items: {} });
    await key(page, "Escape");
    const s = await sent(page);
    return [s.length === 1 && s[0].payload.action === "leave", s];
  },
  async enter_without_focus_clicks_primary(page) {
    await setup(page, { lab: lab({ phase: "forming", members: [{ user: "alice", status: "joined", online: true }], start: null, predict_left_s: undefined }),
      priv: priv({ stage: "idle", item: null }), hp: 10, items: {} });
    await page.evaluate(() => document.activeElement && document.activeElement.blur());
    await key(page, "Enter");
    const s = await sent(page);
    return [s.length === 1 && s[0].payload.action === "start", s];
  },

  // ---------------------------------------------------------------- 揭曉、台詞、證據、示範、變式（P11、P15–P22、§2.4）
  async reveal_line_skippable(page) {
    await setup(page, { lab: lab({ phase: "revealed", observations: OBS, controls: { sun: sun({ value_id: "a60" }) } }),
      priv: priv({ stage: "evidence", item: ITEM_REVEALED, locked: { choice_id: "outside", level: 1, use_charm: false },
        result: { verdict: "wrong", lights: 0, hp_loss: 0, line: { template_id: "reveal_wrong", text: "咦，影子縮進晨線裡了。" } } }), hp: 10, items: {} });
    const t1 = await text(page);
    const l = await live(page);
    await key(page, "Escape");
    const t2 = await text(page);
    return [t1.includes("咦，影子縮進晨線裡了。") && t1.includes("答錯") && !t2.includes("咦，影子縮進晨線裡了。") && (await sent(page)).length === 0
      && l === "正午，太陽高度 60 度。旗桿影長 0.58，在晨線內。你的旗：晨線外，答錯。", { t1, t2, l }];
  },
  async evidence_submit(page) {
    await setup(page, { lab: lab({ phase: "revealed", observations: OBS }), priv: priv({ stage: "evidence", item: ITEM_REVEALED }), hp: 10, items: {} });
    for (const id of ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"]) await page.click(`#root [data-ev="${id}"]`);
    await page.click("#root [data-tab=submit]");
    const s = await sent(page);
    return [s.length === 1 && s[0].payload.action === "evidence" && s[0].payload.item_id === "sa-p2-ev"
      && JSON.stringify(s[0].payload.choice_ids) === JSON.stringify(["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"]), s];
  },
  async evidence_demo_mode(page) {
    await setup(page, { lab: lab({ phase: "revealed", observations: OBS }), priv: priv({ stage: "evidence", item: ITEM_REVEALED, assist: ["evidence_shown"],
      result: { verdict: "wrong", demo: { choice_ids: ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"], line: { template_id: "ev_ok", text: "同一根桿子、太陽變高，影子就變短。" } } } }), hp: 10, items: {} });
    const r = await page.evaluate(() => ({
      tabbable: [...document.querySelectorAll("#root [data-ev]")].filter(n => !n.disabled && n.tabIndex >= 0).map(n => n.dataset.ev),
      text: document.getElementById("root").textContent }));
    return [JSON.stringify(r.tabbable.sort()) === JSON.stringify(["c_shadow_shorter", "c_sun_higher", "std@a30", "std@a60"]) && r.text.includes("示範"), r];
  },
  async variant_transfer(page) {
    const v = { item_id: "sa-p2-bamboo", prompt: "哪一次最接近正午？", choices: [{ choice_id: "b_09", text: "0.9 公尺那次" }, { choice_id: "b_16", text: "1.6 公尺那次" }] };
    await setup(page, { lab: lab({ phase: "revealed", path: "solo_lab" }), priv: priv({ stage: "variant", item: v }), hp: 10, items: {} });
    await page.click("#root [data-variant=b_09]");
    await page.click("#root [data-tab=submit]");
    const s = await sent(page);
    return [s.length === 1 && s[0].payload.action === "transfer" && s[0].payload.item_id === "sa-p2-bamboo" && s[0].payload.choice_ids[0] === "b_09", s];
  },
  async retry_later_out_of_variants(page) {
    await setup(page, { lab: lab({ phase: "revealed", path: "solo_lab" }), priv: priv({ stage: "retry_later", variant_left: 0,
      result: { verdict: "wrong", correction: "同一根竹竿，影子越短表示太陽越高。", source: "課本 第 2 章" } }), hp: 10, items: {} });
    const t = await text(page);
    return [t.includes("換一座島再試") && t.includes("同一根竹竿") && t.includes("課本 第 2 章"), t];
  },

  // ---------------------------------------------------------------- Server 實際位置（lab.py private_of）：private.variant、private.demo、private.notices
  async variant_from_private_variant(page) {
    const v = { item_id: "sa-p2-bamboo", prompt: "哪一次最接近正午？", choices: [{ choice_id: "b_09", text: "0.9 公尺那次" }, { choice_id: "b_16", text: "1.6 公尺那次" }] };
    await setup(page, { lab: lab({ phase: "revealed", path: "solo_lab", observations: OBS }), priv: priv({ stage: "variant", item: ITEM_REVEALED, variant: v }), hp: 10, items: {} });
    const t = await text(page);
    await page.click("#root [data-variant=b_16]");
    await page.click("#root [data-tab=submit]");
    const s = await sent(page);
    return [t.includes("哪一次最接近正午？") && s.length === 1 && s[0].payload.action === "transfer" && s[0].payload.item_id === "sa-p2-bamboo"
      && s[0].payload.choice_ids[0] === "b_16", { t, s }];
  },
  async evidence_demo_from_private_demo(page) {
    await setup(page, { lab: lab({ phase: "revealed", observations: OBS }), priv: priv({ stage: "evidence", item: ITEM_REVEALED, assist: ["evidence_shown"],
      result: { verdict: "wrong" }, demo: { choice_ids: ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"], line: null, correction: "c", source: "s" } }), hp: 10, items: {} });
    const r = await page.evaluate(() => ({
      tabbable: [...document.querySelectorAll("#root [data-ev]")].filter(n => !n.disabled).map(n => n.dataset.ev).sort(),
      text: document.getElementById("root").textContent }));
    return [JSON.stringify(r.tabbable) === JSON.stringify(["c_shadow_shorter", "c_sun_higher", "std@a30", "std@a60"]) && r.text.includes("示範"), r];
  },
  async p30_notices_from_server(page) {
    await setup(page, { lab: lab({ path: "solo_lab", phase: "revealed", continues: "t1", observations: OBS, members: [{ user: "alice", status: "working", online: true }] }),
      priv: priv({ stage: "evidence", item: ITEM_REVEALED, result: { verdict: "ok", lights: 2 }, notices: ["伺服器提示<b>甲</b>"] }), hp: 5, items: {} });
    const r = await page.evaluate(() => ({ text: document.getElementById("root").textContent, b: [...document.querySelectorAll("#root b")].filter(n => n.textContent === "甲").length }));
    return [r.text.includes("伺服器提示<b>甲</b>") && r.b === 0 && !r.text.includes("你的燈火已記下"), r];
  },

  // ---------------------------------------------------------------- 探針（SPEC-EXP-LAB §2.4 探針、探針文字版入口；SPEC-PACK §1.10）
  // ---------------------------------------------------------------- 資訊層次（SPEC-UI §7.1「盤面的資訊層次」，#72 驗收回饋）
  async layers_one_question_at_a_time(page) {
    const probe = { item_id: "pr1", prompt: "船桅的新題目？", choices: [{ choice_id: "m_a", text: "變短" }, { choice_id: "m_b", text: "變長" }] };
    const result = { verdict: "wrong", lights: -1, hp_loss: 1, line: { template_id: "t1", text: "換成竹竿你也看得出來！" } };
    const choice = ITEM.predict_choices[0];
    await setup(page, { lab: lab({ phase: "revealed", path: "solo_lab", members: [{ user: "alice", status: "working", online: true }] }),
      priv: priv({ stage: "done", item: ITEM_REVEALED, locked: { choice_id: choice.choice_id, level: 2 }, result, probe }), hp: 9, items: {} });
    const see = () => page.evaluate(() => ({ text: document.getElementById("root").textContent, prompts: document.querySelectorAll("#root .lab-prompt").length,
      context: document.querySelectorAll("#root .lab-context").length, members: document.querySelectorAll("#root .lab-member").length,
      verdict: (document.querySelector("#root .lab-verdict") || {}).className || "", vt: (document.querySelector("#root .lab-verdict") || {}).textContent || "",
      labels: [...document.querySelectorAll("#root .lab-step")].map(n => n.textContent) }));
    const a = await see();
    await page.click("#root [data-tab=probe]");
    const b = await see();
    const okA = a.prompts === 0 && a.context === 1 && a.members === 0 && a.verdict.includes("wrong") && a.vt.includes("✕") && a.text.includes("委託完成");
    const okB = b.prompts === 1 && b.context === 0 && b.text.includes("船桅的新題目") && !b.text.includes(ITEM_REVEALED.prompt) && !b.text.includes("答錯，")
      && !b.vt && !b.text.includes("竹竿") && !b.text.includes("委託完成") && b.text.includes("不計分") && b.labels.join("|") === "你的答案|你有多確定？";
    return [okA && okB, { a, b }];
  },
  async probe_offer_on_feedback_card(page) {
    const probe = { item_id: "sa-p2-probe-mast", prompt: "<i>桅杆</i>的影子正午在哪？", choices: [{ choice_id: "m_a", text: "變短" }, { choice_id: "m_b", text: "變長" }] };
    await setup(page, { lab: lab({ phase: "revealed", path: "solo_lab" }), priv: priv({ stage: "done", item: ITEM_REVEALED, probe }), hp: 10, items: { charm: 2 } });
    const a = await page.evaluate(() => ({ text: document.getElementById("root").textContent, probeBtn: !!document.querySelector("#root [data-tab=probe]"),
      choices: document.querySelectorAll("#root [data-probe]").length }));
    await page.click("#root [data-tab=probe]");
    const b = await page.evaluate(() => ({ text: document.getElementById("root").textContent, i: document.querySelectorAll("#root i").length,
      choices: [...document.querySelectorAll("#root [data-probe]")].map(n => n.dataset.probe), charm: !!document.querySelector("#root [data-tab=charm]"),
      submitDisabled: document.querySelector("#root [data-tab=probe_submit]").disabled }));
    await page.click("#root [data-probe=m_b]");
    const c = await page.evaluate(() => document.querySelector("#root [data-tab=probe_submit]").disabled);
    await page.click("#root [data-level='2']");
    await page.click("#root [data-tab=probe_submit]");
    const s = await sent(page);
    await page.evaluate(() => {
      const req = window.sent[0].payload;
      window.ctl.onReply({ action: "EXP_LAB", ok: true, request: req, payload: { result: { probe: { verdict: "wrong", correction: "太陽越高，影子越短。", source: "課本 第 2 章" } } } });
    });
    await page.evaluate(pv => window.ctl.update(pv), { lab: { lab_id: "L1", encounter_id: "z2-villager-1", path: "solo_lab", phase: "revealed", members: [{ user: "alice", status: "working", online: true }], controls: {} },
      priv: { lab_id: "L1", stage: "done", item: null, result: null, assist: [], variant_left: 2 }, hp: 10, items: { charm: 2 } });
    const d = await text(page);
    const okKeys = s.length === 1 && s[0].payload.action === "predict" && s[0].payload.choice_id === "m_b" && s[0].payload.level === 2
      && JSON.stringify(Object.keys(s[0].payload).sort()) === JSON.stringify(["action", "action_id", "choice_id", "lab_id", "level"]);
    return [a.probeBtn && a.choices === 0 && a.text.includes("換個情境試試") && b.text.includes("<i>桅杆</i>") && b.i === 0
      && JSON.stringify(b.choices) === JSON.stringify(["m_a", "m_b"]) && !b.charm && b.submitDisabled && c === true && okKeys
      && d.includes("太陽越高，影子越短。") && d.includes("課本 第 2 章") && d.includes("不計分") && !d.includes("換個情境試試"), { a, b, c, s, d }];
  },
  async probe_opened_directly_from_text_route(page) {
    const probe = { item_id: "sa-p2-probe-mast", prompt: "桅杆", choices: [{ choice_id: "m_a", text: "變短" }, { choice_id: "m_b", text: "變長" }] };
    await setup(page, { lab: lab({ phase: "revealed", path: "solo_lab", members: [{ user: "alice", status: "working", online: true }] }),
      priv: priv({ stage: "done", item: ITEM_REVEALED, probe }), hp: 10, items: {} }, { probe: true });
    const r = await page.evaluate(() => ({ choices: document.querySelectorAll("#root [data-probe]").length, live: null }));
    await page.click("#root [data-tab=leave]");
    const s = await sent(page);
    return [r.choices === 2 && s.length === 1 && s[0].payload.action === "leave", { r, s }];
  },
  async probe_not_offered_without_private_probe(page) {
    await setup(page, { lab: lab({ phase: "revealed", path: "solo_lab" }), priv: priv({ stage: "done", item: ITEM_REVEALED }), hp: 10, items: {} }, { probe: true });
    const t = await text(page);
    return [!t.includes("換個情境試試") && !t.includes("不計分") && t.includes("委託完成"), t];
  },

  // ---------------------------------------------------------------- 離組續做（P24、P30、§2.5）
  async continuation_p24_text(page) {
    await setup(page, { lab: lab({ path: "solo_lab", phase: "operate", continues: "t1", members: [{ user: "alice", status: "locked", online: true }],
      controls: { sun: sun({ holder: "alice", idle_ms: 0 }) } }), priv: priv({ stage: "locked", locked: { choice_id: "inside", level: 2, use_charm: false } }), hp: 10, items: {} });
    const t = await text(page);
    return [t.includes("原組還沒揭曉，你可以自己轉到正午看結果") && !(await page.$("#root [data-tab=lock]")), t];
  },
  async p30_leave_button(page) {
    const snap = hp => ({ lab: lab({ path: "solo_lab", phase: "revealed", continues: "t1", observations: OBS, members: [{ user: "alice", status: "working", online: true }] }),
      priv: priv({ stage: "evidence", item: ITEM_REVEALED, result: { verdict: "ok", lights: 2, hp_loss: 0, line: null } }), hp, items: {} });
    await setup(page, snap(5));
    const a = await page.evaluate(() => {
      const all = [...document.querySelectorAll("#root button, #root [tabindex]")].filter(n => !n.disabled && n.tabIndex >= 0);
      const last = all[all.length - 1];
      return { last: last.textContent, primary: last.dataset.primary, text: document.getElementById("root").textContent,
               primaries: document.querySelectorAll("#root [data-primary]").length };
    });
    await page.evaluate(s => window.ctl.update(s), snap(0));
    const b = await page.evaluate(() => ({ text: document.getElementById("root").textContent }));
    await page.click("#root [data-tab=finish]");
    const s = await sent(page);
    return [a.last === "離開，繼續探索" && a.primary === "1" && a.primaries === 1
      && a.text.includes("你的燈火已記下，隊友還能預測時，島上進度會稍後更新。") && a.text.includes("證據進度會保留")
      && b.text.includes("體力耗盡：離開這位村民時會回到區域入口並回滿體力") && b.text.includes("回到入口，繼續探索")
      && s.length === 1 && s[0].payload.action === "leave", { a, b, s }];
  },
  // ---------------------------------------------------------------- W4 P1-A（protocol §3 EAI P1-A、SPEC-UI §7.1）
  async w4_role_yield_only_when_offered(page) {          // role_yield 只在 Server 的 lab 有 role_set_id、我有角色且握有控制項時出現
    const snap = o => ({ lab: lab({ phase: "operate", controls: { sun: sun({ holder: "alice", idle_ms: 0 }) }, ...o }), priv: priv({ stage: "locked" }), hp: 10, items: {} });
    await setup(page, snap({}));
    const off = await page.evaluate(() => !!document.querySelector("#root [data-tab=role_yield]"));
    await page.evaluate(s => window.ctl.update(s), snap({ role_set_id: "rs1",
      members: [{ user: "alice", status: "locked", online: true, role: "reader" }, { user: "乙", status: "locked", online: true, role: "organizer" }] }));
    const on = await page.evaluate(() => (document.querySelector("#root [data-tab=role_yield]") || {}).textContent || null);
    await page.click("#root [data-tab=role_yield]");
    const s = await sent(page);
    const p = s[0] && s[0].payload;
    return [!off && on === "讓出角色" && s.length === 1 && p.action === "role_yield" && JSON.stringify(Object.keys(p).sort()) === JSON.stringify(["action", "action_id", "lab_id"]),
      { off, on, s }];
  },
  async w4_evidence_cards_predict_shows_titles_only(page) {
    await setup(page, { lab: labEC({ phase: "predict", controls: { page: page_({ holder: null }) }, view: VIEW_TITLES }), priv: priv({ item: ITEM_EC }), hp: 10, items: {} });
    const r = await page.evaluate(() => ({ text: document.getElementById("root").textContent, flags: document.querySelectorAll("#root [data-choice]").length,
      cards: [...document.querySelectorAll("#root [data-card]")].map(n => n.dataset.card), dial: !!document.querySelector("#root .lab-dial") }));
    return [r.flags === 3 && JSON.stringify(r.cards) === JSON.stringify(["c1", "c2", "c3"]) && r.text.includes("燈塔日誌") && !r.dial && !r.text.includes("實驗準備中"), r];
  },
  async w4_evidence_cards_operate_flip_keyboard(page) {
    await setup(page, { lab: labEC({ phase: "operate", view: VIEW_OP }), priv: priv({ stage: "locked", item: ITEM_EC, locked: { choice_id: "first_c1", level: 2 } }), hp: 10, items: {} });
    const a = await page.evaluate(() => ({ cur: (document.querySelector("#root .lab-card.current") || {}).textContent || "",
      seen: [...document.querySelectorAll("#root [data-card][data-seen='1']")].map(n => n.dataset.card) }));
    const handled = await key(page, "ArrowRight");
    await page.clock.runFor(600);                       // aria-live 最快每 500 ms 一則
    const s = await sent(page);
    const lv = await live(page);
    // 換成別人在翻：方向鍵不送
    await page.evaluate(s => window.ctl.update(s), { lab: labEC({ phase: "operate", view: VIEW_OP, controls: { page: page_({ holder: "乙", rev: 4 }) },
      members: [{ user: "alice", status: "working", online: true }, { user: "乙", status: "working", online: true }] }) });
    await key(page, "ArrowRight");
    await page.clock.runFor(400);
    const s2 = await sent(page);
    const m = s[0] && s[0].payload;
    return [handled && a.cur.includes("帳簿記到 1890 年三月。") && a.cur.includes("1890-03-01") && a.cur.includes("港務檔案")
      && JSON.stringify(a.seen) === JSON.stringify(["c1"]) && s.length === 1 && m.action === "move" && m.control_id === "page" && m.value_id === "c2" && m.rev === 3
      && /第 2 張/.test(lv) && s2.length === 1, { a, s, s2, lv }];
  },
  async w4_unknown_view_model_falls_back(page) {        // 不認得的 renderer：不畫、不丟例外，指回文字入口
    await setup(page, { lab: labEC({ phase: "operate", view: { model: "tide_table" }, controls: { mark: { holder: "alice", value_id: "m1", rev: 0, idle_ms: 0 } } }),
      priv: priv({ stage: "locked", item: { item_id: "x1", prompt: "潮汐？", parameters: { rows: [] } } }), hp: 10, items: {} });
    const r = await page.evaluate(() => ({ text: document.getElementById("root").textContent, leave: !!document.querySelector("#root [data-tab=leave]") }));
    return [r.leave && r.text.includes("用自己的話講") && !r.text.includes("太陽"), r];
  },
  async w4_evidence_cards_sequence_submit(page) {
    const revealed = { ...VIEW_OP, cards: VIEW_OP.cards.map(c => ({ ...c, seen: true, text: c.text || "內容", date: c.date || null, source: c.source || "港務檔案" })) };
    await setup(page, { lab: labEC({ phase: "revealed", view: revealed }), priv: priv({ stage: "evidence", item: ITEM_EC, locked: { choice_id: "first_c1", level: 2 },
      result: { verdict: "ok", lights: 1, hp_loss: 0, line: null } }), hp: 10, items: {} });
    const dis0 = await page.evaluate(() => document.querySelector("#root [data-tab=submit]").disabled);
    await page.click("#root [data-ev=c2]");
    await page.click("#root [data-ev=c1]");
    const marks = await page.$$eval("#root [data-ev]", ns => ns.map(n => n.textContent));
    await page.click("#root [data-tab=submit]");
    const s = await sent(page);
    return [dis0 && s.length === 1 && s[0].payload.action === "evidence" && s[0].payload.item_id === "hh-p1-ev"
      && JSON.stringify(s[0].payload.choice_ids) === JSON.stringify(["c2", "c1"]) && /^①/.test(marks[1]) && /^②/.test(marks[0]), { s, marks }];
  },
  async w4_evidence_help_button_pm_text(page) {          // w4-rulings §3：「看示範，這次會記為受助」，不另外確認
    await setup(page, { lab: lab({ path: "solo_lab", phase: "revealed", observations: OBS, members: [{ user: "alice", status: "working", online: true }] }),
      priv: priv({ stage: "evidence", item: ITEM_REVEALED, result: { verdict: "ok", lights: 1, hp_loss: 0, line: null } }), hp: 10, items: {} },
      { help: true });
    const b = await page.evaluate(() => (document.querySelector("#root [data-tab=guidehelp]") || {}).textContent || null);
    await page.click("#root [data-tab=guidehelp]");
    const r = await page.evaluate(() => ({ helped: window.helped, modal: !!document.querySelector(".modal.open, [role=dialog]"), sent: window.sent.length }));
    // 已有示範時不再出現
    await page.evaluate(s => window.ctl.update(s), { priv: { lab_id: "L1", attempt_id: "t1", stage: "evidence", item: ITEM_REVEALED, locked: null, assist: ["apprentice"],
      result: { verdict: "ok", lights: 1, hp_loss: 0, line: null }, demo: { choice_ids: ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"] } } });
    const after = await page.evaluate(() => !!document.querySelector("#root [data-tab=guidehelp]"));
    return [b === "看示範，這次會記為受助" && r.helped === 1 && !r.modal && r.sent === 0 && !after, { b, r, after }];
  },
  async w4_no_help_button_without_hook(page) {
    await setup(page, { lab: lab({ path: "solo_lab", phase: "revealed", observations: OBS, members: [{ user: "alice", status: "working", online: true }] }),
      priv: priv({ stage: "evidence", item: ITEM_REVEALED, result: { verdict: "ok", lights: 1, hp_loss: 0, line: null } }), hp: 10, items: {} });
    const b = await page.evaluate(() => !!document.querySelector("#root [data-tab=guidehelp]"));
    return [!b, { b }];
  },
  // ---------------------------------------------------------------- 草稿（protocol §3 EAI P1-A，aa5a347；w4-rulings §3 PM-4）、虛構練習（PM-3）
  async w4_notice_on_entry_cards_and_review(page) {
    const N = { label: "虛構練習", text: "虛構港史練習資料，不作史實引用" };
    const item = { ...ITEM_EC, notice: N };
    await setup(page, { lab: labEC({ phase: "predict", controls: { page: page_({ holder: null }) }, view: { ...VIEW_TITLES, notice: N } }), priv: priv({ item }), hp: 10, items: {} });
    const grab = () => page.evaluate(() => ({ n: (document.querySelector("#root .lab-notice") || {}).textContent || "",
      cardTags: [...document.querySelectorAll("#root .lab-card .lab-fiction")].length }));
    const entry = await grab();
    await page.evaluate(([s]) => window.ctl.update(s), [{ lab: labEC({ phase: "operate", view: { ...VIEW_OP, notice: N } }), priv: priv({ stage: "locked", item, locked: { choice_id: "first_c1", level: 2 } }) }]);
    const op = await grab();
    await page.evaluate(([s]) => window.ctl.update(s), [{ lab: labEC({ phase: "revealed", view: { ...VIEW_OP, notice: N } }),
      priv: priv({ stage: "done", item, locked: { choice_id: "first_c1", level: 2 }, result: { verdict: "ok", lights: 1, hp_loss: 0, line: null } }) }]);
    const review = await grab();
    // 只有 item 帶 notice（沒有 view）的日影盤也標
    await page.evaluate(([s]) => window.ctl.update(s), [{ lab: lab(), priv: priv({ item: { ...ITEM, notice: N } }) }]);
    const solar = await grab();
    const ok = [entry, op, review, solar].every(x => x.n.includes("虛構練習") && x.n.includes("不作史實引用")) && entry.cardTags === 3 && op.cardTags === 3;
    return [ok, { entry, op, review, solar }];
  },
  async w4_no_notice_without_field(page) {
    await setup(page, { lab: labEC({ phase: "predict", controls: { page: page_({ holder: null }) }, view: VIEW_TITLES }), priv: priv({ item: ITEM_EC }), hp: 10, items: {} });
    const t = await text(page);
    return [!t.includes("虛構練習"), { t: t.slice(0, 120) }];
  },
  async w4_draft_local_until_sent_then_marker_only(page) {
    const mem = (o = {}) => [{ user: "alice", status: "working", online: true, role: "reader", ...o }, { user: "乙", status: "working", online: true, role: "organizer", has_draft: true }];
    const revealed = { ...VIEW_OP, cards: VIEW_OP.cards.map(c => ({ ...c, seen: true })) };
    const snap = (o = {}, labO = {}) => ({ lab: labEC({ path: "group_lab", phase: "revealed", role_set_id: "rs1", members: mem(o), view: revealed, ...labO }),
      priv: priv({ stage: "evidence", item: ITEM_EC, locked: { choice_id: "first_c1", level: 2 }, result: { verdict: "ok", lights: 1, hp_loss: 0, line: null } }), hp: 10, items: {} });
    await setup(page, snap());
    const a = await page.evaluate(() => ({ box: !!document.querySelector("#root textarea[data-tab=draft]"),
      send: document.querySelector("#root [data-tab=draftsend]").disabled, marker: document.getElementById("root").textContent.includes("乙・📝 有草稿") || /乙[^]*有草稿/.test(document.querySelector("#root .lab-members").textContent),
      expand: !!document.querySelector("#root [data-tab=draftview]") }));
    await page.fill("#root textarea[data-tab=draft]", "  帳簿有日期，信沒有  ");
    await page.evaluate(() => window.ctl.update({}));                      // 重畫不能丟掉還沒送的字
    const kept = await page.evaluate(() => document.querySelector("#root textarea[data-tab=draft]").value);
    const sentBefore = (await sent(page)).length;
    await page.click("#root [data-tab=draftsend]");
    const s = await sent(page);
    const d = s[s.length - 1] && s[s.length - 1].payload;
    // 作者本人收到 RESULT.private.draft；之後只顯示自己的草稿，不再有輸入框
    await page.evaluate(d => window.ctl.onReply({ action: "EXP_LAB", ok: true, request: d, payload: { private: { draft: { author: "alice", role: "reader", text: "帳簿有日期，信沒有" } } } }), d);
    await page.evaluate(s => window.ctl.update(s), snap({ has_draft: true }));
    const b = await page.evaluate(() => ({ box: !!document.querySelector("#root textarea[data-tab=draft]"), mine: document.getElementById("root").textContent.includes("你的草稿：帳簿有日期，信沒有") }));
    return [a.box && a.send && a.marker && !a.expand && kept === "  帳簿有日期，信沒有  " && sentBefore === 0 && d.action === "draft" && d.text === "帳簿有日期，信沒有"
      && JSON.stringify(Object.keys(d).sort()) === JSON.stringify(["action", "action_id", "lab_id", "text"]) && !b.box && b.mine, { a, kept, d, b }];
  },
  async w4_draft_expand_only_after_submit_and_joint_reveal(page) {   // PM-4：作者已送出＋原組共同揭曉＋我已送出這一步，才有「展開」
    const mem = mine => [{ user: "alice", status: "working", online: true, role: "reader", has_draft: mine }, { user: "乙", status: "working", online: true, role: "organizer", has_draft: true },
      { user: "丙", status: "working", online: true, role: "organizer", has_draft: false }];
    const revealed = { ...VIEW_OP, cards: VIEW_OP.cards.map(c => ({ ...c, seen: true })) };
    const snap = (mine, labO = {}, stage = "evidence") => ({ lab: labEC({ path: "group_lab", phase: "revealed", role_set_id: "rs1", members: mem(mine), view: revealed, ...labO }),
      priv: priv({ stage, item: ITEM_EC, locked: { choice_id: "first_c1", level: 2 }, result: { verdict: "ok", lights: 1, hp_loss: 0, line: null } }), hp: 10, items: {} });
    const btns = () => page.evaluate(() => [...document.querySelectorAll("#root [data-tab=draftview]")].map(n => [n.dataset.user, n.disabled]));
    await setup(page, snap(false));
    const notMine = await btns();                                          // 我還沒送出
    await page.evaluate(s => window.ctl.update(s), snap(true, { continues: "t1" }));
    const early = await btns();                                            // 個人提前揭曉（continues）不算共同揭曉
    await page.evaluate(s => window.ctl.update(s), snap(true));
    const ready = await btns();
    await page.click("#root [data-tab=draftview][data-user='乙']");
    const s = await sent(page);
    const req = s[s.length - 1].payload;
    // 錯誤的作者（defence in depth）與 WRONG_STEP 都不顯示任何內容
    await page.evaluate(r => window.ctl.onReply({ action: "EXP_LAB", ok: true, request: r, payload: { private: { draft: { author: "丙", role: "organizer", text: "LEAK-丙" } } } }), req);
    await page.evaluate(r => window.ctl.onReply({ action: "EXP_LAB", ok: false, request: r, payload: { code: "WRONG_STEP" } }), req);
    const none = await text(page);
    await page.evaluate(r => window.ctl.onReply({ action: "EXP_LAB", ok: true, request: r, payload: { private: { draft: { author: "乙", role: "organizer", text: "<b>日期先後</b>" } } } }), req);
    const shown = await page.evaluate(() => ({ t: document.getElementById("root").textContent, b: !!document.querySelector("#root .lab-draft b") }));
    // 推播裡夾帶的草稿永遠不畫
    await page.evaluate(s => window.ctl.update({ ...s, priv: { ...s.priv, draft: { author: "丙", role: "organizer", text: "LEAK-push" } } }), snap(true));
    const push = await text(page);
    return [notMine.length === 0 && early.length === 0 && JSON.stringify(ready) === JSON.stringify([["乙", false]]) && req.action === "draft_view" && req.user === "乙"
      && !none.includes("LEAK") && shown.t.includes("乙的草稿：<b>日期先後</b>") && !shown.b && !push.includes("LEAK-push"), { notMine, early, ready, req, shown: shown.t.slice(0, 300) }];
  },
  async w4b_continue_solo_only_when_private_flag(page) {          // I-14：private.can_continue_solo === true 才有「離組續做」
    const snap = flag => ({ lab: lab({ phase: "predict" }), priv: priv({ stage: "locked", locked: { choice_id: "inside", level: 2 }, ...(flag === undefined ? {} : { can_continue_solo: flag }) }), hp: 10, items: {} });
    await setup(page, snap(undefined));
    const none = await page.evaluate(() => !!document.querySelector("#root [data-tab=continue_solo]"));
    await page.evaluate(s => window.ctl.update(s), snap(false));
    const off = await page.evaluate(() => !!document.querySelector("#root [data-tab=continue_solo]"));
    await page.evaluate(s => window.ctl.update(s), snap(true));
    const on = await page.evaluate(() => (document.querySelector("#root [data-tab=continue_solo]") || {}).textContent || null);
    await page.click("#root [data-tab=continue_solo]");
    const s = await sent(page);
    const p = s[0] && s[0].payload;
    return [!none && !off && on === "離組續做" && s.length === 1 && p.action === "continue_solo"
      && JSON.stringify(Object.keys(p).sort()) === JSON.stringify(["action", "action_id", "lab_id"]), { none, off, on, s }];
  },
  async destroy_cleans_timers(page) {
    await setup(page, { lab: lab({ phase: "operate", controls: { sun: sun({ holder: "alice", idle_ms: 0 }) } }), priv: priv({ stage: "locked" }), hp: 10, items: {} });
    await key(page, "ArrowRight");
    await page.evaluate(() => window.ctl.destroy());
    await page.clock.runFor(1000);
    const r = await page.evaluate(() => ({ n: window.sent.length, html: document.getElementById("root").innerHTML }));
    return [r.n === 0 && r.html === "", r];
  },
};

require("./clocked").run(CASES, { prepare: page => page.goto(HARNESS) });   // 假時鐘在載入前裝好並暫停
