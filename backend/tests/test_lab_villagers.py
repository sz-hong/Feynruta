"""G06 村民與世界（W4；SPEC-EXP-AI §3.2、§4.2、SPEC-WORLD；w4-lab.md §1、w4-rulings G-1、G-2、G-6、G-10、PM-1）。

主題包的 `villagers`／`travels` 由 G02 平行開發；這裡用本地夾具（深拷貝季節包，加一個同重點、同模型的
第二情境活動，再掛上 G02 備忘 §4.1／§4.2 形狀的表）。G02 落地後改接真的資料，測試不變。"""
from __future__ import annotations

from types import SimpleNamespace

from backend.game.expedition import villagers as V
from backend.tests.test_lab_kit import PACK, Box
from shared.protocol import ExpAnswerPayload

BASE, ALT = "sa-p2-flagpole", "sa-p2-mast"
NPC = "builder"


def _pack(context_ids=("flagpole-box", "mast-deck"), travels=()):
    """季節包深拷貝 + 第二情境 sa-p2-mast（context mast-deck、effect builder-sail）+ villagers 表。"""
    p = PACK.model_copy(deep=True)
    concept = next(c for c, a in p.activities() if a.item_id == BASE)
    base = next(a for a in concept.activities if a.item_id == BASE)
    rub = p.rubric(base.rubric_id).model_copy(update={"rubric_id": "shadow_mast_v1", "item_id": ALT})
    p.rubrics.append(rub)
    alt = base.model_copy(update={"item_id": ALT, "context_id": "mast-deck", "effect_id": "builder-sail",
                                  "rubric_id": "shadow_mast_v1"})
    concept.activities.append(alt)
    vil = SimpleNamespace(npc_id=NPC, name="建築師", concept_id=concept.concept_id, point_id=base.point_id,
                          context_ids=list(context_ids),
                          memory_lines=[SimpleNamespace(template_id="recall_self", requires="self_done",
                                                        text="上次你幫我量過影子。"),
                                        SimpleNamespace(template_id="recall_village", requires="village_demo",
                                                        text="村子已經有示範了，你也來試試？")])
    object.__setattr__(p, "villagers", [vil])
    object.__setattr__(p, "travels", list(travels))
    return p


def _box(pack, users=("amy",), seed=0, session_id=7):
    return Box(users, seed=seed, session_id=session_id, pack=pack)


def _lab_item(b, user):
    return b.g.labs[b.lab_id(user)].item_id


def _next_island(b, user, seed, users=("zed",), pack=None):
    st = b.p(user).save()
    d = _box(pack or b.g.pack, users, seed=seed)
    d.add(user, st)
    return d


def _text_ok(b, user):
    b.near(user)
    b.interact(user, None)
    cur = b.p(user).current
    reply, outs = b.g.handle(user, "EXP_ANSWER", ExpAnswerPayload(encounter_id=b.enc_id,
                                                                    answer=cur["key"]["answer_card"]["content"],
                                                                    level=2))
    b.deliver(outs)
    return reply


# ---------------------------------------------------------------- choose_context（純函式）


def _acts(pack):
    return {a.item_id: a for _, a in pack.activities()}


def test_ac_eai_05_choose_context_filters_excludes_last_and_is_reproducible():
    """AC-EAI-05、EAI §3.2：篩選後 ≥ 2 個候選時排除上次；同輸入同結果（固定順序 + 種子 + 歷程）；
    只有一個可重用；零個回原題。"""
    pack = _pack()
    acts = _acts(pack)
    cands = [acts[BASE], acts[ALT]]
    kw = dict(base=acts[BASE], unlocked_zone=5, seed=11, user="amy")
    assert V.choose_context(cands, last_context="flagpole-box", history_len=1, **kw).item_id == ALT
    assert V.choose_context(cands, last_context="mast-deck", history_len=2, **kw).item_id == BASE
    first = V.choose_context(cands, last_context=None, history_len=0, **kw)
    assert all(V.choose_context(cands, last_context=None, history_len=0, **kw) is first for _ in range(5))
    assert V.choose_context([acts[BASE]], last_context="flagpole-box", history_len=3, **kw).item_id == BASE
    assert V.choose_context([], last_context=None, history_len=0, **kw).item_id == BASE


def test_ac_eai_05_choose_context_drops_incompatible_or_locked_candidates():
    """EAI §3.2 篩選順序：概念、重點、模型／版本、已解鎖區域；全被篩掉 → 回原題。"""
    pack = _pack()
    acts = _acts(pack)
    other_model = SimpleNamespace(item_id="x", context_id="x", point_id=acts[BASE].point_id, model="harbor_cards",
                                  model_version=1)
    other_point = SimpleNamespace(item_id="y", context_id="y", point_id="p9", model="solar_shadow", model_version=1)
    locked = acts[ALT]
    out = V.choose_context([other_model, other_point, locked], base=acts[BASE], unlocked_zone=0, seed=1, user="amy",
                           last_context=None, history_len=0, zone_of={ALT: 2})
    assert out.item_id == BASE


def test_ac_eai_05_candidates_follow_the_villager_table_order_and_skip_unknown_ids():
    """G02 介面（context_candidates 尚未落地時的本地版）：依 context_ids 順序；包內沒有的 context 略過。"""
    pack = _pack(context_ids=("mast-deck", "nope", "flagpole-box"))
    vil = V.villager_of_item(pack, BASE)
    assert vil.npc_id == NPC
    assert [a.item_id for a in V.candidates(pack, vil)] == [ALT, BASE]
    assert V.villager_of_item(PACK, BASE) is None                     # 沒有 villagers 表：P0 行為


# ---------------------------------------------------------------- 遊戲接線（G-1、G-2）


def test_ac_eai_05_second_context_chosen_at_first_interaction_frozen_and_alternates_across_islands():
    """AC-EAI-05、G-2：第一次互動時選情境並凍結（同島離開再進仍是同一個）；下一座島排除上次，兩趟不連用。"""
    pack = _pack()
    b = _box(pack)
    b.interact("amy", "solo_lab")
    first = _lab_item(b, "amy")
    b.leave("amy")
    b.interact("amy", "solo_lab")
    assert _lab_item(b, "amy") == first
    d = _next_island(b, "amy", seed=5)
    d.interact("amy", "solo_lab")
    second = _lab_item(d, "amy")
    assert {first, second} == {BASE, ALT}
    e = _next_island(d, "amy", seed=9)
    e.interact("amy", "solo_lab")
    assert _lab_item(e, "amy") == first


def test_ac_eai_05_single_candidate_is_reused_and_no_table_keeps_the_original():
    """AC-EAI-05：只有一個情境可重用；沒有 villagers 表（P0 包）時永遠是世界掛的原題。"""
    pack = _pack(context_ids=("mast-deck",))
    b = _box(pack)
    b.interact("amy", "solo_lab")
    assert _lab_item(b, "amy") == ALT
    d = _next_island(b, "amy", seed=5)
    d.interact("amy", "solo_lab")
    assert _lab_item(d, "amy") == ALT
    c = Box(("amy",))
    c.interact("amy", "solo_lab")
    assert _lab_item(c, "amy") == BASE


def test_ac_eai_05_choice_is_reproducible_for_the_same_seed_and_history():
    """EAI §3.2：固定候選順序、種子與歷程 → 選擇可重現（兩個獨立的遊戲得到同一個）。"""
    pack = _pack()
    got = []
    for _ in range(2):
        b = _box(pack, seed=3)
        b.interact("amy", "solo_lab")
        got.append(_lab_item(b, "amy"))
    assert got[0] == got[1]


def test_g1_group_uses_the_openers_choice_excluding_the_openers_last_context():
    """w4-rulings G-1、EAI §3.2「多人用同一個公共情境」：開組者的上次被排除；組員一起用這個情境。"""
    pack = _pack()
    b = _box(pack, ("amy", "ben"))
    b.p("amy").eai.setdefault("npc", {}).setdefault(pack.pack_id, {})[NPC] = {"contexts": ["mast-deck"]}
    b.p("ben").eai.setdefault("npc", {}).setdefault(pack.pack_id, {})[NPC] = {"contexts": ["flagpole-box"]}
    b.interact("amy", "group_lab")
    lab_id = b.lab_id("amy")
    b.lab("ben", "join", lab_id=lab_id)
    assert b.g.labs[lab_id].item_id == BASE
    assert b.p("ben").eai["ctx"][b.g._pkey()][b.enc_id] == BASE         # 組員也凍結在公共情境


def test_g2_text_route_uses_the_frozen_context_and_the_save_carries_it():
    """G-2：文字入口同樣走選好的情境；凍結隨存檔（eai_v1.ctx）。"""
    pack = _pack(context_ids=("mast-deck",))
    b = _box(pack)
    _text_ok(b, "amy")
    assert b.g._rec_ro(b.p("amy"), b.g._pkey(), ALT)["stage"] == "done"
    st = b.p("amy").save()
    assert st["eai_v1"]["ctx"][b.g._pkey()][b.enc_id] == ALT


def test_world_1_stale_frozen_context_from_an_older_pack_revision_is_dropped():
    """SPEC-WORLD §1：教材修訂後重驗引用——存檔凍結的情境不在包內就丟棄，重新選擇。"""
    pack = _pack()
    b = _box(pack)
    b.p("amy").eai["ctx"] = {b.g._pkey(): {b.enc_id: "gone-item"}}
    b.interact("amy", "solo_lab")
    assert _lab_item(b, "amy") in (BASE, ALT)


# ---------------------------------------------------------------- G-6 talk_bonus


def test_g6_talk_bonus_is_keyed_by_npc_id_and_old_encounter_keys_are_converted_on_join():
    """w4-rulings G-6：新鍵為 npc_id；讀舊存檔以遭遇→npc_id 對照轉換，沒有對照的舊鍵保留原樣。"""
    pack = _pack()
    b = _box(pack, ("zed",))
    st = Box(("amy",)).p("amy").save()
    st["talk_bonus"] = [b.enc_id, "z0-villager-9"]
    b.add("amy", st)
    assert b.p("amy").talk_bonus == {NPC, "z0-villager-9"}
    assert V.bonus_key(b.g, b.enc_id) == NPC
    plain = next(e for e, x in b.g.world.encounters.items() if x.kind == "villager" and e not in b.g.world.activities)
    assert V.bonus_key(b.g, plain) == plain


# ---------------------------------------------------------------- 記憶（AC-EAI-04、AC-EXT-06a）


def _npc_line(reply):
    return (reply or {}).get("npc")


def test_ac_eai_04_private_memory_cites_only_own_completion_and_village_demo_otherwise():
    """AC-EAI-04、EAI §3.2：甲完成後換島 → 私人回憶（recall_self，只給本人）；乙沒完成但本島已有示範 →
    只能說「村子已經有示範」；新島沒有示範、也沒完成的人 → 沒有回憶句。"""
    pack = _pack(context_ids=("flagpole-box",))
    b = _box(pack, ("amy", "ben"))
    _text_ok(b, "amy")
    if b.p("amy").current:
        b.leave("amy")
    b.g.effects.append(pack.activity(BASE).effect_id)                     # 本島已有示範（場景成果）
    r = b.interact("ben", "solo_lab")
    assert _npc_line(r)["template_id"] == "recall_village"
    d = _next_island(b, "amy", seed=5)
    r = d.interact("amy", "solo_lab")
    line = _npc_line(r)
    assert line["template_id"] == "recall_self" and line["npc_id"] == NPC
    assert not any(m.get("payload", {}).get("npc") for u, m in d.sent if u != "amy")
    assert _npc_line(d.interact("zed", "solo_lab")) is None


def test_ac_eai_04_fresh_run_clears_own_memory():
    """AC-EAI-04：開新局（fresh：Hub 清本人該包存檔，這裡以空存檔登島）→ 沒有私人回憶。"""
    pack = _pack(context_ids=("flagpole-box",))
    b = _box(pack)
    _text_ok(b, "amy")
    d = _box(pack, ("zed",), seed=5)
    d.add("amy", None)
    assert _npc_line(d.interact("amy", "solo_lab")) is None


def test_ac_ext_06a_same_npc_id_in_another_pack_does_not_inherit_memory():
    """AC-EXT-06a、SPEC-WORLD §1：記憶依 pack_id 分區；別的包裡同名（同 npc_id）的角色不繼承。"""
    pack = _pack(context_ids=("flagpole-box",))
    b = _box(pack)
    b.p("amy").eai["npc"] = {"other-pack": {NPC: {"facts": [BASE], "contexts": ["flagpole-box"]}}}
    assert _npc_line(b.interact("amy", "solo_lab")) is None


def test_ac_ext_06a_memory_survives_island_change_and_is_bounded():
    """SPEC-WORLD §1「本人同包」：換島時本島已完成的事實併入 eai_v1.npc；每村民 facts ≤ 32、contexts ≤ 8。"""
    pack = _pack(context_ids=("flagpole-box",))
    b = _box(pack)
    _text_ok(b, "amy")
    d = _next_island(b, "amy", seed=5)
    mem = d.p("amy").eai["npc"][pack.pack_id][NPC]
    assert BASE in mem["facts"]
    eai = {"npc": {pack.pack_id: {NPC: {"facts": [f"f{i}" for i in range(40)], "contexts": [f"c{i}" for i in range(20)]}}}}
    V.remember(eai, pack.pack_id, NPC, fact="new", context="cnew")
    m = eai["npc"][pack.pack_id][NPC]
    assert len(m["facts"]) == 32 and m["facts"][-1] == "new"
    assert len(m["contexts"]) == 8 and m["contexts"][-1] == "cnew"


# ---------------------------------------------------------------- G-10 場景成果


def test_g10_side_context_effect_shares_the_once_per_island_set():
    """w4-rulings G-10、SYNC §1 effect_id：第二情境（支線）的 effect_id 與其他成果共用「每島一次」集合。"""
    pack = _pack(context_ids=("mast-deck",))
    b = _box(pack, ("amy", "ben"))
    for u in ("amy", "ben"):
        b.interact(u, "solo_lab")
        b.lab(u, "predict", choice_id="inside", level=1)
        b.noon(u)
        b.leave(u)
    assert b.g.effects.count("builder-sail") == 1
    assert "builder-awning" not in b.g.effects


# ---------------------------------------------------------------- 跨包回憶（AC-EXT-06b，旗標 cross_pack_recall）


def _travel(story="shipwright-journey"):
    return SimpleNamespace(story_id=story, npc_id=NPC, partner_pack_id="harbor-history", partner_npc_id="shipwright",
                           achievement_ids=["harbor-sail"], min_partner_revision=None,
                           recall_line=SimpleNamespace(template_id="recall_travel", text="你在港口幫我量過帆影吧？"))


def test_ac_ext_06b_cross_pack_recall_needs_flag_mutual_link_and_a_valid_source():
    """AC-EXT-06b、PM-1：旗標關（預設）→ 不讀；開啟後只有雙方相容（Hub 依 active_travels 提供）且本人來源仍有效
    才有一句 recall_travel；無映射、來源已清除 → 初見。目的包獎勵與燈火不變。"""
    pack = _pack(context_ids=("flagpole-box",), travels=[_travel()])
    b = _box(pack, ("amy", "ben", "cal"))
    assert b.g.flags["cross_pack_recall"] is False
    b.g.learning_ctx["amy"] = {"travel_sources": {"shipwright-journey": ["harbor-sail"]}}
    assert _npc_line(b.interact("amy", "solo_lab")) is None              # 旗標關
    b.leave("amy")
    b.g.flags["cross_pack_recall"] = True
    lights = b.p("amy").lights
    r = b.interact("amy", "solo_lab")
    assert _npc_line(r)["template_id"] == "recall_travel"
    assert b.p("amy").lights == lights
    b.g.learning_ctx["ben"] = {"travel_sources": {}}                        # 來源已清除（fresh）或單方映射
    assert _npc_line(b.interact("ben", "solo_lab")) is None
    b.g.learning_ctx["cal"] = {"travel_sources": {"shipwright-journey": ["other-achievement"]}}
    assert _npc_line(b.interact("cal", "solo_lab")) is None


def test_ac_ext_06b_no_travel_declared_means_first_meeting():
    """AC-EXT-06b：目的包沒有宣告 travels → 即使來源有紀錄也是初見。"""
    pack = _pack(context_ids=("flagpole-box",))
    b = _box(pack)
    b.g.flags["cross_pack_recall"] = True
    b.g.learning_ctx["amy"] = {"travel_sources": {"shipwright-journey": ["harbor-sail"]}}
    assert _npc_line(b.interact("amy", "solo_lab")) is None
