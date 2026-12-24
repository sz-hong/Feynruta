/* W5 G08 關主作答方式的網頁案例（docs/plans/w5-g08-contract.md §G；protocol「EAI W5（G08）」）。
 * 整頁 mock：index.html?mock&mode=explore&preset=boss&g08=1（&solo 只有自己；&g08=short 題目用完；&g08=elite 菁英迷霧怪）。
 * 用法：node boss_cases.js <repo> → stdout 一行 JSON；ONLY=案例名 只跑一案；SHOT_DIR=目錄 存截圖。 */
"use strict";
const path = require("path");
const REPO = process.argv[2] || path.resolve(__dirname, "../../..");
const URL = extra => "file://" + path.join(REPO, "client/web/index.html") + "?mock&user=alice&mode=explore&preset=boss&map=twinlakes" + (extra || "");
const BOSS = "z0-boss";

async function island(page, extra) {
  await page.goto(URL(extra), { timeout: 30000 });
  await page.waitForFunction(() => { const d = APP.screens.explore && APP.screens.explore.debug(); return d && d.world && d.isle && !d.cutscene; }, null, { timeout: 15000 });
  await page.evaluate(() => {
    document.querySelectorAll(".bubble").forEach(n => n.remove());
    window.__sent = [];
    const send = APP.api.send;
    APP.api.send = (action, payload) => { window.__sent.push({ action, payload: JSON.parse(JSON.stringify(payload || {})) }); return send(action, payload); };
  });
}
const D = page => page.evaluate(() => APP.screens.explore.debug().enc);
const sent = (page, action) => page.evaluate(a => window.__sent.filter(s => s.action === a), action);
const panelText = page => page.evaluate(() => (document.querySelector(".exp-panel") || {}).textContent || "");
async function openAt(page, id) {
  await page.evaluate(id => APP.screens.explore.debugWarp(id), id);
  await page.waitForFunction(id => APP.screens.explore.debug().near === id, id, { timeout: 5000 });
  await page.keyboard.press("Enter");
}
async function modeScreen(page, extra) {           // 走到關主、打開：停在選方式
  await island(page, extra);
  await openAt(page, BOSS);
  await page.waitForFunction(() => { const e = APP.screens.explore.debug().enc; return e && e.phase === "mode"; }, null, { timeout: 15000 });
  await page.clock.runFor(100);
}
const timerText = page => page.evaluate(() => { const t = document.querySelector(".exp-modetimer"); return t && !t.hidden ? t.textContent : null; });
async function bet(page, n = 2) { await page.click(`.exp-panel .exp-bet:nth-child(${n})`); }
const box = (page, sel) => page.evaluate(sel => { const n = document.querySelector(sel); if (!n) return null; const r = n.getBoundingClientRect();
  return { w: Math.round(r.width), h: Math.round(r.height), cls: n.className, font: getComputedStyle(n).fontSize, bg: getComputedStyle(n).backgroundColor }; }, sel);
const slots = page => page.evaluate(() => [...document.querySelectorAll(".exp-cslot")].map(li => li.dataset.eid || null));
const noWrong = t => !/錯/.test(t);
const monster = page => page.evaluate(() => {             // preset=boss 已完成第一區前三個事件：挑一隻還沒打過的迷霧怪
  const es = APP.screens.explore.debug().world.encounters, done = es.filter(e => e.zone === 0 && e.kind !== "boss" && e.kind !== "scholar").slice(0, 3).map(e => e.encounter_id);
  return es.find(e => e.kind === "monster" && e.zone === 0 && !done.includes(e.encounter_id)).encounter_id;
});

const CASES = {
  async g2_mode_choice_first_equal_prominence_no_topic_ready_once(page) {
    await modeScreen(page, "&g08=1&solo");
    const e = await D(page);
    const free = await box(page, "[data-mode=free]"), comp = await box(page, "[data-mode=compose]");
    const text = await panelText(page);
    const r = await page.evaluate(() => ({ ta: document.querySelectorAll(".exp-panel textarea").length, reason: !!document.querySelector(".exp-pickreason"),
      choices: document.querySelectorAll(".exp-panel .choice").length, skip: !!document.querySelector("[data-mode=skip]"),
      names: [...document.querySelectorAll(".exp-panel [data-mode]")].map(b => b.getAttribute("aria-label") || b.textContent) }));
    const ready1 = await sent(page, "EXP_BOSS_MODE");
    await page.setViewportSize({ width: 940, height: 600 });          // 重畫也不再送一次
    await page.clock.runFor(2000);
    const ready2 = await sent(page, "EXP_BOSS_MODE");
    const step = await page.evaluate(() => (document.querySelector(".nextstep") || {}).textContent || "");
    const ok = !/〈|季節|地軸/.test(step) && e.phase === "mode" && !e.type && free && comp && free.w === comp.w && free.h === comp.h && free.cls === comp.cls && free.font === comp.font
      && free.bg === comp.bg && r.ta === 0 && !r.reason && r.choices === 0 && r.skip && !/季節|地軸|重點|為什麼/.test(text)
      && ready1.length === 1 && ready1[0].payload.mode === "ready" && ready1[0].payload.round === 1 && ready2.length === 1
      && (await timerText(page)) === null;
    return [ok, { step, e, free, comp, r, text: text.slice(0, 200), ready1, n2: ready2.length }];
  },
  async g2_free_answer_then_next_round_offers_again(page) {
    await modeScreen(page, "&g08=1&solo");
    await page.click("[data-mode=free]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "question");
    const q = await D(page);
    await page.fill(".exp-panel textarea", "地軸傾斜而且方向固定，所以陽光直射的位置會移動。");
    await bet(page, 2);
    await page.click(".exp-panel >> text=\"送出 ▸\"");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "result");
    const res = await panelText(page);
    await page.click(".exp-panel >> text=下一回合 ▸");
    await page.clock.runFor(100);
    const e2 = await D(page);
    const modes = (await sent(page, "EXP_BOSS_MODE")).map(s => `${s.payload.round}:${s.payload.mode}`);
    const ans = await sent(page, "EXP_ANSWER");
    const ok = q.type === "talk" && !q.compose && ans.length === 1 && typeof ans[0].payload.answer === "string" && res.includes("答對")
      && e2.phase === "mode" && e2.modeOffer.round === 2 && JSON.stringify(modes) === JSON.stringify(["1:ready", "1:free", "2:ready"]);
    return [ok, { q, e2, modes, res: res.slice(0, 300) }];
  },
  async g2_compose_mouse_touch_keyboard_names_and_submit_gating(page) {
    await modeScreen(page, "&g08=1&solo");
    await page.click("[data-mode=compose]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.compose);
    await page.clock.runFor(50);
    const gate0 = await page.evaluate(() => document.querySelector("[data-compose-send]").disabled);
    await page.click("[data-cadd][data-eid=e2]");                                          // 滑鼠
    const s1 = await slots(page);
    const tb = await page.locator("[data-cadd][data-eid=e1]").boundingBox();               // 觸控
    await page.touchscreen.tap(tb.x + tb.width / 2, tb.y + tb.height / 2);
    await page.clock.runFor(50);
    const s2 = await slots(page);
    await page.click("[data-cmove=up][data-eid=e1]");                                     // 上移
    await page.clock.runFor(50);
    const s3 = await slots(page);
    const focusAfterMove = await page.evaluate(() => document.activeElement && document.activeElement.dataset.eid);
    await page.focus("[data-cadd][data-eid=e4]");                                          // 鍵盤放入、拿回
    await page.keyboard.press("Enter");
    await page.clock.runFor(50);
    const s4 = await slots(page);
    const gate1 = await page.evaluate(() => document.querySelector("[data-compose-send]").disabled);
    await page.focus("[data-cmove=out][data-eid=e4]");
    await page.keyboard.press("Enter");
    await page.clock.runFor(50);
    const focusAfterOut = await page.evaluate(() => document.activeElement && document.activeElement.dataset.eid);
    await page.focus("[data-cadd][data-eid=e3]");
    await page.keyboard.press(" ");
    await page.clock.runFor(50);
    const s5 = await slots(page);
    const a11y = await page.evaluate(() => {
      const bs = [...document.querySelectorAll(".exp-compose button")];
      return { unnamed: bs.filter(b => !(b.getAttribute("aria-label") || "").trim()).length, n: bs.length,
        used: [...document.querySelectorAll("[data-cadd].used")].map(b => b.textContent), status: document.querySelector(".exp-compose label").textContent };
    });
    const gate2 = await page.evaluate(() => document.querySelector("[data-compose-send]").disabled);
    await bet(page, 2);
    await page.click("[data-compose-send]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "result");
    const res = await panelText(page);
    const ans = await sent(page, "EXP_ANSWER");
    const ok = gate0 && JSON.stringify(s1) === '["e2",null,null]' && JSON.stringify(s2) === '["e2","e1",null]' && JSON.stringify(s3) === '["e1","e2",null]'
      && focusAfterMove === "e1" && JSON.stringify(s4) === '["e1","e2","e4"]' && gate1 === false && focusAfterOut === "e4"
      && JSON.stringify(s5) === '["e1","e2","e3"]' && a11y.unnamed === 0 && a11y.used.every(t => t.includes("已放入")) && a11y.status.includes("3 / 3")
      && !gate2 && ans.length === 1 && JSON.stringify(ans[0].payload.answer) === '["e1","e2","e3"]'
      && res.includes("答對") && res.includes("出處：課本第 3 章") && res.includes("你排的說明");
    return [ok, { gate0, s1, s2, s3, s4, s5, focusAfterMove, focusAfterOut, gate1, gate2, a11y, ans: ans.map(a => a.payload), res: res.slice(0, 400) }];
  },
  async g3_skip_is_neutral_and_next_round_follows(page) {
    await modeScreen(page, "&g08=1&solo");
    await page.click("[data-mode=skip]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "unanswered");
    const t = await panelText(page);
    await page.waitForSelector(".exp-panel >> text=下一回合 ▸");
    await page.click(".exp-panel >> text=下一回合 ▸");
    await page.clock.runFor(100);
    const e = await D(page);
    return [t.includes("跳過") && t.includes("不扣分") && noWrong(t) && e.phase === "mode" && e.modeOffer.round === 2, { t, e }];
  },
  async g3_team_skip_marks_me_settled_and_lists_only_teammates(page) {      // 實機 4 人時發現：跳過的回覆不帶 battle
    await modeScreen(page, "&g08=1");
    await page.click("[data-mode=skip]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "unanswered");
    await page.clock.runFor(200);
    const r = await page.evaluate(() => ({ t: document.querySelector(".exp-panel").textContent,
      bar: [...document.querySelectorAll(".exp-panel .exp-mate, .exp-panel .exp-mates span")].map(n => n.textContent) }));
    const meDone = r.bar.some(x => x.includes("alice") && x.includes("✅"));
    return [meDone && r.t.includes("等隊友作答：小華") && !/等隊友作答：[^。]*alice/.test(r.t) && noWrong(r.t), r];
  },
  async g1_team_countdown_from_left_s_not_restarted_then_timeout_is_neutral(page) {
    await modeScreen(page, "&g08=1");
    await page.clock.runFor(300);
    const t0 = await timerText(page);
    await page.clock.runFor(12000);
    const t1 = await timerText(page);
    // 重連：Python 送回的快照（剩餘秒數），倒數不重來
    await page.evaluate(id => { const d = APP.screens.explore.debug(), e = d.world.encounters.find(x => x.encounter_id === id), b = d.coop.battle;
      APP.mockEmit({ kind: "exp", type: "EXP_BATTLE", payload: { encounter_id: id, encounter: { ...e, question: null, battle: b }, battle: b,
        mode_offer: { round: 1, options: ["free", "compose"], can_skip: true, left_s: 18 } } }); }, BOSS);
    await page.clock.runFor(300);
    const t2 = await timerText(page);
    const bar = await page.evaluate(() => (document.querySelector(".exp-panel .exp-boss, .exp-panel .bossbar, .exp-bossbar") || {}).textContent || "");
    await page.clock.runFor(19000);
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "unanswered");
    const t = await panelText(page);
    const ready = (await sent(page, "EXP_BOSS_MODE")).filter(s => s.payload.mode === "ready").length;
    const ok = /還有 30 秒/.test(t0) && /還有 18 秒/.test(t1) && /還有 18 秒/.test(t2) && ready === 1
      && t.includes("時間到") && noWrong(t) && !/自由講解|證據組句/.test(bar);
    return [ok, { t0, t1, t2, ready, t: t.slice(0, 300), bar }];
  },
  async g1_reload_restores_offer_question_or_unanswered(page) {
    await island(page, "&g08=1&solo");
    const emit = (extra) => page.evaluate(([id, extra]) => { const d = APP.screens.explore.debug(), e = d.world.encounters.find(x => x.encounter_id === id);
      const b = { hp: 3, hp_max: 3, round: 2, max_rounds: 8 };
      APP.mockEmit({ kind: "exp", type: "EXP_BATTLE", payload: { encounter_id: id, encounter: { ...e, line: "", question: null, battle: b }, battle: b, ...extra } }); }, [BOSS, extra]);
    await emit({ mode_offer: { round: 2, options: ["free", "compose"], can_skip: true, left_s: 12 } });
    await page.clock.runFor(200);
    const a = { e: await D(page), t: await timerText(page) };
    await page.clock.runFor(5000);
    const a2 = await timerText(page);
    const readyAfterRestore = (await sent(page, "EXP_BOSS_MODE")).length;
    await page.click(".exp-panel button:has-text(\"離開\")");
    await page.clock.runFor(300);
    const closed1 = !(await D(page));
    const compose = { qtype: "talk", mode: "compose", point_id: "p1", point_name: "地軸傾斜", prompt: "排出原因。",
      evidence: [{ evidence_id: "e1", text: "甲" }, { evidence_id: "e2", text: "乙" }], slots: 2 };
    await emit({ my_mode: "compose", next_question: compose });
    await page.clock.runFor(200);
    const b = await D(page);
    await page.click(".exp-panel button:has-text(\"離開\")");
    await page.clock.runFor(300);
    await emit({ unanswered: { round: 2, reason: "disconnected" } });
    await page.clock.runFor(200);
    const c = { e: await D(page), t: await panelText(page) };
    const ok = a.e && a.e.phase === "mode" && /還有 12 秒/.test(a.t) && /還有 7 秒/.test(a2) && readyAfterRestore === 1 && closed1
      && b && b.phase === "question" && b.compose && c.e && c.e.phase === "unanswered" && c.t.includes("離線") && noWrong(c.t);
    return [ok, { a, a2, readyAfterRestore, b, c: { e: c.e, t: c.t.slice(0, 200) } }];
  },
  async g3_material_shortage_is_a_clear_message_not_an_error(page) {
    await modeScreen(page, "&g08=short&solo");
    await page.click("[data-mode=compose]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.compose);
    for (const id of ["e3", "e1", "e2"]) { await page.click(`[data-cadd][data-eid=${id}]`); await page.clock.runFor(30); }
    await bet(page, 1);
    await page.click("[data-compose-send]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "result");
    const t = await panelText(page);
    const errToast = await page.evaluate(() => [...document.querySelectorAll(".toast.error")].map(n => n.textContent));
    await page.clock.runFor(1500);                                          // 結果卡的進場動畫走完
    await page.click(".exp-panel button:has-text(\"回去\")");
    await page.clock.runFor(200);
    const closed = !(await D(page));
    return [t.includes("題目暫時用完") && !errToast.length && closed && !/錯誤/.test(t), { t: t.slice(0, 400), errToast, closed }];
  },
  async g4_monster_followup_text_closing_source_elite_second_choice(page) {
    await island(page, "&g08=elite&solo");
    const mid = await monster(page);
    await openAt(page, mid);
    await page.waitForFunction(() => APP.screens.explore.debug().enc && APP.screens.explore.debug().enc.phase === "question");
    await page.click(".exp-panel .choices .choice");
    await page.clock.runFor(50);
    const reason = await page.$(".exp-panel .cardbody label + .choices .choice");
    if (reason) await reason.click();
    await bet(page, 1);
    await page.click(".exp-panel >> text=\"送出 ▸\"");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "result");
    await page.clock.runFor(1500);
    await page.click("[data-talk-open]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "talk");
    const card = await page.evaluate(() => ({ t: document.querySelector(".exp-panel").textContent, radios: document.querySelectorAll("[data-fchoice]").length,
      text: !!document.querySelector("[data-follow-text]"), skip: [...document.querySelectorAll(".exp-panel button")].some(b => b.textContent.includes("先跳過")) }));
    await page.fill("[data-follow-text]", "北半球夏天時地球離太陽反而比較遠。");
    await page.click("[data-talk-send]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "talkresult");
    const r1 = await panelText(page);
    await page.clock.runFor(1500);
    await page.click("[data-talk-open]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "talk");
    await page.click("[data-fchoice=m_a]");
    await page.click("[data-talk-send]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "talkresult");
    const r2 = await panelText(page);
    const talks = (await sent(page, "EXP_TALK")).map(s => s.payload);
    const ok = card.t.includes("迷霧怪") && card.radios === 2 && card.text && card.skip
      && talks.length === 2 && talks[0].text && !("choice_id" in talks[0]) && talks[1].choice_id === "m_a" && !("text" in talks[1])
      && r1.includes("出處：課本第 3 章・季節") && r1.includes("這次的重點") && r1.includes("迷霧怪還") === false && /想問你/.test(r1)
      && r2.includes("出處") && !/想問你 ▸/.test(r2);
    return [ok, { card, talks, r1: r1.slice(0, 400), r2: r2.slice(0, 300) }];
  },
  async g4_monster_followup_leave_any_time_shows_closing(page) {
    await island(page, "&g08=elite&solo");
    const mid = await monster(page);
    await openAt(page, mid);
    await page.waitForFunction(() => APP.screens.explore.debug().enc && APP.screens.explore.debug().enc.phase === "question");
    await page.click(".exp-panel .choices .choice");
    const reason = await page.$(".exp-panel .cardbody label + .choices .choice");
    if (reason) await reason.click();
    await bet(page, 1);
    await page.click(".exp-panel >> text=\"送出 ▸\"");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "result");
    await page.clock.runFor(1500);
    await page.click("[data-talk-open]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "talk");
    await page.keyboard.press("Escape");                                     // 隨時離開
    await page.waitForFunction(() => APP.screens.explore.debug().enc && APP.screens.explore.debug().enc.phase === "talkresult");
    const t = await panelText(page);
    return [t.includes("跳過不扣分") && t.includes("出處：課本第 3 章・季節") && !/想問你 ▸/.test(t), { t: t.slice(0, 300) }];
  },
  async flags_off_boss_screen_unchanged(page) {
    await island(page, "&solo");
    await openAt(page, BOSS);
    await page.waitForFunction(() => { const e = APP.screens.explore.debug().enc; return e && (e.phase === "intro" || e.phase === "question"); });
    const e = await D(page);
    const r = await page.evaluate(() => ({ modes: document.querySelectorAll("[data-mode]").length, timer: !!document.querySelector(".exp-modetimer") }));
    const s = await sent(page, "EXP_BOSS_MODE");
    return [e.phase === "intro" && e.type && r.modes === 0 && !r.timer && s.length === 0, { e, r, s }];
  },
  async layout_mode_and_compose_fit_960_and_narrow(page) {
    const out = {};
    for (const w of [960, 600]) {
      await page.setViewportSize({ width: w, height: 600 });
      await modeScreen(page, "&g08=1");
      const shot = async name => { if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, `g08_${name}_${w}x600.png`) }); };
      const measure = sel => page.evaluate(sel => {
        const ns = [...document.querySelectorAll(sel)].filter(n => n.getBoundingClientRect().width > 0);
        const panel = document.querySelector(".exp-panel").getBoundingClientRect();
        const inside = ns.every(n => { const r = n.getBoundingClientRect(); return r.left >= panel.left - 1 && r.right <= panel.right + 1 && r.right <= innerWidth && r.left >= 0; });
        let overlap = false;
        for (let i = 0; i < ns.length; i++) for (let j = i + 1; j < ns.length; j++) {
          const a = ns[i].getBoundingClientRect(), b = ns[j].getBoundingClientRect();
          if (!a.width || !b.width || ns[i].contains(ns[j]) || ns[j].contains(ns[i])) continue;
          if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) overlap = true;
        }
        const visible = ns.every(n => { const r = n.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; });
        return { n: ns.length, inside, overlap, visible };
      }, sel);
      await shot("mode");
      const m = await measure(".exp-panel [data-mode], .exp-modetimer");
      await page.click("[data-mode=compose]");
      await page.waitForFunction(() => APP.screens.explore.debug().enc.compose);
      for (const id of ["e1", "e2"]) { await page.click(`[data-cadd][data-eid=${id}]`); await page.clock.runFor(30); }
      await page.clock.runFor(100);
      await shot("compose");
      const c = await measure(".exp-compose button");
      const send = await page.evaluate(() => { const n = document.querySelector("[data-compose-send]"); n.scrollIntoView({ block: "nearest" });
        const r = n.getBoundingClientRect(); const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!hit && (hit === n || n.contains(hit)); });
      out[w] = { m, c, send };
      await page.goto("about:blank");
    }
    return [Object.values(out).every(o => o.m.n >= 3 && o.m.inside && !o.m.overlap && o.m.visible && o.c.n >= 8 && o.c.inside && !o.c.overlap && o.send), out];
  },
};

require("./clocked").run(CASES, { gl: true, noRender: true, hasTouch: true, viewport: { width: 960, height: 600 }, warmup: page => island(page, "") });
