/* AC-JNY-01 visual clause (SPEC-JOURNEY §1, §5): the first goal on a first visit does not give away zone 3.
 * AC-JNY-03 page clause ("無第二個彈窗"): a director card arriving while an encounter card (a correction, follow-up or
 * probe lives there) is open is not stacked; it shows once when that card closes, and not after a reconnect.
 * Usage: node journey_cases.js REPO → one JSON line {case: {ok, detail, ms}}; asserted case by case by
 * client/tests/test_journey_web.py. Time runs on the paused fake clock (clocked.js). ONLY=<case> runs one case. */
"use strict";
const path = require("path");

const REPO = process.argv[2];
const URL = (preset, extra = "") => "file://" + path.join(REPO, "client/web/index.html") + "?mock&user=alice&mode=explore" + (preset ? "&preset=" + preset : "") + extra;

async function firstLanding(page, preset = "") {
  await page.goto(URL(preset), { timeout: 30000 });
  await page.waitForFunction(() => { const d = APP.screens.explore && APP.screens.explore.debug(); return d && d.world && d.isle && !d.cutscene; }, null, { timeout: 15000 });
  await page.waitForSelector(".bubble");
  return page.evaluate(() => {
    const w = APP.screens.explore.debug().world;
    const names = z => [z.title, z.name, z.boss_name, z.gate].filter(s => typeof s === "string" && s.length > 1);
    const later = w.zones.slice(2).flatMap(names);
    const zone3Enc = w.encounters.filter(e => e.zone >= 2).map(e => e.encounter_id);
    const zone3Concepts = [...new Set(w.encounters.filter(e => e.zone >= 2 && e.concept_name).map(e => e.concept_name))]
      .filter(c => !w.encounters.some(e => e.zone < 2 && e.concept_name === c));
    const texts = [...document.querySelectorAll(".bubble, .hint, .banner, .exp-director, .exp-guide")].map(n => n.textContent);
    return { first: !!w.first_visit, z0: names(w.zones[0]), later, zone3Enc, zone3Concepts, texts,
      elder: [...document.querySelectorAll(".bubble")].map(n => n.textContent).find(t => t.includes("村長")) || null };
  });
}

const DIRECTOR = { suggestion_id: "s1", intent: "next", reason_key: "director.fallback", text: "依你目前的紀錄，沿用下一步建議。",
  option_id: null, point_id: null };
async function openFlower(page) {
  await page.evaluate(() => { document.querySelectorAll(".bubble").forEach(n => n.remove()); });
  const id = await page.evaluate(() => APP.screens.explore.debug().world.encounters.find(e => e.kind === "flower" && e.zone === 0).encounter_id);
  await page.evaluate(id => APP.screens.explore.debugWarp(id), id);
  await page.waitForFunction(id => APP.screens.explore.debug().near === id, id, { timeout: 5000 });
  await page.keyboard.press("Enter");
  await page.waitForFunction(() => APP.screens.explore.debug().enc, null, { timeout: 5000 });
}
const cards = page => page.evaluate(() => document.querySelectorAll(".exp-director").length);
const inject = (page, type, payload) => page.evaluate(([t, p]) => APP.screens.explore.onExp({ type: t, payload: p }), [type, payload]);

const CASES = {
  async ac_jny_01_first_goal_names_zone_one_and_not_zone_three(page) {
    const r = await firstLanding(page);
    const all = r.texts.join("\n");
    const leaks = [...r.later, ...r.zone3Enc, ...r.zone3Concepts].filter(s => all.includes(s));
    return [r.first && !!r.elder && r.z0.some(s => r.elder.includes(s)) && leaks.length === 0 && r.later.length > 0,
      { elder: r.elder, leaks, z0: r.z0, later: r.later, texts: r.texts }];
  },
  async ac_jny_01_first_goal_has_no_input_to_type(page) {         // §1: the first goal needs no typing
    await firstLanding(page);
    const inputs = await page.evaluate(() => [...document.querySelectorAll(".bubble input, .bubble textarea")].length);
    await page.click(".bubble button");                          // one tap closes it
    await page.waitForTimeout(500);
    const left = await page.evaluate(() => [...document.querySelectorAll(".bubble")].map(n => n.textContent).filter(t => t.includes("村長")).length);
    return [inputs === 0 && left === 0, { inputs, left }];
  },
  async ac_jny_03_director_card_waits_for_the_open_card_then_shows_once(page) {
    await firstLanding(page);
    await openFlower(page);
    await inject(page, "EXP_DIRECTOR", { ...DIRECTOR, suggestion_id: "s1" });
    await inject(page, "EXP_DIRECTOR", { ...DIRECTOR, suggestion_id: "s2", text: "去看看下一位村民。" });
    const during = await cards(page);
    await page.keyboard.press("Escape");                          // the encounter card closes
    await page.waitForFunction(() => !APP.screens.explore.debug().enc, null, { timeout: 5000 });
    const after = await cards(page);
    const text = await page.evaluate(() => (document.querySelector(".exp-director") || {}).textContent || "");
    await page.waitForTimeout(500);
    const later = await cards(page);
    return [during === 0 && after === 1 && later === 1 && text.includes("下一位村民"), { during, after, later, text }];
  },
  async ac_jny_03_reconnect_does_not_bring_back_a_held_card(page) {
    await firstLanding(page);
    await openFlower(page);
    await inject(page, "EXP_DIRECTOR", DIRECTOR);
    const world = await page.evaluate(() => APP.screens.explore.debug().world);
    await inject(page, "EXP_WORLD", world);                        // a reconnect rebuilds the island
    await page.waitForFunction(() => { const d = APP.screens.explore.debug(); return d.isle && !d.enc; }, null, { timeout: 15000 });
    await page.waitForTimeout(500);
    const n = await cards(page);
    return [n === 0, { n }];
  },
};

require("./clocked").run(CASES, { gl: true, noRender: true, viewport: { width: 960, height: 600 },
  warmup: page => firstLanding(page).catch(() => null) });
