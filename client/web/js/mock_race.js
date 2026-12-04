/* 假的寶藏競速島 Server（瀏覽器預覽 ?mock&mode=race 用）：規則的簡化版。
 * 真正的規則在 backend/game/race.py，這裡只讓畫面可以預覽與測試。
 *
 *   APP.createMockRace(emit, opts) → { start(user), send(action, payload) → 錯誤字串或 "", move(x, z, h), leave() }
 * 假玩家「小華」「阿明」會在島上跑來跑去，偶爾搶走寶箱。網址加 &duration=60 可以縮短比賽（秒）。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});

  const OK = { 1: 1, 2: 2, 3: 3 }, PARTIAL = { 1: 0, 2: 1, 3: 1 }, WRONG = { 1: 0, 2: 1, 3: 3 };
  const TIERS = [["wood", 1, 0.6], ["silver", 2, 0.3], ["gold", 3, 0.1]];
  const RADIUS = 26, REACH = 3, ANSWER_SEC = 30, SPAWN_MS = 6000, NPCS = ["小華", "阿明"];
  const SRC = "國中自然 第 3 章";
  const QUESTIONS = [
    { type: "quiz", prompt: "地球公轉時，地軸指向的方向保持不變。", choices: ["對", "錯"], answer: 0,
      correction: "公轉時地軸方向固定，所以南北半球輪流比較直接受到陽光照射。" },
    { type: "quiz", prompt: "夏天比較熱，主要是因為地球離太陽比較近。", choices: ["對", "錯"], answer: 1,
      correction: "距離不是主因；北半球夏天時地球反而離太陽較遠，主因是陽光入射角度。" },
    { type: "scenario", prompt: "小明在台北（北半球）的六月，中午量到的太陽高度角最可能是？", choices: ["一年中最高", "一年中最低", "和十二月一樣"], answer: 0,
      correction: "六月太陽直射北半球，北半球中午的太陽高度角一年中最高。" },
    { type: "fog", sentences: [{ sentence_id: "s1", text: "地球的自轉軸傾斜約 23.5 度。" }, { sentence_id: "s2", text: "夏天比較熱，主要是因為地球離太陽比較近。" },
      { sentence_id: "s3", text: "陽光越直射，同一面積得到的能量越多。" }], reason_choices: ["距離不是主因，陽光入射角度才是", "地球的自轉軸其實沒有傾斜", "陽光越斜射才越熱"],
      error_id: "s2", correct_choice: 0, correction: "距離不是主因，陽光入射角度才是。" },
    { type: "chain", prompt: "把石塊照正確的因果順序排好（從原因到結果）。",
      cards: [{ card_id: "c2", text: "同一地點的陽光入射角隨季節改變" }, { card_id: "c0", text: "地軸傾斜且方向固定" }, { card_id: "c1", text: "地球繞太陽公轉" }, { card_id: "c3", text: "單位面積得到的能量不同，形成季節" }],
      order: ["c0", "c1", "c2", "c3"], correction: "地軸傾斜且方向固定 → 地球繞太陽公轉 → 入射角隨季節改變 → 能量不同，形成季節" },
  ];
  const TIER_TYPES = { wood: ["quiz"], silver: ["scenario", "quiz"], gold: ["fog", "chain", "scenario"] };

  APP.createMockRace = function (emit, opts) {
    const later = opts.later || ((ms, fn) => setTimeout(fn, ms));
    let me = null, racers = new Map(), chests = new Map(), seq = 0, timers = [], ended = false, startAt = 0, duration = 600;
    try { duration = Number(new URLSearchParams(location.search).get("duration")) || 600; } catch (e) { /* 沒有網址 */ }
    const out = (type, payload) => emit({ kind: "race", type, payload });
    const reply = (action, payload, ok = true) => later(120, () => emit({ kind: "reply", action, ok, payload }));
    const pub = c => ({ chest_id: c.id, x: c.x, z: c.z, tier: c.tier, value: c.value, opened_by: [...c.openers.keys()] });
    const players = () => [...racers.values()].map(r => ({ user: r.user, x: r.x, z: r.z, heading: r.h, score: r.score, chests: r.chests, online: true }));
    const scores = () => out("RACE_SCORES", { players: players() });
    const remaining = () => Math.max(0, duration - (Date.now() - startAt) / 1000);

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
    function spot() {
      for (let k = 0; k < 30; k++) {
        const r = 22 * Math.sqrt(0.08 + Math.random() * 0.92), a = Math.random() * Math.PI * 2;
        const x = +(r * Math.cos(a)).toFixed(2), z = +(r * Math.sin(a)).toFixed(2);
        if ([...chests.values()].every(c => Math.hypot(c.x - x, c.z - z) >= 6)) return [x, z];
      }
      return [0, 0];
    }
    function spawn(silent, forceTier) {
      let roll = Math.random(), t = TIERS[0];
      for (const tt of TIERS) { if (roll < tt[2]) { t = tt; break; } roll -= tt[2]; }
      if (forceTier) t = TIERS.find(x => x[0] === forceTier);
      const types = TIER_TYPES[t[0]], type = types[Math.floor(Math.random() * types.length)];
      const pool = QUESTIONS.filter(q => q.type === type), q = pool[Math.floor(Math.random() * pool.length)];
      const [x, z] = spot();
      const c = { id: `k${++seq}`, x, z, tier: t[0], value: t[1], q, openers: new Map(), locked: new Set(), born: Date.now() };
      chests.set(c.id, c);
      if (!silent) out("RACE_CHEST", { chest: pub(c) });
      return c;
    }

    function start(user) {
      me = user;
      startAt = Date.now();
      [user, ...NPCS].forEach((u, i) => {
        const a = 2 * Math.PI * i / (NPCS.length + 1);
        racers.set(u, { user: u, x: +(4 * Math.cos(a)).toFixed(2), z: +(4 * Math.sin(a)).toFixed(2), h: a + Math.PI, score: 0, chests: 0, current: null });
      });
      // 開場：自己前面一定有一個木箱，另外一個金箱（方便預覽各種題型）
      const near = spawn(true, "wood");
      const r0 = racers.get(user);
      near.x = +(r0.x - 2.5).toFixed(2); near.z = r0.z;
      NPCS.forEach(u => near.locked.add(u));        // 假玩家不搶開場的木箱與金箱（讓預覽一定能開到箱子）
      const gold = spawn(true, "gold");
      NPCS.forEach(u => gold.locked.add(u));
      spawn(true);
      out("RACE_START", { me: user, seed: 4242, radius: RADIUS, duration, remaining: duration, reach: REACH, answer_sec: ANSWER_SEC,
        pack_title: "國中自然：季節與太陽", concepts: [], players: players(), chests: [...chests.values()].map(pub), current: null });
      timers.push(setInterval(tick, 1000));
      timers.push(setInterval(npcStep, 250));
    }

    function tick() {
      if (ended) return;
      const now = Date.now();
      chests.forEach(c => c.openers.forEach((t0, u) => { if (now - t0 > (ANSWER_SEC + 1) * 1000) drop(c, u, "timeout"); }));
      if (remaining() <= 0) return end();
      chests.forEach(c => {
        if (!c.openers.size && now - c.born > 60000) { chests.delete(c.id); out("RACE_CHEST_GONE", { chest_id: c.id, by: null }); }
      });
      if (chests.size < 5 && now - (tick.last || startAt) >= SPAWN_MS) { tick.last = now; spawn(false); }
    }

    // 假玩家：走向最近的寶箱，到了之後過幾秒答題（70% 答對）
    function npcStep() {
      if (ended) return;
      NPCS.forEach(u => {
        const r = racers.get(u);
        if (r.current) return;
        let best = null, bd = 1e9;
        chests.forEach(c => { if (!c.locked.has(u)) { const d = Math.hypot(c.x - r.x, c.z - r.z); if (d < bd) { bd = d; best = c; } } });
        if (!best) return;
        if (bd < REACH - 0.5) {
          r.current = best.id;
          best.openers.set(u, Date.now());
          out("RACE_CHEST", { chest: pub(best) });
          const c = best;
          later(5000 + Math.random() * 6000, () => {
            if (ended || r.current !== c.id || !chests.has(c.id)) { r.current = null; return; }
            const ok = Math.random() < 0.7, level = ok ? 2 : 1 + Math.floor(Math.random() * 3);
            finish(c, u, ok ? "ok" : "wrong", level);
          });
          return;
        }
        const step = Math.min(bd, 1.4);      // 比玩家慢一點
        r.x += (best.x - r.x) / bd * step; r.z += (best.z - r.z) / bd * step; r.h = Math.atan2(best.x - r.x, best.z - r.z);
        out("RACE_POS", { user: u, x: +r.x.toFixed(2), z: +r.z.toFixed(2), heading: +r.h.toFixed(3) });
      });
    }

    function drop(c, u, verdict) {
      c.openers.delete(u);
      const r = racers.get(u);
      if (r && r.current === c.id) r.current = null;
      if (verdict !== "taken") c.locked.add(u);
      if (u === me) out("RACE_RESULT", { chest_id: c.id, verdict, points: 0, score: r.score, detail: {}, correction: verdict === "closed" ? null : c.q.correction, source: SRC });
      if (chests.has(c.id)) out("RACE_CHEST", { chest: pub(c) });
    }

    function finish(c, u, verdict, level, detail) {
      const r = racers.get(u);
      const pts = verdict === "ok" ? c.value + OK[level] : verdict === "partial" ? PARTIAL[level] : -WRONG[level];
      r.score += pts; r.current = null;
      c.openers.delete(u);
      if (u === me) {
        r.answers = (r.answers || []).concat([{ q: c.q, level, verdict }]);
        out("RACE_RESULT", { chest_id: c.id, verdict, points: pts, score: r.score, detail: detail || {}, correction: c.q.correction, source: SRC });
      }
      if (verdict === "ok") {
        r.chests += 1;
        chests.delete(c.id);
        out("RACE_CHEST_GONE", { chest_id: c.id, by: u, tier: c.tier, points: pts });
        [...c.openers.keys()].forEach(o => drop(c, o, "taken"));
      } else {
        c.locked.add(u);
        out("RACE_CHEST", { chest: pub(c) });
      }
      scores();
    }

    function end() {
      if (ended) return;
      ended = true;
      timers.forEach(clearInterval);
      const rows = [...racers.values()].map(r => {
        const ans = r.answers || [];
        return { user: r.user, score: r.score, chests: r.chests, answers: r.user === me ? ans.length : r.chests + 1, correct: r.user === me ? ans.filter(a => a.verdict === "ok").length : r.chests,
                 calibration: 1.2, left: false };
      }).sort((a, b) => b.score - a.score || b.chests - a.chests);
      rows.forEach((r, i) => { r.rank = i && rows[i - 1].score === r.score && rows[i - 1].chests === r.chests ? rows[i - 1].rank : i + 1; });
      const mine = racers.get(me), ans = mine.answers || [];
      const mistakes = ans.filter(a => a.verdict !== "ok").map(a => ({ prompt: a.q.prompt || "找出錯句", level: a.level, verdict: a.verdict, correction: a.q.correction, source: SRC }));
      const fb = [`你答了 ${ans.length} 題，答對 ${ans.filter(a => a.verdict === "ok").length} 題，拿到 ${mine.chests} 個寶箱。`];
      if (ans.some(a => a.level === 3 && a.verdict === "wrong")) fb.push("有題目押了信心 3 卻答錯：下次不確定時押 1–2，扣分比較少。");
      else fb.push("你的信心和結果大致對得上，這樣押分最划算。");
      out("RACE_END", { leaderboard: rows, me, xp: Math.max(0, mine.score), mistakes, feedback: fb });
    }

    function send(action, payload) {
      if (ended) return "比賽沒有在進行。";
      const r = racers.get(me), c = chests.get(payload.chest_id);
      if (action === "RACE_OPEN") {
        if (!c) { reply(action, { code: "WRONG_STEP" }, false); return "寶箱已經不見了。"; }
        if (r.current) return "你正在答另一個寶箱。";
        if (c.locked.has(me)) return "這個寶箱你已經答過了。";
        if (Math.hypot(r.x - c.x, r.z - c.z) > REACH + 0.5) return "離寶箱太遠了，再走近一點。";
        c.openers.set(me, Date.now());
        r.current = c.id;
        reply(action, { chest_id: c.id, tier: c.tier, value: c.value, question: publicQ(c.q), seconds: ANSWER_SEC });
        out("RACE_CHEST", { chest: pub(c) });
        return "";
      }
      if (action === "RACE_CLOSE") {
        if (c && c.openers.has(me)) drop(c, me, "closed");
        reply(action, {});
        return "";
      }
      if (action === "RACE_ANSWER") {
        if (!c || !c.openers.has(me)) return "寶箱已經不見了。";
        if (![1, 2, 3].includes(payload.level)) return "請先選信心（1–3）。";
        const [verdict, detail] = grade(c.q, payload.answer);
        reply(action, {});
        later(400, () => finish(c, me, verdict, payload.level, detail));
        return "";
      }
      return "沒有這個動作。";
    }

    function move(x, z, h) {
      const r = racers.get(me);
      if (!r || r.current || ended) return;
      const rr = Math.hypot(x, z);
      if (rr > RADIUS) { x = x * RADIUS / rr; z = z * RADIUS / rr; }
      r.x = x; r.z = z; r.h = h;
    }

    function leave() { ended = true; timers.forEach(clearInterval); }

    return { start, send, move, leave, end };
  };
})();
