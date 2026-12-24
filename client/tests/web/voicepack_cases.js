/* G11 語音套件的安裝畫面（PM-15；ADR-0002 §11）。整頁 mock：index.html?mock&user=alice（港口）＋&voicepack=1。
 * 用法：node voicepack_cases.js <repo> → stdout 一行 JSON；ONLY=案例名 只跑一案；SHOT_DIR=目錄 存截圖。 */
"use strict";
const path = require("path");
const REPO = process.argv[2] || path.resolve(__dirname, "../../..");
const URL = extra => "file://" + path.join(REPO, "client/web/index.html") + "?mock&user=alice" + (extra || "");

async function harbor(page, extra) {
  await page.addInitScript(() => { try { localStorage.setItem("feyn.logbook.folded", "0"); } catch (e) { /* 忽略 */ } });
  await page.goto(URL(extra), { timeout: 30000 });
  await page.waitForFunction(() => APP.store && APP.store.screen === "lobby" && document.querySelector(".logbook"), null, { timeout: 20000 });
  await page.clock.runFor(300);
}
async function openPack(page, extra) {
  await harbor(page, "&voicepack=1" + (extra || ""));
  await page.click("[data-voicepack=entry]");
  await page.waitForFunction(() => document.querySelector("#modal.open .vpack .vpack-facts"));
}
const P = page => page.evaluate(() => ({ ...APP.mockVoicePack, text: (document.querySelector("#modal .vpack") || {}).textContent || "" }));
const reach = (page, sel) => page.evaluate(sel => { const n = document.querySelector(sel); if (!n) return false;
  const r = n.getBoundingClientRect(); const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return r.width > 0 && r.top >= 0 && r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth && !!hit && (hit === n || n.contains(hit)); }, sel);

const CASES = {
  async vp_setting_off_has_no_entry(page) {
    await harbor(page, "");
    const r = await page.evaluate(() => { const b = document.querySelector("[data-voicepack=entry]");
      return { exists: !!b, shown: !!b && !b.hidden && b.getBoundingClientRect().width > 0, st: APP.voicePack.state() }; });
    return [!r.shown && r.st === null, r];
  },
  async vp_install_screen_shows_sizes_space_and_offline_way_at_960_and_600(page) {
    const out = {};
    for (const [w, h] of [[960, 600], [600, 600]]) {
      await page.setViewportSize({ width: w, height: h });
      await openPack(page);
      await page.click("#modal .vpack-offline summary");
      await page.clock.runFor(100);
      await page.evaluate(() => document.querySelector("#modal .vpack-offline summary").scrollIntoView({ block: "start" }));
      if (process.env.SHOT_DIR) {
        await page.evaluate(() => { document.querySelector("#modal .vpack-offline").open = false; document.querySelector("#modal .scroll").scrollTop = 0; });
        await page.screenshot({ path: path.join(process.env.SHOT_DIR, `vp_install_${w}x${h}.png`) });
        await page.evaluate(() => { document.querySelector("#modal .vpack-offline").open = true; document.querySelector("#modal .vpack-offline").scrollIntoView({ block: "start" }); });
        await page.screenshot({ path: path.join(process.env.SHOT_DIR, `vp_install_offline_${w}x${h}.png`) });
      }
      const p = await P(page);
      const geo = await page.evaluate(() => {
        const s = document.querySelector("#modal .scroll"), r = s.getBoundingClientRect();
        const wide = [...s.querySelectorAll("*")].filter(n => n.getBoundingClientRect().right > r.right + 1 || n.getBoundingClientRect().left < r.left - 1).map(n => n.className || n.tagName);
        return { inView: r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight, wide, hscroll: s.scrollWidth > s.clientWidth + 1 };
      });
      await page.evaluate(() => { document.querySelector("#modal .scroll").scrollTop = 0; });
      await page.evaluate(() => document.querySelector("[data-voicepack=install]").scrollIntoView({ block: "nearest" }));
      const btn = await reach(page, "[data-voicepack=install]");
      out[w] = { geo, btn, text: p.text.slice(0, 400) };
      await page.goto("about:blank");
    }
    const ok = Object.values(out).every(o => o.btn && o.geo.inView && !o.geo.wide.length && !o.geo.hscroll
      && /下載量\s*198 MB/.test(o.text) && /安裝時需要的空間\s*367 MB/.test(o.text) && /裝好後佔用\s*153 MB/.test(o.text)
      && /這台電腦可用/.test(o.text) && /不會使用麥克風/.test(o.text) && /FEYNRUTA_VOICE_PACK_DIR/.test(o.text)
      && /base-encoder\.int8\.onnx/.test(o.text) && /github\.com\/k2-fsa\/sherpa-onnx/.test(o.text));
    await page.setViewportSize({ width: 960, height: 600 });
    return [ok, out];
  },
  async vp_install_only_on_click_progress_then_cancel_leaves_nothing(page) {
    await openPack(page);
    await page.clock.runFor(2000);
    const before = await P(page);
    await page.click("[data-voicepack=install]");
    await page.clock.runFor(900);
    const mid = await page.evaluate(() => { const b = document.querySelector("#modal [role=progressbar]"); return b && Number(b.getAttribute("aria-valuenow")); });
    await page.focus("[data-voicepack=cancel]");
    await page.clock.runFor(600);
    const focusKept = await page.evaluate(() => document.activeElement && document.activeElement.dataset.voicepack === "cancel");
    await page.click("[data-voicepack=cancel]");
    await page.clock.runFor(600);
    const after = await P(page);
    const back = await reach(page, "[data-voicepack=install]");
    const presses = await page.evaluate(() => APP.mockVoice.presses);
    return [before.installs === 0 && mid > 0 && mid < 100 && focusKept && after.phase === "cancelled" && after.partial === 0
      && /沒有留下任何檔案/.test(after.text) && back && presses === 0, { before: before.installs, mid, focusKept, phase: after.phase, back, presses }];
  },
  async vp_failure_offers_resume_then_install_then_remove(page) {
    await openPack(page, "&vpfail=1");
    await page.click("[data-voicepack=install]");
    await page.clock.runFor(4000);
    const failed = await P(page);
    const resume = await page.evaluate(() => (document.querySelector("[data-voicepack=install]") || {}).textContent || "");
    const restart = await reach(page, "[data-voicepack=restart]");
    await page.click("[data-voicepack=install]");
    await page.clock.runFor(8000);
    const done = await P(page);
    const removeBtn = await reach(page, "[data-voicepack=remove]");
    await page.click("[data-voicepack=remove]");
    await page.clock.runFor(300);
    const removed = await P(page);
    return [failed.phase === "failed" && /繼續下載/.test(failed.text) && /繼續下載（已下載/.test(resume) && restart
      && done.installed && /已安裝/.test(done.text) && removeBtn && !removed.installed && removed.removes === 1
      && await reach(page, "[data-voicepack=install]"), { failed: failed.phase, resume, restart, done: done.installed, removeBtn, removed: removed.installed }];
  },
  async vp_not_enough_space_warns_and_blocks_install(page) {
    await openPack(page, "&vpfree=100");
    const r = await page.evaluate(() => ({ warn: (document.querySelector("#modal .vpack-warn") || {}).textContent || "",
      disabled: document.querySelector("[data-voicepack=install]").disabled }));
    await page.click("[data-voicepack=install]", { force: true }).catch(() => {});
    await page.clock.runFor(500);
    const p = await P(page);
    return [/空間不夠/.test(r.warn) && r.disabled && p.installs === 0, { ...r, installs: p.installs }];
  },
  async vp_school_preinstall_shows_read_only_and_no_remove(page) {
    await openPack(page, "&vpschool=1");
    const p = await P(page);
    const r = await page.evaluate(() => ({ remove: !!document.querySelector("[data-voicepack=remove]"), install: !!document.querySelector("[data-voicepack=install]") }));
    return [/學校預先安裝/.test(p.text) && !r.remove && !r.install, { text: p.text.slice(0, 120), ...r }];
  },
  async vp_texts_from_python_are_plain_text(page) {
    await openPack(page);
    await page.evaluate(() => APP.mockEmit({ kind: "voicepack", installed: false, download_bytes: 1, need_bytes: 2, install_bytes: 1, free_bytes: 10,
      partial_bytes: 0, phase: "failed", done: 0, total: 0, error: "io", error_text: "<img src=x onerror=\"window.__pwned=1\">壞",
      env: "<b>ENV</b>", version: "<i>v</i>", source: "javascript:alert(1)", files: ["<script>x</script>", 3] }));
    await page.clock.runFor(100);
    const r = await page.evaluate(() => ({ img: !!document.querySelector("#modal .vpack img, #modal .vpack script, #modal .vpack b b"),
      pwned: !!window.__pwned, links: document.querySelectorAll("#modal .vpack a").length, err: (document.querySelector("#modal .vpack-err") || {}).textContent }));
    return [!r.img && !r.pwned && r.links === 0 && /<img/.test(r.err || ""), r];
  },
};

require("./clocked").run(CASES, { gl: true, noRender: true, viewport: { width: 960, height: 600 }, warmup: page => harbor(page, "") });
