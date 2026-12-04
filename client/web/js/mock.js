/* 假伺服器：在瀏覽器直接開 index.html（或加 ?mock）時代替 Python 的 GameBridge。
 * 只用來預覽與開發畫面，不是遊戲邏輯的依據（真正的規則在 Server 與 client/rules/validate.py）。
 *
 * 網址參數：
 *   ?mock                     使用假伺服器
 *   &user=小明                 自動登入
 *   &mode=hunt|daily|fib      直接開始抓冒牌句、每日一橋或真假大考驗
 *   &mode=naval               直接開始海上砲戰（&duration=60：比賽縮短成 60 秒）
 *   &mode=explore             直接登上探險島（&preset=boss：第一區已可挑戰關主；&preset=summit：只剩守塔者；&preset=shared：全島燈火快到第一個里程碑）
 *   &screen=lobby|room|learning
 *   &judge=manual             使用對照模式（自評），預設為 AI 判定
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});

  const PACKS = [{
    pack_id: "jh-science-seasons", title: "國中自然：季節與太陽",
    chapters: [{ chapter_id: "ch1", title: "地球的運動與季節" }],
    concepts: [
      { concept_id: "seasons-cause", title: "季節成因", chapter_id: "ch1", point_count: 4 },
      { concept_id: "day-length", title: "晝夜長短", chapter_id: "ch1", point_count: 4 },
      { concept_id: "solar-altitude", title: "太陽高度角", chapter_id: "ch1", point_count: 4 },
    ],
  }];
  const POINTS = [
    { point_id: "p1", name: "地軸傾斜", content: "地球自轉軸相對公轉軌道面傾斜約 23.5 度" },
    { point_id: "p2", name: "地軸方向固定", content: "地球公轉時，地軸指向的方向保持不變" },
    { point_id: "p3", name: "入射角與能量", content: "陽光入射角越大（越直射），單位面積接收的能量越多，溫度越高" },
    { point_id: "p4", name: "距離的角色", content: "季節與日地距離關係不大；北半球夏天時地球反而離太陽較遠" },
  ];
  const RULES = "<h3>島嶼探險</h3><ol><li>每一區打倒關主，才能進下一區</li><li>走到遭遇旁邊按 Enter 出題</li><li>每題都要選信心 1–3</li></ol>"
    + "<p>（預覽模式的規則卡；實際內容由 Python 提供）</p>";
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
      mode: null, step: null, concept_id: null, actors: [], concepts: [], teams: {}, score: null,
      hunt_round: null, hunt_results: {}, daily_items: null, daily_results: {}, recall_checks: {},
      fib_round: null, fib_options: null, fib_results: {},
      paused: false, user: user || null, connected: !!user, lobby: null, ai_status: null, learning_update: null,
      ended: null, kicked: false, pause: null, my_team: null,
    };
  }

  APP.createMock = function (emit, params) {
    let screen = "login", conn = "disconnected", st = blank(), fast = false, exp = null, naval = null;
    const opp = "小華", judge = params.get("judge") === "manual" ? "manual" : "ai";
    const later = (ms, fn) => (fast ? fn() : setTimeout(fn, ms));
    const clone = o => JSON.parse(JSON.stringify(o));
    const push = changed => {
      st.my_team = Object.keys(st.teams || {}).find(t => (st.teams[t] || []).includes(st.user)) || null;
      emit({ kind: "state", screen, changed, conn, server: "http://127.0.0.1:8000", state: clone(st) });
    };
    const toast = (text, level = "info") => emit({ kind: "toast", text, level });
    const rooms = () => [
      { code: "W4TX", mode: "expedition", pack_title: "國中自然：季節與太陽", members: 2, capacity: 4, status: "PLAYING", current_step: "EXPLORE" },
      { code: "B8LN", mode: "expedition", pack_title: "國中自然：季節與太陽", members: 1, capacity: 1, status: "PLAYING", current_step: "EXPLORE" },
      { code: "F5MK", mode: "fib", pack_title: "國中自然：季節與太陽", members: 2, capacity: 6, status: "LOBBY", current_step: null },
      { code: "N7SE", mode: "naval", pack_title: "國中自然：季節與太陽", members: 3, capacity: 4, status: "LOBBY", current_step: null },
    ];
    const setStep = (step, actors) => { st.step = step; st.actors = actors || [st.user, opp]; push(["step", "actors"]); };

    // ------------------------------------------------------------------ 大廳與配對
    function lobbyStatus(creator, teams, size) {
      const members = teams.A.length + teams.B.length, missing = Math.max(0, 2 - members);   // 真假大考驗 2 人就能開始
      st.lobby = { code: "F5MK", mode: "fib", creator, teams, capacity: size * 2, missing, can_start: missing === 0 };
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
    const handlers = {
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
    const ALLOWED = { HUNT: ["HUNT"], DAILY: ["RECALL", "RECALL_MARK"], FIB_WRITE: ["FIB_WRITE"], FIB_VOTE: ["FIB_VOTE"] };

    function startNaval() {
      naval = APP.createMockNaval(emit, { later });
      screen = "naval"; push(["screen"]);
      later(300, () => naval && naval.start(st.user));
    }
    function send(action, json) {
      if (action.startsWith("EXP_")) return exp ? exp.send(action, json) : "你不在探險島上。";
      if (action.startsWith("SEA_")) return naval ? naval.send(action, JSON.parse(json || "{}")) : "砲戰沒有在進行。";
      const p = JSON.parse(json || "{}");
      if (!(ALLOWED[st.step] || []).includes(action)) return "現在還不能做這件事。";
      if (action === "FIB_WRITE" && (p.text || "").length < 4) return "內容格式不正確，請檢查後再送出。";
      const result = handlers[action](p) || {};
      later(120, () => emit({ kind: "reply", action, ok: true, payload: result }));
      return "";
    }

    // ------------------------------------------------------------------ 學習歷程
    function learning() {
      emit({ kind: "learning", history: [
        { session_id: 18, ended_at: "2026-12-02T19:40:00", mode: "expedition", pack_id: "jh-science-seasons", stars: 3, xp: 21 },
        { session_id: 16, ended_at: "2026-12-02T07:55:00", mode: "daily", pack_id: "jh-science-seasons", stars: 0, xp: 5 },
        { session_id: 15, ended_at: "2026-12-01T20:30:00", mode: "fib", pack_id: "jh-science-seasons", stars: 0, xp: 4 },
        { session_id: 13, ended_at: "2026-11-30T20:00:00", mode: "hunt", pack_id: "jh-science-seasons", stars: 0, xp: 6 },
        { session_id: 12, ended_at: "2026-11-30T14:20:00", mode: "expedition", pack_id: "jh-science-seasons", stars: 2, xp: 14 },
        { session_id: 9, ended_at: "2026-11-28T10:05:00", mode: "bridge", pack_id: "jh-science-seasons", stars: 3, xp: 18 }] });
      emit({ kind: "learning", profile: {
        total_xp: 72, due_reviews: 2, mode_counts: { expedition: 2, daily: 1, fib: 1, hunt: 1, bridge: 1 },
        calibration_curve: [{ session_id: 9, average: 0.6 }, { session_id: 12, average: 1.2 }, { session_id: 18, average: 1.9 }],
        xp_by_reason: { expedition: 35, point_ok: 10, chain: 4, flag: 4, hunt: 6, daily: 5, fib_truth: 2, fib_fool: 2, review: 4 },
        stages: [{ pack_id: "jh-science-seasons", chapter_id: "ch1", stage: "expert", probe_passed: false }],
        learner_model: {
          concepts: [
            { pack_id: "jh-science-seasons", concept_id: "seasons-cause", answered: 7, rate: 0.43, interval_level: 0, next_due: "2026-12-04T08:00:00", due: false, open_lessons: 1, level: "sprout" },
            { pack_id: "jh-science-seasons", concept_id: "day-length", answered: 5, rate: 0.7, interval_level: 1, next_due: "2026-12-02T08:00:00", due: true, open_lessons: 0, level: "growing" },
            { pack_id: "jh-science-seasons", concept_id: "solar-altitude", answered: 6, rate: 0.92, interval_level: 2, next_due: "2026-12-09T08:00:00", due: false, open_lessons: 0, level: "mastered" }],
          skills: [{ qtype: "talk", answered: 6, rate: 0.75 }, { qtype: "fog", answered: 4, rate: 0.5 }, { qtype: "chain", answered: 3, rate: 0.67 },
                   { qtype: "quiz", answered: 5, rate: 0.9 }, { qtype: "scenario", answered: 2, rate: 0.5 }, { qtype: "peer", answered: 0, rate: null }] },
        badges: [
          { code: "sharpshooter", name: "準星", tier: "bronze", value: 1.9, next: 20 }, { code: "architect", name: "閉卷建築師", tier: "bronze", value: 14, next: 40 },
          { code: "causal", name: "因果大師", tier: "bronze", value: 5, next: 20 }, { code: "hawkeye", name: "鷹眼", tier: null, value: 3, next: 5 },
          { code: "digger", name: "深掘者", tier: null, value: 2, next: 10 }, { code: "rebuilder", name: "重建者", tier: "bronze", value: 4, next: 10 },
          { code: "flag_accuracy", name: "插旗準確", tier: null, value: 0.5, next: 0.6 }, { code: "fog_hunter", name: "迷霧獵人", tier: "bronze", value: 6, next: 20 },
          { code: "daily", name: "每日一橋", tier: null, value: 1, next: 3 }, { code: "guardian", name: "長橋守護者", tier: null, value: 0, next: 3 },
          { code: "flipper", name: "錯題翻轉", tier: null, value: 0, next: 1 }, { code: "all_lit", name: "全島通明", tier: "single", value: 1, next: null }] } });
      emit({ kind: "learning", review: {
        lessons: [
          { pack_id: "jh-science-seasons", concept_id: "seasons-cause", point_id: "p4", due: "d1", bet_level: 3, quote: "夏天是因為地球離太陽比較近" },
          { pack_id: "jh-science-seasons", concept_id: "solar-altitude", point_id: "p2", due: "waiting", bet_level: 2, quote: "中午太陽高度角一年四季都一樣" }],
        concepts_due: [{ pack_id: "jh-science-seasons", concept_id: "day-length", next_due: "2026-12-02" }] } });
    }
    /** 舊的築橋場次（v9 前）的紀錄：只顯示文字，不再重播 3D 的橋。 */
    function replayData(id) {
      if (id === 12 || id === 18) return { mode: "expedition", visits: [{ ended_at: "2026-11-30T14:20:00", stars: 2, xp: 14,
        expedition: { cleared: true, answers: 2, exploration: { done: 20, total: 24 } }, log: [
          { prompt: "地球自轉軸傾斜約 23.5 度。", answer: "對", level: 2, verdict: "ok", correction: "地球自轉軸相對公轉軌道面傾斜約 23.5 度", source: "國中自然課本" },
          { prompt: "用 1–2 句、自己的話解釋「距離的角色」。", answer: "夏天是因為離太陽比較近", level: 3, verdict: "wrong",
            correction: "季節與日地距離關係不大；北半球夏天時地球反而離太陽較遠", source: "國中自然課本" }] }] };
      const stones = (team, list) => list.map((text, i) => ({ stone_id: `${team}${i + 1}`, kind: "text", text, chain: i === list.length - 1,
        author: team === "A" ? st.user : undefined }));
      const A = stones("A", ["地球的自轉軸是傾斜的。", "夏天是因為地球離太陽比較近。", "因為地軸傾斜，所以有季節。"]);
      const B = stones("B", ["太陽直射時，單位面積接收的能量較多。", "因為日照角度大且時間長，所以夏天較熱。"]);
      const verdicts = [...A, ...B].map((s, i) => ({ stone_id: s.stone_id, verdict: ["ok", "wrong", "ok", "ok", "ok"][i],
        correction: i === 1 ? "季節來自地軸傾斜造成的日照角度與時間差異，不是距離。" : null }));
      return { teams: { A: [st.user], B: [opp] }, concepts: [{ concept_id: "seasons-cause", title: "季節成因", bridges: { A, B }, verdicts, questions: [] }],
        score: { brightness: 17, max: 24, stars: 2 } };
    }

    // ------------------------------------------------------------------ 介面（與 GameBridge 同名）
    const api = {
      ready() {
        push(["screen", "all"]);
        if (st.user) emit({ kind: "packs", packs: PACKS });
        const user = params.get("user") || (params.get("screen") || params.get("mode") ? "小明" : null);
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
      createRoom(json) {          // 真假大考驗、海上砲戰：等人到齊再開始
        const p = JSON.parse(json);
        if (p.mode === "naval") {
          const size = p.team_size || 2;
          st.lobby = { code: "N7SE", mode: "naval", creator: st.user, teams: { A: [st.user], B: [] }, capacity: size * 2, missing: 1, can_start: false };
          screen = "room"; push(["screen", "lobby"]);
          later(1500, () => {
            if (screen !== "room") return;
            st.lobby = { ...st.lobby, teams: { A: [st.user, "小華"], B: ["阿明", "小美"] }, missing: 0, can_start: true };
            push(["lobby"]);
          });
          return;
        }
        if (!(p.concept_ids || []).length) { toast("請選 1 到 3 個概念。", "error"); return; }
        lobbyStatus(st.user, { A: [st.user], B: [] }, p.team_size || 1);
        screen = "room"; push(["screen", "lobby"]);
        later(2500, () => { if (screen !== "room") return; st.lobby.teams.B.push(opp); lobbyStatus(st.user, st.lobby.teams, p.team_size || 1); push(["lobby"]); });
      },
      expedition(json) {
        const p = JSON.parse(json || "{}");
        screen = "explore"; push(["screen"]);
        exp = APP.createMockExpedition(emit, { judge, later, preset: params.get("preset") });
        later(300, () => exp && exp.start(st.user, p.pack_id));
      },
      expMove(x, z, h) { if (exp) exp.move(x, z, h); },
      seaSteer(x, z, h) { if (naval) naval.steer(x, z, h); },
      joinRoom(code, team) {
        if (rooms().some(r => r.code === code && r.mode === "expedition")) { api.expedition("{}"); return; }
        if (rooms().some(r => r.code === code && r.mode === "naval")) {      // 假伺服器裡你一律在紅帆號
          st.lobby = { code, mode: "naval", creator: "小華", teams: { A: ["小華", st.user], B: ["阿明", "小美"] }, capacity: 4, missing: 0, can_start: true };
          screen = "room"; push(["screen", "lobby"]);
          later(3000, () => { if (screen === "room") startNaval(); });
          return;
        }
        const teams = { A: [opp], B: [] }; teams[team].push(st.user);
        lobbyStatus(opp, teams, 2);
        screen = "room"; push(["screen", "lobby"]);
        later(3000, () => { if (screen === "room") startFib(); });
      },
      single(json) {
        const p = JSON.parse(json || "{}");
        later(600, () => (p.mode === "hunt" ? startHunt(p.difficulty) : startDaily()));
      },
      startGame() { if (st.lobby && st.lobby.mode === "naval") startNaval(); else startFib(); },
      leaveRoom() { if (exp) { exp.leave(); exp = null; } if (naval) { naval.leave(); naval = null; } const u = st.user; st = blank(u); screen = "lobby"; push(["screen"]); emit({ kind: "rooms", rooms: rooms() }); },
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
      const scr = params.get("screen"), m = params.get("mode");
      if (m === "hunt") startHunt(params.get("difficulty")); else if (m === "daily") startDaily(); else if (m === "fib") startFib();
      if (m === "explore") { fast = false; api.expedition("{}"); return; }
      if (m === "naval") { fast = false; startNaval(); return; }
      if (scr === "room") api.createRoom(JSON.stringify({ mode: "fib", pack_id: "jh-science-seasons", concept_ids: ["seasons-cause"], team_size: 1 }));
      if (scr === "learning") { screen = "learning"; learning(); }
      fast = false;
      push(["screen", "all"]);
      if (screen === "lobby") emit({ kind: "rooms", rooms: rooms() });
    }
    return api;
  };
})();
