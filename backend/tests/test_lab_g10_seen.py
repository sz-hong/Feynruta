"""W5h G10 遷移卡的「已見」（PM PR #82 補充 §3.1–3.3；docs/plans/w5-g10.md §9）。

已見是本人、跨趟永久：看過題面、解法或相同情境（更正、示範、觀摩）都算；歷程截斷或不明 → 不出遷移卡；
承諾的反推任務不能在再登島時被 control 或探針換掉；卡片文字用主題包核可的邀請句，沒有就用通用句。
"""
from __future__ import annotations

from types import SimpleNamespace

from backend.game.expedition import port
from backend.tests.test_lab_port_card import SA, _box, _card, _leave

BAMBOO = "sa-p2-bamboo"
FLAGPOLE = "sa-p2-flagpole"
NEXT = {SA: ("next.transfer", "p2")}


_N = iter(range(10_000))


def _ev(verb, **kw):
    """最小的本人事件（只用到已見判定讀的欄位；不經 validate_event）。"""
    return {"verb": verb, "event_id": f"e-{verb}-{next(_N)}", "username": "amy", "visit_id": None, **kw}


def test_w5h_a1_observer_who_saw_the_solution_gets_no_transfer_card():
    b = _box(NEXT)
    b.p("amy").events_mem.append(_ev("revealed", revealed_as="observing", covers_item_ids=[FLAGPOLE]))
    save = _leave(b, "amy")
    assert FLAGPOLE in save["eai_v1"]["port"]["exposed_items"]
    assert _card(save)["kind"] != "transfer"


def test_w5h_a1_demo_or_correction_counts_as_seeing_the_solution():
    for verb, kw in (("answer_seen", {"answer_kind": "apprentice_demo"}), ("peer_result_seen", {})):
        b = _box(NEXT)
        b.p("amy").events_mem.append(_ev(verb, covers_item_ids=[FLAGPOLE], **kw))
        assert _card(_leave(b, "amy"))["kind"] != "transfer", verb
    b = _box(NEXT)
    b.p("amy").eai.setdefault("pending", {})[b.g._pkey()] = {FLAGPOLE: {"stage": "done", "assist": ["evidence_shown"]}}
    assert _card(_leave(b, "amy"))["kind"] != "transfer"


def test_w5h_a1_independent_success_alone_still_gets_the_card():
    b = _box(NEXT)
    b.p("amy").events_mem.append(_ev("revealed", revealed_as="locked", covers_item_ids=[FLAGPOLE]))
    b.p("amy").events_mem.append(_ev("predicted", item_id=FLAGPOLE, context_id="flagpole-box", verdict="ok"))
    c = _card(_leave(b, "amy"))
    assert c["kind"] == "transfer" and c["target"]["variant_id"] == BAMBOO


def test_w5h_a1_every_context_is_kept_not_only_the_last_one_per_point():
    """last_context 只留每個重點最後一個情境；已見另外全留，所以較早看過的竹竿題不會被忘掉。"""
    b = _box(NEXT)
    p = b.p("amy")
    p.events_mem.append(_ev("revised", item_id=BAMBOO, context_id=BAMBOO, concept_id=SA, point_id="p2"))
    p.events_mem.append(_ev("predicted", item_id=FLAGPOLE, context_id="flagpole-box", concept_id=SA, point_id="p2"))
    save = _leave(b, "amy")
    st = save["eai_v1"]["port"]
    assert st["last_context"] == {f"{SA}:p2": "flagpole-box"} and BAMBOO in st["seen_ids"]
    assert _card(save)["kind"] != "transfer"


def test_w5h_a1_seen_record_is_permanent_across_visits():
    b = _box(NEXT)
    b.p("amy").events_mem.append(_ev("answer_seen", answer_kind="correction", covers_item_ids=[BAMBOO]))
    save = _leave(b, "amy")
    b2 = _box(NEXT)
    b2.p("amy").eai = save["eai_v1"]
    b2.g.remove_player("amy")
    b2.g.add_player("amy", save)                              # 再登島（重連同理：存檔沿用）
    assert _card(_leave(b2, "amy"))["kind"] != "transfer"


def test_w5h_a1_trimmed_history_never_becomes_unseen():
    b = _box(NEXT)
    st = port.port_state(b.p("amy").eai)
    port._cap(st, "seen_ids", [f"x{i}" for i in range(port.SEEN_MAX + 1)])
    assert st["seen_trimmed"] and not port.history_known({**st, "seen_v": port.SEEN_VERSION})
    b.p("amy").eai["port"] = {**st, "seen_v": port.SEEN_VERSION}
    assert _card(_leave(b, "amy"))["kind"] != "transfer"


def test_w5h_a1_old_save_with_history_but_no_record_is_unknown():
    """舊存檔：有 last_context（只記每重點最後一個情境）但沒有已見紀錄版本 → 歷程不明，不出遷移卡。"""
    b = _box(NEXT)
    b.p("amy").eai["port"] = {"last_context": {f"{SA}:p1": "ctx-old"}}
    save = _leave(b, "amy")
    assert save["eai_v1"]["port"]["seen_unknown"] is True
    assert _card(save)["kind"] != "transfer"


def test_w5h_a1_cleared_save_with_old_evidence_is_unknown_and_keeps_what_it_can():
    st = port.port_state({})
    port.mark_history(st, {}, None, prior=[_ev("revised", item_id=BAMBOO, context_id=BAMBOO)])
    assert st["seen_unknown"] is True and BAMBOO in st["seen_ids"]
    fresh = port.port_state({})
    port.mark_history(fresh, {}, None)
    assert port.history_known(fresh)


def test_w5h_a3_invite_from_the_pack_or_a_general_sentence():
    ctx = SimpleNamespace(variant_id="v1", context_key="v1", item_id="it", variant_kind=("reverse",), prompt="很長的題幹",
                          invite="換一晚的日誌，哪件事先做？")
    b = _box(NEXT)
    analysis = b.g.analysis_for(b.p("amy"))
    kw = dict(eai={}, declined=[], visit_id="v", created_at=0, teach_seam=lambda *a: None)
    c = port.choose_card(analysis, b.g.pack, transfer_seam=lambda *a: ctx, **kw)
    assert c["text"].endswith("換一晚的日誌，哪件事先做？") and "很長的題幹" not in c["text"]
    c2 = port.choose_card(analysis, b.g.pack, transfer_seam=lambda *a: SimpleNamespace(**{**vars(ctx), "invite": ""}),
                          **kw)
    assert "很長的題幹" not in c2["text"] and c2["text"] == port.TRANSFER_GENERAL.format(
        name=b.g.pack.concept(SA).point("p2").name)


def test_w5h_a2_promised_reverse_task_is_not_swapped_at_landing():
    """再登島時承諾的竹竿題已經看過（或不再提供）→ 自由探索，不換成 control、探針或村民。"""
    b = _box(NEXT)
    c = _card(_leave(b, "amy"))
    assert c["kind"] == "transfer"
    save = [s for u, s in b.g._saves if u == "amy"][-1]
    port.apply_choice(save["eai_v1"], c["card_id"], "accept")
    save["eai_v1"]["port"].setdefault("seen_ids", []).append(BAMBOO)             # 中間在別處看過了
    b.g.add_player("amy", save)
    goal = b.g.landing_goal_of(b.p("amy"))
    assert goal["state"] == "free" and goal["encounter_id"] is None and goal["kind"] == "transfer"
