"""W4 步驟 5：關主個人化選題接線（AC-EAI-07 P1；SPEC-EXP-AI §3.4；w4-rulings X-8）。

learning.director.pick_boss_items 決定誰拿哪一題；lab-engine 照舊用 boss_round_question 依 offset 產生候選
（遊戲亂數序列不變），pick_reason 只在本人的 EXP_BATTLE 副本／回覆，寫一筆本人的 suggested {source: boss}。
現有主題包的關主題沒有 context_id（裁定 6：不判新情境），這裡以包一層的候選帶 context_id。
"""
from __future__ import annotations

import json

import pytest

import backend.game.expedition.coop as coop_mod
from backend.learning.director import BOSS_REASON, DirectorView, SureWrong
from backend.tests.test_lab_kit import Box
from backend.tests.test_lab_director import FakeHistory
from shared.protocol import is_private_only

BOSS = "z2-boss"


@pytest.fixture
def ctx_questions(monkeypatch):
    real_q = coop_mod.boss_round_question

    def talk_only(pack, concept_ids, round_no, last_type, rng, exclude=None):
        return concept_ids[0], "talk"

    def with_ctx(pack, cid, qtype, round_no, rng, offset=0, ai_fogs=(), exclude=None):
        q, key = real_q(pack, cid, qtype, round_no, rng, offset=offset, ai_fogs=ai_fogs, exclude=exclude)
        return q, {**key, "context_id": f"ctx{offset}"}
    monkeypatch.setattr(coop_mod, "boss_round_type", talk_only)
    monkeypatch.setattr(coop_mod, "boss_round_question", with_ctx)


def _box(flag):
    b = Box(("amy", "ben"), seed=3)
    b.g.flags.update(strategy_registry_enabled=flag, boss_phases=False, boss_explain_modes=False)   # 題型由測試固定
    return b


def _start(b):
    enc = b.g.world.encounters[BOSS]
    for u in ("amy", "ben"):
        b.p(u).current = None
    outs = b.g._battle_start(enc, ["amy", "ben"], None)
    b.deliver(outs)
    return outs


def _keys(b):
    return {u: b.p(u).current["key"] for u in ("amy", "ben")}


def test_ac_eai_07_sure_wrong_player_gets_the_new_context_item_with_a_private_reason(ctx_questions):
    """AC-EAI-07：甲在某重點有未解決的信心 3 答錯（沒在 ctx1 結算過）→ 甲拿到第 2 題（slot 1，新情境），
    乙拿最小的未取 slot 0；同回合題型一致；pick_reason 只在甲的 EXP_BATTLE；甲寫一筆 suggested {boss}。"""
    base = _box(False)
    _start(base)
    plain = _keys(base)
    target = plain["ben"]["point_id"]                    # 原本給乙的那題（slot 1）
    b = _box(True)
    cid = b.g.world.encounters[BOSS].ref.get("concept_ids", [b.g.world.encounters[BOSS].concept_id])[0]
    b.g.learning_ctx["amy"] = {"history_view": FakeHistory(DirectorView(
        "jh-science-seasons", cid, sure_wrong=(SureWrong(target, ("e1", "e2"), frozenset({"ctx0"})),)))}
    b.g.learning_ctx["ben"] = {"history_view": FakeHistory(DirectorView("jh-science-seasons", cid))}
    outs = _start(b)
    got = _keys(b)
    assert got["amy"]["item_id"] == plain["ben"]["item_id"] and got["ben"]["item_id"] == plain["amy"]["item_id"]
    assert b.p("amy").current["qtype"] == b.p("ben").current["qtype"] == "talk"
    amy = [m["payload"] for m in b.got("amy", "EXP_BATTLE")]
    assert amy and amy[0]["pick_reason"] == {"reason_key": BOSS_REASON, "point_id": target}
    assert all(is_private_only(o.message) for o in outs if "pick_reason" in o.message.get("payload", {}))
    ben_dump = json.dumps(b.got("ben"), ensure_ascii=False)
    assert "pick_reason" not in ben_dump and BOSS_REASON not in ben_dump
    assert "pick_reason" not in json.dumps(b.g._battle_public(b.g.battles[BOSS]))
    assert b.g._coop_reply("amy")["pick_reason"]["reason_key"] == BOSS_REASON     # 發起者的回覆（本人）
    assert "pick_reason" not in b.g._coop_reply("ben")
    ev = [e for e in b.p("amy").events_mem if e["verb"] == "suggested"]
    assert [(e["source"], e["trigger"], e["item_id"], e["point_id"]) for e in ev] == [
        ("boss", "boss_round", got["amy"]["item_id"], target)]
    assert not [e for e in b.p("ben").events_mem if e["verb"] == "suggested"]


def test_ac_eai_07_no_compatible_player_keeps_the_original_order(ctx_questions):
    """沒有相容者 → 原出題順序，沒有 pick_reason、沒有 suggested。"""
    base = _box(False)
    _start(base)
    b = _box(True)
    for u in ("amy", "ben"):
        b.g.learning_ctx[u] = {"history_view": FakeHistory(lambda cid: DirectorView("jh-science-seasons", cid))}
    _start(b)
    assert {u: k["item_id"] for u, k in _keys(b).items()} == {u: k["item_id"] for u, k in _keys(base).items()}
    assert "pick_reason" not in json.dumps(b.sent)
    assert not [e for u in ("amy", "ben") for e in b.p(u).events_mem if e["verb"] == "suggested"]


def test_pm2_flag_off_boss_rounds_are_unchanged(ctx_questions):
    """PM-2：旗標關 → 不讀歷史、題目與亂數序列同 P0。"""
    b = _box(False)
    h = FakeHistory(DirectorView("jh-science-seasons", "x"))
    b.g.learning_ctx["amy"] = {"history_view": h}
    _start(b)
    assert not h.calls and "pick_reason" not in json.dumps(b.sent)
