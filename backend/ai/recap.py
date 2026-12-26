"""G10 回顧的 `exp_recap` 產生端（SPEC-AI §7「G10 `exp_recap` 產生端」；W5-16；AC-JNY-08）。

companion 這邊只做三件事：組請求（只含本人本趟、已在規則回顧中的事實）、嚴格驗證模型輸出、
把合法輸出換回 lab-engine `port_recap_result` 要的形狀。佇列、額度與旗標由 backend-core 接。
模型只能選「事實代號、句框 ID、詞句 ID」，不能寫字；句框與詞句都是已核可字串。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Mapping, Optional, Sequence

from pydantic import ValidationError

from .client import AIUnavailable
from .schemas import ExpRecapOut

KIND = "exp_recap"
TIMEOUT_S = 5            # SPEC-AI §8.5：low、5 秒、3 次嘗試
EFFORT = "low"
MAX_CHARS = 80           # SPEC-AI §6：每輪合計 ≤ 80 字

# 核可句框（列入 PM 內容審核清單，同 I-10）：每類 3 個，唯一槽 point＝該事實的重點名稱。
TEMPLATES: dict[str, dict] = {
    "recap.success.1": {"kind": "success", "text": "你自己完成了「{point}」。"},
    "recap.success.2": {"kind": "success", "text": "「{point}」這一步，你自己做到了。"},
    "recap.success.3": {"kind": "success", "text": "你獨立完成了「{point}」。"},
    "recap.repair.1": {"kind": "repair", "text": "你修正了「{point}」的做法。"},
    "recap.repair.2": {"kind": "repair", "text": "你把「{point}」的做法改對了。"},
    "recap.repair.3": {"kind": "repair", "text": "「{point}」這一步，你調整後做對了。"},
}
_SLOT = re.compile(r"\{(\w+)\}")
_DIGIT = re.compile(r"[0-9０-９]")


def _slots(text: str) -> list[str]:
    return sorted(set(_SLOT.findall(text)))


@dataclass
class RecapRequest:
    """一次 `exp_recap` 請求。`data` 是送模型的全部內容；其餘欄位只留在 Server。"""
    data: dict
    user: str
    visit_id: str
    fact_map: dict                                  # 代號 → 事件 ID
    kinds: dict                                     # 代號 → success／repair
    rule_text: dict                                 # 代號 → 規則句
    phrases: dict = field(default_factory=dict)     # 代號 → {槽: {phrase_id: 文字}}
    kind: str = KIND

    def templates(self) -> dict[str, str]:
        """本次請求可用的句框表（template_id → 文字），連同結果交給 `port_recap_result`。"""
        return {t["template_id"]: t["text"] for t in self.data["templates"]}


def _point_name(pack, e: Mapping) -> str:
    try:
        return pack.concept(e["concept_id"]).point(e["point_id"]).name
    except Exception:
        return ""


def build_request(recap: Mapping, events: Sequence[Mapping], pack, *, user: str,
                  visit_id: str) -> Optional[RecapRequest]:
    """本人規則回顧已展示後呼叫。`recap` 是已展示的規則回顧，`events` 是本人本趟事件（`events_mem`）。
    只收規則回顧中、找得到本人事件且有重點名稱的事實；一項都沒有 → None（不呼叫、不扣額度）。"""
    own = {e.get("event_id"): e for e in events if isinstance(e, Mapping)}
    facts, fact_map, kinds, rule_text, phrases = [], {}, {}, {}, {}
    for f in (recap or {}).get("facts", []) or []:
        e = own.get(f.get("fact_id"))
        kind = f.get("kind")
        if e is None or kind not in {t["kind"] for t in TEMPLATES.values()}:
            continue
        name = _point_name(pack, e)
        if not name:
            continue
        local = f"f{len(facts) + 1}"
        fact_map[local], kinds[local], rule_text[local] = f["fact_id"], kind, f.get("text", "")
        phrases[local] = {"point": {"pt1": name}}
        facts.append({"fact_id": local, "kind": kind, "rule_text": f.get("text", ""),
                      "phrases": {"point": [{"phrase_id": "pt1", "text": name}]}})
    if not facts:
        return None
    used = {f["kind"] for f in facts}
    templates = [{"template_id": tid, "kind": t["kind"], "text": t["text"], "slots": _slots(t["text"])}
                 for tid, t in TEMPLATES.items() if t["kind"] in used]
    return RecapRequest({"facts": facts, "templates": templates}, user, visit_id, fact_map, kinds, rule_text,
                        phrases)


def validate(raw, req: RecapRequest) -> tuple[Optional[dict], Optional[str]]:
    """嚴格驗證。合法 → ({fact_id: 事件 ID, template_id, slots: {槽: 詞句文字}, user, visit_id}, None)；
    不合法 → (None, reject_reason)，規則回顧不變。"""
    try:
        out = ExpRecapOut.model_validate(raw)
    except ValidationError:
        return None, "schema"
    if out.fact_id not in req.fact_map:
        return None, "unknown_fact"
    tpl = next((t for t in req.data["templates"] if t["template_id"] == out.template_id), None)
    if tpl is None or tpl["kind"] != req.kinds[out.fact_id]:
        return None, "bad_template"
    slots = out.slots.model_dump()
    if sorted(slots) != tpl["slots"]:
        return None, "bad_slots"
    allowed = req.phrases.get(out.fact_id, {})
    texts = {}
    for slot, pid in slots.items():
        if pid not in allowed.get(slot, {}):
            return None, "unknown_phrase"
        texts[slot] = allowed[slot][pid]
    text = tpl["text"].format(**texts)
    if len(text) > MAX_CHARS:
        return None, "too_long"
    if set(_DIGIT.findall(text)) - set(_DIGIT.findall(req.rule_text.get(out.fact_id, ""))):
        return None, "changed_numbers"
    return {"fact_id": req.fact_map[out.fact_id], "template_id": out.template_id, "slots": texts,
            "user": req.user, "visit_id": req.visit_id}, None


async def produce(runner, req: RecapRequest) -> tuple[Optional[dict], Optional[str]]:
    """跑一次 `exp_recap`（AIRunner：逾時、重試）並驗證。無法呼叫或逾時 → (None, "timeout")。"""
    try:
        raw = await runner.run(KIND, req.data)
    except AIUnavailable:
        return None, "timeout"
    return validate(raw, req)


def fake_output(data: dict) -> dict:
    """FakeAI：第一項事實、該類第一個句框、各槽第一個詞句。"""
    f = data["facts"][0]
    t = next(t for t in data["templates"] if t["kind"] == f["kind"])
    return {"fact_id": f["fact_id"], "template_id": t["template_id"],
            "slots": {s: f["phrases"][s][0]["phrase_id"] for s in t["slots"]}}
