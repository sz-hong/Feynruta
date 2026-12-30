"""G01 W5-7：固定分組（AC-AI-19、AC-JNY-08）。Hub 在有人登島時依試玩登錄表指派並存在場次；狀態機只讀 game.trial。"""
from __future__ import annotations

import json

import pytest

from backend.config import load_trial_teams
from backend.tests.core_hub import Harness, TimedExpedition, settings
from backend.tests.fake_clock import FakeClock

main = pytest.importorskip("backend.main")
TEAMS = {"teams": [{"team_key": "T01", "members": ["alice", "bob"], "dialogue_arm": "ai"},
                   {"team_key": "T02", "members": ["carol", "dave"], "dialogue_arm": "template"}]}
DEFAULT = {"team_key": None, "dialogue_arm": "template", "registered": False, "mixed": False, "team_size": None}


def write(tmp_path, data, name="teams.json"):
    p = tmp_path / name
    p.write_text(json.dumps(data), encoding="utf-8")
    return str(p)


def test_registry_loads_and_indexes_by_member(tmp_path):
    reg = load_trial_teams(write(tmp_path, TEAMS))
    assert reg["alice"] == reg["bob"] and reg["alice"].team_key == "T01" and reg["alice"].dialogue_arm == "ai"
    assert reg["alice"].team_size == 2 and reg["carol"].team_key == "T02"
    assert load_trial_teams("") == {}


@pytest.mark.parametrize("bad", [
    {"teams": [{"team_key": "T01", "members": ["alice"], "dialogue_arm": "ai"},
               {"team_key": "T02", "members": ["alice"], "dialogue_arm": "template"}]},      # 一人兩隊
    {"teams": [{"team_key": "T01", "members": ["alice"], "dialogue_arm": "ai"},
               {"team_key": "T01", "members": ["bob"], "dialogue_arm": "ai"}]},             # 隊號重複
    {"teams": [{"team_key": "T01", "members": ["alice"], "dialogue_arm": "maybe"}]},
    {"teams": [{"team_key": "T 1", "members": ["alice"], "dialogue_arm": "ai"}]},
    {"teams": [{"team_key": "T01", "members": [], "dialogue_arm": "ai"}]},
    {"teams": [{"team_key": "T01", "members": ["a", "b", "c", "d", "e"], "dialogue_arm": "ai"}]},   # 最多 4 人
    {"teams": [{"team_key": "T01", "members": ["alice"], "dialogue_arm": "ai", "extra": 1}]},
    {"groups": []},
])
def test_bad_registry_is_refused(tmp_path, bad):
    with pytest.raises(ValueError):
        load_trial_teams(write(tmp_path, bad))


def test_missing_registry_file_is_refused(tmp_path):
    with pytest.raises(ValueError):
        load_trial_teams(str(tmp_path / "nope.json"))


@pytest.mark.parametrize("users,want", [
    (["alice"], {"team_key": "T01", "dialogue_arm": "ai", "registered": True, "mixed": False, "team_size": 2}),
    (["alice", "bob"], {"team_key": "T01", "dialogue_arm": "ai", "registered": True, "mixed": False, "team_size": 2}),
    (["carol"], {"team_key": "T02", "dialogue_arm": "template", "registered": True, "mixed": False, "team_size": 2}),
    (["alice", "erin"], {"team_key": "T01", "dialogue_arm": "template", "registered": False, "mixed": False,
                         "team_size": 2}),
    (["erin"], DEFAULT),
    (["carol", "alice"], {"team_key": "T02", "dialogue_arm": "template", "registered": True, "mixed": True,
                          "team_size": 2}),
])
def test_assignment_rule(tmp_path, users, want):
    reg = load_trial_teams(write(tmp_path, TEAMS))
    assert main.assign_trial(reg, users) == want
    assert main.assign_trial({}, users) == DEFAULT


class TrialStub(TimedExpedition):
    def add_player(self, user, save=None):
        self.trial_at_add = dict(self.trial)                 # lab-engine 在 add_player 讀（visit_started）
        return super().add_player(user, save)


@pytest.fixture
async def make(tmp_path, packs_dir, monkeypatch):
    hubs = []

    async def build(registry=True):
        clock = FakeClock()
        real = main.default_machine

        def machine(pack, room, judge="manual", items=None, **mkw):
            if room.mode == "expedition":
                return TrialStub(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
            return real(pack, room, judge=judge, items=items, **mkw)
        monkeypatch.setattr(main, "default_machine", machine)
        path = write(tmp_path, TEAMS) if registry else ""
        hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=True, trial_teams_path=path),
                       mono_clock=clock, sleep_until=clock.sleep_until)
        monkeypatch.setattr(hub, "pack_supports_lab", lambda pack: True)
        await hub.db.init()
        h = Harness(hub, clock)
        for u in ("alice", "bob", "carol", "dave"):
            await h.connect(u)
        hubs.append(hub)
        return h
    yield build
    for hub in hubs:
        await hub.shutdown()


async def visit(h, users):
    code = (await h.send(users[0], "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                                   "exp_ai_v1": True}))["payload"]["code"]
    for u in users[1:]:
        assert (await h.send(u, "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True}))["type"] == "RESULT"
    room = h.room(users[0])
    out = (dict(room.game.trial), room.game.trial_at_add, room.session_id)
    for u in users:
        await h.send(u, "LEAVE_ROOM")
    return out


async def test_two_fixed_teams_keep_their_group_for_three_visits(make):
    h = await make()
    seen = {"T01": [], "T02": []}
    for _ in range(3):
        for team in (["alice", "bob"], ["carol", "dave"]):
            trial, at_add, sid = await visit(h, team)
            assert trial == at_add                                       # add_player 之前就指派好了
            assert await h.hub.db.get_session_trial(sid) == trial        # 存在場次
            seen[trial["team_key"]].append(trial)
    assert all(t == seen["T01"][0] for t in seen["T01"]) and seen["T01"][0]["dialogue_arm"] == "ai"
    assert all(t == seen["T02"][0] for t in seen["T02"]) and seen["T02"][0]["dialogue_arm"] == "template"
    assert all(not t["mixed"] and t["registered"] for ts in seen.values() for t in ts)


async def test_a_mixed_visit_stays_mixed_and_uses_templates(make):
    h = await make()
    code = (await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                                  "exp_ai_v1": True}))["payload"]["code"]
    room = h.room("alice")
    assert room.game.trial["dialogue_arm"] == "ai" and not room.game.trial["mixed"]
    await h.send("carol", "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
    assert room.game.trial == {"team_key": "T01", "dialogue_arm": "template", "registered": True, "mixed": True,
                               "team_size": 2}
    await h.send("carol", "LEAVE_ROOM")
    await h.send("bob", "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
    assert room.game.trial["mixed"] is True                              # 混過就一直是混隊
    assert (await h.hub.db.get_session_trial(room.session_id))["mixed"] is True


async def test_without_a_registry_every_session_is_unregistered(make):
    h = await make(registry=False)
    trial, at_add, sid = await visit(h, ["alice", "bob"])
    assert trial == at_add == DEFAULT and await h.hub.db.get_session_trial(sid) == DEFAULT


async def test_a_bad_registry_stops_the_hub(tmp_path, packs_dir):
    path = write(tmp_path, {"teams": [{"team_key": "T01", "members": ["a"], "dialogue_arm": "x"}]})
    with pytest.raises(ValueError):
        main.Hub(settings(tmp_path, packs_dir, trial_teams_path=path))


def test_a_game_built_without_the_hub_reads_as_unregistered(packs_dir):
    from backend.game.expedition import ExpeditionGame
    from backend.packs.loader import load_packs
    pack = load_packs(str(packs_dir))["test-pack"]
    assert ExpeditionGame(pack, "alice").trial == DEFAULT


# ---------------------------------------------------------------- lab-engine 讀的鍵：learning_ctx[user]["ai_group"]

def test_ai_group_of_a_trial():
    assert main.ai_group({**DEFAULT, "dialogue_arm": "ai", "registered": True}, registry=True) == "ai"
    assert main.ai_group(DEFAULT, registry=True) == "control"           # 試玩中未登錄或混隊：對照組
    assert main.ai_group(DEFAULT, registry=False) is None               # 沒有試玩：不分組


async def test_ai_group_is_in_learning_ctx_for_every_member_and_survives_a_reload(make):
    h = await make()
    code = (await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                                  "exp_ai_v1": True}))["payload"]["code"]
    game = h.room("alice").game
    await h.send("bob", "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
    assert game.learning_ctx["alice"]["ai_group"] == game.learning_ctx["bob"]["ai_group"] == "ai"
    assert game.recap_group("alice") == "ai"                             # lab-engine 的讀法
    await h.send("carol", "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
    assert {u: game.learning_ctx[u]["ai_group"] for u in ("alice", "bob", "carol")} == dict.fromkeys(
        ("alice", "bob", "carol"), "control")                           # 混隊：全隊改成對照組
    fresh = await game.learning_loader("alice")                          # reload_learning 用的同一個讀取
    assert fresh["ai_group"] == "control"


async def test_without_a_registry_there_is_no_group(make):
    h = await make(registry=False)
    await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                          "exp_ai_v1": True})
    game = h.room("alice").game
    assert game.learning_ctx["alice"]["ai_group"] is None and game.recap_group("alice") is None
