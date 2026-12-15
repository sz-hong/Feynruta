/* 個人學習分析畫面（client/web/js/explore/analysis.js）：SPEC-UI §7「回港與圖書塔」、SPEC-EXP-LEARN §3.2、§3.5、§6。
 * 用法：node analysis_cases.js FIXTURES.json → stdout 一行 JSON {案例名: {ok, detail}}。
 * FIXTURES 由 client/tests/analysis_fixtures.py 以 Server 的 build_analysis 產生（rich、empty、truncated、xss）。 */
"use strict";
const fs = require("fs");
const path = require("path");

const HARNESS = "file://" + path.resolve(__dirname, "analysis_harness.html");
const FX = JSON.parse(fs.readFileSync(process.argv[2], "utf-8"));
const NAMES = { c1: "季節成因", c2: "太陽高度" };

async function mount(page, a, opts = {}) {
  await page.evaluate(([a, names, o]) => {
    const root = document.getElementById("root");
    root.innerHTML = "";
    const n = APP.expAnalysis.render(a, { conceptName: id => names[id] || id, ...o });
    if (n) root.append(n);
    window.mounted = !!n;
  }, [a, NAMES, opts]);
}
const first = page => page.evaluate(() => { const f = document.querySelector("#root .an-first"); return f ? f.innerText : null; });
const more = page => page.evaluate(() => { const d = document.querySelector("#root details.an-more"); return d ? { open: d.open, text: d.textContent } : null; });

const CASES = {
  async first_screen_success_correction_next(page) {
    await mount(page, FX.rich);
    const t = await first(page);
    const m = await more(page);
    const rows = await page.evaluate(() => [...document.querySelectorAll("#root .an-first .an-line")].map(n => n.dataset.k));
    return [t && t.includes("季節成因") && t.includes("1/1") && t.includes("太陽高度") && t.includes("修正")
      && t.includes("上次用了提示才完成") && JSON.stringify(rows) === JSON.stringify(["success", "correction", "next"])
      && m && m.open === false, { t, rows, m }];
  },
  async expand_shows_denominators_sources_transfer_d1d7_participation(page) {
    await mount(page, FX.rich);
    await page.click("#root details.an-more summary");
    const m = await more(page);
    const t = m.text;
    return [m.open && t.includes("獨立首答") && t.includes("1/2（50%）") && t.includes("提示卷 1 次") && t.includes("無提示遷移")
      && t.includes("D1／D7") && t.includes("個人參與") && /D1／D7[^]*尚無資料/.test(t) && /個人參與[^]*尚無資料/.test(t), t];
  },
  async empty_values_say_no_data_never_zero(page) {
    await mount(page, FX.empty);
    await page.click("#root details.an-more summary");
    const r = await page.evaluate(() => ({ first: document.querySelector("#root .an-first").innerText,
      vals: [...document.querySelectorAll("#root .an-val")].map(n => n.textContent) }));
    return [r.vals.length >= 7 && r.vals.every(v => v === "尚無資料") && !/0\/0|0%/.test(r.first) && (r.first.match(/尚無資料/g) || []).length === 3, r];
  },
  async truncated_envelope_renders_with_note(page) {
    await mount(page, FX.truncated);
    await page.click("#root details.an-more summary");
    const r = await page.evaluate(() => ({ text: document.getElementById("root").textContent, err: null }));
    return [r.text.includes("明細太多") && r.text.includes("21/32"), r.text.slice(0, 600)];
  },
  async old_report_without_analysis_renders_nothing(page) {
    const out = [];
    for (const a of [undefined, null, {}, { version: 99 }, "x", { overall: null, concepts: "bad" }]) {
      await mount(page, a);
      out.push(await page.evaluate(() => ({ mounted: window.mounted, text: document.getElementById("root").textContent })));
    }
    const [u, n, e, v99, s, bad] = out;
    return [out.every(o => !o.mounted && o.text === ""), out];
  },
  async island_totals_listed_separately(page) {
    await mount(page, FX.rich, { island: { total: 37, goals: [20, 50, 90], reached: 1 } });
    const r = await page.evaluate(() => {
      const isl = document.querySelector("#root .an-island");
      return { isl: isl && isl.textContent, inFirst: !!document.querySelector("#root .an-first .an-island") };
    });
    await mount(page, FX.rich, { island: null });
    const none = await page.evaluate(() => { const isl = document.querySelector("#root .an-island"); return isl && isl.textContent; });
    await mount(page, FX.rich, {});
    const omitted = await page.evaluate(() => document.querySelectorAll("#root .an-island").length);   // 圖書塔跨趟：沒有島，不列
    return [r.isl && r.isl.includes("全島") && r.isl.includes("37") && !r.inFirst && none && none.includes("尚無資料") && omitted === 0, { r, none, omitted }];
  },
  async xss_concept_id_renders_as_text(page) {
    await mount(page, FX.xss);
    await page.click("#root details.an-more summary");
    const r = await page.evaluate(() => ({ imgs: document.querySelectorAll("#root img").length, pwned: window.__pwned,
      text: document.getElementById("root").textContent.includes("<img src=x") }));
    return [r.imgs === 0 && r.pwned === undefined && r.text, r];
  },
  async summary_is_keyboard_reachable(page) {
    await mount(page, FX.rich);
    await page.focus("#root details.an-more summary");
    await page.keyboard.press("Enter");
    const open = await page.evaluate(() => document.querySelector("#root details.an-more").open);
    return [open, { open }];
  },
  // QA 安全審查（Low）：APP.ui.esc 也要跳脫單引號，放進單引號屬性時不能跳出屬性
  async esc_escapes_single_quote_in_attribute_context(page) {
    const name = `'>"<img src=x onerror=window.__pwned=1>`;
    const r = await page.evaluate(n => {
      const root = document.getElementById("root");
      root.innerHTML = `<span id="who" title='${APP.ui.esc(n)}'>x</span>`;
      return { imgs: root.querySelectorAll("img").length, title: (document.getElementById("who") || {}).title,
        quote: APP.ui.esc("'"), all: APP.ui.esc(`&<>"'`) };
    }, name);
    await page.clock.runFor(100);
    const pwned = await page.evaluate(() => window.__pwned);
    return [r.imgs === 0 && r.title === name && r.quote === "&#39;" && r.all === "&amp;&lt;&gt;&quot;&#39;" && pwned === undefined, { ...r, pwned }];
  },
};

require("./clocked").run(CASES, { prepare: page => page.goto(HARNESS) });
