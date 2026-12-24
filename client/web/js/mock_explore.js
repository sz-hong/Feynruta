/* 假的探險島 Server（瀏覽器預覽 ?mock 用）：規則的簡化版，資料來自 mock_expedition.js。
 * 真正的規則在 backend/game/expedition/game.py，這裡只讓畫面可以預覽與測試。
 *
 *   APP.createMockExpedition(emit, opts) → { start(user, packTitle), send(action, payload) → 錯誤字串或 "",
 *                                            move(x, z, h), leave() }
 * 假玩家「小華」也是隊友（expedition §4.1、§6.1）：關主與遺跡會過來集合，合作關主戰每回合跟著答題，
 * 拼圖遺跡會把自己的石塊放到正確的位置、放滿後同意。網址加 &preset=solo 就只有自己一個人（不必集合）。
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
    let rally = null, battle = null, jig = null, npcAt = null;     // 合作：集合、合作關主戰、拼圖遺跡；npcAt＝小華被叫去的位置
    const labMode = opts.preset === "lab";                // 擴充房日影盤預覽（SPEC-UI §7.1）：只有自己，第一區第一位村民掛活動
    const solo = opts.preset === "solo" || labMode || !!opts.solo;
    const LAB_VILLAGER = labMode ? (W.encounters.find(e => e.kind === "villager" && e.zone === 0) || {}).encounter_id : null;
    let labRun = null, labTextOk = false, probeSeen = false;
    let guideMode = "follow", guideTurn = 0;
    const idleZones = new Set();
    const shared = { total: 0, reached: 0 };
    const NPC = "小華";
    // W5 G08（網址 &g08=1）：關主「講」回合先選作答方式；&g08=short：第一回合後題目用完；&g08left=秒數（預設 30）
    const G08 = opts.g08 || null, G08_LEFT = Number(opts.g08left) || 30, G08_SLOTS = Math.min(5, Math.max(1, Number(opts.g08slots) || 3));
    const G08_GRACE = 5000;                                // 同 Server boss_mode_ready_grace_s：多人回合送出 5 秒後自己開始倒數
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
        talk: talkPub(), understood: understood(),
      };
    }
    /** 「講懂了」計量（同 Server 的 EXP_STATE.understood，uxredesign M2）：正式講給村民聽而且講對的重點。 */
    function understood() {
      const ok = new Set(p.log.filter(r => r.kind === "villager" && r.qtype === "talk" && r.verdict === "ok").map(r => `${r.concept_id}|${r.point_id}`));
      return W.zones.map(z => {
        const pts = D.points[z.concept_id] || [];
        const villagers = {}, wanted = new Set();
        W.encounters.filter(e => e.kind === "villager" && e.zone === z.index).forEach(e => {
          const k = +e.encounter_id.split("-").pop(); villagers[e.encounter_id] = (pts[k] || {}).name || "";
          if (pts[k]) wanted.add(pts[k].point_id); });
        const asked = pts.filter(x => wanted.has(x.point_id));      // 分母＝村民想聽的重點數（v12.2 P5）
        return { zone: z.index, concept_id: z.concept_id, total: asked.length, points: asked.filter(x => ok.has(`${z.concept_id}|${x.point_id}`)).map(x => x.point_id), villagers };
      });
    }
    const pushState = () => out("EXP_STATE", { ...state(), ...(landGoal ? { private: { landing_goal: landGoal } } : {}) });
    // W5-3：再登島的目標（&landing=landed|swapped|teach|free；port.py _port_on_add 的三種結果）
    let landGoal = null, teachCheck = null;
    function makeLanding(kind) {                         // W5-17：state 由 Server 依重查結果填
      const vill = W.encounters.filter(e => e.kind === "villager" && e.zone === 0);
      const text = "這次你看了大家量影子，要自己試一次嗎？";
      const goal = (id, encounter_id, state, extra) => ({ goal_id: id, kind: "try_yourself", encounter_id, zone: 0, template_id: "next.try_yourself", text, from_card: true, state, ...extra });
      if (kind === "landed" && LAB_VILLAGER) return goal("goal_landed", LAB_VILLAGER, "landed");
      if (kind === "swapped_lab" && LAB_VILLAGER) return goal("goal_swapped", LAB_VILLAGER, "swapped");     // 只看 state，不看遭遇有沒有活動
      if (kind === "swapped") { const e = vill.find(v => v.encounter_id !== LAB_VILLAGER); return e ? goal("goal_swapped", e.encounter_id, "swapped") : null; }
      if (kind === "teach") return goal("goal_teach", null, "landed", { kind: "teach_check", template_id: "port.teach_check", text: "學徒想幫村民搭棚，你要檢查牠的做法嗎？" });
      if (kind === "free") return goal("goal_free", null, "free", { zone: null, template_id: "port.free", text: "這座島上沒有找到上次說好的任務，自由探索看看吧。" });
      return null;
    }
    /** 回顧（AC-JNY-08，規則句）：每一行都是本人這一趟真的做過的事；沒有就不給。 */
    function recap() {
      const facts = [];
      const ok = p.log.filter(r => r.verdict === "ok").slice(-1)[0], fix = p.log.filter(r => r.repaired).slice(-1)[0];
      if (ok) facts.push({ fact_id: "f_ok", text: `你答對了：${String(ok.prompt || "").slice(0, 60)}` });
      if (fix) facts.push({ fact_id: "f_fix", text: `你修正了：${String(fix.prompt || "").slice(0, 60)}` });
      const r = facts.length ? { facts, source: "rule" } : null;
      if (r) aiRecapLater(r);
      return r;
    }
    /** W5-16（&airecap=<毫秒>，至少 400，晚於規則回顧的回覆）：規則回顧送出後，假 AI 改寫一次（EXP_RECAP，只送本人、一趟一次）。 */
    let aiSent = false;
    function aiRecapLater(rule) {
      let ms = null; try { ms = new URLSearchParams(location.search).get("airecap"); } catch (e) { /* 沒有網址 */ }
      if (ms === null || aiSent) return;
      aiSent = true;
      later(Math.max(400, Number(ms) || 0), () => out("EXP_RECAP", { visit_id: "v_mock_1", recap: { source: "ai",
        facts: rule.facts.map(f => ({ ...f, text: `（改寫）${f.text}`.slice(0, 200) })) } }));
    }

    // ------------------------------------------------------------------ 村民的「講 → 被問 → 修」（expedition §4.2）
    // 假伺服器沒有迷思資料：反問一律用「為什麼」的範本；判定照字數粗估（同 EXP_ANSWER）
    function talkStart(id, name, original, correction, source, retell) {
      p.talk = retell
        ? { encounter_id: id, stage: "retell", point_name: name, original, question: `再講一次「${name}」給村民聽。`, peer_hint: !solo, correction, source }
        : { encounter_id: id, stage: "followup", point_name: name, original: null, question: `為什麼「${name}」會是這樣？`, card: "why", peer_hint: !solo, correction, source,
            // I-12：EXP_STATE.talk.followup（companion Followup.public()）；擴充房預覽用選擇題、學徒發問，其餘文字題、村民發問
            followup: labMode
              ? { intent: "counterexample", asker: "apprentice", card: "why", prompt: `如果條件反過來，「${name}」還成立嗎？`, modality: "choice",
                  point_name: name, bonus_eligible: true, choices: [{ choice_id: "c_yes", text: "還是成立" }, { choice_id: "c_no", text: "就不成立了" }] }
              : { intent: "causal_link", asker: "villager", card: "why", prompt: `為什麼「${name}」會是這樣？`, modality: "text", point_name: name, bonus_eligible: true },
            answer: "c_yes" };
    }
    function monsterStart(id, name, key, n) {
      p.talk = { encounter_id: id, stage: "followup", point_name: name, original: null, question: "", peer_hint: false, monster: n,
                 correction: n === 1 ? "霧裡那句話忽略了地軸傾斜：夏天北半球其實離太陽比較遠，季節是因為陽光入射角不同（課本第 3 章・季節）"   // 同實機：更正裡帶著出處
                   : "同一天南北半球季節相反，所以不可能是距離造成的。", source: "課本第 3 章・季節",
                 followup: { intent: "counterexample", asker: "monster", card: "why", modality: "choice", point_name: name, bonus_eligible: n === 1, allow_text: true,
                             prompt: n === 1 ? "嘿嘿，夏天就是因為離太陽比較近吧？你找得到反例嗎？" : "那南半球呢？同一天也是夏天嗎？",
                             choices: [{ choice_id: "m_a", text: "北半球夏天時，地球反而離太陽比較遠" }, { choice_id: "m_b", text: "夏天太陽比較大顆" }] },
                 answer: "m_a" };
    }
    function talkPub() {
      if (!p || !p.talk) return null;
      const { correction, source, awaiting, answer, monster, ...pub } = p.talk;      // 答案與更正只在 Server
      return awaiting ? { ...pub, awaiting: true } : pub;
    }
    function talkFinish(t, text, verdict, detail) {
      t.awaiting = false;
      let gained = 0, leveled = false;
      // 反問加成：每位村民每次登島最多一次，不算進區域燈火（同 Server，expedition §4.2 v12.1）
      if (t.stage === "followup" && verdict === "ok" && !p.talkBonus.has(t.encounter_id)) {
        p.talkBonus.add(t.encounter_id);
        [gained, leveled] = award(1, null);
      }
      const repaired = t.stage === "retell" && verdict === "ok";
      p.log.push({ encounter_id: t.encounter_id, kind: "villager", qtype: t.stage, prompt: t.question, answer: text, level: null, verdict,
                   lights: gained, hp_loss: 0, correction: t.correction, source: t.source, original: t.original, repaired });
      const res = { encounter_id: t.encounter_id, stage: t.stage, verdict, detail, text, original: t.original, point_name: t.point_name,
                    correction: t.correction, source: t.source || "", lights: gained, repaired };
      if (leveled) res.level_up = p.level;
      if (t.stage === "retell") talkStart(t.encounter_id, t.point_name, null, t.correction, t.source, false);
      else if (t.monster === 1 && G08 === "elite") monsterStart(t.encounter_id, t.point_name, null, 2);
      else p.talk = null;
      res.talk = talkPub();
      pushState();
      return res;
    }

    // 全島共同燈火（§7.1）：島上每個人拿到的燈火加在一起，到里程碑每個人得到一張提示卷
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
      if (q.mode === "compose") {
        const best = closestOrder(key, a), right = best.map((id, i) => (a || [])[i] === id), n = right.filter(Boolean).length;
        return [n === best.length ? "ok" : n >= 2 ? "partial" : "wrong", { mode: "compose" }];
      }
      if (q.type === "chain") {
        const right = key.order.map((id, i) => (a || [])[i] === id), n = right.filter(Boolean).length;
        return [n === key.order.length ? "ok" : n * 2 >= key.order.length ? "partial" : "wrong", { order: key.order, correct_positions: right }];
      }
      return [a === key.answer ? "ok" : "wrong", { answer: key.answer }];
    }

    /** 組句：玩家排的最接近哪一種排法（同位置最多；平手取第一種）。 */
    function closestOrder(key, a) {
      const orders = key.orders || [key.order];
      let best = orders[0], bn = -1;
      orders.forEach(o => { const n = o.filter((id, i) => (a || [])[i] === id).length; if (n > bn) { bn = n; best = o; } });
      return best;
    }
    /** G04 compose_reveal（只給答題的人、答完才給）：對到的或最接近的排法、是否有多種排法、最關鍵的一處不同。 */
    function composeReveal(key, a) {
      const order = closestOrder(key, a), matched = order.every((id, i) => a[i] === id);
      const slot = order.findIndex((id, i) => a[i] !== id);
      const difference = matched ? null : (() => {
        const got = a[slot], distractor = !order.includes(got);
        return { kind: distractor ? "distractor" : "misplaced", slot, evidence_id: got, expected_id: order[slot],
                 reason: distractor ? (key.reasons[got] || null) : null };
      })();
      return { order: order.map(id => ({ evidence_id: id, text: key.texts[id], source: key.sources[id] })), matched,
               one_of_several: (key.orders || []).length > 1, difference };
    }
    /** 封閉式題型的答案寫成看得懂的文字（同 Server 的 readable_answer）。 */
    function readable(q, a) {
      if (q.type === "fog" && a) {
        const s = (q.sentences || []).find(x => x.sentence_id === a.sentence_id), r = (q.reason_choices || [])[a.choice];
        return (s ? s.text : "") + (r ? `（原因：${r}）` : "");
      }
      if (q.type === "chain") return (a || []).map(id => ((q.cards || []).find(c => c.card_id === id) || {}).text || id).join(" → ");
      if (q.mode === "compose") return (a || []).map(id => ((q.evidence || []).find(c => c.evidence_id === id) || {}).text || id).join(" ");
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
      p.log.push({ encounter_id: cur.id, kind: e.kind, zone: z, qtype: cur.q.type, concept_id: e.concept_id, point_id: cur.q.point_id || null, prompt: cur.q.prompt || (cur.q.sentences || []).map(s => s.text).join(" "),
                   answer: cur.text || "", level: lv, verdict, lights: gained, hp_loss: loss, correction: cur.key.correction, source: cur.key.source });
      if (verdict === "wrong" && lv >= 2 && !cur.mistake) p.mistakes.push({ prompt: cur.q.prompt, correction: cur.key.correction, repaired: false });
      if (cur.battle && cur.battle.team) {
        teamAnswer(cur, verdict, lv, res);
      } else if (cur.jigsaw) {
        if (verdict === "ok") {
          p.done.add(cur.id); res.completed = true;
          p.hp_max += 1; p.hp = Math.min(p.hp_max, p.hp + 1); res.reward = { hp_max: 1 };
          out("EXP_ENCOUNTER_UPDATE", { encounter_id: cur.id, completed: true });
        }
        release();
      } else if (cur.battle) {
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
        else if (G08) g08Next(cur, res);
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
        if (G08 && e.kind === "monster" && p.hp > 0) {       // G08 §C：迷霧怪的證據追問（菁英再一次：&g08=elite）
          monsterStart(cur.id, "", cur.key, 1);                 // 同 Server：迷霧追問沒有重點名稱
          res.talk = talkPub();
        }
        if (e.kind === "villager" && p.hp > 0) {           // 講完之後：再講一次（◐／✖）或反問（§4.2）
          talkStart(cur.id, cur.q.point_name || "", cur.text || "", cur.key.correction, cur.key.source || "", verdict !== "ok");
          res.talk = talkPub();
        }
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

    // ------------------------------------------------------------------ W5 G08：作答方式（boss_modes.py 的簡化版）
    const offerOf = (round, left) => ({ round, options: ["free", "compose"], can_skip: true, left_s: left });
    function g08Questions(id, round) {
      const d = D.encounters[id], r = d.rounds[(round - 1) % d.rounds.length], pts = D.points[Object.keys(D.points)[0]] || [];
      const pt = pts[(round - 1) % Math.max(1, pts.length)] || { point_id: "p1", name: "重點", content: "" };
      const free = { q: { type: "talk", point_id: pt.point_id, point_name: pt.name, prompt: `用自己的話向${d.boss_name}說明：「${pt.name}」是怎麼一回事？` },
                     key: { correction: pt.content || r.key.correction, source: "課本第 3 章" } };
      const ev = [["e1", "地球的自轉軸是傾斜的"], ["e2", "公轉時地軸指向的方向不變"], ["e3", "陽光直射的半球白天較長、受熱較多"],
                  ["e4", "夏天地球離太陽比較近"], ["e5", "月亮擋住了陽光"]];
      const compose = { q: { qtype: "talk", mode: "compose", point_id: pt.point_id, point_name: pt.name, prompt: "用證據卡排出季節變化的原因（從原因到結果）。",
                             evidence: ev.map(([evidence_id, text]) => ({ evidence_id, text })), slots: G08_SLOTS },
                        key: { order: ["e1", "e2", "e3", "e4", "e5"].slice(0, G08_SLOTS),
                               // 同 Server G04：可接受的排法（3 格時有兩種）、每張卡的出處、干擾卡的審過理由
                               orders: G08_SLOTS === 3 ? [["e1", "e2", "e3"], ["e2", "e1", "e3"]] : [["e1", "e2", "e3", "e4", "e5"].slice(0, G08_SLOTS)],
                               sources: { e1: "課本第 3 章・地軸", e2: "課本第 3 章・公轉", e3: "課本第 3 章・季節", e4: "課本第 3 章・距離", e5: "課本第 4 章・月相" },
                               reasons: { e4: "夏天北半球其實離太陽比較遠，所以距離不是原因。", e5: null }, texts: Object.fromEntries(ev), correction: "地軸傾斜而且方向固定，所以兩個半球輪流被陽光直射，形成季節。", source: "課本第 3 章" } };
      return { free, compose };
    }
    /** 本人這一回合選了方式：回 owner 欄位。cur：p.cur（單人或合作都有）；b：合作戰鬥或 null。 */
    function g08Pick(cur, mode, b) {
      const round = cur.offer.round;
      if (mode === "ready") {
        if (!cur.offer.deadline && b) g08Start(cur, b);
        return { mode_offer: offerOf(round, cur.offer.deadline ? Math.min(G08_LEFT, Math.max(0, Math.ceil((cur.offer.deadline - Date.now()) / 1000))) : null) };
      }
      if (cur.offer.chosen) return { __err: { code: "ALREADY_SUBMITTED" } };
      cur.offer.chosen = mode;
      if (mode === "skip") {
        if (b) {
          b.answered[p.user] = { user: p.user, verdict: null, level: null, damage: 0 };
          if (b.alive.every(u => u in b.answered)) later(400, resolveBattle);    // 同 Server：跳過的人自己不另收 battle（只給隊友）
        } else {
          later(1200, () => {                                 // 單人：關主說一句，進下一回合
            if (p.cur !== cur) return;
            cur.battle.round++;
            const res = { encounter_id: cur.id, battle: { hp: cur.battle.hp, hp_max: cur.battle.hp_max, round: cur.battle.round + 1, max_rounds: 8 } };
            g08Next(cur, res);
            out("EXP_BATTLE", res);
          });
        }
        return { my_mode: "skip", unanswered: { round, reason: "skipped" } };
      }
      const qs = g08Questions(cur.id, round)[mode];
      cur.q = qs.q; cur.key = qs.key; cur.hint = false;
      return { my_mode: mode, next_question: qs.q };
    }
    /** 多人回合的倒數：第一次 ready，或送出 5 秒後自己開始（同 Server）；時間到還沒選 → 這回合未作答（不扣分）。 */
    function g08Start(cur, b) {
      const offer = cur.offer, round = offer.round;
      if (offer.deadline) return;
      offer.deadline = Date.now() + G08_LEFT * 1000;
      later(G08_LEFT * 1000, () => {
        if (battle !== b || cur.offer !== offer || offer.chosen) return;
        offer.chosen = "timeout";
        b.answered[p.user] = { user: p.user, verdict: null, level: null, damage: 0 };
        out("EXP_BATTLE", { encounter_id: b.id, battle: battlePub(), unanswered: { round, reason: "timeout" } });
        if (b.alive.every(u => u in b.answered)) later(400, resolveBattle);
      });
    }
    function g08Arm(cur, b) {
      const offer = cur.offer;
      later(G08_GRACE, () => { if (battle === b && cur.offer === offer && !offer.chosen) g08Start(cur, b); });
    }
    /** 下一回合：題目用完就撤退（material_shortage），否則給選方式。res 會被改寫。 */
    function g08Next(cur, res) {
      if (G08 === "short") { res.battle.retreat = true; res.battle.reason = "material_shortage"; release(); battle = null; return; }
      cur.offer = { round: res.battle.round }; cur.q = null;
      res.mode_offer = offerOf(res.battle.round, null);
      if (cur.battle && cur.battle.team && battle) g08Arm(cur, battle);
    }

    function release() {
      if (p.cur && !p.cur.rally) out("EXP_ENCOUNTER_UPDATE", { encounter_id: p.cur.id, busy_by: null });
      p.cur = null;
    }

    // ------------------------------------------------------------------ 合作：小華會過來集合、一起打關主、一起拼遺跡
    const team = () => [p.user, NPC];
    const rallyPub = (closed) => ({ encounter_id: rally.id, kind: rally.kind, by: rally.by, ready: [...rally.ready], need: team(),
                                    min: rally.kind === "boss" ? 2 : 2, max: rally.kind === "boss" ? 2 : 4,
                                    ...(rally.kind === "boss" ? { boss_name: D.encounters[rally.id].boss_name } : {}), ...(closed ? { closed: true } : {}) });
    function startRally(e) {
      rally = { id: e.encounter_id, kind: e.kind, by: p.user, ready: [p.user] };
      p.cur = { id: e.encounter_id, rally: true };
      later(10, () => out("EXP_RALLY", rallyPub()));
      later(4000, () => {                       // 小華走過來集合
        if (!rally || rally.id !== e.encounter_id) return;
        npcAt = { x: e.x + 1.6, z: e.z + 1.2 };
        rally.ready.push(NPC);
        const kind = rally.kind;
        out("EXP_RALLY", rallyPub(true));
        rally = null;
        if (kind === "boss") startBattle(e); else startJigsaw(e);
      });
      return { rally: rallyPub() };
    }
    function stopNpc() { npcAt = null; }

    function battlePub() {
      const b = battle;
      return { hp: b.hp, hp_max: b.hp_max, round: b.round + 1, max_rounds: 8,
               members: team().map(u => ({ user: u, alive: b.alive.includes(u), answered: u in b.answered })),
               waiting: b.alive.filter(u => !(u in b.answered)), last: b.last, ...(G08 ? { last_damage: b.last_damage || 0 } : {}) };
    }
    function startBattle(e) {
      const d = D.encounters[e.encounter_id];
      battle = { id: e.encounter_id, hp: d.hp * 2, hp_max: d.hp * 2, round: 0, alive: team(), answered: {}, last: [], team: true };
      const q = d.rounds[0];
      p.cur = { id: e.encounter_id, battle, q: q.question, key: q.key };
      out("EXP_ENCOUNTER_UPDATE", { encounter_id: e.encounter_id, busy_by: p.user });
      if (G08) {
        p.cur.q = null; p.cur.offer = { round: 1 };
        g08Arm(p.cur, battle);
        out("EXP_BATTLE", { encounter_id: e.encounter_id, start: true, battle: battlePub(), mode_offer: offerOf(1, null),
                            encounter: { ...e, line: d.line, boss_name: d.boss_name, question: null, battle: battlePub() } });
      } else
      out("EXP_BATTLE", { encounter_id: e.encounter_id, start: true, battle: battlePub(),
                          encounter: { ...e, line: d.line, boss_name: d.boss_name, question: q.question, battle: battlePub() } });
      npcAnswerLater();
    }
    function npcAnswerLater() {
      const b = battle, round = b.round;
      later(4000 + Math.random() * 2000, () => {
        if (battle !== b || b.round !== round || !b.alive.includes(NPC)) return;
        const ok = Math.random() < 0.75;
        b.answered[NPC] = { user: NPC, verdict: ok ? "ok" : "wrong", level: 2, damage: ok ? 1 : 0 };
        if (G08) b.last = [];                                   // G08：exp_ai 一律不逐人公布（SYNC §9.2）
        if (b.alive.every(u => u in b.answered)) resolveBattle();
        else out("EXP_BATTLE", { encounter_id: b.id, battle: battlePub() });
      });
    }
    function teamAnswer(cur, verdict, lv, res) {
      const b = battle;
      b.answered[p.user] = { user: p.user, verdict, level: lv, damage: verdict === "ok" ? (lv === 3 ? 2 : 1) : 0 };
      if (p.hp <= 0) b.alive = b.alive.filter(u => u !== p.user);
      res.battle = battlePub();
      if (b.alive.every(u => u in b.answered)) later(400, resolveBattle);
    }
    function resolveBattle() {
      const b = battle;
      if (!b) return;
      b.last = Object.values(b.answered);
      b.hp = Math.max(0, b.hp - b.last.reduce((a, x) => a + x.damage, 0));
      if (G08) { b.last_damage = b.last.reduce((a, x) => a + x.damage, 0); b.last = []; }
      b.answered = {};
      b.round++;
      const e = encs[b.id], msg = { encounter_id: b.id };
      if (b.hp <= 0) {
        msg.battle = { ...battlePub(), won: true };
        if (e.zone >= 0) msg.gate_opened = W.zones[e.zone].gate;
        p.bosses.add(b.id);
        out("EXP_BATTLE", msg);
        battle = null; stopNpc();
        if (p.cur && p.cur.battle === b) p.cur = null;
        out("EXP_ENCOUNTER_UPDATE", { encounter_id: b.id, busy_by: null });
        out("EXP_ENCOUNTER_UPDATE", { encounter_id: b.id, completed: true });
        if (b.id === "summit-boss") clear();
        pushState();
        return;
      }
      if (b.round >= 8 || !b.alive.length) {
        out("EXP_BATTLE", { ...msg, battle: { ...battlePub(), retreat: true } });
        battle = null; stopNpc();
        if (p.cur && p.cur.battle === b) p.cur = null;
        out("EXP_ENCOUNTER_UPDATE", { encounter_id: b.id, busy_by: null });
        return;
      }
      if (G08 && p.cur && p.cur.battle === b) {
        msg.battle = battlePub();
        g08Next(p.cur, msg);
        if (msg.battle.retreat) {
          stopNpc(); p.cur = null;
          out("EXP_BATTLE", msg);
          out("EXP_ENCOUNTER_UPDATE", { encounter_id: b.id, busy_by: null });
          return;
        }
        out("EXP_BATTLE", msg);
        npcAnswerLater();
        return;
      }
      if (p.cur && p.cur.battle === b) {
        const r = D.encounters[b.id].rounds[b.round % 8];
        p.cur.q = r.question; p.cur.key = r.key; p.cur.hint = false;
        msg.next_question = r.question;
      }
      out("EXP_BATTLE", { ...msg, battle: battlePub() });
      npcAnswerLater();
    }

    function jigView(u = p.user) {
      const placed = new Set(jig.slots.filter(Boolean));
      return { encounter_id: jig.id, prompt: "每個人只看得到自己手上的石塊。一起把石塊放進空位，排出正確的因果順序（從原因到結果）。",
               members: team(), slots: jig.slots.map(id => id && { ...jig.cards[id] }),
               hand: Object.values(jig.cards).filter(c => c.owner === u && !placed.has(c.card_id)).map(c => ({ card_id: c.card_id, text: c.text })),
               agreed: Object.keys(jig.agreed).sort(), full: jig.slots.every(Boolean) };
    }
    function startJigsaw(e) {
      const d = D.encounters[e.encounter_id], a = d.attempts[(p.attempts[e.encounter_id] || 0) % d.attempts.length];
      const cards = {};
      a.question.cards.forEach((c, i) => { cards[c.card_id] = { card_id: c.card_id, text: c.text, owner: team()[i % 2] }; });
      jig = { id: e.encounter_id, cards, slots: a.question.cards.map(() => null), agreed: {}, key: a.key, q: a.question };
      p.cur = { id: e.encounter_id, jigsaw: jig, q: a.question, key: a.key };
      out("EXP_ENCOUNTER_UPDATE", { encounter_id: e.encounter_id, busy_by: p.user });
      out("EXP_JIGSAW", { ...jigView(), start: true });
      npcJigsaw();
    }
    function npcJigsaw() {                      // 小華：每隔一下把一塊自己的石塊放到正確位置；放滿就同意
      const j = jig;
      later(1600, () => {
        if (jig !== j) return;
        const mine = j.key.order.map((id, i) => [id, i]).filter(([id, i]) => j.cards[id].owner === NPC && j.slots[i] !== id && !j.slots[i] && !j.slots.includes(id));
        if (mine.length) { j.slots[mine[0][1]] = mine[0][0]; j.agreed = {}; out("EXP_JIGSAW", jigView()); }
        else if (j.slots.every(Boolean) && !j.agreed[NPC]) {
          j.agreed[NPC] = 2;
          if (j.key.order.some((id, i) => j.slots[i] !== id)) out("EXP_CHAT", { user: NPC, text: "順序好像怪怪的？不過我先同意囉。" });
          if (finishJigsaw()) return;
          out("EXP_JIGSAW", jigView());
        }
        npcJigsaw();
      });
    }
    function finishJigsaw() {
      const j = jig;
      if (!(p.user in j.agreed) || !(NPC in j.agreed)) return null;
      const cur = p.cur;
      cur.level = j.agreed[p.user]; cur.charm = false;
      cur.text = readable(j.q, j.slots);
      const [v, detail] = grade(j.q, j.key, j.slots);
      const view = jigView();
      jig = null; stopNpc();
      const res = apply(cur, v, detail);
      if (NPC in j.agreed) sharedAdd(v === "ok" ? 2 : 0);
      return { ...view, result: res };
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
                                          feedback: feedback(), recap: recap() }));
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

    // ---------------------------------------------------------------- 日影盤（假）：SPEC-PACK §1.2 範例活動，判準只為預覽
    const LAB_ITEM = {
      item_id: "sa-p2-flagpole", prompt: "我想在正午把箱子放進旗桿的影子裡。地上的圈是早晨影子的長度。正午時，影子的尖端會在哪裡？",
      parameters: { poles: [{ pole_id: "std", label: "旗桿", height: 1, show_from: "predict" }],
        angles: [15, 30, 45, 60, 75].map(d => ({ angle_id: "a" + d, deg: d })), subject_pole: "std", morning: "a30", noon: "a60",
        path: ["a15", "a30", "a45", "a60"], on_tolerance: 0.05 },
      predict_choices: [{ choice_id: "inside", text: "晨線內" }, { choice_id: "on", text: "剛好在晨線上" }, { choice_id: "outside", text: "晨線外" }],
      evidence: { item_id: "sa-p2-ev", prompt: "挑兩次可以公平比較的觀察，再排出「原因 → 結果」。", observation_ids: ["std@a30", "std@a60", "tall@a30", "tall@a60"],
        cards: [{ card_id: "c_sun_higher", text: "太陽比較高" }, { card_id: "c_shadow_shorter", text: "影子比較短" }, { card_id: "c_pole_taller", text: "桿子比較高" }, { card_id: "c_shadow_longer", text: "影子比較長" }] },
    };
    const LAB_VARIANT = { item_id: "sa-p2-bamboo", prompt: "曬穀場的同一根竹竿，同一天量了三次影長：0.9 公尺、1.6 公尺、2.4 公尺。哪一次最接近正午？",
      choices: [{ choice_id: "b_09", text: "0.9 公尺那次" }, { choice_id: "b_16", text: "1.6 公尺那次" }, { choice_id: "b_24", text: "2.4 公尺那次" }] };
    const LAB_PROBE = { item_id: "sa-p2-probe-mast", prompt: "港口的船桅在早上的影子很長。正午時，同一根船桅的影子會？",
      choices: [{ choice_id: "m_a", text: "變短" }, { choice_id: "m_b", text: "變長" }, { choice_id: "m_c", text: "一樣長" }] };
    const shadowLen = (h, a) => Math.round(h / Math.tan(+a.slice(1) * Math.PI / 180) * 100) / 100;
    function labPub() {
      const L = labRun, revealed = L.phase === "revealed";
      const poles = revealed ? [["std", 1], ["tall", 2]] : [["std", 1]];
      return { lab_id: L.lab_id, encounter_id: L.encounter_id, path: L.path, phase: L.phase,
        members: [{ user: p.user, status: revealed ? "working" : L.status, online: true }],
        controls: { sun: { holder: L.holder, value_id: L.value, rev: L.rev, idle_ms: L.holder ? 0 : null, noon_any: false } },
        start: L.phase === "forming" ? null : undefined,
        shadows: L.phase === "predict" ? [{ pole_id: "std", length: shadowLen(1, "a30") }] : poles.map(([id, h]) => ({ pole_id: id, length: shadowLen(h, L.value) })),
        observations: revealed ? ["std@a30", "std@a60", "tall@a30", "tall@a60"].map(o => ({ obs_id: o, length: shadowLen(o.startsWith("tall") ? 2 : 1, o.split("@")[1]) })) : undefined };
    }
    function labPriv() {
      const L = labRun;
      let item = L.stage === "variant" ? LAB_VARIANT : JSON.parse(JSON.stringify(LAB_ITEM));
      if (L.phase === "revealed" && item.parameters) item.parameters.poles.push({ pole_id: "tall", label: "高桿", height: 2, show_from: "revealed" });
      if (["idle", "done"].includes(L.stage) && L.phase === "forming") item = null;
      const out = { lab_id: L.lab_id, attempt_id: "mock-t1", stage: L.stage, item, locked: L.locked, result: L.result, assist: L.assist, variant_left: L.variantLeft, guide: null };
      if (L.probe && !L.probeOutcome) out.probe = LAB_PROBE;           // Server private_of 的位置
      return out;
    }
    function labOut() { out("EXP_SCENE", { effects: [], labs: labRun && labRun.phase !== "closed" ? [{ lab_id: labRun.lab_id, encounter_id: labRun.encounter_id, path: labRun.path, members: [p.user], joinable: labRun.phase === "forming" }] : [] }); }
    function labState() { out("EXP_STATE", { ...state(), private: labRun ? { ...labPriv(), ...(landGoal ? { landing_goal: landGoal } : {}) } : (landGoal ? { landing_goal: landGoal } : null) }); }
    const labReply = () => { labState(); return { lab: labPub(), private: labPriv() }; };
    const LAB = {
      start() { const L = labRun; if (L.phase !== "forming") return "現在還不能做這件事。"; L.phase = "predict"; L.stage = "predicting"; L.status = "predicting"; labOut(); return labReply(); },
      predict(pl) {
        const L = labRun;
        if (L.probe && !L.probeOutcome && ["done", "retry_later"].includes(L.stage)) {      // 探針：立即判定、不計分
          if ("use_charm" in pl) return "內容格式不正確，請檢查後再送出。";
          L.probeOutcome = "answered";
          const ok = pl.choice_id === "m_a";
          return { ...labReply(), result: { probe: { verdict: ok ? "ok" : "wrong", correction: "太陽越高，影子越短；正午太陽最高。", source: "課本 第 2 章" } } };
        } if (L.stage !== "predicting") return "這一步你已經送出過了。";
        L.locked = { choice_id: pl.choice_id, level: pl.level, use_charm: !!pl.use_charm };
        L.stage = "locked"; L.status = "locked"; L.phase = "operate"; L.holder = p.user; L.value = "a30"; L.rev = 0;
        return labReply();
      },
      move(pl) {
        const L = labRun; if (L.phase !== "operate") return "現在還不能做這件事。";
        if (pl.rev !== L.rev) return { __err: { code: "STALE_REVISION", control_id: "sun", rev: L.rev } };
        L.value = pl.value_id; L.rev++;
        if (L.value === "a60") {
          const ok = L.locked.choice_id === "inside", lv = L.locked.level;
          const lights = ok ? LIGHTS_OK[lv] : -LIGHTS_WRONG[lv], hp = ok ? 0 : HP_LOSS[lv];
          p.lights = Math.max(0, p.lights + lights); p.hp = Math.max(0, p.hp - hp);
          L.phase = "revealed"; L.holder = null; L.stage = "evidence"; L.first = ok ? "ok" : "wrong";
          L.result = { verdict: L.first, lights, hp_loss: hp, line: { template_id: ok ? "reveal_ok" : "reveal_wrong", text: ok ? "跟你想的一樣，影子縮進晨線裡了。" : "咦，影子縮進晨線裡了。太陽變高了呢。" } };
        }
        return labReply();
      },
      yield() { labRun.holder = null; labRun.rev++; return labReply(); },
      take(pl) { if (pl.rev !== labRun.rev) return { __err: { code: "STALE_REVISION", control_id: "sun", rev: labRun.rev } }; labRun.holder = p.user; labRun.rev++; return labReply(); },
      evidence(pl) {
        const L = labRun, ids = pl.choice_ids || [];
        const fair = [["std@a30", "std@a60"], ["tall@a30", "tall@a60"]].some(f => f.every(x => ids.slice(0, 2).includes(x)));
        const seq = ids[2] === "c_sun_higher" && ids[3] === "c_shadow_shorter";
        if (fair && seq) {
          L.stage = L.first === "ok" ? "done" : "variant";
          L.result = { verdict: "ok", line: { template_id: "ev_ok", text: "同一根桿子、太陽變高，影子就變短。" } };
          if (L.stage === "done") { p.done.add(L.encounter_id); p.items.hint++; pushState(); }
          return labReply();
        }
        L.evTries = (L.evTries || 0) + 1;
        L.result = { verdict: fair ? "partial" : "wrong", line: fair ? { template_id: "ev_sequence", text: "先改變的是太陽，還是影子？" } : { template_id: "ev_confounded", text: "兩次量的是同一根桿子嗎？" } };
        if (L.evTries >= 2) { L.assist = [...L.assist, "evidence_shown"]; L.result.demo = { choice_ids: ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"], line: { template_id: "ev_ok", text: "同一根桿子、太陽變高，影子就變短。" } }; }
        return labReply();
      },
      transfer(pl) {
        const L = labRun, ok = (pl.choice_ids || [])[0] === "b_09";
        L.stage = ok ? "done" : "retry_later"; if (!ok) L.variantLeft--;
        L.result = ok ? { verdict: "ok", line: { template_id: "variant_ok", text: "換成竹竿你也看得出來！" } }
          : { verdict: "wrong", correction: "同一根竹竿，影子越短表示太陽越高，越接近正午。", source: "課本 第 2 章", line: { template_id: "variant_wrong", text: "沒關係，下一座島再試一次。" } };
        if (ok) { p.done.add(L.encounter_id); pushState(); }
        return labReply();
      },
      observe() { return "現在還不能做這件事。"; },
      join() { return "有人正在進行這個事件，或你已經在另一個事件裡。"; },
      leave() {
        if (labRun.probe && !labRun.probeOutcome) labRun.probeOutcome = "skipped";      // 離開即略過
        const keep = ["evidence", "variant", "retry_later", "locked"].includes(labRun.stage) && !labRun.probe;
        p.cur = null; labRun.phase = "closed";
        labOut();
        const res = { lab: labPub(), private: labPriv() };
        if (!keep) labRun = null; else labRun.held = true;
        return res;
      },
    };

    const handlers = {
      EXP_LAB(pl) {
        if (!labRun || pl.lab_id !== labRun.lab_id) return "現在還不能做這件事。";
        const r = LAB[pl.action] ? LAB[pl.action](pl) : "現在還不能做這件事。";
        return r;
      },
      EXP_RALLY_SKIP() { return {}; },
      // W5-4（房內 EXP_PORT_CHECK）：登島目標是學徒檢查時才有；&tc=none → teach_check null（目標不變）
      EXP_PORT_CHECK(pl) {
        if (!landGoal || landGoal.kind !== "teach_check") return "現在還不能做這件事。";
        if (!teachCheck) { let none = false; try { none = new URLSearchParams(location.search).get("tc") === "none"; } catch (e) { /* 沒有網址 */ }
          teachCheck = APP.createMockTeachCheck({ none }); }
        const v = teachCheck.step(pl);
        return typeof v === "string" ? v : { teach_check: v };
      },
      // W4 P1-A（protocol §3 EXP_GUIDE、EXP_IDLE）：學徒模式與求助示範；閒置指路每區一次
      EXP_GUIDE(pl) {
        const LINES = { follow: "我跟著你，需要時按求助。", hidden: "我先躲起來，有需要再叫我。", muted: null,
                        help: "看我示範一次：先挑能公平比較的兩次觀察。" };
        if (pl.action !== "help") guideMode = pl.action;
        const text = LINES[pl.action];
        return { guide: { turn_id: ++guideTurn, mode: guideMode, memory: [],
          line: text ? { intent_id: pl.action, template_id: "mock_" + pl.action, text, source: "template" } : null } };
      },
      EXP_IDLE() {
        const zone = Math.max(0, W.zones.findIndex(z => p.z <= z.south && p.z >= z.north));
        if (idleZones.has(zone)) return { landmark: null };
        idleZones.add(zone);
        return { landmark: { landmark_id: "lm_z" + zone, zone } };
      },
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
        p.talk = null;
        if (p.cur) return p.cur.id === e.encounter_id ? null : "有人正在進行這個事件，或你已經在另一個事件裡。";
        const fr = frontier();
        if (e.zone === -1 ? fr < W.zones.length : e.zone > fr) return "這裡還沒開放：先完成這一區的事件，或打倒前一區的關主。";
        if (Math.hypot(p.x - e.x, p.z - e.z) > 3.5) return "離得太遠了，再走近一點。";
        if (pl.path === "solo_lab" && e.encounter_id === LAB_VILLAGER && labTextOk && !probeSeen && !p.cur) {   // 探針文字版入口
          probeSeen = true;
          labRun = { lab_id: "S2", encounter_id: e.encounter_id, path: "solo_lab", phase: "revealed", stage: "done", status: "working",
                     holder: null, value: "a60", rev: 0, locked: null, result: null, assist: [], variantLeft: 2, probe: true };
          p.cur = { id: e.encounter_id, lab: true };
          labOut();
          return labReply();
        }
        if (pl.path && e.encounter_id === LAB_VILLAGER) {        // SPEC-EXP-LAB P01、L01、P23
          if (labRun && labRun.held) { labRun.held = false; labRun.phase = labRun.stage === "locked" ? "operate" : "revealed"; labRun.path = "solo_lab"; }
          else labRun = { lab_id: "S1", encounter_id: e.encounter_id, path: pl.path, phase: pl.path === "solo_lab" ? "predict" : "forming",
                          stage: pl.path === "solo_lab" ? "predicting" : "idle", status: pl.path === "solo_lab" ? "predicting" : "joined",
                          holder: null, value: "a30", rev: 0, locked: null, result: null, assist: [], variantLeft: 2 };
          p.cur = { id: e.encounter_id, lab: true };
          labOut();
          return labReply();
        }
        if (p.done.has(e.encounter_id) || p.bosses.has(e.encounter_id)) return "這一步你已經送出過了。";
        if (!solo && e.kind === "boss") {
          if (e.zone >= 0 && !state().boss_ready[e.zone]) return "這裡還沒開放：先完成這一區的事件，或打倒前一區的關主。";
          return startRally(e);
        }
        if (!solo && e.kind === "cliff") return startRally(e);
        const d = D.encounters[e.encounter_id];
        const pub = { ...e, line: d.line, question: null };
        const cur = { id: e.encounter_id };
        if (e.kind === "boss") {
          if (e.zone >= 0 && !state().boss_ready[e.zone]) return "這裡還沒開放：先完成這一區的事件，或打倒前一區的關主。";
          cur.battle = { hp: d.hp, hp_max: d.hp, round: 0 };
          cur.q = d.rounds[0].question; cur.key = d.rounds[0].key;
          pub.boss_name = d.boss_name;
          pub.battle = { hp: d.hp, hp_max: d.hp, round: 1, max_rounds: 8 };
          if (G08) {                                             // 單人不限時（left_s null）
            cur.q = null; cur.offer = { round: 1 };
            p.cur = cur;
            out("EXP_ENCOUNTER_UPDATE", { encounter_id: e.encounter_id, busy_by: p.user });
            return { encounter: pub, mode_offer: offerOf(1, null) };
          }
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
      EXP_BOSS_MODE(pl) {
        const cur = p.cur;
        if (!G08 || !cur || cur.id !== pl.encounter_id || !cur.offer || cur.offer.round !== pl.round) return { __err: { code: "WRONG_STEP" } };
        return g08Pick(cur, pl.mode, cur.battle && cur.battle.team ? battle : null);
      },
      EXP_ANSWER(pl) {
        const cur = p.cur;
        if (!cur || cur.id !== pl.encounter_id) return "現在還不能做這件事。";
        if (!cur.q) return "現在還不能做這件事。";
        cur.level = pl.level; cur.charm = pl.use_charm;
        if (cur.q.type === "talk") {
          cur.text = String(pl.answer);
          // 假伺服器：用字數粗估。judge=manual 模擬沒有 AI（自動比對），否則模擬 AI 判定
          const v = cur.text.length >= 14 ? "ok" : cur.text.length >= 6 ? "partial" : "wrong";
          if (cur.id === LAB_VILLAGER && v === "ok") labTextOk = true;
          if (judge === "manual") {
            const feedback = { ok: "講到重點了。", partial: "講到一部分，還少了關鍵的地方。", wrong: "說得太少了，村民還聽不懂。" }[v];
            return { result: apply(cur, v, { judge: "auto", feedback }) };
          }
          later(1400, () => {
            if (p.cur !== cur) return;
            const res = apply(cur, v, { judge: "ai" });
            if (cur.id === LAB_VILLAGER) res.probe_available = v === "ok" && !probeSeen;     // SPEC-PROTO（W2 補）
            out("EXP_RESULT", res);
          });
          return { pending: "ai" };
        }
        cur.text = readable(cur.q, pl.answer);
        const [v, detail] = grade(cur.q, cur.key, pl.answer);
        const reveal = cur.q.mode === "compose" ? composeReveal(cur.key, pl.answer) : null;
        const result = apply(cur, v, detail);
        if (reveal) result.compose_reveal = reveal;
        return { result };
      },
      EXP_TALK(pl) {
        const t = p.talk;
        if (!t || t.encounter_id !== pl.encounter_id || t.stage !== pl.stage) return "現在還不能做這件事。";
        if (pl.skip) {                                               // 判定中也可以先離開（uxredesign R3）
          p.talk = null; pushState();                                // 迷霧追問：略過、離開即結束（菁英的第 2 則只在答完後）
          // I-12：追問略過也回更正與出處（SPEC-EXP-AI §3.1）
          return t.stage === "followup" ? { talk_result: { encounter_id: t.encounter_id, stage: t.stage, point_name: t.point_name,
            correction: { correction: t.correction || "", source: t.source || "" } } } : {};
        }
        if (pl.choice_id != null) {                                    // I-12：選擇題追問，立即判定
          const ch = ((t.followup && t.followup.choices) || []).find(c => c.choice_id === pl.choice_id);
          if (!ch || t.stage !== "followup") return "這個答案不在選項裡。";
          const res = talkFinish(t, ch.text, pl.choice_id === t.answer ? "ok" : "wrong", { judge: "auto", feedback: pl.choice_id === t.answer ? "講到重點了。" : "再想想看。" });
          res.correction = { correction: res.correction || "", source: res.source || "" };
          return { talk_result: res };
        }
        if (t.awaiting) return "這一步你已經送出過了。";
        const text = String(pl.text || "").trim();
        const v = text.length >= 14 ? "ok" : text.length >= 6 ? "partial" : "wrong";
        if (judge === "manual") {
          const feedback = { ok: "講到重點了。", partial: "講到一部分，還少了關鍵的地方。", wrong: "說得太少了，村民還聽不懂。" }[v];
          return { talk_result: talkFinish(t, text, v, { judge: "auto", feedback }) };
        }
        t.awaiting = true;
        later(1200, () => { if (p.talk === t) out("EXP_TALK", talkFinish(t, text, v, { judge: "ai" })); });
        return { pending: "ai" };
      },
      EXP_LEAVE_ENCOUNTER() {
        p.talk = null;
        if (rally) { out("EXP_RALLY", rallyPub(true)); rally = null; }
        if (battle) { out("EXP_ENCOUNTER_UPDATE", { encounter_id: battle.id, busy_by: null }); battle = null; }
        if (jig) { jig = null; }
        stopNpc();
        release();
        return {};
      },
      EXP_RALLY_START() { return "現在還不能做這件事。"; },
      EXP_JIGSAW_PLACE(pl) {
        const j = jig, c = j && j.cards[pl.card_id];
        if (!c || c.owner !== p.user) return "內容格式不正確，請檢查後再送出。";
        const old = j.slots.indexOf(pl.card_id);
        if (pl.slot < 0) { if (old >= 0) j.slots[old] = null; }
        else if (j.slots[pl.slot] !== pl.card_id) {
          const t = j.slots[pl.slot];
          if (t && j.cards[t].owner !== p.user) return "有人正在進行這個事件，或你已經在另一個事件裡。";
          if (old >= 0) j.slots[old] = t;
          j.slots[pl.slot] = pl.card_id;
        }
        j.agreed = {};
        return { jigsaw: jigView() };
      },
      EXP_JIGSAW_AGREE(pl) {
        if (!jig || !jig.slots.every(Boolean)) return "現在還不能做這件事。";
        jig.agreed[p.user] = pl.level;
        const done = finishJigsaw();
        return { jigsaw: done || jigView() };
      },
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
                 feedback: feedback(), recap: recap() };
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
              items: { hint: 1, charm: 1, map: 1, honey: 1 }, done: new Set(), bosses: new Set(), attempts: {}, zoneLights: {}, talkBonus: new Set(),
              mistakes: [], log: [], chests: 0, cleared: false, cur: null };
        if (opts.preset === "boss") { W.encounters.filter(e => e.zone === 0 && e.kind !== "boss" && e.kind !== "scholar").slice(0, 3).forEach(e => p.done.add(e.encounter_id)); }
        if (opts.preset === "summit") W.zones.forEach(z => p.bosses.add(`z${z.index}-boss`));
        if (opts.preset === "shared") shared.total = SHARED_GOALS[0] - 3;
        let lk = null; try { lk = new URLSearchParams(location.search).get("landing"); } catch (e) { /* 沒有網址 */ }
        landGoal = makeLanding(lk);
        const npc = { user: "小華", x: 4, z: W.zones[0].south - 6, heading: 0 };
        rally = battle = jig = npcAt = null;
        const Wx = labMode ? { ...W, exp_ai: 1, labs: [], encounters: W.encounters.map(e => e.encounter_id === LAB_VILLAGER ? { ...e, lab: true } : e) } : W;
        out("EXP_WORLD", { ...Wx, me: { user, x: p.x, z: p.z, heading: p.h }, players: solo ? [] : [npc], rallies: [], busy: {}, first_visit: !opts.preset || solo,
                            chat: [{ user: NPC, text: "我先往山頂那邊探探路！" }], shared: sharedPublic() });
        pushState();
        clearInterval(npcTimer);
        if (solo) { pushState(); return; }
        let t = 0, ticks = 0;
        npcTimer = setInterval(() => {
          t += 0.3;
          if (++ticks % 24 === 0) sharedAdd(2);      // 假玩家小華大約每 7 秒答對一題，全島燈火 +2
          if (npcAt) out("EXP_PLAYERS", { user: npc.user, x: npcAt.x, z: npcAt.z, heading: Math.PI });
          else out("EXP_PLAYERS", { user: npc.user, x: npc.x + Math.cos(t * 0.4) * 5, z: npc.z + Math.sin(t * 0.4) * 3, heading: -t * 0.4 });
        }, 300);
      },
      send(action, json) {
        const pl = typeof json === "string" ? JSON.parse(json || "{}") : json;
        const r = handlers[action](pl);
        if (r && r.__err) { later(120, () => emit({ kind: "reply", action, ok: false, payload: r.__err, request: pl })); return ""; }
        if (typeof r === "string") { reply(action, { code: "ERROR" }, false); emit({ kind: "toast", text: r, level: "error" }); return ""; }
        if (action === "EXP_LAB") { later(120, () => emit({ kind: "reply", action, ok: true, payload: r || {}, request: pl })); return ""; }
        reply(action, r || {});
        return "";
      },
      move(x, z, h) { if (p && !p.cur) { p.x = x; p.z = z; p.h = h; } },
      leave() { clearInterval(npcTimer); p = null; },
    };
  };
})();
