/* 探險畫面接上日影盤（client/web/js/screens/explore.js ＋ mock_explore.js 的 &preset=lab）：SPEC-UI §7、§7.1；SPEC-JOURNEY §1。
 * 用法：node explore_lab_cases.js REPO → stdout 一行 JSON {案例名: {ok, detail, ms}}；由 client/tests/test_lab_web.py 逐案斷言。
 * 時間全部走暫停的假時鐘（clocked.js）：等待是「條件成立為止」，不等牆上時間；ONLY=案例名 只跑一案。 */
"use strict";
const path = require("path");

const REPO = process.argv[2];
const URL = (preset, extra = "") => "file://" + path.join(REPO, "client/web/index.html") + "?mock&user=alice&mode=explore" + (preset ? "&preset=" + preset : "") + extra;

async function island(page, preset = "lab", extra = "") {
  await page.goto(URL(preset, extra), { timeout: 30000 });
  await page.waitForFunction(() => { const d = APP.screens.explore && APP.screens.explore.debug(); return d && d.world && d.isle && !d.cutscene; }, null, { timeout: 15000 });
  await page.evaluate(() => { document.querySelectorAll(".bubble").forEach(n => n.remove()); });
}
const labVillager = page => page.evaluate(() => APP.screens.explore.debug().world.encounters.find(e => e.lab).encounter_id);
async function approach(page, id) {
  await page.evaluate(id => APP.screens.explore.debugWarp(id), id);
  await page.waitForFunction(id => APP.screens.explore.debug().near === id, id, { timeout: 5000 });
  await page.keyboard.press("Enter");
}
const me = page => page.evaluate(() => APP.screens.explore.debug().me);
const sends = async page => page.evaluate(() => window.__sent || []);
async function spy(page) {
  await page.evaluate(() => {
    window.__sent = [];
    const orig = APP.api.send;
    APP.api.send = (a, p) => { window.__sent.push({ action: a, payload: p }); return orig(a, p); };
  });
}

// ---------------------------------------------------------------- W4 P1-A（protocol §3 EAI P1-A；SPEC-EXP-AI §3.4、§5；AC-EAI-08）
const DIRECTOR = { suggestion_id: "s1", intent: "counterexample", reason_key: "director.sure_wrong",
  text: "<img src=x onerror=window.__xss=1>去找能驗證它的反例", option_id: null, point_id: null };
const GUIDE = (mode, text) => ({ turn_id: 1, mode, memory: [], line: text ? { intent_id: "greet", template_id: "g1", text, source: "template" } : null });
const inject = (page, type, payload) => page.evaluate(([t, p]) => APP.screens.explore.onExp({ type: t, payload: p }), [type, payload]);
const idleSends = async page => (await sends(page)).filter(s => s.action === "EXP_IDLE").length;
async function nudge(page) {                 // 一次移動＝互動，閒置計時歸零（之後的 fastForward 才是精確的閒置秒數）
  await page.keyboard.down("w"); await page.clock.runFor(100); await page.keyboard.up("w"); await page.clock.runFor(100);
}

// W4b（protocol「追問、示範與私人欄位」I-12、I-13）：文字入口答對 → 追問卡
async function toFollowup(page) {
  await island(page);
  await spy(page);
  await approach(page, await labVillager(page));
  await page.click(".exp-panel [data-labpath=talk]");
  await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.enc && d.enc.phase === "question" && d.enc.type === "talk"; });
  await page.fill(".exp-panel textarea", "太陽越高影子越短，正午太陽最高所以影子最短");
  await page.click(".exp-panel >> text=大概懂");
  await page.click(".exp-panel >> text=\"送出 ▸\"");
  await page.waitForSelector(".exp-panel [data-talk-open]", { timeout: 10000 });
  const label = await page.evaluate(() => document.querySelector(".exp-panel [data-talk-open]").textContent);
  await page.click(".exp-panel [data-talk-open]");
  await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "talk");
  return label;
}

// ---------------------------------------------------------------- W5（G10）回港卡、登島目標、檢查學徒、回顧（protocol「EAI W5（G10）」、W5-1..W5-13、AC-JNY-07／08）
const PORT = ["EXP_PORT_CHOICE", "EXP_PORT_CHECK"];
const portSends = async page => (await sends(page)).filter(s => PORT.includes(s.action)).map(s => ({ msg: s.action, ...s.payload }));
async function toHarbor(page, extra) {
  await island(page, "lab", extra);
  await spy(page);
  await page.evaluate(() => APP.api.leaveRoom());
  await page.waitForFunction(() => document.body.classList.contains("harbor-top"));
}
const cardText = page => page.evaluate(() => { const n = document.querySelector(".port-card"); return n ? n.textContent : null; });
const nextText = page => page.evaluate(() => { const n = document.querySelector(".nextstep"); return n ? n.textContent : ""; });
const NUDGE = /連續|每日|過期|失去|分數|積分|排名|獎勵|掌握度|\+\d/;


// ---------------------------------------------------------------- W5m 位置合併（expedition EXP_PLAYERS_BATCH）
/** 頁面裡用假時鐘重播一段走路：bob 走同一條路，一次逐則（EXP_PLAYERS，舊路徑），一次合併（EXP_PLAYERS_BATCH，
 *  Server 的計時：第一則待送後 100 ms 送出，第二位移動者讓時間錯開），網路延遲 20–35 ms。每格記下畫面上的位置，
 *  回傳穩定走路期間每格速度的變異係數（越小越平順）與停下後的位置誤差。 */
async function walkReplay(page, mode, seed) {
  return page.evaluate(([mode, seed]) => new Promise(done => {
    let r = seed; const rnd = () => (r = (r * 16807) % 2147483647) / 2147483647;
    const SPEED = 6.5, WALK = 4000, ex = APP.screens.explore, t0 = performance.now(), who = "bob_" + mode;
    const start = { x: ex.debug().me.x - 10, z: ex.debug().me.z + 6 };
    ex.onExp({ type: "EXP_PLAYERS", payload: { user: who, x: start.x, z: start.z, heading: 0, joined: true } });
    const moves = [];                                      // Server 收到的移動（時間、位置）：Client 每 100 ms 以上送一次
    for (let t = 0; t <= WALK; t += 100 + rnd() * 17) moves.push({ t: t + 20 + rnd() * 15, x: start.x + SPEED * t / 1000, z: start.z });
    const send = (at, msg) => setTimeout(() => ex.onExp(msg), Math.max(0, at + 20 + rnd() * 15 - (performance.now() - t0)));
    if (mode === "legacy") moves.forEach(m => send(m.t, { type: "EXP_PLAYERS", payload: { user: who, x: m.x, z: m.z, heading: 0 } }));
    else {
      const other = []; for (let t = 37; t <= WALK + 200; t += 103.7) other.push(t);   // 另一位移動者，頻率錯開
      const ev = [...moves.map(m => ({ t: m.t, m })), ...other.map(t => ({ t }))].sort((a, b) => a.t - b.t);
      let due = null, pend = null;
      for (const e of ev) {
        while (due !== null && due <= e.t) {
          if (pend) send(due, { type: "EXP_PLAYERS_BATCH", payload: { players: [{ user: who, x: pend.x, z: pend.z, heading: 0,
            age_ms: Math.round(due - pend.t) }, { user: "alice", x: 0, z: 0, heading: 0, age_ms: 0 }] } });
          pend = null; due = null;
        }
        if (e.m) pend = e.m;
        if (due === null) due = e.t + 100;
      }
      if (pend) send(due, { type: "EXP_PLAYERS_BATCH", payload: { players: [{ user: who, x: pend.x, z: pend.z, heading: 0, age_ms: Math.round(due - pend.t) }] } });
    }
    const xs = [];
    const tick = () => {
      const now = performance.now() - t0, o = ex.debug().othersAt[who];
      if (o) xs.push({ t: now, x: o.x, z: o.z });
      if (now < WALK + 1500) requestAnimationFrame(tick);
      else {
        const sp = [];
        for (let i = 1; i < xs.length; i++) if (xs[i].t > 800 && xs[i].t < WALK - 100) sp.push((xs[i].x - xs[i - 1].x) / ((xs[i].t - xs[i - 1].t) / 1000));
        const m = sp.reduce((a, b) => a + b, 0) / sp.length, sd = Math.sqrt(sp.reduce((a, b) => a + (b - m) ** 2, 0) / sp.length);
        const last = moves[moves.length - 1], end = xs[xs.length - 1];
        done({ cv: sd / m, mean: m, endErr: Math.hypot(end.x - last.x, end.z - last.z), frames: sp.length });
      }
    };
    requestAnimationFrame(tick);
  }), [mode, seed]);
}

/** 起步、停下、再起步：bob 站 600 ms、走 1500 ms、停 1500 ms、再走 1500 ms（另一位一直在走，合併照常送）。
 *  逐格檢查別人的化身：不往回走、一格不超過穩定步幅的兩倍、最後停在最後一次移動的位置。 */
async function walkPhases(page, mode, seed) {
  return page.evaluate(([mode, seed]) => new Promise(done => {
    let r = seed; const rnd = () => (r = (r * 16807) % 2147483647) / 2147483647;
    const SPEED = 6.5, SEGS = [[600, 2100], [3600, 5100]], END = 5100, ex = APP.screens.explore, t0 = performance.now();
    const who = "pat_" + mode + seed;
    const start = { x: ex.debug().me.x - 10, z: ex.debug().me.z + 6 };
    ex.onExp({ type: "EXP_PLAYERS", payload: { user: who, x: start.x, z: start.z, heading: 0, joined: true } });
    const walked = t => SEGS.reduce((a, [s, e]) => a + Math.max(0, Math.min(t, e) - s), 0);
    const moves = [];
    for (const [s, e] of SEGS) {                           // 停下那一刻 Client 也送一次（位置有變就送）
      let t = s + 100;
      for (; t <= e; t += 100 + rnd() * 17) moves.push({ t: t + 20 + rnd() * 15, x: start.x + SPEED * walked(t) / 1000, z: start.z });
      moves.push({ t: Math.max(e, moves[moves.length - 1].t - 20 + 100) + 20 + rnd() * 15, x: start.x + SPEED * walked(e) / 1000, z: start.z });
    }
    const send = (at, msg) => setTimeout(() => ex.onExp(msg), Math.max(0, at + 20 + rnd() * 15 - (performance.now() - t0)));
    if (mode === "legacy") moves.forEach(m => send(m.t, { type: "EXP_PLAYERS", payload: { user: who, x: m.x, z: m.z, heading: 0 } }));
    else {
      const other = []; for (let t = 37; t <= END + 400; t += 103.7) other.push(t);
      const ev = [...moves.map(m => ({ t: m.t, m })), ...other.map(t => ({ t }))].sort((a, b) => a.t - b.t);
      let due = null, pend = null;
      const flush = () => {
        const players = [{ user: "alice", x: 0, z: 0, heading: 0, age_ms: 0 }];
        if (pend) players.unshift({ user: who, x: pend.x, z: pend.z, heading: 0, age_ms: Math.round(due - pend.t) });
        send(due, { type: "EXP_PLAYERS_BATCH", payload: { players } });
        pend = null; due = null;
      };
      for (const e of ev) {
        while (due !== null && due <= e.t) flush();
        if (e.m) pend = e.m;
        if (due === null) due = e.t + 100;
      }
      if (due !== null) flush();
    }
    const xs = [];
    const tick = () => {
      const now = performance.now() - t0, o = ex.debug().othersAt[who];
      if (o) xs.push({ t: now, x: o.x, z: o.z });
      if (now < END + 1500) requestAnimationFrame(tick);
      else {
        let back = 0, over = 0, worst = 0;
        for (let i = 1; i < xs.length; i++) {
          const dx = xs[i].x - xs[i - 1].x, step = SPEED * (xs[i].t - xs[i - 1].t) / 1000;
          if (dx < -1e-4) back++;
          if (dx > 2 * step + 1e-4) over++;
          worst = Math.max(worst, dx / Math.max(1e-9, step));
        }
        const last = moves[moves.length - 1], end = xs[xs.length - 1];
        done({ back, over, worstStepRatio: worst, endErr: Math.hypot(end.x - last.x, end.z - last.z), frames: xs.length });
      }
    };
    requestAnimationFrame(tick);
  }), [mode, seed]);
}

async function startStopRestart(page, mode) {
  await island(page);
  const runs = [];
  for (const seed of [7, 11]) { const p = walkPhases(page, mode, seed); await page.clock.runFor(8000); runs.push(await p); }
  return [runs.every(x => x.back === 0 && x.over === 0 && x.endErr < 0.05 && x.frames > 300), { mode, runs }];
}

const CASES = {
  // 新舊兩種送法各一案（同樣的種子、同樣的門檻）：合成一案時閒置就要約 20 秒，機器忙一點就超過每案上限
  async w5m_batched_positions_start_stop_and_restart_without_jumps(page) { return startStopRestart(page, "batch"); },
  async w5m_per_move_positions_start_stop_and_restart_without_jumps(page) { return startStopRestart(page, "legacy"); },
  async w5m_batched_positions_move_as_smoothly_as_per_move_frames(page) {
    await island(page);
    const meBefore = await me(page);
    const run = async (mode, seed) => { const p = walkReplay(page, mode, seed); await page.clock.runFor(6000); return p; };
    const legacy = [await run("legacy", 7), await run("legacy", 11)];
    const batch = [await run("batch", 7), await run("batch", 11)];
    const meAfter = await me(page);
    const worst = a => Math.max(...a.map(x => x.cv));
    const ok = worst(batch) <= worst(legacy) && batch.every(b => b.endErr < 0.05 && Math.abs(b.mean - 6.5) < 0.5 && b.frames > 100)
      && Math.hypot(meAfter.x - meBefore.x, meAfter.z - meBefore.z) < 1e-6;       // 自己那一筆略過
    return [ok, { legacy, batch, meBefore, meAfter }];
  },
  async chooser_three_paths_and_esc(page) {
    await island(page);
    await spy(page);
    await approach(page, await labVillager(page));
    await page.waitForSelector(".exp-panel [data-labpath]");
    const labels = await page.$$eval(".exp-panel [data-labpath]", ns => ns.map(n => n.textContent));
    await page.keyboard.press("Escape");
    const open = await page.evaluate(() => !!document.querySelector(".exp-panel"));
    return [JSON.stringify(labels) === JSON.stringify(["自己試", "一起試", "用自己的話講"]) && !open && (await sends(page)).length === 0, { labels, open }];
  },
  async solo_flow_keyboard_and_no_walking(page) {
    await island(page);
    await spy(page);
    await approach(page, await labVillager(page));
    await page.click(".exp-panel [data-labpath=solo_lab]");
    await page.waitForSelector(".exp-panel .lab-root [data-choice]");
    const focus = await page.evaluate(() => document.body.classList.contains("exp-focus"));
    const p0 = await me(page);
    await page.keyboard.down("ArrowLeft"); await page.waitForTimeout(400); await page.keyboard.up("ArrowLeft");
    await page.keyboard.down("w"); await page.waitForTimeout(300); await page.keyboard.up("w");
    const p1 = await me(page);
    await page.click(".lab-root [data-choice=inside]");
    await page.click(".lab-root [data-level='2']");
    await page.click(".lab-root [data-tab=lock]");
    await page.waitForSelector(".lab-root [data-tab=yield]");
    for (let i = 0; i < 2; i++) await page.keyboard.press("ArrowRight");
    await page.waitForSelector(".lab-root [data-ev]", { timeout: 5000 });
    const reveal = await page.evaluate(() => document.querySelector(".lab-root").textContent);
    for (const id of ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"]) await page.click(`.lab-root [data-ev="${id}"]`);
    await page.click(".lab-root [data-tab=submit]");
    await page.waitForFunction(() => /委託完成/.test(document.querySelector(".lab-root").textContent));
    const p2 = await me(page);
    const moved = Math.hypot(p1.x - p0.x, p1.z - p0.z) + Math.hypot(p2.x - p0.x, p2.z - p0.z);
    const labSends = (await sends(page)).filter(s => s.action === "EXP_LAB").map(s => s.payload.action);
    return [focus && moved < 1e-6 && /✓ 答對你的旗：晨線內/.test(reveal)
      && JSON.stringify(labSends) === JSON.stringify(["predict", "move", "evidence"]), { focus, moved, labSends, reveal: reveal.slice(0, 200) }];
  },
  async leave_restores_walking(page) {
    await island(page);
    await approach(page, await labVillager(page));
    await page.click(".exp-panel [data-labpath=solo_lab]");
    await page.waitForSelector(".lab-root [data-tab=leave]");
    await page.click(".lab-root [data-tab=leave]");
    await page.waitForFunction(() => !document.querySelector(".exp-panel"), null, { timeout: 5000 });
    const p0 = await me(page);
    // 負載高時影格少：按住直到真的走動（最多 5 秒），而不是只按固定 500 ms
    await page.keyboard.down("s");
    await page.waitForFunction(p0 => { const m = APP.screens.explore.debug().me; return Math.hypot(m.x - p0.x, m.z - p0.z) > 0.3; }, p0, { timeout: 5000 }).catch(() => {});
    await page.keyboard.up("s");
    const p1 = await me(page);
    const st = await page.evaluate(() => ({ focus: document.body.classList.contains("exp-focus"), lab: APP.screens.explore.debug().labOpen }));
    return [Math.hypot(p1.x - p0.x, p1.z - p0.z) > 0.3 && !st.focus && !st.lab, { p0, p1, st }];
  },
  async scene_labels_occupancy_and_xss(page) {
    await island(page);
    const id = await labVillager(page);
    const evil = "<img src=x onerror=window.__pwned=1>";
    await page.evaluate(([id, evil]) => APP.screens.explore.onExp({ type: "EXP_SCENE", payload: { effects: [], labs: [
      { lab_id: "L9", encounter_id: id, path: "group_lab", members: [evil, "小華"], joinable: true }] } }), [id, evil]);
    await page.waitForTimeout(100);
    const r = await page.evaluate(() => {
      const ls = [...document.querySelectorAll("#labels .label3d")].map(n => ({ t: n.textContent, imgs: n.querySelectorAll("img").length }));
      return { hit: ls.find(l => l.t.includes("實驗中")), pwned: window.__pwned };
    });
    return [r.hit && r.hit.t.includes(evil) && r.hit.t.includes("可加入") && r.hit.imgs === 0 && r.pwned === undefined, r];
  },
  async reveal_chat_replaces_log(page) {
    await island(page);
    await approach(page, await labVillager(page));
    await page.click(".exp-panel [data-labpath=solo_lab]");
    await page.waitForSelector(".lab-root [data-choice]");
    const lab = await page.evaluate(() => APP.screens.explore.debug().lab.lab);
    await page.evaluate(l => APP.screens.explore.onExp({ type: "EXP_LAB", payload: { lab: { ...l, phase: "revealed",
      chat: [{ user: "丙", text: "<b>答案是外圈</b>" }, { user: "alice", text: "我選內圈" }] } } }), lab);
    const r = await page.evaluate(() => ({ lines: [...document.querySelectorAll(".exp-chatlist .exp-chatline")].map(n => n.textContent),
      bold: document.querySelectorAll(".exp-chatlist b b").length }));
    return [JSON.stringify(r.lines) === JSON.stringify(["丙：<b>答案是外圈</b>", "alice：我選內圈"]) && r.bold === 0, r];
  },
  async rally_skip_chip(page) {
    await island(page);
    await spy(page);
    await page.evaluate(() => APP.screens.explore.onExp({ type: "EXP_RALLY", payload: { encounter_id: "z0-boss", kind: "boss", by: "小華",
      need: ["alice", "小華"], ready: ["小華"], excused: [], min: 2, max: 4 } }));
    await page.waitForSelector(".lab-rally button");
    await page.click(".lab-rally button");
    await page.waitForTimeout(300);
    const s = (await sends(page)).filter(x => x.action === "EXP_RALLY_SKIP");
    const gone = await page.evaluate(() => !document.querySelector(".lab-rally"));
    return [s.length === 1 && s[0].payload.encounter_id === "z0-boss" && gone, { s, gone }];
  },
  // ---------------------------------------------------------------- SPEC-EXP-SYNC §4.3：RATE_LIMITED 後控制項要恢復，不卡住
  async rally_skip_rate_limited_chip_comes_back(page) {
    await island(page);
    await page.evaluate(() => { APP.api.send = () => Promise.resolve(""); });       // Server 沒處理：不讓 mock 回覆
    await page.evaluate(() => APP.screens.explore.onExp({ type: "EXP_RALLY", payload: { encounter_id: "z0-boss", kind: "boss", by: "小華",
      need: ["alice", "小華"], ready: ["小華"], excused: [], min: 2, max: 4 } }));
    await page.click(".lab-rally button");
    const gone = await page.evaluate(() => !document.querySelector(".lab-rally"));
    await page.evaluate(() => APP.screens.explore.onReply({ action: "EXP_RALLY_SKIP", ok: false, payload: { code: "RATE_LIMITED" } }));
    await page.waitForSelector(".lab-rally button", { timeout: 3000 }).catch(() => {});
    const back = await page.evaluate(() => { const b = document.querySelector(".lab-rally button"); return !!b && !b.disabled; });
    return [gone && back, { gone, back }];
  },
  async answer_rate_limited_reenables_question(page) {
    await island(page, "solo");
    const id = await page.evaluate(() => APP.screens.explore.debug().world.encounters.find(e => e.kind === "monster" && e.zone === 0).encounter_id);
    await approach(page, id);
    await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.enc && d.enc.phase === "question"; });
    await page.evaluate(() => { APP.api.send = () => Promise.resolve(""); });
    await page.evaluate(() => APP.screens.explore.debug().enc.phase = "wait");
    await page.evaluate(() => APP.screens.explore.onReply({ action: "EXP_ANSWER", ok: false, payload: { code: "RATE_LIMITED" } }));
    const phase = await page.evaluate(() => APP.screens.explore.debug().enc.phase);
    return [phase === "question", { phase }];
  },
  async probe_intent_cleared_when_interact_rate_limited(page) {
    await island(page);
    const id = await labVillager(page);
    await page.evaluate(() => { const o = APP.api.send; window.__drop = true;
      APP.api.send = (a, p) => (window.__drop && a === "EXP_INTERACT" && p.path === "solo_lab" ? Promise.resolve("") : o(a, p)); });
    await approach(page, id);
    await page.click(".exp-panel [data-labpath=talk]");
    await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.enc && d.enc.phase === "question"; });
    await page.fill(".exp-panel textarea", "太陽越高影子越短，正午太陽最高所以影子最短");
    await page.click(".exp-panel >> text=大概懂");
    await page.click(".exp-panel >> text=\"送出 ▸\"");
    await page.waitForSelector(".exp-panel [data-probe-entry]");
    await page.click(".exp-panel [data-probe-entry]");
    await page.waitForTimeout(200);
    const before = await page.evaluate(() => APP.screens.explore.debug().probeIntent);
    await page.evaluate(() => APP.screens.explore.onReply({ action: "EXP_INTERACT", ok: false, payload: { code: "RATE_LIMITED" } }));
    const after = await page.evaluate(() => APP.screens.explore.debug().probeIntent);
    return [before === true && after === false, { before, after }];
  },
  // ---------------------------------------------------------------- 探針文字版入口（SPEC-EXP-LAB §2.4，技術主管補 W2）
  async text_route_probe_entry(page) {
    await island(page);
    await spy(page);
    const id = await labVillager(page);
    await approach(page, id);
    await page.click(".exp-panel [data-labpath=talk]");
    await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.enc && d.enc.phase === "question" && d.enc.type === "talk"; });
    await page.fill(".exp-panel textarea", "太陽越高影子越短，正午太陽最高所以影子最短");
    await page.click(".exp-panel >> text=大概懂");
    await page.click(".exp-panel >> text=\"送出 ▸\"");
    await page.waitForSelector(".exp-panel [data-probe-entry]", { timeout: 10000 });
    await page.click(".exp-panel [data-probe-entry]");
    await page.waitForSelector(".lab-root [data-probe]");
    const view = await page.evaluate(() => ({ n: document.querySelectorAll(".lab-root [data-probe]").length, charm: !!document.querySelector(".lab-root [data-tab=charm]") }));
    await page.click(".lab-root [data-probe=m_a]");
    await page.click(".lab-root [data-level='1']");
    await page.click(".lab-root [data-tab=probe_submit]");
    await page.waitForFunction(() => /不計分/.test(document.querySelector(".lab-root").textContent));
    await page.click(".lab-root [data-tab=leave]");
    await page.waitForFunction(() => !document.querySelector(".exp-panel"));
    const all = await sends(page);
    const inter = all.filter(x => x.action === "EXP_INTERACT").map(x => x.payload);
    const labs = all.filter(x => x.action === "EXP_LAB").map(x => x.payload);
    const pred = labs.find(x => x.action === "predict");
    return [view.n >= 2 && !view.charm && inter.length === 2 && !("path" in inter[0]) && inter[1].path === "solo_lab" && inter[1].encounter_id === id
      && pred && JSON.stringify(Object.keys(pred).sort()) === JSON.stringify(["action", "action_id", "choice_id", "lab_id", "level"])
      && labs[labs.length - 1].action === "leave", { view, inter, labs }];
  },
  async text_route_no_probe_button_in_plain_room_or_wrong(page) {
    await island(page, "solo");
    const id = await page.evaluate(() => APP.screens.explore.debug().world.encounters.find(e => e.kind === "villager" && e.zone === 0).encounter_id);
    await approach(page, id);
    await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.enc && d.enc.phase === "question"; });
    await page.click(".exp-panel >> text=大概懂");
    await page.evaluate(id => APP.screens.explore.onExp({ type: "EXP_RESULT", payload: { encounter_id: id, verdict: "ok", lights: 2, detail: { judge: "ai" } } }), id);
    const plain = await page.evaluate(() => !!document.querySelector(".exp-panel [data-probe-entry]"));
    return [!plain, { plain }];
  },

  async probe_button_follows_probe_available_only(page) {     // SPEC-PROTO（W2 補）：只看 probe_available，不自行推斷
    await island(page);
    const id = await labVillager(page);
    await approach(page, id);
    await page.click(".exp-panel [data-labpath=talk]");
    await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.enc && d.enc.phase === "question"; });
    await page.click(".exp-panel >> text=大概懂");
    const show = res => page.evaluate(([id, r]) => APP.screens.explore.onExp({ type: "EXP_RESULT", payload: { encounter_id: id, lights: 0, detail: { judge: "ai" }, ...r } }), [id, res]);
    const btn = () => page.evaluate(() => !!document.querySelector(".exp-panel [data-probe-entry]"));
    await show({ verdict: "wrong", probe_available: true });
    const wrongTrue = await btn();
    await show({ verdict: "ok" });
    const okMissing = await btn();
    await show({ verdict: "ok", probe_available: false });
    const okFalse = await btn();
    await show({ verdict: "partial", probe_available: "true" });
    const strTrue = await btn();
    return [wrongTrue && !okMissing && !okFalse && !strTrue, { wrongTrue, okMissing, okFalse, strTrue }];
  },
  async chooser_needs_server_lab_flag_not_scene(page) {       // SPEC-PROTO（W2 補）：選擇由 encounters[].lab 決定
    await island(page);
    const id = await page.evaluate(() => APP.screens.explore.debug().world.encounters.find(e => e.kind === "villager" && e.zone === 0 && !e.lab).encounter_id);
    await page.evaluate(id => APP.screens.explore.onExp({ type: "EXP_SCENE", payload: { effects: [], labs: [{ lab_id: "L9", encounter_id: id, path: "group_lab", members: ["小華"], joinable: true }] } }), id);
    await approach(page, id);
    await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.enc && d.enc.phase; });
    const r = await page.evaluate(() => ({ phase: APP.screens.explore.debug().enc.phase, chooser: !!document.querySelector("[data-labpath]") }));
    return [r.phase === "question" && !r.chooser, r];
  },

  // ---------------------------------------------------------------- 場景成果（SPEC-EXP-SYNC §1 effect_id、SPEC-PACK §1.9 第 5 條）
  async scene_effect_applied_once(page) {
    await island(page);
    const toastsWith = () => page.evaluate(() => [...document.querySelectorAll("#toasts .toast")].filter(t => /點亮/.test(t.textContent)).length);
    const scene = effects => page.evaluate(e => APP.screens.explore.onExp({ type: "EXP_SCENE", payload: { effects: e, labs: [] } }), effects);
    await scene(["builder-awning", "<img src=x onerror=window.__pwned=1>", "UPPER"]);
    const a = await page.evaluate(() => ({ fx: APP.screens.explore.debug().effects, lights: APP.screens.explore.debug().effectLights }));
    const t1 = await toastsWith();
    await scene(["builder-awning"]);
    const t2 = await toastsWith();
    const b = await page.evaluate(() => APP.screens.explore.debug().effectLights);
    return [JSON.stringify(a.fx) === JSON.stringify(["builder-awning"]) && a.lights === 1 && t1 === 1 && t2 === 1 && b === 1
      && await page.evaluate(() => window.__pwned === undefined), { a, t1, t2, b }];
  },
  async world_effects_restore_silently(page) {
    await page.goto(URL("lab"), { timeout: 30000 });
    await page.waitForFunction(() => { const d = APP.screens.explore && APP.screens.explore.debug(); return d && d.world && d.isle && !d.cutscene; }, null, { timeout: 15000 });
    const w = await page.evaluate(() => APP.screens.explore.debug().world);
    await page.evaluate(w => APP.screens.explore.onExp({ type: "EXP_WORLD", payload: { ...w, effects: ["builder-awning"] } }), w);
    await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.isle && d.effectLights === 1; }, null, { timeout: 15000 }).catch(() => {});
    const r = await page.evaluate(() => ({ fx: APP.screens.explore.debug().effects, lights: APP.screens.explore.debug().effectLights,
      toasts: [...document.querySelectorAll("#toasts .toast")].filter(t => /點亮/.test(t.textContent)).length }));
    return [JSON.stringify(r.fx) === JSON.stringify(["builder-awning"]) && r.lights === 1 && r.toasts === 0, r];
  },

  // ---------------------------------------------------------------- SPEC-AI §1.1 第 1 條：迷霧段落的 origin
  async fog_origin_label_on_question(page) {
    const r = {};
    for (const origin of ["ai", "pack", undefined, "<b>x</b>"]) {
      await island(page, "solo");
      await page.evaluate(o => {
        const scr = APP.screens.explore, orig = scr.onReply;
        scr.onReply = function (ev) {
          if (ev.action === "EXP_INTERACT" && ev.ok && ev.payload && ev.payload.encounter && ev.payload.encounter.question) {
            if (o === undefined) delete ev.payload.encounter.question.origin; else ev.payload.encounter.question.origin = o;
          }
          if (ev.action === "EXP_ANSWER" && ev.ok && ev.payload && ev.payload.result) {
            if (o === undefined) delete ev.payload.result.origin; else ev.payload.result.origin = o;
          }
          return orig.call(this, ev);
        };
      }, origin);
      const id = await page.evaluate(() => APP.screens.explore.debug().world.encounters.find(e => e.kind === "monster" && e.zone === 0).encounter_id);
      await approach(page, id);
      await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.enc && d.enc.phase === "question" && d.enc.type === "fog"; });
      const q = await page.evaluate(() => ({ t: document.querySelector(".exp-panel").textContent, tags: document.querySelectorAll(".exp-panel .ai-origin").length }));
      r[String(origin)] = { q };
    }
    const ai = r.ai.q, pack = r.pack.q, none = r.undefined.q, odd = r["<b>x</b>"].q;
    return [ai.tags === 1 && ai.t.includes("AI 練習段落") && pack.tags === 0 && !pack.t.includes("AI 練習段落")
      && none.tags === 0 && odd.tags === 0 && !odd.t.includes("<b>x</b>"), r];
  },
  async result_without_chosen_confidence_still_renders(page) {       // 重新載入後才到的判定、還沒作答隊友就打贏：沒有信心可寫
    await island(page, "solo");
    const id = await page.evaluate(() => APP.screens.explore.debug().world.encounters.find(e => e.kind === "monster" && e.zone === 0).encounter_id);
    await approach(page, id);
    await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.enc && d.enc.phase === "question"; });
    const r = await page.evaluate(id => {
      APP.screens.explore.onExp({ type: "EXP_RESULT", payload: { encounter_id: id, verdict: "ok", lights: 1, detail: { error_id: null } } });
      const k = document.querySelector(".exp-panel .kicker"), t = document.querySelector(".exp-panel .cardtitle");
      return { kicker: k && k.textContent, title: t && t.textContent };
    }, id);
    return [!!r.title && r.title.includes("答對") && !/信心|undefined/.test(r.kicker || ""), r];
  },
  async fog_origin_on_result_card(page) {
    await island(page, "solo");
    const id = await page.evaluate(() => APP.screens.explore.debug().world.encounters.find(e => e.kind === "monster" && e.zone === 0).encounter_id);
    await approach(page, id);
    await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.enc && d.enc.phase === "question"; });
    await page.click(".exp-panel >> text=大概懂");
    const res = origin => page.evaluate(([id, o]) => APP.screens.explore.onExp({ type: "EXP_RESULT", payload: { encounter_id: id, verdict: "ok", lights: 1, origin: o, detail: { error_id: null } } }), [id, origin]);
    await res("ai");
    const a = await page.evaluate(() => document.querySelectorAll(".exp-panel .ai-origin").length);
    await res("pack");
    const b = await page.evaluate(() => document.querySelectorAll(".exp-panel .ai-origin").length);
    return [a === 1 && b === 0, { a, b }];
  },
  async fog_origin_marked_in_island_log(page) {
    await island(page, "solo");
    const row = (o, prompt) => ({ encounter_id: "x" + prompt, kind: "monster", qtype: "fog", verdict: "wrong", level: 1, prompt, lights: -1, ...(o ? { origin: o } : {}) });
    await page.evaluate(rows => APP.screens.explore.onReply({ action: "EXP_LOG", ok: true, payload: { log: rows, mistakes: [], exploration: { done: 0, total: 3 }, lights: 0, level: 1, stars: 0 } }),
      [row("ai", "甲段"), row("pack", "乙段"), row(null, "丙段"), row("weird", "丁段")]);
    await page.waitForSelector(".exp-loglist .exp-logrow");
    const r = await page.evaluate(() => [...document.querySelectorAll(".exp-loglist .exp-logrow")].map(n => ({ q: n.querySelector(".exp-logq").textContent, ai: !!n.querySelector(".ai-origin") })));
    const ai = r.filter(x => x.ai).map(x => x.q);
    return [r.length === 4 && JSON.stringify(ai) === JSON.stringify(["甲段"]), r];
  },
  async regression_plain_room_no_chooser(page) {
    await island(page, "solo");
    const id = await page.evaluate(() => APP.screens.explore.debug().world.encounters.find(e => e.kind === "villager" && e.zone === 0).encounter_id);
    await approach(page, id);
    await page.waitForFunction(() => APP.screens.explore.debug().enc, null, { timeout: 5000 });
    const r = await page.evaluate(() => ({ enc: APP.screens.explore.debug().enc, chooser: !!document.querySelector("[data-labpath]") }));
    return [r.enc.phase === "question" && !r.chooser, r];
  },

  async w4_director_card_private_dismissable_and_in_log(page) {     // SPEC-EXP-AI §3.4：可忽略；原因只寫在本人日誌
    await island(page);
    await spy(page);
    await inject(page, "EXP_DIRECTOR", DIRECTOR);
    const a = await page.evaluate(() => { const c = document.querySelector(".exp-director");
      return c && { text: c.textContent, role: c.getAttribute("role"), img: !!c.querySelector("img"), btn: !!c.querySelector("button"), xss: window.__xss }; });
    const p0 = await me(page);                                         // 卡片不擋走路
    await page.keyboard.down("s");
    await page.waitForFunction(p0 => { const m = APP.screens.explore.debug().me; return Math.hypot(m.x - p0.x, m.z - p0.z) > 0.3; }, p0, { timeout: 5000 }).catch(() => {});
    await page.keyboard.up("s");
    const p1 = await me(page);
    await page.keyboard.press("Escape");
    const gone = await page.evaluate(() => !document.querySelector(".exp-director"));
    await page.keyboard.press("l");
    await page.waitForSelector("#modal.open");
    const log = await page.evaluate(() => document.getElementById("modal").textContent);
    const ex = (await sends(page)).map(s => s.action).filter(x => x !== "EXP_LOG");
    return [a && a.text.includes("<img src=x") && !a.img && a.btn && a.role === "status" && a.xss === undefined
      && Math.hypot(p1.x - p0.x, p1.z - p0.z) > 0.3 && gone && log.includes("選題原因") && log.includes("先找一個能驗證它的反例") && ex.length === 0,
      { a, moved: Math.hypot(p1.x - p0.x, p1.z - p0.z), gone, log: log.slice(0, 300), ex }];
  },
  async w4_director_unknown_reason_generic_text(page) {
    await island(page);
    await inject(page, "EXP_DIRECTOR", { ...DIRECTOR, reason_key: "director.future_thing", text: "看看別處" });
    await page.click(".exp-director button");
    await page.keyboard.press("l");
    await page.waitForSelector("#modal.open");
    const log = await page.evaluate(() => document.getElementById("modal").textContent);
    return [log.includes("選題原因") && log.includes("依你目前的紀錄") && !log.includes("director.future_thing"), { log: log.slice(0, 300) }];
  },
  async w4_idle_44s_quiet_45s_once(page) {          // AC-EAI-08：44 秒無提醒，45 秒僅一次
    await island(page);
    await spy(page);
    await nudge(page);
    await page.clock.fastForward(44000);
    const at44 = await idleSends(page);
    await page.clock.fastForward(1200);
    await page.clock.runFor(300);
    const at45 = await idleSends(page);
    await page.waitForSelector(".exp-idlehint", { timeout: 5000 }).catch(() => {});
    const hint = await page.evaluate(() => (document.querySelector(".exp-idlehint") || {}).textContent || "");
    await page.clock.fastForward(60000);
    const later = await idleSends(page);
    return [at44 === 0 && at45 === 1 && later === 1 && hint.length > 0, { at44, at45, later, hint }];
  },
  async w4_idle_dismiss_stops_nudges(page) {
    await island(page);
    await spy(page);
    await nudge(page);
    await page.clock.fastForward(45500);
    await page.waitForSelector(".exp-idlehint button");
    await page.click(".exp-idlehint button");
    await nudge(page);
    await page.clock.fastForward(50000);
    await page.clock.runFor(300);
    const n = await idleSends(page);
    const hint = await page.evaluate(() => !!document.querySelector(".exp-idlehint"));
    return [n === 1 && !hint, { n, hint }];
  },
  async w4_idle_paused_reading_answering_background(page) {      // AC-EAI-08：閱讀、作答、背景頁都不計時
    await island(page);
    await spy(page);
    await nudge(page);
    await page.keyboard.press("l");                                  // 閱讀（日誌）
    await page.waitForSelector("#modal.open");
    await page.clock.fastForward(50000);
    const reading = await idleSends(page);
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => !document.getElementById("modal").classList.contains("open"), null, { timeout: 5000 }).catch(() => {});
    await approach(page, await labVillager(page));                   // 作答（實驗選擇卡）
    await page.waitForSelector(".exp-panel [data-labpath]");
    await page.clock.fastForward(50000);
    const answering = await idleSends(page);
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => !document.querySelector(".exp-panel"), null, { timeout: 5000 }).catch(() => {});
    await page.evaluate(() => { Object.defineProperty(document, "hidden", { value: true, configurable: true }); document.dispatchEvent(new Event("visibilitychange")); });
    await page.clock.fastForward(50000);
    const background = await idleSends(page);
    // 累計：前面暫停的時間都不算，回到前景後 44 秒仍不提醒
    await page.evaluate(() => { Object.defineProperty(document, "hidden", { value: false, configurable: true }); document.dispatchEvent(new Event("visibilitychange")); });
    await nudge(page);
    await page.clock.fastForward(44000);
    const fg44 = await idleSends(page);
    await page.clock.fastForward(1200);                              // 計時仍然活著：再 1.2 秒到 45 秒就送一次
    const fg45 = await idleSends(page);
    return [reading === 0 && answering === 0 && background === 0 && fg44 === 0 && fg45 === 1, { reading, answering, background, fg44, fg45 }];
  },
  async w4_guide_controls_speaker_and_mute_label(page) {          // protocol §3 EXP_GUIDE；w4-rulings §3 PM：「關閉主動示範」
    await island(page);
    await spy(page);
    await inject(page, "EXP_GUIDE", GUIDE("follow", "<b>我跟著你</b>"));
    const a = await page.evaluate(() => { const g = document.querySelector(".exp-guide");
      return g && { text: g.textContent, b: !!g.querySelector("b.injected, b:not(.exp-speaker)"),
        btns: [...g.querySelectorAll("[data-guide]")].map(n => [n.dataset.guide, n.textContent, n.getAttribute("aria-pressed")]) }; });
    await page.click(".exp-guide [data-guide=hidden]");
    await page.waitForFunction(() => /村民/.test((document.querySelector(".exp-guide .exp-speaker") || {}).textContent || ""), null, { timeout: 5000 }).catch(() => {});
    const b = await page.evaluate(() => ({ speaker: (document.querySelector(".exp-guide .exp-speaker") || {}).textContent,
      pressed: (document.querySelector(".exp-guide [data-guide=hidden]") || {}).getAttribute && document.querySelector(".exp-guide [data-guide=hidden]").getAttribute("aria-pressed") }));
    const gs = (await sends(page)).filter(s => s.action === "EXP_GUIDE").map(s => JSON.stringify(s.payload));
    // 送出失敗：按鈕狀態留在原本的模式
    await page.evaluate(() => APP.screens.explore.onReply({ action: "EXP_GUIDE", ok: false, payload: { code: "WRONG_STEP" }, request: { action: "follow" } }));
    const c = await page.evaluate(() => document.querySelector(".exp-guide [data-guide=hidden]").getAttribute("aria-pressed"));
    const mute = (a && a.btns.find(x => x[0] === "muted")) || [];
    return [a && a.text.includes("學徒") && a.text.includes("<b>我跟著你</b>") && mute[1] === "關閉主動示範"
      && a.btns.map(x => x[0]).join() === "follow,hidden,muted,help" && b.speaker && b.speaker.includes("村民") && b.pressed === "true"
      && JSON.stringify(gs) === JSON.stringify([JSON.stringify({ action: "hidden" })]) && c === "true", { a, b, gs, c }];
  },
  async w4_guide_no_apprentice_in_multiplayer(page) {             // SPEC-EXP-AI §5：多人時沒有學徒實體
    await island(page);
    await inject(page, "EXP_PLAYERS", { user: "乙", x: 2, z: 2, heading: 0, joined: true });
    await inject(page, "EXP_GUIDE", GUIDE("follow", "看這邊"));
    const r = await page.evaluate(() => ({ ctl: document.querySelectorAll(".exp-guide [data-guide]").length,
      speaker: (document.querySelector(".exp-guide .exp-speaker") || {}).textContent || "", text: (document.querySelector(".exp-guide") || {}).textContent || "" }));
    return [r.ctl === 0 && !r.text.includes("學徒") && (r.text === "" || r.speaker.includes("村民")), r];
  },
  async w4_boss_pick_reason_only_own_copy(page) {                 // AC-EAI-07：只有本人看得到個人化原因
    await island(page, "boss");
    const base = await page.evaluate(() => {
      const e = APP.screens.explore.debug().world.encounters.find(x => x.kind === "boss");
      const q = window.FEYN_MOCK_EXP.questions.find(x => x.question && x.question.type === "choice") || window.FEYN_MOCK_EXP.questions[0];
      const battle = { hp: 6, hp_max: 6, round: 1, alive: ["alice", "小華"], last: [], team: true, members: ["alice", "小華"] };
      return { e, q: q.question, battle };
    });
    const start = { encounter_id: base.e.encounter_id, start: true, battle: base.battle,
      encounter: { ...base.e, line: "來吧", boss_name: "霧王", question: base.q, battle: base.battle } };
    await inject(page, "EXP_BATTLE", { ...start, battle: { ...base.battle, pick_reason: { reason_key: "boss.sure_wrong_new_context", point_id: null } } });
    await page.waitForSelector(".exp-panel");
    const leak = await page.evaluate(() => !!document.querySelector(".exp-pickreason"));
    await inject(page, "EXP_BATTLE", { encounter_id: base.e.encounter_id, battle: base.battle, pick_reason: { reason_key: "boss.sure_wrong_new_context", point_id: null } });
    const own = await page.evaluate(() => (document.querySelector(".exp-pickreason") || {}).textContent || "");
    await inject(page, "EXP_BATTLE", { encounter_id: base.e.encounter_id, battle: { ...base.battle, round: 2 }, pick_reason: null });
    const cleared = await page.evaluate(() => !document.querySelector(".exp-pickreason"));
    return [!leak && own.includes("換了新情境") && cleared, { leak, own, cleared }];
  },

  async w5v_boss_pick_reason_new_item(page) {                    // W5v（W4-SEC-8）：第二級原因的文字（不稱新情境）
    await island(page, "boss");
    const base = await page.evaluate(() => {
      const e = APP.screens.explore.debug().world.encounters.find(x => x.kind === "boss");
      const q = window.FEYN_MOCK_EXP.questions.find(x => x.question && x.question.type === "choice") || window.FEYN_MOCK_EXP.questions[0];
      const battle = { hp: 6, hp_max: 6, round: 1, alive: ["alice"], last: [], team: false, members: ["alice"] };
      return { e, q: q.question, battle };
    });
    const start = { encounter_id: base.e.encounter_id, start: true, battle: base.battle,
      encounter: { ...base.e, line: "來吧", boss_name: "霧王", question: base.q, battle: base.battle } };
    await inject(page, "EXP_BATTLE", start);
    await page.waitForSelector(".exp-panel");
    const none = await page.evaluate(() => !document.querySelector(".exp-pickreason"));   // W6-8：Server 沒送原因就不顯示
    await inject(page, "EXP_BATTLE", { encounter_id: base.e.encounter_id, battle: base.battle,
      pick_reason: { reason_key: "boss.sure_wrong_new_item", point_id: "p2" } });
    const own = await page.evaluate(() => (document.querySelector(".exp-pickreason") || {}).textContent || "");
    await inject(page, "EXP_BATTLE", { encounter_id: base.e.encounter_id, battle: { ...base.battle, round: 2 }, pick_reason: null });
    const cleared = await page.evaluate(() => !document.querySelector(".exp-pickreason"));
    const text = await page.evaluate(() => APP.expAssist.reasonText("boss.sure_wrong_new_item"));
    return [none && own.includes("換個例子，看看上次的想法還適用嗎？") && text === "換個例子，看看上次的想法還適用嗎？"
      && !own.includes("新情境") && !own.includes("換一題新的") && cleared, { none, own, cleared, text }];
  },

  async w4b_followup_choice_by_type(page) {                       // I-12：追問卡依類型、選擇題送 choice_id（不帶 text）
    const label = await toFollowup(page);
    const a = await page.evaluate(() => { const c = document.querySelector(".exp-panel");
      return { text: c.textContent, choices: [...c.querySelectorAll("[data-fchoice]")].map(n => [n.dataset.fchoice, n.getAttribute("role")]), ta: !!c.querySelector("textarea") }; });
    await page.click(".exp-panel [data-fchoice=c_yes]");
    await page.click(".exp-panel [data-talk-send]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "talkresult", null, { timeout: 10000 });
    const r = await page.evaluate(() => document.querySelector(".exp-panel").textContent);
    const t = (await sends(page)).filter(x => x.action === "EXP_TALK").map(x => x.payload);
    return [label.includes("學徒") && a.text.includes("🐣 學徒") && a.text.includes("找反例") && a.text.includes("答對 +1 燈火") && !a.ta
      && JSON.stringify(a.choices.map(x => x[0])) === JSON.stringify(["c_yes", "c_no"]) && a.choices.every(x => x[1] === "radio")
      && t.length === 1 && JSON.stringify(t[0]) === JSON.stringify({ encounter_id: t[0].encounter_id, stage: "followup", choice_id: "c_yes" }) && /答對|講到重點/.test(r),
      { label, a, t, r: r.slice(0, 200) }];
  },
  async w4b_followup_skip_free_shows_correction_and_source(page) {  // SPEC-EXP-AI §3.1：略過也呈現更正與出處，不扣分
    await toFollowup(page);
    const hp0 = await page.evaluate(() => APP.screens.explore.debug().state.hp);
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.enc && d.enc.phase === "talkresult"; }, null, { timeout: 10000 });
    const r = await page.evaluate(() => ({ t: document.querySelector(".exp-panel").textContent, hp: APP.screens.explore.debug().state.hp }));
    const t = (await sends(page)).filter(x => x.action === "EXP_TALK").map(x => x.payload);
    await page.keyboard.press("Escape");
    const closed = await page.evaluate(() => !document.querySelector(".exp-panel"));
    return [t.length === 1 && t[0].skip === true && r.t.includes("不扣分") && r.t.includes("出處：") && r.t.includes("正確說法") && r.hp === hp0 && closed,
      { t, r: r.t.slice(0, 300), hp0, hp: r.hp, closed }];
  },
  async w5_1_port_card_accept_sends_explicit_choice(page) {       // W5-1、W5-2：一張私人卡，「去做這個」＝accept
    await toHarbor(page, "&port=xss");
    await page.waitForSelector(".port-card");
    const r = await page.evaluate(() => ({ t: document.querySelector(".port-card").textContent, img: !!document.querySelector(".port-card img"),
      btn: [...document.querySelectorAll(".port-card [data-port]")].map(b => b.textContent), n: document.querySelectorAll(".port-card").length }));
    await page.evaluate(() => APP.api.harborEnter());                // HARBOR_ENTER 補送同一張：不重複
    await page.waitForTimeout(600);
    const n2 = await page.evaluate(() => document.querySelectorAll(".port-card").length);
    await page.click(".port-card [data-port=accept]");
    await page.waitForFunction(() => APP.expPort.debug().phase === "done");
    const after = await cardText(page);
    const s = await portSends(page);
    const raw = (await sends(page)).filter(x => x.action === "EXP_PORT_CHOICE").map(x => x.payload);
    const xss = await page.evaluate(() => !!window.__xss);
    return [r.n === 1 && n2 === 1 && !r.img && !xss && r.t.includes("<img src=x") && JSON.stringify(r.btn) === JSON.stringify(["去做這個", "先不要這個", "回大廳"])
      && s.length === 1 && s[0].msg === "EXP_PORT_CHOICE" && JSON.stringify(raw) === JSON.stringify([{ card_id: "pc_try", action: "accept" }]) && !NUDGE.test(r.t + after),
      { r, n2, raw, after }];
  },
  async w5_2_back_to_lobby_sends_nothing_decline_is_explicit(page) {  // W5-2：回大廳不送；只有「先不要這個」才是拒絕
    await toHarbor(page, "&port=try");
    await page.waitForSelector(".port-card");
    await page.click(".port-card [data-port=close]");
    const gone = await page.evaluate(() => !document.querySelector(".port-card"));
    const s0 = await portSends(page);
    await page.evaluate(() => APP.expPort.onCard({ pack_id: "astro", card_id: "pc_two", kind: "transfer", template_id: "port_transfer",
      text: "船匠留下兩張影子的照片，能推回拍攝時刻嗎？", target: { concept_id: "shadow", point_id: "p1" }, reason_key: "port_transfer" }));
    await page.waitForSelector(".port-card");
    await page.evaluate(() => APP.expPort.onReply({ action: "EXP_PORT_CHOICE", ok: true, payload: { card_id: "pc_try", state: "chosen" } }));   // 別張卡的遲到回覆
    const still = await cardText(page);
    await page.evaluate(() => { window.__sent = []; });
    await page.click(".port-card [data-port=decline]");
    const s1 = (await sends(page)).filter(x => x.action === "EXP_PORT_CHOICE").map(x => x.payload);
    return [gone && s0.length === 0 && still.includes("船匠") && s1.length === 1 && s1[0].card_id === "pc_two" && s1[0].action === "decline",
      { gone, s0, still, s1 }];
  },
  async w5_1_kind_none_shows_no_card(page) {                      // kind none：不顯示卡（不假裝有）
    await toHarbor(page, "&port=none");
    await page.waitForTimeout(1500);
    const n = await page.evaluate(() => document.querySelectorAll(".port-card").length);
    return [n === 0 && (await portSends(page)).length === 0, { n }];
  },
  async w5_3_landing_goal_landed_points_without_moving(page) {    // W5-3：原目標，只指方向（下一步＋地圖金色圈），不自動移動
    await island(page, "lab", "&landing=landed");
    await page.waitForFunction(() => APP.screens.explore.debug().landing);
    const d = await page.evaluate(() => APP.screens.explore.debug().landing);
    const t = await nextText(page);
    const p0 = await me(page);
    await page.waitForTimeout(2000);
    const p1 = await me(page);
    const lab = await labVillager(page);
    return [d.state === "landed" && d.encounter_id === lab && t.includes("自己試一次") && t.includes("金色圈") && Math.hypot(p1.x - p0.x, p1.z - p0.z) < 0.01,
      { d, t, p0, p1 }];
  },
  async w5_3_landing_goal_swapped_and_frozen(page) {              // W5-3：換成同重點任務；同趟凍結，後來的狀態不改目標
    await island(page, "lab", "&landing=swapped");
    await page.waitForFunction(() => APP.screens.explore.debug().landing);
    const d = await page.evaluate(() => APP.screens.explore.debug().landing);
    const t = await nextText(page);
    const st = await page.evaluate(() => APP.screens.explore.debug().state);
    await inject(page, "EXP_STATE", { ...st, private: { landing_goal: { goal_id: "other", kind: "transfer", encounter_id: d.encounter_id, zone: 0,
      template_id: "x", text: "完全不同的目標", from_card: true } } });
    await inject(page, "EXP_STATE", { ...st, private: null });
    const d2 = await page.evaluate(() => APP.screens.explore.debug().landing);
    const t2 = await nextText(page);
    return [d.state === "swapped" && t.includes("換成同一個重點") && d2.goal_id === d.goal_id && t2 === t && !t2.includes("完全不同"), { d, t, d2, t2 }];
  },
  async w5_3_free_after_accepted_card_without_task(page) {        // W5-3：接受了卡、新島上沒有可行任務 → 自由探索
    await toHarbor(page, "&port=try&landing=free");
    await page.waitForSelector(".port-card");
    await page.click(".port-card [data-port=accept]");
    await page.waitForFunction(() => APP.expPort.debug().phase === "done");
    await page.evaluate(() => APP.api.expedition({}));
    await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d && d.world && d.state && !d.cutscene; });
    const d = await page.evaluate(() => APP.screens.explore.debug().landing);
    const t = await nextText(page);
    const card = await page.evaluate(() => !!document.querySelector(".port-card"));
    return [d && d.state === "free" && t.includes("自由探索") && !card, { d, t, card }];
  },
  async w5_17_free_from_server_survives_reload(page) {           // W5-17：狀態由 Server 給（不靠本機記得接受過卡），重新整理後仍是自由探索
    await island(page, "lab", "&landing=free");
    await page.waitForFunction(() => APP.screens.explore.debug().landing);
    const d0 = await page.evaluate(() => APP.screens.explore.debug().landing);
    const t0 = await nextText(page);
    await island(page, "lab", "&landing=free");                       // 重新載入整頁
    await page.waitForFunction(() => APP.screens.explore.debug().landing);
    const d1 = await page.evaluate(() => APP.screens.explore.debug().landing);
    const t1 = await nextText(page);
    const gone = await page.evaluate(() => typeof APP.expPort.takeAccepted);
    return [d0.state === "free" && d1.state === "free" && t0.includes("自由探索") && t1.includes("自由探索") && gone === "undefined", { d0, d1, t0, t1, gone }];
  },
  async w5_17_swapped_read_from_state_not_inferred(page) {       // W5-17：即使目標遭遇掛著活動，Server 說 swapped 就是 swapped
    await island(page, "lab", "&landing=swapped_lab");
    await page.waitForFunction(() => APP.screens.explore.debug().landing);
    const d = await page.evaluate(() => APP.screens.explore.debug().landing);
    const lab = await labVillager(page);
    return [d.state === "swapped" && d.encounter_id === lab && (await nextText(page)).includes("換成同一個重點"), { d, lab }];
  },
  async w5_3_no_card_no_goal_plain_quest(page) {                  // 一般登島：沒有目標，下一步照舊
    await island(page, "lab");
    await page.waitForTimeout(500);
    const d = await page.evaluate(() => APP.screens.explore.debug().landing);
    const t = await nextText(page);
    return [!d && !t.includes("自由探索") && !t.includes("🎯"), { d, t }];
  },
  async w5_4_teach_card_in_harbour_is_only_a_choice(page) {      // 學徒檢查在島上做；港口只選「去做這個／先不要這個」
    await toHarbor(page, "&port=teach");
    await page.waitForSelector(".port-card");
    await page.click(".port-card [data-port=accept]");
    await page.waitForFunction(() => APP.expPort.debug().phase === "done");
    const r = await page.evaluate(() => ({ t: document.querySelector(".port-card").textContent, tc: !!document.querySelector(".port-card [data-tc]") }));
    const s = (await sends(page)).filter(x => PORT.includes(x.action)).map(x => x.action);
    return [!r.tc && JSON.stringify(s) === JSON.stringify(["EXP_PORT_CHOICE"]), { r, s }];
  },
  async w5_4_teach_check_change_pick_finish(page) {               // W5-4、W5-12：開始、換條件、指出缺少的證據、結束；沒有分數或掌握的字
    await island(page, "lab", "&landing=teach");
    await spy(page);
    await page.waitForSelector(".port-check [data-tc=start]");
    const goal = await nextText(page);
    await page.click(".port-check [data-tc=start]");
    await page.waitForSelector(".port-check [data-tc=change_condition]");
    const v0 = await page.evaluate(() => document.querySelector(".port-check").textContent);
    await page.click(".port-check [data-tc=change_condition]");
    await page.waitForFunction(() => { const n = document.querySelector(".port-check .tc-note"); return n && n.textContent.includes("沒有別的條件"); });
    const r1 = await page.evaluate(() => ({ dis: document.querySelector(".port-check [data-tc=change_condition]").disabled,
      miss: document.querySelector(".port-check [data-tc=missing_evidence]").disabled }));
    await page.click(".port-check [data-tc-choice=k_wind]");
    await page.click(".port-check [data-tc=missing_evidence]");
    await page.waitForSelector(".port-check .tc-result");
    const r2 = await page.evaluate(() => ({ t: document.querySelector(".port-check .tc-result").textContent,
      pick: !!document.querySelector(".port-check [data-tc=missing_evidence]") }));
    await page.click(".port-check [data-tc=finish]");
    await page.waitForFunction(() => { const n = document.querySelector(".port-check"); return n && n.textContent.includes("檢查完了"); });
    const end = await page.evaluate(() => document.querySelector(".port-check").textContent);
    const s = (await sends(page)).filter(x => x.action === "EXP_PORT_CHECK").map(x => x.payload);
    const all = v0 + r2.t + end;
    return [goal.includes("學徒想幫村民搭棚") && v0.includes("太陽越高影子越短") && v0.includes("學徒想幫村民搭棚") && v0.includes("中午影子最短") && v0.includes("中午太陽最高")
      && r1.dis && r1.miss === true
      && r2.t.includes("兩次量的是同一根桿子") && r2.t.includes("正確說法") && r2.t.includes("出處：") && !r2.pick
      && JSON.stringify(s) === JSON.stringify([{}, { action: "change_condition" }, { action: "missing_evidence", choice_id: "k_wind" }, { action: "finish" }])
      && !NUDGE.test(all), { goal, v0: v0.slice(0, 200), r1, r2, s, end }];
  },
  async w5_16_ai_recap_replaces_open_rule_recap_in_place(page) {   // W5-16：同一則開著的回顧就地換字；焦點、捲動不動；全部當文字
    await island(page);
    const LOG = { log: Array.from({ length: 30 }, (_, i) => ({ encounter_id: "z0-flower-0", kind: "flower", verdict: i % 2 ? "ok" : "wrong", question: `第 ${i} 題`, t: i })),
      mistakes: [], exploration: { done: 1, total: 3 }, lights: 1, level: 1, stars: 0,
      recap: { facts: [{ fact_id: "f1", text: "規則句一" }, { fact_id: "f2", text: "規則句二" }], source: "rule" } };
    await page.evaluate(p => APP.screens.explore.onReply({ action: "EXP_LOG", ok: true, payload: p }), LOG);
    await page.waitForSelector("#modal.open .exp-recap");
    const before = await page.evaluate(() => {
      const sc = document.querySelector("#modal .scroll"); sc.scrollTop = 120;
      window.__box = document.querySelector("#modal .exp-recap"); window.__modal = document.querySelector("#modal .scroll").firstElementChild;
      const btns = [...document.querySelectorAll("#modal button")]; const f = btns[btns.length - 1]; f.focus(); window.__focus = f;
      return { top: sc.scrollTop };
    });
    await inject(page, "EXP_RECAP", { visit_id: "v_alice_1", recap: { facts: [
      { fact_id: "f1", kind: "success", text: "<img src=x onerror=window.__xss=1>你自己量了兩次影子" }, { fact_id: "f2", text: "你把<b>先後</b>改對了" }], source: "ai" } });
    await page.clock.runFor(200);
    const r = await page.evaluate(() => {
      const box = document.querySelector("#modal.open .exp-recap");
      return { li: box ? [...box.querySelectorAll("li")].map(n => n.textContent) : null, same: box === window.__box,
        modalSame: document.querySelector("#modal .scroll").firstElementChild === window.__modal,
        focus: document.activeElement === window.__focus, top: document.querySelector("#modal .scroll").scrollTop,
        tags: box ? box.querySelectorAll("img, b li, li b").length : -1, xss: !!window.__xss };
    });
    const ok = r.li && r.li[0] === "<img src=x onerror=window.__xss=1>你自己量了兩次影子" && r.li[1] === "你把<b>先後</b>改對了" && r.li.length === 2
      && r.same && r.modalSame && r.focus && r.top === before.top && r.tags === 0 && !r.xss;
    return [ok, { before, r }];
  },
  async w5_16_ai_recap_after_close_does_not_reopen(page) {          // W5-16：關掉之後才到 → 不重開、不換
    await island(page);
    await page.evaluate(() => APP.screens.explore.onReply({ action: "EXP_LOG", ok: true, payload: { log: [], mistakes: [], exploration: { done: 0, total: 3 },
      lights: 0, level: 1, stars: 0, recap: { facts: [{ fact_id: "f1", text: "規則句" }], source: "rule" } } }));
    await page.waitForSelector("#modal.open .exp-recap");
    await page.keyboard.press("Escape");
    await page.clock.runFor(300);
    await inject(page, "EXP_RECAP", { visit_id: "v_alice_1", recap: { facts: [{ fact_id: "f1", text: "遲到的 AI 句" }], source: "ai" } });
    await page.clock.runFor(500);
    const r = await page.evaluate(() => ({ open: !!document.querySelector("#modal.open"), text: document.body.textContent.includes("遲到的 AI 句") }));
    return [!r.open && !r.text, r];
  },
  async w5_16_ai_recap_duplicate_and_unknown_ignored(page) {         // W5-16：同一趟只換一次；格式不對的不理
    await island(page);
    await page.evaluate(() => APP.screens.explore.onReply({ action: "EXP_LOG", ok: true, payload: { log: [], mistakes: [], exploration: { done: 0, total: 3 },
      lights: 0, level: 1, stars: 0, recap: { facts: [{ fact_id: "f1", text: "規則句" }], source: "rule" } } }));
    await page.waitForSelector("#modal.open .exp-recap");
    const li = () => page.evaluate(() => [...document.querySelectorAll("#modal.open .exp-recap li")].map(n => n.textContent));
    await inject(page, "EXP_RECAP", { visit_id: "v_alice_1", recap: { facts: [{ fact_id: "f1", text: "格式不對" }], source: "rule" } });
    await inject(page, "EXP_RECAP", { visit_id: "v_alice_1", recap: { facts: "x", source: "ai" } });
    await inject(page, "EXP_RECAP", { visit_id: "v_alice_0", recap: { facts: [{ fact_id: "f9", text: "別趟的事實" }], source: "ai" } });   // 事實不同＝不是這一則
    await page.clock.runFor(200);
    const a = await li();
    await inject(page, "EXP_RECAP", { visit_id: "v_alice_1", recap: { facts: [{ fact_id: "f1", text: "AI 句" }], source: "ai" } });
    await page.clock.runFor(200);
    const b = await li();
    await inject(page, "EXP_RECAP", { visit_id: "v_alice_1", recap: { facts: [{ fact_id: "f1", text: "重複的第二則" }], source: "ai" } });
    await page.clock.runFor(200);
    const c = await li();
    return [JSON.stringify(a) === '["規則句"]' && JSON.stringify(b) === '["AI 句"]' && JSON.stringify(c) === '["AI 句"]', { a, b, c }];
  },
  async w5_16_ai_recap_during_clear_cutscene_shows_when_opened(page) { // W5-16：通關動畫中到 → 通關畫面一打開就是 AI 版
    await island(page);
    await inject(page, "EXP_CLEAR", { stars: 2, exploration: { done: 3, total: 3 }, lights: 4, level: 2, log: [], mistakes: [], feedback: [],
      recap: { facts: [{ fact_id: "f1", text: "規則：你點亮了燈塔" }], source: "rule" } });
    await page.clock.runFor(1000);
    await inject(page, "EXP_RECAP", { visit_id: "v_alice_1", recap: { facts: [{ fact_id: "f1", text: "AI：你靠自己的證據點亮了燈塔" }], source: "ai" } });
    await page.waitForSelector("#modal.open .exp-recap", { timeout: 30000 });
    const t = await page.evaluate(() => document.querySelector("#modal.open .exp-recap").textContent);
    return [t.includes("AI：你靠自己的證據") && !t.includes("規則："), t];
  },
  async w5d_recap_modal_not_covered_by_bubble(page) {     // AC-JNY-08：回顧（紀錄視窗）開著時，長老的對話框不能蓋在上面
    await island(page);
    const out = {};
    for (const w of [960, 600]) {
      await page.setViewportSize({ width: w, height: 600 });
      await page.evaluate(() => APP.ui.bubble("🧓 村長", "這裡有 3 位村民想聽你講〈季節成因〉，每人想聽一個重點。講給他們聽，就能挑戰北邊的巨蟹守衛。", { ok: "好", ms: 0 }));
      await page.evaluate(() => APP.screens.explore.onReply({ action: "EXP_LOG", ok: true, payload: { log: [], mistakes: [], exploration: { done: 0, total: 3 },
        lights: 0, level: 1, stars: 0, recap: { facts: [{ fact_id: "f1", text: "你選對了同高的桿子" }], source: "rule" } } }));
      await page.waitForSelector("#modal .exp-recap");
      await page.clock.runFor(100);
      out[w] = await page.evaluate(() => {
        const b = document.querySelector(".bubble"), m = document.querySelector("#modal .scroll");
        const shown = !!b && getComputedStyle(b).display !== "none" && b.getBoundingClientRect().width > 0;
        const r = shown && b.getBoundingClientRect(), q = m.getBoundingClientRect();
        return { shown, hit: !!shown && r.left < q.right && q.left < r.right && r.top < q.bottom && q.top < r.bottom };
      });
      await page.keyboard.press("Escape");
      await page.clock.runFor(100);
      out[w].after = await page.evaluate(() => { const b = document.querySelector(".bubble"); return !!b && getComputedStyle(b).display !== "none"; });
      await page.evaluate(() => APP.ui.closeBubble());
    }
    return [Object.values(out).every(o => !o.hit && o.after), out];
  },
  async w5b_check_panel_clear_of_bubble_wide_and_narrow(page) {  // 長老的登島對話框不能蓋住學徒檢查面板（960×600 與 600×600）
    const overlap = () => page.evaluate(() => {           // 對話框與按鍵提示（WASD）都不能蓋住面板
      const b = document.querySelector(".port-check");
      const box = n => { const r = n.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom].map(Math.round); };
      const hits = sel => { const a = document.querySelector(sel); if (!a || !b) return false;
        const r = a.getBoundingClientRect(), q = b.getBoundingClientRect();
        return r.width > 0 && r.left < q.right && q.left < r.right && r.top < q.bottom && q.top < r.bottom; };
      const k = document.querySelector(".keyhint");
      return { bubble: !!document.querySelector(".bubble"), panel: !!b, hit: hits(".bubble") || hits(".keyhint"),
        hitBubble: hits(".bubble"), key: !!k, k: k && box(k), q: b && box(b) };
    });
    const out = { 960: {}, 600: {} };
    const sizes = [[960, 600], [600, 600]];
    const say = t => page.evaluate(t => APP.ui.bubble("🧓 村長", t, { ok: "好", ms: 0 }), t);
    await island(page, "lab", "&landing=teach");
    await page.waitForSelector(".port-check [data-tc=start]");
    await say("這裡有 3 位村民想聽你講〈季節成因〉，每人想聽一個重點。講給他們聽，就能挑戰北邊的巨蟹守衛。");
    for (const [w, h] of sizes) { await page.setViewportSize({ width: w, height: h }); await page.clock.runFor(100); out[w].invite = await overlap(); }
    await page.click(".port-check [data-tc=start]");
    await page.waitForSelector(".port-check [data-tc=finish]");
    for (const [w, h] of sizes) { await page.setViewportSize({ width: w, height: h }); await page.clock.runFor(100); out[w].check = await overlap(); }
    await say("再一句話。");
    for (const [w, h] of sizes) { await page.setViewportSize({ width: w, height: h }); await page.clock.runFor(100); out[w].later = await overlap(); }
    await page.setViewportSize({ width: 960, height: 600 });
    const ok = out[600].invite.key && Object.values(out).every(o => o.invite.bubble && o.invite.panel && !o.invite.hit && o.check.panel && !o.check.hit && !o.later.hit);
    return [ok, out];
  },
  async w5_13_teach_check_null_shows_no_panel_keeps_goal(page) {  // W5-13：teach_check null → 不開面板、目標不變
    await island(page, "lab", "&landing=teach&tc=none");
    await spy(page);
    await page.waitForSelector(".port-check [data-tc=start]");
    const g0 = await page.evaluate(() => APP.screens.explore.debug().landing);
    await page.click(".port-check [data-tc=start]");
    await page.waitForFunction(() => !document.querySelector(".port-check"));
    await page.waitForTimeout(500);
    const g1 = await page.evaluate(() => APP.screens.explore.debug().landing);
    const t = await nextText(page);
    const panel = await page.evaluate(() => !!document.querySelector(".port-check, .tc-rule"));
    return [!panel && g1 && g1.goal_id === g0.goal_id && t.includes("學徒想幫村民搭棚"), { g0, g1, t, panel }];
  },
  async ac_jny_08_recap_text_only_and_late_result_ignored(page) {  // AC-JNY-08：回顧只有文字；遲到的結果不換畫面
    await island(page);
    const base = { log: [], mistakes: [], exploration: { done: 0, total: 3 }, lights: 0, level: 1, stars: 0 };
    await page.evaluate(b => APP.screens.explore.onReply({ action: "EXP_LOG", ok: true, payload: { ...b,
      recap: { facts: [{ fact_id: "f1", text: "<img src=x onerror=window.__xss=1>你選對了同高的桿子" }, { fact_id: "f2", text: "你改正了先後" }], source: "ai" } } }), base);
    await page.waitForSelector("#modal .exp-recap");
    const r = await page.evaluate(() => ({ li: [...document.querySelectorAll("#modal .exp-recap li")].map(n => n.textContent),
      img: !!document.querySelector("#modal .exp-recap img"), html: document.querySelector("#modal .exp-recap").innerHTML }));
    await page.evaluate(b => APP.screens.explore.onReply({ action: "EXP_LOG", ok: true, payload: { ...b,
      recap: { facts: [{ fact_id: "f9", text: "遲到的另一句" }], source: "ai" } } }), base);
    await page.waitForTimeout(300);
    const r2 = await page.evaluate(() => [...document.querySelectorAll("#modal .exp-recap li")].map(n => n.textContent));
    await page.keyboard.press("Escape");
    await page.evaluate(b => APP.screens.explore.onReply({ action: "EXP_LOG", ok: true, payload: { ...b, recap: null } }), base);
    await page.waitForSelector("#modal .exp-logstats");
    const none = await page.evaluate(() => document.querySelectorAll("#modal .exp-recap").length);
    const xss = await page.evaluate(() => !!window.__xss);
    return [r.li.length === 2 && r.li[0].startsWith("<img") && !r.img && !xss && !/<button|<a |<input/.test(r.html) && JSON.stringify(r2) === JSON.stringify(r.li) && none === 0,
      { r, r2, none }];
  },
  async ac_jny_08_recap_on_clear_and_late_clear_ignored(page) {
    await island(page);
    const clear = recap => ({ stars: 2, exploration: { done: 3, total: 3 }, lights: 4, level: 2, log: [], mistakes: [], feedback: [], recap });
    await inject(page, "EXP_CLEAR", clear({ facts: [{ fact_id: "f1", text: "你點亮了燈塔前的最後一題" }], source: "rule" }));
    await page.waitForSelector("#modal .exp-recap", { timeout: 30000 });
    const t1 = await page.evaluate(() => document.querySelector("#modal .exp-recap").textContent);
    await inject(page, "EXP_CLEAR", clear({ facts: [{ fact_id: "f2", text: "遲到的回顧" }], source: "ai" }));
    await page.waitForTimeout(8000);
    const t2 = await page.evaluate(() => [...document.querySelectorAll("#modal .exp-recap")].map(n => n.textContent));
    return [t1.includes("最後一題") && t2.length === 1 && t2[0] === t1, { t1, t2 }];
  },
  async w4b_guide_demo_shows_citation(page) {                     // I-13：探索中的示範走 EXP_GUIDE.line（intent_id demo，cite）
    await island(page);
    await inject(page, "EXP_GUIDE", { turn_id: 2, mode: "follow", memory: [],
      line: { intent_id: "demo", template_id: "d1", text: "看我把竿子插直，影子比較短。", source: "template", cite: "<i>國中自然 第三冊</i>" } });
    const r = await page.evaluate(() => { const g = document.querySelector(".exp-guide");
      return g && { t: g.textContent, i: !!g.querySelector("i"), tag: !!g.querySelector(".exp-demo") }; });
    await inject(page, "EXP_GUIDE", { turn_id: 3, mode: "follow", memory: [], line: { intent_id: "demo", template_id: "d2", text: "再看一次。", source: "ai", cite: null } });
    const n = await page.evaluate(() => document.querySelector(".exp-guide").textContent);
    return [r && r.tag && r.t.includes("示範") && r.t.includes("出處：<i>國中自然 第三冊</i>") && !r.i && !n.includes("出處"), { r, n }];
  },
  async w6_followup_followed_explanation_says_done_without_lights(page) {   // W6-3：已收到說明後的追問：「已跟著說明完成」，不加燈火
    await toFollowup(page);
    const out = {};
    for (const fe of [true, undefined]) {
      if (fe === undefined) { await page.keyboard.press("Escape"); await page.waitForTimeout(50); await toFollowup(page); }
      await page.evaluate(fe => { const d = APP.screens.explore.debug();
        const r = { encounter_id: d.enc.id, stage: "followup", verdict: "ok", lights: fe ? 0 : 1, text: "影子最短", correction: { correction: "正午太陽最高。", source: "課本" } };
        if (fe) r.followed_explanation = true;
        APP.mockEmit({ kind: "exp", type: "EXP_TALK", payload: r }); }, fe);
      await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "talkresult");
      out[String(fe)] = await page.evaluate(() => ({ t: document.querySelector(".exp-panel").textContent,
        done: (document.querySelector(".exp-followed") || {}).textContent || null, gain: !!document.querySelector(".exp-panel .exp-gain") }));
    }
    const a = out["true"], b = out["undefined"];
    return [a.done === "已跟著說明完成" && !a.gain && a.t.includes("正午太陽最高") && b.done === null && b.gain, out];
  },
  async lab_text_and_options_are_readable(page) {                  // SPEC-UI §7.1「盤面的資訊層次」5：真實樣式下的對比與陰影
    await island(page);
    await approach(page, await labVillager(page));
    const look = () => page.evaluate(() => {
      const rgb = c => (c.match(/[\d.]+/g) || []).map(Number);
      const lum = c => { const [r, g, b] = c.map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
      const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + .05) / (y + .05); };
      const PAPER = [239, 220, 178];                            // 卡紙最深的一端
      const over = n => { for (let m = n; m && !m.classList.contains("cardx"); m = m.parentElement) { const c = rgb(getComputedStyle(m).backgroundColor);
        if (c.length && (c.length === 3 || c[3] === 1)) return c.slice(0, 3); } return PAPER; };
      const card = document.querySelector(".exp-panel .cardx") || document.querySelector(".cardx");
      const btns = [...card.querySelectorAll(".btn")];
      const words = [...card.querySelectorAll(".lab-prompt,.lab-context,.lab-step,.lab-note,.lab-verdict,.lab-delta,.lab-opt,.lab-pick,.btn.ghost")];
      const m = card.querySelector(".lab-morning");
      return { n: btns.length, shadow: btns.filter(b => getComputedStyle(b).textShadow !== "none").map(b => b.textContent),
        low: words.map(w => [w.textContent.slice(0, 12), ratio(rgb(getComputedStyle(w).color).slice(0, 3), over(w))]).filter(x => x[1] < 4.5),
        morning: m ? ratio(rgb(getComputedStyle(m).stroke).slice(0, 3), PAPER) : null, words: words.length,
        on: [...card.querySelectorAll(".lab-opt.on")].map(b => getComputedStyle(b).fontWeight), off: [...card.querySelectorAll(".lab-opt.ghost")].map(b => getComputedStyle(b).fontWeight) };
    });
    const choice = await look();
    await page.click(".exp-panel [data-labpath=solo_lab]");
    await page.waitForSelector(".exp-panel [data-choice]");
    await page.click(".exp-panel [data-choice]");
    await page.waitForTimeout(400);
    const predict = await look();
    const fold = [];                                              // 6：常見的矮視窗不用捲動就能作答
    for (const [width, height] of [[1366, 768], [1280, 720]]) {
      await page.setViewportSize({ width, height });
      await page.waitForTimeout(200);
      fold.push(await page.evaluate(() => { const c = document.querySelector(".exp-panel .cardx").getBoundingClientRect();
        return ["[data-choice]", "[data-level]", "[data-tab=lock]"].every(q => document.querySelector(".exp-panel " + q).getBoundingClientRect().bottom <= c.bottom); }));
    }
    const good = x => x.n > 0 && !x.shadow.length && !x.low.length;
    return [good(choice) && good(predict) && predict.morning >= 3 && predict.on.length === 1 && Number(predict.on[0]) >= 700
      && predict.off.length > 0 && predict.off.every(w => Number(w) < 700) && fold.every(Boolean), { fold, choice, predict }];
  },
};

require("./clocked").run(CASES, { gl: true, noRender: true, viewport: { width: 960, height: 600 },
  warmup: page => island(page) });     // 瀏覽器與 GPU 行程啟動不算在第一案（chooser_three_paths_and_esc 偶發超時）
