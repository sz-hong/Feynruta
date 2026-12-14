"""學習事件的測試建構器（不是測試檔）：依 SPEC-EVENT §2 補齊共用欄位，occurred_at 直接以 t0 起算的秒數給定。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.learning.events import iso_ms, make_event_id

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def at(seconds: float) -> str:
    return iso_ms(T0 + timedelta(seconds=seconds))


def vid(n: int) -> str:
    return f"v_{n:032x}"


def att(n: int) -> str:
    return f"att_{n:032x}"


def lab(n: int) -> str:
    return f"lab_{n:032x}"


class Visit:
    """一位玩家的一趟：自動編 seq 與 t_ms。"""

    def __init__(self, user: str, n: int, start: float = 0.0, session_id: int = 1, pack_id: str = "pk",
                 **started):
        self.user, self.visit_id, self.start, self.session_id, self.pack_id = user, vid(n), start, session_id, pack_id
        self.seq = 0
        self.events: list[dict] = []
        self.add("visit_started", start, entry_source=started.pop("entry_source", "unknown"), **started)

    def _base(self, verb: str, t: float) -> dict:
        return {"schema_version": 1, "username": self.user, "session_id": self.session_id,
                "visit_id": self.visit_id, "verb": verb, "occurred_at": at(t),
                "t_ms": int(round((t - self.start) * 1000)), "pack_id": self.pack_id, "pack_revision": "1"}

    def add(self, verb: str, t: float, **kw) -> dict:
        e = self._base(verb, t)
        seq = kw.pop("seq", 1)
        e.update(kw)
        if "event_id" not in e:
            if verb in ("predicted", "answered", "revised"):
                e["event_id"] = make_event_id(verb, attempt_id=e["attempt_id"])
            elif verb == "provided_evidence":
                e["event_id"] = make_event_id(verb, attempt_id=e["attempt_id"], seq=seq)
            elif verb in ("visit_started", "visit_ended", "first_action"):
                e["event_id"] = make_event_id(verb, visit_id=self.visit_id)
            elif verb in ("gate_reached", "first_zone_submit"):
                e["event_id"] = make_event_id(verb, visit_id=self.visit_id, zone=e["zone"])
            elif verb in ("revealed", "skipped"):
                e["event_id"] = make_event_id(verb, lab_id=e["lab_id"])
            else:
                self.seq += 1
                e["event_id"] = make_event_id(verb, visit_id=self.visit_id, seq=self.seq)
        self.events.append(e)
        return e

    # ---- 常用捷徑
    def item(self, item_id="i1", concept_id="c1", point_id="p1", context_id="ctx1", origin="pack"):
        return {"item_id": item_id, "concept_id": concept_id, "point_id": point_id, "context_id": context_id,
                "origin": origin}

    def predicted(self, t, n, verdict, confidence, assistance=(), settled=None, lab_n=1, group_size=1,
                  stage_after=None, encounter_id="e1", **item):
        it = self.item(**item)
        return self.add("predicted", t, settled_at=at(settled if settled is not None else t),
                        attempt_id=att(n), root_id=att(n), lab_id=lab(lab_n), group_size=group_size,
                        path="group_lab" if group_size > 1 else "solo_lab", modality="operate", qtype="predict",
                        choice_ids=["a"], confidence=confidence, assistance=list(assistance), verdict=verdict,
                        judge="rule", encounter_id=encounter_id,
                        model="solar_shadow", model_version="1", rubric_id="r1", stage="locked",
                        stage_after=stage_after or "evidence", **it)

    def answered(self, t, n, verdict, confidence, assistance=(), repair_offered=False, stage_after=None,
                 encounter_id="e2", judge="auto", qtype="talk", **item):
        it = self.item(**item)
        kw = {"stage_after": stage_after} if stage_after else {}
        return self.add("answered", t, settled_at=at(t), attempt_id=att(n), root_id=att(n), path="talk",
                        modality="text", qtype=qtype, choice_ids=[], confidence=confidence,
                        assistance=list(assistance), verdict=verdict, judge=judge, repair_offered=repair_offered,
                        encounter_id=encounter_id, **kw, **it)

    def evidence(self, t, n, root, verdict, stage_after, seq=1, **item):
        it = self.item(**item)
        return self.add("provided_evidence", t, settled_at=at(t), attempt_id=att(n), root_id=att(root),
                        lab_id=lab(1), path="solo_lab", modality="operate", qtype="evidence",
                        choice_ids=["e"], assistance=[], verdict=verdict, judge="rule", encounter_id="e1",
                        model="solar_shadow", model_version="1", rubric_id="r1", stage="evidence",
                        stage_after=stage_after, seq=seq, **it)

    def revised(self, t, n, root, verdict, assistance=(), qtype="variant", **item):
        it = self.item(**item)
        extra = ({"model": "solar_shadow", "model_version": "1", "rubric_id": "r1", "lab_id": lab(1)}
                 if qtype == "variant" else {})
        return self.add("revised", t, settled_at=at(t), attempt_id=att(n), root_id=att(root),
                        path="solo_lab" if qtype == "variant" else "talk",
                        modality="operate" if qtype == "variant" else "text", qtype=qtype, choice_ids=["v"],
                        assistance=list(assistance), verdict=verdict, judge="rule" if qtype == "variant" else "auto",
                        encounter_id="e1", stage_after="done", **extra, **it)
