"""PM-8：預測選項 → 候選迷思的審核欄位（docs/plans/w4-rulings.md §3 PM-8；companion G-2；
docs/content-review/seasons-misconceptions.md）。

- 活動層 `diagnoses[]`：選項、可觀察證據、候選迷思、學徒句子、反例、`approval`（approved｜pending）、審核者、出處。
- 載入時先驗證全部，再把未核可者當作不存在（不進 pack_revision、不給執行期）。
- 同一選項有多個核可錯因時視為「多種合理錯因」：執行期回 None，學徒只描述觀察並邀請驗證。
- 季節包只交欄位與驗證，不放未核可的對應。"""
from __future__ import annotations

import copy
import json

import pytest

from backend.game.expedition.solar import Lab
from backend.packs.loader import load_packs, pack_revision
from backend.packs.schema import Pack
from backend.tests.test_content_pack_v2 import PACK_NAME, act, load_err, v2

SEASONS_REVISION = "9b1178fdc914ad61c65645a3599f3d4ecb417a0fc89699ffc290a5bd6a7c5047"


def diag(choice="outside", mis="m2", approval="approved", reviewer="PM", **kw) -> dict:
    d = {"choice_id": choice, "observation": "正午的影子尖端落在晨線外。", "misconception_id": mis,
         "apprentice_lines": ["你是不是覺得早上的太陽比較高？"], "counterexamples": ["同一根桿子，正午量到的影子比早上短。"],
         "approval": approval, "source": "課本 第 2 章"}
    if reviewer is not None:
        d["reviewer"] = reviewer
    d.update(kw)
    return d


def pack_with(*diags) -> Pack:
    d = v2()
    act(d)["diagnoses"] = [copy.deepcopy(x) for x in diags]
    return Pack.model_validate(d)


def lab_of(pack) -> Lab:
    return Lab.from_pack(pack, "sa-p2-flagpole")


def test_pm8_approved_diagnosis_is_used():
    """核可且唯一的錯因：predict_diagnosis／predict_misconception 回傳；正解與沒有條目的選項為 None。"""
    lab = lab_of(pack_with(diag()))
    got = lab.predict_diagnosis("outside")
    assert (got.misconception_id, got.apprentice_lines, got.counterexamples) == \
           ("m2", ["你是不是覺得早上的太陽比較高？"], ["同一根桿子，正午量到的影子比早上短。"])
    assert lab.predict_misconception("outside") == "m2"
    assert lab.predict_diagnosis("on") is None and lab.predict_misconception("inside") is None


def test_pm8_pending_is_absent():
    """未核可的條目驗證後視為不存在：執行期 None，也不進 pack_revision。"""
    pack = pack_with(diag(approval="pending", reviewer=None))
    assert lab_of(pack).predict_misconception("outside") is None
    assert pack.activity("sa-p2-flagpole").diagnoses == []
    assert pack_revision(pack) == pack_revision(Pack.model_validate(v2()))


def test_pm8_multiple_plausible_causes_is_absent():
    """同一選項兩個核可錯因 → 多種合理錯因，執行期 None（只描述觀察並邀請驗證）。"""
    lab = lab_of(pack_with(diag(), diag(mis="m1")))
    assert lab.predict_diagnosis("outside") is None and lab.predict_misconception("outside") is None


def test_pm8_not_public():
    lab = lab_of(pack_with(diag()))
    for revealed in (False, True):
        blob = json.dumps(lab.public_item(revealed), ensure_ascii=False)
        assert "m2" not in blob and "diagnos" not in blob and "早上的太陽比較高" not in blob


def test_pm8_seasons_ships_fields_only():
    """季節包只交欄位與驗證：沒有任何迷思對應；pack_revision 不變。"""
    pack = load_packs("content/packs")["jh-science-seasons"]
    assert pack_revision(pack) == SEASONS_REVISION
    assert all(a.diagnoses == [] for _, a in pack.activities())
    raw = json.loads(open("content/packs/jh-science-seasons.json", encoding="utf-8").read())
    assert "diagnoses" not in json.dumps(raw) and "misconception_id" not in json.dumps(raw)


def test_pm8_inline_choice_mapping_removed(tmp_path):
    """舊的 predict_choices[].misconception_id（沒有審核欄位）不再接受，一律改用 diagnoses。"""
    d = v2()
    act(d)["predict_choices"][2]["misconception_id"] = "m2"
    assert "predict_choices[2].misconception_id" in load_err(tmp_path, d)


def _put(*diags):
    def f(d):
        act(d)["diagnoses"] = list(diags)
    return f


@pytest.mark.parametrize("mutate, where", [
    (_put(diag(choice="far")), ["diagnoses[0].choice_id", "far"]),
    (_put(diag(choice="inside")), ["diagnoses[0].choice_id", "answer"]),
    (_put(diag(mis="m9")), ["diagnoses[0].misconception_id", "m9"]),
    (_put(diag(reviewer=None)), ["diagnoses[0].reviewer"]),
    (_put(diag(approval="maybe")), ["diagnoses[0].approval"]),
    (_put(diag(), diag()), ["diagnoses[1]", "duplicate"]),
    (_put(diag(apprentice_lines=["答案是晨線內啦"])), ["diagnoses[0].apprentice_lines[0]", "晨線內"]),
    (_put(diag(counterexamples=["其實是晨線內"])), ["diagnoses[0].counterexamples[0]", "晨線內"]),
    (_put(diag(apprentice_lines=["長" * 41])), ["diagnoses[0].apprentice_lines[0]"]),
    (_put(diag(apprentice_lines=["你好 {name}"])), ["diagnoses[0].apprentice_lines[0]"]),
    (_put(diag(observation="")), ["diagnoses[0].observation"]),
    (_put(diag(source="")), ["diagnoses[0].source"]),
    (_put(diag(approval="pending", reviewer=None, mis="m9")), ["diagnoses[0].misconception_id"]),   # 先驗證全部
])
def test_pm8_validation(tmp_path, mutate, where):
    d = v2()
    mutate(d)
    msg = load_err(tmp_path, d)
    assert PACK_NAME in msg
    for frag in where:
        assert frag in msg, msg
