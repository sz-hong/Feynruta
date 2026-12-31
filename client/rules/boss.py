"""W5 G08 關主「講」回合的作答方式：Client 傳遞層的白名單與送出前檢查。

依據：docs/plans/w5-g08-contract.md（§G 優先）、specs/protocol.md「EAI W5（G08）」。

- 本人欄位 `mode_offer`／`my_mode`／`next_question`／`unanswered` 只在本人的副本（EXP_BATTLE 頂層、EXP_RESULT、
  EXP_ANSWER／EXP_INTERACT／EXP_RALLY_START／EXP_BOSS_MODE 的 RESULT）。先只留模型欄位再嚴格驗證；彼此不一致就全部丟掉
  （縱深防禦：畫面寧可照舊，也不顯示自相矛盾或多出來的東西）。
- 選方式的畫面不得出現題目、重點或選題原因：有 `mode_offer` 時丟掉 `pick_reason`、`next_question`，`encounter.question` 改成 null。
- 公開 battle 的隊友狀態只留「答了沒」：members 只留 user／alive／answered；任何層級的本人欄位都拿掉（不得看出誰選了哪種方式）。
"""
from __future__ import annotations

from typing import Any, Optional

from client.rules.lab import _model_whitelist

OWNER_KEYS = ("mode_offer", "my_mode", "next_question", "unanswered", "sitting_out")   # W6-2：sitting_out
MODES = ("free", "compose")
CHOICES = ("ready", "free", "compose", "skip")
REASONS = ("skipped", "timeout", "disconnected")
MEMBER_KEYS = ("user", "alive", "answered")
OFFLINE_WAIT_MAX_S = 600              # W6-2 offline_wait.left_s 的合理上限（試玩值 10）
LAST_KEYS = ("user", "verdict", "level", "damage")
NOT_NOW_TEXT = "現在不是選作答方式的時候。"
COMPOSE_TEXT = "請把每一格都放上一張證據卡（不能重複）。"
# 這一回合已經定了（截止、跳過或已選）：中性說明，不是錯誤
SETTLED_TEXT = "這一回合的作答方式已經定了。"


def _is_compose(q: Any) -> bool:
    return isinstance(q, dict) and q.get("mode") == "compose"


def sanitize_compose(q: Any) -> Optional[dict]:
    from shared.protocol import ComposeEvidence, ComposeQuestion
    if not isinstance(q, dict):
        return None
    q = dict(q)
    if isinstance(q.get("evidence"), list):
        q["evidence"] = [_model_whitelist(ComposeEvidence, e) for e in q["evidence"]]
        if any(e is None for e in q["evidence"]):
            return None
    return _model_whitelist(ComposeQuestion, q)


def owner_fields(p: dict) -> Optional[dict]:
    """取出並驗證本人欄位；沒有任何本人欄位 → None；不一致 → {}（全部丟掉）。"""
    from shared.protocol import BossUnanswered, ModeOffer
    if not isinstance(p, dict) or not any(k in p for k in OWNER_KEYS):
        return None
    out: dict = {}
    if "mode_offer" in p:
        offer = _model_whitelist(ModeOffer, p["mode_offer"])
        if offer is None:
            return {}
        out["mode_offer"] = offer
    if "my_mode" in p:
        if p["my_mode"] not in (*MODES, "skip"):
            return {}
        out["my_mode"] = p["my_mode"]
    if "unanswered" in p:
        un = _model_whitelist(BossUnanswered, p["unanswered"])
        if un is None:
            return {}
        out["unanswered"] = un
    if "sitting_out" in p:                          # W6-2：開回合時不在線上，這回合沒有本人的題
        if p["sitting_out"] is not True:
            return {}
        out["sitting_out"] = True
    if "next_question" in p and p["next_question"] is not None:
        q = p["next_question"]
        if _is_compose(q):
            q = sanitize_compose(q)
            if q is None:
                return {}
        out["next_question"] = q
    offer, mode, q = out.get("mode_offer"), out.get("my_mode"), out.get("next_question")
    if offer is not None and (mode is not None or q is not None or "unanswered" in out):
        return {}
    if mode is not None and (q is not None) != (mode in MODES):
        return {}
    if q is not None and ((mode == "free" and _is_compose(q)) or (mode == "compose" and not _is_compose(q))):
        return {}
    if "unanswered" in out and mode not in (None, "skip"):
        return {}
    if "sitting_out" in out and len(out) > 1:
        return {}
    return out


def _offline_wait(w: Any, users: set) -> Optional[dict]:
    """W6-2 battle.offline_wait {users, left_s, running}：只留名單裡的成員、合理的秒數；不合格 → None（不顯示）。"""
    if not isinstance(w, dict) or set(w) != {"users", "left_s", "running"}:
        return None
    us, left, run = w["users"], w["left_s"], w["running"]
    if not isinstance(us, list) or not us or not all(isinstance(u, str) and u in users for u in us) or len(set(us)) != len(us):
        return None
    if not isinstance(left, int) or isinstance(left, bool) or not 0 <= left <= OFFLINE_WAIT_MAX_S or not isinstance(run, bool):
        return None
    return {"users": list(us), "left_s": left, "running": run}


def sanitize_battle(b: Any) -> Any:
    """公開 battle：隊友只留答了沒；拿掉任何本人欄位（不論 Server 有沒有誤放）。"""
    if not isinstance(b, dict):
        return b
    b = {k: v for k, v in b.items() if k not in OWNER_KEYS and k != "modes"}
    if isinstance(b.get("members"), list):
        b["members"] = [{**{k: m[k] for k in MEMBER_KEYS if k in m}, **({"offline": True} if m.get("offline") is True else {})}
                        for m in b["members"] if isinstance(m, dict)]
    if "offline_wait" in b:                             # W6-2：隊友等離線的人（公開，大家一樣）
        names = {m.get("user") for m in b["members"]} if isinstance(b.get("members"), list) else set()
        w = _offline_wait(b.pop("offline_wait"), names)
        if w is not None:
            b["offline_wait"] = w
    if isinstance(b.get("last"), list):                 # 舊版逐人公布：只留結果，不留未作答原因或作答方式
        b["last"] = [{k: a[k] for k in LAST_KEYS if k in a} for a in b["last"] if isinstance(a, dict)]
    return b


def sanitize_compose_reveal(r: Any) -> Optional[dict]:
    """PR #82／G04 compose_reveal（只在本人組句作答的 RESULT）：用共用模型 shared.protocol.ComposeReveal。
    每一層只留模型宣告的欄位再嚴格驗證；不合格 → None（整個不顯示）。卡片 ID 重複也不顯示（縱深防禦）。"""
    from shared.protocol import ComposeDifference, ComposeReveal, ComposeRevealCard
    if not isinstance(r, dict) or not isinstance(r.get("order"), list):
        return None
    p = {k: r[k] for k in ComposeReveal.model_fields if k in r}
    p["order"] = [{k: c[k] for k in ComposeRevealCard.model_fields if k in c} if isinstance(c, dict) else c for c in r["order"]]
    if isinstance(p.get("difference"), dict):
        p["difference"] = {k: p["difference"][k] for k in ComposeDifference.model_fields if k in p["difference"]}
    out = _model_whitelist(ComposeReveal, p)
    if out is None:
        return None
    ids = [c["evidence_id"] for c in out["order"]]
    return out if len(set(ids)) == len(ids) else None


def sanitize_payload(p: Any, reveal: bool = False) -> Any:
    """EXP_BATTLE、EXP_RESULT 與相關 RESULT：本人欄位白名單、公開 battle 白名單、選方式時不洩題。"""
    if not isinstance(p, dict):
        return p
    p = dict(p)
    if "battle" in p:
        p["battle"] = sanitize_battle(p["battle"])
    if "compose_reveal" in p:                             # 只在本人組句作答的結果（reveal=True 的那一層）
        raw = p.pop("compose_reveal")
        cr = sanitize_compose_reveal(raw) if reveal else None
        if cr is not None:
            p["compose_reveal"] = cr
    if isinstance(p.get("result"), dict):                 # EXP_ANSWER 的 RESULT {result: {...}}
        p["result"] = sanitize_payload(p["result"], reveal=reveal)
    if "restored" in p and p["restored"] is not True:   # W6-1：伺服器重啟後還原的副本，只留 true
        p.pop("restored")
    own = owner_fields(p)
    if own is None:
        return p
    for k in OWNER_KEYS:
        p.pop(k, None)
    p.update(own)
    if "mode_offer" in p:
        p.pop("pick_reason", None)
        if isinstance(p.get("encounter"), dict):
            p["encounter"] = {**p["encounter"], "question": None}
    return p


def validate_boss_mode(payload: dict, offer: Optional[dict], encounter_id: Optional[str]) -> Optional[str]:
    mode = payload.get("mode")
    if mode not in CHOICES or not isinstance(payload.get("round"), int) or isinstance(payload.get("round"), bool):
        return "沒有這種作答方式。"
    if offer is None or payload.get("encounter_id") != encounter_id or payload["round"] != offer["round"]:
        return NOT_NOW_TEXT
    if mode in MODES and mode not in offer["options"]:
        return "這一回合沒有這種作答方式。"
    if mode == "skip" and not offer["can_skip"]:
        return "這一回合不能跳過。"
    return None


def validate_compose(answer: Any, q: dict) -> Optional[str]:
    ids = {e["evidence_id"] for e in q.get("evidence") or ()}
    if (not isinstance(answer, list) or len(answer) != q.get("slots") or len(set(answer)) != len(answer)
            or any(not isinstance(a, str) or a not in ids for a in answer)):
        return COMPOSE_TEXT
    return None
