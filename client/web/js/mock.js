/* 假伺服器：在瀏覽器直接開 index.html（或加 ?mock）時代替 Python 的 GameBridge。
 * 只用來預覽與開發畫面，不是遊戲邏輯的依據（真正的規則在 Server 與 client/rules/validate.py）。
 *
 * 網址參數：
 *   ?mock                     使用假伺服器
 *   &user=小明                 自動登入
 *   &jump=CHALLENGE           直接跳到某一步（BET EXPLAIN CHALLENGE MARK REPAIR SUMMARY）
 *   &mode=hunt|daily|fib      直接開始抓冒牌句、每日一橋或真假大考驗
 *   &mode=explore             直接登上探險島（&preset=boss：第一區已可挑戰關主；&preset=summit：只剩守塔者）
 *   &screen=lobby|room|learning
 *   &judge=manual             使用對照模式（自評），預設為 AI 判定
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});

  const PACKS = [{
    pack_id: "jh-science-seasons", title: "國中自然：季節與太陽",
    concepts: [
      { concept_id: "seasons-cause", title: "季節成因", point_count: 4 },
      { concept_id: "day-length", title: "晝夜長短", point_count: 4 },
      { concept_id: "solar-altitude", title: "太陽高度角", point_count: 4 },
    ],
  }];
  const POINTS = [
    { point_id: "p1", name: "地軸傾斜", content: "地球自轉軸相對公轉軌道面傾斜約 23.5 度" },
    { point_id: "p2", name: "地軸方向固定", content: "地球公轉時，地軸指向的方向保持不變" },
    { point_id: "p3", name: "入射角與能量", content: "陽光入射角越大（越直射），單位面積接收的能量越多，溫度越高" },
    { point_id: "p4", name: "距離的角色", content: "季節與日地距離關係不大；北半球夏天時地球反而離太陽較遠" },
  ];
  const RULES = "<h3>築橋對戰／速橋</h3><ol><li>押 → 講 → 挑戰 → 揭曉 → 修復</li><li>押得準最划算</li><li>講的時候不看資料</li>"
    + "<li>挑戰：問 1 題、可插 1 面紅旗</li><li>用提示不扣分</li></ol><p>（預覽模式的規則卡；實際內容由 Python 提供）</p>";
  const FOG = [
    { sentences: [{ sentence_id: "s1", text: "地球的自轉軸傾斜約 23.5 度。" }, { sentence_id: "s2", text: "夏天比較熱，主要是因為地球離太陽比較近。" },
      { sentence_id: "s3", text: "陽光越直射，同一面積得到的能量越多。" }], errors: ["s2"], correct: "距離不是主因，陽光入射角度才是。",
      reason_choices: ["距離不是主因，陽光入射角度才是", "地球的自轉軸其實沒有傾斜", "陽光越斜射才越熱"], correct_choice: 0 },
    { sentences: [{ sentence_id: "s1", text: "公轉時地軸的方向保持不變。" }, { sentence_id: "s2", text: "所以南北半球會輪流比較直接受到陽光照射。" },
      { sentence_id: "s3", text: "因此南北半球同時是夏天、同時是冬天。" }], errors: ["s3"], correct: "南北半球的季節相反。",
      reason_choices: ["地軸方向其實會一直改變", "南北半球的季節相反", "南北半球都沒有季節"], correct_choice: 1 },
  ];

  function blank(user) {
    return {
      mode: null, step: null, concept_id: null, actors: [], concepts: [], teams: {}, assignment: {}, bridges: null, questions: {},
      chat: [], answer_card: null, reveal: null, repair_todo: null, score: null, challenged: false,
      hunt_round: null, hunt_results: {}, daily_items: null, daily_results: {}, recall_checks: {},
      fib_round: null, fib_options: null, fib_results: {},
      paused: false, user: user || null, connected: !!user, lobby: null, ai_status: null, learning_update: null,
      ended: null, kicked: false, pause: null, assignment_meta: {}, my_team: null, meta: {}, hints_left: 2,
      hinted_points: [], submitted_steps: [],
    };
  }

  APP.createMock = function (emit, params) {
    let screen = "login", conn = "disconnected", st = blank(), fast = false, exp = null;
    const opp = "小華", judge = params.get("judge") === "manual" ? "manual" : "ai";
    const later = (ms, fn) => (fast ? fn() : setTimeout(fn, ms));
    const clone = o => JSON.parse(JSON.stringify(o));
    const push = changed => {
      const cid = st.concept_id;
      st.my_team = Object.keys(st.teams || {}).find(t => (st.teams[t] || []).includes(st.user)) || null;
      st.meta = st.assignment_meta[cid] || {};
      emit({ kind: "state", screen, changed, conn, server: "http://127.0.0.1:8000", state: clone(st) });
    };
    const toast = (text, level = "info") => emit({ kind: "toast", text, level });
    const rooms = () => [
      { code: "W4TX", mode: "expedition", pack_title: "國中自然：季節與太陽", members: 2, capacity: 4, status: "PLAYING", current_step: "EXPLORE" },
      { code: "B8LN", mode: "expedition", pack_title: "國中自然：季節與太陽", members: 1, capacity: 1, status: "PLAYING", current_step: "EXPLORE" },
      { code: "F5MK", mode: "fib", pack_title: "國中自然：季節與太陽", members: 2, capacity: 6, status: "LOBBY", current_step: null },
      { code: "Z9RT", mode: "bridge", pack_title: "國中自然：季節與太陽", members: 4, capacity: 4, status: "PLAYING", current_step: "CHALLENGE" },
    ];
    const setStep = (step, actors) => { st.step = step; st.actors = actors || [st.user, opp]; push(["step", "actors"]); };

    // ------------------------------------------------------------------ 大廳與配對
    function lobbyStatus(creator, teams, size, ai) {
      const members = teams.A.length + teams.B.length, cap = size * 2, missing = cap - members;
      const slots = ai && teams.A.length && teams.B.length ? missing : ai ? missing : 0;
      st.lobby = { code: "K7Q2", creator, teams, capacity: cap, missing, can_start: missing === 0 || (ai && slots === missing), ai_fill_slots: ai ? missing : 0 };
    }
    function startGame(solo) {
      const cid = "seasons-cause";
      st.concepts = [PACKS[0].concepts[0]];
      if (!st.lobby) lobbyStatus(st.user, { A: [st.user], B: [opp] }, 1, false);
      st.teams = clone(st.lobby.teams);
      if (solo) st.teams = { A: [st.user], B: ["AI學徒B"] };
      st.concept_id = cid;
      st.mode = solo ? "solo" : "bridge";
      st.assignment[cid] = [POINTS[0], POINTS[2]].map(p => ({ point_id: p.point_id, name: p.name }));
      st.assignment_meta[cid] = solo
        ? { stage: "novice", bet_mode: "per_point", sampled: null, primer: "地球繞太陽公轉時，自轉軸一直傾斜約 23.5 度，而且指向固定……" }
        : { stage: "novice", bet_mode: "per_point", sampled: null, primer: null };
      screen = "game";
      st.step = "BET"; st.actors = [st.user];
      push(["screen", "mode", "concepts", "teams", "assignment", "step", "actors", "concept_id"]);
    }
    function startHunt(difficulty) {
      st.mode = "hunt"; st.concepts = [PACKS[0].concepts[0]]; st.teams = { A: [st.user], B: [] };
      st.concept_id = "seasons-cause"; screen = "game"; st._hunt = 0; st._difficulty = difficulty || "normal";
      st.step = "HUNT"; st.actors = [st.user];
      huntRound();
      push(["screen", "mode", "concepts", "teams", "step", "actors", "concept_id", "hunt_round"]);
    }
    function huntRound() {
      const f = FOG[st._hunt];
      st.hunt_round = { round: st._hunt + 1, total: FOG.length, concept_id: st.concept_id, difficulty: st._difficulty, sentences: f.sentences,
        marked_sentence_id: st._difficulty === "easy" ? f.errors[0] : null, reason_choices: st._difficulty === "hard" ? [] : f.reason_choices };
    }
    const FIB_Q = [{ point_id: "p1", name: "地軸傾斜", content: POINTS[0].content }, { point_id: "p4", name: "距離的角色", content: POINTS[3].content }];
    function startFib() {
      st.mode = "fib"; st.concepts = [PACKS[0].concepts[0]]; st.teams = { A: [st.user, opp], B: [] }; screen = "game"; st._fib = 0;
      fibRound();
      push(["screen", "mode", "concepts", "teams", "concept_id"]);
    }
    function fibRound() {
      const q = FIB_Q[st._fib];
      st.fib_round = { round: st._fib + 1, total: FIB_Q.length, concept_id: "seasons-cause", point_id: q.point_id, prompt: `關於「${q.name}」，哪一個說法是對的？` };
      st.fib_options = null; st.step = "FIB_WRITE"; st.actors = [st.user, opp];
      push(["step", "actors", "fib_round", "fib_options"]);
    }
    function startDaily() {
      st.mode = "daily"; st.concepts = [PACKS[0].concepts[0]]; st.teams = { A: [st.user], B: [] }; screen = "game";
      st.step = "DAILY"; st.actors = [st.user];
      st.daily_items = [
        { item_id: "d1", kind: "lesson", concept_id: "seasons-cause", point_id: "p4", prompt: "用 1–2 句講清楚「距離的角色」。" },
        { item_id: "d2", kind: "concept", concept_id: "seasons-cause", point_id: "p1", prompt: "用 1–2 句講清楚「地軸傾斜」。" },
        { item_id: "d3", kind: "practice", concept_id: "seasons-cause", point_id: "p3", prompt: "用 1–2 句講清楚「入射角與能量」。" }];
      push(["screen", "mode", "concepts", "teams", "step", "actors", "daily_items"]);
    }

    // ------------------------------------------------------------------ 遊戲動作
    const myStones = [];
    function revealBridges(payload) {
      const me = st.my_team || "A", other = me === "A" ? "B" : "A";
      const mine = (payload.stones || []).map((s, i) => ({ stone_id: `${me}${i + 1}`, kind: "text", text: s.text, chain: false, author: st.user }));
      mine.push({ stone_id: `${me}c`, kind: "text", text: payload.chain || "因為地軸傾斜，所以有季節。", chain: true, author: st.user });
      myStones.splice(0, myStones.length, ...mine);
      const theirs = [
        "太陽直射時，單位面積接收的能量較多。", "夏天是因為地球離太陽比較近。", "北半球夏至時白天最長。", "月亮也會繞地球轉。",
      ].map((text, i) => ({ stone_id: `${other}${i + 1}`, kind: "text", text, chain: false }));
      theirs.push({ stone_id: `${other}c`, kind: "text", text: "因為日照角度大且時間長，所以夏天較熱。", chain: true });
      st.bridges = { [me]: mine, [other]: theirs };
    }
    function verdicts() {
      const me = st.my_team || "A", other = me === "A" ? "B" : "A";
      const mv = ["ok", "partial", "wrong", "ok", "ok", "ok"];
      const list = st.bridges[me].map((s, i) => ({ stone_id: s.stone_id, team: me, verdict: s.chain ? "ok" : mv[i % mv.length],
        point_id: s.chain ? null : POINTS[i % 4].point_id, note: mv[i % mv.length] === "partial" ? "還要說明日照時間也會變長。" : "",
        correction: mv[i % mv.length] === "wrong" ? "季節來自地軸傾斜造成的日照角度與時間差異，不是距離。" : null, flag_count: 0 }));
      const ov = ["ok", "wrong", "ok", "irrelevant", "ok"];
      st.bridges[other].forEach((s, i) => list.push({ stone_id: s.stone_id, team: other, verdict: ov[i], point_id: null,
        note: "", correction: ov[i] === "wrong" ? "距離不是季節的主因；北半球夏天地球反而離太陽較遠。" : null, flag_count: s.stone_id === st._flag ? 1 : 0 }));
      const flagged = list.filter(v => v.flag_count).map(v => v.stone_id);
      return { order: list.map(v => v.stone_id).filter(id => !flagged.includes(id)).concat(flagged), verdicts: list,
        fog: { sentences: [{ sentence_id: "s2", is_error: true, correction: "距離不是主因，陽光入射角度才是。" }] }, unwritten_answers: [] };
    }
    function maybeFinishChallenge() {
      const mine = new Set((st.bridges[st.my_team] || []).map(s => s.stone_id));
      const incoming = Object.values(st.questions).filter(q => mine.has(q.target_stone_id));
      if (st.challenged && incoming.length && incoming.every(q => q.answer)) later(800, afterChallenge);
    }
    function afterChallenge() {
      st.ai_status = { request_id: "ai1", kind: "verify_bridge", attempt: 1, state: "working" };
      setStep("AI_PENDING", []);
      push(["ai_status"]);
      later(2600, () => {
        st.ai_status = null;
        if (judge === "manual") {
          st.answer_card = { points: POINTS.map(p => ({ ...p, source: "國中自然課本第 3 冊" })) };
          push(["answer_card"]);
          setStep("MARK", [st.user]);
        } else afterReveal();
      });
    }
    function afterReveal() {
      st.reveal = verdicts();
      const bad = st.reveal.verdicts.filter(v => v.team === st.my_team && (v.verdict === "wrong" || v.verdict === "partial"));
      st.repair_todo = { items: bad.map(v => ({ point_id: v.point_id, chain: false, original: (myStones.find(s => s.stone_id === v.stone_id) || {}).text,
        needs_why: v.verdict === "wrong" })) };
      push(["reveal", "repair_todo", "ai_status"]);
      setStep("REPAIR", [st.user]);
    }

    const handlers = {
      BET() {
        st.submitted_steps.push(st.step);
        later(700, () => { setStep("EXPLAIN", [st.user]); });
      },
      SUBMIT_STONES(p) {
        st.submitted_steps.push("EXPLAIN");
        later(900, () => {
          revealBridges(p);
          push(["bridges"]);
          setStep("CHALLENGE", [st.user]);
          later(1800, () => {
            const target = st.bridges[st.my_team][0];
            st.questions.q1 = { question_id: "q1", target_stone_id: target.stone_id, card: "why", from_team: st.my_team === "A" ? "B" : "A",
              text: "為什麼「" + target.text.slice(0, 10) + "」會成立？", answer: null };
            push(["questions"]);
          });
        });
        return { stone_ids: [] };
      },
      USE_HINT(p) { st.hints_left -= 1; st.hinted_points.push(p.point_id); return { hint: "想一想：陽光照在地面的角度，會影響同一塊面積拿到多少能量。" }; },
      CHALLENGE(p) {
        const id = "q" + (Object.keys(st.questions).length + 1);
        st.questions[id] = { question_id: id, target_stone_id: p.target_stone_id, card: p.card, text: p.text, from_team: st.my_team, answer: null };
        st._flag = p.flag_stone_id; st.challenged = true;
        push(["questions", "challenged"]);
        later(1500, () => { st.questions[id].answer = "因為陽光的入射角度不同。"; push(["questions"]); maybeFinishChallenge(); });
        later(1200, () => { st.chat.push({ from: opp, text: "我覺得第二句怪怪的，距離真的是主因嗎？" }); push(["chat"]); });
        return { question_id: id };
      },
      ANSWER(p) { st.questions[p.question_id].answer = p.text; push(["questions"]); maybeFinishChallenge(); },
      CHAT(p) { st.chat.push({ from: st.user, text: p.text }); push(["chat"]); },
      SELF_MARK() { later(700, afterReveal); },
      DISPUTE() { toast("已送出質疑。"); },
      REPAIR() {
        later(800, () => {
          st.score = { brightness: 17, max: 24, stars: 2, xp: 14,
            xp_items: [{ reason: "point_ok", amount: 6 }, { reason: "bet", amount: 1 }, { reason: "chain", amount: 2 },
              { reason: "question", amount: 2 }, { reason: "flag", amount: 2 }, { reason: "repair", amount: 1 }] };
          st.learning_update = { xp_awarded: [], new_badges: [{ name: "鷹眼", tier: "bronze" }], lesson_added: 1, stage_changes: [] };
          push(["score", "learning_update"]);
          setStep("SUMMARY", []);
        });
      },
      HUNT(p) {
        const f = FOG[st._hunt], picked = p.sentence_ids || [];
        const ok = st._difficulty === "easy" ? (p.reason || {}).choice === f.correct_choice : picked.some(x => f.errors.includes(x));
        const res = { round: st._hunt + 1, error_sentence_ids: f.errors, corrections: f.errors.map(sid => ({ sentence_id: sid, correct: f.correct })),
          correct_choice: f.correct_choice, points: ok ? 2 : picked.length ? -1 : 0 };
        st.hunt_results[res.round] = res; st._hits = (st._hits || 0) + (ok ? 1 : 0);
        push(["hunt_results"]);
        later(1200, () => {
          st._hunt += 1;
          if (st._hunt < FOG.length) { huntRound(); push(["hunt_round"]); }
          else { st.score = { xp: Math.max(0, Object.values(st.hunt_results).reduce((a, r) => a + r.points, 0)), rounds: FOG.length, hits: st._hits };
                 st.learning_update = { xp_awarded: [], new_badges: [], lesson_added: 0, stage_changes: [] };
                 push(["score", "learning_update"]); setStep("SUMMARY", []); }
        });
        return res;
      },
      FIB_WRITE(p) {
        st._fake = p.text;
        later(900, () => {
          const q = FIB_Q[st._fib];
          st._opts = [{ option_id: "o1", text: "地球離太陽比較近的時候就是夏天", mine: false }, { option_id: "o2", text: q.content, mine: false, truth: true },
            { option_id: "o3", text: p.text, mine: true }];
          st.fib_options = { round: st._fib + 1, options: st._opts.map(({ option_id, text, mine }) => ({ option_id, text, mine })) };
          st.step = "FIB_VOTE"; push(["fib_options", "step"]);
        });
      },
      FIB_VOTE(p) {
        later(900, () => {
          const q = FIB_Q[st._fib], truth = st._opts.find(o => o.truth).option_id;
          const res = { round: st._fib + 1, truth_option_id: truth, my_vote: p.option_id, fooled: 1, points: (p.option_id === truth ? 2 : 0) + 1,
            options: st._opts.map(o => ({ option_id: o.option_id, text: o.text, is_truth: !!o.truth, votes: o.mine ? 1 : o.option_id === p.option_id ? 1 : 0 })),
            correction: { name: q.name, content: q.content, source: "國中自然課本第 3 冊" } };
          st.fib_results[res.round] = res; push(["fib_results"]);
          st._fib += 1;
          if (st._fib < FIB_Q.length) fibRound();
          else { st.score = { xp: Object.values(st.fib_results).reduce((a, r) => a + r.points, 0), rounds: FIB_Q.length,
                   truth_hits: Object.values(st.fib_results).filter(r => r.my_vote === r.truth_option_id).length, fooled: FIB_Q.length };
                 st.learning_update = { xp_awarded: [], new_badges: [], lesson_added: 0, stage_changes: [] };
                 push(["score", "learning_update"]); setStep("SUMMARY", []); }
        });
      },
      RECALL(p) {
        later(500, () => { st.recall_checks[p.item_id] = { name: "重點", content: POINTS.find(x => x.point_id === st.daily_items.find(i => i.item_id === p.item_id).point_id).content, source: "國中自然課本第 3 冊" };
          push(["recall_checks"]); });
      },
      RECALL_MARK(p) {
        st.daily_results[p.item_id] = { item_id: p.item_id, verdict: p.verdict, correction: p.verdict === "ok" ? null : st.recall_checks[p.item_id].content,
          points: { ok: 2, partial: 1, wrong: 0 }[p.verdict] };
        delete st.recall_checks[p.item_id];
        push(["daily_results", "recall_checks"]);
        if (Object.keys(st.daily_results).length === st.daily_items.length) later(700, () => {
          const sq = { ok: "🟩", partial: "🟨", wrong: "🟥" };
          st.score = { xp: Object.values(st.daily_results).reduce((a, r) => a + r.points, 0), grid: st.daily_items.map(i => sq[st.daily_results[i.item_id].verdict]).join("") };
          st.learning_update = { xp_awarded: [{ reason: "review", amount: 4 }], new_badges: [], lesson_added: 0, stage_changes: [] };
          push(["score", "learning_update"]); setStep("SUMMARY", []);
        });
      },
    };
    const ALLOWED = { BET: ["BET"], EXPLAIN: ["SUBMIT_STONES", "USE_HINT"], CHALLENGE: ["CHALLENGE", "ANSWER", "CHAT"],
      MARK: ["SELF_MARK", "DISPUTE", "CHAT"], REPAIR: ["REPAIR"], HUNT: ["HUNT"], DAILY: ["RECALL", "RECALL_MARK"],
      FIB_WRITE: ["FIB_WRITE"], FIB_VOTE: ["FIB_VOTE"] };

    function send(action, json) {
      if (action.startsWith("EXP_")) return exp ? exp.send(action, json) : "你不在探險島上。";
      const p = JSON.parse(json || "{}");
      if (!(ALLOWED[st.step] || []).includes(action)) return "現在還不能做這件事。";
      if (action === "SUBMIT_STONES" && (p.stones || []).length < 2) return "句數不符合規定：至少 2 句；上限為「重點數 + 1」句（至少可寫 5 句）。";
      if (action === "CHALLENGE" && st.challenged) return "這一步你已經送出過了。";
      if (action === "FIB_WRITE" && (p.text || "").length < 4) return "內容格式不正確，請檢查後再送出。";
      if (action === "CHALLENGE" && !p.target_stone_id) return "這一步還沒輪到你。";
      if (action === "CHALLENGE" && (p.text || "").length < 8) return "內容格式不正確，請檢查後再送出。";
      if (action === "USE_HINT" && st.hints_left <= 0) return "這一場的提示已經用完，或這個重點已經用過提示。";
      const result = handlers[action](p) || {};
      later(120, () => emit({ kind: "reply", action, ok: true, payload: result }));
      if (["BET", "SUBMIT_STONES", "USE_HINT"].includes(action)) push(["local"]);
      return "";
    }

    // ------------------------------------------------------------------ 學習歷程
    function learning() {
      emit({ kind: "learning", history: [
        { session_id: 14, ended_at: "2026-12-01T08:10:00", mode: "daily", pack_id: "jh-science-seasons", stars: 0, xp: 5 },
        { session_id: 13, ended_at: "2026-11-30T20:00:00", mode: "hunt", pack_id: "jh-science-seasons", stars: 0, xp: 6 },
        { session_id: 12, ended_at: "2026-11-30T14:20:00", mode: "bridge", pack_id: "jh-science-seasons", stars: 2, xp: 14 },
        { session_id: 9, ended_at: "2026-11-28T10:05:00", mode: "solo", pack_id: "jh-science-seasons", stars: 3, xp: 18 }] });
      emit({ kind: "learning", profile: {
        total_xp: 43, due_reviews: 2, mode_counts: { bridge: 1, solo: 1, hunt: 1, daily: 1 },
        calibration_curve: [{ session_id: 4, average: -0.5 }, { session_id: 9, average: 1.0 }, { session_id: 12, average: 1.8 }],
        xp_by_reason: { point_ok: 18, bet: 3, chain: 6, question: 5, flag: 4, repair: 6, hunt: 6, daily: 5 },
        stages: [{ pack_id: "jh-science-seasons", chapter_id: "ch1", stage: "novice", probe_passed: false }],
        badges: [
          { name: "準星", tier: "silver", value: 3, next: 5 }, { name: "閉卷建築師", tier: "bronze", value: 4, next: 10 },
          { name: "鷹眼", tier: "bronze", value: 1, next: 3 }, { name: "錯題翻轉", tier: null, value: 0, next: 1 },
          { name: "迷霧獵人", tier: "bronze", value: 6, next: 20 }, { name: "每日一橋", tier: null, value: 1, next: 3 }] } });
      emit({ kind: "learning", review: {
        lessons: [{ pack_id: "jh-science-seasons", concept_id: "seasons-cause", point_id: "p4", due: "d1", quote: "夏天是因為地球離太陽比較近" }],
        concepts_due: [{ pack_id: "jh-science-seasons", concept_id: "day-length", next_due: "2026-12-02" }] } });
    }
    function replayData(id) {
      const s = blank(st.user || "小明");
      const save = st; st = s; st.teams = { A: [st.user], B: [opp] }; st.my_team = "A";
      revealBridges({ stones: [{ text: "地球的自轉軸是傾斜的。" }, { text: "夏天太陽比較高。" }, { text: "夏天是因為地球離太陽比較近。" }] });
      const r = verdicts();
      const data = { teams: st.teams, concepts: [{ concept_id: "seasons-cause", title: "季節成因", bridges: st.bridges, verdicts: r.verdicts, questions: [] }],
        score: { brightness: 17, max: 24, stars: 2 } };
      st = save;
      return data;
    }

    // ------------------------------------------------------------------ 介面（與 GameBridge 同名）
    const api = {
      ready() {
        push(["screen", "all"]);
        if (st.user) emit({ kind: "packs", packs: PACKS });
        const user = params.get("user") || (params.get("jump") || params.get("screen") || params.get("mode") ? "小明" : null);
        if (user && !st.user) autoplay(user);
      },
      login(server, user, pw) {
        if (!user || !pw) { toast("帳號或密碼錯誤。", "error"); emit({ kind: "reply", action: "LOGIN", ok: false, payload: {} }); return; }
        later(500, () => {
          st = blank(user); screen = "lobby"; conn = "connected";
          push(["screen", "conn"]);
          emit({ kind: "packs", packs: PACKS });
          emit({ kind: "rooms", rooms: rooms() });
        });
      },
      register(server, user, pw) {
        later(500, () => { toast("註冊成功，請登入。"); emit({ kind: "reply", action: "REGISTER", ok: true, payload: {} }); });
      },
      logout() { st = blank(); screen = "login"; conn = "disconnected"; push(["screen", "conn"]); },
      listRooms() { emit({ kind: "rooms", rooms: rooms() }); },
      createRoom(json) {
        const p = JSON.parse(json);
        if (!(p.concept_ids || []).length) { toast("請選 1 到 3 個概念。", "error"); return; }
        st._pendingMode = p.mode;
        lobbyStatus(st.user, { A: [st.user], B: [] }, p.team_size || 1, !!p.ai_fill);
        screen = "room"; push(["screen", "lobby"]);
        later(2500, () => { if (screen !== "room") return; st.lobby.teams.B.push(opp); lobbyStatus(st.user, st.lobby.teams, p.team_size || 1, !!p.ai_fill); push(["lobby"]); });
      },
      expedition(json) {
        const p = JSON.parse(json || "{}");
        screen = "explore"; push(["screen"]);
        exp = APP.createMockExpedition(emit, { judge, later, preset: params.get("preset") });
        later(300, () => exp && exp.start(st.user, p.pack_id));
      },
      expMove(x, z, h) { if (exp) exp.move(x, z, h); },
      joinRoom(code, team) {
        if (rooms().some(r => r.code === code && r.mode === "expedition")) { api.expedition("{}"); return; }
        const teams = { A: [opp], B: [] }; teams[team].push(st.user);
        lobbyStatus(opp, teams, 1, false);
        screen = "room"; push(["screen", "lobby"]);
        later(3000, () => { if (screen === "room") startGame(false); });
      },
      solo(json) {
        const p = JSON.parse(json || "{}");
        later(600, () => (p.mode === "hunt" ? startHunt(p.difficulty) : p.mode === "daily" ? startDaily() : startGame(true)));
      },
      startGame() { if (st._pendingMode === "fib") startFib(); else startGame(false); },
      leaveRoom() { if (exp) { exp.leave(); exp = null; } const u = st.user; st = blank(u); screen = "lobby"; push(["screen"]); emit({ kind: "rooms", rooms: rooms() }); },
      send,
      showScreen(name) { screen = name; push(["screen"]); if (name === "learning") learning(); },
      loadLearning: learning,
      replay(id) { emit({ kind: "replay", data: replayData(id) }); },
      rules() { return RULES; },
      // 港口：兩艘假玩家的船在海上繞圈
      harborEnter() {
        const npc = [{ user: "小華", x: -6, z: 12, heading: 1.2 }, { user: "阿明", x: 8, z: 16, heading: 2.4 }];
        later(300, () => emit({ kind: "harbor", me: { user: st.user, x: 0, z: 17, heading: Math.PI / 2 }, boats: [{ user: st.user, x: 0, z: 17, heading: Math.PI / 2 }, ...npc] }));
        clearInterval(st._harborTimer);
        let t = 0;
        st._harborTimer = setInterval(() => {
          t += 0.25;
          npc.forEach((b, i) => {
            const a = t * 0.25 + i * 3;
            emit({ kind: "boat", type: "BOAT_UPDATE", user: b.user, x: (i ? 10 : -10) + Math.cos(a) * 7, z: 12 + Math.sin(a) * 4, heading: -a - Math.PI / 2 });
          });
        }, 250);
      },
      harborLeave() { clearInterval(st._harborTimer); },
      boatMove() {},
    };

    function autoplay(user) {
      fast = true;
      st = blank(user); conn = "connected"; screen = "lobby";
      emit({ kind: "packs", packs: PACKS });
      const jump = (params.get("jump") || "").toUpperCase(), scr = params.get("screen"), m = params.get("mode");
      if (m === "hunt") startHunt(params.get("difficulty")); else if (m === "daily") startDaily(); else if (m === "fib") startFib();
      if (m === "explore") { fast = false; api.expedition("{}"); return; }
      if (scr === "room") api.createRoom(JSON.stringify({ pack_id: "jh-science-seasons", concept_ids: ["seasons-cause"], team_size: 1 }));
      if (jump) {
        startGame(false);
        const auto = {
          BET: () => send("BET", JSON.stringify({ concept_id: st.concept_id, bets: st.assignment[st.concept_id].map(p => ({ point_id: p.point_id, level: 2 })) })),
          EXPLAIN: () => send("SUBMIT_STONES", JSON.stringify({ stones: [{ text: "地球的自轉軸是傾斜的。" }, { text: "夏天太陽比較高。" }, { text: "夏天是因為地球離太陽比較近。" }], chain: "因為地軸傾斜，所以太陽直射點會移動，造成四季。" })),
          CHALLENGE: () => { const o = st.bridges[st.my_team === "A" ? "B" : "A"]; send("CHALLENGE", JSON.stringify({ target_stone_id: o[0].stone_id, card: "why", text: "為什麼直射時能量比較多？", flag_stone_id: o[1].stone_id })); send("ANSWER", JSON.stringify({ question_id: "q1", text: "地軸傾斜讓陽光角度改變。" })); },
          MARK: () => send("SELF_MARK", "{}"),
          REPAIR: () => send("REPAIR", "{}"),
        };
        let guard = 0;
        while (st.step && st.step !== jump && auto[st.step] && guard++ < 20) {
          auto[st.step]();
        }
      } else if (scr === "learning") { screen = "learning"; learning(); }
      fast = false;
      push(["screen", "all"]);
      if (screen === "lobby") emit({ kind: "rooms", rooms: rooms() });
    }
    return api;
  };
})();
