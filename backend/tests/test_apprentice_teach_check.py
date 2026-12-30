"""G05 W5-4：回港「已教會學徒」卡的「學徒示範、玩家檢查」純規則 API（SPEC-EXP-AI §3.1；SPEC-JOURNEY §3）。

學徒在本人未見的新場景（非探針變式）依已教規則示範；玩家可「換條件」或「指出缺少的證據」。
不替玩家增加掌握：只在展示時記曝光 answer_seen（apprentice_demo），不寫評量事件、不改存檔。
"""
from __future__ import annotations

import copy
import json

import pytest

from backend.game.expedition import apprentice as ap
from backend.learning.events import validate_event, make_event_id
from backend.tests.test_expedition import seasons  # noqa: F401（fixture）

SA = "solar-altitude"
ITEM = "sa-p2-flagpole"


def ready(pack, point="p2"):
    eai: dict = {}
    ap.on_settled(eai, pack, ap.Fact(kind="talk_answered", concept_id=SA, point_id=point,
                                     event_id="att_a:answered:1", verdict="ok"))
    return eai


def start(eai, pack, **kw):
    return ap.teach_check_start(eai, pack, concept_id=SA, **kw)


# ---------------------------------------------------------------------- 可用條件

def test_w5_4_needs_a_ready_point(seasons):
    """W5-4：學徒沒有可示範的重點 → 沒有互動（卡片退回同目標任務）。練習中也不算。"""
    assert start({}, seasons) is None
    eai: dict = {}
    ap.on_settled(eai, seasons, ap.Fact(kind="retell", concept_id=SA, point_id="p2", event_id="e1", verdict="ok"))
    assert ap.state_of(ap.load(eai, seasons), SA, "p2") == ap.PRACTICING
    assert start(eai, seasons) is None
    assert not ap.teach_check_available(eai, seasons, concept_id=SA)


def test_w5_4_uses_unseen_non_probe_scene(seasons):
    """W5-4：場景是本人未見的非探針變式，依活動 variant_ids 順序；探針永遠不用。"""
    eai = ready(seasons)
    tc = start(eai, seasons)
    assert tc.public()["scene"]["variant_id"] == "sa-p2-bamboo"
    tc = start(eai, seasons, seen_variant_ids=("sa-p2-bamboo",))
    assert tc.public()["scene"]["variant_id"] == "sa-p2-two-poles"
    assert start(eai, seasons, seen_variant_ids=("sa-p2-bamboo", "sa-p2-two-poles")) is None   # 不假裝有新內容
    assert not ap.teach_check_available(eai, seasons, concept_id=SA,
                                        seen_variant_ids=("sa-p2-bamboo", "sa-p2-two-poles"))


def test_w5_4_point_without_activity_has_no_check(seasons):
    """W5-4：可示範的重點沒有活動與判準 → 沒有互動；同概念有其他可用重點時改用它。"""
    eai = ready(seasons, point="p1")
    assert start(eai, seasons) is None
    ap.on_settled(eai, seasons, ap.Fact(kind="talk_answered", concept_id=SA, point_id="p2", event_id="e2",
                                        verdict="ok"))
    assert start(eai, seasons, point_id="p1").public()["point_id"] == "p2"


@pytest.mark.parametrize("mode", ["hidden", "muted"])
def test_w5_4_modes_do_not_block_invited_check(seasons, mode):
    """W5-4：本人接受邀請，「收起」與「關閉主動示範」都不擋；說話者仍是學徒。"""
    eai = ready(seasons)
    ap.set_mode(eai, mode)
    tc = start(eai, seasons)
    assert tc is not None and tc.public()["speaker"] == "apprentice"


def test_w5_4_future_save_is_not_used(seasons):
    """W5-4：未來版本存檔唯讀且不解讀 → 沒有互動。"""
    assert start({"companion": {"v": 99, "memory": {f"{SA}/p2": {"state": "ready"}}}}, seasons) is None


# ---------------------------------------------------------------------- 示範內容

def test_w5_4_demo_uses_only_pack_text_and_omits_the_cause(seasons):
    """W5-4：場景＝變式題幹，結論＝判準正解選項，規則＝重點；證據只列第二張（結果），不列原因。"""
    tc = start(ready(seasons), seasons)
    v = tc.public()
    p = seasons.concept(SA).point("p2")
    assert v["concept_id"] == SA and v["point_id"] == "p2"
    assert v["rule"] == {"name": p.name, "content": p.content, "source": p.source}
    assert v["scene"]["prompt"] == seasons.variant("sa-p2-bamboo").prompt
    assert v["claim"] == {"choice_id": "b_09", "text": "0.9 公尺那次"}
    assert v["shown"] == [{"card_id": "c_shadow_shorter", "text": "影子比較短"}]
    assert {c["card_id"] for c in v["evidence_choices"]} == {"c_sun_higher", "c_shadow_shorter", "c_pole_taller",
                                                            "c_shadow_longer"}
    assert v["actions"] == ["change_condition", "missing_evidence", "finish"]
    assert v["result"] is None and v["done"] is False
    blob = json.dumps(v, ensure_ascii=False)
    assert "att_a" not in blob                       # 不帶 basis 事件 ID


def test_w5_4_rule_path_needs_no_ai(seasons):
    """W5-4：純規則，同輸入同輸出。"""
    eai = ready(seasons)
    a, b = start(eai, seasons), start(copy.deepcopy(eai), seasons)
    assert a.public() == b.public() and a.state == b.state


# ---------------------------------------------------------------------- 玩家動作

def test_w5_4_missing_evidence_ok_and_wrong(seasons):
    """W5-4：指出缺少的證據，正解為證據排序第一張；判定後一律顯示更正與出處。每個場景一次。"""
    tc = start(ready(seasons), seasons)
    ok = ap.teach_check_act(seasons, tc.state, "missing_evidence", choice_id="c_sun_higher")
    r = ok.public()["result"]
    assert r["verdict"] == "ok" and r["missing"] == {"card_id": "c_sun_higher", "text": "太陽比較高"}
    assert r["correction"] == "同一根桿子、太陽變高，影子就變短。" and r["source"]
    assert "missing_evidence" not in ok.public()["actions"]
    with pytest.raises(ap.TeachCheckError):
        ap.teach_check_act(seasons, ok.state, "missing_evidence", choice_id="c_sun_higher")
    for wrong in ("c_shadow_shorter", "c_pole_taller"):
        w = ap.teach_check_act(seasons, tc.state, "missing_evidence", choice_id=wrong).public()["result"]
        assert w["verdict"] == "wrong" and w["missing"]["card_id"] == "c_sun_higher" and w["correction"]
    with pytest.raises(ap.TeachCheckError):
        ap.teach_check_act(seasons, tc.state, "missing_evidence", choice_id="nope")


def test_w5_4_change_condition_moves_to_next_unseen_scene(seasons):
    """W5-4：換條件 → 下一個未見、本次未用的變式；沒有了就說明沒有其他條件，不重用。"""
    tc = start(ready(seasons), seasons)
    picked = ap.teach_check_act(seasons, tc.state, "missing_evidence", choice_id="c_pole_taller")
    t2 = ap.teach_check_act(seasons, picked.state, "change_condition")
    v = t2.public()
    assert v["scene"]["variant_id"] == "sa-p2-two-poles"
    assert v["claim"] == {"choice_id": "t_height", "text": next(
        c.text for c in seasons.variant("sa-p2-two-poles").choices if c.choice_id == "t_height")}
    assert v["result"] is None and "missing_evidence" in v["actions"]       # 新場景可再指一次
    t3 = ap.teach_check_act(seasons, t2.state, "change_condition")
    v3 = t3.public()
    assert v3["scene"]["variant_id"] == "sa-p2-two-poles" and v3["no_more_conditions"] is True
    assert "change_condition" not in v3["actions"]
    assert t3.display_events == ()                                       # 沒有新場景就沒有新曝光


def test_w5_4_finish_and_stale_state(seasons):
    """W5-4：結束後不接受動作；壞狀態或主題包已無該變式 → TeachCheckError（lab-engine 回 WRONG_STEP）。"""
    tc = start(ready(seasons), seasons)
    done = ap.teach_check_act(seasons, tc.state, "finish")
    assert done.public()["done"] is True and done.public()["actions"] == []
    for st, action in ((done.state, "change_condition"), (tc.state, "dance"), ({"v": 1}, "finish"),
                       ({**tc.state, "scene": "gone"}, "finish"), (None, "finish")):
        with pytest.raises(ap.TeachCheckError):
            ap.teach_check_act(seasons, st, action)


def test_w5_4_state_is_json_roundtrip(seasons):
    """W5-4：state 可原樣存進 JSON（lab-engine 放存檔），還原後動作結果相同。"""
    tc = start(ready(seasons), seasons)
    st = json.loads(json.dumps(tc.state))
    a = ap.teach_check_act(seasons, st, "change_condition").public()
    b = ap.teach_check_act(seasons, tc.state, "change_condition").public()
    assert a == b


# ---------------------------------------------------------------------- 不替玩家增加掌握

def test_w5_4_never_adds_mastery_or_changes_save(seasons):
    """W5-4：整段流程不改存檔（學徒狀態、text_skips、模式），動作不產生任何事件；示範只記曝光。"""
    eai = ready(seasons)
    before = copy.deepcopy(eai)
    tc = start(eai, seasons)
    steps = [tc]
    steps.append(ap.teach_check_act(seasons, steps[-1].state, "missing_evidence", choice_id="c_sun_higher"))
    steps.append(ap.teach_check_act(seasons, steps[-1].state, "change_condition"))
    steps.append(ap.teach_check_act(seasons, steps[-1].state, "missing_evidence", choice_id="c_sun_higher"))
    steps.append(ap.teach_check_act(seasons, steps[-1].state, "finish"))
    assert eai == before
    verbs = [e.verb for s in steps for e in s.display_events]
    assert verbs == ["answer_seen", "answer_seen"]                     # 每個新場景展示一次
    for s in steps:
        assert all(e.fields.get("answer_kind") == "apprentice_demo" for e in s.display_events)
        assert s.bonus == 0 and s.mastery is False
    assert steps[0].exposed_variant_ids == ("sa-p2-bamboo",)
    assert steps[2].exposed_variant_ids == ("sa-p2-two-poles",)
    assert steps[1].exposed_variant_ids == () and steps[4].exposed_variant_ids == ()


def test_w5_4_display_events_pass_validate_event(seasons):
    """W5-4／X-7：曝光事件加上外框後通過 SPEC-EVENT 驗證，covers 為該活動。"""
    tc = start(ready(seasons), seasons)
    (ev,) = tc.display_events
    assert ev.fields["covers_item_ids"] == [ITEM]
    visit = "v_" + "0" * 32
    full = {"schema_version": 1, "username": "amy", "event_id": make_event_id(ev.verb, visit_id=visit, seq=1),
            "session_id": 1, "visit_id": visit, "occurred_at": "2026-12-23T00:00:00.000Z", "t_ms": 0,
            "pack_id": seasons.pack_id, "pack_revision": "r1", "encounter_id": "port-teach-check",
            "verb": ev.verb, **ev.fields}
    validate_event(full)
    written = []
    assert ap.GatedSink(written.append).emit(ev) and written == [ev]
