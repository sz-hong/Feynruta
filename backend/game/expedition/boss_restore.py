"""W6-1（裁定 W6-R1～R6；SPEC-EXP-SYNC §9.5）：擴充房關主戰的快照與還原。

介面（backend-core 儲存，內容不透明）：
- `boss_dirty`：狀態變了的關主戰 encounter_id。每次讀取時比對各場的狀態指紋，變了就 `rev + 1` 並加入；
  backend-core 提交後自己 `difference_update`。一般房永遠是空集合。
- `boss_snapshot(eid)`：純 JSON，純讀取（不加 rev、不抽亂數）。時間存成剩餘秒數（相對於呼叫當下）。
- `boss_restore(snapshot, user)`：第一次重建戰鬥，之後每位登島的成員各接回一次；回傳本人的副本（`restored: true`）。
- `boss_flush()`：緩衝中的事件包成 LabPlan；只在 apply 清空（提交失敗時下次重給同一批）。

快照只交給 backend-core 存放；內容不進任何廣播、log 或別人的 REST（W6-R5）。
"""
from __future__ import annotations

import copy
import hashlib
import json
import random

from shared.protocol import server_message

from ..base import ALL, Outbound, to_user
from ..plan import LabPlan

SNAP_V = 1
_CUR_SKIP = ("battle",)
_B_SKIP = ("rng", "xp_base")
_BIG = frozenset({"public", "question", "key", "free_question", "compose_question", "compose_answers", "compose_meta"})


class BossRestoreRefused(LookupError):
    """這位玩家現在不能接回這一場（已離開、被擊倒、正在別的遭遇），但戰鬥本身還能給其他成員：
    刻意不是 ValueError，backend-core 放開認領、保留該列（ValueError 才刪列）。在任何狀態改變之前拋出。"""


def _jsonable(x):
    return json.loads(json.dumps(x, ensure_ascii=False, default=_no_json))


def _no_json(o):
    if isinstance(o, (set, frozenset, tuple)):
        return sorted(o) if isinstance(o, (set, frozenset)) else list(o)
    raise TypeError(f"boss snapshot: {type(o).__name__} is not JSON")


class BossSnapshotMixin:
    # ------------------------------------------------------------------ dirty

    @property
    def boss_dirty(self) -> set:
        d = self.__dict__.setdefault("_boss_dirty", set())
        if self.exp_ai:
            self._boss_scan()
        return d

    @boss_dirty.setter
    def boss_dirty(self, value) -> None:                     # 子類別（測試替身）可以換成自己的集合
        self.__dict__["_boss_dirty"] = value

    def _boss_scan(self) -> None:
        seen: dict = self.__dict__.setdefault("_boss_seen", {})
        over: dict = self.__dict__.setdefault("_boss_over", {})
        d = self.__dict__.setdefault("_boss_dirty", set())
        for eid, (bid, _fp, rev) in list(seen.items()):
            b = self.battles.get(eid)
            if b is None or b.get("battle_id") != bid:
                over[eid] = (bid, rev + 1)
                d.add(eid)
                del seen[eid]
        for eid, b in self.battles.items():
            if not b.get("battle_id"):
                continue
            fp = self._boss_fingerprint(b)
            old = seen.get(eid)
            if old is None or old[1] != fp:
                b["rev"] = b.get("rev", 0) + (0 if old is None else 1)
                seen[eid] = (b["battle_id"], fp, b["rev"])
                over.pop(eid, None)
                d.add(eid)

    def _boss_fingerprint(self, b: dict) -> str:
        """回合狀態全文＋每人本人狀態的小欄位；題目、答案鍵、組句卡這類大物件只比身分（出題、換題都換新物件）。
        讀一次約幾十微秒，Hub 每次派送讀數次（含移動）。"""
        cur_fp = []
        for u in b["members"]:
            p = self.players.get(u)
            cur = p.current if p is not None else None
            if not cur or cur.get("battle") is not b:
                cur_fp.append(None)
                continue
            small, big = {}, []
            for k, v in cur.items():
                if k in _BIG:
                    big.append((k, id(v)))
                elif k not in _CUR_SKIP:
                    small[k] = v
            big.append(("public.question", id((cur.get("public") or {}).get("question"))))
            cur_fp.append((small, big))
        raw = ({k: v for k, v in b.items() if k not in _B_SKIP and k != "rev"}, cur_fp)
        return hashlib.blake2b(repr(raw).encode(), digest_size=16).hexdigest()

    # ------------------------------------------------------------------ snapshot

    def boss_snapshot(self, eid: str) -> dict:
        b = self.battles.get(eid)
        if b is None or not b.get("battle_id") or b["over"]:
            bid, rev = (self.__dict__.get("_boss_over") or {}).get(eid, (None, 0))
            return {"v": SNAP_V, "battle_id": bid, "encounter_id": eid, "rev": rev, "over": True}
        from ...packs.loader import pack_revision
        now = self.clock()
        body = {k: copy.deepcopy(v) for k, v in b.items() if k not in _B_SKIP}
        if body.get("wait_since") is not None:                # 在扣的額度：存剩下的（停機不算）
            body["wait_left"] = max(0.0, body["wait_left"] - (now - body["wait_since"]))
        body["wait_since"] = None
        for m in (body.get("modes") or {}).values():
            for k in ("sent_at", "ready_at"):
                if m.get(k) is not None:
                    m[k] = m[k] - now                         # 相對於快照當下（還原時加上載入完成的時刻）
        body["absent"] = {u: t - now for u, t in (body.get("absent") or {}).items()}
        players = {}
        for u in b["members"]:
            p = self.players.get(u)
            cur = p.current if p is not None else None
            if cur and cur.get("battle") is b:
                players[u] = {k: v for k, v in cur.items() if k not in _CUR_SKIP}
            elif u in (self.__dict__.get("_boss_cur_absent") or {}).get(b["battle_id"], {}):
                players[u] = self._boss_cur_absent[b["battle_id"]][u]    # 還原後還沒回來的人：原樣保留
        rng = b.get("rng") or self.rng
        st = rng.getstate()
        return _jsonable({"v": SNAP_V, "battle_id": b["battle_id"], "encounter_id": eid, "pack_id": self.pack.pack_id,
                          "pack_revision": pack_revision(self.pack), "members": list(b["alive"]),   # 只給還在場的人認領
                          "rev": b.get("rev", 0), "over": False, "battle": body, "players": players,
                          "rng": [st[0], list(st[1]), st[2]]})

    # ------------------------------------------------------------------ restore

    def boss_restore(self, snap: dict, user: str) -> list[Outbound]:
        from ...packs.loader import pack_revision
        if not isinstance(snap, dict) or snap.get("v") != SNAP_V or snap.get("over"):
            raise ValueError("unknown or ended boss snapshot")
        if snap.get("pack_revision") != pack_revision(self.pack) or snap.get("pack_id") != self.pack.pack_id:
            raise ValueError("pack revision differs")
        if user not in (snap.get("members") or ()) or user not in self.players:
            raise ValueError("not a member")
        eid = snap["encounter_id"]
        enc = self.world.encounters.get(eid)
        body = snap["battle"]
        if enc is None or (enc.ref.get("concept_ids") or [enc.concept_id]) != body.get("concept_ids"):
            raise ValueError("encounter differs")
        b = self.battles.get(eid)
        out: list[Outbound] = []
        if b is None:
            if eid in self.opened or eid in self.busy:
                raise ValueError("boss busy or opened here")
            p = self.players[user]                           # 先全部檢查，才改狀態（認領中的列不因這個人被刪）
            if user not in (body.get("alive") or ()) or user not in (snap.get("players") or {}):
                raise BossRestoreRefused("not in the battle any more")
            if p.current is not None:
                raise BossRestoreRefused("player is busy")
            b = self._boss_rebuild(snap)
            out.append(Outbound(ALL, server_message("EXP_ENCOUNTER_UPDATE", {"encounter_id": eid,
                                                                             "busy_by": self.busy[eid]})))
        elif b.get("battle_id") != snap["battle_id"]:
            raise ValueError("another battle is in progress")
        return out + self._boss_attach(b, user)

    def _boss_rebuild(self, snap: dict) -> dict:
        now = self.clock()
        b = copy.deepcopy(snap["battle"])
        for m in (b.get("modes") or {}).values():
            for k in ("sent_at", "ready_at"):
                if m.get(k) is not None:
                    m[k] = now + m[k]
        b["round_base"] = tuple(b["round_base"]) if b.get("round_base") else None
        if b["round_base"] is None:
            b.pop("round_base")
        r = random.Random()
        st = snap["rng"]
        r.setstate((st[0], tuple(st[1]), st[2]))
        b["rng"] = r                                         # 這一場之後的抽題用自己的亂數（照快照接著抽）
        b["wait_since"] = None
        b["rev"] = snap.get("rev", 0)
        b["xp"] = {u: int(n) for u, n in (b.get("xp") or {}).items() if isinstance(n, (int, float))}   # 舊快照：0
        b["xp_base"] = dict(b["xp"])                         # W6-D2：之前的程序已拿到、還沒寫進報告的部分
        grace = float(self.grace_sec)
        b["absent"] = {u: now + grace for u in b["alive"]}   # 還沒回來的成員：從認領起算寬限（§9.4.1 視為離線）
        self.battles[b["encounter_id"]] = b
        self.busy[b["encounter_id"]] = b["members"][0]
        self.__dict__.setdefault("_boss_cur_absent", {})[b["battle_id"]] = copy.deepcopy(snap.get("players") or {})
        self.__dict__.setdefault("_boss_seen", {})[b["encounter_id"]] = (b["battle_id"], "", b["rev"])
        return b

    def _boss_attach(self, b: dict, user: str) -> list[Outbound]:
        p = self.players[user]
        held = self.__dict__.get("_boss_cur_absent", {}).get(b["battle_id"], {})
        if p.current is not None and p.current.get("battle") is b:
            pass                                             # 已經接回（重複呼叫）：只回副本
        elif user not in b["alive"] or user not in held:
            held.pop(user, None)
            (b.get("absent") or {}).pop(user, None)
            return []                                        # 已離開、被擊倒：不接回、不扣不給
        elif p.current is not None:
            raise ValueError("player is busy")               # 已重建、之後才登島的人：Hub 只記錄，不刪列
        else:
            cur = copy.deepcopy(held.pop(user))
            cur["battle"] = b
            if cur.get("awaiting"):                          # 判定中重啟：AI 結果已遺失，回到可作答（草稿不存伺服器）
                cur["awaiting"] = None
                cur.pop("rid", None)
            p.current = cur
            b["absent"].pop(user, None)
            p.carried_xp = (b.get("xp_base") or {}).get(user, 0)   # W6-D2：設成，不是加上（重複接回只算一次）
        out = self.boss_back(p)
        if b["over"] or user not in b["alive"]:
            return out
        out += self._battle_push(b, [u for u in b["alive"] if u != user and not self._boss_is_offline(u, b)])
        return out + [Outbound(to_user(user), server_message("EXP_BATTLE", {
            "encounter_id": b["encounter_id"], "encounter": p.current["public"], "battle": self._battle_public(b),
            "restored": True, **self.boss_owner_fields(user, b)}))]

    # ------------------------------------------------------------------ absent members (after a restore)

    def boss_absent_next_deadline(self):
        ds = [t for b in self.battles.values() for t in (b.get("absent") or {}).values()]
        return min(ds) if ds else None

    def boss_absent_on_timer(self, now: float) -> list[Outbound]:
        out: list[Outbound] = []
        for b in list(self.battles.values()):
            for u, t in list((b.get("absent") or {}).items()):
                if now >= t and not b["over"]:
                    b["absent"].pop(u, None)
                    (self.__dict__.get("_boss_cur_absent") or {}).get(b["battle_id"], {}).pop(u, None)
                    out += self._battle_leave(u, b)          # 寬限期滿沒回來：退出（不扣不給）
        return out

    # ------------------------------------------------------------------ flush

    def boss_mark_written(self, user: str, event_ids) -> bool:
        """Hub：boss_flush 的交易撞到已存在的證據（上一次其實已提交、只是通知遺失）→ 從緩衝拿掉那些事件，
        下一次 boss_flush 不再給（其餘照舊）。回傳是否拿掉任何一筆。"""
        ids = set(event_ids)
        hit = False
        p = self.players.get(user) or self._gone.get(user)
        if p is not None and p.event_buf:
            keep = [e for e in p.event_buf if e.get("event_id") not in ids]
            hit = len(keep) != len(p.event_buf)
            p.event_buf = keep
        keep = [e for e in self._orphan_events if not (e.get("username") == user and e.get("event_id") in ids)]
        if len(keep) != len(self._orphan_events):
            self._orphan_events, hit = keep, True
        return hit

    def boss_flush(self) -> LabPlan:
        """緩衝中的曝光與趟次事件 → LabPlan（同計時器的 flush）；沒有東西 → noop。"""
        if not self.exp_ai or not (self._flush_due or self._orphan_events):
            return LabPlan.noop()
        from .lab import _Work
        w = _Work(self)
        self._w_flush(w)
        if not (w.players or w.events):
            return LabPlan.noop()
        return self._plan(w, {}, list)
