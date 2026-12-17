"""solar_shadow 純模組（specs/content-pack.md §1.2–§1.7、§1.10；specs/expedition-lab.md §2.3、§2.4、§3.1）。

lab-engine 在 W2 呼叫這些 API；這裡只驗純計算，沒有 I/O。
"""
from __future__ import annotations

import math

import pytest

from backend.game.expedition import solar
from backend.packs.loader import load_packs


@pytest.fixture(scope="module")
def pack():
    return load_packs("content/packs")["jh-science-seasons"]


@pytest.fixture(scope="module")
def lab(pack):
    return solar.Lab.from_pack(pack, "sa-p2-flagpole")


TABLE = {   # SPEC-PACK §1.2 的影長表
    ("std", "a15"): 3.73, ("std", "a30"): 1.73, ("std", "a45"): 1.00, ("std", "a60"): 0.58, ("std", "a75"): 0.27,
    ("tall", "a15"): 7.46, ("tall", "a30"): 3.46, ("tall", "a45"): 2.00, ("tall", "a60"): 1.15, ("tall", "a75"): 0.54,
}


# ---------------------------------------------------------------------- 幾何（§1.2、§1.4）

def test_project_shadow_formula():
    """AC-EXT-02c、AC-LAB-01：影長 = height / tan(deg)，誤差 ≤ 0.01。"""
    for deg in (15, 30, 45, 60, 75):
        assert abs(solar.project_shadow(1, deg) - 1 / math.tan(math.radians(deg))) <= 0.01
        assert abs(solar.project_shadow(2, deg) - 2 / math.tan(math.radians(deg))) <= 0.01


@pytest.mark.parametrize("pole, angle", sorted(TABLE))
def test_length_table(lab, pole, angle):
    """AC-EXT-02c：§1.2 影長表（畫面四捨五入到 0.01）。"""
    assert round(lab.model.length(pole, angle), 2) == pytest.approx(TABLE[(pole, angle)])
    assert lab.model.display_length(pole, angle) == TABLE[(pole, angle)]


def test_path_noon_morning(lab):
    """§1.3：離散角度 path；正午 ID；path 以外的角度不能轉到。"""
    m = lab.model
    assert m.path == ("a15", "a30", "a45", "a60")
    assert (m.morning, m.noon) == ("a30", "a60")
    assert m.is_noon("a60") and not m.is_noon("a45")
    assert m.can_move_to("a45") and not m.can_move_to("a75") and not m.can_move_to("zz")


def test_morning_line_and_classify(lab):
    """§1.4：晨線半徑 R、ε = on_tolerance × height，內／上／外判定；範例正解 inside。"""
    m = lab.model
    assert m.radius == pytest.approx(1 / math.tan(math.radians(30)))
    assert m.epsilon == pytest.approx(0.05)
    R, e = m.radius, m.epsilon
    assert m.classify(R - e - 0.001) == "inside"
    assert m.classify(R - e + 1e-9) == "on"        # |L − R| ≤ ε（邊界避開浮點誤差）
    assert m.classify(R + e - 1e-9) == "on"
    assert m.classify(R + e + 0.001) == "outside"
    assert m.predict_answer() == "inside"


# ---------------------------------------------------------------------- 投影（SPEC-EXP-LAB §3.1）

def test_shadows_predict_only_subject_morning(lab):
    """§3.1：predict 只有 std 的早晨影子。"""
    assert lab.shadows("predict") == [{"pole_id": "std", "length": 1.73}]


def test_shadows_operate_hides_revealed_poles(lab):
    """§3.1：operate 依目前角度，只顯示 show_from: predict 的桿；高桿揭曉後才出現。"""
    assert lab.shadows("operate", "a45") == [{"pole_id": "std", "length": 1.0}]
    assert lab.shadows("revealed", "a60") == [{"pole_id": "std", "length": 0.58}, {"pole_id": "tall", "length": 1.15}]
    with pytest.raises(solar.InvalidChoice):
        lab.shadows("operate", "a75")


def test_observations_only_after_reveal(lab):
    """§3.1：observations 只在 revealed。"""
    assert lab.observations("predict") == []
    assert lab.observations("operate") == []
    assert lab.observations("revealed") == [
        {"obs_id": "std@a30", "length": 1.73}, {"obs_id": "std@a60", "length": 0.58},
        {"obs_id": "tall@a30", "length": 3.46}, {"obs_id": "tall@a60", "length": 1.15}]


def test_public_item_hides_answers_and_revealed_poles(lab):
    """SPEC-PACK §1.3：private.item 只送 prompt、parameters（揭曉前去掉 revealed 桿）、選項、證據公開部分；無判準。"""
    pre = lab.public_item(revealed=False)
    assert set(pre) == {"item_id", "prompt", "parameters", "predict_choices", "evidence"}
    assert [p["pole_id"] for p in pre["parameters"]["poles"]] == ["std"]
    assert set(pre["evidence"]) == {"item_id", "prompt", "observation_ids", "cards"}
    post = lab.public_item(revealed=True)
    assert [p["pole_id"] for p in post["parameters"]["poles"]] == ["std", "tall"]
    text = repr(pre) + repr(post)
    for secret in ("answer", "fair_pairs", "sequence", "correction", "rubric", "spoiler", "hint_pre", "lines"):
        assert secret not in text


# ---------------------------------------------------------------------- 判定（SPEC-EXP-LAB §2.3、§2.4；SPEC-PACK §1.5）

def test_grade_predict_ok_wrong_no_partial(lab):
    """SPEC-EXP-LAB §2.3：與 rubric.predict.answer 相同為 ok，否則 wrong；沒有 partial。"""
    assert lab.grade_predict("inside") == "ok"
    assert lab.grade_predict("on") == "wrong"
    assert lab.grade_predict("outside") == "wrong"
    with pytest.raises(solar.InvalidChoice):
        lab.grade_predict("far")


def test_correction_for_predict(lab):
    assert lab.predict_correction() == {
        "correction": "正午太陽比早晨高，同一根桿子的影子比較短，尖端落在晨線內。", "source": "課本 第 2 章"}


@pytest.mark.parametrize("ids, verdict, template", [
    (["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"], "ok", "ev_ok"),
    (["std@a60", "std@a30", "c_sun_higher", "c_shadow_shorter"], "ok", "ev_ok"),          # 觀察不計順序
    (["tall@a30", "tall@a60", "c_sun_higher", "c_shadow_shorter"], "ok", "ev_ok"),
    (["std@a30", "std@a60", "c_shadow_shorter", "c_sun_higher"], "partial", "ev_sequence"),
    (["tall@a60", "std@a30", "c_sun_higher", "c_shadow_shorter"], "wrong", "ev_confounded"),
    (["tall@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"], "wrong", "ev_confounded"),
    (["std@a30", "tall@a30", "c_sun_higher", "c_shadow_shorter"], "wrong", "ev_same_angle"),
    (["std@a60", "tall@a60", "c_shadow_shorter", "c_sun_higher"], "wrong", "ev_same_angle"),
])
def test_grade_evidence(lab, ids, verdict, template):
    """AC-LAB-05、SPEC-PACK §1.5：公平配對＋正確順序 ok；配對對順序錯 partial（ev_sequence）；
    混了變因 ev_confounded；同角度 ev_same_angle。台詞是提示比較方法的範本（PM Q2）。"""
    r = lab.grade_evidence(ids)
    assert r.verdict == verdict
    assert r.template_id == template
    assert r.line == lab.line(template, revealed=True)
    if verdict == "partial":
        assert set(r.kept_pair) == {"std@a30", "std@a60"}
    else:
        assert r.kept_pair is None


def test_ac_lab_05_confounded_line_text(lab):
    """AC-LAB-05：第 1 次錯 ev_confounded「兩次量的是同一根桿子嗎？」。"""
    r = lab.grade_evidence(["tall@a60", "std@a30", "c_sun_higher", "c_shadow_shorter"])
    assert r.line == {"template_id": "ev_confounded", "text": "兩次量的是同一根桿子嗎？"}
    assert r.kind == "confounded"


@pytest.mark.parametrize("ids", [
    ["std@a30", "std@a60", "c_sun_higher"],                                 # 少一個
    ["std@a30", "std@a30", "c_sun_higher", "c_shadow_shorter"],             # 同一觀察兩次
    ["std@a30", "std@a75", "c_sun_higher", "c_shadow_shorter"],             # 不在 observation_ids
    ["std@a30", "std@a60", "c_sun_higher", "c_sun_higher"],                 # 同卡兩次
    ["std@a30", "std@a60", "c_sun_higher", "c_nope"],
    ["c_sun_higher", "c_shadow_shorter", "std@a30", "std@a60"],             # 順序：先觀察再卡片
    "std@a30",
])
def test_grade_evidence_invalid(lab, ids):
    """§1.5：choice_ids 依序 2 個觀察 + 2 張卡片，其餘一律 InvalidChoice（lab-engine 轉 INVALID_MESSAGE）。"""
    with pytest.raises(solar.InvalidChoice):
        lab.grade_evidence(ids)


def test_demo_mode_pairs(lab):
    """AC-LAB-05、P18、P18a：示範模式展示正確配對、順序與理由；只接受示範的配對。"""
    demo = lab.demo()
    assert demo["choice_ids"] == ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"]
    assert demo["line"] == {"template_id": "ev_ok", "text": "同一根桿子、太陽變高，影子就變短。"}
    assert demo["correction"] == lab.predict_correction()["correction"]
    assert lab.matches_demo(demo, ["std@a60", "std@a30", "c_sun_higher", "c_shadow_shorter"])
    assert not lab.matches_demo(demo, ["tall@a30", "tall@a60", "c_sun_higher", "c_shadow_shorter"])
    assert not lab.matches_demo(demo, ["std@a30", "std@a60", "c_shadow_shorter", "c_sun_higher"])


def test_demo_keeps_partial_pair(lab):
    """§2.4：partial 保留已選對的配對；示範用玩家保留的那一組。"""
    demo = lab.demo(kept_pair=("tall@a60", "tall@a30"))
    assert demo["choice_ids"][:2] == ["tall@a30", "tall@a60"]
    with pytest.raises(solar.InvalidChoice):
        lab.demo(kept_pair=("std@a30", "tall@a30"))


# ---------------------------------------------------------------------- 變式與探針（§1.6、§1.10）

def test_variants_order_and_public(lab):
    """P21：依 variant_ids 順序給下一題未見過的變式；公開只有 prompt、choices。"""
    assert lab.next_variant(set()) == "sa-p2-bamboo"
    assert lab.next_variant({"sa-p2-bamboo"}) == "sa-p2-two-poles"
    assert lab.next_variant({"sa-p2-bamboo", "sa-p2-two-poles"}) is None
    pub = lab.public_variant("sa-p2-bamboo")
    assert set(pub) == {"item_id", "prompt", "choices"}
    assert "answer" not in repr(pub)
    with pytest.raises(solar.InvalidChoice):
        lab.public_variant("sa-p2-probe-mast")          # 探針不是本活動的變式


@pytest.mark.parametrize("vid, ids, verdict", [
    ("sa-p2-bamboo", ["b_09"], "ok"),
    ("sa-p2-bamboo", ["b_24"], "wrong"),
    ("sa-p2-two-poles", ["t_height"], "ok"),
    ("sa-p2-two-poles", ["t_yes"], "wrong"),
])
def test_grade_variant(lab, vid, ids, verdict):
    """AC-LAB-01、P19、P20：變式只判 ok／wrong；附更正與出處。"""
    r = lab.grade_variant(vid, ids)
    assert r.verdict == verdict
    assert r.correction and r.source == "課本 第 2 章"
    assert r.line == lab.line("variant_ok" if verdict == "ok" else "variant_wrong", revealed=True)


def test_grade_variant_invalid(lab):
    with pytest.raises(solar.InvalidChoice):
        lab.grade_variant("sa-p2-bamboo", ["m_a"])
    with pytest.raises(solar.InvalidChoice):
        lab.grade_variant("sa-p2-nope", ["b_09"])


def test_variant_kind_and_transfer(pack):
    """AC-EXT-01a、§1.6：is_transfer 需要 variant_kind 含 reverse 或 control；只換外觀（numeric）不算。"""
    assert solar.variant_kinds(pack.variant("sa-p2-bamboo")) == frozenset({"reverse", "numeric"})
    assert solar.variant_kinds(pack.variant("sa-p2-two-poles")) == frozenset({"control", "numeric"})
    assert solar.is_transfer_kind(["reverse", "numeric"]) is True
    assert solar.is_transfer_kind(["control"]) is True
    assert solar.is_transfer_kind(["numeric"]) is False
    assert solar.is_transfer_kind([]) is False


def test_probe_lookup_and_grade(pack):
    """§1.10：探針同概念同重點，三選一立即判定，沒有台詞。"""
    probe = solar.probe_for(pack, "solar-altitude", "p2")
    assert probe.variant_id == "sa-p2-probe-mast" and probe.probe is True
    assert solar.probe_for(pack, "solar-altitude", "p1") is None
    assert solar.public_probe(probe) == {"item_id": "sa-p2-probe-mast", "prompt": probe.prompt,
                                         "choices": [c.model_dump() for c in probe.choices]}
    assert solar.grade_probe(pack, "sa-p2-probe-mast", "m_a").verdict == "ok"
    r = solar.grade_probe(pack, "sa-p2-probe-mast", "m_b")
    assert r.verdict == "wrong" and r.line is None
    with pytest.raises(solar.InvalidChoice):
        solar.grade_probe(pack, "sa-p2-probe-mast", "b_09")
    with pytest.raises(solar.InvalidChoice):
        solar.grade_probe(pack, "sa-p2-bamboo", "b_09")      # 一般變式不能當探針作答


# ---------------------------------------------------------------------- 台詞與提示（§1.7、§1.9.4）

def test_lines_respect_after_reveal_only(lab):
    """AC-LAB-18、§1.7：每個事件至多一句；揭曉前只用 after_reveal_only: false；沒有就 None。"""
    assert lab.line("locked", revealed=False) == {"template_id": "locked", "text": "旗插好了。先看看早晨的影子停在哪裡。"}
    assert lab.line("reveal_ok", revealed=False) is None
    assert lab.line("reveal_ok", revealed=True)["template_id"] == "reveal_ok"
    with pytest.raises(ValueError):
        lab.line("nope", revealed=True)


def test_hint_pre_in_predicting(pack, lab):
    """AC-LAB-17、AC-EXT-02d、§1.9.4：predicting 用提示卷顯示 hint_pre，不是重點 hint；其他階段照舊。"""
    point_hint = pack.concept("solar-altitude").point("p2").hint
    assert lab.hint("predicting") == "比較影子前，先確認量的是同一根桿子，並從桿底量到影子尖端。"
    assert lab.hint("predicting") != point_hint
    assert lab.hint("talk") == point_hint


def test_from_pack_unknown(pack):
    with pytest.raises(KeyError):
        solar.Lab.from_pack(pack, "nope")
