"""島嶼探險狀態機（specs/expedition.md）。

和其他模式不同的地方：
- 玩家可以隨時加入或離開（add_player／remove_player），每個人的進度各自獨立、各自存檔。
- 有人離線不會暫停場次；最後一個人離開時場次結束。
- Hub 用 take_saves()／take_reports() 取出要寫入資料庫的存檔與學習紀錄（同 take_ai_requests 的做法）。
"""
from __future__ import annotations

import copy
import dataclasses
import functools
import logging
import math
import random
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from shared.protocol import ErrorCode, ProtocolError, Step, server_message

from pydantic import ValidationError

from ...packs.schema import FogSegment, FogSentence, Pack
from ..base import ALL, BaseGame, Outbound, to_user
from ..scoring import calibration_points
from .boss_modes import BossModeMixin
from .boss_offline import BossOfflineMixin
from .boss_restore import BossSnapshotMixin
from .coop import BOSS_MAX_ROUNDS, CoopMixin  # noqa: F401（測試用）
from .directing import DirectorMixin
from .port import UNKNOWN_SHOWN_KEY, PortMixin, shown_unknown
from .lab import LabMixin, check_followup_answer, followup_from
from ..judge import judge_followup, judge_talk
from .peer import PeerMixin
from . import apprentice, villagers
from .questions import LINES, followup_question, grade, make_question
from .world import World, build_world, new_seed
from ...learning.stats import SUMMARY_VERSION, build_stats

log = logging.getLogger(__name__)

START_HP = 10
LIGHTS_OK = {1: 1, 2: 2, 3: 3}
LIGHTS_PARTIAL = {1: 0, 2: 1, 3: 1}
LIGHTS_WRONG = {1: 0, 2: 1, 3: 3}    # 答錯也扣燈火（同校準分數）：只有照實選信心，期望燈火才最高（§5）
HP_LOSS = {1: 0, 2: 1, 3: 3}
SHARED_GOALS = (20, 50, 100)         # 全島共同燈火的里程碑（§7.1）：每到一個，島上每個人得到一個燈塔提示
HINT_CAP = 2
REACH = 3.5                 # 互動距離（規格 2.5，留一點延遲的餘裕）
MOVE_INTERVAL = 0.05
POS_TICK = 0.1                     # W5m：EXP_PLAYERS_BATCH 每房每 0.1 秒最多一則
BOSS_MIN_DONE = 3
BOSS_MIN_LIGHTS = 6
FLOWER_HEAL = 2
SCHOLAR_HEAL = 3
HONEY_HEAL = 3
ITEM_MAX = 3
CHEST_REWARDS = ("charm", "honey", "map")
CHAT_INTERVAL = 0.8    # 聊天：每人兩則之間至少隔幾秒
CHAT_KEEP = 30         # 聊天：保留最近幾則，登島時一起送
RUIN_HP = 1            # 修好一座遺跡（內部代號 cliff）：體力上限 +1（§4）
KIND_QTYPE = {"villager": "talk", "monster": "fog", "cliff": "chain", "flower": "quiz", "chest": "scenario"}
VERIFY = "verify_repair"
FOG = "generate_fog"
AI_FOG_PER_CONCEPT = 1      # 開島時每個區域的概念請 AI 產生幾段迷霧講法（expedition.md §12.1）
AI_FOG_TEXT_MAX = 80        # AI 迷霧講法每句的字數上限（提示詞要求 ≤ 60，多留一點）
LOG_MAX = 200               # 航海日誌最多保留的題數
TALK_BONUS = 1              # 村民反問答對的燈火加成（§4.2）；答錯不扣分
TALK_QTYPES = ("retell", "followup")   # 再講一次、反問：只進日誌，不算探索度、校準、星等與回饋句
EXPLAINED_KEY = "explained"   # W6-3：本人收過更正或說明的 {島種子}:{遭遇}:{重點}（反問加成用；隨存檔）
EXPLAINED_MAX = 200
SHOWN_KEY = "items_shown"   # W5v：eai_v1 裡本人被出過的主題包題目 item_id（SPEC-EXP-AI §3.4；跨趟、fresh 保留）
HINT_FALLBACK = "先想想題目問的是哪個條件在改變，再比較改變前後的差別。"   # w4-rulings X-3：題目沒有 hint 時的通用提示（不含正解）


def level_for(lights: int) -> int:
    """Lv1 → Lv2 需要 10 燈火，之後每一級多 5（10、25、45、70……）。"""
    level, need, step = 1, 10, 10
    while lights >= need:
        level += 1
        step += 5
        need += step
    return level


def lights_delta(level: int, verdict: str) -> int:
    """一題的燈火：答對 +1／+2／+3，部分正確 0／+1／+1，答錯 0／−1／−3（§5）。"""
    if verdict == "ok":
        return LIGHTS_OK[level]
    if verdict == "partial":
        return LIGHTS_PARTIAL[level]
    return -LIGHTS_WRONG[level]


def readable_answer(q: dict, answer) -> str:
    """把封閉式題型的作答換成看得懂的文字（航海日誌用）：選項文字、點的那一句、排出來的順序。"""
    try:
        if q.get("type") in ("quiz", "scenario") and isinstance(answer, int):
            return q["choices"][answer]
        if q.get("type") == "fog" and isinstance(answer, dict):
            sent = next((s["text"] for s in q.get("sentences", []) if s["sentence_id"] == answer.get("sentence_id")), "（沒有點）")
            choices = q.get("reason_choices") or []
            reason = choices[answer["choice"]] if answer.get("choice") is not None and answer["choice"] < len(choices) else None
            return f"{sent}（原因：{reason}）" if reason else sent
        if q.get("type") == "chain" and isinstance(answer, list):
            text = {c["card_id"]: c["text"] for c in q.get("cards", [])}
            return " → ".join(text.get(cid, cid) for cid in answer)
    except (KeyError, IndexError, TypeError):
        pass
    return str(answer)


def add_mistake(p: "Player", m: dict) -> None:
    """記一筆錯題；同一個重點已經有還沒修正的錯題時，只更新成最新的說法（不重複，§9）。"""
    for old in p.mistakes:
        if not old.get("repaired") and (old["concept_id"], old["point_id"]) == (m["concept_id"], m["point_id"]):
            old.update(m)
            return
    p.mistakes.append({"id": f"m{len(p.mistakes) + 1}", **m, "repaired": False})


_KNOWN_SAVE_KEYS = frozenset({"x", "z", "heading", "hp", "lights", "peak", "items", "done", "bosses", "attempts",
                              "zone_lights", "chest_count", "mistakes", "log", "cleared", "peer_done", "island",
                              "ruin_zones", "talk_bonus", "eai_v1"})


def _eai_for_save(eai: dict) -> dict:
    """SYNC §3.1：eai_v1 只存已有首答的紀錄（locked 以後）；predicting 與沒有旗標的 idle 不存。空的就不寫鍵，
    一般房與沒做過實驗的存檔因此與舊版相同。"""
    if not eai:
        return {}
    out = {k: copy.deepcopy(v) for k, v in eai.items() if k != "pending"}
    pend = {}
    for key, recs in (eai.get("pending") or {}).items():
        kept = {}
        for item, r in recs.items():
            st = r.get("stage")
            if st == "predicting":
                r = {k: v for k, v in r.items() if k in ("variant_left", "seen_variants", "assist", "seen_visit",
                                                          "probe")}
                st = "idle"
                r["stage"] = "idle"
            if st == "idle" and not (r.get("assist") or r.get("seen_visit") or r.get("probe")):
                continue
            kept[item] = copy.deepcopy(r)
        if kept:
            pend[key] = kept
    if pend:
        out["pending"] = pend
    if set(out) <= {"v"}:
        return {}
    out.setdefault("v", 1)
    return out


@dataclass
class Player:
    user: str
    x: float = 0.0
    z: float = 0.0
    heading: float = math.pi / 2
    hp: int = START_HP
    lights: int = 0
    peak: int = 0                                       # 拿過最高的燈火：等級照這個算，答錯扣燈火不會降級
    items: dict = field(default_factory=lambda: {"hint": 0, "charm": 0, "map": 0, "honey": 0})
    done: set = field(default_factory=set)              # 已完成的遭遇
    bosses: set = field(default_factory=set)            # 已打倒的關主
    attempts: dict = field(default_factory=dict)        # 遭遇 id → 已作答次數
    zone_lights: dict = field(default_factory=dict)     # 區域 → 在這一區拿到的燈火
    chest_count: int = 0
    mistakes: list = field(default_factory=list)        # 押 2–3 答錯的題目（老學者可以修）
    log: list = field(default_factory=list)             # 航海日誌
    cleared: bool = False
    island: Optional[int] = None                        # 這份進度所在的島（種子）；換了島，done／attempts 重來
    ruin_zones: set = field(default_factory=set)        # 修過遺跡的區域（每區第一次修好體力上限 +1，換島也保留）
    # 這一趟（加入後到離開）的學習紀錄
    visit: list = field(default_factory=list)
    visit_lights: int = 0
    carried_xp: int = 0                                 # W6-D2：重啟前這一場已結算回合的燈火（只進報告的 xp，不算這一趟的燈火）
    counts: dict = field(default_factory=dict)
    peer_done: dict = field(default_factory=dict)       # 區域 → 這一區互問過的玩家（同一對每區一次）
    talks: list = field(default_factory=list)           # 這一趟的再講一次與反問（§4.2；和 visit 分開，不影響校準與星等）
    talk_bonus: set = field(default_factory=set)        # 這座島上已經拿過反問加成的村民（每位村民每座島最多一次，§4.2；存檔，換島才清空）
    talk: Optional[dict] = None                         # 村民的下一步：再講一次或反問（§4.2；暫態，重連時照 EXP_STATE.talk 回到同一步）
    # 擴充房（SPEC-EXP-SYNC §3）：存檔裡不認得的頂層鍵原樣保留（AC-SYNC-08）；eai_v1 是實驗的個人紀錄
    extra: dict = field(default_factory=dict)
    eai: dict = field(default_factory=dict)
    # 暫態
    current: Optional[dict] = None
    last_move: float = -1e9
    visit_id: str = ""                                  # 擴充房這一趟的 visit_id（SYNC §1）
    visit_t0: float = 0.0
    event_seq: int = 0
    event_buf: list = field(default_factory=list)       # 還沒寫入資料庫的曝光與趟次事件
    events_mem: list = field(default_factory=list)      # 這一趟已寫入的事件（分析與報告用）
    first_action_done: bool = True

    @property
    def level(self) -> int:
        return level_for(max(self.peak, self.lights))

    @property
    def ruins(self) -> int:
        """修過遺跡的區域數（每區最多算一次，換島也保留）。"""
        return len(self.ruin_zones)

    @property
    def hp_max(self) -> int:
        return START_HP + self.level - 1 + RUIN_HP * self.ruins

    def save(self) -> dict:
        base = {"x": round(self.x, 2), "z": round(self.z, 2), "heading": round(self.heading, 3), "hp": self.hp,
                "lights": self.lights, "peak": max(self.peak, self.lights), "items": dict(self.items), "done": sorted(self.done), "bosses": sorted(self.bosses),
                "attempts": dict(self.attempts), "zone_lights": {str(k): v for k, v in self.zone_lights.items()},
                "chest_count": self.chest_count, "mistakes": list(self.mistakes), "log": self.log[-200:],
                "cleared": self.cleared, "peer_done": {str(k): list(v) for k, v in self.peer_done.items()},
                "island": self.island, "ruin_zones": sorted(self.ruin_zones), "talk_bonus": sorted(self.talk_bonus)}
        out = {**self.extra, **base}
        eai = _eai_for_save(self.eai)
        if eai:
            out["eai_v1"] = eai
        return out

    @classmethod
    def load(cls, user: str, data: dict) -> "Player":
        p = cls(user)
        p.x, p.z, p.heading = float(data.get("x", 0)), float(data.get("z", 0)), float(data.get("heading", math.pi / 2))
        p.lights = int(data.get("lights", 0))
        p.peak = max(int(data.get("peak", 0)), p.lights)
        p.items.update({k: int(v) for k, v in (data.get("items") or {}).items() if k in p.items})
        p.done, p.bosses = set(data.get("done", [])), set(data.get("bosses", []))
        p.attempts = {k: int(v) for k, v in (data.get("attempts") or {}).items()}
        p.zone_lights = {int(k): int(v) for k, v in (data.get("zone_lights") or {}).items()}
        p.chest_count = int(data.get("chest_count", 0))
        p.mistakes, p.log = list(data.get("mistakes", [])), list(data.get("log", []))
        p.cleared = bool(data.get("cleared", False))
        p.island = data.get("island")
        if "ruin_zones" in data:
            p.ruin_zones = {int(z) for z in data["ruin_zones"]}
        else:                                           # 舊存檔：由修好的遺跡（z{i}-cliff-k）推算
            p.ruin_zones = {int(e[1:e.index("-")]) for e in p.done if "-cliff-" in e and e.startswith("z")}
        p.peer_done = {int(k): list(v) for k, v in (data.get("peer_done") or {}).items()}
        p.talk_bonus = set(data.get("talk_bonus") or [])   # 舊存檔沒有這個欄位：空集合
        p.hp = max(1, min(int(data.get("hp", START_HP)), p.hp_max))
        p.extra = {k: v for k, v in data.items() if k not in _KNOWN_SAVE_KEYS}     # AC-SYNC-08：原樣保留
        if isinstance(data.get("eai_v1"), dict):
            p.eai = copy.deepcopy(data["eai_v1"])
        return p

    def move_to_island(self, seed: int) -> None:
        """登上另一座島（§10）：燈火、等級、道具、錯題、關主、遺跡加成都保留；這座島的事件從頭開始。"""
        if self.island != seed:
            self.done, self.attempts, self.island = set(), {}, seed
            self.talk_bonus = set()                     # 新的一趟（另一座島）：反問加成重新計算


@dataclass(frozen=True)
class _LegacyMove(Outbound):
    """移動的逐則 EXP_PLAYERS：不送宣告 pos_batch_v1 的人（他們收 EXP_PLAYERS_BATCH）。"""


@dataclass(frozen=True)
class _PosBatch(Outbound):
    """一則 EXP_PLAYERS_BATCH 與收到同一份內容的人（只序列化一次）。"""
    users: frozenset = frozenset()


def ask_slot(*, probe: bool, fog: bool, apprentice: bool) -> Optional[str]:
    """X-1：一次回饋最多一個追問。順序：探針 → 迷霧追問 → 學徒／村民。回選中的來源或 None。"""
    for name, ok in (("probe", probe), ("fog", fog), ("apprentice", apprentice)):
        if ok:
            return name
    return None


AI_VERDICTS = ("ok", "partial", "wrong", "irrelevant")


def _ai_verdict(result, key: str) -> Optional[str]:
    """verify_repair 結果中這一題的判定：只認 items 裡同鍵、判定在範圍內的一筆（irrelevant 視同 wrong）；
    其餘都算越界，回 None（呼叫端改用備案，AC-EAI-05）。"""
    items = result.get("items") if isinstance(result, dict) else None
    if not isinstance(items, list):
        return None
    entry = next((it for it in items if isinstance(it, dict) and it.get("key") == key), None)
    v = entry.get("verdict") if entry is not None else None
    if v not in AI_VERDICTS:
        return None
    return v if v in ("ok", "partial") else "wrong"


class ExpeditionGame(PortMixin, DirectorMixin, LabMixin, BossModeMixin, BossOfflineMixin, BossSnapshotMixin, CoopMixin, PeerMixin, BaseGame):
    mode = "expedition"
    ALLOWED = {Step.EXPLORE: {"EXP_MOVE", "EXP_INTERACT", "EXP_ANSWER", "EXP_TALK", "EXP_LEAVE_ENCOUNTER", "EXP_USE_ITEM",
                              "EXP_PEER_INVITE", "EXP_PEER_REPLY", "EXP_PEER_ASK", "EXP_PEER_ANSWER", "EXP_PEER_GRADE",
                              "EXP_PEER_CANCEL", "EXP_LOG", "EXP_CHAT", "EXP_RALLY_START", "EXP_JIGSAW_PLACE",
                              "EXP_JIGSAW_AGREE", "EXP_LAB", "EXP_RALLY_SKIP", "EXP_GUIDE", "EXP_IDLE", "EXP_BOSS_MODE"}}

    def __init__(self, pack: Pack, creator: str, judge: str = "manual", rng: Optional[random.Random] = None,
                 grace_sec: float = 60, clock: Optional[Callable[[], float]] = None) -> None:
        super().__init__({"A": [], "B": []}, creator, rng, grace_sec, judge)
        self.pack = pack
        self.world: World = build_world(pack, new_seed(rng))      # 每開一座新島就抽一張地圖與事件
        self.step = Step.EXPLORE
        self.players: dict[str, Player] = {}
        self.busy: dict[str, str] = {}            # 遭遇 id → 正在使用的玩家
        self.clock = clock or time.monotonic
        self._saves: list[tuple[str, dict]] = []
        self._reports: list[tuple[str, dict]] = []
        self.chapter_of = {c.concept_id: c.chapter_id for c in pack.concepts}
        self.ai_fogs: dict[str, list[FogSegment]] = {}   # AI 產生的迷霧講法（概念 → 段落），和主題包的輪流出
        if judge == "ai":
            for zn in self.world.zones:
                for _ in range(AI_FOG_PER_CONCEPT):
                    self._request_fog(zn.concept_id)
        self.chat: list[dict] = []                # 島上的聊天（最近 CHAT_KEEP 則，登島時一起送）
        self.move_due: dict[str, float] = {}      # 位置已更新、廣播被節流：user → 最晚送出時間（§EXP_MOVE）
        self.pos_batch: set[str] = set()          # W5m：目前連線宣告 pos_batch_v1 的人（Hub 依最後一次宣告設定）
        self.pos_dirty: dict[str, float] = {}     # W5m：這一輪動過、還沒合併送出的人 → 最新那次移動的時間
        self.batch_due: Optional[float] = None    # W5m：下一則 EXP_PLAYERS_BATCH；沒人動過就是 None
        self.shared_total = 0                     # 全島共同燈火：這座島上所有人拿到的燈火（§7.1，不存檔）
        self.shared_reached = 0
        self._last_chat: dict[str, float] = {}
        self._peer_init()
        self._coop_init()
        self._lab_init()

    # ------------------------------------------------------------------ 擴充房（SPEC-EXP-SYNC §5）

    @property
    def exp_ai(self) -> int:
        return self.__dict__.get("_exp_ai", 0)

    @exp_ai.setter
    def exp_ai(self, value) -> None:
        """Hub 在建立房間後設定、之後不變。設成 1 時（還沒有人登島）以同一個種子重建島嶼並掛上活動
        （SPEC-PACK §1.9、build_world(..., activities=True)）。"""
        value = int(bool(value))
        old = self.__dict__.get("_exp_ai", 0)
        self.__dict__["_exp_ai"] = value
        if value and not old and not getattr(self, "players", None) and hasattr(self, "pack"):
            self.world = build_world(self.pack, self.world.seed, activities=True)

    # ------------------------------------------------------------------ 成員（可以隨時加入、離開）

    def add_player(self, user: str, save: Optional[dict] = None) -> list[Outbound]:
        if user in self.players:
            return self._welcome(user)
        p = Player.load(user, save) if save else Player(user)
        p.move_to_island(self.world.seed)
        # 關卡全隊共用（§3）：帶著存檔裡打倒過的區域關主登島，這座島的那些關卡也為大家打開（山頂不算）
        self.opened |= {b for b in p.bosses if b in self.world.encounters and b != "summit-boss"}
        z0 = self.world.zones[min(self.frontier(p), len(self.world.zones) - 1)]
        p.x, p.z = z0.entrance if not save or self.frontier(p) < len(self.world.zones) else (0.0, z0.north - 3)
        if p.hp <= 0:
            p.hp = p.hp_max
        self.players[user] = p
        if self.exp_ai:
            if save and shown_unknown(save):              # W6-R12：歷程不明不當成「沒出過」（存檔保留標記）
                p.eai[UNKNOWN_SHOWN_KEY] = True
            self._lab_on_add(p)
            self._port_on_add(p)                         # G10：登島目標，同趟凍結（W5-3）
        self.humans.append(user)
        self.members.append(user)
        self.teams["A"].append(user)
        self.team_of[user] = "A"
        self.active.add(user)
        self.xp_items[user] = []
        return self._welcome(user) + [self._broadcast_pos(p, joined=True)] + self._coop_recheck() + self._states_others(user)

    def _states_others(self, user: str) -> list[Outbound]:
        """有人登島或離開：關主準備度是全隊一起算的，其他人的狀態也要更新。"""
        return [self._state_msg(self.players[u]) for u in self.online() if u != user]

    def remove_player(self, user: str) -> list[Outbound]:
        """離開島（主動離開或斷線寬限期滿）：存檔、交出這一趟的學習紀錄；最後一個人離開時場次結束。"""
        if user not in self.players:
            return []
        peer_out = self._peer_cancel_for(user)          # 先通知對方（之後這個人就不在島上了）
        p = self.players.pop(user)
        self.move_due.pop(user, None)                   # 離開後不再送待送的位置
        self.pos_dirty.pop(user, None)
        self.pos_batch.discard(user)
        if not self.pos_dirty:
            self.batch_due = None
        if self.exp_ai:
            self._lab_before_remove(p)
            self._port_on_remove(p)                      # G10：回港卡存進本人存檔，Hub 投遞（W5-1）
        rel = self._release(p)
        self._saves.append((user, p.save()))
        if p.visit or (self.exp_ai and (p.visit_id or p.carried_xp)):   # 沒有作答的一趟不寫學習紀錄；擴充房寫參與紀錄
            self._reports.append((user, self._visit_report(p)))
        for b in self.battles.values():                  # W6-D2：已寫進報告的這一場 XP 不再帶到之後的快照
            (b.get("xp") or {}).pop(user, None)
        for coll in (self.humans, self.members, self.teams["A"]):
            if user in coll:
                coll.remove(user)
        self.active.discard(user)
        self.disconnected.discard(user)
        if not self.players:
            self.finished = True
        return (peer_out + rel + [Outbound(ALL, server_message("EXP_PLAYER_LEFT", {"user": user}))]
                + self._coop_recheck() + self._states_others(user))

    def on_disconnect(self, user: str) -> list[Outbound]:
        """探險不暫停：離線的人先從畫面上消失，寬限期滿再正式離開（存檔）。"""
        p = self.players.get(user)
        if p is None or self.finished:
            return []
        peer_out = self._peer_cancel_for(user)
        self.disconnected.add(user)
        if p.talk is not None:                          # 判定中斷線：回來時重新作答這一步；之後才回來的 AI 結果丟掉
            p.talk["awaiting"] = None
            p.talk["rid"] = None
        if self.exp_ai and p.current and p.current.get("lab"):
            rel = self.lab_on_disconnect(p)            # P08、P10、L07：留在組內（離線），不釋放實驗占用
        elif self.exp_ai and self.boss_keep_on_disconnect(p):
            rel = self.boss_on_disconnect(p)             # W6-2：留在戰鬥裡，更新額度並通知在線的參戰者
        else:
            rel = self._release(p)
        self._saves.append((user, p.save()))
        return (peer_out + rel + [Outbound(ALL, server_message("EXP_PLAYER_LEFT", {"user": user}))]
                + self._coop_recheck() + self._states_others(user))

    def on_reconnect(self, user: str) -> list[Outbound]:
        if user not in self.players:
            return []
        pre = self.boss_before_back(user)               # W6-2：截止含等號，先記用完再處理回來
        self.disconnected.discard(user)
        extra = (self.lab_on_reconnect(self.players[user]) + self.boss_on_reconnect(self.players[user])
                 if self.exp_ai else [])
        return (self._welcome(user) + pre + extra + [self._broadcast_pos(self.players[user], joined=True)]
                + self._coop_recheck() + self._states_others(user))

    def resync(self, user: str) -> list[Outbound]:
        """連線中的人又送一次 JOIN_ROOM（protocol §2，例如重連後重新宣告能力）：只把目前的快照重送給他。
        重連本身登入時已經處理過（on_reconnect），再做一次會多寫一筆 encounter_entered {resume: true}。"""
        if user not in self.players or user in self.disconnected:
            return self.on_reconnect(user)
        return self._welcome(user) + (self.boss_on_reconnect(self.players[user]) if self.exp_ai else [])

    def on_grace_expired(self, user: str) -> list[Outbound]:
        if user not in self.disconnected:
            return []
        return self.remove_player(user)

    def on_leave(self, user: str) -> list[Outbound]:
        return self.remove_player(user)

    def take_saves(self) -> list[tuple[str, dict]]:
        out, self._saves = self._saves, []
        return out

    def take_reports(self) -> list[tuple[str, dict]]:
        out, self._reports = self._reports, []
        return out

    def recipients(self, outbound: Outbound) -> set[str]:
        a = outbound.audience
        online = {u for u in self.players if u not in self.disconnected}
        if isinstance(outbound, _PosBatch):                     # 內容已依收件人過濾（_batch_out）
            return set(outbound.users) & online & self.pos_batch
        msg = getattr(outbound, "message", None)
        if isinstance(msg, dict) and msg.get("type") == "EXP_PLAYERS_BATCH":   # 失去收件人名單的合併位置：不送（可能含凍結位置）
            log.error("privacy: dropped EXP_PLAYERS_BATCH without its recipient list")
            return set()
        if a.kind == "all":
            out = self.lab_filter(outbound, online) if self.exp_ai else online
        else:
            out = {a.key} & online
        if isinstance(outbound, _LegacyMove) and self.pos_batch:
            out -= self.pos_batch
        return out

    # ------------------------------------------------------------------ 進度

    def frontier(self, p: Optional[Player] = None) -> int:
        """這座島上已依序打倒的區域關主數（= 可以進入的最北區域）。關卡全隊共用（§3），和是誰無關。"""
        n = 0
        for zn in self.world.zones:
            if f"z{zn.index}-boss" in self.opened:
                n += 1
            else:
                break
        return n

    def exploration(self, p: Player) -> dict:
        total = [e for e in self.world.encounters.values() if e.kind not in ("boss", "scholar")]
        done = sum(1 for e in total if e.encounter_id in p.done)
        return {"done": done, "total": len(total)}

    def _state(self, p: Player) -> dict:
        zone = self.world.zone_of_z(p.z)
        out = {"hp": p.hp, "hp_max": p.hp_max, "lights": p.lights, "level": p.level, "items": dict(p.items),
                "zone": zone, "frontier": self.frontier(p), "exploration": self.exploration(p),
                "done": sorted(p.done), "bosses": sorted(self.opened), "cleared": p.cleared,
                "mistakes_open": sum(1 for m in p.mistakes if not m.get("repaired")),
                "boss_ready": {z.index: self._boss_ready(p, z.index) for z in self.world.zones},
                "talk": self._talk_public(p), "understood": self._understood(p)}
        if self.exp_ai:                                   # SPEC-PROTO EAI：只送本人
            out["private"] = self.private_of(p)
            goal = self.landing_goal_of(p)
            if goal is not None:                          # G10（W5-3）：EXP_STATE.private.landing_goal
                out["private"] = {**(out["private"] or {}), "landing_goal": goal}
        return out

    def _understood(self, p: Player) -> list[dict]:
        """「講懂了」計量（uxredesign M2，唯讀，不影響規則）：每一區的村民想聽的重點裡，有幾個已經講給村民聽、而且講對了。
        分母是這一區村民想聽的重點數（v12.2 P5：每區最多 3 位村民，概念的第 4 個重點沒人問，不算進分母，才拿得到滿分）。
        重講講對不算，要再正式講對（qtype talk、verdict ok）；看存檔的航海日誌，所以接續進度時也算得到。"""
        ok = {(e.get("concept_id"), e.get("point_id")) for e in p.log
              if e.get("kind") == "villager" and e.get("qtype") == "talk" and e.get("verdict") == "ok"}
        out = []
        for z in self.world.zones:
            c = self.pack.concept(z.concept_id)
            pts = [pt.point_id for pt in c.points]
            names = {pt.point_id: pt.name for pt in c.points}
            villagers = {e.encounter_id: names.get(e.ref.get("point_id"), "") for e in self.world.encounters.values()
                         if e.kind == "villager" and e.zone == z.index}   # 每位村民想聽的重點（下一步提示用，M6）
            wanted = {e.ref.get("point_id") for e in self.world.encounters.values()
                      if e.kind == "villager" and e.zone == z.index}
            asked = [pid for pid in pts if pid in wanted]
            out.append({"zone": z.index, "concept_id": z.concept_id, "total": len(asked),
                        "points": [pid for pid in asked if (z.concept_id, pid) in ok], "villagers": villagers})
        return out

    def _state_msg(self, p: Player) -> Outbound:
        return Outbound(to_user(p.user), server_message("EXP_STATE", self._state(p)))

    def _welcome(self, user: str) -> list[Outbound]:
        p = self.players[user]
        others = [self._pos_for(user, q)
                  for q in self.players.values() if q.user != user and q.user not in self.disconnected]
        world = {**self.world.public(), "me": {"user": user, "x": round(p.x, 2), "z": round(p.z, 2), "heading": round(p.heading, 3)},
                 "players": others, "busy": dict(self.busy), "first_visit": not p.log and not p.done,
                 "chat": list(self.chat), "shared": self.shared_public(), "rallies": self.rallies_public()}
        lab_msgs: list[Outbound] = []
        if self.exp_ai:                                   # SYNC §6.1：EXP_WORLD → EXP_LAB → EXP_STATE
            world["labs"] = self.labs_public()
            world["effects"] = list(self.effects)
            if self.in_pre_reveal(user):
                world["chat"] = []                        # §3.5：揭曉前的組員看不到島上聊天
            lab = self._lab_of(user)
            if lab is not None:
                lab_msgs.append(Outbound(to_user(user), server_message("EXP_LAB", {
                    "lab": self._lab_public(lab, chat=lab.phase not in ("predict", "operate"))})))
        return [Outbound(to_user(user), server_message("EXP_WORLD", world))] + lab_msgs + [self._state_msg(p)]

    def _pos_for(self, viewer: str, q: Player) -> dict:
        fz = self.frozen_view(viewer, q) if self.exp_ai else None
        x, z, h = fz if fz else (q.x, q.z, q.heading)
        return {"user": q.user, "x": round(x, 2), "z": round(z, 2), "heading": round(h, 3)}

    def _broadcast_pos(self, p: Player, joined: bool = False) -> Outbound:
        payload = {"user": p.user, "x": round(p.x, 2), "z": round(p.z, 2), "heading": round(p.heading, 3)}
        if joined:
            payload["joined"] = True
        return Outbound(ALL, server_message("EXP_PLAYERS", payload))

    def _move_pos(self, p: Player) -> Outbound:
        """移動的逐則位置（只給沒宣告 pos_batch_v1 的人）。"""
        ob = self._broadcast_pos(p)
        return _LegacyMove(ob.audience, ob.message)

    def snapshot_for(self, user: str) -> dict:
        snap = super().snapshot_for(user)
        snap["expedition"] = self._state(self.players[user]) if user in self.players else None
        return snap

    def start(self) -> list[Outbound]:
        return []

    # ------------------------------------------------------------------ 訊息

    def _player(self, user: str) -> Player:
        p = self.players.get(user)
        if p is None:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "not on this island")
        return p

    def _on_exp_move(self, user, pl) -> tuple[dict, list[Outbound]]:
        """位置一律立即套用（同樣的邊界、前線、遭遇與互問檢查）；MOVE_INTERVAL 只限廣播：間隔內的移動標記待送，
        間隔到（遊戲計時器）或本人下一個動作之前送出最新位置，每人每間隔最多一則（coordinator W5k 裁定）。"""
        p = self._player(user)
        now = self.clock()
        if p.current is not None or self.in_peer(user, active_only=True):
            return {}, []
        b = self.world.bounds()
        x = max(b["x0"], min(b["x1"], pl.x))
        fr = self.frontier(p)
        north_limit = self.world.zones[fr].north + 1.0 if fr < len(self.world.zones) else b["z0"]
        z = max(north_limit, min(b["z1"], pl.z))
        zone_before = self.world.zone_of_z(p.z)
        p.x, p.z, p.heading = x, z, math.remainder(pl.heading, 2 * math.pi)
        out: list[Outbound] = []
        if self.pos_batch:                                     # W5m：宣告過的人收合併的位置
            self.pos_dirty.pop(user, None)
            self.pos_dirty[user] = now
            if self.batch_due is None:
                self.batch_due = now + POS_TICK
        if self.pos_batch and not any(u != user and u not in self.pos_batch for u in self.online()):
            self.move_due.pop(user, None)                      # 沒有人要逐則的位置：不送、不排計時器
        elif now - p.last_move >= MOVE_INTERVAL:
            p.last_move = now                                  # 上一次廣播的時間
            self.move_due.pop(user, None)
            out = [self._move_pos(p)]
        else:
            self.move_due.setdefault(user, p.last_move + MOVE_INTERVAL)
        if self.world.zone_of_z(p.z) != zone_before:          # 導演觸發點：進區（SPEC-EXP-AI §3.4）
            out += self.direct_for(p, "zone_entered")
        return {}, out

    MOVE_TIMER = True                                       # Hub：一般房也為待送的位置排計時器

    def move_deadline(self) -> Optional[float]:
        ds = list(self.move_due.values())
        if self.batch_due is not None:
            ds.append(self.batch_due)
        return min(ds) if ds else None

    def set_pos_batch(self, user: str, on: bool) -> None:
        """Hub：這個人目前連線最後一次的 pos_batch_v1 宣告（W5m；新登入在重新宣告前一律 False）。"""
        if on:
            self.pos_batch.add(user)
        else:
            self.pos_batch.discard(user)

    def flush_batch(self, now: float, user: Optional[str] = None) -> list[Outbound]:
        """W5m：送出合併的位置：到期時送這一輪動過的全部人（計時器），或只送 user 的（本人下一個動作之前）。"""
        if user is not None:
            movers = [user] if user in self.pos_dirty else []
        elif self.batch_due is not None and self.batch_due <= now:
            movers = list(self.pos_dirty)
        else:
            return []
        moved = {u: self.pos_dirty.pop(u) for u in movers}
        if not self.pos_dirty:
            self.batch_due = None
        return self._batch_out([self.players[u] for u in movers if u in self.players], moved, now)

    def _batch_out(self, movers: list[Player], moved: dict, now: float) -> list[Outbound]:
        """每位收件人只拿得到逐則 EXP_PLAYERS 也會送給他的位置（lab_filter：§2.5 閘門）；內容相同的人共用一則。
        只剩自己那一筆的人不送。"""
        if not movers:
            return []
        viewers = [v for v in self.online() if v in self.pos_batch]
        if not viewers:
            return []
        seen = {q.user: self.recipients(self._broadcast_pos(q)) for q in movers}
        groups: dict[tuple, list[str]] = {}
        for v in viewers:
            vis = tuple(q.user for q in movers if v in seen[q.user] or q.user == v)
            if vis and vis != (v,):
                groups.setdefault(vis, []).append(v)
        by_user = {q.user: q for q in movers}
        out: list[Outbound] = []
        for vis, users in groups.items():
            players = [{"user": u, "x": round(by_user[u].x, 2), "z": round(by_user[u].z, 2),
                        "heading": round(by_user[u].heading, 3),
                        "age_ms": max(0, min(1000, int(round((now - moved[u]) * 1000))))} for u in vis]
            out.append(_PosBatch(ALL, server_message("EXP_PLAYERS_BATCH", {"players": players}),
                                 users=frozenset(users)))
        return out

    def _pos_to_others(self, p: Player) -> list[Outbound]:
        """待送的位置給本人以外的人。逐人送出（to_user）不經 recipients 的 ALL 過濾，所以收件人在這裡先照 ALL
        廣播過濾：§2.5 閘門開著時，離組凍結者的位置不送原組成員（lab_filter）；宣告 pos_batch_v1 的人也不送。"""
        ob = self._move_pos(p)
        return [Outbound(to_user(u), ob.message) for u in sorted(self.recipients(ob)) if u != p.user]

    def flush_moves(self, now: float, user: Optional[str] = None) -> list[Outbound]:
        """送出待送的最新位置：到期的全部（計時器），或只送 user 的（本人下一個動作之前）。離開的人不送。"""
        out: list[Outbound] = []
        for u in sorted(self.move_due):
            if (user is not None and u != user) or (user is None and self.move_due[u] > now):
                continue
            self.move_due.pop(u)
            p = self.players.get(u)
            if p is None:
                continue
            p.last_move = now
            out += self._pos_to_others(p)
        return out

    def _flush_user(self, user: str) -> list[Outbound]:
        now = self.clock()
        return self.flush_moves(now, user) + self.flush_batch(now, user)

    def handle(self, user: str, msg_type: str, payload):
        if msg_type == "EXP_MOVE" or (user not in self.move_due and user not in self.pos_dirty):
            return super().handle(user, msg_type, payload)
        res = super().handle(user, msg_type, payload)          # 失敗（ProtocolError）時待送的位置留給計時器
        if isinstance(res, tuple):
            reply, out = res
            return reply, self._flush_user(user) + list(out)
        if getattr(res, "is_noop", True):
            return res
        orig = res.outbound                                    # LabPlan：交易成功、apply 之後才送（失敗就留給計時器）
        return dataclasses.replace(res, outbound=lambda: self._flush_user(user) + orig())

    def _boss_ready(self, p: Player, zone: int) -> bool:
        """全隊一起算（§3）：島上在線的人在這一區完成的遭遇（聯集）≥ 3，或在這一區拿到的燈火合計 ≥ 6。"""
        team = [self.players[u] for u in self.online()] or [p]
        done = {e.encounter_id for e in self.world.zone_encounters(zone) if e.kind != "scholar"
                and any(e.encounter_id in q.done for q in team)}
        return len(done) >= BOSS_MIN_DONE or sum(q.zone_lights.get(zone, 0) for q in team) >= BOSS_MIN_LIGHTS

    def _unlocked(self, p: Player, enc) -> bool:
        fr = self.frontier(p)
        if enc.zone == -1:
            return fr >= len(self.world.zones)
        return enc.zone <= fr

    def _on_exp_interact(self, user, pl):
        p = self._player(user)
        if self.exp_ai and self._lab_route(p, pl):
            return self.lab_interact(user, pl)          # 回 LabPlan（ADR-0001）
        if self.exp_ai and p.current and p.current.get("lab"):
            enc = self.world.encounters.get(pl.encounter_id)
            if enc is not None and enc.kind == "boss":
                return self.lab_then_rally(p, enc)      # SYNC §9.3、AC-SYNC-34：走到集合＝離組再加入
        res = self._interact(p, user, pl)               # 檢查都通過、真的開始遭遇，才結束村民的下一步（§4.2）
        p.talk = None
        return res

    def _interact(self, p: Player, user: str, pl) -> tuple[dict, list[Outbound]]:
        enc = self.world.encounters.get(pl.encounter_id)
        if enc is None:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown encounter")
        if self.in_peer(user):
            raise ProtocolError(ErrorCode.BUSY, "in a peer session")
        if p.current is not None:
            if p.current["encounter_id"] == enc.encounter_id:
                return self._coop_reply(user), []
            raise ProtocolError(ErrorCode.BUSY, "already in an encounter")
        if not self._unlocked(p, enc):
            raise ProtocolError(ErrorCode.LOCKED, "this area is locked")
        if enc.kind == "boss":                          # 關主一定是合作戰（只有一個人時就是 1 人的合作戰，§6.1）
            return self._boss_interact(p, enc)
        if enc.kind == "cliff" and (self.coop_active() or enc.encounter_id in self.rallies):   # 拼圖遺跡（§4.1）
            return self._ruin_interact(p, enc)
        if math.hypot(p.x - enc.x, p.z - enc.z) > REACH:
            raise ProtocolError(ErrorCode.TOO_FAR)
        holder = self.busy.get(enc.encounter_id)
        if holder is not None and holder != user and enc.kind not in ("scholar",):
            raise ProtocolError(ErrorCode.BUSY, f"{holder} is using it")
        if enc.encounter_id in p.done:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "already completed")
        cur = {"encounter_id": enc.encounter_id, "kind": enc.kind, "hint_used": False}
        public = {**enc.public(), "line": "", "question": None}
        if enc.kind == "scholar":
            open_m = [m for m in p.mistakes if not m.get("repaired")]
            public["line"] = LINES["scholar"]
            if not open_m:
                public["line"] = "你目前沒有答錯的題目，繼續探索吧！"
                return {"encounter": public}, []
            m = open_m[0]
            q, key = make_question(self.pack, "talk", m["concept_id"], {"point_id": m["point_id"]}, 0, self.rng,
                                   {"original": m.get("wrong") or m.get("prompt")})
            cur.update(qtype="talk", key=key, mistake=m["id"])
            public["question"] = q
        else:
            qtype = KIND_QTYPE[enc.kind]
            attempt = p.attempts.get(enc.encounter_id, 0)
            q, key = make_question(self.pack, qtype, enc.concept_id, enc.ref, attempt, self.rng,
                                   ai_fogs=self._live_ai_fogs(enc.concept_id))
            if qtype == "fog":
                key = {**key, "origin": key.get("origin") or self._fog_origin(enc.concept_id, key)}
            cur.update(qtype=qtype, key=key)
            name = q.get("point_name", "")
            public["line"] = LINES[enc.kind].format(name=name)
            public["question"] = q
        cur["public"] = public
        p.current = cur
        self.mark_shown(p, cur.get("key"))               # W5v：出題就算出過（重試換題時也是）
        item = self.activity_for(p, enc.encounter_id) if self.exp_ai else None
        if item is not None:                            # P25：活動村民的文字入口，不寫 busy（§3.6），首答 attempt_id 在出題時核發
            self._freeze_ctx(p, enc.encounter_id, item)  # G-2：舊路徑直接改正式玩家（與 lab_text_settled 相同）
            cur.update(lab_text=item, attempt_id=self._new_id("att"), asked_at=self._iso(), asked_t_ms=self._t_ms(p))
            reply = {"encounter": public}
            line = self._npc_line(p, item)
            if line is not None:
                reply["npc"] = line                     # 私人回憶：只在本人的回覆（同操作入口）
            return reply, []
        self.busy[enc.encounter_id] = user
        return {"encounter": public}, [Outbound(ALL, server_message("EXP_ENCOUNTER_UPDATE", {
            "encounter_id": enc.encounter_id, "busy_by": user}))]

    def _current(self, p: Player, encounter_id: str) -> dict:
        cur = p.current
        if cur is None or cur["encounter_id"] != encounter_id:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not in this encounter")
        return cur

    def _on_exp_answer(self, user, pl) -> tuple[dict, list[Outbound]]:
        p = self._player(user)
        if self.exp_ai:
            self.lab_check_text_answer(p, pl.encounter_id)    # P26：已有首答 → ALREADY_SUBMITTED
        cur = self._current(p, pl.encounter_id)
        if cur.get("awaiting"):
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "waiting for the result")
        if "qtype" not in cur or "jigsaw" in cur:
            raise ProtocolError(ErrorCode.WRONG_STEP, "nothing to answer here")
        if "battle" in cur and user in cur["battle"]["answered"]:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "waiting for teammates")
        if "battle" in cur:
            self.boss_sitting_out(p, cur)                    # W6-2：這一回合不出題給他（不能答上一回合的題）
        if pl.use_charm and p.items["charm"] <= 0:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "no charm left")
        composed = self.boss_check_answer(p, cur, pl.answer) if self.exp_ai and "battle" in cur else None
        qtype, answer = cur["qtype"], pl.answer
        cur.update(level=pl.level, use_charm=pl.use_charm)
        if cur.get("boss_mode"):                        # G08：answered 的 occurred_at 與輸入方式
            cur["answered_at"] = self._iso()
            cur["input_mode"] = getattr(pl, "input_mode", "text")
        kind = self.world.encounters[cur["encounter_id"]].kind
        if composed is not None:                        # G08 A.3：組句（不需要 AI；記操作推理）
            self.first_action_buffered(p, kind)          # SPEC-EVENT：本趟第一次被接受的正式提交
            reveal = cur.pop("compose_reveal", None)      # 結算可能已換到下一回合（per-round 欄位會清掉）：先取出
            result, out = self._apply(p, cur, *composed)
            if reveal is not None:                       # W5h：揭曉（一個關鍵差異、顯示的合法順序）只在作答後給本人
                result["compose_reveal"] = reveal
            return {"result": result}, out
        if cur.get("lab_text"):
            cur["answered_at"] = self._iso()            # SPEC-EVENT：answered 的 occurred_at 是送出時刻
        if qtype == "talk":
            if not isinstance(answer, str):
                raise ProtocolError(ErrorCode.INVALID_MESSAGE, "answer must be text")
            cur["text"] = answer.strip()
            self.first_action_buffered(p, kind)
            key = cur["key"]
            if self.judge == "ai":
                cur["awaiting"] = "ai"
                self._request(VERIFY, {"items": [{"key": cur["encounter_id"], "concept_id": key["concept_id"],
                                                  "point_id": key["point_id"], "chain": False, "text": cur["text"],
                                                  "why_wrong": None, "original": None,
                                                  "point_content": key["answer_card"]["content"]}]},
                              {"user": user, "encounter_id": cur["encounter_id"]})
                return {"pending": "ai"}, []
            result, out = self._judge_auto(p, cur)          # 沒有 AI：自動比對（不讓玩家自評）
            return {"result": result}, out
        try:
            plain = answer.model_dump() if hasattr(answer, "model_dump") else answer
            verdict, detail = grade(qtype, cur["key"], plain)
        except (ValueError, KeyError, TypeError) as exc:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, str(exc)) from exc
        self.first_action_buffered(p, kind)
        cur["answer_text"] = readable_answer(cur.get("question") or (cur.get("public") or {}).get("question") or {}, plain)
        result, out = self._apply(p, cur, verdict, detail)
        return {"result": result}, out

    def _judge_auto(self, p: Player, cur: dict) -> tuple[dict, list[Outbound]]:
        """講給村民聽的自動判定（沒有 AI 或 AI 失敗時；judge.py）。"""
        key = cur["key"]
        concept = self.pack.concept(key["concept_id"])
        verdict, reason = judge_talk(cur.get("text", ""), key["answer_card"], [m.wrong for m in concept.misconceptions])
        return self._apply(p, cur, verdict, {"judge": "auto", "feedback": reason})

    def _on_exp_leave_encounter(self, user, pl):
        p = self._player(user)
        t, p.talk = p.talk, None
        talk_left = None
        if t and t.get("followup") and not t.get("lab_followup"):   # I-12：村民反問未答就離開
            self._close_talk_followup(p, t, "left")
            self._saves.append((p.user, p.save()))
            talk_left = {"encounter_id": t["encounter_id"], "stage": "followup", "left": True,
                         "correction": self._talk_correction(t)}
        lab = self._lab_of(user) if self.exp_ai else None
        if talk_left is not None and lab is None:       # 離開也回到自由探索（導演觸發點，AC-EAI-08）
            out = self._release(p) if p.current is not None else []
            out += self.direct_for(p, "free_explore", self._concept_of(t["encounter_id"]))
            return {"talk_result": talk_left}, out + [self._state_msg(p)]
        if lab is not None:                             # P07、P09、L05、L15、L19；之後回到自由探索（導演觸發點）
            return self.direct_after(self._lab_leave(p, lab), user, "free_explore", self._concept_of(lab.encounter_id))
        if p.current is None:
            return {}, []
        enc_id = p.current.get("encounter_id")
        out = self._release(p)
        return {}, out + self.direct_for(p, "free_explore", self._concept_of(enc_id))

    def _concept_of(self, encounter_id: Optional[str]) -> Optional[str]:
        enc = self.world.encounters.get(encounter_id) if encounter_id else None
        return enc.concept_id if enc is not None else None

    def _on_exp_chat(self, user, pl) -> tuple[dict, list[Outbound]]:
        """聊天（§7）：廣播給島上所有在線的玩家（含自己）；每人每 CHAT_INTERVAL 秒最多一則。"""
        text = " ".join(pl.text.split())
        if not text:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "empty message")
        now = self.clock()
        if now - self._last_chat.get(user, -1e9) < CHAT_INTERVAL:
            raise ProtocolError(ErrorCode.BUSY, "too many messages")
        self._last_chat[user] = now
        msg = {"user": user, "text": text}
        self.chat = (self.chat + [msg])[-CHAT_KEEP:]
        return {}, [Outbound(ALL, server_message("EXP_CHAT", msg))]

    # ------------------------------------------------------------------ W4：學徒與閒置指路（I-4、lab G-8）

    GUIDE_MODES = ("follow", "hidden", "muted")
    # 對帳重建時保留的暫態（不在存檔裡；I-5）
    RUNTIME_FIELDS = ("x", "z", "heading", "current", "talk", "last_move", "visit", "visit_lights", "carried_xp",
                      "counts", "talks",
                      "visit_id", "visit_t0", "event_seq", "event_buf", "events_mem", "first_action_done")

    def _guide_msg(self, p: Player, eai: dict, line: Optional[dict] = None) -> dict:
        turns = self.__dict__.setdefault("_guide_turn", {})
        turns[p.user] = turns.get(p.user, 0) + 1
        return {**apprentice.guide_public(apprentice.load(eai, self.pack), self.pack, turns[p.user]), "line": line}

    def _on_exp_guide(self, user, pl):
        """EXP_GUIDE（protocol EAI P1-A）：follow／hidden／muted 改本人學徒模式（存檔，走 LabPlan）；
        help＝H-7 求助：預測中走提示卷（X-5），證據階段立即進 P18 示範（PM-7），已完成免費示範。RESULT {guide}。"""
        if not self.exp_ai:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not an extension room")
        from .lab import _Work
        p = self.players[user]
        if pl.action in self.GUIDE_MODES:
            w = _Work(self)
            c = w.p(user)
            before = apprentice.load(c.eai).mode
            apprentice.set_mode(c.eai, pl.action)
            if apprentice.load(c.eai).mode != before:      # W4-SEC-7：模式沒變就不寫存檔
                w.save(user)
            return self._plan(w, {"guide": self._guide_msg(p, c.eai)}, lambda: [])
        return self._guide_help(p)

    def _guide_help(self, p: Player):
        lab = self._lab_of(p.user)
        if lab is None:                                    # 不在實驗：沒有題目可示範（文字遭遇的提示卷照 EXP_USE_ITEM）
            return {"guide": self._guide_msg(p, p.eai)}, []
        f = self._item_fields(lab.item_id)
        rec = self._rec_ro(p, self._pkey(), lab.item_id)
        stage = rec.get("stage", "idle")
        s = self._model(lab.item_id)
        h = apprentice.on_help(p.eai, self.pack, concept_id=f["concept_id"], point_id=f["point_id"], stage=stage,
                               hint_text=s.hint("predicting"), fallback_text=HINT_FALLBACK)
        if h is None:
            return {"guide": self._guide_msg(p, p.eai)}, []
        if h.kind == "hint":
            plan = self.lab_hint(p, source="apprentice" if h.assistance == "apprentice" else None)
            line = {"intent_id": "help", "template_id": "apprentice_hint" if h.speaker else "hint_card",
                    "text": h.text[:200], "source": "template"}
            import dataclasses
            return dataclasses.replace(plan, reply={"guide": self._guide_msg(p, p.eai, line)})
        if h.kind == "evidence_demo":
            return self._guide_evidence_demo(p, lab)
        return {"guide": self._guide_msg(p, p.eai, self._demo_line("apprentice_demo", h.text, self._cite(h.basis)))}, []

    def _cite(self, basis) -> Optional[str]:
        if not basis:
            return None
        try:
            src = self.pack.concept(basis[0]).point(basis[1]).source
        except Exception:
            return None
        return (src or None) and src[:120]

    def _demo_line(self, template_id: str, text: str, cite: Optional[str]) -> dict:
        """I-13：示範句走 EXP_GUIDE.line（intent_id demo）；cite＝出處。protocol 的 GuideLine 還沒有 cite 時不帶（橋接）。"""
        from .lab import _proto_has
        line = {"intent_id": "demo", "template_id": template_id, "text": text[:200], "source": "template"}
        if _proto_has("GuideLine", "cite"):
            line["cite"] = cite
        return line

    def _explore_demo(self, p: Player, cur: dict, key: dict) -> list[Outbound]:
        """I-13／H-8：探索中文字遭遇判定後，學徒（可示範、沒關閉主動示範）主動示範；只送本人，
        實際送出才記 answer_seen {apprentice_demo}（PM-7 同理）。"""
        cid, pid = key.get("concept_id"), key.get("point_id")
        if not (self.exp_ai and cid and pid):
            return []
        try:
            res = apprentice.on_answer_result(p.eai, self.pack, concept_id=cid, point_id=pid,
                                              pending_steps=p.talk is not None, is_probe=bool(cur.get("probe")),
                                              covers_item_ids=[key["item_id"]] if key.get("item_id") else [])
        except Exception:
            log.exception("apprentice: demo failed")
            return []
        if res.demo is None:
            return []
        for ev in res.events:
            self._buffer_event(p, ev.verb, encounter_id=cur.get("encounter_id"), **ev.fields)
        self._explained_mark(p, cur.get("encounter_id"), pid)       # W6-3：學徒示範也是說明
        line = self._demo_line("apprentice_demo", res.demo.text, (res.demo.source or None) and res.demo.source[:120])
        return [Outbound(to_user(p.user), server_message("EXP_GUIDE", self._guide_msg(p, p.eai, line)))]

    def _guide_evidence_demo(self, p: Player, lab):
        """PM-7：證據階段求助立即進 P18 示範模式，不另確認；示範隨這則 RESULT 送到本人（實際展示）才記 evidence_shown。"""
        from .lab import _Work
        w = _Work(self)
        c = w.p(p.user)
        r = self._rec(c, lab.item_id)
        if not r.get("demo"):
            r["demo"] = self._model(lab.item_id).demo(r.get("kept_pair"))
            r["assist"] = sorted(set(r.get("assist", [])) | {"evidence_shown"})
            w.save(p.user)
        line = self._demo_line("apprentice_evidence_demo", apprentice.EVIDENCE_HELP_LABEL, None)   # P18：示範在 EXP_LAB.demo
        return self._plan(w, {"guide": self._guide_msg(p, c.eai, line)},
                          lambda: [self._state_msg(self.players[p.user])])

    def _on_exp_idle(self, user, pl) -> tuple[dict, list[Outbound]]:
        """lab G-8：Client 本機計時，Server 只驗證並限次。作答／集合／實驗中、離線 → WRONG_STEP；
        同一趟同一區只回一次地標（本區第一個還沒完成的遭遇），之後 null。"""
        if not self.exp_ai:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not an extension room")
        p = self.players.get(user)
        if p is None or user in self.disconnected or p.current is not None or self._lab_of(user) is not None:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not idle")
        zone = self.world.zone_of_z(p.z)
        given = self.__dict__.setdefault("_idle_given", set())
        key = (p.visit_id, zone)
        if key in given:
            return {"landmark": None}, []
        given.add(key)
        enc = self._idle_target(p, zone)
        return {"landmark": {"landmark_id": enc.encounter_id, "zone": enc.zone} if enc else None}, []

    IDLE_FIRST = ("flower",)                       # SPEC-JOURNEY §1：奇花或可操作教具優先
    IDLE_THEN = ("cliff", "chest", "monster")      # 無候選改指遺跡、寶箱或教材迷霧

    def _idle_target(self, p: Player, zone: int):
        """G08 §G.8：可續做 → 本區可達、已解鎖、免打字、未完成（奇花／教具 → 遺跡／寶箱／迷霧）→ 沒有（None）。
        要打字的村民、學者、關主不指；只回已在 EXP_WORLD 的遭遇 ID 與區號，不帶座標。"""
        encs = sorted(self.world.encounters.values(), key=lambda e: e.encounter_id)
        for e in encs:                                       # 1. 可續做（本島已有首答、未完成的活動）
            item = self.world.activities.get(e.encounter_id)
            if item and self._unlocked(p, e) and e.encounter_id not in p.done \
                    and self._rec_ro(p, self._pkey(), item).get("stage") in ("locked", "evidence", "variant",
                                                                            "retry_later"):
                return e
        here = [e for e in encs if e.zone == zone and self._unlocked(p, e) and e.encounter_id not in p.done
                and e.encounter_id not in self.busy]
        for tier in (lambda e: e.kind in self.IDLE_FIRST or e.encounter_id in self.world.activities,
                     lambda e: e.kind in self.IDLE_THEN):
            hit = next((e for e in here if tier(e)), None)
            if hit is not None:
                return hit
        return None

    def reload_player(self, user: str, save: dict) -> list[Outbound]:
        """I-5：對帳失敗、房間已變時，Hub 以已提交的存檔重建本人：存檔欄位以存檔為準，位置與這一趟的暫態保留；
        回傳與重連相同的重建訊息。"""
        old = self.players.get(user)
        if old is None:
            return []
        p = Player.load(user, save)
        p.move_to_island(self.world.seed)
        for k in self.RUNTIME_FIELDS:
            setattr(p, k, getattr(old, k))
        self.players[user] = p
        extra = self.lab_on_reconnect(p) + self.boss_on_reconnect(p) if self.exp_ai else []   # 同重連：戰鬥副本（§9.4）
        return (self._welcome(user) + extra + [self._broadcast_pos(p, joined=True)]
                + self._coop_recheck() + self._states_others(user))

    def _on_exp_log(self, user, pl) -> tuple[dict, list[Outbound]]:
        """航海日誌（§9）：到目前為止的每一題、還沒修正的錯題、這一趟與整體的進度。"""
        p = self._player(user)
        return {"log": p.log[-LOG_MAX:], "mistakes": [m for m in p.mistakes if not m.get("repaired")],
                "lights": p.lights, "level": p.level, "exploration": self.exploration(p), "cleared": p.cleared,
                "stars": p.counts.get("stars") if p.cleared else None,
                "visit": {"answers": len(p.visit), "lights": p.visit_lights}, "feedback": self.feedback(p),
                **({"analysis": self.analysis_for(p)} if self.exp_ai else {}),
                **({"recap": self.recap_for(p)} if self._port_on() else {})}, []

    def _on_exp_use_item(self, user, pl):
        p = self._player(user)
        item = pl.item
        if p.items.get(item, 0) <= 0:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "no such item left")
        data: dict = {}
        if item == "honey":
            p.hp = min(p.hp_max, p.hp + HONEY_HEAL)
        elif item == "map":
            zone = self.world.zone_of_z(p.z)
            data["revealed"] = [e.encounter_id for e in self.world.zone_encounters(zone) if e.encounter_id not in p.done]
        elif item == "hint" and self.exp_ai and self._lab_of(user) is not None:
            return self.lab_hint(p)                     # P27：活動的 hint_pre
        elif item == "hint":
            cur = p.current
            if self.exp_ai and cur and "battle" in cur:
                self.boss_sitting_out(p, cur)
                self.boss_hint_allowed(p, cur)               # G08 G.2：選方式之前不給提示（不扣卷）
            if cur is None or "key" not in cur or cur.get("hint_used"):
                raise ProtocolError(ErrorCode.WRONG_STEP, "use the hint inside an encounter, once")
            cur["hint_used"] = True
            key = cur["key"]
            data["hint"] = key.get("hint") or HINT_FALLBACK    # w4-rulings X-3：不截取正解
        p.items[item] -= 1
        return data, [self._state_msg(p)]

    def _on_exp_lab(self, user, pl):
        """EXP_LAB（SPEC-PROTO EAI、SYNC §4.1）：一律回 LabPlan，由 Hub 去重、交易、apply、通知。"""
        if not self.exp_ai:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not an extension room")
        return self.lab_action(user, pl)

    def next_deadline(self) -> Optional[float]:
        ds = [self.move_deadline()]
        if self.exp_ai:
            ds += [self.lab_next_deadline(), self.rally_next_deadline(), self.boss_next_deadline(),
                   self.boss_offline_next_deadline(), self.boss_absent_next_deadline()]
        ds = [d for d in ds if d is not None]
        return min(ds) if ds else None

    def on_timer(self, now: float) -> list:
        moves = self.flush_moves(now) + self.flush_batch(now)
        if not self.exp_ai:
            return moves
        return (moves + self.rally_on_timer(now) + self.boss_on_timer(now) + self.boss_offline_on_timer(now) + self.boss_absent_on_timer(now)
                + self.lab_on_timer(now))

    def on_timer_giveup(self, now: float) -> list[Outbound]:
        return self.lab_timer_giveup(now) if self.exp_ai else []

    def lab_resync(self, user: str) -> list[Outbound]:
        """重送命中或 STALE_REVISION 之後只給請求者：EXP_LAB（若仍是成員）→ EXP_STATE。"""
        p = self.players.get(user)
        if p is None or not self.exp_ai:
            return []
        lab = self._lab_of(user)
        out = [Outbound(to_user(user), server_message("EXP_LAB", {"lab": self._lab_public(lab)}))] if lab else []
        return out + [self._state_msg(p)]

    def take_events(self) -> list[dict]:
        """這一趟寫入過的事件，依玩家（learning 的 record_report／analysis 用；唯一的取用點）。"""
        return [e for p in list(self.players.values()) + list(self._gone.values()) for e in p.events_mem]

    # ------------------------------------------------------------------ AI

    def _request_fog(self, concept_id: str) -> None:
        """開島時請 AI 多寫一段迷霧講法（ai.md §1 generate_fog）。錯句優先用主題包段落還沒用過的迷思。"""
        c = self.pack.concept(concept_id)
        if not c.misconceptions:
            return
        used = sorted({s.misconception for f in c.fog for s in f.sentences if s.is_error and s.misconception})
        ms = sorted(c.misconceptions, key=lambda m: m.id in used)       # 沒用過的排前面（穩定排序）
        self._request(FOG, {
            "concept_id": c.concept_id,
            "answer_card": {"concept_id": c.concept_id,
                            "points": [{"point_id": p.point_id, "name": p.name, "content": p.content, "source": p.source}
                                       for p in c.points],
                            "acceptable": list(c.acceptable)},
            "stage": "novice",
            "misconceptions": [{"id": m.id, "wrong": m.wrong, "correct": m.correct} for m in ms],
            "used": used,
        }, {"fog": concept_id})

    def _apply_fog(self, meta: dict, result: dict) -> Optional[list[Outbound]]:
        """檢查 AI 的迷霧講法；不合格回 None（只用主題包，不告訴玩家）。"""
        c = self.pack.concept(meta["fog"])
        known = {m.id for m in c.misconceptions}
        sentences = result["sentences"]
        texts = [str(x["text"]).strip() for x in sentences]
        if any(not t or len(t) > AI_FOG_TEXT_MAX for t in texts) or len(set(texts)) != len(texts):
            return None
        errs = [x for x in sentences if x["is_error"]]
        if len(errs) != 1 or errs[0].get("misconception") not in known:
            return None
        n = len(self.ai_fogs.get(c.concept_id, [])) + 1
        try:
            seg = FogSegment(
                fog_id=f"ai-{c.concept_id}-{n}", stage="novice", origin="ai",
                sentences=[FogSentence(id=f"s{i + 1}", text=t, is_error=bool(x["is_error"]),
                                       misconception=x.get("misconception") if x["is_error"] else None)
                           for i, (t, x) in enumerate(zip(texts, sentences))],
                reason_choices=[str(r).strip() for r in result["reason_choices"]],
                correct_choice=int(result["correct_choice"]))
        except ValidationError:
            return None
        if len(seg.reason_choices) != 3 or any(not r for r in seg.reason_choices):
            return None
        if not self.world.screen_ai_fogs(c.concept_id, [seg]):    # §1.9.6、SPEC-AI §1.1 第 8 條：含 spoiler_terms 不出
            return None
        self.ai_fogs.setdefault(c.concept_id, []).append(seg)
        return []

    def _live_ai_fogs(self, concept_id: str) -> list:
        """出題時再篩一次（活動所在的島，§1.9.6）；沒有活動的島原樣回傳。"""
        return self.world.screen_ai_fogs(concept_id, self.ai_fogs.get(concept_id, ()))

    def shown_cap(self) -> int:
        """W5v：已出題清單的上限＝主題包題目總數（每個概念：重點＋迷霧段落＋選擇題（含自動是非題）＋情境題
        （沒有情境題時用選擇題代）＋因果鏈 1 題）。"""
        cap = getattr(self, "_shown_cap", None)
        if cap is None:
            from .questions import auto_quiz
            cap = 0
            for c in self.pack.concepts:
                quiz = len(auto_quiz(c))
                cap += len(c.points) + len(c.fog) + quiz + (len(c.scenarios) or quiz) + 1
            self._shown_cap = cap = max(cap, 1)
        return cap

    def mark_shown(self, p: Player, key: dict | None) -> None:
        """W5v：題目交給本人的那一刻，記下主題包題目的 item_id（本人私有，只在擴充房）。AI 迷霧段落、沒有 item_id
        的 key（村民與怪物追問）不記。不重複、照第一次出題的順序，超過上限丟最舊。只改記憶體：跟著既有的存檔時機寫。"""
        if not self.exp_ai or not key:
            return
        item = key.get("item_id")
        if not item or (key.get("origin") or "pack") != "pack":
            return
        shown = p.eai.get(SHOWN_KEY)
        if not isinstance(shown, list):
            shown = []
        if item in shown:
            p.eai[SHOWN_KEY] = shown
            return
        p.eai[SHOWN_KEY] = (shown + [item])[-self.shown_cap():]

    def shown_items(self, p: Player) -> frozenset:
        shown = p.eai.get(SHOWN_KEY)
        return frozenset(x for x in shown if isinstance(x, str)) if isinstance(shown, list) else frozenset()

    def _fog_origin(self, concept_id: str, key: dict) -> str:
        """迷霧題的來源（SPEC-EVENT origin）：錯句出自 AI 段落就是 ai。questions.make_question 的 key 尚未帶 origin。"""
        for seg in self.ai_fogs.get(concept_id, ()):
            if any(x.is_error and x.text == key.get("wrong_text") for x in seg.sentences):
                return "ai"
        return "pack"

    def on_ai_retry(self, request_id, attempt):
        if self._ai_open.get(request_id, ("",))[0] == FOG:
            return []                    # 開島的迷霧講法在背景產生，不讓玩家等，也不廣播 AI_STATUS
        return super().on_ai_retry(request_id, attempt)

    def _fail(self, request_id):
        if self._ai_open.get(request_id, ("",))[0] == FOG:
            self._ai_open.pop(request_id, None)        # 備案：只用主題包的迷霧講法
            return []
        return super()._fail(request_id)

    def _apply_ai(self, rid, kind, meta, result):
        if kind == FOG:
            return self._apply_fog(meta, result)
        if meta.get("talk"):
            return self._talk_ai(rid, meta, result)
        p = self.players.get(meta["user"])
        if p is None or p.current is None or p.current["encounter_id"] != meta["encounter_id"]:
            return []
        verdict = _ai_verdict(result, meta["encounter_id"])
        if verdict is None:
            return None                                 # AC-EAI-05：越界輸出（別的鍵、不在範圍的判定）→ 備案
        res, out = self._apply(p, p.current, verdict, {"judge": "ai"})
        return out + [Outbound(to_user(p.user), server_message("EXP_RESULT", res))]

    def _ai_fallback(self, rid, kind, meta):
        if kind == FOG:
            return []
        if meta.get("talk"):
            return self._talk_ai(rid, meta, None)
        p = self.players.get(meta.get("user"))
        if p is None or p.current is None or p.current["encounter_id"] != meta.get("encounter_id"):
            return []
        res, out = self._judge_auto(p, p.current)      # AI 連不上：改用自動比對，不讓玩家自評
        return out + [Outbound(to_user(p.user), server_message("EXP_RESULT", res))]

    # ------------------------------------------------------------------ 村民的「講 → 被問 → 修」（§4.2）

    def _talk_start(self, p: Player, enc, key: dict, text: str, retell: bool) -> None:
        """村民題判定後的下一步：◐／✖ 時先再講一次（只有一次），否則直接反問。"""
        zone = self.world.zone_of_z(p.z)
        peer_hint = any(q.user != p.user and q.user not in self.disconnected and self.world.zone_of_z(q.z) == zone
                        for q in self.players.values())
        base = {"encounter_id": enc.encounter_id, "zone": enc.zone, "concept_id": key["concept_id"],
                "point_id": key["point_id"], "peer_hint": peer_hint, "awaiting": None}
        name = key["answer_card"].get("name", "")
        if retell:
            p.talk = {**base, "stage": "retell", "point_name": name, "original": text,
                      "question": f"再講一次「{name}」給村民聽。", "key": key,
                      "wrongs": [m.wrong for m in self.pack.concept(key["concept_id"]).misconceptions],
                      "ai_original": text}
            return
        public, fkey = followup_question(self.pack.concept(key["concept_id"]), key["point_id"])
        p.talk = {**base, "stage": "followup", "point_name": name, "original": None, "question": public["prompt"],
                  "card": public["card"], "key": fkey, "wrongs": fkey["wrongs"], "ai_original": fkey["original"]}
        self.mark_shown(p, fkey)                         # W5v：追問帶 item_id 才記（現行沒有）
        if self.exp_ai:                                  # I-12：村民反問也是 Followup（原題，可領加成 G-7）
            fu = apprentice.Followup("original", asker="villager", card=public["card"], prompt=public["prompt"],
                                     key=fkey, bonus_eligible=True, concept_id=key["concept_id"],
                                     point_id=key["point_id"])
            p.talk["followup"] = dataclasses.asdict(fu)

    # ------------------------------------------------------------------ G08 §C 迷霧怪證據追問

    def _fog_followups_on(self) -> bool:
        return bool(self.exp_ai and self.flags.get("fog_followups"))

    def _monster_talk_start(self, p: Player, enc, key: dict) -> bool:
        """迷霧遭遇結算後的一則怪物追問（companion：apprentice.monster_followup）；沒有可問的 → False。
        只用主題包段落（origin ai 不問）；一般 ≤ 1、精英 ≤ 2；不給燈火、不重算傷害、不新增診斷。"""
        if (key.get("origin") or "pack") != "pack":
            return False
        cid = key.get("concept_id")
        try:
            concept = self.pack.concept(cid)
        except KeyError:
            return False
        seg = next((f for f in concept.fog if any(s.id == key.get("error_id") for s in f.sentences)), None)
        if seg is None:
            return False
        return self._monster_offer(p, enc, cid, seg.fog_id, [])

    def _monster_offer(self, p: Player, enc, cid: str, fog_id: str, asked: list) -> bool:
        try:
            fu = apprentice.monster_followup(self.pack, concept_id=cid, fog_id=fog_id, asked=tuple(asked))
        except Exception:                                # 內容有誤不擋遊戲
            log.exception("monster follow-up failed")
            return False
        if fu is None:
            return False
        p.talk = {"encounter_id": enc.encounter_id, "zone": enc.zone, "concept_id": cid, "point_id": "",
                  "peer_hint": False, "awaiting": None, "stage": "followup", "point_name": "", "original": None,
                  "question": fu.prompt, "card": fu.card, "key": fu.key, "wrongs": fu.key["wrongs"],
                  "ai_original": fu.key["original"], "followup": dataclasses.asdict(fu), "asker": "monster",
                  "monster_asked": [*asked, fu.key["monster_id"]]}
        self.mark_shown(p, fu.key)                       # W5v：追問帶 item_id 才記（現行沒有）
        return True

    def _talk_correction(self, t: dict) -> dict:
        """talk_result.correction：怪物追問用收尾句（推翻錯句的證據、正解與出處），其餘照 Followup.correction()。"""
        fu = followup_from(t["followup"])
        if t.get("asker") == "monster":
            c = apprentice.monster_closing(self.pack, fu)
            return {"correction": c["text"][:600], "source": c["source"]}
        return fu.correction()

    def _talk_public(self, p: Player) -> Optional[dict]:
        t = p.talk
        if t is None:
            return None
        pub = {k: t.get(k) for k in ("encounter_id", "stage", "point_name", "original", "question", "peer_hint")}
        if t.get("card"):
            pub["card"] = t["card"]
        if t.get("awaiting"):
            pub["awaiting"] = True
        if t.get("followup"):                            # I-12：Followup.public()（不含答案卡、正解、更正）
            pub["followup"] = followup_from(t["followup"]).public()
        return pub

    def _explained_mark(self, p: Player, enc_id: str, point_id) -> None:
        """W6-3（W6-R9）：伺服器送給本人這次遭遇這個重點的更正或說明 → 記在 eai_v1.explained（隨存檔，最多 200 筆）。
        一般房不記（存檔與舊版相同）。"""
        if not (self.exp_ai and point_id):
            return
        k = f"{self.world.seed}:{enc_id}:{point_id}"
        seen = [x for x in (p.eai.get(EXPLAINED_KEY) or []) if x != k]
        p.eai[EXPLAINED_KEY] = (seen + [k])[-EXPLAINED_MAX:]

    def _explained(self, p: Player, enc_id: str, point_id) -> bool:
        return bool(self.exp_ai and point_id) and \
            f"{self.world.seed}:{enc_id}:{point_id}" in (p.eai.get(EXPLAINED_KEY) or [])

    def _close_talk_followup(self, p: Player, t: dict, outcome: str, followed_explanation: bool = False) -> None:
        """I-12／H-6：村民反問關閉 → 學徒文字略過計數、followup_offered（只本人；舊路徑，事件併入下一筆交易）。"""
        if not t.get("followup"):
            return
        ev = apprentice.close_followup(p.eai, followup_from(t["followup"]), outcome)
        extra = {"followed_explanation": True} if followed_explanation else {}   # W6-3：只在 true 時寫（練習、不評量）
        self._buffer_event(p, ev.verb, encounter_id=t["encounter_id"], **ev.fields, **extra)

    def _on_exp_talk(self, user, pl) -> tuple[dict, list[Outbound]]:
        p = self._player(user)
        t = p.talk
        if t is None or t["encounter_id"] != pl.encounter_id or t["stage"] != pl.stage:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not at this step")
        if t.get("lab_followup"):                       # I-12：實驗的學徒追問卡（LabPlan）
            return self._lab_talk_followup(p, t, pl)
        fu = followup_from(t["followup"]) if t.get("followup") else None
        choice_id = getattr(pl, "choice_id", None)      # G01 的 ExpTalkPayload.choice_id（I-12）
        if pl.skip:                                     # 先不回答；判定中也可以先離開（uxredesign R3），之後回來的 AI 結果丟掉
            p.talk = None
            if fu is None:
                return {}, [self._state_msg(p)]
            self._close_talk_followup(p, t, "skipped")
            self._saves.append((p.user, p.save()))
            return {"talk_result": {"encounter_id": t["encounter_id"], "stage": t["stage"], "skipped": True,
                                    "point_name": t["point_name"], "correction": self._talk_correction(t), "lights": 0,
                                    "talk": None}}, [self._state_msg(p)]
        if t.get("awaiting"):
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "waiting for the result")
        if fu is not None:
            choice_verdict = check_followup_answer(fu, pl.text, choice_id)
            if choice_verdict is not None:              # 點選式：grade_choice，不走 AI
                t["text"] = next(ch["text"] for ch in fu.choices if ch["choice_id"] == choice_id)
                self.first_action_buffered(p, self.world.encounters[t["encounter_id"]].kind)
                res, out = self._talk_apply(p, choice_verdict, {"judge": "choice"})
                return {"talk_result": res}, out
        elif choice_id is not None:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "choice_id only answers a choice follow-up")
        t["text"] = pl.text.strip()
        self.first_action_buffered(p, self.world.encounters[t["encounter_id"]].kind)
        key = t["key"]
        if self.judge == "ai" and t.get("asker") != "monster":   # G08：怪物追問的文字一律自動比對（不叫 AI）
            t["awaiting"] = "ai"
            t["rid"] = self._request(VERIFY, {"items": [{"key": f"talk:{t['encounter_id']}", "concept_id": key["concept_id"],
                                              "point_id": key["point_id"], "chain": False, "text": t["text"],
                                              "why_wrong": None, "original": t.get("ai_original"),
                                              "point_content": key["answer_card"]["content"]}]},
                          {"user": user, "encounter_id": t["encounter_id"], "talk": t["stage"]})
            return {"pending": "ai"}, []
        res, out = self._talk_auto(p)
        return {"talk_result": res}, out

    def _talk_auto(self, p: Player) -> tuple[dict, list[Outbound]]:
        t = p.talk
        judge = judge_followup if t["stage"] == "followup" else judge_talk
        verdict, reason = judge(t.get("text", ""), t["key"]["answer_card"], t["wrongs"])
        return self._talk_apply(p, verdict, {"judge": "auto", "feedback": reason})

    def _talk_ai(self, rid: str, meta: dict, result: Optional[dict]) -> list[Outbound]:
        p = self.players.get(meta.get("user"))
        t = p.talk if p is not None else None
        if t is None or not t.get("awaiting") or t.get("rid") != rid:      # 只認這一次送出的請求（舊的結果丟掉）
            return []
        if result is None:                              # AI 連不上：改用自動比對
            res, out = self._talk_auto(p)
        else:
            verdict = _ai_verdict(result, f"talk:{t['encounter_id']}")
            if verdict is None:
                return None                             # AC-EAI-05：越界輸出 → 備案（自動比對）
            res, out = self._talk_apply(p, verdict, {"judge": "ai"})
        return out + [Outbound(to_user(p.user), server_message("EXP_TALK", res))]

    def _talk_apply(self, p: Player, verdict: str, detail: dict) -> tuple[dict, list[Outbound]]:
        """再講一次：不給燈火、不扣體力、不算完成；講對時記為已修正。反問：答對燈火 +1，答錯不扣分。"""
        t = p.talk
        t["awaiting"] = None
        t["rid"] = None
        key, stage = t["key"], t["stage"]
        out: list[Outbound] = []
        gained, leveled = 0, False
        # 反問加成：每位村民每次登島最多一次；不算進區域燈火，所以不影響關主的開門條件（§4.2、§5）
        bkey = villagers.bonus_key(self, t["encounter_id"])     # w4-rulings G-6：有 npc_id 的村民以 npc_id 計
        monster = t.get("asker") == "monster"
        explained = (stage == "followup" and verdict == "ok" and not monster
                     and self._explained(p, t["encounter_id"], key.get("point_id")))   # W6-3（W6-R9）
        if stage == "followup" and verdict == "ok" and bkey not in p.talk_bonus and not monster and not explained:
            p.talk_bonus.add(bkey)
            gained, leveled, out = self._award(p, TALK_BONUS, None)
            out = list(out)
        repaired = stage == "retell" and verdict == "ok"
        entry = {"encounter_id": t["encounter_id"], "kind": "monster" if monster else "villager", "qtype": stage, "concept_id": key["concept_id"],
                 "point_id": key["point_id"], "prompt": t["question"], "answer": t["text"], "level": None,
                 "verdict": verdict, "lights": gained, "hp_loss": 0, "correction": key.get("correction"),
                 "source": key.get("source", ""), "original": t.get("original"), "repaired": repaired}
        p.log.append(entry)
        p.talks.append({**entry, "after": len(p.visit)})   # after：排在這一趟第幾題之後（學習紀錄依時間排序）
        result = {"encounter_id": t["encounter_id"], "stage": stage, "verdict": verdict, "detail": detail,
                  "text": t["text"], "original": t.get("original"), "point_name": t["point_name"],
                  "correction": key.get("correction"), "source": key.get("source", ""), "lights": gained,
                  "repaired": repaired}
        if leveled:
            result["level_up"] = p.level
        if explained:
            result["followed_explanation"] = True        # W6-3：看過說明之後答對（只本人；lights 0、沒有加成）
        if stage == "retell" and result["correction"]:
            self._explained_mark(p, t["encounter_id"], key.get("point_id"))
        if stage == "followup" and t.get("followup"):   # I-12：答錯才帶更正物件；關閉時寫 followup_offered
            result["correction"] = (self._talk_correction(t) if monster
                                    else followup_from(t["followup"]).correction() if verdict != "ok" else None)
            self._close_talk_followup(p, t, "answered", followed_explanation=explained)
        if stage == "retell":
            enc = self.world.encounters[t["encounter_id"]]
            self._talk_start(p, enc, key, t["text"], retell=False)
        else:
            p.talk = None
            if monster:                                  # 精英怪：答完才給第 2 則（略過、離開即結束）
                enc = self.world.encounters[t["encounter_id"]]
                self._monster_offer(p, enc, key["concept_id"], key["fog_id"], t["monster_asked"])
        result["talk"] = self._talk_public(p)
        out.append(self._state_msg(p))
        self._saves.append((p.user, p.save()))
        return result, out

    # ------------------------------------------------------------------ 計分與結果

    def _release(self, p: Player) -> list[Outbound]:
        cur, p.current = p.current, None
        if self.is_coop(cur):                           # 集合、合作關主戰、拼圖遺跡：由 coop 處理（含 busy）
            return self._coop_detach(p.user, cur)
        if cur and self.busy.get(cur["encounter_id"]) == p.user:
            del self.busy[cur["encounter_id"]]
            return [Outbound(ALL, server_message("EXP_ENCOUNTER_UPDATE", {"encounter_id": cur["encounter_id"], "busy_by": None}))]
        return []

    def _count(self, p: Player, key: str, n: int = 1) -> None:
        p.counts[key] = p.counts.get(key, 0) + n

    def _apply(self, p: Player, cur: dict, verdict: str, detail: dict) -> tuple[dict, list[Outbound]]:
        enc = self.world.encounters[cur["encounter_id"]]
        level, key, qtype = cur["level"], cur["key"], cur["qtype"]
        first_try = p.attempts.get(enc.encounter_id, 0) == 0
        p.attempts[enc.encounter_id] = p.attempts.get(enc.encounter_id, 0) + 1
        cur["awaiting"] = None
        if qtype == "chain":
            self.boss_record_solution(p, cur)            # W5h：因果鏈結算會揭示完整順序（之後同組組句不算未見）
        delta = lights_delta(level, verdict)
        if cur.get("hint_used"):
            delta = min(delta, HINT_CAP)
        hp_loss = HP_LOSS[level] if verdict == "wrong" else 0
        origin = (key.get("origin") or "pack") if qtype == "fog" else None
        if origin == "ai" and self.exp_ai:               # SPEC-AI §1.1 第 6 條：擴充房 AI 段落答錯不扣燈火、不扣體力
            delta, hp_loss = max(0, delta), 0
        charm_used = False
        if (hp_loss or delta < 0) and cur.get("use_charm") and p.items["charm"] > 0:   # 護符：這一題不扣體力也不扣燈火
            p.items["charm"] -= 1
            hp_loss, delta, charm_used = 0, 0, True
        zone = enc.zone if enc.zone >= 0 else len(self.world.zones)
        gained, leveled, shared_out = self._award(p, delta, zone)
        p.hp = max(0, p.hp - hp_loss)
        success = verdict == "ok"
        entry = {"encounter_id": enc.encounter_id, "kind": enc.kind, "qtype": qtype, "concept_id": key.get("concept_id"),
                 "point_id": key.get("point_id"), "prompt": self._prompt_text(cur), "answer": cur.get("text") or cur.get("answer_text"),
                 "level": level, "verdict": verdict, "lights": gained, "hp_loss": hp_loss,
                 "correction": key.get("correction"), "source": key.get("source", "")}
        if origin is not None:                             # SPEC-AI §1.1 第 1 條：來源跟著段落進日誌與本趟紀錄
            entry["origin"] = origin
        if cur.get("answer_kind") == "compose":            # G08 A.3：組句只算操作推理（stats 只進 by_concept）
            entry["answer_kind"] = "compose"
        p.log.append(entry)
        p.visit.append({**entry, "calibration": calibration_points(level, success)})
        result = {"encounter_id": enc.encounter_id, "verdict": verdict, "detail": detail, "lights": gained,
                  "hp_loss": hp_loss, "charm_used": charm_used, "correction": key.get("correction"),
                  "source": key.get("source", ""), "reward": None, "completed": False}
        if origin is not None:
            result["origin"] = origin
        if leveled:
            result["level_up"] = p.level
        if result["correction"] and enc.kind == "villager" and "battle" not in cur:
            self._explained_mark(p, enc.encounter_id, key.get("point_id"))   # W6-3：這張結果卡送出了更正（村民才有反問）
        # 錯題（押 2–3 答錯）
        if verdict == "wrong" and level >= 2 and cur.get("mistake") is None and origin != "ai":   # §1.1 第 2 條
            add_mistake(p, {"concept_id": key["concept_id"], "point_id": key["point_id"],
                            "prompt": entry["prompt"], "wrong": entry["answer"] if qtype == "talk" else None,
                            "correction": key.get("correction"), "source": key.get("source", ""), "level": level})
        out: list[Outbound] = list(shared_out)
        if "battle" in cur:
            if self.exp_ai and cur.get("boss_mode"):
                self.boss_answered_event(p, cur, verdict, detail)      # G08：answered {path: boss}
            out += self._battle_round(p, cur, verdict, level, result)
        else:
            out += self._encounter_outcome(p, cur, enc, verdict, first_try, result)
        probe = False
        if cur.get("lab_text") and qtype == "talk":
            # P25：文字首答 → done／variant、answered 事件；結果只給作答者，帶這次是否提供探針（SPEC-PROTO）
            probe = bool(self.lab_text_settled(p, cur, verdict, detail))
            result["probe_available"] = probe
        if "battle" not in cur and enc.kind == "villager" and p.hp > 0 and not probe:
            # 講完之後：再講一次（◐／✖）或村民反問（§4.2）。SPEC-JOURNEY §1、w4-rulings X-1／X-2：
            # 探針優先，提供探針時這次不再插入反問
            self._talk_start(p, enc, key, cur.get("text", ""), retell=verdict != "ok")
            result["talk"] = self._talk_public(p)
        if ("battle" not in cur and enc.kind == "monster" and qtype == "fog" and p.hp > 0 and p.talk is None
                and self._fog_followups_on() and self._monster_talk_start(p, enc, key)):
            result["talk"] = self._talk_public(p)        # G08 §C：結算、釋放之後才追問（只本人）
        if "battle" not in cur and not cur.get("lab_text") and p.hp > 0:   # I-13／H-8：學徒主動示範（只本人）
            out += self._explore_demo(p, cur, key)
        if p.hp <= 0:
            out += self._knock_out(p, result)
        elif "battle" not in cur and result.get("completed"):          # 導演觸發點：完成遭遇
            out += self.direct_for(p, "encounter_done", enc.concept_id)
        elif "battle" not in cur and p.current is None and p.talk is None:   # 沒完成、已放開：回到自由探索
            out += self.direct_for(p, "free_explore", enc.concept_id)
        out.append(self._state_msg(p))
        self._saves.append((p.user, p.save()))
        return result, out

    def _award(self, p: Player, delta: int, zone: Optional[int]) -> tuple[int, bool, list[Outbound]]:
        """加減燈火（不會低於 0；等級照拿過的最高燈火算，不會降級）。回傳（實際變化、是否升等、全島共同燈火的訊息）。
        zone 是 None 時不算進區域燈火（反問加成，§4.2：不影響開門條件）。"""
        level_before = p.level
        before = p.lights
        p.lights = max(0, p.lights + delta)
        actual = p.lights - before
        p.peak = max(p.peak, p.lights)
        p.visit_lights += actual
        if zone is not None:
            p.zone_lights[zone] = max(0, p.zone_lights.get(zone, 0) + actual)
        leveled = p.level > level_before
        if leveled:
            p.hp = min(p.hp_max, p.hp + 1)
        cur = p.current
        if self.exp_ai and actual and cur and isinstance(cur.get("battle"), dict) and cur["battle"].get("battle_id"):
            gained = cur["battle"].setdefault("xp", {})  # W6-D2：這一場的燈火變化（跨重啟累計，隨快照）
            gained[p.user] = gained.get(p.user, 0) + actual
        if self.exp_ai and actual > 0 and cur and isinstance(cur.get("battle"), dict):
            cur["battle"]["shared_pending"] = cur["battle"].get("shared_pending", 0) + actual   # SYNC §9.2
            return actual, leveled, []
        return actual, leveled, (self._shared_add(actual) if actual > 0 else [])

    # ------------------------------------------------------------------ 全島共同燈火（§7.1）

    def shared_public(self) -> dict:
        nxt = SHARED_GOALS[self.shared_reached] if self.shared_reached < len(SHARED_GOALS) else None
        return {"total": self.shared_total, "goals": list(SHARED_GOALS), "reached": self.shared_reached, "next": nxt}

    def _shared_add(self, n: int) -> list[Outbound]:
        """島上任何人拿到燈火，都加進全島共同燈火；每到一個里程碑，島上每個在線的人得到一個燈塔提示。"""
        self.shared_total += n
        out: list[Outbound] = []
        milestone = None
        while self.shared_reached < len(SHARED_GOALS) and self.shared_total >= SHARED_GOALS[self.shared_reached]:
            milestone = SHARED_GOALS[self.shared_reached]
            self.shared_reached += 1
            for q in self.players.values():
                if q.user in self.disconnected:
                    continue
                q.items["hint"] = min(ITEM_MAX, q.items["hint"] + 1)
                out.append(self._state_msg(q))
                self._saves.append((q.user, q.save()))
        payload = self.shared_public()
        if milestone is not None:
            payload = {**payload, "milestone": milestone, "reward": {"item": "hint"}}
        return [Outbound(ALL, server_message("EXP_SHARED", payload))] + out

    def _prompt_text(self, cur: dict) -> str:
        q = cur.get("question") or (cur.get("public") or {}).get("question") or {}
        if q.get("prompt"):
            return q["prompt"]
        if q.get("sentences"):
            return " ".join(s["text"] for s in q["sentences"])
        return ""

    def _encounter_outcome(self, p, cur, enc, verdict, first_try, result) -> list[Outbound]:
        out: list[Outbound] = []
        if enc.kind == "scholar":
            if verdict == "ok":
                for m in p.mistakes:
                    if m["id"] == cur.get("mistake"):
                        m["repaired"] = True
                p.hp = min(p.hp_max, p.hp + SCHOLAR_HEAL)
                result["reward"] = {"heal": SCHOLAR_HEAL}
                self._count(p, "repairs_ok")
            out += self._release(p)
            return out
        if verdict != "ok":
            out += self._release(p)
            return out
        p.done.add(enc.encounter_id)
        result["completed"] = True
        if enc.kind == "villager":
            p.items["hint"] = min(ITEM_MAX, p.items["hint"] + 1)
            result["reward"] = {"item": "hint"}
            if first_try:
                self._count(p, "points_first_ok")
        elif enc.kind == "monster" and first_try:
            self._count(p, "flag_hits")
        elif enc.kind == "cliff" and cur.get("helper"):   # 幫忙修已經修好過的遺跡：有燈火，沒有遺跡獎勵（§4.1）
            pass
        elif enc.kind == "cliff":
            if enc.zone not in p.ruin_zones:            # 這一區第一次修好遺跡：上限 +1，新的一格直接補滿
                p.ruin_zones.add(enc.zone)
                p.hp = min(p.hp_max, p.hp + RUIN_HP)
                result["reward"] = {"hp_max": RUIN_HP}
            else:                                       # 這一區已經拿過加成（之前的島）：改補體力
                p.hp = min(p.hp_max, p.hp + FLOWER_HEAL)
                result["reward"] = {"heal": FLOWER_HEAL}
            if first_try:
                self._count(p, "chain_ok")
        elif enc.kind == "flower":
            p.hp = min(p.hp_max, p.hp + FLOWER_HEAL)
            result["reward"] = {"heal": FLOWER_HEAL}
        elif enc.kind == "chest":
            item = CHEST_REWARDS[p.chest_count % len(CHEST_REWARDS)]
            p.chest_count += 1
            p.items[item] = min(ITEM_MAX, p.items[item] + 1)
            result["reward"] = {"item": item}
        out += self._release(p)
        out.append(Outbound(to_user(p.user), server_message("EXP_ENCOUNTER_UPDATE", {
            "encounter_id": enc.encounter_id, "completed": True})))
        return out

    def _knock_out(self, p: Player, result: dict) -> list[Outbound]:
        """體力歸零：回到這一區的入口，體力回滿；拿到的東西都保留。"""
        out = self._release(p)
        zone = min(self.world.zone_of_z(p.z), len(self.world.zones) - 1)
        p.x, p.z = self.world.zones[zone].entrance
        p.hp = p.hp_max
        result["knocked_out"] = {"x": p.x, "z": p.z}
        return out + [self._broadcast_pos(p)]

    def _clear(self, p: Player) -> list[Outbound]:
        p.cleared = True
        exp = self.exploration(p)
        cal = [v["calibration"] for v in p.visit] or [0]
        stars = 1 + int(exp["done"] >= 0.7 * exp["total"]) + int(sum(cal) / len(cal) >= 1.5)
        self._count(p, "expedition_three_star", int(stars == 3))
        p.counts["stars"] = stars
        payload = {"stars": stars, "exploration": exp, "lights": p.lights, "level": p.level,
                   "log": p.log[-200:], "mistakes": [m for m in p.mistakes if not m.get("repaired")],
                   "feedback": self.feedback(p)}
        if self.exp_ai:                                   # SPEC-EXP-LEARN：EXP_CLEAR 帶本趟的 analysis
            payload["analysis"] = self.analysis_for(p)
            recap = self.recap_for(p, final=True)            # W5-19：EXP_CLEAR 才有下一步
            if recap is not None:                         # G10（AC-JNY-08）：本人事實的回顧
                payload["recap"] = recap
        return [Outbound(to_user(p.user), server_message("EXP_CLEAR", payload))]

    # ------------------------------------------------------------------ 學習紀錄（Hub 寫入資料庫）

    def _visit_report(self, p: Player) -> dict:
        by_concept: dict[str, list] = {}
        for v in p.visit:
            if v["qtype"] not in ("talk", "peer") or not v.get("concept_id") or v.get("answer_kind") == "compose":
                continue                                 # G08：組句不算講解的重點掌握
            by_concept.setdefault(v["concept_id"], []).append({
                "point_id": v["point_id"], "bet": v["level"], "success": v["verdict"] == "ok",
                "wrong_text": v["answer"], "correction": v["correction"], **self._point_extra(v)})
        # 非重點題（拆、因果、快問、應用）押 2–3 答錯：也進錯題本（對應到最接近的重點）
        for v in p.visit:
            if ((v["qtype"] not in ("talk", "peer") or v.get("answer_kind") == "compose")
                    and v["verdict"] == "wrong" and v["level"] >= 2 and v.get("concept_id")):
                by_concept.setdefault(v["concept_id"], []).append({
                    "point_id": v["point_id"], "bet": v["level"], "success": False,
                    "wrong_text": v["prompt"][:120], "correction": v["correction"], **self._point_extra(v)})
        concepts = [{"concept_id": cid, "chapter_id": self.chapter_of.get(cid, ""), "points": pts}
                    for cid, pts in by_concept.items()]
        counts = {k: v for k, v in p.counts.items() if isinstance(v, int) and k != "stars"}
        keep = ("kind", "qtype", "concept_id", "prompt", "answer", "level", "verdict", "lights", "hp_loss", "correction", "source")
        # 學習歷程裡看得到這一趟的每一題；再講一次與反問（§4.2）依時間插在它接著的那一題後面
        rows = [(i, 0, {**{k: v.get(k) for k in keep}, **({"origin": v["origin"]} if v.get("origin") else {})})
                for i, v in enumerate(p.visit)]
        rows += [(t["after"] - 1, 1, {k: t.get(k) for k in keep + ("original", "repaired")}) for t in p.talks]
        log = [r for _, _, r in sorted(rows, key=lambda x: (x[0], x[1]))][-LOG_MAX:]
        xp = max(0, p.visit_lights + p.carried_xp)      # W6-D2：加上重啟前這一場已結算回合的燈火（只算一次）
        report = {"mode": self.mode, "stars": p.counts.get("stars", 0) if p.cleared else 0, "xp": xp,
                  "concepts": concepts,
                  # SPEC-AI §1.1 第 2 條：AI 段落的作答不進校準（一般房也適用；徽章用這份清單）
                  "calibration": [v["calibration"] for v in p.visit if v.get("origin") != "ai"],
                  "flags": list(p.counts.get("boss_bet3", [])), "counts": counts, "log": log,
                  "expedition": {"pack_id": self.pack.pack_id, "cleared": p.cleared, "answers": len(p.visit),
                                 "exploration": self.exploration(p), "feedback": self.feedback(p)},
                  # SPEC-EXP-LEARN §5.1（#74）：新報告一律帶版本與不截斷的統計摘要
                  "summary_version": SUMMARY_VERSION, "stats": build_stats(p.visit)}
        if self.exp_ai:
            # ADR-0001 §10：visit_id 是 session_results 的 guard；events 由 Hub 取出交給 record_report(evidence=)
            report["visit_id"] = p.visit_id
            report["events"] = self._visit_events(p)
            if not p.visit:                              # §5.2：有事件、沒有作答 → 參與摘要
                report.update(kind="participation", xp=max(0, p.carried_xp), stars=0, concepts=[])
        return report

    def _point_extra(self, v: dict) -> dict:
        """learning W2：報告的每個重點帶 verdict、origin。只在擴充房加，一般房報告維持原樣。"""
        if self.exp_ai:
            return {"verdict": v["verdict"], "origin": v.get("origin", "pack")}
        return {"origin": "ai"} if v.get("origin") == "ai" else {}      # SPEC-AI §1.1 第 2 條：一般房也標 AI 練習

    def _visit_events(self, p: Player) -> list[dict]:
        seen, out = set(), []
        for e in p.events_mem:
            k = (e["username"], e["event_id"])
            if k not in seen and e.get("visit_id") == p.visit_id:
                seen.add(k)
                out.append(dict(e))
        return out

    def feedback(self, p: Player) -> list[str]:
        """這一趟的說明性回饋（§9；Hattie & Timperley, 2007；Deci et al., 1999）：
        不只給燈火，而是用一兩句話說明每個概念的信心和結果對不對得上、下一步可以做什麼。不評價人。"""
        by: dict[str, list] = {}
        for v in p.visit:
            if v.get("concept_id"):
                by.setdefault(v["concept_id"], []).append(v)
        order = {c.concept_id: i for i, c in enumerate(self.pack.concepts)}
        lines: list[str] = []
        for cid in sorted(by, key=lambda c: order.get(c, 99)):
            vs = by[cid]
            try:
                title = self.pack.concept(cid).title
            except (KeyError, ValueError, StopIteration):
                title = cid
            n, ok = len(vs), sum(v["verdict"] == "ok" for v in vs)
            sure_wrong = sum(v["verdict"] == "wrong" and v["level"] == 3 for v in vs)
            unsure_ok = sum(v["verdict"] == "ok" and v["level"] == 1 for v in vs)
            sure_ok = sum(v["verdict"] == "ok" and v["level"] == 3 for v in vs)
            if sure_wrong:
                lines.append(f"{title}：有 {sure_wrong} 題選信心 3 卻答錯，這是最值得重看的地方；下次沒把握可以先選 2。")
            elif unsure_ok >= 2:
                lines.append(f"{title}：有 {unsure_ok} 題選信心 1 卻答對，你懂的比自己以為的多，可以試著選高一點。")
            elif sure_ok >= 2 and ok == n:
                lines.append(f"{title}：信心 3 的 {sure_ok} 題全部答對，你很清楚自己懂這個概念。")
            elif n >= 3 and ok / n < 0.5:
                lines.append(f"{title}：答對 {ok}／{n} 題，這個概念還不穩，可以多找村民練習講解。")
            else:
                lines.append(f"{title}：答對 {ok}／{n} 題，信心和結果大致相符。")
        if p.visit:
            cal = sum(v["calibration"] for v in p.visit) / len(p.visit)
            lines.append(f"整趟的信心校準平均 {cal:.1f}：" + ("你選的信心和結果很一致。" if cal >= 1.5
                         else "平均 ≥ 1.5 就能拿到「信心選得準」那顆星。"))
        open_m = sum(1 for m in p.mistakes if not m.get("repaired"))
        if open_m:
            lines.append(f"還有 {open_m} 題錯題，可以到村莊找老學者重講。")
        return lines

    def learning_report(self) -> dict[str, dict]:
        return {}

    def replay_data(self) -> dict:
        return {"mode": self.mode}


# ---------------------------------------------------------------------- W6-P1：關主戰的明確標記（SPEC-EXP-SYNC §9.5）
#
# Hub 呼叫的每個會改狀態的入口都包一層：前後碰到的關主戰記進 _boss_marked（boss_dirty 只替這些算指紋）。
# 以使用者為主的入口標記這個人所在的戰鬥；計時器只在關主戰的截止時刻到了才標記全部；AI 結果標記全部。
# EXP_MOVE 不標記：身上有遭遇時移動是 no-op（_on_exp_move），不會碰到戰鬥。

def _install_boss_marking(cls) -> None:
    def by_user(name):
        orig = getattr(cls, name)

        @functools.wraps(orig)
        def wrapped(self, user, *a, **kw):
            return self._boss_around(user, lambda: orig(self, user, *a, **kw))
        setattr(cls, name, wrapped)

    def by_all(name):
        orig = getattr(cls, name)

        @functools.wraps(orig)
        def wrapped(self, *a, **kw):
            return self._boss_around(None, lambda: orig(self, *a, **kw))
        setattr(cls, name, wrapped)

    for name in ("add_player", "remove_player", "on_disconnect", "on_reconnect", "resync", "on_grace_expired",
                 "on_leave"):
        by_user(name)
    for name in ("on_timer_giveup", "on_ai_result", "on_ai_failed", "on_ai_retry"):
        by_all(name)

    handle = cls.handle

    @functools.wraps(handle)
    def handle_w(self, user, msg_type, payload):
        if msg_type == "EXP_MOVE":
            return handle(self, user, msg_type, payload)
        return self._boss_around(user, lambda: handle(self, user, msg_type, payload))
    cls.handle = handle_w

    on_timer = cls.on_timer

    @functools.wraps(on_timer)
    def on_timer_w(self, now):
        if self.exp_ai and self.battles:
            ds = (self.boss_next_deadline(), self.boss_offline_next_deadline(), self.boss_absent_next_deadline())
            if any(d is not None and d <= now for d in ds):
                return self._boss_around(None, lambda: on_timer(self, now))
        return on_timer(self, now)
    cls.on_timer = on_timer_w

    restore = cls.boss_restore

    @functools.wraps(restore)
    def restore_w(self, snap, user):
        out = restore(self, snap, user)
        self._boss_touch({snap.get("encounter_id")} if isinstance(snap, dict) else set())
        return out
    cls.boss_restore = restore_w


_install_boss_marking(ExpeditionGame)
