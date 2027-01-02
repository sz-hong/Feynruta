/* clocked.js 自己的案例：假時鐘的設定不能依賴真實經過的時間，設定失敗只算那一案失敗。
 * 做法：在載入 clocked.js 之前把 chromium.launch 包一層——每次 clock.install 之後故意等 1.5 秒真實時間
 * （模擬高負載），第二頁的 install 直接丟錯（模擬設定失敗）。用法：node clocked_cases.js → stdout 一行 JSON。 */
"use strict";
const pw = require("playwright");

const GAP_MS = 1500;
let pages = 0;
const launch = pw.chromium.launch.bind(pw.chromium);
pw.chromium.launch = async (...a) => {
  const browser = await launch(...a);
  const newPage = browser.newPage.bind(browser);
  browser.newPage = async (...b) => {
    const page = await newPage(...b);
    const n = ++pages;
    const install = page.clock.install.bind(page.clock);
    page.clock.install = async o => {
      if (n === 2) throw new Error("模擬：第二頁的假時鐘裝不起來");
      await install(o);
      await new Promise(r => setTimeout(r, GAP_MS));        // install 與暫停之間經過超過 1 秒真實時間
    };
    return page;
  };
  return browser;
};

const CASES = {
  async paused_after_slow_setup(page) {
    const t0 = await page.evaluate(() => { window.__fired = false; setTimeout(() => { window.__fired = true; }, 10); return Date.now(); });
    await new Promise(r => setTimeout(r, 100));             // 真實時間過了 100 ms，假時鐘仍暫停
    const r = await page.evaluate(() => ({ t1: Date.now(), fired: window.__fired }));
    await page.clock.runFor(20);
    const after = await page.evaluate(() => ({ t: Date.now(), fired: window.__fired }));
    return [t0 === 1000 && r.t1 === t0 && !r.fired && after.t === t0 + 20 && after.fired, { t0, r, after }];
  },
  async setup_throws_here(page) { return [true, "不該跑到這裡"]; },
  async later_case_still_runs(page) { return [await page.evaluate(() => typeof Date.now() === "number"), "ok"]; },
};

require("./clocked").run(CASES, {});
