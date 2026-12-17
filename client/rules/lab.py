"""擴充房實驗訊息的白名單過濾（縱深防禦，純函式）。

Server 依 SPEC-EXP-LAB §3.1、SPEC-PROTO「EAI 草案 推送與快照」只送白名單欄位；Client 再過濾一次，
就算 Server 出錯多送了別人的選項、信心、判定或 assist，也不會進到畫面或快取。
"""
from __future__ import annotations

import re
from typing import Any

LAB_KEYS = ("lab_id", "encounter_id", "path", "phase", "members", "controls", "predict_left_s", "start",
            "continues", "shadows", "observations", "chat")
MEMBER_STATUS = ("joined", "predicting", "locked", "observing", "working")
SUN_KEYS = ("holder", "value_id", "rev", "idle_ms", "idle_limit_ms", "noon_any")   # idle_limit_ms：W2 補
SCENE_LAB_KEYS = ("lab_id", "encounter_id", "path", "members", "joinable")
PRIVATE_KEYS = ("lab_id", "attempt_id", "stage", "item", "locked", "result", "assist", "variant_left", "guide",
                "variant", "demo", "probe", "notices")       # 後四個依 Server private_of（lab.py）的實際位置
PROBE_KEYS = ("item_id", "prompt", "choices")                # public_probe：不含答案
EFFECT_ID = re.compile(r"^[a-z0-9_-]{1,48}$")                # SPEC-EXP-SYNC §1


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
    return {"effects": sanitize_effects(p.get("effects")), "labs": labs}


def sanitize_world_encounters(encounters: Any) -> list:
    """SPEC-PROTO（W2 補）：掛活動的村民 lab: true（只有布林）。其他值拿掉；activity_id 不該出現在公開世界，也拿掉。"""
    out = []
    for e in encounters if isinstance(encounters, list) else []:
        if not isinstance(e, dict):
            continue
        e = {k: v for k, v in e.items() if k not in ("lab", "activity_id")} | ({"lab": True} if e.get("lab") is True else {})
        out.append(e)
    return out


def sanitize_effects(effects: Any) -> list[str]:
    """SPEC-EXP-SYNC §1：effect_id 只收 ^[a-z0-9_-]{1,48}$，去重保序。"""
    out: list[str] = []
    for e in effects if isinstance(effects, list) else []:
        if _s(e) and EFFECT_ID.fullmatch(e) and e not in out:
            out.append(e)
    return out


def sanitize_private(priv: Any) -> dict | None:
    if not isinstance(priv, dict):
        return None
    out = {k: priv[k] for k in PRIVATE_KEYS if k in priv}
    if "probe" in out:                    # 探針只留題面（SPEC-PACK §1.10），即使 Server 誤送答案也不轉
        pr = out["probe"]
        out["probe"] = {k: pr[k] for k in PROBE_KEYS if k in pr} if isinstance(pr, dict) else None
    if "notices" in out:
        out["notices"] = [n for n in out["notices"] or [] if _s(n)] if isinstance(out["notices"], list) else []
    return out
