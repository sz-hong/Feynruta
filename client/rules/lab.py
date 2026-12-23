"""擴充房實驗訊息的白名單過濾（縱深防禦，純函式）。

Server 依 SPEC-EXP-LAB §3.1、SPEC-PROTO「EAI 草案 推送與快照」只送白名單欄位；Client 再過濾一次，
就算 Server 出錯多送了別人的選項、信心、判定或 assist，也不會進到畫面或快取。
"""
from __future__ import annotations

import re
from typing import Any

from shared.protocol import LAB_CONTROL_IDS

LAB_KEYS = ("lab_id", "encounter_id", "path", "phase", "members", "controls", "predict_left_s", "start",
            "continues", "shadows", "observations", "chat", "role_set_id")       # role_set_id：W4 lab_roles
MEMBER_STATUS = ("joined", "predicting", "locked", "observing", "working")
SUN_KEYS = ("holder", "value_id", "rev", "idle_ms", "idle_limit_ms", "noon_any")   # idle_limit_ms：W2 補
CONTROL_KEYS = SUN_KEYS + ("holder_role",)                   # W4：controls 以登錄的 control_id 為鍵
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
VIEW_CARD_KEYS = {"card_id": 64, "title": 80, "text": 600, "date": 40, "source": 80}   # LabCard 白名單（字串上限）
SCENE_LAB_KEYS = ("lab_id", "encounter_id", "path", "members", "joinable")
PRIVATE_KEYS = ("lab_id", "attempt_id", "stage", "item", "locked", "result", "assist", "variant_left", "guide",
                "variant", "demo", "probe", "notices", "can_continue_solo")       # 後四個依 Server private_of（lab.py）的實際位置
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
        row = {"user": m["user"], "status": status, "online": m.get("online") is not False}
        if "has_draft" in m:            # protocol §3（aa5a347）：只是「有草稿」的布林標記，任何時候都不含內容
            row["has_draft"] = m["has_draft"] is True
        if "role" in m:                 # W4 lab_roles：只收字串或 null
            row["role"] = m["role"] if _s(m["role"]) and _ID.fullmatch(m["role"]) else None
        members.append(row)
    out["members"] = members
    if "role_set_id" in out and not (out["role_set_id"] is None or (_s(out["role_set_id"]) and _ID.fullmatch(out["role_set_id"]))):
        out["role_set_id"] = None
    controls = lab.get("controls") if isinstance(lab.get("controls"), dict) else {}
    out["controls"] = {}
    for cid, c in controls.items():     # 只留登錄過的控制項（shared/protocol.LAB_CONTROL_IDS）
        if not (_s(cid) and cid in LAB_CONTROL_IDS and isinstance(c, dict)):
            continue
        keys = SUN_KEYS if cid == "sun" and "holder_role" not in c else CONTROL_KEYS
        out["controls"][cid] = {k: c.get(k) for k in keys if cid == "sun" and k in SUN_KEYS or k in c}
    if "view" in lab:
        out["view"] = sanitize_view(lab["view"])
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


def sanitize_view(view: Any) -> dict | None:
    """EXP_LAB.lab.view（protocol「EAI P1-A」、shared/protocol.LabView）：只留 {model, cards?, seen?}；
    卡片只留 {card_id, title, seen, text?, date?, source?}。判準、正解、order、exclude、任何人的選項都不轉。"""
    if not isinstance(view, dict) or not (_s(view.get("model")) and _ID.fullmatch(view["model"])):
        return None
    out: dict = {"model": view["model"]}
    if isinstance(view.get("cards"), list):
        cards = []
        for c in view["cards"][:32]:
            if not (isinstance(c, dict) and _s(c.get("card_id")) and _ID.fullmatch(c["card_id"]) and _s(c.get("title"))):
                continue
            card = {k: c[k][:n] for k, n in VIEW_CARD_KEYS.items() if _s(c.get(k))}
            card["seen"] = c.get("seen") is True
            cards.append({k: card[k] for k in ("card_id", "title", "seen", "text", "date", "source") if k in card})
        out["cards"] = cards
    if isinstance(view.get("seen"), list):
        out["seen"] = [x for x in view["seen"][:32] if _s(x) and _ID.fullmatch(x)]
    n = sanitize_notice(view.get("notice"))
    if n:
        out["notice"] = n
    return out


def sanitize_notice(v: Any) -> dict | None:
    """PM-3 虛構練習標示（Pack.practice_notice → view／public_item 的 notice）：只留 {label, text} 字串。"""
    if not (isinstance(v, dict) and _s(v.get("label")) and v["label"].strip()):
        return None
    return {"label": v["label"][:20], "text": v["text"][:200] if _s(v.get("text")) else ""}


def sanitize_draft(v: Any) -> dict | None:
    """EXP_LAB RESULT.private.draft = {author, role, text}（protocol §3 aa5a347）；只在回覆轉，不進推播與快取。"""
    if not (isinstance(v, dict) and _s(v.get("author")) and _s(v.get("text"))):
        return None
    return {"author": v["author"][:40], "role": v["role"][:40] if _s(v.get("role")) else None, "text": v["text"][:200]}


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
    out = {k: priv[k] for k in PRIVATE_KEYS if k in priv}      # draft 不在白名單：推播、EXP_STATE、快取一律不帶草稿
    if isinstance(out.get("item"), dict) and "notice" in out["item"]:
        out["item"] = {**out["item"], "notice": sanitize_notice(out["item"]["notice"])}
    if "probe" in out:                    # 探針只留題面（SPEC-PACK §1.10），即使 Server 誤送答案也不轉
        pr = out["probe"]
        out["probe"] = {k: pr[k] for k in PROBE_KEYS if k in pr} if isinstance(pr, dict) else None
    if "can_continue_solo" in out:        # I-14：只收布林；不是 true 一律當 false
        out["can_continue_solo"] = out["can_continue_solo"] is True
    if "notices" in out:
        out["notices"] = [n for n in out["notices"] or [] if _s(n)] if isinstance(out["notices"], list) else []
    return out


# ---------------------------------------------------------------------- W4 P1-A：只送本人的訊息（protocol「EAI P1-A（W4）」）

def _model_whitelist(model, payload: Any) -> dict | None:
    """只留模型宣告的欄位再嚴格驗證；不合格回 None（不轉、不快取）。"""
    from pydantic import ValidationError
    if not isinstance(payload, dict):
        return None
    try:
        return model.model_validate({k: payload[k] for k in model.model_fields if k in payload}).model_dump()
    except ValidationError:
        return None


def sanitize_director(payload: Any) -> dict | None:
    from shared.protocol import ExpDirectorMsg
    return _model_whitelist(ExpDirectorMsg, payload)


def sanitize_guide(payload: Any) -> dict | None:
    """EXP_GUIDE（S→C）與 EXP_GUIDE 的 RESULT.guide：學徒模式、記憶、台詞；記憶列與台詞也只留白名單。"""
    from shared.protocol import ExpGuideMsg, GuideLine, GuideMemory
    if not isinstance(payload, dict):
        return None
    p = dict(payload)
    if isinstance(p.get("memory"), list):
        p["memory"] = [m for m in (_model_whitelist(GuideMemory, x) for x in p["memory"]) if m]
    has_cite, cite = False, None
    if isinstance(p.get("line"), dict):
        raw = p["line"]
        has_cite = "cite" in raw                         # I-13：示範的出處；型別不對只把 cite 當 null，不丟整句台詞
        cite = raw["cite"][:200] if _s(raw.get("cite")) else None
        p["line"] = _model_whitelist(GuideLine, {k: v for k, v in raw.items() if k != "cite"})
    out = _model_whitelist(ExpGuideMsg, p)
    if out and out.get("line") and (has_cite or "cite" in out["line"]):
        out["line"]["cite"] = cite
    return out


FOLLOWUP_KEYS = ("intent", "asker", "card", "prompt", "modality", "point_name", "bonus_eligible")


def sanitize_followup(f: Any) -> dict | None:
    """EXP_STATE.talk.followup（I-12，companion Followup.public()）：只留公開欄位；選項只留 {choice_id, text}。
    答案卡、正解、更正、迷思 ID 一律不轉（縱深防禦）。"""
    if not isinstance(f, dict) or not _s(f.get("prompt")):
        return None
    out = {k: f[k] for k in FOLLOWUP_KEYS if k in f and (_s(f[k]) if k != "bonus_eligible" else isinstance(f[k], bool))}
    out["modality"] = "choice" if out.get("modality") == "choice" else "text"
    out["asker"] = out.get("asker") if out.get("asker") in ("apprentice", "villager") else "villager"
    if isinstance(f.get("choices"), list):
        out["choices"] = [{"choice_id": c["choice_id"], "text": c["text"]} for c in f["choices"][:8]
                          if isinstance(c, dict) and _s(c.get("choice_id")) and _ID.fullmatch(c["choice_id"]) and _s(c.get("text"))]
    if out["modality"] == "choice" and not out.get("choices"):
        return None
    return out


def sanitize_talk(talk: Any) -> Any:
    """EXP_STATE.talk：只在帶 followup 時把它換成白名單版本，其餘欄位照舊。"""
    if not isinstance(talk, dict) or "followup" not in talk:
        return talk
    return {**talk, "followup": sanitize_followup(talk["followup"])}


def sanitize_pick_reason(v: Any) -> dict | None:
    from shared.protocol import PickReason
    return _model_whitelist(PickReason, v)


def sanitize_idle_landmark(v: Any) -> dict | None:
    """protocol §3 EXP_IDLE RESULT.landmark：只留 IdleLandmark 欄位；形狀不對 → None（AC-EAI-08）。"""
    from shared.protocol import IdleLandmark
    return _model_whitelist(IdleLandmark, v)
