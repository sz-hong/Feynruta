"""W5 G10：回港卡（AC-JNY-07；SPEC-JOURNEY §3；w4-rulings W5-1、W5-2、W5-4～W5-9；docs/plans/w5-g10.md）。

卡在 remove_player 算、存進本人存檔 eai_v1.port.card（Hub 投遞，W5-1）；只有明確 decline 算拒絕（W5-2）；
旗標 port_cards 預設關（W5-9）；一般房什麼都不做（W5-8）。§3.5 的下一步以假的 history_view 注入。
"""
from __future__ import annotations

import json
import random
from types import SimpleNamespace

import pytest

from backend.game.expedition import apprentice, port
from backend.game.expedition.game import ExpeditionGame
from backend.tests.test_lab_kit import PACK, Box
from shared.protocol import ErrorCode, ProtocolError

SA = "solar-altitude"


class FakeHistory:
    """analysis 的下一步由測試指定（§3.5 的規則與排序由 G03 驗）。"""

    def __init__(self, nexts):
        self.nexts = nexts                    # {concept_id: (template_id, point_id)}

    def analysis(self, pack, visit_events=(), *, visit_id=None, due_points=()):
        return {"version": 1, "overall": {}, "truncated": False,
                "concepts": [{"concept_id": c, "metrics": {}, "points": [],
                              "next": ({"template_id": t, "point_id": pt, "basis": ["e1"]} if t else None)}
                             for c, (t, pt) in self.nexts.items()]}

    def director_view(self, *a, **kw):
        return None


def _box(nexts=None, users=("amy", "ben"), flag=True):
    b = Box(users)
    b.g.flags[port.PORT_FLAG] = flag
    for u in users:
        b.g.learning_ctx[u] = {"history_view": FakeHistory(nexts if nexts is not None else {}), "due_points": set()}
    return b


def _leave(b, user):
    b.deliver(b.g.remove_player(user))
    return [s for u, s in b.g._saves if u == user][-1]


def _card(save):
    return save["eai_v1"]["port"]["card"]


def test_ac_jny_07_card_is_computed_on_leave_and_saved_privately_in_eai_port():
    """AC-JNY-07：離島時算一張卡，存進本人 eai_v1.port.card；房內任何人（含本人）都收不到卡內容（Hub 投遞）。"""
    b = _box({SA: ("next.try_yourself", "p2")})
    b.clear_sent()
    save = _leave(b, "amy")
    c = _card(save)
    assert (c["kind"], c["template_id"], c["state"]) == ("try_yourself", "next.try_yourself", "offered")
    assert c["target"] == {"concept_id": SA, "point_id": "p2"}
    assert c["card_id"].startswith("pc_") and c["text"]
    assert save["eai_v1"]["port"]["declined"] == []
    blob = json.dumps([m for _, m in b.sent], ensure_ascii=False)
    assert c["card_id"] not in blob and c["text"] not in blob
    assert "ben" not in [u for u, _ in b.g._saves]
    pub = b.g.port_card_of("amy", save)
    assert pub == {k: c[k] for k in ("card_id", "kind", "template_id", "text", "target", "reason_key")}
    assert "basis" not in pub and "visit_id" not in pub


def test_ac_jny_07_due_lesson_first_then_pack_order_one_card_only():
    """SPEC-JOURNEY §3：依 §3.5 選最優先的可行項，已到期者優先；並列按章節與重點排序；只一張。"""
    b = _box({"seasons-cause": ("next.supported", "p3"), SA: ("next.lesson_due", "p4"),
              "day-length": ("next.lesson_due", "p1")})
    c = _card(_leave(b, "amy"))
    assert (c["kind"], c["target"]) == ("lesson_due", {"concept_id": "day-length", "point_id": "p1"})
    b2 = _box({SA: ("next.supported", "p3"), "seasons-cause": ("next.supported", "p4")})
    c2 = _card(_leave(b2, "amy"))
    assert (c2["kind"], c2["target"]["concept_id"]) == ("supported_retry", "seasons-cause")


def test_ac_jny_07_empty_candidates_give_kind_none():
    """AC-JNY-07 候選全空 → kind none（只顯示回大廳），沒有目標。"""
    c = _card(_leave(_box({}), "amy"))
    assert (c["kind"], c["target"], c["text"]) == ("none", None, "")


def test_ac_jny_07_explicit_decline_is_remembered_and_not_offered_again():
    """W5-2：明確 decline 寫進 declined，之後不重推；換下一個候選或 none。"""
    b = _box({SA: ("next.try_yourself", "p2"), "day-length": ("next.supported", "p1")})
    save = _leave(b, "amy")
    eai = save["eai_v1"]
    first = eai["port"]["card"]
    assert first["kind"] == "supported_retry"
    assert port.apply_choice(eai, first["card_id"], "decline") is True
    assert eai["port"]["declined"] == [["supported_retry", "day-length", "p1"]]
    assert eai["port"]["card"]["state"] == "declined"
    assert port.apply_choice(eai, first["card_id"], "decline") is False          # 冪等
    assert b.g.port_card_of("amy", save) is None
    b.add("amy", save)
    c = _card(_leave(b, "amy"))
    assert (c["kind"], c["target"]["concept_id"]) == ("try_yourself", SA)


def test_ac_jny_07_leaving_without_choosing_is_not_a_decline():
    """W5-2：不選就回大廳不算拒絕；下次同樣的下一步仍會出卡。"""
    b = _box({SA: ("next.try_yourself", "p2")})
    save = _leave(b, "amy")
    b.add("amy", save)
    save2 = _leave(b, "amy")
    assert save2["eai_v1"]["port"]["declined"] == []
    assert _card(save2)["target"] == {"concept_id": SA, "point_id": "p2"}


def test_ac_jny_07_accept_marks_chosen_and_unknown_card_is_ignored():
    b = _box({SA: ("next.try_yourself", "p2")})
    eai = _leave(b, "amy")["eai_v1"]
    assert port.apply_choice(eai, "pc_other", "accept") is False
    assert eai["port"]["card"]["state"] == "offered"
    assert port.apply_choice(eai, eai["port"]["card"]["card_id"], "accept") is True
    assert eai["port"]["card"]["state"] == "chosen" and eai["port"]["declined"] == []
    with pytest.raises(ValueError):
        port.apply_choice(eai, eai["port"]["card"]["card_id"], "maybe")


def test_ac_jny_07_port_choice_inside_a_room_is_wrong_step():
    """docs/plans/w5-g10 §4：EXP_PORT_CHOICE 只在港口有效；房內收到 → WRONG_STEP。"""
    b = _box({SA: ("next.try_yourself", "p2")})
    with pytest.raises(ProtocolError) as ei:
        b.g.handle("amy", "EXP_PORT_CHOICE", SimpleNamespace(card_id="pc_x", action="accept"))
    assert ei.value.code == ErrorCode.WRONG_STEP


def test_ac_jny_07_flag_off_and_general_room_write_no_port_field():
    """W5-8、W5-9：旗標關 → 擴充房存檔沒有 port；一般房（exp_ai 0）也沒有，存檔與舊版相同。"""
    save = _leave(_box({SA: ("next.try_yourself", "p2")}, flag=False), "amy")
    assert "port" not in (save.get("eai_v1") or {})
    g = ExpeditionGame(PACK, "amy", rng=random.Random(0), clock=lambda: 1000.0)
    g.flags[port.PORT_FLAG] = True
    g.add_player("amy")
    g.remove_player("amy")
    s = g._saves[-1][1]
    assert "eai_v1" not in s
    assert g.port_card_of("amy", s) is None


def test_ac_jny_07_old_save_without_port_defaults():
    """舊存檔缺 port → 預設值；Hub 查卡回 None。"""
    st = port.port_state({})
    assert st == {"card": None, "declined": [], "last_context": {}, "recap_used": [], "seen_variants": []}
    b = _box({})
    assert b.g.port_card_of("amy", {"eai_v1": {"npc": {}}}) is None
    assert b.g.port_card_of("amy", {}) is None


def test_ac_jny_07_declined_memory_is_capped_fifo():
    eai = {}
    for i in range(port.DECLINED_MAX + 3):
        eai["port"] = {**port.port_state(eai), "card": {"card_id": f"c{i}", "state": "offered", "kind": "try_yourself",
                                                        "target": {"concept_id": SA, "point_id": f"q{i}"}}}
        port.apply_choice(eai, f"c{i}", "decline")
    d = eai["port"]["declined"]
    assert len(d) == port.DECLINED_MAX and d[0][2] == "q3" and d[-1][2] == f"q{port.DECLINED_MAX + 2}"


BAMBOO = "sa-p2-bamboo"


def _ready_apprentice(b, user, point="p2"):
    """companion 測試同款：本人學徒在 SA 該重點已可示範（W5-4）。"""
    apprentice.on_settled(b.p(user).eai, b.g.pack, apprentice.Fact(kind="talk_answered", concept_id=SA,
                                                                   point_id=point, event_id="att_a:answered:1",
                                                                   verdict="ok"))


def test_w5_11_transfer_card_uses_the_unseen_reverse_context_prompt():
    """W5-11、W5h：遷移卡只取 reverse（今天只有 SA p2 的 sa-p2-bamboo）；文字＝範本＋核可邀請句，沒有就是通用句。"""
    b = _box({SA: ("next.transfer", "p2")})
    c = _card(_leave(b, "amy"))
    ctx = b.g.pack.transfer_contexts(SA, "p2")[0]
    assert ctx.variant_id == BAMBOO and "reverse" in ctx.variant_kind
    assert c["kind"] == "transfer"
    assert c["target"] == {"concept_id": SA, "point_id": "p2", "context_id": ctx.context_key, "variant_id": BAMBOO}
    assert ctx.prompt not in c["text"] and ctx.invite == ""        # W5h：不附完整題幹；邀請句未核可 → 通用句
    assert c["text"] == port.TRANSFER_GENERAL.format(name=b.g.pack.concept(SA).point("p2").name)
    probes = [v for v in b.g.pack.variants if v.probe]
    assert all(v.prompt not in c["text"] for v in probes)          # 不描述試玩探針


def test_w5_11_no_reverse_context_falls_back_to_next_priority():
    """W5-11：其他重點沒有反推情境 → 不出遷移卡，退到下一優先；都沒有 → none。"""
    b = _box({"day-length": ("next.transfer", "p1"), "seasons-cause": ("next.try_yourself", "p2")})
    c = _card(_leave(b, "amy"))
    assert (c["kind"], c["target"]["concept_id"]) == ("try_yourself", "seasons-cause")
    assert _card(_leave(_box({"day-length": ("next.transfer", "p1")}), "amy"))["kind"] == "none"


def test_w5_11_shown_correction_variant_counts_as_seen():
    """W5-11：本人已被展示過的更正變式算已見（sa-p2-bamboo 看過 → 剩下 two-poles 是 control，不出遷移卡）；
    沒被展示過的算未見。"""
    b = _box({SA: ("next.transfer", "p2"), "seasons-cause": ("next.supported", "p1")})
    b.p("amy").eai.setdefault("pending", {})["k-old"] = {"x": {"stage": "done", "seen_variants": [BAMBOO]}}
    save = _leave(b, "amy")
    assert BAMBOO in save["eai_v1"]["port"]["seen_variants"]
    assert _card(save)["kind"] == "supported_retry"
    b2 = _box({SA: ("next.transfer", "p2")})
    b2.p("amy").eai["port"] = {"last_context": {f"{SA}:p2": BAMBOO}}
    assert _card(_leave(b2, "amy"))["kind"] == "none"


def test_w5_4_teach_check_card_from_companion_api_when_no_next_step():
    """W5-4：沒有 §3.5 可行項、學徒有可玩的檢查互動 → 教學徒卡；未見場景用完 → 沒有卡。"""
    b = _box({})
    _ready_apprentice(b, "amy")
    c = _card(_leave(b, "amy"))
    assert (c["kind"], c["template_id"], c["target"]) == ("teach_check", "port.teach_check",
                                                          {"concept_id": SA, "point_id": "p2"})
    b2 = _box({})
    _ready_apprentice(b2, "amy")
    b2.p("amy").eai["port"] = {"seen_variants": [BAMBOO, "sa-p2-two-poles"]}
    assert _card(_leave(b2, "amy"))["kind"] == "none"


def test_w5_12_one_card_only_by_priority_transfer_before_teach_check():
    """W5-12：一次只一張，依 §3.5 優先序；教學徒卡不搶 §3.5 的下一步。"""
    b = _box({SA: ("next.transfer", "p2")})
    _ready_apprentice(b, "amy")
    c = _card(_leave(b, "amy"))
    assert c["kind"] == "transfer"
    assert isinstance(c, dict) and "cards" not in c


def test_w5_6_cross_pack_recall_does_not_change_the_card():
    a = _box({SA: ("next.try_yourself", "p2")})
    b = _box({SA: ("next.try_yourself", "p2")})
    b.g.flags["cross_pack_recall"] = True
    ca, cb = _card(_leave(a, "amy")), _card(_leave(b, "amy"))
    assert ca == cb


def test_ac_jny_07_card_text_has_no_score_or_teammate():
    """SPEC-JOURNEY §3：只描述行為；不出現分數、隊友。"""
    for kind, tpl in port.CARD_TEXT.items():
        t = tpl.format(name="X")
        assert not any(ch.isdigit() for ch in t) and "不會" not in t and "太慢" not in t, kind
    c = _card(_leave(_box({SA: ("next.try_yourself", "p2")}), "amy"))
    assert "ben" not in c["text"]
