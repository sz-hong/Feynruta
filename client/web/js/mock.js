/* 假伺服器：在瀏覽器直接開 index.html（或加 ?mock）時代替 Python 的 GameBridge。
 * 只用來預覽與開發畫面，不是遊戲邏輯的依據（真正的規則在 Server 與 client/rules/validate.py）。
 *
 * 網址參數：
 *   ?mock                     使用假伺服器
 *   &user=小明                 自動登入
 *   &jump=QA                  直接跳到某一步（BET EXPLAIN QA REBET FLAG DISCUSS MARK INTERLEAVE REPAIR SUMMARY）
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
  const RULES = "<p><b>目標</b>：全場一起點亮群島。</p><ol><li>押</li><li>講</li><li>問答</li><li>再押</li><li>插旗</li><li>揭曉</li><li>先做別的</li><li>修復</li></ol>"
    + "<p>（預覽模式的規則卡；實際內容由 Python 提供）</p>";
  const STEPS = ["BET", "EXPLAIN", "QA", "REBET", "FLAG", "DISCUSS", "MARK", "INTERLEAVE", "REPAIR", "SUMMARY"];

  function blank(user) {
    return {
      step: null, concept_id: null, actors: [], concepts: [], teams: {}, assignment: {}, bridges: null, questions: {},
      fog: null, chat: [], answer_card: null, reveal: null, interleave_item: null, repair_todo: null, score: null,
      paused: false, user: user || null, connected: !!user, lobby: null, ai_status: null, learning_update: null,
      ended: null, kicked: false, pause: null, assignment_meta: {}, my_team: null, meta: {}, hints_left: 2,
      hinted_points: [], submitted_steps: [], asked_own: false, must_asked: false, flags_moved: false,
    };
  }

  APP.createMock = function (emit, params) {
    let screen = "login", conn = "disconnected", st = blank(), fast = false;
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
      { code: "K7Q2", pack_title: "國中自然：季節與太陽", members: 1, capacity: 2, status: "LOBBY", current_step: null },
      { code: "M3XA", pack_title: "國中自然：季節與太陽", members: 3, capacity: 4, status: "LOBBY", current_step: null },
      { code: "Z9RT", pack_title: "國中自然：季節與太陽", members: 4, capacity: 4, status: "PLAYING", current_step: "QA" },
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
      st.assignment[cid] = [POINTS[0], POINTS[2]].map(p => ({ point_id: p.point_id, name: p.name }));
      st.assignment_meta[cid] = solo
        ? { stage: "novice", bet_mode: "single", sampled: ["p1", "p3"], primer: "地球繞太陽公轉時，自轉軸一直傾斜約 23.5 度，而且指向固定……" }
        : { stage: "novice", bet_mode: "per_point", sampled: null, primer: null };
      screen = "game";
      st.step = "BET"; st.actors = [st.user];
      push(["screen", "concepts", "teams", "assignment", "step", "actors", "concept_id"]);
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
    function maybeFinishQA() {
      const mine = new Set((st.bridges[st.my_team] || []).map(s => s.stone_id));
      const incoming = Object.values(st.questions).filter(q => mine.has(q.target_stone_id));
      if (st.must_asked && st.asked_own && incoming.length && incoming.every(q => q.answer)) later(800, () => setStep("REBET", [st.user]));
    }
    function afterFlags() {
      st.ai_status = { request_id: "ai1", kind: "verify_bridge", attempt: 1, state: "working" };
      setStep("AI_PENDING", []);
      push(["ai_status"]);
      later(2600, () => {
        st.ai_status = null;
        if (judge === "manual") {
          st.answer_card = { points: POINTS.map(p => ({ ...p, source: "國中自然課本第 3 冊" })) };
          push(["answer_card"]);
          setStep("MARK", [st.user]);
        } else {
          st.reveal = verdicts();
          st.interleave_item = { item_id: "i1", prompt: "為什麼赤道附近一年四季的溫差不大？" };
          push(["reveal", "interleave_item", "ai_status"]);
          setStep("INTERLEAVE", [st.user]);
        }
      });
    }

    const handlers = {
      BET(p) {
        st.submitted_steps.push(st.step);
        if (st.step === "BET") later(700, () => { setStep("EXPLAIN", [st.user]); });
        else later(700, () => {
          st.fog = { concept_id: st.concept_id, stage: "novice", marked_sentence_id: "s2",
            sentences: [{ sentence_id: "s1", text: "地球的自轉軸傾斜約 23.5 度。" }, { sentence_id: "s2", text: "夏天比較熱，主要是因為地球離太陽比較近。" },
              { sentence_id: "s3", text: "陽光越直射，同一面積得到的能量越多。" }],
            reason_choices: ["距離不是主因，陽光入射角度才是", "地球的自轉軸其實沒有傾斜", "陽光越斜射才越熱"] };
          push(["fog"]);
          setStep("FLAG", [st.user]);
        });
      },
      SUBMIT_STONES(p) {
        st.submitted_steps.push("EXPLAIN");
        later(900, () => {
          revealBridges(p);
          push(["bridges"]);
          setStep("QA", [st.user]);
          later(1800, () => {
            const target = st.bridges[st.my_team][0];
            st.questions.q1 = { question_id: "q1", target_stone_id: target.stone_id, card: "must", from_team: st.my_team === "A" ? "B" : "A",
              text: "可以說明「" + target.text.slice(0, 10) + "」是什麼意思嗎？", answer: null };
            push(["questions"]);
          });
        });
        return { stone_ids: [] };
      },
      USE_HINT(p) { st.hints_left -= 1; st.hinted_points.push(p.point_id); return { hint: "想一想：陽光照在地面的角度，會影響同一塊面積拿到多少能量。" }; },
      ASK(p) {
        const id = "q" + (Object.keys(st.questions).length + 1);
        st.questions[id] = { question_id: id, target_stone_id: p.target_stone_id, card: p.card, text: p.text, from_team: st.my_team, answer: null };
        if (p.card === "must") st.must_asked = true; else st.asked_own = true;
        push(["questions", "local"]);
        later(1500, () => { st.questions[id].answer = "因為陽光的入射角度不同。"; push(["questions"]); maybeFinishQA(); });
      },
      ANSWER(p) { st.questions[p.question_id].answer = p.text; push(["questions"]); maybeFinishQA(); },
      PLACE_FLAGS(p) {
        if (!p.final) {
          st._flag = p.opponent_stone_id;
          st.submitted_steps.push("FLAG");
          later(700, () => {
            setStep("DISCUSS", [st.user]);
            later(1500, () => { st.chat.push({ from: opp, text: "我覺得第二句怪怪的，距離真的是主因嗎？" }); push(["chat"]); });
          });
        } else {
          st._flag = p.opponent_stone_id ?? st._flag;
          st.flags_moved = true;
          later(600, afterFlags);
        }
      },
      CHAT(p) { st.chat.push({ from: st.user, text: p.text }); push(["chat"]); },
      SELF_MARK() {
        later(700, () => {
          st.reveal = verdicts();
          st.interleave_item = { item_id: "i1", prompt: "為什麼赤道附近一年四季的溫差不大？" };
          push(["reveal", "interleave_item"]);
          setStep("INTERLEAVE", [st.user]);
        });
      },
      DISPUTE() { toast("已送出質疑。"); },
      INTERLEAVE_ANSWER() {
        later(700, () => {
          const bad = st.reveal.verdicts.filter(v => v.team === st.my_team && (v.verdict === "wrong" || v.verdict === "partial"));
          st.repair_todo = { items: bad.map(v => ({ point_id: v.point_id, chain: false, original: (myStones.find(s => s.stone_id === v.stone_id) || {}).text,
            needs_why: v.verdict === "wrong" })), flags_on_me: [{ flag_id: "f1", stone_id: st.bridges[st.my_team][1].stone_id }] };
          push(["repair_todo"]);
          setStep("REPAIR", [st.user]);
        });
      },
      REPAIR() {
        later(800, () => {
          st.score = { brightness: 17, max: 24, stars: 2, xp: 14, calibration: 3, needs_help_count: 0,
            xp_items: [{ reason: "一次講對", amount: 6 }, { reason: "因果鏈句", amount: 2 }, { reason: "提問（深層）", amount: 2 },
              { reason: "紅旗插中錯句", amount: 2 }, { reason: "修復", amount: 2 }] };
          st.learning_update = { xp_awarded: [], new_badges: [{ name: "鷹眼", tier: "bronze" }], lesson_added: 1,
            stage_changes: [] };
          push(["score", "learning_update"]);
          setStep("SUMMARY", [st.user]);
        });
      },
      COMPARE() { toast("已送出比較任務。"); },
    };
    const ALLOWED = { BET: ["BET"], REBET: ["BET"], EXPLAIN: ["SUBMIT_STONES", "USE_HINT"], QA: ["ASK", "ANSWER", "USE_HINT"],
      FLAG: ["PLACE_FLAGS"], DISCUSS: ["PLACE_FLAGS", "CHAT"], MARK: ["SELF_MARK", "DISPUTE"], INTERLEAVE: ["INTERLEAVE_ANSWER"],
      REPAIR: ["REPAIR"], SUMMARY: ["COMPARE"] };

    function send(action, json) {
      const p = JSON.parse(json || "{}");
      if (!(ALLOWED[st.step] || []).includes(action)) return "現在還不能做這件事。";
      if (action === "SUBMIT_STONES" && (p.stones || []).length < 2) return "句數不符合規定：至少 2 句；上限為「重點數 + 1」句（至少可寫 5 句）。";
      if (action === "ASK" && !p.target_stone_id) return "內容格式不正確，請檢查後再送出。";
      if (action === "ASK" && (p.text || "").length < 8) return "內容格式不正確，請檢查後再送出。";
      if (action === "USE_HINT" && st.hints_left <= 0) return "這一場的提示已經用完，或這個重點已經用過提示。";
      const result = handlers[action](p) || {};
      later(120, () => emit({ kind: "reply", action, ok: true, payload: result }));
      if (["BET", "SUBMIT_STONES", "USE_HINT"].includes(action)) push(["local"]);
      return "";
    }

    // ------------------------------------------------------------------ 學習歷程
    function learning() {
      emit({ kind: "learning", history: [
        { session_id: 12, ended_at: "2026-11-30T14:20:00", mode: "group", pack_id: "jh-science-seasons", stars: 2, xp: 14 },
        { session_id: 9, ended_at: "2026-11-28T10:05:00", mode: "solo", pack_id: "jh-science-seasons", stars: 3, xp: 18 },
        { session_id: 4, ended_at: "2026-11-25T16:40:00", mode: "group", pack_id: "jh-science-seasons", stars: 1, xp: 7 }] });
      emit({ kind: "learning", profile: {
        total_xp: 39, due_reviews: 2,
        calibration_curve: [{ session_id: 4, average: -0.5 }, { session_id: 9, average: 1.0 }, { session_id: 12, average: 1.8 }],
        xp_by_reason: { point_ok: 18, chain: 6, question: 5, flag: 4, repair: 6 },
        stages: [{ pack_id: "jh-science-seasons", chapter_id: "ch1", stage: "transition", probe_passed: false }],
        badges: [
          { name: "準星", tier: "silver", value: 3, next: 5 }, { name: "閉卷建築師", tier: "bronze", value: 4, next: 10 },
          { name: "鷹眼", tier: "bronze", value: 1, next: 3 }, { name: "錯題翻轉", tier: null, value: 0, next: 1 },
          { name: "追問者", tier: "gold", value: 12, next: null }, { name: "修橋匠", tier: null, value: 1, next: 3 }] } });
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
        const user = params.get("user") || (params.get("jump") || params.get("screen") ? "小明" : null);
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
        lobbyStatus(st.user, { A: [st.user], B: [] }, p.team_size || 1, !!p.ai_fill);
        screen = "room"; push(["screen", "lobby"]);
        later(2500, () => { if (screen !== "room") return; st.lobby.teams.B.push(opp); lobbyStatus(st.user, st.lobby.teams, p.team_size || 1, !!p.ai_fill); push(["lobby"]); });
      },
      joinRoom(code, team) {
        const teams = { A: [opp], B: [] }; teams[team].push(st.user);
        lobbyStatus(opp, teams, 1, false);
        screen = "room"; push(["screen", "lobby"]);
        later(3000, () => { if (screen === "room") startGame(false); });
      },
      solo() { later(600, () => startGame(true)); },
      startGame() { startGame(false); },
      leaveRoom() { const u = st.user; st = blank(u); screen = "lobby"; push(["screen"]); emit({ kind: "rooms", rooms: rooms() }); },
      send,
      showScreen(name) { screen = name; push(["screen"]); if (name === "learning") learning(); },
      loadLearning: learning,
      replay(id) { emit({ kind: "replay", data: replayData(id) }); },
      rules() { return RULES; },
    };

    function autoplay(user) {
      fast = true;
      st = blank(user); conn = "connected"; screen = "lobby";
      emit({ kind: "packs", packs: PACKS });
      const jump = (params.get("jump") || "").toUpperCase(), scr = params.get("screen");
      if (scr === "room") api.createRoom(JSON.stringify({ pack_id: "jh-science-seasons", concept_ids: ["seasons-cause"], team_size: 1 }));
      if (jump) {
        startGame(false);
        const auto = {
          BET: () => send("BET", JSON.stringify({ concept_id: st.concept_id, stage: st.step === "BET" ? "pre" : "post", bets: st.assignment[st.concept_id].map(p => ({ point_id: p.point_id, level: 2 })) })),
          EXPLAIN: () => send("SUBMIT_STONES", JSON.stringify({ stones: [{ text: "地球的自轉軸是傾斜的。" }, { text: "夏天太陽比較高。" }, { text: "夏天是因為地球離太陽比較近。" }], chain: "因為地軸傾斜，所以太陽直射點會移動，造成四季。" })),
          QA: () => { const o = st.bridges[st.my_team === "A" ? "B" : "A"]; send("ASK", JSON.stringify({ target_stone_id: o[1].stone_id, card: "must", text: "為什麼距離會讓夏天比較熱？" })); send("ASK", JSON.stringify({ target_stone_id: o[0].stone_id, card: "cause", text: "為什麼直射時能量比較多？" })); send("ANSWER", JSON.stringify({ question_id: "q1", text: "地軸傾斜讓陽光角度改變。" })); },
          REBET: () => auto.BET(),
          FLAG: () => send("PLACE_FLAGS", JSON.stringify({ opponent_stone_id: st.bridges[st.my_team === "A" ? "B" : "A"][1].stone_id, fog_reason: { choice: 0 } })),
          DISCUSS: () => send("PLACE_FLAGS", JSON.stringify({ final: true })),
          MARK: () => send("SELF_MARK", "{}"),
          INTERLEAVE: () => send("INTERLEAVE_ANSWER", JSON.stringify({ text: "因為赤道陽光終年接近直射。" })),
          REPAIR: () => send("REPAIR", "{}"),
        };
        let guard = 0;
        while (st.step && st.step !== jump && auto[st.step] && guard++ < 20) {
          if (st.step === "QA") { st.must_asked = st.asked_own = true; }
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
