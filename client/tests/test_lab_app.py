"""擴充房實驗的 Python 層（client/app.py）：SPEC-UI §7.1「兩端的範圍」、錯誤訊息；SPEC-EXP-SYNC §1、§4、§5、§6。

Server 訊息一律用 shared.protocol.server_message 建立（類型在 SERVER_TYPES 內），Client 送出的 payload
一律再經 shared.protocol.client_message 驗證，fixture 不會和協定漂移。
"""
from __future__ import annotations

import json

import pytest

from shared.protocol import client_message, error, ErrorCode, parse_client_message, result, server_message

pytest.importorskip("PySide6")

WORLD = {"pack_id": "p", "title": "T", "zones": [], "encounters": [], "exp_ai": 1,
         "me": {"user": "alice", "x": 0, "z": 28, "heading": 0}}
CANARY = "CANARY-a7f3"


class FakeWs:
    def __init__(self):
        self.sent, self.fired = [], []

    def send(self, t, payload=None, cb=None):
        parse_client_message(client_message(t, payload or {}))     # 實際送出的內容，Server 也要接受
        self.sent.append((t, payload, cb))
        return len(self.sent)

    def fire(self, t, payload=None):
        self.fired.append((t, payload))
        return True

    def close(self):
        pass


@pytest.fixture
def win(qtbot):
    from client.app import MainWindow

    w = MainWindow(load_page=False)
    qtbot.addWidget(w)
    w.ws = FakeWs()
    w.state.user = "alice"
    return w


def lab(**kw):
    base = {"lab_id": "L1", "encounter_id": "z2-villager-1", "path": "group_lab", "phase": "predict",
            "members": [{"user": "alice", "status": "predicting", "online": True},
                        {"user": "bob", "status": "locked", "online": True}],
            "controls": {"sun": {"holder": None, "value_id": "a30", "rev": 0, "idle_ms": None, "noon_any": False}},
            "predict_left_s": 23, "shadows": [{"pole_id": "std", "length": 1.73}]}
    base.update(kw)
    return base


def on_island(w):
    w._on_message(server_message("EXP_WORLD", WORLD))
    w._on_message(server_message("EXP_STATE", {"hp": 10, "private": None}))


def toasts(w):
    return [e["text"] for e in w.bridge.sent if e["kind"] == "toast"]


def replies(w, action="EXP_LAB"):
    return [e for e in w.bridge.sent if e["kind"] == "reply" and e["action"] == action]


PREDICT = {"lab_id": "L1", "action_id": "act-1", "action": "predict", "choice_id": "inside", "level": 2}


# ---------------------------------------------------------------------- SPEC-UI §7.1 app.py:24 EXP_ACTIONS

@pytest.mark.parametrize("action,payload", [
    ("EXP_LAB", PREDICT),
    ("EXP_RALLY_SKIP", {"encounter_id": "z1-boss"}),
    ("EXP_INTERACT", {"encounter_id": "z2-villager-1", "path": "group_lab"}),
])
def test_ui71_lab_actions_go_through_expedition_path(win, action, payload):
    on_island(win)
    assert win.send(action, dict(payload)) is None
    assert win.ws.sent[-1][:2] == (action, payload)


def test_ui71_malformed_lab_action_is_not_sent(win):
    on_island(win)
    problem = win.send("EXP_LAB", {**PREDICT, "level": 7})
    assert problem and not win.ws.sent


# ---------------------------------------------------------------------- SPEC-EXP-SYNC §5 版本協商（AC-SYNC-19–21 Client 部分）

def auth(w, features=None):
    p = {"user": "alice"}
    if features is not None:
        p["features"] = features
    w._on_message(result(0, p))


def test_sync19_21_declares_exp_ai_v1_only_when_server_offers_it(win):
    auth(win, ["exp_ai_v1"])
    win.start_expedition({"pack_id": "jh", "team_size": 1})
    assert win.ws.sent[-1][1]["exp_ai_v1"] is True
    win.start_expedition({"code": "AB12"})
    assert win.ws.sent[-1][:2] == ("JOIN_ROOM", {"code": "AB12", "team": "A", "fresh": False, "exp_ai_v1": True})
    win.rooms = [{"code": "CD34", "mode": "expedition", "exp_ai": 1}]
    win._join_room("CD34", "B")
    assert win.ws.sent[-1][1].get("exp_ai_v1") is True


def test_sync21_old_server_without_features_gets_no_flag(win):
    auth(win)                                     # 舊 Server／開關關：沒有 features
    win.start_expedition({"pack_id": "jh", "team_size": 1})
    win.start_expedition({"code": "AB12"})
    assert all("exp_ai_v1" not in p for _, p, _ in win.ws.sent)


def test_sync5_features_reset_on_new_auth(win):
    auth(win, ["exp_ai_v1"])
    auth(win)                                     # 重連到退回舊版的 Server
    win.start_expedition({"pack_id": "jh", "team_size": 1})
    assert "exp_ai_v1" not in win.ws.sent[-1][1]


def test_w5m_declares_pos_batch_v1_only_when_server_offers_it(win):
    """W5m：AUTH 帶 pos_batch_v1 → 探險的 CREATE_ROOM／JOIN_ROOM 宣告；舊 Server、開關關、重新登入到舊版都不送。"""
    auth(win, ["exp_ai_v1", "pos_batch_v1"])
    win.start_expedition({"pack_id": "jh", "team_size": 1})
    assert win.ws.sent[-1][1]["pos_batch_v1"] is True
    win.start_expedition({"code": "AB12"})
    assert win.ws.sent[-1][:2] == ("JOIN_ROOM", {"code": "AB12", "team": "A", "fresh": False, "exp_ai_v1": True,
                                                 "pos_batch_v1": True})
    win.rooms = [{"code": "CD34", "mode": "expedition", "exp_ai": 0}]
    win._join_room("CD34", "B")
    assert win.ws.sent[-1][1].get("pos_batch_v1") is True
    auth(win, ["exp_ai_v1"])                      # 重新登入到沒有這個能力的 Server
    win.start_expedition({"code": "AB12"})
    assert "pos_batch_v1" not in win.ws.sent[-1][1]
    auth(win)                                     # 開關關／舊 Server
    win.start_expedition({"pack_id": "jh", "team_size": 1})
    assert "pos_batch_v1" not in win.ws.sent[-1][1]


def test_w5m_naval_fib_never_send_pos_batch(win):
    auth(win, ["exp_ai_v1", "pos_batch_v1"])
    win.create_room({"mode": "fib", "pack_id": "jh", "concept_ids": ["c1"]})
    assert all("pos_batch_v1" not in p for _, p, _ in win.ws.sent)


def test_sync5_naval_fib_never_send_flag(win):
    auth(win, ["exp_ai_v1"])
    win.create_room({"mode": "fib", "pack_id": "jh", "concept_ids": ["c1"]})
    win.create_room({"mode": "naval", "pack_id": "jh"})
    assert all("exp_ai_v1" not in p for _, p, _ in win.ws.sent)


def test_sync5_room_downgraded_tells_player(win):
    """SPEC-EXP-SYNC §5：建立時帶 exp_ai_v1、主題包沒有活動 → RESULT {code, exp_ai: 0}，Client 提示。"""
    auth(win, ["exp_ai_v1"])
    win.start_expedition({"pack_id": "jh", "team_size": 1})
    win.ws.sent[-1][2](result(1, {"code": "AB12", "exp_ai": 0}))
    assert "這個主題包沒有實驗委託" in " ".join(toasts(win))


def test_sync5_upgraded_room_no_hint(win):
    auth(win, ["exp_ai_v1"])
    win.start_expedition({"pack_id": "jh", "team_size": 1})
    win.ws.sent[-1][2](result(1, {"code": "AB12", "exp_ai": 1}))
    assert not toasts(win)


def test_ui71_client_outdated_text(win):
    win.start_expedition({"code": "AB12"})
    win.ws.sent[-1][2](error(1, ErrorCode.CLIENT_OUTDATED))
    assert toasts(win) == ["這個房間需要新版遊戲，請更新後再加入。"]


# ---------------------------------------------------------------------- SPEC-UI §7.1 錯誤訊息

def test_ui71_stale_revision_is_silent_and_forwarded(win):
    """STALE_REVISION 不顯示，直接重新同步（Server 之後推 EXP_LAB）；回覆帶 control_id、rev 給畫面自動重送正午。"""
    on_island(win)
    mv = {"lab_id": "L1", "action_id": "mv-1", "action": "move", "control_id": "sun", "value_id": "a60", "rev": 9}
    win.send("EXP_LAB", mv)
    win.ws.sent[-1][2](error(5, ErrorCode.STALE_REVISION, detail={"control_id": "sun", "rev": 10}))
    assert not toasts(win)
    r = replies(win)[-1]
    assert r["ok"] is False and r["payload"]["code"] == "STALE_REVISION" and r["payload"]["rev"] == 10
    assert r["request"] == mv                      # 畫面知道是哪一個動作被拒


def test_ui71_storage_retry_resends_same_action_id_then_shows_busy(win):
    """STORAGE_RETRY 不顯示；以同一 action_id 重送，3 次仍失敗才顯示「存檔忙碌，請再試一次」。"""
    on_island(win)
    win.send("EXP_LAB", dict(PREDICT))
    for i in range(2):
        win.ws.sent[-1][2](error(1, ErrorCode.STORAGE_RETRY, detail={"action_id": "act-1"}))
        assert not toasts(win) and not replies(win)
        assert len(win.ws.sent) == i + 2 and win.ws.sent[-1][:2] == ("EXP_LAB", PREDICT)
    win.ws.sent[-1][2](error(1, ErrorCode.STORAGE_RETRY, detail={"action_id": "act-1"}))
    assert len(win.ws.sent) == 3
    assert toasts(win) == ["存檔忙碌，請再試一次"]
    assert replies(win)[-1]["ok"] is False


def test_ui71_storage_retry_then_success(win):
    on_island(win)
    win.send("EXP_LAB", dict(PREDICT))
    win.ws.sent[-1][2](error(1, ErrorCode.STORAGE_RETRY, detail={"action_id": "act-1"}))
    win.ws.sent[-1][2](result(2, {"lab": lab(), "private": {"stage": "locked"}}))
    assert not toasts(win) and replies(win)[-1]["ok"] is True


@pytest.mark.parametrize("action,payload", [
    ("EXP_LAB", {"lab_id": "L1", "action_id": "j1", "action": "join"}),
    ("EXP_INTERACT", {"encounter_id": "z2-villager-1", "path": "group_lab"}),
])
def test_ui71_busy_for_group_suggests_solo(win, action, payload):
    on_island(win)
    win.send(action, payload)
    win.ws.sent[-1][2](error(1, ErrorCode.BUSY))
    assert toasts(win) == ["這組已經開始或已滿，可以選「自己試」。"]


def test_ui71_busy_while_knocked_out_continuation(win):
    """SPEC-UI §7.1 表末列：體力歸零、尚未離開，對別的村民互動回 BUSY。"""
    on_island(win)
    win._on_message(server_message("EXP_STATE", {"hp": 0, "private": {"stage": "evidence", "lab_id": "S1"}}))
    win.send("EXP_INTERACT", {"encounter_id": "z2-villager-2"})
    win.ws.sent[-1][2](error(1, ErrorCode.BUSY))
    assert toasts(win) == ["先離開這位村民，才能接新的委託"]


# ---------------------------------------------------------------------- 快取與重新載入（SPEC-UI §7.1 app.py push_all）

def test_ui71_lab_and_scene_cached_and_replayed(win):
    on_island(win)
    win._on_message(server_message("EXP_SCENE", {"effects": [], "labs": []}))
    win._on_message(server_message("EXP_LAB", {"lab": lab()}))
    win.bridge.sent.clear()
    win.push_all()
    types = [e["type"] for e in win.bridge.sent if e["kind"] == "exp"]
    assert types == ["EXP_WORLD", "EXP_SCENE", "EXP_LAB", "EXP_STATE"]     # SPEC-EXP-SYNC §6.1 順序


def test_ui71_result_lab_updates_cache(win):
    on_island(win)
    win.send("EXP_INTERACT", {"encounter_id": "z2-villager-1", "path": "solo_lab"})
    win.ws.sent[-1][2](result(1, {"lab": lab(path="solo_lab", members=[{"user": "alice", "status": "predicting",
                                                                         "online": True}]),
                                  "private": {"stage": "predicting", "lab_id": "L1"}}))
    assert win.exp["EXP_LAB"]["lab"]["path"] == "solo_lab"
    assert win.exp["EXP_STATE"]["private"]["stage"] == "predicting"


def test_sync61_new_world_drops_stale_lab(win):
    """重連順序 EXP_WORLD → EXP_LAB → EXP_STATE：不在組內時不會再收到 EXP_LAB，舊快取不能留。"""
    on_island(win)
    win._on_message(server_message("EXP_LAB", {"lab": lab()}))
    win._on_message(server_message("EXP_WORLD", WORLD))
    assert "EXP_LAB" not in win.exp


def test_ui71_closed_lab_not_replayed(win):
    on_island(win)
    win._on_message(server_message("EXP_LAB", {"lab": lab(phase="closed", chat=[])}))
    assert "EXP_LAB" not in win.exp


def test_leave_room_clears_lab(win):
    on_island(win)
    win._on_message(server_message("EXP_LAB", {"lab": lab()}))
    win._leave_room()
    assert win.exp == {}


# ---------------------------------------------------------------------- 縱深防禦：他人私人欄位不轉給畫面（SPEC-EXP-LAB §3.1、§3.5）

def test_lab31_private_fields_of_others_are_stripped(win):
    on_island(win)
    leaky = lab(members=[{"user": "bob", "status": "locked", "online": True, "choice_id": CANARY, "level": 3,
                          "use_charm": True, "verdict": "ok", "stage": "locked", "lights": 7, "assist": ["hint"]}],
                answer=CANARY, rubric={"answer": CANARY})
    leaky["controls"]["sun"]["idle_since"] = CANARY
    win._on_message(server_message("EXP_LAB", {"lab": leaky, "secret": CANARY}))
    sent = json.dumps([e for e in win.bridge.sent if e["kind"] == "exp"], ensure_ascii=False)
    assert CANARY not in sent and json.dumps(win.exp, ensure_ascii=False).count(CANARY) == 0
    m = win.exp["EXP_LAB"]["lab"]["members"][0]
    assert set(m) == {"user", "status", "online"}


def test_lab31_revealed_members_always_working(win):
    """揭曉後一律 working，不由狀態推回對錯；Server 送錯也不轉給畫面。"""
    on_island(win)
    win._on_message(server_message("EXP_LAB", {"lab": lab(phase="revealed", members=[
        {"user": "bob", "status": "locked", "online": True}], observations=[{"obs_id": "std@a30", "length": 1.73}])}))
    assert win.exp["EXP_LAB"]["lab"]["members"][0]["status"] == "working"


def test_lab36_scene_labs_whitelist(win):
    on_island(win)
    win._on_message(server_message("EXP_SCENE", {"effects": ["builder-awning"], "labs": [
        {"lab_id": "L1", "encounter_id": "z2-villager-1", "path": "group_lab", "members": ["bob", {"user": CANARY}],
         "joinable": True, "phase": CANARY, "item": CANARY}]}))
    labs = win.exp["EXP_SCENE"]["labs"]
    assert labs == [{"lab_id": "L1", "encounter_id": "z2-villager-1", "path": "group_lab", "members": ["bob"],
                     "joinable": True}]


def test_lab35_chat_from_reveal_is_plain_entries(win):
    on_island(win)
    win._on_message(server_message("EXP_LAB", {"lab": lab(phase="revealed", chat=[
        {"user": "carol", "text": "<script>alert(1)</script>", "choice_id": CANARY}])}))
    assert win.exp["EXP_LAB"]["lab"]["chat"] == [{"user": "carol", "text": "<script>alert(1)</script>"}]


def test_lab31_own_private_kept_but_not_others(win):
    """EXP_STATE.private 是本人的（SPEC-PROTO EAI 推送 2）；只留協定列出的欄位。"""
    on_island(win)
    win._on_message(server_message("EXP_STATE", {"hp": 10, "private": {
        "lab_id": "L1", "attempt_id": "t1", "stage": "locked", "item": None,
        "locked": {"choice_id": "inside", "level": 2, "use_charm": False}, "result": None, "assist": [],
        "variant_left": 2, "guide": None, "others": {"bob": CANARY}}}))
    priv = win.exp["EXP_STATE"]["private"]
    assert priv["locked"]["choice_id"] == "inside" and "others" not in priv


def test_lab_private_keeps_server_variant_demo_probe_notices(win):
    """Server 的 private_of（lab.py）把變式放在 private.variant、示範在 private.demo、探針在 private.probe
    （SPEC-EXP-LAB 探針文字版入口）、收尾提示在 private.notices；這些是本人的，要保留，其餘照舊剝掉。"""
    on_island(win)
    choices = [{"choice_id": "m_a", "text": "<b>A</b>"}, {"choice_id": "m_b", "text": "B"}]
    win._on_message(server_message("EXP_STATE", {"hp": 10, "private": {
        "lab_id": "L1", "stage": "done", "item": None, "result": None, "assist": [], "variant_left": 2, "guide": None,
        "variant": {"item_id": "v1", "prompt": "竹竿", "choices": choices},
        "demo": {"choice_ids": ["std@a30", "std@a60", "c1", "c2"], "line": None, "correction": "c", "source": "s"},
        "probe": {"item_id": "sa-p2-probe-mast", "prompt": "桅杆", "choices": choices, "answer": CANARY},
        "notices": ["你的燈火已記下", {"x": CANARY}, 3], "others": CANARY}}))
    priv = win.exp["EXP_STATE"]["private"]
    assert priv["variant"]["item_id"] == "v1" and priv["demo"]["choice_ids"][0] == "std@a30"
    assert priv["probe"] == {"item_id": "sa-p2-probe-mast", "prompt": "桅杆", "choices": choices}
    assert priv["notices"] == ["你的燈火已記下"]
    assert CANARY not in json.dumps(priv, ensure_ascii=False)


@pytest.mark.parametrize("bad", ["<script>", "Builder", "a" * 49, "", 7, None, "x y"])
def test_sync1_scene_effect_ids_must_match_pattern(win, bad):
    """SPEC-EXP-SYNC §1：effect_id 為 ^[a-z0-9_-]{1,48}$；其他值不轉給畫面。"""
    on_island(win)
    win._on_message(server_message("EXP_SCENE", {"effects": ["builder-awning", bad], "labs": []}))
    assert win.exp["EXP_SCENE"]["effects"] == ["builder-awning"]


def test_sync1_world_effects_sanitised(win):
    on_island(win)
    win._on_message(server_message("EXP_WORLD", {**WORLD, "effects": ["builder-awning", "<img>", "builder-awning"]}))
    assert win.exp["EXP_WORLD"]["effects"] == ["builder-awning"]


# ---------------------------------------------------------------------- SPEC-EXP-SYNC §1：斷線後以同一 action_id 重送

def test_sync1_inflight_lab_action_resent_after_reconnect(win):
    on_island(win)
    win.send("EXP_LAB", dict(PREDICT))
    win._on_status("reconnecting")
    win._on_status("connected")
    assert [s[:2] for s in win.ws.sent] == [("EXP_LAB", PREDICT), ("EXP_LAB", PREDICT)]
    win.ws.sent[-1][2](result(2, {"lab": lab(), "private": {"stage": "locked"}, "duplicate": True}))
    win._on_status("reconnecting")
    win._on_status("connected")
    assert len(win.ws.sent) == 2                    # 已回覆的不再重送


def test_sync1_answered_actions_not_resent(win):
    on_island(win)
    win.send("EXP_LAB", dict(PREDICT))
    win.ws.sent[-1][2](error(1, ErrorCode.ALREADY_SUBMITTED))
    win._on_status("reconnecting")
    win._on_status("connected")
    assert len(win.ws.sent) == 1


# ---------------------------------------------------------------------- 技術主管補（9532701）：encounters[].lab、idle_limit_ms

def _real_world(seed: int = 0) -> dict:
    """真實形狀：Server 的 build_world(activities=True).public()（SPEC-PROTO W2 補：掛活動的村民帶 lab: true）。"""
    from backend.game.expedition.world import build_world
    from backend.packs.loader import load_packs

    w = build_world(load_packs("content/packs")["jh-science-seasons"], seed, activities=True)
    pub = w.public()                     # Server 自己加 lab: true（world.py Encounter.public）
    assert {e["encounter_id"] for e in pub["encounters"] if e.get("lab") is True} == set(w.activities)
    return {**pub, "exp_ai": 1, "me": {"user": "alice", "x": 0, "z": 28, "heading": 0}, "players": [], "busy": {},
            "chat": [], "shared": None, "rallies": [], "labs": [], "effects": []}


def test_protocol_world_lab_flag_kept_only_as_true_boolean(win):
    """SPEC-PROTO（W2 補）：EXP_WORLD.encounters[] 掛活動的村民帶 lab: true（只有布林）；其他值一律拿掉，
    也不轉 activity_id 等多餘欄位到畫面。"""
    world = _real_world()
    hosted = [e["encounter_id"] for e in world["encounters"] if e.get("lab")]
    assert hosted, "seed 0 的島應該有活動村民"
    others = [e for e in world["encounters"] if not e.get("lab")][:3]
    others[0]["lab"] = "true"
    others[1]["lab"] = 1
    others[2]["activity_id"] = CANARY
    win._on_message(server_message("EXP_WORLD", world))
    got = win.exp["EXP_WORLD"]["encounters"]
    assert [e["encounter_id"] for e in got if "lab" in e] == hosted
    assert all(e["lab"] is True for e in got if "lab" in e)
    assert CANARY not in json.dumps(win.exp["EXP_WORLD"], ensure_ascii=False)


def test_lab_sun_idle_limit_ms_kept(win):
    """SPEC-EXP-LAB §3.1（W2 補）：controls.sun 帶 idle_limit_ms，Client 用它倒數，不寫死 15 秒。"""
    on_island(win)
    win._on_message(server_message("EXP_LAB", {"lab": lab(controls={"sun": {"holder": "bob", "value_id": "a30", "rev": 2,
                                                                          "idle_ms": 1000, "idle_limit_ms": 9000, "noon_any": False}})}))
    assert win.exp["EXP_LAB"]["lab"]["controls"]["sun"]["idle_limit_ms"] == 9000


# ---------------------------------------------------------------------- SPEC-EXP-SYNC §4.3／AC-SYNC-44：每人每秒 20 則

SLOW = "動作有點太快了，等一下再試一次。"


def _toast_events(w):
    return [e for e in w.bridge.sent if e["kind"] == "toast"]


@pytest.mark.parametrize("payload", [
    {"lab_id": "L1", "action_id": "mv-1", "action": "move", "control_id": "sun", "value_id": "a60", "rev": 9},
    dict(PREDICT),
])
def test_sync43_rate_limited_lab_is_silent_and_forwarded(win, payload):
    """EXP_LAB 的 RATE_LIMITED 不跳提示，原請求交給畫面：移動回到快照，送出類由畫面約 1 秒後同一 action_id 重送一次。"""
    on_island(win)
    win.send("EXP_LAB", payload)
    win.ws.sent[-1][2](error(5, ErrorCode.RATE_LIMITED))
    assert not toasts(win)
    r = replies(win)[-1]
    assert r["ok"] is False and r["payload"]["code"] == "RATE_LIMITED" and r["request"] == payload
    assert len(win.ws.sent) == 1                    # Python 這層不自己重送


def test_sync43_rate_limited_hint_inside_lab_is_left_to_the_dial(win):
    on_island(win)
    win._on_message(server_message("EXP_STATE", {"hp": 10, "private": {"stage": "predicting", "lab_id": "L1"}}))
    win.send("EXP_USE_ITEM", {"item": "hint"})
    win.ws.sent[-1][2](error(5, ErrorCode.RATE_LIMITED))
    assert not toasts(win)
    assert replies(win, "EXP_USE_ITEM")[-1]["payload"]["code"] == "RATE_LIMITED"


@pytest.mark.parametrize("action,payload", [
    ("EXP_ANSWER", {"encounter_id": "z1-monster-1", "level": 2, "answer": 1, "use_charm": False}),
    ("EXP_INTERACT", {"encounter_id": "z2-villager-1"}),
    ("EXP_RALLY_START", {"encounter_id": "boss-1"}),
    ("EXP_RALLY_SKIP", {"encounter_id": "boss-1"}),
    ("EXP_PEER_CANCEL", {"peer_id": "p1"}),
    ("EXP_USE_ITEM", {"item": "hint"}),
])
def test_sync43_rate_limited_other_actions_say_slow_down_gently(win, action, payload):
    """其他動作：一句溫和的「慢一點」（info，不是錯誤紅框），回覆照樣交給畫面讓按鈕恢復。"""
    on_island(win)
    assert win.send(action, payload) is None
    win.ws.sent[-1][2](error(5, ErrorCode.RATE_LIMITED))
    assert [(e["text"], e["level"]) for e in _toast_events(win)] == [(SLOW, "info")]
    r = replies(win, action)[-1]
    assert r["ok"] is False and r["payload"]["code"] == "RATE_LIMITED"
