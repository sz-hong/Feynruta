"""村民情境資料與跨包映射（specs/expedition-ai.md §3.2、specs/world-progression.md §2、AC-EAI-05、AC-EXT-06a/06b 資料面；
docs/plans/w4-content.md §4；docs/plans/w4-lab.md §1.5；w4-rulings §1.3 G-3、G-6、PM-1）。"""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

from backend.packs.loader import PackError, load_packs, pack_revision
from backend.packs.schema import ContextSpec, Npc, Pack, StoryLink
from backend.packs.travels import active_travels
from backend.tests.test_content_pack_v2 import PACK_NAME, _split, act, load_err, rubric, v2, variant, write

SEASONS_REVISION = "9b1178fdc914ad61c65645a3599f3d4ecb417a0fc89699ffc290a5bd6a7c5047"
SA = "solar-altitude"


def with_mast(d: dict) -> dict:
    """在 solar-altitude/p2 加第二情境「桅杆」：同模型、同重點、同村民 builder，另有判準與變式。"""
    a = copy.deepcopy(act(d))
    a.update(item_id="sa-p2-mast", context_id="mast-box", prompt="船要在正午把貨箱放進桅杆的影子裡。正午時影子尖端在哪？",
             variant_ids=["sa-p2-mast-v"], rubric_id="shadow_mast_v1", effect_id="builder-sail")
    a["evidence"] = {**a["evidence"], "item_id": "sa-p2-mast-ev", "prompt": "挑兩次公平的觀察，排出原因和結果。"}
    d["concepts"][2]["activities"].append(a)
    r = copy.deepcopy(rubric(d))
    r.update(rubric_id="shadow_mast_v1", item_id="sa-p2-mast")
    r["evidence"]["item_id"] = "sa-p2-mast-ev"
    r["variants"] = {"sa-p2-mast-v": {"answer": ["mv_a"], "correction": "同一根桅杆，影子短表示太陽高。", "source": "課本 第 2 章"}}
    d["rubrics"].append(r)
    d["variants"].append({"variant_id": "sa-p2-mast-v", "concept_id": SA, "point_id": "p2", "variant_kind": ["reverse"],
                          "prompt": "同一根桅杆兩次的影子一長一短，哪次太陽比較高？",
                          "choices": [{"choice_id": "mv_a", "text": "短的那次"}, {"choice_id": "mv_b", "text": "長的那次"}],
                          "source": "課本 第 2 章"})
    d["villagers"] = [{"npc_id": "builder", "name": "建築師", "look": "builder-hat", "concept_id": SA, "point_id": "p2",
                       "context_ids": ["flagpole-box", "mast-box"],
                       "memory_lines": [
                           {"template_id": "recall_self", "requires": "self_done", "text": "上次你幫我放好箱子，船上也想請教你。"},
                           {"template_id": "recall_village", "requires": "village_demo", "text": "村子已經有示範了，你也來試試？"}]}]
    d["travels"] = [{"story_id": "builder-journey", "npc_id": "builder", "partner_pack_id": "harbor-history",
                     "partner_npc_id": "archivist", "achievement_ids": ["builder-awning"],
                     "partner_achievement_ids": ["archivist-plaque"],
                     "recall_line": {"template_id": "recall_travel", "text": "聽說你在港口翻過史料？"}}]
    return d


def load(d) -> Pack:
    return Pack.model_validate(d)


# ---------------------------------------------------------------------- 回歸：沒有新表時不變

def test_no_tables_revision_unchanged_and_npcs_from_activities():
    """新包層欄位空值不序列化（pack_revision 不變）；沒有 villagers 表時 npcs 由活動的 npc_id 得出。"""
    pack = load_packs("content/packs")["jh-science-seasons"]
    assert pack_revision(pack) == SEASONS_REVISION
    dump = json.dumps(pack.model_dump(mode="json"))
    assert "villagers" not in dump and "travels" not in dump
    assert pack.npcs == {"builder": Npc(npc_id="builder", names=(), look=None, line_templates=(), recall=())}
    assert pack.story_links == []
    (spec,) = pack.contexts(SA, "p2")
    assert spec == ContextSpec(context_id="flagpole-box", item_id="sa-p2-flagpole", model="solar_shadow", model_version=1,
                               zone_min=None, npc_id="builder", parameters=pack.activity("sa-p2-flagpole").parameters,
                               prompt=pack.activity("sa-p2-flagpole").prompt, effect_id="builder-awning")
    assert pack.contexts(SA, "p1") == [] and pack.contexts("nope", "p2") == []


def test_g3_without_table_npc_id_still_unique(tmp_path):
    """G-3：沒有 villagers 表時，活動 npc_id 維持包內唯一。"""
    d = with_mast(v2())
    del d["villagers"], d["travels"]
    msg = load_err(tmp_path, d)
    assert "concepts[2].activities[1].npc_id" in msg and "builder" in msg


# ---------------------------------------------------------------------- 村民表（§4.1、G-3）

def test_villager_contexts_and_npcs():
    """G-3：有表時同一村民可有多個情境；contexts() 依村民 context_ids 的順序；npcs 帶外觀與回憶句。"""
    pack = load(with_mast(v2()))
    assert [c.context_id for c in pack.contexts(SA, "p2")] == ["flagpole-box", "mast-box"]
    assert [c.item_id for c in pack.contexts(SA, "p2")] == ["sa-p2-flagpole", "sa-p2-mast"]
    npc = pack.npcs["builder"]
    assert (npc.names, npc.look) == (("建築師",), "builder-hat")
    assert [(r.template_id, r.requires) for r in npc.recall] == [("recall_self", "self_done"),
                                                                  ("recall_village", "village_demo")]
    assert npc.line_templates == ("recall_self", "recall_village")
    assert pack.story_links == [StoryLink(story_id="builder-journey", npc_id="builder", partner_pack_id="harbor-history",
                                          partner_npc_id="archivist", approved_outcome_ids=("builder-awning",),
                                          partner_outcome_ids=("archivist-plaque",), recall_template_id="recall_travel", recall_text="聽說你在港口翻過史料？")]


def _v(d): return d["villagers"][0]
def _t(d): return d["travels"][0]


def _vil_unknown_point(d): _v(d)["point_id"] = "p9"
def _vil_unknown_context(d): _v(d)["context_ids"][1] = "ghost-box"
def _vil_dup_context(d): _v(d)["context_ids"] = ["flagpole-box", "flagpole-box"]
def _vil_empty_contexts(d): _v(d)["context_ids"] = []
def _vil_other_point_context(d): d["concepts"][2]["activities"][1]["point_id"] = "p3"; d["variants"][-1]["point_id"] = "p3"
def _vil_dup_npc(d): d["villagers"].append(copy.deepcopy(_v(d)))
def _vil_activity_npc_mismatch(d): d["concepts"][2]["activities"][1]["npc_id"] = "sailor"
def _vil_context_not_listed(d): _v(d)["context_ids"] = ["flagpole-box"]
def _vil_line_answer(d): _v(d)["memory_lines"][0]["text"] = "答案是晨線內喔。"
def _vil_line_long(d): _v(d)["memory_lines"][0]["text"] = "長" * 41
def _vil_line_requires(d): _v(d)["memory_lines"][0]["requires"] = "always"
def _vil_line_dup(d): _v(d)["memory_lines"][1]["template_id"] = "recall_self"
def _vil_v1(d): d["format_version"] = 1; d["rubrics"] = []; d["variants"] = []; [c.pop("activities", None) for c in d["concepts"]]; d.pop("travels")
def _trv_unknown_npc(d): _t(d)["npc_id"] = "ghost"
def _trv_unknown_outcome(d): _t(d)["achievement_ids"] = ["no-such-effect"]
def _trv_self_partner(d): _t(d)["partner_pack_id"] = "jh-science-seasons"
def _trv_dup_story(d): d["travels"].append(copy.deepcopy(_t(d)))
def _trv_line_answer(d): _t(d)["recall_line"]["text"] = "記得晨線內嗎？"
def _trv_bad_id(d): _t(d)["partner_pack_id"] = "../x"
def _trv_no_partner_outcome(d): _t(d)["partner_achievement_ids"] = []


@pytest.mark.parametrize("mutate, where", [
    (_vil_unknown_point, ["villagers[0].point_id", "p9"]),
    (_vil_unknown_context, ["villagers[0].context_ids[1]", "ghost-box"]),
    (_vil_dup_context, ["villagers[0].context_ids"]),
    (_vil_empty_contexts, ["villagers[0].context_ids"]),
    (_vil_other_point_context, ["villagers[0].context_ids[1]"]),
    (_vil_dup_npc, ["villagers[1].npc_id", "builder"]),
    (_vil_activity_npc_mismatch, ["concepts[2].activities[1].npc_id"]),
    (_vil_context_not_listed, ["concepts[2].activities[1]", "mast-box"]),
    (_vil_line_answer, ["villagers[0].memory_lines[0].text", "晨線內"]),
    (_vil_line_long, ["villagers[0].memory_lines[0].text"]),
    (_vil_line_requires, ["villagers[0].memory_lines[0].requires"]),
    (_vil_line_dup, ["villagers[0].memory_lines", "recall_self"]),
    (_vil_v1, ["format_version"]),
    (_trv_unknown_npc, ["travels[0].npc_id", "ghost"]),
    (_trv_unknown_outcome, ["travels[0].achievement_ids[0]", "no-such-effect"]),
    (_trv_self_partner, ["travels[0].partner_pack_id"]),
    (_trv_dup_story, ["travels[1].story_id"]),
    (_trv_line_answer, ["travels[0].recall_line.text", "晨線內"]),
    (_trv_bad_id, ["travels[0].partner_pack_id"]),
    (_trv_no_partner_outcome, ["travels[0].partner_achievement_ids"]),
], ids=lambda x: getattr(x, "__name__", "where"))
def test_eai_05_invalid_refs_rejected(tmp_path, mutate, where):
    """AC-EAI-05：無效的 npc／context／story 引用在載入時拒絕，訊息含欄位路徑。"""
    d = with_mast(v2())
    mutate(d)
    msg = load_err(tmp_path, d)
    assert PACK_NAME in msg
    for frag in where:
        assert frag in msg, msg


def test_split_characters_json_equivalent(tmp_path):
    """§2：分檔包的 characters.json 放 villagers／travels，與單檔等價；不得兩處宣告。"""
    d = with_mast(v2())
    (tmp_path / "single").mkdir()
    single = load_packs(str(write(tmp_path / "single", d)))["jh-science-seasons"]
    root = tmp_path / "split" / "seasons"
    _split({k: v for k, v in d.items() if k not in ("villagers", "travels")}, root)
    (root / "characters.json").write_text(json.dumps({"villagers": d["villagers"], "travels": d["travels"]},
                                                     ensure_ascii=False), encoding="utf-8")
    split = load_packs(str(tmp_path / "split"))["jh-science-seasons"]
    assert pack_revision(split) == pack_revision(single)
    (root / "characters.json").write_text(json.dumps({"villagers": d["villagers"], "quests": []}), encoding="utf-8")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path / "split"))
    assert "characters.json" in str(exc.value)


# ---------------------------------------------------------------------- 跨包（§4.2、G-6、PM-1）

def _harbor_side(story="builder-journey", partner_npc="builder", outcome="archivist-plaque") -> dict:
    d = json.loads(open("content/packs/dev/harbor-history.json", encoding="utf-8").read())
    d["villagers"] = [{"npc_id": "archivist", "name": "檔案員", "concept_id": "harbor-chronology", "point_id": "p1",
                       "context_ids": ["harbor-plaque-box"], "memory_lines": []}]
    d["travels"] = [{"story_id": story, "npc_id": "archivist", "partner_pack_id": "jh-science-seasons",
                     "partner_npc_id": partner_npc, "achievement_ids": [outcome],
                     "partner_achievement_ids": ["builder-awning"],
                     "recall_line": {"template_id": "recall_travel", "text": "你在自然島量過影子吧？"}}]
    return d


ON = SimpleNamespace(cross_pack_recall=True)


def test_ext_06b_flag_off_by_default():
    """PM-1：`cross_pack_recall` 預設關，雙方相容也不啟用。"""
    from backend.config import Settings
    packs = {"jh-science-seasons": load(with_mast(v2())), "harbor-history": load(_harbor_side())}
    assert active_travels(packs, Settings()) == {}
    assert active_travels(packs, SimpleNamespace()) == {}


def test_ext_06b_mutual_compatible():
    """AC-EXT-06b：雙方宣告同一 story_id、互指對方、對方成果 ID 仍存在 → 兩邊都啟用，只給一句回憶。"""
    packs = {"jh-science-seasons": load(with_mast(v2())), "harbor-history": load(_harbor_side())}
    got = active_travels(packs, ON)
    assert sorted(got) == [("harbor-history", "archivist"), ("jh-science-seasons", "builder")]
    link = got[("jh-science-seasons", "builder")]
    assert (link.story_id, link.partner_pack_id, link.partner_npc_id) == ("builder-journey", "harbor-history", "archivist")
    assert link.recall_text == "聽說你在港口翻過史料？"
    assert link.partner_outcome_ids == ("archivist-plaque",)


@pytest.mark.parametrize("case", ["no_mapping", "one_sided", "story_mismatch", "npc_mismatch", "outcome_gone",
                                  "partner_missing"])
def test_ext_06b_not_activated(case):
    """AC-EXT-06b：無映射、單方映射、故事或角色不一致、對方核可成果已不存在、對方包不在 → 不啟用、不報錯。"""
    seasons = with_mast(v2())
    harbor = _harbor_side()
    if case == "no_mapping":
        seasons.pop("travels"); harbor.pop("travels")
    elif case == "one_sided":
        harbor.pop("travels")
    elif case == "story_mismatch":
        harbor = _harbor_side(story="other-story")
    elif case == "npc_mismatch":
        harbor = _harbor_side(partner_npc="farmer")
    elif case == "outcome_gone":       # G-6：對方改版，我方記得的對方成果 ID 已不存在
        harbor = _harbor_side(outcome="archivist-stamp")
        harbor["concepts"][0]["activities"][0]["effect_id"] = "archivist-stamp"
    packs = {"jh-science-seasons": load(seasons)}
    if case != "partner_missing":
        packs["harbor-history"] = load(harbor)
    assert active_travels(packs, ON) == {}


# ---------------------------------------------------------------------- AC-EXT-01a：只換情境與核可參數

def test_ext_01a_reskin_same_formula():
    """AC-EXT-01a：旗桿與桅杆兩個情境同一模型、同一公式；判定與協定輸出鍵集合相同，只換外觀。"""
    from itertools import permutations

    from backend.packs.registry import default_registry
    pack = load(with_mast(v2()))
    flag, mast = (default_registry().build(pack, i) for i in ("sa-p2-flagpole", "sa-p2-mast"))
    assert type(flag) is type(mast)
    for ch in ("inside", "on", "outside"):
        assert flag.grade_predict(ch) == mast.grade_predict(ch)
    obs, cards = flag.activity.evidence.observation_ids, [c.card_id for c in flag.activity.evidence.cards]
    for o in permutations(obs, 2):
        for c in permutations(cards, 2):
            a, b = flag.grade_evidence([*o, *c]), mast.grade_evidence([*o, *c])
            assert (a.verdict, a.kind, a.template_id) == (b.verdict, b.kind, b.template_id)
    for phase, value in (("predict", None), ("operate", "a45"), ("revealed", "a60")):
        assert flag.view(phase, value) == mast.view(phase, value)
    for revealed in (False, True):
        fi, mi = flag.public_item(revealed), mast.public_item(revealed)
        assert set(fi) == set(mi) and fi["parameters"] == mi["parameters"]
    assert flag.control == mast.control
    assert flag.context_id != mast.context_id
