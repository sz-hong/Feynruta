"""W4 步驟 4：查證／講解草稿（PM-4；w4-rulings I-1–I-3；protocol「EAI P1-A」`draft`、`draft_view`、`members[].has_draft`）。

G01 的嚴格模型（ExpLabPayload 的 `draft {text}`／`draft_view {user}`）在 g01-w4c 平行補上；這裡在狀態機層以
同欄位名的輕量 payload 直接呼叫 `lab_action`，合併後 flow_05c 走真的協定。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from backend.game.plan import LabPlan
from backend.tests.test_lab_kit import EV_OK, Box
from shared.protocol import ErrorCode

SECRET = "CANARY-DRAFT-amy-7f3a"
FOUR = ("ben", "dee", "amy", "cal")          # 加入順序：operator、observer、verifier、explainer


def _pl(lab_id, action, **kw):
    base = dict(lab_id=lab_id, action_id=f"d-{action}-{len(kw)}-{kw.get('user', '')}", action=action,
                control_id=None, rev=None, value_id=None, text=None, user=None)
    return SimpleNamespace(**{**base, **kw})


def _act(b, who, lab_id, action, **kw):
    res = b.g.lab_action(who, _pl(lab_id, action, **kw))
    assert isinstance(res, LabPlan)
    return b.run(res)


def _group(users=FOUR, roles=True, solo=True):
    b = Box(users)
    b.g.flags.update(lab_roles=roles, lab_continue_solo=solo)
    b.interact(users[0], "group_lab")
    lab = b.lab_id(users[0])
    for u in users[1:]:
        b.lab(u, "join", lab_id=lab)
    b.lab(users[0], "start")
    return b, lab


def _amy_private_draft(b, lab):
    b.lab("amy", "predict", choice_id="outside", level=2)
    sid = b.lab("amy", "continue_solo")["lab"]["lab_id"]
    r = _act(b, "amy", sid, "draft", text=f"  {SECRET}\x07  ")
    return sid, r


def test_pm4_draft_is_private_until_joint_reveal_then_viewer_gets_peer_on_next_step():
    """PM-4、I-1–I-3：甲（查證者）在私人副本送草稿，只回本人 private.draft；共同揭曉前（含甲個人提前揭曉）
    draft_view 回 WRONG_STEP 且不帶內容，組員實收訊息只見 has_draft；共同揭曉後乙展開 → 乙下一次證據列記 peer，
    已鎖定的 predicted 不回寫；丁先交再看 → 沒有 peer。"""
    b, lab = _group()
    b.clear_sent()
    sid, r = _amy_private_draft(b, lab)
    assert r["private"]["draft"] == {"author": "amy", "role": "verifier", "text": SECRET}
    assert b.err(_act, b, "amy", sid, "draft", text="again").code == ErrorCode.ALREADY_SUBMITTED
    for u in ("ben", "dee"):
        e = b.err(_act, b, u, lab, "draft_view", user="amy")
        assert e.code == ErrorCode.WRONG_STEP and SECRET not in json.dumps(e.detail or {}) + str(e)
    b.noon("amy")                                                     # P30 個人提前揭曉不解鎖
    assert b.err(_act, b, "ben", lab, "draft_view", user="amy").code == ErrorCode.WRONG_STEP
    for u in ("ben", "dee", "cal"):
        b.lab(u, "predict", choice_id="inside", level=1) if u != "cal" else b.lab(u, "observe")
    pub = b.g._lab_public(b.g.labs[lab])
    assert {m["user"]: m.get("has_draft") for m in pub["members"]}["ben"] is False
    holder = b.g.labs[lab].holder
    b.noon(holder)
    assert b.g.labs[lab].phase == "revealed"
    for u in ("ben", "dee", "cal"):
        assert SECRET not in json.dumps(b.got(u)), u
    assert SECRET not in json.dumps(b.g.private_of(b.p("ben")) or {})
    locked = [e for e in b.events("predicted")]
    v = _act(b, "ben", lab, "draft_view", user="amy")
    assert v["private"]["draft"]["text"] == SECRET
    b.lab("ben", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    b.lab("dee", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    _act(b, "dee", lab, "draft_view", user="amy")
    peer = [(e["username"], e["verb"]) for e in b.events() if "peer" in (e.get("assistance") or [])]
    assert peer == [("ben", "provided_evidence")]
    assert b.events("predicted") == locked


def test_pm4_draft_needs_roles_flag_and_a_verifier_or_explainer_role():
    """I-2：旗標關 → WRONG_STEP；當值角色不含查證／講解（四人局的操作者）→ WRONG_STEP；預測前 → WRONG_STEP。"""
    b, lab = _group(roles=False)
    b.lab("ben", "predict", choice_id="inside", level=1)
    assert b.err(_act, b, "ben", lab, "draft", text="x").code == ErrorCode.WRONG_STEP
    b, lab = _group()
    assert b.err(_act, b, "amy", lab, "draft", text="x").code == ErrorCode.WRONG_STEP          # 還在 predict
    for u in FOUR:
        b.lab(u, "predict", choice_id="inside", level=1)
    assert b.err(_act, b, "ben", lab, "draft", text="x").code == ErrorCode.WRONG_STEP          # operator
    assert _act(b, "amy", lab, "draft", text="ok")["private"]["draft"]["role"] == "verifier"
    assert b.err(_act, b, "cal", lab, "draft", text="   ").code == ErrorCode.INVALID_MESSAGE    # 去空白後空


def _draft_keys(obj):
    """payload 裡名稱含 draft 的鍵（has_draft 與控制項 reason_draft 的鍵名除外）。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and "draft" in k and k not in ("has_draft", "reason_draft"):
                yield k
            yield from _draft_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _draft_keys(v)


def test_pm4_exp_state_never_carries_draft_text_for_any_recipient():
    """protocol「EAI P1-A」：草稿內容不得出現在 EXP_STATE（推播、重連快照）、EXP_LAB 推播；任何收件人都一樣。
    作者本人的草稿只在本人 EXP_LAB 回覆（RESULT）的 private.draft，重連後也是（回覆，不是推播）。"""
    b, lab = _group()
    b.clear_sent()
    sid, r = _amy_private_draft(b, lab)
    assert r["private"]["draft"]["text"] == SECRET                     # 作者的 RESULT
    assert "draft" not in (b.g.private_of(b.p("amy")) or {})          # EXP_STATE.private
    b.deliver(b.g.on_disconnect("amy"))
    b.deliver(b.g.on_reconnect("amy"))
    for u in FOUR:
        for m in b.got(u):
            if m["type"] in ("EXP_STATE", "EXP_LAB", "EXP_WORLD", "EXP_SCENE"):
                assert not list(_draft_keys(m["payload"])), (u, m["type"])
                assert SECRET not in json.dumps(m, ensure_ascii=False), (u, m["type"])
    again = _act(b, "amy", sid, "draft_view", user="amy")             # 重連後：本人回覆取回自己的草稿
    assert again["private"]["draft"] == {"author": "amy", "role": "verifier", "text": SECRET}


def test_i15_draft_and_draft_view_result_private_is_only_the_draft():
    """I-15：draft／draft_view 的 RESULT.private 只有 {draft: {author, role, text}}，不是完整 private 快照。"""
    b, lab = _group()
    sid, r = _amy_private_draft(b, lab)
    assert r["private"] == {"draft": {"author": "amy", "role": "verifier", "text": SECRET}}
    v = _act(b, "amy", sid, "draft_view", user="amy")
    assert v["private"] == {"draft": {"author": "amy", "role": "verifier", "text": SECRET}}
