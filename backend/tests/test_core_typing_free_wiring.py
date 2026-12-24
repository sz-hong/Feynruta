"""G01 W5 G08 D（AC-JNY-04、契約 §G.5）：開局免打字檢查的 Hub 接線。

建好島之後用實際的主題包、種子與本房真的開啟的功能呼叫 typing_free；結果寫進場次的開局紀錄（sessions.settings_json），
不送給任何玩家；檢查出錯只記錄，遊戲照常。"""
from __future__ import annotations

import json

import pytest

from backend.packs import typing_free as tf
from backend.tests.flow_harness import FlowServer, land


@pytest.fixture
def make(tmp_path):
    made = []

    def build(**kw):
        s = FlowServer(tmp_path / f"tf{len(made)}.db", **kw)
        made.append(s)
        return s
    yield build
    for s in reversed(made):                 # 後建的先關：FlowServer.close 還原的是建它之前的 new_seed
        s.close()


def start_record(srv):
    rows = srv.rows("SELECT settings_json FROM sessions ORDER BY id")
    assert rows, "no session row"
    return json.loads(rows[-1][0])


@pytest.mark.parametrize("compose", [False, True])
def test_start_record_has_typing_free_for_the_real_world_and_features(make, monkeypatch, compose):
    seen = []
    real = tf.typing_free

    def spy(pack, world, features):
        seen.append((pack.pack_id, world.seed, sorted(features)))
        return real(pack, world, features)
    monkeypatch.setattr(tf, "typing_free", spy)
    srv = make(boss_explain_modes=compose)
    amy = srv.user("amy01")
    land(srv, [amy])
    g = srv.game_of("amy01")
    rec = start_record(srv)["typing_free"]
    want = real(g.pack, g.world, ["exp_ai"] + (["boss_explain_modes"] if compose else []))
    assert rec == {**want, "teacher_notes": tf.teacher_notes(want, g.world)}
    assert seen == [(g.pack.pack_id, g.world.seed, sorted(["exp_ai"] + (["boss_explain_modes"] if compose else [])))]
    assert isinstance(rec["ok"], bool) and all(set(x) == {"zone", "reason", "scope"} for x in rec["gaps"])
    assert "typing_free" not in json.dumps(amy.frames, ensure_ascii=False)      # 不送給玩家
    assert "本局不支援全程免打字" not in json.dumps(amy.frames, ensure_ascii=False)


def test_general_room_counts_no_extension_features(make, monkeypatch):
    seen = []
    monkeypatch.setattr(tf, "typing_free", lambda pack, world, features: seen.append(sorted(features)) or
                        {"ok": True, "gaps": []})
    srv = make(boss_explain_modes=True)
    amy = srv.user("amy01")
    r = amy.ok("CREATE_ROOM", {"mode": "expedition", "pack_id": "jh-science-seasons", "team_size": 4, "fresh": True,
                               "exp_ai_v1": False})                 # 舊 Client／一般房
    assert r["exp_ai"] == 0
    assert seen == [[]]                                             # 一般房：沒有 exp_ai、沒有組句
    assert start_record(srv)["typing_free"] == {"ok": True, "gaps": [], "teacher_notes": []}


def test_a_failure_in_the_check_never_stops_the_game(make, monkeypatch, caplog):
    def boom(pack, world, features):
        raise RuntimeError("bad pack")
    monkeypatch.setattr(tf, "typing_free", boom)
    srv = make()
    amy = srv.user("amy01")
    land(srv, [amy])                                                # 照常登島
    assert "typing_free" not in start_record(srv)
    assert any("typing_free" in r.getMessage() for r in caplog.records)
    amy.ok("EXP_LOG", {})


def test_other_modes_are_unchanged(make, monkeypatch):
    seen = []
    monkeypatch.setattr(tf, "typing_free", lambda *a: seen.append(a) or {"ok": True, "gaps": []})
    srv = make()
    amy = srv.user("amy01")
    amy.ok("CREATE_ROOM", {"mode": "daily", "pack_id": "jh-science-seasons"})
    assert seen == []
    for (s,) in srv.rows("SELECT settings_json FROM sessions"):
        assert "typing_free" not in json.loads(s)
