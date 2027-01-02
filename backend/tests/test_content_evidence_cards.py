"""`evidence_cards` v1：港史史料卡片的對照與排序（specs/activity-system.md §2、§3、AC-EXT-08a；
specs/content-pack.md §1.1 港史片段；docs/plans/w4-content.md §1.2；w4-rulings §1.3 G-1、G-5）。

純模組：不匯入 solar、不用三角函數；判定只看判準。"""
from __future__ import annotations

import copy
import json

import pytest

from backend.packs.registry import ActivityLab, ControlInfo, InvalidChoice, Registry, default_registry
from backend.packs.schema import Pack

SEASONS = "content/packs/jh-science-seasons.json"
HC = "harbor-chronology"


def _point(pid, name, content, hint):
    return {"point_id": pid, "name": name, "content": content, "source": "虛構港史練習資料", "hint": hint}


def harbor() -> dict:
    """最小港史包（只放本檔需要的欄位；正式教材在 content/packs/harbor-history.json）。"""
    return {
        "format_version": 2, "pack_id": "toy-harbor", "title": "港史練習", "status": "draft",
        "fictional": True,
        "practice_notice": {"kind": "fictional_practice", "label": "虛構練習", "text": "虛構的港史練習資料。"},
        "chapters": [{"chapter_id": "h1", "title": "港口", "order": 1}],
        "concepts": [{
            "concept_id": HC, "chapter_id": "h1", "title": "從日期判定先後",
            "points": [_point("p1", "有日期可排先後", "有日期的紀錄可以排出先後。", "先找每張資料上的日期。"),
                       _point("p2", "無日期不定先後", "沒有日期的資料不能用來定先後。", "這張資料寫了什麼時候嗎？"),
                       _point("p3", "先後不是因果", "先發生的事不一定是後來事情的原因。", "先後和原因是同一件事嗎？")],
            "misconceptions": [{"id": "m1", "wrong": "畫在後面的事發生在後面", "correct": "要看日期", "why": "圖的位置不是時間",
                                "source": "虛構港史練習資料"}],
            "fog": [{"fog_id": "f1", "sentences": [{"id": "s1", "text": "工程簿寫了完工日。"},
                                                   {"id": "s2", "text": "插畫在船誌後面，所以畫的事比較晚。", "is_error": True,
                                                    "misconception": "m1"},
                                                   {"id": "s3", "text": "船誌寫了入港日。"}],
                     "reason_choices": ["要看日期", "要看頁碼"], "correct_choice": 0}],
            "interleave": [{"item_id": "i1", "prompt": "哪張資料有日期？"}, {"item_id": "i2", "prompt": "先後等於因果嗎？"}],
            "activities": [activity()],
        }],
        "rubrics": [rubric()],
        "variants": [{"variant_id": "hh-v", "concept_id": HC, "point_id": "p1", "variant_kind": ["reverse", "numeric"],
                      "prompt": "南港的船誌比工程簿早三天，哪件事先發生？",
                      "choices": [{"choice_id": "v_ship", "text": "船先入港"}, {"choice_id": "v_build", "text": "港先建成"}],
                      "source": "虛構港史練習資料"}],
    }


def activity() -> dict:
    return {
        "item_id": "hh-p1", "point_id": "p1", "context_id": "harbor-box", "npc_id": "archivist",
        "model": "evidence_cards", "model_version": 1, "cooperation": "single_control",
        "interactions": ["compare", "sequence"], "strategy_ids": ["inquiry"],
        "prompt": "港口建成和首班船入港，哪件先發生？",
        "parameters": {
            "cards": [
                {"card_id": "log_a", "title": "工程簿甲", "text": "港口工程完工。", "date": "1898-05-03", "source": "虛構港史練習資料"},
                {"card_id": "log_b", "title": "船誌乙", "text": "首班船入港。", "date": "1898-05-08", "source": "虛構港史練習資料"},
                {"card_id": "drawing_c", "title": "插畫丙", "text": "船停在新碼頭。", "date": None, "source": "虛構港史練習資料"},
            ],
            "predict_claims": {"a_first": "log_a", "b_first": "log_b", "cannot_tell": None},
        },
        "predict_choices": [{"choice_id": "a_first", "text": "港口先建成"},
                            {"choice_id": "b_first", "text": "首班船先入港"},
                            {"choice_id": "cannot_tell", "text": "看不出來"}],
        "evidence": {"item_id": "hh-p1-ev", "prompt": "挑出能排先後的史料，依時間排好。",
                     "card_ids": ["log_a", "log_b", "drawing_c"]},
        "variant_ids": ["hh-v"], "rubric_id": "port_chronology_v1",
        "hint_pre": "先看每張資料有沒有寫日期。",
        "spoiler_terms": ["5 月 3 日"],
        "lines": [{"template_id": "locked", "event": "locked", "after_reveal_only": False, "text": "大家都想好了，來翻資料吧。"},
                  {"template_id": "ev_ok", "event": "ev_ok", "after_reveal_only": True, "text": "日期排得出先後，就照日期排。"},
                  {"template_id": "ev_sequence", "event": "ev_sequence", "after_reveal_only": True, "text": "再看一次日期，哪張比較早？"},
                  {"template_id": "ev_undated", "event": "ev_undated", "after_reveal_only": True, "text": "這張有日期嗎？"},
                  {"template_id": "ev_incomplete", "event": "ev_incomplete", "after_reveal_only": True, "text": "還少一張有日期的資料。"},
                  {"template_id": "variant_ok", "event": "variant_ok", "after_reveal_only": True, "text": "換個港口也排得出來！"}],
        "effect_id": "harbor-plaque", "source": "虛構港史練習資料",
        "diagnoses": [{"choice_id": "b_first", "observation": "船誌乙的日期比工程簿甲晚。", "misconception_id": "m1",
                       "apprentice_lines": ["你是看插畫的位置排的嗎？"], "approval": "approved", "reviewer": "測試",
                       "source": "虛構港史練習資料"}],
    }


def rubric() -> dict:
    return {"rubric_id": "port_chronology_v1", "version": 1, "item_id": "hh-p1",
            "predict": {"answer": "a_first", "partial_rule": None, "correction": "工程簿的日期比船誌早，港口先建成。",
                        "source": "虛構港史練習資料"},
            "evidence": {"item_id": "hh-p1-ev", "order": ["log_a", "log_b"], "exclude": ["drawing_c"],
                         "partial_rule": "set_only"},
            "variants": {"hh-v": {"answer": ["v_ship"], "correction": "南港船誌日期較早，船先入港。",
                                  "source": "虛構港史練習資料"}}}


def load(d: dict) -> Pack:
    return Pack.model_validate(d)


def err(d: dict) -> str:
    with pytest.raises(ValueError) as exc:
        load(d)
    return str(exc.value)


@pytest.fixture(scope="module")
def lab():
    return default_registry().build(load(harbor()), "hh-p1")


# ---------------------------------------------------------------------- 登錄與介面

def test_08a_registered_and_is_activity_lab(lab):
    """AC-EXT-08a：evidence_cards v1 已登錄；實作 ActivityLab，控制為 page、沒有單一揭曉值（all_seen）。"""
    spec = default_registry().get("evidence_cards", 1)
    assert spec.renderer_id == "evidence_cards"
    assert spec.roles == ("reader", "organizer")
    assert isinstance(lab, ActivityLab)
    assert lab.control == ControlInfo("page", ("log_a", "log_b", "drawing_c"), "log_a", None)
    assert lab.initial_value() == "log_a" and lab.reveal_value() is None
    assert lab.roles == ("reader", "organizer")
    assert (lab.evidence_item_id, lab.effect_id, lab.context_id) == ("hh-p1-ev", "harbor-plaque", "harbor-box")


def test_08a_module_does_not_import_solar(monkeypatch):
    """AC-EXT-08a：歷史題不呼叫日影公式——模組不匯入 solar、不用 math；把日影公式換成會爆的替身，
    整套載入與判定照常。（套件 __init__ 會載入 game→lab→solar，所以不以 sys.modules 斷言。）"""
    import ast
    from pathlib import Path

    import backend.game.expedition.evidence_cards as m
    import backend.game.expedition.solar as solar
    tree = ast.parse(Path(m.__file__).read_text(encoding="utf-8"))
    imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any("solar" in x or x == "math" for x in imported), imported

    def boom(*a, **k):
        raise AssertionError("solar formula called")
    monkeypatch.setattr(solar, "project_shadow", boom)
    monkeypatch.setattr(solar, "SolarShadow", boom)
    lab = default_registry().build(load(harbor()), "hh-p1")
    assert lab.grade_predict("a_first") == "ok"
    assert lab.grade_evidence(["log_a", "log_b"]).verdict == "ok"
    assert lab.view("revealed")["cards"][0]["date"] == "1898-05-03"


# ---------------------------------------------------------------------- 翻卡與揭曉（G-1）

def test_g1_reveal_after_all_cards_seen(lab):
    """G-1：操作階段翻卡，全部翻過才揭曉。"""
    assert lab.can_move_to("drawing_c") and not lab.can_move_to("nope")
    assert not lab.reveals("log_a", frozenset())
    assert not lab.reveals("log_b", frozenset({"log_a"}))
    assert lab.reveals("drawing_c", frozenset({"log_a", "log_b"}))
    assert lab.reveals("log_a", frozenset({"log_a", "log_b", "drawing_c"}))


def test_view_does_not_leak_before_flip():
    """view：predict 只有標題；operate 只有翻過（含目前這張）的內容；revealed／closed 全部。不含判準。"""
    lab = default_registry().build(load(harbor()), "hh-p1")
    notice = {"label": "虛構練習", "text": "虛構的港史練習資料。"}
    assert all(lab.view(ph)["notice"] == notice for ph in ("forming", "predict", "operate", "revealed", "closed"))
    lab.notice = None                                   # 下面只看卡片內容
    pre = lab.view("predict")
    assert pre == {"cards": [{"card_id": "log_a", "title": "工程簿甲", "seen": False},
                             {"card_id": "log_b", "title": "船誌乙", "seen": False},
                             {"card_id": "drawing_c", "title": "插畫丙", "seen": False}]}
    assert lab.view("forming") == pre
    op = lab.view("operate", "log_b", frozenset({"log_a"}))
    assert "current" not in op                         # I-16（w4-rulings）：view 不回 current，由 controls 表示
    assert [c["seen"] for c in op["cards"]] == [True, True, False]
    assert op["cards"][0] == {"card_id": "log_a", "title": "工程簿甲", "seen": True, "text": "港口工程完工。",
                              "date": "1898-05-03", "source": "虛構港史練習資料"}
    assert set(op["cards"][2]) == {"card_id", "title", "seen"}
    rev = lab.view("revealed", "drawing_c", frozenset({"log_a", "log_b"}))
    assert all(c["seen"] and "text" in c for c in rev["cards"])
    assert lab.view("closed")["cards"] == rev["cards"]
    blob = json.dumps([pre, op, rev], ensure_ascii=False)
    for secret in ("order", "exclude", "a_first", "工程簿的日期比船誌早", "misconception"):
        assert secret not in blob
    with pytest.raises(InvalidChoice):
        lab.view("operate", "nope")


def test_public_item_without_rubric(lab):
    for revealed in (False, True):
        item = lab.public_item(revealed)
        blob = json.dumps(item, ensure_ascii=False)
        assert item["item_id"] == "hh-p1"
        assert [c["choice_id"] for c in item["predict_choices"]] == ["a_first", "b_first", "cannot_tell"]
        assert all(set(c) == {"choice_id", "text"} for c in item["predict_choices"])
        assert item["evidence"] == {"item_id": "hh-p1-ev", "prompt": "挑出能排先後的史料，依時間排好。",
                                    "card_ids": ["log_a", "log_b", "drawing_c"]}
        for secret in ("order", "exclude", "predict_claims", "1898-05-03", "misconception"):
            assert secret not in blob
        assert [c["card_id"] for c in item["parameters"]["cards"]] == ["log_a", "log_b", "drawing_c"]


# ---------------------------------------------------------------------- 判定（G-5）

def test_predict(lab):
    assert lab.grade_predict("a_first") == "ok"
    assert lab.grade_predict("b_first") == "wrong"
    assert lab.grade_predict("cannot_tell") == "wrong"
    assert lab.predict_misconception("b_first") == "m1" and lab.predict_misconception("a_first") is None
    assert lab.predict_correction() == {"correction": "工程簿的日期比船誌早，港口先建成。", "source": "虛構港史練習資料"}
    with pytest.raises(InvalidChoice):
        lab.grade_predict("nope")


@pytest.mark.parametrize("choice, verdict, kind, template", [
    (["log_a", "log_b"], "ok", "order", "ev_ok"),
    (["log_b", "log_a"], "partial", "sequence", "ev_sequence"),          # G-5：集合對、順序錯
    (["log_a", "log_b", "drawing_c"], "wrong", "undated", "ev_undated"),  # 含無日期卡
    (["drawing_c", "log_a"], "wrong", "undated", "ev_undated"),
    (["log_a"], "wrong", "incomplete", "ev_incomplete"),
])
def test_g5_grade_evidence(lab, choice, verdict, kind, template):
    """G-5：集合與順序都對 ok；集合對順序錯 partial；含 exclude 卡 wrong（ev_undated）；其他 wrong。"""
    r = lab.grade_evidence(choice)
    assert (r.verdict, r.kind, r.template_id) == (verdict, kind, template)
    assert r.line == next({"template_id": x["template_id"], "text": x["text"]}
                          for x in activity()["lines"] if x["template_id"] == template)
    assert r.kept_pair == (("log_a", "log_b") if verdict == "partial" else None)


def test_partial_rule_null_makes_wrong_order_wrong():
    d = harbor()
    d["rubrics"][0]["evidence"]["partial_rule"] = None
    r = default_registry().build(load(d), "hh-p1").grade_evidence(["log_b", "log_a"])
    assert (r.verdict, r.kind) == ("wrong", "sequence")


@pytest.mark.parametrize("bad", [[], "log_a", ["log_a", "log_a"], ["log_a", "nope"], [1, 2]])
def test_grade_evidence_invalid(lab, bad):
    with pytest.raises(InvalidChoice):
        lab.grade_evidence(bad)


def test_demo_and_variants(lab):
    demo = lab.demo()
    assert demo["choice_ids"] == ["log_a", "log_b"] and demo["line"]["template_id"] == "ev_ok"
    assert lab.demo(("log_a", "log_b")) == demo
    assert lab.matches_demo(demo, ["log_a", "log_b"]) and not lab.matches_demo(demo, ["log_b", "log_a"])
    assert not lab.matches_demo(demo, "x")
    assert lab.next_variant(set()) == "hh-v" and lab.next_variant({"hh-v"}) is None
    assert lab.public_variant("hh-v") == {"item_id": "hh-v", "prompt": "南港的船誌比工程簿早三天，哪件事先發生？",
                                          "choices": [{"choice_id": "v_ship", "text": "船先入港"},
                                                      {"choice_id": "v_build", "text": "港先建成"}]}
    ok = lab.grade_variant("hh-v", ["v_ship"])
    assert (ok.verdict, ok.line["template_id"]) == ("ok", "variant_ok")
    bad = lab.grade_variant("hh-v", ["v_build"])
    assert bad.verdict == "wrong" and bad.line is None
    assert lab.line("locked", False)["template_id"] == "locked"
    assert lab.line("ev_ok", False) is None
    with pytest.raises(ValueError):
        lab.line("ev_confounded", True)
    assert lab.hint("predicting") == "先看每張資料有沒有寫日期。"
    assert lab.hint("other") == "先找每張資料上的日期。"


# ---------------------------------------------------------------------- 載入檢查

def _a(d): return d["concepts"][0]["activities"][0]
def _r(d): return d["rubrics"][0]


def _answer_disagrees(d): _r(d)["predict"]["answer"] = "b_first"
def _order_undated(d): _r(d)["evidence"]["order"] = ["log_a", "drawing_c"]
def _order_not_increasing(d): _r(d)["evidence"]["order"] = ["log_b", "log_a"]
def _exclude_dated(d):
    _a(d)["parameters"]["cards"].append({"card_id": "log_d", "title": "稅單丁", "text": "繳了碼頭稅。",
                                         "date": "1898-06-01", "source": "虛構港史練習資料"})
    _a(d)["evidence"]["card_ids"].append("log_d")
    _r(d)["evidence"]["exclude"] = ["drawing_c", "log_d"]
def _order_exclude_overlap(d): _r(d)["evidence"]["exclude"] = ["log_a"]
def _order_unknown(d): _r(d)["evidence"]["order"] = ["log_a", "log_z"]
def _card_dup(d): _a(d)["parameters"]["cards"][1]["card_id"] = "log_a"
def _card_no_source(d): _a(d)["parameters"]["cards"][0]["source"] = ""
def _card_bad_date(d): _a(d)["parameters"]["cards"][0]["date"] = "1898/05/03"
def _too_few_cards(d): _a(d)["parameters"]["cards"] = _a(d)["parameters"]["cards"][:1]
def _claims_unknown_choice(d): _a(d)["parameters"]["predict_claims"]["z_first"] = "log_a"
def _claims_missing_choice(d): del _a(d)["parameters"]["predict_claims"]["cannot_tell"]
def _claims_unknown_card(d): _a(d)["parameters"]["predict_claims"]["a_first"] = "log_z"
def _ev_card_unknown(d): _a(d)["evidence"]["card_ids"] = ["log_a", "log_z"]
def _solar_line_event(d): _a(d)["lines"][3]["event"] = "ev_confounded"
def _solar_interaction(d): _a(d)["interactions"] = ["manipulate"]
def _solar_params(d): _a(d)["parameters"] = {"poles": []}


@pytest.mark.parametrize("mutate, where", [
    (_answer_disagrees, "rubrics[0].predict.answer"),
    (_order_undated, "rubrics[0].evidence.order"),
    (_order_not_increasing, "rubrics[0].evidence.order"),
    (_exclude_dated, "rubrics[0].evidence.exclude"),
    (_order_exclude_overlap, "rubrics[0].evidence.exclude"),
    (_order_unknown, "rubrics[0].evidence.order"),
    (_card_dup, "parameters.cards"),
    (_card_no_source, "parameters.cards[0].source"),
    (_card_bad_date, "parameters.cards[0].date"),
    (_too_few_cards, "parameters.cards"),
    (_claims_unknown_choice, "parameters.predict_claims"),
    (_claims_missing_choice, "parameters.predict_claims"),
    (_claims_unknown_card, "parameters.predict_claims"),
    (_ev_card_unknown, "evidence.card_ids"),
    (_solar_line_event, "lines[3].event"),
    (_solar_interaction, "interactions"),
    (_solar_params, "parameters"),
], ids=lambda x: getattr(x, "__name__", "where"))
def test_load_checks(mutate, where):
    """AC-EXT-02b 延伸到第二種模型：每種錯誤各自報出欄位路徑。"""
    d = harbor()
    mutate(d)
    assert where in err(d)


def test_harbor_loads_without_registry_side_effects():
    """測試替身登錄表沒有 evidence_cards 時，港史包被拒（模型未登錄）。"""
    reg = Registry()
    reg.register(default_registry().get("solar_shadow", 1))
    with pytest.raises(ValueError) as exc:
        Pack.model_validate(harbor(), context={"registry": reg})
    assert "model" in str(exc.value) and "evidence_cards" in str(exc.value)
