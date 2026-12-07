"""島嶼探險透過 WebSocket（specs/expedition.md §2、§10、§11）：建立、加入、移動同步、遭遇、存檔接續、學習紀錄。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.tests.test_api_ws import Player, send

main = pytest.importorskip("backend.main")


@pytest.fixture
def client(tmp_path, packs_dir):
    app = main.create_app(Settings(db_path=str(tmp_path / "exp.db"), packs_dir=str(packs_dir)))
    with TestClient(app) as c:
        yield c


@pytest.fixture
def players(client):
    made = []

    def make(name):
        p = Player(client, name)
        made.append(p)
        return p

    yield make
    for p in made:
        p.close()


def create(p, size=2):
    return p.w.request("CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": size})["code"]


def world(p):
    return p.w.wait(lambda m: m["type"] == "EXP_WORLD")["payload"]


def walk_to(p, enc):
    send(p.w.ws, "EXP_MOVE", {"x": enc["x"], "z": enc["z"] + 1, "heading": 0})


def find(w, eid):
    return next(e for e in w["encounters"] if e["encounter_id"] == eid)


def test_create_expedition_starts_immediately_and_lists_room(players):
    alice = players("alice")
    code = create(alice)
    w = world(alice)
    assert w["pack_id"] == "test-pack" and len(w["zones"]) == 3 and w["first_visit"] is True
    state = alice.w.wait(lambda m: m["type"] == "EXP_STATE")["payload"]
    assert state["hp"] == 10 and state["frontier"] == 0
    bob = players("bob")
    rooms = bob.w.request("LIST_ROOMS", {})["rooms"]
    assert {"code": code, "mode": "expedition", "members": 1, "capacity": 2, "status": "PLAYING"}.items() <= next(
        r for r in rooms if r["code"] == code).items()


def test_join_anytime_and_see_each_other_move(players):
    alice, bob = players("alice"), players("bob")
    code = create(alice)
    world(alice)
    res = bob.w.request("JOIN_ROOM", {"code": code, "team": "A"})
    assert res["room"]["mode"] == "expedition"
    w = world(bob)
    assert [p["user"] for p in w["players"]] == ["alice"]
    joined = alice.w.wait(lambda m: m["type"] == "EXP_PLAYERS" and m["payload"]["user"] == "bob")["payload"]
    assert joined["joined"] is True
    send(bob.w.ws, "EXP_MOVE", {"x": 3, "z": 20, "heading": 1})
    moved = alice.w.wait(lambda m: m["type"] == "EXP_PLAYERS" and m["payload"].get("x") == 3)["payload"]
    assert moved["user"] == "bob" and moved["z"] == 20


def test_full_island_rejects_join(players):
    alice, bob = players("alice"), players("bob")
    code = create(alice, size=1)
    assert bob.w.raw_request("JOIN_ROOM", {"code": code, "team": "A"})["payload"]["code"] == "TEAM_FULL"


def test_play_an_encounter_and_resume_from_save(client, players):
    alice = players("alice")
    create(alice)
    w = world(alice)
    flower = find(w, "z0-flower-0")
    walk_to(alice, flower)
    enc = alice.w.request("EXP_INTERACT", {"encounter_id": "z0-flower-0"})["encounter"]
    q = enc["question"]
    assert q["type"] == "quiz" and "answer" not in q
    # 是非題：試兩個選項，答對才完成
    res = alice.w.request("EXP_ANSWER", {"encounter_id": "z0-flower-0", "level": 1, "answer": 0})["result"]
    if res["verdict"] != "ok":
        walk_to(alice, flower)
        alice.w.request("EXP_INTERACT", {"encounter_id": "z0-flower-0"})
        res = alice.w.request("EXP_ANSWER", {"encounter_id": "z0-flower-0", "level": 1, "answer": 1})["result"]
    assert "completed" in res
    alice.w.request("LEAVE_ROOM", {})
    update = alice.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"]
    assert "new_badges" in update
    # 再開一次同一個主題包：新的一座島（隨機地圖），燈火與日誌接續，事件從頭開始（§10）
    alice.w.mark_all_used()
    create(alice)
    w2 = world(alice)
    state = alice.w.wait(lambda m: m["type"] == "EXP_STATE")["payload"]
    assert res["verdict"] == "ok" and state["done"] == [] and state["lights"] >= 1
    assert w2["first_visit"] is False and w2["map"]["seed"] != w["map"]["seed"]
    # 大廳看得到存檔摘要（出航時選「繼續上次進度」或「開新的一局」）
    alice.w.request("LEAVE_ROOM", {})
    saves = client.get("/me/profile", headers={"Authorization": f"Bearer {alice.token}"}).json()["expedition_saves"]
    assert [s["pack_id"] for s in saves] == ["test-pack"] and saves[0]["lights"] >= 1 and saves[0]["bosses"] == 0
    # 開新的一局：存檔清除，燈火歸零、像第一次登島（學習紀錄保留）
    alice.w.mark_all_used()
    alice.w.request("CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 1, "fresh": True})
    w3 = world(alice)
    state = alice.w.wait(lambda m: m["type"] == "EXP_STATE")["payload"]
    assert w3["first_visit"] is True and state["lights"] == 0 and state["done"] == []


def test_join_island_fresh(players):
    """以「開新的一局」登上別人的探險島：只清除自己的存檔。"""
    alice, bob = players("alice"), players("bob")
    code = create(alice)
    world(alice)
    bob.w.request("JOIN_ROOM", {"code": code, "team": "A", "fresh": True})
    assert world(bob)["first_visit"] is True


def test_too_far_and_locked_errors(players):
    alice = players("alice")
    create(alice)
    world(alice)
    assert alice.w.raw_request("EXP_INTERACT", {"encounter_id": "z0-villager-0"})["payload"]["code"] == "TOO_FAR"
    assert alice.w.raw_request("EXP_INTERACT", {"encounter_id": "summit-boss"})["payload"]["code"] == "LOCKED"


def test_moves_are_not_answered(players):
    alice = players("alice")
    create(alice)
    world(alice)
    send(alice.w.ws, "EXP_MOVE", {"x": 1, "z": 20, "heading": 0}, req_id=77)
    alice.w.request("LIST_ROOMS", {})
    assert not [m for m in alice.w.all if m.get("req_id") == 77]


def test_leaving_last_player_closes_the_island(players):
    alice, bob = players("alice"), players("bob")
    code = create(alice)
    world(alice)
    alice.w.request("LEAVE_ROOM", {})
    rooms = bob.w.request("LIST_ROOMS", {})["rooms"]
    assert code not in [r["code"] for r in rooms]


def test_peer_questioning_over_websocket(players):
    """互問（expedition §7）：邀請 → 接受 → 各出一題 → 各答一題 → 各評一次；燈火套用到兩人。"""
    alice, bob = players("alice"), players("bob")
    code = create(alice)
    world(alice)
    bob.w.request("JOIN_ROOM", {"code": code, "team": "A"})
    world(bob)
    send(bob.w.ws, "EXP_MOVE", {"x": 1, "z": 28, "heading": 0})          # 兩人都在第一區的入口附近
    alice.w.wait(lambda m: m["type"] == "EXP_PLAYERS" and m["payload"].get("x") == 1)
    pid = alice.w.request("EXP_PEER_INVITE", {"user": "bob"})["peer_id"]
    inv = bob.w.wait(lambda m: m["type"] == "EXP_PEER")["payload"]
    assert inv["status"] == "invited" and inv["partner"] == "alice"
    bob.w.request("EXP_PEER_REPLY", {"peer_id": pid, "accept": True})
    point = inv["concept"]["points"][0]["point_id"]
    for p in (alice, bob):
        p.w.request("EXP_PEER_ASK", {"peer_id": pid, "point_id": point, "card": "why", "text": "為什麼會有季節變化呢？"})
    for p in (alice, bob):
        q = p.w.wait(lambda m: m["type"] == "EXP_PEER" and m["payload"]["question"])["payload"]["question"]
        assert q["card"] == "why"
        p.w.request("EXP_PEER_ANSWER", {"peer_id": pid, "level": 2, "text": "因為地軸傾斜"})
    for p in (alice, bob):
        p.w.wait(lambda m: m["type"] == "EXP_PEER" and m["payload"]["to_grade"])
        p.w.request("EXP_PEER_GRADE", {"peer_id": pid, "verdict": "ok"})
    done = alice.w.wait(lambda m: m["type"] == "EXP_PEER" and m["payload"]["status"] == "done")["payload"]
    assert done["result"]["lights"] == 2 and done["bonus"] == 2            # 押 2 答對 +2；為什麼卡且對方答對 +2
    st = [m["payload"] for m in alice.w.all if m["type"] == "EXP_STATE"][-1]
    assert st["lights"] == 4
    assert alice.w.raw_request("EXP_PEER_INVITE", {"user": "bob"})["payload"]["code"] == "ALREADY_SUBMITTED"


def test_chat_over_websocket(players):
    """聊天（expedition §7）：一人送出，島上所有人（含自己）都收到；後來登島的人看得到最近的聊天。"""
    alice, bob = players("alice"), players("bob")
    code = create(alice, size=3)
    world(alice)
    bob.w.request("JOIN_ROOM", {"code": code, "team": "A"})
    world(bob)
    assert alice.w.request("EXP_CHAT", {"text": "村民在左邊"}) == {}
    for p in (alice, bob):
        msg = p.w.wait(lambda m: m["type"] == "EXP_CHAT")["payload"]
        assert msg == {"user": "alice", "text": "村民在左邊"}
    carol = players("carol")
    carol.w.request("JOIN_ROOM", {"code": code, "team": "A"})
    assert world(carol)["chat"] == [{"user": "alice", "text": "村民在左邊"}]


def test_history_record_for_expedition_visits(client, players):
    """學習歷程點一趟探險：沒有 3D 重播，改看那座島上每一趟的航海日誌（expedition §9）。"""
    alice, carol = players("alice"), players("carol")
    create(alice, size=1)
    w = world(alice)
    walk_to(alice, find(w, "z0-flower-0"))
    alice.w.request("EXP_INTERACT", {"encounter_id": "z0-flower-0"})
    alice.w.request("EXP_ANSWER", {"encounter_id": "z0-flower-0", "level": 2, "answer": 0})
    log = alice.w.request("EXP_LOG", {})["log"]
    assert log and log[-1]["encounter_id"] == "z0-flower-0"
    alice.w.request("LEAVE_ROOM", {})
    alice.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")
    hdr = {"Authorization": f"Bearer {alice.token}"}
    sid = client.get("/me/history", headers=hdr).json()[0]["session_id"]
    rec = client.get(f"/sessions/{sid}/replay", headers=hdr).json()
    assert rec["mode"] == "expedition" and len(rec["visits"]) == 1
    v = rec["visits"][0]
    assert v["log"][0]["prompt"] and v["log"][0]["level"] == 2 and v["expedition"]["answers"] == 1
    r = client.get(f"/sessions/{sid}/replay", headers={"Authorization": f"Bearer {carol.token}"})
    assert r.status_code in (403, 404)                                   # 別人看不到


def test_villager_retell_is_recorded_as_repaired(client, players):
    """村民題講錯 → 當場再講一次講對 → 圖書塔的航海日誌查得到「已修正」（expedition §4.2，uxredesign AC3）。"""
    alice = players("alice")
    create(alice, size=1)
    w = world(alice)
    eid = next(e["encounter_id"] for e in w["encounters"] if e["kind"] == "villager" and e["zone"] == 0)
    walk_to(alice, find(w, eid))
    q = alice.w.request("EXP_INTERACT", {"encounter_id": eid})["encounter"]["question"]
    concept, i = q["point_name"].split("重點")                # 測試主題包：「概念一重點2」→「概念一的第 2 條重點內容」
    res = alice.w.request("EXP_ANSWER", {"encounter_id": eid, "level": 2, "answer": "不知道"})["result"]
    assert res["verdict"] == "wrong" and res["talk"]["stage"] == "retell"
    tr = alice.w.request("EXP_TALK", {"encounter_id": eid, "stage": "retell",
                                      "text": f"{concept}的第 {i} 條重點內容"})["talk_result"]
    assert tr["repaired"] and tr["original"] == "不知道" and tr["talk"]["stage"] == "followup"
    alice.w.request("EXP_TALK", {"encounter_id": eid, "stage": "followup", "skip": True})
    alice.w.request("LEAVE_ROOM", {})
    alice.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")
    hdr = {"Authorization": f"Bearer {alice.token}"}
    sid = client.get("/me/history", headers=hdr).json()[0]["session_id"]
    log = client.get(f"/sessions/{sid}/replay", headers=hdr).json()["visits"][0]["log"]
    fixed = [v for v in log if v["qtype"] == "retell"]
    assert len(fixed) == 1 and fixed[0]["repaired"] is True and fixed[0]["verdict"] == "ok"
    skills = {s["qtype"]: s for s in client.get("/me/profile", headers=hdr).json()["learner_model"]["skills"]}
    assert skills["talk"]["answered"] == 1 and skills["talk"]["rate"] == 0.0   # 再講一次不算進題型雷達
    assert "retell" not in skills
