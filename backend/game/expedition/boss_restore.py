"""W6-1（裁定 W6-R1～R6；SPEC-EXP-SYNC §9.5）：擴充房關主戰的快照與還原。

介面（backend-core 儲存，內容不透明；v2 欄位見 §9.5）：
- `boss_active`：便宜的閘門（有關主戰，或結束的戰鬥還沒回報）；是 False 時 Hub 不做任何關主的事。
- `boss_dirty`：狀態變了的關主戰 encounter_id。W6-P1：入口明確標記碰到的戰鬥，讀取時只替標記過的算一次指紋，
  變了就 `rev + 1` 並加入；backend-core 提交後自己 `difference_update`。一般房永遠是空集合。
- `boss_snapshot(eid)`：v2 兩段：`static`（一回合大約變一次的 JSON 字串，快取、`static_rev` 標版本）＋`state`
  （小的 dict）。不加 rev、不抽亂數；只會更新 static 的快取。時間存成剩餘秒數（相對於呼叫當下）。
- `boss_restore(snapshot, user)`：收 v2（static 已接回）與舊的 v1；第一次重建戰鬥，之後每位登島的成員各接回一次；
  回傳本人的副本（`restored: true`）。
- `boss_flush()`：緩衝中的事件包成 LabPlan；只在 apply 清空（提交失敗時下次重給同一批）。

快照只交給 backend-core 存放；內容不進任何廣播、log 或別人的 REST（W6-R5）。
"""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import random

from shared.protocol import server_message

from ..base import ALL, Outbound, to_user
from ..plan import LabPlan

SNAP_V = 2                                                   # W6-P1：兩段（static 字串＋state）；仍收 v1
_CUR_SKIP = ("battle",)
_B_SKIP = ("rng", "xp_base")
_BIG = frozenset({"public", "question", "key", "free_question", "compose_question", "compose_answers", "compose_meta"})
_PUB_SUB = ("question", "battle")                            # public 裡會被整個換掉的子物件（照身分比）


class BossRestoreRefused(LookupError):
    """這位玩家現在不能接回這一場（已離開、被擊倒、正在別的遭遇），但戰鬥本身還能給其他成員：
    刻意不是 ValueError，backend-core 放開認領、保留該列（ValueError 才刪列）。在任何狀態改變之前拋出。"""


def _no_json(o):
    if isinstance(o, (set, frozenset, tuple)):
        return sorted(o) if isinstance(o, (set, frozenset)) else list(o)
    raise TypeError(f"boss snapshot: {type(o).__name__} is not JSON")


def _key(k) -> str:
    if isinstance(k, str):
        return k
    if k is None or isinstance(k, (bool, int, float)):
        return json.dumps(k)                                 # 跟 json.dumps 對 dict 鍵的轉法一樣
    raise TypeError(f"boss snapshot: {type(k).__name__} key is not JSON")


def _plain(x):
    """小狀態轉成 JSON 安全的新物件（等同 json 來回一趟，但不序列化）：dict 鍵轉字串、tuple → list、set → 排序的 list。"""
    if x is None or isinstance(x, (str, bool, int, float)):
        return x
    if isinstance(x, dict):
        return {_key(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if isinstance(x, (set, frozenset)):
        return sorted(_plain(v) for v in x)
    raise TypeError(f"boss snapshot: {type(x).__name__} is not JSON")


def _split(cur: dict) -> tuple[dict, dict]:
    small, big = {}, {}
    for k, v in cur.items():
        if k in _BIG:
            big[k] = v
        elif k not in _CUR_SKIP:
            small[k] = v
    return small, big


class BossSnapshotMixin:
    # ------------------------------------------------------------------ dirty（W6-P1：明確標記）
    #
    # 會改到關主戰的入口（handle、計時器、斷線、重連、登島、離開、AI 結果、還原）把碰到的戰鬥記進 _boss_marked；
    # 讀 boss_dirty 時只替標記過的戰鬥算一次指紋，變了才 rev + 1。沒有戰鬥、沒有人碰：不做任何事。
    # 測試用 boss_dirty_missed() 用全部重算的指紋確認標記沒有漏（liveness fuzz 每一步都查）。

    @property
    def boss_active(self) -> bool:
        """Hub 的便宜閘門：有擴充房的關主戰，或結束的戰鬥還沒回報（還在 dirty 裡）。"""
        if not self.exp_ai:
            return False
        dd = self.__dict__
        return bool(dd.get("_boss_seen") or dd.get("_boss_marked") or dd.get("_boss_dirty")
                    or any(b.get("battle_id") for b in self.battles.values()))

    @property
    def boss_dirty(self) -> set:
        dd = self.__dict__
        d = dd.setdefault("_boss_dirty", set())
        if not self.exp_ai:
            return d
        seen = dd.get("_boss_seen") or {}
        marked = dd.pop("_boss_marked", None) or set()
        if self.battles or seen:                             # 保險（便宜）：新開的戰鬥、消失的戰鬥一定檢查
            marked |= {eid for eid, b in self.battles.items()
                       if b.get("battle_id") and (eid not in seen or seen[eid][0] != b["battle_id"])}
            marked |= {eid for eid in seen if eid not in self.battles}
        if marked:
            self._boss_scan(marked)
        return d

    @boss_dirty.setter
    def boss_dirty(self, value) -> None:                     # 子類別（測試替身）可以換成自己的集合
        self.__dict__["_boss_dirty"] = value

    def _boss_touch(self, eids) -> None:
        if eids:
            self.__dict__.setdefault("_boss_marked", set()).update(eids)

    def _boss_eids_of(self, user) -> set:
        if not self.battles:
            return set()
        if user is None:
            return {eid for eid, b in self.battles.items() if b.get("battle_id")} | set(self.__dict__.get("_boss_seen") or ())
        return {eid for eid, b in self.battles.items() if b.get("battle_id") and user in b["members"]}

    def _boss_around(self, user, fn):
        """呼叫入口 fn()；前後碰到的（這位玩家所在的；user 是 None → 全部）戰鬥都標記。回傳 LabPlan 時，
        apply 與 outbound 之後再標記全部（交易成功才換入狀態）。"""
        if not self.exp_ai:
            return fn()
        before = self._boss_eids_of(user)
        try:
            res = fn()
        finally:
            self._boss_touch(before | self._boss_eids_of(user) | (set(self.__dict__.get("_boss_seen") or ())
                                                                  if user is None else set()))
        if isinstance(res, LabPlan) and not res.is_noop:
            apply, outbound = res.apply, res.outbound

            def _apply():
                apply()
                self._boss_touch(self._boss_eids_of(None))

            def _outbound():
                out = outbound()
                self._boss_touch(self._boss_eids_of(None))
                return out
            res = dataclasses.replace(res, apply=_apply, outbound=_outbound)
        return res

    def _boss_scan(self, eids) -> None:
        seen: dict = self.__dict__.setdefault("_boss_seen", {})
        over: dict = self.__dict__.setdefault("_boss_over", {})
        d = self.__dict__.setdefault("_boss_dirty", set())
        refs: dict = self.__dict__.setdefault("_boss_refs", {})
        for eid in eids:
            b = self.battles.get(eid)
            old = seen.get(eid)
            if old is not None and (b is None or b.get("battle_id") != old[0]):
                over[eid] = (old[0], old[2] + 1)
                d.add(eid)
                del seen[eid]
                refs.pop(eid, None)
                old = None
            if b is None or not b.get("battle_id"):
                continue
            fp = self._boss_fingerprint(b)
            refs[eid] = self._boss_refs_of(b)
            if old is None or old[1] != fp:
                b["rev"] = b.get("rev", 0) + (0 if old is None else 1)
                seen[eid] = (b["battle_id"], fp, b["rev"])
                over.pop(eid, None)
                d.add(eid)

    def boss_dirty_missed(self) -> list[str]:
        """測試用：在讀過 boss_dirty 之後呼叫。全部重算指紋，回傳狀態變了卻沒被標記到的戰鬥；
        也比對快取的 static 跟重新組出來的內容一樣。"""
        if not self.exp_ai:
            return []
        if self.__dict__.get("_boss_marked"):
            return ["(boss_dirty not read)"]
        seen = self.__dict__.get("_boss_seen") or {}
        bad = [eid for eid, (bid, _fp, _r) in seen.items()
               if self.battles.get(eid) is None or self.battles[eid].get("battle_id") != bid]
        for eid, b in self.battles.items():
            if not b.get("battle_id"):
                continue
            if eid not in seen or seen[eid][1] != self._boss_fingerprint(b):
                bad.append(eid)
            elif b.get("_static") is not None and b["_static"][2] == self._boss_static_key(b) \
                    and b["_static"][1] != self._boss_static_json(b, b["_static"][0], b["_static"][3]):
                bad.append(f"{eid}:static")
        return bad

    def _boss_fingerprint(self, b: dict) -> str:
        """回合狀態全文＋每人本人狀態的小欄位；題目、答案鍵、組句卡這類大物件只比身分（出題、換題都換新物件）。"""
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
        raw = ({k: v for k, v in b.items() if k not in _B_SKIP and k not in ("rev", "_static", "static_rev")}, cur_fp)
        return hashlib.blake2b(repr(raw).encode(), digest_size=16).hexdigest()

    # ------------------------------------------------------------------ snapshot

    def _boss_pack_rev(self) -> str:
        c = self.__dict__.get("_boss_pack_rev_c")
        if c is None or c[0] is not self.pack:
            from ...packs.loader import pack_revision
            c = self.__dict__["_boss_pack_rev_c"] = (self.pack, pack_revision(self.pack))
        return c[1]

    def _boss_bigs(self, b: dict) -> dict:
        """每位成員本人的大物件（接回的人看 p.current；還原後還沒回來的人看保留的副本）。"""
        held = (self.__dict__.get("_boss_cur_absent") or {}).get(b["battle_id"], {})
        out = {}
        for u in b["members"]:
            p = self.players.get(u)
            cur = p.current if p is not None else None
            if cur and cur.get("battle") is b:
                out[u] = _split(cur)[1]
            elif u in held:
                out[u] = _split(held[u])[1]
        return out

    def _boss_refs_of(self, b: dict) -> list:
        """指紋與 static 照身分（id）比的物件：留著參照到下一次比對，id 才不會被新物件重用而誤判成沒變。"""
        out = [b.get("rng") or self.rng]
        for big in self._boss_bigs(b).values():
            out.extend(big.values())
            pub = big.get("public")
            if isinstance(pub, dict):
                out.extend(pub.get(k) for k in _PUB_SUB)
        return out

    def _boss_static_key(self, b: dict) -> tuple:
        rng = b.get("rng") or self.rng
        key = [b["round"], id(rng), id(b.get("rng"))]
        for u, big in self._boss_bigs(b).items():
            pub = big.get("public")
            key.append((u, tuple((k, id(v)) for k, v in sorted(big.items())),
                        tuple(id(pub.get(k)) for k in _PUB_SUB) if isinstance(pub, dict) else None))
        return tuple(key)

    def _boss_static_json(self, b: dict, srev: int, rng_state=None) -> str:
        st = rng_state if rng_state is not None else (b.get("rng") or self.rng).getstate()
        return json.dumps({"static_rev": srev, "rng": [st[0], list(st[1]), st[2]], "players": self._boss_bigs(b)},
                          ensure_ascii=False, default=_no_json, separators=(",", ":"))

    def _boss_static(self, b: dict) -> tuple[int, str]:
        """一回合大約變一次的部分（亂數、題目、答案鍵、組句卡、public）：組一次、快取；身分變了才重組、static_rev + 1。
        亂數存的是重組當下的狀態（還原後從這裡接著抽）。"""
        key = self._boss_static_key(b)
        c = b.get("_static")
        if c is None or c[2] != key:
            srev = (c[0] if c is not None else b.get("static_rev", 0)) + 1
            st = (b.get("rng") or self.rng).getstate()
            b["_static"] = c = (srev, self._boss_static_json(b, srev, st), key, st, self._boss_refs_of(b))
            b["static_rev"] = srev
        return c[0], c[1]

    def boss_snapshot(self, eid: str) -> dict:
        b = self.battles.get(eid)
        if b is None or not b.get("battle_id") or b["over"]:
            bid, rev = (self.__dict__.get("_boss_over") or {}).get(eid, (None, 0))
            return {"v": SNAP_V, "battle_id": bid, "encounter_id": eid, "rev": rev, "over": True}
        now = self.clock()
        srev, static = self._boss_static(b)
        body = _plain({k: v for k, v in b.items() if k not in _B_SKIP and k not in ("_static", "static_rev")})
        if body.get("wait_since") is not None:                # 在扣的額度：存剩下的（停機不算）
            body["wait_left"] = max(0.0, body["wait_left"] - (now - body["wait_since"]))
        body["wait_since"] = None
        for m in (body.get("modes") or {}).values():
            for k in ("sent_at", "ready_at"):
                if m.get(k) is not None:
                    m[k] = m[k] - now                         # 相對於快照當下（還原時加上載入完成的時刻）
        body["absent"] = {u: t - now for u, t in (body.get("absent") or {}).items()}
        held = (self.__dict__.get("_boss_cur_absent") or {}).get(b["battle_id"], {})
        players = {}
        for u in b["members"]:
            p = self.players.get(u)
            cur = p.current if p is not None else None
            if cur and cur.get("battle") is b:
                players[u] = _plain(_split(cur)[0])
            elif u in held:
                players[u] = _plain(_split(held[u])[0])      # 還原後還沒回來的人：原樣保留
        return {"v": SNAP_V, "battle_id": b["battle_id"], "encounter_id": eid, "pack_id": self.pack.pack_id,
                "pack_revision": self._boss_pack_rev(), "members": list(b["alive"]),   # 只給還在場的人認領
                "rev": b.get("rev", 0), "over": False, "static_rev": srev, "static": static,
                "state": {"battle": body, "players": players}}

    @staticmethod
    def _boss_join(snap: dict) -> dict:
        """v2（static＋state）→ 內部的單段形式；v1 原樣。static 帶的 static_rev 必須跟列上的一樣。"""
        if snap.get("v") == 1:
            return snap
        static = snap.get("static")
        if isinstance(static, str):
            static = json.loads(static)
        state = snap.get("state")
        if not isinstance(static, dict) or not isinstance(state, dict) or static.get("static_rev") != snap.get("static_rev"):
            raise ValueError("boss snapshot parts do not match")
        bigs = static.get("players") or {}
        players = {u: {**small, **(bigs.get(u) or {})} for u, small in (state.get("players") or {}).items()}
        battle = dict(state.get("battle") or {})
        battle["static_rev"] = snap["static_rev"]
        return {**{k: v for k, v in snap.items() if k not in ("static", "state")}, "battle": battle,
                "players": players, "rng": static.get("rng")}

    # ------------------------------------------------------------------ restore

    def boss_restore(self, snap: dict, user: str) -> list[Outbound]:
        if not isinstance(snap, dict) or snap.get("v") not in (1, SNAP_V) or snap.get("over"):
            raise ValueError("unknown or ended boss snapshot")
        snap = self._boss_join(snap)
        if snap.get("pack_revision") != self._boss_pack_rev() or snap.get("pack_id") != self.pack.pack_id:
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
