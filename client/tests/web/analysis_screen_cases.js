/* 個人學習分析放進三個畫面：島上航海日誌（EXP_LOG）、通關（EXP_CLEAR）、圖書塔（歷程 expedition_analysis、
 * 重播 visits[].expedition.analysis）。SPEC-UI §7「回港與圖書塔」、SPEC-EXP-LEARN §6。
 * 用法：node analysis_screen_cases.js FIXTURES.json REPO。 */
"use strict";
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const FX = JSON.parse(fs.readFileSync(process.argv[2], "utf-8"));
const REPO = process.argv[3];
const URL = q => "file://" + path.join(REPO, "client/web/index.html") + "?mock&user=alice" + q;

async function island(page) {
  await page.goto(URL("&mode=explore&preset=solo"), { timeout: 30000 });
  await page.waitForFunction(() => { const d = APP.screens.explore && APP.screens.explore.debug(); return d && d.world && d.isle && !d.cutscene; }, null, { timeout: 20000 });
}
async function library(page) {
  await page.goto(URL(""), { timeout: 30000 });
  await page.waitForFunction(() => APP.api && APP.store && APP.store.state, null, { timeout: 20000 });
  await page.evaluate(() => APP.api.showScreen("learning"));
  await page.waitForFunction(() => APP.store.learning && APP.store.learning.profile, null, { timeout: 20000 });
}
const LOG = (analysis) => ({ log: [{ encounter_id: "x1", kind: "monster", qtype: "fog", verdict: "ok", level: 2, prompt: "舊題目一", lights: 2 }],
  mistakes: [], lights: 3, level: 1, exploration: { done: 1, total: 10 }, cleared: false, stars: null, feedback: [], ...(analysis !== undefined ? { analysis } : {}) });

const CASES = {
  async island_log_shows_analysis_and_island_totals(page) {
    await island(page);
    await page.evaluate(l => APP.screens.explore.onReply({ action: "EXP_LOG", ok: true, payload: l }), LOG(FX.rich));
    await page.waitForSelector("#modal .an-panel");
    const r = await page.evaluate(() => ({ first: document.querySelector("#modal .an-first").innerText,
      island: document.querySelector("#modal .an-island").textContent, rows: document.querySelectorAll("#modal .exp-logrow").length }));
    return [r.first.includes("1/1") && r.island.includes("全島燈火") && r.rows === 1, r];
  },
  async island_log_old_report_without_analysis(page) {
    await island(page);
    await page.evaluate(l => APP.screens.explore.onReply({ action: "EXP_LOG", ok: true, payload: l }), LOG(undefined));
    await page.waitForSelector("#modal .exp-logrow");
    const r = await page.evaluate(() => ({ an: document.querySelectorAll("#modal .an-panel").length, rows: document.querySelectorAll("#modal .exp-logrow").length }));
    return [r.an === 0 && r.rows === 1, r];
  },
  async clear_screen_truncated_analysis(page) {
    await island(page);
    await page.evaluate(a => APP.screens.explore.onExp({ type: "EXP_CLEAR", payload: { stars: 2, exploration: { done: 8, total: 10 }, lights: 9, level: 2,
      log: [], mistakes: [], feedback: [], analysis: a } }), FX.truncated);
    await page.waitForSelector("#modal .an-panel", { timeout: 30000 });      // 通關過場約 6.4 秒後才開紀錄
    await page.click("#modal details.an-more summary");
    const t = await page.evaluate(() => document.querySelector("#modal .an-panel").textContent);
    return [t.includes("明細太多") && t.includes("21/32"), t.slice(0, 400)];
  },
  async library_profile_lists_analysis_per_pack(page) {
    await library(page);
    await page.evaluate(([rich, empty]) => {
      APP.store.learning.profile.learner_model.expedition_analysis = { "jh-science-seasons": rich, "pk-two": empty };
    }, [FX.rich, FX.empty]);
    await page.click(".scroll .tabs .tab >> text=歷程");
    await page.waitForSelector(".scroll .an-panel");
    const r = await page.evaluate(() => [...document.querySelectorAll(".scroll .an-panel")].map(n => n.querySelector(".an-first").innerText));
    return [r.length === 2 && r[0].includes("1/1") && (r[1].match(/尚無資料/g) || []).length === 3, r];
  },
  async library_profile_without_analysis_still_renders(page) {
    await library(page);
    await page.evaluate(() => { delete APP.store.learning.profile.learner_model.expedition_analysis; });
    await page.click(".scroll .tabs .tab >> text=歷程");
    await page.waitForSelector(".scroll .body");
    const r = await page.evaluate(() => ({ an: document.querySelectorAll(".scroll .an-panel").length, text: document.querySelector(".scroll .body").textContent.includes("概念地圖") }));
    return [r.an === 0 && r.text, r];
  },
  async library_replay_visit_analysis_and_old_visit(page) {
    await library(page);
    await page.evaluate(([rich, xss]) => APP.screens.learning.onReplay({ mode: "expedition", pack_id: "jh-science-seasons", visits: [
      { ended_at: "2026-12-10T10:00:00", stars: 2, xp: 9, expedition: { cleared: true, exploration: { done: 8, total: 10 }, analysis: rich }, log: [] },
      { ended_at: "2026-12-11T10:00:00", stars: 0, xp: 2, expedition: { exploration: { done: 1, total: 10 }, analysis: xss }, log: [] },
      { ended_at: "2026-11-01T10:00:00", stars: 1, xp: 4, expedition: { exploration: { done: 3, total: 10 } }, log: [{ verdict: "ok", level: 2, prompt: "舊報告的題目" }] }] }), [FX.rich, FX.xss]);
    await page.waitForSelector(".scroll .an-panel");
    const r = await page.evaluate(() => ({ an: document.querySelectorAll(".scroll .an-panel").length, old: document.querySelector(".scroll").textContent.includes("舊報告的題目"),
      imgs: document.querySelectorAll(".scroll .an-panel img").length, pwned: window.__pwned }));
    return [r.an === 2 && r.old && r.imgs === 0 && r.pwned === undefined, r];
  },
};

(async () => {
  const only = process.env.ONLY;
  const browser = await chromium.launch({ args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader"] });
  const out = {};
  for (const [name, fn] of Object.entries(CASES)) {
    if (only && name !== only) continue;
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    page.setDefaultTimeout(15000);
    const errors = [];
    page.on("pageerror", e => errors.push(String(e)));
    try {
      const [ok, detail] = await fn(page);
      out[name] = { ok: !!ok && !errors.length, detail: errors.length ? { errors, detail } : detail };
    } catch (e) {
      out[name] = { ok: false, detail: String(e).slice(0, 1200), errors };
    }
    await page.close();
  }
  await browser.close();
  process.stdout.write(JSON.stringify(out));
})();
