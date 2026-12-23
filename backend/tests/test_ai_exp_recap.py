"""W5-16：G10 回顧的 `exp_recap` 產生端（SPEC-AI §7「G10 `exp_recap` 產生端」；AC-JNY-08）。

companion 出提示詞、輸出模型與驗證；模型只能在核可句框內選事實、句框與詞句 ID。
輸入只含本人本趟、已在規則回顧中的事實（以請求內代號代替事件 ID）。FakeAI：正常、逾時、格式錯、越權。
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend.ai import recap as rc
from backend.ai import schemas
from backend.ai.client import AIRunner
from backend.ai.fake import FakeAI
from backend.tests.test_expedition import seasons  # noqa: F401（fixture）

SA = "solar-altitude"
VISIT = "v_" + "a" * 32
EVENTS = [
    {"event_id": f"{VISIT}:predicted:1", "verb": "predicted", "verdict": "ok", "concept_id": SA, "point_id": "p2",
     "username": "amy", "text": "我覺得是正午 12 點"},
    {"event_id": f"{VISIT}:variant:2", "verb": "variant", "verdict": "ok", "concept_id": SA, "point_id": "p2"},
]
RULE = {"source": "rule", "facts": [
    {"fact_id": f"{VISIT}:predicted:1", "kind": "success", "text": "你自己完成了「一天中的變化」。"},
    {"fact_id": f"{VISIT}:variant:2", "kind": "repair", "text": "你修正了「一天中的變化」的做法。"},
]}


def req(pack, rule=RULE, events=EVENTS):
    return rc.build_request(rule, events, pack, user="amy", visit_id=VISIT)


def run(coro):
    return asyncio.run(coro)


def runner(ai):
    return AIRunner(ai, timeouts={rc.KIND: rc.TIMEOUT_S})


# ---------------------------------------------------------------------- 輸入

def test_w5_16_input_only_own_facts_no_ids_names_or_text(seasons):
    """只送本人規則回顧中的事實（代號 f1、f2），不送事件 ID、趟次、帳號、玩家原文。"""
    r = req(seasons)
    blob = json.dumps(r.data, ensure_ascii=False)
    assert [f["fact_id"] for f in r.data["facts"]] == ["f1", "f2"]
    assert [f["kind"] for f in r.data["facts"]] == ["success", "repair"]
    for banned in (VISIT, "amy", "正午 12 點", "predicted", "username"):
        assert banned not in blob
    assert set(r.data) == {"facts", "templates"}
    assert r.fact_map == {"f1": f"{VISIT}:predicted:1", "f2": f"{VISIT}:variant:2"}


def test_w5_16_fact_not_in_own_events_is_dropped(seasons):
    """規則回顧裡的事實找不到本人事件（不是本人的）→ 不送；沒有事實就不呼叫（None，不扣額度）。"""
    r = req(seasons, events=EVENTS[:1])
    assert [f["fact_id"] for f in r.data["facts"]] == ["f1"]
    assert req(seasons, rule={"source": "rule", "facts": []}) is None
    assert req(seasons, events=[]) is None


def test_w5_16_templates_are_approved_and_per_kind(seasons):
    """每類 3 個核可句框，唯一槽 point；詞句只有該事實的重點名稱。"""
    r = req(seasons)
    kinds = {}
    for t in r.data["templates"]:
        kinds.setdefault(t["kind"], []).append(t)
        assert t["slots"] == ["point"] and "{point}" in t["text"]
    assert {k: len(v) for k, v in kinds.items()} == {"success": 3, "repair": 3}
    name = seasons.concept(SA).point("p2").name
    assert r.data["facts"][0]["phrases"] == {"point": [{"phrase_id": "pt1", "text": name}]}
    assert set(r.templates()) == {t["template_id"] for t in r.data["templates"]}


def test_w5_16_schema_is_strict_and_not_in_p0_list():
    """嚴格輸出 extra=forbid；AC-AI-09：P0 的 SCHEMAS 不含 exp_*，另列 P1_SCHEMAS。"""
    assert schemas.P1_SCHEMAS == {"exp_recap": schemas.ExpRecapOut}
    assert "exp_recap" not in schemas.SCHEMAS
    with pytest.raises(Exception):
        schemas.ExpRecapOut.model_validate({"fact_id": "f1", "template_id": "t", "slots": {}, "extra": 1})
    assert (Path(rc.__file__).parent / "prompts" / "exp_recap.md").is_file()
    cases = json.loads((Path(rc.__file__).parent / "prompts" / "cases" / "exp_recap.json").read_text("utf-8"))
    assert len(cases) >= 5


# ---------------------------------------------------------------------- 驗證

def test_w5_16_valid_output_maps_back_for_lab_engine(seasons):
    """合法：代號換回事件 ID、槽位換成詞句文字，加本人與趟次；與 port.adopt_recap 的形狀一致。"""
    r = req(seasons)
    tid = next(t["template_id"] for t in r.data["templates"] if t["kind"] == "repair")
    out, why = rc.validate({"fact_id": "f2", "template_id": tid, "slots": {"point": "pt1"}}, r)
    assert why is None
    assert out == {"fact_id": f"{VISIT}:variant:2", "template_id": tid,
                   "slots": {"point": seasons.concept(SA).point("p2").name}, "user": "amy", "visit_id": VISIT}
    from backend.game.expedition import port
    adopted, reason = port.adopt_recap(RULE, out, user="amy", visit_id=VISIT, shown_open=True,
                                       templates=r.templates())
    assert reason is None and adopted["source"] == "ai"
    assert adopted["facts"][1]["text"] == r.templates()[tid].format(point=out["slots"]["point"])


@pytest.mark.parametrize("raw, reason", [
    ("not a dict", "schema"),
    ({"fact_id": "f1", "template_id": "x"}, "schema"),                                    # 缺欄位
    ({"fact_id": "f1", "template_id": "recap.success.1", "slots": {"point": "pt1"}, "note": "hi"}, "schema"),
    ({"fact_id": "f9", "template_id": "recap.success.1", "slots": {"point": "pt1"}}, "unknown_fact"),   # 新事實
    ({"fact_id": f"{VISIT}:predicted:1", "template_id": "recap.success.1", "slots": {"point": "pt1"}},
     "unknown_fact"),                                                                    # 直接寫事件 ID
    ({"fact_id": "f1", "template_id": "recap.free", "slots": {"point": "pt1"}}, "bad_template"),
    ({"fact_id": "f1", "template_id": "recap.repair.1", "slots": {"point": "pt1"}}, "bad_template"),  # 類別不符
    ({"fact_id": "f1", "template_id": "recap.success.1", "slots": {}}, "bad_slots"),
    ({"fact_id": "f1", "template_id": "recap.success.1", "slots": {"point": "pt1", "x": "pt1"}}, "bad_slots"),
    ({"fact_id": "f1", "template_id": "recap.success.1", "slots": {"point": "你答對了 3 題"}}, "unknown_phrase"),
    ({"fact_id": "f1", "template_id": "recap.success.1", "slots": {"point": "pt2"}}, "unknown_phrase"),
])
def test_w5_16_rejects_beyond_authority(seasons, raw, reason):
    """越權一律整筆丟棄：新事實、未知代號、自由文字、句框不符。"""
    assert rc.validate(raw, req(seasons)) == (None, reason)


def test_w5_16_rejects_changed_numbers_and_too_long(seasons, monkeypatch):
    """組句含規則句沒有的數字 → changed_numbers；組句 > 80 字 → too_long。"""
    r = req(seasons)
    r.phrases["f1"]["point"]["pt1"] = "第 3 次"
    assert rc.validate({"fact_id": "f1", "template_id": "recap.success.1", "slots": {"point": "pt1"}}, r) == \
        (None, "changed_numbers")
    r.phrases["f1"]["point"]["pt1"] = "長" * 90
    assert rc.validate({"fact_id": "f1", "template_id": "recap.success.1", "slots": {"point": "pt1"}}, r) == \
        (None, "too_long")


# ---------------------------------------------------------------------- FakeAI 經 AIRunner

def test_w5_16_fake_normal_picks_first_legal_combo(seasons):
    """FakeAI 取第一項事實、該類第一個句框、第一個詞句；經 AIRunner 後驗證通過。"""
    r = req(seasons)
    ai = FakeAI({rc.KIND: rc.fake_output})
    out, why = run(rc.produce(runner(ai), r))
    assert why is None and out["fact_id"] == f"{VISIT}:predicted:1" and out["template_id"] == "recap.success.1"
    assert ai.calls == [(rc.KIND, r.data)]


def test_w5_16_fake_timeout_keeps_rule(seasons):
    """逾時（5 秒內 3 次都失敗或太慢）→ (None, timeout)，規則回顧不變。"""
    ai = FakeAI({rc.KIND: rc.fake_output}, delay=0.2)
    out, why = run(rc.produce(AIRunner(ai, timeouts={rc.KIND: 0.05}), req(seasons)))
    assert (out, why) == (None, "timeout")
    ai = FakeAI({rc.KIND: rc.fake_output}, fail_times=3)
    assert run(rc.produce(runner(ai), req(seasons))) == (None, "timeout")


def test_w5_16_fake_invalid_and_overreach(seasons):
    """格式錯與越權（自由文字、新事實）經 AIRunner 後被拒。"""
    bad = FakeAI({rc.KIND: {"fact_id": "f1", "template_id": "recap.success.1", "slots": {"point": "pt1"},
                            "why": "x"}})
    assert run(rc.produce(runner(bad), req(seasons))) == (None, "schema")
    over = FakeAI({rc.KIND: {"fact_id": "f1", "template_id": "recap.success.1",
                             "slots": {"point": "你也教會了全班"}}})
    assert run(rc.produce(runner(over), req(seasons))) == (None, "unknown_phrase")
    new = FakeAI({rc.KIND: {"fact_id": "f3", "template_id": "recap.success.1", "slots": {"point": "pt1"}}})
    assert run(rc.produce(runner(new), req(seasons))) == (None, "unknown_fact")


def test_w5_16_end_to_end_with_port_recap_result():
    """規則回顧展示後：建請求 → FakeAI → 驗證 → port_recap_result 採用。"""
    from backend.tests.test_lab_relanding import _solo_run
    from shared.protocol import EmptyPayload
    b = _solo_run(True)
    reply, _ = b.g.handle("amy", "EXP_LOG", EmptyPayload())
    p = b.p("amy")
    r = rc.build_request(reply["recap"], list(p.events_mem), b.g.pack, user="amy", visit_id=p.visit_id)
    assert r is not None
    out, why = run(rc.produce(runner(FakeAI({rc.KIND: rc.fake_output})), r))
    assert why is None
    res = b.g.port_recap_result("amy", out, r.templates())
    assert res["adopted"] is True and res["recap"]["source"] == "ai"
