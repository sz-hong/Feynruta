"""探險的題目產生與判定（specs/expedition.md §4、§8、§12）。

每道題分成兩半：
- public：送給 Client 的題目（不含答案）。
- key：留在 Server 的答案與更正。
題目來自主題包；唯一的例外是迷霧怪的段落：有 AI 時，開島時請 AI 依答案卡與迷思卡多產生幾段（generate_fog），
和主題包的段落輪流出。AI 只能改寫答案卡的重點、錯句只能來自迷思卡，結果經 schema 驗證，不合格就只用主題包。
"""
from __future__ import annotations

import random
from typing import Optional, Sequence

from ...packs.schema import Concept, FogSegment, Pack

VERDICTS = ("ok", "partial", "wrong")
BOSS_TYPES = ("talk", "fog", "quiz", "chain", "scenario")

LINES = {
    "villager": "旅人，可以幫我一個忙嗎？我孫子一直問我「{name}」，我卻講不清楚……你能用自己的話解釋給我聽嗎？",
    "monster": "嘿嘿嘿……想過去？先聽我說完這段「真理」，你挑得出毛病，我就讓路！",
    "cliff": "倒塌的石門旁散落著刻了字的石塊。照正確的因果順序疊回去，遺跡就會修好。",
    "flower": "一朵會發光的奇花輕輕搖晃，花瓣上浮現一行字……",
    "chest": "古老的機關刻著一道謎題。答對了，石箱就會打開。",
    "scholar": "我是島上的老學者。之前答錯的題目，再講一次給我聽吧。講對了，我替你恢復體力。",
    "boss": "{boss}擋住了去路：「想通過這裡？先回答我的問題！」",
}


# ---------------------------------------------------------------------- 來源資料

def auto_quiz(c: Concept) -> list[dict]:
    """主題包的 quiz，再加上由重點（對）與迷思（錯）自動產生的是非題。"""
    out = [q.model_dump() for q in c.quiz]
    for p in c.points:
        out.append({"quiz_id": f"auto-{p.point_id}", "prompt": p.content + "。", "choices": ["對", "錯"], "answer": 0,
                    "explain": p.content, "source": p.source})
    for m in c.misconceptions:
        out.append({"quiz_id": f"auto-{m.id}", "prompt": m.wrong + "。", "choices": ["對", "錯"], "answer": 1,
                    "explain": f"{m.correct}。{m.why}", "source": m.source})
    return out


def live_fog(f: FogSegment) -> bool:
    """§1.8：只有已審核的段落可上正式島。`review: pending`（主題包或 AI 段落皆同）一律不出；
    未標 review 的 AI 段落（Server 產生、經 _apply_fog 驗證）照現行輪流出。"""
    return f.review != "pending"


def pack_fog_ids(c: Concept) -> list[str]:
    """迷霧怪與關主可用的主題包段落：恰 1 句錯、且未標 pending。"""
    return [f.fog_id for f in c.fog if sum(s.is_error for s in f.sentences) == 1 and live_fog(f)]


def chain_steps(c: Concept) -> list[str]:
    """遺跡（因果鏈）的步驟：優先用 causal_steps；否則把 chain 的配對串成最長路徑（至少 3 步）。"""
    if c.causal_steps:
        return list(c.causal_steps[0])
    nxt: dict[str, list[str]] = {}
    for a, b in c.chain:
        nxt.setdefault(a, []).append(b)

    def longest(node: str, seen: tuple) -> list[str]:
        best = [node]
        for b in nxt.get(node, []):
            if b not in seen:
                cand = [node] + longest(b, seen + (b,))
                if len(cand) > len(best):
                    best = cand
        return best

    path: list[str] = []
    for a in nxt:
        cand = longest(a, (a,))
        if len(cand) > len(path):
            path = cand
    if len(path) < 3:
        return []
    return [c.point(pid).content for pid in path]


def _closest_point(c: Concept, text: str) -> str:
    """把非重點題（是非、應用、迷霧）對應到最接近的重點，錯題本需要 point_id。"""
    best, score = c.points[0].point_id, -1
    chars = set(text)
    for p in c.points:
        s = len(chars & set(p.content + p.name))
        if s > score:
            best, score = p.point_id, s
    return best


# ---------------------------------------------------------------------- 村民反問（§4.2，v12）

FOLLOWUP_MIN_SHARED = 2          # 迷思和重點至少共用幾組相連的兩個字，才算「對應的迷思」
FOLLOWUP_TEMPLATES = {           # 問題卡的開頭（同互問的「為什麼／如果」）＋重點名稱
    "why": "為什麼「{name}」會是這樣？",
    "whatif": "如果沒有「{name}」，會發生什麼事？",
}


def _bigrams(text: str) -> set[str]:
    t = "".join(ch for ch in text if ch.isalnum())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def closest_misconception(c: Concept, point_id: str):
    """這個重點最相近的一條迷思（和重點名稱＋內容共用最多組相連的兩個字）；不夠接近時回傳 None。"""
    point = c.point(point_id)
    target = _bigrams(point.name + point.content)
    best, score = None, 0
    for m in c.misconceptions:
        s = len(target & _bigrams(m.wrong + m.correct))
        if s > score:
            best, score = m, s
    return best if score >= FOLLOWUP_MIN_SHARED else None


def followup_question(c: Concept, point_id: str) -> tuple[dict, dict]:
    """村民聽完之後的反問（範本產生，不呼叫 AI）：有對應的迷思時「可是……不是嗎？」，
    沒有時用問題卡的「為什麼／如果」＋重點名稱。回傳 (public, key)。"""
    point = c.point(point_id)
    m = closest_misconception(c, point_id)
    base = {"concept_id": c.concept_id, "point_id": point_id, "point_name": point.name}
    if m is not None:
        public = {**base, "card": "misconception", "prompt": f"可是，{m.wrong.rstrip('。！？')}……不是嗎？"}
        key = {**base, "answer_card": {"name": point.name, "content": m.correct}, "wrongs": [m.wrong],
               "original": m.wrong, "correction": f"{m.correct}（{m.why}）" if m.why else m.correct,
               "source": m.source or point.source}
        return public, key
    index = next(i for i, p in enumerate(c.points) if p.point_id == point_id)
    card = ("why", "whatif")[index % 2]
    public = {**base, "card": card, "prompt": FOLLOWUP_TEMPLATES[card].format(name=point.name)}
    key = {**base, "answer_card": {"name": point.name, "content": point.content},
           "wrongs": [x.wrong for x in c.misconceptions], "original": None,
           "correction": point.content, "source": point.source}
    return public, key


# ---------------------------------------------------------------------- 出題

def _interleave(first: list[str], second: list[str]) -> list[str]:
    out: list[str] = []
    for i in range(max(len(first), len(second))):
        out += first[i:i + 1] + second[i:i + 1]
    return out


def _ids(qtype: str, c: Concept, native_id: str) -> dict:
    """關主／遭遇題的 `item_id`、`context_id`（w4-rulings §1.3、learning 6）：只在 key（Server 端）。
    item_id = `{qtype}:{concept_id}:{題目原 ID}`，包內唯一且同一題固定；這些題沒有情境，context_id 為 None。"""
    return {"item_id": f"{qtype}:{c.concept_id}:{native_id}"[:64], "context_id": None}


def make_question(pack: Pack, qtype: str, concept_id: str, ref: dict, attempt: int,
                  rng: random.Random, extra: Optional[dict] = None,
                  ai_fogs: Sequence[FogSegment] = ()) -> tuple[dict, dict]:
    """回傳 (public, key)。attempt 用來在重試時換一題。

    ai_fogs：這座島開島時 AI 產生的迷霧講法（expedition.md §12.1）。和主題包的段落輪流出：
    第一次仍是作者審過的主題包段落，重試時換成 AI 的新段落，玩家不能只背答案。"""
    c = pack.concept(concept_id)
    extra = extra or {}
    if qtype == "talk":
        pid = ref.get("point_id") or c.points[attempt % len(c.points)].point_id
        p = c.point(pid)
        public = {"type": "talk", "concept_id": c.concept_id, "point_id": pid, "point_name": p.name,
                  "prompt": f"用 1–2 句、自己的話解釋「{p.name}」。"}
        if extra.get("original"):
            public["original"] = extra["original"]
            public["prompt"] = f"重講一次：「{p.name}」。"
        key = {"open": True, "concept_id": c.concept_id, "point_id": pid,
               "answer_card": {"name": p.name, "content": p.content, "source": p.source}, "hint": p.hint,
               "correction": p.content, "source": p.source, **_ids("talk", c, pid)}
        return public, key
    if qtype == "fog":
        live_ai = [f for f in ai_fogs if live_fog(f)]
        pool = {f.fog_id: f for f in c.fog if live_fog(f)}
        pool.update({f.fog_id: f for f in live_ai})
        base = [i for i in (ref.get("fog_ids") or pack_fog_ids(c)) if i in pool]
        ids = _interleave(base, [f.fog_id for f in live_ai])
        if not ids:
            raise ValueError(f"concept {c.concept_id}: no approved fog segment")
        fog = pool[ids[attempt % len(ids)]]
        err = next(s for s in fog.sentences if s.is_error)
        m = next((m for m in c.misconceptions if m.id == err.misconception), None)
        correction = f"{m.correct}。{m.why}" if m else (fog.reason_choices[fog.correct_choice] if fog.reason_choices else "")
        public = {"type": "fog", "concept_id": c.concept_id,
                  "sentences": [{"sentence_id": s.id, "text": s.text} for s in fog.sentences],
                  "reason_choices": list(fog.reason_choices),
                  "origin": fog.origin}                # SPEC-AI §1.1 第 1 條（P0）：Client 顯示「AI 練習段落」
        key = {"error_id": err.id, "correct_choice": fog.correct_choice, "has_reasons": bool(fog.reason_choices),
               "concept_id": c.concept_id, "point_id": _closest_point(c, correction), "correction": correction,
               "wrong_text": err.text, "source": m.source if m else "",
               "origin": fog.origin,                # SPEC-AI §1.1 第 1 條；key 只留在 Server
               **_ids("fog", c, fog.fog_id)}
        return public, key
    if qtype == "chain":
        steps = chain_steps(c)
        ids = [f"c{i}" for i in range(len(steps))]
        cards = [{"card_id": i, "text": t} for i, t in zip(ids, steps)]
        shuffled = cards[:]
        while len(shuffled) > 1 and [x["card_id"] for x in shuffled] == ids:
            rng.shuffle(shuffled)
        public = {"type": "chain", "concept_id": c.concept_id, "cards": shuffled,
                  "prompt": "把石塊照正確的因果順序排好（從原因到結果）。"}
        key = {"order": ids, "concept_id": c.concept_id, "point_id": _closest_point(c, "".join(steps)),
               "correction": " → ".join(steps), "source": c.points[0].source, **_ids("chain", c, "steps")}
        return public, key
    if qtype in ("quiz", "scenario"):
        if qtype == "quiz":
            pool = auto_quiz(c)
            ids = ref.get("quiz_ids") or [q["quiz_id"] for q in pool]
            by_id = {q["quiz_id"]: q for q in pool}
            item = by_id[ids[attempt % len(ids)]]
        else:
            pool = [s.model_dump() for s in c.scenarios] or auto_quiz(c)
            ids = ref.get("scenario_ids") or [q.get("scenario_id") or q.get("quiz_id") for q in pool]
            by_id = {(q.get("scenario_id") or q.get("quiz_id")): q for q in pool}
            item = by_id[ids[attempt % len(ids)]]
        public = {"type": qtype, "concept_id": c.concept_id, "prompt": item["prompt"], "choices": list(item["choices"])}
        key = {"answer": item["answer"], "concept_id": c.concept_id,
               "point_id": _closest_point(c, item["prompt"] + item.get("explain", "")),
               "correction": item.get("explain") or item["choices"][item["answer"]], "source": item.get("source", ""),
               "wrong_text": item["prompt"],
               **_ids(qtype, c, item.get("scenario_id") or item.get("quiz_id"))}
        return public, key
    raise ValueError(f"unknown question type: {qtype}")


def _excluded_ids(pack: Pack, cid: str, qtype: str, exclude: Optional[dict]) -> Optional[list[str]]:
    """擴充房的洩答排除（specs/content-pack.md §1.9.2）：這座島排除後該概念該題型還能出的題號；
    該概念沒有排除時回傳 None（照現行出題，不改亂數用量）。"""
    ex = (exclude or {}).get(cid)
    if not ex:
        return None
    c = pack.concept(cid)
    if qtype == "fog":
        return [f for f in pack_fog_ids(c) if f not in ex["fog_ids"]]
    if qtype == "quiz":
        return [q["quiz_id"] for q in auto_quiz(c) if q["quiz_id"] not in ex["quiz_ids"]]
    if qtype == "scenario":
        return [s.scenario_id for s in c.scenarios if s.scenario_id not in ex["scenario_ids"]]
    return None


def boss_round_type(pack: Pack, concept_ids: list[str], round_no: int, last_type: Optional[str],
                    rng: random.Random, exclude: Optional[dict] = None) -> tuple[str, str]:
    """關主戰這一回合的（概念、題型）：題型輪流（不連續兩題同類型），概念從 concept_ids 輪流。
    exclude：World.excluded（擴充房的洩答排除）；排除後沒有題目的題型不抽。"""
    cid = concept_ids[round_no % len(concept_ids)]
    c = pack.concept(cid)
    types = [t for t in BOSS_TYPES if t != last_type]
    if not chain_steps(c):
        types = [t for t in types if t != "chain"]
    if not c.scenarios:
        types = [t for t in types if t != "scenario"]
    if not pack_fog_ids(c):                    # §1.8：沒有已審核的段落就不抽迷霧題
        types = [t for t in types if t != "fog"]
    types = [t for t in types if _excluded_ids(pack, cid, t, exclude) != []]
    return cid, types[(round_no + rng.randrange(len(types))) % len(types)]


def boss_round_question(pack: Pack, cid: str, qtype: str, round_no: int, rng: random.Random,
                        offset: int = 0, ai_fogs: Sequence[FogSegment] = (),
                        exclude: Optional[dict] = None) -> tuple[dict, dict]:
    """關主戰的一題；合作戰同一回合每個人用同一種題型，offset 讓每個人拿到不同題目。
    exclude：World.excluded；有排除時只從排除後的題號輪流。"""
    c = pack.concept(cid)
    ref: dict = {}
    if qtype == "talk":
        ref = {"point_id": c.points[(round_no + offset + rng.randrange(len(c.points))) % len(c.points)].point_id}
    ids = _excluded_ids(pack, cid, qtype, exclude)
    if ids:
        ref = {{"fog": "fog_ids", "quiz": "quiz_ids", "scenario": "scenario_ids"}[qtype]: ids}
    return make_question(pack, qtype, cid, ref, round_no + offset + rng.randrange(7), rng, ai_fogs=ai_fogs)


def boss_question(pack: Pack, concept_ids: list[str], round_no: int, last_type: Optional[str],
                  rng: random.Random) -> tuple[str, dict, dict]:
    """關主戰（單人）的一題。"""
    cid, qtype = boss_round_type(pack, concept_ids, round_no, last_type, rng)
    public, key = boss_round_question(pack, cid, qtype, round_no, rng)
    return qtype, public, key


# ---------------------------------------------------------------------- 判定（封閉式題型）

def grade(qtype: str, key: dict, answer) -> tuple[str, dict]:
    """封閉式題型由 Server 直接判定，回傳 (verdict, detail)。talk 由 AI 或自評判定，不在這裡。"""
    if qtype == "fog":
        if not isinstance(answer, dict):
            return "wrong", {}
        hit = answer.get("sentence_id") == key["error_id"]
        reason_ok = (not key["has_reasons"]) or answer.get("choice") == key["correct_choice"]
        verdict = "ok" if hit and reason_ok else "partial" if hit else "wrong"
        return verdict, {"error_id": key["error_id"], "correct_choice": key["correct_choice"]}
    if qtype == "chain":
        order = list(answer) if isinstance(answer, list) else []
        right = [i < len(order) and order[i] == cid for i, cid in enumerate(key["order"])]
        n = sum(right)
        verdict = "ok" if n == len(key["order"]) else "partial" if n * 2 >= len(key["order"]) else "wrong"
        return verdict, {"order": key["order"], "correct_positions": right}
    if qtype in ("quiz", "scenario"):
        verdict = "ok" if answer == key["answer"] else "wrong"
        return verdict, {"answer": key["answer"]}
    raise ValueError(qtype)
