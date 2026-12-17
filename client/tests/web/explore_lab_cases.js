/* 探險畫面接上日影盤（client/web/js/screens/explore.js ＋ mock_explore.js 的 &preset=lab）：SPEC-UI §7、§7.1；SPEC-JOURNEY §1。
 * 用法：node explore_lab_cases.js REPO → stdout 一行 JSON {案例名: {ok, detail, ms}}；由 client/tests/test_lab_web.py 逐案斷言。
 * 時間全部走暫停的假時鐘（clocked.js）：等待是「條件成立為止」，不等牆上時間；ONLY=案例名 只跑一案。 */
"use strict";
const path = require("path");

const REPO = process.argv[2];
const URL = preset => "file://" + path.join(REPO, "client/web/index.html") + "?mock&user=alice&mode=explore" + (preset ? "&preset=" + preset : "");

async function island(page, preset = "lab") {
  await page.goto(URL(preset), { timeout: 30000 });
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

const CASES = {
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
    return [focus && moved < 1e-6 && /你的旗：晨線內，答對/.test(reveal)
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
};

require("./clocked").run(CASES, { gl: true, noRender: true, viewport: { width: 960, height: 600 },
  warmup: page => island(page) });     // 瀏覽器與 GPU 行程啟動不算在第一案（chooser_three_paths_and_esc 偶發超時）
