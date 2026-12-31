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
    const src = await page.evaluate(() => { const d = document.querySelector(".exp-panel details.exp-source");   // PR #82：出處收起來、按了才展開
      return d ? { open: d.open, summary: (d.querySelector("summary") || {}).textContent || "", text: d.textContent } : null; });
    const ans = await sent(page, "EXP_ANSWER");
    const ok = src && !src.open && /出處/.test(src.summary) && src.text.includes("課本第 3 章") && gate0 && JSON.stringify(s1) === '["e2",null,null]' && JSON.stringify(s2) === '["e2","e1",null]' && JSON.stringify(s3) === '["e1","e2",null]'
      && focusAfterMove === "e1" && JSON.stringify(s4) === '["e1","e2","e4"]' && gate1 === false && focusAfterOut === "e4"
      && JSON.stringify(s5) === '["e1","e2","e3"]' && a11y.unnamed === 0 && a11y.used.every(t => t.includes("已放入")) && a11y.status.includes("3 / 3")
      && !gate2 && ans.length === 1 && JSON.stringify(ans[0].payload.answer) === '["e1","e2","e3"]'
      && res.includes("答對") && res.includes("課本第 3 章") && res.includes("你排的說明");
    return [ok, { src, gate0, s1, s2, s3, s4, s5, focusAfterMove, focusAfterOut, gate1, gate2, a11y, ans: ans.map(a => a.payload), res: res.slice(0, 400) }];
  },
  // PR #82 + G04 compose_reveal：先講最關鍵的一處不同；出處收起來；有多種排法時標「其中一種排法」
  async g2_compose_result_key_difference_first_source_expandable_one_of_several(page) {
    await modeScreen(page, "&g08=1&solo");
    const play = async ids => {
      await page.click("[data-mode=compose]");
      await page.waitForFunction(() => APP.screens.explore.debug().enc.compose);
      for (const id of ids) { await page.click(`[data-cadd][data-eid=${id}]`); await page.clock.runFor(30); }
      await bet(page, 1);
      await page.click("[data-compose-send]");
      await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "result");
      await page.clock.runFor(300);
      return page.evaluate(() => {
        const card = document.querySelector(".exp-panel .cardx"), all = [...card.querySelectorAll("*")];
        const diff = card.querySelector(".exp-cdiff"), mine = card.querySelector(".exp-compose-answer");
        const shown = card.querySelector(".exp-creveal"), lab = shown && shown.previousElementSibling;
        const srcs = shown ? [...shown.querySelectorAll("details.exp-source")].map(d => ({ open: d.open, t: d.textContent })) : [];
        const nb = [...card.querySelectorAll("button")].find(x => x.textContent.includes("下一回合")), cr = card.getBoundingClientRect();
        const nr = nb && nb.getBoundingClientRect();
        const navSeen = !!nr && card.scrollTop === 0 && nr.top >= cr.top && nr.bottom <= Math.min(cr.bottom, innerHeight) + 1
          && document.elementFromPoint(nr.left + nr.width / 2, nr.top + nr.height / 2) === nb;      // 長的結果卡：「下一回合」不必捲就看得到
        return { navSeen, diff: diff && diff.textContent, diffFirst: !!diff && !!mine && all.indexOf(diff) < all.indexOf(mine), label: lab && lab.textContent,
          items: shown ? [...shown.children].map(li => li.firstChild && li.firstChild.textContent) : [], srcs, text: card.textContent };
      });
    };
    const a = await play(["e1", "e4", "e3"]);                 // 第 2 格放了用不到的卡（有審過的理由）
    if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, "pr82_compose_distractor_960x600.png") });
    await page.click(".exp-panel button:has-text(\"下一回合\")");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "mode");
    const b = await play(["e1", "e3", "e2"]);                 // 第 2 格順序不對
    const okA = a.navSeen && /第 2 格/.test(a.diff || "") && a.diff.includes("夏天地球離太陽比較近") && a.diff.includes("距離不是原因") && a.diffFirst
      && a.label === "其中一種排法" && a.items.length === 3 && a.items[1] === "公轉時地軸指向的方向不變"
      && a.srcs.length === 3 && a.srcs.every(x => !x.open) && a.srcs[0].t.includes("課本第 3 章・地軸");
    const okB = /第 2 格/.test(b.diff || "") && b.diff.includes("公轉時地軸指向的方向不變") && b.diff.includes("陽光直射的半球白天較長") && b.diffFirst;
    return [okA && okB, { a, b }];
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
  // ---------------------------------------------------------------- 審查第 1 項：結果卡上收到下一回合（多人）
  async r1_team_offer_on_result_card_ready_after_5s_visible_countdown_round_passes_twice_then_next_works(page) {
    await modeScreen(page, "&g08=1");
    await page.click("[data-mode=free]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "question");
    await page.fill(".exp-panel textarea", "地軸傾斜而且方向固定，所以陽光直射的位置會移動。");
    await bet(page, 2);
    await page.click(".exp-panel >> text=\"送出 ▸\"");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "result");
    const nextBtn = () => page.evaluate(() => [...document.querySelectorAll(".exp-panel button")].some(b => b.textContent.includes("下一回合")));
    const readies = async () => (await sent(page, "EXP_BOSS_MODE")).filter(s => s.payload.mode === "ready").map(s => s.payload.round);
    const nextTimer = () => page.evaluate(() => { const t = document.querySelector(".exp-panel .exp-nexttimer"); const b = [...document.querySelectorAll(".exp-panel button")].find(x => x.textContent.includes("下一回合"));
      if (!t || t.hidden) return null; const a = t.getBoundingClientRect(), c = b && b.getBoundingClientRect();
      return { text: t.textContent, near: !!c && Math.abs((a.top + a.bottom) / 2 - (c.top + c.bottom) / 2) < 40 && Math.abs(a.right - c.left) < 260,
        polite: !!t.parentElement.querySelector("[aria-live=polite]") }; });
    const waitOffer = async () => { for (let i = 0; i < 200 && !(await nextBtn()); i++) await page.clock.runFor(100); return nextBtn(); };
    const rounds = [];
    for (const r of [2, 3]) {                                   // 兩回合都只讀結果、不按「下一回合」
      const got = await waitOffer();
      const kept = r === 2 || (await panelText(page)).includes(`第 ${r - 1} 回合的時間過了`);   // 上一回合過了的說明，下一回合來了也還在
      const before = await readies();
      await page.clock.runFor(4600);
      const at46 = await readies();
      await page.clock.runFor(800);
      const at54 = await readies();
      await page.clock.runFor(600);
      const t1 = await nextTimer();
      let said = null;
      await page.clock.runFor(19400);                            // 收到後 25.4 秒：剩 10 秒，有禮貌地唸一次
      said = await page.evaluate(() => { const n = document.querySelector(".exp-panel .exp-nextround [aria-live=polite]"); return n ? n.textContent : null; });
      await page.clock.runFor(9600);                             // 收到後 35 秒：時間到
      await page.clock.runFor(200);
      const passed = await panelText(page);
      const btnAfter = await nextBtn();
      const toasts = await page.evaluate(() => [...document.querySelectorAll(".toast")].map(n => n.textContent).join("|"));
      rounds.push({ r, got, kept, before, at46, at54, t1, said, passed: passed.slice(-220), btnAfter, toasts, ok: got && kept && !at46.includes(r) && at54.filter(x => x === r).length === 1
        && t1 && /\d+ 秒/.test(t1.text) && t1.near && t1.polite && /10 秒/.test(said || "") && new RegExp(`第 ${r} 回合`).test(passed) && /過了|過去/.test(passed)
        && noWrong(passed) && !btnAfter && !/已經|settled/.test(toasts) });
    }
    const got4 = await waitOffer();                              // 之後的回合照常：打開選方式，倒數接著走，選得到
    await page.clock.runFor(6200);                               // 自動 ready 已經回來了才按（實機 2 人 600 寬時，按下去倒數不見了）
    await page.click(".exp-panel button:has-text(\"下一回合\")");
    const left4 = (await D(page)).modeOffer.left_s;              // 按下去那一刻就帶著 ready 回覆的倒數（不是畫卡片時的舊值）
    await page.clock.runFor(600);
    const e4 = await D(page), t4 = await timerText(page);
    await page.click("[data-mode=free]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "question");
    const r4 = (await readies()).filter(x => x === 4).length;
    const ok = rounds.every(x => x.ok) && got4 && e4.phase === "mode" && e4.modeOffer.round === 4 && left4 === 30 && /還有 2[7-9] 秒/.test(t4 || "") && r4 === 1;
    return [ok, { rounds, got4, left4, e4: e4 && { phase: e4.phase, round: e4.modeOffer && e4.modeOffer.round }, t4, r4 }];
  },
  async r1_passed_note_on_long_compose_result_seen_without_scroll_960_and_600(page) {   // 複審第 1 項：「時間過了」不可以藏在黏住的底列下面
    const out = {};
    for (const [w, h] of [[960, 600], [600, 600]]) {
      await page.setViewportSize({ width: w, height: h });
      await modeScreen(page, "&g08=1");
      await page.click("[data-mode=compose]");
      await page.waitForFunction(() => APP.screens.explore.debug().enc.compose);
      for (const id of ["e1", "e4", "e3"]) { await page.click(`[data-cadd][data-eid=${id}]`); await page.clock.runFor(30); }
      await bet(page, 1);
      await page.click("[data-compose-send]");
      await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "result");
      for (let i = 0; i < 200 && !(await page.evaluate(() => !!(APP.screens.explore.debug().enc || {}).pend)); i++) await page.clock.runFor(100);
      await page.clock.runFor(36000);                            // 讀結果讀過整個時限
      if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, `r1_passed_note_${w}x${h}.png`) });
      out[w] = await page.evaluate(() => {
        const card = document.querySelector(".exp-panel .cardx"), n = card && card.querySelector(".exp-roundpassed");
        if (!n) return { found: false };
        const r = n.getBoundingClientRect(), c = card.getBoundingClientRect();
        const pts = [[r.left + 4, r.top + 3], [r.right - 4, r.top + 3], [r.left + 4, r.bottom - 3], [r.right - 4, r.bottom - 3], [(r.left + r.right) / 2, (r.top + r.bottom) / 2]];
        const seen = pts.every(([x, y]) => { const e = document.elementFromPoint(x, y); return !!e && (e === n || n.contains(e)); });
        return { found: true, seen, inCard: r.top >= c.top && r.bottom <= Math.min(c.bottom, innerHeight), scrollTop: card.scrollTop, text: n.textContent };
      });
      await page.goto("about:blank");
    }
    await page.setViewportSize({ width: 960, height: 600 });
    return [Object.values(out).every(o => o.found && o.seen && o.inCard && o.scrollTop === 0 && /時間過了/.test(o.text)), out];
  },
  async r1_known_countdown_is_not_replaced_by_a_later_null_left_s(page) {   // 實機 2 人 600：ready 的回覆之後又來一份還沒起算的副本
    await modeScreen(page, "&g08=1");
    await page.clock.runFor(800);
    const t0 = await timerText(page);
    await page.evaluate(id => { const d = APP.screens.explore.debug(), b = d.coop.battle;
      APP.mockEmit({ kind: "exp", type: "EXP_BATTLE", payload: { encounter_id: id, battle: b, mode_offer: { round: 1, options: ["free", "compose"], can_skip: true, left_s: null } } }); }, BOSS);
    await page.clock.runFor(1300);
    const t1 = await timerText(page);
    return [/還有 30 秒/.test(t0 || "") && /還有 (28|29) 秒/.test(t1 || ""), { t0, t1 }];
  },
  async r1_solo_offer_on_result_card_stays_untimed(page) {
    await modeScreen(page, "&g08=1&solo");
    await page.click("[data-mode=free]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "question");
    await page.fill(".exp-panel textarea", "地軸傾斜而且方向固定，所以陽光直射的位置會移動。");
    await bet(page, 2);
    await page.click(".exp-panel >> text=\"送出 ▸\"");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "result");
    await page.clock.runFor(40000);
    const t = await page.evaluate(() => { const n = document.querySelector(".exp-panel .exp-nexttimer"); return n && !n.hidden ? n.textContent : null; });
    const readies = (await sent(page, "EXP_BOSS_MODE")).filter(s => s.payload.mode === "ready").map(s => s.payload.round);
    await page.click(".exp-panel button:has-text(\"下一回合\")");
    await page.clock.runFor(200);
    const e2 = await D(page);
    return [t === null && JSON.stringify(readies) === "[1]" && e2.phase === "mode" && (await timerText(page)) === null, { t, readies, phase: e2.phase }];   // 單人：結果卡上不自動 ready
  },
  // ---------------------------------------------------------------- 審查第 2、3 項：關主戰的「下一步」與概念晶片
  async r2_r3_boss_fight_hint_never_overlaps_and_mode_hides_concept_chip(page) {
    const out = {};
    await page.addInitScript(() => {                             // 已經拿過燈火的玩家：右上有 Lv／燈火框（實機 600 寬會蓋到關主血條）
      const get = Storage.prototype.getItem;
      Storage.prototype.getItem = function (k) { const v = get.call(this, k); return String(k).startsWith("feyn.hud.") ? JSON.stringify({ ...JSON.parse(v || "{}"), lv: true }) : v; };
    });
    for (const [w, h] of [[960, 600], [600, 600]]) {
      await page.setViewportSize({ width: w, height: h });
      await modeScreen(page, "&g08=1");
      const measure = () => page.evaluate(() => {
        const ns = document.querySelector(".nextstep"), rect = n => n.getBoundingClientRect();
        const vis = n => n && n.getBoundingClientRect().width > 0 && getComputedStyle(n).visibility !== "hidden";
        const others = [...document.querySelectorAll(".exp-bossbar, .exp-bossbar *, .exp-panel .cardx, .exp-mates, .exp-mate")].filter(vis);
        const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
        const over = vis(ns) ? others.filter(o => hit(rect(ns), rect(o))).map(o => o.className || o.tagName) : [];
        const bar = [...document.querySelectorAll(".exp-bossbar, .exp-panel .cardx")].filter(vis);      // 島上的浮動名牌也不可以蓋到關主列、卡片
        if (!document.querySelector(".exp-banner.t-probe")) APP.ui.mount(APP.ui.el("div.title.exp-banner.t-probe", [APP.ui.el("h1", "🏝️ 登島標題")]));   // 重新整理後直接回到關主戰：登島大標題也不可以蓋住
        const labels = [...document.querySelectorAll(".exp-label, .exp-banner")].filter(vis).filter(l => bar.some(b => hit(rect(l), rect(b)))).map(l => l.textContent.slice(0, 10));
        const hud = [...document.querySelectorAll(".exp-lv, .exp-hearts, .hud .chip, .hud button")].filter(vis);   // 右上的 Lv／燈火框、體力、HUD 按鈕不可以蓋到關主列
        const hudOver = hud.filter(x => [...document.querySelectorAll(".exp-bossbar, .exp-bossbar *, .exp-mates")].filter(vis).some(b => hit(rect(x), rect(b)))).map(x => x.className || x.tagName);
        const zone = [...document.querySelectorAll(".hud .zone, .exp-zone, .zonechip")].map(n => n.textContent).join("|")
          || [...document.querySelectorAll(".chip")].map(n => n.textContent).filter(t => t.includes("🏝️")).join("|");
        return { step: vis(ns) ? ns.textContent : null, over, labels, hudOver, lv: vis(document.querySelector(".exp-lv")), pips: document.querySelectorAll(".exp-bossbar .pips i").length, zone, meter: [...document.querySelectorAll(".exp-meter")].filter(vis).length };
      });
      const mode = await measure();
      if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, `r2_r3_mode_${w}x${h}.png`) });
      await page.click("[data-mode=free]");
      await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "question");
      await page.clock.runFor(300);
      const q = await measure();
      if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, `r2_r3_question_${w}x${h}.png`) });
      out[w] = { mode, q };
      if (w !== 600) await page.goto("about:blank");             // 最後一個尺寸留著（結尾自動截圖不是白畫面）
    }
    const ok = out[960].mode.lv && Object.values(out).every(o => o.mode.over.length === 0 && o.q.over.length === 0 && !o.mode.labels.length && !o.q.labels.length && !o.mode.hudOver.length && !o.q.hudOver.length && o.mode.pips >= 6 && !/村民|〈/.test(o.mode.step || "") && !/村民/.test(o.q.step || "")
      && o.mode.meter === 0 && !/〈/.test(o.mode.zone));
    await page.setViewportSize({ width: 960, height: 600 });
    return [ok, out];
  },
  // ---------------------------------------------------------------- 審查第 4 項：迷霧卡的信心列（側邊版面）
  async r4_fog_card_confidence_row_fully_visible_and_clickable_960(page) {
    await island(page, "&solo");
    const mid = await monster(page);
    await openAt(page, mid);
    await page.waitForFunction(() => APP.screens.explore.debug().enc && APP.screens.explore.debug().enc.phase === "question");
    await page.clock.runFor(600);
    if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, "r4_fog_960x600.png") });
    const cue = await page.evaluate(() => { const c = document.querySelector(".exp-panel .exp-morecue"); return !!c && !c.hidden && c.getBoundingClientRect().height > 0; });
    await page.evaluate(() => document.querySelector(".exp-panel .exp-bets").scrollIntoView({ block: "center" }));   // 卡片可以捲：捲到信心列
    await page.clock.runFor(100);
    if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, "r4_fog_bets_960x600.png") });
    const r = await page.evaluate(() => {
      const bets = document.querySelector(".exp-panel .exp-bets"), br = bets.getBoundingClientRect(), card = document.querySelector(".exp-panel .cardx").getBoundingClientRect();
      return { side: !!document.querySelector(".exp-panel.exp-side"), bets: [...bets.querySelectorAll(".exp-bet")].map(b => { const r = b.getBoundingClientRect();
        const cue = document.querySelector(".exp-panel .exp-morecue"), cr = cue && !cue.hidden ? cue.getBoundingClientRect() : null;
        const covered = !!cr && cr.height > 0 && r.bottom > cr.top + 1 && r.top < cr.bottom - 1;     // 提示列不可以蓋住信心列
        const hit = !covered && document.elementFromPoint(r.right - 4, r.top + r.height / 2);
        return { t: b.textContent, inside: r.left >= br.left - 1 && r.right <= br.right + 1 && r.right <= card.right && r.bottom <= innerHeight && b.scrollWidth <= b.clientWidth + 1,
          hit: !!hit && (hit === b || b.contains(hit)) }; }) };
    });
    await page.click(".exp-panel .exp-bet:nth-child(3)");
    const sel = await page.evaluate(() => (document.querySelector(".exp-panel .exp-bet.sel") || {}).textContent || "");
    return [r.bets.length === 3 && r.bets.every(b => b.inside && b.hit) && sel.includes("非常確定"), { ...r, sel, cue }];
  },
  // ---------------------------------------------------------------- 審查第 5 項：組句 4 格 5 張卡，不捲動就看得到
  async r5_compose_four_slots_five_cards_visible_without_scroll_and_more_cue(page) {
    const out = {};
    for (const [w, h] of [[960, 600], [600, 600]]) {
      await page.setViewportSize({ width: w, height: h });
      await modeScreen(page, "&g08=1&solo&g08slots=4");
      await page.click("[data-mode=compose]");
      await page.waitForFunction(() => APP.screens.explore.debug().enc.compose);
      for (const id of ["e1", "e2", "e3"]) { await page.click(`[data-cadd][data-eid=${id}]`); await page.clock.runFor(30); }
      await page.clock.runFor(400);
      if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, `r5_compose_${w}x${h}.png`) });
      out[w] = await page.evaluate(() => {
        const card = document.querySelector(".exp-panel .cardx"), cr = card.getBoundingClientRect();
        const ns = [...document.querySelectorAll(".exp-cslot, .exp-ccard")];
        const cueEl = document.querySelector(".exp-panel .exp-morecue"), cueR = cueEl && !cueEl.hidden && cueEl.getBoundingClientRect();
        const free = n => { const r = n.getBoundingClientRect();         // 複審第 3 項：四個角都點得到這張卡，提示列（不吃滑鼠）也不可以蓋在上面
          if (cueR && cueR.height > 0 && r.left < cueR.right - 1 && cueR.left < r.right - 1 && r.top < cueR.bottom - 1 && cueR.top < r.bottom - 1) return false;
          return [[r.left + 3, r.top + 2], [r.right - 3, r.top + 2], [r.left + 3, r.bottom - 2], [r.right - 3, r.bottom - 2]].every(([x, y]) => { const e = document.elementFromPoint(x, y); return !!e && (e === n || n.contains(e)); }); };
        const seen = n => { const r = n.getBoundingClientRect(); return r.top >= Math.max(0, cr.top) - 1 && r.bottom <= Math.min(innerHeight, cr.bottom) + 1 && r.left >= 0 && r.right <= innerWidth && free(n); };
        const scrollable = card.scrollHeight > card.clientHeight + 2;
        const cue = document.querySelector(".exp-panel .exp-morecue");
        const cueOn = !!cue && cue.getBoundingClientRect().height > 0 && getComputedStyle(cue).display !== "none" && cue.getBoundingClientRect().bottom <= innerHeight;
        return { n: ns.length, all: ns.every(seen), hidden: ns.filter(n => !seen(n)).map(n => n.textContent.slice(0, 12)), top: card.scrollTop, scrollable, cueOn,
          cueText: cue ? cue.textContent : null };
      });
      await page.goto("about:blank");
    }
    await page.setViewportSize({ width: 960, height: 600 });
    return [Object.values(out).every(o => o.n === 9 && o.all && o.top === 0 && (!o.scrollable || o.cueOn)), out];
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
      && r1.includes("出處：課本第 3 章・季節") && r1.split("課本第 3 章・季節").length === 2 && r1.includes("這次的重點") && r1.includes("迷霧怪還") === false && /想問你/.test(r1)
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
  // ---------------------------------------------------------------- W6-8（specs/client-ui.md §7.3）
  async w6_offline_wait_teammates_see_who_and_how_long(page) {   // W6-2：隊友等離線的人，最多 10 秒（Server 給秒數，本機只倒數）
    await modeScreen(page, "&g08=1&solo");                     // mock 的隊友不會自己推進回合；隊友名單由下面的副本給
    const emit = extra => page.evaluate(([id, extra]) => APP.mockEmit({ kind: "exp", type: "EXP_BATTLE", payload: { encounter_id: id,
      battle: { hp: 6, hp_max: 6, round: 1, max_rounds: 8, alive: ["alice", "bob"], last: [],
        members: [{ user: "alice", alive: true, answered: true }, { user: "bob", alive: true, answered: false, offline: true }], ...extra } } }), [BOSS, extra]);
    const bar = () => page.evaluate(() => { const n = document.querySelector(".exp-panel .exp-offwait");
      return { wait: n ? n.textContent : null, mates: [...document.querySelectorAll(".exp-panel .exp-mate")].map(m => m.textContent) }; });
    await emit({ offline_wait: { users: ["bob"], left_s: 10, running: true } });
    await page.clock.runFor(100);
    const a = await bar();
    if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, "w6_offline_wait_running_960x600.png") });
    await page.clock.runFor(3000);
    const b = await bar();
    await emit({ offline_wait: { users: ["bob"], left_s: 7, running: false } });        // bob 回來又斷：暫停，秒數不動
    await page.clock.runFor(3000);
    const c = await bar();
    if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, "w6_offline_wait_paused_960x600.png") });
    await emit({ offline_wait: { users: ["bob"], left_s: 2, running: true } });
    await page.clock.runFor(5000);
    const d = await bar();
    await emit({});                                                                       // 沒有 offline_wait：不顯示
    await page.clock.runFor(100);
    const e = await bar();
    const ok = /等 bob 回來：最多再 10 秒/.test(a.wait) && a.mates.some(t => t.includes("📴 bob（離線）")) && !a.mates.some(t => t.includes("⏳ bob"))
      && /最多再 7 秒/.test(b.wait) && /bob 暫時離線/.test(c.wait) && /7 秒/.test(c.wait) && /最多再 0 秒/.test(d.wait) && e.wait === null;
    return [ok, { a, b, c, d, e }];
  },
  async w6_back_sitting_out_or_settled_offline_no_wrong(page) {  // W6-2：回來時這回合沒有我的題（sitting_out）或已因離線結算
    await island(page, "&g08=1");
    const emit = extra => page.evaluate(([id, extra]) => { const d = APP.screens.explore.debug(), e = d.world.encounters.find(x => x.encounter_id === id);
      const b = { hp: 5, hp_max: 6, round: 2, max_rounds: 8, alive: ["alice", "bob"], last: [],
        members: [{ user: "alice", alive: true, answered: false }, { user: "bob", alive: true, answered: true }] };
      APP.mockEmit({ kind: "exp", type: "EXP_BATTLE", payload: { encounter_id: id, encounter: { ...e, line: "", question: null, battle: b }, battle: b, ...extra } }); }, [BOSS, extra]);
    await emit({ sitting_out: true });
    await page.clock.runFor(200);
    const a = { e: await D(page), t: await panelText(page), ta: await page.evaluate(() => document.querySelectorAll(".exp-panel textarea").length) };
    if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, "w6_sitting_out_960x600.png") });
    await emit({ mode_offer: { round: 3, options: ["free", "compose"], can_skip: true, left_s: 20 } });   // 下一回合照常
    await page.clock.runFor(200);
    const b = await D(page);
    await page.click(".exp-panel button:has-text(\"離開\")");
    await page.clock.runFor(300);
    await emit({ unanswered: { round: 2, reason: "disconnected" } });
    await page.clock.runFor(200);
    const c = { e: await D(page), t: await panelText(page) };
    const ok = a.e && a.e.phase === "sitout" && a.t.includes("這一回合開始時你不在線上") && a.t.includes("下一回合就輪到你") && a.ta === 0 && noWrong(a.t)
      && b && b.phase === "mode" && b.modeOffer.round === 3
      && c.e && c.e.phase === "unanswered" && c.t.includes("這回合你剛好離線，沒有作答，不扣分。") && noWrong(c.t);
    return [ok, { a: { e: a.e && a.e.phase, t: a.t.slice(0, 200), ta: a.ta }, b: b && b.phase, c: { e: c.e && c.e.phase, t: c.t.slice(0, 200) } }];
  },
  async w6_restored_after_restart_same_question_one_card_draft_kept(page) {   // W6-1：重啟後還原：同題、同方式、剩下的時間；不重複開卡；沒重新載入就留草稿
    await modeScreen(page, "&g08=1&solo");
    await page.click("[data-mode=free]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "question");
    await page.fill(".exp-panel textarea", "地軸傾斜，所以");
    const q = await page.evaluate(() => APP.screens.explore.debug().enc.q);
    const restore = () => page.evaluate(([id, q]) => { const d = APP.screens.explore.debug(), e = d.world.encounters.find(x => x.encounter_id === id);
      const b = { hp: 6, hp_max: 6, round: 1, max_rounds: 8, alive: ["alice"], last: [], members: [{ user: "alice", alive: true, answered: false }] };
      APP.mockEmit({ kind: "exp", type: "EXP_WORLD", payload: d.world });
      APP.mockEmit({ kind: "exp", type: "EXP_BATTLE", payload: { encounter_id: id, encounter: { ...e, line: "", question: null, battle: b }, battle: b,
        my_mode: "free", next_question: q, restored: true } }); }, [BOSS, q]);
    await restore();
    await page.clock.runFor(300);
    const a = await page.evaluate(() => ({ panels: document.querySelectorAll(".exp-panel").length, cards: document.querySelectorAll(".exp-panel .card, .exp-panel .deckcard").length,
      note: (document.querySelector(".exp-restored") || {}).textContent || null, ta: (document.querySelector(".exp-panel textarea") || {}).value,
      e: APP.screens.explore.debug().enc }));
    if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, "w6_restored_960x600.png") });
    await restore();                                                                     // 同一份還原副本再來一次：還是一張卡
    await page.clock.runFor(300);
    const b = await page.evaluate(() => ({ panels: document.querySelectorAll(".exp-panel").length, ta: (document.querySelector(".exp-panel textarea") || {}).value }));
    const ok = a.panels === 1 && a.e && a.e.phase === "question" && a.e.myMode === "free" && a.note && a.note.includes("伺服器重新啟動過")
      && a.ta === "地軸傾斜，所以" && b.panels === 1 && b.ta === "地軸傾斜，所以";
    return [ok, { a: { ...a, e: a.e && { phase: a.e.phase, myMode: a.e.myMode } }, b }];
  },
  async w6_restored_mode_offer_keeps_remaining_time(page) {
    await island(page, "&g08=1");
    await page.evaluate(id => { const d = APP.screens.explore.debug(), e = d.world.encounters.find(x => x.encounter_id === id);
      const b = { hp: 6, hp_max: 6, round: 3, max_rounds: 8, alive: ["alice", "bob"], last: [],
        members: [{ user: "alice", alive: true, answered: false }, { user: "bob", alive: true, answered: false }] };
      APP.mockEmit({ kind: "exp", type: "EXP_BATTLE", payload: { encounter_id: id, encounter: { ...e, line: "", question: null, battle: b }, battle: b,
        mode_offer: { round: 3, options: ["free", "compose"], can_skip: true, left_s: 14 }, restored: true } }); }, BOSS);
    await page.clock.runFor(200);
    const t = await timerText(page), e = await D(page);
    const note = await page.evaluate(() => (document.querySelector(".exp-restored") || {}).textContent || null);
    const ok = e && e.phase === "mode" && /還有 14 秒/.test(t || "") && note && note.includes("剩下的時間都和剛才一樣");
    return [ok, { t, e: e && e.phase, note }];
  },
  async w6_answer_already_submitted_after_retry_waits_without_error(page) {   // W6-1：重送後 ALREADY_SUBMITTED＝已收下：不報錯、不卡在「判定中」
    await modeScreen(page, "&g08=1&solo");
    await page.click("[data-mode=free]");
    await page.waitForFunction(() => APP.screens.explore.debug().enc.phase === "question");
    await page.evaluate(() => { APP.api.send = () => Promise.resolve(null); });           // 送出去後 Server 沒有馬上回結果
    await page.fill(".exp-panel textarea", "地軸傾斜而且方向固定，所以陽光直射的位置會移動。");
    await bet(page, 2);
    await page.click(".exp-panel >> text=\"送出 ▸\"");
    await page.clock.runFor(100);
    await page.evaluate(() => APP.mockEmit({ kind: "reply", action: "EXP_ANSWER", ok: false, payload: { code: "ALREADY_SUBMITTED", accepted: true } }));
    await page.clock.runFor(200);
    const a = { e: await D(page), t: await panelText(page), toast: await page.evaluate(() => [...document.querySelectorAll(".toast")].map(n => n.textContent)) };
    if (process.env.SHOT_DIR) await page.screenshot({ path: path.join(process.env.SHOT_DIR, "w6_answer_accepted_960x600.png") });
    const ok = a.e && a.e.phase === "submitted" && a.t.includes("答案已經交出") && !a.t.includes("判定中") && noWrong(a.t) && a.toast.length === 0;
    return [ok, { e: a.e && a.e.phase, t: a.t.slice(0, 200), toast: a.toast }];
  },
};

CASES.r1_team_offer_on_result_card_ready_after_5s_visible_countdown_round_passes_twice_then_next_works.capMs = 90000;   // 兩個完整回合的遊戲時間
CASES.r1_passed_note_on_long_compose_result_seen_without_scroll_960_and_600.capMs = 120000;
if (process.env.SHOT_DIR) for (const k of ["r2_r3_boss_fight_hint_never_overlaps_and_mode_hides_concept_chip", "r1_passed_note_on_long_compose_result_seen_without_scroll_960_and_600"]) CASES[k].capMs = 900000;   // 截圖（WebGL）很慢：只在要截圖時放寬
require("./clocked").run(CASES, { gl: true, noRender: true, hasTouch: true, viewport: { width: 960, height: 600 }, warmup: page => island(page, "") });
