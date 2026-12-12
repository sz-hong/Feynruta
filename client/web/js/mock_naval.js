/* 假的海上砲戰 Server（瀏覽器預覽 ?mock&mode=naval 用）：規則的簡化版。
 * 真正的規則在 backend/game/naval.py，這裡只讓畫面可以預覽與測試。
 *
 *   APP.createMockNaval(emit, opts) → { start(user), send(action, payload) → 錯誤字串或 "", steer(x, z, h), leave() }
 * 你和「小華」在 A 船（你掌舵），「阿明」「小美」在 B 船。假玩家會開船、答題、開砲。
 * 網址加 &duration=60 可以縮短比賽（秒）。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});

  const ARENA = 45, RANGE = 30, ARC = 40, ANSWER_SEC = 30, RELOAD = 3, SHIP_GAP = 8, VOLLEY_WINDOW = 5, VOLLEY_BONUS = 2;
  const SHOT = { 1: 1, 2: 2, 3: 3 }, REPAIR = { 1: 1, 2: 1, 3: 2 }, MISFIRE = { 1: 0, 2: 1, 3: 3 };
  const SRC = "國中自然 第 3 章";
  const QUESTIONS = [
    { type: "quiz", prompt: "地球公轉時，地軸指向的方向保持不變。", choices: ["對", "錯"], answer: 0,
      correction: "公轉時地軸方向固定，所以南北半球輪流比較直接受到陽光照射。" },
    { type: "quiz", prompt: "夏天比較熱，主要是因為地球離太陽比較近。", choices: ["對", "錯"], answer: 1,
      correction: "距離不是主因；北半球夏天時地球反而離太陽較遠，主因是陽光入射角度。" },
    { type: "quiz", prompt: "赤道附近一年四季的晝夜長短差不多。", choices: ["對", "錯"], answer: 0,
      correction: "赤道上一年四季晝夜大約都是 12 小時。" },
    { type: "scenario", prompt: "小明在台北（北半球）的六月，中午量到的太陽高度角最可能是？", choices: ["一年中最高", "一年中最低", "和十二月一樣"], answer: 0,
      correction: "六月太陽直射北半球，北半球中午的太陽高度角一年中最高。" },
    { type: "scenario", prompt: "澳洲雪梨（南半球）在十二月是什麼季節？", choices: ["夏天", "冬天", "春天"], answer: 0,
      correction: "十二月太陽直射南半球，南半球是夏天。" },
    { type: "fog", sentences: [{ sentence_id: "s1", text: "地球的自轉軸傾斜約 23.5 度。" }, { sentence_id: "s2", text: "夏天比較熱，主要是因為地球離太陽比較近。" },
      { sentence_id: "s3", text: "陽光越直射，同一面積得到的能量越多。" }], reason_choices: ["距離不是主因，陽光入射角度才是", "地球的自轉軸其實沒有傾斜", "陽光越斜射才越熱"],
      error_id: "s2", correct_choice: 0, correction: "距離不是主因，陽光入射角度才是。" },
    { type: "chain", prompt: "把石塊照正確的因果順序排好（從原因到結果）。",
      cards: [{ card_id: "c2", text: "同一地點的陽光入射角隨季節改變" }, { card_id: "c0", text: "地軸傾斜且方向固定" }, { card_id: "c1", text: "地球繞太陽公轉" }, { card_id: "c3", text: "單位面積得到的能量不同，形成季節" }],
      order: ["c0", "c1", "c2", "c3"], correction: "地軸傾斜且方向固定 → 地球繞太陽公轉 → 入射角隨季節改變 → 能量不同，形成季節" },
  ];

  function inArc(s, t) {
    const dx = t.x - s.x, dz = t.z - s.z, d = Math.hypot(dx, dz);
    if (d > RANGE || d < 1e-6) return false;
    const cos = (Math.cos(s.heading) * dx - Math.sin(s.heading) * dz) / d;
    return Math.abs(cos) <= Math.sin(ARC * Math.PI / 180);
  }

  APP.createMockNaval = function (emit, opts) {
    const later = opts.later || ((ms, fn) => setTimeout(fn, ms));
    let me = null, ships = {}, crew = new Map(), seq = 0, timers = [], ended = false, startAt = 0, duration = 480, log = [];
    try { duration = Number(new URLSearchParams(location.search).get("duration")) || 480; } catch (e) { /* 沒有網址 */ }
    const out = (type, payload) => emit({ kind: "naval", type, payload });
    const reply = (action, payload, ok = true) => later(120, () => emit({ kind: "reply", action, ok, payload }));
    const now = () => Date.now() / 1000;
    const remaining = () => Math.max(0, duration - (now() - startAt));
    const hp = () => ({ A: ships.A.hp, B: ships.B.hp });
    const shipPub = s => ({ team: s.team, x: +s.x.toFixed(2), z: +s.z.toFixed(2), heading: +s.heading.toFixed(3), hp: s.hp, max_hp: s.max_hp, captain: s.captain });
    const other = t => (t === "A" ? "B" : "A");

    function status(g) {
      if (g.current) return "answering";
      if (g.loaded) return "loaded";
      if (now() < g.readyAt) return "reload";
      return "ready";
    }
    function crewOf(team) {
      return {
        team, captain: ships[team].captain,
        crew: [...crew.values()].filter(g => g.team === team).map(g => ({
          user: g.user, status: status(g), action: g.current ? g.current.action : null, loaded: g.loaded, online: true,
          reload: +Math.max(0, g.readyAt - now()).toFixed(1),
        })),
      };
    }
    const crewMsg = team => out("SEA_CREW", crewOf(team));
    function view(g) {
      const q = g.current;
      if (!q) return null;
      return { qid: q.qid, action: q.action, question: publicQ(q.q), seconds: +Math.max(0, ANSWER_SEC - (now() - q.opened)).toFixed(1) };
    }
    function publicQ(q) {
      if (q.type === "fog") return { type: "fog", sentences: q.sentences, reason_choices: q.reason_choices };
      if (q.type === "chain") return { type: "chain", cards: q.cards, prompt: q.prompt };
      return { type: q.type, prompt: q.prompt, choices: q.choices };
    }
    function grade(q, a) {
      if (q.type === "fog") {
        const hit = a && a.sentence_id === q.error_id;
        return [hit && a.choice === q.correct_choice ? "ok" : hit ? "partial" : "wrong", { error_id: q.error_id, correct_choice: q.correct_choice }];
      }
      if (q.type === "chain") {
        const right = q.order.map((c, i) => Array.isArray(a) && a[i] === c), n = right.filter(Boolean).length;
        return [n === q.order.length ? "ok" : n * 2 >= q.order.length ? "partial" : "wrong", { order: q.order, correct_positions: right }];
      }
      return [a === q.answer ? "ok" : "wrong", { answer: q.answer }];
    }
    function welcome() {
      const g = crew.get(me);
      return {
        me, team: g.team, seed: 7, arena: ARENA, duration, remaining: +remaining().toFixed(1), range: RANGE, arc: ARC,
        answer_sec: ANSWER_SEC, reload_sec: RELOAD, pack_title: "國中自然：季節與太陽",
        concepts: [{ concept_id: "seasons-cause", title: "季節的成因" }],
        ships: { A: shipPub(ships.A), B: shipPub(ships.B) }, crews: { A: crewOf("A"), B: crewOf("B") },
        current: view(g), loaded: g.loaded,
      };
    }

    function start(user) {
      me = user;
      startAt = now();
      ships = {
        A: { team: "A", x: 0, z: 20, heading: 0, hp: 20, max_hp: 20, captain: me, fired: [] },
        B: { team: "B", x: 0, z: -20, heading: Math.PI, hp: 20, max_hp: 20, captain: "阿明", fired: [] },
      };
      let solo = false;
      try { solo = new URLSearchParams(location.search).has("solo"); } catch (e) { /* 沒有網址 */ }
      if (solo) { ships.A.hp = ships.A.max_hp = ships.B.hp = ships.B.max_hp = 10; }   // &solo：一對一（你對阿明）
      for (const [u, t] of solo ? [[me, "A"], ["阿明", "B"]] : [[me, "A"], ["小華", "A"], ["阿明", "B"], ["小美", "B"]]) {
        crew.set(u, { user: u, team: t, current: null, loaded: null, readyAt: 0, damage: 0, healed: 0, self: 0, shots: 0, answers: [], npc: u !== me, thinkAt: now() + 3 + Math.random() * 4 });
      }
      out("SEA_START", welcome());
      timers.push(setInterval(tick, 250));
      timers.push(setInterval(npcSteer, 100));
    }

    // ---------------------------------------------------------------- 開火、結算
    function fireReady() {
      for (const t of ["A", "B"]) {
        if (ended) return;
        const s = ships[t], e = ships[other(t)];
        const loaded = [...crew.values()].filter(g => g.team === t && g.loaded);
        if (!loaded.length || !inArc(s, e)) continue;
        for (const g of loaded) { shoot(g, s, e); if (ended) return; }
        crewMsg(t);
      }
    }
    function shoot(g, s, e) {
      const level = g.loaded, t = now();
      g.loaded = null;
      g.readyAt = Math.max(g.readyAt, t + RELOAD);
      let dmg = SHOT[level];
      s.fired = s.fired.filter(([u, t0]) => t - t0 <= VOLLEY_WINDOW && u !== g.user);
      s.fired.push([g.user, t]);
      const team = [...crew.values()].filter(x => x.team === s.team).map(x => x.user);
      const volley = team.length >= 2 && team.every(u => s.fired.some(([v]) => v === u));
      if (volley) { dmg += VOLLEY_BONUS; s.fired = []; }
      const dealt = Math.min(dmg, e.hp);
      e.hp -= dealt;
      g.damage += dealt; g.shots += 1;
      log.push({ kind: "shot", team: s.team, user: g.user, amount: dealt, volley });
      out("SEA_EVENT", { kind: "shot", team: s.team, user: g.user, level, amount: dealt, volley, hp: hp() });
      if (e.hp <= 0) end(s.team, "sunk");
    }
    function board() {
      return [...crew.values()].map(g => {
        const n = g.answers.length, right = g.answers.filter(a => a.verdict === "ok").length;
        return { user: g.user, team: g.team, score: g.damage + g.healed - g.self, damage: g.damage, healed: g.healed, self_damage: g.self,
                 shots: g.shots, answers: n, correct: right, calibration: 0, left: false };
      }).sort((a, b) => a.team.localeCompare(b.team) || b.score - a.score);
    }
    function end(winner, reason) {
      if (ended) return;
      ended = true;
      timers.forEach(clearInterval);
      const g = crew.get(me), lb = board(), mine = lb.find(r => r.user === me);
      const mistakes = g.answers.filter(a => a.verdict !== "ok").map(a => ({ prompt: a.prompt, level: a.level, verdict: a.verdict, correction: a.correction, source: SRC }));
      const bold = g.answers.filter(a => a.level === 3 && a.verdict === "wrong").length;
      const feedback = g.answers.length
        ? [`你答了 ${g.answers.length} 題，答對 ${g.answers.filter(a => a.verdict === "ok").length} 題；打到敵船 ${g.damage} 點、修船 ${g.healed} 點。`,
           bold ? `有 ${bold} 題押了信心 3 卻答錯（炸膛）：下次不確定時押 1–2，傷到自己的船比較少。` : "你的信心和結果大致對得上，這樣押最划算。"]
        : ["這一場沒有作答。下次先選「開砲」拿一題試試看。"];
      out("SEA_END", { winner, reason, ships: { A: shipPub(ships.A), B: shipPub(ships.B) }, leaderboard: lb, me, team: g.team,
                       xp: Math.max(0, mine.score) + (winner === g.team ? 3 : 0), mistakes, feedback });
    }
    function tick() {
      if (ended) return;
      const t = now();
      crew.forEach(g => { if (g.current && t - g.current.opened > ANSWER_SEC + 1) dud(g, "timeout"); });
      if (remaining() <= 0) {
        const ra = ships.A.hp / ships.A.max_hp, rb = ships.B.hp / ships.B.max_hp;
        return end(ra > rb ? "A" : rb > ra ? "B" : null, "time");
      }
      crew.forEach(g => { if (g.npc) npcThink(g, t); });
      fireReady();
    }
    function dud(g, verdict) {
      const q = g.current;
      g.current = null;
      g.readyAt = now() + RELOAD;
      if (!g.npc) out("SEA_RESULT", { qid: q && q.qid, action: q && q.action, verdict, effect: "dud", amount: 0, detail: {},
                                       correction: verdict === "closed" ? null : q && q.q.correction, source: SRC, hp: hp() });
      crewMsg(g.team);
    }

    // ---------------------------------------------------------------- 作答
    function draw(g, action) {
      if (g.current) return "BUSY";
      if (now() < g.readyAt - 0.2) return "BUSY";
      if (action === "fire" && g.loaded) return "BUSY";
      const q = QUESTIONS[Math.floor(Math.random() * QUESTIONS.length)];
      g.current = { qid: `q${++seq}`, action, q, opened: now() };
      crewMsg(g.team);
      return null;
    }
    function answer(g, level, verdict, detail) {
      const q = g.current, s = ships[g.team];
      g.current = null;
      g.readyAt = now() + RELOAD;
      let effect = "dud", amount = 0;
      if (verdict === "ok" && q.action === "fire") { g.loaded = level; effect = "loaded"; amount = SHOT[level]; }
      else if (verdict === "ok") { amount = Math.min(REPAIR[level], s.max_hp - s.hp); s.hp += amount; g.healed += amount; effect = "repaired"; }
      else if (verdict === "wrong") { amount = Math.min(MISFIRE[level], s.hp); s.hp -= amount; g.self += amount; effect = "misfire"; }
      g.answers.push({ prompt: q.q.prompt || "找出錯句", level, verdict, correction: q.q.correction });
      if (!g.npc) out("SEA_RESULT", { qid: q.qid, action: q.action, verdict, effect, amount, level, detail, correction: q.q.correction, source: SRC, hp: hp() });
      if (effect === "repaired" || effect === "misfire") {
        log.push({ kind: effect === "repaired" ? "repair" : "misfire", team: g.team, user: g.user, amount });
        out("SEA_EVENT", { kind: effect === "repaired" ? "repair" : "misfire", team: g.team, user: g.user, level, amount, volley: false, hp: hp() });
        if (s.hp <= 0) return end(other(g.team), "sunk");
      }
      crewMsg(g.team);
      fireReady();
    }

    // ---------------------------------------------------------------- 假玩家
    function npcThink(g, t) {
      if (g.current || t < g.readyAt || t < g.thinkAt) return;
      const s = ships[g.team];
      const action = g.loaded || (s.hp < s.max_hp * 0.5 && Math.random() < 0.4) ? "repair" : "fire";
      if (draw(g, action)) return;
      g.thinkAt = t + 9 + Math.random() * 8;          // 假玩家慢一點，預覽時你才有時間開船、答題
      later(4000 + Math.random() * 5000, () => {
        if (ended || !g.current) return;
        const level = [1, 2, 2, 3, 3][Math.floor(Math.random() * 5)];
        answer(g, level, Math.random() < 0.7 ? "ok" : "wrong", {});
      });
    }
    let orbit = { A: 0, B: Math.PI };
    function npcSteer() {
      if (ended) return;
      for (const t of ["A", "B"]) {
        const s = ships[t];
        if (s.captain === me) continue;
        if (!s.captain) continue;
        // 繞著海域中心開（半徑 13），船頭沿切線：對方在中心附近時正好在側舷
        orbit[t] += (t === "A" ? 1 : -1) * 0.004;
        const tx = 13 * Math.cos(orbit[t]), tz = 13 * Math.sin(orbit[t]);
        const dx = tx - s.x, dz = tz - s.z, d = Math.hypot(dx, dz), step = Math.min(d, 0.55);
        if (d > 0.05) {
          const nx = s.x + dx / d * step, nz = s.z + dz / d * step, e = ships[other(t)];
          if (Math.hypot(nx - e.x, nz - e.z) >= SHIP_GAP) { s.x = nx; s.z = nz; }
          const want = Math.atan2(-dz, dx);
          const diff = Math.atan2(Math.sin(want - s.heading), Math.cos(want - s.heading));
          s.heading += diff * 0.08;
        }
        out("SEA_SHIP", { team: t, x: +s.x.toFixed(2), z: +s.z.toFixed(2), heading: +s.heading.toFixed(3) });
      }
      fireReady();
    }

    function send(action, p) {
      if (ended) return "砲戰沒有在進行。";
      const g = crew.get(me);
      if (action === "SEA_HELM") {
        const s = ships[g.team];
        if (p.take) {
          if (s.captain && s.captain !== me && crew.has(s.captain) && s.captain !== "小華") { reply(action, { code: "BUSY" }, false); return ""; }
          s.captain = me;
        } else if (s.captain === me) s.captain = "小華";        // 預覽：放開舵時小華接手
        reply(action, { captain: s.captain });
        crewMsg(g.team);
        return "";
      }
      if (action === "SEA_DRAW") {
        const err = draw(g, p.action);
        if (err) { reply(action, { code: err }, false); return ""; }
        reply(action, view(g));
        return "";
      }
      if (action === "SEA_CANCEL") {
        if (g.current && g.current.qid === p.qid) dud(g, "closed");
        reply(action, {});
        return "";
      }
      if (action === "SEA_ANSWER") {
        if (!g.current || g.current.qid !== p.qid) { reply(action, { code: "WRONG_STEP" }, false); return ""; }
        const [verdict, detail] = grade(g.current.q, p.answer);
        reply(action, {});
        later(300, () => answer(g, p.level, verdict, detail));
        return "";
      }
      return "不認得的動作。";
    }

    function steer(x, z, h) {
      if (ended) return;
      const s = ships[crew.get(me).team];
      if (s.captain !== me) return;
      const r = Math.hypot(x, z);
      if (r > ARENA) { x = x * ARENA / r; z = z * ARENA / r; }
      const e = ships[other(s.team)];
      if (Math.hypot(x - e.x, z - e.z) >= SHIP_GAP) { s.x = x; s.z = z; }
      s.heading = h;
      fireReady();
    }

    function leave() { ended = true; timers.forEach(clearInterval); }
    return { start, send, steer, leave, end, debug: () => ({ ships, crew: [...crew.values()], log }) };
  };
})();
