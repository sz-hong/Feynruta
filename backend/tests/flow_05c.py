"""AC-EXT-05c（SPEC-COOP §3，W4 PM 指定）的共用步驟：旗標兩側、私人副本、草稿、斷言。

規則出處：SPEC-EXP-AI §4.1 第 3、4、6 步；docs/plans/w4-rulings.md §3 PM-2、PM-4、PM-6；SPEC-EXP-LAB §2.5
（發布閘門）、P24／P30（P0 離組續做與個人提前揭曉）、L06／L14／M3（提前結束、noon_any、逾時轉觀摩）。

**旗標關（P0）**：「甲提早進私人副本」= P0 的離組續做（`leave` → `EXP_INTERACT solo_lab`，P24）＋個人提前揭曉
（P30）。沒有草稿；甲的私人內容用金絲雀放在只回本人的欄位。PM-2：私人副本的旗標不得移除這條路。

**旗標開**：`continue_solo`（protocol §EAI P1-A）轉入私人副本，不離組；甲在副本送出草稿。

草稿的協定**規格還沒有寫**：SPEC-EXP-AI §4.1 第 4 步與 PM-4 定了規則，但 protocol.md 的 P1-A 表只有
`continue_solo`、`role_yield`。下面的 `submit_draft`／`view_draft` 是本測試**假設**的形狀（`EXP_LAB`
action `draft {text}`、`draft_view {user}`，回 `RESULT.private.draft.text`）。lab-engine 定案後只改這兩個函式。
"""
from __future__ import annotations

import json
from typing import Optional

from backend.game.expedition import apprentice
from backend.tests.flow_harness import (EV_OK, ITEM, LAB_ENC, PATH, PREDICT_OK, PREDICT_WRONG, VARIANT_OK, FlowServer,
                                        FlowUser, Oracle, raw_text)

FLAGS = {"off": {"lab_roles": False, "lab_continue_solo": False},
         "on": {"lab_roles": True, "lab_continue_solo": True}}
ROLES = {"operator", "observer", "verifier", "explainer"}             # SPEC-EXP-AI §4.1 第 4 步、w4-lab §2.1
NOON = PATH[-1]

# 只送本人的訊框類型；其餘是廣播或組員投影（同 test_flow_privacy）
PERSONAL = {"RESULT", "ERROR", "EXP_STATE", "EXP_RESULT", "EXP_CLEAR", "LEARNING_UPDATE", "EXP_TALK", "KICKED",
            "AI_STATUS", "EXP_GUIDE", "EXP_DIRECTOR"}
PRIVATE_KEYS = {"choice_id", "choice_ids", "confidence", "use_charm", "verdict", "assist", "analysis", "locked",
                "private", "hint", "demo", "variant", "probe", "mistakes", "draft", "text"}


def canary(user: str, field: str) -> str:
    return f"CANARY05C-{user}-{field}-9b2e"


def new_server(tmp_path, flags: str) -> FlowServer:
    return FlowServer(tmp_path / f"ext05c-{flags}.db", **FLAGS[flags])


# ---------------------------------------------------------------------- 草稿（假設的協定，見模組說明）

def submit_draft(u: FlowUser, lab_id: str, text: str) -> dict:
    return u.lab_ok("draft", lab_id, text=text)


def view_draft(u: FlowUser, lab_id: str, author: str) -> dict:
    return u.lab("draft_view", lab_id, user=author)


def draft_text(reply: dict) -> Optional[str]:
    if reply.get("type") != "RESULT":
        return None
    d = ((reply["payload"].get("private") or {}).get("draft")) or {}
    return d.get("text")


# ---------------------------------------------------------------------- 甲的私人副本

def private_copy(srv: FlowServer, amy: FlowUser, lab_id: str, flags: str) -> str:
    """甲（已 locked）提早進私人副本，回副本的 lab_id。關：P0 離組續做（P24）；開：continue_solo。"""
    if flags == "off":
        amy.lab_ok("leave", lab_id)                                          # P09：掛 departed
        c = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})
        assert c["lab"]["continues"], c["lab"]                               # P24 個人續做實例
        return c["lab"]["lab_id"]
    r = amy.lab_ok("continue_solo", lab_id)
    lab = r.get("lab") or {}
    assert (r.get("private") or {}).get("stage") == "locked" or lab.get("continues"), r
    return lab.get("lab_id", lab_id)


def finish_private(srv: FlowServer, o: Oracle, amy: FlowUser, sid: str, wrong: bool) -> None:
    """副本裡個人提前揭曉（P30）＋證據（＋變式），送出。"""
    rev = 0
    for v in PATH[1:]:
        rev = amy.lab_ok("move", sid, control_id="sun", value_id=v, rev=rev)["lab"]["controls"]["sun"]["rev"]
    ev = amy.lab_ok("evidence", sid, item_id="sa-p2-ev", choice_ids=EV_OK)
    if wrong:
        vid = ev["private"]["variant"]["item_id"]
        amy.lab_ok("transfer", sid, item_id=vid, choice_ids=VARIANT_OK[vid])
    assert o.rec(amy.name).get("stage") == "done", o.rec(amy.name)


# ---------------------------------------------------------------------- 讀與斷言

def predicted(srv: FlowServer, user: str) -> list[tuple]:
    return srv.rows("SELECT attempt_id, choice_ids, confidence, verdict FROM expedition_evidence "
                    "WHERE username = ? AND verb = 'predicted' AND item_id = ?", user, ITEM)


def peer_steps(srv: FlowServer) -> list[tuple]:
    """有 `peer` 協助的步驟列（SPEC-EVENT assistance）。"""
    return [r for r in srv.rows("SELECT username, verb, stage, assistance FROM expedition_evidence "
                                "WHERE assistance IS NOT NULL")
            if "peer" in (json.loads(r[3]) if r[3] else [])]


def apprentice_state(o: Oracle, user: str) -> str:
    g = o.game(user)
    f = g._item_fields(ITEM)
    return apprentice.state_of(apprentice.load(o.player(user).eai, g.pack), f["concept_id"], f["point_id"])


def lab_snapshot(u: FlowUser, lab_id: str, since: int = 0) -> Optional[dict]:
    for f in reversed(u.frames[since:]):
        lab = (f.get("payload") or {}).get("lab") if isinstance(f.get("payload"), dict) else None
        if isinstance(lab, dict) and lab.get("lab_id") == lab_id:
            return lab
    return None


def assert_nothing_private_from(frames: list[dict], secrets: list[str], who: str) -> None:
    """金絲雀逐則掃；廣播類訊框不得帶私人欄位（SPEC-EXP-LAB §3.1 白名單、PM-4）。"""
    text = raw_text(frames)
    for s in secrets:
        assert s not in text, f"{who} received {s}"
    for f in frames:
        if f.get("type") in PERSONAL:
            continue
        for k in _keys(f.get("payload")):
            assert k not in PRIVATE_KEYS, (who, f.get("type"), k)


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not (k == "variant" and isinstance(v, int)):              # 遭遇外觀的 variant（整數）
                yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


def roles_of(lab: dict) -> dict[str, Optional[str]]:
    return {m["user"]: m.get("role") for m in lab.get("members", [])}


def assert_roles(lab: dict, flags: str) -> None:
    """旗標關：沒有角色（protocol P1-A：null 或不出現）。開：每位組員都有角色，四個職責都有人擔（人少時兼任，
    SPEC-EXP-AI §4.1 第 4 步「兩人各兼兩職，三人由第三人兼講解，單人可切換全部工具」），沒有空缺。"""
    roles = roles_of(lab)
    if flags == "off":
        assert lab.get("role_set_id") is None and all(r is None for r in roles.values()), lab
        return
    assert lab.get("role_set_id"), lab
    assert roles and all(roles.values()), roles
    short = {"op": "operator", "obs": "observer", "ver": "verifier", "exp": "explainer"}
    covered = set()
    for r in roles.values():                                         # 組合 ID（w4-lab §2.1：op+obs、ver+exp）
        covered |= {short.get(x, x) for x in r.split("+")}
    assert covered >= ROLES, roles
