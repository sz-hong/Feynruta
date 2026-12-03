/* 假的探險島 Server（瀏覽器預覽 ?mock 用）：規則的簡化版，資料來自 mock_expedition.js。
 * 真正的規則在 backend/game/expedition/game.py，這裡只讓畫面可以預覽與測試。
 *
 *   APP.createMockExpedition(emit, opts) → { start(user, packTitle), send(action, payload) → 錯誤字串或 "",
 *                                            move(x, z, h), leave() }
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});

  const LIGHTS_OK = { 1: 1, 2: 2, 3: 3 }, LIGHTS_PARTIAL = { 1: 0, 2: 1, 3: 1 }, LIGHTS_WRONG = { 1: 0, 2: 1, 3: 3 }, HP_LOSS = { 1: 0, 2: 1, 3: 3 };
  const SHARED_GOALS = [20, 50, 100];
  const DEEP_CARDS = ["why", "whatif"];
  const LEVELS = [10, 25, 45];
  const CHEST = ["charm", "honey", "map"];

  APP.createMockExpedition = function (emit, opts) {
    const RAW = window.FEYN_MOCK_EXP;
    const judge = opts.judge || "ai";
    const later = opts.later || ((ms, fn) => setTimeout(fn, ms));
    // 每次開島隨機挑一張地圖（網址加 &map=twinlakes 可以指定）；題目在共用的 questions 表
    let want = opts.map;
    try { want = want || new URLSearchParams(location.search).get("map"); } catch (e) { /* 沒有網址 */ }
    const isle = RAW.worlds.find(x => x.world.map.map_id === want) || RAW.worlds[Math.floor(Math.random() * RAW.worlds.length)];
    const Q = i => RAW.questions[i];
    const D = { points: RAW.points, encounters: Object.fromEntries(Object.entries(isle.encounters).map(([id, d]) => [id, {
      ...d, attempts: d.attempts && d.attempts.map(Q), rounds: d.rounds && d.rounds.map(Q) }])) };
    const W = isle.world, encs = Object.fromEntries(W.encounters.map(e => [e.encounter_id, e]));
    let p = null, npcTimer = null, peer = null, peerSeq = 0;
    const shared = { total: 0, reached: 0 };
    const NPC = "小華";
    const out = (type, payload) => emit({ kind: "exp", type, payload });
    const reply = (action, payload, ok = true) => later(120, () => emit({ kind: "reply", action, ok, payload }));

    function frontier() { let n = 0; for (const z of W.zones) { if (p.bosses.has(`z${z.index}-boss`)) n++; else break; } return n; }
    function zoneDone(i) { return W.encounters.filter(e => e.zone === i && e.kind !== "boss" && e.kind !== "scholar" && p.done.has(e.encounter_id)).length; }
    function state() {
      const total = W.encounters.filter(e => e.kind !== "boss" && e.kind !== "scholar");
      return {
        hp: p.hp, hp_max: p.hp_max, lights: p.lights, level: p.level, items: { ...p.items }, zone: 0, frontier: frontier(),
        exploration: { done: total.filter(e => p.done.has(e.encounter_id)).length, total: total.length },
        done: [...p.done].sort(), bosses: [...p.bosses].sort(), cleared: p.cleared,
        mistakes_open: p.mistakes.filter(m => !m.repaired).length,
        boss_ready: Object.fromEntries(W.zones.map(z => [z.index, zoneDone(z.index) >= 3 || (p.zoneLights[z.index] || 0) >= 6])),
      };
    }
    const pushState = () => out("EXP_STATE", state());

    // 全島共同燈火（§7.1）：島上每個人拿到的燈火加在一起，到里程碑每個人得到一個燈塔提示
    const sharedPublic = () => ({ total: shared.total, goals: SHARED_GOALS, reached: shared.reached,
                                  next: shared.reached < SHARED_GOALS.length ? SHARED_GOALS[shared.reached] : null });
    function sharedAdd(n) {
      if (n <= 0) return;
      shared.total += n;
      let milestone = null;
      while (shared.reached < SHARED_GOALS.length && shared.total >= SHARED_GOALS[shared.reached]) {
        milestone = SHARED_GOALS[shared.reached++];
        if (p) p.items.hint = Math.min(3, p.items.hint + 1);
      }
      out("EXP_SHARED", milestone ? { ...sharedPublic(), milestone, reward: { item: "hint" } } : sharedPublic());
      if (milestone && p) pushState();
    }
    /** 加減燈火：不低於 0；等級照拿過的最高燈火，不會降級（同 Server 的 _award）。 */
    function award(n, zone) {
      const before = p.level, old = p.lights;
      p.lights = Math.max(0, p.lights + n);
      const actual = p.lights - old;
      p.peak = Math.max(p.peak, p.lights);
      if (zone != null) p.zoneLights[zone] = Math.max(0, (p.zoneLights[zone] || 0) + actual);
      p.level = 1 + LEVELS.filter(t => p.peak >= t).length;
      if (p.level > before) { p.hp_max += p.level - before; p.hp = Math.min(p.hp_max, p.hp + 1); }
      sharedAdd(actual);
      return [actual, p.level > before];
    }
    /** 說明性回饋（同 Server 的 feedback，簡化版）。 */
    function feedback() {
      const by = {};
      p.log.forEach(r => { (by[r.zone] = by[r.zone] || []).push(r); });
      const lines = Object.keys(by).sort().map(z => {
        const vs = by[z], title = (W.zones[z] || {}).title || "山頂", n = vs.length, ok = vs.filter(r => r.verdict === "ok").length;
        const sureWrong = vs.filter(r => r.verdict === "wrong" && r.level === 3).length;
        const unsureOk = vs.filter(r => r.verdict === "ok" && r.level === 1).length, sureOk = vs.filter(r => r.verdict === "ok" && r.level === 3).length;
        if (sureWrong) return `${title}：有 ${sureWrong} 題選信心 3 卻答錯，這是最值得重看的地方；下次沒把握可以先選 2。`;
        if (unsureOk >= 2) return `${title}：有 ${unsureOk} 題選信心 1 卻答對，你懂的比自己以為的多，可以試著選高一點。`;
        if (sureOk >= 2 && ok === n) return `${title}：信心 3 的 ${sureOk} 題全部答對，你很清楚自己懂這個概念。`;
        if (n >= 3 && ok / n < 0.5) return `${title}：答對 ${ok}／${n} 題，這個概念還不穩，可以多找村民練習講解。`;
        return `${title}：答對 ${ok}／${n} 題，信心和結果大致相符。`;
      });
      if (p.log.length) {
        const cal = p.log.reduce((a, r) => a + (r.verdict === "ok" ? r.level : -LIGHTS_WRONG[r.level]), 0) / p.log.length;
        lines.push(`整趟的信心校準平均 ${cal.toFixed(1)}：` + (cal >= 1.5 ? "你選的信心和結果很一致。" : "平均 ≥ 1.5 就能拿到「信心選得準」那顆星。"));
      }
      const open = p.mistakes.filter(m => !m.repaired).length;
      if (open) lines.push(`還有 ${open} 題錯題，可以到村莊找老學者重講。`);
      return lines;
    }

    function grade(q, key, a) {
      if (q.type === "fog") {
        const hit = a && a.sentence_id === key.error_id, reason = !key.has_reasons || a.choice === key.correct_choice;
        return [hit && reason ? "ok" : hit ? "partial" : "wrong", { error_id: key.error_id, correct_choice: key.correct_choice }];
      }
      if (q.type === "chain") {
        const right = key.order.map((id, i) => (a || [])[i] === id), n = right.filter(Boolean).length;
        return [n === key.order.length ? "ok" : n * 2 >= key.order.length ? "partial" : "wrong", { order: key.order, correct_positions: right }];
      }
      return [a === key.answer ? "ok" : "wrong", { answer: key.answer }];
    }

    /** 封閉式題型的答案寫成看得懂的文字（同 Server 的 readable_answer）。 */
    function readable(q, a) {
      if (q.type === "fog" && a) {
        const s = (q.sentences || []).find(x => x.sentence_id === a.sentence_id), r = (q.reason_choices || [])[a.choice];
        return (s ? s.text : "") + (r ? `（原因：${r}）` : "");
      }
      if (q.type === "chain") return (a || []).map(id => ((q.cards || []).find(c => c.card_id === id) || {}).text || id).join(" → ");
      return (q.choices || [])[a] ?? String(a);
    }

    function apply(cur, verdict, detail) {
      const e = encs[cur.id], lv = cur.level;
      let delta = verdict === "ok" ? LIGHTS_OK[lv] : verdict === "partial" ? LIGHTS_PARTIAL[lv] : -LIGHTS_WRONG[lv];
      if (cur.hint) delta = Math.min(delta, 2);
      let loss = verdict === "wrong" ? HP_LOSS[lv] : 0, charm = false;
      if ((loss || delta < 0) && cur.charm && p.items.charm > 0) { p.items.charm--; loss = 0; delta = 0; charm = true; }
      const z = e.zone >= 0 ? e.zone : W.zones.length;
      const [gained, leveled] = award(delta, z);
      p.hp = Math.max(0, p.hp - loss);
      p.attempts[cur.id] = (p.attempts[cur.id] || 0) + 1;
      const res = { encounter_id: cur.id, verdict, detail, lights: gained, hp_loss: loss, charm_used: charm,
                    correction: cur.key.correction, source: cur.key.source || "", reward: null, completed: false };
      if (leveled) res.level_up = p.level;
      p.log.push({ encounter_id: cur.id, kind: e.kind, zone: z, qtype: cur.q.type, prompt: cur.q.prompt || (cur.q.sentences || []).map(s => s.text).join(" "),
                   answer: cur.text || "", level: lv, verdict, lights: gained, hp_loss: loss, correction: cur.key.correction, source: cur.key.source });
      if (verdict === "wrong" && lv >= 2 && !cur.mistake) p.mistakes.push({ prompt: cur.q.prompt, correction: cur.key.correction, repaired: false });
      if (cur.battle) {
        const b = cur.battle;
        if (verdict === "ok") b.hp = Math.max(0, b.hp - (lv === 3 ? 2 : 1));
        b.round++;
        res.battle = { hp: b.hp, hp_max: b.hp_max, round: b.round + 1, max_rounds: 8 };
        if (b.hp <= 0) {
          p.bosses.add(cur.id);
          res.completed = true; res.battle.won = true;
          release();
          out("EXP_ENCOUNTER_UPDATE", { encounter_id: cur.id, completed: true });
          if (cur.id === "summit-boss") clear();
          else res.gate_opened = W.zones[e.zone].gate;
        } else if (b.round >= 8 || p.hp <= 0) { res.battle.retreat = true; release(); }
        else { const r = D.encounters[cur.id].rounds[b.round % 8]; cur.q = r.question; cur.key = r.key; res.next_question = r.question; }
      } else if (e.kind === "scholar") {
        if (verdict === "ok") { p.mistakes.forEach(m => { m.repaired = true; }); p.hp = Math.min(p.hp_max, p.hp + 3); res.reward = { heal: 3 }; }
        release();
      } else {
        if (verdict === "ok") {
          p.done.add(cur.id);
          res.completed = true;
          if (e.kind === "villager") { p.items.hint = Math.min(3, p.items.hint + 1); res.reward = { item: "hint" }; }
          else if (e.kind === "flower") { p.hp = Math.min(p.hp_max, p.hp + 2); res.reward = { heal: 2 }; }
          else if (e.kind === "cliff") { p.hp_max += 1; p.hp = Math.min(p.hp_max, p.hp + 1); res.reward = { hp_max: 1 }; }   // 遺跡：體力上限 +1
          else if (e.kind === "chest") { const it = CHEST[p.chests++ % 3]; p.items[it] = Math.min(3, p.items[it] + 1); res.reward = { item: it }; }
          out("EXP_ENCOUNTER_UPDATE", { encounter_id: cur.id, completed: true });
        }
        release();
      }
      if (p.hp <= 0) {
        release();
        const zi = Math.min(W.zones.length - 1, Math.max(0, e.zone));
        p.x = 0; p.z = W.zones[zi].south - 2; p.hp = p.hp_max;
        res.knocked_out = { x: p.x, z: p.z };
        out("EXP_PLAYERS", { user: p.user, x: p.x, z: p.z, heading: 0 });
      }
      pushState();
      return res;
    }

    function release() {
      if (p.cur) out("EXP_ENCOUNTER_UPDATE", { encounter_id: p.cur.id, busy_by: null });
      p.cur = null;
    }

    function clear() {
      p.cleared = true;
      const s = state();
      // 星等同 Server：通關、探索度 ≥ 70%、平均校準分數（答對 +押注，答錯 0／−1／−3）≥ 1.5
      const cal = p.log.map(r => r.verdict === "ok" ? r.level : -LIGHTS_WRONG[r.level]);
      p.stars = 1 + (s.exploration.done >= 0.7 * s.exploration.total ? 1 : 0)
        + (cal.length && cal.reduce((a, b) => a + b, 0) / cal.length >= 1.5 ? 1 : 0);
      later(300, () => out("EXP_CLEAR", { stars: p.stars, exploration: s.exploration,
                                          lights: p.lights, level: p.level, log: p.log, mistakes: p.mistakes.filter(m => !m.repaired),
                                          feedback: feedback() }));
    }

    // ------------------------------------------------------------------ 互問：假玩家「小華」會接受、出題、回答、評分
    function peerView() {
      const s = peer, c = W.zones[s.zone], pts = D.points[c.concept_id];
      const mq = s.q[p.user], tq = s.q[NPC], ta = s.ans[NPC];
      const ptOf = id => pts.find(x => x.point_id === id) || pts[0];
      return {
        peer_id: s.id, partner: NPC, role: s.a === p.user ? "inviter" : "invitee", status: s.status, zone: s.zone, by: s.by || null,
        concept: { concept_id: c.concept_id, title: c.title, points: pts.map(x => ({ point_id: x.point_id, name: x.name })) },
        asked: !!mq, question: tq ? { card: tq.card, text: tq.text, point_name: ptOf(tq.point_id).name } : null,
        answered: !!s.ans[p.user],
        to_grade: ta && mq ? { text: ta.text, level: ta.level, question: mq.text, card: mq.card,
                               answer_card: { name: ptOf(mq.point_id).name, content: ptOf(mq.point_id).content, source: "國中自然課本" } } : null,
        graded: !!s.graded[p.user], result: s.res[p.user] || null, bonus: s.bonus[p.user] || null,
      };
    }
    const peerOut = () => out("EXP_PEER", peerView());
    function peerFinish() {
      if (peer.graded[p.user] && peer.graded[NPC]) { peer.status = "done"; peerOut(); peer = null; }
      else peerOut();
    }
    function npcStep() {
      if (!peer || peer.status !== "active") return;
      const pts = D.points[W.zones[peer.zone].concept_id];
      if (!peer.q[NPC]) {
        peer.q[NPC] = { point_id: pts[0].point_id, card: "why", text: `為什麼「${pts[0].name}」很重要？請說出原因。` };
        peerOut();
      }
      if (peer.q[p.user] && !peer.ans[NPC]) later(1500, () => { if (!peer || peer.ans[NPC]) return; peer.ans[NPC] = { level: 2, text: "因為地軸傾斜，太陽直射的位置會改變。" }; peerOut(); });
      if (peer.ans[p.user] && !peer.graded[NPC]) later(1500, () => {
        if (!peer || peer.graded[NPC]) return;
        const lv = peer.ans[p.user].level;
        peer.graded[NPC] = "ok";
        award(LIGHTS_OK[lv], peer.zone);
        peer.res[p.user] = { verdict: "ok", lights: LIGHTS_OK[lv], hp_loss: 0, correction: pts[0].content, source: "國中自然課本", graded_by: NPC };
        pushState();
        peerFinish();
      });
    }

    const handlers = {
      EXP_PEER_INVITE(pl) {
        if (pl.user !== NPC) return "內容格式不正確，請檢查後再送出。";
        if (peer) return "有人正在進行這個事件，或你已經在另一個事件裡。";
        const zone = Math.min(frontier(), W.zones.length - 1);
        peer = { id: `peer${++peerSeq}`, a: p.user, b: NPC, status: "invited", zone, q: {}, ans: {}, graded: {}, res: {}, bonus: {} };
        later(50, peerOut);
        later(1200, () => { if (!peer || peer.status !== "invited") return; peer.status = "active"; peerOut(); later(1200, npcStep); });
        return { peer_id: peer.id };
      },
      EXP_PEER_REPLY(pl) {
        if (!peer || peer.status !== "invited") return "現在還不能做這件事。";
        if (!pl.accept) { peer.status = "declined"; peer.by = p.user; peerOut(); peer = null; return {}; }
        peer.status = "active"; peerOut(); later(1000, npcStep); return {};
      },
      EXP_PEER_ASK(pl) {
        if (!peer || peer.status !== "active" || peer.q[p.user]) return "現在還不能做這件事。";
        peer.q[p.user] = { point_id: pl.point_id, card: pl.card, text: pl.text };
        peerOut(); npcStep(); return {};
      },
      EXP_PEER_ANSWER(pl) {
        if (!peer || !peer.q[NPC] || peer.ans[p.user]) return "現在還不能做這件事。";
        peer.ans[p.user] = { level: pl.level, text: pl.text };
        peerOut(); npcStep(); return {};
      },
      EXP_PEER_GRADE(pl) {
        if (!peer || !peer.ans[NPC] || peer.graded[p.user]) return "現在還不能做這件事。";
        peer.graded[p.user] = pl.verdict;
        const bonus = 1 + (DEEP_CARDS.includes(peer.q[p.user].card) && pl.verdict === "ok" ? 1 : 0);
        peer.bonus[p.user] = bonus; award(bonus, peer.zone); pushState();
        peerFinish(); return {};
      },
      EXP_PEER_CANCEL() {
        if (peer) { peer.status = "cancelled"; peer.by = p.user; peerOut(); peer = null; }
        return {};
      },
      EXP_INTERACT(pl) {
        const e = encs[pl.encounter_id];
        if (!e) return "內容格式不正確，請檢查後再送出。";
        if (p.cur) return p.cur.id === e.encounter_id ? null : "有人正在進行這個事件，或你已經在另一個事件裡。";
        const fr = frontier();
        if (e.zone === -1 ? fr < W.zones.length : e.zone > fr) return "這裡還沒開放：先完成這一區的事件，或打倒前一區的關主。";
        if (Math.hypot(p.x - e.x, p.z - e.z) > 3.5) return "離得太遠了，再走近一點。";
        if (p.done.has(e.encounter_id) || p.bosses.has(e.encounter_id)) return "這一步你已經送出過了。";
        const d = D.encounters[e.encounter_id];
        const pub = { ...e, line: d.line, question: null };
        const cur = { id: e.encounter_id };
        if (e.kind === "boss") {
          if (e.zone >= 0 && !state().boss_ready[e.zone]) return "這裡還沒開放：先完成這一區的事件，或打倒前一區的關主。";
          cur.battle = { hp: d.hp, hp_max: d.hp, round: 0 };
          cur.q = d.rounds[0].question; cur.key = d.rounds[0].key;
          pub.boss_name = d.boss_name;
          pub.battle = { hp: d.hp, hp_max: d.hp, round: 1, max_rounds: 8 };
        } else if (e.kind === "scholar") {
          if (!p.mistakes.some(m => !m.repaired)) { pub.line = "你目前沒有答錯的題目，繼續探索吧！"; return { encounter: pub }; }
          cur.q = d.attempts[0].question; cur.key = d.attempts[0].key; cur.mistake = true;
        } else {
          const a = d.attempts[(p.attempts[e.encounter_id] || 0) % d.attempts.length];
          cur.q = a.question; cur.key = a.key;
        }
        pub.question = cur.q;
        p.cur = cur;
        out("EXP_ENCOUNTER_UPDATE", { encounter_id: e.encounter_id, busy_by: p.user });
        return { encounter: pub };
      },
      EXP_ANSWER(pl) {
        const cur = p.cur;
        if (!cur || cur.id !== pl.encounter_id) return "現在還不能做這件事。";
        cur.level = pl.level; cur.charm = pl.use_charm;
        if (cur.q.type === "talk") {
          cur.text = String(pl.answer);
          if (judge === "manual") { cur.awaiting = "self"; return { check: cur.key.answer_card }; }
          later(1400, () => {
            if (p.cur !== cur) return;
            const v = cur.text.length >= 14 ? "ok" : cur.text.length >= 6 ? "partial" : "wrong";
            out("EXP_RESULT", apply(cur, v, {}));
          });
          return { pending: "ai" };
        }
        cur.text = readable(cur.q, pl.answer);
        const [v, detail] = grade(cur.q, cur.key, pl.answer);
        return { result: apply(cur, v, detail) };
      },
      EXP_SELF_MARK(pl) {
        const cur = p.cur;
        if (!cur || cur.awaiting !== "self") return "現在還不能做這件事。";
        cur.awaiting = null;
        return { result: apply(cur, pl.verdict, {}) };
      },
      EXP_LEAVE_ENCOUNTER() { release(); return {}; },
      EXP_CHAT(pl) {
        const text = String(pl.text || "").split(/\s+/).filter(Boolean).join(" ");
        if (!text) return "請先輸入訊息。";
        later(0, () => out("EXP_CHAT", { user: p.user, text }));
        if (/[?？]|嗨|哈囉|你好|安安/.test(text))          // 假玩家偶爾回一句
          later(1500, () => out("EXP_CHAT", { user: NPC, text: /[?？]/.test(text) ? "我也不確定耶，去問村民看看？" : "嗨！一起加油 💪" }));
        return {};
      },
      EXP_LOG() {
        const s = state();
        return { log: p.log.slice(-200), mistakes: p.mistakes.filter(m => !m.repaired), lights: p.lights, level: p.level,
                 exploration: s.exploration, cleared: p.cleared, stars: p.cleared ? p.stars : null, visit: { answers: p.log.length, lights: p.lights },
                 feedback: feedback() };
      },
      EXP_USE_ITEM(pl) {
        if ((p.items[pl.item] || 0) <= 0) return "內容格式不正確，請檢查後再送出。";
        const data = {};
        if (pl.item === "honey") p.hp = Math.min(p.hp_max, p.hp + 3);
        else if (pl.item === "map") {
          const zi = Math.min(frontier(), W.zones.length - 1);
          data.revealed = W.encounters.filter(e => e.zone === zi && e.kind !== "boss" && !p.done.has(e.encounter_id)).map(e => e.encounter_id);
        } else if (pl.item === "hint") {
          if (!p.cur || p.cur.hint) return "現在還不能做這件事。";
          p.cur.hint = true;
          data.hint = p.cur.key.hint || String(p.cur.key.correction || "").slice(0, 12) + "……";
        }
        p.items[pl.item]--;
        pushState();
        return data;
      },
    };

    return {
      start(user) {
        p = { user, x: 0, z: W.zones[0].south - 2, h: Math.PI, hp: 10, hp_max: 10, lights: 0, peak: 0, level: 1,
              items: { hint: 1, charm: 1, map: 1, honey: 1 }, done: new Set(), bosses: new Set(), attempts: {}, zoneLights: {},
              mistakes: [], log: [], chests: 0, cleared: false, cur: null };
        if (opts.preset === "boss") { W.encounters.filter(e => e.zone === 0 && e.kind !== "boss" && e.kind !== "scholar").slice(0, 3).forEach(e => p.done.add(e.encounter_id)); }
        if (opts.preset === "summit") W.zones.forEach(z => p.bosses.add(`z${z.index}-boss`));
        if (opts.preset === "shared") shared.total = SHARED_GOALS[0] - 3;
        const npc = { user: "小華", x: 4, z: W.zones[0].south - 6, heading: 0 };
        out("EXP_WORLD", { ...W, me: { user, x: p.x, z: p.z, heading: p.h }, players: [npc], busy: {}, first_visit: !opts.preset,
                            chat: [{ user: NPC, text: "我先往山頂那邊探探路！" }], shared: sharedPublic() });
        pushState();
        clearInterval(npcTimer);
        let t = 0, ticks = 0;
        npcTimer = setInterval(() => {
          t += 0.3;
          if (++ticks % 24 === 0) sharedAdd(2);      // 假玩家小華大約每 7 秒答對一題，全島燈火 +2
          out("EXP_PLAYERS", { user: npc.user, x: npc.x + Math.cos(t * 0.4) * 5, z: npc.z + Math.sin(t * 0.4) * 3, heading: -t * 0.4 });
        }, 300);
      },
      send(action, json) {
        const pl = typeof json === "string" ? JSON.parse(json || "{}") : json;
        const r = handlers[action](pl);
        if (typeof r === "string") { reply(action, { code: "ERROR" }, false); emit({ kind: "toast", text: r, level: "error" }); return ""; }
        reply(action, r || {});
        return "";
      },
      move(x, z, h) { if (p && !p.cur) { p.x = x; p.z = z; p.h = h; } },
      leave() { clearInterval(npcTimer); p = null; },
    };
  };
})();
