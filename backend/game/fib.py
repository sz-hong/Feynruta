"""真假大考驗＝海盜酒館吹牛大會（1–6 人；specs/interfaces.md §7、§10；規則 v8 §5.5、§7.3.1）。設計參考 Fibbage。

每一輪：每人寫一個以假亂真的說法 → 和真正的重點混在一起 → 大家投票找真的 → 公布正確說法與出處。
人數不足時，空位由 AI 船長補上（v11）：AI 船長也吹牛、也押注，但不寫學習紀錄、不拿經驗值。
"""
from __future__ import annotations

import difflib
import random
import re
import time
import unicodedata
from typing import Callable, Optional

from shared.protocol import ErrorCode, ProtocolError, Step, server_message

from ..packs.schema import Pack
from .base import ALL, BaseGame, Outbound, to_user

WHY_MIN_SHARED = 2          # 假說法和迷思至少共用幾組相連的兩個字，才拿那條迷思說明「錯在哪」


def primer_lines(text: str, n: int = 2) -> str:
    """主題包 primer 的前 n 句（v12：吹牛大會開場的入門說明）。"""
    parts = [x for x in re.split(r"(?<=[。！？])", text or "") if x.strip()]
    return "".join(parts[:n]).strip()


def _bigrams(text: str) -> set[str]:
    t = "".join(ch for ch in text if ch.isalnum())
    return {t[i:i + 2] for i in range(len(t) - 1)}

DEFAULT_ROUNDS = 3
SIMILAR = 0.8
ALIKE = 0.6                   # AI 船長的吹牛彼此要差多少（interfaces §10）
BOT_NAMES = ("獨眼傑克", "紅鬍子安妮", "鐵鉤老皮", "鸚鵡莉莉", "醉帆比爾", "海霧阿德")
BOT_TRUTH_RATE = 0.5          # AI 船長押中真話的機率；其餘押在別人的吹牛上（偏向真人寫的）
BLUFF_MAX = 80
BLUFF_EXTRA = 2               # 請 AI 多寫幾句，再挑最像真話的（interfaces §10）
# 把重點改成「似是而非」的說法用的相反詞（specs/interfaces.md §10）。
# 不放「北半球／南半球」「白天／晚上」這類單換一個字可能反而變成真話的組合。
SWAPS = (("越大", "越小"), ("越多", "越少"), ("越高", "越低"), ("越強", "越弱"), ("越快", "越慢"),
         ("越長", "越短"), ("增加", "減少"), ("上升", "下降"), ("升高", "降低"), ("較遠", "較近"),
         ("變長", "變短"), ("變大", "變小"), ("保持不變", "不斷改變"), ("固定", "會改變"), ("相同", "相反"),
         ("吸收", "放出"), ("直射", "斜射"), ("正比", "反比"), ("關係不大", "關係很大"), ("無關", "有關"),
         ("較多", "較少"), ("較高", "較低"), ("較大", "較小"), ("最大", "最小"), ("最長", "最短"),
         ("最多", "最少"), ("夏至", "冬至"), ("夏季", "冬季"), ("夏天", "冬天"), ("永晝", "極夜"))
# 一看就假的字眼與接在前文後面的開頭（迷霧錯句常以「所以」開頭），會讓吹牛露餡
TELLS = ("一定", "永遠", "完全", "絕對", "從來", "從不", "全部", "所有", "每個地方", "都一樣", "不管什麼")
LEADS = ("所以", "因此", "因為", "而且", "但是", "不過", "於是", "那麼", "也就是說", "然而", "可是", "但")
_CLAUSE = re.compile(r"[，；、,;]")
_END = "。．.！!？?"


def _normalize(text: str) -> str:
    """去掉空白、標點與符號（Unicode 類別 Z*、P*、S*）。"""
    return "".join(ch for ch in text if unicodedata.category(ch)[0] not in "ZPS")


def too_close(fake: str, truth: str) -> bool:
    a, b = _normalize(fake), _normalize(truth)
    if not a or not b:
        return a == b
    return a == b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= SIMILAR


def alike(a: str, b: str) -> bool:
    """兩句吹牛意思太像（換句話說、字一樣只是順序不同）：兩位 AI 船長講同一件事，等於告訴大家這兩句都是假的。"""
    x, y = _normalize(a), _normalize(b)
    return too_close(a, b) or sorted(x) == sorted(y) or difflib.SequenceMatcher(None, x, y).ratio() >= ALIKE


def match_style(text: str, truth: str) -> str:
    """讓說法的句尾和真話一樣（有沒有句號），標點不會洩漏哪一句是課本原文。"""
    text = text.strip().strip("「」『』\"'")
    body = text.rstrip(_END)
    return body + truth[-1] if truth and truth[-1] in _END else body


def _clean(text: str, truth: str) -> str:
    text = text.strip()
    for lead in LEADS:
        if text.startswith(lead) and len(text) > len(lead) + 4:
            text = text[len(lead):].lstrip("，, ")
            break
    return match_style(text, truth)[:BLUFF_MAX]


def _swap_all(text: str, a: str, b: str) -> str:
    return text.replace(a, "\0").replace(b, a).replace("\0", b)


def _flip_clause(clause: str) -> str:
    """換一個分句的方向：括號外只換最後一個相反詞（同一分句換兩個會變回真話），括號裡的補充說明跟著一起換。"""
    m = re.search(r"（[^）]*）|\([^)]*\)", clause)
    head, paren, tail = (clause[:m.start()], m.group(), clause[m.end():]) if m else (clause, "", "")
    outside = head + "\0" + tail if m else head
    last = max(((outside.rfind(w), a, b) for a, b in SWAPS for w in (a, b) if w in outside), default=None)
    if last is None:
        return clause
    pos, a, b = last
    word = a if outside.startswith(a, pos) else b
    outside = outside[:pos] + (b if word == a else a) + outside[pos + len(word):]
    if paren:
        for x, y in SWAPS:
            if x in paren or y in paren:
                paren = _swap_all(paren, x, y)
        outside = outside.replace("\0", paren)
    return outside


def _flip_group(clauses: list[str], seps: list[str], idx: list[int]) -> str:
    out = [(_flip_clause(c) if i in idx else c) for i, c in enumerate(clauses)]
    return "".join(c + s for c, s in zip(out, seps + [""]))


def _flips(truth: str) -> list[str]:
    """把重點改錯、但句子本身說得通：
    - 同一句裡對比的兩邊（夏至…冬至…、直射…斜射…）整組對調；
    - 「條件」那一段或「結果」那幾段的相反詞一起換（只換一邊，因果就錯了；兩邊都換會變回真話）。"""
    out = []
    for a, b in SWAPS:
        if a in truth and b in truth:
            out.append(_swap_all(truth, a, b))
    clauses, seps = _CLAUSE.split(truth), _CLAUSE.findall(truth)
    has = [i for i, c in enumerate(clauses) if any(a in c or b in c for a, b in SWAPS)]
    if len(has) >= 2:
        out.append(_flip_group(clauses, seps, has[:1]))
        out.append(_flip_group(clauses, seps, has[1:]))
    elif len(has) == 1:
        out.append(_flip_group(clauses, seps, has))
    m = re.search(r"(\d+(?:\.\d+)?)\s*度", truth) or re.search(r"\d+(?:\.\d+)?", truth)
    if m:
        n = float(m.group(1) if m.lastindex else m.group())
        alt = 90 - n if "度" in m.group() and 0 < n < 90 else n * 2 if n < 10 else n + 10 if n < 60 else n / 2
        span = m.span(1) if m.lastindex else m.span()
        out.append(truth[:span[0]] + f"{alt:g}" + truth[span[1]:])
    return [t for t in out if _normalize(t) != _normalize(truth)]


def _twin(truth: str) -> Optional[str]:
    """一句「只差一點」的說法（傾斜約 66.5 度、夏季正午高度角比冬季小）。和真話很像，
    但只有懂了才分得出來；比起大家都知道是錯的迷思，更能騙到人。每輪最多一句，免得真話被一群雙胞胎圍住。"""
    flips = _flips(truth)
    nums = [f for f in flips if re.sub(r"[\d.]", "", f) == re.sub(r"[\d.]", "", truth)]
    near = [f for f in flips if too_close(f, truth) and not _loosen(f, truth)]
    pick = (nums or near or [None])[0]
    return re.sub(r"（[^）]*）|\([^)]*\)", "", pick) if pick and not nums else pick


def _loosen(text: str, truth: str) -> Optional[str]:
    """改錯的句子如果和真話太像（像雙胞胎，反而讓人一眼認出哪兩句是一對），去掉括號與後面的分句再試。"""
    text = re.sub(r"（[^）]*）|\([^)]*\)", "", text)
    while too_close(text, truth):
        parts = _CLAUSE.split(text)
        if len(parts) < 3:
            return None
        cut = text.rfind(_CLAUSE.findall(text)[-1])
        text = text[:cut]
    return text


def disguise(text: str, truth: str, point) -> float:
    """這句吹牛「像不像真話」：和這個重點的用字越接近、長度越接近、沒有一看就假的字眼，分數越高。"""
    t, ref = set(_normalize(text)), set(_normalize(point.name + point.content))
    topic = len(t & ref) / max(1, len(set(_normalize(truth))))
    fit = 1 - min(1.0, abs(len(text) - len(truth)) / max(1, len(truth)))
    tell = 0.6 if any(w in text for w in TELLS) else 0.0
    return topic + 0.5 * fit - tell


def bluff_pool(concept, point, rng: random.Random) -> list[str]:
    """AI 船長的備用吹牛（沒有 AI 或 AI 失敗時），越像真話的排越前面：
    把重點的因果、方向或數值改錯（再拉開和真話的距離），加上這個概念的常見迷思與迷霧錯句。
    句尾和真話一樣；去掉和真話太像以及彼此重複的。"""
    truth = point.content
    flips = [t for t in (_loosen(f, truth) for f in _flips(truth)) if t]
    twin = _twin(truth)
    others = [m.wrong for m in concept.misconceptions]
    others += [s.text for f in concept.fog for s in f.sentences if s.is_error]
    cands = [(disguise(t, truth, point) + 0.3, rng.random(), _clean(t, truth)) for t in flips]
    cands += [(disguise(c, truth, point), rng.random(), c) for c in (_clean(t, truth) for t in others)]
    cands.sort(key=lambda x: (-round(x[0], 2), x[1]))
    out: list[str] = [_clean(twin, truth)] if twin else []
    for _, _, text in cands:
        if not _normalize(text) or too_close(text, truth) or any(alike(text, o) for o in out):
            continue
        if alike(text, truth) and any(alike(o, truth) for o in out):
            continue                                    # 和真話很像的最多一句
        out.append(text)
    return out


class FibGame(BaseGame):
    mode = "fib"
    ALLOWED = {Step.FIB_WRITE: {"FIB_WRITE"}, Step.FIB_VOTE: {"FIB_VOTE"}}

    def __init__(self, pack: Pack, concept_ids: list[str], teams: dict[str, list[str]], creator: str,
                 rng: Optional[random.Random] = None, grace_sec: float = 60, rounds: int = DEFAULT_ROUNDS,
                 ai_seats: int = 0, team_size: int = 3, clock: Optional[Callable[[], float]] = None) -> None:
        teams = {t: list(teams.get(t, [])) for t in ("A", "B")}
        taken = set(teams["A"] + teams["B"])
        bots = [n for n in BOT_NAMES if n not in taken][:max(0, ai_seats)]
        for name in bots:                               # 空位由 AI 船長補上：先補人少的那張長桌
            side = min(("A", "B"), key=lambda t: (len(teams[t]) >= team_size, len(teams[t])))
            teams[side].append(name)
        super().__init__(teams, creator, rng, grace_sec, "manual")
        self.bots = bots
        self.humans = [u for u in self.members if u not in bots]
        self.xp_items = {u: [] for u in self.humans}
        self.pack = pack
        self.concept_ids = list(concept_ids)
        pool = [(cid, p) for cid in self.concept_ids for p in pack.concept(cid).points]
        self.rng.shuffle(pool)
        self.questions = pool[:rounds]
        self.current = 0
        self.fakes: dict[str, str] = {}                 # 本輪：user -> 假說法
        self.options: list[dict] = []                   # 本輪：{option_id, text, is_truth, authors}
        self.votes: dict[str, str] = {}                 # 本輪：user -> option_id
        self.truth_hits = {u: 0 for u in self.members}
        self.fooled = {u: 0 for u in self.members}
        self._bluff_rid: Optional[str] = None
        self.history: list[dict] = []
        self.notes: dict[str, list[dict]] = {u: [] for u in self.humans}   # 每位真人每一輪的押注結果（概念紀錄）
        # AC-SYNC-06d：每位真人每一輪的作答 (concept_id, point_id, 押中真話, 投票時刻)；只給 lesson_checks
        self.clock = clock or time.monotonic
        self.vote_at: dict[str, float] = {}             # 本輪：user -> 投票時刻
        self.checks: dict[str, list[tuple]] = {u: [] for u in self.humans}
        self.step = Step.FIB_WRITE

    # ------------------------------------------------------------------ helpers

    @property
    def concept_id(self) -> Optional[str]:
        if self.step in (Step.FIB_WRITE, Step.FIB_VOTE) and self.current < len(self.questions):
            return self.questions[self.current][0]
        return None

    def _round_payload(self) -> dict:
        cid, point = self.questions[self.current]
        return {"round": self.current + 1, "total": len(self.questions), "concept_id": cid,
                "point_id": point.point_id, "prompt": f"關於「{point.name}」，哪一個說法是對的？",
                "primer": primer_lines(self.pack.concept(cid).primer)}

    def _why_wrong(self, cid: str, point, text: str) -> str:
        """假說法錯在哪（v12）：對照這個概念最相近的迷思；沒有對應的迷思時給正確說法。"""
        target = _bigrams(text)
        best, score = None, 0
        for m in self.pack.concept(cid).misconceptions:
            s = len(target & _bigrams(m.wrong))
            if s > score:
                best, score = m, s
        if best is not None and score >= WHY_MIN_SHARED:
            return f"{best.correct}（{best.why}）" if best.why else best.correct
        return f"正確說法是：{point.content}"

    def _options_for(self, user: str) -> dict:
        return {"round": self.current + 1,
                "options": [{"option_id": o["option_id"], "text": o["text"], "mine": user in o["authors"]}
                            for o in self.options]}

    # ------------------------------------------------------------------ flow

    def start(self) -> list[Outbound]:
        out = [Outbound(ALL, server_message("GAME_START", {
            "mode": self.mode,
            "concepts": [{"concept_id": cid, "title": self.pack.concept(cid).title,
                          "point_count": len(self.pack.concept(cid).points)} for cid in self.concept_ids],
            "teams": self.teams,
            "bots": self.bots,
        }))]
        if not self.questions:
            return out + self._summary()
        return out + self._enter_write()

    def _enter_write(self) -> list[Outbound]:
        self.step = Step.FIB_WRITE
        self.fakes, self.options, self.votes, self.vote_at = {}, [], {}, {}
        if self.bots:
            self._bots_write()
        return [self._step_msg(), Outbound(ALL, server_message("FIB_ROUND", self._round_payload()))]

    # ------------------------------------------------------------------ AI 船長（v11）

    def _bots_write(self) -> None:
        """先用主題包裡的材料替 AI 船長吹牛；有 AI 時再請 AI 依這個重點重寫（結果在投票前回來才採用）。"""
        cid, point = self.questions[self.current]
        concept = self.pack.concept(cid)
        pool = bluff_pool(concept, point, self.rng)
        if pool:
            best = pool[:len(self.bots) + 1]                # 最像真話的幾句裡挑，每場不完全一樣
            self.rng.shuffle(best)
            pool = best + pool[len(best):]
            for i, bot in enumerate(self.bots):
                self.fakes[bot] = pool[i % len(pool)]
        self._bluff_rid = self._request("fib_bluff", {
            "answer_card": {"concept": concept.title,
                            "points": [{"name": p.name, "content": p.content} for p in concept.points]},
            "point": {"name": point.name, "content": point.content},
            "misconceptions": [{"wrong": m.wrong, "correct": m.correct} for m in concept.misconceptions],
            "count": min(6, len(self.bots) + BLUFF_EXTRA),
        }, {"round": self.current})

    def _apply_ai(self, rid, kind, meta, result):
        if kind != "fib_bluff":
            return None
        if meta.get("round") != self.current or self.step != Step.FIB_WRITE:
            return []                                   # 太晚回來：這一輪已經在押注了，沿用備用吹牛
        point = self.questions[self.current][1]
        truth = point.content
        bluffs: list[str] = []
        for raw in result["bluffs"]:
            text = _clean(str(raw), truth)
            if 1 <= len(text) <= BLUFF_MAX and not too_close(text, truth) and not any(alike(text, b) for b in bluffs):
                bluffs.append(text)
        if not bluffs:
            return None
        rank = {t: disguise(t, truth, point) - 0.05 * i for i, t in enumerate(bluffs)}   # AI 自己排的順序也算一點
        bluffs.sort(key=lambda t: -rank[t])                     # 多寫的幾句裡，挑最像真話的
        for i, bot in enumerate(self.bots):
            self.fakes[bot] = bluffs[i % len(bluffs)]
        return []

    def _fail(self, request_id):
        self._ai_open.pop(request_id, None)             # AI 船長改用備用吹牛，不用告訴玩家
        return []

    def on_ai_retry(self, request_id, attempt):
        return []

    def _bots_vote(self) -> None:
        for bot in self.bots:
            choices = [o for o in self.options if bot not in o["authors"]]
            truth = next(o for o in choices if o["is_truth"])
            fakes = [o for o in choices if not o["is_truth"]]
            if not fakes or self.rng.random() < BOT_TRUTH_RATE:
                pick = truth
            else:
                weights = [3 if any(a in self.humans for a in o["authors"]) else 1 for o in fakes]
                pick = self.rng.choices(fakes, weights)[0]
            self.votes[bot] = pick["option_id"]

    def _on_fib_write(self, user, p) -> tuple[dict, list[Outbound]]:
        if p.round != self.current + 1:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not the current round")
        if user in self.fakes:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        truth = self.questions[self.current][1].content
        text = p.text.strip()
        if too_close(text, truth):
            raise ProtocolError(ErrorCode.TOO_CLOSE, "too close to the real answer")
        self.fakes[user] = text
        return {}, self._maybe_complete()

    def _enter_vote(self) -> list[Outbound]:
        point = self.questions[self.current][1]
        merged: dict[str, list[str]] = {}
        for user, text in self.fakes.items():
            merged.setdefault(match_style(text, point.content), []).append(user)
        options = [{"text": t, "is_truth": False, "authors": a} for t, a in merged.items()]
        options.append({"text": point.content, "is_truth": True, "authors": []})
        self.rng.shuffle(options)
        for i, o in enumerate(options, 1):
            o["option_id"] = f"o{i}"
        self.options = options
        self.step = Step.FIB_VOTE
        self._bots_vote()
        out = [self._step_msg()]
        for user in self.humans:
            out.append(Outbound(to_user(user), server_message("FIB_OPTIONS", self._options_for(user))))
        return out

    def _on_fib_vote(self, user, p) -> tuple[dict, list[Outbound]]:
        if p.round != self.current + 1:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not the current round")
        if user in self.votes:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        option = next((o for o in self.options if o["option_id"] == p.option_id), None)
        if option is None or user in option["authors"]:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown option or your own")
        self.votes[user] = p.option_id
        self.vote_at[user] = self.clock()
        return {}, self._maybe_complete()

    def _maybe_complete(self) -> list[Outbound]:
        if self.finished or self.paused:
            return []
        waiting = self.active_humans()
        if self.step == Step.FIB_WRITE and all(u in self.fakes for u in waiting):
            return self._enter_vote()
        if self.step == Step.FIB_VOTE and all(u in self.votes for u in waiting):
            return self._reveal()
        return []

    def _force_advance(self) -> list[Outbound]:
        if self.finished:
            return []
        if self.step == Step.FIB_WRITE:
            return self._enter_vote()
        if self.step == Step.FIB_VOTE:
            return self._reveal()
        return []

    def _reveal(self) -> list[Outbound]:
        cid, point = self.questions[self.current]
        by_id = {o["option_id"]: o for o in self.options}
        counts = {o["option_id"]: 0 for o in self.options}
        for voter, oid in self.votes.items():
            counts[oid] += 1
            option = by_id[oid]
            if option["is_truth"]:
                self.truth_hits[voter] += 1
                self._xp(voter, "fib_truth", 2)
            else:
                for author in option["authors"]:
                    if author != voter:
                        self.fooled[author] += 1
                        self._xp(author, "fib_fool", 1)
        truth_id = next(o["option_id"] for o in self.options if o["is_truth"])
        # 心理安全（game-rules §5.5）：不公開哪個真人寫了哪一句、誰押了哪一句；只標出 AI 船長吹的
        public = [{"option_id": o["option_id"], "text": o["text"], "is_truth": o["is_truth"],
                   "votes": counts[o["option_id"]], "ai_authors": [a for a in o["authors"] if a in self.bots],
                   "why_wrong": None if o["is_truth"] else self._why_wrong(cid, point, o["text"])}
                  for o in self.options]
        for voter, oid in self.votes.items():          # 概念紀錄（v12）：這一輪有沒有押中航海日誌
            # AC-SYNC-06d：押中真話＝知道這個重點；只有在還有別人的說法可選時才算一筆作答（真話沒有作者）
            if voter in self.humans and any(not o["is_truth"] and voter not in o["authors"] for o in self.options):
                self.checks[voter].append((cid, point.point_id, by_id[oid]["is_truth"],
                                           self.vote_at.get(voter, self.clock())))
            if voter in self.humans:
                self.notes[voter].append({"kind": "fib", "qtype": "fib", "concept_id": cid, "point_id": point.point_id,
                                          "prompt": self._round_payload()["prompt"], "answer": by_id[oid]["text"],
                                          "level": None, "verdict": "ok" if by_id[oid]["is_truth"] else "wrong",
                                          "lights": 0, "hp_loss": 0, "correction": point.content,
                                          "source": point.source})
        correction = {"name": point.name, "content": point.content, "source": point.source}
        self.history.append({"round": self.current + 1, "point_id": point.point_id,
                             "prompt": self._round_payload()["prompt"], "correction": correction, "options": public})
        out = []
        for user in self.humans:
            mine = {o["option_id"] for o in self.options if user in o["authors"]}
            fooled = sum(1 for voter, oid in self.votes.items() if oid in mine and voter != user)
            points = (2 if self.votes.get(user) == truth_id else 0) + fooled
            out.append(Outbound(to_user(user), server_message("FIB_RESULT", {
                "round": self.current + 1, "truth_option_id": truth_id, "options": public, "correction": correction,
                "my_vote": self.votes.get(user), "fooled": fooled, "points": points})))
        self.current += 1
        if self.current < len(self.questions):
            return out + self._enter_write()
        return out + self._summary()

    def recipients(self, outbound: Outbound) -> set[str]:
        return super().recipients(outbound) & self.active

    def on_leave(self, user: str) -> list[Outbound]:
        """多人主動離場時直接結算，避免按斷線逾時流程推進未完成的回合。"""
        if self.finished or user not in self.active_humans():
            return []
        if len(self.active_humans()) == 1:
            return super().on_leave(user)
        self.active.discard(user)
        out = [Outbound(ALL, server_message("PEER_DISCONNECTED", {"user": user}))]
        if self.paused:
            self.paused = False
            self.disconnected.clear()
            out.append(Outbound(ALL, server_message("SESSION_RESUMED", {})))
        return out + self._summary()

    def _summary(self) -> list[Outbound]:
        self.step = Step.SUMMARY
        self.finished = True
        self.score_public = {"rounds": len(self.history)}
        xp = self.final_xp()
        out = [self._step_msg()]
        for user in self.active_humans():
            # 排行只列自己和 AI 船長（不公開其他真人的成績，game-rules §5.5）
            ranking = sorted(({"name": u, "bot": u in self.bots, "me": u == user, "truth_hits": self.truth_hits[u],
                               "fooled": self.fooled[u], "points": 2 * self.truth_hits[u] + self.fooled[u]}
                              for u in [user, *self.bots]), key=lambda r: (-r["points"], r["bot"]))
            out.append(Outbound(to_user(user), server_message("SCORE_REPORT", {
                "xp": xp[user], "rounds": len(self.history), "truth_hits": self.truth_hits[user],
                "fooled": self.fooled[user], "ranking": ranking})))
        return out

    # ------------------------------------------------------------------ sync & learning

    def snapshot_for(self, user: str) -> dict:
        snap = super().snapshot_for(user)
        active = not self.finished and self.current < len(self.questions)
        snap["fib_round"] = self._round_payload() if active else None
        snap["fib_options"] = self._options_for(user) if active and self.step == Step.FIB_VOTE else None
        snap["bots"] = list(self.bots)
        snap["concepts"] = [{"concept_id": cid, "title": self.pack.concept(cid).title} for cid in self.concept_ids]
        return snap

    def learning_report(self) -> dict[str, dict]:
        xp = self.final_xp()
        # 概念紀錄寫在 log（同探險的航海日誌，學習者模型照每一輪押中與否算答對率）；concepts 維持空的，
        # 不動間隔複習、錯題本與經驗值（計分不變，uxredesign C5）
        # lesson_checks：只給 challenge() 的錯題再挑戰（AC-SYNC-06d），不進 concepts
        end = self.clock()
        return {u: {"mode": self.mode, "stars": 0, "xp": xp[u], "concepts": [], "calibration": [], "flags": [],
                    "log": list(self.notes[u]),
                    "lesson_checks": [{"concept_id": c, "point_id": p, "success": ok, "ago_s": max(0.0, end - t)}
                                      for c, p, ok, t in self.checks[u]],
                    "counts": {"fog_hits": self.truth_hits[u], "fib_fooled": self.fooled[u]},
                    "fib": {"rounds": len(self.history), "truth_hits": self.truth_hits[u], "fooled": self.fooled[u]}}
                for u in self.humans}

    def replay_data(self) -> dict:
        return {"mode": self.mode, "rounds": list(self.history)}
