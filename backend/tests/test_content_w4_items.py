"""W4 裁定新增的 content-model 項目（docs/plans/w4-rulings.md §1.3「新增」、§1.1 X-3）：
預測選項選填 `misconception_id`（companion G-2）、關主題 `item_id`／`context_id`（learning 6）、
v2 包每個重點都要有提示卷 `hint`（X-3）。"""
from __future__ import annotations

import json
import random

import pytest

from backend.game.expedition.questions import BOSS_TYPES, boss_round_question, make_question
from backend.game.expedition.solar import Lab
from backend.packs.loader import PackError, load_packs, pack_revision
from backend.packs.schema import Pack
from backend.tests.test_content_pack_v2 import PACK_NAME, act, load_err, v1_from, v2, write

SA = "solar-altitude"
SEASONS_REVISION = "9b1178fdc914ad61c65645a3599f3d4ecb417a0fc89699ffc290a5bd6a7c5047"


def _pack(d) -> Pack:
    return Pack.model_validate(d)


# ---------------------------------------------------------------------- misconception_id（companion G-2）

def test_predict_choice_misconception_id_loads_and_is_queryable():
    """G-2：錯誤預測選項可對應本概念的迷思；Lab.predict_misconception 回傳 ID，正解與未標者為 None。"""
    d = v2()
    act(d)["predict_choices"][2]["misconception_id"] = "m1"         # outside：錯的選項
    pack = _pack(d)
    lab = Lab.from_pack(pack, "sa-p2-flagpole")
    assert lab.predict_misconception("outside") == "m1"
    assert lab.predict_misconception("on") is None
    assert lab.predict_misconception("inside") is None


def test_predict_choice_misconception_id_not_public():
    """G-2：迷思對應是判準層資訊，不出現在 EXP_STATE.private.item。"""
    d = v2()
    act(d)["predict_choices"][2]["misconception_id"] = "m1"
    lab = Lab.from_pack(_pack(d), "sa-p2-flagpole")
    for revealed in (False, True):
        item = lab.public_item(revealed)
        assert all(set(c) == {"choice_id", "text"} for c in item["predict_choices"])
        assert "misconception_id" not in json.dumps(item)


def _mis_unknown(d): act(d)["predict_choices"][2]["misconception_id"] = "m9"
def _mis_on_answer(d): act(d)["predict_choices"][0]["misconception_id"] = "m1"     # inside 是正解
def _mis_bad_id(d): act(d)["predict_choices"][2]["misconception_id"] = "../m1"


@pytest.mark.parametrize("mutate, where", [
    (_mis_unknown, ["concepts[2].activities[0].predict_choices[2].misconception_id", "m9"]),
    (_mis_on_answer, ["predict_choices[0].misconception_id", "answer"]),
    (_mis_bad_id, ["concepts[2].activities[0].predict_choices[2].misconception_id"]),
], ids=lambda x: getattr(x, "__name__", "where"))
def test_predict_choice_misconception_id_checked(tmp_path, mutate, where):
    """G-2：迷思 ID 必須是本概念的迷思，且不能標在正解上。"""
    d = v2()
    mutate(d)
    msg = load_err(tmp_path, d)
    assert PACK_NAME in msg
    for frag in where:
        assert frag in msg, msg


def test_misconception_id_absent_keeps_revision():
    """未標 misconception_id 時不序列化，季節包 pack_revision 不變（存檔鍵不失效）。"""
    pack = load_packs("content/packs")["jh-science-seasons"]
    assert pack_revision(pack) == SEASONS_REVISION
    assert "misconception_id" not in json.dumps(pack.model_dump(mode="json"))


# ---------------------------------------------------------------------- 關主題 item_id／context_id（learning 6）

@pytest.fixture(scope="module")
def pack():
    return load_packs("content/packs")["jh-science-seasons"]


@pytest.mark.parametrize("qtype", BOSS_TYPES)
def test_boss_key_has_item_and_context(pack, qtype):
    """learning 6：關主題的 key 帶穩定的 item_id（包內唯一、≤ 64 字）與 context_id（關主題沒有情境，為 None）；
    公開題目不帶。"""
    ids = set()
    for c in pack.concepts:
        for attempt in range(12):
            public, key = make_question(pack, qtype, c.concept_id, {}, attempt, random.Random(attempt))
            assert "item_id" not in public and "context_id" not in public
            assert key["context_id"] is None
            assert isinstance(key["item_id"], str) and 0 < len(key["item_id"]) <= 64
            assert key["item_id"].startswith(f"{qtype}:{c.concept_id}:")
            ids.add(key["item_id"])
    assert len(ids) > 1 or qtype == "chain"


def test_boss_item_id_identifies_the_item(pack):
    """同一題（不同亂數、不同回合）item_id 相同；不同題 item_id 不同。"""
    c = pack.concept(SA)
    a = make_question(pack, "quiz", SA, {}, 0, random.Random(1))[1]
    b = make_question(pack, "quiz", SA, {}, 0, random.Random(2))[1]
    n = len({k["item_id"] for k in (make_question(pack, "quiz", SA, {}, i, random.Random(0))[1] for i in range(40))})
    assert a["item_id"] == b["item_id"]
    assert n > 1
    t = [make_question(pack, "talk", SA, {}, i, random.Random(0))[1]["item_id"] for i in range(len(c.points))]
    assert t == [f"talk:{SA}:{p.point_id}" for p in c.points]
    f = make_question(pack, "fog", SA, {}, 0, random.Random(0))[1]
    assert f["item_id"] == f"fog:{SA}:{c.fog[0].fog_id}"


def test_boss_round_question_key_carries_ids(pack):
    rng = random.Random(3)
    _, key = boss_round_question(pack, SA, "scenario", 0, rng)
    assert key["item_id"].startswith(f"scenario:{SA}:") and key["context_id"] is None


# ---------------------------------------------------------------------- 提示卷 hint（X-3）

def test_x3_v2_pack_requires_point_hint(tmp_path):
    """X-3：v2 包的每個重點都要有提示卷 hint（遭遇題的提示卷只用作者寫的 hint，不再截正解）。"""
    d = v2()
    d["concepts"][0]["points"][1]["hint"] = ""
    msg = load_err(tmp_path, d)
    assert "concepts[0].points[1].hint" in msg


def test_x3_v1_pack_without_hint_still_loads(tmp_path):
    """X-3：舊包（v1）缺 hint 照舊載入，由遊戲改回通用提示句。"""
    d = v1_from(v2())
    d["concepts"][0]["points"][1].pop("hint", None)
    pack = load_packs(str(write(tmp_path, d)))["jh-science-seasons"]
    assert pack.concepts[0].points[1].hint == ""
