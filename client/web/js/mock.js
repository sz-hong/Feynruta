/* 假伺服器：在瀏覽器直接開 index.html（或加 ?mock）時代替 Python 的 GameBridge。
 * 只用來預覽與開發畫面，不是遊戲邏輯的依據（真正的規則在 Server 與 client/rules/validate.py）。
 *
 * 網址參數：
 *   ?mock                     使用假伺服器
 *   &user=小明                 自動登入
 *   &mode=daily|fib           直接開始每日一橋或真假大考驗（海盜酒館吹牛大會）
 *   &mode=naval               直接開始海上砲戰（&duration=60：比賽縮短成 60 秒）
 *   &mode=explore             直接登上探險島（&preset=boss：第一區已可挑戰關主；&preset=summit：只剩守塔者；&preset=shared：全島燈火快到第一個里程碑；&preset=lab：擴充房日影盤，第一區第一位村民可「自己試」）
 *   &screen=lobby|room|learning
 *   &judge=manual             模擬沒有 AI（講給村民聽、每日一橋改用自動比對），預設為 AI 判定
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
  const RULES = "<p class=\"rule-core\"><b>把一個概念講到別人懂。</b>每一輪都是：講 → 被問 → 修。</p><h3>🏝️ 島嶼探險</h3><ol><li>走到村民、怪物、遺跡、奇花、寶箱旁邊按 Enter 出題。</li><li>講給村民聽之後，村民會反問一題（答對 +1 燈火，答錯不扣）；講錯可以當場再講一次。</li><li>一區完成 3 個事件（或拿到 6 燈火）就能挑戰關主；打倒守塔者通關。</li><li>每題選信心 1–3：越有把握，答對拿越多燈火，答錯也扣越多。</li><li>體力歸零回到這一區的入口，東西都還在。</li><li>答錯的題目找老學者重講；遇到隊友可以互問。</li></ol><h3>🍺 海盜酒館吹牛大會（真假大考驗）</h3><ol><li>每一輪編一段聽起來對、其實錯的說法。</li><li>大家的說法和老船長的航海日誌混在一起，押金幣找出真的。</li><li>押中航海日誌 +2；每騙到一位船長 +1。</li><li>揭曉時公布正確說法與出處，標出每一句錯在哪；空位由 AI 船長補上。</li></ol><h3>⚓ 海上砲戰</h3><ol><li>兩隊各一艘船，先打沉對方獲勝；8 分鐘到時比剩下的血量。</li><li>船長開船，敵船在船的側面就會自動開砲。</li><li>每個人答題：答對裝填砲彈或修船，答錯會炸膛。</li></ol><h3>📅 每日一橋</h3><ol><li>到期要複習的重點，每題用 1–2 句講清楚。</li><li>結果是一排 🟩🟨🟥，可以分享、不洩漏答案。</li></ol>";   // 和 client/ui/common.py 的 RULE_CARD 一樣
  function blank(user) {
    return {
      mode: null, step: null, concept_id: null, actors: [], concepts: [], teams: {}, score: null,
      daily_items: null, daily_results: {},
      fib_round: null, fib_options: null, fib_results: {}, bots: [],
      paused: false, user: user || null, connected: !!user, lobby: null, ai_status: null, learning_update: null,
      ended: null, kicked: false, pause: null, my_team: null,
    };
  }

  APP.createMock = function (emit, params) {
    APP.mockEmit = ev => emit(ev);                     // 測試用：模擬 Server 推來的事件（例如重連時的 EXP_BATTLE）
    let screen = "login", conn = "disconnected", st = blank(), fast = false, exp = null, naval = null;
    const opp = "小華", judge = params.get("judge") === "manual" ? "manual" : "ai";
    const later = (ms, fn) => (fast ? fn() : setTimeout(fn, ms));
    const port = APP.createMockPort ? APP.createMockPort(emit, { later, kind: params.get("port") }) : null;   // W5：回港卡（&port=…）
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
    function lobbyStatus(creator, teams, size, aiFill = true) {
      // 吹牛大會：預設空位由 AI 船長補上，1 人就能開始；不補 AI 時要 2 人
      const members = teams.A.length + teams.B.length, missing = Math.max(0, (aiFill ? 1 : 2) - members);
      st.lobby = { code: "F5MK", mode: "fib", creator, teams, capacity: size * 2, missing, can_start: missing === 0,
        ai_fill: aiFill, ai_seats: aiFill ? size * 2 - members : 0 };
    }
    const FIB_Q = [{ point_id: "p1", name: "地軸傾斜", content: POINTS[0].content }, { point_id: "p4", name: "距離的角色", content: POINTS[3].content }];
    const BOT_NAMES = ["獨眼傑克", "紅鬍子安妮", "鐵鉤老皮", "鸚鵡莉莉", "醉帆比爾", "海霧阿德"];
    const BLUFFS = {      // AI 船長的吹牛（假伺服器用固定的幾句：講同一個重點、口吻像課本、錯在因果或細節）
      p1: ["地球自轉軸相對公轉軌道面傾斜約 66.5 度", "地軸傾斜約 23.5 度，傾斜的方向每半年會反過來一次",
           "地軸傾斜的角度會隨季節改變，夏至時傾斜最大", "地軸每年擺動約 23.5 度，所以各地會有四季變化"],
      p4: ["日地距離一年中變化不大，但北半球夏天時地球剛好離太陽最近", "季節主要由日地距離決定，因為地球的公轉軌道是很扁的橢圓",
           "日地距離對季節影響很大；北半球冬天時地球離太陽最遠", "地球離太陽較近時公轉較快，所以北半球的夏天比冬天短"],
    };
    function startFib(lobby) {
      lobby = lobby || { teams: { A: [st.user], B: [] }, capacity: 4, ai_fill: true };
      const teams = { A: [...lobby.teams.A], B: [...lobby.teams.B] };
      const seats = lobby.ai_fill === false ? 0 : lobby.capacity - teams.A.length - teams.B.length;
      st.bots = BOT_NAMES.slice(0, Math.max(0, seats));
      st.bots.forEach(b => (teams.A.length <= teams.B.length ? teams.A : teams.B).push(b));
      st.mode = "fib"; st.concepts = [PACKS[0].concepts[0]]; st.teams = teams; screen = "game"; st._fib = 0;
      st._humans = [...teams.A, ...teams.B].filter(u => !st.bots.includes(u));
      st._tally = {};
      fibRound();
      push(["screen", "mode", "concepts", "teams", "bots", "concept_id"]);
    }
    function fibRound() {
      const q = FIB_Q[st._fib];
      st.fib_round = { round: st._fib + 1, total: FIB_Q.length, concept_id: "seasons-cause", point_id: q.point_id, prompt: `關於「${q.name}」，哪一個說法是對的？`,
                      primer: "地球的自轉軸相對公轉軌道面傾斜約 23.5 度，而且公轉時方向固定。因此一年之中，南北半球輪流比較直接地受到陽光照射；陽光越直射，同一面積接收的能量越多，就越熱。" };
      st.fib_options = null; st.step = "FIB_WRITE"; st.actors = [...st._humans];
      push(["step", "actors", "fib_round", "fib_options"]);
    }
    function startDaily() {
      st.mode = "daily"; st.concepts = [PACKS[0].concepts[0]]; st.teams = { A: [st.user], B: [] }; screen = "game";
      st.step = "DAILY"; st.actors = [st.user]; st.daily_items = null;
      push(["screen", "mode", "concepts", "teams", "step", "actors", "daily_items"]);
      // 和真 Server 一樣：先 STEP，下一則才是 DAILY_ITEMS（mock&dailyempty 模擬沒有到期題目）
      later(600, () => {
      st.daily_items = /[?&]dailyempty\b/.test(location.search) ? [] : [
        { item_id: "d1", kind: "lesson", concept_id: "seasons-cause", point_id: "p4", prompt: "用 1–2 句講清楚「距離的角色」。" },
        { item_id: "d2", kind: "concept", concept_id: "seasons-cause", point_id: "p1", prompt: "用 1–2 句講清楚「地軸傾斜」。" },
        { item_id: "d3", kind: "practice", concept_id: "seasons-cause", point_id: "p3", prompt: "用 1–2 句講清楚「入射角與能量」。" }];
      push(["daily_items"]);
      });
    }

    // ------------------------------------------------------------------ 遊戲動作
    const handlers = {
      FIB_WRITE(p) {
        st._fake = p.text;
        later(900, () => {
          const q = FIB_Q[st._fib], pool = BLUFFS[q.point_id];
          const opts = [{ text: q.content, truth: true, authors: [] }, { text: p.text, authors: [st.user] }];
          if (st._humans.includes(opp)) opts.push({ text: "地球離太陽比較近的時候就是夏天", authors: [opp] });
          st.bots.forEach((b, i) => {
            const text = pool[i % pool.length], same = opts.find(o => o.text === text);
            if (same) same.authors.push(b); else opts.push({ text, authors: [b] });
          });
          opts.sort(() => Math.random() - 0.5);
          st._opts = opts.map((o, i) => ({ ...o, option_id: "o" + (i + 1), mine: o.authors.includes(st.user) }));
          st.fib_options = { round: st._fib + 1, options: st._opts.map(({ option_id, text, mine }) => ({ option_id, text, mine })) };
          st.step = "FIB_VOTE"; push(["fib_options", "step"]);
        });
      },
      FIB_VOTE(p) {
        later(900, () => {
          const q = FIB_Q[st._fib], truth = st._opts.find(o => o.truth).option_id;
          const votes = { [st.user]: p.option_id };
          const voters = [...st.bots, ...st._humans.filter(u => u !== st.user)];
          voters.forEach((v, i) => {            // AI 船長一半押真話，其餘押別人的吹牛（偏向你的）
            const others = st._opts.filter(o => !o.authors.includes(v));
            const mine = others.find(o => o.mine);
            votes[v] = (i % 2 === 0 ? others.find(o => o.truth) : mine || others.find(o => !o.truth) || others[0]).option_id;
          });
          const tally = u => (st._tally[u] = st._tally[u] || { truth_hits: 0, fooled: 0 });
          Object.entries(votes).forEach(([v, oid]) => {
            const o = st._opts.find(x => x.option_id === oid);
            if (o.truth) tally(v).truth_hits += 1; else o.authors.filter(a => a !== v).forEach(a => { tally(a).fooled += 1; });
          });
          const mineIds = st._opts.filter(o => o.mine).map(o => o.option_id);
          const fooled = Object.entries(votes).filter(([v, oid]) => v !== st.user && mineIds.includes(oid)).length;
          const res = { round: st._fib + 1, truth_option_id: truth, my_vote: p.option_id, fooled, points: (p.option_id === truth ? 2 : 0) + fooled,
            options: st._opts.map(o => ({ option_id: o.option_id, text: o.text, is_truth: !!o.truth,
              votes: Object.values(votes).filter(x => x === o.option_id).length, ai_authors: o.authors.filter(a => st.bots.includes(a)),
              why_wrong: o.truth ? null : /距離|遠|近/.test(o.text) ? "季節與日地距離關係不大，北半球夏天時地球反而離太陽較遠（決定冷熱的主要是陽光的入射角度，不是距離）" : `正確說法是：${q.content}` })),
            correction: { name: q.name, content: q.content, source: "國中自然課本第 3 冊" } };
          st.fib_results[res.round] = res; push(["fib_results"]);
          st._fib += 1;
          if (st._fib < FIB_Q.length) fibRound();
          else { const row = u => ({ name: u, bot: st.bots.includes(u), me: u === st.user, ...tally(u), points: 2 * tally(u).truth_hits + tally(u).fooled });
                 st.score = { xp: Object.values(st.fib_results).reduce((a, r) => a + r.points, 0), rounds: FIB_Q.length,
                   truth_hits: tally(st.user).truth_hits, fooled: tally(st.user).fooled,
                   ranking: [st.user, ...st.bots].map(row).sort((a, b) => b.points - a.points || a.bot - b.bot) };
                 st.learning_update = { xp_awarded: [], new_badges: [], lesson_added: 0, stage_changes: [] };
                 push(["score", "learning_update"]); setStep("SUMMARY", []); }
        });
      },
      RECALL(p) {
        // 假伺服器：用字數粗估。judge=manual 模擬沒有 AI（自動比對），否則模擬 AI 判定；不讓玩家自評
        const text = String(p.text || "").trim(), v = text.length >= 14 ? "ok" : text.length >= 6 ? "partial" : "wrong";
        const content = POINTS.find(x => x.point_id === st.daily_items.find(i => i.item_id === p.item_id).point_id).content;
        later(judge === "manual" ? 300 : 1200, () => {
          st.daily_results[p.item_id] = { item_id: p.item_id, verdict: v, correction: v === "ok" ? null : content,
            points: { ok: 2, partial: 1, wrong: 0 }[v], judge: judge === "manual" ? "auto" : "ai",
            ...(judge === "manual" ? { feedback: { ok: "講到重點了。", partial: "講到一部分，還少了關鍵的地方。", wrong: "說得太少了，還沒講到重點。" }[v] } : {}) };
          push(["daily_results"]);
          finishDaily();
        });
      },
    };
    function finishDaily() {
        if (Object.keys(st.daily_results).length === st.daily_items.length) later(700, () => {
          const sq = { ok: "🟩", partial: "🟨", wrong: "🟥" };
          st.score = { xp: Object.values(st.daily_results).reduce((a, r) => a + r.points, 0), grid: st.daily_items.map(i => sq[st.daily_results[i.item_id].verdict]).join("") };
          st.learning_update = { xp_awarded: [{ reason: "review", amount: 4 }], new_badges: [], lesson_added: 0, stage_changes: [] };
          push(["score", "learning_update"]); setStep("SUMMARY", []);
        });
    }
    const ALLOWED = { DAILY: ["RECALL"], FIB_WRITE: ["FIB_WRITE"], FIB_VOTE: ["FIB_VOTE"] };

    function startNaval() {
      naval = APP.createMockNaval(emit, { later });
      screen = "naval"; push(["screen"]);
      later(300, () => naval && naval.start(st.user));
    }
    function send(action, json) {
      if (port && APP.expPort && action === APP.expPort.NAMES.CHOICE) {           // W5-2：只在港口
        if (exp) return "回到港口才能選回港卡。";
        return port.send(action, json);
      }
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
      if (params.has("fresh")) {         // 新帳號（client-ui §1.5 G2）：沒有任何歷史與存檔
        emit({ kind: "learning", history: [] });
        emit({ kind: "learning", profile: { expedition_saves: [], total_xp: 0, due_reviews: 0, mode_counts: {}, calibration_curve: [], xp_by_reason: {}, stages: [], badges: [] } });
        emit({ kind: "learning", review: { lessons: [], concepts_due: [] } });
        return;
      }
      emit({ kind: "learning", history: [
        { session_id: 18, ended_at: "2026-12-02T19:40:00", mode: "expedition", pack_id: "jh-science-seasons", stars: 3, xp: 21 },
        { session_id: 16, ended_at: "2026-12-02T07:55:00", mode: "daily", pack_id: "jh-science-seasons", stars: 0, xp: 5 },
        { session_id: 15, ended_at: "2026-12-01T20:30:00", mode: "fib", pack_id: "jh-science-seasons", stars: 0, xp: 4 },
        { session_id: 13, ended_at: "2026-11-30T20:00:00", mode: "hunt", pack_id: "jh-science-seasons", stars: 0, xp: 6 },
        { session_id: 12, ended_at: "2026-11-30T14:20:00", mode: "expedition", pack_id: "jh-science-seasons", stars: 2, xp: 14 },
        { session_id: 9, ended_at: "2026-11-28T10:05:00", mode: "bridge", pack_id: "jh-science-seasons", stars: 3, xp: 18 }] });
      emit({ kind: "learning", profile: {
        expedition_saves: [{ pack_id: "jh-science-seasons", updated_at: "2026-12-02T19:40:00", bosses: 1, lights: 9, peak: 11, cleared: false }],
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

    // ------------------------------------------------------------------ 語音（G11）：?voice=fake 才有「轉寫器」與 zh-TW 朗讀
    // 與 client/voice/controller.py 同樣的狀態；轉寫結果可用 &voicetext= 指定（測試純文字顯示）
    const voice = (() => {
      const fake = params.get("voice") === "fake";
      const caps = { stt: fake && params.get("stt") !== "none", tts: fake && params.get("tts") !== "none" };
      const v = { on: false, read: false, state: "idle", text: "", error: null, sent: 0, said: [], presses: 0 };
      const ERR = { unclear: "沒聽清楚，請改用打字或再試一次。" };
      const out = () => emit({ kind: "voice", caps, on: v.on, read_aloud: v.read, state: v.state, text: v.state === "preview" ? v.text : "",
        error: v.error, error_text: ERR[v.error] || "" });
      const TARGET = { EXP_TALK: "text", EXP_ANSWER: "answer" };
      return {
        v, out,
        voiceEnable(on) { v.on = !!on && caps.stt; if (!v.on && v.state !== "idle") { v.state = "cancelled"; v.text = ""; } out(); },
        voicePress() { if (!v.on || v.state === "listening" || v.state === "transcribing") return; v.presses++; v.state = "listening"; v.error = null; out(); },
        voiceRelease() {
          if (v.state !== "listening") return;
          v.state = "transcribing"; out();
          later(300, () => {
            if (v.state !== "transcribing") return;
            const t = params.get("voicetext");
            v.text = t === null ? "影子在中午最短，因為太陽最高。" : t;
            if (!v.text) { v.state = "idle"; v.error = "unclear"; } else v.state = "preview";
            out();
          });
        },
        voiceTurn(key) {                                  // 換題：進行中的語音作廢（PM-17，同 controller.set_turn）
          if (v.turn !== undefined && key !== v.turn) this.voiceCancel("question");
          v.turn = key; v.turns = (v.turns || 0) + 1;
        },
        voiceCancel(reason) {
          if (v.state === "preview" && reason === "blur") return;
          if (["listening", "transcribing", "preview"].includes(v.state)) { v.state = "cancelled"; v.text = ""; out(); }
        },
        voiceConfirm(action, json) {
          if (v.state !== "preview" || !TARGET[action]) return "沒有可以送出的語音，請再按住說一次或改用打字。";
          const err = send(action, json);
          if (err) return err;
          v.sent++; v.last = { action, payload: JSON.parse(json || "{}") }; v.state = "sent"; v.text = ""; out();
          return "";
        },
        readAloud(on) { v.read = !!on && caps.tts; out(); },
        say(text) { if (v.read && v.state !== "listening") v.said.push(String(text)); },   // 收音中不念（PM-18）
      };
    })();
    APP.mockVoice = voice.v;

    // ------------------------------------------------------------------ 語音套件（PM-15）：?voicepack=1 才有（同 client/voice/pack_ctl.py 的事件）
    // &vpfail=1：第一次下載到 40% 斷線（看「繼續下載」）；&vpfree=MB：這台電腦可用空間；&vpschool=1：學校預先部署
    // &vpinst=1：已經裝好；&vpleft=1：第一次移除有檔刪不掉（Windows 上開著的檔）
    const vpack = (() => {
      const on = params.get("voicepack") === "1";
      const MB = 1048576, DL = 207557382, INST = 160609290, NEED = DL + INST + 16 * MB;
      const p = { installed: params.get("vpschool") === "1" || params.get("vpinst") === "1", leftover: false,
                  removeFail: params.get("vpleft") === "1", school: params.get("vpschool") === "1", partial: 0, phase: "idle",
                  done: 0, total: 0, error: null, failOnce: params.get("vpfail") === "1", cancel: false, installs: 0, removes: 0, timer: 0 };
      const ERR = { network: "下載中斷了，可以按「繼續下載」接著下載。", cancelled: "已取消，沒有留下任何檔案。",
                    remove: "有些檔案刪不掉（可能正在使用），請關閉遊戲後再開，再按一次「移除」。" };
      const free = () => (params.get("vpfree") ? Number(params.get("vpfree")) * MB : 12 * 1024 * MB);
      const out = () => on && emit({ kind: "voicepack", installed: p.installed, school: p.school, download_bytes: DL, install_bytes: INST,
        need_bytes: NEED, free_bytes: free(), partial_bytes: p.partial, phase: p.phase, done: p.done, total: p.total, error: p.error,
        error_text: ERR[p.error] || "", env: "FEYNRUTA_VOICE_PACK_DIR", leftover: p.leftover,
        machine_dir: "/Library/Application Support/Feynruta/voice/sherpa-onnx-whisper-base", version: "sherpa-onnx-whisper-base@asr-models-2024-10-02",
        source: "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-base.tar.bz2",
        files: ["base-encoder.int8.onnx", "base-decoder.int8.onnx", "base-tokens.txt"] });
      function step() {
        if (p.cancel) { p.cancel = false; p.partial = 0; p.phase = "cancelled"; p.error = "cancelled"; p.done = 0; out(); return; }
        if (p.phase === "download") {
          p.done = Math.min(DL, p.done + DL / 20);
          if (p.failOnce && p.done >= DL * 0.4) { p.failOnce = false; p.partial = p.done; p.phase = "failed"; p.error = "network"; out(); return; }
          if (p.done >= DL) { p.phase = "verify"; p.done = 0; }
        } else if (p.phase === "verify") { p.phase = "extract"; p.done = 0; p.total = INST; }
        else if (p.phase === "extract") {
          p.done = Math.min(INST, p.done + INST / 4);
          if (p.done >= INST) { p.phase = "done"; p.installed = true; p.partial = 0; out(); return; }
        }
        out();
        later(250, step);
      }
      return {
        p, out,
        info() { out(); },
        install() {
          if (!on || p.installed || ["starting", "download", "verify", "extract"].includes(p.phase)) return;
          p.installs++; p.error = null; p.phase = "download"; p.done = p.partial; p.total = DL; out(); later(250, step);
        },
        cancel() { if (["download", "verify", "extract"].includes(p.phase)) p.cancel = true; },
        remove() {
          if (!on || p.school || ["starting", "download", "verify", "extract", "removing"].includes(p.phase)) return;
          p.removes++; p.installed = false; p.partial = 0; p.phase = "removing"; p.error = null; p.done = 0; out();
          later(250, () => {
            if (p.removeFail) { p.removeFail = false; p.leftover = true; p.phase = "failed"; p.error = "remove"; }
            else { p.leftover = false; p.phase = "idle"; }
            out();
          });
        },
      };
    })();
    APP.mockVoicePack = vpack.p;

    // ------------------------------------------------------------------ 介面（與 GameBridge 同名）
    const api = {
      ready() {
        push(["screen", "all"]);
        voice.out();
        vpack.out();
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
        const aiFill = p.ai_fill !== false;
        lobbyStatus(st.user, { A: [st.user], B: [] }, p.team_size || 1, aiFill);
        screen = "room"; push(["screen", "lobby"]);
        later(2500, () => { if (screen !== "room") return; st.lobby.teams.B.push(opp); lobbyStatus(st.user, st.lobby.teams, p.team_size || 1, aiFill); push(["lobby"]); });
      },
      expedition(json) {
        const p = JSON.parse(json || "{}");
        screen = "explore"; push(["screen"]);
        exp = APP.createMockExpedition(emit, { judge, later, preset: params.get("preset"), g08: params.get("g08"), g08left: params.get("g08left"), g08slots: params.get("g08slots"), solo: params.has("solo") });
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
        later(3000, () => { if (screen === "room") startFib(st.lobby); });
      },
      single(json) {
        const p = JSON.parse(json || "{}");
        later(600, () => startDaily());
      },
      startGame() { if (st.lobby && st.lobby.mode === "naval") startNaval(); else startFib(st.lobby); },
      leaveRoom() { if (exp) { exp.leave(); exp = null; if (port) port.leave(); } if (naval) { naval.leave(); naval = null; } const u = st.user; st = blank(u); screen = "lobby"; push(["screen"]); emit({ kind: "rooms", rooms: rooms() }); },
      send,
      voiceEnable: voice.voiceEnable, voicePress: voice.voicePress, voiceRelease: voice.voiceRelease, voiceTurn: k => voice.voiceTurn(k), voiceCancel: voice.voiceCancel,
      voiceConfirm: voice.voiceConfirm, readAloud: voice.readAloud, say: voice.say,
      voicePackInfo: vpack.info, voicePackInstall: vpack.install, voicePackCancel: vpack.cancel, voicePackRemove: vpack.remove,
      showScreen(name) { screen = name; push(["screen"]); if (name === "learning") learning(); },
      loadLearning: learning,
      replay(id) { emit({ kind: "replay", data: replayData(id) }); },
      rules() { return RULES; },
      // 港口：兩艘假玩家的船在海上繞圈
      harborEnter() {
        const npc = [{ user: "小華", x: -6, z: 12, heading: 1.2 }, { user: "阿明", x: 8, z: 16, heading: 2.4 }];
        // 出生點與 Server 一樣依帳號決定（backend/game/harbor.py spawn_point）
        let h = 7; for (const ch of st.user || "") h = (Math.imul(h, 31) + ch.codePointAt(0)) >>> 0;
        const me = { user: st.user, x: -14 + (h % 15) * 2, z: 15 + (Math.floor(h / 15) % 3) * 1.5, heading: Math.PI / 2 };
        later(300, () => emit({ kind: "harbor", me, boats: [me, ...npc] }));
        if (port) port.harborEnter();                       // W5-1：offered 的卡在 HARBOR_ENTER 之後補送
        clearInterval(st._harborTimer);
        let t = 0;
        st._harborTimer = setInterval(() => {
          t += 0.25;
          const boats = npc.map((b, i) => {
            const a = t * 0.25 + i * 3;
            return { user: b.user, x: (i ? 10 : -10) + Math.cos(a) * 7, z: 12 + Math.sin(a) * 4, heading: -a - Math.PI / 2 };
          });
          emit({ kind: "boat", type: "BOAT_BATCH", boats });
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
      if (m === "daily") startDaily(); else if (m === "fib") startFib();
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
