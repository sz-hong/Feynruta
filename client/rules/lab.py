"""擴充房實驗訊息的白名單過濾（縱深防禦，純函式）。

Server 依 SPEC-EXP-LAB §3.1、SPEC-PROTO「EAI 草案 推送與快照」只送白名單欄位；Client 再過濾一次，
就算 Server 出錯多送了別人的選項、信心、判定或 assist，也不會進到畫面或快取。
"""
from __future__ import annotations

from typing import Any

LAB_KEYS = ("lab_id", "encounter_id", "path", "phase", "members", "controls", "predict_left_s", "start",
            "continues", "shadows", "observations", "chat")
MEMBER_STATUS = ("joined", "predicting", "locked", "observing", "working")
SUN_KEYS = ("holder", "value_id", "rev", "idle_ms", "noon_any")
SCENE_LAB_KEYS = ("lab_id", "encounter_id", "path", "members", "joinable")
PRIVATE_KEYS = ("lab_id", "attempt_id", "stage", "item", "locked", "result", "assist", "variant_left", "guide")


def _s(v: Any) -> bool:
    return isinstance(v, str)


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def sanitize_lab(lab: Any) -> dict | None:
    if not isinstance(lab, dict):
        return None
    out = {k: lab[k] for k in LAB_KEYS if k in lab}
    revealed = lab.get("phase") in ("revealed", "closed")
    members = []
    for m in lab.get("members") or []:
        if not isinstance(m, dict) or not _s(m.get("user")):
            continue
        status = m.get("status") if m.get("status") in MEMBER_STATUS else "joined"
        if revealed:
            status = "working"          # 揭曉後一律 working（SPEC-EXP-LAB §3.1）
        members.append({"user": m["user"], "status": status, "online": m.get("online") is not False})
    out["members"] = members
    sun = ((lab.get("controls") or {}).get("sun")) if isinstance(lab.get("controls"), dict) else None
    out["controls"] = {"sun": {k: sun.get(k) for k in SUN_KEYS}} if isinstance(sun, dict) else {}
    if isinstance(lab.get("start"), dict):
        out["start"] = {"initiator": lab["start"].get("initiator"), "open_in_ms": lab["start"].get("open_in_ms")}
    for key, id_key in (("shadows", "pole_id"), ("observations", "obs_id")):
        if key in lab:
            out[key] = [{id_key: x[id_key], "length": x["length"]} for x in lab.get(key) or []
                        if isinstance(x, dict) and _s(x.get(id_key)) and _num(x.get("length"))]
    if "chat" in lab:
        out["chat"] = [{"user": c.get("user"), "text": c["text"]} for c in lab.get("chat") or []
                       if isinstance(c, dict) and _s(c.get("text"))]
    return out


def sanitize_scene(payload: Any) -> dict:
    p = payload if isinstance(payload, dict) else {}
    labs = []
    for x in p.get("labs") or []:
        if not isinstance(x, dict):
            continue
        y = {k: x[k] for k in SCENE_LAB_KEYS if k in x}
        y["members"] = [u for u in x.get("members") or [] if _s(u)]
        labs.append(y)
    return {"effects": [e for e in p.get("effects") or [] if _s(e)], "labs": labs}


def sanitize_private(priv: Any) -> dict | None:
    if not isinstance(priv, dict):
        return None
    return {k: priv[k] for k in PRIVATE_KEYS if k in priv}
