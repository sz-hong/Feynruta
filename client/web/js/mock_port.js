/* 假伺服器的回港卡（W5 G10；protocol「EAI W5（G10）」）。網址加 &port=try|none|teach 決定離島後的卡：
 *   try    「這次你看了大家量影子，要自己試一次嗎？」（try_yourself）
 *   teach  「學徒想幫村民搭棚，你要檢查牠的做法嗎？」（teach_check；檢查本身在島上，見 APP.createMockTeachCheck）
 *   none   kind none：沒有卡（Client 什麼都不顯示）
 * 再登島的目標在 mock_explore.js（&landing=landed|swapped|teach|free）。
 *
 *   const port = APP.createMockPort(emit, { later, kind })
 *   port.leave()          離島（LEAVE_ROOM 之後）：offered 的卡送一次
 *   port.harborEnter()    進港（HARBOR_ENTER 之後）：offered 的卡再送一次（Client 以 card_id 去重）
 *   port.send(action, json)  EXP_PORT_CHOICE
 *
 *   const tc = APP.createMockTeachCheck({ none })   島上的 EXP_PORT_CHECK（mock_explore.js；&tc=none → teach_check null）
 *   tc.step({action?, choice_id?}) → view | null | 錯誤字串
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const N = () => APP.expPort.NAMES;

  const RULE = { name: "太陽越高影子越短", content: "同一根桿子，太陽越高，影子越短。", source: "課本 第 2 章" };
  const CHOICES = [{ card_id: "k_pole", text: "兩次量的是同一根桿子。" }, { card_id: "k_sun", text: "中午太陽最高。" },
                   { card_id: "k_wind", text: "那天風很大。" }];
  const SCENES = [{ variant_id: "v_tent", prompt: "學徒想幫村民搭棚，要知道中午棚子的影子會不會最短。" },
                  { variant_id: "v_well", prompt: "學徒想知道井邊的竹竿，傍晚的影子會不會比中午長。" }];

  APP.createMockTeachCheck = function (opts) {
    let tc = null;
    function view() {
      const actions = [];
      if (!tc.done) {
        if (!tc.noMore) actions.push("change_condition");
        if (tc.picked === null) actions.push("missing_evidence");
        actions.push("finish");
      }
      return { concept_id: "shadow", point_id: "p1", speaker: "apprentice", rule: RULE, scene: SCENES[tc.scene],
               claim: { choice_id: "c_short", text: "中午影子最短。" }, shown: [CHOICES[1]], evidence_choices: CHOICES,
               actions, no_more_conditions: tc.noMore, done: tc.done,
               result: tc.picked === null ? null : { verdict: tc.picked === "k_pole" ? "ok" : "wrong", picked: tc.picked,
                 missing: CHOICES[0], correction: "要先確定兩次量的是同一根桿子，比較影子才公平。", source: "課本 第 2 章" } };
    }
    return {
      step(p) {
        if (opts.none) return null;                                 // 新島上沒有可示範的新場景
        if (!p.action) { if (!tc) tc = { scene: 0, picked: null, noMore: false, done: false }; return view(); }
        if (!tc || !view().actions.includes(p.action)) return "現在還不能做這件事。";
        if (p.action === "finish") tc.done = true;
        else if (p.action === "missing_evidence") tc.picked = p.choice_id;
        else if (tc.scene + 1 < SCENES.length) { tc.scene++; tc.picked = null; if (tc.scene + 1 >= SCENES.length) tc.noMore = true; }
        else tc.noMore = true;
        return view();
      },
    };
  };

  APP.createMockPort = function (emit, opts) {
    const later = opts.later || ((ms, fn) => setTimeout(fn, ms));
    const kind = opts.kind;
    let card = null;

    function make() {
      if (kind === "none") return { pack_id: "astro", card_id: "pc_none", kind: "none", template_id: "port.none", text: "回大廳", target: null, reason_key: "port.none" };
      if (kind === "teach")
        return { pack_id: "astro", card_id: "pc_teach", kind: "teach_check", template_id: "port.teach_check",
                 text: "學徒想幫村民搭棚，你要檢查牠的做法嗎？", target: { concept_id: "shadow", point_id: "p1", zone: 0 },
                 reason_key: "port.teach_check" };
      if (kind === "try" || kind === "xss")
        return { pack_id: "astro", card_id: "pc_try", kind: "try_yourself", template_id: "next.try_yourself",
                 text: kind === "xss" ? "<img src=x onerror=window.__xss=1>自己試一次？" : "這次你看了大家量影子，要自己試一次嗎？",
                 target: { concept_id: "shadow", point_id: "p1", zone: 0 }, reason_key: "next.try_yourself", state: "offered" };
      return null;
    }
    const pub = c => { const { state, ...rest } = c; return rest; };
    function offer() { if (card && card.state === "offered") later(150, () => emit({ kind: "port", card: pub(card) })); }
    const reply = (action, ok, payload) => later(120, () => emit({ kind: "reply", action, ok, payload }));

    return {
      leave() { if (!card) { card = make(); if (card) card.state = "offered"; } offer(); },
      harborEnter() { offer(); },
      send(action, json) {
        const p = JSON.parse(json || "{}");
        if (!card || p.card_id !== card.card_id) { reply(action, false, { code: "WRONG_STEP" }); return ""; }
        if (action === N().CHOICE) {
          if (!["accept", "decline"].includes(p.action)) return "沒有這個選擇。";
          const want = p.action === "accept" ? "chosen" : "declined";
          if (card.state !== "offered" && card.state !== want) { reply(action, false, { code: "WRONG_STEP" }); return ""; }
          card.state = want;
          reply(action, true, { card_id: card.card_id, state: want });
          return "";
        }
        return "現在還不能做這件事。";
      },
    };
  };
})();
