"""G05 學徒與追問（SPEC-EXP-AI §3.1；docs/plans/w4-companion.md、w4-rulings.md）。

`backend/game/expedition/apprentice.py` 是純邏輯：狀態機、追問候選、示範規則與 `eai_v1.companion` 存檔格式。
這裡以 fixture 直接驅動 H-1～H-12 的掛鉤介面（lab-engine 之後接線），不經 game.py。
AC-EAI-10 的學徒部分：W4 只交規則＋範本（rulings G-1），以「0 次 AI 呼叫、AI 開關輸出相同」驗收。
"""
from __future__ import annotations

import copy
import json

import pytest

from backend.game.expedition import apprentice as ap
from backend.game.expedition.questions import followup_question
from backend.tests.test_expedition import seasons  # noqa: F401（fixture）

SA = "solar-altitude"


def fact(kind, point="p2", concept=SA, eid=None, **kw):
    return ap.Fact(kind=kind, concept_id=concept, point_id=point, event_id=eid or f"att_{kind}:{point}", **kw)


def teach(eai, pack, point="p2", concept=SA, eid="att_a:answered:1"):
    """本人文字獨立講對 → 可示範。"""
    return ap.on_settled(eai, pack, fact("talk_answered", point, concept, eid, verdict="ok"))


# ====================================================================== AC-EAI-01：狀態

def test_ac_eai_01_new_player_knows_nothing(seasons):
    """AC-EAI-01：首次遇見為「未學」；空存檔不寫 companion 鍵（舊存檔、一般房不變）。"""
    eai: dict = {}
    c = ap.load(eai, seasons)
    assert ap.state_of(c, SA, "p2") == ap.NEW
    ap.store(eai, c)
    assert eai == {}


def test_ac_eai_01_independent_talk_ok_is_ready_with_basis(seasons):
    """AC-EAI-01：獨立講對 → 可示範；basis 只放本人事件 ID；產生 taught（IDs 與 from/to）。"""
    eai: dict = {}
    r = teach(eai, seasons)
    assert r.transition == ap.Transition(SA, "p2", ap.NEW, ap.READY, ("att_a:answered:1",))
    assert ap.state_of(ap.load(eai, seasons), SA, "p2") == ap.READY
    ev = [e for e in r.events if e.verb == "taught"]
    assert len(ev) == 1
    assert ev[0].fields == {"concept_id": SA, "point_id": "p2", "state_from": "unlearned", "state_to": "can_demo",
                            "basis": ["att_a:answered:1"]}


@pytest.mark.parametrize("f", [
    fact("predicted", verdict="ok"),
    fact("evidence", verdict="ok", evidence_demo=True),
    fact("evidence", verdict="partial"),
    fact("talk_answered", verdict="ok", assisted=True),
    fact("talk_answered", verdict="partial"),
    fact("retell", verdict="ok"),                                    # PM-5 暫行：重講講對只到練習中
    fact("item_done", verdict="ok", first_verdict="ok", assisted=True),
    fact("item_done", verdict="ok", first_verdict="ok", evidence_demo=True),
    fact("item_done", verdict="ok", first_verdict="wrong", variant_passed=False),
])
def test_ac_eai_01_practicing_moves(seasons, f):
    """AC-EAI-01：看到有效示範但證據不足 → 練習中（PM-5 暫行的界線）。"""
    eai: dict = {}
    r = ap.on_settled(eai, seasons, f)
    assert r.transition is not None and r.transition.to_state == ap.PRACTICING


@pytest.mark.parametrize("f", [
    fact("item_done", verdict="ok", first_verdict="ok"),
    fact("item_done", verdict="ok", first_verdict="wrong", variant_passed=True),   # 必要變式已通過
])
def test_ac_eai_01_operate_completion_is_ready(seasons, f):
    """AC-EAI-01：無示範模式、無協助、含必要變式的操作完成 → 可示範。"""
    eai: dict = {}
    assert ap.on_settled(eai, seasons, f).transition.to_state == ap.READY


@pytest.mark.parametrize("f", [
    fact("talk_answered", verdict="wrong"),
    fact("predicted", verdict="wrong"),
    fact("followup", verdict="ok"),
    fact("probe", verdict="ok"),
    fact("boss", verdict="ok"),
    fact("talk_answered", verdict="ok", origin="ai"),
    fact("observed_reveal"),                                            # PM-6 暫行：觀摩不算
])
def test_ac_eai_01_ignored_facts(seasons, f):
    """AC-EAI-01：追問、探針、關主、AI 段落、答錯、觀摩都不改學徒狀態。"""
    eai: dict = {}
    r = ap.on_settled(eai, seasons, f)
    assert r.transition is None and r.events == ()
    assert eai == {}


def test_ac_eai_01_interim_rules_are_data(seasons):
    """PM-5、PM-6 改判時只改 Rules（設定），不改程式。"""
    rules = ap.Rules(ready_allows_assisted=True, retell_ok_state=ap.READY, observe_counts=True)
    for f, want in [(fact("item_done", verdict="ok", first_verdict="ok", assisted=True, eid="x1"), ap.READY),
                    (fact("retell", "p3", verdict="ok", eid="x2"), ap.READY),
                    (fact("observed_reveal", "p4", eid="x3"), ap.PRACTICING)]:
        assert ap.on_settled({}, seasons, f, rules).transition.to_state == want


def test_ac_eai_01_state_never_moves_back_and_basis_is_bounded(seasons):
    """AC-EAI-01：狀態只前進；同狀態的新證據不重寫 taught；basis 最多 3 筆。"""
    eai: dict = {}
    teach(eai, seasons, eid="e1")
    r = ap.on_settled(eai, seasons, fact("talk_answered", verdict="partial", eid="e2"))
    assert r.transition is None and r.events == ()
    assert ap.state_of(ap.load(eai, seasons), SA, "p2") == ap.READY
    for i in range(5):
        ap.on_settled(eai, seasons, fact("predicted", "p3", verdict="ok", eid=f"p{i}"))
    assert len(eai["companion"]["memory"][f"{SA}/p3"]["basis"]) <= 3


def test_ac_eai_01_two_players_are_isolated(seasons):
    """AC-EAI-01：甲完成教學，乙沒做：乙沒有甲的記憶，甲的操作不碰乙的存檔。"""
    a, b = {"v": 1}, {"v": 1, "pending": {"k": {"x": {"stage": "done"}}}}
    b_before = copy.deepcopy(b)
    teach(a, seasons, eid="CANARY-A-evt")
    assert b == b_before
    cb = ap.load(b, seasons)
    assert ap.state_of(cb, SA, "p2") == ap.NEW
    assert "CANARY-A" not in json.dumps(ap.guide_public(cb, seasons, turn_id=1), ensure_ascii=False)


# ====================================================================== AC-EAI-01：模式與名額

def test_ac_eai_01_modes(seasons):
    """AC-EAI-01：跟隨、收起、靜音；未知模式拒絕；預設 follow 不寫鍵。"""
    eai: dict = {}
    for mode in ("hidden", "muted", "follow"):
        ap.set_mode(eai, mode)
        assert ap.load(eai, seasons).mode == mode
    assert "companion" not in eai                                       # 回到預設且沒有記憶：與舊存檔相同
    with pytest.raises(ValueError):
        ap.set_mode(eai, "dance")


def test_ac_eai_01_mode_does_not_change_followup_rules(seasons):
    """AC-EAI-01：收起只換說話者，類別、題目與加成資格不變（SPEC-JOURNEY §4）。"""
    ctx = ap.FollowupCtx(concept_id=SA, point_id="p2", verdict="ok")
    out = {}
    for mode in ("follow", "hidden", "muted"):
        eai: dict = {}
        ap.set_mode(eai, mode)
        out[mode] = ap.followup_candidate(eai, seasons, ctx)
    assert out["follow"].asker == "apprentice" and out["hidden"].asker == "villager"
    assert out["muted"].asker == "apprentice"
    strip = lambda f: {**f.public(), "asker": None}                     # noqa: E731
    assert strip(out["follow"]) == strip(out["hidden"]) == strip(out["muted"])


def test_ac_eai_01_apprentice_takes_no_slot():
    """AC-EAI-01：學徒不是玩家，沒有占位或交卷的介面（集合、實驗、拼圖、關主名額只算真人）。"""
    for name in ("members", "join", "submit", "predict", "rally", "battle", "send", "Outbound"):
        assert not hasattr(ap, name)


# ====================================================================== AC-EAI-01：示範與求助

def test_ac_eai_01_help_before_answer_is_hint_with_apprentice_assist(seasons):
    """AC-EAI-01、X-5：甲求助（作答前）見已學示範，扣卷照提示卷、記 apprentice；乙只有一般提示。"""
    a: dict = {}
    teach(a, seasons, point="p2")
    point = seasons.concept(SA).point("p3")
    ha = ap.on_help(a, seasons, concept_id=SA, point_id="p3", stage="question", hint_text=point.hint,
                    fallback_text="先想想題目在問什麼。")
    hb = ap.on_help({}, seasons, concept_id=SA, point_id="p3", stage="question", hint_text=point.hint,
                    fallback_text="先想想題目在問什麼。")
    assert ha.kind == hb.kind == "hint" and ha.costs_scroll and hb.costs_scroll
    assert ha.text == hb.text == point.hint
    assert ha.assistance == "apprentice" and ha.basis == (SA, "p2") and ha.speaker == "apprentice"
    assert hb.assistance == "hint" and hb.basis is None and hb.speaker is None
    assert point.content not in ha.text
    [ev] = ha.events
    assert ev.verb == "hint_used" and ev.fields["hint_source"] == "apprentice"
    assert hb.events == ()


def test_ac_eai_01_help_never_uses_correction_prefix(seasons):
    """X-3：沒有 hint 時用呼叫端的通用句，不用 correction 前綴。"""
    a: dict = {}
    teach(a, seasons)
    h = ap.on_help(a, seasons, concept_id=SA, point_id="p2", stage="predicting", hint_text="",
                   fallback_text="先想想題目在問什麼。")
    assert h.text == "先想想題目在問什麼。"


def test_ac_eai_01_help_stages(seasons):
    """PM-7：證據階段求助 → P18 示範模式（不扣卷；受助在實際展示時才記，見下方 PM-7 測試）；locked／observing 不示範；done 免費示範。"""
    a: dict = {}
    teach(a, seasons)
    kw = dict(concept_id=SA, point_id="p2", hint_text="h", fallback_text="f")
    ev = ap.on_help(a, seasons, stage="evidence", **kw)
    assert ev.kind == "evidence_demo" and not ev.costs_scroll
    assert ap.on_help(a, seasons, stage="locked", **kw) is None
    assert ap.on_help(a, seasons, stage="observing", **kw) is None
    done = ap.on_help(a, seasons, stage="done", **kw)
    assert done.kind == "demo" and not done.costs_scroll and done.assistance is None
    assert ap.on_help({}, seasons, stage="evidence", **kw) is None            # 沒學過就無從示範
    assert ap.on_help(a, seasons, stage="evidence", rules=ap.Rules(evidence_help_uses_demo=False), **kw) is None
    with pytest.raises(ValueError):
        ap.on_help(a, seasons, stage="teleport", **kw)


def test_ac_eai_01_demo_only_after_answer(seasons):
    """AC-EAI-01：作答後示範（同概念遭遇）；有未完成步驟、探針、靜音、未學時不示範；記 apprentice_demo。"""
    a: dict = {}
    teach(a, seasons, point="p2")
    d = ap.on_answer_result(a, seasons, concept_id=SA, point_id="p4", pending_steps=False, is_probe=False,
                            covers_item_ids=["sa-p2-flagpole"])
    p2 = seasons.concept(SA).point("p2")
    assert d.demo.basis == (SA, "p2") and d.demo.text == p2.content and d.demo.source == p2.source
    [ev] = d.events
    assert ev.verb == "answer_seen" and ev.fields["answer_kind"] == "apprentice_demo"
    assert ev.fields["covers_item_ids"] == ["sa-p2-flagpole"]
    for kw in (dict(pending_steps=True, is_probe=False), dict(pending_steps=False, is_probe=True)):
        assert ap.on_answer_result(a, seasons, concept_id=SA, point_id="p4", covers_item_ids=[], **kw).demo is None
    assert ap.on_answer_result({}, seasons, concept_id=SA, point_id="p4", pending_steps=False, is_probe=False,
                               covers_item_ids=[]).demo is None
    assert ap.on_answer_result(a, seasons, concept_id="day-length", point_id="p1", pending_steps=False,
                               is_probe=False, covers_item_ids=[]).demo is None   # 不同概念
    ap.set_mode(a, "muted")
    assert ap.on_answer_result(a, seasons, concept_id=SA, point_id="p4", pending_steps=False, is_probe=False,
                               covers_item_ids=[]).demo is None                   # PM-6：靜音不主動示範
    ap.set_mode(a, "hidden")
    h = ap.on_answer_result(a, seasons, concept_id=SA, point_id="p4", pending_steps=False, is_probe=False,
                            covers_item_ids=[])
    assert h.demo is not None and h.demo.speaker == "villager"


def test_ac_eai_01_demo_prefers_same_point(seasons):
    a: dict = {}
    teach(a, seasons, point="p1", eid="e1")
    teach(a, seasons, point="p3", eid="e3")
    d = ap.on_answer_result(a, seasons, concept_id=SA, point_id="p3", pending_steps=False, is_probe=False,
                            covers_item_ids=[])
    assert d.demo.basis == (SA, "p3")


# ====================================================================== 存檔格式與讀取相容

def test_save_roundtrip_and_unknown_keys(seasons):
    """`eai_v1.companion`：往返不變；不認得的子鍵原樣保留（SYNC §3.2 精神）。"""
    eai = {"v": 1, "companion": {"v": 1, "mode": "muted", "text_skips": 1, "future": {"x": 1},
                                 "memory": {f"{SA}/p2": {"state": "ready", "rev": "r1", "basis": ["e1"], "z": 2}}}}
    before = copy.deepcopy(eai)
    c = ap.load(eai, seasons)
    ap.store(eai, c)
    assert eai == before


@pytest.mark.parametrize("raw", [None, 3, "x", [], {"memory": "nope"}, {"memory": {"bad": 1}},
                                 {"mode": "dance", "text_skips": "many"},
                                 {"memory": {f"{SA}/p2": {"state": "guru"}}}])
def test_save_tolerates_garbage(seasons, raw):
    """讀取相容：壞資料一律當預設，不丟例外。"""
    c = ap.load({"companion": raw}, seasons)
    assert c.mode == "follow" and c.text_skips == 0
    assert ap.state_of(c, SA, "p2") == ap.NEW


def test_save_drops_references_the_pack_no_longer_has(seasons):
    """教材修訂後重驗引用（SPEC-WORLD §1）：不存在的概念或重點丟棄。"""
    eai = {"companion": {"v": 1, "memory": {"gone/p1": {"state": "ready", "basis": []},
                                            f"{SA}/p99": {"state": "ready", "basis": []},
                                            f"{SA}/p2": {"state": "practicing", "basis": []}}}}
    c = ap.load(eai, seasons)
    ap.store(eai, c)
    assert set(eai["companion"]["memory"]) == {f"{SA}/p2"}


def test_save_future_version_is_read_only(seasons):
    """未來版本：不解讀、不改寫（退版安全），也不推進狀態。"""
    raw = {"v": 9, "memory": {f"{SA}/p2": {"state": "ready"}}, "mode": "hidden"}
    eai = {"companion": copy.deepcopy(raw)}
    r = teach(eai, seasons)
    assert r.transition is None
    assert eai["companion"] == raw
    assert ap.state_of(ap.load(eai, seasons), SA, "p2") == ap.NEW


def test_fresh_save_clears_memory(seasons):
    """AC-EAI-04 的學徒部分：開新局（整份存檔刪除）即沒有學徒記憶。"""
    eai: dict = {}
    teach(eai, seasons)
    assert ap.state_of(ap.load({}, seasons), SA, "p2") == ap.NEW


# ====================================================================== AC-EAI-02：追問

def cand(eai, pack, **kw):
    return ap.followup_candidate(eai, pack, ap.FollowupCtx(concept_id=SA, point_id="p2", **kw))


def test_ac_eai_02_three_intents(seasons):
    """AC-EAI-02：正答 → 新條件（whatif）；缺原因 → 補因果；已知迷思 → 反例。"""
    c = seasons.concept(SA)
    ok = cand({}, seasons, verdict="ok")
    assert ok.intent == "new_condition" and ok.card == "whatif" and ok.modality == "text"
    assert c.point("p2").name in ok.prompt and ok.key["answer_card"]["content"] == c.point("p2").content
    part = cand({}, seasons, verdict="partial", missing_point_id="p1")
    assert part.intent == "causal_link" and part.card == "why" and c.point("p1").name in part.prompt
    assert part.key["answer_card"]["content"] == c.point("p1").content
    m2 = next(m for m in c.misconceptions if m.id == "m2")
    mis = cand({}, seasons, verdict="wrong", misconception_id="m2")
    assert mis.intent == "counterexample" and m2.wrong in mis.prompt
    assert mis.key["answer_card"]["content"] == m2.correct and mis.key["source"] == m2.source
    assert not ok.bonus_eligible and not part.bonus_eligible and not mis.bonus_eligible


def test_ac_eai_02_unknown_cause_falls_back_to_original(seasons):
    """AC-EAI-02、AC-AI-08：只有 verdict（部分正確、答錯）時不猜錯因，輸出與 followup_question 完全相同。"""
    pub, key = followup_question(seasons.concept(SA), "p2")
    for verdict in ("partial", "wrong"):
        f = cand({}, seasons, verdict=verdict)
        assert f.intent == "original" and f.bonus_eligible
        assert (f.card, f.prompt, f.key) == (pub["card"], pub["prompt"], key)


def test_ac_eai_02_invalid_ids_are_ignored(seasons):
    """迷思或缺漏重點不屬於該概念：丟棄該欄位（不猜），依其餘條件選。"""
    assert cand({}, seasons, verdict="wrong", misconception_id="m-nope").intent == "original"
    assert cand({}, seasons, verdict="partial", missing_point_id="zz").intent == "original"
    assert cand({}, seasons, verdict="partial", missing_point_id="p2").intent == "original"   # 缺的就是本題，不算環節


def test_ac_eai_02_bonus_only_from_original_generation(seasons):
    """G-7：只有原 followup_question 產生的才可領加成；同島同人同村民最多 +1；不計區域燈火（呼叫端 zone=None）。"""
    orig = cand({}, seasons, verdict="partial")
    new = cand({}, seasons, verdict="ok")
    claimed: set = set()
    assert ap.bonus_for(new, "ok", "builder", claimed) == 0
    assert ap.bonus_for(orig, "partial", "builder", claimed) == 0
    assert ap.bonus_for(orig, "ok", "builder", claimed) == 1
    claimed.add("builder")
    assert ap.bonus_for(orig, "ok", "builder", claimed) == 0
    assert claimed == {"builder"}                                       # 純函式：不改呼叫端的集合


def test_ac_eai_02_probe_wins(seasons):
    """X-1、X-2：本次回饋已提供探針時沒有追問候選。"""
    assert cand({}, seasons, verdict="ok", probe_offered=True) is None


def test_ac_eai_02_operate_path_only_when_done(seasons):
    """G-10：操作路徑只在 done 才追問；配對對但順序錯 → 點選式補因果（用活動的已核可卡片與台詞）。"""
    assert cand({}, seasons, verdict="ok", path="lab", lab_stage="evidence") is None
    assert cand({}, seasons, verdict="ok", path="lab", lab_stage="retry_later") is None
    done = cand({}, seasons, verdict="ok", path="lab", lab_stage="done")
    assert done.intent == "new_condition"
    seq = cand({}, seasons, verdict="partial", path="lab", lab_stage="done", sequence_partial=True)
    act = seasons.concept(SA).activities[0]
    assert seq.intent == "causal_link" and seq.modality == "choice"
    assert seq.prompt == next(ln.text for ln in act.lines if ln.event == "ev_sequence")
    assert [ch["choice_id"] for ch in seq.choices] == [c.card_id for c in act.evidence.cards]
    assert ap.grade_choice(seq, "c_sun_higher") == "ok" and ap.grade_choice(seq, "c_pole_taller") == "wrong"
    with pytest.raises(ValueError):
        ap.grade_choice(seq, "not-a-card")
    assert "answer" not in json.dumps(seq.public()) and "c_sun_higher" not in json.dumps(seq.public()["prompt"])


def test_ac_eai_02_two_text_skips_switch_to_choice(seasons):
    """SPEC-JOURNEY §4、G-10：連續兩次明確略過文字追問 → 下一次點選式；離開不算略過；作答文字後歸零。"""
    eai: dict = {}
    f = cand(eai, seasons, verdict="ok")
    ap.close_followup(eai, f, "skipped")
    ap.close_followup(eai, f, "left")
    assert cand(eai, seasons, verdict="ok").modality == "text"
    ap.close_followup(eai, f, "skipped")
    nxt = cand(eai, seasons, verdict="ok")
    assert nxt.modality == "choice" and nxt.intent == "causal_link"
    ap.close_followup(eai, nxt, "answered")                             # 點選作答不歸零
    assert cand(eai, seasons, verdict="ok").modality == "choice"
    ap.close_followup(eai, f, "answered")
    assert cand(eai, seasons, verdict="ok").modality == "text"
    # 沒有教具活動的概念沒有點選式來源：照舊文字
    e2 = {"companion": {"v": 1, "text_skips": 5}}
    g = ap.followup_candidate(e2, seasons, ap.FollowupCtx(concept_id="day-length", point_id="p1", verdict="ok"))
    assert g.modality == "text"


def test_ac_eai_02_close_writes_followup_offered(seasons):
    """X-7：followup_offered 的欄位（asker、kind、outcome）；未知 outcome 拒絕。"""
    eai: dict = {}
    f = cand(eai, seasons, verdict="wrong", misconception_id="m2")
    ev = ap.close_followup(eai, f, "skipped")
    assert ev.verb == "followup_offered"
    assert ev.fields == {"concept_id": SA, "point_id": "p2", "asker": "apprentice",
                         "followup_kind": "counterexample", "followup_outcome": "skipped"}
    with pytest.raises(ValueError):
        ap.close_followup(eai, f, "maybe")


def test_ac_eai_02_skip_shows_correction(seasons):
    """SPEC-EXP-AI §3.1：跳過或離開也要呈現更正：候選帶更正與出處，public() 不帶。"""
    for kw in (dict(verdict="ok"), dict(verdict="wrong", misconception_id="m2"), dict(verdict="partial")):
        f = cand({}, seasons, **kw)
        assert f.correction() == {"correction": f.key["correction"], "source": f.key["source"]}
        assert f.key["correction"] and f.key["source"]
        pub = json.dumps(f.public(), ensure_ascii=False)
        assert f.key["answer_card"]["content"] not in pub


def test_ac_eai_02_key_shape_matches_talk_machinery(seasons):
    """候選的 key 與 followup_question 同形，game.py 的 judge_followup／verify_repair 可直接用。"""
    _, ref = followup_question(seasons.concept(SA), "p2")
    for kw in (dict(verdict="ok"), dict(verdict="wrong", misconception_id="m1"), dict(verdict="partial",
                                                                                     missing_point_id="p4")):
        assert set(cand({}, seasons, **kw).key) == set(ref)


# ====================================================================== AC-EAI-10（學徒部分）與隱私

def test_ac_eai_10_rule_path_needs_no_ai(seasons, monkeypatch):
    """AC-EAI-10、rulings G-1：學徒全程是規則＋範本；模組不呼叫 AI，也不登錄新 AI kind。"""
    import backend.ai.client as client
    import backend.ai.schemas as schemas
    assert set(client.TIMEOUTS) == {"verify_repair", "generate_fog", "fib_bluff"}
    assert set(schemas.SCHEMAS) == {"verify_repair", "generate_fog", "fib_bluff"}
    src = open(ap.__file__, encoding="utf-8").read()
    for word in ("backend.ai", "AIRequest", "_request(", "anthropic"):
        assert word not in src


def test_ac_eai_10_deterministic(seasons):
    """同輸入三次輸出完全相同（AC-AI-07 精神）。"""
    outs = []
    for _ in range(3):
        eai: dict = {}
        teach(eai, seasons)
        f = cand(eai, seasons, verdict="ok")
        d = ap.on_answer_result(eai, seasons, concept_id=SA, point_id="p4", pending_steps=False, is_probe=False,
                                covers_item_ids=["x"])
        outs.append(json.dumps([eai, f.public(), f.key, d.demo.text], ensure_ascii=False, sort_keys=True))
    assert len(set(outs)) == 1


def test_privacy_canary_outputs_only_own_data(seasons):
    """X-8 與交付計畫 §1.5：每個輸出都只含本人資料；甲的金絲雀不出現在乙的任何輸出，乙的存檔不被改。"""
    a, b = {}, {}
    teach(a, seasons, eid="CANARY-A-1")
    ap.set_mode(a, "hidden")
    b_before = copy.deepcopy(b)
    outputs = [
        ap.guide_public(ap.load(b, seasons), seasons, turn_id=3),
        ap.followup_candidate(b, seasons, ap.FollowupCtx(concept_id=SA, point_id="p2", verdict="ok")).public(),
        ap.on_help(b, seasons, concept_id=SA, point_id="p2", stage="question", hint_text="h", fallback_text="f"),
        ap.on_answer_result(b, seasons, concept_id=SA, point_id="p2", pending_steps=False, is_probe=False,
                            covers_item_ids=[]),
    ]
    blob = json.dumps([repr(o) for o in outputs], ensure_ascii=False)
    assert "CANARY-A" not in blob and "hidden" not in blob
    assert b == b_before


def test_guide_public_is_own_snapshot(seasons):
    """EXP_GUIDE（H-11）：本人模式、turn_id、記憶列表；不含 basis 事件 ID。"""
    a: dict = {}
    teach(a, seasons, eid="evt-secret")
    ap.on_settled(a, seasons, fact("predicted", "p3", verdict="ok", eid="evt-2"))
    g = ap.guide_public(ap.load(a, seasons), seasons, turn_id=7)
    assert g == {"turn_id": 7, "mode": "follow",
                 "memory": [{"concept_id": SA, "point_id": "p2", "state": "ready"},
                            {"concept_id": SA, "point_id": "p3", "state": "practicing"}]}


# ====================================================================== 事件介面（X-7）

def test_events_gated_by_supported_features():
    """GatedSink：收窄 `supported` 時，需要未支援的動詞或值的事件暫存；一般事件照寫。"""
    written = []
    sink = ap.GatedSink(written.append, supported=())
    taught = ap.EventIntent("taught", {"concept_id": SA, "point_id": "p2", "state_from": "unlearned",
                                       "state_to": "can_demo"})
    demo = ap.EventIntent("answer_seen", {"covers_item_ids": ["x"], "answer_kind": "apprentice_demo"})
    plain = ap.EventIntent("answer_seen", {"covers_item_ids": ["x"], "answer_kind": "answer_card"})
    hint = ap.EventIntent("hint_used", {"hint_source": "apprentice"})
    assert [sink.emit(e) for e in (taught, demo, plain, hint)] == [False, False, True, False]
    assert written == [plain] and sink.held == [taught, demo, hint]
    open_sink = ap.GatedSink(written.append)
    assert all(open_sink.emit(e) for e in (taught, demo, hint))


# ====================================================================== 事件 schema（X-7，SPEC-EVENT §2、§3）

def _all_intents(pack) -> list:
    """走一遍會發出事件的每個掛鉤，收集所有 EventIntent。"""
    out = []
    eai: dict = {}
    out += ap.on_settled(eai, pack, fact("predicted", "p3", verdict="ok", eid="e0")).events     # new → practicing
    out += ap.on_settled(eai, pack, fact("item_done", "p3", verdict="ok", first_verdict="ok", eid="e1")).events
    out += teach(eai, pack, point="p2").events                                                    # new → ready
    kw = dict(concept_id=SA, point_id="p4", hint_text="h", fallback_text="f")
    out += ap.on_help(eai, pack, stage="question", **kw).events
    out += ap.on_answer_result(eai, pack, concept_id=SA, point_id="p4", pending_steps=False, is_probe=False,
                               covers_item_ids=["sa-p2-flagpole"]).events
    for ctx in (dict(verdict="ok"), dict(verdict="partial", missing_point_id="p1"),
                dict(verdict="wrong", misconception_id="m2"), dict(verdict="partial"),
                dict(verdict="wrong", path="lab", lab_stage="done", misconception_candidates=("m1", "m2"))):
        f = cand(eai, pack, **ctx)
        for outcome in ap.OUTCOMES:
            out.append(ap.close_followup(eai, f, outcome))
    hidden: dict = {}
    ap.set_mode(hidden, "hidden")
    out.append(ap.close_followup(hidden, cand(hidden, pack, verdict="ok"), "answered"))
    return out


def test_x7_every_emitted_event_passes_validate_event(seasons):
    """X-7：每個 EventIntent 加上呼叫端的共同欄位後，都能通過 `validate_event`（learning 的寫入端驗證）。

    呼叫端（lab-engine）補：schema_version、username、event_id、session_id、visit_id、occurred_at、t_ms、
    pack_id、pack_revision、encounter_id；`hint_used` 另補 covers_item_ids（本題）。"""
    from backend.learning.events import COVER_TAG, make_event_id, validate_event
    visit = "v_" + "0" * 32
    intents = _all_intents(seasons)
    verbs = {e.verb for e in intents}
    assert verbs == {"taught", "hint_used", "answer_seen", "followup_offered"}
    for seq, e in enumerate(intents, start=1):
        row = {"schema_version": 1, "username": "alice", "session_id": 1, "visit_id": visit,
               "event_id": make_event_id(e.verb, visit_id=visit, seq=seq), "occurred_at": "2026-12-16T00:00:00.000Z",
               "t_ms": seq, "pack_id": seasons.pack_id, "pack_revision": "r1", "encounter_id": "z2-villager-0",
               "verb": e.verb}
        if e.verb in COVER_TAG and "covers_item_ids" not in e.fields:
            row["covers_item_ids"] = ["sa-p2-flagpole"]
        validate_event({**row, **e.fields})                              # 不合格會丟 EventError


def test_x7_reader_support_is_on():
    """X-7：learning 已交讀取支援（452fe42），新動詞與新值直接寫出，不再暫存。"""
    written = []
    sink = ap.GatedSink(written.append)
    e = ap.EventIntent("taught", {"concept_id": SA, "point_id": "p2", "state_from": "unlearned",
                                  "state_to": "can_demo"})
    assert sink.emit(e) and written == [e] and sink.held == []


def test_x7_demo_without_covered_items_writes_no_event(seasons):
    """SPEC-EVENT：answer_seen 的 covers_item_ids 至少 1 筆；沒有可涵蓋的題目時照樣示範，但不寫事件。"""
    a: dict = {}
    teach(a, seasons)
    r = ap.on_answer_result(a, seasons, concept_id=SA, point_id="p2", pending_steps=False, is_probe=False,
                            covers_item_ids=[])
    assert r.demo is not None and r.events == ()



# ====================================================================== PM 決策（w4-rulings §3）

def test_pm6_label_is_turn_off_proactive_demos():
    """PM-6：介面文字是「關閉主動示範」（內部仍為 muted），不再叫靜音。"""
    assert ap.MODE_LABELS == {"follow": "跟隨", "hidden": "收起", "muted": "關閉主動示範"}
    assert "靜音" not in "".join(ap.MODE_LABELS.values())


def test_pm6_muted_stops_only_proactive_demos(seasons):
    """PM-6：關閉主動示範只停作答後的主動示範；求助、既有追問與一次一問照常。"""
    a: dict = {}
    teach(a, seasons)
    ap.set_mode(a, "muted")
    kw = dict(concept_id=SA, point_id="p2", pending_steps=False, is_probe=False, covers_item_ids=["x"])
    assert ap.on_answer_result(a, seasons, **kw).demo is None
    hk = dict(concept_id=SA, point_id="p2", hint_text="h", fallback_text="f")
    assert ap.on_help(a, seasons, stage="question", **hk).assistance == "apprentice"
    assert ap.on_help(a, seasons, stage="evidence", **hk).kind == "evidence_demo"
    assert ap.on_help(a, seasons, stage="done", **hk).kind == "demo"
    f = cand(a, seasons, verdict="ok")
    assert f is not None and f.asker == "apprentice"
    assert cand(a, seasons, verdict="ok", probe_offered=True) is None        # 一次一問：探針優先照舊


def test_pm6_watching_never_advances_state(seasons):
    """PM-6：觀摩他人（observed_reveal）不推進學徒狀態，不寫 taught。"""
    eai: dict = {}
    r = ap.on_settled(eai, seasons, fact("observed_reveal", eid="w1"))
    assert r.transition is None and r.events == () and eai == {}
    teach(eai, seasons, point="p3")
    r = ap.on_settled(eai, seasons, fact("observed_reveal", eid="w2"))
    assert r.transition is None and ap.state_of(ap.load(eai, seasons), SA, "p2") == ap.NEW


def test_pm7_evidence_help_records_only_on_display(seasons):
    """PM-7：證據階段求助立即進 P18、不另確認；求助當下不記受助，只回一個「展示時記錄」的意圖。"""
    a: dict = {}
    teach(a, seasons)
    h = ap.on_help(a, seasons, concept_id=SA, point_id="p2", stage="evidence", hint_text="h", fallback_text="f")
    assert h.kind == "evidence_demo" and not h.costs_scroll
    assert h.assistance is None and h.events == ()                          # 請求本身不記
    assert h.needs_confirmation is False
    d = h.on_display
    assert d == ap.DisplayIntent(assist_flag="evidence_shown", assistance="answer", points_first_ok=False,
                                 completion_reward=True, keep_prediction=True)
    assert ap.EVIDENCE_HELP_LABEL == "看示範，這次會記為受助"
    other = ap.on_help(a, seasons, concept_id=SA, point_id="p2", stage="question", hint_text="h", fallback_text="f")
    assert other.on_display is None                                         # 提示卷是當下展示，照舊當下記


def lab_ctx(**kw):
    return dict(verdict="wrong", path="lab", lab_stage="done", **kw)


def test_pm8_single_approved_cause_uses_counterexample(seasons):
    """PM-8：恰一個已核可的迷思對應 → 反例。"""
    f = cand({}, seasons, **lab_ctx(misconception_candidates=("m2",)))
    assert f.intent == "counterexample"


@pytest.mark.parametrize("cands", [(), ("m1", "m2"), ("m-unknown",)])
def test_pm8_absent_or_ambiguous_cause_is_observation_only(seasons, cands):
    """PM-8：迷思對應缺席（未核可在載入時即視為缺席）、多種合理錯因 → 只描述觀察並邀請驗證，不指認錯因。"""
    c = seasons.concept(SA)
    f = cand({}, seasons, **lab_ctx(misconception_candidates=cands))
    assert f.intent == "observe" and not f.bonus_eligible
    act = c.activities[0]
    assert f.prompt == act.evidence.prompt                                  # 已核可的觀察邀請
    for m in c.misconceptions:
        assert m.wrong not in f.prompt and m.correct not in f.prompt
    assert f.correction()["correction"] and f.correction()["source"]
    ev = ap.close_followup({}, f, "skipped")
    assert ev.fields["followup_kind"] == "observe"                         # I-8：觀察專用 followup_kind


def test_pm8_observation_without_activity_uses_point_template(seasons):
    """PM-8、G08 §G.8：沒有教具活動的重點，用通用觀察邀請句（不含迷思或答案內容）。"""
    c = seasons.concept("day-length")
    f = ap.followup_candidate({}, seasons, ap.FollowupCtx(concept_id="day-length", point_id="p1", verdict="wrong",
                                                          misconception_candidates=("m1", "m2")))
    assert f.intent == "observe" and f.prompt == ap.OBSERVE_TEMPLATE
    for m in c.misconceptions:
        assert m.wrong not in f.prompt
    assert c.point("p1").content not in f.prompt


def test_pm8_no_lookup_keeps_original(seasons):
    """沒有做迷思對應查詢（文字路徑只有 verdict）時照舊用原題（AC-AI-08 不退化）。"""
    assert cand({}, seasons, verdict="wrong").intent == "original"


def test_pm7_request_never_records_evidence_shown(seasons):
    """PM-7：任何階段的求助請求本身都不寫 evidence_shown／answer，也不改存檔；只有 on_display 帶著它們。"""
    a: dict = {}
    teach(a, seasons)
    before = copy.deepcopy(a)
    for stage in ("idle", "predicting", "question", "variant", "evidence", "done", "retry_later"):
        h = ap.on_help(a, seasons, concept_id=SA, point_id="p2", stage=stage, hint_text="h", fallback_text="f")
        blob = json.dumps([h.assistance, [e.fields for e in h.events], h.kind], ensure_ascii=False)
        assert "evidence_shown" not in blob and h.assistance != "answer"
    assert a == before


def test_pm7_apply_display_marks_assist_once():
    """PM-7：lab-engine 在示範實際展示時呼叫 apply_display；重複展示不重複記，其他協助保留。"""
    d = ap.DisplayIntent()
    assert ap.apply_display(["hint"], d) == ["evidence_shown", "hint"]
    assert ap.apply_display(["evidence_shown", "hint"], d) == ["evidence_shown", "hint"]
    assert ap.apply_display([], None) == []                                 # 沒有展示意圖：不變
