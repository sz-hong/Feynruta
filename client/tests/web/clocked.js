/* 瀏覽器案例的共用執行器：時間全部走 Playwright 的假時鐘（page.clock，安裝後立即暫停），不等牆上時間。
 *
 * - 頁面的 setTimeout／rAF／Date／performance 都是假的；只有我們推進（runFor）時頁面才前進，
 *   所以負載高低不影響結果（重連、動畫、mock 的延遲回覆都照同一個節奏）。
 * - 等待一律是「條件成立為止」：每檢查一次條件就推進一小步假時間（STEP_MS），有假時間上限，到了就失敗並說明在等什麼。
 * - 每個案例真實時間上限 CASE_CAP_MS；整個瀏覽器只啟動一次。
 */
"use strict";
const { chromium } = require("playwright");

const STEP_MS = 50;                 // 每次推進的假時間（約 3 個畫面）
const FAKE_CAP_MS = 30000;          // 一次等待最多推進的假時間
const CASE_CAP_MS = process.env.SHOT_DIR ? 300000 : 25000;          // 每個案例的真實時間上限
const SHOT_DIR = process.env.SHOT_DIR || "";   // 目視檢查用：每案結束時截圖（此時照常畫 3D，不套 noRender）

/** 讓 page 的等待與點擊都由假時鐘驅動。回傳同一個 page（方法被換掉）。 */
function clocked(page, opts = {}) {
  const goto = page.goto.bind(page);
  page.goto = async (url, o) => {
    const r = await goto(url, o);
    if (opts.noRender && !SHOT_DIR)               // 不畫 3D（swiftshader 一格要數百 ms）；遊戲邏輯、DOM 與標籤照常每格更新
      await page.evaluate(() => { if (window.APP && APP.gfx) APP.gfx.render = () => {}; });
    // 載入畫面靠 setTimeout 淡出（world.js hideLoading）：推進假時間直到它真的移除，否則會擋住點擊
    await until(() => page.evaluate(() => !document.getElementById("loading")), "#loading 移除", 5000);
    return r;
  };
  const real = { waitForSelector: page.waitForSelector.bind(page), click: page.click.bind(page), fill: page.fill.bind(page) };
  page.__waits = [];                 // 每次等待的 {what, steps, ms}：案例失敗或超過上限時附在結果裡，看得出慢在哪一步
  async function until(check, what, capMs = FAKE_CAP_MS) {
    const rec = { what: String(what).slice(0, 60), steps: 0, ms: 0 }, t0 = Date.now();
    page.__waits.push(rec);
    try {
      for (let t = 0; ; t += STEP_MS) {
        rec.steps++;
        if (await check()) return;
        if (t >= capMs) throw new Error(`等待逾時（假時間 ${capMs} ms）：${what}`);
        await page.clock.runFor(STEP_MS);
      }
    } finally { rec.ms = Date.now() - t0; }
  }
  const present = async sel => {
    const loc = page.locator(sel).first();
    return (await page.locator(sel).count()) > 0 && await loc.isVisible().catch(() => false);
  };
  page.until = until;
  page.waitForSelector = async (sel, opts = {}) => until(() => present(sel), sel, opts.timeout ? Math.max(opts.timeout, 5000) : FAKE_CAP_MS);
  page.waitForFunction = async (fn, arg, opts = {}) => until(() => page.evaluate(fn, arg).then(Boolean), String(fn).slice(0, 120),
    opts && opts.timeout ? Math.max(opts.timeout, 5000) : FAKE_CAP_MS);
  page.waitForTimeout = ms => page.clock.runFor(ms);          // 只推進假時間
  page.click = async (sel, opts) => { await page.waitForSelector(sel); await real.click(sel, { timeout: 5000, ...(opts || {}) }); await page.clock.runFor(0); };
  page.fill = async (sel, text) => { await page.waitForSelector(sel); await real.fill(sel, text, { timeout: 5000 }); };
  return page;
}

const START_MS = 1000;              // 案例開始時頁面的假時間
const FAR_MS = 1e13;                // 暫停目標：遠大於任何真實延遲（約 300 年）

/** 裝假時鐘並暫停在 START_MS，與真實經過的時間無關：
 *  install 之後時鐘照真實時間走，pauseAt 只能往前，所以先暫停到遠方（空白頁，沒有計時器會被觸發），
 *  再把系統時間撥回 START_MS（setSystemTime 不觸發計時器，暫停狀態不變）。 */
async function setupClock(page) {
  await page.clock.install({ time: 0 });
  await page.clock.pauseAt(FAR_MS);
  await page.clock.setSystemTime(START_MS);
}

/** 依序跑 CASES；每案全新頁面（假時鐘先裝好並暫停），opts.prepare(page) 在案例前執行。輸出 {名: {ok, detail, ms}}。 */
async function run(CASES, opts = {}) {
  const only = process.env.ONLY;
  const browser = await chromium.launch({ args: opts.gl ? ["--use-gl=swiftshader", "--enable-unsafe-swiftshader"] : [] });
  const out = {};
  if (opts.warmup) {                 // 瀏覽器、GPU 行程與第一次載入的一次性成本放在案例上限之外（不是案例本身的工作）
    let w = null;
    try {
      w = clocked(await browser.newPage({ viewport: opts.viewport || { width: 960, height: 600 }, deviceScaleFactor: 1 }), opts);
      await setupClock(w);
      await opts.warmup(w);
    } catch (e) { process.stderr.write(`warmup: ${String(e).slice(0, 300)}\n`); }
    if (w) await w.close().catch(() => {});
  }
  for (const [name, fn] of Object.entries(CASES)) {
    if (only && name !== only) continue;
    let page = null;
    try {                            // 設定失敗（開頁、裝時鐘）只算這一案失敗，不拖垮整個檔案
      page = clocked(await browser.newPage({ viewport: opts.viewport || { width: 960, height: 600 }, deviceScaleFactor: 1, ...(opts.hasTouch ? { hasTouch: true } : {}) }), opts);
      page.setDefaultTimeout(10000);
      await setupClock(page);
    } catch (e) {
      out[name] = { ok: false, detail: `案例設定失敗：${String(e).slice(0, 1000)}`, ms: 0 };
      if (page) await page.close().catch(() => {});
      continue;
    }
    const errors = [];
    page.on("pageerror", e => errors.push(String(e)));
    const t0 = Date.now();
    let cap;
    try {
      if (opts.prepare) await opts.prepare(page);
      const capMs = Math.max(CASE_CAP_MS, fn.capMs || 0);              // 長時間遊戲時間的案例可以自己放寬（fn.capMs）
      const capped = new Promise((_, rej) => { cap = setTimeout(() => rej(new Error(`超過每案上限 ${capMs} ms`)), capMs); });
      const [ok, detail] = await Promise.race([fn(page), capped]);
      out[name] = { ok: !!ok && !errors.length, detail: errors.length ? { errors, detail } : detail };
      if (SHOT_DIR) { await page.clock.runFor(100); await page.screenshot({ path: require("path").join(SHOT_DIR, name + ".png") }); }
    } catch (e) {
      out[name] = { ok: false, detail: String(e).slice(0, 1500), errors };
    }
    if (!out[name].ok) out[name].waits = [...page.__waits].sort((a, b) => b.ms - a.ms).slice(0, 6);
    clearTimeout(cap);
    out[name].ms = Date.now() - t0;
    await page.close().catch(() => {});
  }
  await browser.close();
  process.stdout.write(JSON.stringify(out));
}

module.exports = { clocked, run, setupClock, STEP_MS, CASE_CAP_MS, START_MS };
