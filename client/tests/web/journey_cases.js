/* AC-JNY-01 visual clause (SPEC-JOURNEY §1, §5): the first goal on a first visit does not give away zone 3.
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
};

require("./clocked").run(CASES, { gl: true, noRender: true, viewport: { width: 960, height: 600 },
  warmup: page => firstLanding(page).catch(() => null) });
