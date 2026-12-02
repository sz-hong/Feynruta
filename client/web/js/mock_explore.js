/* 假的探險島 Server（瀏覽器預覽 ?mock 用）：規則的簡化版，資料來自 mock_expedition.js。
 * 真正的規則在 backend/game/expedition/game.py，這裡只讓畫面可以預覽與測試。
 *
 *   APP.createMockExpedition(emit, opts) → { start(user, packTitle), send(action, payload) → 錯誤字串或 "",
 *                                            move(x, z, h), leave() }
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});

  const LIGHTS_OK = { 1: 1, 2: 2, 3: 3 }, LIGHTS_PARTIAL = { 1: 0, 2: 1, 3: 1 }, HP_LOSS = { 1: 0, 2: 1, 3: 3 };
  const LEVELS = [10, 25, 45];
  const CHEST = ["charm", "honey", "map"];

  APP.createMockExpedition = function (emit, opts) {
    const D = window.FEYN_MOCK_EXP;
    const judge = opts.judge || "ai";
    const later = opts.later || ((ms, fn) => setTimeout(fn, ms));
    const W = D.world, encs = Object.fromEntries(W.encounters.map(e => [e.encounter_id, e]));
    let p = null, npcTimer = null;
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

    function apply(cur, verdict, detail) {
      const e = encs[cur.id], lv = cur.level;
      let gained = verdict === "ok" ? LIGHTS_OK[lv] : verdict === "partial" ? LIGHTS_PARTIAL[lv] : 0;
      if (cur.hint) gained = Math.min(gained, 2);
      let loss = verdict === "wrong" ? HP_LOSS[lv] : 0, charm = false;
      if (loss && cur.charm && p.items.charm > 0) { p.items.charm--; loss = 0; charm = true; }
      const before = p.level;
      p.lights += gained;
      const z = e.zone >= 0 ? e.zone : W.zones.length;
      p.zoneLights[z] = (p.zoneLights[z] || 0) + gained;
      p.level = 1 + LEVELS.filter(t => p.lights >= t).length;
      if (p.level > before) p.hp_max += p.level - before;
      p.hp = Math.max(0, p.hp - loss);
      p.attempts[cur.id] = (p.attempts[cur.id] || 0) + 1;
      const res = { encounter_id: cur.id, verdict, detail, lights: gained, hp_loss: loss, charm_used: charm,
                    correction: cur.key.correction, source: cur.key.source || "", reward: null, completed: false };
      if (p.level > before) { p.hp = Math.min(p.hp_max, p.hp + 1); res.level_up = p.level; }
      p.log.push({ encounter_id: cur.id, kind: e.kind, qtype: cur.q.type, prompt: cur.q.prompt || (cur.q.sentences || []).map(s => s.text).join(" "),
                   answer: cur.text || "", level: lv, verdict, lights: gained, correction: cur.key.correction, source: cur.key.source });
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
      later(300, () => out("EXP_CLEAR", { stars: s.exploration.done >= 0.7 * s.exploration.total ? 2 : 1, exploration: s.exploration,
                                          lights: p.lights, level: p.level, log: p.log, mistakes: p.mistakes.filter(m => !m.repaired) }));
    }

    const handlers = {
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
        p = { user, x: 0, z: W.zones[0].south - 2, h: Math.PI, hp: 10, hp_max: 10, lights: 0, level: 1,
              items: { hint: 1, charm: 1, map: 1, honey: 1 }, done: new Set(), bosses: new Set(), attempts: {}, zoneLights: {},
              mistakes: [], log: [], chests: 0, cleared: false, cur: null };
        if (opts.preset === "boss") { W.encounters.filter(e => e.zone === 0 && e.kind !== "boss" && e.kind !== "scholar").slice(0, 3).forEach(e => p.done.add(e.encounter_id)); }
        if (opts.preset === "summit") W.zones.forEach(z => p.bosses.add(`z${z.index}-boss`));
        const npc = { user: "小華", x: 4, z: W.zones[0].south - 6, heading: 0 };
        out("EXP_WORLD", { ...W, me: { user, x: p.x, z: p.z, heading: p.h }, players: [npc], busy: {}, first_visit: !opts.preset });
        pushState();
        clearInterval(npcTimer);
        let t = 0;
        npcTimer = setInterval(() => {
          t += 0.3;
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
