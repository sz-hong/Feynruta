"""W5 G10：再登島（AC-JNY-07；SPEC-JOURNEY §3；w4-rulings W5-3、W5-4、W5-12）。

選了卡（chosen）再登島：以新島的教材、鎖區與占用重新檢查；原活動可行 → 目標就是它；不可行 → 同目標的
村民（swapped）；再沒有 → 自由探索（無目標）。landing_goal 放 EXP_STATE.private，同趟凍結。
開門、XP、隊友記憶不由這裡改（AC-JNY-07）；事件與指標不因旗標改變（AC-EAI-11、AC-EAI-13）。
"""
from __future__ import annotations

import copy
import json

import pytest

from backend.game.expedition import port
from backend.tests.test_lab_kit import EV_OK, Box
from backend.tests.test_lab_port_card import BAMBOO, SA, FakeHistory, _box, _leave, _ready_apprentice
from shared.protocol import ErrorCode, ProtocolError


def _chosen_save(nexts, users=("amy", "ben"), prep=None):
    b = _box(nexts, users)
    if prep:
        prep(b)
    save = _leave(b, "amy")
    eai = save["eai_v1"]
    assert port.apply_choice(eai, eai["port"]["card"]["card_id"], "accept")
    return save


def _land(save, users=("ben",), opened=("z0-boss", "z1-boss"), mutate=None, flag=True):
    b = Box(users)
    b.g.flags[port.PORT_FLAG] = flag
    b.g.opened = set(opened)
    if mutate:
        mutate(b.g)
    b.g.learning_ctx["amy"] = {"history_view": FakeHistory({}), "due_points": set()}
    b.clear_sent()
    b.add("amy", copy.deepcopy(save))
    return b


def _state_private(b, user):
    return b.got(user, "EXP_STATE")[-1]["payload"].get("private") or {}


def test_ac_jny_07_chosen_card_becomes_the_landing_goal_on_the_original_activity():
    save = _chosen_save({SA: ("next.try_yourself", "p2")})
    b = _land(save)
    goal = _state_private(b, "amy")["landing_goal"]
    assert goal["encounter_id"] == "z2-villager-1" and goal["zone"] == 2 and goal["from_card"] is True
    assert (goal["kind"], goal["template_id"]) == ("try_yourself", "next.try_yourself")
    assert goal["goal_id"].startswith("lg_") and goal["text"]
    assert b.p("amy").eai["port"]["card"]["state"] == "landed"
    blob = json.dumps([m for u, m in b.sent if u != "amy"], ensure_ascii=False)
    assert goal["goal_id"] not in blob and "landing_goal" not in blob


def test_ac_jny_07_removed_npc_swaps_to_same_goal_villager_or_free_explore():
    """原 NPC 已移除：同重點的村民可行 → swapped；同重點沒有別的任務 → 自由探索（不假裝有新內容）。"""
    b = _land(_chosen_save({"seasons-cause": ("next.supported", "p2")}))
    goal = _state_private(b, "amy")["landing_goal"]
    assert goal["encounter_id"] == "z0-villager-1" and b.p("amy").eai["port"]["card"]["state"] == "swapped"

    def drop(g):
        g.world.encounters.pop("z2-villager-1")
        g.world.activities.pop("z2-villager-1")
    b2 = _land(_chosen_save({SA: ("next.try_yourself", "p2")}), mutate=drop)
    assert _state_private(b2, "amy")["landing_goal"]["state"] == "free"                 # W5-17
    assert b2.p("amy").eai["port"]["card"]["state"] == "free"


def test_ac_jny_07_target_zone_not_open_means_free_explore():
    b = _land(_chosen_save({SA: ("next.try_yourself", "p2")}), opened=("z0-boss",))   # 第 3 區未開
    assert _state_private(b, "amy")["landing_goal"]["encounter_id"] is None              # W5-17：free
    assert b.p("amy").eai["port"]["card"]["state"] == "free"


def test_ac_jny_07_offered_or_declined_card_gives_no_landing_goal():
    save = _leave(_box({SA: ("next.try_yourself", "p2")}), "amy")            # offered（沒選）
    assert "landing_goal" not in _state_private(_land(save), "amy")
    eai = save["eai_v1"]
    port.apply_choice(eai, eai["port"]["card"]["card_id"], "decline")
    assert "landing_goal" not in _state_private(_land(save), "amy")


def test_ac_jny_07_flag_off_on_landing_gives_no_goal():
    b = _land(_chosen_save({SA: ("next.try_yourself", "p2")}), flag=False)
    assert "landing_goal" not in _state_private(b, "amy")
    assert b.p("amy").eai["port"]["card"]["state"] == "chosen"


def test_w5_3_landing_goal_is_frozen_for_the_visit_across_reconnect():
    """W5-3：同趟凍結；斷線重連（on_reconnect、add_player 對在場者）只重送，不重算。"""
    b = _land(_chosen_save({SA: ("next.try_yourself", "p2")}))
    g1 = _state_private(b, "amy")["landing_goal"]
    b.g.opened = {"z0-boss"}                             # 之後島況改變也不重算
    b.deliver(b.g.on_disconnect("amy"))
    b.deliver(b.g.on_reconnect("amy"))
    b.clear_sent()
    b.deliver(b.g.add_player("amy"))
    assert _state_private(b, "amy")["landing_goal"] == g1


def _solo_run(flag, nexts=None, ctx_full=False):
    b = _box({SA: ("next.try_yourself", "p2")} if nexts is None else nexts, flag=flag)
    if ctx_full:
        for u in ("amy", "ben"):
            b.g.learning_ctx[u] = {}                     # 全量 build_analysis
    b.near("amy")
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="outside", level=2)
    b.noon("amy")
    b.lab("amy", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    return b


def test_ac_jny_07_doors_xp_and_teammate_memory_unchanged_by_port_cards():
    """AC-JNY-07：開門、隊友記憶及 XP 不變——旗標開／關跑同一劇本，存檔除 eai_v1.port 外逐鍵相同。"""
    def run(flag):
        b = _solo_run(flag)
        save = copy.deepcopy(_leave(b, "amy"))
        save.get("eai_v1", {}).pop("port", None)
        return b, save
    on, s_on = run(True)
    off, s_off = run(False)
    assert s_on == s_off
    assert on.g.opened == off.g.opened and on.g.xp_items == off.g.xp_items
    assert on.g._reports == off.g._reports


def test_ac_eai_11_13_events_and_metrics_do_not_change_with_port_cards():
    """AC-EAI-11／13：回港卡與再登島不寫事件、不改指標；卡就是 §3.5 的下一步（AC-EAI-13f）。"""
    def run(flag):
        b = _solo_run(flag, ctx_full=True)
        a = b.g.analysis_for(b.p("amy"))
        verbs = [e["verb"] for e in b.p("amy").events_mem]
        return a, verbs, _leave(b, "amy")
    a_on, v_on, save_on = run(True)
    a_off, v_off, _ = run(False)
    assert a_on == a_off and v_on == v_off
    card = save_on["eai_v1"]["port"]["card"]
    nxt = next((c["next"] for c in a_on["concepts"] if c["concept_id"] == SA), None)
    if nxt and nxt["template_id"] != "next.transfer":
        assert (card["template_id"], card["target"]["point_id"]) == (nxt["template_id"], nxt["point_id"])
    assert save_on["eai_v1"]["port"]["last_context"]


# ---------------------------------------------------------------------- W5-4 檢查學徒（再登島後）

def _teach_landed():
    save = _chosen_save({}, prep=lambda b: _ready_apprentice(b, "amy"))
    assert save["eai_v1"]["port"]["card"]["kind"] == "teach_check"
    b = _land(save)
    b.g.session_id = b.g.session_id or 7
    return b


def test_w5_4_teach_check_landing_goal_and_start_shows_unseen_scene_once():
    b = _teach_landed()
    goal = _state_private(b, "amy")["landing_goal"]
    assert (goal["kind"], goal["encounter_id"], goal["zone"]) == ("teach_check", None, 2)
    before = len([e for e in b.p("amy").event_buf if e.get("verb") == "answer_seen"])
    reply, outs = b.g.port_teach_check("amy")
    view = reply["teach_check"]
    assert outs == [] and view["scene"]["variant_id"] == BAMBOO and view["speaker"] == "apprentice"
    seen_events = [e for e in b.p("amy").event_buf if e.get("verb") == "answer_seen"]
    assert len(seen_events) == before + 1 and seen_events[-1]["answer_kind"] == "apprentice_demo"
    assert BAMBOO in b.p("amy").eai["port"]["seen_variants"]
    again, _ = b.g.port_teach_check("amy")                   # 重送同一畫面，不再寫事件
    assert again["teach_check"] == view
    assert len([e for e in b.p("amy").event_buf if e.get("verb") == "answer_seen"]) == before + 1


def test_w5_4_teach_check_actions_change_condition_and_errors_are_wrong_step():
    b = _teach_landed()
    lights = b.p("amy").lights
    b.g.port_teach_check("amy")
    st0 = copy.deepcopy(b.p("amy").teach_check["state"])
    r, _ = b.g.port_teach_check("amy", "change_condition")
    assert r["teach_check"]["scene"]["variant_id"] == "sa-p2-two-poles"
    assert "sa-p2-two-poles" in b.p("amy").eai["port"]["seen_variants"]
    assert st0 != b.p("amy").teach_check["state"]
    with pytest.raises(ProtocolError) as ei:
        b.g.port_teach_check("amy", "missing_evidence", choice_id="not-a-card")
    assert ei.value.code == ErrorCode.WRONG_STEP
    r, _ = b.g.port_teach_check("amy", "finish")
    assert r["teach_check"]["done"] is True
    with pytest.raises(ProtocolError) as ei:
        b.g.port_teach_check("amy", "finish")
    assert ei.value.code == ErrorCode.WRONG_STEP
    assert b.p("amy").lights == lights                          # 不加分、不加掌握
    with pytest.raises(ProtocolError) as ei:
        b.g.port_teach_check("ben")                             # 沒有這個目標的人
    assert ei.value.code == ErrorCode.WRONG_STEP


def test_w5_4_teach_check_state_is_private_and_not_in_exp_state():
    b = _teach_landed()
    b.g.port_teach_check("amy")
    b.clear_sent()
    b.deliver([b.g._state_msg(b.p("amy"))] if hasattr(b.g, "_state_msg") else [])
    blob = json.dumps([m for _, m in b.sent], ensure_ascii=False)
    assert BAMBOO not in blob and '"scene"' not in blob and '"claim"' not in blob


# ---------------------------------------------------------------------- W5-17 landing_goal.state

def test_w5_17_landing_goal_state_landed_swapped_free_and_frozen():
    """W5-17：landing_goal.state ∈ landed／swapped／free，取自再登島的重新檢查；同趟凍結。
    free 仍送目標（encounter、zone 為 null，短範本句），重新載入後也能顯示自由探索。沒有已接受的卡 → 沒有目標。"""
    landed = _state_private(_land(_chosen_save({SA: ("next.try_yourself", "p2")})), "amy")["landing_goal"]
    assert landed["state"] == "landed" and landed["encounter_id"] == "z2-villager-1"
    swapped = _state_private(_land(_chosen_save({"seasons-cause": ("next.supported", "p2")})), "amy")["landing_goal"]
    assert swapped["state"] == "swapped" and swapped["encounter_id"] == "z0-villager-1"
    b = _land(_chosen_save({SA: ("next.try_yourself", "p2")}), opened=("z0-boss",))
    free = _state_private(b, "amy")["landing_goal"]
    assert (free["state"], free["encounter_id"], free["zone"], free["from_card"]) == ("free", None, None, True)
    assert free["template_id"] == "port.free" and free["text"] and free["goal_id"].startswith("lg_")
    b.g.opened = {"z0-boss", "z1-boss"}                      # 島況改變也不重算
    b.deliver(b.g.on_disconnect("amy"))
    b.deliver(b.g.on_reconnect("amy"))
    b.clear_sent()
    b.deliver(b.g.add_player("amy"))
    assert _state_private(b, "amy")["landing_goal"] == free
    save = _leave(_box({SA: ("next.try_yourself", "p2")}), "amy")            # 沒接受
    assert "landing_goal" not in _state_private(_land(save), "amy")


def test_w5_17_teach_check_goal_is_landed_with_null_encounter():
    goal = _state_private(_teach_landed(), "amy")["landing_goal"]
    assert (goal["state"], goal["kind"], goal["encounter_id"]) == ("landed", "teach_check", None)
